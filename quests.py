"""Ежедневные квесты за активность в чате."""

from __future__ import annotations

import logging
from typing import Any

from aiogram import F, Router, types
from aiogram.filters import Command
from aiogram.types import (
    CallbackQuery,
    InlineKeyboardButton,
    InlineKeyboardMarkup,
    Message,
)

import config
import db
from moderation import ChatAllowedFilter, mention_html, now_label, send_log
from ui import LINE, block, esc, fmt_num, progress_bar

log = logging.getLogger(__name__)

router = Router(name="quests")


def _allowed_chat(chat_id: int) -> bool:
    return not config.CHAT_IDS or chat_id in config.CHAT_IDS


def _progress(chat_id: int, user_id: int, day: str) -> dict[str, int]:
    user = db.get_user(user_id) or {}
    daily_done = (
        1
        if int(user.get("last_daily") or 0) >= config.day_start_epoch()
        else 0
    )
    return {
        "messages": db.get_activity_count(chat_id, user_id, day),
        "daily": daily_done,
        "thanks": db.count_thanks_sent(user_id, day),
    }


def _claimable(chat_id: int, user_id: int, day: str, progress: dict[str, int]) -> bool:
    for key, quest in config.QUESTS.items():
        if progress.get(key, 0) >= int(quest["target"]) and not db.has_claimed_quest(
            chat_id, user_id, day, key
        ):
            return True
    return False


def quests_text(chat_id: int, user_id: int) -> str:
    day = config.day_key()
    progress = _progress(chat_id, user_id, day)
    balance = db.get_balance(user_id)

    lines = [
        "🎯 <b>ЕЖЕДНЕВНЫЕ КВЕСТЫ</b>",
        LINE,
        f"📅 <b>{day}</b> · баланс: <b>{fmt_num(balance)}</b> 🪙",
        "",
    ]

    for key, quest in config.QUESTS.items():
        target = int(quest["target"])
        current = max(0, int(progress.get(key, 0)))
        reward = int(quest["reward"])
        claimed = db.has_claimed_quest(chat_id, user_id, day, key)

        if claimed:
            status = "✅ забрано"
        elif current >= target:
            status = "🎁 готово"
        else:
            status = f"{current}/{target}"

        lines.append(
            f"{quest['emoji']} <b>{esc(quest['title'])}</b>\n"
            f"   {esc(quest['hint'])}\n"
            f"   {progress_bar(current, target)} <b>{status}</b> · "
            f"награда <b>+{fmt_num(reward)}</b> 🪙"
        )

    lines.append("")
    lines.append("⏳ Сброс квестов — в 00:00 по Москве.")
    return "\n".join(lines)


def quests_keyboard(chat_id: int, user_id: int) -> InlineKeyboardMarkup:
    day = config.day_key()
    progress = _progress(chat_id, user_id, day)
    rows: list[list[InlineKeyboardButton]] = []

    if _claimable(chat_id, user_id, day, progress):
        rows.append(
            [
                InlineKeyboardButton(
                    text="🎁 Забрать награды",
                    callback_data=f"quests:claim:{user_id}",
                )
            ]
        )
    rows.append(
        [
            InlineKeyboardButton(
                text="🔄 Обновить",
                callback_data=f"quests:refresh:{user_id}",
            )
        ]
    )
    return InlineKeyboardMarkup(inline_keyboard=rows)


@router.message(ChatAllowedFilter(), Command("quests", "quest", ignore_case=True))
async def cmd_quests(message: Message) -> None:
    user = message.from_user
    if user is None:
        return
    await message.reply(
        quests_text(message.chat.id, user.id),
        parse_mode="HTML",
        reply_markup=quests_keyboard(message.chat.id, user.id),
    )


@router.callback_query(F.data.startswith("quests:"))
async def cb_quests(callback: CallbackQuery) -> None:
    message = callback.message
    if not isinstance(message, Message):
        await callback.answer("Сообщение устарело. Открой /quests заново.", show_alert=True)
        return
    if not _allowed_chat(message.chat.id):
        await callback.answer("Квесты здесь недоступны.", show_alert=True)
        return

    user = callback.from_user
    parts = (callback.data or "").split(":", 2)
    if len(parts) < 3 or not parts[2].isdigit():
        await callback.answer()
        return
    action = parts[1]
    if user.id != int(parts[2]):
        await callback.answer(
            "Это не твои квесты. Открой /quests заново.",
            show_alert=True,
        )
        return
    day = config.day_key()

    if action == "claim":
        progress = _progress(message.chat.id, user.id, day)
        total = 0
        claimed: list[str] = []
        for key, quest in config.QUESTS.items():
            target = int(quest["target"])
            reward = int(quest["reward"])
            if progress.get(key, 0) < target:
                continue
            if db.claim_quest(
                message.chat.id,
                user.id,
                day,
                key,
                reward,
                user.username,
            ):
                total += reward
                claimed.append(str(quest["title"]))

        if total:
            await callback.answer(f"🎁 +{total} коинов!", show_alert=True)
            await send_log(
                message.bot,
                "🎯 <b>КВЕСТЫ</b>\n"
                f"👤 {mention_html(user)}\n"
                f"✅ {esc(', '.join(claimed))}\n"
                f"💰 +{fmt_num(total)} коинов\n"
                f"🕒 {now_label()}",
            )
        else:
            await callback.answer("Пока нечего забирать 🙂")
    elif action == "refresh":
        await callback.answer("Обновлено")
    else:
        await callback.answer()
        return

    try:
        await message.edit_text(
            quests_text(message.chat.id, user.id),
            parse_mode="HTML",
            reply_markup=quests_keyboard(message.chat.id, user.id),
        )
    except Exception:
        log.debug("Не удалось обновить сообщение квестов")
