"""Повторы доставки: только временные ошибки, с ограниченным ожиданием."""

from __future__ import annotations

import time
from collections.abc import Callable
from dataclasses import dataclass
from typing import TYPE_CHECKING

from .notifications import Notification

if TYPE_CHECKING:
    from .notifiers.base import Notifier


class DeliveryError(RuntimeError):
    """Базовая ошибка доставки."""


class TransientDeliveryError(DeliveryError):
    """Таймаут, сетевой сбой, 429 или 5xx: имеет смысл повторить."""

    def __init__(self, message: str, retry_after: float | None = None) -> None:
        super().__init__(message)
        self.retry_after = retry_after


class PermanentDeliveryError(DeliveryError):
    """Постоянная ошибка (например, 400/401/403): повтор не поможет."""


class DeliveryFailed(RuntimeError):
    """Все попытки исчерпаны или ошибка постоянная; уведомление не доставлено."""

    def __init__(self, message: str, attempts: int) -> None:
        super().__init__(message)
        self.attempts = attempts


@dataclass(frozen=True, slots=True)
class RetryPolicy:
    max_attempts: int = 3
    base_delay: float = 0.5
    backoff: float = 2.0
    max_delay: float = 30.0

    def __post_init__(self) -> None:
        if self.max_attempts < 1:
            raise ValueError("max_attempts должен быть >= 1")
        if self.base_delay < 0 or self.backoff < 0 or self.max_delay < 0:
            raise ValueError("Задержки не могут быть отрицательными")

    def delay_for(self, attempt: int, retry_after: float | None = None) -> float:
        """Задержка после неудачной попытки номер attempt (нумерация с 1)."""
        delay = min(self.max_delay, self.base_delay * (self.backoff ** (attempt - 1)))
        if retry_after is not None:
            # Сервер просит подождать: берём max, но не позволяем ждать бесконечно.
            bounded_retry_after = min(self.max_delay, max(0.0, retry_after))
            delay = max(delay, bounded_retry_after)
        return delay


def send_with_retry(
    notification: Notification,
    notifier: Notifier,
    policy: RetryPolicy | None = None,
    sleep: Callable[[float], None] = time.sleep,
) -> int:
    """Доставить уведомление; вернуть число попыток либо поднять DeliveryFailed."""
    active_policy = policy or RetryPolicy()
    last_error: TransientDeliveryError | None = None
    for attempt in range(1, active_policy.max_attempts + 1):
        try:
            notifier.send(notification)
            return attempt
        except TransientDeliveryError as exc:
            last_error = exc
            if attempt >= active_policy.max_attempts:
                break
            sleep(active_policy.delay_for(attempt, exc.retry_after))
        except PermanentDeliveryError as exc:
            raise DeliveryFailed(str(exc), attempts=attempt) from exc
    message = str(last_error) if last_error is not None else "неизвестная ошибка доставки"
    raise DeliveryFailed(
        f"доставка не удалась после {active_policy.max_attempts} попыток: {message}",
        attempts=active_policy.max_attempts,
    ) from last_error
