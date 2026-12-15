from __future__ import annotations

from typing import Any

import pytest

from stock_alert_bot.notifications import Channel, EventType, Notification
from stock_alert_bot.retry import (
    DeliveryFailed,
    PermanentDeliveryError,
    RetryPolicy,
    TransientDeliveryError,
    send_with_retry,
)


class ScriptedNotifier:
    """Отдаёт заранее заданные исходы попыток; None означает успешную отправку."""

    def __init__(self, outcomes: list[object]) -> None:
        self.outcomes = list(outcomes)
        self.sent: list[Notification] = []

    def send(self, notification: Notification) -> None:
        outcome = self.outcomes.pop(0)
        if isinstance(outcome, BaseException):
            raise outcome
        self.sent.append(notification)


def notification() -> Notification:
    return Notification(Channel.TELEGRAM, EventType.DIGEST, None, "Тема", "Текст")


def test_transient_error_is_retried_then_succeeds_once() -> None:
    notifier = ScriptedNotifier([TransientDeliveryError("timeout"), None])
    sleeps: list[float] = []
    attempts = send_with_retry(notification(), notifier, RetryPolicy(), sleeps.append)
    assert attempts == 2
    assert len(notifier.sent) == 1
    assert sleeps == [0.5]


def test_exponential_backoff_between_three_attempts() -> None:
    notifier = ScriptedNotifier(
        [TransientDeliveryError("503"), TransientDeliveryError("503"), None]
    )
    sleeps: list[float] = []
    attempts = send_with_retry(notification(), notifier, RetryPolicy(), sleeps.append)
    assert attempts == 3
    assert sleeps == [0.5, 1.0]
    assert len(notifier.sent) == 1


def test_retry_after_is_respected_and_bounded_by_max_delay() -> None:
    normal = ScriptedNotifier([TransientDeliveryError("429", retry_after=5), None])
    sleeps: list[float] = []
    send_with_retry(
        notification(), normal, RetryPolicy(base_delay=0.5, max_delay=30), sleeps.append
    )
    assert sleeps == [5]

    huge = ScriptedNotifier([TransientDeliveryError("429", retry_after=120), None])
    capped: list[float] = []
    send_with_retry(notification(), huge, RetryPolicy(base_delay=0.5, max_delay=30), capped.append)
    assert capped == [30]


def test_retry_after_shorter_than_backoff_keeps_backoff() -> None:
    policy = RetryPolicy(base_delay=2.0, backoff=2.0, max_delay=30)
    assert policy.delay_for(1, retry_after=0.1) == 2.0
    assert policy.delay_for(2) == 4.0
    assert policy.delay_for(10) == 30


def test_exhausted_transient_attempts_raise_and_do_not_count_as_sent() -> None:
    notifier = ScriptedNotifier(
        [TransientDeliveryError("a"), TransientDeliveryError("b"), TransientDeliveryError("c")]
    )
    sleeps: list[float] = []
    with pytest.raises(DeliveryFailed) as raised:
        send_with_retry(notification(), notifier, RetryPolicy(), sleeps.append)
    assert raised.value.attempts == 3
    assert "после 3 попыток" in str(raised.value)
    assert notifier.sent == []
    assert sleeps == [0.5, 1.0]
    assert len(notifier.outcomes) == 0


def test_permanent_error_is_not_retried() -> None:
    notifier = ScriptedNotifier([PermanentDeliveryError("401")])
    sleeps: list[float] = []
    with pytest.raises(DeliveryFailed) as raised:
        send_with_retry(notification(), notifier, RetryPolicy(), sleeps.append)
    assert raised.value.attempts == 1
    assert sleeps == []
    assert notifier.sent == []


def test_transient_then_permanent_stops_without_extra_sleep() -> None:
    notifier = ScriptedNotifier([TransientDeliveryError("timeout"), PermanentDeliveryError("400")])
    sleeps: list[float] = []
    with pytest.raises(DeliveryFailed) as raised:
        send_with_retry(notification(), notifier, RetryPolicy(), sleeps.append)
    assert raised.value.attempts == 2
    assert sleeps == [0.5]


def test_single_attempt_policy_does_not_sleep() -> None:
    notifier = ScriptedNotifier([TransientDeliveryError("timeout")])
    sleeps: list[float] = []
    with pytest.raises(DeliveryFailed) as raised:
        send_with_retry(notification(), notifier, RetryPolicy(max_attempts=1), sleeps.append)
    assert raised.value.attempts == 1
    assert sleeps == []


def test_unexpected_programming_error_is_not_swallowed_as_delivery_failure() -> None:
    notifier = ScriptedNotifier([ValueError("bug in notifier")])
    with pytest.raises(ValueError, match="bug in notifier"):
        send_with_retry(notification(), notifier, RetryPolicy(), lambda _: None)


@pytest.mark.parametrize(
    "overrides",
    [
        {"max_attempts": 0},
        {"base_delay": -0.1},
        {"backoff": -1.0},
        {"max_delay": -1.0},
    ],
)
def test_invalid_retry_policy_is_rejected(overrides: dict[str, Any]) -> None:
    with pytest.raises(ValueError):
        RetryPolicy(**overrides)
