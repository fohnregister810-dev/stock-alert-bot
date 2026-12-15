"""Чистые обработчики команд /report, /critical, /sku для локального демо и будущего бота."""

from __future__ import annotations

from collections.abc import Sequence
from datetime import date

from .formatting import format_date, format_days, format_digest, format_sku_card
from .models import AlertStatus, ProductMetrics

HELP_TEXT = "\n".join(
    [
        "Доступные команды:",
        "/report - дневной дайджест остатков;",
        "/critical - только критические остатки;",
        "/sku <код> - карточка товара, например /sku DEMO-001.",
    ]
)


def handle_command(text: str, metrics: Sequence[ProductMetrics], as_of_date: date) -> str:
    """Вернуть текст ответа. Ответы на команды не проходят ежедневный журнал доставок."""
    stripped = text.strip()
    if not stripped:
        return HELP_TEXT
    parts = stripped.split(maxsplit=1)
    command = parts[0].split("@", maxsplit=1)[0].lower()
    argument = parts[1].strip() if len(parts) > 1 else ""

    if command in {"/start", "/help"}:
        return HELP_TEXT
    if command == "/report":
        return format_digest(list(metrics), as_of_date)
    if command == "/critical":
        critical = [item for item in metrics if item.status is AlertStatus.CRITICAL]
        lines = [f"Критические остатки на {format_date(as_of_date)}"]
        if not critical:
            lines.append("Критических позиций нет.")
        else:
            lines.extend(
                f"- {item.product.sku} {item.product.name}: остаток {item.total_stock} шт., "
                f"хватит на {format_days(item)} дн., дозаказ {item.recommended_order} шт."
                for item in critical
            )
        return "\n".join(lines)
    if command == "/sku":
        if not argument:
            return "Укажите код товара: /sku DEMO-001"
        wanted = argument.upper()
        for item in metrics:
            if item.product.sku == wanted:
                return format_sku_card(item, as_of_date)
        return f"Товар {argument} не найден. Проверьте код, например DEMO-001."
    return "Неизвестная команда.\n" + HELP_TEXT
