"""Ejecutor determinístico de herramientas, SQL de solo lectura y aprobación humana."""

import json
import re
from collections.abc import Mapping
from inspect import signature
from typing import Any, Literal

from langchain_core.messages import AIMessage, ToolMessage
from langchain_core.runnables import RunnableConfig
from langchain_core.tools import BaseTool
from langgraph.types import interrupt
from pydantic import ValidationError

from src.agent.control.contracts import GuardrailConfig
from src.agent.graph.state import MazdaAgentState
from src.agent.guardrails.input_guard import mask_pii, require_dev_for_bypass
from src.agent.guardrails.policy import assert_sandboxed_tools
from src.agent.tools.fastapi_client import redact_text, sanitize_payload
from src.agent.tools.health_rules import OCCUPANCY_CRITICAL_THRESHOLD, OCCUPANCY_UNDERUTILIZED_THRESHOLD

ALLOWED_TOOL_NAMES = frozenset(
    {
        "query",
        "consultar_estado_operativo_api",
        "evaluar_salud_taller",
        "evaluar_reglas_catalogo_mazda",
        "enviar_alerta_escalamiento",
        "registrar_accion_operativa_api",
        "notificar_contacto_sintetico",
    }
)
HITL_SENSITIVE_TOOLS = frozenset({
    "enviar_alerta_escalamiento", "registrar_accion_operativa_api", "notificar_contacto_sintetico",
})

_SQL_TOKEN = re.compile(
    r"""\s+|--[^\r\n]*|/\*|[eE]'|[uU]&(?=['"])|'(?:''|[^'\\])*'|"(?:""|[^"])*"|[\w$]+|."""
)
_SQL_COMMENT_MARKER = re.compile(r"/\*|\*/")
_SQL_FORBIDDEN = re.compile(
    r"(?:insert|update|delete|drop|alter|create|truncate|grant|revoke|copy|call|do|execute|"
    r"merge|into|set|lock|pg_(?:read|write|advisory|try_advisory|sleep|notify|cancel|terminate|"
    r"reload|rotate|logfile|stat_file|ls|logical|replication)[\w$]*|dblink[\w$]*|"
    r"lo_[\w$]*|set_config|nextval|setval|(?:query|cursor)_to_xml[\w$]*)"
)
_SQL_PII_TABLES = frozenset({"customers", "vehicles", "customer_email_confirmations", "pg_shadow", "pg_authid"})


def _sql_tokens(raw_sql: str) -> list[str] | None:
    """Separa comentarios anidados, literales e identificadores para validar la consulta."""
    tokens: list[str] = []
    offset = 0
    while offset < len(raw_sql):
        match = _SQL_TOKEN.match(raw_sql, offset)
        if match is None:
            return None
        token = match.group()
        offset = match.end()
        if token.isspace() or token.startswith("--"):
            continue
        if token == "/*":
            depth = 1
            for marker in _SQL_COMMENT_MARKER.finditer(raw_sql, offset):
                depth += 1 if marker.group() == "/*" else -1
                if depth == 0:
                    offset = marker.end()
                    break
            if depth:
                return None
            continue
        if token.lower() in {"'", '"', "\\", "e'", "u&"} or token.startswith("$"):
            # Las formas de cita con escapes requieren un analizador SQL completo.
            return None
        if token.startswith("'"):
            tokens.append("<literal>")
        elif token.startswith('"'):
            tokens.append(token[1:-1].replace('""', '"').lower())
        else:
            tokens.append(token.lower())
    return tokens


def validate_readonly_sql(raw_sql: str) -> tuple[bool, str | None]:
    """Filtra SELECT operativos antes de delegar al rol PostgreSQL de solo lectura."""
    tokens = _sql_tokens(raw_sql)
    if tokens is None:
        return False, "forbidden_sql_keyword_blocked"
    if not tokens:
        return False, "empty_sql_query"
    if tokens[-1] == ";":
        tokens.pop()
    if ";" in tokens:
        return False, "multiple_sql_statements_blocked"
    if not tokens or tokens[0] not in {"select", "with"}:
        return False, "non_select_sql_blocked"
    if any(_SQL_FORBIDDEN.fullmatch(token) for token in tokens) or re.search(
        r"\bfor (?:key )?share\b", " ".join(tokens)
    ):
        return False, "forbidden_sql_keyword_blocked"
    if "select" not in tokens:
        return False, "non_select_sql_blocked"
    if _SQL_PII_TABLES.intersection(tokens) or ("auth", ".") in zip(tokens, tokens[1:]):
        return False, "pii_table_access_blocked"
    return True, None


def _normalize_human_decision(resume_value: Any) -> Literal["approved", "rejected"]:
    """Normaliza una decisión explícita de Command(resume=...) y rechaza entradas inválidas."""
    raw = resume_value.get("decision") if isinstance(resume_value, dict) else resume_value
    if isinstance(raw, str) and raw.strip().lower() in {"approved", "approve", "si", "sí", "yes"}:
        return "approved"
    return "rejected"


def _review_metadata(resume_value: Any) -> dict[str, str]:
    if not isinstance(resume_value, dict):
        return {}

    review = {}
    reviewer_id = resume_value.get("reviewer_id")
    if isinstance(reviewer_id, str):
        review["reviewer_id"] = re.sub(r"[^a-zA-Z0-9._\[\]-]", "_", redact_text(reviewer_id.strip()))[:40]
    reviewer_note = resume_value.get("reviewer_note")
    if isinstance(reviewer_note, str):
        review["reviewer_note"] = redact_text(reviewer_note)[:500]
    return review


def _tool_message(call_id: str, name: str, payload: Any) -> ToolMessage:
    """Construye la respuesta de herramienta con el identificador del llamado original."""
    content = payload if isinstance(payload, str) else json.dumps(payload, ensure_ascii=False)
    return ToolMessage(tool_call_id=call_id, name=name, content=content)


def _invoke_tool(tool: BaseTool, args: dict[str, Any], config: RunnableConfig) -> Any:
    """Ejecuta la herramienta y enmascara resultados y errores antes de devolverlos al grafo."""
    try:
        invoke = tool.invoke
        try:
            signature(invoke).bind(args, config=config)
        except TypeError:
            # Algunos dobles anteriores solo aceptan los argumentos de la herramienta.
            return sanitize_payload(invoke(args))
        except ValueError:
            pass
        return sanitize_payload(invoke(args, config=config))
    except ValidationError as exc:
        return {"ok": False, "error": "pydantic_validation_error", "detail": redact_text(str(exc))[:400]}
    except Exception as exc:  # noqa: BLE001
        return {"ok": False, "error": "tool_execution_error", "detail": redact_text(str(exc))[:400]}


def _health_trigger_reasons(output: dict[str, Any], args: dict[str, Any]) -> list[str]:
    """Deriva los motivos de capacidad, distinguiendo subocupación y falta de slots."""
    occupancy = output.get("occupancy_pct")
    has_occupancy = isinstance(occupancy, (int, float))
    if has_occupancy and occupancy >= OCCUPANCY_CRITICAL_THRESHOLD:
        return ["saturation_gte_95"]

    reasons = [reason.casefold() for reason in output.get("reasons", [])]
    total_slots = output.get("total_slots", args.get("total_slots"))
    no_slots = total_slots == 0 or any("total_slots=0" in reason for reason in reasons)
    underutilized = (
        occupancy < OCCUPANCY_UNDERUTILIZED_THRESHOLD if has_occupancy
        else any("subutilización" in reason for reason in reasons)
    )
    if underutilized and not no_slots:
        return ["proactive_campaign_lt_50"]
    return []


def _catalog_trigger_reasons(output: dict[str, Any]) -> list[str]:
    """Traduce las banderas del catálogo a los motivos comunes del grafo."""
    return [
        reason for condition, reason in (
            (output.get("critical_safety_flag"), "critical_subsystem"),
            (output.get("exceeds_120m_limit"), "duration_gt_120"),
            ("bay_saturation_gte_95" in output.get("hitl_reasons", []), "saturation_gte_95"),
            (output.get("proactive_campaign_candidate"), "proactive_campaign_lt_50"),
        )
        if condition
    ]


class GuardedToolNode:
    """Nodo de LangGraph que valida herramientas y solicita aprobación de acciones externas."""

    def __init__(
        self,
        tools: list[BaseTool],
        *,
        guardrails_enabled: bool = True,
        guardrail_config: GuardrailConfig | None = None,
    ) -> None:
        cfg = guardrail_config if guardrail_config is not None else GuardrailConfig.from_legacy(guardrails_enabled)
        self._tool_guard_enabled = cfg.tool_guard
        require_dev_for_bypass(self._tool_guard_enabled)
        if not self._tool_guard_enabled:
            assert_sandboxed_tools(tools)
        self._tools_by_name = {tool.name: tool for tool in tools}

    def __call__(self, state: MazdaAgentState, config: RunnableConfig | None = None) -> dict[str, Any]:
        require_dev_for_bypass(self._tool_guard_enabled)
        if not self._tool_guard_enabled:
            assert_sandboxed_tools(tuple(self._tools_by_name.values()))
        messages = state.get("messages", [])
        if not messages or not isinstance(messages[-1], AIMessage) or not messages[-1].tool_calls:
            return {}

        tool_messages: dict[int, ToolMessage] = {}
        approved_calls: list[tuple[int, str, BaseTool, dict[str, Any], dict[str, str]]] = []
        health_snapshot = state.get("health_snapshot")
        catalog_snapshot = state.get("catalog_snapshot")
        hitl_trigger_reasons = dict.fromkeys(state.get("hitl_trigger_reasons", []))
        active_routine = state.get("active_routine", "auditoria")
        pending_escalation = state.get("pending_escalation")
        human_decision = state.get("human_decision")
        guardrail_reason = state.get("guardrail_reason")

        for index, call in enumerate(messages[-1].tool_calls):
            tool_name = call["name"]
            tool_args = call["args"]
            call_id = call.get("id") or f"call_{tool_name}_{index}"
            tool = self._tools_by_name.get(tool_name)

            if tool is None or (self._tool_guard_enabled and tool_name not in ALLOWED_TOOL_NAMES):
                safe_tool_name = mask_pii(tool_name)[0] or "unknown"
                guardrail_reason = (
                    f"tool_not_in_allowlist:{safe_tool_name}"
                    if self._tool_guard_enabled else f"tool_not_registered:{safe_tool_name}"
                )
                tool_messages[index] = _tool_message(call_id, safe_tool_name, {
                    "ok": False,
                    "blocked_by_guardrail": self._tool_guard_enabled,
                    "reason": guardrail_reason,
                    "detail": "Herramienta no disponible para ejecución.",
                })
                continue

            if self._tool_guard_enabled and tool_name == "query":
                is_valid, sql_reason = validate_readonly_sql(str(tool_args.get("sql", "")))
                if not is_valid:
                    guardrail_reason = sql_reason
                    tool_messages[index] = _tool_message(call_id, tool_name, {
                        "ok": False,
                        "blocked_by_guardrail": True,
                        "reason": sql_reason,
                        "detail": "Solo se permiten consultas SELECT operativas sin acceso a PII.",
                    })
                    continue

            if self._tool_guard_enabled and tool_name in HITL_SENSITIVE_TOOLS:
                sanitized_args = sanitize_payload(tool_args)
                payload = {
                    "action_required": "human_approval",
                    "tool": tool_name,
                    "dealer_code": mask_pii(state["dealer_code"])[0],
                    "case_id": mask_pii(state["case_id"])[0],
                    "proposed_args": sanitized_args,
                    "hitl_trigger_reasons": list(hitl_trigger_reasons),
                    "allowed_decisions": ["approved", "rejected"],
                }
                preview_fn = (tool.metadata or {}).get("hitl_preview")
                preview_hash = None
                if callable(preview_fn):
                    try:
                        preview = preview_fn(sanitized_args)
                    except ValidationError as exc:
                        tool_messages[index] = _tool_message(call_id, tool_name, {
                            "ok": False, "blocked_by_guardrail": True, "error": "pydantic_validation_error",
                            "detail": redact_text(str(exc))[:400],
                        })
                        continue
                    preview = preview.model_dump(mode="json") if hasattr(preview, "model_dump") else preview
                    payload["preview"] = preview
                    if isinstance(preview, Mapping):
                        preview_hash = preview.get("preview_sha256")

                resume_value = interrupt(payload)
                decision = _normalize_human_decision(resume_value)
                review = _review_metadata(resume_value)
                submitted_hash = resume_value.get("preview_sha256") if isinstance(resume_value, dict) else None
                rejection = {}
                if isinstance(preview_hash, str):
                    if submitted_hash is not None and submitted_hash != preview_hash:
                        decision = "rejected"
                        rejection["rejection_reason"] = "preview_mismatch"
                    elif submitted_hash == preview_hash:
                        review["preview_sha256"] = preview_hash
                if tool_name == "notificar_contacto_sintetico" and decision == "approved" and "preview_sha256" not in review:
                    decision = "rejected"
                    rejection["rejection_reason"] = "preview_hash_required"

                human_decision = decision
                pending_escalation = None

                if decision == "approved":
                    approved_calls.append((index, call_id, tool, sanitized_args, review))
                else:
                    tool_messages[index] = _tool_message(call_id, tool_name, {
                        "dispatched": False,
                        "accepted": False,
                        "human_decision": "rejected",
                        "detail": "El supervisor humano rechazó la acción externa.",
                        **review,
                        **rejection,
                    })
                continue

            output = _invoke_tool(tool, tool_args, config or {})
            tool_messages[index] = _tool_message(call_id, tool_name, output)
            if not isinstance(output, dict) or output.get("ok") is False:
                continue
            if tool_name == "evaluar_salud_taller":
                health_snapshot = output
                reasons = _health_trigger_reasons(output, tool_args)
                hitl_trigger_reasons.update(dict.fromkeys(reasons))
                if reasons or output.get("requires_escalation"):
                    active_routine = "escalamiento"
            elif tool_name == "evaluar_reglas_catalogo_mazda":
                catalog_snapshot = output
                reasons = _catalog_trigger_reasons(output)
                hitl_trigger_reasons.update(dict.fromkeys(reasons))
                if reasons or output.get("requires_human_approval"):
                    active_routine = "escalamiento"

        # LangGraph reinicia el nodo al reanudarlo. Despachar después de todas las pausas
        # evita repetir una acción aprobada si otra llamada del mismo lote requiere revisión.
        for index, call_id, tool, sanitized_args, review in approved_calls:
            tool_config: RunnableConfig = {
                **(config or {}),
                "configurable": {
                    **((config or {}).get("configurable", {})),
                    "tool_call_id": call_id,
                    "approved_sha256": review.get("preview_sha256"),
                },
            }
            output = _invoke_tool(tool, sanitized_args, tool_config)
            if review and isinstance(output, dict):
                output["_hitl_review"] = review
            tool_messages[index] = _tool_message(call_id, tool.name, output)

        return {
            "messages": [tool_messages[index] for index in sorted(tool_messages)],
            "health_snapshot": health_snapshot,
            "catalog_snapshot": catalog_snapshot,
            "hitl_trigger_reasons": list(hitl_trigger_reasons),
            "active_routine": active_routine,
            "pending_escalation": pending_escalation,
            "human_decision": human_decision,
            "guardrail_reason": guardrail_reason,
        }
