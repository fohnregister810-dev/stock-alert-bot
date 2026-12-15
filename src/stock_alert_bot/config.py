"""Загрузка конфигурации live-режима из окружения или .env без утечки секретов."""

from __future__ import annotations

import os
from collections.abc import Mapping
from dataclasses import dataclass
from pathlib import Path

from dotenv import dotenv_values


class ConfigError(ValueError):
    """Отсутствуют или некорректно заданы обязательные настройки live-режима."""


def _clean(value: str | None) -> str | None:
    if value is None:
        return None
    stripped = value.strip()
    return stripped or None


@dataclass(frozen=True, slots=True)
class AppConfig:
    wb_api_token: str | None = None
    ozon_client_id: str | None = None
    ozon_api_key: str | None = None
    telegram_bot_token: str | None = None
    telegram_chat_id: str | None = None
    bitrix24_webhook_url: str | None = None
    google_sheets_id: str | None = None
    google_service_account_file: Path | None = None

    @property
    def has_wb(self) -> bool:
        return self.wb_api_token is not None

    @property
    def has_ozon(self) -> bool:
        return self.ozon_client_id is not None and self.ozon_api_key is not None

    @property
    def has_telegram(self) -> bool:
        return self.telegram_bot_token is not None and self.telegram_chat_id is not None

    @property
    def has_bitrix24(self) -> bool:
        return self.bitrix24_webhook_url is not None

    @property
    def has_google_sheets(self) -> bool:
        return self.google_sheets_id is not None and self.google_service_account_file is not None

    def validate_for_live(self, *, require_sources: bool = True, dry_run: bool = False) -> None:
        """Проверить минимально достаточный набор настроек перед live-запуском."""
        if (self.ozon_client_id is None) != (self.ozon_api_key is None):
            raise ConfigError("Для Ozon нужно задать обе переменные: OZON_CLIENT_ID и OZON_API_KEY")
        if (self.telegram_bot_token is None) != (self.telegram_chat_id is None):
            raise ConfigError(
                "Для Telegram нужно задать обе переменные: TELEGRAM_BOT_TOKEN и TELEGRAM_CHAT_ID"
            )
        if (self.google_sheets_id is None) != (self.google_service_account_file is None):
            raise ConfigError(
                "Для Google Sheets нужны обе переменные: "
                "GOOGLE_SHEETS_ID и GOOGLE_SERVICE_ACCOUNT_FILE"
            )
        if self.bitrix24_webhook_url is not None and not self.bitrix24_webhook_url.startswith(
            ("https://", "http://")
        ):
            raise ConfigError("BITRIX24_WEBHOOK_URL должен начинаться с https:// или http://")
        if require_sources and not (self.has_wb or self.has_ozon):
            raise ConfigError(
                "В live-режиме нужен хотя бы один источник: "
                "WB_API_TOKEN, пара OZON_CLIENT_ID/OZON_API_KEY или флаг --input"
            )
        if not dry_run and not self.has_telegram:
            raise ConfigError(
                "Для отправки уведомлений в live-режиме требуются "
                "TELEGRAM_BOT_TOKEN и TELEGRAM_CHAT_ID (либо используйте --dry-run)"
            )

    def masked_summary(self) -> dict[str, str]:
        """Безопасная сводка активных интеграций без значений токенов и ключей."""
        return {
            "wb": "configured" if self.has_wb else "disabled",
            "ozon": "configured" if self.has_ozon else "disabled",
            "telegram": "configured" if self.has_telegram else "disabled",
            "bitrix24": "configured" if self.has_bitrix24 else "disabled",
            "google_sheets": "configured" if self.has_google_sheets else "disabled",
        }


def load_config(
    *,
    env_file: Path | None = None,
    environ: Mapping[str, str] | None = None,
) -> AppConfig:
    """Считать настройки из env_file (если есть) с приоритетом переменных процесса."""
    merged: dict[str, str | None] = {}
    if env_file is not None and Path(env_file).exists():
        merged.update(dotenv_values(env_file))
    active_env = environ if environ is not None else os.environ
    for key in (
        "WB_API_TOKEN",
        "OZON_CLIENT_ID",
        "OZON_API_KEY",
        "TELEGRAM_BOT_TOKEN",
        "TELEGRAM_CHAT_ID",
        "BITRIX24_WEBHOOK_URL",
        "GOOGLE_SHEETS_ID",
        "GOOGLE_SERVICE_ACCOUNT_FILE",
    ):
        if key in active_env:
            merged[key] = active_env[key]

    sa_raw = _clean(merged.get("GOOGLE_SERVICE_ACCOUNT_FILE"))
    return AppConfig(
        wb_api_token=_clean(merged.get("WB_API_TOKEN")),
        ozon_client_id=_clean(merged.get("OZON_CLIENT_ID")),
        ozon_api_key=_clean(merged.get("OZON_API_KEY")),
        telegram_bot_token=_clean(merged.get("TELEGRAM_BOT_TOKEN")),
        telegram_chat_id=_clean(merged.get("TELEGRAM_CHAT_ID")),
        bitrix24_webhook_url=_clean(merged.get("BITRIX24_WEBHOOK_URL")),
        google_sheets_id=_clean(merged.get("GOOGLE_SHEETS_ID")),
        google_service_account_file=Path(sa_raw) if sa_raw is not None else None,
    )
