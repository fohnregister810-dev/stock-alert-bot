"""Порт источника данных: будущие WB/Ozon-клиенты реализуют тот же контракт."""

from __future__ import annotations

from typing import Protocol

from ..models import ProductSnapshot


class SnapshotSource(Protocol):
    def fetch(self) -> list[ProductSnapshot]:
        """Вернуть снимки товаров; проверка и расчёты выполняются в ядре."""
        ...
