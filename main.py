"""
papa-bot — точка входа.

Long polling, SQLite, один чат (список CHAT_IDS).
"""

from __future__ import annotations

import asyncio
import logging
import os
import sys
from logging.handlers import RotatingFileHandler
from pathlib import Path
from urllib.request import getproxies

from aiogram import Bot, Dispatcher
from aiogram.client.default import DefaultBotProperties
from aiogram.client.session.aiohttp import AiohttpSession
from aiogram.enums import ParseMode
from aiogram.exceptions import TelegramAPIError, TelegramRetryAfter
from aiogram.fsm.storage.memory import SimpleEventIsolation
from aiogram.types import BotCommand, BotCommandScopeChat, CallbackQuery, ErrorEvent, Message

try:
    import config
except ModuleNotFoundError as exc:
    if exc.name != "config":
        raise
    raise SystemExit("Скопируй config.example.py в config.py и заполни настройки.") from None

import db
import ai
import economy
import moderation
import pranks
import antiflood
import games
import panel
import personality
import welcome
import whisper

BASE_DIR = Path(__file__).resolve().parent
TOKEN_FILE = BASE_DIR / getattr(config, "TOKEN_FILE_NAME", "token.txt")
LOG_FILE = BASE_DIR / "papa-bot.log"

log = logging.getLogger("papa-bot")


def setup_logging() -> None:
    if hasattr(sys.stdout, "reconfigure"):
        sys.stdout.reconfigure(encoding="utf-8", errors="replace")
    if hasattr(sys.stderr, "reconfigure"):
        sys.stderr.reconfigure(encoding="utf-8", errors="replace")

    root = logging.getLogger()
    root.setLevel(logging.INFO)
    formatter = logging.Formatter("%(asctime)s | %(levelname)-8s | %(name)s | %(message)s")

    console = logging.StreamHandler(sys.stdout)
    console.setFormatter(formatter)
    root.addHandler(console)

    log_path = os.environ.get("BOT_LOG_PATH", str(LOG_FILE))
    if log_path:
        file_handler = RotatingFileHandler(
            log_path, maxBytes=2_000_000, backupCount=3, encoding="utf-8"
        )
        file_handler.setFormatter(formatter)
        root.addHandler(file_handler)


def read_token() -> str:
    token = os.environ.get("TELEGRAM_BOT_TOKEN", "").strip()
    if token:
        return token
    if TOKEN_FILE.exists():
        token = TOKEN_FILE.read_text(encoding="utf-8-sig").strip()
        if token and not token.startswith("#"):
            return token

    raise SystemExit("Задай TELEGRAM_BOT_TOKEN или сохрани токен в локальном token.txt.")


def read_proxy() -> str | None:
    proxy_path = BASE_DIR / getattr(config, "PROXY_FILE_NAME", "proxy.txt")
    if proxy_path.is_file():
        for line in proxy_path.read_text(encoding="utf-8-sig").splitlines():
            line = line.strip()
            if line and not line.startswith("#"):
                return line
    return getproxies().get("https")


def setup_commands() -> list[BotCommand]:
    return [
        BotCommand(command="start", description="Главное меню"),
        BotCommand(command="help", description="Все возможности"),
        BotCommand(command="daily", description="Ежедневный бонус"),
        BotCommand(command="me", description="Баланс и статистика"),
        BotCommand(command="top", description="Рейтинги"),
        BotCommand(command="event", description="Шифр недели"),
        BotCommand(command="shop", description="Магазин"),
        BotCommand(command="quests", description="Ежедневные квесты"),
        BotCommand(command="games", description="Мини-игры"),
        BotCommand(command="whisp", description=f"Шёпот ({config.PRICES['whisper']} коинов)"),
        BotCommand(command="laws", description="Правила чата"),
        BotCommand(command="ask", description=f"Вопрос к ИИ ({config.PRICES['ask']} коинов)"),
        BotCommand(command="pranks", description="Шалости"),
        BotCommand(command="mut", description=f"Замутить ответом ({config.PRICES['prank_mute']} коинов)"),
        BotCommand(command="tag", description=f"Тег участнику на {config.TAG_DURATION_HOURS} ч ({config.PRICES['tag']} коинов)"),
    ]


def build_dispatcher(bot: Bot) -> Dispatcher:
    dp = Dispatcher(events_isolation=SimpleEventIsolation())
    inflight = set()
    dp["inflight_updates"] = inflight

    @dp.update.outer_middleware()
    async def track_update(handler, event, data):
        task = asyncio.current_task()
        inflight.add(task)
        try:
            return await handler(event, data)
        finally:
            inflight.discard(task)

    @dp.message.outer_middleware()
    async def message_scope(handler, event: Message, data):
        if moderation.chat_allowed(event.chat) and (event.from_user is None or not event.from_user.is_bot):
            return await handler(event, data)
        return None

    @dp.callback_query.outer_middleware()
    async def callback_scope(handler, event: CallbackQuery, data):
        if isinstance(event.message, Message) and moderation.chat_allowed(event.message.chat):
            return await handler(event, data)
        await event.answer("Кнопка здесь недоступна.", show_alert=True)
        return None

    dp.message.outer_middleware(antiflood.AntiFloodMiddleware(bot))
    dp.message.outer_middleware(moderation.ChatMiddleware(bot))

    dp.include_routers(
        welcome.router,
        moderation.admin_router,
        panel.router,
        economy.router,
        pranks.router,
        ai.router,
        games.router,
        whisper.router,
        personality.router,
    )

    @dp.errors()
    async def on_error(event: ErrorEvent) -> bool:
        exc = event.exception
        if isinstance(exc, TelegramRetryAfter):
            feedback = f"Telegram просит паузу. Попробуй через {exc.retry_after} сек."
            log.warning("Лимит Telegram при обработке обновления %s", event.update.update_id)
        else:
            feedback = "Что-то пошло не так. Открой /menu и проверь состояние перед повтором."
            log.error("Ошибка при обработке обновления %s", event.update.update_id, exc_info=exc)
        try:
            if event.update.callback_query is not None:
                await event.update.callback_query.answer(feedback, show_alert=True)
            elif event.update.message is not None:
                await event.update.message.reply(feedback)
        except TelegramAPIError:
            log.debug("Не удалось доставить сообщение об ошибке")
        return True

    return dp


async def register_commands(bot: Bot) -> None:
    base_commands = setup_commands()
    await bot.set_my_commands(base_commands)
    for admin_id in sorted(admin_id for admin_id in config.ADMIN_IDS if admin_id > 0):
        try:
            await bot.set_my_commands(
                base_commands + [BotCommand(command="admin", description="Админ-панель")],
                scope=BotCommandScopeChat(chat_id=admin_id),
            )
        except Exception:
            log.warning("Не удалось установить команды для админа %s", admin_id)


async def main() -> None:
    setup_logging()
    token = read_token()
    proxy = read_proxy()
    try:
        session = AiohttpSession(proxy=proxy)
    except (ValueError, RuntimeError):
        raise SystemExit("Не удалось настроить прокси. Проверь proxy.txt и HTTPS_PROXY.") from None
    tasks = []
    dispatcher = None
    try:
        bot = Bot(token=token, session=session, default=DefaultBotProperties(parse_mode=ParseMode.HTML))
        db_file = os.environ.get("BOT_DB_PATH") or getattr(config, "DB_FILE_NAME", "bot.db")
        db.init(None if db_file == "bot.db" else BASE_DIR / db_file)
        if refunded := games.refund_active_bets():
            log.info("Возвращено незакрытых ставок: %s", refunded)

        dispatcher = build_dispatcher(bot)
        await register_commands(bot)
        for worker in (economy.top_awards_loop, pranks.tag_cleanup_loop, games.cleanup_loop, whisper.cleanup_loop):
            tasks.append(asyncio.create_task(worker(bot), name=worker.__name__))
        await dispatcher.start_polling(
            bot, allowed_updates=dispatcher.resolve_used_update_types(),
            close_bot_session=False, tasks_concurrency_limit=64,
        )
    finally:
        for task in tasks:
            task.cancel()
        try:
            if tasks:
                await asyncio.gather(*tasks, return_exceptions=True)
            if dispatcher is not None and dispatcher["inflight_updates"]:
                _, pending = await asyncio.wait(set(dispatcher["inflight_updates"]), timeout=5)
                for update in pending:
                    update.cancel()
                await asyncio.gather(*pending, return_exceptions=True)
            if tasks:
                if refunded := games.refund_active_bets():
                    log.info("При остановке возвращено ставок: %s", refunded)
        finally:
            await session.close()
            db.close()


if __name__ == "__main__":
    try:
        asyncio.run(main())
    except KeyboardInterrupt:
        print("Остановлено.")
