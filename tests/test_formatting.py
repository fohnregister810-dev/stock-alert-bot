from __future__ import annotations

from datetime import date
from io import StringIO

import pytest

from stock_alert_bot.analytics import analyze_snapshot, analyze_snapshots
from stock_alert_bot.formatting import (
    format_bitrix_task,
    format_console_report,
    format_critical_alert,
    format_digest,
    format_price_alert,
    format_sku_card,
)
from stock_alert_bot.models import AlertStatus
from stock_alert_bot.notifications import Channel, EventType, Notification
from stock_alert_bot.notifiers.demo import DemoNotifier
from stock_alert_bot.sources.demo import DemoSource

DAY = date(2026, 12, 14)


@pytest.fixture
def metrics():
    return analyze_snapshots(DemoSource().fetch())


def test_digest_contains_counts_risks_prices_and_date(metrics) -> None:
    text = format_digest(metrics, DAY)
    assert "Дайджест остатков на 14.12.2026" in text
    assert "SKU: 12 | Критично: 4 | Внимание: 3 | ОК: 3 | Нет продаж: 2" in text
    assert "Суммарный рекомендуемый дозаказ: 249 шт." in text
    assert "КРИТИЧНО:" in text
    assert (
        "- DEMO-004 Массажный валик ручной: остаток 0 шт., хватит на 0.0 дн., дозаказ 11 шт."
        in text
    )
    assert (
        "- DEMO-002 Органайзер для кабелей, 5 секций: остаток 15 шт., "
        "хватит на 5.0 дн., дозаказ 75 шт." in text
    )
    assert "ВНИМАНИЕ:" in text
    assert "DEMO-007" in text
    assert "ИЗМЕНЕНИЯ ЦЕНЫ (порог 15%):" in text
    assert "- DEMO-002: 899.00 -> 749.00 руб. (-16.7%)" in text
    assert "- DEMO-007: 900.00 -> 765.00 руб. (-15.0%)" in text
    assert "DEMO-008" not in text and "DEMO-009" not in text


def test_digest_handles_empty_risk_lists(make_product) -> None:
    item = analyze_snapshot(make_product(stock_fbo=100, sales_14d=(1,) * 14))
    assert item.status is AlertStatus.OK
    text = format_digest([item], DAY)
    assert "КРИТИЧНО:\n- нет позиций" in text
    assert "ВНИМАНИЕ:\n- нет позиций" in text
    assert "ИЗМЕНЕНИЯ ЦЕНЫ (порог 15%):\n- нет позиций" in text
    assert "Критично: 0 | Внимание: 0 | ОК: 1 | Нет продаж: 0" in text


def test_price_alert_messages_for_growth_and_drop(metrics) -> None:
    by_sku = {item.product.sku: item for item in metrics}
    growth = format_price_alert(by_sku["DEMO-004"], DAY)
    drop = format_price_alert(by_sku["DEMO-002"], DAY)
    assert "Цена выросла: DEMO-004 - Массажный валик ручной" in growth
    assert "1000.00 -> 1150.00 руб. (+15.0%)" in growth
    assert "Цена снизилась: DEMO-002" in drop
    assert "899.00 -> 749.00 руб. (-16.7%)" in drop
    assert "Статус: КРИТИЧНО" in drop
    with pytest.raises(ValueError, match="Ценовой алерт не сформирован"):
        format_price_alert(by_sku["DEMO-006"], DAY)


def test_critical_alert_and_bitrix_task_include_actionable_fields(metrics) -> None:
    item = next(item for item in metrics if item.product.sku == "DEMO-002")
    alert = format_critical_alert(item, DAY)
    assert "СРОЧНО: заканчивается DEMO-002 - Органайзер для кабелей, 5 секций" in alert
    assert "Остаток: 15 шт. (FBO: 15, FBS: 0)" in alert
    assert "в среднем 3.00 шт./день; хватит на 5.0 дн." in alert
    assert "Целевой запас: 30 дн. Рекомендуемый дозаказ: 75 шт." in alert
    title, description = format_bitrix_task(item, DAY)
    assert (
        title
        == "Пополнить запас: DEMO-002 - Органайзер для кабелей, 5 секций (осталось на 5.0 дн.)"
    )
    assert "Рекомендуемое количество к заказу: 75 шт." in description
    assert "задача не отправлена в реальный Битрикс24" in description


def test_sku_card_for_regular_and_no_sales_products(metrics) -> None:
    by_sku = {item.product.sku: item for item in metrics}
    critical = format_sku_card(by_sku["DEMO-004"], DAY)
    assert "DEMO-004 - Массажный валик ручной" in critical
    assert "Статус: КРИТИЧНО" in critical
    assert "Остаток: 0 шт. (FBO: 0, FBS: 0)" in critical
    assert "в среднем 0.50 шт./день; хватит на 0.0 дн." in critical
    assert "рекомендуемый дозаказ: 11 шт." in critical
    assert "изменение: +15.0%; ценовой алерт: да" in critical

    no_sales = format_sku_card(by_sku["DEMO-012"], DAY)
    assert "Статус: НЕТ ПРОДАЖ" in no_sales
    assert "Продажи: 0 шт. за 14 дней, в среднем 0.00 шт./день; хватит на н/д дн." in no_sales
    assert "прежняя: нет данных; изменение: н/д; ценовой алерт: нет" in no_sales
    assert "Целевой запас: 21 дн.; рекомендуемый дозаказ: 0 шт." in no_sales


def test_console_report_lists_all_skus_and_explanations(metrics) -> None:
    text = format_console_report(metrics, DAY)
    assert "КОНТРОЛЬ ОСТАТКОВ | DEMO" in text
    assert "Критично: 4 | Внимание: 3 | ОК: 3 | Нет продаж: 2" in text
    assert "Суммарный рекомендуемый дозаказ: 249 шт." in text
    for number in range(1, 13):
        assert f"DEMO-{number:03d}" in text
    assert "КРИТИЧНО < 7 дн." in text
    assert "НЕТ ПРОДАЖ = 0 продаж" in text
    assert "Дозаказ = до целевого запаса" in text
    assert len(text.splitlines()) == 12 + 3 + 5 + 4


@pytest.mark.parametrize(
    ("channel", "prefix"),
    [(Channel.TELEGRAM, "[DEMO][Telegram]"), (Channel.BITRIX24, "[DEMO][Битрикс24]")],
)
def test_demo_notifier_prints_indented_message_without_side_effects(channel, prefix) -> None:
    stream = StringIO()
    notification = Notification(
        channel, EventType.DIGEST, None, "Заголовок", "строка 1\n\nстрока 2"
    )
    DemoNotifier(stream).send(notification)
    assert stream.getvalue() == f"{prefix} Заголовок\n    строка 1\n\n    строка 2\n"


def test_near_threshold_price_change_is_not_rendered_as_alert(metrics) -> None:
    by_sku = {item.product.sku: item for item in metrics}
    near = by_sku["DEMO-006"]
    assert near.price_alert is False
    with pytest.raises(ValueError, match="Ценовой алерт не сформирован"):
        format_price_alert(near, DAY)
    events = format_digest(metrics, DAY).split("ИЗМЕНЕНИЯ ЦЕНЫ (порог 15%):", maxsplit=1)[1]
    assert "DEMO-006" not in events
    assert "DEMO-010" in events
    assert "-29.6%" in format_price_alert(by_sku["DEMO-010"], DAY)
