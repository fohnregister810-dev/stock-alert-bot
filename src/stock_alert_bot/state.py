"""Долговечный журнал успешных доставок на стандартном sqlite3."""

from __future__ import annotations

import sqlite3
from datetime import UTC, date, datetime
from pathlib import Path

from .notifications import Notification


class StateError(RuntimeError):
    """Журнал недоступен или повреждён; отправлять уведомления нельзя."""


class NotificationJournal:
    """PRIMARY KEY по ключу идемпотентности; запись только после успешной отправки."""

    def __init__(self, path: Path) -> None:
        self.path = path

    def _connect(self) -> sqlite3.Connection:
        try:
            return sqlite3.connect(self.path)
        except (sqlite3.Error, OSError) as exc:
            raise StateError(f"Не удалось открыть журнал {self.path}: {exc}") from exc

    def initialize(self) -> None:
        connection: sqlite3.Connection | None = None
        try:
            connection = self._connect()
            connection.execute(
                """
                CREATE TABLE IF NOT EXISTS deliveries (
                    key TEXT PRIMARY KEY,
                    channel TEXT NOT NULL,
                    event_type TEXT NOT NULL,
                    sku TEXT NOT NULL,
                    as_of_date TEXT NOT NULL,
                    sent_at TEXT NOT NULL
                )
                """
            )
            connection.commit()
        except (sqlite3.Error, OSError) as exc:
            raise StateError(f"Журнал {self.path} недоступен или повреждён: {exc}") from exc
        finally:
            if connection is not None:
                connection.close()

    def is_delivered(self, key: str) -> bool:
        connection: sqlite3.Connection | None = None
        try:
            connection = self._connect()
            row = connection.execute("SELECT 1 FROM deliveries WHERE key = ?", (key,)).fetchone()
            return row is not None
        except (sqlite3.Error, OSError) as exc:
            raise StateError(f"Не удалось прочитать журнал {self.path}: {exc}") from exc
        finally:
            if connection is not None:
                connection.close()

    def mark_delivered(
        self,
        notification: Notification,
        as_of_date: date,
        sent_at: datetime | None = None,
    ) -> None:
        timestamp = sent_at or datetime.now(UTC)
        key = notification.idempotency_key(as_of_date)
        connection: sqlite3.Connection | None = None
        try:
            connection = self._connect()
            connection.execute(
                """
                INSERT INTO deliveries (key, channel, event_type, sku, as_of_date, sent_at)
                VALUES (?, ?, ?, ?, ?, ?)
                """,
                (
                    key,
                    notification.channel.value,
                    notification.event_type.value,
                    notification.sku or "ALL",
                    as_of_date.isoformat(),
                    timestamp.astimezone(UTC).isoformat(timespec="seconds"),
                ),
            )
            connection.commit()
        except (sqlite3.Error, OSError) as exc:
            raise StateError(f"Не удалось сохранить доставку в {self.path}: {exc}") from exc
        finally:
            if connection is not None:
                connection.close()

    def count(self) -> int:
        connection: sqlite3.Connection | None = None
        try:
            connection = self._connect()
            row = connection.execute("SELECT COUNT(*) FROM deliveries").fetchone()
            return int(row[0]) if row is not None else 0
        except (sqlite3.Error, OSError) as exc:
            raise StateError(f"Не удалось прочитать журнал {self.path}: {exc}") from exc
        finally:
            if connection is not None:
                connection.close()


def reset_demo_journal(path: Path) -> None:
    """Удалить только указанный демо-журнал; вызывающий код отвечает за выбор пути."""
    try:
        path.unlink(missing_ok=True)
    except OSError as exc:
        raise StateError(f"Не удалось сбросить демо-журнал {path}: {exc}") from exc
