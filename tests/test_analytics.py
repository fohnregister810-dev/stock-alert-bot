from __future__ import annotations

from decimal import Decimal

import pytest

from stock_alert_bot.analytics import (
    PRICE_ALERT_THRESHOLD_PCT,
    analyze_snapshot,
    analyze_snapshots,
    status_counts,
)
from stock_alert_bot.models import (
    AlertStatus,
    Marketplace,
    ProductSnapshot,
    ValidationError,
)
from stock_alert_bot.sources.demo import DemoSource


def test_demo_dataset_has_expected_statuses_counts_and_order() -> None:
    snapshots = DemoSource().fetch()
    assert len(snapshots) == 12
    metrics = analyze_snapshots(snapshots)

    assert [item.product.sku for item in metrics] == [
        "DEMO-004",
        "DEMO-001",
        "DEMO-003",
        "DEMO-002",
        "DEMO-005",
        "DEMO-006",
        "DEMO-007",
        "DEMO-010",
        "DEMO-008",
        "DEMO-009",
        "DEMO-011",
        "DEMO-012",
    ]
    actual = {item.product.sku: item.status for item in metrics}
    assert actual == {
        "DEMO-001": AlertStatus.CRITICAL,
        "DEMO-002": AlertStatus.CRITICAL,
        "DEMO-003": AlertStatus.CRITICAL,
        "DEMO-004": AlertStatus.CRITICAL,
        "DEMO-005": AlertStatus.WARNING,
        "DEMO-006": AlertStatus.WARNING,
        "DEMO-007": AlertStatus.WARNING,
        "DEMO-008": AlertStatus.OK,
        "DEMO-009": AlertStatus.OK,
        "DEMO-010": AlertStatus.OK,
        "DEMO-011": AlertStatus.NO_SALES,
        "DEMO-012": AlertStatus.NO_SALES,
    }
    assert status_counts(metrics) == {
        AlertStatus.CRITICAL: 4,
        AlertStatus.WARNING: 3,
        AlertStatus.OK: 3,
        AlertStatus.NO_SALES: 2,
    }


def test_demo_dataset_expected_recommendations_and_price_alerts() -> None:
    metrics = {item.product.sku: item for item in analyze_snapshots(DemoSource().fetch())}
    assert {sku: item.recommended_order for sku, item in metrics.items()} == {
        "DEMO-001": 36,
        "DEMO-002": 75,
        "DEMO-003": 33,
        "DEMO-004": 11,
        "DEMO-005": 42,
        "DEMO-006": 22,
        "DEMO-007": 16,
        "DEMO-008": 2,
        "DEMO-009": 0,
        "DEMO-010": 12,
        "DEMO-011": 0,
        "DEMO-012": 0,
    }
    assert sum(item.recommended_order for item in metrics.values()) == 249
    assert {sku for sku, item in metrics.items() if item.price_alert} == {
        "DEMO-002",
        "DEMO-004",
        "DEMO-007",
        "DEMO-010",
    }

    zero = metrics["DEMO-004"]
    assert zero.total_stock == 0
    assert zero.avg_daily_sales == Decimal("0.5")
    assert zero.days_left == 0
    assert zero.price_change_pct == Decimal("15")
    assert zero.recommended_order == 11  # ceil(21 * 0.5)

    fractional = metrics["DEMO-003"]
    assert fractional.total_stock == 9
    assert fractional.days_left == Decimal("4.5")
    assert metrics["DEMO-002"].price_change_pct == Decimal("-150") / Decimal("899") * 100
    assert metrics["DEMO-006"].price_change_pct == Decimal("-200") / Decimal("1590") * 100
    assert metrics["DEMO-007"].price_change_pct == Decimal("-15")
    assert metrics["DEMO-012"].price_change_pct is None
    assert metrics["DEMO-006"].price_alert is False
    assert metrics["DEMO-012"].price_alert is False
    assert metrics["DEMO-002"].product.target_days == 30


@pytest.mark.parametrize(
    ("stock", "expected_status", "expected_days"),
    [
        (0, AlertStatus.CRITICAL, Decimal("0")),
        (13, AlertStatus.CRITICAL, Decimal("6.5")),
        (14, AlertStatus.WARNING, Decimal("7")),
        (28, AlertStatus.WARNING, Decimal("14")),
        (29, AlertStatus.OK, Decimal("14.5")),
        (30, AlertStatus.OK, Decimal("15")),
    ],
)
def test_day_threshold_boundaries(
    make_product, stock: int, expected_status: AlertStatus, expected_days: Decimal
) -> None:
    product = make_product(stock_fbo=stock, sales_14d=(2,) * 14, target_days=21)
    result = analyze_snapshot(product)
    assert result.avg_daily_sales == Decimal("2")
    assert result.days_left == expected_days
    assert result.status is expected_status


def test_zero_stock_with_sales_is_critical_and_restocks_to_target(make_product) -> None:
    result = analyze_snapshot(make_product(stock_fbo=0, stock_fbs=0, sales_14d=(2,) * 14))
    assert result.days_left == 0
    assert result.status is AlertStatus.CRITICAL
    assert result.recommended_order == 42


def test_fractional_demand_is_rounded_up_to_whole_units(make_product) -> None:
    sales = (0, 1, 0, 0, 1, 0, 1, 0, 0, 1, 0, 0, 1, 2)
    empty = analyze_snapshot(
        make_product(stock_fbo=0, stock_fbs=0, sales_14d=sales, target_days=21)
    )
    one_left = analyze_snapshot(
        make_product(stock_fbo=1, stock_fbs=0, sales_14d=sales, target_days=21)
    )
    assert empty.avg_daily_sales == Decimal("0.5")
    assert empty.target_stock == Decimal("10.5")
    assert empty.recommended_order == 11
    assert one_left.recommended_order == 10  # ceil(10.5 - 1) = ceil(9.5)


def test_target_days_override_and_overstock(make_product) -> None:
    extended = analyze_snapshot(make_product(stock_fbo=15, sales_14d=(3,) * 14, target_days=30))
    assert extended.avg_daily_sales == 3
    assert extended.target_stock == 90
    assert extended.recommended_order == 75
    overstock = analyze_snapshot(make_product(stock_fbo=500, sales_14d=(1,) * 14))
    assert overstock.status is AlertStatus.OK
    assert overstock.recommended_order == 0


def test_zero_sales_has_no_days_no_order_and_no_target_stock(make_product) -> None:
    result = analyze_snapshot(
        make_product(stock_fbo=12, stock_fbs=8, sales_14d=(0,) * 14, target_days=30)
    )
    assert result.sales_total == 0
    assert result.avg_daily_sales == 0
    assert result.days_left is None
    assert result.status is AlertStatus.NO_SALES
    assert result.target_stock == 0
    assert result.recommended_order == 0


@pytest.mark.parametrize(
    ("previous", "current", "expected_alert"),
    [
        ("1000", "1150", True),
        ("1000", "850", True),
        ("1000", "1149.99", False),
        ("1000", "850.01", False),
        ("1000", "1000", False),
        ("900", "765", True),
    ],
)
def test_price_alert_threshold_is_inclusive(
    make_product, previous: str, current: str, expected_alert: bool
) -> None:
    result = analyze_snapshot(
        make_product(previous_price=Decimal(previous), current_price=Decimal(current))
    )
    assert result.price_alert is expected_alert


def test_price_change_without_previous_price_is_not_computed(make_product) -> None:
    result = analyze_snapshot(make_product(previous_price=None))
    assert result.price_change_pct is None
    assert result.price_alert is False
    assert PRICE_ALERT_THRESHOLD_PCT == Decimal("15")


def test_price_change_is_computed_signed_and_independent_of_sales(make_product) -> None:
    up = analyze_snapshot(
        make_product(previous_price=Decimal("800"), current_price=Decimal("1000"))
    )
    down = analyze_snapshot(
        make_product(
            sales_14d=(0,) * 14, previous_price=Decimal("1000"), current_price=Decimal("800")
        )
    )
    assert up.price_change_pct == Decimal("25")
    assert up.price_alert is True
    assert down.price_change_pct == Decimal("-20")
    assert down.price_alert is True
    assert down.status is AlertStatus.NO_SALES


def test_analysis_does_not_mutate_snapshot(make_product) -> None:
    product = make_product(stock_fbo=4, stock_fbs=6, sales_14d=tuple(range(1, 15)))
    before = (product.sku, product.name, product.stock_fbo, product.stock_fbs, product.sales_14d)
    result = analyze_snapshot(product)
    after = (product.sku, product.name, product.stock_fbo, product.stock_fbs, product.sales_14d)
    assert before == after
    assert result.product is product


def test_sku_is_normalized_and_duplicates_are_rejected(make_product) -> None:
    normalized = make_product(sku="  demo-77  ", name="  Имя  ")
    assert normalized.sku == "DEMO-77"
    assert normalized.name == "Имя"
    with pytest.raises(ValidationError, match="Повторяющийся SKU"):
        analyze_snapshots([make_product(sku="dup"), make_product(sku=" DUP ")])


@pytest.mark.parametrize(
    "overrides",
    [
        {"sku": ""},
        {"sku": "   "},
        {"sku": "DEMO 1"},
        {"name": "   "},
        {"marketplace": "WB"},
        {"stock_fbo": -1},
        {"stock_fbs": -1},
        {"stock_fbo": True},
        {"stock_fbs": 1.5},
        {"sales_14d": [1] * 14},
        {"sales_14d": (1,) * 13},
        {"sales_14d": (1,) * 15},
        {"sales_14d": (-1,) + (1,) * 13},
        {"sales_14d": (True,) + (0,) * 13},
        {"current_price": Decimal("0")},
        {"current_price": Decimal("-1")},
        {"current_price": Decimal("NaN")},
        {"current_price": 100.0},
        {"previous_price": Decimal("0")},
        {"previous_price": Decimal("Infinity")},
        {"target_days": 0},
        {"target_days": True},
        {"target_days": 21.5},
    ],
)
def test_invalid_product_is_rejected(make_product, overrides: dict) -> None:
    with pytest.raises(ValidationError):
        make_product(**overrides)


def test_empty_collection_is_supported() -> None:
    assert analyze_snapshots([]) == []
    assert status_counts([]) == {
        AlertStatus.CRITICAL: 0,
        AlertStatus.WARNING: 0,
        AlertStatus.OK: 0,
        AlertStatus.NO_SALES: 0,
    }


def test_demo_source_returns_new_list_but_same_immutable_snapshots() -> None:
    first = DemoSource().fetch()
    second = DemoSource().fetch()
    assert first is not second
    assert first == second
    assert isinstance(first[0], ProductSnapshot)
    assert all(isinstance(product.marketplace, Marketplace) for product in first)
