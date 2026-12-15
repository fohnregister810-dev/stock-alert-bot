from __future__ import annotations

from decimal import Decimal
from typing import Any

import pytest

from stock_alert_bot.models import Marketplace, ProductSnapshot


@pytest.fixture
def make_product() -> Any:
    """Фабрика валидного снимка с возможностью переопределить любое поле."""

    def _make(**overrides: Any) -> ProductSnapshot:
        data: dict[str, Any] = {
            "sku": "TEST-001",
            "name": "Тестовый товар",
            "marketplace": Marketplace.WB,
            "stock_fbo": 10,
            "stock_fbs": 0,
            "sales_14d": (1,) * 14,
            "current_price": Decimal("1000.00"),
            "previous_price": Decimal("1000.00"),
            "target_days": 21,
        }
        data.update(overrides)
        return ProductSnapshot(**data)

    return _make
