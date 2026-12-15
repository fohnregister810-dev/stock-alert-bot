"""Объединение нескольких источников SnapshotSource с защитой от дублей SKU."""

from __future__ import annotations

from collections.abc import Sequence

from ..models import ProductSnapshot, ValidationError
from .base import SnapshotSource


class CompositeSource:
    """Последовательно забирает снимки из всех источников и проверяет уникальность SKU."""

    def __init__(self, sources: Sequence[SnapshotSource]) -> None:
        if not sources:
            raise ValueError("Нужен хотя бы один источник данных")
        self._sources = tuple(sources)

    def fetch(self) -> list[ProductSnapshot]:
        combined: list[ProductSnapshot] = []
        seen: set[str] = set()
        for source in self._sources:
            for item in source.fetch():
                if item.sku in seen:
                    raise ValidationError(
                        f"Дублирующийся SKU {item.sku} при объединении источников"
                    )
                seen.add(item.sku)
                combined.append(item)
        return combined
