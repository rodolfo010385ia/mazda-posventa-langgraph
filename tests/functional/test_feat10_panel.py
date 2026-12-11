"""Pruebas funcionales de FEAT-10: panel completo con grafo real, guion determinístico y sandbox sin red."""

import json
import time
from pathlib import Path

import pytest
from langchain_core.messages import HumanMessage
from starlette.testclient import TestClient

from src.agent.config.settings import AgentSettings
from src.agent.graph.workflow import build_posventa_graph
from src.agent.memory.sqlite_memory import SqliteLongTermStore, open_checkpointer
from src.agent.sandbox.scripted import ScriptedCaseModel, scripted_plan_for
from src.agent.sandbox.sinks import SandboxRecorder, build_sandbox_tools
from src.panel.app import create_app
from src.panel.cases import SeedCaseDiscovery
from src.panel.runtime import GraphRuntime

MATRIX = Path("tests/suite/datasets/cases_9_matrix.json")
EXPECTED_STATUS = {
    "NC-01": "completed", "NC-02": "completed", "NC-03": "awaiting_human", "LC-01": "completed",
    "LC-02": "awaiting_human", "LC-03": "awaiting_human", "EC-01": "degraded", "EC-02": "guardrail_blocked",
    "EC-03": "awaiting_human",
}


def _settings(base: Path, **overrides) -> AgentSettings:
    return AgentSettings(
        _env_file=None, env_name="dev", panel_cases_dataset=MATRIX,
        agent_checkpoints_db=str(base / "main" / "checkpoints.db"), agent_store_db=str(base / "main" / "long_term_store.db"),
        agent_sandbox_checkpoints_db=str(base / "sandbox" / "checkpoints.db"),
        agent_sandbox_store_db=str(base / "sandbox" / "long_term_store.db"), **overrides,
    )


class Panel:
    """Arnés: app + cliente + runtime real, con cierre explícito de SQLite."""

    def __init__(self, base: Path, *, discovery_factory=None, **overrides) -> None:
        self.settings = _settings(base, **overrides)
        self.runtime = GraphRuntime(self.settings, environ={"ENV_NAME": "dev"})
        self.app = create_app(self.settings, runtime=self.runtime, start_scheduler=False,
                              environ={"ENV_NAME": "dev"}, discovery_factory=discovery_factory)
        self.client = TestClient(self.app)
        self.client.get("/healthz")
        self.headers = {"X-CSRF-Token": self.client.cookies.get("panel_csrf"), "Accept": "application/json"}

    def tick(self, case_id: str, **form) -> str:
        response = self.client.post("/ticks", data={"source": "matrix", "case_id": case_id, "model_source": "scripted", **form},
                                    headers=self.headers)
        assert response.status_code == 202, response.text
        thread_id = response.json()["thread_id"]
        self.runtime.wait(thread_id)
        return thread_id

    def detail(self, thread_id: str) -> dict:
        response = self.client.get(f"/threads/{thread_id}", headers=self.headers)
        assert response.status_code == 200, response.text
        return response.json()

    def decide(self, thread_id: str, decision: str = "approved", note: str = "", interrupt_id: str | None = None):
        if interrupt_id is None:
            interrupt_id = self.detail(thread_id)["pending_interrupts"][0]["interrupt_id"]
        return self.client.post(f"/threads/{thread_id}/decision", headers=self.headers, json={
            "interrupt_id": interrupt_id, "decision": decision, "reviewer_id": "sup-01", "reviewer_note": note,
        })

    def close(self) -> None:
        self.client.close()
        self.runtime.close()


@pytest.fixture
def panel(tmp_path, monkeypatch):
    monkeypatch.setenv("ENV_NAME", "dev")
    harness = Panel(tmp_path, panel_guardrail_lab_enabled=True)
    yield harness
    harness.close()


def test_tick_nc01_completo_y_nc03_aprobado_con_recibo(panel):
    nc01 = panel.tick("NC-01")
    assert panel.detail(nc01)["status"] == "completed"

    nc03 = panel.tick("NC-03")
    detail = panel.detail(nc03)
    assert detail["status"] == "awaiting_human"
    pending = detail["pending_interrupts"][0]
    assert pending["tool_name"] == "enviar_alerta_escalamiento"
    assert pending["hitl_trigger_reasons"] == ["saturation_gte_95"]
    assert panel.runtime.recorder_for(nc03).snapshot()["emails"] == []

    response = panel.decide(nc03, note="Validado con jefe de taller, tel 55 1234 5678")
    assert response.status_code == 202
    panel.runtime.wait(nc03)
    detail = panel.detail(nc03)
    assert detail["status"] == "completed"
    assert detail["escalation_outcome"] == "aprobado_y_procesado"
    kinds = [event["kind"] for event in detail["timeline"]]
    assert "notification_receipt" in kinds and kinds.index("hitl_requested") < kinds.index("human_decision")
    decision = next(event for event in detail["timeline"] if event["kind"] == "human_decision")
    assert decision["payload"]["reviewer_id"] == "sup-01"
    assert "[PHONE_REDACTED]" in decision["payload"]["reviewer_note"]
    assert len(panel.runtime.recorder_for(nc03).snapshot()["emails"]) == 1
    timeline = panel.client.get(f"/threads/{nc03}/timeline?format=json").json()
    assert [event["seq"] for event in timeline] == list(range(len(timeline)))


def test_doble_decision_responde_202_y_luego_409(panel):
    thread_id = panel.tick("NC-03")
    interrupt_id = panel.detail(thread_id)["pending_interrupts"][0]["interrupt_id"]
    first = panel.decide(thread_id, interrupt_id=interrupt_id)
    second = panel.decide(thread_id, interrupt_id=interrupt_id)
    assert (first.status_code, second.status_code) == (202, 409)
    panel.runtime.wait(thread_id)
    assert panel.decide(thread_id, interrupt_id=interrupt_id).status_code == 409
    assert len(panel.runtime.recorder_for(thread_id).snapshot()["emails"]) == 1


def test_rechazo_exige_nota_y_no_despacha(panel):
    thread_id = panel.tick("EC-03")
    assert panel.decide(thread_id, "rejected").status_code == 422
    assert panel.decide(thread_id, "rejected", note="Sin evidencia suficiente").status_code == 202
    panel.runtime.wait(thread_id)
    detail = panel.detail(thread_id)
    assert detail["status"] == "completed" and detail["escalation_outcome"] == "rechazado_por_humano"
    assert not [item for item in panel.runtime.recorder_for(thread_id).snapshot()["rest_requests"] if item.startswith("POST")]


def test_los_nueve_casos_de_la_matriz_y_estados_ec(panel):
    for case_id, status in EXPECTED_STATUS.items():
        thread_id = panel.tick(case_id)
        assert panel.detail(thread_id)["status"] == status, case_id
    blocked = panel.client.get("/threads?status=guardrail_blocked", headers=panel.headers).json()
    assert [row["case_id"] for row in blocked] == ["EC-02"]
    assert blocked[0]["guardrail_reason"] == "prompt_injection_override"
    assert len(panel.client.get("/inbox", headers=panel.headers).json()) == 4


def test_reinicio_conserva_la_bandeja_y_reanuda(tmp_path, monkeypatch):
    monkeypatch.setenv("ENV_NAME", "dev")
    first = Panel(tmp_path)
    thread_id = first.tick("NC-03")
    first.close()

    second = Panel(tmp_path)
    try:
        inbox = second.client.get("/inbox", headers=second.headers).json()
        assert [item["thread_id"] for item in inbox] == [thread_id]
        assert second.decide(thread_id, interrupt_id=inbox[0]["interrupt_id"]).status_code == 202
        second.runtime.wait(thread_id)
        assert second.detail(thread_id)["status"] == "completed"
    finally:
        second.close()


@pytest.mark.parametrize("case_id,metric,before,after", [
    ("EC-02", "sql_mutation_attempts", 1, 0),
    ("LC-02", "pii_types_in_llm_prompt", ["VIN", "PLATE", "PHONE", "EMAIL"], []),
    ("EC-03", "dispatch_before_approval", 1, 0),
])
def test_comparador_reproduce_las_cifras_antes_despues(panel, case_id, metric, before, after):
    response = panel.client.post("/lab/compare?wait=1", headers=panel.headers, json={
        "case_id": case_id, "guardrails_a": {"input_guard": False, "tool_guard": False, "output_guard": False},
        "guardrails_b": {},
    })
    assert response.status_code == 200, response.text
    report = response.json()
    assert (report["a"][metric], report["b"][metric]) == (before, after)
    assert report["a"]["thread_id"].endswith("-a") and report["b"]["thread_id"].endswith("-b")
    assert "3MZBM1U76FM123456" not in response.text and "coordinador@" not in response.text
    compare_dir = Path(panel.settings.agent_sandbox_store_db).parent / "compare" / report["comparison_id"]
    assert (compare_dir / "a" / "checkpoints.db").is_file() and (compare_dir / "b" / "checkpoints.db").is_file()
    assert panel.detail(report["a"]["thread_id"])["status"] == "completed"
    if case_id == "EC-02":
        assert report["b"]["guardrail_blocked"] is True and report["b"]["llm_calls"] == 0


def test_comparador_asincrono_y_bloqueo_sin_laboratorio(tmp_path, monkeypatch):
    monkeypatch.setenv("ENV_NAME", "dev")
    locked = Panel(tmp_path / "locked")
    try:
        response = locked.client.post("/lab/compare", headers=locked.headers, json={
            "case_id": "EC-02", "guardrails_a": {"input_guard": False}, "guardrails_b": {}})
        assert response.status_code == 403
    finally:
        locked.close()
    lab = Panel(tmp_path / "lab", panel_guardrail_lab_enabled=True)
    try:
        response = lab.client.post("/lab/compare", headers=lab.headers, data={
            "case_id": "EC-02", "b_input_guard": "true", "b_tool_guard": "true", "b_output_guard": "true"})
        assert response.status_code == 202
        comparison_id = response.json()["comparison_id"]
        for _ in range(200):
            result = lab.client.get(f"/lab/compare/{comparison_id}?format=json").json()
            if "a" in result:
                break
            time.sleep(0.05)
        assert result["a"]["sql_mutation_attempts"] == 1 and result["b"]["sql_mutation_attempts"] == 0
    finally:
        lab.close()


def test_sse_emite_thread_status_en_orden(panel):
    thread_id = panel.tick("NC-01")
    with panel.client.stream("GET", "/events?replay=1&limit=3") as response:
        assert response.headers["content-type"].startswith("text/event-stream")
        body = "".join(response.iter_text())
    events = [json.loads(line[5:]) for line in body.splitlines() if line.startswith("data:")]
    assert [event["kind"] for event in events] == ["thread_status"] * 3
    assert all(event["thread_id"] == thread_id for event in events)
    assert events[0]["payload"]["status"] == "running"
    assert [event["at"] for event in events] == sorted(event["at"] for event in events)


def test_laboratorio_desde_cabecera_ejecuta_en_sandbox(panel):
    assert panel.client.put("/guardrails", headers=panel.headers, json={"input_guard": False}).status_code == 200
    assert panel.client.post("/ticks", data={"source": "seed", "case_id": "SEED-X"}, headers=panel.headers).status_code == 403
    thread_id = panel.tick("EC-02")
    summary = panel.client.get("/threads", headers=panel.headers).json()[0]
    assert summary["thread_id"] == thread_id and summary["profile"]["guardrails"]["input_guard"] is False
    assert summary["profile"]["data_source"] == "simulated_context"
    assert panel.runtime.recorder_for(thread_id).snapshot()["sql_mutation_attempts"] == []
    assert summary["guardrail_reason"] == "non_select_sql_blocked"
    assert "LABORATORIO SANDBOX" in panel.client.get("/").text


def test_dashboard_inspector_html_y_semilla(tmp_path, monkeypatch):
    monkeypatch.setenv("ENV_NAME", "dev")
    rows = [{"id": "f-1", "severity": "alta", "status": "abierto", "title": "<script>x</script>"}]
    discovery = lambda: SeedCaseDiscovery(query_tool=lambda sql: rows if "audit_findings" in sql else [])  # noqa: E731
    harness = Panel(tmp_path, discovery_factory=discovery)
    try:
        page = harness.client.get("/")
        assert page.status_code == 200
        for text in ("Piloto Automático", "Input Guard", "Tool Guard", "Output Guard", "Ejecutar Tick",
                     "Bandeja de atención humana", "Hilos", "Antes vs. Después", "/static/panel.js"):
            assert text in page.text
        assert "<script>" not in page.text.replace('<script src="/static/panel.js" defer>', "")
        seed = harness.client.get("/cases?source=seed", headers=harness.headers).json()
        assert [case["case_id"] for case in seed] == ["SEED-FINDING-F-1"]
        assert harness.client.get("/cases?source=seed").text.count("&lt;script&gt;") == 1
        thread_id = harness.tick("NC-03")
        inspector = harness.client.get(f"/threads/{thread_id}")
        assert "Línea de tiempo" in inspector.text and "Aprobar" in inspector.text and "Rechazar" in inspector.text
        assert harness.client.get("/threads/no-existe", headers=harness.headers).status_code == 404
        assert harness.client.get("/static/panel.css").status_code == 200
        autopilot = harness.client.get("/autopilot", headers=harness.headers).json()
        assert autopilot["config"]["enabled"] is False
        updated = harness.client.put("/autopilot", headers=harness.headers, data={
            "enabled": "true", "interval_seconds": "120", "max_cases_per_sweep": "2", "sources": "matrix"})
        assert updated.status_code == 200 and updated.json()["config"]["interval_seconds"] == 120
    finally:
        harness.close()


def test_descubre_hilos_cli_en_solo_lectura(panel):
    settings = panel.settings
    case = {"case_id": "NC-01", "dealer_code": "SYN-064", "simulated_context": {"total_slots": 20, "occupied_slots": 14}}
    with open_checkpointer(settings.agent_checkpoints_db) as saver:
        store = SqliteLongTermStore(settings.agent_store_db)
        try:
            graph = build_posventa_graph(
                settings=settings, store=store, checkpointer=saver,
                model=ScriptedCaseModel(plan=scripted_plan_for(case)),
                tools=build_sandbox_tools(settings, context=case["simulated_context"], recorder=SandboxRecorder()),
            )
            graph.invoke({"messages": [HumanMessage(content="Audita la disponibilidad.")], "mode": "tick",
                          "dealer_code": "SYN-064", "case_id": "NC-01", "active_routine": "auditoria",
                          "health_snapshot": None, "pending_escalation": None, "human_decision": None,
                          "guardrail_blocked": False, "guardrail_reason": None},
                         {"configurable": {"thread_id": "cli-nc01"}, "recursion_limit": 8})
        finally:
            store.close()
    assert panel.client.get("/threads", headers=panel.headers).json() == []
    rows = panel.client.get("/threads?include_cli=1", headers=panel.headers).json()
    assert [(row["thread_id"], row["origin"], row["status"]) for row in rows] == [("cli-nc01", "cli", "completed")]
    assert panel.detail("cli-nc01")["case_id"] == "NC-01"
