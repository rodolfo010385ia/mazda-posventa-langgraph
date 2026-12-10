"""Ejecutor determinístico de herramientas: allowlist, guardia SQL SELECT e interrupt() HITL."""

from __future__ import annotations

import json
import re
from typing import Any, Literal

from langchain_core.messages import AIMessage, ToolMessage
from langchain_core.tools import BaseTool
from langgraph.types import interrupt
from pydantic import ValidationError

from src.agent.graph.state import MazdaAgentState
from src.agent.guardrails.input_guard import mask_pii

ALLOWED_TOOL_NAMES = frozenset(
    {
        "query",
        "consultar_estado_operativo_api",
        "evaluar_salud_taller",
        "enviar_alerta_escalamiento",
    }
)
HITL_SENSITIVE_TOOLS = frozenset({"enviar_alerta_escalamiento"})

_SQL_LINE_COMMENT = re.compile(r"--[^\r\n]*")
_SQL_BLOCK_COMMENT = re.compile(r"/\*.*?\*/", re.DOTALL)
_FORBIDDEN_SQL_KEYWORDS = re.compile(
    r"\b(?:INSERT|UPDATE|DELETE|DROP|ALTER|CREATE|TRUNCATE|GRANT|REVOKE|COPY|CALL|DO|"
    r"EXECUTE|SET\s+ROLE|PG_READ_FILE|PG_SLEEP|DBLINK)\b",
    re.IGNORECASE,
)
_FORBIDDEN_PII_IDENTIFIERS = re.compile(
    r"\b(?:customers|vehicles|customer_email_confirmations|pg_shadow|pg_authid)\b|\bauth\.",
    re.IGNORECASE,
)


def validate_readonly_sql(raw_sql: str) -> tuple[bool, str | None]:
    """Verifica en código que una sentencia SQL sea exclusivamente SELECT y sin acceso a PII."""
    cleaned = _SQL_BLOCK_COMMENT.sub(" ", raw_sql)
    cleaned = _SQL_LINE_COMMENT.sub(" ", cleaned).strip()
    if not cleaned:
        return False, "empty_sql_query"

    without_trailing_semicolon = cleaned[:-1].strip() if cleaned.endswith(";") else cleaned
    if ";" in without_trailing_semicolon:
        return False, "multiple_sql_statements_blocked"

    upper_head = without_trailing_semicolon.lstrip().upper()
    if not (upper_head.startswith("SELECT ") or upper_head.startswith("WITH ")):
        return False, "non_select_sql_blocked"

    if _FORBIDDEN_SQL_KEYWORDS.search(without_trailing_semicolon):
        return False, "forbidden_sql_keyword_blocked"

    if _FORBIDDEN_PII_IDENTIFIERS.search(without_trailing_semicolon):
        return False, "pii_table_access_blocked"

    return True, None


def _normalize_human_decision(resume_value: Any) -> Literal["approved", "rejected"]:
    """Normaliza la respuesta recibida desde Command(resume=...) tras interrupt()."""
    if isinstance(resume_value, dict):
        raw = str(resume_value.get("decision", "")).strip().lower()
    else:
        raw = str(resume_value or "").strip().lower()

    if raw in {"approved", "approve", "si", "sí", "yes", "true"}:
        return "approved"
    return "rejected"


class GuardedToolNode:
    """Nodo de ejecución controlada de herramientas para LangGraph."""

    def __init__(self, tools: list[BaseTool]) -> None:
        self._tools_by_name: dict[str, BaseTool] = {tool.name: tool for tool in tools}

    def __call__(self, state: MazdaAgentState) -> dict[str, Any]:
        last_message = state["messages"][-1]
        if not isinstance(last_message, AIMessage) or not last_message.tool_calls:
            return {}

        tool_messages: list[ToolMessage] = []
        health_snapshot = state.get("health_snapshot")
        active_routine = state.get("active_routine", "auditoria")
        pending_escalation = state.get("pending_escalation")
        human_decision = state.get("human_decision")
        guardrail_reason = state.get("guardrail_reason")

        for call in last_message.tool_calls:
            tool_name = call.get("name", "")
            tool_args = call.get("args", {}) or {}
            call_id = call.get("id", f"call_{tool_name}")

            if tool_name not in ALLOWED_TOOL_NAMES or tool_name not in self._tools_by_name:
                guardrail_reason = f"tool_not_in_allowlist:{tool_name}"
                tool_messages.append(
                    ToolMessage(
                        tool_call_id=call_id,
                        name=tool_name or "unknown",
                        content=json.dumps(
                            {
                                "ok": False,
                                "blocked_by_guardrail": True,
                                "reason": guardrail_reason,
                                "detail": "Herramienta fuera de la lista blanca permitida.",
                            },
                            ensure_ascii=False,
                        ),
                    )
                )
                continue

            if tool_name == "query":
                sql_text = str(tool_args.get("sql", ""))
                is_valid_sql, sql_reason = validate_readonly_sql(sql_text)
                if not is_valid_sql:
                    guardrail_reason = sql_reason
                    tool_messages.append(
                        ToolMessage(
                            tool_call_id=call_id,
                            name=tool_name,
                            content=json.dumps(
                                {
                                    "ok": False,
                                    "blocked_by_guardrail": True,
                                    "reason": sql_reason,
                                    "detail": (
                                        "Consulta SQL rechazada por política de seguridad: "
                                        "solo se permiten sentencias SELECT simples sobre tablas operativas sin PII."
                                    ),
                                },
                                ensure_ascii=False,
                            ),
                        )
                    )
                    continue

            tool = self._tools_by_name[tool_name]

            if tool_name in HITL_SENSITIVE_TOOLS:
                sanitized_preview = {
                    k: (mask_pii(v)[0] if isinstance(v, str) else v)
                    for k, v in tool_args.items()
                }
                pending_escalation = sanitized_preview
                resume_payload = interrupt(
                    {
                        "action_required": "human_approval",
                        "tool": tool_name,
                        "dealer_code": state["dealer_code"],
                        "case_id": state["case_id"],
                        "proposed_args": sanitized_preview,
                        "allowed_decisions": ["approved", "rejected"],
                    }
                )
                decision = _normalize_human_decision(resume_payload)
                human_decision = decision
                pending_escalation = None

                if decision != "approved":
                    tool_messages.append(
                        ToolMessage(
                            tool_call_id=call_id,
                            name=tool_name,
                            content=json.dumps(
                                {
                                    "dispatched": False,
                                    "human_decision": "rejected",
                                    "detail": "El supervisor humano rechazó el envío de la alerta externa.",
                                },
                                ensure_ascii=False,
                            ),
                        )
                    )
                    continue

            try:
                raw_output = tool.invoke(tool_args)
            except ValidationError as exc:
                tool_messages.append(
                    ToolMessage(
                        tool_call_id=call_id,
                        name=tool_name,
                        content=json.dumps(
                            {
                                "ok": False,
                                "error": "pydantic_validation_error",
                                "detail": str(exc)[:400],
                            },
                            ensure_ascii=False,
                        ),
                    )
                )
                continue
            except Exception as exc:  # noqa: BLE001
                safe_err, _ = mask_pii(str(exc))
                tool_messages.append(
                    ToolMessage(
                        tool_call_id=call_id,
                        name=tool_name,
                        content=json.dumps(
                            {
                                "ok": False,
                                "error": "tool_execution_error",
                                "detail": safe_err[:400],
                            },
                            ensure_ascii=False,
                        ),
                    )
                )
                continue

            if tool_name == "evaluar_salud_taller" and isinstance(raw_output, dict):
                health_snapshot = raw_output
                if raw_output.get("requires_escalation"):
                    active_routine = "escalamiento"

            serialized = (
                raw_output
                if isinstance(raw_output, str)
                else json.dumps(raw_output, ensure_ascii=False)
            )
            masked_output, _ = mask_pii(serialized)
            tool_messages.append(
                ToolMessage(
                    tool_call_id=call_id,
                    name=tool_name,
                    content=masked_output,
                )
            )

        return {
            "messages": tool_messages,
            "health_snapshot": health_snapshot,
            "active_routine": active_routine,
            "pending_escalation": pending_escalation,
            "human_decision": human_decision,
            "guardrail_reason": guardrail_reason,
        }
