"""Адаптер входящего вебхука Битрикс24: постановка задачи tasks.task.add."""

from __future__ import annotations

import httpx

from ..notifications import Channel, Notification
from ..retry import PermanentDeliveryError, TransientDeliveryError


def _parse_retry_after(header: str | None) -> float | None:
    if not header:
        return None
    try:
        parsed = float(header.strip())
    except ValueError:
        return None
    return parsed if parsed >= 0 else None


class Bitrix24Notifier:
    """Создаёт задачи по критическим остаткам через входящий вебхук Битрикс24."""

    def __init__(
        self,
        webhook_url: str,
        *,
        responsible_id: int = 1,
        client: httpx.Client | None = None,
        timeout: float = 15.0,
    ) -> None:
        cleaned = webhook_url.strip().rstrip("/")
        if not cleaned.startswith(("https://", "http://")):
            raise ValueError("webhook_url должен начинаться с https:// или http://")
        self._webhook_url = cleaned
        self._responsible_id = responsible_id
        self._external_client = client
        self._timeout = timeout

    def _endpoint(self) -> str:
        if self._webhook_url.endswith("tasks.task.add.json") or self._webhook_url.endswith(
            "tasks.task.add"
        ):
            return self._webhook_url
        return f"{self._webhook_url}/tasks.task.add.json"

    def send(self, notification: Notification) -> None:
        if notification.channel is not Channel.BITRIX24:
            raise PermanentDeliveryError(
                f"Bitrix24Notifier не обслуживает канал {notification.channel.value}"
            )
        payload = {
            "fields": {
                "TITLE": notification.title,
                "DESCRIPTION": notification.body,
                "RESPONSIBLE_ID": self._responsible_id,
                "PRIORITY": 2,
            }
        }
        try:
            if self._external_client is not None:
                response = self._external_client.post(self._endpoint(), json=payload)
            else:
                with httpx.Client(timeout=self._timeout) as client:
                    response = client.post(self._endpoint(), json=payload)
        except (httpx.TimeoutException, httpx.NetworkError) as exc:
            raise TransientDeliveryError(f"Битрикс24: сетевой сбой ({type(exc).__name__})") from exc

        if response.status_code == 429 or response.status_code >= 500:
            raise TransientDeliveryError(
                f"Битрикс24: временный ответ HTTP {response.status_code}",
                retry_after=_parse_retry_after(response.headers.get("Retry-After")),
            )
        if response.status_code >= 400:
            raise PermanentDeliveryError(
                f"Битрикс24: постоянная ошибка HTTP {response.status_code}"
            )
        try:
            body = response.json()
        except ValueError as exc:
            raise PermanentDeliveryError("Битрикс24: некорректный JSON в ответе") from exc
        if not isinstance(body, dict) or body.get("error"):
            err = (
                body.get("error_description") or body.get("error")
                if isinstance(body, dict)
                else "ошибка API"
            )
            raise PermanentDeliveryError(f"Битрикс24 отклонил задачу: {err}")
