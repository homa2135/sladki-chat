"""Шёпот: сообщение в чат, текст которого видит только адресат."""

from __future__ import annotations

import asyncio
import logging
import time
import uuid
from typing import Optional

from aiogram import F, Router, types
from aiogram.filters import Command
from aiogram.types import (
    CallbackQuery,
    InlineKeyboardButton,
    InlineKeyboardMarkup,
    LinkPreviewOptions,
    Message,
)

import config
import db
from moderation import delete_later, mention_html, now_label, send_log
from ui import LINE, block, esc, fmt_num

log = logging.getLogger(__name__)

router = Router(name="whisper")

PRICE = int(config.WHISPER_PRICE)
MAX_LEN = min(190, int(config.WHISPER_MAX_LEN))
TTL_SECONDS = int(config.WHISPER_TTL_HOURS) * 3600


def _allowed_chat(chat_id: int) -> bool:
    return not config.CHAT_IDS or chat_id in config.CHAT_IDS


def _open_keyboard(whisper_id: str) -> InlineKeyboardMarkup:
    return InlineKeyboardMarkup(
        inline_keyboard=[
            [
                InlineKeyboardButton(
                    text="🔓 Открыть шёпот",
                    callback_data=f"whisper:open:{whisper_id}",
                )
            ]
        ]
    )


async def _hide_command(message: Message) -> bool:
    """Удаляет команду с текстом шёпота. False — текст остался в чате."""
    try:
        await message.delete()
        return True
    except Exception as exc:
        log.warning("Не удалось удалить команду /whisp: %s", exc)
        return False


async def _resolve_target(
    message: Message, arg: str | None
) -> tuple[Optional[types.User], Optional[str]]:
    """Возвращает (получатель, ошибка)."""
    replied = message.reply_to_message
    if replied and replied.from_user is not None:
        target = replied.from_user
    elif arg and arg.startswith("@"):
        username = arg[1:].casefold()
        for candidate in db.users_named(username):
            try:
                member = await message.bot.get_chat_member(message.chat.id, candidate)
            except Exception:
                continue
            if (member.user.username or "").casefold() == username and member.status not in ("left", "kicked"):
                target = member.user
                break
        else:
            return None, "Не нашёл такого участника. Ответь на его сообщение."
    else:
        return None, (
            "Укажи получателя:\n"
            "<code>/whisp @username текст</code>\n"
            "или ответь на сообщение человека и напиши <code>/whisp текст</code>."
        )

    if target.is_bot:
        return None, "Ботам шептать не нужно 🙂"
    if message.from_user and target.id == message.from_user.id:
        return None, "Себе шептать нельзя 🙂"

    try:
        member = await message.bot.get_chat_member(message.chat.id, target.id)
    except Exception:
        return None, "Не удалось проверить получателя."
    if member.status in ("left", "kicked") or getattr(member, "is_member", True) is False:
        return None, "Этого человека нет в чате."
    return member.user, None


@router.message(Command("whisp", "whisper", prefix="!/", ignore_case=True))
async def cmd_whisp(message: Message) -> None:
    if message.from_user is None:
        return
    if message.chat.type not in ("group", "supergroup"):
        await message.answer(
            "🤫 Шёпот работает в общем чате, а не в личке.",
            parse_mode="HTML",
        )
        return
    if not _allowed_chat(message.chat.id):
        return

    text = message.text or ""
    replied = message.reply_to_message

    # Сначала прячем команду: в ней лежит сам текст шёпота.
    if not await _hide_command(message):
        warning = await message.answer(
            block(
                "НУЖНО ПРАВО «УДАЛЯТЬ СООБЩЕНИЯ»",
                "Без него текст шёпота останется в чате.\n\n"
                "Выдай боту право <b>Delete messages</b> "
                "и попробуй снова.",
            ),
            parse_mode="HTML",
        )
        asyncio.create_task(delete_later(warning, 20))
        return

    arg: str | None = None
    body = ""

    if replied and replied.from_user is not None:
        parts = text.split(maxsplit=1)
        body = parts[1].strip() if len(parts) > 1 else ""
    else:
        parts = text.split(maxsplit=2)
        if len(parts) < 3:
            await message.answer(
                block(
                    "ШЁПОТ",
                    "Формат:\n"
                    "<code>/whisp @username текст</code>\n\n"
                    "Или ответь на сообщение человека:\n"
                    "<code>/whisp текст</code>",
                ),
                parse_mode="HTML",
            )
            return
        arg = parts[1].strip()
        body = parts[2].strip()

    if not body:
        await message.answer(
            block("ШЁПОТ", "Добавь текст сообщения."),
            parse_mode="HTML",
        )
        return
    if len(body) > MAX_LEN:
        await message.answer(
            block(
                "СЛИШКОМ ДЛИННЫЙ ШЁПОТ",
                f"Максимум <b>{MAX_LEN}</b> символов, "
                f"у тебя <b>{len(body)}</b>.",
            ),
            parse_mode="HTML",
        )
        return

    target, error = await _resolve_target(message, arg)
    if target is None:
        await message.answer(block("ШЁПОТ", error or "Не нашёл получателя."), parse_mode="HTML")
        return

    sender = message.from_user
    if db.get_balance(sender.id) < PRICE:
        await message.answer(
            block(
                "НЕ ХВАТАЕТ КОИНОВ",
                f"Шёпот стоит <b>{fmt_num(PRICE)}</b> 🪙.\n"
                f"У тебя: <b>{db.get_balance(sender.id)}</b> 🪙.\n\n"
                "Заработать: /daily, /quests.",
            ),
            parse_mode="HTML",
        )
        return

    if not db.spend_coins(
        sender.id, PRICE, "whisper", f"target={target.id}"
    ):
        await message.answer("Не хватает коинов.", parse_mode="HTML")
        return

    whisper_id = uuid.uuid4().hex
    whisper_text = (
        f"🔒 <b>ШЁПОТ</b>\n{LINE}\n"
        f"От: {mention_html(sender)}\n"
        f"Кому: {mention_html(target)}\n\n"
        f"Нажми кнопку — текст увидишь только ты.\n"
        f"<i>Стоимость: {fmt_num(PRICE)} 🪙</i>"
    )

    try:
        sent = await message.bot.send_message(
            chat_id=message.chat.id,
            text=whisper_text,
            parse_mode="HTML",
            reply_markup=_open_keyboard(whisper_id),
            link_preview_options=LinkPreviewOptions(is_disabled=True),
        )
    except Exception as exc:
        log.exception("Не удалось отправить шёпот: %s", exc)
        db.add_coins(sender.id, PRICE, "whisper_refund", f"target={target.id}")
        await message.answer(
            block(
                "ОШИБКА ОТПРАВКИ",
                "Шёпот не отправился — коины вернул.",
            ),
            parse_mode="HTML",
        )
        return

    try:
        db.create_whisper(
            whisper_id,
            message.chat.id,
            sender.id,
            target.id,
            body,
            sent.message_id,
        )
    except Exception:
        log.exception("Не удалось сохранить шёпот в БД")
        try:
            await sent.delete()
        except Exception:
            pass
        db.add_coins(sender.id, PRICE, "whisper_refund", f"target={target.id}")
        await message.answer(
            block("ОШИБКА", "Шёпот не сохранился — коины вернул."),
            parse_mode="HTML",
        )
        return

    await send_log(
        message.bot,
        "🕵️ <b>ШЁПОТ</b>\n"
        f"👤 {mention_html(sender)} → {mention_html(target)}\n"
        f"💰 {fmt_num(PRICE)} коинов\n"
        f"🕒 {now_label()}",
    )


@router.callback_query(F.data.startswith("whisper:open:"))
async def cb_open_whisper(callback: CallbackQuery) -> None:
    data = callback.data or ""
    parts = data.split(":", 2)
    if len(parts) != 3:
        await callback.answer()
        return
    whisper_id = parts[2]

    row = db.get_whisper(whisper_id)
    message = callback.message
    if row is None or not isinstance(message, Message) or (
        (row["chat_id"], row["message_id"]) != (message.chat.id, message.message_id)
    ):
        await callback.answer(
            "⌛ Шёпот устарел или уже удалён.",
            show_alert=True,
        )
        return

    if callback.from_user.id != int(row["target_id"]):
        await callback.answer(
            "🔒 Этот шёпот не для тебя.",
            show_alert=True,
        )
        return

    if time.time() - int(row["created_at"]) > TTL_SECONDS:
        db.delete_whisper(whisper_id)
        await callback.answer("⌛ Шёпот устарел.", show_alert=True)
        return

    await callback.answer(text=f"🔒 {row['text']}", show_alert=True)


async def cleanup_loop(bot) -> None:
    """Убирает шёпоты старше TTL и гасит их кнопки."""
    while True:
        try:
            before = int(time.time()) - TTL_SECONDS
            for row in db.get_expired_whispers(before):
                db.delete_whisper(row["id"])
                if not row.get("message_id"):
                    continue
                try:
                    await bot.edit_message_text(
                        chat_id=int(row["chat_id"]),
                        message_id=int(row["message_id"]),
                        text="⌛ <b>Шёпот устарел.</b>",
                        parse_mode="HTML",
                        reply_markup=InlineKeyboardMarkup(inline_keyboard=[]),
                    )
                except Exception:
                    pass
        except asyncio.CancelledError:
            raise
        except Exception:
            log.exception("Ошибка в очистке шёпотов")
        await asyncio.sleep(3600)
