"""Excel-отчёт с формулами-значениями, фильтрами и цветовой индикацией статусов."""

from __future__ import annotations

import os
import tempfile
from datetime import date
from pathlib import Path
from typing import Any

from openpyxl import Workbook
from openpyxl.styles import Alignment, Font, PatternFill
from openpyxl.utils import get_column_letter
from openpyxl.worksheet.worksheet import Worksheet

from ..analytics import (
    CRITICAL_THRESHOLD_DAYS,
    PRICE_ALERT_THRESHOLD_PCT,
    WARNING_THRESHOLD_DAYS,
    status_counts,
)
from ..models import AlertStatus, ProductMetrics

NO_VALUE = "н/д"
HEADER_FILL = PatternFill(fill_type="solid", fgColor="1F4E78")
HEADER_FONT = Font(bold=True, color="FFFFFF")
TITLE_FILL = PatternFill(fill_type="solid", fgColor="17365D")
TITLE_FONT = Font(bold=True, color="FFFFFF", size=15)
ALERT_FILL = PatternFill(fill_type="solid", fgColor="FCE4D6")
STATUS_STYLES: dict[AlertStatus, tuple[str, str]] = {
    AlertStatus.CRITICAL: ("FFC7CE", "9C0006"),
    AlertStatus.WARNING: ("FFEB9C", "9C6500"),
    AlertStatus.OK: ("C6EFCE", "006100"),
    AlertStatus.NO_SALES: ("D9D9D9", "404040"),
}

STOCK_COLUMNS: tuple[tuple[str, int], ...] = (
    ("SKU", 12),
    ("Наименование", 36),
    ("Площадка", 11),
    ("Остаток FBO, шт.", 14),
    ("Остаток FBS, шт.", 14),
    ("Общий остаток, шт.", 16),
    ("Продажи за 14 дней, шт.", 18),
    ("Средние продажи в день, шт.", 20),
    ("Хватит дней", 13),
    ("Статус", 15),
    ("Целевой запас, дней", 16),
    ("Рекомендуемый дозаказ, шт.", 22),
    ("Текущая цена, руб.", 16),
    ("Прежняя цена, руб.", 16),
    ("Изменение цены, %", 17),
    ("Ценовой алерт", 14),
)

PRICE_COLUMNS: tuple[tuple[str, int], ...] = (
    ("SKU", 12),
    ("Наименование", 36),
    ("Текущая цена, руб.", 17),
    ("Прежняя цена, руб.", 17),
    ("Изменение цены, %", 17),
    ("Направление", 14),
    ("Общий остаток, шт.", 16),
    ("Хватит дней", 13),
    ("Статус", 15),
)

_STOCK_NUMBER_FORMATS: dict[int, str] = {
    8: "#,##0.00",
    9: "0.0",
    13: "#,##0.00",
    14: "#,##0.00",
    15: '+0.0"%";-0.0"%";0.0"%"',
}


def _status_fill(status: AlertStatus) -> PatternFill:
    color, _ = STATUS_STYLES[status]
    return PatternFill(fill_type="solid", fgColor=color)


def _status_font(status: AlertStatus) -> Font:
    _, color = STATUS_STYLES[status]
    return Font(bold=True, color=color)


def _write_header(ws: Worksheet, columns: tuple[tuple[str, int], ...]) -> None:
    ws.append([title for title, _ in columns])
    for cell in ws[1]:
        cell.fill = HEADER_FILL
        cell.font = HEADER_FONT
        cell.alignment = Alignment(horizontal="center", vertical="center", wrap_text=True)
    ws.row_dimensions[1].height = 34
    for index, (_, width) in enumerate(columns, start=1):
        ws.column_dimensions[get_column_letter(index)].width = width
    ws.freeze_panes = "A2"


def _finish_table(ws: Worksheet, column_count: int) -> None:
    ws.auto_filter.ref = f"A1:{get_column_letter(column_count)}{ws.max_row}"


def _stock_row(item: ProductMetrics) -> list[Any]:
    product = item.product
    if item.price_alert:
        alert_label = "Да"
    elif product.previous_price is None:
        alert_label = "Нет данных"
    else:
        alert_label = "Нет"
    return [
        product.sku,
        product.name,
        product.marketplace.value,
        product.stock_fbo,
        product.stock_fbs,
        item.total_stock,
        item.sales_total,
        float(item.avg_daily_sales),
        float(item.days_left) if item.days_left is not None else NO_VALUE,
        item.status.value,
        product.target_days,
        item.recommended_order,
        float(product.current_price),
        float(product.previous_price) if product.previous_price is not None else NO_VALUE,
        float(item.price_change_pct) if item.price_change_pct is not None else NO_VALUE,
        alert_label,
    ]


def _write_stock_sheet(ws: Worksheet, metrics: list[ProductMetrics]) -> None:
    _write_header(ws, STOCK_COLUMNS)
    for item in metrics:
        ws.append(_stock_row(item))
        row = ws.max_row
        status_cell = ws.cell(row=row, column=10)
        status_cell.fill = _status_fill(item.status)
        status_cell.font = _status_font(item.status)
        status_cell.alignment = Alignment(horizontal="center")
        for column, number_format in _STOCK_NUMBER_FORMATS.items():
            cell = ws.cell(row=row, column=column)
            if isinstance(cell.value, (int, float)):
                cell.number_format = number_format
                if column in {13, 14, 15}:
                    cell.alignment = Alignment(horizontal="right")
        if item.price_alert:
            for column in (15, 16):
                ws.cell(row=row, column=column).fill = ALERT_FILL
    _finish_table(ws, len(STOCK_COLUMNS))


def _write_summary_sheet(ws: Worksheet, metrics: list[ProductMetrics], as_of_date: date) -> None:
    ws.title = "Сводка"
    ws.merge_cells("A1:B1")
    ws["A1"] = "Контроль остатков — DEMO"
    ws["A1"].fill = TITLE_FILL
    ws["A1"].font = TITLE_FONT
    ws["A1"].alignment = Alignment(vertical="center")
    ws.row_dimensions[1].height = 26

    ws["A2"] = "Дата среза"
    ws["B2"] = as_of_date
    ws["B2"].number_format = "DD.MM.YYYY"
    ws["A3"] = "Режим"
    ws["B3"] = "DEMO: синтетические данные, внешние отправки выключены"
    ws["A4"] = "Источник данных"
    ws["B4"] = f"Встроенный синтетический набор, {len(metrics)} товаров"
    for row in range(2, 5):
        ws.cell(row=row, column=1).font = Font(bold=True)

    counts = status_counts(metrics)
    row = 6
    ws.cell(row=row, column=1, value="Статус")
    ws.cell(row=row, column=2, value="Количество SKU")
    for cell in ws[row]:
        cell.fill = HEADER_FILL
        cell.font = HEADER_FONT
    row += 1
    for status in AlertStatus:
        status_cell = ws.cell(row=row, column=1, value=status.value)
        status_cell.fill = _status_fill(status)
        status_cell.font = _status_font(status)
        ws.cell(row=row, column=2, value=counts[status])
        row += 1
    ws.cell(row=row, column=1, value="Всего SKU").font = Font(bold=True)
    ws.cell(row=row, column=2, value=len(metrics)).font = Font(bold=True)

    row += 2
    ws.cell(row=row, column=1, value="Параметры и итоги")
    ws.cell(row=row, column=2, value="Значение")
    for cell in ws[row]:
        cell.fill = HEADER_FILL
        cell.font = HEADER_FONT
    row += 1
    price_alerts = sum(1 for item in metrics if item.price_alert)
    parameters: list[tuple[str, Any]] = [
        ("Граница КРИТИЧНО", f"< {CRITICAL_THRESHOLD_DAYS} дней"),
        (
            "Граница ВНИМАНИЕ",
            f"от {CRITICAL_THRESHOLD_DAYS} до {WARNING_THRESHOLD_DAYS} дней включительно",
        ),
        ("Граница ОК", f"> {WARNING_THRESHOLD_DAYS} дней"),
        ("Порог резкого изменения цены", f"{PRICE_ALERT_THRESHOLD_PCT}% по модулю"),
        ("Суммарный остаток, шт.", sum(item.total_stock for item in metrics)),
        ("Продажи за 14 дней, шт.", sum(item.sales_total for item in metrics)),
        ("Суммарный рекомендуемый дозаказ, шт.", sum(item.recommended_order for item in metrics)),
        ("Товаров с ценовым алертом", price_alerts),
    ]
    for label, value in parameters:
        ws.cell(row=row, column=1, value=label)
        ws.cell(row=row, column=2, value=value)
        row += 1
    ws.column_dimensions["A"].width = 44
    ws.column_dimensions["B"].width = 68


def _write_price_sheet(ws: Worksheet, metrics: list[ProductMetrics]) -> None:
    _write_header(ws, PRICE_COLUMNS)
    for item in metrics:
        if (
            not item.price_alert
            or item.product.previous_price is None
            or item.price_change_pct is None
        ):
            continue
        product = item.product
        direction = "рост" if item.price_change_pct > 0 else "снижение"
        ws.append(
            [
                product.sku,
                product.name,
                float(product.current_price),
                float(item.product.previous_price),
                float(item.price_change_pct),
                direction,
                item.total_stock,
                float(item.days_left) if item.days_left is not None else NO_VALUE,
                item.status.value,
            ]
        )
        row = ws.max_row
        price_formats = (
            (3, "#,##0.00"),
            (4, "#,##0.00"),
            (5, '+0.0"%";-0.0"%";0.0"%"'),
        )
        for column, number_format in price_formats:
            cell = ws.cell(row=row, column=column)
            if isinstance(cell.value, (int, float)):
                cell.number_format = number_format
                cell.alignment = Alignment(horizontal="right")
        ws.cell(row=row, column=6).fill = ALERT_FILL
        ws.cell(row=row, column=9).fill = _status_fill(item.status)
        ws.cell(row=row, column=9).font = _status_font(item.status)
    _finish_table(ws, len(PRICE_COLUMNS))


def export_excel(metrics: list[ProductMetrics], as_of_date: date, path: Path) -> Path:
    """Записать книгу атомарно: временный .xlsx в том же каталоге, затем os.replace."""
    target = Path(path)
    target.parent.mkdir(parents=True, exist_ok=True)
    workbook = Workbook()
    _write_summary_sheet(workbook.active, metrics, as_of_date)
    _write_stock_sheet(workbook.create_sheet("Остатки"), metrics)
    critical = [item for item in metrics if item.status is AlertStatus.CRITICAL]
    _write_stock_sheet(workbook.create_sheet("Критические"), critical)
    _write_price_sheet(workbook.create_sheet("Изменения цен"), metrics)

    descriptor, temp_name = tempfile.mkstemp(
        prefix=f".{target.stem}_", suffix=".xlsx", dir=target.parent
    )
    os.close(descriptor)
    temp_path = Path(temp_name)
    try:
        workbook.save(temp_path)
        os.replace(temp_path, target)
    except Exception:
        temp_path.unlink(missing_ok=True)
        raise
    finally:
        workbook.close()
    return target
