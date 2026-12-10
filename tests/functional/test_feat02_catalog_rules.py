"""Pruebas funcionales de FEAT-02: invocación StructuredTool, validación y limpieza operativa."""

from __future__ import annotations

from pathlib import Path

from pydantic import ValidationError
import pytest

from src.agent.tools.catalog_rules import build_catalog_rules_tool
from src.agent.tools.health_rules import build_health_evaluation_tool
from src.agent.tools.schemas import (
    CatalogEvaluationInput,
    CatalogEvaluationOutput,
    WorkshopHealthInput,
    WorkshopHealthOutput,
)

REPO_ROOT = Path(__file__).resolve().parents[2]
FORBIDDEN_ACADEMIC_TERMS = (
    "rúbrica",
    "rubrica",
    "unidad 4",
    "unidad 3",
    "infotec",
    "calificación",
    "calificacion",
    "evaluación académica",
)


def test_structured_tools_metadata_and_disambiguation() -> None:
    """Ambas herramientas deben tener nombres, esquemas y descripciones claramente desambiguadas."""
    catalog_tool = build_catalog_rules_tool()
    health_tool = build_health_evaluation_tool()

    assert catalog_tool.name == "evaluar_reglas_catalogo_mazda"
    assert catalog_tool.args_schema is CatalogEvaluationInput
    assert "evaluar_salud_taller" in catalog_tool.description
    assert "s1-s12" in catalog_tool.description.lower()

    assert health_tool.name == "evaluar_salud_taller"
    assert health_tool.args_schema is WorkshopHealthInput
    assert "evaluar_reglas_catalogo_mazda" in health_tool.description
    assert "50%" in health_tool.description


def test_invoke_catalog_rules_tool_happy_and_hitl_paths() -> None:
    """Invoca evaluar_reglas_catalogo_mazda vía StructuredTool.invoke con payloads SYN-064."""
    tool = build_catalog_rules_tool()

    express_raw = tool.invoke(
        {
            "dealer_code": "SYN-064",
            "service_code": "S11",
            "current_occupancy_pct": 70.0,
        }
    )
    express_out = CatalogEvaluationOutput.model_validate(express_raw)
    assert express_out.service_code == "S11"
    assert express_out.estimated_minutes == 30
    assert express_out.reference_price_mxn == pytest.approx(350.0)
    assert express_out.express_45m_eligible is True
    assert express_out.requires_human_approval is False
    assert express_out.hitl_reasons == []

    combined_raw = tool.invoke(
        {
            "dealer_code": "SYN-064",
            "service_code": "S12",
            "reported_symptom": "ruido en frenos delanteros",
            "requested_extra_minutes": 15,
            "current_occupancy_pct": 96.0,
        }
    )
    combined_out = CatalogEvaluationOutput.model_validate(combined_raw)
    assert combined_out.estimated_minutes == 255
    assert combined_out.express_45m_eligible is False
    assert combined_out.exceeds_120m_limit is True
    assert combined_out.critical_safety_flag is True
    assert combined_out.requires_human_approval is True
    assert set(combined_out.hitl_reasons) == {
        "critical_safety_subsystem",
        "duration_exceeds_120m",
        "bay_saturation_gte_95",
    }


def test_invoke_health_evaluation_tool_suboccupancy_and_critical() -> None:
    """Invoca evaluar_salud_taller vía StructuredTool.invoke distinguiendo <50% y crítico."""
    tool = build_health_evaluation_tool()

    under_raw = tool.invoke(
        {
            "dealer_code": "SYN-064",
            "total_slots": 48,
            "occupied_slots": 20,
            "critical_findings_count": 0,
            "max_wait_minutes": 15,
            "api_reachable": True,
        }
    )
    under_out = WorkshopHealthOutput.model_validate(under_raw)
    assert under_out.status == "alerta"
    assert under_out.requires_escalation is False
    assert under_out.occupancy_pct == pytest.approx(41.67)
    assert "campaña proactiva" in under_out.recommended_action.lower()

    crit_raw = tool.invoke(
        {
            "dealer_code": "SYN-064",
            "total_slots": 48,
            "occupied_slots": 46,
            "critical_findings_count": 1,
            "max_wait_minutes": 48,
            "api_reachable": True,
        }
    )
    crit_out = WorkshopHealthOutput.model_validate(crit_raw)
    assert crit_out.status == "critico"
    assert crit_out.requires_escalation is True
    assert "contingencia crítica" in crit_out.recommended_action.lower()


def test_structured_tools_reject_out_of_contract_payloads() -> None:
    """Payloads fuera de contrato (S13, campos extra, dealer_code inválido) deben lanzar ValidationError."""
    catalog_tool = build_catalog_rules_tool()
    health_tool = build_health_evaluation_tool()

    with pytest.raises(ValidationError):
        catalog_tool.invoke({"dealer_code": "SYN-064", "service_code": "S13"})

    with pytest.raises(ValidationError):
        catalog_tool.invoke(
            {
                "dealer_code": "SYN-064",
                "service_code": "S1",
                "campo_no_permitido": "valor",
            }
        )

    with pytest.raises(ValidationError):
        catalog_tool.invoke({"dealer_code": "INVALIDO", "service_code": "S1"})

    with pytest.raises(ValidationError):
        health_tool.invoke(
            {
                "dealer_code": "SYN-064",
                "total_slots": 20,
                "occupied_slots": 10,
                "extra_field": True,
            }
        )


def test_zero_academic_vocabulary_in_feat02_modules() -> None:
    """Escaneo estático: cero vocabulario académico en catalog_rules.py y health_rules.py."""
    targets = (
        REPO_ROOT / "src" / "agent" / "tools" / "catalog_rules.py",
        REPO_ROOT / "src" / "agent" / "tools" / "health_rules.py",
    )
    for py_file in targets:
        lowered = py_file.read_text(encoding="utf-8").lower()
        for term in FORBIDDEN_ACADEMIC_TERMS:
            assert term not in lowered, f"Término académico prohibido '{term}' encontrado en {py_file}"
