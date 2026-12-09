import sqlite3
import subprocess
import sys
import tempfile
import unittest
from datetime import datetime, timedelta
from pathlib import Path
from unittest.mock import patch
from zoneinfo import ZoneInfo

import clock
import db
import personality
import progression as progress

ZONE = ZoneInfo("Europe/Moscow")
DAY = datetime(2026, 12, 9, 23, 59, tzinfo=ZONE)


class ProgressionTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.path = Path(self.temp.name) / "test.db"
        self.original_path = db.DB_PATH
        db.init(self.path)
        self.addCleanup(self.temp.cleanup)
        self.addCleanup(setattr, db, "DB_PATH", self.original_path)
        self.addCleanup(db.close)

    def test_calendar_rotation_and_restart(self):
        boards = [progress.daily_board(7, DAY + timedelta(days=shift)) for shift in range(4)]
        self.assertEqual(len({quest.kind for board in boards for quest, _, _ in board}), 16)
        self.assertEqual(clock.next_midnight(DAY).hour, 0)
        db.close()
        db.init(self.path)
        self.assertEqual(progress.daily_board(7, DAY), boards[0])
        self.assertIsNone(progress.claim(7, clock.day_key(DAY), DAY + timedelta(minutes=2)))

    def test_claim_transaction_and_legacy_claim(self):
        user = next(user for user in range(1, 21)
                    if any(quest.kind == "coin" for quest, _, _ in progress.daily_board(user, DAY)))
        day = clock.day_key(DAY)
        progress.record(user, "coin", "fixture", day)
        quest = next(q for q, _, _ in progress.daily_board(user, DAY) if q.kind == "coin")
        self.assertEqual(progress.claim(user, day, DAY), quest.reward)
        self.assertEqual(progress.claim(user, day, DAY), 0)
        self.assertEqual(db.get_balance(user), quest.reward)
        self.assertEqual(progress.profile(user)["xp"], 15)

        other = next(candidate for candidate in range(user + 1, user + 30)
                     if any(quest.kind == "coin" for quest, _, _ in progress.daily_board(candidate, DAY)))
        progress.record(other, "coin", "legacy", day)
        self.assertTrue(db.claim_quest(-100, other, day, "coin", 13))
        self.assertEqual(progress.claim(other, day, DAY), 0)
        self.assertEqual(db.get_balance(other), 13)

    def test_claim_from_two_database_connections(self):
        day = clock.day_key(DAY)
        user = next(user for user in range(1, 21)
                    if any(quest.kind == "coin" for quest, _, _ in progress.daily_board(user, DAY)))
        progress.record(user, "coin", "fixture", day)
        worker = (
            "from datetime import datetime; import sys, db, progression; "
            "db.init(sys.argv[1]); now = datetime.fromisoformat(sys.argv[3]); "
            "sys.stdin.read(1); print(progression.claim(int(sys.argv[2]), now.date().isoformat(), now))"
        )
        workers = [subprocess.Popen(
            [sys.executable, "-c", worker, str(self.path), str(user), DAY.isoformat()],
            stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True,
        ) for _ in range(2)]
        try:
            for process in workers:
                process.stdin.write("x")
                process.stdin.flush()
            amounts = []
            for process in workers:
                output, error = process.communicate(timeout=10)
                self.assertEqual(process.returncode, 0, error)
                amounts.append(int(output))
            self.assertEqual(sorted(amounts), [0, 8])
            self.assertEqual(db.get_balance(user), 8)
        finally:
            for process in workers:
                if process.poll() is None:
                    process.kill()
                    process.communicate()

    def test_claim_rolls_back_when_ledger_write_fails(self):
        day = clock.day_key(DAY)
        user = next(user for user in range(1, 21)
                    if any(quest.kind == "coin" for quest, _, _ in progress.daily_board(user, DAY)))
        progress.record(user, "coin", "fixture", day)
        with db.conn() as connection:
            connection.executescript("""
                CREATE TRIGGER break_ledger BEFORE INSERT ON transactions
                BEGIN SELECT RAISE(ABORT, 'fixture failure'); END;
            """)
        with self.assertRaises(sqlite3.IntegrityError):
            progress.claim(user, day, DAY)
        self.assertEqual(db.get_balance(user), 0)
        self.assertFalse(any(claimed for _, _, claimed in progress.daily_board(user, DAY)))
        with db.conn() as connection:
            connection.execute("DROP TRIGGER break_ledger")
        self.assertEqual(progress.claim(user, day, DAY), 8)

    def test_progress_sources_and_idempotent_games(self):
        day = clock.day_key(DAY)
        with patch.object(clock, "now_local", return_value=DAY):
            progress.record_game("party", "ttt", [77, 78], 78)
            progress.record_game("party", "ttt", [77, 78], 78)
        self.assertEqual(progress.profile(77)["games"], 1)
        self.assertEqual(progress.profile(78)["wins"], 1)
        self.assertIn("Первая победа", progress.profile(78)["badges"])
        board = progress.daily_board(77, DAY)
        db.close()
        db.init(self.path)
        self.assertEqual(progress.daily_board(77, DAY), board)
        self.assertEqual(progress.profile(78)["xp"], 8)
        leaders, position = progress.leaderboard("xp", -100, DAY, 78)
        self.assertEqual(leaders[0]["score"], 8)
        self.assertEqual(position, 1)
        self.assertEqual(clock.day_key(DAY), day)

    def test_puzzle_week_and_collection(self):
        week = progress.week_key(DAY)
        correct = progress.weekly_puzzle(week)[2]
        self.assertEqual(progress.try_puzzle(9, week, correct, DAY), "solved")
        self.assertEqual(progress.try_puzzle(9, week, correct, DAY), "played")
        self.assertEqual(db.get_balance(9), 35)
        self.assertEqual(progress.try_puzzle(10, week, (correct + 1) % 4, DAY), "incorrect")
        self.assertEqual(progress.try_puzzle(10, week, correct, DAY), "played")
        self.assertEqual(progress.try_puzzle(9, week, correct, DAY + timedelta(days=7)), "closed")
        self.assertTrue(progress.equip(9, "seal"))
        self.assertFalse(progress.equip(10, "seal"))
        self.assertEqual(progress.buy(9, "compass"), "balance")
        db.add_coins(9, 100, "fixture")
        self.assertEqual(progress.buy(9, "compass"), "bought")
        self.assertEqual(progress.buy(9, "compass"), "owned")
        self.assertEqual(db.get_balance(9), 55)

    def test_disabled_mechanics_preserve_existing_progress(self):
        day = clock.day_key(DAY)
        board = progress.daily_board(9, DAY)
        progress.set_enabled("quests", False)
        self.assertIsNone(progress.claim(9, day, DAY))
        progress.set_enabled("quests", True)
        self.assertEqual(progress.daily_board(9, DAY), board)
        progress.set_enabled("event", False)
        week = progress.week_key(DAY)
        self.assertEqual(progress.try_puzzle(9, week, progress.weekly_puzzle(week)[2], DAY), "closed")

    def test_ranking_position_privacy_and_activity_guard(self):
        for user in range(1, 13):
            db.add_coins(user, 100 - user, "fixture")
        leaders, position = progress.leaderboard("coins", -100, DAY, 12)
        self.assertEqual(len(leaders), 10)
        self.assertEqual(position, 12)
        progress.set_leaderboard_visible(1, False)
        leaders, position = progress.leaderboard("coins", -100, DAY, 12)
        self.assertEqual(leaders[0]["user_id"], 2)
        self.assertEqual(position, 11)
        day = clock.day_key(DAY)
        self.assertTrue(db.count_message(-100, 12, day, 100, b"one"))
        self.assertFalse(db.count_message(-100, 12, day, 101, b"two"))
        self.assertFalse(db.count_message(-100, 12, day, 116, b"one"))
        self.assertTrue(db.count_message(-100, 12, day, 116, b"two"))
        self.assertEqual(db.get_activity_count(-100, 12, day), 2)
        leaders, position = progress.leaderboard("week", -100, DAY, 12)
        self.assertEqual(leaders[0]["score"], 2)
        self.assertEqual(position, 1)

    def test_bet_settlement_and_refund(self):
        for user in (10, 11):
            db.add_coins(user, 100, "fixture")
        self.assertTrue(db.create_bet("first", -100, 10, 11, 50)[0])
        self.assertEqual(db.create_bet("first", -100, 10, 11, 50), (False, "duplicate"))
        self.assertFalse(db.finish_bet("first", 12, 90))
        self.assertFalse(db.finish_bet("first", 10, 101))
        self.assertTrue(db.finish_bet("first", 10, 90))
        self.assertFalse(db.refund_bet("first"))
        self.assertFalse(db.finish_bet("first", 10, 90))
        self.assertEqual((db.get_balance(10), db.get_balance(11)), (140, 50))
        self.assertTrue(db.create_bet("second", -100, 10, 11, 50)[0])
        self.assertTrue(db.refund_bet("second"))
        self.assertFalse(db.refund_bet("second"))
        self.assertEqual((db.get_balance(10), db.get_balance(11)), (140, 50))

    def test_migration_preserves_existing_profile_and_operations(self):
        older = Path(self.temp.name) / "legacy.db"
        with sqlite3.connect(older) as connection:
            connection.executescript("""
                CREATE TABLE users (user_id INTEGER PRIMARY KEY, username TEXT, coins INTEGER,
                    warns INTEGER, last_daily INTEGER, created_at INTEGER);
                INSERT INTO users VALUES (41, 'legacy', 73, 2, 0, 1);
            """)
        db.close()
        db.init(older)
        self.assertEqual(db.get_balance(41), 73)
        self.assertGreater(db.get_user(41)["warns_updated_at"], 0)
        self.assertEqual(db.users_named("LEGACY"), [41])
        db.add_coins(41, 5, "fixture")
        db.close()
        db.init(older)
        self.assertEqual(db.get_balance(41), 78)


class PersonalityTests(unittest.TestCase):
    def test_context_and_reporting(self):
        self.assertEqual(personality.classify("Бот, ты дурак", "papa", False, True), "insult")
        self.assertEqual(personality.classify("@papa ты тупой бот!", "papa", False, False), "insult")
        self.assertEqual(personality.classify("Какой же ты идиот", "papa", True, False), "insult")
        self.assertEqual(personality.classify("@papa не работает /quests", "papa", False, False), "report")
        irrelevant = ["Бля, у меня ничего не получается", "Он сказал: «ты дурак»",
                      "Ты дурак", "@other_bot ты дурак", "Бот, ты дурак если так сказал"]
        for text in irrelevant:
            with self.subTest(text=text):
                self.assertIsNone(personality.classify(text, "papa", False, False))

    def test_user_and_chat_cooldown(self):
        personality._COOLDOWN.clear()
        with patch.object(personality.time, "monotonic", side_effect=[1000, 1001, 1002, 1030, 1091]):
            self.assertTrue(personality._allow_reply(-20, 1))
            self.assertFalse(personality._allow_reply(-20, 2))
            self.assertFalse(personality._allow_reply(-21, 1))
            self.assertTrue(personality._allow_reply(-20, 2))
            self.assertTrue(personality._allow_reply(-21, 1))
