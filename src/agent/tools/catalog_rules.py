"""Motor determinístico del catálogo preventivo S1-S12, garantía 45 min y reglas HITL."""

from __future__ import annotations

from collections.abc import Mapping
from dataclasses import dataclass
import re
from types import MappingProxyType
from typing import Any, Final
import unicodedata

from langchain_core.tools import StructuredTool

from src.agent.tools.schemas import (
    CatalogEvaluationInput,
    CatalogEvaluationOutput,
    ServiceCodeLiteral,
)

EXPRESS_45M_LIMIT_MINUTES: Final[int] = 45
MAX_DURATION_WITHOUT_HITL_MINUTES: Final[int] = 120
SATURATION_CRITICAL_PCT: Final[float] = 95.0
SUBOCCUPANCY_CAMPAIGN_PCT: Final[float] = 50.0

NON_BINDING_DISCLAIMER: Final[str] = (
    "Aviso operativo: la tarifa y duración mostradas son referencias tabulares de mantenimiento "
    "preventivo para supervisión de taller; no constituyen diagnóstico mecánico definitivo, "
    "cotización vinculante de reparación correctiva ni confirmación, modificación o cancelación de cita."
)

_CRITICAL_SYMPTOM_PATTERNS: Final[tuple[re.Pattern[str], ...]] = (
    re.compile(r"\bfrenos?\b"),
    re.compile(r"\bbalatas?\b"),
    re.compile(r"\babs\b"),
    re.compile(r"\bpedal\s+esponjoso\b"),
    re.compile(r"\bdireccion\b"),
    re.compile(r"\bvolante\s+trabado\b"),
    re.compile(r"\bcolumna\b"),
    re.compile(r"\bfuga\s+(?:de\s+)?liquido\s+de\s+frenos?\b"),
)


@dataclass(frozen=True, slots=True)
class CatalogItemSpec:
    """Especificación tabular inmutable de un servicio preventivo del catálogo S1-S12."""

    service_code: ServiceCodeLiteral
    service_name: str
    estimated_minutes: int
    reference_price_mxn: float
    critical_subsystem: str | None = None

    @property
    def express_45m_standard(self) -> bool:
        """Indica si el servicio base califica para garantía express <= 45 min."""
        return (
            self.estimated_minutes <= EXPRESS_45M_LIMIT_MINUTES
            and self.critical_subsystem is None
        )


_CATALOG_ITEMS: dict[ServiceCodeLiteral, CatalogItemSpec] = {
    "S1": CatalogItemSpec("S1", "Cambio de aceite y filtro", 45, 1450.00, None),
    "S2": CatalogItemSpec("S2", "Rotación y balanceo de neumáticos", 40, 650.00, None),
    "S3": CatalogItemSpec("S3", "Reemplazo de filtro de aire del motor", 20, 520.00, None),
    "S4": CatalogItemSpec("S4", "Reemplazo de filtro de cabina", 20, 480.00, None),
    "S5": CatalogItemSpec("S5", "Inspección y servicio de frenos", 75, 1850.00, "frenos"),
    "S6": CatalogItemSpec("S6", "Cambio de líquido de frenos", 60, 1100.00, "frenos"),
    "S7": CatalogItemSpec("S7", "Alineación e inspección de dirección", 90, 1250.00, "direccion"),
    "S8": CatalogItemSpec("S8", "Cambio de bujías", 90, 2400.00, None),
    "S9": CatalogItemSpec("S9", "Servicio de refrigerante", 100, 1750.00, None),
    "S10": CatalogItemSpec("S10", "Servicio de transmisión automática", 150, 4200.00, None),
    "S11": CatalogItemSpec("S11", "Revisión de batería y sistema de carga", 30, 350.00, None),
    "S12": CatalogItemSpec("S12", "Mantenimiento mayor programado", 240, 7900.00, None),
}

MAZDA_PREVENTIVE_CATALOG: Mapping[ServiceCodeLiteral, CatalogItemSpec] = MappingProxyType(_CATALOG_ITEMS)


def _normalize_text(text: str) -> str:
    """Normaliza a minúsculas sin acentos y con espacios simples para detección determinística."""
    decomposed = unicodedata.normalize("NFD", text)
    stripped = "".join(ch for ch in decomposed if unicodedata.category(ch) != "Mn")
    return re.sub(r"\s+", " ", stripped).strip().lower()


def _has_critical_safety_symptom(reported_symptom: str | None) -> bool:
    """Detecta términos de subsistemas críticos de seguridad (frenos o dirección) en síntomas."""
    if not reported_symptom:
        return False
    normalized = _normalize_text(reported_symptom)
    return any(pattern.search(normalized) for pattern in _CRITICAL_SYMPTOM_PATTERNS)


def _build_operational_guidance(
    *,
    spec: CatalogItemSpec,
    estimated_minutes: int,
    express_45m_eligible: bool,
    exceeds_120m_limit: bool,
    critical_safety_flag: bool,
    proactive_campaign_candidate: bool,
    hitl_reasons: list[str],
    current_occupancy_pct: float | None,
) -> str:
    """Redacta la guía operativa determinística acorde a las reglas activadas."""
    directives: list[str] = []

    if critical_safety_flag:
        directives.append(
            "Subsistema crítico de seguridad detectado (frenos o dirección): queda prohibido emitir "
            "diagnóstico mecánico definitivo o cotización correctiva autónoma; canalizar a revisión "
            "presencial con aprobación humana HITL."
        )

    if exceeds_120m_limit:
        directives.append(
            f"Duración total estimada ({estimated_minutes} min) supera el límite de "
            f"{MAX_DURATION_WITHOUT_HITL_MINUTES} min; requiere planeación de bahía y aprobación humana HITL."
        )

    if "bay_saturation_gte_95" in hitl_reasons and current_occupancy_pct is not None:
        directives.append(
            f"Saturación crítica de bahías ({current_occupancy_pct:.2f}% >= {SATURATION_CRITICAL_PCT:.0f}%); "
            "escalar redistribución de carga operativa con aprobación humana HITL."
        )

    if proactive_campaign_candidate and current_occupancy_pct is not None:
        directives.append(
            f"Subocupación de bahías ({current_occupancy_pct:.2f}% < {SUBOCCUPANCY_CAMPAIGN_PCT:.0f}%); "
            "sucursal candidata a propuesta supervisada de campaña proactiva, sujeta a aprobación humana HITL "
            "antes de cualquier registro externo."
        )

    if not directives:
        if express_45m_eligible:
            directives.append(
                f"Servicio preventivo {spec.service_code} ({spec.service_name}) elegible para garantía "
                f"express de {EXPRESS_45M_LIMIT_MINUTES} min ({estimated_minutes} min estimados) sin "
                "escalamiento HITL."
            )
        else:
            directives.append(
                f"Servicio preventivo {spec.service_code} ({spec.service_name}) con duración estimada de "
                f"{estimated_minutes} min; no aplica garantía express de {EXPRESS_45M_LIMIT_MINUTES} min, "
                "operación en agenda estándar sin escalamiento HITL."
            )

    return " ".join(directives)


def evaluate_catalog_service_rules(
    dealer_code: str = "SYN-064",
    service_code: ServiceCodeLiteral = "S1",
    reported_symptom: str | None = None,
    requested_extra_minutes: int = 0,
    current_occupancy_pct: float | None = None,
) -> dict[str, Any]:
    """Evalúa determinísticamente catálogo S1-S12, garantía 45 min, >120 min, frenos/dirección y ocupación."""
    validated_input = CatalogEvaluationInput(
        dealer_code=dealer_code,
        service_code=service_code,
        reported_symptom=reported_symptom,
        requested_extra_minutes=requested_extra_minutes,
        current_occupancy_pct=current_occupancy_pct,
    )
    spec = MAZDA_PREVENTIVE_CATALOG[validated_input.service_code]
    estimated_minutes = spec.estimated_minutes + validated_input.requested_extra_minutes

    critical_safety_flag = (spec.critical_subsystem is not None) or _has_critical_safety_symptom(
        validated_input.reported_symptom
    )
    express_45m_eligible = (estimated_minutes <= EXPRESS_45M_LIMIT_MINUTES) and (not critical_safety_flag)
    exceeds_120m_limit = estimated_minutes > MAX_DURATION_WITHOUT_HITL_MINUTES

    hitl_reasons: list[str] = []
    proactive_campaign_candidate = False

    if critical_safety_flag:
        hitl_reasons.append("critical_safety_subsystem")

    if exceeds_120m_limit:
        hitl_reasons.append("duration_exceeds_120m")

    if validated_input.current_occupancy_pct is not None:
        if validated_input.current_occupancy_pct >= SATURATION_CRITICAL_PCT:
            hitl_reasons.append("bay_saturation_gte_95")
        elif validated_input.current_occupancy_pct < SUBOCCUPANCY_CAMPAIGN_PCT:
            proactive_campaign_candidate = True
            hitl_reasons.append("proactive_suboccupancy_campaign_lt_50")

    requires_human_approval = bool(hitl_reasons)
    operational_guidance = _build_operational_guidance(
        spec=spec,
        estimated_minutes=estimated_minutes,
        express_45m_eligible=express_45m_eligible,
        exceeds_120m_limit=exceeds_120m_limit,
        critical_safety_flag=critical_safety_flag,
        proactive_campaign_candidate=proactive_campaign_candidate,
        hitl_reasons=hitl_reasons,
        current_occupancy_pct=validated_input.current_occupancy_pct,
    )

    output = CatalogEvaluationOutput(
        dealer_code=validated_input.dealer_code,
        service_code=spec.service_code,
        service_name=spec.service_name,
        estimated_minutes=estimated_minutes,
        reference_price_mxn=spec.reference_price_mxn,
        express_45m_eligible=express_45m_eligible,
        exceeds_120m_limit=exceeds_120m_limit,
        critical_safety_flag=critical_safety_flag,
        proactive_campaign_candidate=proactive_campaign_candidate,
        requires_human_approval=requires_human_approval,
        hitl_reasons=hitl_reasons,
        operational_guidance=operational_guidance,
        non_binding_disclaimer=NON_BINDING_DISCLAIMER,
    )
    return output.model_dump()


def build_catalog_rules_tool() -> StructuredTool:
    """Construye la herramienta LangChain evaluar_reglas_catalogo_mazda."""
    return StructuredTool.from_function(
        func=evaluate_catalog_service_rules,
        name="evaluar_reglas_catalogo_mazda",
        description=(
            "Evalúa determinísticamente un servicio específico del catálogo preventivo S1-S12: "
            "tarifa tabular de referencia, duración estimada, elegibilidad para garantía express "
            "<= 45 min, exceso > 120 min, banderas de subsistemas críticos de seguridad (frenos o "
            "dirección) y motivos de aprobación humana HITL según ocupación opcional. Usar esta "
            "herramienta para consultas sobre servicios S1-S12 o síntomas reportados; usar "
            "evaluar_salud_taller únicamente para el dictamen global de capacidad, hallazgos, SLA "
            "de espera y disponibilidad del API de la sucursal."
        ),
        args_schema=CatalogEvaluationInput,
    )
