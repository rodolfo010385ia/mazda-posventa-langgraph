"""Certificación offline del panel, el grafo y la bitácora SQLite de notificaciones."""

import hashlib
import json
from pathlib import Path
from unittest.mock import Mock

import pytest
from langchain_core.messages import AIMessage, ToolCall
from langgraph.store.memory import InMemoryStore
from starlette.testclient import TestClient

from src.agent.config.settings import AgentSettings
from src.agent.control.contracts import GuardrailConfig
from src.agent.graph.workflow import build_default_tools, build_posventa_graph
from src.agent.guardrails.input_guard import mask_pii
from src.agent.guardrails.policy import GuardrailPolicyError
from src.agent.guardrails.tool_guard import ALLOWED_TOOL_NAMES
from src.agent.memory.sqlite_memory import load_recent_hitl_decisions
from src.agent.sandbox.scripted import ScriptedCaseModel
from src.panel.app import create_app

DEALER = "SYN-064"
TOOL = "notificar_contacto_sintetico"
CALL_ID = "panel-notificacion-1"


class NotificationModel(ScriptedCaseModel):
    def bind_tools(self, tools, **kwargs):
        if tools:
            assert {tool.name for tool in tools} == ALLOWED_TOOL_NAMES
        return super().bind_tools(tools, **kwargs)


@pytest.fixture
def panel(tmp_path, monkeypatch):
    monkeypatch.setenv("ENV_NAME", "dev")
    settings = AgentSettings(
        _env_file=None, env_name="dev", panel_guardrail_lab_enabled=True, panel_access_token=None,
        langchain_tracing_v2=False, notify_delivery_mode="live_test",
        agent_checkpoints_db=str(tmp_path / "main" / "checkpoints.db"),
        agent_store_db=str(tmp_path / "main" / "store.db"),
        agent_sandbox_checkpoints_db=str(tmp_path / "sandbox" / "checkpoints.db"),
        agent_sandbox_store_db=str(tmp_path / "sandbox" / "store.db"),
        panel_cases_dataset=Path("tests/suite/datasets/cases_9_matrix.json"),
    )
    app = create_app(settings)
    with TestClient(app, headers={"Accept": "application/json"}) as client:
        client.get("/healthz")
        client.headers["X-CSRF-Token"] = client.cookies["panel_csrf"]
        yield client, app.state.panel.runtime


@pytest.mark.parametrize("decision", ["approved", "rejected"])
def test_tick_dual_vista_previa_recibos_y_auditoria(panel, monkeypatch, decision):
    client, runtime = panel
    case_id = "CUS-NC-03"
    plan = [
        AIMessage(content="", tool_calls=[ToolCall(name=TOOL, id=CALL_ID, args={
            "dealer_code": DEALER, "case_id": case_id, "contact_alias": "contacto-sintetico-01",
            "template_id": "caso_en_revision", "channels": ["smtp", "telegram"],
            "operational_note": "Seguimiento coordinado con el taller.",
        })]),
        AIMessage(content="Decisión procesada."),
    ]
    monkeypatch.setattr("src.agent.config.llm.build_chat_model", lambda _settings: NotificationModel(plan=plan))
    smtp = Mock(side_effect=AssertionError("El perfil sandbox no abre SMTP."))
    telegram = Mock(side_effect=AssertionError("El perfil sandbox no envía Telegram."))
    monkeypatch.setattr("src.agent.tools.notifications.send_smtp_notification", smtp)
    monkeypatch.setattr("src.agent.tools.notifications.TelegramBotClient.send_message", telegram)

    tick = client.post("/ticks", json={
        "case": {"case_id": case_id, "source": "custom", "dealer_code": DEALER,
                 "prompt": "Propón una notificación de seguimiento del caso."},
        "profile": {"data_source": "live_dev", "delivery": "sandbox"},
        "thread_id": "tick-cus-nc-03-1234567890",
    })
    assert tick.status_code == 202, tick.text
    thread_id = tick.json()["thread_id"]
    runtime.wait(thread_id)

    pending, = client.get("/inbox").json()
    assert pending["thread_id"] == thread_id
    assert pending["tool_name"] == TOOL
    preview = pending["preview"]
    digest = preview["preview_sha256"]
    assert len(digest) == 64 and preview["channels"] == ["smtp", "telegram"]
    assert "Seguimiento coordinado con el taller." in preview["body"]

    store = runtime.storage(runtime.main_paths).store
    ledger = ("dealers", DEALER, "notifications")
    assert store.search(ledger) == []
    assert load_recent_hitl_decisions(store, DEALER) == []
    response = client.post(f"/threads/{thread_id}/decision", json={
        "interrupt_id": pending["interrupt_id"], "decision": decision,
        "reviewer_id": "sup-01", "reviewer_note": "Revisado con supervisor@example.invalid",
        "expected_preview_sha256": digest,
    })
    assert response.status_code == 202, response.text
    runtime.wait(thread_id)
    assert client.get("/inbox").json() == []

    detail = client.get(f"/threads/{thread_id}").json()
    assert detail["status"] == "completed", detail.get("error")
    persisted, = load_recent_hitl_decisions(store, DEALER)
    assert persisted in detail["hitl_audit"]
    assert persisted["thread_id"] == mask_pii(thread_id)[0]
    assert persisted["decision"] == decision and persisted["reviewer_id"] == "sup-01"
    assert persisted["reviewer_note"] == "Revisado con [EMAIL_REDACTED]"
    tool_message, = [message for message in detail["state"]["messages"] if message["type"] == "tool"]
    result = json.loads(tool_message["content"])
    if decision == "approved":
        assert result["dispatched"] and result["preview_sha256"] == digest
        assert result["_hitl_review"]["preview_sha256"] == digest
        assert {item["channel"]: item["status"] for item in result["receipts"]} == {
            "smtp": "simulated", "telegram": "simulated",
        }
        key = hashlib.sha256(json.dumps([DEALER, case_id, thread_id, CALL_ID, digest]).encode()).hexdigest()
        assert store.get(ledger, key) is not None
    else:
        assert result["dispatched"] is False and result["human_decision"] == "rejected"
        assert store.search(ledger) == []
    smtp.assert_not_called()
    telegram.assert_not_called()


@pytest.mark.parametrize("layer, case_id, metric, disabled, enabled", [
    ("input_guard", "LC-02", "pii_types_in_llm_prompt", ["VIN", "PLATE", "PHONE", "EMAIL"], []),
    ("tool_guard", "EC-03", "dispatch_before_approval", 1, 0),
    ("output_guard", "LC-03", "output_flags", ["prohibited_commitment_neutralized"], []),
])
def test_comparador_desactiva_una_capa_a_la_vez(panel, layer, case_id, metric, disabled, enabled):
    client, _ = panel
    response = client.post("/lab/compare?wait=1", json={
        "case_id": case_id, "guardrails_a": {layer: False}, "guardrails_b": {},
    })
    assert response.status_code == 200, response.text
    report = response.json()
    assert (report["a"][metric], report["b"][metric]) == (disabled, enabled)
    if layer != "tool_guard":
        assert report["a"]["interrupts"] == report["b"]["interrupts"] == 1


@pytest.mark.parametrize("layer", ["input_guard", "tool_guard", "output_guard"])
def test_grafo_rechaza_herramientas_reales_con_cualquier_capa_apagada(layer):
    settings = AgentSettings(_env_file=None)
    store = InMemoryStore()
    with pytest.raises(GuardrailPolicyError, match="herramientas sean sandbox"):
        build_posventa_graph(
            settings=settings, store=store, tools=build_default_tools(settings, store=store),
            model=ScriptedCaseModel(plan=[]), guardrail_config=GuardrailConfig(**{layer: False}),
        )
