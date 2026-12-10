"""Carga local y serialización de los contratos operativos."""

from __future__ import annotations

import json
import os
from pathlib import Path

import pytest
from langchain_core.messages import HumanMessage, messages_from_dict, messages_to_dict
from pydantic import BaseModel, SecretStr

from src.agent.config.settings import AgentSettings, get_settings
from src.agent.graph.state import MazdaAgentState
from src.agent.tools.schemas import (
    CatalogEvaluationInput,
    CatalogEvaluationOutput,
    EscalationAlertInput,
    IdempotentFastApiActionInput,
    IdempotentFastApiActionOutput,
    OperationalApiInput,
    SqlReadQueryInput,
    WorkshopHealthInput,
    WorkshopHealthOutput,
)


def test_settings_load_local_dotenv_and_create_sqlite_directories(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.chdir(tmp_path)
    for name in os.environ:
        if name.lower() in AgentSettings.model_fields:
            monkeypatch.delenv(name)

    defaults = AgentSettings(_env_file=None)
    assert defaults.hitl_max_duration_minutes == 120
    assert defaults.guardrail_eval_bypass_forbidden_in_prod is True

    credentials = {
        "gemini_api_key": "fixture-gemini",
        "groq_api_key": "fixture-groq",
        "langchain_api_key": "fixture-langsmith",
        "mcp_postgres_uri": "postgresql://mcp_readonly:fixture-mcp@127.0.0.1:54332/postgres",
        "fastapi_api_key": "fixture-fastapi",
        "smtp_password": "fixture-smtp",
        "slack_alert_webhook_url": "https://slack.example.invalid/fixture-slack",
    }
    env = {
        **credentials,
        "env_name": "dev",
        "hitl_max_duration_minutes": "135",
        "guardrail_eval_bypass_forbidden_in_prod": "false",
        "agent_checkpoints_db": "sqlite/checkpoints/cp.db",
        "agent_store_db": "sqlite/store/store.db",
    }
    (tmp_path / ".env").write_text(
        "\n".join(f"{key.upper()}={value}" for key, value in env.items()), encoding="utf-8"
    )

    settings = get_settings()
    assert settings.env_name == "dev"
    assert settings.hitl_max_duration_minutes == 135
    assert settings.guardrail_eval_bypass_forbidden_in_prod is False
    for field, value in credentials.items():
        secret = getattr(settings, field)
        assert isinstance(secret, SecretStr)
        assert secret.get_secret_value() == value
        assert value not in repr(settings)
        assert value not in str(settings)
    assert "fixture-" not in repr(settings)
    assert "fixture-" not in str(settings)

    settings.ensure_sqlite_dirs()
    for location in (settings.agent_checkpoints_db, settings.agent_store_db):
        database = tmp_path / location
        assert database.parent.is_dir()
        assert not database.exists()


@pytest.mark.parametrize(
    "contract",
    [
        SqlReadQueryInput(sql="SELECT dealer_code FROM dealers"),
        OperationalApiInput(),
        WorkshopHealthInput(dealer_code="SYN-064", total_slots=20, occupied_slots=14),
        WorkshopHealthOutput(
            dealer_code="SYN-064",
            status="normal",
            occupancy_pct=70.0,
            critical_findings_count=0,
            max_wait_minutes=20,
            api_reachable=True,
            requires_escalation=False,
            reasons=[],
            recommended_action="Continuar el monitoreo operativo.",
        ),
        EscalationAlertInput(
            dealer_code="SYN-064",
            severity="alta",
            title="Saturación de bahías",
            summary="Se superó el umbral de ocupación del taller.",
            recommended_action="Revisar la disponibilidad de bahías.",
        ),
        CatalogEvaluationInput(
            service_code="S1", reported_symptom="  Revisión preventiva  ",
            requested_extra_minutes=0, current_occupancy_pct=200.0,
        ),
        CatalogEvaluationOutput(
            dealer_code="SYN-064",
            service_code="S12",
            service_name="Servicio preventivo",
            estimated_minutes=125,
            reference_price_mxn=1450.0,
            express_45m_eligible=False,
            exceeds_120m_limit=True,
            critical_safety_flag=False,
            proactive_campaign_candidate=False,
            requires_human_approval=True,
            hitl_reasons=["duration_gt_120"],
            operational_guidance="Solicitar aprobación humana.",
            non_binding_disclaimer="Referencia preventiva sin compromiso.",
        ),
        IdempotentFastApiActionInput(
            action_type="operational_escalation",
            dealer_code="  SYN-064  ",
            case_id="case-001",
            summary="Se detectó saturación de bahías.",
            recommended_action="Revisar la disponibilidad de bahías.",
        ),
        IdempotentFastApiActionOutput(
            action_type="proactive_suboccupancy_campaign",
            dealer_code="SYN-064",
            case_id="case-002",
            summary="Se registró la propuesta por subocupación.",
            recommended_action="Presentar la propuesta al coordinador.",
        ),
    ],
    ids=lambda contract: type(contract).__name__,
)
def test_contract_json_round_trip(contract: BaseModel) -> None:
    serialized = contract.model_dump_json()
    assert json.loads(serialized) == contract.model_dump(mode="json")
    assert type(contract).model_validate_json(serialized) == contract


def test_new_contracts_strip_whitespace() -> None:
    contract = CatalogEvaluationInput(service_code="S1", reported_symptom="  Revisión preventiva  ")
    assert contract.reported_symptom == "Revisión preventiva"


@pytest.mark.parametrize("include_optional_fields", [False, True], ids=["base", "extendido"])
def test_state_json_round_trip(include_optional_fields: bool) -> None:
    state: MazdaAgentState = {
        "messages": [HumanMessage(content="Revisar la operación de SYN-064")],
        "mode": "tick",
        "dealer_code": "SYN-064",
        "case_id": "case-001",
        "active_routine": "auditoria",
        "health_snapshot": None,
        "pending_escalation": None,
        "human_decision": None,
        "guardrail_blocked": False,
        "guardrail_reason": None,
    }
    assert state.keys() == MazdaAgentState.__required_keys__
    assert MazdaAgentState.__optional_keys__ == {"catalog_snapshot", "hitl_trigger_reasons", "prompt_version"}
    if include_optional_fields:
        state["catalog_snapshot"] = {"service_code": "S12", "estimated_minutes": 125}
        state["hitl_trigger_reasons"] = ["duration_gt_120"]
        state["prompt_version"] = "1.0.0"

    serialized = json.dumps({**state, "messages": messages_to_dict(state["messages"])})
    restored = json.loads(serialized)
    restored["messages"] = messages_from_dict(restored["messages"])
    assert MazdaAgentState(**restored) == state
