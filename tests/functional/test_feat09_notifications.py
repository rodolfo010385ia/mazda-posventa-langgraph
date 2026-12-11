"""Pruebas funcionales de despacho, recibos e idempotencia de FEAT-09."""

from concurrent.futures import ThreadPoolExecutor
import json
import logging

import httpx
import pytest

from src.agent.config.settings import AgentSettings
from src.agent.control.contracts import DualChannelNotificationInput, DualChannelNotificationOutput
from src.agent.guardrails.policy import assert_sandboxed_tools
from src.agent.memory.sqlite_memory import SqliteLongTermStore
from src.agent.sandbox.sinks import SandboxRecorder
from src.agent.tools.notifications import (
    NOTIFICATION_TOOL_PROMPT_GUIDANCE,
    build_dual_notification_tool,
    dispatch,
    render_preview,
)

_ARGS = {
    "dealer_code": "SYN-064",
    "case_id": "caso-001",
    "contact_alias": "contacto-sintetico-01",
    "template_id": "caso_en_revision",
}
_CONTEXT = {"thread_id": "hilo-001", "tool_call_id": "llamada-001"}
_NAMESPACE = ("dealers", "SYN-064", "notifications")
_DESTINATION = "destino@prueba.invalid"
_TOKEN = "token-sintetico-para-telegram"
_CHAT_ID = "-1001234567890"


@pytest.fixture
def store(tmp_path):
    return SqliteLongTermStore(str(tmp_path / "notifications.db"))


@pytest.fixture(autouse=True)
def restore_httpx_logging():
    logger = logging.getLogger("httpx")
    original_level = logger.level
    yield
    logger.setLevel(original_level)


def _sandbox_settings():
    return AgentSettings(_env_file=None, env_name="dev", notify_delivery_mode="sandbox")


def _live_settings():
    return AgentSettings(
        _env_file=None, env_name="dev", notify_delivery_mode="live_test",
        notify_test_email_to=_DESTINATION, notify_test_email_allowlist=(_DESTINATION,),
        telegram_bot_token=_TOKEN, telegram_chat_id=_CHAT_ID, telegram_allowed_chat_ids=(_CHAT_ID,),
    )


def _unexpected_io(*args, **kwargs):
    pytest.fail("Se intentó una entrega externa")


def _statuses(result):
    return {receipt.channel: receipt.status for receipt in result.receipts}


def test_sandbox_simula_ambos_canales_y_omite_repeticiones(store):
    recorder = SandboxRecorder()
    preview = render_preview(_ARGS)
    options = {
        **_CONTEXT, "settings": _sandbox_settings(), "store": store, "recorder": recorder,
        "approved_sha256": preview.preview_sha256, "smtp_factory": _unexpected_io, "smtp_ssl_factory": _unexpected_io,
        "telegram_transport": httpx.MockTransport(_unexpected_io),
    }
    first = dispatch(_ARGS, **options)
    second = dispatch(_ARGS, **options)

    assert first.dispatched and not second.dispatched
    assert first.idempotency_key == second.idempotency_key
    assert _statuses(first) == {"smtp": "simulated", "telegram": "simulated"}
    assert _statuses(second) == {"smtp": "skipped_duplicate", "telegram": "skipped_duplicate"}
    assert recorder.emails == [{"subject": preview.subject, "body": preview.body}]
    assert recorder.telegrams == [{"chat_ref": "TEST_CHAT_PRIMARY", "text": preview.body}]
    ledger = store.get(_NAMESPACE, first.idempotency_key).value["receipts"]
    assert {channel: receipt["status"] for channel, receipt in ledger.items()} == _statuses(first)


def test_reintento_concurrente_de_la_misma_clave_simula_una_vez(store):
    recorder = SandboxRecorder()

    def notify(_):
        return dispatch(_ARGS, settings=_sandbox_settings(), store=store, recorder=recorder, **_CONTEXT)

    with ThreadPoolExecutor(max_workers=4) as executor:
        results = list(executor.map(notify, range(4)))
    assert sum(result.dispatched for result in results) == 1
    assert len({result.idempotency_key for result in results}) == 1
    assert len(recorder.emails) == len(recorder.telegrams) == 1


def test_fallo_parcial_se_reintenta_tras_reabrir_sqlite(store, caplog):
    mails = []
    telegrams = []
    args = _ARGS | {"operational_note": f"Revisar el dato {_DESTINATION}"}
    preview = render_preview(args)

    class SMTP:
        def __enter__(self):
            return self

        def __exit__(self, *args):
            pass

        def send_message(self, message):
            mails.append(message)
            return {}

    def respond(request):
        payload = json.loads(request.content)
        assert payload["text"] == preview.body
        telegrams.append(payload)
        if len(telegrams) == 1:
            return httpx.Response(403, json={"description": f"Bot bloqueado en {_CHAT_ID}"})
        return httpx.Response(200, json={"ok": True, "result": {"message_id": 42}})

    options = {
        **_CONTEXT, "settings": _live_settings(), "approved_sha256": preview.preview_sha256,
        "smtp_factory": lambda **kwargs: SMTP(), "telegram_transport": httpx.MockTransport(respond),
    }
    with caplog.at_level(logging.INFO, logger="httpx"):
        first = dispatch(args, store=store, **options)
        restarted = SqliteLongTermStore(store.db_path)
        second = dispatch(args, store=restarted, **options)
        third = dispatch(args, store=restarted, **options)

    assert _statuses(first) == {"smtp": "sent", "telegram": "failed"}
    assert _statuses(second) == {"smtp": "skipped_duplicate", "telegram": "sent"}
    assert _statuses(third) == {"smtp": "skipped_duplicate", "telegram": "skipped_duplicate"}
    assert first.idempotency_key == second.idempotency_key == third.idempotency_key
    assert first.dispatched and second.dispatched and not third.dispatched
    assert len(mails) == 1 and len(telegrams) == 2
    assert mails[0]["To"] == _DESTINATION
    assert mails[0].get_content().rstrip("\n") == preview.body
    ledger = restarted.get(_NAMESPACE, first.idempotency_key).value["receipts"]
    assert ledger["smtp"]["status"] == ledger["telegram"]["status"] == "sent"
    outputs = caplog.text + json.dumps(ledger) + "".join(r.model_dump_json() for r in (first, second, third))
    assert all(value not in outputs for value in (_TOKEN, _CHAT_ID, _DESTINATION))


@pytest.mark.parametrize(("overrides", "args", "approved", "errors"), [
    ({}, _ARGS, "hash-anterior", ["preview_mismatch", "preview_mismatch"]),
    ({"env_name": "test"}, _ARGS, None, ["live_test_not_allowed", "live_test_not_allowed"]),
    ({"notify_delivery_mode": "sandbox"}, _ARGS, None, ["live_test_not_allowed", "live_test_not_allowed"]),
    ({"notify_test_email_allowlist": (), "telegram_allowed_chat_ids": ()}, _ARGS, None,
     ["email_not_allowlisted", "chat_not_allowlisted"]),
    ({"notify_test_email_to": "[REDACTED]", "notify_test_email_allowlist": ("[REDACTED]",)},
     _ARGS | {"channels": ["smtp"]}, None, ["email_not_allowlisted"]),
    ({}, _ARGS | {"contact_alias": "contacto-sintetico-99"}, None, ["unknown_contact", "unknown_contact"]),
])
def test_bloqueos_fallan_sin_io(store, overrides, args, approved, errors):
    result = dispatch(
        args, settings=_live_settings().model_copy(update=overrides), store=store,
        delivery="live_test", approved_sha256=approved, smtp_factory=_unexpected_io,
        smtp_ssl_factory=_unexpected_io, telegram_transport=httpx.MockTransport(_unexpected_io),
    )
    assert not result.dispatched
    assert all(receipt.status == "blocked_by_policy" for receipt in result.receipts)
    assert [receipt.error_code for receipt in result.receipts] == errors
    ledger = store.get(_NAMESPACE, result.idempotency_key).value["receipts"]
    assert [ledger[receipt.channel]["error_code"] for receipt in result.receipts] == errors


def test_vista_previa_distinta_no_sobrescribe_entrega_aprobada(store):
    settings = _sandbox_settings()
    first = dispatch(_ARGS, settings=settings, store=store)
    denied = dispatch(_ARGS, settings=settings, store=store, approved_sha256="hash-invalido")
    retry = dispatch(_ARGS, settings=settings, store=store, approved_sha256=first.preview_sha256)
    assert _statuses(denied) == {"smtp": "blocked_by_policy", "telegram": "blocked_by_policy"}
    assert _statuses(retry) == {"smtp": "skipped_duplicate", "telegram": "skipped_duplicate"}


def test_herramienta_registra_preview_y_usa_contexto_de_llamada(store):
    tool = build_dual_notification_tool(_sandbox_settings(), store)
    assert tool.name == "notificar_contacto_sintetico"
    assert tool.args_schema is DualChannelNotificationInput
    assert tool.metadata == {"hitl_preview": render_preview, "sandbox": True, "sink": "notification"}
    assert_sandboxed_tools([tool])
    assert NOTIFICATION_TOOL_PROMPT_GUIDANCE.startswith("- notificar_contacto_sintetico:")
    assert "\n" not in NOTIFICATION_TOOL_PROMPT_GUIDANCE

    def invoke(thread_id, tool_call_id, approved_sha256):
        return DualChannelNotificationOutput.model_validate(tool.invoke(
            _ARGS, config={"configurable": {
                "thread_id": thread_id, "tool_call_id": tool_call_id, "approved_sha256": approved_sha256,
            }},
        ))

    approved = render_preview(_ARGS).preview_sha256
    denied = invoke("hilo-A", "llamada-A", "hash-invalido")
    first = invoke("hilo-A", "llamada-A", approved)
    same = invoke("hilo-A", "llamada-A", approved)
    other_thread = invoke("hilo-B", "llamada-A", approved)
    other_call = invoke("hilo-A", "llamada-B", approved)
    assert all(receipt.error_code == "preview_mismatch" for receipt in denied.receipts)
    assert first.dispatched and other_thread.dispatched and other_call.dispatched
    assert not same.dispatched
    assert len({first.idempotency_key, other_thread.idempotency_key, other_call.idempotency_key}) == 3
