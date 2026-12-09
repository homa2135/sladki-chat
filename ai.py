"""
/ask — платный вопрос к DeepSeek API.
"""

from __future__ import annotations

import logging
import time
from typing import Any

import aiohttp
from aiogram import F, Router
from aiogram.filters import Command
from aiogram.types import Message

import config
import db
from moderation import ChatAllowedFilter, esc, mention_html, now_label, send_log

log = logging.getLogger(__name__)

router = Router(name="ai")

_last_ask: dict[int, float] = {}
ASK_PRICE = config.PRICES["ask"]


def _format_cooldown(seconds: float) -> str:
    seconds = max(0, int(seconds))
    return f"{seconds // 60}:{seconds % 60:02d}"


async def _call_deepseek(question: str) -> str:
    if not config.DEEPSEEK_API_KEY:
        raise RuntimeError("DEEPSEEK_API_KEY не задан")

    payload: dict[str, Any] = {
        "model": config.DEEPSEEK_MODEL,
        "messages": [{"role": "user", "content": question}],
        "max_tokens": config.ASK_MAX_TOKENS,
        "temperature": 0.7,
    }
    headers = {
        "Authorization": f"Bearer {config.DEEPSEEK_API_KEY}",
        "Content-Type": "application/json",
    }
    timeout = aiohttp.ClientTimeout(total=60)
    async with aiohttp.ClientSession(timeout=timeout) as session:
        async with session.post(
            config.DEEPSEEK_API_URL, json=payload, headers=headers
        ) as response:
            body = await response.text()
            if response.status != 200:
                raise RuntimeError(f"HTTP {response.status}: {body[:300]}")
            data = await response.json()

    try:
        answer = data["choices"][0]["message"]["content"]
    except (KeyError, IndexError, TypeError) as exc:
        raise RuntimeError("Неожиданный ответ API") from exc
    answer = (answer or "").strip()
    if not answer:
        raise RuntimeError("Пустой ответ API")
    return answer[: config.ASK_MAX_ANSWER]


@router.message(ChatAllowedFilter(), Command("ask"))
async def cmd_ask(message: Message) -> None:
    user = message.from_user
    if user is None:
        return

    parts = (message.text or "").split(maxsplit=1)
    question = parts[1].strip() if len(parts) > 1 else ""
    if not question:
        await message.reply(
            "Формат: <code>/ask вопрос</code>\n"
            f"Цена: <b>{ASK_PRICE}</b> коинов.",
            parse_mode="HTML",
        )
        return
    if len(question) > config.ASK_MAX_QUESTION:
        await message.reply(
            f"Слишком длинный вопрос: максимум {config.ASK_MAX_QUESTION} символов."
        )
        return
    if not config.DEEPSEEK_API_KEY:
        await message.reply("ИИ пока не настроен: нет DEEPSEEK_API_KEY.")
        return

    now = time.monotonic()
    last = _last_ask.get(user.id, 0.0)
    if now - last < config.ASK_COOLDOWN_SECONDS:
        remaining = config.ASK_COOLDOWN_SECONDS - (now - last)
        await message.reply(f"Подожди ещё {_format_cooldown(remaining)}.")
        return

    balance = db.get_balance(user.id)
    if balance < ASK_PRICE:
        await message.reply(
            f"Нужно <b>{ASK_PRICE}</b> коинов, у тебя <b>{balance}</b>.",
            parse_mode="HTML",
        )
        return

    if not db.spend_coins(user.id, ASK_PRICE, "ask", question[:120]):
        await message.reply("Не хватает коинов.")
        return

    _last_ask[user.id] = now
    await message.reply("🤖 <b>DeepSeek думает...</b>", parse_mode="HTML")

    try:
        answer = await _call_deepseek(question)
    except Exception as exc:
        log.exception("Ошибка DeepSeek: %s", exc)
        db.add_coins(user.id, ASK_PRICE, "ask_refund", "API error")
        _last_ask.pop(user.id, None)
        await message.reply(
            "Не получилось получить ответ — коины вернул. Попробуй позже."
        )
        return

    await message.reply(answer, parse_mode=None)
    await send_log(
        message.bot,
        "❓ <b>ASK</b>\n"
        f"👤 {mention_html(user)}\n"
        f"💬 {esc(question[:500])}\n"
        f"📏 ответ: {len(answer)} символов\n"
        f"💰 {ASK_PRICE} коинов\n"
        f"🕒 {now_label()}",
    )
