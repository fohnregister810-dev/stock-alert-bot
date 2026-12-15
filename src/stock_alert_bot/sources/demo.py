"""Офлайн-источник: только встроенные синтетические снимки, без сети и файлов."""

from __future__ import annotations

from ..models import ProductSnapshot
from .demo_data import DEMO_PRODUCTS


class DemoSource:
    """Возвращает новый список неизменяемых снимков при каждом вызове."""

    def fetch(self) -> list[ProductSnapshot]:
        return list(DEMO_PRODUCTS)
