"""Nodos principales del grafo de supervisión operativa Posventa."""

from __future__ import annotations

import json
import re
from typing import Any, Callable
from uuid import uuid4

from langchain_core.language_models.chat_models import BaseChatModel
from langchain_core.messages import AIMessage, HumanMessage, SystemMessage, ToolMessage
from langchain_core.runnables import RunnableConfig
from langchain_core.tools import BaseTool
from langgraph.store.base import BaseStore
from pydantic import ValidationError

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
from src.agent.tools.health_rules import OCCUPANCY_CRITICAL_THRESHOLD, SLA_WAIT_LIMIT_MINUTES
from src.agent.tools.schemas import WorkshopHealthInput


_REST_STATUS = "consultar_estado_operativo_api"
_HEALTH = "evaluar_salud_taller"
_ALERT = "enviar_alerta_escalamiento"
_REGISTER = "registrar_accion_operativa_api"
_CAMPAIGN = re.compile(r"\b(?:prepar\w*|propon\w*|propos\w*)\b.{0,40}\b(?:campa[nñ]a|campaign)\b", re.I)
_REGISTRATION = re.compile(r"\b(?:registrar|registro)\s+(?:de\s+)?(?:la\s+|una\s+)?(?:contingencia|saturaci[oó]n|escalamiento)\b", re.I)


def _tool_payload(message: ToolMessage) -> Any:
    try:
        return json.loads(message.text)
    except ValueError:
        return None


def _verified_health_args(state: MazdaAgentState, results: list[ToolMessage]) -> dict[str, Any] | None:
    """Reutiliza agregados de capacidad completos y coherentes del turno actual."""
    dealer = state["dealer_code"]
    fields = ("total_slots", "occupied_slots", "max_wait_minutes")
    aggregates = set()
    api_reachable = None
    for message in results:
        payload = _tool_payload(message)
        if message.name == _REST_STATUS and isinstance(payload, dict):
            reachable = payload.get("api_reachable")
            if isinstance(reachable, bool):
                api_reachable = reachable
        if message.name != "query" or not isinstance(payload, list):
            continue
        for row in payload:
            if not isinstance(row, dict) or row.get("dealer_code") != dealer:
                continue
            values = tuple(row.get(field) for field in fields)
            if all(type(value) is int for value in values):
                findings = row.get("critical_findings_count", 0)
                if type(findings) is int:
                    aggregates.add((*values, findings))
    if len(aggregates) != 1:
        return None
    try:
        values = dict(zip((*fields, "critical_findings_count"), aggregates.pop(), strict=True))
        args = WorkshopHealthInput(dealer_code=dealer, **values)
    except ValidationError:
        return None
    if api_reachable is not None:
        args.api_reachable = api_reachable
    return args.model_dump()


def _supervised_action(state: MazdaAgentState, scope: str | None) -> tuple[str, dict[str, Any]] | None:
    reasons = state.get("hitl_trigger_reasons", [])
    health = state.get("health_snapshot") or {}
    catalog = state.get("catalog_snapshot") or {}
    dealer = state["dealer_code"]
    occupancy = health.get("occupancy_pct")
    if scope == "campaign" and "proactive_campaign_lt_50" in reasons and isinstance(occupancy, (int, float)):
        return _REGISTER, {
            "dealer_code": dealer, "case_id": state["case_id"],
            "action_type": "proactive_suboccupancy_campaign",
            "summary": f"Ocupación de {occupancy:g} % en {dealer}.",
            "recommended_action": "Revisar la propuesta de campaña preventiva con coordinación Posventa.",
        }
    if "saturation_gte_95" in reasons and isinstance(occupancy, (int, float)) and occupancy >= OCCUPANCY_CRITICAL_THRESHOLD:
        summary = f"Ocupación crítica de {occupancy:g} % en {dealer}."
        recommended = "Revisar la capacidad y la redistribución de bahías con coordinación Posventa."
        if scope == "registration":
            return _REGISTER, {
                "dealer_code": dealer, "case_id": state["case_id"], "action_type": "operational_escalation",
                "summary": summary, "recommended_action": recommended,
            }
        return _ALERT, {
            "dealer_code": dealer, "title": "Saturación crítica de bahías", "severity": "critica",
            "summary": summary, "recommended_action": recommended,
        }
    if "critical_subsystem" in reasons and catalog.get("critical_safety_flag"):
        return _ALERT, {
            "dealer_code": dealer, "title": "Revisión presencial de seguridad", "severity": "alta",
            "summary": f"El servicio {catalog['service_code']} requiere revisión de un subsistema crítico.",
            "recommended_action": "Solicitar inspección presencial a personal técnico autorizado.",
        }
    return None


def _close_response(state: MazdaAgentState) -> AIMessage:
    if state.get("human_decision") == "rejected":
        message = "La acción externa no se ejecutó porque el supervisor humano la rechazó."
    elif state.get("human_decision") == "approved":
        message = "La acción fue aprobada. El resultado de la herramienta quedó registrado."
    elif (state.get("health_snapshot") or {}).get("api_reachable") is False:
        message = "El servicio REST está degradado. Se registran los indicadores operativos disponibles."
    else:
        message = "Se registran los indicadores operativos disponibles para revisión."
    return AIMessage(content=message)


def _apply_operational_policy(
    state: MazdaAgentState, response: AIMessage, turn: list[Any], scope: str | None,
    available_tools: set[str],
) -> AIMessage:
    """Acota las lecturas y encamina las propuestas confirmadas por las reglas operativas."""
    calls = response.tool_calls
    results = [message for message in turn if isinstance(message, ToolMessage)]
    health = state.get("health_snapshot") or {}
    completed_action = any(message.name in HITL_SENSITIVE_TOOLS for message in results)
    if state.get("human_decision") in {"approved", "rejected"} and completed_action:
        return _close_response(state) if calls else response

    only_rest_failed = (
        health.get("api_reachable") is False
        and not state.get("hitl_trigger_reasons")
        and health.get("critical_findings_count") == 0
        and health.get("max_wait_minutes", 0) <= SLA_WAIT_LIMIT_MINUTES
    )
    scoped_reads = [call for call in calls if scope is None or call["name"] != _REST_STATUS]
    if only_rest_failed:
        scoped_reads = [call for call in scoped_reads if call["name"] not in {_ALERT, _REGISTER}]
        if not scoped_reads:
            return _close_response(state)

    action = _supervised_action(state, scope) if not completed_action else None
    if action and action[0] in available_tools:
        # Una solicitud explícita de registro tiene precedencia sobre una alerta genérica.
        # En un escalamiento abierto se conserva un lote supervisado compatible con el motivo.
        name, args = action
        proposed = {call["name"] for call in scoped_reads}
        if scope is None and name in proposed:
            scoped_reads = [call for call in scoped_reads if call["name"] in HITL_SENSITIVE_TOOLS]
        else:
            scoped_reads = [{"name": name, "id": str(uuid4()), "args": args}]
    elif not health and _HEALTH in available_tools and results:
        names = {call["name"] for call in scoped_reads}
        if names <= {"query", _HEALTH}:
            verified = _verified_health_args(state, results)
            if verified and (not any(call["name"] == _HEALTH for call in scoped_reads) or names == {"query", _HEALTH}):
                scoped_reads = [{"name": _HEALTH, "id": str(uuid4()), "args": verified}]

    if scoped_reads == calls:
        return response
    if not scoped_reads:
        return AIMessage(content=response.text or _close_response(state).text)
    return AIMessage(content=response.text, tool_calls=scoped_reads)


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
    available_tools = {tool.name for tool in tools}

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
        turn_start = max(
            (i for i, message in enumerate(messages) if isinstance(message, HumanMessage)), default=0,
        )
        turn = messages[turn_start:]
        request = turn[0].text if isinstance(turn[0], HumanMessage) else ""
        scope = "campaign" if _CAMPAIGN.search(request) else "registration" if _REGISTRATION.search(request) else None
        if scope:
            sys_prompt += (
                "\nEn esta solicitud centrada en capacidad, usa una lectura agregada mediante query y "
                "calcula la salud con esos datos. Omite GET de salud REST fuera del alcance. "
                "La acción solicitada es un único registro supervisado, si el indicador lo justifica."
            )
        sys_prompt += (
            "\nAgrupa las lecturas independientes en el mismo lote. Usa los resultados completos del "
            "turno para calcular salud sin repetir lecturas. Tras resolver la aprobación, concluye."
        )
        conversation = [SystemMessage(content=sys_prompt), *messages]
        response = bound_model.invoke(conversation)

        if isinstance(response, AIMessage) and guardrail_config.tool_guard:
            response = _apply_operational_policy(state, response, turn, scope, available_tools)
        if isinstance(response, AIMessage) and response.tool_calls:
            remaining = state.get("remaining_steps", 8)
            # Una pausa real abre otro presupuesto al reanudar. Si el nodo no pausa,
            # el grafo usa el último paso disponible directamente para persistir.
            pauses_for_approval = guardrail_config.tool_guard and all(
                call["name"] in HITL_SENSITIVE_TOOLS for call in response.tool_calls
            )
            if remaining < (2 if pauses_for_approval else 3):
                response = _close_response(state)

        if isinstance(response, AIMessage):
            text = response.text
            clean_text = text
            if not response.tool_calls:
                clean_text, _ = inspect_agent_output(
                    text,
                    human_decision=state.get("human_decision"),
                    enabled=guardrail_config.output_guard,
                )
            elif text and guardrail_config.output_guard:
                clean_text, _ = mask_pii(text)
            if clean_text != text:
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
        messages = state.get("messages", [])
        return {"messages": [_close_response(state)]} if messages and isinstance(messages[-1], ToolMessage) else {}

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
