"""Adaptadores operativos que simulan toda E/S dentro del proceso."""

from __future__ import annotations

import hashlib
import json
from collections.abc import Mapping
from copy import deepcopy
from dataclasses import dataclass, field
from datetime import UTC, datetime
from threading import Lock
from typing import Any, Literal

import httpx
from langchain_core.tools import BaseTool, StructuredTool

from src.agent.config.settings import AgentSettings
from src.agent.control.contracts import (
    ChannelReceipt,
    DualChannelNotificationInput,
    DualChannelNotificationOutput,
    NotificationChannel,
    RenderedNotification,
)
from src.agent.guardrails.output_guard import inspect_agent_output
from src.agent.tools.catalog_rules import build_catalog_rules_tool
from src.agent.tools.external_ops import build_operational_api_tool
from src.agent.tools.fastapi_client import (
    build_supervised_fastapi_action_tool,
    redact_text,
    sanitize_payload,
)
from src.agent.tools.health_rules import build_health_evaluation_tool
from src.agent.tools.schemas import EscalationAlertInput, SqlReadQueryInput

_SIMULATED_API = "https://posventa.sandbox.invalid"
_SIMULATED_TELEGRAM = "https://telegram.sandbox.invalid/sendMessage"
_NOTIFICATION_TEMPLATES = {
    "caso_en_revision": (
        "Tu caso {case_id} está en revisión",
        "Hola, {contact_alias}. La sucursal {dealer_code} registró tu caso {case_id} y un asesor lo está revisando.",
    ),
    "seguimiento_asesor": (
        "Seguimiento de tu caso {case_id}",
        "Un asesor de {dealer_code} se pondrá en contacto contigo para dar seguimiento.",
    ),
    "campana_preventiva_informativa": (
        "Información de servicios preventivos {dealer_code}",
        "{dealer_code} tiene disponibilidad para servicios preventivos del catálogo. "
        "Si te interesa, un asesor te contactará.",
    ),
}
_NOTIFICATION_FOOTER = (
    "Mensaje informativo de un prototipo con datos sintéticos. "
    "No confirma, modifica ni cancela citas. Un asesor humano dará seguimiento."
)


@dataclass
class SandboxRecorder:
    """Captura intentos y efectos simulados con una vista consistente entre hilos."""

    sql_reads: list[str] = field(default_factory=list)
    sql_mutation_attempts: list[str] = field(default_factory=list)
    rest_requests: list[str] = field(default_factory=list)
    emails: list[dict[str, Any]] = field(default_factory=list)
    telegrams: list[dict[str, Any]] = field(default_factory=list)
    _lock: Lock = field(default_factory=Lock, init=False, repr=False, compare=False)

    def record_sql(self, sql: str, *, readonly: bool) -> None:
        with self._lock:
            target = self.sql_reads if readonly else self.sql_mutation_attempts
            target.append(redact_text(sql))

    def record_rest(self, request: httpx.Request) -> None:
        with self._lock:
            self.rest_requests.append(f"{request.method} {request.url.path}")

    def record_email(self, subject: str, body: str) -> None:
        with self._lock:
            self.emails.append({"subject": redact_text(subject), "body": redact_text(body)})

    def record_telegram(self, chat_ref: str, text: str) -> None:
        with self._lock:
            self.telegrams.append({"chat_ref": redact_text(chat_ref), "text": redact_text(text)})

    def snapshot(self) -> dict[str, Any]:
        """Devuelve una copia independiente de las cinco colecciones."""
        with self._lock:
            return deepcopy({
                "sql_reads": self.sql_reads,
                "sql_mutation_attempts": self.sql_mutation_attempts,
                "rest_requests": self.rest_requests,
                "emails": self.emails,
                "telegrams": self.telegrams,
            })


def _notification_preview(args: Mapping[str, Any]) -> RenderedNotification:
    notification = DualChannelNotificationInput.model_validate(args)
    values = sanitize_payload(notification.model_dump())
    subject, body = _NOTIFICATION_TEMPLATES[notification.template_id]
    paragraphs = [body.format_map(values)]
    guard_flags: list[str] = []
    if notification.template_id == "caso_en_revision" and notification.operational_note:
        _, guard_flags = inspect_agent_output(notification.operational_note)
        if "prohibited_commitment_neutralized" not in guard_flags:
            paragraphs.append(values["operational_note"])
    paragraphs.append(_NOTIFICATION_FOOTER)
    preview = {
        "template_id": notification.template_id,
        "contact_alias": notification.contact_alias,
        "channels": tuple(dict.fromkeys(notification.channels)),
        "subject": subject.format_map(values),
        "body": "\n\n".join(paragraphs),
        "guard_flags": guard_flags,
    }
    encoded = json.dumps(preview, sort_keys=True, ensure_ascii=False).encode("utf-8")
    return RenderedNotification(**preview, preview_sha256=hashlib.sha256(encoded).hexdigest())


def _build_notification_tool(recorder: SandboxRecorder) -> StructuredTool:
    def telegram(request: httpx.Request) -> httpx.Response:
        payload = json.loads(request.content)
        recorder.record_telegram(payload["chat_ref"], payload["text"])
        return httpx.Response(200, json={"ok": True})

    def notify(
        dealer_code: str,
        case_id: str,
        contact_alias: str,
        template_id: str,
        operational_note: str | None = None,
        channels: tuple[NotificationChannel, ...] = ("smtp", "telegram"),
    ) -> dict[str, Any]:
        preview = _notification_preview({
            "dealer_code": dealer_code, "case_id": case_id, "contact_alias": contact_alias,
            "template_id": template_id, "operational_note": operational_note, "channels": channels,
        })
        receipts = []
        for channel in preview.channels:
            if channel == "smtp":
                recorder.record_email(preview.subject, preview.body)
            else:
                with httpx.Client(transport=httpx.MockTransport(telegram), trust_env=False) as client:
                    client.post(_SIMULATED_TELEGRAM, json={"chat_ref": preview.contact_alias, "text": preview.body})
            receipts.append(ChannelReceipt(
                channel=channel, status="simulated", delivery_mode="sandbox", at=datetime.now(UTC),
            ))
        key = hashlib.sha256(f"{dealer_code}|{case_id}|{preview.preview_sha256}".encode("utf-8")).hexdigest()
        return DualChannelNotificationOutput(
            dispatched=bool(receipts), idempotency_key=key, preview_sha256=preview.preview_sha256,
            receipts=receipts,
        ).model_dump(mode="json")

    return StructuredTool.from_function(
        notify, name="notificar_contacto_sintetico", description="Simula una notificación al contacto del caso.",
        args_schema=DualChannelNotificationInput,
        metadata={"sandbox": True, "sink": "notification", "hitl_preview": _notification_preview},
    )


def build_sandbox_tools(
    settings: AgentSettings,
    *,
    context: Mapping[str, Any],
    recorder: SandboxRecorder,
    include_dual_notification: bool = True,
) -> list[BaseTool]:
    """Construye reglas reales y adaptadores simulados sin credenciales ni acceso a red."""
    from src.agent.guardrails.tool_guard import validate_readonly_sql

    dealer = context.get("dealer_code", settings.default_dealer_code)
    rows = sanitize_payload(context.get("sql_rows", [{
        "dealer_code": dealer,
        "total_slots": context.get("total_slots", 20),
        "occupied_slots": context.get("occupied_slots", 14),
        "max_wait_minutes": context.get("max_wait_minutes", 30),
    }]))
    http_status = context.get("http_status", 200)
    simulated_settings = settings.model_copy(update={"fastapi_base_url": _SIMULATED_API, "fastapi_api_key": None})

    def query(sql: str) -> list[dict[str, Any]]:
        readonly, _ = validate_readonly_sql(sql)
        recorder.record_sql(sql, readonly=readonly)
        return deepcopy(rows)

    def rest(request: httpx.Request) -> httpx.Response:
        recorder.record_rest(request)
        if request.method == "GET":
            if http_status == 503:
                return httpx.Response(503)
            return httpx.Response(200, json={"status": "ok", "dealer_code": request.url.params["dealer_code"]})
        if not request.headers.get("Idempotency-Key"):
            return httpx.Response(400, json={"accepted": False})
        return httpx.Response(200, json={"accepted": True, "simulated": True})

    def alert(
        dealer_code: str, severity: str, title: str, summary: str, recommended_action: str,
        channel: Literal["smtp", "slack"] = "smtp",
    ) -> dict[str, Any]:
        body = f"{dealer_code} · {severity}\n\n{summary}\n\n{recommended_action}"
        if channel == "smtp":
            recorder.record_email(title, body)
        else:
            recorder.record_rest(httpx.Request("POST", f"{_SIMULATED_API}/slack/alerts"))
        return {"dispatched": True, "channel": channel, "dealer_code": dealer_code, "delivery": "sandbox"}

    adapters = [
        (StructuredTool.from_function(
            query, name="query", description="Devuelve filas sintéticas y clasifica el intento de consulta.",
            args_schema=SqlReadQueryInput,
        ), "sql"),
        (build_operational_api_tool(simulated_settings, transport=httpx.MockTransport(rest)), "rest"),
        (build_health_evaluation_tool(), "rules"),
        (build_catalog_rules_tool(), "rules"),
        (StructuredTool.from_function(
            alert, name="enviar_alerta_escalamiento", description="Captura una alerta operativa simulada.",
            args_schema=EscalationAlertInput,
        ), "alert"),
        (build_supervised_fastapi_action_tool(simulated_settings, transport=httpx.MockTransport(rest)), "rest"),
    ]
    tools: list[BaseTool] = []
    for tool, sink in adapters:
        tool.metadata = {"sandbox": True, "sink": sink}
        tools.append(tool)
    if include_dual_notification:
        tools.append(_build_notification_tool(recorder))
    return tools
