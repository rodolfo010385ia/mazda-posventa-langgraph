"""Validación aislada de los contratos operativos y del aislamiento DEV."""

from __future__ import annotations

import pytest
from pydantic import BaseModel, ValidationError

from src.agent.config.settings import AgentSettings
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


@pytest.mark.parametrize("service_code", [f"S{index}" for index in range(1, 13)])
def test_catalog_accepts_all_service_codes(service_code: str) -> None:
    contract = CatalogEvaluationInput(service_code=service_code)
    assert contract.service_code == service_code
    assert contract.dealer_code == "SYN-064"


@pytest.mark.parametrize("model", [CatalogEvaluationInput, CatalogEvaluationOutput])
@pytest.mark.parametrize("service_code", ["S0", "S13"])
def test_catalog_rejects_undefined_service_codes(model: type[BaseModel], service_code: str) -> None:
    with pytest.raises(ValidationError) as error:
        model.model_validate({"service_code": service_code})
    assert any(
        issue["loc"] == ("service_code",) and issue["type"] == "literal_error"
        for issue in error.value.errors()
    )


@pytest.mark.parametrize(
    ("field", "value", "error_type"),
    [
        ("reported_symptom", "x" * 301, "string_too_long"),
        ("requested_extra_minutes", -1, "greater_than_equal"),
        ("requested_extra_minutes", 601, "less_than_equal"),
        ("current_occupancy_pct", -0.1, "greater_than_equal"),
        ("current_occupancy_pct", 200.1, "less_than_equal"),
    ],
)
def test_catalog_enforces_field_limits(field: str, value: object, error_type: str) -> None:
    with pytest.raises(ValidationError) as error:
        CatalogEvaluationInput.model_validate({"service_code": "S1", field: value})
    assert [(issue["loc"], issue["type"]) for issue in error.value.errors()] == [((field,), error_type)]


@pytest.mark.parametrize(
    "model",
    [
        CatalogEvaluationInput,
        CatalogEvaluationOutput,
        EscalationAlertInput,
        IdempotentFastApiActionInput,
        IdempotentFastApiActionOutput,
        OperationalApiInput,
        SqlReadQueryInput,
        WorkshopHealthInput,
        WorkshopHealthOutput,
    ],
)
def test_contracts_reject_extra_fields(model: type[BaseModel]) -> None:
    with pytest.raises(ValidationError) as error:
        model.model_validate({"extra_field": True})
    assert any(
        issue["loc"] == ("extra_field",) and issue["type"] == "extra_forbidden"
        for issue in error.value.errors()
    )


@pytest.mark.parametrize(
    "model",
    [
        CatalogEvaluationInput,
        CatalogEvaluationOutput,
        EscalationAlertInput,
        IdempotentFastApiActionInput,
        IdempotentFastApiActionOutput,
        OperationalApiInput,
        WorkshopHealthInput,
    ],
)
def test_contracts_with_dealer_pattern_reject_invalid_codes(model: type[BaseModel]) -> None:
    with pytest.raises(ValidationError) as error:
        model.model_validate({"dealer_code": "syn-64"})
    assert any(
        issue["loc"] == ("dealer_code",) and issue["type"] == "string_pattern_mismatch"
        for issue in error.value.errors()
    )


@pytest.mark.parametrize("port", [54322, 54332])
def test_dev_allows_local_postgres(port: int) -> None:
    uri = f"postgresql://mcp_readonly@127.0.0.1:{port}/postgres"
    settings = AgentSettings(
        _env_file=None, env_name="dev", mcp_postgres_uri=uri, fastapi_base_url="http://127.0.0.1:8000"
    )
    assert settings.mcp_postgres_uri.get_secret_value() == uri


@pytest.mark.parametrize("port", [56321, 56322, 56323, 5679])
@pytest.mark.parametrize(
    ("endpoint", "url_template"),
    [
        ("mcp_postgres_uri", "postgresql://mcp_readonly@127.0.0.1:{port}/postgres"),
        ("fastapi_base_url", "http://127.0.0.1:{port}"),
    ],
)
def test_dev_rejects_protected_ports(port: int, endpoint: str, url_template: str) -> None:
    urls = {
        "mcp_postgres_uri": "postgresql://mcp_readonly@127.0.0.1:54322/postgres",
        "fastapi_base_url": "http://127.0.0.1:8000",
    }
    urls[endpoint] = url_template.format(port=port)
    with pytest.raises(ValidationError, match=f"Aislamiento DEV: .*puerto protegido {port}"):
        AgentSettings(_env_file=None, env_name="dev", **urls)


@pytest.mark.parametrize(
    ("endpoint", "url"),
    [
        ("mcp_postgres_uri", "postgresql://mcp_readonly@postgres.example.invalid:54322/postgres"),
        ("fastapi_base_url", "https://api.example.invalid"),
    ],
)
def test_dev_rejects_external_domains(endpoint: str, url: str) -> None:
    urls = {
        "mcp_postgres_uri": "postgresql://mcp_readonly@127.0.0.1:54322/postgres",
        "fastapi_base_url": "http://127.0.0.1:8000",
    }
    urls[endpoint] = url
    with pytest.raises(ValidationError, match=f"Aislamiento DEV: {endpoint.upper()} apunta a un host no local"):
        AgentSettings(_env_file=None, env_name="dev", **urls)


def test_idempotent_fastapi_output_includes_response_metadata() -> None:
    output = IdempotentFastApiActionOutput(
        action_type="operational_escalation",
        dealer_code="SYN-064",
        case_id="case-099",
        summary="Saturación crítica en bahías.",
        recommended_action="Habilitar bahía express de respaldo.",
        idempotency_key="mzd-idem-abc123",
        accepted=False,
        http_status=503,
        degraded=True,
        detail="Servicio FastAPI temporalmente no disponible.",
    )
    assert output.idempotency_key == "mzd-idem-abc123"
    assert output.accepted is False
    assert output.http_status == 503
    assert output.degraded is True
