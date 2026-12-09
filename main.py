"""
papa-bot — точка входа.

Long polling, SQLite, один чат (список CHAT_IDS).
"""

from __future__ import annotations

import asyncio
import logging
import sys
from logging.handlers import RotatingFileHandler
from pathlib import Path

from aiogram import Bot, Dispatcher
from aiogram.client.default import DefaultBotProperties
from aiogram.client.session.aiohttp import AiohttpSession
from aiogram.enums import ParseMode
from aiogram.types import BotCommand, BotCommandScopeChat, ErrorEvent

import config
import db
import ai
import economy
import moderation
import pranks
import antiflood
import games
import quests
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

    file_handler = RotatingFileHandler(
        LOG_FILE, maxBytes=2_000_000, backupCount=3, encoding="utf-8"
    )
    file_handler.setFormatter(formatter)
    root.addHandler(file_handler)


def read_token() -> str:
    if TOKEN_FILE.exists():
        token = TOKEN_FILE.read_text(encoding="utf-8-sig").strip()
        if token and not token.startswith("#"):
            return token

    token = input("Вставь токен бота из @BotFather: ").strip()
    if not token:
        raise SystemExit("Токен не введён.")
    TOKEN_FILE.write_text(token + "\n", encoding="utf-8")
    return token


def read_proxy() -> str | None:
    proxy_path = BASE_DIR / getattr(config, "PROXY_FILE_NAME", "proxy.txt")
    if not proxy_path.exists():
        return None
    for line in proxy_path.read_text(encoding="utf-8-sig").splitlines():
        line = line.strip()
        if line and not line.startswith("#"):
            return line
    return None


def mask_proxy(url: str) -> str:
    if "@" not in url:
        return url
    prefix, host = url.rsplit("@", 1)
    if "://" in prefix:
        scheme = prefix.split("://", 1)[0]
        return f"{scheme}://***:***@{host}"
    return f"***:***@{host}"


def setup_commands() -> list[BotCommand]:
    return [
        BotCommand(command="start", description="Справка"),
        BotCommand(command="help", description="Все возможности"),
        BotCommand(command="daily", description="Ежедневный бонус"),
        BotCommand(command="me", description="Баланс и статистика"),
        BotCommand(command="top", description="Топ-10 по балансу"),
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


async def main() -> None:
    setup_logging()

    problems = config.validate()
    if problems:
        log.warning("Не заполнено в config.py: %s", "; ".join(problems))

    token = read_token()
    db.init()
    refunded = games.refund_active_bets()
    if refunded:
        log.info("Возвращено незакрытых ставок: %s", refunded)

    proxy = read_proxy()
    session = None
    if proxy:
        try:
            session = AiohttpSession(proxy=proxy)
            log.info("Прокси: %s", mask_proxy(proxy))
        except Exception:
            log.exception("Не удалось создать сессию с прокси — работаю напрямую")

    bot = Bot(
        token=token,
        session=session,
        default=DefaultBotProperties(parse_mode=ParseMode.HTML),
    )
    dp = Dispatcher()

    # Учёт активности до команд и до фильтров хендлеров.
    dp.message.outer_middleware(moderation.ChatMiddleware(bot))
    # Антифлуд срабатывает после модерации и до команд.
    dp.message.outer_middleware(antiflood.AntiFloodMiddleware(bot))

    dp.include_routers(
        welcome.router,
        moderation.admin_router,
        economy.router,
        pranks.router,
        ai.router,
        games.router,
        quests.router,
        whisper.router,
    )

    @dp.errors()
    async def on_error(event: ErrorEvent) -> bool:
        log.error("Ошибка при обработке апдейта", exc_info=event.exception)
        return True

    base_commands = setup_commands()
    await bot.set_my_commands(base_commands)
    for admin_id in config.ADMIN_IDS:
        try:
            await bot.set_my_commands(
                base_commands
                + [BotCommand(command="admin", description="Админ-панель")],
                scope=BotCommandScopeChat(chat_id=admin_id),
            )
        except Exception:
            log.warning("Не удалось установить команды для админа %s", admin_id)

    top_task = asyncio.create_task(economy.top_awards_loop(bot))
    tag_task = asyncio.create_task(pranks.tag_cleanup_loop(bot))
    games_task = asyncio.create_task(games.cleanup_loop(bot))
    whisper_task = asyncio.create_task(whisper.cleanup_loop(bot))
    log.info("papa-bot запущен. Чаты: %s", config.CHAT_IDS or "не заданы")
    try:
        await dp.start_polling(bot, allowed_updates=dp.resolve_used_update_types())
    finally:
        top_task.cancel()
        tag_task.cancel()
        games_task.cancel()
        whisper_task.cancel()
        await asyncio.gather(
            top_task,
            tag_task,
            games_task,
            whisper_task,
            return_exceptions=True,
        )
        refunded = games.refund_active_bets()
        if refunded:
            log.info("При остановке возвращено ставок: %s", refunded)
        await bot.session.close()
        db.close()


if __name__ == "__main__":
    try:
        asyncio.run(main())
    except KeyboardInterrupt:
        print("Остановлено.")
