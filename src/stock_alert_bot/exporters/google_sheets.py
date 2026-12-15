"""Адаптер синхронизации сводки остатков с Google Sheets (опционально через gspread)."""

from __future__ import annotations

from collections.abc import Sequence
from datetime import date
from pathlib import Path
from typing import Protocol

from ..analytics import summarize_metrics
from ..formatting import format_date, format_days, format_price_change
from ..models import AlertStatus, ProductMetrics


class WorksheetLike(Protocol):
    def clear(self) -> None: ...

    def update(self, values: list[list[object]], range_name: str = "A1") -> object: ...


class SpreadsheetLike(Protocol):
    def worksheet(self, title: str) -> WorksheetLike: ...

    def add_worksheet(self, title: str, rows: int, cols: int) -> WorksheetLike: ...


def build_sheets_payload(
    metrics: Sequence[ProductMetrics],
    as_of_date: date,
    *,
    mode_label: str = "LIVE",
) -> dict[str, list[list[object]]]:
    """Собрать 4 плоские таблицы для выгрузки в листы Google Sheets."""
    summary = summarize_metrics(metrics)
    summary_rows: list[list[object]] = [
        ["Показатель", "Значение"],
        ["Дата среза", format_date(as_of_date)],
        ["Режим", mode_label],
        ["Всего SKU", summary["total_sku"]],
        ["Критично (< 7 дн.)", summary["critical"]],
        ["Внимание (7-14 дн.)", summary["warning"]],
        ["ОК (> 14 дн.)", summary["ok"]],
        ["Нет продаж", summary["no_sales"]],
        ["Суммарный остаток, шт.", summary["total_stock"]],
        ["Продажи за 14 дней, шт.", summary["total_sales_14d"]],
        ["Рекомендуемый дозаказ, шт.", summary["total_recommended_order"]],
        ["Ценовых алертов (>= 15%)", summary["price_alerts"]],
    ]

    stock_rows: list[list[object]] = [
        [
            "SKU",
            "Товар",
            "Площадка",
            "FBO",
            "FBS",
            "Остаток",
            "Продажи 14д",
            "Ср./день",
            "Хватит дн.",
            "Статус",
            "Дозаказ",
            "Цена",
            "Изменение цены",
            "Алерт цены",
        ]
    ]
    critical_rows: list[list[object]] = [
        ["SKU", "Товар", "Площадка", "Остаток", "Ср./день", "Хватит дн.", "Дозаказ"]
    ]
    price_rows: list[list[object]] = [
        ["SKU", "Товар", "Площадка", "Прежняя цена", "Текущая цена", "Изменение"]
    ]

    for item in metrics:
        product = item.product
        stock_rows.append(
            [
                product.sku,
                product.name,
                product.marketplace.value,
                product.stock_fbo,
                product.stock_fbs,
                item.total_stock,
                item.sales_total,
                float(round(item.avg_daily_sales, 2)),
                format_days(item),
                item.status.value,
                item.recommended_order,
                float(product.current_price),
                format_price_change(item),
                "ДА" if item.price_alert else "НЕТ",
            ]
        )
        if item.status is AlertStatus.CRITICAL:
            critical_rows.append(
                [
                    product.sku,
                    product.name,
                    product.marketplace.value,
                    item.total_stock,
                    float(round(item.avg_daily_sales, 2)),
                    format_days(item),
                    item.recommended_order,
                ]
            )
        if item.price_alert:
            price_rows.append(
                [
                    product.sku,
                    product.name,
                    product.marketplace.value,
                    float(product.previous_price) if product.previous_price is not None else "",
                    float(product.current_price),
                    format_price_change(item),
                ]
            )

    return {
        "Сводка": summary_rows,
        "Остатки": stock_rows,
        "Критические": critical_rows,
        "Изменения цен": price_rows,
    }


def _get_or_create_worksheet(
    spreadsheet: SpreadsheetLike, title: str, rows: int, cols: int
) -> WorksheetLike:
    try:
        return spreadsheet.worksheet(title)
    except Exception:
        return spreadsheet.add_worksheet(title=title, rows=max(rows, 10), cols=max(cols, 5))


class GoogleSheetsExporter:
    """Синхронизирует 4 листа отчёта в Google Sheets через gspread или внедрённый spreadsheet."""

    def __init__(
        self,
        *,
        spreadsheet: SpreadsheetLike | None = None,
        spreadsheet_id: str | None = None,
        service_account_file: Path | None = None,
    ) -> None:
        if spreadsheet is None and (not spreadsheet_id or service_account_file is None):
            raise ValueError(
                "Передайте либо spreadsheet, либо пару spreadsheet_id и service_account_file"
            )
        self._spreadsheet = spreadsheet
        self._spreadsheet_id = spreadsheet_id
        self._service_account_file = service_account_file

    def _open_spreadsheet(self) -> SpreadsheetLike:
        if self._spreadsheet is not None:
            return self._spreadsheet
        try:
            import gspread  # type: ignore[import-not-found]
        except ImportError as exc:
            raise RuntimeError(
                "Для выгрузки в Google Sheets установите опциональную группу: "
                "pip install -e '.[sheets]'"
            ) from exc
        assert self._service_account_file is not None and self._spreadsheet_id is not None
        client = gspread.service_account(filename=str(self._service_account_file))
        return client.open_by_key(self._spreadsheet_id)

    def export(
        self,
        metrics: Sequence[ProductMetrics],
        as_of_date: date,
        *,
        mode_label: str = "LIVE",
    ) -> list[str]:
        spreadsheet = self._open_spreadsheet()
        tables = build_sheets_payload(metrics, as_of_date, mode_label=mode_label)
        updated_sheets: list[str] = []
        for title, rows in tables.items():
            cols = max((len(row) for row in rows), default=1)
            worksheet = _get_or_create_worksheet(spreadsheet, title, len(rows), cols)
            worksheet.clear()
            worksheet.update(rows, range_name="A1")
            updated_sheets.append(title)
        return updated_sheets
