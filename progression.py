"""Доска заданий, опыт, коллекция и еженедельные головоломки."""

from __future__ import annotations

import json
from dataclasses import asdict, dataclass
from datetime import date, datetime, timedelta
from hashlib import blake2b

import clock
import db


@dataclass(frozen=True)
class Quest:
    kind: str
    title: str
    hint: str
    target: int
    reward: int
    difficulty: str = ""
    category: str = ""


# Within each tier the rotation visits every template before repeating.
CATALOG = {
    "Лёгкий": (
        Quest("daily", "Касса открыта", "Забери бонус /daily", 1, 8),
        Quest("explore", "Разведка", "Открой разные разделы в /menu", 3, 8),
        Quest("coin", "Орёл или решка", "Подбрось монетку: /coin", 1, 8),
        Quest("dice", "Кости на стол", "Брось кубик: /dice", 1, 8),
    ),
    "Обычный": (
        Quest("messages", "Своя компания", "Напиши содержательные сообщения в группе", 6, 14),
        Quest("thanks", "Честь и хвала", "Поблагодари участника ответом на сообщение", 1, 14),
        Quest("ttt", "Три в ряд", "Закончи партию в крестики-нолики", 1, 14),
        Quest("mines", "Сапёр на смене", "Закончи партию в сапёр", 1, 14),
    ),
    "Сложный": (
        Quest("win", "На коне", "Выиграй в сапёр или крестики-нолики", 1, 20),
        Quest("games", "Вечер настолок", "Закончи партии в сапёр или крестики-нолики", 3, 20),
        Quest("combo", "Двойная смена", "Забери /daily и закончи партию", 2, 20),
        Quest("tour", "Полный круг", "Открой три раздела и сыграй до конца", 4, 20),
    ),
    "Особый": (
        Quest("puzzle", "Шифр недели", "Реши головоломку в разделе «Событие»", 1, 16),
        Quest("duo", "Два стола", "Закончи по партии в сапёр и крестики-нолики", 2, 16),
        Quest("arcade", "Разминка", "Брось кубик, подбрось монетку и закончи партию", 3, 16),
        Quest("social", "Собеседник", "Напиши три сообщения в группе и поблагодари участника", 4, 16),
    ),
}

CATEGORIES = {
    "Игры": {"coin", "dice", "ttt", "mines", "win", "games", "duo"},
    "Чат": {"messages", "thanks", "social"},
    "Исследование": {"explore", "tour"},
    "Событие": {"puzzle"},
    "Экономика": {"daily", "combo"},
    "Комбинация": {"arcade"},
}

ITEMS = {
    "compass": ("Компас завсегдатая", 80),
    "lantern": ("Фонарь сапёра", 140),
    "crown": ("Картонная корона", 240),
    "seal": ("Печать шифровальщика", None),
}

TONES = {"normal": "Обычный", "bold": "Дерзкий", "roast": "Прожарка"}
FLAGS = {"quests": "Квесты", "event": "Событие", "shop": "Покупки", "banter": "Ответы на подколы"}

PUZZLES = (
    ("Продолжи ряд: 2, 6, 12, 20, …", ("24", "28", "30", "32"), 2, "Разности: 4, 6, 8, 10."),
    ("Какой результат даст сумма чисел на противоположных гранях обычного кубика?",
     ("6", "7", "8", "Всегда разная"), 1, "Противоположные пары: 1+6, 2+5, 3+4."),
    ("В коробке три красных и три синих кубика. Сколько нужно взять вслепую, "
     "чтобы точно получить два одного цвета?", ("3", "2", "4", "5"), 0,
     "Третий кубик обязательно повторит один из двух цветов."),
    ("Сколько прямых линий победы в крестиках-ноликах 3×3?", ("6", "7", "9", "8"), 3,
     "Три вертикали, три горизонтали и две диагонали."),
    ("У папы пять сыновей. У каждого сына есть одна сестра. Сколько у папы детей?",
     ("5", "6", "9", "10"), 1, "У сыновей одна общая сестра."),
    ("Продолжи ряд: 1, 1, 2, 3, 5, 8, …", ("11", "12", "13", "16"), 2,
     "Каждое число равно сумме двух предыдущих."),
)


def enabled(flag: str) -> bool:
    row = db.conn().execute("SELECT enabled FROM bot_flags WHERE name = ?", (flag,)).fetchone()
    return row is None or bool(row["enabled"])


def set_enabled(flag: str, enabled: bool) -> None:
    if flag not in FLAGS:
        raise ValueError(flag)
    with db.conn() as connection:
        connection.execute(
            "INSERT INTO bot_flags VALUES (?, ?) ON CONFLICT(name) "
            "DO UPDATE SET enabled = excluded.enabled", (flag, enabled),
        )


def record(user_id: int, kind: str, event_id: str, day: str | None = None) -> None:
    with db.conn() as connection:
        connection.execute(
            "INSERT OR IGNORE INTO progress_events VALUES (?, ?, ?, ?)",
            (user_id, kind, event_id, day or clock.day_key()),
        )


def record_game(game_id: str, kind: str, players: list[int], winner: int | None) -> None:
    now = clock.now_local()
    day = clock.day_key(now)
    events = [(user, kind, game_id, day) for user in players]
    if winner in players:
        events.append((winner, "win", game_id, day))
    with db.conn() as connection:
        connection.executemany(
            "INSERT OR IGNORE INTO users (user_id, created_at) VALUES (?, ?)",
            [(user, int(now.timestamp())) for user in players],
        )
        connection.executemany("INSERT OR IGNORE INTO progress_events VALUES (?, ?, ?, ?)", events)


def _board(connection, user_id: int, day: str) -> list[Quest]:
    row = connection.execute(
        "SELECT quests FROM quest_boards WHERE user_id = ? AND day = ?", (user_id, day),
    ).fetchone()
    if row:
        return [Quest(**quest) for quest in json.loads(row["quests"])]

    ordinal = date.fromisoformat(day).toordinal()
    board = []
    for difficulty, choices in CATALOG.items():
        seed = blake2b(f"{user_id}:{difficulty}".encode(), digest_size=4).digest()
        offset = int.from_bytes(seed, "big")
        selected = choices[(ordinal + offset) % len(choices)]
        target = selected.target
        if selected.kind == "messages":
            target += (ordinal // len(choices)) % 3
        category = next(name for name, kinds in CATEGORIES.items() if selected.kind in kinds)
        board.append(Quest(selected.kind, selected.title, selected.hint, target, selected.reward,
                           difficulty, category))
    result = connection.execute(
        "INSERT OR IGNORE INTO quest_boards VALUES (?, ?, ?)",
        (user_id, day, json.dumps([asdict(quest) for quest in board], ensure_ascii=False)),
    )
    if result.rowcount:
        return board
    saved = connection.execute(
        "SELECT quests FROM quest_boards WHERE user_id = ? AND day = ?", (user_id, day),
    ).fetchone()
    return [Quest(**quest) for quest in json.loads(saved["quests"])]


def _quest_progress(connection, user_id: int, now: datetime) -> dict[str, int]:
    day = clock.day_key(now)
    totals = {
        row["kind"]: row["total"] for row in connection.execute(
            "SELECT kind, COUNT(*) AS total FROM progress_events "
            "WHERE user_id = ? AND day = ? GROUP BY kind", (user_id, day),
        )
    }
    totals.setdefault("explore", 0)
    totals["daily"] = int(connection.execute(
        "SELECT EXISTS(SELECT 1 FROM users WHERE user_id = ? AND last_daily >= ? AND last_daily <= ?)",
        (user_id, clock.day_start_epoch(now), int(now.timestamp())),
    ).fetchone()[0])
    totals["messages"] = connection.execute(
        "SELECT COALESCE(SUM(count), 0) FROM activity WHERE user_id = ? AND day = ?", (user_id, day),
    ).fetchone()[0]
    totals["thanks"] = connection.execute(
        "SELECT COUNT(*) FROM thanks WHERE giver_id = ? AND day = ?", (user_id, day),
    ).fetchone()[0]
    # The weekly task stays achievable after solving the current puzzle.
    totals["puzzle"] = int(bool(weekly_result(user_id, week_key(now))))
    ttt, mines = totals.get("ttt", 0), totals.get("mines", 0)
    games = totals["games"] = ttt + mines
    totals["combo"] = totals["daily"] + bool(games)
    totals["tour"] = min(3, totals["explore"]) + bool(games)
    totals["duo"] = bool(ttt) + bool(mines)
    totals["arcade"] = bool(totals.get("coin")) + bool(totals.get("dice")) + bool(games)
    totals["social"] = min(3, totals["messages"]) + bool(totals["thanks"])
    return totals


def _quests(connection, user_id: int, now: datetime) -> list[tuple[Quest, int, bool]]:
    day = clock.day_key(now)
    board = _board(connection, user_id, day)
    progress = _quest_progress(connection, user_id, now)
    # Legacy claims were chat-specific. A prior claim of the same kind still counts.
    claimed = {row["quest"] for row in connection.execute(
        "SELECT quest FROM quest_claims WHERE user_id = ? AND day = ?", (user_id, day),
    )}
    return [(quest, progress.get(quest.kind, 0), quest.kind in claimed) for quest in board]


def daily_board(user_id: int, now: datetime | None = None) -> list[tuple[Quest, int, bool]]:
    with db.conn() as connection:
        return _quests(connection, user_id, now or clock.now_local())


def claim(user_id: int, expected_day: str, now: datetime | None = None) -> int | None:
    now = now or clock.now_local()
    day = clock.day_key(now)
    if expected_day != day or not enabled("quests"):
        return None
    with db.conn() as connection:
        connection.execute("BEGIN IMMEDIATE")
        total = 0
        for quest, count, claimed in _quests(connection, user_id, now):
            if claimed or count < quest.target:
                continue
            connection.execute(
                "INSERT INTO quest_claims VALUES (0, ?, ?, ?, ?, ?)",
                (user_id, day, quest.kind, quest.reward, int(now.timestamp())),
            )
            total += quest.reward
        if total:
            db._ensure(connection, user_id, None, int(now.timestamp()))
            db.record_delta(connection, user_id, total, "quest", day, int(now.timestamp()))
        return total


def week_key(now: datetime) -> str:
    return (now.date() - timedelta(days=now.weekday())).isoformat()


def weekly_puzzle(week: str) -> tuple[str, tuple[str, ...], int, str]:
    return PUZZLES[(date.fromisoformat(week).toordinal() // 7) % len(PUZZLES)]


def weekly_result(user_id: int, week: str) -> bool | None:
    row = db.conn().execute(
        "SELECT solved FROM weekly_attempts WHERE user_id = ? AND week = ?", (user_id, week),
    ).fetchone()
    return bool(row["solved"]) if row else None


def try_puzzle(user_id: int, week: str, choice: int, now: datetime | None = None) -> str:
    now = now or clock.now_local()
    if week != week_key(now) or not enabled("event") or not 0 <= choice < 4:
        return "closed"
    solved = choice == weekly_puzzle(week)[2]
    with db.conn() as connection:
        cursor = connection.execute(
            "INSERT OR IGNORE INTO weekly_attempts VALUES (?, ?, ?)", (user_id, week, solved),
        )
        if not cursor.rowcount:
            return "played"
        if solved:
            db._ensure(connection, user_id, None, int(now.timestamp()))
            db.record_delta(connection, user_id, 35, "weekly_puzzle", week, int(now.timestamp()))
            connection.execute("INSERT OR IGNORE INTO inventory VALUES (?, 'seal')", (user_id,))
    return "solved" if solved else "incorrect"


def inventory(user_id: int) -> set[str]:
    return {row["item"] for row in db.conn().execute(
        "SELECT item FROM inventory WHERE user_id = ?", (user_id,),
    )}


def buy(user_id: int, item: str, now: datetime | None = None) -> str:
    if item not in ITEMS or ITEMS[item][1] is None or not enabled("shop"):
        return "unavailable"
    now = now or clock.now_local()
    price = ITEMS[item][1]
    with db.conn() as connection:
        connection.execute("BEGIN IMMEDIATE")
        if item in inventory(user_id):
            return "owned"
        if db.get_balance(user_id) < price:
            return "balance"
        connection.execute("INSERT INTO inventory VALUES (?, ?)", (user_id, item))
        db.record_delta(connection, user_id, -price, "collection", item, int(now.timestamp()))
        return "bought"


def settings(user_id: int) -> tuple[str, str | None]:
    row = db.conn().execute("SELECT tone, title FROM player_settings WHERE user_id = ?", (user_id,)).fetchone()
    return (row["tone"], row["title"]) if row else ("normal", None)


def set_tone(user_id: int, tone: str) -> bool:
    if tone not in TONES:
        return False
    with db.conn() as connection:
        connection.execute(
            "INSERT INTO player_settings (user_id, tone) VALUES (?, ?) "
            "ON CONFLICT(user_id) DO UPDATE SET tone = excluded.tone", (user_id, tone),
        )
    return True


def equip(user_id: int, title: str | None) -> bool:
    if title is not None and (title not in ITEMS or title not in inventory(user_id)):
        return False
    with db.conn() as connection:
        connection.execute(
            "INSERT INTO player_settings (user_id, title) VALUES (?, ?) "
            "ON CONFLICT(user_id) DO UPDATE SET title = excluded.title", (user_id, title),
        )
    return True


# Stable lifetime sources of XP. Replaying a game can't fabricate another result.
_SCORE = """
    SELECT user_id, COUNT(*) * 15 AS xp FROM quest_claims GROUP BY user_id
    UNION ALL SELECT user_id, SUM(CASE kind WHEN 'win' THEN 5 ELSE 3 END)
      FROM progress_events WHERE kind IN ('ttt', 'mines', 'win') GROUP BY user_id
    UNION ALL SELECT user_id, COUNT(*) * 20 FROM weekly_attempts WHERE solved = 1 GROUP BY user_id
"""


def profile(user_id: int) -> dict:
    connection = db.conn()
    quests = connection.execute("SELECT COUNT(*) FROM quest_claims WHERE user_id = ?", (user_id,)).fetchone()[0]
    events = {row["kind"]: row["total"] for row in connection.execute(
        "SELECT kind, COUNT(*) AS total FROM progress_events WHERE user_id = ? GROUP BY kind", (user_id,),
    )}
    games = events.get("ttt", 0) + events.get("mines", 0)
    wins = events.get("win", 0)
    puzzles = connection.execute(
        "SELECT COUNT(*) FROM weekly_attempts WHERE user_id = ? AND solved = 1", (user_id,),
    ).fetchone()[0]
    owned = inventory(user_id)
    badges = [
        (quests >= 1, "Первое дело"),
        (quests >= 10, "По расписанию"),
        (wins >= 1, "Первая победа"),
        (games >= 10, "Завсегдатай игр"),
        (puzzles >= 1, "Взломщик шифров"),
        (len(owned) >= 3, "Собиратель"),
        (bool(events.get("easter")), "Картограф подвала"),
    ]
    return dict(quests=quests, games=games, wins=wins, puzzles=puzzles,
                xp=quests * 15 + games * 3 + wins * 5 + puzzles * 20,
                badges=[name for earned, name in badges if earned], items=owned)


def leaderboard_visible(user_id: int) -> bool:
    row = db.conn().execute("SELECT hidden FROM ranking_privacy WHERE user_id = ?", (user_id,)).fetchone()
    return row is None or not row["hidden"]


def set_leaderboard_visible(user_id: int, visible: bool) -> None:
    with db.conn() as connection:
        connection.execute(
            "INSERT INTO ranking_privacy VALUES (?, ?) ON CONFLICT(user_id) "
            "DO UPDATE SET hidden = excluded.hidden", (user_id, not visible),
        )


def leaderboard(kind: str, chat_id: int, now: datetime, viewer: int):
    args = ()
    if kind == "coins":
        scores = "SELECT user_id, coins AS score FROM users"
    elif kind == "week":
        scores = (
            "SELECT user_id, SUM(MIN(count, 30)) AS score FROM activity "
            "WHERE chat_id = ? AND day BETWEEN ? AND ? GROUP BY user_id"
        )
        args = (chat_id, week_key(now), clock.day_key(now))
    else:
        scores = f"SELECT user_id, SUM(xp) AS score FROM ({_SCORE}) GROUP BY user_id"

    ranked = db.conn().execute(
        f"""
        WITH ranked AS (
            SELECT s.user_id, u.username, s.score,
                   ROW_NUMBER() OVER (ORDER BY s.score DESC, s.user_id) AS position
            FROM ({scores}) s JOIN users u USING(user_id)
            LEFT JOIN ranking_privacy p USING(user_id)
            WHERE COALESCE(p.hidden, 0) = 0
        )
        SELECT * FROM ranked WHERE position <= 10 OR user_id = ? ORDER BY position
        """,
        (*args, viewer),
    ).fetchall()
    position = next((row["position"] for row in ranked if row["user_id"] == viewer), None)
    return ranked[:10], position
