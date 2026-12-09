"""Модерация: мут/бан, отчёты в лог-канал, админские команды."""

from __future__ import annotations

import asyncio
import html
import logging
from datetime import datetime, timedelta, timezone
from typing import Any

from aiogram import BaseMiddleware, Bot, F, Router, types
from aiogram.filters import BaseFilter, Command
from aiogram.fsm.context import FSMContext
from aiogram.fsm.state import State, StatesGroup
from aiogram.types import (
    CallbackQuery,
    ChatPermissions,
    InlineKeyboardButton,
    InlineKeyboardMarkup,
    Message,
)

import config
import db

log = logging.getLogger(__name__)

class ChatAllowedFilter(BaseFilter):
    async def __call__(self, message: Message) -> bool:
        return not config.CHAT_IDS or message.chat.id in config.CHAT_IDS


router = Router(name="moderation")
admin_router = Router(name="admin")

def esc(value: Any) -> str:
    return html.escape(str(value))


def format_user(user: types.User) -> str:
    if user.username:
        return f"@{esc(user.username)} (id: {user.id})"
    return f"{esc(user.full_name)} (id: {user.id})"


def mention_html(user: types.User) -> str:
    if user.username:
        return f"@{esc(user.username)}"
    return f'<a href="tg://user?id={user.id}">{esc(user.full_name)}</a>'


def now_label() -> str:
    return config.now_local().strftime("%d.%m.%Y %H:%M") + f" ({config.TZ})"


async def send_log(bot: Bot, text: str) -> None:
    if not config.LOG_CHANNEL_ID:
        log.info("LOG (канал не задан): %s", text)
        return
    try:
        await bot.send_message(config.LOG_CHANNEL_ID, text, parse_mode="HTML")
    except Exception:
        log.exception("Не удалось отправить отчёт в лог-канал")


async def delete_later(message: Message, seconds: int) -> None:
    await asyncio.sleep(seconds)
    try:
        await message.delete()
    except Exception:
        pass


async def mute_member(bot: Bot, chat_id: int, user_id: int, minutes: int) -> None:
    until = datetime.now(timezone.utc) + timedelta(minutes=minutes)
    await bot.restrict_chat_member(
        chat_id=chat_id,
        user_id=user_id,
        permissions=ChatPermissions(can_send_messages=False),
        until_date=until,
    )


FULL_PERMISSIONS = ChatPermissions(
    can_send_messages=True,
    can_send_audios=True,
    can_send_documents=True,
    can_send_photos=True,
    can_send_videos=True,
    can_send_video_notes=True,
    can_send_voice_notes=True,
    can_send_polls=True,
    can_send_other_messages=True,
    can_add_web_page_previews=True,
    can_invite_users=True,
)


async def unmute_member(bot: Bot, chat_id: int, user_id: int) -> None:
    await bot.restrict_chat_member(
        chat_id=chat_id,
        user_id=user_id,
        permissions=FULL_PERMISSIONS,
    )


async def ban_member(bot: Bot, chat_id: int, user_id: int) -> None:
    await bot.ban_chat_member(chat_id=chat_id, user_id=user_id, revoke_messages=False)


async def unban_member(bot: Bot, chat_id: int, user_id: int) -> None:
    await bot.unban_chat_member(chat_id=chat_id, user_id=user_id, only_if_banned=True)


def _qualifies_activity(message: Message) -> bool:
    text = message.text or ""
    if not text or text.startswith(("/", "!")) or len(text) < getattr(config, "MIN_MSG_LEN", 15):
        return False
    if message.from_user is None or message.from_user.is_bot:
        return False
    topic_id = getattr(message, "message_thread_id", None)
    if topic_id in config.FLOOD_TOPICS:
        return False
    return True


class CommandCleanupMiddleware(BaseMiddleware):
    """Удаляет сообщение с командой в группах после её обработки."""

    async def __call__(self, handler, event: Message, data):  # type: ignore[override]
        if not isinstance(event, Message):
            return await handler(event, data)

        is_command = bool(
            event.text
            and event.text.startswith(("/", "!"))
            and event.from_user
            and not event.from_user.is_bot
        )
        in_group = event.chat.type in ("group", "supergroup")

        try:
            return await handler(event, data)
        finally:
            if is_command and in_group:
                try:
                    await event.delete()
                except Exception as exc:
                    log.warning("Не удалось удалить команду %s: %s", event.text[:40], exc)

class ChatMiddleware(BaseMiddleware):
    """Учёт активности до обработки команд."""

    def __init__(self, bot: Bot) -> None:
        self.bot = bot

    async def __call__(self, handler, event: Message, data):  # type: ignore[override]
        if not isinstance(event, Message):
            return await handler(event, data)
        if config.CHAT_IDS and event.chat.id not in config.CHAT_IDS:
            return await handler(event, data)

        try:
            user = event.from_user
            if user is not None and not user.is_bot:
                db.ensure_user(user.id, user.username)

            if _qualifies_activity(event):
                day = config.day_key()
                db.increment_activity(event.chat.id, event.from_user.id, day)
        except Exception:
            log.exception("Ошибка в ChatMiddleware")

        return await handler(event, data)


# ---------------------------------------------------------------------------
# Админские команды
# ---------------------------------------------------------------------------

def is_admin(user_id: int) -> bool:
    return user_id in config.ADMIN_IDS


async def resolve_target(message: Message, arg: str | None = None) -> types.User | None:
    """Реплай > @username > числовой id."""
    if message.reply_to_message and message.reply_to_message.from_user:
        return message.reply_to_message.from_user
    if not arg:
        return None
    arg = arg.strip()
    if arg.startswith("@"):
        try:
            member = await message.bot.get_chat_member(message.chat.id, arg)
            return member.user
        except Exception:
            return None
    if arg.lstrip("-").isdigit():
        user_id = int(arg)
        try:
            member = await message.bot.get_chat_member(message.chat.id, user_id)
            return member.user
        except Exception:
            return types.User(id=user_id, is_bot=False, first_name=str(user_id))
    return None


def _parse_amount(value: str | None) -> int | None:
    if value is None or not value.lstrip("-").isdigit():
        return None
    amount = int(value)
    return amount if amount > 0 else None


class AdminPanelState(StatesGroup):
    waiting_give = State()
    waiting_take = State()


def admin_panel_keyboard() -> InlineKeyboardMarkup:
    return InlineKeyboardMarkup(
        inline_keyboard=[
            [
                InlineKeyboardButton(text="➕ Выдать коины", callback_data="admin:give"),
                InlineKeyboardButton(text="➖ Забрать коины", callback_data="admin:take"),
            ],
            [
                InlineKeyboardButton(text="🔄 Обновить", callback_data="admin:refresh"),
                InlineKeyboardButton(text="✖️ Закрыть", callback_data="admin:close"),
            ],
        ]
    )


def admin_input_keyboard() -> InlineKeyboardMarkup:
    return InlineKeyboardMarkup(
        inline_keyboard=[
            [InlineKeyboardButton(text="◀️ Назад", callback_data="admin:panel")]
        ]
    )


def _parse_id_amount(text: str) -> tuple[int, int] | None:
    parts = (text or "").split()
    if len(parts) != 2 or not parts[0].isdigit() or not parts[1].isdigit():
        return None
    user_id, amount = int(parts[0]), int(parts[1])
    if user_id <= 0 or amount <= 0:
        return None
    return user_id, amount

def admin_panel_text() -> str:
    stats = db.get_stats()
    chats = ", ".join(f"<code>{c}</code>" for c in config.CHAT_IDS) or "все чаты (CHAT_IDS пуст)"
    log_channel = (
        f"<code>{config.LOG_CHANNEL_ID}</code>"
        if config.LOG_CHANNEL_ID
        else "не задан (отчёты в консоль)"
    )
    return (
        "⚙️ <b>АДМИН-ПАНЕЛЬ</b>\n"
        f"👥 Пользователей: <b>{stats['users']}</b>\n"
        f"💰 Коинов: <b>{stats['coins']}</b>\n"
        f"🧾 Транзакций: <b>{stats['transactions']}</b>\n\n"
        f"💬 Чаты: {chats}\n"
        f"📝 Лог-канал: {log_channel}\n\n"
        "▸ <b>Команды в чате</b>\n"
        "<code>/give ID СУММА</code> — начислить\n"
        "<code>/take ID СУММА</code> — списать\n"
        "<code>/unmute ID</code> — размутить\n"
        "<code>/unban ID</code> — разбанить\n\n"
        "▸ <b>В личке</b>\n"
        "<code>/admin</code> — эта панель"
    )

async def _admin_only(message: Message) -> bool:
    return bool(message.from_user and is_admin(message.from_user.id))


async def _reply_panel(message: Message) -> None:
    await message.answer(
        admin_panel_text(),
        parse_mode="HTML",
        reply_markup=admin_panel_keyboard(),
    )


@admin_router.message(F.chat.type == "private", Command("admin"))
async def cmd_admin_panel(message: Message, state: FSMContext) -> None:
    if message.from_user is None or not is_admin(message.from_user.id):
        await message.reply("⛔ Нет доступа.")
        return
    await state.clear()
    await _reply_panel(message)


@admin_router.callback_query(F.data.startswith("admin:"))
async def cb_admin_panel(callback: CallbackQuery, state: FSMContext) -> None:
    if callback.from_user.id not in config.ADMIN_IDS:
        await callback.answer("Нет доступа", show_alert=True)
        return

    message = callback.message
    if not isinstance(message, Message):
        await callback.answer("Сообщение устарело", show_alert=True)
        return

    action = (callback.data or "").split(":", 1)[-1]

    if action == "give":
        await state.set_state(AdminPanelState.waiting_give)
        await callback.answer()
        await message.edit_text(
            "➕ <b>ВЫДАЧА КОИНОВ</b>\n\n"
            "Введи: <code>ID СУММА</code>\n"
            "Пример: <code>123456789 50</code>",
            parse_mode="HTML",
            reply_markup=admin_input_keyboard(),
        )
        return

    if action == "take":
        await state.set_state(AdminPanelState.waiting_take)
        await callback.answer()
        await message.edit_text(
            "➖ <b>СПИСАНИЕ КОИНОВ</b>\n\n"
            "Введи: <code>ID СУММА</code>\n"
            "Пример: <code>123456789 50</code>",
            parse_mode="HTML",
            reply_markup=admin_input_keyboard(),
        )
        return

    if action in ("panel", "refresh"):
        await state.clear()
        try:
            await message.edit_text(
                admin_panel_text(),
                parse_mode="HTML",
                reply_markup=admin_panel_keyboard(),
            )
            await callback.answer()
        except Exception:
            await callback.answer("Без изменений")
        return

    if action == "close":
        await state.clear()
        await callback.answer()
        await message.delete()
        return

    await callback.answer()


@admin_router.message(AdminPanelState.waiting_give, F.chat.type == "private", F.text)
async def process_admin_give(message: Message, state: FSMContext) -> None:
    if message.from_user is None or not is_admin(message.from_user.id):
        await state.clear()
        return

    parsed = _parse_id_amount(message.text or "")
    if parsed is None:
        await message.reply(
            "Формат: <code>ID СУММА</code> (положительные числа).",
            parse_mode="HTML",
        )
        return

    user_id, amount = parsed
    balance = db.add_coins(
        user_id, amount, "admin_give_dm", f"by={message.from_user.id}"
    )
    await state.clear()
    await message.reply(
        f"✅ Выдано <b>{amount}</b> коинов пользователю <code>{user_id}</code>.\n"
        f"Баланс: <b>{balance}</b>.",
        parse_mode="HTML",
    )
    await send_log(
        message.bot,
        "💰 <b>АДМИН: GIVE (DM)</b>\n"
        f"👤 id <code>{user_id}</code>\n"
        f"➕ {amount}\n"
        f"👮 {format_user(message.from_user)}\n"
        f"🕒 {now_label()}",
    )
    await _reply_panel(message)


@admin_router.message(AdminPanelState.waiting_take, F.chat.type == "private", F.text)
async def process_admin_take(message: Message, state: FSMContext) -> None:
    if message.from_user is None or not is_admin(message.from_user.id):
        await state.clear()
        return

    parsed = _parse_id_amount(message.text or "")
    if parsed is None:
        await message.reply(
            "Формат: <code>ID СУММА</code> (положительные числа).",
            parse_mode="HTML",
        )
        return

    user_id, amount = parsed
    actual, balance = db.take_coins(
        user_id, amount, "admin_take_dm", f"by={message.from_user.id}"
    )
    await state.clear()
    await message.reply(
        f"✅ Списано <b>{actual}</b> коинов у пользователя <code>{user_id}</code>.\n"
        f"Баланс: <b>{balance}</b>.",
        parse_mode="HTML",
    )
    await send_log(
        message.bot,
        "💰 <b>АДМИН: TAKE (DM)</b>\n"
        f"👤 id <code>{user_id}</code>\n"
        f"➖ {actual}\n"
        f"👮 {format_user(message.from_user)}\n"
        f"🕒 {now_label()}",
    )
    await _reply_panel(message)

@admin_router.message(ChatAllowedFilter(), Command("give"))
async def cmd_give(message: Message) -> None:
    if not await _admin_only(message):
        return
    parts = (message.text or "").split()
    if message.reply_to_message and message.reply_to_message.from_user:
        target = message.reply_to_message.from_user
        amount = _parse_amount(parts[1] if len(parts) > 1 else None)
    else:
        target = await resolve_target(message, parts[1] if len(parts) > 1 else None)
        amount = _parse_amount(parts[2] if len(parts) > 2 else None)
    if target is None or amount is None:
        await message.reply("Формат: <code>/give ID_ПОЛЬЗОВАТЕЛЯ СУММА</code> (или реплаем)", parse_mode="HTML")
        return

    balance = db.add_coins(
        target.id, amount, "admin_give", f"by={message.from_user.id}", target.username
    )
    await message.reply(
        f"✅ Начислено <b>{amount}</b> коинов {mention_html(target)}. "
        f"Баланс: <b>{balance}</b>.",
        parse_mode="HTML",
    )
    await send_log(
        message.bot,
        "💰 <b>АДМИН: GIVE</b>\n"
        f"👤 {format_user(target)}\n"
        f"➕ {amount}\n"
        f"👮 {format_user(message.from_user)}\n"
        f"🕒 {now_label()}",
    )


@admin_router.message(ChatAllowedFilter(), Command("take"))
async def cmd_take(message: Message) -> None:
    if not await _admin_only(message):
        return
    parts = (message.text or "").split()
    if message.reply_to_message and message.reply_to_message.from_user:
        target = message.reply_to_message.from_user
        amount = _parse_amount(parts[1] if len(parts) > 1 else None)
    else:
        target = await resolve_target(message, parts[1] if len(parts) > 1 else None)
        amount = _parse_amount(parts[2] if len(parts) > 2 else None)
    if target is None or amount is None:
        await message.reply("Формат: <code>/take ID_ПОЛЬЗОВАТЕЛЯ СУММА</code> (или реплаем)", parse_mode="HTML")
        return

    actual, balance = db.take_coins(
        target.id, amount, "admin_take", f"by={message.from_user.id}"
    )
    await message.reply(
        f"✅ Списано <b>{actual}</b> коинов у {mention_html(target)}. "
        f"Баланс: <b>{balance}</b>.",
        parse_mode="HTML",
    )
    await send_log(
        message.bot,
        "💰 <b>АДМИН: TAKE</b>\n"
        f"👤 {format_user(target)}\n"
        f"➖ {actual}\n"
        f"👮 {format_user(message.from_user)}\n"
        f"🕒 {now_label()}",
    )


async def _single_target_command(message: Message, command: str) -> tuple[types.User | None, str | None]:
    parts = (message.text or "").split()
    arg = parts[1] if len(parts) > 1 else None
    target = await resolve_target(message, arg)
    return target, arg


@admin_router.message(ChatAllowedFilter(), Command("unmute"))
async def cmd_unmute(message: Message) -> None:
    if not await _admin_only(message):
        return
    target, _ = await _single_target_command(message, "unmute")
    if target is None:
        await message.reply("Формат: <code>/unmute ID_ПОЛЬЗОВАТЕЛЯ</code> (или реплаем)", parse_mode="HTML")
        return
    try:
        await unmute_member(message.bot, message.chat.id, target.id)
        await message.reply(f"🔊 {mention_html(target)} размучен.", parse_mode="HTML")
        await send_log(
            message.bot,
            f"🔊 <b>РАЗМУТ</b>\n👤 {format_user(target)}\n"
            f"👮 {format_user(message.from_user)}\n🕒 {now_label()}",
        )
    except Exception as exc:
        await message.reply(f"Не удалось: <code>{esc(exc)}</code>", parse_mode="HTML")


@admin_router.message(ChatAllowedFilter(), Command("unban"))
async def cmd_unban(message: Message) -> None:
    if not await _admin_only(message):
        return
    target, _ = await _single_target_command(message, "unban")
    if target is None:
        await message.reply("Формат: <code>/unban ID_ПОЛЬЗОВАТЕЛЯ</code> (или реплаем)", parse_mode="HTML")
        return
    try:
        await unban_member(message.bot, message.chat.id, target.id)
        await message.reply(f"✅ {mention_html(target)} разбанен.", parse_mode="HTML")
        await send_log(
            message.bot,
            f"✅ <b>РАЗБАН</b>\n👤 {format_user(target)}\n"
            f"👮 {format_user(message.from_user)}\n🕒 {now_label()}",
        )
    except Exception as exc:
        await message.reply(f"Не удалось: <code>{esc(exc)}</code>", parse_mode="HTML")


@admin_router.message(ChatAllowedFilter(), Command("stats"))
async def cmd_stats(message: Message) -> None:
    if not await _admin_only(message):
        return
    stats = db.get_stats()
    await message.reply(
        "📊 <b>СТАТИСТИКА</b>\n"
        f"Пользователей: <b>{stats['users']}</b>\n"
        f"Коинов всего: <b>{stats['coins']}</b>\n"
        f"Транзакций: <b>{stats['transactions']}</b>",
        parse_mode="HTML",
    )
