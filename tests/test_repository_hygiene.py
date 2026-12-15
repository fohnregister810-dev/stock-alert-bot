from __future__ import annotations

import re
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]


def test_env_example_has_only_empty_names_for_live_adapters() -> None:
    lines = [
        line.strip()
        for line in (ROOT / ".env.example").read_text(encoding="utf-8").splitlines()
        if line.strip() and not line.lstrip().startswith("#")
    ]
    assert lines == [
        "WB_API_TOKEN=",
        "OZON_CLIENT_ID=",
        "OZON_API_KEY=",
        "TELEGRAM_BOT_TOKEN=",
        "TELEGRAM_CHAT_ID=",
        "BITRIX24_WEBHOOK_URL=",
        "GOOGLE_SHEETS_ID=",
        "GOOGLE_SERVICE_ACCOUNT_FILE=",
    ]
    assert not (ROOT / ".env").exists()


def test_repository_has_no_embedded_secret_tokens_or_private_contacts() -> None:
    files = [ROOT / "README.md", ROOT / "CLAUDE.md", ROOT / ".env.example"]
    files.extend((ROOT / "src").rglob("*.py"))
    needles = ["ghp_", "gho_", "sk-proj-", "BEGIN PRIVATE KEY", "+7 (", "8 (912)"]
    telegram_token_re = re.compile(r"\b\d{8,12}:[A-Za-z0-9_-]{30,}\b")
    for path in files:
        text = path.read_text(encoding="utf-8")
        for needle in needles:
            assert needle not in text, f"{path}: найден запрещённый маркер {needle}"
        assert not telegram_token_re.search(text), f"{path}: найден токен Telegram-бота"
