"""Сценарии запуска: офлайн demo, локальные файлы и live-интеграции с идемпотентностью."""

from __future__ import annotations

import sys
import time
from collections.abc import Callable, Sequence
from dataclasses import dataclass
from datetime import date
from pathlib import Path
from typing import TextIO

from .analytics import analyze_snapshots
from .config import AppConfig
from .exporters.excel import export_excel
from .exporters.google_sheets import GoogleSheetsExporter
from .formatting import format_console_report
from .models import ProductMetrics
from .notifications import Channel, Notification, build_notifications
from .notifiers.base import Notifier
from .notifiers.bitrix24 import Bitrix24Notifier
from .notifiers.demo import DemoNotifier
from .notifiers.router import ChannelRouterNotifier
from .notifiers.telegram import TelegramNotifier
from .retry import DeliveryFailed, RetryPolicy, send_with_retry
from .sources.base import SnapshotSource
from .sources.composite import CompositeSource
from .sources.demo import DemoSource
from .sources.file_source import FileSnapshotSource
from .sources.ozon_client import OzonSource
from .sources.wb_client import WildberriesSource
from .state import NotificationJournal, reset_demo_journal


@dataclass(frozen=True, slots=True)
class DeliveryStats:
    planned: int
    sent: int
    skipped: int
    failed: int


@dataclass(frozen=True, slots=True)
class DemoRunResult:
    as_of_date: date
    metrics: tuple[ProductMetrics, ...]
    report_path: Path
    journal_path: Path
    stats: DeliveryStats
    errors: tuple[str, ...]
    sheets_updated: tuple[str, ...] = ()


def deliver_notifications(
    notifications: Sequence[Notification],
    journal: NotificationJournal,
    notifier: Notifier,
    as_of_date: date,
    *,
    policy: RetryPolicy | None = None,
    sleep: Callable[[float], None] = time.sleep,
) -> tuple[DeliveryStats, tuple[str, ...]]:
    """Доставить план через транспорт, отмечая в журнале только успешные отправки."""
    sent = 0
    skipped = 0
    failed = 0
    errors: list[str] = []
    for notification in notifications:
        key = notification.idempotency_key(as_of_date)
        if journal.is_delivered(key):
            skipped += 1
            continue
        try:
            send_with_retry(notification, notifier, policy, sleep)
        except DeliveryFailed as exc:
            failed += 1
            errors.append(f"{notification.title}: {exc}")
            continue
        journal.mark_delivered(notification, as_of_date)
        sent += 1
    stats = DeliveryStats(planned=len(notifications), sent=sent, skipped=skipped, failed=failed)
    return stats, tuple(errors)


def run_pipeline(
    source: SnapshotSource,
    output_dir: Path,
    notifier: Notifier,
    *,
    as_of_date: date | None = None,
    reset_state: bool = False,
    stream: TextIO | None = None,
    policy: RetryPolicy | None = None,
    sleep: Callable[[float], None] = time.sleep,
    header_line: str = (
        "КОНТРОЛЬ ОСТАТКОВ | DEMO | только синтетические данные, внешние отправки выключены"
    ),
    sheets_exporter: GoogleSheetsExporter | None = None,
    mode_label: str = "DEMO",
) -> DemoRunResult:
    """Универсальный конвейер: источник -> аналитика -> Excel/(Sheets) -> уведомления -> журнал."""
    active_stream = stream if stream is not None else sys.stdout
    run_date = as_of_date or date.today()
    directory = Path(output_dir)
    directory.mkdir(parents=True, exist_ok=True)

    journal_path = directory / "notifications.sqlite3"
    if reset_state:
        reset_demo_journal(journal_path)
    journal = NotificationJournal(journal_path)
    # Повреждённый журнал должен остановить запуск до формирования отчёта и уведомлений.
    journal.initialize()

    metrics = analyze_snapshots(source.fetch())
    print(
        format_console_report(metrics, run_date, header_line=header_line),
        file=active_stream,
        flush=True,
    )
    print("", file=active_stream, flush=True)

    report_path = export_excel(
        metrics, run_date, directory / f"stock_report_{run_date.isoformat()}.xlsx"
    )
    updated_sheets: tuple[str, ...] = ()
    if sheets_exporter is not None:
        updated_sheets = tuple(sheets_exporter.export(metrics, run_date, mode_label=mode_label))

    notifications = build_notifications(metrics, run_date)
    stats, errors = deliver_notifications(
        notifications, journal, notifier, run_date, policy=policy, sleep=sleep
    )
    return DemoRunResult(
        as_of_date=run_date,
        metrics=tuple(metrics),
        report_path=report_path,
        journal_path=journal_path,
        stats=stats,
        errors=errors,
        sheets_updated=updated_sheets,
    )


def run_demo(
    output_dir: Path,
    *,
    as_of_date: date | None = None,
    reset_state: bool = False,
    stream: TextIO | None = None,
    policy: RetryPolicy | None = None,
    sleep: Callable[[float], None] = time.sleep,
    input_file: Path | None = None,
) -> DemoRunResult:
    """Выполнить полный офлайн-запуск. Сеть и переменные окружения не используются."""
    active_stream = stream if stream is not None else sys.stdout
    source: SnapshotSource = (
        FileSnapshotSource(input_file) if input_file is not None else DemoSource()
    )
    header = (
        f"КОНТРОЛЬ ОСТАТКОВ | FILE ({input_file.name}) | офлайн-режим, внешние отправки выключены"
        if input_file is not None
        else "КОНТРОЛЬ ОСТАТКОВ | DEMO | только синтетические данные, внешние отправки выключены"
    )
    return run_pipeline(
        source,
        output_dir,
        DemoNotifier(active_stream),
        as_of_date=as_of_date,
        reset_state=reset_state,
        stream=active_stream,
        policy=policy,
        sleep=sleep,
        header_line=header,
        mode_label="DEMO",
    )


def build_live_source(
    config: AppConfig,
    *,
    as_of_date: date,
    input_file: Path | None = None,
    policy: RetryPolicy | None = None,
    sleep: Callable[[float], None] = time.sleep,
) -> SnapshotSource:
    """Собрать источник данных для live-режима из --input и/или настроенных API."""
    sources: list[SnapshotSource] = []
    if input_file is not None:
        sources.append(FileSnapshotSource(input_file))
    if config.has_wb:
        assert config.wb_api_token is not None
        sources.append(
            WildberriesSource(
                config.wb_api_token, as_of_date=as_of_date, policy=policy, sleep=sleep
            )
        )
    if config.has_ozon:
        assert config.ozon_client_id is not None and config.ozon_api_key is not None
        sources.append(
            OzonSource(
                config.ozon_client_id,
                config.ozon_api_key,
                as_of_date=as_of_date,
                policy=policy,
                sleep=sleep,
            )
        )
    if len(sources) == 1:
        return sources[0]
    return CompositeSource(sources)


def run_live(
    config: AppConfig,
    output_dir: Path,
    *,
    as_of_date: date | None = None,
    dry_run: bool = False,
    input_file: Path | None = None,
    stream: TextIO | None = None,
    policy: RetryPolicy | None = None,
    sleep: Callable[[float], None] = time.sleep,
    source_override: SnapshotSource | None = None,
    notifier_override: Notifier | None = None,
    sheets_exporter_override: GoogleSheetsExporter | None = None,
) -> DemoRunResult:
    """Выполнить live-запуск (или --dry-run) с проверкой конфигурации и реальными адаптерами."""
    config.validate_for_live(
        require_sources=(source_override is None and input_file is None),
        dry_run=(dry_run or notifier_override is not None),
    )
    active_stream = stream if stream is not None else sys.stdout
    run_date = as_of_date or date.today()
    source = (
        source_override
        if source_override is not None
        else build_live_source(
            config, as_of_date=run_date, input_file=input_file, policy=policy, sleep=sleep
        )
    )

    if notifier_override is not None:
        notifier: Notifier = notifier_override
    elif dry_run:
        notifier = DemoNotifier(active_stream)
    else:
        assert config.telegram_bot_token is not None and config.telegram_chat_id is not None
        routes: dict[Channel, Notifier] = {
            Channel.TELEGRAM: TelegramNotifier(config.telegram_bot_token, config.telegram_chat_id)
        }
        if config.has_bitrix24:
            assert config.bitrix24_webhook_url is not None
            routes[Channel.BITRIX24] = Bitrix24Notifier(config.bitrix24_webhook_url)
        notifier = ChannelRouterNotifier(routes, ignore_unconfigured=not config.has_bitrix24)

    sheets_exporter = sheets_exporter_override
    if sheets_exporter is None and not dry_run and config.has_google_sheets:
        sheets_exporter = GoogleSheetsExporter(
            spreadsheet_id=config.google_sheets_id,
            service_account_file=config.google_service_account_file,
        )

    mode_label = "DRY-RUN" if dry_run else "LIVE"
    header = f"КОНТРОЛЬ ОСТАТКОВ | {mode_label} | интеграции: " + ", ".join(
        f"{k}={v}" for k, v in config.masked_summary().items()
    )
    return run_pipeline(
        source,
        output_dir,
        notifier,
        as_of_date=run_date,
        reset_state=False,
        stream=active_stream,
        policy=policy,
        sleep=sleep,
        header_line=header,
        sheets_exporter=sheets_exporter,
        mode_label=mode_label,
    )
