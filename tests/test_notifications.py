from __future__ import annotations

from collections import Counter
from datetime import date
from decimal import Decimal

from stock_alert_bot.analytics import analyze_snapshot, analyze_snapshots
from stock_alert_bot.notifications import Channel, EventType, build_notifications
from stock_alert_bot.sources.demo import DemoSource

DAY = date(2026, 12, 14)


def test_demo_notification_plan_has_expected_volume_and_keys() -> None:
    metrics = analyze_snapshots(DemoSource().fetch())
    notifications = build_notifications(metrics, DAY)
    counts = Counter((item.channel, item.event_type) for item in notifications)
    assert counts == {
        (Channel.TELEGRAM, EventType.DIGEST): 1,
        (Channel.TELEGRAM, EventType.CRITICAL_STOCK): 4,
        (Channel.TELEGRAM, EventType.PRICE_ALERT): 4,
        (Channel.BITRIX24, EventType.BITRIX_TASK): 4,
    }
    assert len(notifications) == 13
    keys = [item.idempotency_key(DAY) for item in notifications]
    assert len(set(keys)) == 13
    assert all(item.title and item.body for item in notifications)
    assert notifications[0].channel is Channel.TELEGRAM
    assert notifications[0].sku is None
    assert notifications[0].idempotency_key(DAY) == "telegram:digest:ALL:2026-12-14"
    assert "telegram:critical_stock:DEMO-001:2026-12-14" in keys
    assert "telegram:price_alert:DEMO-004:2026-12-14" in keys
    assert "bitrix24:bitrix_task:DEMO-002:2026-12-14" in keys
    assert build_notifications(metrics, DAY) == notifications


def test_only_critical_items_create_urgent_messages_and_tasks() -> None:
    metrics = analyze_snapshots(DemoSource().fetch())
    notifications = build_notifications(metrics, DAY)
    urgent = [item for item in notifications if item.event_type is EventType.CRITICAL_STOCK]
    tasks = [item for item in notifications if item.event_type is EventType.BITRIX_TASK]
    assert {item.sku for item in urgent} == {"DEMO-001", "DEMO-002", "DEMO-003", "DEMO-004"}
    assert {item.sku for item in tasks} == {"DEMO-001", "DEMO-002", "DEMO-003", "DEMO-004"}
    assert all(item.channel is Channel.TELEGRAM for item in urgent)
    assert all(item.channel is Channel.BITRIX24 for item in tasks)


def test_healthy_product_without_price_alert_gets_only_daily_digest(make_product) -> None:
    metrics = [
        analyze_snapshot(
            make_product(stock_fbo=100, sales_14d=(1,) * 14, previous_price=Decimal("1000"))
        )
    ]
    notifications = build_notifications(metrics, DAY)
    assert len(notifications) == 1
    assert notifications[0].event_type is EventType.DIGEST


def test_healthy_product_with_price_alert_gets_digest_and_price_alert(make_product) -> None:
    metrics = [
        analyze_snapshot(
            make_product(
                stock_fbo=100,
                sales_14d=(1,) * 14,
                previous_price=Decimal("1000"),
                current_price=Decimal("1200"),
            )
        )
    ]
    notifications = build_notifications(metrics, DAY)
    assert [(item.channel, item.event_type, item.sku) for item in notifications] == [
        (Channel.TELEGRAM, EventType.DIGEST, None),
        (Channel.TELEGRAM, EventType.PRICE_ALERT, "TEST-001"),
    ]


def test_idempotency_key_depends_on_date_and_subject() -> None:
    metrics = analyze_snapshots(DemoSource().fetch())
    notifications = build_notifications(metrics, DAY)
    digest = notifications[0]
    assert digest.idempotency_key(date(2026, 12, 15)) == "telegram:digest:ALL:2026-12-15"
    assert digest.idempotency_key(DAY) != digest.idempotency_key(date(2026, 12, 15))
    alert = next(item for item in notifications if item.event_type is EventType.CRITICAL_STOCK)
    assert alert.idempotency_key(DAY).split(":")[2] == alert.sku
    assert digest.idempotency_key(DAY).split(":")[2] == "ALL"
