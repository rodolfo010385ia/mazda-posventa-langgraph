"""Derivación de estado, línea de tiempo y bandeja HITL a partir del checkpointer y del store."""

from __future__ import annotations

import json
from collections.abc import Iterable, Mapping
from datetime import UTC, datetime
from typing import Any

from langchain_core.messages import AIMessage, HumanMessage, ToolMessage
from langchain_core.runnables import RunnableConfig
from langgraph.store.base import BaseStore
from pydantic import ValidationError

from src.agent.control.contracts import (
    PendingInterrupt,
    RenderedNotification,
    ThreadStatus,
    TimelineEvent,
)
from src.agent.memory.sqlite_memory import load_recent_hitl_decisions
from src.agent.tools.fastapi_client import redact_text, sanitize_payload

_DEGRADED_ERRORS = frozenset({
    "service_unavailable", "tool_execution_error", "mcp_query_timeout", "mcp_connection_or_query_error", "timeout",
})


def parse_datetime(value: Any) -> datetime | None:
    if isinstance(value, datetime):
        return value if value.tzinfo else value.replace(tzinfo=UTC)
    if not value:
        return None
    try:
        parsed = datetime.fromisoformat(str(value).replace("Z", "+00:00"))
    except ValueError:
        return None
    return parsed if parsed.tzinfo else parsed.replace(tzinfo=UTC)


def lease_is_active(run_record: Mapping[str, Any] | None, now: datetime | None = None) -> bool:
    if not run_record or run_record.get("status") != "running":
        return False
    expires = parse_datetime(run_record.get("lease_expires_at"))
    return expires is not None and expires > (now or datetime.now(UTC))


def tool_output(message: ToolMessage) -> Any:
    content = message.content
    if isinstance(content, str):
        try:
            return json.loads(content)
        except ValueError:
            return content
    return content


def is_degraded_output(output: Any) -> bool:
    if not isinstance(output, Mapping):
        return False
    return bool(
        output.get("error") in _DEGRADED_ERRORS
        or output.get("http_status") == 503
        or output.get("api_reachable") is False
        or output.get("degraded") is True
    )


def snapshot_interrupts(snapshot: Any) -> list[Any]:
    if snapshot is None:
        return []
    return [item for task in (getattr(snapshot, "tasks", None) or ()) for item in (getattr(task, "interrupts", None) or ())]


def derive_thread_status(snapshot: Any, run_record: Mapping[str, Any] | None) -> ThreadStatus:
    """Prioridad: running (lease vigente) > awaiting_human > failed > guardrail_blocked > degraded > completed."""
    if lease_is_active(run_record):
        return "running"
    if snapshot_interrupts(snapshot):
        return "awaiting_human"
    if run_record and run_record.get("status") == "failed":
        return "failed"
    values = getattr(snapshot, "values", None) or {}
    if values.get("guardrail_blocked"):
        return "guardrail_blocked"
    if any(
        isinstance(message, ToolMessage) and is_degraded_output(tool_output(message))
        for message in values.get("messages", [])
    ):
        return "degraded"
    if snapshot is not None and getattr(snapshot, "next", ()) and not snapshot_interrupts(snapshot):
        # Checkpoint a medio camino sin pausa humana: la corrida se interrumpió por un fallo.
        return "failed"
    return "completed"


def last_ai_text(messages: Iterable[Any]) -> str:
    for message in reversed(list(messages)):
        if isinstance(message, AIMessage) and message.content and not message.tool_calls:
            return message.content if isinstance(message.content, str) else str(message.content)
    return ""


def pending_interrupts(snapshot: Any, *, thread_id: str) -> list[PendingInterrupt]:
    """Convierte las pausas ``interrupt()`` vigentes en elementos sanitizados de la bandeja."""
    values = getattr(snapshot, "values", None) or {}
    items: list[PendingInterrupt] = []
    for item in snapshot_interrupts(snapshot):
        value = sanitize_payload(item.value) if isinstance(item.value, Mapping) else {"value": redact_text(str(item.value))}
        preview = None
        if isinstance(value.get("preview"), Mapping):
            try:
                preview = RenderedNotification.model_validate(value["preview"])
            except ValidationError:
                preview = None
        items.append(PendingInterrupt(
            thread_id=thread_id,
            interrupt_id=str(getattr(item, "id", "")) or "interrupt-sin-id",
            case_id=str(value.get("case_id") or values.get("case_id") or "desconocido"),
            dealer_code=str(values.get("dealer_code") or value.get("dealer_code") or "SYN-064"),
            tool_name=str(value.get("tool") or "desconocida"),
            hitl_trigger_reasons=[str(reason) for reason in value.get("hitl_trigger_reasons", [])],
            preview=preview,
            payload=value,
        ))
    return items


class _TimelineBuilder:
    def __init__(self, thread_id: str) -> None:
        self.thread_id = thread_id
        self.events: list[TimelineEvent] = []

    def add(self, kind: str, at: datetime, *, step: int | None = None, checkpoint_id: str | None = None,
            node: str | None = None, tool_name: str | None = None, severity: str = "info",
            payload: Mapping[str, Any] | None = None) -> None:
        self.events.append(TimelineEvent(
            thread_id=self.thread_id, seq=len(self.events), at=at, step=step, checkpoint_id=checkpoint_id,
            kind=kind, node=node, tool_name=tool_name, severity=severity,
            payload=sanitize_payload(dict(payload or {})),
        ))


def _review_sources(store: BaseStore | None, values: Mapping[str, Any], thread_id: str,
                    run_record: Mapping[str, Any] | None) -> list[dict[str, Any]]:
    reviews = [dict(item) for item in (run_record or {}).get("decisions", [])]
    if store is not None and values.get("dealer_code"):
        audits = [
            item for item in load_recent_hitl_decisions(store, str(values["dealer_code"]), limit=50)
            if item.get("thread_id") == thread_id
        ]
        reviews.extend(reversed(audits))
    return reviews


def build_timeline(graph: Any, config: RunnableConfig, store: BaseStore | None = None, *,
                   run_record: Mapping[str, Any] | None = None) -> list[TimelineEvent]:
    """Reconstruye cronológicamente el hilo a partir de ``get_state_history`` (fuente de verdad)."""
    thread_id = str(config.get("configurable", {}).get("thread_id"))
    builder = _TimelineBuilder(thread_id)
    history = list(graph.get_state_history(config))
    history.reverse()
    seen_messages: set[str] = set()
    seen_interrupts: set[str] = set()
    tool_names: dict[str, str] = {}
    blocked = False
    final_values: Mapping[str, Any] = history[-1].values if history else {}
    reviews = _review_sources(store, final_values, thread_id, run_record)

    for snapshot in history:
        at = parse_datetime(getattr(snapshot, "created_at", None)) or datetime.now(UTC)
        metadata = getattr(snapshot, "metadata", None) or {}
        step = metadata.get("step")
        checkpoint_id = (snapshot.config or {}).get("configurable", {}).get("checkpoint_id")
        values = snapshot.values or {}
        common = {"step": step, "checkpoint_id": checkpoint_id}

        for index, message in enumerate(values.get("messages", [])):
            key = message.id or f"{type(message).__name__}-{index}"
            if key in seen_messages:
                continue
            seen_messages.add(key)
            if isinstance(message, HumanMessage):
                builder.add("run_started", at, **common, payload={
                    "message": str(message.content), "mode": values.get("mode"), "case_id": values.get("case_id"),
                    "dealer_code": values.get("dealer_code"),
                })
            elif isinstance(message, AIMessage) and message.tool_calls:
                for call in message.tool_calls:
                    tool_names[call.get("id") or ""] = call["name"]
                    builder.add("tool_called", at, **common, node="agente_supervisor", tool_name=call["name"],
                                payload={"args": call.get("args", {}), "tool_call_id": call.get("id")})
            elif isinstance(message, AIMessage):
                builder.add("conclusion", at, **common, node="agente_supervisor",
                            payload={"text": str(message.content)})
            elif isinstance(message, ToolMessage):
                name = message.name or tool_names.get(message.tool_call_id, "desconocida")
                output = tool_output(message)
                degraded = is_degraded_output(output)
                builder.add("tool_result", at, **common, node="guarded_tools", tool_name=name,
                            severity="warn" if degraded else "info",
                            payload={"output": output if isinstance(output, Mapping) else {"value": output}})
                if not isinstance(output, Mapping):
                    continue
                if output.get("blocked_by_guardrail"):
                    builder.add("guardrail_triggered", at, **common, node="guarded_tools", tool_name=name,
                                severity="block", payload={"reason": output.get("reason"), "layer": "tool"})
                review = output.get("_hitl_review") if isinstance(output.get("_hitl_review"), Mapping) else {}
                if output.get("human_decision") or review:
                    decision = output.get("human_decision") or "approved"
                    enriched = next((item for item in reviews if item.get("decision") == decision), {})
                    if enriched in reviews:
                        reviews.remove(enriched)
                    builder.add("human_decision", at, **common, node="guarded_tools", tool_name=name,
                                severity="warn" if decision == "rejected" else "info", payload={
                                    "decision": decision,
                                    "reviewer_id": review.get("reviewer_id") or output.get("reviewer_id") or enriched.get("reviewer_id"),
                                    "reviewer_note": review.get("reviewer_note") or output.get("reviewer_note") or enriched.get("reviewer_note"),
                                    "rejection_reason": output.get("rejection_reason"),
                                })
                if output.get("receipts") or output.get("dispatched") is True or output.get("accepted") is True:
                    builder.add("notification_receipt", at, **common, node="guarded_tools", tool_name=name, payload={
                        "receipts": output.get("receipts", []), "delivery": output.get("delivery"),
                        "channel": output.get("channel"), "dispatched": output.get("dispatched", output.get("accepted")),
                    })

        if values.get("guardrail_blocked") and not blocked:
            blocked = True
            builder.add("guardrail_triggered", at, **common, node="guardrail_entrada", severity="block",
                        payload={"reason": values.get("guardrail_reason"), "layer": "input"})

        for item in snapshot_interrupts(snapshot):
            interrupt_id = str(getattr(item, "id", ""))
            if interrupt_id in seen_interrupts:
                continue
            seen_interrupts.add(interrupt_id)
            value = item.value if isinstance(item.value, Mapping) else {"value": str(item.value)}
            builder.add("hitl_requested", at, **common, node="guarded_tools", tool_name=value.get("tool"),
                        severity="warn", payload={
                            "interrupt_id": interrupt_id, "reasons": value.get("hitl_trigger_reasons", []),
                            "proposed_args": value.get("proposed_args", {}), "preview": value.get("preview"),
                        })

        for node in getattr(snapshot, "next", ()) or ():
            builder.add("node_visited", at, **common, node=node, payload={"source": metadata.get("source")})

    if run_record and run_record.get("status") == "failed":
        builder.add("run_failed", parse_datetime(run_record.get("updated_at")) or datetime.now(UTC),
                    severity="block", payload={"error": run_record.get("error")})
    return builder.events


def discover_cli_threads(checkpointer: Any, known: Iterable[str] = ()) -> list[str]:
    """Hilos creados fuera del panel (por ejemplo ``main.py``), en orden de aparición."""
    known_set = set(known)
    found: list[str] = []
    for checkpoint in checkpointer.list(None):
        thread_id = checkpoint.config.get("configurable", {}).get("thread_id")
        if thread_id and thread_id not in known_set and thread_id not in found:
            found.append(str(thread_id))
    return found
