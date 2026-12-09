"""Приветствие новых участников и команда с правилами чата."""

from __future__ import annotations

import logging
import time
from typing import Any

from aiogram import Bot, F, Router, types
from aiogram.filters import Command
from aiogram.types import ChatMemberUpdated, LinkPreviewOptions, Message

import config
from moderation import mention_html
from personality import varied

log = logging.getLogger(__name__)

router = Router(name="welcome")

# Telegram иногда присылает и new_chat_members, и chat_member.
# Держим короткий кэш, чтобы не здороваться дважды.
_recent: dict[tuple[int, int], float] = {}
_RECENT_TTL = 60.0


def _is_allowed_chat(chat_id: int) -> bool:
    return not config.CHAT_IDS or chat_id in config.CHAT_IDS


def _claim_once(chat_id: int, user_id: int) -> bool:
    """True — приветствие уже отправляли недавно."""
    now = time.monotonic()
    if len(_recent) > 2000:
        cutoff = now - _RECENT_TTL
        for key, timestamp in list(_recent.items()):
            if timestamp < cutoff:
                _recent.pop(key, None)

    key = (chat_id, user_id)
    last = _recent.get(key)
    if last is not None and now - last < _RECENT_TTL:
        return True
    _recent[key] = now
    return False


async def _send_welcome(
    bot: Bot,
    chat_id: int,
    user: types.User,
    message_thread_id: int | None = None,
) -> None:
    if user.is_bot or not _is_allowed_chat(chat_id):
        return
    if _claim_once(chat_id, user.id):
        return

    greeting = varied(user.id, "welcome", (
        "Заходи, у нас есть свободное место за игровым столом.",
        "Располагайся. В чате можно попросить помощи.",
        "Кубик уже на столе. Осталось выбрать, с чего начать.",
    ))
    text = config.WELCOME_TEXT.format(mention=mention_html(user), greeting=greeting)
    kwargs: dict[str, Any] = {
        "chat_id": chat_id,
        "text": text,
        "parse_mode": "HTML",
        "link_preview_options": LinkPreviewOptions(is_disabled=True),
    }
    if message_thread_id:
        kwargs["message_thread_id"] = message_thread_id

    try:
        await bot.send_message(**kwargs)
    except Exception:
        log.exception("Не удалось поприветствовать %s в чате %s", user.id, chat_id)


@router.message(F.new_chat_members)
async def on_new_members(message: Message) -> None:
    if message.chat.type not in ("group", "supergroup"):
        return
    if not _is_allowed_chat(message.chat.id):
        return
    for member in message.new_chat_members or []:
        await _send_welcome(
            message.bot,
            message.chat.id,
            member,
            message_thread_id=getattr(message, "message_thread_id", None),
        )


@router.chat_member()
async def on_chat_member(update: ChatMemberUpdated) -> None:
    if update.chat.type not in ("group", "supergroup"):
        return
    old_status = update.old_chat_member.status
    new_status = update.new_chat_member.status
    if old_status not in ("left", "kicked"):
        return
    if new_status in ("left", "kicked"):
        return
    await _send_welcome(update.bot, update.chat.id, update.new_chat_member.user)


@router.message(Command("законы", "laws", prefix="!/", ignore_case=True))
async def cmd_laws(message: Message) -> None:
    if message.chat.type in ("group", "supergroup") and not _is_allowed_chat(
        message.chat.id
    ):
        return
    await message.reply(
        config.RULES_TEXT,
        parse_mode="HTML",
        link_preview_options=LinkPreviewOptions(is_disabled=True),
    )
