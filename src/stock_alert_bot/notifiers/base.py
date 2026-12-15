"""Порт транспорта уведомлений для будущих реальных адаптеров."""

from __future__ import annotations

from typing import Protocol

from ..notifications import Notification


class Notifier(Protocol):
    def send(self, notification: Notification) -> None:
        """Доставить уведомление один раз; временные сбои сигнализируются исключениями."""
        ...
