"""Общие исключения и повтор временных сбоев для HTTP-источников данных."""

from __future__ import annotations

import time
from collections.abc import Callable
from typing import TypeVar

import httpx

from ..retry import RetryPolicy

T = TypeVar("T")


class SourceError(RuntimeError):
    """Базовая ошибка получения снимков товаров."""


class TransientSourceError(SourceError):
    """Временная сетевая ошибка, таймаут, 429 или 5xx."""

    def __init__(self, message: str, retry_after: float | None = None) -> None:
        super().__init__(message)
        self.retry_after = retry_after


class PermanentSourceError(SourceError):
    """Постоянная ошибка источника (400/401/403/404 или сломанный контракт)."""


def parse_retry_after(header_value: str | None) -> float | None:
    if not header_value:
        return None
    try:
        parsed = float(header_value.strip())
    except ValueError:
        return None
    return parsed if parsed >= 0 else None


def request_json_with_retry(
    client: httpx.Client,
    method: str,
    url: str,
    *,
    source_name: str,
    headers: dict[str, str] | None = None,
    params: dict[str, str | int] | None = None,
    json_body: dict[str, object] | None = None,
    policy: RetryPolicy | None = None,
    sleep: Callable[[float], None] = time.sleep,
) -> object:
    """Выполнить HTTP-запрос с повтором только для временных ошибок и без утечки секретов."""
    active_policy = policy or RetryPolicy()
    last_error: TransientSourceError | None = None
    for attempt in range(1, active_policy.max_attempts + 1):
        try:
            response = client.request(
                method,
                url,
                headers=headers,
                params=params,
                json=json_body,
            )
            if response.status_code == 429 or response.status_code >= 500:
                retry_after = parse_retry_after(response.headers.get("Retry-After"))
                raise TransientSourceError(
                    f"{source_name}: временный ответ HTTP {response.status_code}",
                    retry_after=retry_after,
                )
            if response.status_code >= 400:
                raise PermanentSourceError(
                    f"{source_name}: постоянная ошибка HTTP {response.status_code}"
                )
            try:
                return response.json()
            except ValueError as exc:
                raise PermanentSourceError(f"{source_name}: некорректный JSON в ответе") from exc
        except (httpx.TimeoutException, httpx.NetworkError) as exc:
            last_error = TransientSourceError(f"{source_name}: сетевой сбой ({type(exc).__name__})")
            if attempt >= active_policy.max_attempts:
                break
            sleep(active_policy.delay_for(attempt))
        except TransientSourceError as exc:
            last_error = exc
            if attempt >= active_policy.max_attempts:
                break
            sleep(active_policy.delay_for(attempt, exc.retry_after))
    message = str(last_error) if last_error is not None else f"{source_name}: неизвестный сбой"
    raise SourceError(
        f"{source_name}: не удалось получить данные после {active_policy.max_attempts} попыток "
        f"({message})"
    ) from last_error
