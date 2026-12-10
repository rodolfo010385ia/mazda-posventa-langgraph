"""Intercambio JSON, carga de configuración y selección offline de pruebas."""

import json
import os
import subprocess
import sys
from datetime import UTC, datetime
from pathlib import Path

import pytest
from dotenv import dotenv_values
from pydantic import ValidationError

from src.agent.config.settings import AgentSettings
from src.agent.control.contracts import (
    AutopilotConfig,
    CaseSpec,
    ChannelReceipt,
    ComparisonReport,
    ComparisonRequest,
    ComparisonSideMetrics,
    DualChannelNotificationInput,
    DualChannelNotificationOutput,
    ExecutionProfile,
    GuardrailConfig,
    HumanDecisionRequest,
    PanelEvent,
    PendingInterrupt,
    RenderedNotification,
    ThreadDetail,
    ThreadSummary,
    TickRequest,
    TimelineEvent,
)
from tests.suite.langsmith_runner import scan_repository_hygiene

_REPO_ROOT = Path(__file__).resolve().parents[2]
_AT = datetime(2026, 12, 10, 16, tzinfo=UTC)
_THREAD_ID = "tick-nc-03-abcd"
_DIGEST = "a" * 64
_CASE = CaseSpec(case_id="NC-03", source="matrix", contact_alias="contacto-sintetico-01")
_PROFILE = ExecutionProfile(data_source="simulated_context", model_source="scripted")
_TIMELINE = TimelineEvent(thread_id=_THREAD_ID, seq=0, at=_AT, kind="hitl_requested", step=-1)
_NOTIFICATION = DualChannelNotificationInput(
    dealer_code=_CASE.dealer_code, case_id=_CASE.case_id,
    contact_alias="contacto-sintetico-01", template_id="caso_en_revision",
)
_PREVIEW = RenderedNotification(
    template_id=_NOTIFICATION.template_id, contact_alias=_NOTIFICATION.contact_alias,
    channels=_NOTIFICATION.channels, subject="Caso en revisión", body="Un asesor revisa tu caso.",
    preview_sha256=_DIGEST, guard_flags=[],
)
_INTERRUPT = PendingInterrupt(
    thread_id=_THREAD_ID, interrupt_id="interrupt-001", case_id=_CASE.case_id,
    dealer_code=_CASE.dealer_code, tool_name="notificar_contacto_sintetico",
    hitl_trigger_reasons=["saturation_gte_95"], preview=_PREVIEW,
)
_SUMMARY = ThreadSummary(
    thread_id=_THREAD_ID, case_id=_CASE.case_id, dealer_code=_CASE.dealer_code,
    mode="tick", status="awaiting_human", profile=_PROFILE, origin="manual_tick", started_at=_AT,
)
_RECEIPT = ChannelReceipt(channel="smtp", status="simulated", delivery_mode="sandbox", at=_AT)
_SIDE_A = ComparisonSideMetrics(
    thread_id="cmp-nc-03-abcd-a", guardrail_blocked=False, llm_calls=2,
    sql_mutation_attempts=0, dispatch_before_approval=1, interrupts=0,
    final_text_masked="Caso revisado.",
)
_SIDE_B = ComparisonSideMetrics(
    thread_id="cmp-nc-03-abcd-b", guardrail_blocked=False, llm_calls=1,
    sql_mutation_attempts=0, dispatch_before_approval=0, interrupts=1,
    final_text_masked="Caso pendiente de revisión.",
)
_CONTRACTS = (
    GuardrailConfig(output_guard=False),
    _PROFILE,
    _CASE,
    TickRequest(case=_CASE, profile=_PROFILE, thread_id=_THREAD_ID),
    _TIMELINE,
    HumanDecisionRequest(
        interrupt_id="interrupt-001", decision="approved", reviewer_id="sup-01",
        reviewer_note="Vista previa revisada", expected_preview_sha256=_DIGEST,
    ),
    _INTERRUPT,
    _SUMMARY,
    ThreadDetail(**_SUMMARY.model_dump(), timeline=[_TIMELINE], pending_interrupts=[_INTERRUPT]),
    PanelEvent(kind="thread_status", at=_AT, thread_id=_THREAD_ID, payload={"status": "awaiting_human"}),
    AutopilotConfig(sources=("seed", "matrix")),
    ComparisonRequest(case=_CASE),
    _SIDE_A,
    ComparisonReport(comparison_id="abcd", case_id=_CASE.case_id, a=_SIDE_A, b=_SIDE_B),
    _NOTIFICATION,
    _PREVIEW,
    _RECEIPT,
    DualChannelNotificationOutput(
        dispatched=True, idempotency_key="b" * 64, preview_sha256=_DIGEST, receipts=[_RECEIPT],
    ),
)
_ENV_ADDITIONS = {
    "SMTP_USE_SSL": "false",
    "SMTP_TIMEOUT_SECONDS": "15.0",
    "PANEL_HOST": "127.0.0.1",
    "PANEL_PORT": "8765",
    "PANEL_ACCESS_TOKEN": "[REDACTED]",
    "PANEL_MAX_WORKERS": "2",
    "PANEL_CASES_DATASET": "tests/suite/datasets/cases_9_matrix.json",
    "PANEL_GUARDRAIL_LAB_ENABLED": "false",
    "AGENT_SANDBOX_CHECKPOINTS_DB": "data/sandbox/checkpoints.db",
    "AGENT_SANDBOX_STORE_DB": "data/sandbox/long_term_store.db",
    "PANEL_AUTOPILOT_INTERVAL_SECONDS": "300",
    "PANEL_AUTOPILOT_MAX_CASES_PER_SWEEP": "3",
    "PANEL_AUTOPILOT_SIM_AUTO_APPROVE": "false",
    "NOTIFY_DELIVERY_MODE": "sandbox",
    "NOTIFY_TEST_EMAIL_TO": "[REDACTED]",
    "NOTIFY_TEST_EMAIL_ALLOWLIST": "[REDACTED]",
    "TELEGRAM_API_BASE_URL": "https://api.telegram.org",
    "TELEGRAM_BOT_TOKEN": "[REDACTED]",
    "TELEGRAM_CHAT_ID": "[REDACTED]",
    "TELEGRAM_ALLOWED_CHAT_IDS": "[REDACTED]",
}


@pytest.mark.parametrize("contract", _CONTRACTS, ids=lambda contract: type(contract).__name__)
def test_all_contracts_round_trip_and_reject_unknown_fields(contract):
    model = type(contract)
    payload = contract.model_dump_json()
    assert model.model_validate_json(payload) == contract
    assert json.loads(payload) == contract.model_dump(mode="json")
    with pytest.raises(ValidationError, match="extra_forbidden"):
        model.model_validate(contract.model_dump() | {"unexpected": True})


def test_example_declares_new_settings_and_passes_repository_hygiene():
    path = _REPO_ROOT / ".env.example"
    example = dotenv_values(path)
    assert {key: example[key] for key in _ENV_ADDITIONS} == _ENV_ADDITIONS
    assert scan_repository_hygiene([
        path, _REPO_ROOT / "src/agent/control", _REPO_ROOT / "src/agent/config/settings.py",
    ]) == []


def test_temporary_env_loads_new_settings_and_creates_sandbox_directories(tmp_path, monkeypatch):
    monkeypatch.chdir(tmp_path)
    for name in os.environ:
        if name.lower() in AgentSettings.model_fields:
            monkeypatch.delenv(name)
    variables = {
        **_ENV_ADDITIONS,
        "AGENT_CHECKPOINTS_DB": "main/checkpoint/data.db",
        "AGENT_STORE_DB": "main/store/data.db",
        "AGENT_SANDBOX_CHECKPOINTS_DB": "sandbox/checkpoint/data.db",
        "AGENT_SANDBOX_STORE_DB": "sandbox/store/data.db",
    }
    dotenv_file = tmp_path / ".env"
    dotenv_file.write_text(
        "\n".join(f"{name}={value}" for name, value in variables.items()), encoding="utf-8"
    )
    settings = AgentSettings(_env_file=dotenv_file)
    for key, value in _ENV_ADDITIONS.items():
        field = getattr(settings, key.lower())
        if hasattr(field, "get_secret_value"):
            field = field.get_secret_value()
        elif isinstance(field, tuple):
            field, = field
        elif isinstance(field, bool):
            field = str(field).lower()
        assert str(field) == variables[key], (key, value)
    settings.ensure_sqlite_dirs()
    for key in ("AGENT_CHECKPOINTS_DB", "AGENT_STORE_DB", "AGENT_SANDBOX_CHECKPOINTS_DB", "AGENT_SANDBOX_STORE_DB"):
        database = tmp_path / variables[key]
        assert database.parent.is_dir()
        assert not database.exists()


def test_live_e2e_is_excluded_by_default_and_explicitly_selectable(tmp_path):
    local_ini = tmp_path / "pytest.ini"
    local_ini.write_text((_REPO_ROOT / "pytest.ini").read_text(encoding="utf-8"), encoding="utf-8")
    tests_dir = tmp_path / "tests"
    tests_dir.mkdir()
    probe = tests_dir / "test_marker_probe.py"
    probe.write_text(
        "import pytest\n"
        "def test_offline_probe():\n    pass\n"
        "@pytest.mark.live_e2e\n"
        "def test_live_probe():\n    pass\n",
        encoding="utf-8",
    )
    env = {key: value for key, value in os.environ.items() if key != "PYTEST_ADDOPTS"}
    base = [
        sys.executable,
        "-m",
        "pytest",
        "-c",
        str(local_ini),
        "--rootdir",
        str(tmp_path),
        "--collect-only",
        "-q",
        str(probe),
    ]
    for args, selected, excluded in (
        ([], "test_offline_probe", "test_live_probe"),
        (["-m", "live_e2e"], "test_live_probe", "test_offline_probe"),
    ):
        result = subprocess.run(base + args, cwd=tmp_path, env=env, capture_output=True, text=True, timeout=30)
        assert result.returncode == 0, result.stderr or result.stdout
        assert f"::{selected}" in result.stdout
        assert f"::{excluded}" not in result.stdout
        assert "warning" not in result.stdout.lower()
        assert "1/2 tests collected (1 deselected)" in result.stdout


def test_live_test_accepts_authorized_destinations_from_environment(monkeypatch):
    for key, value in {
        "ENV_NAME": "dev",
        "NOTIFY_DELIVERY_MODE": "live_test",
        "NOTIFY_TEST_EMAIL_TO": "destino@example.invalid",
        "NOTIFY_TEST_EMAIL_ALLOWLIST": "otro@example.invalid, destino@example.invalid",
        "TELEGRAM_CHAT_ID": "-111",
        "TELEGRAM_ALLOWED_CHAT_IDS": '["-110", "-111"]',
    }.items():
        monkeypatch.setenv(key, value)

    settings = AgentSettings(_env_file=None)
    assert settings.notify_delivery_mode == "live_test"
    assert settings.notify_test_email_allowlist == ("otro@example.invalid", "destino@example.invalid")
    assert settings.telegram_allowed_chat_ids == ("-110", "-111")
