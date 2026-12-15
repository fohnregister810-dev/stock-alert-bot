from __future__ import annotations

import os
import subprocess
import sys
from datetime import date
from io import StringIO
from pathlib import Path

from stock_alert_bot import cli as cli_module
from stock_alert_bot.cli import main
from stock_alert_bot.pipeline import DeliveryStats, DemoRunResult

DAY = date(2026, 12, 14)
ROOT = Path(__file__).resolve().parents[1]


def _invoke(argv: list[str], tmp_path: Path | None = None):
    out = StringIO()
    err = StringIO()
    code = main(argv, stream=out, error_stream=err, today=lambda: DAY)
    return code, out.getvalue(), err.getvalue()


def test_cli_requires_demo_flag_and_returns_usage_code(tmp_path) -> None:
    directory = tmp_path / "must-not-exist"
    code, output, errors = _invoke(["--output-dir", str(directory)], tmp_path)
    assert code == 2
    assert "--demo" in output
    assert "требуется --demo" in errors
    assert not directory.exists()


def test_cli_demo_full_cycle_and_reset(tmp_path) -> None:
    directory = tmp_path / "demo-output"
    code, output, errors = _invoke(["--demo", "--output-dir", str(directory)])
    assert code == 0 and errors == ""
    assert "КОНТРОЛЬ ОСТАТКОВ | DEMO" in output
    assert (
        "ИТОГ ДОСТАВКИ (DEMO): запланировано 13 | отправлено 13 | уже было 0 | ошибок 0" in output
    )
    assert "[DEMO][Telegram]" in output and "[DEMO][Битрикс24]" in output
    report = directory / "stock_report_2026-12-14.xlsx"
    assert report.exists()
    assert "Excel-отчёт:" in output and "Журнал доставок:" in output

    code, output, errors = _invoke(["--demo", "--output-dir", str(directory)])
    assert code == 0 and errors == ""
    assert "запланировано 13 | отправлено 0 | уже было 13 | ошибок 0" in output
    assert "[DEMO][Telegram]" not in output and "[DEMO][Битрикс24]" not in output

    code, output, errors = _invoke(["--demo", "--output-dir", str(directory), "--reset-demo-state"])
    assert code == 0 and errors == ""
    assert "запланировано 13 | отправлено 13 | уже было 0 | ошибок 0" in output


def test_cli_demo_command_is_local_read_only_and_does_not_create_state(tmp_path) -> None:
    directory = tmp_path / "commands-output"
    code, output, errors = _invoke(
        ["--demo", "--output-dir", str(directory), "--demo-command", "/critical"]
    )
    assert code == 0 and errors == ""
    assert output.startswith("Критические остатки на 14.12.2026")
    assert "DEMO-004" in output and "DEMO-002" in output
    assert "[DEMO]" not in output
    assert not directory.exists()

    code, output, errors = _invoke(["--demo", "--demo-command", "/sku demo-004"], tmp_path)
    assert code == 0 and errors == ""
    assert output.startswith("DEMO-004 - Массажный валик ручной")
    assert "рекомендуемый дозаказ: 11 шт." in output


def test_cli_command_never_resets_existing_journal(tmp_path) -> None:
    directory = tmp_path / "keep"
    directory.mkdir()
    marker = directory / "notifications.sqlite3"
    marker.write_bytes(b"sentinel")
    code, output, errors = _invoke(
        [
            "--demo",
            "--output-dir",
            str(directory),
            "--reset-demo-state",
            "--demo-command",
            "/report",
        ]
    )
    assert code == 0 and errors == ""
    assert "Дайджест остатков" in output
    assert marker.read_bytes() == b"sentinel"


def test_cli_reports_output_error_without_traceback(tmp_path) -> None:
    blocked = tmp_path / "this-is-a-file"
    blocked.write_text("x", encoding="utf-8")
    code, output, errors = _invoke(["--demo", "--output-dir", str(blocked)])
    assert code == 1
    assert output == ""
    assert errors.startswith("Ошибка:")
    assert "Traceback" not in errors


def test_cli_corrupted_journal_returns_one(tmp_path) -> None:
    directory = tmp_path / "broken"
    directory.mkdir()
    (directory / "notifications.sqlite3").write_bytes(b"broken" * 100)
    code, output, errors = _invoke(["--demo", "--output-dir", str(directory)])
    assert code == 1
    assert output == ""
    assert errors.startswith("Ошибка:") and "Traceback" not in errors


def test_cli_returns_one_when_delivery_errors_are_reported(tmp_path, monkeypatch) -> None:
    def fake_run_demo(output_dir, **kwargs):
        return DemoRunResult(
            as_of_date=DAY,
            metrics=(),
            report_path=tmp_path / "report.xlsx",
            journal_path=tmp_path / "state.sqlite3",
            stats=DeliveryStats(planned=2, sent=1, skipped=0, failed=1),
            errors=("Не доставлено: тестовый сбой",),
        )

    monkeypatch.setattr(cli_module, "run_demo", fake_run_demo)
    code, output, errors = _invoke(["--demo"])
    assert code == 1
    assert "ошибок 1" in output
    assert "ОШИБКА ДОСТАВКИ: Не доставлено: тестовый сбой" in errors


def test_literal_entrypoint_subprocess_first_and_second_run(tmp_path) -> None:
    directory = tmp_path / "subprocess-output"
    env = dict(os.environ)
    env["PYTHONUTF8"] = "1"
    command = [sys.executable, str(ROOT / "main.py"), "--demo", "--output-dir", str(directory)]
    first = subprocess.run(
        command, cwd=ROOT, env=env, capture_output=True, text=True, encoding="utf-8", timeout=30
    )
    assert first.returncode == 0, first.stderr
    assert "КОНТРОЛЬ ОСТАТКОВ | DEMO" in first.stdout
    assert "запланировано 13 | отправлено 13 | уже было 0 | ошибок 0" in first.stdout
    assert "[DEMO][Telegram]" in first.stdout
    assert first.stderr == ""
    assert (directory / f"stock_report_{date.today().isoformat()}.xlsx").exists()

    second = subprocess.run(
        command, cwd=ROOT, env=env, capture_output=True, text=True, encoding="utf-8", timeout=30
    )
    assert second.returncode == 0, second.stderr
    assert "запланировано 13 | отправлено 0 | уже было 13 | ошибок 0" in second.stdout
    assert "[DEMO][Telegram]" not in second.stdout
    assert "[DEMO][Битрикс24]" not in second.stdout
    assert second.stderr == ""


def test_demo_command_with_subprocess_works_without_creating_output(tmp_path) -> None:
    env = dict(os.environ)
    env["PYTHONUTF8"] = "1"
    directory = tmp_path / "no-output"
    process = subprocess.run(
        [
            sys.executable,
            str(ROOT / "main.py"),
            "--demo",
            "--output-dir",
            str(directory),
            "--demo-command",
            "/critical",
        ],
        cwd=ROOT,
        env=env,
        capture_output=True,
        text=True,
        encoding="utf-8",
        timeout=30,
    )
    assert process.returncode == 0, process.stderr
    assert "Критические остатки на" in process.stdout
    assert "DEMO-004" in process.stdout
    assert not directory.exists()


def test_cli_demo_with_custom_input_file_and_as_of_and_dry_run(tmp_path) -> None:
    import json

    input_json = tmp_path / "custom.json"
    input_json.write_text(
        json.dumps(
            [
                {
                    "sku": "CUST-001",
                    "name": "Синтетический рюкзак",
                    "marketplace": "WB",
                    "stock_fbo": 3,
                    "stock_fbs": 0,
                    "sales_14d": [1] * 14,
                    "current_price": "2500.00",
                    "previous_price": "2000.00",
                }
            ],
            ensure_ascii=False,
        ),
        encoding="utf-8",
    )
    out_dir = tmp_path / "custom-out"
    code, output, errors = _invoke(
        [
            "--demo",
            "--input",
            str(input_json),
            "--as-of",
            "2026-12-14",
            "--output-dir",
            str(out_dir),
        ]
    )
    assert code == 0 and errors == ""
    assert "CUST-001" in output
    assert (out_dir / "stock_report_2026-12-14.xlsx").exists()

    dry_dir = tmp_path / "dry-out"
    code, output, errors = _invoke(
        [
            "--live",
            "--dry-run",
            "--input",
            str(input_json),
            "--env-file",
            str(tmp_path / "missing.env"),
            "--as-of",
            "2026-12-14",
            "--output-dir",
            str(dry_dir),
        ]
    )
    assert code == 0 and errors == ""
    assert "ИТОГ ДОСТАВКИ (DRY-RUN):" in output
    assert (dry_dir / "stock_report_2026-12-14.xlsx").exists()


def test_cli_rejects_conflicting_demo_and_live_flags() -> None:
    code, _, errors = _invoke(["--demo", "--live"])
    assert code == 2
    assert "нельзя одновременно" in errors
