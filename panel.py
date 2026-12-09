"""Владелец панели управляет её навигацией, покупками и личными настройками."""

from datetime import datetime

from aiogram import F, Router
from aiogram.exceptions import TelegramBadRequest
from aiogram.filters import Command
from aiogram.types import CallbackQuery, InlineKeyboardButton, InlineKeyboardMarkup, Message, User

import clock
import config
import db
import games
from personality import varied
import progression as progress
import quests
from moderation import is_admin
from ui import block, esc, fmt_num, progress_bar

router = Router(name="panel")
PAGES = {
    "home": "Главная", "profile": "Профиль", "quests": "Задания", "games": "Игры",
    "event": "Событие", "inventory": "Коллекция", "badges": "Достижения",
    "shop": "Магазин", "top": "Рейтинг", "history": "История", "settings": "Настройки",
    "help": "Помощь",
}
COMMANDS = {
    "start": "home", "menu": "home", "help": "help", "me": "profile", "profile": "profile",
    "quests": "quests", "quest": "quests", "top": "top", "shop": "shop", "event": "event",
    "inventory": "inventory", "achievements": "badges", "settings": "settings",
    "games": "games", "game": "games",
}
LABELS = {
    "daily": "Бонус дня", "quest": "Задания", "weekly_puzzle": "Шифр недели",
    "collection": "Коллекция", "game_bet": "Ставка", "game_win": "Выигрыш",
    "game_refund": "Возврат ставки", "top_daily": "Итоги дня", "thanks": "Благодарность",
    "ask": "Вопрос ИИ", "whisper": "Шёпот",
}


def _screen(user: User, chat_id: int, page: str, arg: str, now: datetime) -> tuple[str, InlineKeyboardMarkup]:
    user_id = user.id
    rows = []

    def button(label: str, action: str, value: str = "") -> InlineKeyboardButton:
        return InlineKeyboardButton(text=label, callback_data=f"hub:{user_id}:{action}:{value}")

    def links(*pages: str) -> None:
        rows.append([button(PAGES[key], key) for key in pages])

    title = PAGES[page]
    if page == "home":
        text = f"<b>{esc(user.first_name)}</b>, заходи.\nБаланс <b>{fmt_num(db.get_balance(user_id))}</b> 🪙"
        rows.append([button("Забрать /daily", "daily")])
        links("profile", "quests")
        links("games", "event")
        links("inventory", "badges")
        links("shop", "top")
        if chat_id > 0:
            links("history", "settings", "help")
        else:
            links("settings", "help")
    elif page == "profile":
        stats = progress.profile(user_id)
        xp = stats["xp"]
        _, equipped = progress.settings(user_id)
        title_name = progress.ITEMS.get(equipped, ("Без титула", 0))[0]
        text = (
            f"<b>{esc(user.full_name)}</b> · {esc(title_name)}\n\n"
            f"Уровень <b>{xp // 100 + 1}</b> · {fmt_num(xp)} опыта\n"
            f"{progress_bar(xp % 100, 100)}  {xp % 100}/100\n\n"
            f"Баланс <b>{fmt_num(db.get_balance(user_id))}</b> 🪙\n"
            f"Задания <b>{stats['quests']}</b> · достижения <b>{len(stats['badges'])}</b>\n"
            f"Партии <b>{stats['games']}</b> · победы <b>{stats['wins']}</b>\n"
            f"Предметы <b>{len(stats['items'])}/{len(progress.ITEMS)}</b>"
        )
        if chat_id > 0:
            links("history", "inventory", "badges")
        else:
            links("inventory", "badges")
    elif page == "quests":
        text, ready = quests.render(user_id, now)
        if ready:
            rows.append([button("Забрать награды", "claim", clock.day_key(now))])
        rows.append([button("Обновить", "quests")])
        links("event")
    elif page == "games":
        text = "Сыграй партию или брось кубик.\nДуэль — /ttt ответом другу. Со ставкой — /ttt 50."
        rows.append([button("Крестики-нолики", "game", "ttt"), button("Сапёр", "game", "mines")])
        rows.append([button("Монетка", "game", "coin"), button("Кости", "game", "dice")])
    elif page == "event":
        week = progress.week_key(now)
        question, choices, correct, explanation = progress.weekly_puzzle(week)
        result = progress.weekly_result(user_id, week)
        if not progress.enabled("event"):
            text = "Событие временно закрыто."
        elif result is None:
            text = f"<b>Шифр недели</b>\n{esc(question)}\n\nОдна попытка · 35 🪙 и коллекционная печать за решение."
            rows.extend([[button(choice, "puzzle", f"{week}.{index}")] for index, choice in enumerate(choices)])
        else:
            status = "Шифр разгадан" if result else "Попытка использована"
            text = f"<b>{status}</b>\nОтвет: {esc(choices[correct])}. {esc(explanation)}"
        text += "\n\nНовый шифр по понедельникам в 00:00."
    elif page in {"inventory", "shop"}:
        owned = progress.inventory(user_id)
        _, equipped = progress.settings(user_id)
        lines = []
        if page == "inventory":
            lines.append("Выбери предмет, чтобы поставить его титул в профиль.")
            for key, (name, _) in progress.ITEMS.items():
                if key in owned:
                    label = f"✓ {name}" if equipped == key else name
                    rows.append([button(label, "equip", key)])
            if not owned:
                lines.append("Коллекция пока пуста.")
            if equipped:
                rows.append([button("Снять титул", "equip", "none")])
            links("shop", "event")
        else:
            lines.append(f"Баланс <b>{fmt_num(db.get_balance(user_id))}</b> 🪙")
            if arg in progress.ITEMS and progress.ITEMS[arg][1] is not None and arg not in owned and progress.enabled("shop"):
                name, price = progress.ITEMS[arg]
                lines.append(f"Купить <b>{esc(name)}</b> за <b>{price}</b> 🪙?")
                rows.append([button("Подтвердить", "buy", arg), button("Отмена", "shop")])
            elif progress.enabled("shop"):
                for key, (name, price) in progress.ITEMS.items():
                    if price is not None and key not in owned:
                        rows.append([button(f"{name} · {price} 🪙", "shop", key)])
                if not rows:
                    lines.append("Все доступные предметы уже в коллекции.")
            else:
                lines.append("Покупки временно закрыты.")
            lines.append(
                f"Шёпот — {config.PRICES['whisper']} 🪙 · /whisp\n"
                f"DeepSeek — {config.PRICES['ask']} 🪙 · /ask\n"
                "Теги и шуточные муты — /pranks"
            )
            links("inventory")
        text = "\n\n".join(lines)
    elif page == "badges":
        badges = progress.profile(user_id)["badges"]
        text = "\n".join(f"◆ {esc(badge)}" for badge in badges) or "Твоя первая победа или награда за задание откроет достижение."
        links("profile")
    elif page == "top":
        tabs = {"coins": "Коины", "xp": "Опыт", "week": "Неделя"}
        kind = arg if arg in tabs else "coins"
        leaders, position = progress.leaderboard(kind, chat_id, now, user_id)
        lines = [f"<b>{tabs[kind]}</b>"]
        if kind == "week" and chat_id > 0:
            lines.append("Рейтинг активности доступен в группе.")
        elif not leaders:
            lines.append("Пока пусто.")
        for player in leaders:
            name = f"@{player['username']}" if player["username"] else "Участник без @имени"
            lines.append(f"{player['position']}. {esc(name)} · <b>{fmt_num(player['score'])}</b>")
        if position is not None:
            lines.append(f"\nТвоё место <b>#{position}</b>")
        elif not progress.leaderboard_visible(user_id):
            lines.append("\nТы скрыт из рейтинга. Это можно изменить в настройках.")
        text = "\n".join(lines)
        rows.append([button(label, "top", key) for key, label in tabs.items()])
    elif page == "history" and chat_id <= 0:
        text = "История операций доступна в личном чате с ботом."
    elif page == "history":
        offset = int(arg) if arg.isascii() and arg.isdigit() and len(arg) <= 5 else 0
        with db.conn() as connection:
            entries = connection.execute(
                "SELECT amount, reason, created_at FROM transactions WHERE user_id = ? "
                "ORDER BY created_at DESC, id DESC LIMIT 7 OFFSET ?", (user_id, offset),
            ).fetchall()
        lines = []
        for entry in entries[:6]:
            when = datetime.fromtimestamp(entry["created_at"], now.tzinfo).strftime("%d.%m %H:%M")
            label = LABELS.get(entry["reason"], "Операция")
            lines.append(f"{when} · {label} · <b>{entry['amount']:+d}</b> 🪙")
        text = "\n".join(lines) or "Операций пока нет."
        controls = []
        if offset:
            controls.append(button("Назад", "history", str(max(0, offset - 6))))
        if len(entries) > 6:
            controls.append(button("Далее", "history", str(offset + 6)))
        if controls:
            rows.append(controls)
    elif page == "settings":
        tone, _ = progress.settings(user_id)
        text = (
            f"Характер <b>{progress.TONES[tone]}</b>\n\n"
            "Обычный — дружелюбно. Дерзкий — с сарказмом. "
            "Прожарка — острее, только по твоему выбору."
        )
        rows.extend([[button(label, "tone", key)] for key, label in progress.TONES.items() if key != tone])
        visible = progress.leaderboard_visible(user_id)
        rows.append([button("Скрыться из рейтингов" if visible else "Участвовать в рейтингах",
                            "visibility", str(int(not visible)))])
    else:
        text = (
            "<b>В чате</b> · /laws — правила, /whisp — личный шёпот, "
            "/pranks — теги и шуточный мут.\n"
            "<b>Коины</b> · /daily, задания и благодарности ответом на сообщение.\n"
            "<b>Игры</b> · /ttt, /mines, /coin, /dice. /event — шифр недели.\n"
            "<b>Вопрос ИИ</b> · /ask вопрос.\n\n"
            "<i>Говорят, под игровым столом есть дверь в подвал.</i>"
        )
        if is_admin(user_id):
            text += "\n/admin — управление в личке."
    if page != "home":
        links("home")
    return (text if page == "quests" else block(title, text)), InlineKeyboardMarkup(inline_keyboard=rows)


async def _show(message: Message, user: User, page: str, arg: str = "", *, edit: bool = False) -> None:
    now = clock.now_local()
    db.ensure_user(user.id, user.username)
    if page in {"profile", "games", "inventory", "badges", "shop", "top", "history", "help", "settings", "event"}:
        progress.record(user.id, "explore", f"{clock.day_key(now)}:{page}", clock.day_key(now))
    text, keyboard = _screen(user, message.chat.id, page, arg, now)
    if edit:
        try:
            await message.edit_text(text, reply_markup=keyboard, parse_mode="HTML")
        except TelegramBadRequest as exc:
            if "message is not modified" not in exc.message.lower():
                raise
    else:
        await message.reply(text, reply_markup=keyboard, parse_mode="HTML")


@router.message(Command(*COMMANDS, ignore_case=True))
async def command_panel(message: Message) -> None:
    user = message.from_user
    if user is not None:
        command = (message.text or "").split()[0][1:].split("@", 1)[0].lower()
        await _show(message, user, COMMANDS[command])


@router.callback_query(F.data.startswith("quests:"))
async def legacy_quests(callback: CallbackQuery) -> None:
    await callback.answer("Доска обновилась. Открой /quests.", show_alert=True)


@router.callback_query(F.data.startswith("hub:"))
async def callback_panel(callback: CallbackQuery) -> None:
    message = callback.message
    parts = (callback.data or "").split(":", 3)
    if not isinstance(message, Message) or len(parts) != 4:
        await callback.answer("Панель устарела. Открой /menu.", show_alert=True)
        return
    _, owner, action, arg = parts
    user = callback.from_user
    if owner != str(user.id):
        await callback.answer("Это чужая панель. Открой свою через /menu.", show_alert=True)
        return
    if action in PAGES:
        await callback.answer()
        await _show(message, user, action, arg, edit=True)
        return
    if action == "daily":
        from economy import collect_daily

        await callback.answer(collect_daily(user, plain=True), show_alert=True)
        await _show(message, user, "home", edit=True)
        return
    if action == "claim":
        before = progress.profile(user.id)["xp"] // 100
        paid = progress.claim(user.id, arg)
        if paid is None:
            label = "Доска изменилась или закрыта."
        elif paid == 0:
            label = "Пока нечего забирать."
        else:
            intro = varied(user.id, "quest_reward", ("Дело сделано", "Отличная смена", "Доска засчитала"))
            label = f"{intro}. +{paid} коинов!"
            after = progress.profile(user.id)["xp"] // 100
            if after > before:
                label += f" Теперь уровень {after + 1}."
        await callback.answer(label)
        await _show(message, user, "quests", edit=True)
        return
    if action == "game" and arg in {"ttt", "mines", "coin", "dice"}:
        await callback.answer()
        await games.launch(message, user, arg)
        return
    if action == "puzzle":
        week, separate, choice = arg.partition(".")
        result = progress.try_puzzle(user.id, week, int(choice)) if separate and choice in {"0", "1", "2", "3"} else "closed"
        labels = {"solved": "+35 коинов и печать!", "played": "Попытка уже использована.",
                  "incorrect": "Шифр остался закрыт.", "closed": "Этот шифр уже закрыт."}
        await callback.answer(labels[result], show_alert=True)
        await _show(message, user, "event", edit=True)
        return
    if action == "buy":
        result = progress.buy(user.id, arg)
        labels = {"bought": "Предмет в коллекции.", "owned": "Уже в коллекции.",
                  "balance": "Коинов не хватает.", "unavailable": "Покупка недоступна."}
        await callback.answer(labels[result], show_alert=True)
        await _show(message, user, "shop", edit=True)
        return
    if action == "visibility" and arg in {"0", "1"}:
        progress.set_leaderboard_visible(user.id, arg == "1")
        await callback.answer("Настройка рейтингов сохранена.")
        await _show(message, user, "settings", edit=True)
        return
    if action == "tone" and progress.set_tone(user.id, arg):
        await callback.answer("Характер выбран.")
        await _show(message, user, "settings", edit=True)
        return
    if action == "equip" and progress.equip(user.id, None if arg == "none" else arg):
        await callback.answer("Титул обновлён.")
        await _show(message, user, "inventory", edit=True)
        return
    await callback.answer("Действие устарело.")
