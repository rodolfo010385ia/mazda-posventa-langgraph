"""Construcción y compilación del StateGraph del agente operativo Posventa."""

from __future__ import annotations

from pathlib import Path
from typing import Literal

from langchain_core.language_models.chat_models import BaseChatModel
from langchain_core.messages import AIMessage
from langchain_core.tools import BaseTool
from langgraph.checkpoint.base import BaseCheckpointSaver
from langgraph.graph import END, START, StateGraph
from langgraph.graph.state import CompiledStateGraph
from langgraph.managed import RemainingSteps
from langgraph.store.base import BaseStore

from src.agent.config.llm import build_chat_model
from src.agent.config.settings import AgentSettings
from src.agent.control.contracts import DeliveryMode, GuardrailConfig
from src.agent.graph.nodes import (
    build_input_guardrail_node,
    build_persist_memory_node,
    build_supervisor_node,
)
from src.agent.graph.state import MazdaAgentState
from src.agent.guardrails.policy import assert_sandboxed_tools
from src.agent.guardrails.tool_guard import GuardedToolNode
from src.agent.memory.sqlite_memory import SqliteLongTermStore
from src.agent.tools.catalog_rules import build_catalog_rules_tool
from src.agent.tools.external_ops import build_escalation_alert_tool, build_operational_api_tool
from src.agent.tools.fastapi_client import build_supervised_fastapi_action_tool
from src.agent.tools.health_rules import build_health_evaluation_tool
from src.agent.tools.mcp_postgres import build_mcp_postgres_query_tool
from src.agent.tools.notifications import build_dual_notification_tool


class _GraphState(MazdaAgentState):
    remaining_steps: RemainingSteps


def build_default_tools(
    settings: AgentSettings,
    store: BaseStore | None = None,
    *,
    delivery: DeliveryMode | None = None,
) -> list[BaseTool]:
    """Instancia las herramientas operativas y vincula la bitácora de notificaciones."""
    active_store = store if store is not None else SqliteLongTermStore(":memory:")
    return [
        build_mcp_postgres_query_tool(settings, timeout_seconds=15.0),
        build_operational_api_tool(settings),
        build_health_evaluation_tool(),
        build_catalog_rules_tool(),
        build_escalation_alert_tool(settings),
        build_supervised_fastapi_action_tool(settings),
        build_dual_notification_tool(settings, active_store, delivery=delivery),
    ]


def route_after_input_guardrail(
    state: MazdaAgentState,
) -> Literal["agente_supervisor", "__end__"]:
    """Corta la ejecución hacia END si el guardrail de entrada bloqueó el mensaje."""
    if state.get("guardrail_blocked"):
        return END
    return "agente_supervisor"


def route_after_supervisor(
    state: MazdaAgentState,
) -> Literal["guarded_tools", "persistir_memoria"]:
    """Enruta hacia ejecución controlada de herramientas o hacia cierre en memoria."""
    messages = state.get("messages", [])
    if messages and isinstance(messages[-1], AIMessage) and messages[-1].tool_calls:
        return "guarded_tools"
    return "persistir_memoria"


def _route_after_tools(state: _GraphState) -> Literal["agente_supervisor", "persistir_memoria"]:
    if state["remaining_steps"] <= 1:
        return "persistir_memoria"
    return "agente_supervisor"


def build_posventa_graph(
    *,
    settings: AgentSettings,
    store: BaseStore,
    checkpointer: BaseCheckpointSaver | None = None,
    model: BaseChatModel | None = None,
    tools: list[BaseTool] | None = None,
    guardrails_enabled: bool = True,
    guardrail_config: GuardrailConfig | None = None,
) -> CompiledStateGraph:
    """Compila el StateGraph con guardrails en código, memoria dual e interrupt() HITL."""
    cfg = guardrail_config if guardrail_config is not None else GuardrailConfig.from_legacy(guardrails_enabled)
    if not cfg.all_enabled and tools is None:
        raise ValueError("Desactivar guardrails requiere herramientas explícitas del arnés DEV.")
    active_tools = tools if tools is not None else build_default_tools(settings, store=store)
    if not cfg.all_enabled:
        assert_sandboxed_tools(active_tools)
    active_model = model if model is not None else build_chat_model(settings)

    workflow = StateGraph(_GraphState, input_schema=MazdaAgentState, output_schema=MazdaAgentState)
    workflow.add_node(
        "guardrail_entrada", build_input_guardrail_node(guardrails_enabled=cfg.input_guard)
    )
    workflow.add_node(
        "agente_supervisor",
        build_supervisor_node(
            model=active_model, tools=active_tools, store=store, guardrail_config=cfg
        ),
        input_schema=_GraphState,
    )
    workflow.add_node("guarded_tools", GuardedToolNode(active_tools, guardrail_config=cfg))
    workflow.add_node("persistir_memoria", build_persist_memory_node(store=store))

    workflow.add_edge(START, "guardrail_entrada")
    workflow.add_conditional_edges(
        "guardrail_entrada",
        route_after_input_guardrail,
        {
            "agente_supervisor": "agente_supervisor",
            END: END,
        },
    )
    workflow.add_conditional_edges(
        "agente_supervisor",
        route_after_supervisor,
        {
            "guarded_tools": "guarded_tools",
            "persistir_memoria": "persistir_memoria",
        },
    )
    workflow.add_conditional_edges("guarded_tools", _route_after_tools)
    workflow.add_edge("persistir_memoria", END)

    return workflow.compile(checkpointer=checkpointer, store=store)


def export_graph_mermaid(output_path: str | Path = "docs/architecture.mmd") -> Path:
    """Exporta la representación Mermaid del grafo compilado sin requerir API keys."""
    from langchain_core.language_models.fake_chat_models import FakeListChatModel
    from src.agent.memory.sqlite_memory import SqliteLongTermStore

    class _BindableStubModel(FakeListChatModel):
        def bind_tools(self, tools: object, **kwargs: object) -> _BindableStubModel:  # noqa: ARG002
            return self

    settings = AgentSettings()
    store = SqliteLongTermStore(":memory:")
    try:
        compiled = build_posventa_graph(
            settings=settings,
            store=store,
            checkpointer=None,
            model=_BindableStubModel(responses=["ok"]),
            tools=[],
        )
        mermaid_source = compiled.get_graph().draw_mermaid()
    finally:
        store.close()

    target = Path(output_path)
    target.parent.mkdir(parents=True, exist_ok=True)
    target.write_text(mermaid_source, encoding="utf-8")
    return target
