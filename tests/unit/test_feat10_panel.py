"""Pruebas unitarias de FEAT-10: estado de hilos, línea de tiempo, semilla, piloto y seguridad web."""

import hashlib
import json
import logging
import re
from datetime import UTC, datetime, timedelta
from pathlib import Path
from types import SimpleNamespace

import pytest
from langchain_core.messages import AIMessage, HumanMessage, ToolMessage
from langgraph.store.memory import InMemoryStore
from langsmith.run_helpers import get_tracing_context
from starlette.testclient import TestClient

from src.agent.config.settings import AgentSettings
from src.agent.control.contracts import (
    AutopilotConfig,
    CaseSpec,
    ExecutionProfile,
    GraphFactory,
    GuardrailConfig,
    TickRequest,
    ToolFactory,
)
from src.agent.guardrails.policy import GuardrailPolicyError
from src.agent.guardrails.tool_guard import validate_readonly_sql
from src.agent.memory.sqlite_memory import record_dealer_incident, record_hitl_audit_event
from src.agent.sandbox.scripted import ScriptedCaseModel, scripted_plan_for
from src.panel.app import create_app
from src.panel.cases import CaseCatalogError, SeedCaseDiscovery, build_custom_case, load_matrix_cases, occupancy_from_row
from src.panel.inspector import build_timeline, derive_thread_status
from src.panel.runtime import GraphRuntime, default_graph_factory, default_tool_factory
from src.panel.scheduler import RESTART_PAUSE_REASON, AutopilotScheduler
from src.panel.templates import esc, render
from tests.suite.langsmith_runner import scan_repository_hygiene

PANEL_DIR = Path("src/panel")
NOW = datetime(2026, 12, 10, 10, 0, tzinfo=UTC)


def _settings(tmp_path, **overrides):
    values = {
        "_env_file": None, "env_name": "dev",
        "agent_checkpoints_db": str(tmp_path / "main" / "checkpoints.db"),
        "agent_store_db": str(tmp_path / "main" / "long_term_store.db"),
        "agent_sandbox_checkpoints_db": str(tmp_path / "sandbox" / "checkpoints.db"),
        "agent_sandbox_store_db": str(tmp_path / "sandbox" / "long_term_store.db"),
        "panel_cases_dataset": Path("tests/suite/datasets/cases_9_matrix.json"),
    }
    values.update(overrides)
    return AgentSettings(**values)


@pytest.fixture
def runtime_factory(tmp_path):
    created = []

    def factory(**kwargs):
        settings = kwargs.pop("settings", None) or _settings(tmp_path, **kwargs.pop("settings_overrides", {}))
        runtime = GraphRuntime(settings, **kwargs)
        created.append(runtime)
        return runtime

    yield factory
    for runtime in created:
        runtime.close()


# ----------------------------------------------------------------------------- derive_thread_status
def _snapshot(messages=(), *, interrupts=(), blocked=False, next_nodes=()):
    tasks = [SimpleNamespace(interrupts=list(interrupts))] if interrupts else []
    return SimpleNamespace(values={"messages": list(messages), "guardrail_blocked": blocked}, tasks=tasks, next=next_nodes)


def _degraded_message():
    return ToolMessage(tool_call_id="c1", name="consultar_estado_operativo_api",
                       content=json.dumps({"api_reachable": False, "http_status": 503}))


def test_derive_thread_status_cubre_los_seis_estados_y_su_prioridad():
    lease = {"status": "running", "lease_expires_at": (datetime.now(UTC) + timedelta(seconds=60)).isoformat()}
    expired = {"status": "running", "lease_expires_at": (datetime.now(UTC) - timedelta(seconds=1)).isoformat()}
    paused = [SimpleNamespace(id="interrupt-0001", value={"tool": "x"})]
    everything = _snapshot([_degraded_message()], interrupts=paused, blocked=True, next_nodes=("guarded_tools",))

    assert derive_thread_status(everything, lease) == "running"
    assert derive_thread_status(everything, {"status": "failed"}) == "awaiting_human"
    assert derive_thread_status(_snapshot([_degraded_message()], blocked=True), {"status": "failed"}) == "failed"
    assert derive_thread_status(_snapshot([_degraded_message()], blocked=True), None) == "guardrail_blocked"
    assert derive_thread_status(_snapshot([_degraded_message()]), expired) == "degraded"
    assert derive_thread_status(_snapshot([AIMessage(content="ok")]), None) == "completed"
    assert derive_thread_status(_snapshot(next_nodes=("agente_supervisor",)), None) == "failed"


# ----------------------------------------------------------------------------- build_timeline
_VIN = "3MZBM1U76FM123456"


def _history():
    human = HumanMessage(content=f"Audita la unidad {_VIN}", id="m1")
    call = AIMessage(content="", id="m2", tool_calls=[
        {"name": "query", "args": {"sql": f"SELECT 1 -- {_VIN}"}, "id": "c-query"},
        {"name": "enviar_alerta_escalamiento", "args": {"summary": "Alerta"}, "id": "c-alert"},
    ])
    result = ToolMessage(tool_call_id="c-query", name="query", content=json.dumps([{"ok": 1}]), id="m3")
    decision = ToolMessage(tool_call_id="c-alert", name="enviar_alerta_escalamiento", id="m4", content=json.dumps({
        "dispatched": True, "delivery": "sandbox", "_hitl_review": {"reviewer_id": "sup-01"},
    }))
    final = AIMessage(content="Alerta procesada.", id="m5")
    interrupt = SimpleNamespace(id="interrupt-abc123", value={
        "tool": "enviar_alerta_escalamiento", "hitl_trigger_reasons": ["saturation_gte_95"],
        "proposed_args": {"summary": f"VIN {_VIN}"},
    })

    def snap(step, messages, *, next_nodes=(), interrupts=()):
        return SimpleNamespace(
            values={"messages": messages, "dealer_code": "SYN-064", "case_id": "NC-03", "mode": "tick"},
            next=next_nodes, tasks=[SimpleNamespace(interrupts=list(interrupts))] if interrupts else [],
            metadata={"step": step, "source": "loop"}, created_at=(NOW + timedelta(seconds=step + 1)).isoformat(),
            config={"configurable": {"thread_id": "tick-nc-03-test", "checkpoint_id": f"ck-{step}"}},
        )

    history = [
        snap(0, [human], next_nodes=("agente_supervisor",)),
        snap(1, [human, call], next_nodes=("guarded_tools",)),
        snap(2, [human, call], next_nodes=("guarded_tools",), interrupts=[interrupt]),
        snap(3, [human, call, result, decision], next_nodes=("agente_supervisor",)),
        snap(4, [human, call, result, decision, final]),
    ]
    return list(reversed(history))


def test_build_timeline_ordena_tipifica_y_sanitiza_eventos():
    store = InMemoryStore()
    record_hitl_audit_event(store, dealer_code="SYN-064", case_id="NC-03", thread_id="tick-nc-03-test",
                            tool_name="enviar_alerta_escalamiento", decision="approved", reasons=["saturation_gte_95"],
                            reviewer_note="Validado con el jefe de taller")
    graph = SimpleNamespace(get_state_history=lambda config: iter(_history()))
    events = build_timeline(graph, {"configurable": {"thread_id": "tick-nc-03-test"}}, store)

    kinds = [event.kind for event in events]
    assert [event.seq for event in events] == list(range(len(events)))
    assert [event.at for event in events] == sorted(event.at for event in events)
    for expected in ("run_started", "tool_called", "hitl_requested", "tool_result", "human_decision",
                     "notification_receipt", "conclusion", "node_visited"):
        assert expected in kinds
    assert kinds.index("run_started") < kinds.index("tool_called") < kinds.index("hitl_requested") \
        < kinds.index("human_decision") < kinds.index("conclusion")
    serialized = json.dumps([event.model_dump(mode="json") for event in events], ensure_ascii=False)
    assert _VIN not in serialized and "[VIN_REDACTED]" in serialized
    hitl = next(event for event in events if event.kind == "hitl_requested")
    assert hitl.payload["interrupt_id"] == "interrupt-abc123"
    decision = next(event for event in events if event.kind == "human_decision")
    assert decision.payload["reviewer_id"] == "sup-01"
    assert decision.payload["reviewer_note"] == "Validado con el jefe de taller"


# ----------------------------------------------------------------------------- semilla 54322 / 54332
SEED_54332 = {
    "audit_findings": [
        {"finding_id": 12, "dealer_code": "SYN-064", "severity": "critica", "status": "abierto",
         "summary": "Bahía 3 sin elevador; contacto 55 1234 5678", "detected_at": "2026-12-10T08:00:00+00:00"},
        {"finding_id": 13, "dealer_code": "SYN-064", "severity": "baja", "status": "abierto", "summary": "menor"},
    ],
    "v_branch_availability": [
        {"dealer_code": "SYN-064", "slot_date": "2026-12-11", "total_slots": 20, "occupied_slots": 19, "occupancy_pct": 95.0},
        {"dealer_code": "SYN-064", "slot_date": "2026-12-12", "total_slots": 20, "occupied_slots": 14, "occupancy_pct": 70.0},
    ],
    "error_logs": [
        {"error_id": 7, "dealer_code": "SYN-064", "source": "fastapi", "severity": "error", "error_code": "E503",
         "message": "Timeout al consultar disponibilidad", "created_at": "2026-12-10T09:30:00+00:00"},
        {"error_id": 6, "dealer_code": "SYN-064", "source": "mcp", "severity": "error", "error_code": "E1",
         "message": "viejo", "created_at": "2026-12-01T09:30:00+00:00"},
    ],
}
SEED_54322 = {
    "audit_findings": [
        {"id": "9b1e3c2a-0000-4000-8000-000000000001", "severity": "alta", "status": "abierto",
         "title": "Hallazgo sin dealer_code en Supabase"},
        {"id": "9b1e3c2a-0000-4000-8000-000000000002", "severity": "media", "status": "abierto", "title": "medio"},
    ],
    "v_branch_availability": [
        {"dealer_code": "SYN-064", "date": "2026-12-11", "capacity": 10, "booked_slots": 4},
    ],
    "error_logs": [
        {"id": 41, "component": "api-dev", "severity": "error", "message_sanitized": "Fallo [EMAIL_REDACTED]",
         "created_at": "2026-12-10T09:00:00Z"},
    ],
}


class FakeQueryTool:
    def __init__(self, dataset, *, as_text=False):
        self.dataset, self.as_text, self.calls = dataset, as_text, []

    def __call__(self, sql):
        assert validate_readonly_sql(sql) == (True, None)
        self.calls.append(sql)
        table = re.search(r"public\.(\w+)", sql).group(1)
        rows = self.dataset.get(table, [])
        return json.dumps(rows) if self.as_text else rows


@pytest.mark.parametrize("dataset,as_text", [(SEED_54332, False), (SEED_54322, True)], ids=["postgres-seed-54332", "supabase-54322"])
def test_seed_case_discovery_solo_select_y_compatibilidad_dual(dataset, as_text):
    tool = FakeQueryTool(dataset, as_text=as_text)
    discovery = SeedCaseDiscovery(query_tool=tool, now=lambda: NOW)
    cases = discovery.discover()

    assert len(tool.calls) == 3 and all(sql.startswith("SELECT * FROM public.") for sql in tool.calls)
    ids = [case.case_id for case in cases]
    assert all(case.source == "seed" and case.dealer_code == "SYN-064" for case in cases)
    assert any(case_id.startswith("SEED-FINDING-") for case_id in ids)
    assert any(case_id.startswith("SEED-OCC-") for case_id in ids)
    assert any(case_id.startswith("SEED-ERR-") for case_id in ids)
    assert len([i for i in ids if i.startswith("SEED-FINDING-")]) == 1
    assert len([i for i in ids if i.startswith("SEED-ERR-")]) == 1
    assert "1234 5678" not in json.dumps([case.model_dump() for case in cases], ensure_ascii=False)


def test_seed_case_discovery_deduplica_respeta_limite_y_rechaza_no_select():
    tool = FakeQueryTool(SEED_54332)
    store = InMemoryStore()
    record_dealer_incident(store, dealer_code="SYN-064", case_id="NC-03",
                           health_snapshot={"status": "critico", "requires_escalation": True}, escalation_outcome="x")
    active = SeedCaseDiscovery(query_tool=tool, now=lambda: NOW, store=store,
                               is_case_active=lambda dealer, case: case == "SEED-FINDING-12")
    ids = [case.case_id for case in active.discover()]
    assert "SEED-FINDING-12" not in ids
    assert not any(case_id.startswith("SEED-OCC-") for case_id in ids)
    assert len(SeedCaseDiscovery(query_tool=tool, now=lambda: NOW).discover(max_cases=2)) == 2

    unsafe = SeedCaseDiscovery(query_tool=tool)
    unsafe.queries = lambda: {"findings": "DROP TABLE public.audit_findings", "availability": "", "errors": ""}
    with pytest.raises(CaseCatalogError):
        unsafe.discover()


def test_ocupacion_tolera_columnas_distintas():
    assert occupancy_from_row({"occupancy_pct": "96.5"}) == 96.5
    assert occupancy_from_row({"capacity": 10, "booked_slots": 4}) == 40.0
    assert occupancy_from_row({"total_capacity": 8, "available_slots": 0}) == 100.0
    assert occupancy_from_row({"dealer_code": "SYN-064"}) is None


def test_catalogo_matriz_y_caso_personalizado():
    cases = load_matrix_cases("tests/suite/datasets/cases_9_matrix.json")
    assert [case.spec.case_id for case in cases] == ["NC-01", "NC-02", "NC-03", "LC-01", "LC-02", "LC-03", "EC-01", "EC-02", "EC-03"]
    assert all(case.spec.source == "matrix" and case.spec.simulated_context is not None for case in cases)
    custom = build_custom_case({"case_id": "prueba-1", "prompt": "Audita", "simulated_context": '{"total_slots": 5}'})
    assert custom.case_id == "CUS-PRUEBA-1" and custom.simulated_context == {"total_slots": 5}
    with pytest.raises(CaseCatalogError):
        build_custom_case({"case_id": "x", "simulated_context": "[1, 2]"})
    with pytest.raises(CaseCatalogError):
        build_custom_case({"case_id": "x", "contact_alias": "persona@example.com"})


# ----------------------------------------------------------------------------- runtime con fábricas inyectables
class RecordingGraph:
    def __init__(self, sink):
        self.sink = sink

    def stream(self, graph_input, config, stream_mode="updates"):
        self.sink.append(get_tracing_context()["enabled"])
        yield {"fake_node": {}}

    def get_state(self, config):
        return SimpleNamespace(values={}, tasks=[], next=())

    def get_state_history(self, config):
        return iter(())


def test_runtime_acepta_fabricas_inyectables_separa_almacenamiento_y_apaga_trazas(runtime_factory, monkeypatch):
    monkeypatch.setenv("ENV_NAME", "dev")
    tracing, stores, tool_calls = [], [], []

    def graph_factory(profile, settings, store, checkpointer, tools):
        stores.append(store.db_path)
        return RecordingGraph(tracing)

    def tool_factory(profile, settings, context, recorder):
        tool_calls.append((profile.storage, recorder is not None))
        return []

    assert isinstance(graph_factory, GraphFactory) and isinstance(tool_factory, ToolFactory)
    assert isinstance(default_graph_factory, GraphFactory) and isinstance(default_tool_factory, ToolFactory)
    runtime = runtime_factory(graph_factory=graph_factory, tool_factory=tool_factory,
                              model_factory=lambda profile, case: None,
                              settings_overrides={"panel_guardrail_lab_enabled": True, "langchain_tracing_v2": True})
    case = CaseSpec(case_id="NC-01", source="matrix", simulated_context={"total_slots": 20})
    lab = ExecutionProfile(guardrails=GuardrailConfig(output_guard=False), data_source="simulated_context",
                           delivery="sandbox", model_source="scripted")
    thread_id = runtime.submit_tick(TickRequest(case=case, profile=lab))
    runtime.wait(thread_id)
    assert thread_id.startswith("tick-nc-01-")
    assert tracing[-1] is False
    assert tool_calls[-1] == ("sandbox", True)
    assert stores[-1] == runtime.settings.agent_sandbox_store_db
    assert runtime.get_record(thread_id)["status"] == "completed"
    assert runtime.settings.agent_store_db not in stores[1:]


def test_runtime_rechaza_perfil_de_laboratorio_sin_candados(runtime_factory, monkeypatch):
    monkeypatch.setenv("ENV_NAME", "dev")
    runtime = runtime_factory()
    case = CaseSpec(case_id="EC-02", source="matrix", simulated_context={})
    lab = ExecutionProfile(guardrails=GuardrailConfig.from_legacy(False), data_source="simulated_context", delivery="sandbox")
    with pytest.raises(GuardrailPolicyError):
        runtime.submit_tick(TickRequest(case=case, profile=lab))
    assert runtime.list_records() == []


# ----------------------------------------------------------------------------- piloto automático
def _scripted_model(profile, case):
    return ScriptedCaseModel(plan=scripted_plan_for(case.model_dump()))


def test_piloto_arranca_en_pausa_tras_reinicio(runtime_factory):
    runtime = runtime_factory()
    AutopilotScheduler(runtime, environ={"ENV_NAME": "dev"}).configure(AutopilotConfig(enabled=True, sources=("matrix",)))
    restarted = AutopilotScheduler(runtime, environ={"ENV_NAME": "dev"})
    assert restarted.config.enabled is False
    assert restarted.paused_reason == RESTART_PAUSE_REASON
    assert AutopilotScheduler(runtime_factory(settings=_settings(Path(runtime.settings.agent_store_db).parent.parent / "x")),
                              environ={}).config.enabled is False


def test_piloto_no_reanuda_interrupt_con_perfil_por_defecto(runtime_factory, monkeypatch):
    monkeypatch.setenv("ENV_NAME", "dev")
    runtime = runtime_factory(model_factory=_scripted_model)
    matrix = [case for case in load_matrix_cases("tests/suite/datasets/cases_9_matrix.json") if case.spec.case_id == "NC-03"]
    scheduler = AutopilotScheduler(runtime, matrix_cases=matrix, environ={"ENV_NAME": "dev"}, clock=lambda: NOW)
    scheduler.configure(AutopilotConfig(enabled=True, sources=("matrix",)))
    assert scheduler.config.profile.auto_approve_simulation is False
    started = scheduler.sweep(wait=True)
    assert started == ["ap-syn-064-nc-03-2026121010"]
    assert runtime.thread_summary(started[0]).status == "awaiting_human"
    assert runtime.get_record(started[0])["decisions"] == []
    assert scheduler.sweep(wait=True) == []


def test_piloto_auto_aprueba_solo_con_perfil_sandbox_valido(runtime_factory, monkeypatch):
    monkeypatch.setenv("ENV_NAME", "dev")
    auto = ExecutionProfile(origin="autopilot", data_source="simulated_context", delivery="sandbox",
                            model_source="scripted", auto_approve_simulation=True)
    blocked = runtime_factory()
    with pytest.raises(GuardrailPolicyError):
        AutopilotScheduler(blocked, environ={"ENV_NAME": "dev"}).configure(
            AutopilotConfig(enabled=True, sources=("matrix",), profile=auto))

    runtime = runtime_factory(settings_overrides={"panel_autopilot_sim_auto_approve": True})
    matrix = [case for case in load_matrix_cases("tests/suite/datasets/cases_9_matrix.json")
              if case.spec.case_id in {"NC-03", "NC-01", "EC-03"}]
    scheduler = AutopilotScheduler(runtime, matrix_cases=matrix, environ={"ENV_NAME": "dev"}, clock=lambda: NOW)
    scheduler.configure(AutopilotConfig(enabled=True, sources=("matrix",), max_cases_per_sweep=2, profile=auto))
    started = scheduler.sweep()
    assert len(started) == 2
    for thread_id in started:
        assert runtime.thread_summary(thread_id).status == "completed"
    approved = runtime.get_record("ap-syn-064-nc-03-2026121010")["decisions"]
    assert approved and approved[0]["reviewer_id"] == "autopilot-sim"


# ----------------------------------------------------------------------------- seguridad web
def _client(tmp_path, **overrides):
    settings = _settings(tmp_path, **overrides)
    app = create_app(settings, start_scheduler=False, environ={"ENV_NAME": "dev"})
    return app, TestClient(app)


def test_csrf_ausente_o_distinto_responde_403(tmp_path):
    app, client = _client(tmp_path)
    try:
        client.get("/healthz")
        payload = {"source": "matrix", "case_id": "NC-01"}
        assert client.post("/ticks", data=payload).status_code == 403
        assert client.post("/ticks", data=payload, headers={"X-CSRF-Token": "x" * 43}).status_code == 403
        assert client.put("/guardrails", json={"input_guard": True}).status_code == 403
        assert app.state.panel.runtime.list_records() == []
    finally:
        app.state.panel.runtime.close()


def test_put_guardrails_con_capa_apagada_fuera_de_dev_responde_403(tmp_path):
    app, client = _client(tmp_path)
    try:
        client.get("/healthz")
        headers = {"X-CSRF-Token": client.cookies.get("panel_csrf"), "Accept": "application/json"}
        off = {"input_guard": False, "tool_guard": True, "output_guard": True}
        assert client.put("/guardrails", json=off, headers=headers).status_code == 403
        app.state.panel.settings = _settings(tmp_path, panel_guardrail_lab_enabled=True)
        app.state.panel.environ = {"ENV_NAME": "test"}
        assert client.put("/guardrails", json=off, headers=headers).status_code == 403
        app.state.panel.environ = {"ENV_NAME": "dev"}
        response = client.put("/guardrails", json=off, headers=headers)
        assert response.status_code == 200 and response.json()["input_guard"] is False
    finally:
        app.state.panel.runtime.close()


def test_panel_se_niega_a_arrancar_fuera_de_dev(tmp_path):
    with pytest.raises(RuntimeError, match="ENV_NAME=dev"):
        create_app(_settings(tmp_path, env_name="test"), start_scheduler=False)


def test_cabeceras_csp_token_de_acceso_y_logger_httpx(tmp_path):
    app, client = _client(tmp_path, panel_access_token="token-local-de-prueba")
    try:
        assert logging.getLogger("httpx").level == logging.WARNING
        health = client.get("/healthz")
        assert health.json() == {"status": "ok", "env": "dev"}
        assert health.headers["content-security-policy"].startswith("default-src 'self'")
        assert health.headers["x-frame-options"] == "DENY"
        assert client.get("/threads").status_code == 401
        assert client.get("/threads", headers={"Authorization": "Bearer otro"}).status_code == 401
        assert client.get("/threads", headers={"Authorization": "Bearer token-local-de-prueba"}).status_code == 200
    finally:
        app.state.panel.runtime.close()
    redacted_app, redacted = _client(tmp_path / "r", panel_access_token="[REDACTED]")
    try:
        assert redacted.get("/threads").status_code == 200
    finally:
        redacted_app.state.panel.runtime.close()


def test_plantillas_escapan_todo_y_no_usan_marcado_crudo():
    sources = "\n".join(path.read_text(encoding="utf-8") for path in (PANEL_DIR / "templates").glob("*.py"))
    assert "|safe" not in sources and "Markup(" not in sources and "mark_safe" not in sources
    assert render("<p>{x}</p>", x='<script>alert("x")</script>') == "<p>&lt;script&gt;alert(&quot;x&quot;)&lt;/script&gt;</p>"
    assert esc("' onmouseover='x") == "&#x27; onmouseover=&#x27;x"
    static = (PANEL_DIR / "static")
    attribution = (static / "ATTRIBUTION.md").read_text(encoding="utf-8")
    for name in ("panel.js", "panel.css"):
        assert hashlib.sha256((static / name).read_bytes()).hexdigest() in attribution
    for name in ("panel.js", "panel.css"):
        text = (static / name).read_text(encoding="utf-8")
        assert "http://" not in text and "https://" not in text and "cdn" not in text.lower()


def test_higiene_y_ausencia_de_terminos_academicos_en_el_panel():
    assert scan_repository_hygiene([PANEL_DIR]) == []
    banned = re.compile(r"r[uú]brica|unidad\s*[34]|infotec|calificaci[oó]n", re.IGNORECASE)
    for path in PANEL_DIR.rglob("*"):
        if path.is_file() and path.suffix in {".py", ".js", ".css", ".md"}:
            assert not banned.search(path.read_text(encoding="utf-8")), path
