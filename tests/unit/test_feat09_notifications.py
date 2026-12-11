"""Pruebas unitarias de plantillas y conectores de notificación."""

from datetime import UTC, datetime
import hashlib
import json
import logging
import smtplib
import ssl

import httpx
import pytest
from pydantic import ValidationError

from src.agent.config.settings import AgentSettings
from src.agent.guardrails.input_guard import mask_pii
from src.agent.guardrails.output_guard import inspect_agent_output
from src.agent.tools.notifications import SYNTHETIC_CONTACTS, render_preview, send_smtp_notification
from src.agent.tools.telegram_client import TelegramBotClient

_ARGS = {
    "dealer_code": "SYN-064",
    "case_id": "caso-001",
    "contact_alias": "contacto-sintetico-01",
    "template_id": "caso_en_revision",
}
_FOOTER = (
    "Mensaje informativo de un prototipo con datos sintéticos. "
    "No confirma, modifica ni cancela citas. Un asesor humano dará seguimiento."
)
_TOKEN = "token-ficticio-del-bot"
_CHAT = "-1001234567890"
_DESTINATION = "destino@prueba.invalid"
_SENDER = "remitente@prueba.invalid"
_PASSWORD = "contrasena-sintetica"


@pytest.fixture(autouse=True)
def restore_httpx_logging():
    logger = logging.getLogger("httpx")
    original_level = logger.level
    yield
    logger.setLevel(original_level)


def _telegram_settings():
    return AgentSettings(
        _env_file=None, env_name="dev", notify_delivery_mode="live_test",
        telegram_bot_token=_TOKEN, telegram_chat_id=_CHAT, telegram_allowed_chat_ids=(_CHAT,),
    )


def _telegram_ok():
    return httpx.Response(200, json={"ok": True, "result": {"message_id": 42}})


@pytest.mark.parametrize("template_id", [
    "caso_en_revision", "seguimiento_asesor", "campana_preventiva_informativa",
])
@pytest.mark.parametrize("channel", ["smtp", "telegram"])
def test_plantilla_informativa(template_id, channel):
    preview = render_preview(_ARGS | {"template_id": template_id, "channels": [channel]})
    text = f"{preview.subject}\n{preview.body}"
    assert preview.channels == (channel,)
    assert preview.body.endswith(_FOOTER)
    assert inspect_agent_output(text)[1] == []
    for word in ("confirmad", "cancelad", "reprogramad", "precio", "cotización", "diagnóstico"):
        assert word not in text.casefold()


def test_preview_enmascara_deduplica_y_firma_el_contenido():
    address = "persona@prueba.invalid"
    args = _ARGS | {"case_id": address, "operational_note": f"Seguimiento de {address}", "channels": ["smtp", "smtp"]}
    preview = render_preview(args)
    assert preview.channels == ("smtp",)
    assert address not in preview.model_dump_json()
    assert "[EMAIL_REDACTED]" in preview.subject and "[EMAIL_REDACTED]" in preview.body
    assert preview.guard_flags == ["output_pii_masked"]
    assert preview == render_preview(args | {"channels": ["smtp"]})
    assert preview.preview_sha256 != render_preview(args | {"operational_note": "Un nuevo seguimiento"}).preview_sha256
    assert render_preview(_ARGS | {"channels": ["telegram", "smtp"]}).preview_sha256 != render_preview(_ARGS).preview_sha256
    assert all(contact.email.endswith(".invalid") for contact in SYNTHETIC_CONTACTS.values())
    with pytest.raises(ValidationError):
        render_preview(args | {"destinatario": address})


def test_preview_descarta_nota_comprometedora_y_conserva_banderas():
    note = "Tu cita quedó confirmada. Se informó a persona@prueba.invalid."
    preview = render_preview(_ARGS | {"operational_note": note})
    assert preview.body == render_preview(_ARGS).body
    assert preview.guard_flags == ["output_pii_masked", "prohibited_commitment_neutralized"]


def test_preview_reserva_el_pie_cuando_el_enmascaramiento_expande_la_nota():
    preview = render_preview(_ARGS | {"operational_note": "a@b.io " * 40})
    assert len(preview.body) <= 1000
    assert preview.body.endswith(_FOOTER)


def test_telegram_envia_payload_protegido_y_recibo_opaco():
    def respond(request):
        assert request.method == "POST"
        assert request.url.path == f"/bot{_TOKEN}/sendMessage"
        assert request.extensions["timeout"]["read"] == settings.http_timeout_seconds
        payload = json.loads(request.content)
        assert payload == {
            "chat_id": _CHAT,
            "text": "[EMAIL_REDACTED] " + "x" * (1000 - len("[EMAIL_REDACTED] ")),
            "protect_content": True, "link_preview_options": {"is_disabled": True},
        }
        return _telegram_ok()

    settings = _telegram_settings()
    receipt = TelegramBotClient(settings, httpx.MockTransport(respond)).send_message(
        "TEST_CHAT_PRIMARY", "persona@prueba.invalid " + "x" * 1100,
    )
    assert (receipt.channel, receipt.status, receipt.delivery_mode, receipt.provider_ref) == (
        "telegram", "sent", "live_test", "tg:42",
    )
    assert isinstance(receipt.at, datetime) and receipt.at.tzinfo == UTC
    assert _CHAT not in receipt.model_dump_json()
    assert mask_pii(receipt.provider_ref)[1] is False


@pytest.mark.parametrize(("first_status", "delay", "second_status", "calls", "error"), [
    (429, 1, 200, 2, None),
    (429, 5, 429, 2, "rate_limited"),
    (429, 1, 403, 2, "rate_limited"),
    (429, 1, None, 2, "rate_limited"),
    (429, 30, None, 1, "rate_limited"),
    (429, -1, None, 1, "rate_limited"),
    (429, True, None, 1, "rate_limited"),
    (429, None, None, 1, "rate_limited"),
    (400, None, None, 1, "http_400"),
    (403, None, None, 1, "http_403"),
    (503, None, None, 1, "http_503"),
])
def test_telegram_reintenta_solo_429_acotado(monkeypatch, first_status, delay, second_status, calls, error):
    requests = []
    delays = []

    def respond(request):
        requests.append(request)
        if len(requests) == 1:
            return httpx.Response(first_status, json={"parameters": {"retry_after": delay}})
        if second_status is None:
            raise httpx.ReadTimeout("Error simulado")
        return _telegram_ok() if second_status == 200 else httpx.Response(second_status)

    monkeypatch.setattr("src.agent.tools.telegram_client.time.sleep", delays.append)
    receipt = TelegramBotClient(_telegram_settings(), httpx.MockTransport(respond)).send_message(
        "alias-resuelto", "Mensaje", resolved_chat_id=_CHAT,
    )
    assert len(requests) == calls
    assert delays == ([delay] if calls == 2 else [])
    assert receipt.status == ("failed" if error else "sent")
    assert receipt.error_code == error


@pytest.mark.parametrize("body", [b"no es JSON", b'{"ok":false}', b'{"ok":true,"result":{"message_id":"dato"}}'])
def test_telegram_rechaza_respuesta_invalida(body):
    transport = httpx.MockTransport(lambda request: httpx.Response(200, content=body))
    receipt = TelegramBotClient(_telegram_settings(), transport).send_message("TEST_CHAT_PRIMARY", "Mensaje")
    assert receipt.status == "failed"
    assert receipt.error_code == "telegram_invalid_response"


def test_telegram_oculta_token_chat_y_error_de_transporte(caplog):
    def respond(request):
        raise httpx.ConnectError(f"Falló {request.url} para {_CHAT}", request=request)

    with caplog.at_level(logging.INFO):
        receipt = TelegramBotClient(_telegram_settings(), httpx.MockTransport(respond)).send_message(
            "TEST_CHAT_PRIMARY", "Mensaje",
        )
    assert receipt.status == "failed"
    assert receipt.error_code == "telegram_transport_error"
    assert "[REDACTED_TELEGRAM_TOKEN]" in caplog.text
    assert all(secret not in caplog.text + receipt.model_dump_json() for secret in (_TOKEN, _CHAT))


@pytest.mark.parametrize(("override", "chat_ref", "error"), [
    ({"telegram_allowed_chat_ids": ()}, "TEST_CHAT_PRIMARY", "chat_not_allowlisted"),
    ({}, "alias-desconocido", "chat_not_allowlisted"),
    ({"telegram_bot_token": None}, "TEST_CHAT_PRIMARY", "telegram_token_missing"),
    ({"env_name": "test"}, "TEST_CHAT_PRIMARY", "live_test_not_allowed"),
])
def test_telegram_bloquea_configuracion_sin_io(override, chat_ref, error):
    transport = httpx.MockTransport(lambda request: pytest.fail("Se intentó una llamada HTTP"))
    receipt = TelegramBotClient(_telegram_settings().model_copy(update=override), transport).send_message(
        chat_ref, "Mensaje",
    )
    assert receipt.status == "blocked_by_policy"
    assert receipt.error_code == error


@pytest.mark.parametrize(("port", "use_ssl"), [(465, True), (587, False)])
@pytest.mark.parametrize("outcome", ["accepted", "rejected", "quit_error"])
def test_yahoo_smtp_tls_login_y_recibos_opacos(port, use_ssl, outcome, caplog):
    events = []
    messages = []

    class Session:
        def __enter__(self):
            return self

        def __exit__(self, *args):
            if outcome == "quit_error":
                raise smtplib.SMTPServerDisconnected(f"Se cerró la conexión con {_DESTINATION}")

        def starttls(self, *, context):
            assert isinstance(context, ssl.SSLContext)
            assert context.check_hostname and context.verify_mode == ssl.CERT_REQUIRED
            events.append("starttls")

        def login(self, user, password):
            assert (user, password) == (_SENDER, _PASSWORD)
            events.append("login")

        def send_message(self, message):
            events.append("send")
            messages.append(message)
            if outcome == "rejected":
                raise smtplib.SMTPRecipientsRefused({_DESTINATION: (550, _PASSWORD)})
            return {}

    def connect(**kwargs):
        assert kwargs["host"] == "smtp.mail.yahoo.com"
        assert kwargs["port"] == port
        assert kwargs["timeout"] == 15.0
        if use_ssl:
            assert isinstance(kwargs["context"], ssl.SSLContext)
            assert kwargs["context"].check_hostname and kwargs["context"].verify_mode == ssl.CERT_REQUIRED
        else:
            assert "context" not in kwargs
        return Session()

    def unexpected(**kwargs):
        pytest.fail("Se usó el constructor SMTP incorrecto")

    settings = AgentSettings(
        _env_file=None, env_name="dev", smtp_host="smtp.mail.yahoo.com", smtp_port=port,
        smtp_use_ssl=use_ssl, smtp_use_tls=not use_ssl, smtp_timeout_seconds=15.0,
        smtp_from=_SENDER, smtp_user=_SENDER, smtp_password=_PASSWORD,
    )
    with caplog.at_level(logging.DEBUG):
        receipt = send_smtp_notification(
            settings, recipient_email=_DESTINATION, subject="Seguimiento", body="Aviso informativo",
            smtp_factory=unexpected if use_ssl else connect, smtp_ssl_factory=connect if use_ssl else unexpected,
        )
    assert events == (["login", "send"] if use_ssl else ["starttls", "login", "send"])
    message, = messages
    assert message["To"] == _DESTINATION and message["From"] == _SENDER
    assert message["Subject"] == "Seguimiento" and message.get_content().strip() == "Aviso informativo"
    if outcome == "rejected":
        assert receipt.status == "failed"
        assert receipt.error_code == "smtp_delivery_failed"
        assert receipt.provider_ref is None
    else:
        expected_hash = hashlib.sha256(str(message["Message-ID"]).encode()).hexdigest()[:12]
        assert receipt.provider_ref == f"smtp:{expected_hash}"
        assert receipt.status == "sent"
    assert all(value not in caplog.text + receipt.model_dump_json() for value in (_DESTINATION, _SENDER, _PASSWORD))


def test_smtp_rechaza_multiples_destinatarios_sin_conectar():
    def unexpected(**kwargs):
        pytest.fail("Se abrió una sesión SMTP")

    receipt = send_smtp_notification(
        AgentSettings(_env_file=None),
        recipient_email=f"{_DESTINATION}, segundo@prueba.invalid",
        subject="Seguimiento", body="Aviso informativo", smtp_factory=unexpected,
    )
    assert receipt.status == "failed"
    assert _DESTINATION not in receipt.model_dump_json()
