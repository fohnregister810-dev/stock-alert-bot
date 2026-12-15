from __future__ import annotations

from datetime import date

from openpyxl import load_workbook

from stock_alert_bot.analytics import analyze_snapshot, analyze_snapshots
from stock_alert_bot.exporters.excel import STOCK_COLUMNS, export_excel
from stock_alert_bot.sources.demo import DemoSource

DAY = date(2026, 12, 14)


def _rows_by_sku(ws):
    headers = [cell.value for cell in ws[1]]
    return {
        row[0]: dict(zip(headers, row, strict=True))
        for row in ws.iter_rows(min_row=2, values_only=True)
    }


def _row_index(ws, sku: str) -> int:
    return next(cell.row for cell in ws["A"] if cell.value == sku)


def _fill_rgb(cell) -> str:
    return str(cell.fill.fgColor.rgb).upper()


def test_workbook_has_required_sheets_and_reopens(tmp_path) -> None:
    metrics = analyze_snapshots(DemoSource().fetch())
    path = export_excel(metrics, DAY, tmp_path / "reports" / "stock_report_2026-12-14.xlsx")
    assert path.exists()
    workbook = load_workbook(path)
    try:
        assert workbook.sheetnames == ["Сводка", "Остатки", "Критические", "Изменения цен"]
        summary = workbook["Сводка"]
        assert summary["A1"].value == "Контроль остатков — DEMO"
        assert summary["B2"].value.strftime("%d.%m.%Y") == "14.12.2026"
        pairs = {
            summary.cell(row=row, column=1).value: summary.cell(row=row, column=2).value
            for row in range(1, summary.max_row + 1)
        }
        assert pairs["КРИТИЧНО"] == 4
        assert pairs["ВНИМАНИЕ"] == 3
        assert pairs["ОК"] == 3
        assert pairs["НЕТ ПРОДАЖ"] == 2
        assert pairs["Всего SKU"] == 12
        assert pairs["Граница КРИТИЧНО"] == "< 7 дней"
        assert pairs["Порог резкого изменения цены"] == "15% по модулю"
        assert pairs["Суммарный остаток, шт."] == 305
        assert pairs["Продажи за 14 дней, шт."] == 259
        assert pairs["Суммарный рекомендуемый дозаказ, шт."] == 249
        assert pairs["Товаров с ценовым алертом"] == 4
    finally:
        workbook.close()


def test_stock_sheet_values_and_calculated_columns(tmp_path) -> None:
    metrics = analyze_snapshots(DemoSource().fetch())
    path = export_excel(metrics, DAY, tmp_path / "report.xlsx")
    workbook = load_workbook(path)
    try:
        ws = workbook["Остатки"]
        assert [cell.value for cell in ws[1]] == [title for title, _ in STOCK_COLUMNS]
        assert ws.max_row == 13 and ws.max_column == 16
        rows = _rows_by_sku(ws)
        assert list(rows) == [m.product.sku for m in metrics]

        fractional = rows["DEMO-004"]
        assert fractional["Площадка"] == "OZON"
        assert fractional["Общий остаток, шт."] == 0
        assert fractional["Продажи за 14 дней, шт."] == 7
        assert float(fractional["Средние продажи в день, шт."]) == 0.5
        assert float(fractional["Хватит дней"]) == 0.0
        assert fractional["Статус"] == "КРИТИЧНО"
        assert fractional["Целевой запас, дней"] == 21
        assert fractional["Рекомендуемый дозаказ, шт."] == 11
        assert float(fractional["Текущая цена, руб."]) == 1150.0
        assert float(fractional["Прежняя цена, руб."]) == 1000.0
        assert float(fractional["Изменение цены, %"]) == 15.0
        assert fractional["Ценовой алерт"] == "Да"

        near = rows["DEMO-006"]
        assert float(near["Хватит дней"]) == 10.0
        assert near["Статус"] == "ВНИМАНИЕ"
        assert near["Рекомендуемый дозаказ, шт."] == 22
        assert near["Ценовой алерт"] == "Нет"

        overstock = rows["DEMO-009"]
        assert overstock["Статус"] == "ОК"
        assert overstock["Рекомендуемый дозаказ, шт."] == 0

        no_sales = rows["DEMO-012"]
        assert no_sales["Статус"] == "НЕТ ПРОДАЖ"
        assert no_sales["Хватит дней"] == "н/д"
        assert no_sales["Прежняя цена, руб."] == "н/д"
        assert no_sales["Изменение цены, %"] == "н/д"
        assert no_sales["Ценовой алерт"] == "Нет данных"
        assert rows["DEMO-011"]["Прежняя цена, руб."] == 650.0
    finally:
        workbook.close()


def test_stock_sheet_filters_freeze_widths_formats_and_status_colors(tmp_path) -> None:
    metrics = analyze_snapshots(DemoSource().fetch())
    path = export_excel(metrics, DAY, tmp_path / "report.xlsx")
    workbook = load_workbook(path)
    try:
        ws = workbook["Остатки"]
        assert ws.freeze_panes == "A2"
        assert ws.auto_filter.ref == "A1:P13"
        assert ws.column_dimensions["A"].width == 12
        assert ws.column_dimensions["B"].width == 36
        assert ws["A1"].fill.fill_type == "solid"
        assert _fill_rgb(ws["A1"]).endswith("1F4E78")

        expected = {
            "DEMO-004": ("FFC7CE", "КРИТИЧНО"),
            "DEMO-005": ("FFEB9C", "ВНИМАНИЕ"),
            "DEMO-009": ("C6EFCE", "ОК"),
            "DEMO-011": ("D9D9D9", "НЕТ ПРОДАЖ"),
        }
        for sku, (color, label) in expected.items():
            row = _row_index(ws, sku)
            assert ws.cell(row=row, column=10).value == label
            assert _fill_rgb(ws.cell(row=row, column=10)).endswith(color)

        row = _row_index(ws, "DEMO-004")
        assert ws.cell(row=row, column=15).number_format == '+0.0"%";-0.0"%";0.0"%"'
        assert ws.cell(row=row, column=13).number_format == "#,##0.00"
        assert _fill_rgb(ws.cell(row=row, column=16)) == _fill_rgb(ws.cell(row=row, column=15))
        assert ws.cell(row=row, column=15).fill.fill_type == "solid"

        row = _row_index(ws, "DEMO-012")
        assert ws.cell(row=row, column=9).value == "н/д"
        assert ws.cell(row=row, column=9).number_format == "General"
    finally:
        workbook.close()


def test_critical_and_price_sheets_are_filtered_subsets(tmp_path) -> None:
    metrics = analyze_snapshots(DemoSource().fetch())
    path = export_excel(metrics, DAY, tmp_path / "report.xlsx")
    workbook = load_workbook(path)
    try:
        critical = workbook["Критические"]
        assert critical.max_row == 5
        assert critical.auto_filter.ref == "A1:P5"
        assert set(_rows_by_sku(critical)) == {"DEMO-001", "DEMO-002", "DEMO-003", "DEMO-004"}
        assert all(row["Статус"] == "КРИТИЧНО" for row in _rows_by_sku(critical).values())

        prices = workbook["Изменения цен"]
        assert prices.max_row == 5 and prices.max_column == 9
        assert prices.auto_filter.ref == "A1:I5"
        assert prices.freeze_panes == "A2"
        rows = _rows_by_sku(prices)
        assert set(rows) == {"DEMO-002", "DEMO-004", "DEMO-007", "DEMO-010"}
        assert rows["DEMO-004"]["Направление"] == "рост"
        assert rows["DEMO-002"]["Направление"] == "снижение"
        assert float(rows["DEMO-004"]["Изменение цены, %"]) == 15.0
        assert rows["DEMO-010"]["Статус"] == "ОК"
    finally:
        workbook.close()


def test_export_without_alerts_still_has_all_sheets(tmp_path, make_product) -> None:
    metrics = [analyze_snapshot(make_product(stock_fbo=100, sales_14d=(1,) * 14))]
    path = export_excel(metrics, DAY, tmp_path / "report.xlsx")
    workbook = load_workbook(path)
    try:
        assert workbook["Критические"].max_row == 1
        assert workbook["Изменения цен"].max_row == 1
        assert workbook["Остатки"].max_row == 2
    finally:
        workbook.close()


def test_export_is_atomic_overwrite_without_temp_leftovers(tmp_path) -> None:
    metrics = analyze_snapshots(DemoSource().fetch())
    target = tmp_path / "report.xlsx"
    export_excel(metrics, DAY, target)
    export_excel(metrics, DAY, target)
    assert sorted(item.name for item in tmp_path.iterdir()) == ["report.xlsx"]
    workbook = load_workbook(target)
    try:
        assert workbook["Остатки"].max_row == 13
    finally:
        workbook.close()
