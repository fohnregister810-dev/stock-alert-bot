"""Локальный файловый источник: чтение снимков товаров из JSON или Excel (.xlsx)."""

from __future__ import annotations

import json
from decimal import Decimal, InvalidOperation
from pathlib import Path

from openpyxl import load_workbook

from ..models import SALES_WINDOW_DAYS, Marketplace, ProductSnapshot, ValidationError

_REQUIRED_XLSX_COLUMNS = {
    "SKU": "sku",
    "Наименование": "name",
    "Площадка": "marketplace",
    "Остаток FBO": "stock_fbo",
    "Остаток FBS": "stock_fbs",
    "Продажи 14д": "sales_14d",
    "Текущая цена": "current_price",
}
_OPTIONAL_XLSX_COLUMNS = {
    "Прежняя цена": "previous_price",
    "Целевой запас дн": "target_days",
}


def _parse_marketplace(value: object, context: str) -> Marketplace:
    if not isinstance(value, str) or not value.strip():
        raise ValidationError(f"{context}: пустая площадка")
    normalized = value.strip().upper()
    try:
        return Marketplace(normalized)
    except ValueError as exc:
        raise ValidationError(
            f"{context}: неизвестная площадка {value!r} (ожидается WB или OZON)"
        ) from exc


def _parse_int(value: object, field: str, context: str) -> int:
    if isinstance(value, bool) or value is None:
        raise ValidationError(f"{context}: поле {field} должно быть целым числом")
    if isinstance(value, int):
        return value
    if isinstance(value, float) and value.is_integer():
        return int(value)
    if isinstance(value, str):
        text = value.strip()
        if text and (text.isdigit() or (text.startswith("-") and text[1:].isdigit())):
            return int(text)
    raise ValidationError(f"{context}: поле {field} должно быть целым числом, получено {value!r}")


def _parse_decimal(
    value: object, field: str, context: str, *, allow_none: bool = False
) -> Decimal | None:
    if value is None or (isinstance(value, str) and not value.strip()):
        if allow_none:
            return None
        raise ValidationError(f"{context}: поле {field} не должно быть пустым")
    if isinstance(value, bool):
        raise ValidationError(f"{context}: поле {field} не может быть boolean")
    try:
        parsed = Decimal(str(value).strip().replace(",", "."))
    except InvalidOperation as exc:
        raise ValidationError(f"{context}: некорректное число в поле {field}: {value!r}") from exc
    return parsed


def _parse_sales_14d(value: object, context: str) -> tuple[int, ...]:
    if isinstance(value, list):
        if len(value) != SALES_WINDOW_DAYS:
            raise ValidationError(
                f"{context}: sales_14d должен содержать ровно {SALES_WINDOW_DAYS} значений"
            )
        return tuple(_parse_int(item, "sales_14d", context) for item in value)
    if isinstance(value, str):
        parts = [part.strip() for part in value.replace(";", ",").split(",") if part.strip()]
        if len(parts) == SALES_WINDOW_DAYS:
            return tuple(_parse_int(part, "sales_14d", context) for part in parts)
        if len(parts) == 1:
            total = _parse_int(parts[0], "Продажи 14д", context)
            return _distribute_total_sales(total, context)
        raise ValidationError(
            f"{context}: укажите либо 14 значений через запятую, либо одну сумму за 14 дней"
        )
    total = _parse_int(value, "Продажи 14д", context)
    return _distribute_total_sales(total, context)


def _distribute_total_sales(total: int, context: str) -> tuple[int, ...]:
    if total < 0:
        raise ValidationError(f"{context}: продажи не могут быть отрицательными")
    base, remainder = divmod(total, SALES_WINDOW_DAYS)
    return tuple(base + (1 if index < remainder else 0) for index in range(SALES_WINDOW_DAYS))


def load_snapshots_json(path: Path) -> list[ProductSnapshot]:
    """Прочитать список ProductSnapshot из JSON-файла (список или объект {'items': [...]})."""
    raw = json.loads(Path(path).read_text(encoding="utf-8"))
    items = raw.get("items") if isinstance(raw, dict) else raw
    if not isinstance(items, list):
        raise ValidationError(
            "JSON-файл должен содержать список товаров или объект {'items': [...]}"
        )
    snapshots: list[ProductSnapshot] = []
    for idx, entry in enumerate(items, start=1):
        context = f"Строка JSON #{idx}"
        if not isinstance(entry, dict):
            raise ValidationError(f"{context}: запись должна быть JSON-объектом")
        current_price = _parse_decimal(entry.get("current_price"), "current_price", context)
        assert current_price is not None
        previous_price = _parse_decimal(
            entry.get("previous_price"), "previous_price", context, allow_none=True
        )
        target_raw = entry.get("target_days", 21)
        snapshots.append(
            ProductSnapshot(
                sku=str(entry.get("sku", "")),
                name=str(entry.get("name", "")),
                marketplace=_parse_marketplace(entry.get("marketplace"), context),
                stock_fbo=_parse_int(entry.get("stock_fbo"), "stock_fbo", context),
                stock_fbs=_parse_int(entry.get("stock_fbs"), "stock_fbs", context),
                sales_14d=_parse_sales_14d(entry.get("sales_14d"), context),
                current_price=current_price,
                previous_price=previous_price,
                target_days=_parse_int(target_raw, "target_days", context),
            )
        )
    return snapshots


def load_snapshots_xlsx(path: Path) -> list[ProductSnapshot]:
    """Прочитать снимки товаров из активного листа Excel (.xlsx)."""
    workbook = load_workbook(filename=Path(path), read_only=True, data_only=True)
    try:
        sheet = workbook.active
        if sheet is None:
            raise ValidationError("В книге Excel отсутствует активный лист")
        rows = list(sheet.iter_rows(values_only=True))
    finally:
        workbook.close()

    if not rows:
        raise ValidationError("Книга Excel пуста")
    headers = [str(cell).strip() if cell is not None else "" for cell in rows[0]]
    index_by_key: dict[str, int] = {}
    for col_index, header in enumerate(headers):
        if header in _REQUIRED_XLSX_COLUMNS:
            index_by_key[_REQUIRED_XLSX_COLUMNS[header]] = col_index
        elif header in _OPTIONAL_XLSX_COLUMNS:
            index_by_key[_OPTIONAL_XLSX_COLUMNS[header]] = col_index

    missing = [title for title, key in _REQUIRED_XLSX_COLUMNS.items() if key not in index_by_key]
    if missing:
        raise ValidationError("В Excel не хватает колонок: " + ", ".join(missing))

    snapshots: list[ProductSnapshot] = []
    for row_number, row in enumerate(rows[1:], start=2):
        if all(cell is None or (isinstance(cell, str) and not cell.strip()) for cell in row):
            continue
        context = f"Строка Excel #{row_number}"

        def cell(key: str, current_row: tuple[object, ...] = row) -> object:
            idx = index_by_key.get(key)
            if idx is None or idx >= len(current_row):
                return None
            return current_row[idx]

        current_price = _parse_decimal(cell("current_price"), "Текущая цена", context)
        assert current_price is not None
        previous_price = _parse_decimal(
            cell("previous_price"), "Прежняя цена", context, allow_none=True
        )
        target_raw = cell("target_days")
        target_days = (
            21
            if target_raw is None or (isinstance(target_raw, str) and not target_raw.strip())
            else _parse_int(target_raw, "Целевой запас дн", context)
        )
        snapshots.append(
            ProductSnapshot(
                sku=str(cell("sku") or ""),
                name=str(cell("name") or ""),
                marketplace=_parse_marketplace(cell("marketplace"), context),
                stock_fbo=_parse_int(cell("stock_fbo"), "Остаток FBO", context),
                stock_fbs=_parse_int(cell("stock_fbs"), "Остаток FBS", context),
                sales_14d=_parse_sales_14d(cell("sales_14d"), context),
                current_price=current_price,
                previous_price=previous_price,
                target_days=target_days,
            )
        )
    return snapshots


class FileSnapshotSource:
    """Адаптер SnapshotSource для локальных файлов JSON и XLSX."""

    def __init__(self, path: Path) -> None:
        self.path = Path(path)

    def fetch(self) -> list[ProductSnapshot]:
        suffix = self.path.suffix.lower()
        if suffix == ".json":
            return load_snapshots_json(self.path)
        if suffix == ".xlsx":
            return load_snapshots_xlsx(self.path)
        raise ValidationError(
            f"Неподдерживаемый формат файла {self.path.name!r}: используйте .json или .xlsx"
        )
