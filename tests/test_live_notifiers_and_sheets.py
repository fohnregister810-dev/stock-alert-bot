from __future__ import annotations

import json
from datetime import date
from io import StringIO
from pathlib import Path

import httpx
import pytest

from stock_alert_bot.analytics import analyze_snapshots
from stock_alert_bot.config import AppConfig
from stock_alert_bot.exporters.google_sheets import GoogleSheetsExporter
from stock_alert_bot.notifications import Channel, EventType, Notification
from stock_alert_bot.notifiers.bitrix24 import Bitrix24Notifier
from stock_alert_bot.notifiers.router import ChannelRouterNotifier
from stock_alert_bot.notifiers.telegram import TelegramBotPoller, TelegramNotifier
from stock_alert_bot.pipeline import run_live
from stock_alert_bot.retry import PermanentDeliveryError, TransientDeliveryError
from stock_alert_bot.sources.demo import DemoSource

DAY = date(2026, 12, 14)


def _sample_notification(channel: Channel) -> Notification:
    return Notification(
        channel=channel,
        event_type=EventType.DIGEST if channel is Channel.TELEGRAM else EventType.BITRIX_TASK,
        sku="DEMO-001",
        title="Тестовое уведомление",
        body="Тело уведомления",
    )


def test_telegram_notifier_sends_and_handles_429_and_401_without_token_leak() -> None:
    sent_payloads: list[dict[str, object]] = []

    def ok_handler(request: httpx.Request) -> httpx.Response:
        assert request.url.path == "/botfake-secret-token/sendMessage"
        sent_payloads.append(json.loads(request.content.decode("utf-8")))
        return httpx.Response(200, json={"ok": True, "result": {"message_id": 1}})

    with httpx.Client(transport=httpx.MockTransport(ok_handler)) as client:
        notifier = TelegramNotifier("fake-secret-token", "777", client=client)
        notifier.send(_sample_notification(Channel.TELEGRAM))
    assert sent_payloads == [
        {"chat_id": "777", "text": "Тело уведомления", "disable_web_page_preview": True}
    ]

    def rate_limit(_: httpx.Request) -> httpx.Response:
        return httpx.Response(429, json={"ok": False, "parameters": {"retry_after": 3}})

    with httpx.Client(transport=httpx.MockTransport(rate_limit)) as client:
        notifier = TelegramNotifier("fake-secret-token", "777", client=client)
        with pytest.raises(TransientDeliveryError) as exc_info:
            notifier.send(_sample_notification(Channel.TELEGRAM))
    assert exc_info.value.retry_after == 3.0
    assert "fake-secret-token" not in str(exc_info.value)

    def forbidden(_: httpx.Request) -> httpx.Response:
        return httpx.Response(401, json={"ok": False, "description": "Unauthorized"})

    with httpx.Client(transport=httpx.MockTransport(forbidden)) as client:
        notifier = TelegramNotifier("fake-secret-token", "777", client=client)
        with pytest.raises(PermanentDeliveryError) as exc_info:
            notifier.send(_sample_notification(Channel.TELEGRAM))
    assert "fake-secret-token" not in str(exc_info.value)


def test_telegram_poller_handles_allowed_chat_and_ignores_others() -> None:
    replies: list[tuple[str, str]] = []

    def handler(request: httpx.Request) -> httpx.Response:
        if request.url.path.endswith("/getUpdates"):
            return httpx.Response(
                200,
                json={
                    "ok": True,
                    "result": [
                        {
                            "update_id": 100,
                            "message": {"chat": {"id": 999}, "text": "/critical"},
                        },
                        {
                            "update_id": 101,
                            "message": {"chat": {"id": 777}, "text": "/sku DEMO-004"},
                        },
                    ],
                },
            )
        if request.url.path.endswith("/sendMessage"):
            body = json.loads(request.content.decode("utf-8"))
            replies.append((str(body["chat_id"]), str(body["text"])))
            return httpx.Response(200, json={"ok": True, "result": {"message_id": 2}})
        return httpx.Response(404)

    metrics = analyze_snapshots(DemoSource().fetch())
    with httpx.Client(transport=httpx.MockTransport(handler)) as client:
        poller = TelegramBotPoller("tok", allowed_chat_ids=["777"], client=client)
        next_offset, replied = poller.poll_once(metrics, DAY)

    assert next_offset == 102
    assert replied == 1
    assert len(replies) == 1
    assert replies[0][0] == "777"
    assert "DEMO-004 - Массажный валик ручной" in replies[0][1]


def test_bitrix24_notifier_creates_task_and_maps_errors() -> None:
    captured: list[dict[str, object]] = []

    def handler(request: httpx.Request) -> httpx.Response:
        assert request.url.path.endswith("/tasks.task.add.json")
        captured.append(json.loads(request.content.decode("utf-8")))
        return httpx.Response(200, json={"result": {"task": {"id": 42}}})

    with httpx.Client(transport=httpx.MockTransport(handler)) as client:
        notifier = Bitrix24Notifier("https://demo.invalid/rest/1/secret-hook", client=client)
        notifier.send(_sample_notification(Channel.BITRIX24))
    assert captured[0]["fields"]["TITLE"] == "Тестовое уведомление"

    with httpx.Client(
        transport=httpx.MockTransport(
            lambda _: httpx.Response(200, json={"error": "ACCESS_DENIED"})
        )
    ) as client:
        notifier = Bitrix24Notifier("https://demo.invalid/rest/1/secret-hook", client=client)
        with pytest.raises(PermanentDeliveryError) as exc_info:
            notifier.send(_sample_notification(Channel.BITRIX24))
    assert "secret-hook" not in str(exc_info.value)


def test_router_and_google_sheets_and_run_live_end_to_end(tmp_path: Path) -> None:
    tg_sent: list[Notification] = []
    b24_sent: list[Notification] = []

    class Collector:
        def __init__(self, bucket: list[Notification]) -> None:
            self.bucket = bucket

        def send(self, notification: Notification) -> None:
            self.bucket.append(notification)

    class FakeWorksheet:
        def __init__(self, title: str) -> None:
            self.title = title
            self.cleared = False
            self.values: list[list[object]] = []

        def clear(self) -> None:
            self.cleared = True

        def update(self, values: list[list[object]], range_name: str = "A1") -> object:
            self.values = values
            return {"updated": len(values), "range": range_name}

    class FakeSpreadsheet:
        def __init__(self) -> None:
            self.sheets: dict[str, FakeWorksheet] = {}

        def worksheet(self, title: str) -> FakeWorksheet:
            if title not in self.sheets:
                raise KeyError(title)
            return self.sheets[title]

        def add_worksheet(self, title: str, rows: int, cols: int) -> FakeWorksheet:
            ws = FakeWorksheet(title)
            self.sheets[title] = ws
            return ws

    spreadsheet = FakeSpreadsheet()
    sheets_exporter = GoogleSheetsExporter(spreadsheet=spreadsheet)
    router = ChannelRouterNotifier(
        {Channel.TELEGRAM: Collector(tg_sent), Channel.BITRIX24: Collector(b24_sent)}
    )
    config = AppConfig(
        wb_api_token="wb-tok",
        telegram_bot_token="tg-tok",
        telegram_chat_id="100",
        bitrix24_webhook_url="https://demo.invalid/rest/1/hook",
    )
    stream = StringIO()
    result = run_live(
        config,
        tmp_path / "live-out",
        as_of_date=DAY,
        stream=stream,
        source_override=DemoSource(),
        notifier_override=router,
        sheets_exporter_override=sheets_exporter,
    )
    assert result.stats.sent == 13 and result.stats.failed == 0
    assert len(tg_sent) == 9 and len(b24_sent) == 4
    assert result.sheets_updated == ("Сводка", "Остатки", "Критические", "Изменения цен")
    assert len(spreadsheet.sheets["Остатки"].values) == 13  # шапка + 12 SKU
    assert len(spreadsheet.sheets["Критические"].values) == 5  # шапка + 4 критичных
    assert "wb-tok" not in stream.getvalue()
    assert "tg-tok" not in stream.getvalue()
