"""Доменные модели. Только стандартная библиотека и никаких секретов."""

from __future__ import annotations

from dataclasses import dataclass
from decimal import Decimal
from enum import StrEnum

SALES_WINDOW_DAYS = 14


class ValidationError(ValueError):
    """Входные данные товара не соответствуют контракту."""


class Marketplace(StrEnum):
    WB = "WB"
    OZON = "OZON"


class AlertStatus(StrEnum):
    CRITICAL = "КРИТИЧНО"
    WARNING = "ВНИМАНИЕ"
    OK = "ОК"
    NO_SALES = "НЕТ ПРОДАЖ"


def _is_plain_int(value: object) -> bool:
    return isinstance(value, int) and not isinstance(value, bool)


def _is_decimal(value: object) -> bool:
    return isinstance(value, Decimal) and value.is_finite()


@dataclass(frozen=True, slots=True)
class ProductSnapshot:
    """Снимок одного товара на дату расчёта."""

    sku: str
    name: str
    marketplace: Marketplace
    stock_fbo: int
    stock_fbs: int
    sales_14d: tuple[int, ...]
    current_price: Decimal
    previous_price: Decimal | None = None
    target_days: int = 21

    def __post_init__(self) -> None:
        if not isinstance(self.sku, str) or not self.sku.strip():
            raise ValidationError("SKU должен быть непустой строкой")
        sku = self.sku.strip().upper()
        if any(ch.isspace() for ch in sku):
            raise ValidationError("SKU не должен содержать пробелы")
        object.__setattr__(self, "sku", sku)

        if not isinstance(self.name, str) or not self.name.strip():
            raise ValidationError(f"{sku}: наименование не должно быть пустым")
        object.__setattr__(self, "name", self.name.strip())

        if not isinstance(self.marketplace, Marketplace):
            raise ValidationError(
                f"{sku}: площадка должна быть Marketplace.WB или Marketplace.OZON"
            )
        for label, value in (("stock_fbo", self.stock_fbo), ("stock_fbs", self.stock_fbs)):
            if not _is_plain_int(value) or value < 0:
                raise ValidationError(f"{sku}: {label} должен быть целым числом >= 0")

        if not isinstance(self.sales_14d, tuple) or len(self.sales_14d) != SALES_WINDOW_DAYS:
            raise ValidationError(f"{sku}: нужна история ровно из {SALES_WINDOW_DAYS} дней")
        if any(not _is_plain_int(value) or value < 0 for value in self.sales_14d):
            raise ValidationError(f"{sku}: продажи должны быть целыми числами >= 0")

        if not _is_decimal(self.current_price) or self.current_price <= 0:
            raise ValidationError(f"{sku}: текущая цена должна быть положительным конечным Decimal")
        if self.previous_price is not None and (
            not _is_decimal(self.previous_price) or self.previous_price <= 0
        ):
            raise ValidationError(f"{sku}: прежняя цена должна быть положительной или None")
        if not _is_plain_int(self.target_days) or self.target_days <= 0:
            raise ValidationError(f"{sku}: целевой запас в днях должен быть целым числом > 0")


@dataclass(frozen=True, slots=True)
class ProductMetrics:
    """Рассчитанные показатели; snapshot сохраняется без изменений."""

    product: ProductSnapshot
    total_stock: int
    sales_total: int
    avg_daily_sales: Decimal
    days_left: Decimal | None
    status: AlertStatus
    target_stock: Decimal
    recommended_order: int
    price_change_pct: Decimal | None
    price_alert: bool
