"""Антифлуд: короткий всплеск сообщений — мут без лишних предупреждений."""

from __future__ import annotations

import asyncio
import logging
import time
from collections import defaultdict, deque
from typing import Any, Deque, Dict, Tuple

from aiogram import BaseMiddleware, Bot, types
from aiogram.types import Message

import config
from moderation import delete_later, is_admin, mention_html, mute_member

log = logging.getLogger(__name__)


class AntiFloodMiddleware(BaseMiddleware):
    def __init__(self, bot: Bot) -> None:
        self.bot = bot
        self._events: Dict[Tuple[int, int], Deque[float]] = defaultdict(deque)
        self._noticed: Dict[Tuple[int, int], float] = {}

    async def __call__(self, handler, event: types.TelegramObject, data: dict[str, Any]):
        if not isinstance(event, Message):
            return await handler(event, data)
        if not config.ANTIFLOOD_ENABLED:
            return await handler(event, data)
        if config.CHAT_IDS and event.chat.id not in config.CHAT_IDS:
            return await handler(event, data)
        if event.chat.type not in ("group", "supergroup"):
            return await handler(event, data)

        user = event.from_user
        if user is None or user.is_bot:
            return await handler(event, data)
        if event.new_chat_members or event.message_thread_id in config.FLOOD_TOPICS:
            return await handler(event, data)
        if event.text and event.text.startswith(("/", "!")):
            return await handler(event, data)
        if is_admin(user.id):
            return await handler(event, data)

        key = (event.chat.id, user.id)
        now = time.monotonic()
        window = max(1, int(config.ANTIFLOOD_WINDOW_SECONDS))
        limit = max(2, int(config.ANTIFLOOD_LIMIT))

        if len(self._events) > 5000:
            cutoff = now - window * 2
            for old_key, old_events in list(self._events.items()):
                if not old_events or old_events[-1] < cutoff:
                    self._events.pop(old_key, None)
            for old_key, noticed_at in list(self._noticed.items()):
                if now - noticed_at > 3600:
                    self._noticed.pop(old_key, None)

        events = self._events[key]
        events.append(now)
        while events and now - events[0] > window:
            events.popleft()

        if len(events) < limit:
            return await handler(event, data)

        # Проверяем админов чата только в момент срабатывания — не на каждое сообщение.
        try:
            member = await self.bot.get_chat_member(event.chat.id, user.id)
            if member.status in ("creator", "administrator"):
                return await handler(event, data)
        except Exception:
            log.debug("Не удалось проверить статус %s в чате %s", user.id, event.chat.id)
            return await handler(event, data)

        if now - self._noticed.get(key, float("-inf")) < 60:
            return await handler(event, data)

        self._noticed[key] = now
        events.clear()

        try:
            await mute_member(
                self.bot,
                event.chat.id,
                user.id,
                config.ANTIFLOOD_MUTE_MINUTES,
            )
        except Exception:
            log.exception("Антифлуд: не удалось замутить %s", user.id)
            return await handler(event, data)

        try:
            notice = await event.answer(
                f"🔇 {mention_html(user)}, не флуди так быстро.\n"
                f"Мут на <b>{config.ANTIFLOOD_MUTE_MINUTES} мин</b>.",
                parse_mode="HTML",
            )
            asyncio.create_task(
                delete_later(notice, config.ANTIFLOOD_NOTICE_DELETE_SECONDS)
            )
        except Exception:
            log.exception("Антифлуд: не удалось отправить уведомление")

        log.info(
            "Антифлуд: %s в чате %s замучен на %s мин",
            user.id,
            event.chat.id,
            config.ANTIFLOOD_MUTE_MINUTES,
        )
        return None
