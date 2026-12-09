import asyncio
import itertools
import os
import sqlite3
import tempfile
import unittest
from datetime import datetime, timedelta
from pathlib import Path
from unittest.mock import patch

from aiogram.client.session.base import BaseSession
from aiogram.exceptions import TelegramBadRequest
from aiogram.methods import (
    AnswerCallbackQuery, DeleteMessage, EditMessageText, GetChatMember, GetMe, GetUpdates,
    RestrictChatMember, SendMessage, SetMyCommands,
)
from aiogram.types import ChatMemberMember, Message, Update

import clock
import config
import db
import economy
import games
import main
import personality
import progression as progress

CHAT = -100123
ADMIN = 10
PLAYER = 20
OTHER = 30
BOT_ID = 123456


class LocalTelegram(BaseSession):
    def __init__(self):
        super().__init__()
        self.calls = []
        self.messages = itertools.count(1000)
        self.polled = asyncio.Event()
        self.closed = False
        self.fail_next_send = False
        self.identity = {"id": BOT_ID, "is_bot": True, "first_name": "Папа", "username": "setup_test_bot"}

    async def close(self):
        self.closed = True

    async def stream_content(self, *args, **kwargs):
        raise AssertionError("Unexpected media download")
        yield b""

    async def make_request(self, bot, method, timeout=None):
        self.calls.append(method)
        if isinstance(method, GetMe):
            model = method.__returning__
            flags = {name: False for name, field in model.model_fields.items()
                     if field.is_required() and field.annotation is bool}
            return model.model_validate(self.identity | flags)
        if isinstance(method, GetUpdates):
            self.polled.set()
            await asyncio.Event().wait()
        if isinstance(method, SendMessage):
            if self.fail_next_send:
                self.fail_next_send = False
                raise TelegramBadRequest(method=method, message="test delivery failure")
            return Message.model_validate({
                "message_id": next(self.messages), "date": 1, "from": self.identity,
                "chat": chat(method.chat_id), "text": method.text,
            }, context={"bot": bot})
        if isinstance(method, GetChatMember):
            return ChatMemberMember(status="member", user=person(method.user_id))
        if isinstance(method, (AnswerCallbackQuery, DeleteMessage, EditMessageText,
                               RestrictChatMember, SetMyCommands)):
            return True
        raise AssertionError(type(method))


def person(user):
    return {"id": user, "is_bot": False, "first_name": "<Тест>", "username": f"user{user}"}


def chat(chat_id):
    return {"id": chat_id, "type": "supergroup", "title": "Test group"} if chat_id < 0 else {
        "id": chat_id, "type": "private", "first_name": "Test player",
    }


class TelegramTests(unittest.IsolatedAsyncioTestCase):
    async def test_polling_navigation_games_moderation_and_admin(self):
        api = LocalTelegram()
        update_id = itertools.count(1)
        message_id = itertools.count(1)
        app = {}
        original_path = db.DB_PATH
        self.addCleanup(setattr, db, "DB_PATH", original_path)
        self.addCleanup(games.GAMES.clear)
        self.addCleanup(games.MINES.clear)
        self.addCleanup(personality._COOLDOWN.clear)
        directory = tempfile.TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        db_path = str(Path(directory.name) / "integration.db")
        dispatcher_factory = main.build_dispatcher

        def build(bot):
            app["bot"] = bot
            app["dispatcher"] = dispatcher_factory(bot)
            return app["dispatcher"]

        async def message(text, user=PLAYER, chat_id=CHAT, reply_to=None):
            data = {"message_id": next(message_id), "date": 1, "chat": chat(chat_id),
                    "from": person(user), "text": text}
            if reply_to is not None:
                data["reply_to_message"] = {
                    "message_id": next(message_id), "date": 1, "chat": chat(chat_id),
                    "from": reply_to, "text": "Реплика",
                }
            update = Update.model_validate({"update_id": next(update_id), "message": data})
            return await app["dispatcher"].feed_update(app["bot"], update)

        async def press(data, user=PLAYER, chat_id=CHAT, board_id=1000):
            sequence = next(update_id)
            update = Update.model_validate({"update_id": sequence, "callback_query": {
                "id": str(sequence), "from": person(user), "chat_instance": "test", "data": data,
                "message": {"message_id": board_id, "date": 1, "chat": chat(chat_id),
                            "from": api.identity, "text": "Бот"},
            }})
            return await app["dispatcher"].feed_update(app["bot"], update)

        def last(method_type):
            return next(call for call in reversed(api.calls) if isinstance(call, method_type))

        def buttons(method):
            return {button.callback_data for row in method.reply_markup.inline_keyboard for button in row}

        environment = {"BOT_DB_PATH": db_path, "TELEGRAM_BOT_TOKEN": f"{BOT_ID}:fixture"}
        with (patch.dict(os.environ, environment), patch.object(config, "ADMIN_IDS", {ADMIN}),
              patch.object(config, "CHAT_IDS", [CHAT]), patch.object(config, "ANTIFLOOD_ENABLED", False),
              patch.object(config, "LOG_CHANNEL_ID", 0), patch.object(main, "AiohttpSession", return_value=api),
              patch.object(main, "read_proxy", return_value=None), patch.object(main, "setup_logging"),
              patch.object(main, "build_dispatcher", side_effect=build)):
            task = asyncio.create_task(main.main())
            try:
                await asyncio.wait_for(api.polled.wait(), 5)
                await message("/start")
                main_menu = last(SendMessage)
                self.assertIn("&lt;Тест&gt;", main_menu.text)
                self.assertIn(f"hub:{PLAYER}:quests:", buttons(main_menu))
                self.assertNotIn(f"hub:{PLAYER}:history:", buttons(main_menu))
                calls = len(api.calls)
                await message("/start", chat_id=CHAT - 1)
                self.assertEqual(len(api.calls), calls)
                with patch("progression.daily_board", side_effect=sqlite3.OperationalError("fixture")):
                    with self.assertLogs("papa-bot", level="ERROR"):
                        await message("/quests")
                    self.assertIn("Что-то пошло не так", last(SendMessage).text)
                    self.assertNotIn("fixture", last(SendMessage).text)

                await press(f"hub:{PLAYER}:quests:", user=OTHER)
                self.assertIn("чужая", last(AnswerCallbackQuery).text)
                await press(f"hub:{PLAYER}:quests:")
                self.assertIn("следующая доска", last(EditMessageText).text)
                await press(f"hub:{PLAYER}:daily:")
                await message("/daily")
                self.assertIn("уже получал", last(SendMessage).text)
                self.assertEqual(db.get_balance(PLAYER), config.DAILY_AMOUNT)
                await press("quests:claim:20")
                self.assertIn("обновилась", last(AnswerCallbackQuery).text)

                await press(f"hub:{PLAYER}:game:ttt")
                game = next(iter(games.GAMES.values()))
                code = f'ttt:move:{game["id"]}:0'
                await press(code, board_id=game["message_id"] + 1)
                self.assertEqual(game["board"][0], "")
                await asyncio.gather(press(code, board_id=game["message_id"]),
                                     press(code, board_id=game["message_id"]))
                self.assertEqual(game["board"][0], "x")
                self.assertEqual(game["board"].count("x"), 1)
                await message("/coin")
                self.assertIn(f"fun:{PLAYER}:coin", buttons(last(SendMessage)))
                await press(f"fun:{PLAYER}:dice", user=OTHER)
                self.assertIn("свою игру", last(AnswerCallbackQuery).text)

                await message("/mines")
                mine_board = next(iter(games.MINES.values()))
                async def open_cell(index):
                    await press(f'mine:open:{mine_board["id"]}:{index}', board_id=mine_board["message_id"])
                await open_cell(0)
                self.assertNotIn(0, mine_board["mines"])
                for index in range(config.MINES_SIZE ** 2):
                    if index not in mine_board["mines"] and index not in mine_board["revealed"]:
                        await open_cell(index)
                self.assertEqual(mine_board["status"], "won")
                self.assertEqual(progress.profile(PLAYER)["wins"], 1)

                week = progress.week_key(clock.now_local())
                await press(f"hub:{PLAYER}:puzzle:{week}.{progress.weekly_puzzle(week)[2]}")
                self.assertEqual(progress.inventory(PLAYER), {"seal"})
                await press(f"hub:{PLAYER}:shop:compass")
                self.assertIn("Подтверд", last(EditMessageText).reply_markup.inline_keyboard[0][0].text)
                await press(f"hub:{PLAYER}:buy:compass")
                await press(f"hub:{PLAYER}:buy:compass")
                self.assertEqual(db.get_balance(PLAYER), config.DAILY_AMOUNT + 35 - 80)
                await press(f"hub:{PLAYER}:equip:compass")
                await press(f"hub:{PLAYER}:tone:roast")
                self.assertEqual(progress.settings(PLAYER), ("roast", "compass"))

                calls = len(api.calls)
                await message("Бля, у меня ничего не получается")
                self.assertEqual(len(api.calls), calls)
                await message("Ты дурак", reply_to=api.identity)
                self.assertIn(last(SendMessage).text, personality._REPLIES["roast"])
                calls = len(api.calls)
                await message("Ты дурак", reply_to=api.identity)
                self.assertEqual(len(api.calls), calls)

                await message("/admin", user=PLAYER, chat_id=PLAYER)
                self.assertIn("Нет доступа", last(SendMessage).text)
                await press("admin:give", user=ADMIN, chat_id=CHAT)
                self.assertIn("устарело", last(AnswerCallbackQuery).text)
                await message("/admin", user=ADMIN, chat_id=ADMIN)
                await press("admin:give", user=ADMIN, chat_id=ADMIN)
                await message(f"{PLAYER} 40", user=ADMIN, chat_id=ADMIN)
                confirm = next(code for code in buttons(last(SendMessage)) if ":confirm:" in code)
                await asyncio.gather(press(confirm, user=ADMIN, chat_id=ADMIN),
                                     press(confirm, user=ADMIN, chat_id=ADMIN))
                self.assertEqual(db.get_balance(PLAYER), config.DAILY_AMOUNT + 35 - 80 + 40)
                await message("/mute 20 2", user=OTHER)
                self.assertFalse(any(isinstance(call, RestrictChatMember) for call in api.calls))
                await message("/mute 20 2", user=ADMIN)
                self.assertEqual(last(RestrictChatMember).user_id, PLAYER)
                await press("admin:flag:quests:0", user=ADMIN, chat_id=ADMIN)
                await press("admin:flag:quests:0", user=ADMIN, chat_id=ADMIN)
                self.assertFalse(progress.enabled("quests"))
                await press("admin:flag:quests:1", user=ADMIN, chat_id=ADMIN)
                self.assertTrue(progress.enabled("quests"))

                # If the API fails before DeepSeek is contacted, the debit is reversed.
                db.add_coins(PLAYER, 150, "fixture")
                current = db.get_balance(PLAYER)
                with patch.dict(os.environ, {"DEEPSEEK_API_KEY": "fixture"}), patch("ai._call_deepseek") as provider:
                    api.fail_next_send = True
                    await message("/ask тест")
                    provider.assert_not_called()
                    self.assertEqual(db.get_balance(PLAYER), current)

                await message("/daily", user=OTHER, chat_id=OTHER)
                await message("/ttt 10", reply_to=person(OTHER))
                duel = next(game for game in games.GAMES.values() if game["o_id"] == OTHER)
                accept = f'ttt:accept:{duel["id"]}'
                await press(accept, user=PLAYER, board_id=duel["message_id"])
                self.assertEqual(duel["status"], "waiting")
                await press(accept, user=OTHER, board_id=duel["message_id"])
                self.assertEqual(db.get_balance(OTHER), config.DAILY_AMOUNT - 10)
                for index, player in ((0, PLAYER), (3, OTHER), (1, PLAYER), (4, OTHER), (2, PLAYER)):
                    await press(f'ttt:move:{duel["id"]}:{index}', user=player, board_id=duel["message_id"])
                self.assertEqual(duel["status"], "finished")
                self.assertEqual(db.get_bet(duel["id"])["winner_id"], PLAYER)
                self.assertEqual(db.get_balance(OTHER), config.DAILY_AMOUNT - 10)

                await message("/whisp @user30 секрет")
                stored = db.conn().execute("SELECT id, message_id FROM whispers").fetchone()
                self.assertNotIn("секрет", last(SendMessage).text)
                await press(f'whisper:open:{stored["id"]}', user=PLAYER, board_id=stored["message_id"])
                self.assertIn("не для тебя", last(AnswerCallbackQuery).text)
                await press(f'whisper:open:{stored["id"]}', user=OTHER, board_id=stored["message_id"])
                self.assertIn("секрет", last(AnswerCallbackQuery).text)

                now = datetime(2026, 1, 3, 12, tzinfo=clock.now_local().tzinfo)
                yesterday = (now.date() - timedelta(days=1)).isoformat()
                db.increment_activity(CHAT, PLAYER, yesterday)
                current = db.get_balance(PLAYER)
                await economy.distribute_top(app["bot"], now)
                await economy.distribute_top(app["bot"], now)
                self.assertEqual(db.get_balance(PLAYER), current + config.TOP_REWARDS[0])

                with patch.object(config, "ANTIFLOOD_ENABLED", True):
                    for index in range(config.ANTIFLOOD_LIMIT):
                        await message(f"Антифлуд · тест {index}", user=OTHER)
                    self.assertEqual(last(RestrictChatMember).user_id, OTHER)

                self.assertTrue(any(isinstance(call, SetMyCommands) for call in api.calls))
                await asyncio.wait_for(app["dispatcher"].stop_polling(), 5)
                await asyncio.wait_for(task, 5)
            finally:
                if not task.done():
                    task.cancel()
                    await asyncio.gather(task, return_exceptions=True)

        self.assertTrue(api.closed)
        with sqlite3.connect(db_path) as connection:
            rows = connection.execute(
                "SELECT reason, COUNT(*) FROM transactions GROUP BY reason",
            ).fetchall()
            self.assertIn(("daily", 2), rows)
            self.assertIn(("collection", 1), rows)
            self.assertIn(("admin_give_dm", 1), rows)
