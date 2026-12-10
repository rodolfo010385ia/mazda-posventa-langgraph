"""Esquema mínimo de estado del grafo de supervisión operativa Posventa."""

# Evaluar NotRequired al definir el TypedDict para identificar sus claves opcionales.
from typing import Annotated, Any, Literal, NotRequired, TypedDict

from langchain_core.messages import AnyMessage
from langgraph.graph.message import add_messages


class MazdaAgentState(TypedDict):
    """Estado compartido entre nodos del StateGraph."""

    messages: Annotated[list[AnyMessage], add_messages]
    mode: Literal["chat", "tick"]
    dealer_code: str
    case_id: str
    active_routine: Literal["auditoria", "escalamiento"]
    health_snapshot: dict[str, Any] | None
    pending_escalation: dict[str, Any] | None
    human_decision: Literal["approved", "rejected"] | None
    guardrail_blocked: bool
    guardrail_reason: str | None
    catalog_snapshot: NotRequired[dict[str, Any] | None]
    hitl_trigger_reasons: NotRequired[list[str]]
    prompt_version: NotRequired[str]
