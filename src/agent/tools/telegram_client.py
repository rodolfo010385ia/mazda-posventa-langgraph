"""Cliente Telegram Bot API para destinos de prueba autorizados."""

from __future__ import annotations

from datetime import UTC, datetime
import logging
import time
from typing import Any, Literal

import httpx

from src.agent.config.settings import AgentSettings
from src.agent.control.contracts import ChannelReceipt
from src.agent.guardrails.input_guard import mask_pii

PRIMARY_CHAT_REF = "TEST_CHAT_PRIMARY"
MAX_TELEGRAM_TEXT_LENGTH = 1000
_LOGGER = logging.getLogger(__name__)


def _response_payload(response: httpx.Response) -> dict[str, Any]:
    try:
        payload = response.json()
    except ValueError:
        return {}
    return payload if isinstance(payload, dict) else {}


class TelegramBotClient:
    """Envía mensajes de texto a un chat autorizado sin exponer la URL del bot."""

    def __init__(self, settings: AgentSettings, transport: httpx.BaseTransport | None = None) -> None:
        logging.getLogger("httpx").setLevel(logging.WARNING)
        self._settings = settings
        self._transport = transport

    def send_message(
        self, chat_ref: str, text: str, *, resolved_chat_id: str | None = None
    ) -> ChannelReceipt:
        settings = self._settings

        def receipt(
            status: Literal["blocked_by_policy", "failed", "sent"],
            *,
            error_code: str | None = None,
            provider_ref: str | None = None,
        ) -> ChannelReceipt:
            return ChannelReceipt(
                channel="telegram", status=status, delivery_mode="live_test",
                error_code=error_code, provider_ref=provider_ref, at=datetime.now(UTC),
            )

        if settings.env_name != "dev" or settings.notify_delivery_mode != "live_test":
            return receipt("blocked_by_policy", error_code="live_test_not_allowed")

        if resolved_chat_id is None and chat_ref == PRIMARY_CHAT_REF and settings.telegram_chat_id:
            resolved_chat_id = settings.telegram_chat_id.get_secret_value()
        chat_id = (resolved_chat_id or "").strip()
        if chat_id in ("", "[REDACTED]") or chat_id not in settings.telegram_allowed_chat_ids:
            return receipt("blocked_by_policy", error_code="chat_not_allowlisted")

        token = settings.telegram_bot_token.get_secret_value().strip() if settings.telegram_bot_token else ""
        if token in ("", "[REDACTED]"):
            return receipt("blocked_by_policy", error_code="telegram_token_missing")

        url = f"{settings.telegram_api_base_url.rstrip('/')}/bot{token}/sendMessage"
        payload = {
            "chat_id": chat_id,
            "text": mask_pii(text)[0][:MAX_TELEGRAM_TEXT_LENGTH],
            "protect_content": True,
            "link_preview_options": {"is_disabled": True},
        }
        retried = False
        try:
            with httpx.Client(
                timeout=settings.http_timeout_seconds, transport=self._transport, trust_env=False,
            ) as client:
                response = client.post(url, json=payload)
                if response.status_code == 429:
                    parameters = _response_payload(response).get("parameters")
                    delay = parameters.get("retry_after") if isinstance(parameters, dict) else None
                    if type(delay) not in (int, float) or not 0 <= delay <= 5:
                        return receipt("failed", error_code="rate_limited")
                    time.sleep(delay)
                    retried = True
                    response = client.post(url, json=payload)
        except (httpx.HTTPError, httpx.InvalidURL, OSError):
            # El detalle del transporte puede contener el token y el identificador del chat.
            _LOGGER.warning("Fallo de transporte de Telegram (bot[REDACTED_TELEGRAM_TOKEN]).")
            return receipt("failed", error_code="rate_limited" if retried else "telegram_transport_error")

        data = _response_payload(response) if response.status_code == 200 else {}
        result = data.get("result")
        message_id = result.get("message_id") if isinstance(result, dict) else None
        if data.get("ok") is True and type(message_id) is int and message_id >= 0:
            reference = f"tg:{message_id}" if str(message_id) != chat_id else None
            return receipt("sent", provider_ref=reference)
        if retried:
            return receipt("failed", error_code="rate_limited")
        error_code = "telegram_invalid_response" if response.status_code == 200 else f"http_{response.status_code}"
        return receipt("failed", error_code=error_code)
