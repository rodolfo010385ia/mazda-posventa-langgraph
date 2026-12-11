"""Vista previa y despacho supervisado de notificaciones multicanal."""

from __future__ import annotations

from collections.abc import Callable, Mapping
from dataclasses import dataclass
from datetime import UTC, datetime
from email.headerregistry import Address
from email.message import EmailMessage
from email.utils import make_msgid
import hashlib
import json
import smtplib
import ssl
from threading import Lock
from typing import Any, Final

import httpx
from langchain_core.runnables import RunnableConfig
from langchain_core.tools import StructuredTool
from langgraph.store.base import BaseStore

from src.agent.config.settings import AgentSettings
from src.agent.control.contracts import (
    ChannelReceipt,
    DeliveryMode,
    DualChannelNotificationInput,
    DualChannelNotificationOutput,
    NotificationChannel,
    RenderedNotification,
)
from src.agent.guardrails.input_guard import mask_pii
from src.agent.guardrails.output_guard import inspect_agent_output
from src.agent.sandbox.sinks import SandboxRecorder
from src.agent.tools.fastapi_client import sanitize_payload
from src.agent.tools.telegram_client import MAX_TELEGRAM_TEXT_LENGTH, PRIMARY_CHAT_REF, TelegramBotClient

NOTIFICATION_TOOL_PROMPT_GUIDANCE: Final[str] = (
    "- notificar_contacto_sintetico: presenta una plantilla informativa para el contacto sintético "
    "por correo y/o Telegram, sujeta a aprobación humana."
)


@dataclass(frozen=True)
class SyntheticContact:
    email: str
    telegram_chat_ref: str


SYNTHETIC_CONTACTS: Final = {
    "contacto-sintetico-01": SyntheticContact("contacto01@prototipo-mazda.invalid", PRIMARY_CHAT_REF),
    "contacto-sintetico-02": SyntheticContact("contacto02@prototipo-mazda.invalid", PRIMARY_CHAT_REF),
}
_TEMPLATES = {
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
_FOOTER = (
    "Mensaje informativo de un prototipo con datos sintéticos. "
    "No confirma, modifica ni cancela citas. Un asesor humano dará seguimiento."
)
# Serializa envíos de la misma clave dentro del proceso, incluso con instancias distintas del store.
_LEDGER_LOCKS = tuple(Lock() for _ in range(32))
_DELIVERED = frozenset({"sent", "simulated"})


def _sha256(value: Any) -> str:
    encoded = json.dumps(value, sort_keys=True, ensure_ascii=False).encode("utf-8")
    return hashlib.sha256(encoded).hexdigest()


def render_preview(args: DualChannelNotificationInput | Mapping[str, Any]) -> RenderedNotification:
    """Renderiza la versión enmascarada que revisará el operador."""
    notification = DualChannelNotificationInput.model_validate(args)
    values = {
        "case_id": mask_pii(" ".join(notification.case_id.split()))[0],
        "dealer_code": mask_pii(notification.dealer_code)[0],
        "contact_alias": mask_pii(notification.contact_alias)[0],
    }
    subject, body = _TEMPLATES[notification.template_id]
    body = body.format_map(values)
    paragraphs = [body]
    guard_flags: list[str] = []
    if notification.operational_note:
        note, guard_flags = inspect_agent_output(notification.operational_note)
        if "prohibited_commitment_neutralized" not in guard_flags:
            note_budget = MAX_TELEGRAM_TEXT_LENGTH - len(body) - len(_FOOTER) - 4
            paragraphs.append(note[:note_budget].rstrip())
    preview = dict(
        template_id=notification.template_id,
        contact_alias=values["contact_alias"],
        channels=tuple(dict.fromkeys(notification.channels)),
        subject=subject.format_map(values),
        body="\n\n".join([*paragraphs, _FOOTER]),
    )
    return RenderedNotification(
        **preview, guard_flags=guard_flags, preview_sha256=_sha256(preview),
    )


def send_smtp_notification(
    settings: AgentSettings,
    *,
    recipient_email: str,
    subject: str,
    body: str,
    smtp_factory: Callable[..., Any] | None = None,
    smtp_ssl_factory: Callable[..., Any] | None = None,
) -> ChannelReceipt:
    """Entrega un correo y devuelve un recibo opaco al destinatario y al proveedor."""
    message_id = make_msgid(domain="prototipo-mazda.invalid")
    accepted = False
    try:
        message = EmailMessage()
        message["From"] = settings.smtp_from
        message["To"] = Address(addr_spec=recipient_email)
        message["Subject"] = subject
        message["Message-ID"] = message_id
        message.set_content(body)
        connection = {
            "host": settings.smtp_host, "port": settings.smtp_port, "timeout": settings.smtp_timeout_seconds,
        }
        if settings.smtp_use_ssl:
            factory = smtp_ssl_factory or smtplib.SMTP_SSL
            session = factory(**connection, context=ssl.create_default_context())
        else:
            factory = smtp_factory or smtplib.SMTP
            session = factory(**connection)
        with session as smtp:
            if settings.smtp_use_tls and not settings.smtp_use_ssl:
                smtp.starttls(context=ssl.create_default_context())
            password = settings.smtp_password.get_secret_value() if settings.smtp_password else ""
            if settings.smtp_user.strip() not in ("", "[REDACTED]") and password.strip() not in ("", "[REDACTED]"):
                smtp.login(settings.smtp_user, password)
            # Con un solo destinatario, smtplib señala el rechazo mediante una excepción.
            smtp.send_message(message)
            accepted = True
    except (OSError, ValueError):
        # El servidor puede incluir credenciales o direcciones en su excepción.
        # Un fallo posterior a la aceptación del mensaje no habilita otro envío.
        pass
    reference = hashlib.sha256(message_id.encode("utf-8")).hexdigest()[:12] if accepted else None
    return ChannelReceipt(
        channel="smtp", status="sent" if accepted else "failed", delivery_mode="live_test",
        provider_ref=f"smtp:{reference}" if reference else None,
        error_code=None if accepted else "smtp_delivery_failed", at=datetime.now(UTC),
    )


def dispatch(
    args: DualChannelNotificationInput | Mapping[str, Any],
    *,
    settings: AgentSettings,
    store: BaseStore,
    thread_id: str = "default",
    tool_call_id: str = "call",
    approved_sha256: str | None = None,
    delivery: DeliveryMode | None = None,
    recorder: SandboxRecorder | None = None,
    telegram_transport: httpx.BaseTransport | None = None,
    smtp_factory: Callable[..., Any] | None = None,
    smtp_ssl_factory: Callable[..., Any] | None = None,
) -> DualChannelNotificationOutput:
    """Despacha por canal tras la revisión y guarda cada resultado antes de avanzar."""
    notification = DualChannelNotificationInput.model_validate(args)
    preview = render_preview(notification)
    mode = delivery if delivery is not None else settings.notify_delivery_mode
    key = _sha256([notification.dealer_code, notification.case_id, thread_id, tool_call_id, preview.preview_sha256])
    namespace = ("dealers", notification.dealer_code, "notifications")
    contact = SYNTHETIC_CONTACTS.get(notification.contact_alias)
    receipts: list[ChannelReceipt] = []

    def deliver(channel: NotificationChannel, contact: SyntheticContact) -> ChannelReceipt:
        if mode == "sandbox":
            if recorder is not None:
                if channel == "smtp":
                    recorder.record_email(preview.subject, preview.body)
                else:
                    recorder.record_telegram(contact.telegram_chat_ref, preview.body)
            return ChannelReceipt(channel=channel, status="simulated", delivery_mode=mode, at=datetime.now(UTC))

        if channel == "telegram":
            return TelegramBotClient(settings, telegram_transport).send_message(contact.telegram_chat_ref, preview.body)

        email = (settings.notify_test_email_to or "").strip()
        if email in ("", "[REDACTED]") or email not in settings.notify_test_email_allowlist:
            return ChannelReceipt(
                channel=channel, status="blocked_by_policy", delivery_mode=mode,
                error_code="email_not_allowlisted", at=datetime.now(UTC),
            )
        return send_smtp_notification(
            settings, recipient_email=email, subject=preview.subject, body=preview.body,
            smtp_factory=smtp_factory, smtp_ssl_factory=smtp_ssl_factory,
        )

    error_code = None
    if mode not in ("live_test", "sandbox"):
        raise ValueError("Modo de entrega inválido.")
    if approved_sha256 is not None and approved_sha256 != preview.preview_sha256:
        error_code = "preview_mismatch"
    elif mode == "live_test" and (settings.env_name != "dev" or settings.notify_delivery_mode != "live_test"):
        error_code = "live_test_not_allowed"

    lock = _LEDGER_LOCKS[int(key[:2], 16) % len(_LEDGER_LOCKS)]
    with lock:
        item = store.get(namespace, key)
        ledger = dict(item.value["receipts"]) if item else {}
        for channel in preview.channels:
            previous = ledger.get(channel)
            delivered = previous is not None and previous["status"] in _DELIVERED
            if error_code is not None or contact is None:
                receipt = ChannelReceipt(
                    channel=channel, status="blocked_by_policy", delivery_mode=mode,
                    error_code=error_code or "unknown_contact", at=datetime.now(UTC),
                )
            elif delivered:
                receipt = ChannelReceipt(
                    channel=channel, status="skipped_duplicate", delivery_mode=mode, at=datetime.now(UTC),
                )
            else:
                receipt = deliver(channel, contact)
            if not delivered:
                ledger[channel] = sanitize_payload(receipt.model_dump(mode="json"))
                store.put(namespace, key, {"receipts": ledger})
            receipts.append(receipt)

    return DualChannelNotificationOutput(
        dispatched=any(receipt.status in _DELIVERED for receipt in receipts),
        idempotency_key=key, preview_sha256=preview.preview_sha256, receipts=receipts,
    )


def build_dual_notification_tool(
    settings: AgentSettings,
    store: BaseStore,
    *,
    delivery: DeliveryMode | None = None,
    recorder: SandboxRecorder | None = None,
    telegram_transport: httpx.BaseTransport | None = None,
    smtp_factory: Callable[..., Any] | None = None,
    smtp_ssl_factory: Callable[..., Any] | None = None,
) -> StructuredTool:
    """Construye la herramienta que el nodo protegido ejecuta tras la aprobación."""
    effective_delivery = delivery if delivery is not None else settings.notify_delivery_mode

    def notify(config: RunnableConfig, **args: Any) -> dict[str, Any]:
        context = config.get("configurable", {})
        result = dispatch(
            args, settings=settings, store=store, delivery=effective_delivery, recorder=recorder,
            thread_id=context.get("thread_id", "default"), tool_call_id=context.get("tool_call_id", "call"),
            approved_sha256=context.get("approved_sha256"), telegram_transport=telegram_transport,
            smtp_factory=smtp_factory, smtp_ssl_factory=smtp_ssl_factory,
        )
        return result.model_dump(mode="json")

    return StructuredTool.from_function(
        notify, name="notificar_contacto_sintetico",
        description="Despacha una plantilla informativa al contacto sintético tras la revisión humana.",
        args_schema=DualChannelNotificationInput,
        metadata={"hitl_preview": render_preview, "sandbox": effective_delivery == "sandbox", "sink": "notification"},
    )
