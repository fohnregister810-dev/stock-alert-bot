"""Командная строка: --demo, --input <json|xlsx>, --live [--dry-run], --demo-command."""

from __future__ import annotations

import argparse
import sys
from collections.abc import Callable, Sequence
from datetime import date
from pathlib import Path
from typing import TextIO

from .analytics import analyze_snapshots
from .commands import handle_command
from .config import ConfigError, load_config
from .models import ValidationError
from .notifiers.telegram import TelegramBotPoller
from .pipeline import build_live_source, run_demo, run_live
from .retry import DeliveryError
from .sources.demo import DemoSource
from .sources.errors import SourceError
from .sources.file_source import FileSnapshotSource
from .state import StateError


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="python main.py",
        description=(
            "Контроль товарных остатков: офлайн --demo, локальный файл --input (.json/.xlsx) "
            "или live-интеграции WB/Ozon/Telegram/Битрикс24/Google Sheets (--live)."
        ),
    )
    parser.add_argument(
        "--demo",
        action="store_true",
        help="запустить полностью офлайн на встроенных синтетических данных",
    )
    parser.add_argument(
        "--live",
        action="store_true",
        help="запустить в live-режиме с настройками из окружения / .env",
    )
    parser.add_argument(
        "--dry-run",
        action="store_true",
        help="с --live: загрузить данные и построить Excel, но печатать уведомления в консоль",
    )
    parser.add_argument(
        "--input",
        dest="input_file",
        type=Path,
        metavar="PATH",
        help="локальный файл снимков (.json или .xlsx); с --demo работает полностью офлайн",
    )
    parser.add_argument(
        "--env-file",
        type=Path,
        default=Path(".env"),
        help="путь к .env для --live (по умолчанию .env; в --demo не читается)",
    )
    parser.add_argument(
        "--as-of",
        metavar="YYYY-MM-DD",
        help="зафиксировать дату среза в формате ГГГГ-ММ-ДД",
    )
    parser.add_argument(
        "--output-dir",
        type=Path,
        default=Path("output/demo"),
        help="каталог отчёта и журнала (по умолчанию output/demo)",
    )
    parser.add_argument(
        "--reset-demo-state",
        action="store_true",
        help="перед --demo запуском удалить только журнал внутри --output-dir",
    )
    parser.add_argument(
        "--demo-command",
        metavar="TEXT",
        help="локально выполнить /report, /critical или /sku <код> без отчёта и отправок",
    )
    parser.add_argument(
        "--poll-telegram-once",
        action="store_true",
        help="с --live: выполнить один цикл getUpdates и ответить на команды бота",
    )
    return parser


def _parse_as_of(raw: str | None, today: Callable[[], date]) -> date:
    if raw is None:
        return today()
    try:
        return date.fromisoformat(raw.strip())
    except ValueError as exc:
        raise ValidationError(
            f"Некорректная дата --as-of {raw!r}: ожидается формат ГГГГ-ММ-ДД"
        ) from exc


def main(
    argv: Sequence[str] | None = None,
    *,
    stream: TextIO | None = None,
    error_stream: TextIO | None = None,
    today: Callable[[], date] = date.today,
) -> int:
    # В Windows перенаправленный stdout может по умолчанию быть cp1251; фиксируем UTF-8.
    if argv is None:
        for standard_stream in (sys.stdout, sys.stderr):
            reconfigure = getattr(standard_stream, "reconfigure", None)
            if reconfigure is not None:
                reconfigure(encoding="utf-8")
    out = stream if stream is not None else sys.stdout
    err = error_stream if error_stream is not None else sys.stderr
    parser = build_parser()
    args = parser.parse_args(argv)

    if args.demo and args.live:
        print("Ошибка: нельзя одновременно указать --demo и --live.", file=err)
        return 2
    if not args.demo and not args.live:
        parser.print_help(out)
        print(
            "Ошибка: требуется --demo (или --live). Пример: python main.py --demo",
            file=err,
        )
        return 2

    try:
        current_date = _parse_as_of(args.as_of, today)
    except ValidationError as exc:
        print(f"Ошибка: {exc}", file=err)
        return 2

    if args.demo_command is not None:
        try:
            source = FileSnapshotSource(args.input_file) if args.input_file else DemoSource()
            metrics = analyze_snapshots(source.fetch())
        except (OSError, ValidationError) as exc:
            print(f"Ошибка: {exc}", file=err)
            return 1
        print(handle_command(args.demo_command, metrics, current_date), file=out)
        return 0

    if args.live:
        try:
            config = load_config(env_file=args.env_file)
            if args.poll_telegram_once:
                config.validate_for_live(
                    require_sources=(args.input_file is None),
                    dry_run=False,
                )
                assert config.telegram_bot_token is not None and config.telegram_chat_id is not None
                source = build_live_source(
                    config, as_of_date=current_date, input_file=args.input_file
                )
                metrics = analyze_snapshots(source.fetch())
                poller = TelegramBotPoller(
                    config.telegram_bot_token,
                    allowed_chat_ids=[config.telegram_chat_id],
                )
                next_offset, replied = poller.poll_once(metrics, current_date)
                print(
                    f"Telegram poll: обработано команд {replied} | next_offset={next_offset}",
                    file=out,
                )
                return 0

            result = run_live(
                config,
                args.output_dir,
                as_of_date=current_date,
                dry_run=args.dry_run,
                input_file=args.input_file,
                stream=out,
            )
            mode_tag = "DRY-RUN" if args.dry_run else "LIVE"
        except (
            ConfigError,
            SourceError,
            DeliveryError,
            StateError,
            ValidationError,
            OSError,
        ) as exc:
            print(f"Ошибка: {exc}", file=err)
            return 1
    else:
        try:
            result = run_demo(
                args.output_dir,
                as_of_date=current_date,
                reset_state=args.reset_demo_state,
                stream=out,
                input_file=args.input_file,
            )
            mode_tag = "DEMO"
        except (StateError, ValidationError, OSError) as exc:
            print(f"Ошибка: {exc}", file=err)
            return 1

    print("", file=out)
    print(
        f"ИТОГ ДОСТАВКИ ({mode_tag}): "
        f"запланировано {result.stats.planned} | отправлено {result.stats.sent} | "
        f"уже было {result.stats.skipped} | ошибок {result.stats.failed}",
        file=out,
    )
    print(f"Excel-отчёт: {result.report_path.resolve()}", file=out)
    print(f"Журнал доставок: {result.journal_path.resolve()}", file=out)
    if result.sheets_updated:
        print("Google Sheets обновлены: " + ", ".join(result.sheets_updated), file=out)
    for message in result.errors:
        print(f"ОШИБКА ДОСТАВКИ: {message}", file=err)
    return 1 if result.stats.failed else 0


if __name__ == "__main__":  # pragma: no cover
    raise SystemExit(main())
