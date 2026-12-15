"""Формирование человекочитаемых сообщений. Чистые функции без ввода-вывода."""

from __future__ import annotations

from datetime import date
from decimal import ROUND_HALF_UP, Decimal

from .analytics import status_counts
from .models import AlertStatus, ProductMetrics


def format_decimal(value: Decimal, places: int = 1) -> str:
    quantum = Decimal(1).scaleb(-places)
    return f"{value.quantize(quantum, rounding=ROUND_HALF_UP):.{places}f}"


def format_price(value: Decimal) -> str:
    return format_decimal(value, 2)


def format_days(item: ProductMetrics) -> str:
    return "н/д" if item.days_left is None else format_decimal(item.days_left, 1)


def format_avg(item: ProductMetrics) -> str:
    return format_decimal(item.avg_daily_sales, 2)


def format_price_change(item: ProductMetrics) -> str:
    if item.price_change_pct is None:
        return "н/д"
    rendered = format_decimal(item.price_change_pct, 1)
    if rendered in {"0.0", "-0.0"}:
        return "0.0%"
    sign = "+" if item.price_change_pct > 0 else ""
    return f"{sign}{rendered}%"


def format_date(as_of_date: date) -> str:
    return f"{as_of_date:%d.%m.%Y}"


def _risk_line(item: ProductMetrics) -> str:
    product = item.product
    return (
        f"- {product.sku} {product.name}: остаток {item.total_stock} шт., "
        f"хватит на {format_days(item)} дн., дозаказ {item.recommended_order} шт."
    )


def _price_line(item: ProductMetrics) -> str:
    product = item.product
    return (
        f"- {product.sku}: {format_price(product.previous_price or Decimal('0'))} -> "
        f"{format_price(product.current_price)} руб. ({format_price_change(item)})"
    )


def format_digest(metrics: list[ProductMetrics], as_of_date: date) -> str:
    counts = status_counts(metrics)
    total_order = sum(item.recommended_order for item in metrics)
    critical = [item for item in metrics if item.status is AlertStatus.CRITICAL]
    warning = [item for item in metrics if item.status is AlertStatus.WARNING]
    price_alerts = [item for item in metrics if item.price_alert]

    lines = [
        f"Дайджест остатков на {format_date(as_of_date)}",
        (
            f"SKU: {len(metrics)} | Критично: {counts[AlertStatus.CRITICAL]} | "
            f"Внимание: {counts[AlertStatus.WARNING]} | ОК: {counts[AlertStatus.OK]} | "
            f"Нет продаж: {counts[AlertStatus.NO_SALES]}"
        ),
        f"Суммарный рекомендуемый дозаказ: {total_order} шт.",
        "",
        "КРИТИЧНО:",
    ]
    lines.extend(_risk_line(item) for item in critical)
    if not critical:
        lines.append("- нет позиций")
    lines.extend(["", "ВНИМАНИЕ:"])
    lines.extend(_risk_line(item) for item in warning)
    if not warning:
        lines.append("- нет позиций")
    lines.extend(["", "ИЗМЕНЕНИЯ ЦЕНЫ (порог 15%):"])
    lines.extend(_price_line(item) for item in price_alerts)
    if not price_alerts:
        lines.append("- нет позиций")
    return "\n".join(lines)


def format_critical_alert(item: ProductMetrics, as_of_date: date) -> str:
    product = item.product
    return "\n".join(
        [
            f"СРОЧНО: заканчивается {product.sku} - {product.name}",
            f"Дата: {format_date(as_of_date)} | Площадка: {product.marketplace.value}",
            (
                f"Остаток: {item.total_stock} шт. (FBO: {product.stock_fbo}, "
                f"FBS: {product.stock_fbs})"
            ),
            (
                f"Продажи: {item.sales_total} шт. за 14 дней, "
                f"в среднем {format_avg(item)} шт./день; "
                f"хватит на {format_days(item)} дн."
            ),
            (
                f"Целевой запас: {product.target_days} дн. "
                f"Рекомендуемый дозаказ: {item.recommended_order} шт."
            ),
        ]
    )


def format_price_alert(item: ProductMetrics, as_of_date: date) -> str:
    product = item.product
    if not item.price_alert or product.previous_price is None or item.price_change_pct is None:
        raise ValueError("Ценовой алерт не сформирован")
    verb = "выросла" if item.price_change_pct > 0 else "снизилась"
    return "\n".join(
        [
            f"Цена {verb}: {product.sku} - {product.name}",
            f"Дата: {format_date(as_of_date)} | Площадка: {product.marketplace.value}",
            (
                f"{format_price(product.previous_price)} -> "
                f"{format_price(product.current_price)} руб. "
                f"({format_price_change(item)})"
            ),
            (
                f"Остаток: {item.total_stock} шт., хватит на {format_days(item)} дн. | "
                f"Статус: {item.status.value}"
            ),
        ]
    )


def format_bitrix_task(item: ProductMetrics, as_of_date: date) -> tuple[str, str]:
    product = item.product
    title = f"Пополнить запас: {product.sku} - {product.name} (осталось на {format_days(item)} дн.)"
    description = "\n".join(
        [
            format_critical_alert(item, as_of_date),
            "",
            f"Рекомендуемое количество к заказу: {item.recommended_order} шт.",
            "Источник: DEMO (синтетические данные), задача не отправлена в реальный Битрикс24.",
        ]
    )
    return title, description


def format_sku_card(item: ProductMetrics, as_of_date: date) -> str:
    product = item.product
    previous = (
        format_price(product.previous_price) if product.previous_price is not None else "нет данных"
    )
    alert = "да" if item.price_alert else "нет"
    return "\n".join(
        [
            f"{product.sku} - {product.name}",
            f"Дата среза: {format_date(as_of_date)} | Площадка: {product.marketplace.value}",
            f"Статус: {item.status.value}",
            (
                f"Остаток: {item.total_stock} шт. (FBO: {product.stock_fbo}, "
                f"FBS: {product.stock_fbs})"
            ),
            (
                f"Продажи: {item.sales_total} шт. за 14 дней, "
                f"в среднем {format_avg(item)} шт./день; "
                f"хватит на {format_days(item)} дн."
            ),
            (
                f"Целевой запас: {product.target_days} дн.; "
                f"рекомендуемый дозаказ: {item.recommended_order} шт."
            ),
            (
                f"Цена: {format_price(product.current_price)} руб.; прежняя: {previous}; "
                f"изменение: {format_price_change(item)}; ценовой алерт: {alert}"
            ),
        ]
    )


def _short(text: str, width: int) -> str:
    if len(text) <= width:
        return text
    return text[: width - 1] + "…"


def format_console_report(
    metrics: list[ProductMetrics],
    as_of_date: date,
    *,
    header_line: str = (
        "КОНТРОЛЬ ОСТАТКОВ | DEMO | только синтетические данные, внешние отправки выключены"
    ),
) -> str:
    counts = status_counts(metrics)
    total_order = sum(item.recommended_order for item in metrics)
    lines = [
        "=" * 118,
        header_line,
        (
            f"Дата среза: {format_date(as_of_date)} | SKU: {len(metrics)} | "
            f"Критично: {counts[AlertStatus.CRITICAL]} | Внимание: {counts[AlertStatus.WARNING]} | "
            f"ОК: {counts[AlertStatus.OK]} | Нет продаж: {counts[AlertStatus.NO_SALES]}"
        ),
        f"Суммарный рекомендуемый дозаказ: {total_order} шт.",
        "-" * 118,
        (
            f"{'SKU':<9} | {'Товар':<31} | {'FBO':>4} | {'FBS':>4} | {'Всего':>5} | "
            f"{'Ср./день':>8} | {'Дней':>6} | {'Статус':<11} | {'Дозаказ':>7} | "
            f"{'Цена':>9} | {'Изм. %':>8} | {'Алерт':<5}"
        ),
        "-" * 118,
    ]
    for item in metrics:
        product = item.product
        alert = "ДА" if item.price_alert else "-"
        lines.append(
            f"{product.sku:<9} | {_short(product.name, 31):<31} | {product.stock_fbo:>4} | "
            f"{product.stock_fbs:>4} | {item.total_stock:>5} | {format_avg(item):>8} | "
            f"{format_days(item):>6} | {item.status.value:<11} | {item.recommended_order:>7} | "
            f"{format_price(product.current_price):>9} | {format_price_change(item):>8} | "
            f"{alert:<5}"
        )
    lines.extend(
        [
            "-" * 118,
            "Формулы: средние продажи = продажи за 14 дней / 14; "
            "дней запаса = остаток / средние продажи.",
            "Статусы: КРИТИЧНО < 7 дн.; ВНИМАНИЕ = 7-14 дн. включительно; "
            "ОК > 14 дн.; НЕТ ПРОДАЖ = 0 продаж.",
            "Дозаказ = до целевого запаса в днях, округление вверх до целой штуки; "
            "при отсутствии продаж = 0.",
            "Ценовой алерт: изменение относительно прежней цены по модулю >= 15%.",
        ]
    )
    return "\n".join(lines)
