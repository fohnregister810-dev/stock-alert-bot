from __future__ import annotations

from datetime import date

import pytest

from stock_alert_bot.analytics import analyze_snapshot, analyze_snapshots
from stock_alert_bot.commands import HELP_TEXT, handle_command
from stock_alert_bot.formatting import format_digest
from stock_alert_bot.sources.demo import DemoSource

DAY = date(2026, 12, 14)


@pytest.fixture
def metrics():
    return analyze_snapshots(DemoSource().fetch())


def test_report_command_returns_digest(metrics) -> None:
    assert handle_command("/report", metrics, DAY) == format_digest(metrics, DAY)


def test_critical_command_lists_only_critical_items(metrics) -> None:
    answer = handle_command("/critical", metrics, DAY)
    lines = answer.splitlines()
    assert lines[0] == "Критические остатки на 14.12.2026"
    assert len(lines) == 5
    assert [line.split()[1] for line in lines[1:]] == [
        "DEMO-004",
        "DEMO-001",
        "DEMO-003",
        "DEMO-002",
    ]
    assert "DEMO-005" not in answer
    assert "DEMO-011" not in answer


def test_critical_command_when_nothing_critical(make_product) -> None:
    metrics = [analyze_snapshot(make_product(stock_fbo=100, sales_14d=(1,) * 14))]
    assert handle_command("/critical", metrics, DAY) == (
        "Критические остатки на 14.12.2026\nКритических позиций нет."
    )


def test_sku_command_is_case_insensitive_and_trims_argument(metrics) -> None:
    answer = handle_command("  /sku   demo-001   ", metrics, DAY)
    assert answer.startswith("DEMO-001 - Термокружка походная 450 мл")
    assert "Статус: КРИТИЧНО" in answer
    assert "рекомендуемый дозаказ: 36 шт." in answer


def test_sku_command_requires_argument_and_reports_unknown(metrics) -> None:
    assert handle_command("/sku", metrics, DAY) == "Укажите код товара: /sku DEMO-001"
    assert handle_command("/sku    ", metrics, DAY) == "Укажите код товара: /sku DEMO-001"
    unknown = handle_command("/sku NOPE-999", metrics, DAY)
    assert unknown.startswith("Товар NOPE-999 не найден.")


@pytest.mark.parametrize(
    "text",
    ["/help", "/start", "/start@demo_bot", "", "   "],
)
def test_help_and_empty_input(metrics, text: str) -> None:
    assert handle_command(text, metrics, DAY) == HELP_TEXT


def test_telegram_bot_suffix_and_unknown_command(metrics) -> None:
    assert handle_command("/critical@my_bot", metrics, DAY).startswith("Критические остатки")
    assert handle_command("/sku@my_bot DEMO-012", metrics, DAY).startswith("DEMO-012")
    assert handle_command("/report@my_bot", metrics, DAY) == format_digest(metrics, DAY)
    unknown = handle_command("/unknown", metrics, DAY)
    assert unknown.startswith("Неизвестная команда.\n")
    assert HELP_TEXT in unknown
