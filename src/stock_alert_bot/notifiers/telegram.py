"""Адаптер Telegram Bot API: отправка уведомлений и обработка команд /report, /critical, /sku."""

from __future__ import annotations

from collections.abc import Sequence
from datetime import date

import httpx

from ..commands import handle_command
from ..models import ProductMetrics
from ..notifications import Channel, Notification
from ..retry import PermanentDeliveryError, TransientDeliveryError

DEFAULT_TELEGRAM_API_BASE = "https://api.telegram.org"


def _extract_retry_after(response: httpx.Response) -> float | None:
    header = response.headers.get("Retry-After")
    if header:
        try:
            value = float(header.strip())
            if value >= 0:
                return value
        except ValueError:
            pass
    try:
        payload = response.json()
    except ValueError:
        return None
    if isinstance(payload, dict):
        params = payload.get("parameters")
        if isinstance(params, dict) and isinstance(params.get("retry_after"), (int, float)):
            return max(0.0, float(params["retry_after"]))
    return None


class TelegramNotifier:
    """Отправляет plain-text сообщения через Telegram Bot API (без утечки токена в ошибках)."""

    def __init__(
        self,
        bot_token: str,
        chat_id: str,
        *,
        api_base: str = DEFAULT_TELEGRAM_API_BASE,
        client: httpx.Client | None = None,
        timeout: float = 15.0,
    ) -> None:
        if not bot_token.strip() or not chat_id.strip():
            raise ValueError("bot_token и chat_id не должны быть пустыми")
        self._token = bot_token.strip()
        self._chat_id = chat_id.strip()
        self._api_base = api_base.rstrip("/")
        self._external_client = client
        self._timeout = timeout

    def send_text(self, text: str, *, chat_id: str | None = None) -> None:
        target_chat = (chat_id or self._chat_id).strip()
        url = f"{self._api_base}/bot{self._token}/sendMessage"
        payload = {
            "chat_id": target_chat,
            "text": text,
            "disable_web_page_preview": True,
        }
        try:
            if self._external_client is not None:
                response = self._external_client.post(url, json=payload)
            else:
                with httpx.Client(timeout=self._timeout) as client:
                    response = client.post(url, json=payload)
        except (httpx.TimeoutException, httpx.NetworkError) as exc:
            raise TransientDeliveryError(f"Telegram: сетевой сбой ({type(exc).__name__})") from exc

        if response.status_code == 429 or response.status_code >= 500:
            raise TransientDeliveryError(
                f"Telegram: временный ответ HTTP {response.status_code}",
                retry_after=_extract_retry_after(response),
            )
        if response.status_code >= 400:
            raise PermanentDeliveryError(f"Telegram: постоянная ошибка HTTP {response.status_code}")

        try:
            body = response.json()
        except ValueError as exc:
            raise PermanentDeliveryError("Telegram: некорректный JSON в ответе") from exc
        if not isinstance(body, dict) or body.get("ok") is not True:
            description = (
                str(body.get("description")) if isinstance(body, dict) else "некорректный ответ"
            )
            raise PermanentDeliveryError(f"Telegram отклонил запрос: {description}")

    def send(self, notification: Notification) -> None:
        if notification.channel is not Channel.TELEGRAM:
            raise PermanentDeliveryError(
                f"TelegramNotifier не обслуживает канал {notification.channel.value}"
            )
        self.send_text(notification.body)


class TelegramBotPoller:
    """Один цикл long-polling Telegram getUpdates с ответами через чистый handle_command."""

    def __init__(
        self,
        bot_token: str,
        *,
        allowed_chat_ids: Sequence[str] | None = None,
        api_base: str = DEFAULT_TELEGRAM_API_BASE,
        client: httpx.Client | None = None,
        timeout: float = 20.0,
    ) -> None:
        if not bot_token.strip():
            raise ValueError("bot_token не должен быть пустым")
        self._token = bot_token.strip()
        self._allowed = {str(cid).strip() for cid in allowed_chat_ids} if allowed_chat_ids else None
        self._api_base = api_base.rstrip("/")
        self._external_client = client
        self._timeout = timeout

    def poll_once(
        self,
        metrics: Sequence[ProductMetrics],
        as_of_date: date,
        *,
        offset: int | None = None,
    ) -> tuple[int, int]:
        """Обработать входящие команды. Вернуть (новый_offset, число_ответов)."""
        url = f"{self._api_base}/bot{self._token}/getUpdates"
        params: dict[str, int] = {"timeout": 0}
        if offset is not None:
            params["offset"] = offset

        if self._external_client is not None:
            response = self._external_client.get(url, params=params)
        else:
            with httpx.Client(timeout=self._timeout) as client:
                response = client.get(url, params=params)

        if response.status_code == 429 or response.status_code >= 500:
            raise TransientDeliveryError(
                f"Telegram getUpdates: временный ответ HTTP {response.status_code}",
                retry_after=_extract_retry_after(response),
            )
        if response.status_code >= 400:
            raise PermanentDeliveryError(f"Telegram getUpdates: ошибка HTTP {response.status_code}")

        payload = response.json()
        if not isinstance(payload, dict) or payload.get("ok") is not True:
            raise PermanentDeliveryError("Telegram getUpdates: некорректный ответ API")

        updates = payload.get("result") or []
        next_offset = offset or 0
        replied = 0
        for update in updates:
            if not isinstance(update, dict):
                continue
            update_id = update.get("update_id")
            if isinstance(update_id, int):
                next_offset = max(next_offset, update_id + 1)
            message = update.get("message")
            if not isinstance(message, dict):
                continue
            chat = message.get("chat")
            text = message.get("text")
            if not isinstance(chat, dict) or not isinstance(text, str):
                continue
            chat_id = str(chat.get("id", "")).strip()
            if not chat_id:
                continue
            if self._allowed is not None and chat_id not in self._allowed:
                continue
            reply = handle_command(text, metrics, as_of_date)
            sender = TelegramNotifier(
                self._token,
                chat_id,
                api_base=self._api_base,
                client=self._external_client,
                timeout=self._timeout,
            )
            sender.send_text(reply, chat_id=chat_id)
            replied += 1
        return next_offset, replied
