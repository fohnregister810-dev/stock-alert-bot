from __future__ import annotations

import json
from decimal import Decimal
from pathlib import Path

import pytest
from openpyxl import Workbook

from stock_alert_bot.config import ConfigError, load_config
from stock_alert_bot.models import Marketplace, ValidationError
from stock_alert_bot.sources.file_source import (
    FileSnapshotSource,
    load_snapshots_json,
    load_snapshots_xlsx,
)


def test_load_config_merges_env_file_and_process_env(tmp_path: Path) -> None:
    env_file = tmp_path / ".env.test"
    env_file.write_text(
        "WB_API_TOKEN=from-file\nTELEGRAM_BOT_TOKEN=bot-file\nTELEGRAM_CHAT_ID=12345\n",
        encoding="utf-8",
    )
    config = load_config(
        env_file=env_file,
        environ={
            "WB_API_TOKEN": "from-env",
            "BITRIX24_WEBHOOK_URL": "https://example.invalid/rest/1/hook",
        },
    )
    assert config.wb_api_token == "from-env"
    assert config.telegram_bot_token == "bot-file"
    assert config.telegram_chat_id == "12345"
    assert config.has_wb and config.has_telegram and config.has_bitrix24
    assert not config.has_ozon and not config.has_google_sheets
    summary = config.masked_summary()
    assert summary["wb"] == "configured"
    assert "from-env" not in str(summary)
    assert "bot-file" not in str(summary)
    config.validate_for_live()


def test_config_validation_catches_incomplete_pairs_and_missing_sources() -> None:
    cfg_partial_ozon = load_config(environ={"OZON_CLIENT_ID": "100"})
    with pytest.raises(ConfigError, match="OZON_CLIENT_ID"):
        cfg_partial_ozon.validate_for_live()

    cfg_partial_tg = load_config(environ={"WB_API_TOKEN": "tok", "TELEGRAM_BOT_TOKEN": "b"})
    with pytest.raises(ConfigError, match="TELEGRAM_CHAT_ID"):
        cfg_partial_tg.validate_for_live()

    cfg_bad_bitrix = load_config(
        environ={"WB_API_TOKEN": "tok", "BITRIX24_WEBHOOK_URL": "ftp://bad"}
    )
    with pytest.raises(ConfigError, match="BITRIX24_WEBHOOK_URL"):
        cfg_bad_bitrix.validate_for_live(dry_run=True)

    cfg_no_source = load_config(environ={})
    with pytest.raises(ConfigError, match="источник"):
        cfg_no_source.validate_for_live(dry_run=True)

    cfg_dry = load_config(environ={"WB_API_TOKEN": "tok"})
    cfg_dry.validate_for_live(dry_run=True)


def test_file_source_reads_json_list_and_object(tmp_path: Path) -> None:
    payload = {
        "items": [
            {
                "sku": "file-001",
                "name": "Синтетический термос",
                "marketplace": "wb",
                "stock_fbo": 4,
                "stock_fbs": 2,
                "sales_14d": [1] * 14,
                "current_price": "1250.50",
                "previous_price": "1500.00",
                "target_days": 21,
            }
        ]
    }
    json_path = tmp_path / "stocks.json"
    json_path.write_text(json.dumps(payload, ensure_ascii=False), encoding="utf-8")
    loaded = load_snapshots_json(json_path)
    assert len(loaded) == 1
    assert loaded[0].sku == "FILE-001"
    assert loaded[0].marketplace is Marketplace.WB
    assert loaded[0].current_price == Decimal("1250.50")
    assert sum(loaded[0].sales_14d) == 14


def test_file_source_reads_xlsx_and_reports_missing_columns(tmp_path: Path) -> None:
    xlsx_path = tmp_path / "stocks.xlsx"
    wb = Workbook()
    ws = wb.active
    assert ws is not None
    ws.append(
        [
            "SKU",
            "Наименование",
            "Площадка",
            "Остаток FBO",
            "Остаток FBS",
            "Продажи 14д",
            "Текущая цена",
            "Прежняя цена",
            "Целевой запас дн",
        ]
    )
    ws.append(["XLS-001", "Синтетическая лампа", "OZON", 10, 5, 28, 990.0, 1200.0, 25])
    ws.append([None, None, None, None, None, None, None, None, None])
    wb.save(xlsx_path)

    loaded = FileSnapshotSource(xlsx_path).fetch()
    assert len(loaded) == 1
    assert loaded[0].sku == "XLS-001"
    assert loaded[0].marketplace is Marketplace.OZON
    assert sum(loaded[0].sales_14d) == 28
    assert loaded[0].target_days == 25

    bad_path = tmp_path / "bad.xlsx"
    wb2 = Workbook()
    ws2 = wb2.active
    assert ws2 is not None
    ws2.append(["SKU", "Наименование"])
    wb2.save(bad_path)
    with pytest.raises(ValidationError, match="не хватает колонок"):
        load_snapshots_xlsx(bad_path)
