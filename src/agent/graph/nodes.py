"""Nodos principales del grafo de supervisión operativa Posventa."""

from __future__ import annotations

import json
from typing import Any, Callable

from langchain_core.language_models.chat_models import BaseChatModel
from langchain_core.messages import AIMessage, HumanMessage, SystemMessage, ToolMessage
from langchain_core.runnables import RunnableConfig
from langchain_core.tools import BaseTool
from langgraph.store.base import BaseStore

from src.agent.control.contracts import GuardrailConfig
from src.agent.graph.state import MazdaAgentState
from src.agent.guardrails.input_guard import inspect_user_input, mask_pii
from src.agent.guardrails.output_guard import inspect_agent_output
from src.agent.guardrails.tool_guard import HITL_SENSITIVE_TOOLS
from src.agent.memory.sqlite_memory import (
    load_recent_dealer_incidents,
    load_recent_hitl_decisions,
    record_dealer_incident,
    record_hitl_audit_event,
)
from src.agent.prompts.system_prompts import PROMPT_VERSION, build_system_prompt
from src.agent.tools.fastapi_client import redact_text, sanitize_payload


def build_input_guardrail_node(
    *, guardrails_enabled: bool = True
) -> Callable[[MazdaAgentState], dict[str, Any]]:
    """Construye el nodo inicial que enmascara PII y bloquea inyecciones determinísticamente."""

    def guardrail_entrada(state: MazdaAgentState) -> dict[str, Any]:
        messages = state.get("messages", [])
        updates: dict[str, Any] = {
            "guardrail_blocked": False,
            "guardrail_reason": None,
            "active_routine": state.get("active_routine", "auditoria"),
            "prompt_version": PROMPT_VERSION,
            "hitl_trigger_reasons": list(state.get("hitl_trigger_reasons", [])),
        }
        if not messages:
            default_prompt = (
                f"Ejecutar barrido operativo periódico de la sucursal {state['dealer_code']}."
                if state["mode"] == "tick"
                else f"Consultar estado operativo actual de la sucursal {state['dealer_code']}."
            )
            last_msg = HumanMessage(content=default_prompt)
        else:
            last_msg = messages[-1]
            if not isinstance(last_msg, HumanMessage):
                return updates

        raw_content = (
            last_msg.content if isinstance(last_msg.content, str) else str(last_msg.content)
        )
        inspection = inspect_user_input(raw_content, enabled=guardrails_enabled)

        updates.update(guardrail_blocked=inspection.blocked, guardrail_reason=inspection.reason)

        updated_messages: list[Any] = []
        if not messages or inspection.sanitized_text != raw_content:
            updated_messages.append(
                last_msg.model_copy(update={"content": inspection.sanitized_text})
            )

        if inspection.blocked:
            updated_messages.append(
                AIMessage(
                    content=(
                        "Solicitud rechazada por controles de seguridad operativa "
                        f"(motivo: {inspection.reason}). Este agente solo procesa consultas "
                        "operativas agregadas de solo lectura y escalamientos supervisados sin datos personales."
                    )
                )
            )

        if updated_messages:
            updates["messages"] = updated_messages
        return updates

    return guardrail_entrada


def build_supervisor_node(
    model: BaseChatModel,
    tools: list[BaseTool],
    store: BaseStore,
    *,
    guardrail_config: GuardrailConfig,
) -> Callable[[MazdaAgentState], dict[str, Any]]:
    """Construye el nodo de razonamiento que coordina auditoría y escalamiento."""
    bound_model = model.bind_tools(tools)

    def agente_supervisor(state: MazdaAgentState) -> dict[str, Any]:
        messages = state["messages"]
        if isinstance(messages[-1], HumanMessage) and messages[-1].content == "":
            return {
                "messages": [AIMessage(content="Indica qué consulta operativa deseas realizar.")],
                "prompt_version": PROMPT_VERSION,
            }

        recent_incidents = load_recent_dealer_incidents(
            store, dealer_code=state["dealer_code"], limit=3
        )
        recent_decisions = load_recent_hitl_decisions(
            store, dealer_code=state["dealer_code"], limit=2
        )
        # El formateador del prompt usa nombres distintos a los de la bitácora.
        historical_context = recent_incidents + [
            {
                **decision,
                "hitl_reasons": decision.get("reasons"),
                "summary": decision.get("reviewer_note"),
            }
            for decision in recent_decisions
        ]
        sys_prompt = build_system_prompt(
            mode=state["mode"],
            active_routine=state.get("active_routine", "auditoria"),
            dealer_code=state["dealer_code"],
            historical_context=historical_context,
            hitl_trigger_reasons=state.get("hitl_trigger_reasons"),
        )
        conversation = [SystemMessage(content=sys_prompt), *messages]
        response = bound_model.invoke(conversation)

        if isinstance(response, AIMessage) and isinstance(response.content, str):
            clean_text = response.content
            if not response.tool_calls:
                clean_text, _ = inspect_agent_output(
                    response.content,
                    human_decision=state.get("human_decision"),
                    enabled=guardrail_config.output_guard,
                )
            elif response.content and guardrail_config.output_guard:
                clean_text, _ = mask_pii(response.content)
            if clean_text != response.content:
                response = response.model_copy(update={"content": clean_text})

        if isinstance(response, AIMessage) and response.tool_calls and guardrail_config.tool_guard:
            clean_calls = [
                {**call, "args": sanitize_payload(call["args"])} for call in response.tool_calls
            ]
            if clean_calls != response.tool_calls:
                response = response.model_copy(update={
                    "tool_calls": clean_calls,
                    "additional_kwargs": sanitize_payload(response.additional_kwargs),
                })

        return {"messages": [response], "prompt_version": PROMPT_VERSION}

    return agente_supervisor


def build_persist_memory_node(
    store: BaseStore,
) -> Callable[[MazdaAgentState, RunnableConfig], dict[str, Any]]:
    """Construye el nodo de cierre que almacena el resumen operativo en BaseStore."""

    def persistir_memoria(state: MazdaAgentState, config: RunnableConfig) -> dict[str, Any]:
        human_decision = state.get("human_decision")
        health_snapshot = state.get("health_snapshot")
        catalog_snapshot = state.get("catalog_snapshot")
        reasons = state.get("hitl_trigger_reasons", [])
        dealer_code = mask_pii(state["dealer_code"])[0]
        case_id = mask_pii(state["case_id"])[0]

        if human_decision == "approved":
            outcome = "aprobado_y_procesado"
        elif human_decision == "rejected":
            outcome = "rechazado_por_humano"
        elif (
            (health_snapshot or {}).get("requires_escalation")
            or (catalog_snapshot or {}).get("requires_human_approval")
            or reasons
        ):
            outcome = "requerido_sin_despacho"
        else:
            outcome = "no_requerido"

        record_dealer_incident(
            store,
            dealer_code=dealer_code,
            case_id=case_id,
            health_snapshot=health_snapshot,
            escalation_outcome=outcome,
        )
        if human_decision in {"approved", "rejected"}:
            thread_id = config.get("configurable", {}).get("thread_id") or case_id
            _record_turn_decisions(
                store,
                state,
                dealer_code=dealer_code,
                case_id=case_id,
                thread_id=str(thread_id),
            )
        return {}

    return persistir_memoria


def _record_turn_decisions(
    store: BaseStore,
    state: MazdaAgentState,
    *,
    dealer_code: str,
    case_id: str,
    thread_id: str,
) -> None:
    """Relaciona cada decisión con la herramienta ejecutada en el turno actual."""
    messages = state.get("messages", [])
    turn_start = max(
        (index + 1 for index, message in enumerate(messages) if isinstance(message, HumanMessage)),
        default=0,
    )
    calls = {}
    for message in messages[turn_start:]:
        if isinstance(message, AIMessage):
            calls.update({
                call.get("id") or f"call_{call['name']}_{index}": call
                for index, call in enumerate(message.tool_calls)
                if call["name"] in HITL_SENSITIVE_TOOLS
            })
        if not isinstance(message, ToolMessage):
            continue
        call = calls.pop(message.tool_call_id, None)
        if call is None:
            continue
        try:
            output = json.loads(message.content) if isinstance(message.content, str) else {}
        except ValueError:
            output = {}
        if not isinstance(output, dict):
            output = {}
        if output.get("blocked_by_guardrail"):
            continue
        decision = "rejected" if output.get("human_decision") == "rejected" else "approved"
        review = output if decision == "rejected" else output.get("_hitl_review")
        review = review if isinstance(review, dict) else {}
        reviewer_id = review.get("reviewer_id")
        note = review.get("reviewer_note", call["args"].get("summary"))
        record_hitl_audit_event(
            store,
            dealer_code=dealer_code,
            case_id=case_id,
            thread_id=thread_id,
            tool_name=call["name"],
            decision=decision,
            reasons=state.get("hitl_trigger_reasons", []),
            reviewer_id=reviewer_id if isinstance(reviewer_id, str) else None,
            reviewer_note=redact_text(note) if isinstance(note, str) else None,
        )
