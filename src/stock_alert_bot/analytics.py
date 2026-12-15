"""Чистые функции бизнес-аналитики. Формулы и границы описаны в README."""

from __future__ import annotations

from collections.abc import Iterable
from decimal import ROUND_CEILING, Decimal

from .models import (
    SALES_WINDOW_DAYS,
    AlertStatus,
    ProductMetrics,
    ProductSnapshot,
    ValidationError,
)

CRITICAL_THRESHOLD_DAYS = Decimal("7")
WARNING_THRESHOLD_DAYS = Decimal("14")
PRICE_ALERT_THRESHOLD_PCT = Decimal("15")

STATUS_PRIORITY: dict[AlertStatus, int] = {
    AlertStatus.CRITICAL: 0,
    AlertStatus.WARNING: 1,
    AlertStatus.OK: 2,
    AlertStatus.NO_SALES: 3,
}


def analyze_snapshot(product: ProductSnapshot) -> ProductMetrics:
    """Рассчитать показатели одного товара, не изменяя исходный снимок."""
    total_stock = product.stock_fbo + product.stock_fbs
    sales_total = sum(product.sales_14d)
    avg_daily_sales = Decimal(sales_total) / Decimal(SALES_WINDOW_DAYS)
    target_stock = avg_daily_sales * Decimal(product.target_days)

    if sales_total == 0:
        days_left = None
        status = AlertStatus.NO_SALES
        recommended_order = 0
    else:
        days_left = Decimal(total_stock) / avg_daily_sales
        if days_left < CRITICAL_THRESHOLD_DAYS:
            status = AlertStatus.CRITICAL
        elif days_left <= WARNING_THRESHOLD_DAYS:
            status = AlertStatus.WARNING
        else:
            status = AlertStatus.OK

        deficit = target_stock - Decimal(total_stock)
        recommended_order = (
            int(deficit.to_integral_value(rounding=ROUND_CEILING)) if deficit > 0 else 0
        )

    price_change_pct: Decimal | None = None
    if product.previous_price is not None:
        price_change_pct = (
            (product.current_price - product.previous_price)
            / product.previous_price
            * Decimal("100")
        )
    price_alert = (
        price_change_pct is not None and abs(price_change_pct) >= PRICE_ALERT_THRESHOLD_PCT
    )

    return ProductMetrics(
        product=product,
        total_stock=total_stock,
        sales_total=sales_total,
        avg_daily_sales=avg_daily_sales,
        days_left=days_left,
        status=status,
        target_stock=target_stock,
        recommended_order=recommended_order,
        price_change_pct=price_change_pct,
        price_alert=price_alert,
    )


def analyze_snapshots(products: Iterable[ProductSnapshot]) -> list[ProductMetrics]:
    """Проверить уникальность SKU, рассчитать и отсортировать товары по риску."""
    snapshots = list(products)
    seen: set[str] = set()
    for product in snapshots:
        if product.sku in seen:
            raise ValidationError(f"Повторяющийся SKU: {product.sku}")
        seen.add(product.sku)

    metrics = [analyze_snapshot(product) for product in snapshots]
    metrics.sort(
        key=lambda item: (
            STATUS_PRIORITY[item.status],
            Decimal("0") if item.days_left is None else item.days_left,
            item.product.sku,
        )
    )
    return metrics


def status_counts(metrics: Iterable[ProductMetrics]) -> dict[AlertStatus, int]:
    """Количество SKU по каждому статусу, включая нулевые значения."""
    counts = {status: 0 for status in AlertStatus}
    for item in metrics:
        counts[item.status] += 1
    return counts


def summarize_metrics(metrics: Iterable[ProductMetrics]) -> dict[str, int]:
    """Сводные счётчики по набору рассчитанных метрик."""
    items = list(metrics)
    counts = status_counts(items)
    return {
        "total_sku": len(items),
        "critical": counts[AlertStatus.CRITICAL],
        "warning": counts[AlertStatus.WARNING],
        "ok": counts[AlertStatus.OK],
        "no_sales": counts[AlertStatus.NO_SALES],
        "total_stock": sum(item.total_stock for item in items),
        "total_sales_14d": sum(item.sales_total for item in items),
        "total_recommended_order": sum(item.recommended_order for item in items),
        "price_alerts": sum(1 for item in items if item.price_alert),
    }
