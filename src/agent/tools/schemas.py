"""Contratos Pydantic v2 estrictos para las herramientas del agente operativo."""

from __future__ import annotations

from typing import Literal

from pydantic import BaseModel, ConfigDict, Field

DEALER_CODE_REGEX = r"^[A-Z]{3}-\d{3}$"


class SqlReadQueryInput(BaseModel):
    """Contrato de entrada para consultas SQL de solo lectura vía MCP."""

    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)

    sql: str = Field(
        ...,
        min_length=10,
        max_length=2000,
        description=(
            "Sentencia SQL exclusivamente SELECT sobre tablas operativas sin PII "
            "(dealers, services, dealer_services, maintenance_catalog, v_branch_availability, "
            "availability_slots, audit_findings, monitoring_agent_runs, error_logs)."
        ),
    )


class OperationalApiInput(BaseModel):
    """Contrato de entrada para verificar el servicio REST Posventa (FastAPI)."""

    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)

    dealer_code: str = Field(
        default="SYN-064",
        pattern=DEALER_CODE_REGEX,
        description="Código de sucursal a consultar (ej. SYN-064).",
    )
    endpoint: Literal["/health", "/api/v1/monitoring/summary"] = Field(
        default="/health",
        description="Ruta GET permitida en el servicio REST Posventa.",
    )


class WorkshopHealthInput(BaseModel):
    """Contrato de entrada para evaluar determinísticamente la salud del taller."""

    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)

    dealer_code: str = Field(..., pattern=DEALER_CODE_REGEX, description="Código de sucursal (ej. SYN-064).")
    total_slots: int = Field(..., ge=0, le=10000, description="Capacidad total de bahías/slots del periodo.")
    occupied_slots: int = Field(..., ge=0, le=10000, description="Slots ocupados o con retención activa.")
    critical_findings_count: int = Field(
        default=0, ge=0, le=1000, description="Cantidad de hallazgos operativos críticos abiertos."
    )
    max_wait_minutes: int = Field(
        default=0, ge=0, le=1440, description="Tiempo máximo de espera registrado en minutos (SLA = 45 min)."
    )
    api_reachable: bool = Field(
        default=True, description="Indica si el servicio REST transaccional respondió saludable."
    )


class WorkshopHealthOutput(BaseModel):
    """Dictamen determinístico producido por evaluar_salud_taller."""

    model_config = ConfigDict(extra="forbid")

    dealer_code: str
    status: Literal["normal", "alerta", "critico"]
    occupancy_pct: float
    critical_findings_count: int
    max_wait_minutes: int
    api_reachable: bool
    requires_escalation: bool
    reasons: list[str]
    recommended_action: str


class EscalationAlertInput(BaseModel):
    """Contrato de entrada para escalamiento externo sujeto a aprobación humana interrupt()."""

    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)

    dealer_code: str = Field(..., pattern=DEALER_CODE_REGEX, description="Código de sucursal afectada.")
    severity: Literal["alta", "critica"] = Field(..., description="Severidad del incidente operativo.")
    title: str = Field(..., min_length=10, max_length=120, description="Título ejecutivo sin PII.")
    summary: str = Field(..., min_length=20, max_length=800, description="Resumen técnico de indicadores sin PII.")
    recommended_action: str = Field(
        ..., min_length=10, max_length=400, description="Acción operativa sugerida al coordinador."
    )
    channel: Literal["smtp", "slack"] = Field(default="smtp", description="Canal externo de notificación.")


ServiceCodeLiteral = Literal["S1", "S2", "S3", "S4", "S5", "S6", "S7", "S8", "S9", "S10", "S11", "S12"]


class CatalogEvaluationInput(BaseModel):
    """Datos para consultar las reglas del catálogo preventivo."""

    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)

    dealer_code: str = Field(default="SYN-064", pattern=DEALER_CODE_REGEX)
    service_code: ServiceCodeLiteral
    reported_symptom: str | None = Field(default=None, max_length=300)
    requested_extra_minutes: int = Field(default=0, ge=0, le=600)
    current_occupancy_pct: float | None = Field(default=None, ge=0.0, le=200.0)


class CatalogEvaluationOutput(BaseModel):
    """Referencias preventivas y criterios de escalamiento del servicio."""

    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)

    dealer_code: str = Field(pattern=DEALER_CODE_REGEX)
    service_code: ServiceCodeLiteral
    service_name: str
    estimated_minutes: int
    reference_price_mxn: float
    express_45m_eligible: bool
    exceeds_120m_limit: bool
    critical_safety_flag: bool
    proactive_campaign_candidate: bool
    requires_human_approval: bool
    hitl_reasons: list[str]
    operational_guidance: str
    non_binding_disclaimer: str


class IdempotentFastApiActionInput(BaseModel):
    """Datos de la acción operativa supervisada que se registra por FastAPI."""

    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)

    action_type: Literal["operational_escalation", "proactive_suboccupancy_campaign"]
    dealer_code: str = Field(pattern=DEALER_CODE_REGEX)
    case_id: str
    summary: str
    recommended_action: str


class IdempotentFastApiActionOutput(IdempotentFastApiActionInput):
    """Resultado tipado de la acción operativa supervisada registrada por FastAPI."""

    idempotency_key: str = Field(
        default="",
        description="Clave SHA-256 determinística enviada en el header Idempotency-Key (mzd-idem-...).",
    )
    accepted: bool = Field(
        default=True,
        description="True cuando el endpoint REST aceptó o registró la acción supervisada.",
    )
    http_status: int | None = Field(
        default=200,
        description="Código HTTP devuelto por FastAPI o None ante error de transporte/timeout.",
    )
    degraded: bool = Field(
        default=False,
        description="True cuando la operación cerró en degradación controlada (ej. HTTP 503 o timeout).",
    )
    detail: str = Field(
        default="",
        description="Mensaje técnico sanitizado sin PII sobre el resultado de la llamada REST.",
    )
