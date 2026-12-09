"""
Экономика: daily, «спасибо», активность, топы, магазин, итоги дня.
"""

from __future__ import annotations

import asyncio
import logging
import re
import time
from typing import Any

from aiogram import Bot, F, Router, types
from aiogram.filters import BaseFilter, Command
from aiogram.types import Message

import config
import db
from moderation import ChatAllowedFilter, delete_later, mention_html, now_label, send_log
from ui import LINE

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


def help_text() -> str:
    top_rewards = "/".join(str(x) for x in config.TOP_REWARDS)
    return (
        "◆ <b>PAPA-BOT</b>\n"
        f"{LINE}\n"
        "<i>Порядок, коины, игры и немного магии.</i>\n\n"
        "🛡 <b>МОДЕРАЦИЯ</b>\n"
        "▸ антифлуд: слишком частые сообщения — мут\n"
        "▸ мут и бан — по решению админа\n"
        "▸ отчёты в лог-канал\n\n"
        "📜 <b>ПРАВИЛА</b>\n"
        "▸ <code>!законы</code> или <code>/laws</code> — законы чата\n\n"
        "💰 <b>КОИНЫ</b>\n"
        f"▸ /daily — +{config.DAILY_AMOUNT} раз в 24 ч\n"
        f"▸ «спасибо»/«спс»/«благодарю» реплаем — +{config.THANKS_AMOUNT} автору "
        f"(до {config.THANKS_PER_DAY}/день)\n"
        "▸ /me — баланс, место, заработок\n"
        "▸ /top — топ-10\n"
        "▸ /shop — магазин\n"
        f"▸ топ-3 активности в 23:59 — {top_rewards}\n\n"
        "🎯 <b>КВЕСТЫ</b>\n"
        "▸ /quests — задания на день и награды\n\n"
        "🕵️ <b>ШЁПОТ</b>\n"
        "▸ <code>/whisp @user текст</code> — "
        f"{config.PRICES['whisper']} коинов\n"
        "▸ <code>/whisp текст</code> реплаем — без username\n"
        f"▸ до {config.WHISPER_MAX_LEN} символов, читает только адресат\n\n"
        "🎮 <b>ИГРЫ</b>\n"
        "▸ /games — игровая зона\n"
        "▸ /ttt — крестики-нолики с ботом\n"
        "▸ /ttt реплаем — дуэль с другом\n"
        "▸ <code>/ttt 50</code> реплаем — дуэль на коины\n"
        "▸ /mines — сапёр 5×5\n"
        "▸ /coin, /dice — монетка и кости\n\n"
        "🤖 <b>ИИ</b>\n"
        f"▸ /ask вопрос — {config.PRICES['ask']} коинов, ответ DeepSeek\n\n"
        "😈 <b>ПРАНКИ</b>\n"
        "▸ /pranks — шалости\n"
        f"▸ /mut ответом — мут {config.PRANK_MUTE_MINUTES} мин "
        f"за {config.PRICES['prank_mute']} коинов\n"
        f"▸ /tag ТЕКСТ ответом — тег на {config.TAG_DURATION_HOURS} ч "
        f"за {config.PRICES['tag']} коинов\n\n"
        "🛠 <b>АДМИН</b>\n"
        "▸ /admin — панель в ЛС (выдать/забрать)\n"
        "▸ /give ID СУММА, /take ID СУММА\n"
        "▸ /unmute ID, /unban ID, /stats\n"
        "▸ /help — эта справка"
    )


@router.message(Command("help"))
async def cmd_help(message: Message) -> None:
    await message.reply(help_text(), parse_mode="HTML")


@router.message(ChatAllowedFilter(), Command("start"))
async def cmd_start(message: Message) -> None:
    await message.reply(
        "👋 <b>PAPA-BOT</b>\n"
        f"{LINE}\n"
        "<i>Рад видеть. Вот что я умею:</i>\n\n"
        "💰 /daily — ежедневный бонус\n"
        "👤 /me — баланс и статистика\n"
        "🏆 /top — топ по балансу\n"
        "🛒 /shop — магазин\n"
        "🎯 /quests — ежедневные квесты\n"
        "🎮 /games — мини-игры\n"
        "🕵️ /whisp — шёпот\n"
        "📜 <code>!законы</code> — правила чата\n"
        "🤖 /ask — вопрос к ИИ\n"
        "😈 /pranks — шалости\n\n"
        "Полный список: /help",
        parse_mode="HTML",
    )


@router.message(ChatAllowedFilter(), ThanksFilter())
async def on_thanks(message: Message) -> None:
    """«спасибо»/«спс»/«благодарю» реплаем — +5 автору сообщения."""
    giver = message.from_user
    replied = message.reply_to_message
    if giver is None or giver.is_bot or replied is None or replied.from_user is None:
        return
    receiver = replied.from_user

    if receiver.is_bot or receiver.id == giver.id:
        return

    day = config.day_key()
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


@router.message(ChatAllowedFilter(), Command("daily"))
async def cmd_daily(message: Message) -> None:
    user = message.from_user
    if user is None:
        return
    ok, balance, next_at = db.try_daily(
        user.id, config.DAILY_AMOUNT, user.username
    )
    if ok:
        await message.reply(
            f"🎁 <b>+{config.DAILY_AMOUNT}</b> коинов!\n"
            f"{LINE}\n"
            f"💰 Баланс: <b>{balance}</b> 🪙\n"
            "⏳ Следующий /daily — через 24 часа.",
            parse_mode="HTML",
        )
    else:
        remaining = _fmt_seconds(next_at - int(time.time()))
        await message.reply(
            f"⏳ Сегодня уже получал.\n"
            f"{LINE}\n"
            f"Следующий /daily через <b>{remaining}</b>.\n"
            f"💰 Баланс: <b>{balance}</b> 🪙.",
            parse_mode="HTML",
        )


@router.message(ChatAllowedFilter(), Command("me"))
async def cmd_me(message: Message) -> None:
    user = message.from_user
    if user is None:
        return
    db.ensure_user(user.id, user.username)
    row = db.get_user(user.id) or {}
    rank = db.get_rank(user.id)
    earned = db.get_earned_today(user.id, config.day_start_epoch())
    await message.reply(
        f"👤 <b>ПРОФИЛЬ</b>\n"
        f"{LINE}\n"
        f"{mention_html(user)}\n\n"
        f"💰 Баланс: <b>{row.get('coins', 0)}</b> 🪙\n"
        f"🏆 Место в топе: <b>#{rank}</b>\n"
        f"📈 Заработано сегодня: <b>{earned}</b> 🪙\n\n"
        "🎯 /quests · 🎮 /games · 🕵️ /whisp",
        parse_mode="HTML",
    )


@router.message(ChatAllowedFilter(), Command("top"))
async def cmd_top(message: Message) -> None:
    rows = db.get_top_balances(10)
    if not rows:
        await message.reply("Пока пусто.")
        return
    lines = ["🏆 <b>ТОП-10 ПО БАЛАНСУ</b>", LINE]
    medals = {1: "🥇", 2: "🥈", 3: "🥉"}
    for index, row in enumerate(rows, start=1):
        name = f"@{row['username']}" if row["username"] else f"id {row['user_id']}"
        prefix = medals.get(index, f"{index}.")
        lines.append(f"{prefix} {name} — <b>{row['coins']}</b> 🪙")
    await message.reply("\n".join(lines), parse_mode="HTML")


@router.message(ChatAllowedFilter(), Command("shop"))
async def cmd_shop(message: Message) -> None:
    await message.reply(
        "🛒 <b>МАГАЗИН PAPA-BOT</b>\n"
        f"{LINE}\n"
        f"🕵️ <b>Шёпот</b> — <b>{config.PRICES['whisper']}</b> 🪙\n"
        "   <code>/whisp @user текст</code> — прочитает только адресат\n\n"
        f"🤖 <b>Вопрос к ИИ</b> — <b>{config.PRICES['ask']}</b> 🪙\n"
        "   <code>/ask вопрос</code>\n\n"
        f"😈 <b>Шуточный мут</b> — <b>{config.PRICES['prank_mute']}</b> 🪙\n"
        f"   ответом на сообщение: <code>/mut</code>\n\n"
        f"🏷 <b>Тег участнику</b> — <b>{config.PRICES['tag']}</b> 🪙\n"
        f"   ответом: <code>/tag ТЕКСТ</code> на {config.TAG_DURATION_HOURS} ч\n\n"
        f"🎮 <b>Дуэль на коины</b> — от <b>{config.GAME_BET_MIN}</b> 🪙\n"
        "   ответом на друга: <code>/ttt 50</code>\n\n"
        f"💰 Баланс: <code>/me</code> · заработок: <code>/daily</code>, "
        "<code>/quests</code>",
        parse_mode="HTML",
    )


def _format_awards(awards: list[dict[str, Any]], day: str) -> str:
    medals = {1: "🥇", 2: "🥈", 3: "🥉"}
    lines = [f"🏆 <b>ИТОГИ ДНЯ</b> ({day})"]
    for award in awards:
        user = db.get_user(award["user_id"])
        name = f"@{user['username']}" if user and user["username"] else f"id {award['user_id']}"
        lines.append(
            f"{medals.get(award['place'], str(award['place']) + '.')} {name} — "
            f"<b>{award['amount']}</b> коинов ({award['count']} сообщений)"
        )
    return "\n".join(lines)


async def top_awards_loop(bot: Bot) -> None:
    """Раз в 30 секунд проверяет, не наступило ли 23:59; начисляет топ-3."""
    while True:
        try:
            now = config.now_local()
            if now.hour == config.TOP_HOUR and now.minute >= config.TOP_MINUTE:
                day = config.day_key(now)
                chats = config.CHAT_IDS or db.get_active_chats(day)
                for chat_id in chats:
                    result = db.award_top(chat_id, day, config.TOP_REWARDS)
                    if result["already"]:
                        continue
                    awards = result["awards"]
                    if awards:
                        text = _format_awards(awards, day)
                        await bot.send_message(chat_id, text, parse_mode="HTML")
                        await send_log(bot, f"🏆 <b>TOP DAY</b>\n{text}")
                    else:
                        await bot.send_message(
                            chat_id, f"🏆 Итоги дня ({day}): активности не было."
                        )
        except asyncio.CancelledError:
            raise
        except Exception:
            log.exception("Ошибка в top_awards_loop")
        await asyncio.sleep(config.TOP_CHECK_SECONDS)
