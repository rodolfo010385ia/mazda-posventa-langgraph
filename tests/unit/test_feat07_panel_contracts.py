"""Validaciones aisladas de los contratos v3 y del aislamiento DEV."""

from itertools import product
from typing import get_args

import pytest
from pydantic import SecretStr, ValidationError

from src.agent.config.settings import AgentSettings
from src.agent.control.contracts import (
    THREAD_STATUS_LABELS,
    AutopilotConfig,
    CaseSpec,
    DualChannelNotificationInput,
    ExecutionProfile,
    GraphFactory,
    GuardrailConfig,
    HumanDecisionRequest,
    ThreadStatus,
    TickRequest,
    ToolFactory,
)


@pytest.mark.parametrize("enabled", list(product((False, True), repeat=3)))
def test_guardrail_layers(enabled):
    config = GuardrailConfig(input_guard=enabled[0], tool_guard=enabled[1], output_guard=enabled[2])
    assert config.all_enabled == all(enabled)
    assert config.disabled_layers == tuple(
        layer for layer, active in zip(("input", "tool", "output"), enabled, strict=True) if not active
    )


@pytest.mark.parametrize("enabled", (True, False))
def test_guardrails_from_legacy(enabled):
    assert GuardrailConfig.from_legacy(enabled) == GuardrailConfig(
        input_guard=enabled, tool_guard=enabled, output_guard=enabled
    )


@pytest.mark.parametrize("layer", ("input_guard", "tool_guard", "output_guard"))
@pytest.mark.parametrize("overrides", ({}, {"data_source": "simulated_context", "delivery": "live_test"}))
def test_disabled_layer_requires_simulated_sandbox(layer, overrides):
    with pytest.raises(ValidationError, match="Laboratorio:"):
        ExecutionProfile(guardrails=GuardrailConfig(**{layer: False}), **overrides)


@pytest.mark.parametrize(
    "overrides",
    (
        {"data_source": "live_dev"},
        {"delivery": "live_test"},
        {"origin": "manual_tick"},
        {"origin": "compare"},
    ),
)
def test_auto_approval_requires_simulated_autopilot(overrides):
    profile = {
        "data_source": "simulated_context",
        "origin": "autopilot",
        "delivery": "sandbox",
        "auto_approve_simulation": True,
    }
    with pytest.raises(ValidationError, match="Auto-aprobación:"):
        ExecutionProfile(**(profile | overrides))


def test_scripted_model_and_storage():
    with pytest.raises(ValidationError, match="guion determinístico"):
        ExecutionProfile(model_source="scripted")
    simulation = ExecutionProfile(
        guardrails=GuardrailConfig.from_legacy(False),
        data_source="simulated_context",
        model_source="scripted",
        origin="autopilot",
        auto_approve_simulation=True,
    )
    assert simulation.storage == "sandbox"
    assert ExecutionProfile().storage == "main"
    assert AutopilotConfig().enabled is False
    assert AutopilotConfig().profile.origin == "autopilot"


@pytest.mark.parametrize("case_id", [f"{prefix}-0{n}" for prefix in ("NC", "LC", "EC") for n in range(1, 4)])
def test_matrix_case_ids(case_id):
    case = CaseSpec(case_id=case_id, source="matrix", prompt="")
    assert case.case_id == case_id
    assert case.prompt == ""


@pytest.mark.parametrize(("case_id", "source"), (("SEED-OCC-2026-12-10", "seed"), ("CUS-TICK-01", "custom")))
def test_seed_and_custom_case_ids(case_id, source):
    assert CaseSpec(case_id=case_id, source=source).case_id == case_id


@pytest.mark.parametrize("case_id", ("S0", "XX-1"))
def test_invalid_case_ids(case_id):
    with pytest.raises(ValidationError, match="case_id"):
        CaseSpec(case_id=case_id, source="matrix")


def test_contact_requires_synthetic_alias():
    with pytest.raises(ValidationError, match="contact_alias"):
        CaseSpec(case_id="NC-03", source="matrix", contact_alias="prueba@example.invalid")


@pytest.mark.parametrize("thread_id", ("tick-nc-03-ff13", "ap-syn-064-abc", "cmp-ec-02-abc-a"))
def test_thread_ids(thread_id):
    tick = TickRequest(case=CaseSpec(case_id="NC-03", source="matrix"), thread_id=thread_id)
    assert tick.thread_id == thread_id
    assert set(THREAD_STATUS_LABELS) == set(get_args(ThreadStatus))


def test_tick_rejects_invalid_thread_id():
    with pytest.raises(ValidationError, match="thread_id"):
        TickRequest(case=CaseSpec(case_id="NC-03", source="matrix"), thread_id="tick-NC-03")


@pytest.mark.parametrize("decision", ("approved", "rejected"))
def test_decision_resume_masks_pii_and_preserves_hash(decision):
    approval = HumanDecisionRequest(
        interrupt_id="fake-id-123", decision=decision, reviewer_id="sup-01",
        reviewer_note="VIN 3MZBM1U76FM123456, +52 55 1234 5678 y prueba@example.invalid",
        expected_preview_sha256="a" * 64,
    )
    assert approval.to_resume_value() == {
        "decision": decision,
        "reviewer_id": "sup-01",
        "reviewer_note": "VIN [VIN_REDACTED], [PHONE_REDACTED] y [EMAIL_REDACTED]",
        "preview_sha256": "a" * 64,
    }


@pytest.mark.parametrize("overrides", ({"reviewer_id": "persona@example.invalid"}, {"expected_preview_sha256": "0"}))
def test_decision_requires_valid_reviewer_and_digest(overrides):
    args = {"interrupt_id": "fake-id-123", "decision": "approved", "reviewer_id": "sup-01"}
    with pytest.raises(ValidationError, match=next(iter(overrides))):
        HumanDecisionRequest(**(args | overrides))


@pytest.mark.parametrize("channels", ([], ["smtp", "telegram", "smtp"], ["slack"]))
def test_notification_channels_are_bounded(channels):
    with pytest.raises(ValidationError, match="channels"):
        DualChannelNotificationInput(
            dealer_code="SYN-064", case_id="NC-03", contact_alias="contacto-sintetico-01",
            template_id="caso_en_revision", channels=channels,
        )


@pytest.mark.parametrize(
    ("overrides", "message"),
    (
        ({"env_name": "test", "notify_delivery_mode": "live_test"}, "ENV_NAME=dev"),
        ({"env_name": "test", "panel_guardrail_lab_enabled": True}, "ENV_NAME=dev"),
        ({"env_name": "test", "panel_autopilot_sim_auto_approve": True}, "ENV_NAME=dev"),
        ({"notify_delivery_mode": "live_test", "telegram_chat_id": "test-chat"}, "TELEGRAM_CHAT_ID"),
        ({"notify_delivery_mode": "live_test", "notify_test_email_to": "prueba@example.invalid"}, "NOTIFY_TEST_EMAIL_TO"),
        ({"notify_delivery_mode": "live_test", "telegram_chat_id": "[REDACTED]",
          "telegram_allowed_chat_ids": "[REDACTED]"}, "TELEGRAM_CHAT_ID"),
        ({"panel_host": "192.0.2.1"}, "PANEL_HOST"),
        ({"smtp_use_ssl": True, "smtp_use_tls": True}, "SMTP_USE_SSL"),
    ),
)
def test_settings_reject_isolation_violation(overrides, message):
    with pytest.raises(ValidationError, match=f"Aislamiento DEV: .*{message}"):
        AgentSettings(_env_file=None, **overrides)


@pytest.mark.parametrize(
    "url",
    (
        "https://example.invalid",
        "https://api.telegram.org.example.invalid",
        "https://api.telegram.org@remote.invalid",
        "https://user@localhost",
        "http://api.telegram.org",
        "https://api.telegram.org:9000",
        "https://api.telegram.org/other",
        "//localhost",
        "http://localhost:abc",
        "http://localhost\\@remote.invalid",
    ),
)
def test_telegram_rejects_disallowed_base_urls(url):
    with pytest.raises(ValidationError, match="Aislamiento DEV: TELEGRAM_API_BASE_URL"):
        AgentSettings(_env_file=None, telegram_api_base_url=url)


@pytest.mark.parametrize(
    "url", ("https://api.telegram.org", "https://api.telegram.org/", "http://localhost:8787", "http://127.0.0.1:8001")
)
def test_telegram_accepts_official_and_mock_base_urls(url):
    assert AgentSettings(_env_file=None, telegram_api_base_url=url).telegram_api_base_url == url


@pytest.mark.parametrize("host", ("127.0.0.1", "localhost", "0.0.0.0"))
def test_panel_accepts_dev_bind_hosts(host):
    assert AgentSettings(_env_file=None, panel_host=host).panel_host == host


@pytest.mark.parametrize(("port", "ssl", "tls"), ((465, True, False), (587, False, True)))
def test_yahoo_smtp_settings(port, ssl, tls):
    settings = AgentSettings(
        _env_file=None, smtp_host="smtp.mail.yahoo.com", smtp_port=port, smtp_use_ssl=ssl, smtp_use_tls=tls
    )
    assert (settings.smtp_port, settings.smtp_use_ssl, settings.smtp_use_tls) == (port, ssl, tls)
    assert settings.smtp_timeout_seconds == 15.0


@pytest.mark.parametrize("timeout", (0.5, 0.1, 60.1, float("nan"), float("inf")))
def test_smtp_timeout_rejects_out_of_range_values(timeout):
    with pytest.raises(ValidationError, match="smtp_timeout_seconds"):
        AgentSettings(_env_file=None, smtp_timeout_seconds=timeout)


def test_smtp_timeout_accepts_upper_bound():
    assert AgentSettings(_env_file=None, smtp_timeout_seconds=60.0).smtp_timeout_seconds == 60.0


def test_settings_secrets_are_hidden_from_representation_and_isolation_error():
    credentials = dict(panel_access_token="fixture-panel", telegram_bot_token="fixture-bot", telegram_chat_id="fixture-chat")
    config = dict(
        **credentials,
        notify_test_email_to="fixture@example.invalid",
        notify_test_email_allowlist=["fixture@example.invalid"],
        telegram_allowed_chat_ids=["fixture-chat"],
        notify_delivery_mode="live_test",
    )
    settings = AgentSettings(_env_file=None, **config)
    for field, value in credentials.items():
        secret = getattr(settings, field)
        assert isinstance(secret, SecretStr)
        assert secret.get_secret_value() == value
    assert "fixture-" not in repr(settings)
    assert "fixture@" not in repr(settings)
    with pytest.raises(ValidationError, match="Aislamiento DEV:") as error:
        AgentSettings(_env_file=None, **(config | {"telegram_allowed_chat_ids": []}))
    assert "fixture-" not in str(error.value)
    assert "fixture@" not in str(error.value)


def test_factory_protocols_are_structural():
    def graph_factory(profile, settings, store, checkpointer, tools):
        return object()

    def tool_factory(profile, settings, context, recorder):
        return []

    assert isinstance(graph_factory, GraphFactory)
    assert isinstance(tool_factory, ToolFactory)
    assert not isinstance(object(), GraphFactory)
    assert not isinstance(object(), ToolFactory)
