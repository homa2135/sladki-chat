"""Мини-игры: крестики-нолики, сапёр, монетка, кости и дуэли на коины."""

from __future__ import annotations

import asyncio
import logging
import random
import time
import uuid
from typing import Any, Optional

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
from moderation import ChatAllowedFilter, mention_html, now_label, send_log
from ui import LINE, block, esc, fmt_num

log = logging.getLogger(__name__)

router = Router(name="games")

GAMES: dict[str, dict[str, Any]] = {}
MINES: dict[str, dict[str, Any]] = {}

X_SYM = "❌"
O_SYM = "⭕"
EMPTY_SYM = "·"
TTT_LINES = (
    (0, 1, 2), (3, 4, 5), (6, 7, 8),
    (0, 3, 6), (1, 4, 7), (2, 5, 8),
    (0, 4, 8), (2, 4, 6),
)
DICE_SYMBOLS = ["⚀", "⚁", "⚂", "⚃", "⚄", "⚅"]


def _allowed_chat(chat_id: int) -> bool:
    return not config.CHAT_IDS or chat_id in config.CHAT_IDS


def _id() -> str:
    return uuid.uuid4().hex[:10]


# ============================================================
# Крестики-нолики
# ============================================================

def _new_game(
    chat_id: int,
    x_id: int,
    x_mention: str,
    o_id: Optional[int],
    o_mention: str,
    vs_bot: bool,
    bet: int = 0,
    status: str = "playing",
) -> dict[str, Any]:
    return {
        "id": _id(),
        "chat_id": chat_id,
        "x_id": x_id,
        "x_mention": x_mention,
        "o_id": o_id,
        "o_mention": o_mention,
        "vs_bot": vs_bot,
        "board": [""] * 9,
        "turn": "x",
        "status": status,
        "bet": int(bet),
        "bet_id": None,
        "bet_result": None,
        "message_id": None,
        "created_at": time.time(),
        "result": None,
        "cancel_reason": None,
    }


def _bet_pot(game: dict[str, Any]) -> tuple[int, int, int]:
    bet = int(game.get("bet") or 0)
    pot = bet * 2
    commission = pot * int(config.GAME_BET_COMMISSION_PERCENT) // 100
    return pot, commission, pot - commission


def _bet_invite_text(game: dict[str, Any]) -> str:
    pot, commission, payout = _bet_pot(game)
    return block(
        "ДУЭЛЬ НА КОИНЫ",
        f"{game['x_mention']} вызывает {game['o_mention']}!\n\n"
        f"💰 Ставка: <b>{fmt_num(game['bet'])}</b> 🪙 с каждого\n"
        f"🏦 Банк: <b>{fmt_num(pot)}</b> 🪙\n"
        f"🏆 Победителю: <b>{fmt_num(payout)}</b> 🪙\n"
        f"<i>Комиссия чата: {fmt_num(commission)} 🪙</i>\n\n"
        f"{game['o_mention']}, принимай вызов!\n"
        "При отказе или истечении времени коины не списываются.",
    )


def _bet_invite_keyboard(game: dict[str, Any]) -> InlineKeyboardMarkup:
    return InlineKeyboardMarkup(
        inline_keyboard=[
            [
                InlineKeyboardButton(
                    text="✅ Принять дуэль",
                    callback_data=f"ttt:accept:{game['id']}",
                ),
                InlineKeyboardButton(
                    text="❌ Отказаться",
                    callback_data=f"ttt:decline:{game['id']}",
                ),
            ]
        ]
    )


def _ttt_text(game: dict[str, Any]) -> str:
    status = game["status"]
    if status == "waiting":
        return _bet_invite_text(game)
    if status in ("cancelled", "expired"):
        reason = game.get("cancel_reason") or "Дуэль отменена."
        return block("ДУЭЛЬ НА КОИНЫ", f"❌ {esc(reason)}")

    lines = [f"❌ <b>КРЕСТИКИ-НОЛИКИ</b> ⭕", LINE]
    if game["vs_bot"]:
        lines.append(f"{game['x_mention']} — ❌ · 🤖 <b>Бот</b> — ⭕")
    else:
        lines.append(
            f"{game['x_mention']} — ❌ · {game['o_mention']} — ⭕"
        )

    if game.get("bet"):
        pot, commission, payout = _bet_pot(game)
        lines.append(
            f"💰 Ставка: <b>{fmt_num(game['bet'])}</b> 🪙 · "
            f"банк: <b>{fmt_num(pot)}</b> 🪙"
        )

    lines.append("")

    if status == "finished":
        result = game.get("result")
        if result == "draw":
            lines.append("🤝 <b>Ничья!</b>")
            if game.get("bet_result") == "refund":
                lines.append("Ставки возвращены обоим игрокам.")
        elif result == "x":
            lines.append(f"🏆 <b>Победил {game['x_mention']}!</b>")
        else:
            lines.append(f"🏆 <b>Победил {game['o_mention']}!</b>")

        if game.get("bet_result") and game.get("bet_result") != "refund":
            lines.append(
                f"💰 Выигрыш: <b>{fmt_num(int(game['bet_result']))}</b> 🪙"
            )
    else:
        turn_mention = (
            "🤖 <b>Бот</b>"
            if game["vs_bot"] and game["turn"] == "o"
            else game["x_mention"] if game["turn"] == "x"
            else game["o_mention"]
        )
        lines.append(f"➡️ Ход: {turn_mention}")

    return "\n".join(lines)


def _ttt_keyboard(game: dict[str, Any]) -> InlineKeyboardMarkup:
    if game["status"] == "waiting":
        return _bet_invite_keyboard(game)
    if game["status"] in ("cancelled", "expired"):
        return InlineKeyboardMarkup(inline_keyboard=[])

    rows: list[list[InlineKeyboardButton]] = []
    for row_index in range(3):
        row: list[InlineKeyboardButton] = []
        for col_index in range(3):
            index = row_index * 3 + col_index
            value = game["board"][index]
            label = X_SYM if value == "x" else O_SYM if value == "o" else EMPTY_SYM
            row.append(
                InlineKeyboardButton(
                    text=label,
                    callback_data=f"ttt:move:{game['id']}:{index}",
                )
            )
        rows.append(row)

    if game["status"] == "finished":
        rows.append(
            [
                InlineKeyboardButton(
                    text="🔄 Ещё раз",
                    callback_data=f"ttt:restart:{game['id']}",
                ),
                InlineKeyboardButton(
                    text="✖️ Закрыть",
                    callback_data=f"ttt:close:{game['id']}",
                ),
            ]
        )
    return InlineKeyboardMarkup(inline_keyboard=rows)


async def _edit_ttt(bot: Bot, game: dict[str, Any]) -> None:
    if not game.get("message_id"):
        return
    try:
        await bot.edit_message_text(
            chat_id=int(game["chat_id"]),
            message_id=int(game["message_id"]),
            text=_ttt_text(game),
            parse_mode="HTML",
            reply_markup=_ttt_keyboard(game),
        )
    except Exception as exc:
        log.debug("Не удалось обновить игру %s: %s", game.get("id"), exc)


def _check_ttt(board: list[str]) -> Optional[str]:
    for a, b, c in TTT_LINES:
        if board[a] and board[a] == board[b] == board[c]:
            return board[a]
    if all(board):
        return "draw"
    return None


def _wins_if(board: list[str], index: int, symbol: str) -> bool:
    test = list(board)
    test[index] = symbol
    return _check_ttt(test) == symbol


def _bot_move(board: list[str]) -> Optional[int]:
    for symbol in ("o", "x"):
        for index in range(9):
            if not board[index] and _wins_if(board, index, symbol):
                return index
    if not board[4]:
        return 4
    for index in (0, 2, 6, 8):
        if not board[index]:
            return index
    for index in (1, 3, 5, 7):
        if not board[index]:
            return index
    return next((i for i, value in enumerate(board) if not value), None)


async def _finish_ttt(bot: Bot, game: dict[str, Any], result: str) -> None:
    game["status"] = "finished"
    game["result"] = result

    if game.get("bet") and game.get("bet_id"):
        bet_id = str(game["bet_id"])
        pot, commission, payout = _bet_pot(game)
        if result == "draw":
            if db.refund_bet(bet_id):
                game["bet_result"] = "refund"
        else:
            winner_id = int(game["x_id"] if result == "x" else game["o_id"])
            if db.finish_bet(bet_id, winner_id, payout):
                game["bet_result"] = payout
                await send_log(
                    bot,
                    "🎮 <b>СТАВКА СЫГРАНА</b>\n"
                    f"🏆 Победитель: <code>{winner_id}</code>\n"
                    f"💰 Выигрыш: {fmt_num(payout)} из {fmt_num(pot)}\n"
                    f"🧾 Комиссия: {fmt_num(commission)}\n"
                    f"🕒 {now_label()}",
                )

    await _edit_ttt(bot, game)


async def _send_ttt_board(
    message: Message,
    x_user: types.User,
    opponent: Optional[types.User] = None,
    bet: int = 0,
) -> dict[str, Any]:
    vs_bot = opponent is None
    game = _new_game(
        chat_id=message.chat.id,
        x_id=x_user.id,
        x_mention=mention_html(x_user),
        o_id=None if vs_bot else opponent.id,
        o_mention="🤖 <b>Бот</b>" if vs_bot else mention_html(opponent),
        vs_bot=vs_bot,
        bet=bet,
    )
    sent = await message.answer(
        _ttt_text(game),
        parse_mode="HTML",
        reply_markup=_ttt_keyboard(game),
    )
    game["message_id"] = sent.message_id
    GAMES[game["id"]] = game
    return game


async def _send_bet_invite(
    message: Message,
    x_user: types.User,
    opponent: types.User,
    bet: int,
) -> None:
    game = _new_game(
        chat_id=message.chat.id,
        x_id=x_user.id,
        x_mention=mention_html(x_user),
        o_id=opponent.id,
        o_mention=mention_html(opponent),
        vs_bot=False,
        bet=bet,
        status="waiting",
    )
    sent = await message.answer(
        _ttt_text(game),
        parse_mode="HTML",
        reply_markup=_ttt_keyboard(game),
    )
    game["message_id"] = sent.message_id
    GAMES[game["id"]] = game


@router.message(ChatAllowedFilter(), Command("ttt", "tictactoe", ignore_case=True))
async def cmd_ttt(message: Message) -> None:
    user = message.from_user
    if user is None:
        return

    parts = (message.text or "").split(maxsplit=1)
    bet = 0
    if len(parts) > 1:
        raw = parts[1].strip()
        if not raw.isdigit():
            await message.reply(
                "Ставка должна быть числом. Пример: <code>/ttt 50</code> реплаем на друга.",
                parse_mode="HTML",
            )
            return
        bet = int(raw)

    replied = message.reply_to_message
    target = replied.from_user if replied and replied.from_user else None

    if target is not None:
        if target.is_bot:
            await message.reply("С ботом играй без реплая: просто <code>/ttt</code>.", parse_mode="HTML")
            return
        if target.id == user.id:
            await message.reply("С собой играть неинтересно 🙂")
            return
        if bet:
            if bet < config.GAME_BET_MIN or bet > config.GAME_BET_MAX:
                await message.reply(
                    f"Ставка — от <b>{config.GAME_BET_MIN}</b> до "
                    f"<b>{config.GAME_BET_MAX}</b> коинов.",
                    parse_mode="HTML",
                )
                return
            balance = db.get_balance(user.id)
            if balance < bet:
                await message.reply(
                    f"Нужно <b>{fmt_num(bet)}</b> 🪙, у тебя <b>{fmt_num(balance)}</b>.",
                    parse_mode="HTML",
                )
                return
            await _send_bet_invite(message, user, target, bet)
            return
        await _send_ttt_board(message, user, target)
        return

    if bet:
        await message.reply(
            "Чтобы играть на коины, ответь на сообщение друга и напиши "
            "<code>/ttt 50</code>.",
            parse_mode="HTML",
        )
        return

    await _send_ttt_board(message, user)


@router.callback_query(F.data.startswith("ttt:accept:"))
async def cb_ttt_accept(callback: CallbackQuery) -> None:
    game = GAMES.get((callback.data or "").split(":", 2)[-1])
    if game is None:
        await callback.answer("Приглашение устарело.", show_alert=True)
        return
    if game["status"] != "waiting":
        await callback.answer("Это приглашение уже неактивно.", show_alert=True)
        return
    if callback.from_user.id != game["o_id"]:
        await callback.answer("Принять вызов может только соперник.", show_alert=True)
        return
    if time.time() - game["created_at"] > config.GAME_WAITING_MINUTES * 60:
        game["status"] = "expired"
        game["cancel_reason"] = "Приглашение истекло. Коины не списаны."
        await _edit_ttt(callback.bot, game)
        await callback.answer("Приглашение истекло.", show_alert=True)
        return

    ok, reason = db.create_bet(
        str(game["id"]),
        int(game["chat_id"]),
        int(game["x_id"]),
        int(game["o_id"]),
        int(game["bet"]),
    )
    if not ok:
        game["status"] = "cancelled"
        if reason == "o_balance":
            game["cancel_reason"] = "У соперника не хватает коинов."
        elif reason == "x_balance":
            game["cancel_reason"] = "У вызывающего не хватает коинов."
        else:
            game["cancel_reason"] = "Не удалось создать ставку."
        await _edit_ttt(callback.bot, game)
        await callback.answer("Недостаточно коинов для ставки.", show_alert=True)
        return

    game["bet_id"] = str(game["id"])
    game["status"] = "playing"
    game["turn"] = "x"
    await _edit_ttt(callback.bot, game)
    await callback.answer("✅ Дуэль началась! Ход ❌")


@router.callback_query(F.data.startswith("ttt:decline:"))
async def cb_ttt_decline(callback: CallbackQuery) -> None:
    game = GAMES.get((callback.data or "").split(":", 2)[-1])
    if game is None:
        await callback.answer("Приглашение устарело.", show_alert=True)
        return
    if callback.from_user.id not in (game["x_id"], game["o_id"]):
        await callback.answer("Это не твоя дуэль.", show_alert=True)
        return
    if game["status"] != "waiting":
        await callback.answer("Приглашение уже неактивно.", show_alert=True)
        return

    game["status"] = "cancelled"
    game["cancel_reason"] = (
        "Вызывающий отменил дуэль."
        if callback.from_user.id == game["x_id"]
        else "Соперник отказался от дуэли. Коины не списаны."
    )
    await _edit_ttt(callback.bot, game)
    await callback.answer("Дуэль отменена")


@router.callback_query(F.data.startswith("ttt:move:"))
async def cb_ttt_move(callback: CallbackQuery) -> None:
    data = callback.data or ""
    parts = data.split(":", 3)
    if len(parts) != 4:
        await callback.answer()
        return
    game_id = parts[2]
    try:
        index = int(parts[3])
    except ValueError:
        await callback.answer()
        return

    game = GAMES.get(game_id)
    if game is None:
        await callback.answer("Игра устарела. Начни новую: /ttt", show_alert=True)
        return
    if game["status"] != "playing":
        await callback.answer("Игра уже закончена.", show_alert=True)
        return

    user_id = callback.from_user.id
    if game["vs_bot"]:
        if user_id != game["x_id"]:
            await callback.answer("Это игра другого человека.", show_alert=True)
            return
        if game["turn"] != "x":
            await callback.answer("Сейчас ход бота.", show_alert=True)
            return
    else:
        if user_id not in (game["x_id"], game["o_id"]):
            await callback.answer("Ты не участник этой игры.", show_alert=True)
            return
        expected = game["x_id"] if game["turn"] == "x" else game["o_id"]
        if user_id != expected:
            await callback.answer("Сейчас не твой ход.", show_alert=True)
            return

    if index < 0 or index > 8 or game["board"][index]:
        await callback.answer("Клетка уже занята.", show_alert=True)
        return

    await callback.answer()
    symbol = game["turn"]
    game["board"][index] = symbol
    result = _check_ttt(game["board"])
    if result:
        await _finish_ttt(callback.bot, game, result)
        return

    game["turn"] = "o" if symbol == "x" else "x"

    if game["vs_bot"] and game["turn"] == "o":
        await asyncio.sleep(0.35)
        bot_index = _bot_move(game["board"])
        if bot_index is None:
            await _finish_ttt(callback.bot, game, "draw")
            return
        game["board"][bot_index] = "o"
        result = _check_ttt(game["board"])
        if result:
            await _finish_ttt(callback.bot, game, result)
            return
        game["turn"] = "x"

    await _edit_ttt(callback.bot, game)


@router.callback_query(F.data.startswith("ttt:restart:"))
async def cb_ttt_restart(callback: CallbackQuery) -> None:
    old = GAMES.get((callback.data or "").split(":", 2)[-1])
    if old is None:
        await callback.answer("Игра устарела.", show_alert=True)
        return
    if callback.from_user.id not in (
        old["x_id"],
        old["o_id"],
    ):
        await callback.answer("Это не твоя игра.", show_alert=True)
        return

    new = _new_game(
        chat_id=int(old["chat_id"]),
        x_id=int(old["x_id"]),
        x_mention=str(old["x_mention"]),
        o_id=old["o_id"],
        o_mention=str(old["o_mention"]),
        vs_bot=bool(old["vs_bot"]),
        bet=int(old.get("bet") or 0),
        status="waiting" if old.get("bet") else "playing",
    )
    new["message_id"] = old.get("message_id")
    GAMES.pop(str(old["id"]), None)
    GAMES[new["id"]] = new

    await _edit_ttt(callback.bot, new)
    if new["status"] == "waiting":
        await callback.answer("Новый вызов отправлен сопернику.")
    else:
        await callback.answer("Новая игра!")


@router.callback_query(F.data.startswith("ttt:close:"))
async def cb_ttt_close(callback: CallbackQuery) -> None:
    game = GAMES.get((callback.data or "").split(":", 2)[-1])
    if game is None:
        await callback.answer()
        return
    if callback.from_user.id not in (game["x_id"], game["o_id"]):
        await callback.answer("Это не твоя игра.", show_alert=True)
        return
    if game.get("bet_id") and game["status"] in ("playing", "waiting"):
        db.refund_bet(str(game["bet_id"]))
    GAMES.pop(str(game["id"]), None)
    try:
        await callback.message.delete()
    except Exception:
        pass
    await callback.answer("Игра закрыта")


# ============================================================
# Сапёр
# ============================================================

def _neighbors(index: int, size: int) -> list[int]:
    row, col = divmod(index, size)
    result: list[int] = []
    for dr in (-1, 0, 1):
        for dc in (-1, 0, 1):
            if dr == 0 and dc == 0:
                continue
            nr, nc = row + dr, col + dc
            if 0 <= nr < size and 0 <= nc < size:
                result.append(nr * size + nc)
    return result


def _mines_around(game: dict[str, Any], index: int) -> int:
    size = int(config.MINES_SIZE)
    return sum(1 for n in _neighbors(index, size) if n in game["mines"])


def _new_mines(chat_id: int, owner: types.User) -> dict[str, Any]:
    return {
        "id": _id(),
        "chat_id": chat_id,
        "owner_id": owner.id,
        "owner_mention": mention_html(owner),
        "mines": set(),
        "revealed": set(),
        "flags": set(),
        "flag_mode": False,
        "status": "playing",
        "message_id": None,
        "created_at": time.time(),
    }


def _mines_text(game: dict[str, Any]) -> str:
    size = int(config.MINES_SIZE)
    total_safe = size * size - int(config.MINES_COUNT)
    opened_safe = len([i for i in game["revealed"] if i not in game["mines"]])

    lines = [
        f"💣 <b>САПЁР {size}×{size}</b>",
        LINE,
        f"👤 {game['owner_mention']}",
        f"💥 Мин: <b>{config.MINES_COUNT}</b> · "
        f"открыто: <b>{opened_safe}/{total_safe}</b>",
        f"🖱 Режим: <b>{'🚩 флажки' if game['flag_mode'] else 'открывать'}</b>",
    ]

    if game["status"] == "won":
        lines.append("\n🏆 <b>Победа!</b> Все безопасные клетки открыты.")
    elif game["status"] == "lost":
        lines.append("\n💥 <b>Бум!</b> Ты попал на мину.")
    else:
        lines.append("\nНажми на клетку. Флажки помогают помечать мины.")

    return "\n".join(lines)


def _mines_keyboard(game: dict[str, Any]) -> InlineKeyboardMarkup:
    size = int(config.MINES_SIZE)
    rows: list[list[InlineKeyboardButton]] = []

    for row in range(size):
        cells: list[InlineKeyboardButton] = []
        for col in range(size):
            index = row * size + col
            if game["status"] == "lost" and index in game["mines"]:
                label = "💣"
            elif index in game["revealed"]:
                if index in game["mines"]:
                    label = "💣"
                else:
                    number = _mines_around(game, index)
                    label = "·" if number == 0 else str(number)
            elif index in game["flags"]:
                label = "🚩"
            else:
                label = "▫️"
            cells.append(
                InlineKeyboardButton(
                    text=label,
                    callback_data=f"mine:open:{game['id']}:{index}",
                )
            )
        rows.append(cells)

    if game["status"] == "playing":
        rows.append(
            [
                InlineKeyboardButton(
                    text="🚩 Флажки: вкл" if game["flag_mode"] else "🚩 Флажки: выкл",
                    callback_data=f"mine:flags:{game['id']}",
                ),
                InlineKeyboardButton(
                    text="🔄 Заново",
                    callback_data=f"mine:restart:{game['id']}",
                ),
            ]
        )
    else:
        rows.append(
            [
                InlineKeyboardButton(
                    text="🔄 Заново",
                    callback_data=f"mine:restart:{game['id']}",
                ),
                InlineKeyboardButton(
                    text="✖️ Закрыть",
                    callback_data=f"mine:close:{game['id']}",
                ),
            ]
        )
    return InlineKeyboardMarkup(inline_keyboard=rows)


async def _edit_mines(bot: Bot, game: dict[str, Any]) -> None:
    if not game.get("message_id"):
        return
    try:
        await bot.edit_message_text(
            chat_id=int(game["chat_id"]),
            message_id=int(game["message_id"]),
            text=_mines_text(game),
            parse_mode="HTML",
            reply_markup=_mines_keyboard(game),
        )
    except Exception as exc:
        log.debug("Не удалось обновить сапёр %s: %s", game.get("id"), exc)


async def _send_mines(message: Message, owner: types.User) -> None:
    game = _new_mines(message.chat.id, owner)
    sent = await message.answer(
        _mines_text(game),
        parse_mode="HTML",
        reply_markup=_mines_keyboard(game),
    )
    game["message_id"] = sent.message_id
    MINES[game["id"]] = game


def _generate_mines(game: dict[str, Any], first_index: int) -> None:
    size = int(config.MINES_SIZE)
    count = int(config.MINES_COUNT)
    safe_zone = {first_index, *_neighbors(first_index, size)}
    candidates = [i for i in range(size * size) if i not in safe_zone]
    if len(candidates) < count:
        candidates = [i for i in range(size * size) if i != first_index]
    game["mines"] = set(random.sample(candidates, count))


def _reveal_safe(game: dict[str, Any], start: int) -> None:
    size = int(config.MINES_SIZE)
    stack = [start]
    while stack:
        index = stack.pop()
        if index in game["revealed"] or index in game["flags"] or index in game["mines"]:
            continue
        game["revealed"].add(index)
        if _mines_around(game, index) == 0:
            stack.extend(_neighbors(index, size))


@router.message(ChatAllowedFilter(), Command("mines", "saper", ignore_case=True))
async def cmd_mines(message: Message) -> None:
    user = message.from_user
    if user is None:
        return
    await _send_mines(message, user)


@router.callback_query(F.data.startswith("mine:"))
async def cb_mines(callback: CallbackQuery) -> None:
    data = callback.data or ""
    parts = data.split(":")
    if len(parts) < 3:
        await callback.answer()
        return
    action = parts[1]
    game = MINES.get(parts[2])
    if game is None:
        await callback.answer("Игра устарела. Начни новую: /mines", show_alert=True)
        return
    if callback.from_user.id != game["owner_id"]:
        await callback.answer("Это не твоя игра.", show_alert=True)
        return

    if action == "flags":
        if game["status"] != "playing":
            await callback.answer("Игра уже закончена.", show_alert=True)
            return
        game["flag_mode"] = not game["flag_mode"]
        await _edit_mines(callback.bot, game)
        await callback.answer("Режим флажков включён" if game["flag_mode"] else "Режим открытия")
        return

    if action == "restart":
        new_game = _new_mines(int(game["chat_id"]), callback.from_user)
        new_game["message_id"] = game.get("message_id")
        MINES.pop(str(game["id"]), None)
        MINES[new_game["id"]] = new_game
        await _edit_mines(callback.bot, new_game)
        await callback.answer("Новая игра!")
        return

    if action == "close":
        MINES.pop(str(game["id"]), None)
        try:
            await callback.message.delete()
        except Exception:
            pass
        await callback.answer("Игра закрыта")
        return

    if action != "open" or len(parts) < 4:
        await callback.answer()
        return

    try:
        index = int(parts[3])
    except ValueError:
        await callback.answer()
        return

    if game["status"] != "playing":
        await callback.answer("Игра уже закончена.", show_alert=True)
        return
    if index < 0 or index >= int(config.MINES_SIZE) ** 2:
        await callback.answer()
        return

    if game["flag_mode"]:
        if index in game["revealed"]:
            await callback.answer("Клетка уже открыта.", show_alert=True)
            return
        if index in game["flags"]:
            game["flags"].remove(index)
        else:
            game["flags"].add(index)
        await _edit_mines(callback.bot, game)
        await callback.answer()
        return

    if index in game["flags"]:
        await callback.answer("Сначала сними флажок с этой клетки.", show_alert=True)
        return
    if index in game["revealed"]:
        await callback.answer()
        return

    if not game["mines"]:
        _generate_mines(game, index)

    if index in game["mines"]:
        game["status"] = "lost"
        game["revealed"].add(index)
        await _edit_mines(callback.bot, game)
        await callback.answer("💥 Бум! Попробуй ещё раз.", show_alert=True)
        return

    _reveal_safe(game, index)
    total_safe = int(config.MINES_SIZE) ** 2 - int(config.MINES_COUNT)
    if len([i for i in game["revealed"] if i not in game["mines"]]) >= total_safe:
        game["status"] = "won"
        await _edit_mines(callback.bot, game)
        await callback.answer("🏆 Победа! Все безопасные клетки открыты.")
        return

    await _edit_mines(callback.bot, game)
    await callback.answer()


# ============================================================
# Монетка и кости
# ============================================================

def _fun_text(kind: str) -> str:
    if kind == "coin":
        result = random.choice(["🦅 <b>Орёл</b>", "🪙 <b>Решка</b>"])
        return block("МОНЕТКА", f"Подбрасываю...\n\n{result}!")
    value = random.randint(1, 6)
    return block(
        "КОСТИ",
        f"Бросаю кубик...\n\n{DICE_SYMBOLS[value - 1]} <b>{value}</b>!",
    )


def _fun_keyboard(kind: str) -> InlineKeyboardMarkup:
    other = "dice" if kind == "coin" else "coin"
    other_label = "🎲 Кости" if other == "dice" else "🪙 Монетка"
    return InlineKeyboardMarkup(
        inline_keyboard=[
            [
                InlineKeyboardButton(
                    text="🔄 Ещё раз",
                    callback_data=f"fun:{kind}",
                ),
                InlineKeyboardButton(
                    text=other_label,
                    callback_data=f"fun:{other}",
                ),
            ],
            [
                InlineKeyboardButton(
                    text="🎮 Все игры",
                    callback_data="fun:menu",
                )
            ],
        ]
    )


async def _send_fun(message: Message, kind: str) -> None:
    await message.answer(
        _fun_text(kind),
        parse_mode="HTML",
        reply_markup=_fun_keyboard(kind),
    )


@router.message(ChatAllowedFilter(), Command("coin", ignore_case=True))
async def cmd_coin(message: Message) -> None:
    await _send_fun(message, "coin")


@router.message(ChatAllowedFilter(), Command("dice", ignore_case=True))
async def cmd_dice(message: Message) -> None:
    await _send_fun(message, "dice")


@router.callback_query(F.data.startswith("fun:"))
async def cb_fun(callback: CallbackQuery) -> None:
    if not isinstance(callback.message, Message):
        await callback.answer("Сообщение устарело. Открой /games.", show_alert=True)
        return
    action = (callback.data or "").split(":", 1)[-1]
    if action == "menu":
        await callback.message.edit_text(
            _games_text(),
            parse_mode="HTML",
            reply_markup=_games_keyboard(),
        )
        await callback.answer()
        return
    if action not in ("coin", "dice"):
        await callback.answer()
        return
    await callback.message.edit_text(
        _fun_text(action),
        parse_mode="HTML",
        reply_markup=_fun_keyboard(action),
    )
    await callback.answer()


# ============================================================
# Меню игр
# ============================================================

def _games_text() -> str:
    return block(
        "ИГРОВАЯ ЗОНА",
        "🎮 <b>Крестики-нолики</b>\n"
        "   с ботом или с другом на кнопках\n\n"
        "💰 <b>Дуэль на коины</b>\n"
        f"   ставка от {config.GAME_BET_MIN} до {config.GAME_BET_MAX} 🪙\n\n"
        "💣 <b>Сапёр 5×5</b>\n"
        "   пять мин и режим флажков\n\n"
        "🪙 <b>Монетка</b> · 🎲 <b>Кости</b>\n"
        "   быстрые игры на удачу\n\n"
        "Выбирай кнопку ниже 👇",
    )


def _games_keyboard() -> InlineKeyboardMarkup:
    return InlineKeyboardMarkup(
        inline_keyboard=[
            [
                InlineKeyboardButton(
                    text="❌ Крестики с ботом",
                    callback_data="games:ttt_bot",
                ),
                InlineKeyboardButton(
                    text="👥 С другом",
                    callback_data="games:ttt_friend",
                ),
            ],
            [
                InlineKeyboardButton(
                    text="💰 Дуэль на коины",
                    callback_data="games:ttt_bet",
                )
            ],
            [
                InlineKeyboardButton(
                    text="💣 Сапёр 5×5",
                    callback_data="games:mines",
                )
            ],
            [
                InlineKeyboardButton(
                    text="🪙 Монетка",
                    callback_data="games:coin",
                ),
                InlineKeyboardButton(
                    text="🎲 Кости",
                    callback_data="games:dice",
                ),
            ],
            [
                InlineKeyboardButton(
                    text="✖️ Закрыть",
                    callback_data="games:close",
                )
            ],
        ]
    )


@router.message(ChatAllowedFilter(), Command("games", "game", ignore_case=True))
async def cmd_games(message: Message) -> None:
    await message.answer(
        _games_text(),
        parse_mode="HTML",
        reply_markup=_games_keyboard(),
    )


@router.callback_query(F.data.startswith("games:"))
async def cb_games(callback: CallbackQuery) -> None:
    action = (callback.data or "").split(":", 1)[-1]
    message = callback.message
    if not isinstance(message, Message):
        await callback.answer("Сообщение устарело. Открой /games.", show_alert=True)
        return
    if not _allowed_chat(message.chat.id):
        await callback.answer("Игры здесь недоступны.", show_alert=True)
        return

    if action == "ttt_bot":
        await _send_ttt_board(message, callback.from_user)
        await callback.answer("Игра началась! Ты — ❌")
    elif action == "ttt_friend":
        await callback.answer(
            "Ответь на сообщение друга и напиши /ttt",
            show_alert=True,
        )
    elif action == "ttt_bet":
        await callback.answer(
            f"Ответь на сообщение друга и напиши /ttt {config.GAME_BET_MIN}",
            show_alert=True,
        )
    elif action == "mines":
        await _send_mines(message, callback.from_user)
        await callback.answer("Сапёр начался!")
    elif action in ("coin", "dice"):
        await message.edit_text(
            _fun_text(action),
            parse_mode="HTML",
            reply_markup=_fun_keyboard(action),
        )
        await callback.answer()
    elif action == "close":
        try:
            await message.delete()
        except Exception:
            pass
        await callback.answer("Закрыто")
    else:
        await callback.answer()


# ============================================================
# Очистка и возврат ставок
# ============================================================

def refund_active_bets() -> int:
    """Возвращает все незакрытые ставки (например, после рестарта)."""
    count = 0
    for bet in db.get_active_bets():
        if db.refund_bet(str(bet["id"])):
            count += 1
    return count


async def cleanup_loop(bot: Bot) -> None:
    """Убирает брошенные игры и возвращает ставки."""
    while True:
        try:
            now = time.time()
            idle_seconds = int(config.GAME_IDLE_MINUTES) * 60
            waiting_seconds = int(config.GAME_WAITING_MINUTES) * 60

            for game_id, game in list(GAMES.items()):
                age = now - float(game.get("created_at") or now)
                if game["status"] == "waiting" and age > waiting_seconds:
                    game["status"] = "expired"
                    game["cancel_reason"] = "Приглашение истекло. Коины не списаны."
                    await _edit_ttt(bot, game)
                    GAMES.pop(game_id, None)
                elif game["status"] == "playing" and age > idle_seconds:
                    if game.get("bet_id"):
                        db.refund_bet(str(game["bet_id"]))
                    game["status"] = "expired"
                    game["cancel_reason"] = "Игра истекла. Ставки возвращены."
                    await _edit_ttt(bot, game)
                    GAMES.pop(game_id, None)
                elif game["status"] in ("finished", "cancelled", "expired") and age > idle_seconds:
                    GAMES.pop(game_id, None)

            for game_id, game in list(MINES.items()):
                age = now - float(game.get("created_at") or now)
                if age > idle_seconds:
                    MINES.pop(game_id, None)

            for bet in db.get_stale_bets(int(now) - idle_seconds):
                db.refund_bet(str(bet["id"]))
        except asyncio.CancelledError:
            raise
        except Exception:
            log.exception("Ошибка в очистке игр")
        await asyncio.sleep(60)
