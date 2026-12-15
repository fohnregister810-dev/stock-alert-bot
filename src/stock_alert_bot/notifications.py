"""Модель уведомления и план рассылки. Здесь нет сетевого кода."""

from __future__ import annotations

from dataclasses import dataclass
from datetime import date
from enum import StrEnum

from .formatting import (
    format_bitrix_task,
    format_critical_alert,
    format_digest,
    format_price_alert,
)
from .models import AlertStatus, ProductMetrics


class Channel(StrEnum):
    TELEGRAM = "telegram"
    BITRIX24 = "bitrix24"


class EventType(StrEnum):
    DIGEST = "digest"
    CRITICAL_STOCK = "critical_stock"
    PRICE_ALERT = "price_alert"
    BITRIX_TASK = "bitrix_task"


@dataclass(frozen=True, slots=True)
class Notification:
    channel: Channel
    event_type: EventType
    sku: str | None
    title: str
    body: str

    def idempotency_key(self, as_of_date: date) -> str:
        subject = self.sku if self.sku is not None else "ALL"
        return f"{self.channel.value}:{self.event_type.value}:{subject}:{as_of_date.isoformat()}"


def build_notifications(metrics: list[ProductMetrics], as_of_date: date) -> list[Notification]:
    """Собрать детерминированный план: дайджест, срочные алерты, цены, задачи Битрикс24."""
    planned: list[Notification] = [
        Notification(
            channel=Channel.TELEGRAM,
            event_type=EventType.DIGEST,
            sku=None,
            title=f"Дневной дайджест за {as_of_date:%d.%m.%Y}",
            body=format_digest(metrics, as_of_date),
        )
    ]

    for item in metrics:
        product = item.product
        if item.status is AlertStatus.CRITICAL:
            planned.append(
                Notification(
                    channel=Channel.TELEGRAM,
                    event_type=EventType.CRITICAL_STOCK,
                    sku=product.sku,
                    title=f"Срочный остаток: {product.sku}",
                    body=format_critical_alert(item, as_of_date),
                )
            )
        if item.price_alert:
            planned.append(
                Notification(
                    channel=Channel.TELEGRAM,
                    event_type=EventType.PRICE_ALERT,
                    sku=product.sku,
                    title=f"Изменение цены: {product.sku}",
                    body=format_price_alert(item, as_of_date),
                )
            )

    for item in metrics:
        if item.status is AlertStatus.CRITICAL:
            title, description = format_bitrix_task(item, as_of_date)
            planned.append(
                Notification(
                    channel=Channel.BITRIX24,
                    event_type=EventType.BITRIX_TASK,
                    sku=item.product.sku,
                    title=title,
                    body=description,
                )
            )
    return planned
