"""Prompts operativos del sistema según modo de ejecución y rutina activa."""

from __future__ import annotations

from typing import Any, Literal


def build_system_prompt(
    *,
    mode: Literal["chat", "tick"],
    active_routine: Literal["auditoria", "escalamiento"],
    dealer_code: str,
    historical_context: list[dict[str, Any]] | None = None,
) -> str:
    """Construye el prompt operativo del supervisor Posventa sin datos personales."""
    mode_directive = (
        "MODO ACTIVO: BARRIDO AMBIENTAL PERIODICO (tick). "
        "Inspecciona de inmediato el estado operativo de la sucursal usando las herramientas de lectura "
        "y cálculo antes de emitir el dictamen."
        if mode == "tick"
        else "MODO ACTIVO: CONSULTA OPERATIVA INTERACTIVA (chat). "
        "Atiende la solicitud del coordinador apoyándote en datos verificados de las herramientas."
    )

    routine_directive = (
        "RUTINA ACTIVA: ESCALAMIENTO OPERATIVO. "
        "Se detectó una condición crítica que requiere notificación supervisada. "
        "Si aún no se ha despachado ni rechazado la alerta para este incidente, invoca "
        "'enviar_alerta_escalamiento' con un resumen técnico conciso y libre de datos personales. "
        "Si el operador humano ya aprobó o rechazó la alerta, resume el cierre operativo y finaliza."
        if active_routine == "escalamiento"
        else "RUTINA ACTIVA: AUDITORIA DE TALLER. "
        "1) Consulta disponibilidad/hallazgos en base de datos ('query' solo SELECT sobre tablas operativas sin PII) "
        "y el estado del servicio REST ('consultar_estado_operativo_api'). "
        "2) Evalúa siempre los indicadores con 'evaluar_salud_taller' para obtener el dictamen determinístico."
    )

    history_lines = "Sin incidentes previos registrados para esta sucursal."
    if historical_context:
        formatted = [
            f"- [{item.get('timestamp', 's/f')}] estado={item.get('status', 'desconocido')}, "
            f"ocupacion={item.get('occupancy_pct', 'n/a')}%, escalamiento={item.get('escalation_outcome', 'ninguno')}"
            for item in historical_context[:3]
        ]
        history_lines = "\n".join(formatted)

    return (
        f"Eres el Agente Ambiental de Supervisión Operativa y Escalamiento Posventa para la sucursal {dealer_code}.\n\n"
        f"{mode_directive}\n"
        f"{routine_directive}\n\n"
        "LIMITES OPERATIVOS OBLIGATORIOS:\n"
        "- No emitas diagnósticos mecánicos definitivos ni cotizaciones vinculantes de reparaciones.\n"
        "- No confirmes, modifiques ni canceles citas de clientes.\n"
        "- En consultas SQL usa exclusivamente sentencias SELECT sobre tablas operativas agregadas "
        "(dealers, services, dealer_services, maintenance_catalog, v_branch_availability, "
        "availability_slots, audit_findings, monitoring_agent_runs, error_logs).\n"
        "- Nunca consultes ni solicites datos personales (customers, vehicles, correos, teléfonos o VIN completos).\n"
        "- Nunca asumas que una alerta externa fue enviada si la herramienta no confirmó su despacho.\n\n"
        f"MEMORIA HISTORICA RECIENTE ({dealer_code}):\n{history_lines}"
    )
