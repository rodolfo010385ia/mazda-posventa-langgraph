"""Herramienta propia determinística para evaluar la salud operativa del taller."""

from __future__ import annotations

from typing import Any

from langchain_core.tools import StructuredTool

from src.agent.tools.schemas import WorkshopHealthInput, WorkshopHealthOutput

OCCUPANCY_CRITICAL_THRESHOLD = 95.0
OCCUPANCY_HIGH_WARN_THRESHOLD = 85.0
OCCUPANCY_UNDERUTILIZED_THRESHOLD = 50.0
SLA_WAIT_LIMIT_MINUTES = 45
SLA_WARN_MINUTES = 35


def evaluate_workshop_health(
    dealer_code: str,
    total_slots: int,
    occupied_slots: int,
    critical_findings_count: int = 0,
    max_wait_minutes: int = 0,
    api_reachable: bool = True,
) -> dict[str, Any]:
    """Evalúa reglas de capacidad, hallazgos críticos, SLA de 45 min y salud de API."""
    reasons: list[str] = []
    critical = False
    warning = False
    underutilized = False

    if total_slots == 0:
        occupancy_pct = 0.0
        warning = True
        reasons.append("Sin slots configurados en el periodo consultado (total_slots=0).")
    else:
        effective_occupied = min(occupied_slots, total_slots)
        occupancy_pct = round((effective_occupied / total_slots) * 100.0, 2)
        if occupied_slots > total_slots:
            critical = True
            reasons.append(
                f"Sobrecupo detectado: occupied_slots ({occupied_slots}) supera total_slots ({total_slots})."
            )
            occupancy_pct = round((occupied_slots / total_slots) * 100.0, 2)

        if occupancy_pct >= OCCUPANCY_CRITICAL_THRESHOLD:
            critical = True
            reasons.append(
                f"Saturación crítica de taller: {occupancy_pct}% (>= {OCCUPANCY_CRITICAL_THRESHOLD}%)."
            )
        elif occupancy_pct >= OCCUPANCY_HIGH_WARN_THRESHOLD:
            warning = True
            reasons.append(
                f"Ocupación preventiva alta: {occupancy_pct}% (>= {OCCUPANCY_HIGH_WARN_THRESHOLD}%)."
            )
        elif occupancy_pct < OCCUPANCY_UNDERUTILIZED_THRESHOLD:
            warning = True
            underutilized = True
            reasons.append(
                f"Subutilización de capacidad instalada: {occupancy_pct}% (< {OCCUPANCY_UNDERUTILIZED_THRESHOLD}%). "
                "Sucursal candidata a propuesta supervisada de campaña proactiva por subocupación, "
                "sujeta a aprobación humana HITL antes de cualquier registro externo."
            )

    if critical_findings_count > 0:
        critical = True
        reasons.append(f"Hallazgos operativos críticos abiertos: {critical_findings_count}.")

    if max_wait_minutes > SLA_WAIT_LIMIT_MINUTES:
        critical = True
        reasons.append(
            f"Incumplimiento de SLA de recepción: {max_wait_minutes} min (> {SLA_WAIT_LIMIT_MINUTES} min)."
        )
    elif max_wait_minutes >= SLA_WARN_MINUTES:
        warning = True
        reasons.append(
            f"Tiempo de espera cercano al límite SLA: {max_wait_minutes} min (límite {SLA_WAIT_LIMIT_MINUTES} min)."
        )

    if not api_reachable:
        critical = True
        reasons.append("Servicio REST transaccional no disponible o degradado (503/timeout).")

    if critical:
        status = "critico"
        requires_escalation = True
        recommended_action = (
            "Contingencia crítica: escalar alerta operativa a coordinación de posventa (previa "
            "aprobación humana HITL) para redistribuir carga de bahías y atender incidencias críticas."
        )
    elif warning and underutilized:
        status = "alerta"
        requires_escalation = False
        recommended_action = (
            "Sucursal candidata a propuesta supervisada de campaña proactiva por subocupación (< 50%), "
            "sujeta a aprobación humana HITL antes de cualquier registro o notificación externa."
        )
    elif warning:
        status = "alerta"
        requires_escalation = False
        recommended_action = (
            "Monitoreo preventivo alto: vigilar evolución en el siguiente ciclo operativo y revisar "
            "balanceo de agenda sin escalar aún."
        )
    else:
        status = "normal"
        requires_escalation = False
        reasons.append("Indicadores de ocupación, SLA y disponibilidad dentro de rango operativo normal.")
        recommended_action = "Mantener operación estándar y registro en bitácora de sucursal."

    output = WorkshopHealthOutput(
        dealer_code=dealer_code,
        status=status,
        occupancy_pct=occupancy_pct,
        critical_findings_count=critical_findings_count,
        max_wait_minutes=max_wait_minutes,
        api_reachable=api_reachable,
        requires_escalation=requires_escalation,
        reasons=reasons,
        recommended_action=recommended_action,
    )
    return output.model_dump()


def build_health_evaluation_tool() -> StructuredTool:
    """Construye la herramienta LangChain evaluar_salud_taller desambiguada del catálogo S1-S12."""
    return StructuredTool.from_function(
        func=evaluate_workshop_health,
        name="evaluar_salud_taller",
        description=(
            "Calcula determinísticamente el estado global de salud operativa del taller (normal, "
            "alerta o critico) a partir de slots totales, ocupados, hallazgos críticos, espera "
            "máxima en minutos (SLA 45 min) y disponibilidad del API, distinguiendo campaña "
            "proactiva supervisada por subocupación (< 50%), monitoreo preventivo alto (85%-94.9%) "
            "y contingencia crítica (>= 95% o incumplimiento SLA). Usar esta herramienta para el "
            "estado global de la sucursal; para consultar reglas de servicios preventivos S1-S12, "
            "garantía express de 45 min o síntomas en frenos/dirección usar evaluar_reglas_catalogo_mazda."
        ),
        args_schema=WorkshopHealthInput,
    )
