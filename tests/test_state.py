from __future__ import annotations

import sqlite3
from datetime import UTC, date, datetime, timedelta, timezone

import pytest

from stock_alert_bot.notifications import Channel, EventType, Notification
from stock_alert_bot.state import NotificationJournal, StateError, reset_demo_journal

DAY = date(2026, 12, 14)


def digest() -> Notification:
    return Notification(Channel.TELEGRAM, EventType.DIGEST, None, "Дайджест", "Текст")


def test_initialize_is_idempotent_and_empty(tmp_path) -> None:
    journal = NotificationJournal(tmp_path / "nested" / "state.sqlite3")
    (tmp_path / "nested").mkdir()
    journal.initialize()
    journal.initialize()
    assert journal.count() == 0
    assert journal.is_delivered("missing") is False


def test_mark_delivered_persists_key_and_metadata(tmp_path) -> None:
    path = tmp_path / "state.sqlite3"
    journal = NotificationJournal(path)
    journal.initialize()
    sent_at = datetime(2026, 12, 14, 10, 30, tzinfo=UTC)
    journal.mark_delivered(digest(), DAY, sent_at)
    key = digest().idempotency_key(DAY)
    assert journal.is_delivered(key) is True
    assert journal.is_delivered(digest().idempotency_key(date(2026, 12, 15))) is False
    assert journal.count() == 1

    connection = sqlite3.connect(path)
    try:
        row = connection.execute("SELECT * FROM deliveries").fetchone()
    finally:
        connection.close()
    assert row == (
        "telegram:digest:ALL:2026-12-14",
        "telegram",
        "digest",
        "ALL",
        "2026-12-14",
        "2026-12-14T10:30:00+00:00",
    )


def test_sent_at_is_normalized_to_utc_and_sku_is_preserved(tmp_path) -> None:
    path = tmp_path / "state.sqlite3"
    journal = NotificationJournal(path)
    journal.initialize()
    alert = Notification(Channel.BITRIX24, EventType.BITRIX_TASK, "DEMO-001", "Задача", "Текст")
    plus_three = timezone(timedelta(hours=3))
    journal.mark_delivered(alert, DAY, datetime(2026, 12, 14, 12, 0, tzinfo=plus_three))
    connection = sqlite3.connect(path)
    try:
        row = connection.execute("SELECT key, sku, sent_at FROM deliveries").fetchone()
    finally:
        connection.close()
    assert row == (
        "bitrix24:bitrix_task:DEMO-001:2026-12-14",
        "DEMO-001",
        "2026-12-14T09:00:00+00:00",
    )


def test_duplicate_primary_key_is_reported_as_state_error(tmp_path) -> None:
    journal = NotificationJournal(tmp_path / "state.sqlite3")
    journal.initialize()
    journal.mark_delivered(digest(), DAY)
    with pytest.raises(StateError):
        journal.mark_delivered(digest(), DAY)
    assert journal.count() == 1


def test_corrupted_journal_fails_closed_on_initialize_and_read(tmp_path) -> None:
    path = tmp_path / "state.sqlite3"
    path.write_bytes(b"this is definitely not a sqlite database" * 20)
    journal = NotificationJournal(path)
    with pytest.raises(StateError, match="недоступен или повреждён"):
        journal.initialize()
    with pytest.raises(StateError):
        journal.is_delivered("any")
    with pytest.raises(StateError):
        journal.count()
    assert path.read_bytes().startswith(b"this is definitely")


def test_missing_parent_is_a_state_error_not_silent_creation(tmp_path) -> None:
    journal = NotificationJournal(tmp_path / "no-such-parent" / "state.sqlite3")
    with pytest.raises(StateError):
        journal.initialize()


def test_reset_demo_journal_removes_only_requested_file(tmp_path) -> None:
    target = tmp_path / "notifications.sqlite3"
    neighbour = tmp_path / "keep.txt"
    target.write_bytes(b"demo")
    neighbour.write_text("keep", encoding="utf-8")
    reset_demo_journal(target)
    assert not target.exists()
    assert neighbour.read_text(encoding="utf-8") == "keep"
    reset_demo_journal(target)  # повторный сброс безопасен


def test_reset_refuses_directory_and_reports_state_error(tmp_path) -> None:
    directory = tmp_path / "do-not-delete"
    directory.mkdir()
    with pytest.raises(StateError):
        reset_demo_journal(directory)
    assert directory.is_dir()
