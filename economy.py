"""
Экономика: daily, «спасибо», активность, топы, магазин, итоги дня.
"""

from __future__ import annotations

import asyncio
import logging
import re
import time
from datetime import datetime, timedelta
from typing import Any

from aiogram import Bot, Router, types
from aiogram.exceptions import TelegramAPIError
from aiogram.filters import BaseFilter, Command
from aiogram.types import Message

import clock
import config
import db
from progression import leaderboard_visible
from personality import daily_line
from moderation import ChatAllowedFilter, delete_later, mention_html, send_log
from ui import esc

log = logging.getLogger(__name__)

router = Router(name="economy")

_THANKS_RE = re.compile(
    r"(?i)\b(" + "|".join(re.escape(word) for word in config.THANKS_WORDS) + r")\b"
)


class ThanksFilter(BaseFilter):
    async def __call__(self, message: Message) -> bool:
        return bool(
            message.from_user
            and not message.from_user.is_bot
            and message.reply_to_message
            and message.text
            and not message.text.startswith(("/", "!"))
            and _THANKS_RE.search(message.text)
        )


def _fmt_seconds(seconds: int) -> str:
    seconds = max(0, int(seconds))
    hours, rem = divmod(seconds, 3600)
    minutes, secs = divmod(rem, 60)
    return f"{hours:02d}:{minutes:02d}:{secs:02d}"


@router.message(ChatAllowedFilter(), ThanksFilter())
async def on_thanks(message: Message) -> None:
    """«спасибо»/«спс»/«благодарю» реплаем — +5 автору сообщения."""
    if message.chat.type not in ("group", "supergroup"):
        return
    giver = message.from_user
    replied = message.reply_to_message
    if giver is None or giver.is_bot or replied is None or replied.from_user is None:
        return
    receiver = replied.from_user

    if receiver.is_bot or receiver.id == giver.id:
        return

    day = clock.day_key()
    ok, reason = db.add_thanks(
        giver.id,
        receiver.id,
        day,
        config.THANKS_AMOUNT,
        config.THANKS_PER_DAY,
    )
    if not ok:
        if reason == "limit":
            note = await message.reply(
                f"Лимит благодарностей для {mention_html(receiver)} на сегодня — "
                f"{config.THANKS_PER_DAY}.",
                parse_mode="HTML",
            )
            asyncio.create_task(delete_later(note, 10))
        return

    reply = await message.reply(
        f"💛 {mention_html(receiver)} получает <b>+{config.THANKS_AMOUNT}</b> 🪙 "
        f"за помощь.",
        parse_mode="HTML",
    )
    asyncio.create_task(delete_later(reply, 10))


def collect_daily(user: types.User, *, plain: bool = False) -> str:
    ok, balance, next_at = db.try_daily(user.id, config.DAILY_AMOUNT, user.username)
    if ok:
        return (
            f"+{config.DAILY_AMOUNT} коинов. Баланс: {balance}." if plain else
            f"🎁 <b>+{config.DAILY_AMOUNT}</b> коинов!\n"
            f"{daily_line(user.id)}. Баланс: <b>{balance}</b> 🪙\n"
            "Следующий /daily — через 24 часа."
        )
    remaining = _fmt_seconds(next_at - int(time.time()))
    if plain:
        return f"Бонус уже получен. Следующий через {remaining}."
    return (
        f"⏳ Сегодня уже получал.\nСледующий /daily через <b>{remaining}</b>.\n"
        f"Баланс: <b>{balance}</b> 🪙."
    )


@router.message(ChatAllowedFilter(), Command("daily"))
async def cmd_daily(message: Message) -> None:
    if message.from_user is not None:
        await message.reply(collect_daily(message.from_user), parse_mode="HTML")


def _format_awards(awards: list[dict[str, Any]], day: str) -> str:
    medals = {1: "🥇", 2: "🥈", 3: "🥉"}
    lines = [f"🏆 <b>ИТОГИ ДНЯ</b> ({day})"]
    for award in awards:
        user = db.get_user(award["user_id"])
        name = "Участник"
        if user and user["username"] and leaderboard_visible(award["user_id"]):
            name = f"@{user['username']}"
        lines.append(
            f"{medals.get(award['place'], str(award['place']) + '.')} {esc(name)} — "
            f"<b>{award['amount']}</b> коинов ({award['count']} сообщений)"
        )
    return "\n".join(lines)


async def distribute_top(bot: Bot, now: datetime) -> None:
    today = clock.day_key(now)
    yesterday = (now.date() - timedelta(days=1)).isoformat()
    days = [yesterday]
    if (now.hour, now.minute) >= (config.TOP_HOUR, config.TOP_MINUTE):
        days.append(today)
    for day in days:
        active = db.get_unawarded_chats(day)
        for chat_id in active:
            if chat_id >= 0 or (config.CHAT_IDS and chat_id not in config.CHAT_IDS):
                continue
            awards = db.award_top(chat_id, day, config.TOP_REWARDS)["awards"]
            if not awards:
                continue
            text = _format_awards(awards, day)
            try:
                await bot.send_message(chat_id, text, parse_mode="HTML")
            except TelegramAPIError:
                log.warning("Не удалось опубликовать начисленные итоги за %s в %s", day, chat_id)
            await send_log(bot, f"🏆 <b>TOP DAY</b>\n{text}")


async def top_awards_loop(bot: Bot) -> None:
    """Догоняет прошлый день после простоя, начисляя каждое место один раз."""
    while True:
        try:
            await distribute_top(bot, clock.now_local())
        except asyncio.CancelledError:
            raise
        except Exception:
            log.exception("Ошибка в top_awards_loop")
        await asyncio.sleep(config.TOP_CHECK_SECONDS)
