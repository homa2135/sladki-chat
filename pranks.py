"""
Шуточные пранки: мут друга на 5 минут за коины.
"""

from __future__ import annotations

import asyncio
import logging
import time
from typing import Optional

from aiogram import Bot, F, Router, types
from aiogram.filters import Command
from aiogram.types import (
    CallbackQuery,
    InlineKeyboardButton,
    InlineKeyboardMarkup,
    Message,
)

import config
import db
from moderation import (
    ChatAllowedFilter,
    esc,
    mention_html,
    mute_member,
    now_label,
    send_log,
)
from ui import LINE

log = logging.getLogger(__name__)

router = Router(name="pranks")

PRANK_PRICE = config.PRICES["prank_mute"]
TAG_PRICE = config.PRICES["tag"]
TAG_DURATION_SECONDS = config.TAG_DURATION_SECONDS


def _pranks_keyboard() -> InlineKeyboardMarkup:
    return InlineKeyboardMarkup(
        inline_keyboard=[
            [
                InlineKeyboardButton(
                    text=f"😈 Замутить ответом на {config.PRANK_MUTE_MINUTES} мин "
                    f"({PRANK_PRICE} коинов)",
                    callback_data="prank:mut",
                )
            ],
            [
                InlineKeyboardButton(
                    text=f"🏷 Выдать тег на {config.TAG_DURATION_HOURS} ч "
                    f"({TAG_PRICE} коинов)",
                    callback_data="prank:tag",
                )
            ]
        ]
    )


@router.message(ChatAllowedFilter(), Command("pranks"))
async def cmd_pranks(message: Message) -> None:
    await message.reply(
        "😈 <b>ШАЛОСТИ</b>\n"
        f"{LINE}\n"
        f"▸ Мут друга на {config.PRANK_MUTE_MINUTES} минут — "
        f"<b>{PRANK_PRICE}</b> 🪙.\n"
        "Ответь на сообщение человека и напиши: <code>/mut</code>\n\n"
        f"▸ Тег участника на {config.TAG_DURATION_HOURS} ч — "
        f"<b>{TAG_PRICE}</b> 🪙.\n"
        "Ответь на сообщение и напиши: <code>/tag ЛЮБОЙ_ТЕКСТ</code> "
        "(до 16 символов, без эмодзи)\n\n"
        "Это шутка: бот снимет мут/тег по таймеру.",
        parse_mode="HTML",
        reply_markup=_pranks_keyboard(),
    )


@router.callback_query(F.data == "prank:mut")
async def cb_prank_mut(callback: CallbackQuery) -> None:
    await callback.answer(
        "Ответь на сообщение человека и напиши /mut",
        show_alert=True,
    )


@router.callback_query(F.data == "prank:tag")
async def cb_prank_tag(callback: CallbackQuery) -> None:
    await callback.answer(
        "Ответь на сообщение человека и напиши /tag ТЕКСТ (до 16 символов)",
        show_alert=True,
    )


@router.message(ChatAllowedFilter(), Command("mut"))
async def cmd_mut(message: Message) -> None:
    if message.chat.type not in ("group", "supergroup"):
        await message.reply("Эта команда работает в группе.")
        return
    user = message.from_user
    if user is None:
        return

    replied = message.reply_to_message
    target: Optional[types.User] = (
        replied.from_user if replied and replied.from_user else None
    )

    if target is None:
        await message.reply("Ответь на сообщение человека и напиши /mut.")
        return

    if target.id == user.id:
        await message.reply("Себя мутить нельзя 🙂")
        return
    if target.is_bot:
        await message.reply("Ботов мутить нельзя.")
        return

    try:
        member = await message.bot.get_chat_member(message.chat.id, target.id)
    except Exception as exc:
        await message.reply("Не удалось проверить участника. Проверь права бота.", parse_mode="HTML")
        return

    if member.status in ("creator", "administrator"):
        await message.reply("Администратора чата мутить нельзя.")
        return
    if member.status in ("left", "kicked"):
        await message.reply("Этого человека нет в чате.")
        return
    if member.status == "restricted" and not member.can_send_messages:
        await message.reply("Он уже замучен.")
        return

    balance = db.get_balance(user.id)
    if balance < PRANK_PRICE:
        await message.reply(
            f"Нужно <b>{PRANK_PRICE}</b> коинов, у тебя <b>{balance}</b>.",
            parse_mode="HTML",
        )
        return

    if not db.spend_coins(user.id, PRANK_PRICE, "prank_mute", f"target={target.id}"):
        await message.reply("Не хватает коинов.")
        return

    try:
        await mute_member(
            message.bot,
            message.chat.id,
            target.id,
            config.PRANK_MUTE_MINUTES,
        )
    except Exception as exc:
        log.exception("Не удалось замутить в пранке: %s", exc)
        db.add_coins(user.id, PRANK_PRICE, "prank_refund", f"target={target.id}")
        await message.reply(
            "Не получилось замутить — коины вернул. "
            "Проверь, что у бота есть право «Ограничивать участников».",
        )
        return

    await message.answer(
        f"😈 {mention_html(user)} замутил {mention_html(target)} на "
        f"{config.PRANK_MUTE_MINUTES} минут. Это шутка.",
        parse_mode="HTML",
    )
    await send_log(
        message.bot,
        "😈 <b>PRANK MUTE</b>\n"
        f"👤 {mention_html(user)} → {mention_html(target)}\n"
        f"⏱ {config.PRANK_MUTE_MINUTES} мин\n"
        f"💰 {PRANK_PRICE} коинов\n"
        f"🕒 {now_label()}",
    )


@router.message(ChatAllowedFilter(), Command("tag"))
async def cmd_tag(message: Message) -> None:
    if message.chat.type not in ("group", "supergroup"):
        await message.reply("Эта команда работает в группе.")
        return
    user = message.from_user
    if user is None:
        return

    parts = (message.text or "").split(maxsplit=1)
    tag = parts[1].strip() if len(parts) > 1 else ""
    if not tag:
        await message.reply(
            "Ответь на сообщение человека и напиши: <code>/tag ТЕКСТ</code> "
            "(до 16 символов, без эмодзи)",
            parse_mode="HTML",
        )
        return
    if len(tag) > 16:
        await message.reply("Тег — до 16 символов, без эмодзи.")
        return

    replied = message.reply_to_message
    target = replied.from_user if replied and replied.from_user else None
    if target is None:
        await message.reply(
            "Ответь на сообщение человека и напиши: <code>/tag ТЕКСТ</code>",
            parse_mode="HTML",
        )
        return
    if target.id == user.id:
        await message.reply("Себе тег выдавать нельзя.")
        return
    if target.is_bot:
        await message.reply("Ботам тег не выдаётся.")
        return

    try:
        member = await message.bot.get_chat_member(message.chat.id, target.id)
    except Exception as exc:
        await message.reply(
            "Не удалось проверить участника. Проверь права бота.",
            parse_mode="HTML",
        )
        return

    if member.status in ("creator", "administrator"):
        await message.reply("Тег можно выдать только обычному участнику.")
        return
    if member.status in ("left", "kicked"):
        await message.reply("Этого человека нет в чате.")
        return

    balance = db.get_balance(user.id)
    if balance < TAG_PRICE:
        await message.reply(
            f"Нужно <b>{TAG_PRICE}</b> коинов, у тебя <b>{balance}</b>.",
            parse_mode="HTML",
        )
        return
    if not db.spend_coins(user.id, TAG_PRICE, "tag", f"target={target.id}"):
        await message.reply("Не хватает коинов.")
        return

    try:
        ok = await message.bot.set_chat_member_tag(
            message.chat.id, target.id, tag=tag
        )
        if not ok:
            raise RuntimeError("API вернул False")
    except Exception as exc:
        log.exception("Не удалось выдать тег: %s", exc)
        db.add_coins(user.id, TAG_PRICE, "tag_refund", f"target={target.id}")
        await message.reply(
            "Не получилось выдать тег — коины вернул. "
            "Нужно право бота «Управлять тегами» (can_manage_tags) "
            "и тег без эмодзи.",
        )
        return

    expires_at = int(time.time()) + TAG_DURATION_SECONDS
    db.set_member_tag(message.chat.id, target.id, tag, expires_at)

    await message.answer(
        f"🏷 {mention_html(user)} выдал {mention_html(target)} тег "
        f"«{esc(tag)}» на {config.TAG_DURATION_HOURS} ч.",
        parse_mode="HTML",
    )
    await send_log(
        message.bot,
        "🏷 <b>TAG</b>\n"
        f"👤 {mention_html(user)} → {mention_html(target)}\n"
        f"🏷 «{esc(tag)}»\n"
        f"⏱ {config.TAG_DURATION_HOURS} ч\n"
        f"💰 {TAG_PRICE} коинов\n"
        f"🕒 {now_label()}",
    )


async def tag_cleanup_loop(bot: Bot) -> None:
    """Снимает теги, у которых истекли 24 часа."""
    while True:
        try:
            for row in db.get_expired_tags():
                try:
                    ok = await bot.set_chat_member_tag(
                        row["chat_id"], row["user_id"], tag=None
                    )
                    if not ok:
                        raise RuntimeError("API вернул False")
                except Exception:
                    log.exception(
                        "Не удалось снять тег %s у %s",
                        row["tag"],
                        row["user_id"],
                    )
                    continue
                db.delete_member_tag(row["chat_id"], row["user_id"])
        except asyncio.CancelledError:
            raise
        except Exception:
            log.exception("Ошибка в tag_cleanup_loop")
        await asyncio.sleep(60)