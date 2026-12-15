"""Демонстрационный транспорт: печатает сообщения, но не открывает сеть."""

from __future__ import annotations

import sys
from typing import TextIO

from ..notifications import Channel, Notification

_CHANNEL_LABEL = {Channel.TELEGRAM: "Telegram", Channel.BITRIX24: "Битрикс24"}


class DemoNotifier:
    def __init__(self, stream: TextIO | None = None) -> None:
        self.stream = stream if stream is not None else sys.stdout

    def send(self, notification: Notification) -> None:
        label = _CHANNEL_LABEL[notification.channel]
        lines = [f"[DEMO][{label}] {notification.title}"]
        lines.extend(f"    {line}" if line else "" for line in notification.body.splitlines())
        print("\n".join(lines), file=self.stream, flush=True)
