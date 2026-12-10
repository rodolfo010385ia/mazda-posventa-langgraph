"""Nodos principales del grafo de supervisión operativa Posventa."""

from __future__ import annotations

from typing import Any, Callable

from langchain_core.language_models.chat_models import BaseChatModel
from langchain_core.messages import AIMessage, HumanMessage, SystemMessage
from langchain_core.tools import BaseTool
from langgraph.store.base import BaseStore

from src.agent.graph.state import MazdaAgentState
from src.agent.guardrails.input_guard import inspect_user_input, mask_pii
from src.agent.memory.sqlite_memory import load_recent_dealer_incidents, record_dealer_incident
from src.agent.prompts.system_prompts import build_system_prompt


def build_input_guardrail_node() -> Callable[[MazdaAgentState], dict[str, Any]]:
    """Construye el nodo inicial que enmascara PII y bloquea inyecciones determinísticamente."""

    def guardrail_entrada(state: MazdaAgentState) -> dict[str, Any]:
        messages = list(state.get("messages", []))
        if not messages:
            default_prompt = (
                f"Ejecutar barrido operativo periódico de la sucursal {state['dealer_code']}."
                if state["mode"] == "tick"
                else f"Consultar estado operativo actual de la sucursal {state['dealer_code']}."
            )
            return {
                "messages": [HumanMessage(content=default_prompt)],
                "guardrail_blocked": False,
                "guardrail_reason": None,
                "active_routine": state.get("active_routine", "auditoria"),
            }

        last_msg = messages[-1]
        if not isinstance(last_msg, HumanMessage):
            return {"guardrail_blocked": False}

        raw_content = (
            last_msg.content if isinstance(last_msg.content, str) else str(last_msg.content)
        )
        inspection = inspect_user_input(raw_content)

        updates: dict[str, Any] = {
            "guardrail_blocked": inspection.blocked,
            "guardrail_reason": inspection.reason,
        }

        updated_messages: list[Any] = []
        if inspection.sanitized_text != raw_content and getattr(last_msg, "id", None):
            updated_messages.append(
                HumanMessage(content=inspection.sanitized_text, id=last_msg.id)
            )
        elif inspection.sanitized_text != raw_content:
            updated_messages.append(HumanMessage(content=inspection.sanitized_text))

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
) -> Callable[[MazdaAgentState], dict[str, Any]]:
    """Construye el nodo de razonamiento que coordina auditoría y escalamiento."""
    bound_model = model.bind_tools(tools)

    def agente_supervisor(state: MazdaAgentState) -> dict[str, Any]:
        recent_incidents = load_recent_dealer_incidents(
            store, dealer_code=state["dealer_code"], limit=3
        )
        sys_prompt = build_system_prompt(
            mode=state["mode"],
            active_routine=state.get("active_routine", "auditoria"),
            dealer_code=state["dealer_code"],
            historical_context=recent_incidents,
        )
        conversation = [SystemMessage(content=sys_prompt), *state["messages"]]
        response = bound_model.invoke(conversation)

        if isinstance(response, AIMessage) and isinstance(response.content, str):
            clean_text, _ = mask_pii(response.content)
            if clean_text != response.content:
                response = AIMessage(
                    content=clean_text,
                    tool_calls=response.tool_calls,
                    additional_kwargs=response.additional_kwargs,
                    response_metadata=response.response_metadata,
                )

        return {"messages": [response]}

    return agente_supervisor


def build_persist_memory_node(
    store: BaseStore,
) -> Callable[[MazdaAgentState], dict[str, Any]]:
    """Construye el nodo de cierre que almacena el resumen operativo en BaseStore."""

    def persistir_memoria(state: MazdaAgentState) -> dict[str, Any]:
        human_decision = state.get("human_decision")
        health_snapshot = state.get("health_snapshot")

        if human_decision == "approved":
            outcome = "aprobado_y_procesado"
        elif human_decision == "rejected":
            outcome = "rechazado_por_humano"
        elif health_snapshot and health_snapshot.get("requires_escalation"):
            outcome = "requerido_sin_despacho"
        else:
            outcome = "no_requerido"

        record_dealer_incident(
            store,
            dealer_code=state["dealer_code"],
            case_id=state["case_id"],
            health_snapshot=health_snapshot,
            escalation_outcome=outcome,
        )
        return {}

    return persistir_memoria
