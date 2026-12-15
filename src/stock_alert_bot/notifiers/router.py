"""Маршрутизатор уведомлений по каналам (Telegram / Битрикс24)."""

from __future__ import annotations

from collections.abc import Mapping

from ..notifications import Channel, Notification
from ..retry import PermanentDeliveryError
from .base import Notifier


class ChannelRouterNotifier:
    """Направляет уведомление в транспорт своего канала."""

    def __init__(
        self,
        routes: Mapping[Channel, Notifier],
        *,
        ignore_unconfigured: bool = False,
    ) -> None:
        self._routes = dict(routes)
        self._ignore_unconfigured = ignore_unconfigured

    def send(self, notification: Notification) -> None:
        notifier = self._routes.get(notification.channel)
        if notifier is None:
            if self._ignore_unconfigured:
                return
            raise PermanentDeliveryError(
                f"Канал {notification.channel.value} не настроен в маршрутизаторе"
            )
        notifier.send(notification)
