from __future__ import annotations

import socket
from datetime import date
from decimal import Decimal
from io import StringIO

import pytest

from stock_alert_bot.analytics import analyze_snapshots
from stock_alert_bot.models import Marketplace, ProductSnapshot
from stock_alert_bot.notifications import Channel, EventType, Notification, build_notifications
from stock_alert_bot.pipeline import deliver_notifications, run_demo
from stock_alert_bot.retry import PermanentDeliveryError, RetryPolicy
from stock_alert_bot.sources.demo import DemoSource
from stock_alert_bot.state import NotificationJournal, StateError

DAY = date(2026, 12, 14)
NEXT_DAY = date(2026, 12, 15)


class RecordingNotifier:
    def __init__(self) -> None:
        self.sent: list[Notification] = []

    def send(self, notification: Notification) -> None:
        self.sent.append(notification)


def demo_notifications():
    return build_notifications(analyze_snapshots(DemoSource().fetch()), DAY)


def test_first_run_builds_report_and_sends_full_plan(tmp_path) -> None:
    stream = StringIO()
    result = run_demo(tmp_path, as_of_date=DAY, stream=stream)
    assert result.stats.planned == 13
    assert result.stats.sent == 13
    assert result.stats.skipped == 0
    assert result.stats.failed == 0
    assert result.errors == ()
    assert len(result.metrics) == 12
    assert result.report_path == tmp_path / "stock_report_2026-12-14.xlsx"
    assert result.report_path.exists()
    assert result.journal_path == tmp_path / "notifications.sqlite3"
    assert NotificationJournal(result.journal_path).count() == 13
    output = stream.getvalue()
    assert "КОНТРОЛЬ ОСТАТКОВ | DEMO" in output
    assert "Критично: 4 | Внимание: 3 | ОК: 3 | Нет продаж: 2" in output
    assert output.count("[DEMO][Telegram]") == 9
    assert output.count("[DEMO][Битрикс24]") == 4
    assert "[DEMO][Telegram] Дневной дайджест за 14.12.2026" in output
    assert "[DEMO][Битрикс24] Пополнить запас: DEMO-002" in output


def test_second_run_same_day_rebuilds_report_but_sends_nothing(tmp_path) -> None:
    run_demo(tmp_path, as_of_date=DAY, stream=StringIO())
    result_path = tmp_path / "stock_report_2026-12-14.xlsx"
    result_path.unlink()  # отчёт обязан пересоздаваться, даже когда все уведомления уже отправлены
    stream = StringIO()
    result = run_demo(tmp_path, as_of_date=DAY, stream=stream)
    assert (result.stats.planned, result.stats.sent, result.stats.skipped, result.stats.failed) == (
        13,
        0,
        13,
        0,
    )
    assert result_path.exists()
    assert "[DEMO][Telegram]" not in stream.getvalue()
    assert "[DEMO][Битрикс24]" not in stream.getvalue()
    assert "КОНТРОЛЬ ОСТАТКОВ | DEMO" in stream.getvalue()
    assert NotificationJournal(result.journal_path).count() == 13


def test_next_day_sends_new_daily_plan_in_same_journal(tmp_path) -> None:
    run_demo(tmp_path, as_of_date=DAY, stream=StringIO())
    result = run_demo(tmp_path, as_of_date=NEXT_DAY, stream=StringIO())
    assert (result.stats.sent, result.stats.skipped) == (13, 0)
    assert result.report_path.name == "stock_report_2026-12-15.xlsx"
    assert result.report_path.exists()
    assert NotificationJournal(result.journal_path).count() == 26


def test_reset_demo_state_gives_clean_repeat(tmp_path) -> None:
    run_demo(tmp_path, as_of_date=DAY, stream=StringIO())
    result = run_demo(tmp_path, as_of_date=DAY, reset_state=True, stream=StringIO())
    assert (result.stats.sent, result.stats.skipped) == (13, 0)
    assert NotificationJournal(result.journal_path).count() == 13


def test_demo_makes_no_outbound_network_calls(tmp_path, monkeypatch) -> None:
    def deny(*args, **kwargs):
        raise AssertionError("DEMO не должен открывать сетевые соединения")

    monkeypatch.setattr(socket.socket, "connect", deny)
    monkeypatch.setattr(socket.socket, "connect_ex", deny)
    monkeypatch.setattr(socket, "create_connection", deny)
    monkeypatch.setattr(socket, "getaddrinfo", deny)
    result = run_demo(tmp_path, as_of_date=DAY, stream=StringIO())
    assert result.stats.sent == 13


def test_corrupted_journal_fails_closed_before_report_and_notifications(tmp_path) -> None:
    directory = tmp_path / "broken"
    directory.mkdir()
    journal_path = directory / "notifications.sqlite3"
    garbage = b"not a sqlite database" * 30
    journal_path.write_bytes(garbage)
    stream = StringIO()
    with pytest.raises(StateError):
        run_demo(directory, as_of_date=DAY, stream=stream)
    assert stream.getvalue() == ""
    assert list(directory.glob("*.xlsx")) == []
    assert journal_path.read_bytes() == garbage


def test_failed_notification_is_not_journaled_and_is_delivered_on_retry(tmp_path) -> None:
    notifications = demo_notifications()
    target = next(
        item
        for item in notifications
        if item.event_type is EventType.BITRIX_TASK and item.sku == "DEMO-002"
    )

    class FailsOne(RecordingNotifier):
        def send(self, notification: Notification) -> None:
            if notification == target:
                raise PermanentDeliveryError("HTTP 400: демонстрационный отказ")
            super().send(notification)

    journal = NotificationJournal(tmp_path / "state.sqlite3")
    journal.initialize()
    failing = FailsOne()
    stats, errors = deliver_notifications(
        notifications,
        journal,
        failing,
        DAY,
        policy=RetryPolicy(max_attempts=2),
        sleep=lambda _: None,
    )
    assert stats.planned == 13 and stats.sent == 12 and stats.skipped == 0 and stats.failed == 1
    assert len(errors) == 1 and target.title in errors[0]
    assert journal.count() == 12
    assert journal.is_delivered(target.idempotency_key(DAY)) is False
    assert len(failing.sent) == 12

    healthy = RecordingNotifier()
    stats, errors = deliver_notifications(
        notifications, journal, healthy, DAY, sleep=lambda _: None
    )
    assert (stats.planned, stats.sent, stats.skipped, stats.failed) == (13, 1, 12, 0)
    assert errors == ()
    assert healthy.sent == [target]
    assert journal.count() == 13


def test_new_critical_sku_same_day_is_the_only_new_delivery(tmp_path) -> None:
    original_metrics = analyze_snapshots(DemoSource().fetch())
    original_notifications = build_notifications(original_metrics, DAY)
    journal = NotificationJournal(tmp_path / "state.sqlite3")
    journal.initialize()
    first = RecordingNotifier()
    stats, _ = deliver_notifications(
        original_notifications, journal, first, DAY, sleep=lambda _: None
    )
    assert stats.sent == 13

    newcomer = ProductSnapshot(
        sku="DEMO-099",
        name="Новый синтетический товар",
        marketplace=Marketplace.WB,
        stock_fbo=2,
        stock_fbs=0,
        sales_14d=(2,) * 14,
        current_price=Decimal("500.00"),
        previous_price=Decimal("500.00"),
    )
    extended_metrics = analyze_snapshots([*DemoSource().fetch(), newcomer])
    extended_notifications = build_notifications(extended_metrics, DAY)
    assert len(extended_notifications) == 15
    second = RecordingNotifier()
    stats, errors = deliver_notifications(
        extended_notifications, journal, second, DAY, sleep=lambda _: None
    )
    assert (stats.planned, stats.sent, stats.skipped, stats.failed) == (15, 2, 13, 0)
    assert errors == ()
    assert [(item.event_type, item.sku) for item in second.sent] == [
        (EventType.CRITICAL_STOCK, "DEMO-099"),
        (EventType.BITRIX_TASK, "DEMO-099"),
    ]
    assert {item.sku for item in second.sent} == {"DEMO-099"}
    assert all(item.channel in {Channel.TELEGRAM, Channel.BITRIX24} for item in second.sent)
    assert journal.count() == 15
