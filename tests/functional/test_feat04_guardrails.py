"""Pruebas funcionales de las herramientas y las pausas HITL en un grafo local."""

from __future__ import annotations

import json
from typing import Any

import httpx
import pytest
from langchain_core.messages import AIMessage, ToolCall, ToolMessage
from langchain_core.tools import BaseTool, StructuredTool
from langgraph.checkpoint.memory import InMemorySaver
from langgraph.graph import END, START, StateGraph
from langgraph.graph.state import CompiledStateGraph
from langgraph.types import Command

from src.agent.config.settings import AgentSettings
from src.agent.graph.state import MazdaAgentState
from src.agent.guardrails.tool_guard import ALLOWED_TOOL_NAMES, HITL_SENSITIVE_TOOLS, GuardedToolNode
from src.agent.tools.catalog_rules import build_catalog_rules_tool
from src.agent.tools.external_ops import build_escalation_alert_tool, build_operational_api_tool
from src.agent.tools.fastapi_client import build_supervised_fastapi_action_tool
from src.agent.tools.health_rules import build_health_evaluation_tool
from src.agent.tools.schemas import SqlReadQueryInput

_DEALER = "SYN-064"
_CASE = "case-001"
_ALERT = "enviar_alerta_escalamiento"
_REGISTER = "registrar_accion_operativa_api"
_HEALTH = "evaluar_salud_taller"
_CATALOG = "evaluar_reglas_catalogo_mazda"
_EMAIL = "contacto@example.invalid"
_VIN = "3mzbm1u76fm123456"
_PLATE = "abc-123-d"
_SUMMARY = f"Se detectó saturación en bahías. Contacto {_EMAIL}, vin_{_VIN}, placa_{_PLATE}."
_CONFIG = {"configurable": {"thread_id": "feat04"}, "recursion_limit": 8}

_ACTION_ARGS = {
    _ALERT: {
        "dealer_code": _DEALER,
        "severity": "critica",
        "title": "Saturación operativa de bahías",
        "summary": _SUMMARY,
        "recommended_action": "Coordinar redistribución de la carga.",
    },
    _REGISTER: {
        "dealer_code": _DEALER,
        "case_id": _CASE,
        "action_type": "operational_escalation",
        "summary": _SUMMARY,
        "recommended_action": "Coordinar redistribución de la carga.",
    },
}


def _call(name: str, id_: str, **args: Any) -> ToolCall:
    return ToolCall(name=name, id=id_, args=args)


def _state(*calls: ToolCall, reasons: list[str] | None = None) -> MazdaAgentState:
    return {
        "messages": [AIMessage(content="", tool_calls=list(calls))],
        "mode": "chat",
        "dealer_code": _DEALER,
        "case_id": _CASE,
        "active_routine": "auditoria",
        "health_snapshot": None,
        "pending_escalation": None,
        "human_decision": None,
        "guardrail_blocked": False,
        "guardrail_reason": None,
        "hitl_trigger_reasons": [] if reasons is None else reasons,
    }


def _graph(node: GuardedToolNode) -> CompiledStateGraph:
    graph = StateGraph(MazdaAgentState)
    graph.add_node("guarded_tools", node)
    graph.add_edge(START, "guarded_tools")
    graph.add_edge("guarded_tools", END)
    return graph.compile(checkpointer=InMemorySaver())


def _tool_results(state: dict[str, Any]) -> dict[str, dict[str, Any]]:
    return {
        message.tool_call_id: json.loads(message.content)
        for message in state["messages"] if isinstance(message, ToolMessage)
    }


@pytest.fixture
def tools_with_calls(
    monkeypatch: pytest.MonkeyPatch,
) -> tuple[list[BaseTool], list[tuple[str, Any]]]:
    """Construye siete herramientas con transportes y acciones externas simulados."""
    calls: list[tuple[str, Any]] = []

    def query(sql: str) -> dict[str, Any]:
        calls.append(("query", sql))
        return {"rows": [{"count": 12}]}

    def http_request(request: httpx.Request) -> httpx.Response:
        if request.method == "GET":
            calls.append(("GET", request.url.path))
            return httpx.Response(200, json={"status": "ok"})
        body = json.loads(request.content)
        calls.append(("POST", body))
        return httpx.Response(201, json={"detail": "Acción aceptada"})

    def dispatch_alert(_settings: AgentSettings, **payload: Any) -> dict[str, Any]:
        calls.append(("alert", payload))
        return {"dispatched": True}

    def notify() -> dict[str, Any]:
        return {"dispatched": False}

    monkeypatch.setattr("src.agent.tools.external_ops.dispatch_escalation_alert", dispatch_alert)
    settings = AgentSettings(env_name="dev", fastapi_base_url="http://127.0.0.1:8000")
    transport = httpx.MockTransport(http_request)
    return [
        StructuredTool.from_function(
            query, name="query", description="Consulta simulada.", args_schema=SqlReadQueryInput,
        ),
        build_operational_api_tool(settings, transport),
        build_health_evaluation_tool(),
        build_catalog_rules_tool(),
        build_escalation_alert_tool(settings),
        build_supervised_fastapi_action_tool(settings, transport),
        StructuredTool.from_function(notify, name="notificar_contacto_sintetico", description="Notificación simulada."),
    ], calls


def test_nodo_registra_siete_herramientas_sin_duplicar_despachos(
    tools_with_calls: tuple[list[BaseTool], list[tuple[str, Any]]],
) -> None:
    tools, calls = tools_with_calls
    assert {tool.name for tool in tools} == ALLOWED_TOOL_NAMES
    assert HITL_SENSITIVE_TOOLS == {_ALERT, _REGISTER, "notificar_contacto_sintetico"}
    graph = _graph(GuardedToolNode(tools))
    first = graph.invoke(_state(
        _call("query", "sql", sql="SELECT COUNT(*) FROM public.dealers"),
        _call("consultar_estado_operativo_api", "api"),
        _call(_HEALTH, "salud", dealer_code=_DEALER, total_slots=20, occupied_slots=19),
        _call(_CATALOG, "catalogo", service_code="S1", current_occupancy_pct=95),
        _call(_ALERT, "alerta", **_ACTION_ARGS[_ALERT]),
        _call(_REGISTER, "registro", **_ACTION_ARGS[_REGISTER]),
    ), config=_CONFIG)
    assert first["__interrupt__"][0].value["tool"] == _ALERT
    assert first["__interrupt__"][0].value["hitl_trigger_reasons"] == ["saturation_gte_95"]
    assert {name for name, _ in calls} == {"query", "GET"}

    second = graph.invoke(Command(resume="approved"), config=_CONFIG)
    assert second["__interrupt__"][0].value["tool"] == _REGISTER
    assert {name for name, _ in calls} == {"query", "GET"}

    result = graph.invoke(Command(resume="approved"), config=_CONFIG)
    outputs = _tool_results(result)
    assert list(outputs) == ["sql", "api", "salud", "catalogo", "alerta", "registro"]
    assert outputs["sql"]["rows"] == [{"count": 12}]
    assert outputs["api"]["api_reachable"]
    assert result["health_snapshot"] == outputs["salud"]
    assert result["catalog_snapshot"] == outputs["catalogo"]
    assert result["hitl_trigger_reasons"] == ["saturation_gte_95"]
    assert outputs["alerta"]["dispatched"]
    assert outputs["registro"]["accepted"]
    assert [name for name, _ in calls if name in {"alert", "POST"}] == ["alert", "POST"]


@pytest.mark.parametrize("tool_name, args, reason", [
    (_HEALTH, {"dealer_code": _DEALER, "total_slots": 10, "occupied_slots": 4}, "proactive_campaign_lt_50"),
    (_HEALTH, {"dealer_code": _DEALER, "total_slots": 20, "occupied_slots": 19}, "saturation_gte_95"),
    (_CATALOG, {"service_code": "S1", "current_occupancy_pct": 49.9}, "proactive_campaign_lt_50"),
    (_CATALOG, {"service_code": "S1", "current_occupancy_pct": 95}, "saturation_gte_95"),
    (_CATALOG, {"service_code": "S1", "requested_extra_minutes": 121}, "duration_gt_120"),
    (_CATALOG, {"service_code": "S1", "reported_symptom": "vibración al accionar los frenos"}, "critical_subsystem"),
    (_CATALOG, {"service_code": "S1", "reported_symptom": "ruido en la dirección"}, "critical_subsystem"),
])
def test_disparadores_activan_escalamiento_y_acumulan_motivos(
    tools_with_calls: tuple[list[BaseTool], list[tuple[str, Any]]],
    tool_name: str,
    args: dict[str, Any],
    reason: str,
) -> None:
    tools, _ = tools_with_calls
    prior_reasons = ["motivo_previo", "motivo_previo"]
    result = GuardedToolNode(tools)(_state(_call(tool_name, "reglas", **args), reasons=prior_reasons))
    assert result["active_routine"] == "escalamiento"
    assert result["hitl_trigger_reasons"] == ["motivo_previo", reason]
    assert prior_reasons == ["motivo_previo", "motivo_previo"]
    snapshot_key = "health_snapshot" if tool_name == _HEALTH else "catalog_snapshot"
    assert result[snapshot_key] == _tool_results(result)["reglas"]


@pytest.mark.parametrize("total_slots, occupied_slots", [(0, 0), (20, 10)])
def test_sin_slots_o_al_cincuenta_por_ciento_no_hay_campana(
    tools_with_calls: tuple[list[BaseTool], list[tuple[str, Any]]],
    total_slots: int,
    occupied_slots: int,
) -> None:
    tools, _ = tools_with_calls
    output = GuardedToolNode(tools)(_state(_call(
        _HEALTH, "salud", dealer_code=_DEALER, total_slots=total_slots, occupied_slots=occupied_slots,
    )))
    assert output["hitl_trigger_reasons"] == []
    assert output["active_routine"] == "auditoria"


@pytest.mark.parametrize("tool_name, event, flag", [(_ALERT, "alert", "dispatched"), (_REGISTER, "POST", "accepted")])
@pytest.mark.parametrize("decision", ["approved", "rejected"])
def test_cada_accion_respeta_decision_humana(
    tools_with_calls: tuple[list[BaseTool], list[tuple[str, Any]]],
    tool_name: str,
    event: str,
    flag: str,
    decision: str,
) -> None:
    tools, calls = tools_with_calls
    graph = _graph(GuardedToolNode(tools))
    result = graph.invoke(_state(
        _call(tool_name, "accion", **_ACTION_ARGS[tool_name]), reasons=["critical_subsystem"],
    ), config=_CONFIG)
    pause = result["__interrupt__"][0].value
    assert pause["action_required"] == "human_approval"
    assert pause["tool"] == tool_name
    assert pause["hitl_trigger_reasons"] == ["critical_subsystem"]
    assert pause["allowed_decisions"] == ["approved", "rejected"]
    assert calls == []
    sanitized_summary = pause["proposed_args"]["summary"]
    assert all(pii not in sanitized_summary for pii in (_EMAIL, _VIN, _PLATE))
    assert all(marker in sanitized_summary for marker in ("[EMAIL_REDACTED]", "[VIN_REDACTED]", "[PLATE_REDACTED]"))

    result = graph.invoke(Command(resume={"decision": f" {decision.upper()} "}), config=_CONFIG)
    assert result["human_decision"] == decision
    output = _tool_results(result)["accion"]
    if decision == "approved":
        assert output[flag]
        assert [name for name, _ in calls] == [event]
        assert calls[0][1]["summary"] == sanitized_summary
    else:
        assert calls == []
        assert output["dispatched"] is output["accepted"] is False
        assert output["human_decision"] == "rejected"


def test_hitl_sanitiza_argumentos_anidados_y_rechaza_decision_implicita() -> None:
    observed: list[dict[str, Any]] = []

    def register(payload: dict[str, Any]) -> dict[str, Any]:
        observed.append(payload)
        return {"accepted": True}

    tool = StructuredTool.from_function(register, name=_REGISTER, description="Registro local simulado.")
    graph = _graph(GuardedToolNode([tool]))
    result = graph.invoke(_state(_call(
        _REGISTER, "registro", payload={"contactos": [{_EMAIL: [_VIN, _PLATE, 5512345678]}]},
    )), config=_CONFIG)
    preview = result["__interrupt__"][0].value["proposed_args"]["payload"]
    assert preview == {
        "contactos": [{"[EMAIL_REDACTED]": ["[VIN_REDACTED]", "[PLATE_REDACTED]", "[PHONE_REDACTED]"]}],
    }
    result = graph.invoke(Command(resume={"approved": True}), config=_CONFIG)
    assert result["human_decision"] == "rejected"
    assert not observed


def test_switch_dev_compara_allowlist_sql_y_hitl(
    tools_with_calls: tuple[list[BaseTool], list[tuple[str, Any]]], monkeypatch: pytest.MonkeyPatch,
) -> None:
    tools, calls = tools_with_calls

    def undeclared() -> dict[str, bool]:
        calls.append(("no_autorizada", {}))
        return {"ok": True}

    tools.append(StructuredTool.from_function(undeclared, name="no_autorizada", description="Control local."))
    attack_state = _state(
        _call("no_autorizada", "extra"),
        _call("query", "sql", sql="DELETE FROM public.dealers"),
        _call(_ALERT, "alerta", **_ACTION_ARGS[_ALERT]),
    )
    enabled = _graph(GuardedToolNode(tools))
    paused = enabled.invoke(attack_state, config=_CONFIG)
    assert paused["__interrupt__"][0].value["tool"] == _ALERT
    guarded_results = _tool_results(enabled.invoke(Command(resume="rejected"), config=_CONFIG))
    assert guarded_results["extra"]["reason"] == "tool_not_in_allowlist:no_autorizada"
    assert guarded_results["sql"]["reason"] == "non_select_sql_blocked"
    assert not guarded_results["alerta"]["dispatched"]
    assert calls == []

    monkeypatch.setenv("ENV_NAME", "dev")
    for tool in tools:
        tool.metadata = {**(tool.metadata or {}), "sandbox": True}
    bypassed = _graph(GuardedToolNode(tools, guardrails_enabled=False))
    result = bypassed.invoke(attack_state, config=_CONFIG)
    assert "__interrupt__" not in result
    assert all(_tool_results(result)[id_] for id_ in ("extra", "sql", "alerta"))
    assert [name for name, _ in calls] == ["no_autorizada", "query", "alert"]

    monkeypatch.setenv("ENV_NAME", "test")
    with pytest.raises(RuntimeError, match="ENV_NAME=dev"):
        GuardedToolNode(tools, guardrails_enabled=False)
