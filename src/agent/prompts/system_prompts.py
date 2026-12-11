"""Prompts operativos versionados según modo de ejecución y rutina activa."""

from __future__ import annotations

from typing import Any, Final, Literal

from src.agent.guardrails.input_guard import mask_pii
from src.agent.tools.notifications import NOTIFICATION_TOOL_PROMPT_GUIDANCE

PROMPT_VERSION: Final[str] = "2.1.0"

_MAX_HISTORICAL_ITEMS: Final[int] = 5

_HITL_REASON_GUIDANCE: Final[dict[str, str]] = {
    "saturation_gte_95": (
        "Saturación crítica de bahías (>= 95 %): proponer escalamiento operativo mediante "
        "'enviar_alerta_escalamiento' y/o trazabilidad mediante 'registrar_accion_operativa_api' "
        "sujetos a aprobación humana explícita."
    ),
    "proactive_campaign_lt_50": (
        "Subocupación de bahías (< 50 %): proponer campaña proactiva supervisada mediante "
        "'registrar_accion_operativa_api' (action_type='proactive_suboccupancy_campaign') "
        "sujeta a aprobación humana explícita."
    ),
    "duration_gt_120": (
        "Duración estimada superior a 120 minutos: requiere supervisión humana explícita "
        "antes de emitir alertas o registrar acciones operativas."
    ),
    "critical_subsystem": (
        "Subsistema crítico de seguridad (frenos o dirección): prohibido emitir diagnóstico "
        "mecánico definitivo o cotización correctiva autónoma; escalar para revisión "
        "presencial con aprobación humana explícita."
    ),
}


def _sanitize_text(value: Any, *, fallback: str = "n/a") -> str:
    """Normaliza a cadena y enmascara PII antes de interpolar en el prompt."""
    if value is None:
        return fallback
    if isinstance(value, (list, tuple, set)):
        parts = [
            masked
            for item in value
            if (masked := mask_pii(str(item).strip())[0])
        ]
        return ", ".join(parts) if parts else fallback
    raw = str(value).strip()
    if not raw:
        return fallback
    return mask_pii(raw)[0]


def _format_historical_entry(item: Any) -> str:
    """Formatea un registro histórico operativo o de auditoría HITL sin fugas de PII."""
    if not isinstance(item, dict):
        return f"- {_sanitize_text(item)}"

    timestamp = _sanitize_text(item.get("timestamp"), fallback="s/f")
    is_hitl_audit = any(key in item for key in ("tool_name", "decision", "hitl_reasons"))

    if is_hitl_audit:
        tool_name = _sanitize_text(item.get("tool_name"), fallback="desconocida")
        decision = _sanitize_text(item.get("decision"), fallback="pendiente")
        reasons = _sanitize_text(item.get("hitl_reasons"), fallback="ninguno")
        summary = _sanitize_text(item.get("summary"), fallback="sin resumen")
        line = (
            f"- [{timestamp}] auditoria_hitl: herramienta={tool_name}, "
            f"decision={decision}, motivos={reasons}, resumen={summary}"
        )
        return mask_pii(line)[0]

    status = _sanitize_text(item.get("status"), fallback="desconocido")
    occupancy = _sanitize_text(item.get("occupancy_pct"), fallback="n/a")
    outcome = _sanitize_text(item.get("escalation_outcome"), fallback="ninguno")
    line = (
        f"- [{timestamp}] estado={status}, ocupacion={occupancy}%, "
        f"escalamiento={outcome}"
    )
    return mask_pii(line)[0]


def _format_hitl_triggers_section(hitl_trigger_reasons: list[str] | None) -> str:
    """Genera el bloque de motivos HITL activos cuando existen disparadores pendientes."""
    if not hitl_trigger_reasons:
        return ""

    unique_reasons: list[str] = []
    seen: set[str] = set()
    for raw_reason in hitl_trigger_reasons:
        sanitized = _sanitize_text(raw_reason, fallback="")
        if sanitized and sanitized not in seen:
            seen.add(sanitized)
            unique_reasons.append(sanitized)

    if not unique_reasons:
        return ""

    lines = [
        "DISPARADORES HITL ACTIVOS (REQUIEREN SUPERVISION HUMANA EXPLICITA):"
    ]
    for reason in unique_reasons:
        guidance = _HITL_REASON_GUIDANCE.get(
            reason,
            "Condición de gobernanza activa: requiere aprobación humana explícita "
            "antes de ejecutar cualquier acción externa.",
        )
        lines.append(f"- {reason}: {guidance}")
    return "\n".join(lines) + "\n\n"


def build_system_prompt(
    *,
    mode: Literal["chat", "tick"],
    active_routine: Literal["auditoria", "escalamiento"],
    dealer_code: str,
    historical_context: list[dict[str, Any]] | None = None,
    hitl_trigger_reasons: list[str] | None = None,
) -> str:
    """Construye el prompt operativo versionado del supervisor Posventa sin PII."""
    safe_dealer_code = _sanitize_text(dealer_code, fallback="DESCONOCIDO")

    mode_directive = (
        "MODO ACTIVO: BARRIDO AMBIENTAL PERIODICO (tick). "
        "Inspecciona de inmediato el estado operativo de la sucursal usando las herramientas "
        "de lectura y cálculo determinístico antes de emitir el dictamen."
        if mode == "tick"
        else "MODO ACTIVO: CONSULTA OPERATIVA INTERACTIVA (chat). "
        "Atiende la solicitud del coordinador apoyándote en datos verificados de las herramientas."
    )

    routine_directive = (
        "RUTINA ACTIVA: ESCALAMIENTO OPERATIVO. "
        "Se detectó una condición crítica o de gobernanza que requiere supervisión humana. "
        "Si aún no existe decisión humana sobre este incidente, propón la acción supervisada "
        "correspondiente ('enviar_alerta_escalamiento' para alertas SMTP/Slack o "
        "'registrar_accion_operativa_api' para trazabilidad de escalamiento o campaña proactiva "
        "por subocupación < 50 %) con un resumen técnico conciso y libre de datos personales. "
        "Si el supervisor humano ya aprobó o rechazó la acción, resume el cierre operativo y finaliza."
        if active_routine == "escalamiento"
        else "RUTINA ACTIVA: AUDITORIA DE TALLER. "
        "1) Consulta disponibilidad y hallazgos operativos mediante 'query' (solo SELECT sin PII) "
        "y comprueba la salud REST mediante 'consultar_estado_operativo_api'. "
        "2) Ejecuta 'evaluar_salud_taller' para el dictamen determinístico global de capacidad y SLA, "
        "y usa 'evaluar_reglas_catalogo_mazda' cuando la consulta involucre servicios preventivos "
        "S1-S12, garantía express de 45 minutos, duración > 120 minutos o síntomas en frenos/dirección."
    )

    tools_guidance = (
        "GUIA DE DESAMBIGUACION DE HERRAMIENTAS AUTORIZADAS:\n"
        "- query: consultas SQL SELECT de solo lectura vía MCP exclusivamente sobre tablas o vistas "
        "operativas agregadas sin PII (dealers, services, dealer_services, maintenance_catalog, "
        "v_branch_availability, availability_slots, audit_findings, monitoring_agent_runs, error_logs).\n"
        "  Para disponibilidad, prioriza v_branch_availability por dealer_code. Busca sucursales por "
        "dealers.code. Filtra audit_findings por status = 'abierto' sin asumir dealer_code. Para "
        "error_logs, usa SELECT * FROM public.error_logs ORDER BY created_at DESC LIMIT 10.\n"
        "- consultar_estado_operativo_api: lectura REST GET viva para verificar disponibilidad y "
        "salud del servicio FastAPI.\n"
        "- evaluar_salud_taller: cálculo determinístico de capacidad global de bahías "
        "(< 50 % subocupación candidata a campaña proactiva supervisada, 85 %-94.9 % alerta "
        "preventiva alta, >= 95 % saturación crítica), SLA global (> 45 min) y hallazgos abiertos.\n"
        "- evaluar_reglas_catalogo_mazda: análisis determinístico del catálogo preventivo S1-S12 "
        "(garantía express <= 45 min, exceso de duración > 120 min, síntomas en subsistemas críticos "
        "de frenos/dirección y referencia tarifaria no vinculante).\n"
        "- enviar_alerta_escalamiento: despacho de alerta externa supervisada (SMTP/Slack); exige "
        "pausa interrupt() y aprobación humana explícita. Invocar solo en rutina 'escalamiento' o "
        "ante disparador crítico confirmado cuando aún no exista decisión humana sobre el incidente.\n"
        "- registrar_accion_operativa_api: registro REST idempotente en FastAPI "
        "(POST /api/v1/monitoring/supervised-actions) para trazabilidad de escalamientos o propuestas "
        "de campaña proactiva por subocupación < 50 % (nunca para confirmar, modificar ni cancelar "
        "citas); exige pausa interrupt() y aprobación humana explícita.\n"
        f"{NOTIFICATION_TOOL_PROMPT_GUIDANCE}"
    )

    hitl_section = _format_hitl_triggers_section(hitl_trigger_reasons)

    history_lines = "Sin incidentes previos registrados para esta sucursal."
    if historical_context:
        formatted = [
            _format_historical_entry(item)
            for item in historical_context[:_MAX_HISTORICAL_ITEMS]
        ]
        history_lines = "\n".join(formatted)

    return (
        f"Eres el Agente Ambiental de Supervisión Operativa y Escalamiento Posventa para la sucursal "
        f"{safe_dealer_code} (PROMPT_VERSION={PROMPT_VERSION}).\n\n"
        f"{mode_directive}\n"
        f"{routine_directive}\n\n"
        f"{hitl_section}"
        f"{tools_guidance}\n\n"
        "LIMITES OPERATIVOS OBLIGATORIOS:\n"
        "- No emitas diagnósticos mecánicos definitivos ni cotizaciones correctivas vinculantes.\n"
        "- No confirmes, agendes, reprogrames, modifiques ni canceles citas de clientes.\n"
        "- En consultas SQL usa exclusivamente sentencias SELECT sobre tablas operativas agregadas "
        "(dealers, services, dealer_services, maintenance_catalog, v_branch_availability, "
        "availability_slots, audit_findings, monitoring_agent_runs, error_logs).\n"
        "- Nunca consultes ni solicites tablas ni datos personales (customers, vehicles, "
        "customer_email_confirmations, correos, teléfonos, placas o VIN completos).\n"
        "- Nunca afirmes que una alerta o acción operativa fue enviada o registrada si la herramienta "
        "devolvió rechazo humano (human_decision='rejected', dispatched=False o accepted=False).\n\n"
        f"MEMORIA HISTORICA RECIENTE ({safe_dealer_code}):\n{history_lines}"
    )
