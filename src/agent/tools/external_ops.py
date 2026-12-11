"""Conectores externos controlados: lectura REST FastAPI y despacho de alertas SMTP/Slack."""

from __future__ import annotations

from datetime import datetime, timezone
from email.message import EmailMessage
import smtplib
import ssl
from typing import Any, Literal

import httpx
from langchain_core.tools import StructuredTool

from src.agent.config.settings import AgentSettings
from src.agent.guardrails.input_guard import mask_pii
from src.agent.tools.fastapi_client import PosventaFastApiClient
from src.agent.tools.schemas import EscalationAlertInput, OperationalApiInput


def check_operational_api_status(
    settings: AgentSettings,
    dealer_code: str = "SYN-064",
    endpoint: Literal["/health", "/api/v1/monitoring/summary"] = "/health",
    transport: httpx.BaseTransport | None = None,
) -> dict[str, Any]:
    """Consulta el servicio REST Posventa delegando en PosventaFastApiClient."""
    client = PosventaFastApiClient(settings, transport)
    return client.get_operational_status(dealer_code=dealer_code, endpoint=endpoint)


def dispatch_escalation_alert(
    settings: AgentSettings,
    *,
    dealer_code: str,
    severity: Literal["alta", "critica"],
    title: str,
    summary: str,
    recommended_action: str,
    channel: Literal["smtp", "slack"] = "smtp",
) -> dict[str, Any]:
    """Despacha la alerta operativa previamente aprobada por un supervisor humano."""
    clean_title, _ = mask_pii(title)
    clean_summary, _ = mask_pii(summary)
    clean_action, _ = mask_pii(recommended_action)
    dispatched_at = datetime.now(timezone.utc).isoformat()

    if channel == "slack":
        webhook = (
            settings.slack_alert_webhook_url.get_secret_value().strip()
            if settings.slack_alert_webhook_url
            else ""
        )
        if not webhook:
            return {
                "dispatched": False,
                "channel": "slack",
                "dealer_code": dealer_code,
                "error": "slack_webhook_not_configured",
                "detail": "SLACK_ALERT_WEBHOOK_URL no está configurada.",
            }
        payload = {
            "text": (
                f"*[{severity.upper()}] Escalamiento Posventa {dealer_code}* — {clean_title}\n"
                f"• Resumen: {clean_summary}\n"
                f"• Acción sugerida: {clean_action}"
            )
        }
        try:
            with httpx.Client(timeout=settings.http_timeout_seconds) as client:
                resp = client.post(webhook, json=payload)
            if resp.status_code == 503:
                return {
                    "dispatched": False,
                    "channel": "slack",
                    "dealer_code": dealer_code,
                    "http_status": 503,
                    "error": "service_unavailable",
                    "detail": "Canal Slack devolvió HTTP 503.",
                }
            resp.raise_for_status()
            return {
                "dispatched": True,
                "channel": "slack",
                "dealer_code": dealer_code,
                "severity": severity,
                "dispatched_at": dispatched_at,
            }
        except httpx.HTTPError as exc:
            # El mensaje de httpx incluye la URL del webhook, que es un secreto.
            err_msg, _ = mask_pii(str(exc).replace(webhook, "[REDACTED_WEBHOOK]"))
            return {
                "dispatched": False,
                "channel": "slack",
                "dealer_code": dealer_code,
                "error": "slack_dispatch_failed",
                "detail": err_msg[:240],
            }

    msg = EmailMessage()
    msg["Subject"] = f"[{severity.upper()}] Alerta Operativa Posventa {dealer_code}: {clean_title}"
    msg["From"] = settings.smtp_from
    msg["To"] = settings.alert_recipient_email
    msg.set_content(
        f"Sucursal: {dealer_code}\n"
        f"Severidad: {severity}\n"
        f"Fecha UTC: {dispatched_at}\n\n"
        f"Resumen operativo:\n{clean_summary}\n\n"
        f"Acción recomendada:\n{clean_action}\n"
    )

    try:
        connection = {
            "host": settings.smtp_host, "port": settings.smtp_port, "timeout": settings.smtp_timeout_seconds,
        }
        if settings.smtp_use_ssl:
            session = smtplib.SMTP_SSL(**connection, context=ssl.create_default_context())
        else:
            session = smtplib.SMTP(**connection)
        with session as smtp:
            if settings.smtp_use_tls and not settings.smtp_use_ssl:
                smtp.starttls()
            if settings.smtp_user and settings.smtp_password:
                smtp.login(settings.smtp_user, settings.smtp_password.get_secret_value())
            smtp.send_message(msg)
        return {
            "dispatched": True,
            "channel": "smtp",
            "dealer_code": dealer_code,
            "severity": severity,
            "recipient": mask_pii(settings.alert_recipient_email)[0],
            "dispatched_at": dispatched_at,
        }
    except (OSError, ValueError):
        return {
            "dispatched": False,
            "channel": "smtp",
            "dealer_code": dealer_code,
            "error": "smtp_dispatch_failed",
            "detail": "El proveedor SMTP no confirmó el despacho.",
        }


def build_operational_api_tool(
    settings: AgentSettings,
    transport: httpx.BaseTransport | None = None,
) -> StructuredTool:
    """Construye la herramienta de lectura REST consultar_estado_operativo_api."""

    def _fn(
        dealer_code: str = "SYN-064",
        endpoint: Literal["/health", "/api/v1/monitoring/summary"] = "/health",
    ) -> dict[str, Any]:
        return check_operational_api_status(
            settings, dealer_code=dealer_code, endpoint=endpoint, transport=transport
        )

    return StructuredTool.from_function(
        func=_fn,
        name="consultar_estado_operativo_api",
        description=(
            "Consulta por HTTP GET el estado de salud y métricas agregadas del servicio REST Posventa "
            "para la sucursal indicada, manejando timeouts y respuestas 503."
        ),
        args_schema=OperationalApiInput,
    )


def build_escalation_alert_tool(settings: AgentSettings) -> StructuredTool:
    """Construye la herramienta sensible enviar_alerta_escalamiento (protegida por interrupt())."""

    def _fn(
        dealer_code: str,
        severity: Literal["alta", "critica"],
        title: str,
        summary: str,
        recommended_action: str,
        channel: Literal["smtp", "slack"] = "smtp",
    ) -> dict[str, Any]:
        return dispatch_escalation_alert(
            settings,
            dealer_code=dealer_code,
            severity=severity,
            title=title,
            summary=summary,
            recommended_action=recommended_action,
            channel=channel,
        )

    return StructuredTool.from_function(
        func=_fn,
        name="enviar_alerta_escalamiento",
        description=(
            "Envía una alerta operativa externa (SMTP o Slack) a coordinación Posventa cuando "
            "existe una condición crítica confirmada. Requiere aprobación humana previa."
        ),
        args_schema=EscalationAlertInput,
    )
