"""Единое оформление сообщений papa-bot."""

from __future__ import annotations

import html
from typing import Any

BRAND = "PAPA-BOT"
LINE = "────────────"


def esc(value: Any) -> str:
    return html.escape(str(value))


def fmt_num(value: int | float) -> str:
    return f"{int(value):,}".replace(",", " ")


def coins(value: int | float) -> str:
    return f"<b>{fmt_num(value)}</b> 🪙"


def block(title: str, body: str) -> str:
    """Заголовок с тонкой линией и текстом."""
    return f"◆ <b>{title}</b>\n{LINE}\n{body}"


def header(title: str, subtitle: str | None = None) -> str:
    text = f"◆ <b>{title}</b>"
    if subtitle:
        text += f"\n<i>{subtitle}</i>"
    return f"{text}\n{LINE}"


def progress_bar(current: int, target: int, width: int = 10) -> str:
    target = max(1, int(target))
    current = max(0, min(int(current), target))
    filled = round(width * current / target)
    return "▰" * filled + "▱" * (width - filled)
