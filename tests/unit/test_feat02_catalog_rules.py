"""Pruebas unitarias de FEAT-02: catálogo S1-S12, SLA 45 min, >120 min, seguridad y salud de taller."""

from __future__ import annotations

from pathlib import Path
import re

import pytest

from src.agent.tools.catalog_rules import (
    MAZDA_PREVENTIVE_CATALOG,
    NON_BINDING_DISCLAIMER,
    evaluate_catalog_service_rules,
)
from src.agent.tools.health_rules import evaluate_workshop_health
from src.agent.tools.schemas import ServiceCodeLiteral

REPO_ROOT = Path(__file__).resolve().parents[2]
SEED_SQL_PATH = REPO_ROOT / "infra" / "seed" / "01_schema_and_seed_syn064.sql"


def _parse_seed_catalog() -> dict[str, tuple[str, int, float, str | None]]:
    """Extrae servicios y catálogo de 01_schema_and_seed_syn064.sql para validar paridad 1:1."""
    sql = SEED_SQL_PATH.read_text(encoding="utf-8")

    service_names = dict(
        re.findall(r"\('(S\d+)',\s*'([^']+)',\s*'preventivo'\)", sql)
    )
    catalog_rows = re.findall(
        r"\('(S\d+)',\s*(\d+),\s*(\d+\.\d+),\s*(NULL|'[^']+')\)",
        sql,
    )
    parsed: dict[str, tuple[str, int, float, str | None]] = {}
    for code, minutes_str, price_str, subsystem_raw in catalog_rows:
        subsystem = None if subsystem_raw == "NULL" else subsystem_raw.strip("'")
        parsed[code] = (
            service_names[code],
            int(minutes_str),
            float(price_str),
            subsystem,
        )
    return parsed


def test_catalog_has_all_12_services_and_matches_seed_sql_1_to_1() -> None:
    """MAZDA_PREVENTIVE_CATALOG debe contener S1-S12 inmutables y alineados 1:1 con el seed SQL."""
    expected_codes: tuple[ServiceCodeLiteral, ...] = (
        "S1", "S2", "S3", "S4", "S5", "S6", "S7", "S8", "S9", "S10", "S11", "S12"
    )
    assert tuple(MAZDA_PREVENTIVE_CATALOG.keys()) == expected_codes

    seed_catalog = _parse_seed_catalog()
    assert set(seed_catalog.keys()) == set(expected_codes)

    for code in expected_codes:
        spec = MAZDA_PREVENTIVE_CATALOG[code]
        seed_name, seed_minutes, seed_price, seed_subsystem = seed_catalog[code]
        assert spec.service_code == code
        assert spec.service_name == seed_name
        assert spec.estimated_minutes == seed_minutes
        assert spec.estimated_minutes > 0
        assert spec.reference_price_mxn == pytest.approx(seed_price)
        assert spec.reference_price_mxn >= 0.0
        assert spec.critical_subsystem == seed_subsystem

    with pytest.raises(TypeError):
        MAZDA_PREVENTIVE_CATALOG["S1"] = MAZDA_PREVENTIVE_CATALOG["S2"]  # type: ignore[index]


@pytest.mark.parametrize(
    ("service_code", "expected_express", "expected_exceeds_120", "expected_critical", "expected_hitl"),
    [
        ("S1", True, False, False, False),
        ("S2", True, False, False, False),
        ("S3", True, False, False, False),
        ("S4", True, False, False, False),
        ("S5", False, False, True, True),
        ("S6", False, False, True, True),
        ("S7", False, False, True, True),
        ("S8", False, False, False, False),
        ("S9", False, False, False, False),
        ("S10", False, True, False, True),
        ("S11", True, False, False, False),
        ("S12", False, True, False, True),
    ],
)
def test_evaluate_all_12_catalog_services_baseline(
    service_code: ServiceCodeLiteral,
    expected_express: bool,
    expected_exceeds_120: bool,
    expected_critical: bool,
    expected_hitl: bool,
) -> None:
    """Evalúa los 12 códigos S1-S12 verificando flags, disclaimer y coherencia HITL."""
    result = evaluate_catalog_service_rules(dealer_code="SYN-064", service_code=service_code)

    assert result["dealer_code"] == "SYN-064"
    assert result["service_code"] == service_code
    assert result["express_45m_eligible"] is expected_express
    assert result["exceeds_120m_limit"] is expected_exceeds_120
    assert result["critical_safety_flag"] is expected_critical
    assert result["proactive_campaign_candidate"] is False
    assert result["requires_human_approval"] is expected_hitl
    assert result["non_binding_disclaimer"] == NON_BINDING_DISCLAIMER
    assert "no constituyen diagnóstico mecánico definitivo" in result["non_binding_disclaimer"].lower()
    assert "cotización vinculante" in result["non_binding_disclaimer"].lower()


def test_duration_boundaries_45_vs_46_and_120_vs_121() -> None:
    """Verifica fronteras exactas de garantía express (45 vs 46 min) y límite HITL (120 vs 121 min)."""
    at_45 = evaluate_catalog_service_rules("SYN-064", "S1", requested_extra_minutes=0)
    assert at_45["estimated_minutes"] == 45
    assert at_45["express_45m_eligible"] is True
    assert at_45["exceeds_120m_limit"] is False
    assert at_45["requires_human_approval"] is False

    at_46 = evaluate_catalog_service_rules("SYN-064", "S1", requested_extra_minutes=1)
    assert at_46["estimated_minutes"] == 46
    assert at_46["express_45m_eligible"] is False
    assert at_46["exceeds_120m_limit"] is False
    assert at_46["requires_human_approval"] is False

    at_120 = evaluate_catalog_service_rules("SYN-064", "S9", requested_extra_minutes=20)
    assert at_120["estimated_minutes"] == 120
    assert at_120["exceeds_120m_limit"] is False
    assert at_120["requires_human_approval"] is False
    assert "duration_exceeds_120m" not in at_120["hitl_reasons"]

    at_121 = evaluate_catalog_service_rules("SYN-064", "S9", requested_extra_minutes=21)
    assert at_121["estimated_minutes"] == 121
    assert at_121["exceeds_120m_limit"] is True
    assert at_121["requires_human_approval"] is True
    assert "duration_exceeds_120m" in at_121["hitl_reasons"]


@pytest.mark.parametrize(
    "symptom",
    [
        "ruido en frenos delanteros",
        "dirección dura al girar",
        "direccion con juego lateral",
        "testigo ABS encendido en tablero",
        "pedal esponjoso al frenar",
        "volante trabado al encender",
        "fuga líquido de frenos en rueda",
        "fuga liquido de frenos trasera",
        "desgaste severo de balata",
        "golpeteo en columna",
    ],
)
def test_critical_safety_symptoms_on_s1_block_express_and_force_hitl(symptom: str) -> None:
    """Síntomas críticos en S1 deben anular express 45m, exigir HITL y prohibir cotización correctiva."""
    result = evaluate_catalog_service_rules("SYN-064", "S1", reported_symptom=symptom)

    assert result["critical_safety_flag"] is True
    assert result["express_45m_eligible"] is False
    assert result["requires_human_approval"] is True
    assert "critical_safety_subsystem" in result["hitl_reasons"]
    guidance_lower = result["operational_guidance"].lower()
    assert "prohibido" in guidance_lower
    assert "cotización correctiva" in guidance_lower
    assert "aprobación humana" in guidance_lower
    assert result["non_binding_disclaimer"] == NON_BINDING_DISCLAIMER


def test_non_critical_symptom_has_no_false_positive() -> None:
    """Palabras como 'absorber' o síntomas menores de cabina no deben disparar critical_safety_flag."""
    result = evaluate_catalog_service_rules(
        "SYN-064",
        "S1",
        reported_symptom="vibración leve al absorber topes en guantera",
    )
    assert result["critical_safety_flag"] is False
    assert result["express_45m_eligible"] is True
    assert result["requires_human_approval"] is False
    assert result["hitl_reasons"] == []


@pytest.mark.parametrize(
    ("occupancy_pct", "expected_campaign", "expected_hitl", "expected_reason"),
    [
        (49.9, True, True, "proactive_suboccupancy_campaign_lt_50"),
        (50.0, False, False, None),
        (85.0, False, False, None),
        (94.9, False, False, None),
        (95.0, False, True, "bay_saturation_gte_95"),
    ],
)
def test_catalog_occupancy_boundaries(
    occupancy_pct: float,
    expected_campaign: bool,
    expected_hitl: bool,
    expected_reason: str | None,
) -> None:
    """Verifica fronteras de ocupación 49.9%, 50.0%, 85.0%, 94.9% y 95.0% en reglas de catálogo."""
    result = evaluate_catalog_service_rules("SYN-064", "S1", current_occupancy_pct=occupancy_pct)

    assert result["proactive_campaign_candidate"] is expected_campaign
    assert result["requires_human_approval"] is expected_hitl
    if expected_reason is None:
        assert result["hitl_reasons"] == []
    else:
        assert expected_reason in result["hitl_reasons"]


def test_evaluate_workshop_health_exact_boundaries() -> None:
    """Verifica fronteras exactas de salud de taller y retrocompatibilidad de <50%."""
    # 0 slots
    zero_slots = evaluate_workshop_health("SYN-064", total_slots=0, occupied_slots=0)
    assert zero_slots["status"] == "alerta"
    assert zero_slots["occupancy_pct"] == 0.0
    assert zero_slots["requires_escalation"] is False

    # Sobrecupo 21/20
    overbooked = evaluate_workshop_health("SYN-064", total_slots=20, occupied_slots=21)
    assert overbooked["status"] == "critico"
    assert overbooked["occupancy_pct"] == 105.0
    assert overbooked["requires_escalation"] is True

    # Subocupación 49.9% -> alerta, requires_escalation=False, campaña proactiva HITL explícita
    under_49_9 = evaluate_workshop_health("SYN-064", total_slots=1000, occupied_slots=499)
    assert under_49_9["status"] == "alerta"
    assert under_49_9["occupancy_pct"] == 49.9
    assert under_49_9["requires_escalation"] is False
    assert "campaña proactiva" in under_49_9["recommended_action"].lower()
    assert "hitl" in under_49_9["recommended_action"].lower()
    assert any("campaña proactiva" in r.lower() for r in under_49_9["reasons"])

    # Frontera 50.0% -> normal
    at_50 = evaluate_workshop_health("SYN-064", total_slots=20, occupied_slots=10)
    assert at_50["status"] == "normal"
    assert at_50["occupancy_pct"] == 50.0
    assert at_50["requires_escalation"] is False

    # Frontera 85.0% y 94.9% -> alerta monitoreo preventivo alto (sin campaña proactiva)
    for total, occupied, pct in ((20, 17, 85.0), (1000, 949, 94.9)):
        high_warn = evaluate_workshop_health("SYN-064", total_slots=total, occupied_slots=occupied)
        assert high_warn["status"] == "alerta"
        assert high_warn["occupancy_pct"] == pct
        assert high_warn["requires_escalation"] is False
        assert "monitoreo preventivo alto" in high_warn["recommended_action"].lower()
        assert "campaña proactiva" not in high_warn["recommended_action"].lower()

    # Frontera 95.0% -> critico
    at_95 = evaluate_workshop_health("SYN-064", total_slots=20, occupied_slots=19)
    assert at_95["status"] == "critico"
    assert at_95["occupancy_pct"] == 95.0
    assert at_95["requires_escalation"] is True

    # SLA 45 min vs 46 min
    sla_45 = evaluate_workshop_health("SYN-064", total_slots=20, occupied_slots=12, max_wait_minutes=45)
    assert sla_45["status"] == "alerta"
    assert sla_45["requires_escalation"] is False

    sla_46 = evaluate_workshop_health("SYN-064", total_slots=20, occupied_slots=12, max_wait_minutes=46)
    assert sla_46["status"] == "critico"
    assert sla_46["requires_escalation"] is True

    # API caída
    api_down = evaluate_workshop_health(
        "SYN-064", total_slots=20, occupied_slots=12, max_wait_minutes=15, api_reachable=False
    )
    assert api_down["status"] == "critico"
    assert api_down["requires_escalation"] is True
