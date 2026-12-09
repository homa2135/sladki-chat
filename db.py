"""
SQLite-слой papa-bot.

Одно соединение на процесс, WAL. Все операции синхронные и короткие —
для одного чата этого достаточно, зато нет лишней зависимости aiosqlite.
"""

from __future__ import annotations

import sqlite3
import time
from pathlib import Path
from typing import Any, Optional

DB_PATH = Path(__file__).with_name("bot.db")
_conn: Optional[sqlite3.Connection] = None

SCHEMA = """
CREATE TABLE IF NOT EXISTS users (
    user_id     INTEGER PRIMARY KEY,
    username    TEXT,
    coins       INTEGER NOT NULL DEFAULT 0,
    warns       INTEGER NOT NULL DEFAULT 0,
    warns_updated_at INTEGER NOT NULL DEFAULT 0,
    last_daily  INTEGER NOT NULL DEFAULT 0,
    created_at  INTEGER NOT NULL
);

CREATE TABLE IF NOT EXISTS transactions (
    id          INTEGER PRIMARY KEY AUTOINCREMENT,
    user_id     INTEGER NOT NULL,
    amount      INTEGER NOT NULL,
    reason      TEXT NOT NULL,
    meta        TEXT,
    created_at  INTEGER NOT NULL
);

CREATE TABLE IF NOT EXISTS thanks (
    giver_id    INTEGER NOT NULL,
    receiver_id INTEGER NOT NULL,
    day         TEXT NOT NULL,
    UNIQUE (giver_id, receiver_id, day)
);

CREATE TABLE IF NOT EXISTS activity (
    chat_id     INTEGER NOT NULL,
    user_id     INTEGER NOT NULL,
    day         TEXT NOT NULL,
    count       INTEGER NOT NULL DEFAULT 0,
    UNIQUE (chat_id, user_id, day)
);

CREATE TABLE IF NOT EXISTS activity_guard (
    chat_id INTEGER NOT NULL,
    user_id INTEGER NOT NULL,
    day TEXT NOT NULL,
    counted_at INTEGER NOT NULL,
    digest BLOB NOT NULL,
    PRIMARY KEY (chat_id, user_id)
);

CREATE TABLE IF NOT EXISTS top_awards (
    chat_id     INTEGER NOT NULL,
    day         TEXT NOT NULL,
    user_id     INTEGER NOT NULL,
    place       INTEGER NOT NULL,
    UNIQUE (chat_id, day, place)
);

CREATE TABLE IF NOT EXISTS member_tags (
    chat_id     INTEGER NOT NULL,
    user_id     INTEGER NOT NULL,
    tag         TEXT NOT NULL,
    expires_at  INTEGER NOT NULL,
    created_at  INTEGER NOT NULL,
    PRIMARY KEY (chat_id, user_id)
);

CREATE TABLE IF NOT EXISTS whispers (
    id          TEXT PRIMARY KEY,
    chat_id     INTEGER NOT NULL,
    sender_id   INTEGER NOT NULL,
    target_id   INTEGER NOT NULL,
    text        TEXT NOT NULL,
    message_id  INTEGER,
    created_at  INTEGER NOT NULL
);

CREATE TABLE IF NOT EXISTS quest_claims (
    chat_id     INTEGER NOT NULL,
    user_id     INTEGER NOT NULL,
    day         TEXT NOT NULL,
    quest       TEXT NOT NULL,
    amount      INTEGER NOT NULL,
    created_at  INTEGER NOT NULL,
    PRIMARY KEY (chat_id, user_id, day, quest)
);

CREATE TABLE IF NOT EXISTS game_bets (
    id          TEXT PRIMARY KEY,
    chat_id     INTEGER NOT NULL,
    x_id        INTEGER NOT NULL,
    o_id        INTEGER NOT NULL,
    amount      INTEGER NOT NULL,
    status      TEXT NOT NULL,
    winner_id   INTEGER,
    created_at  INTEGER NOT NULL,
    updated_at  INTEGER NOT NULL
);

CREATE TABLE IF NOT EXISTS quest_boards (
    user_id INTEGER NOT NULL,
    day TEXT NOT NULL,
    quests TEXT NOT NULL,
    PRIMARY KEY (user_id, day)
);

CREATE TABLE IF NOT EXISTS progress_events (
    user_id INTEGER NOT NULL,
    kind TEXT NOT NULL,
    event_id TEXT NOT NULL,
    day TEXT NOT NULL,
    PRIMARY KEY (user_id, kind, event_id)
);

CREATE TABLE IF NOT EXISTS player_settings (
    user_id INTEGER PRIMARY KEY,
    tone TEXT NOT NULL DEFAULT 'normal',
    title TEXT
);

CREATE TABLE IF NOT EXISTS ranking_privacy (
    user_id INTEGER PRIMARY KEY,
    hidden INTEGER NOT NULL CHECK (hidden IN (0, 1))
);

CREATE TABLE IF NOT EXISTS inventory (
    user_id INTEGER NOT NULL,
    item TEXT NOT NULL,
    PRIMARY KEY (user_id, item)
);

CREATE TABLE IF NOT EXISTS weekly_attempts (
    user_id INTEGER NOT NULL,
    week TEXT NOT NULL,
    solved INTEGER NOT NULL,
    PRIMARY KEY (user_id, week)
);

CREATE TABLE IF NOT EXISTS bot_flags (
    name TEXT PRIMARY KEY,
    enabled INTEGER NOT NULL CHECK (enabled IN (0, 1))
);

CREATE INDEX IF NOT EXISTS idx_progress_user_day
    ON progress_events (user_id, day, kind);
CREATE INDEX IF NOT EXISTS idx_activity_user_day ON activity (user_id, day);
CREATE INDEX IF NOT EXISTS idx_activity_date_chat ON activity (day, chat_id);
CREATE INDEX IF NOT EXISTS idx_quest_claims_user_day ON quest_claims (user_id, day);
CREATE INDEX IF NOT EXISTS idx_thanks_giver_day ON thanks (giver_id, day);

CREATE INDEX IF NOT EXISTS idx_user_username ON users (username COLLATE NOCASE);
CREATE INDEX IF NOT EXISTS idx_transactions_user_time
    ON transactions (user_id, created_at);
CREATE INDEX IF NOT EXISTS idx_activity_day
    ON activity (chat_id, day, count);
CREATE INDEX IF NOT EXISTS idx_thanks_receiver_day
    ON thanks (receiver_id, day);
CREATE INDEX IF NOT EXISTS idx_member_tags_expires
    ON member_tags (expires_at);
CREATE INDEX IF NOT EXISTS idx_whispers_created
    ON whispers (created_at);
CREATE INDEX IF NOT EXISTS idx_game_bets_status
    ON game_bets (status, created_at);
"""


def init(db_path: Path | str | None = None) -> None:
    global DB_PATH, _conn
    if db_path is not None:
        DB_PATH = Path(db_path)
    _conn = sqlite3.connect(DB_PATH, check_same_thread=False)
    _conn.row_factory = sqlite3.Row
    _conn.execute("PRAGMA journal_mode=WAL")
    _conn.execute("PRAGMA synchronous=NORMAL")
    _conn.execute("PRAGMA busy_timeout=5000")
    _conn.executescript(SCHEMA)

    # Старые колонки warns оставлены для совместимости с существующей bot.db.
    columns = {row["name"] for row in _conn.execute("PRAGMA table_info(users)")}
    if "warns_updated_at" not in columns:
        _conn.execute(
            "ALTER TABLE users ADD COLUMN warns_updated_at INTEGER NOT NULL DEFAULT 0"
        )
        _conn.execute(
            "UPDATE users SET warns_updated_at = ? "
            "WHERE warns > 0 AND warns_updated_at = 0",
            (int(time.time()),),
        )
    _conn.commit()


def close() -> None:
    global _conn
    if _conn is not None:
        _conn.close()
        _conn = None


def conn() -> sqlite3.Connection:
    if _conn is None:
        raise RuntimeError("db.init() не вызван")
    return _conn


def _ensure(c: sqlite3.Connection, user_id: int, username: str | None, now: int) -> None:
    c.execute(
        """
        INSERT INTO users (user_id, username, coins, warns, last_daily, created_at)
        VALUES (?, ?, 0, 0, 0, ?)
        ON CONFLICT(user_id) DO UPDATE SET
            username = COALESCE(excluded.username, users.username)
        """,
        (user_id, username, now),
    )


def ensure_user(user_id: int, username: str | None = None) -> None:
    now = int(time.time())
    with conn() as c:
        _ensure(c, user_id, username, now)


def get_user(user_id: int) -> dict[str, Any] | None:
    row = conn().execute("SELECT * FROM users WHERE user_id = ?", (user_id,)).fetchone()
    return dict(row) if row else None


def users_named(username: str) -> list[int]:
    rows = conn().execute(
        "SELECT user_id FROM users WHERE username = ? COLLATE NOCASE", (username,),
    ).fetchall()
    return [row["user_id"] for row in rows]


def get_balance(user_id: int) -> int:
    row = conn().execute("SELECT coins FROM users WHERE user_id = ?", (user_id,)).fetchone()
    return int(row["coins"]) if row else 0


def record_delta(
    connection: sqlite3.Connection, user_id: int, amount: int, reason: str,
    meta: str | None, now: int,
) -> None:
    """Обновляет существующий счёт и журнал внутри транзакции вызывающего кода."""
    connection.execute("UPDATE users SET coins = coins + ? WHERE user_id = ?", (amount, user_id))
    connection.execute(
        "INSERT INTO transactions (user_id, amount, reason, meta, created_at) VALUES (?, ?, ?, ?, ?)",
        (user_id, amount, reason, meta, now),
    )


def add_coins(
    user_id: int,
    amount: int,
    reason: str,
    meta: str | None = None,
    username: str | None = None,
) -> int:
    now = int(time.time())
    with conn() as c:
        _ensure(c, user_id, username, now)
        record_delta(c, user_id, amount, reason, meta, now)
        row = c.execute("SELECT coins FROM users WHERE user_id = ?", (user_id,)).fetchone()
        return int(row["coins"])


def try_daily(user_id: int, amount: int, username: str | None = None) -> tuple[bool, int, int]:
    """Возвращает (начислено?, баланс, epoch следующего дня)."""
    now = int(time.time())
    with conn() as c:
        _ensure(c, user_id, username, now)
        row = c.execute(
            "SELECT coins, last_daily FROM users WHERE user_id = ?", (user_id,)
        ).fetchone()
        last_daily = int(row["last_daily"] or 0)
        if last_daily and now - last_daily < 86_400:
            return False, int(row["coins"]), last_daily + 86_400
        c.execute(
            "UPDATE users SET coins = coins + ?, last_daily = ? WHERE user_id = ?",
            (amount, now, user_id),
        )
        c.execute(
            "INSERT INTO transactions (user_id, amount, reason, meta, created_at) "
            "VALUES (?, ?, 'daily', NULL, ?)",
            (user_id, amount, now),
        )
        return True, int(row["coins"]) + amount, now + 86_400


def add_thanks(
    giver_id: int,
    receiver_id: int,
    day: str,
    amount: int,
    per_day: int,
) -> tuple[bool, str | None]:
    """Начисляет спасибо. Возвращает (успех, причина отказа)."""
    if giver_id == receiver_id:
        return False, "self"

    now = int(time.time())
    with conn() as c:
        _ensure(c, giver_id, None, now)
        _ensure(c, receiver_id, None, now)

        exists = c.execute(
            "SELECT 1 FROM thanks WHERE giver_id = ? AND receiver_id = ? AND day = ?",
            (giver_id, receiver_id, day),
        ).fetchone()
        if exists:
            return False, "already"

        count = c.execute(
            "SELECT COUNT(*) FROM thanks WHERE receiver_id = ? AND day = ?",
            (receiver_id, day),
        ).fetchone()[0]
        if int(count) >= per_day:
            return False, "limit"

        c.execute(
            "INSERT INTO thanks (giver_id, receiver_id, day) VALUES (?, ?, ?)",
            (giver_id, receiver_id, day),
        )
        c.execute(
            "UPDATE users SET coins = coins + ? WHERE user_id = ?",
            (amount, receiver_id),
        )
        c.execute(
            "INSERT INTO transactions (user_id, amount, reason, meta, created_at) "
            "VALUES (?, ?, 'thanks', ?, ?)",
            (receiver_id, amount, f"from={giver_id}", now),
        )
        return True, None


def spend_coins(user_id: int, amount: int, reason: str, meta: str | None = None) -> bool:
    """Атомарно списывает amount, если хватает. Возвращает успех."""
    if amount <= 0:
        return False
    now = int(time.time())
    with conn() as c:
        _ensure(c, user_id, None, now)
        row = c.execute("SELECT coins FROM users WHERE user_id = ?", (user_id,)).fetchone()
        if row is None or int(row["coins"]) < amount:
            return False
        c.execute("UPDATE users SET coins = coins - ? WHERE user_id = ?", (amount, user_id))
        c.execute(
            "INSERT INTO transactions (user_id, amount, reason, meta, created_at) "
            "VALUES (?, ?, ?, ?, ?)",
            (user_id, -amount, reason, meta, now),
        )
        return True


def take_coins(user_id: int, amount: int, reason: str, meta: str | None = None) -> tuple[int, int]:
    """Списывает не больше баланса. Возвращает (списано, новый баланс)."""
    if amount <= 0:
        return 0, get_balance(user_id)
    now = int(time.time())
    with conn() as c:
        _ensure(c, user_id, None, now)
        row = c.execute("SELECT coins FROM users WHERE user_id = ?", (user_id,)).fetchone()
        current = int(row["coins"]) if row else 0
        actual = min(amount, current)
        if actual <= 0:
            return 0, current
        c.execute("UPDATE users SET coins = coins - ? WHERE user_id = ?", (actual, user_id))
        c.execute(
            "INSERT INTO transactions (user_id, amount, reason, meta, created_at) "
            "VALUES (?, ?, ?, ?, ?)",
            (user_id, -actual, reason, meta, now),
        )
        return actual, current - actual


def get_rank(user_id: int) -> int:
    row = conn().execute(
        """
        SELECT COUNT(*) + 1 AS rank
        FROM users
        WHERE coins > COALESCE((SELECT coins FROM users WHERE user_id = ?), 0)
        """,
        (user_id,),
    ).fetchone()
    return int(row["rank"])


def get_earned_today(user_id: int, start_epoch: int) -> int:
    row = conn().execute(
        "SELECT COALESCE(SUM(amount), 0) AS total FROM transactions "
        "WHERE user_id = ? AND amount > 0 AND created_at >= ?",
        (user_id, start_epoch),
    ).fetchone()
    return int(row["total"])


def get_top_balances(limit: int = 10) -> list[dict[str, Any]]:
    rows = conn().execute(
        "SELECT user_id, username, coins FROM users ORDER BY coins DESC, user_id ASC LIMIT ?",
        (limit,),
    ).fetchall()
    return [dict(row) for row in rows]


def _increment_activity(connection, chat_id: int, user_id: int, day: str) -> None:
    connection.execute(
        "INSERT INTO activity (chat_id, user_id, day, count) VALUES (?, ?, ?, 1) "
        "ON CONFLICT(chat_id, user_id, day) DO UPDATE SET count = count + 1",
        (chat_id, user_id, day),
    )


def increment_activity(chat_id: int, user_id: int, day: str) -> None:
    with conn() as connection:
        _increment_activity(connection, chat_id, user_id, day)


def count_message(chat_id: int, user_id: int, day: str, now: int, digest: bytes) -> bool:
    """Считает активность не чаще одного раза в 15 секунд и отсеивает копии подряд."""
    with conn() as connection:
        result = connection.execute(
            "INSERT INTO activity_guard VALUES (?, ?, ?, ?, ?) "
            "ON CONFLICT(chat_id, user_id) DO UPDATE SET day = excluded.day, "
            "counted_at = excluded.counted_at, digest = excluded.digest "
            "WHERE activity_guard.day < excluded.day OR (activity_guard.day = excluded.day "
            "AND activity_guard.counted_at <= excluded.counted_at - 15 "
            "AND activity_guard.digest <> excluded.digest)",
            (chat_id, user_id, day, now, digest),
        )
        if not result.rowcount:
            return False
        _increment_activity(connection, chat_id, user_id, day)
        return True


def get_top_activity(chat_id: int, day: str, limit: int = 3) -> list[dict[str, Any]]:
    rows = conn().execute(
        "SELECT user_id, count FROM activity "
        "WHERE chat_id = ? AND day = ? AND count > 0 "
        "ORDER BY count DESC, user_id ASC LIMIT ?",
        (chat_id, day, limit),
    ).fetchall()
    return [dict(row) for row in rows]


def set_member_tag(
    chat_id: int,
    user_id: int,
    tag: str,
    expires_at: int,
) -> None:
    now = int(time.time())
    with conn() as c:
        c.execute(
            """
            INSERT INTO member_tags (chat_id, user_id, tag, expires_at, created_at)
            VALUES (?, ?, ?, ?, ?)
            ON CONFLICT(chat_id, user_id) DO UPDATE SET
                tag = excluded.tag,
                expires_at = excluded.expires_at,
                created_at = excluded.created_at
            """,
            (chat_id, user_id, tag, expires_at, now),
        )


def get_expired_tags(now: int | None = None) -> list[dict[str, Any]]:
    now = int(now or time.time())
    rows = conn().execute(
        "SELECT chat_id, user_id, tag, expires_at FROM member_tags "
        "WHERE expires_at <= ?",
        (now,),
    ).fetchall()
    return [dict(row) for row in rows]


def delete_member_tag(chat_id: int, user_id: int) -> None:
    with conn() as c:
        c.execute(
            "DELETE FROM member_tags WHERE chat_id = ? AND user_id = ?",
            (chat_id, user_id),
        )


def get_unawarded_chats(day: str) -> list[int]:
    rows = conn().execute(
        "SELECT DISTINCT a.chat_id FROM activity a WHERE a.day = ? AND a.count > 0 "
        "AND NOT EXISTS (SELECT 1 FROM top_awards t WHERE t.chat_id = a.chat_id AND t.day = a.day)",
        (day,),
    ).fetchall()
    return [int(row["chat_id"]) for row in rows]


def award_top(chat_id: int, day: str, rewards: list[int]) -> dict[str, Any]:
    """
    Начисляет TOP_REWARDS за день. Идемпотентно: повторный вызов ничего не делает.
    Если активности не было, ставит служебную отметку place=0.
    """
    with conn() as c:
        c.execute("BEGIN IMMEDIATE")
        exists = c.execute(
            "SELECT 1 FROM top_awards WHERE chat_id = ? AND day = ? LIMIT 1",
            (chat_id, day),
        ).fetchone()
        if exists:
            return {"already": True, "awards": []}

        rows = c.execute(
            "SELECT user_id, count FROM activity "
            "WHERE chat_id = ? AND day = ? AND count > 0 "
            "ORDER BY count DESC, user_id ASC LIMIT ?",
            (chat_id, day, len(rewards)),
        ).fetchall()

        if not rows:
            c.execute(
                "INSERT INTO top_awards (chat_id, day, user_id, place) VALUES (?, ?, 0, 0)",
                (chat_id, day),
            )
            return {"already": False, "awards": []}

        awards: list[dict[str, Any]] = []
        now = int(time.time())
        for place, row in enumerate(rows, start=1):
            amount = int(rewards[place - 1]) if place <= len(rewards) else 0
            user_id = int(row["user_id"])
            c.execute(
                "INSERT INTO top_awards (chat_id, day, user_id, place) VALUES (?, ?, ?, ?)",
                (chat_id, day, user_id, place),
            )
            if amount:
                _ensure(c, user_id, None, now)
                c.execute("UPDATE users SET coins = coins + ? WHERE user_id = ?", (amount, user_id))
                c.execute(
                    "INSERT INTO transactions (user_id, amount, reason, meta, created_at) "
                    "VALUES (?, ?, 'top_daily', ?, ?)",
                    (user_id, amount, f"place={place}", now),
                )
            awards.append(
                {
                    "user_id": user_id,
                    "place": place,
                    "count": int(row["count"]),
                    "amount": amount,
                }
            )
        return {"already": False, "awards": awards}


def get_stats() -> dict[str, int]:
    c = conn()
    users = int(c.execute("SELECT COUNT(*) FROM users").fetchone()[0])
    coins = int(c.execute("SELECT COALESCE(SUM(coins), 0) FROM users").fetchone()[0])
    transactions = int(c.execute("SELECT COUNT(*) FROM transactions").fetchone()[0])
    return {
        "users": users,
        "coins": coins,
        "transactions": transactions,
    }


# ---------------------------------------------------------------------------
# Шёпот
# ---------------------------------------------------------------------------

def create_whisper(
    whisper_id: str,
    chat_id: int,
    sender_id: int,
    target_id: int,
    text: str,
    message_id: int | None,
) -> None:
    now = int(time.time())
    with conn() as c:
        c.execute(
            "INSERT INTO whispers "
            "(id, chat_id, sender_id, target_id, text, message_id, created_at) "
            "VALUES (?, ?, ?, ?, ?, ?, ?)",
            (whisper_id, chat_id, sender_id, target_id, text, message_id, now),
        )


def get_whisper(whisper_id: str) -> dict[str, Any] | None:
    row = conn().execute(
        "SELECT * FROM whispers WHERE id = ?", (whisper_id,)
    ).fetchone()
    return dict(row) if row else None


def delete_whisper(whisper_id: str) -> None:
    with conn() as c:
        c.execute("DELETE FROM whispers WHERE id = ?", (whisper_id,))


def get_expired_whispers(before_epoch: int) -> list[dict[str, Any]]:
    rows = conn().execute(
        "SELECT * FROM whispers WHERE created_at <= ?", (before_epoch,)
    ).fetchall()
    return [dict(row) for row in rows]


# ---------------------------------------------------------------------------
# Квесты
# ---------------------------------------------------------------------------

def get_activity_count(chat_id: int, user_id: int, day: str) -> int:
    row = conn().execute(
        "SELECT count FROM activity WHERE chat_id = ? AND user_id = ? AND day = ?",
        (chat_id, user_id, day),
    ).fetchone()
    return int(row["count"]) if row else 0


def count_thanks_sent(giver_id: int, day: str) -> int:
    row = conn().execute(
        "SELECT COUNT(*) AS total FROM thanks WHERE giver_id = ? AND day = ?",
        (giver_id, day),
    ).fetchone()
    return int(row["total"]) if row else 0


def has_claimed_quest(
    chat_id: int, user_id: int, day: str, quest: str
) -> bool:
    row = conn().execute(
        "SELECT 1 FROM quest_claims "
        "WHERE chat_id = ? AND user_id = ? AND day = ? AND quest = ?",
        (chat_id, user_id, day, quest),
    ).fetchone()
    return row is not None


def claim_quest(
    chat_id: int,
    user_id: int,
    day: str,
    quest: str,
    amount: int,
    username: str | None = None,
) -> bool:
    """Начисляет награду один раз. False — уже забрано или не вышло."""
    if amount <= 0:
        return False
    now = int(time.time())
    with conn() as c:
        _ensure(c, user_id, username, now)
        cursor = c.execute(
            "INSERT OR IGNORE INTO quest_claims "
            "(chat_id, user_id, day, quest, amount, created_at) "
            "VALUES (?, ?, ?, ?, ?, ?)",
            (chat_id, user_id, day, quest, amount, now),
        )
        if cursor.rowcount == 0:
            return False
        c.execute(
            "UPDATE users SET coins = coins + ? WHERE user_id = ?",
            (amount, user_id),
        )
        c.execute(
            "INSERT INTO transactions (user_id, amount, reason, meta, created_at) "
            "VALUES (?, ?, 'quest', ?, ?)",
            (user_id, amount, f"{quest}:{day}", now),
        )
        return True


# ---------------------------------------------------------------------------
# Ставки в играх (escrow)
# ---------------------------------------------------------------------------

def create_bet(
    bet_id: str,
    chat_id: int,
    x_id: int,
    o_id: int,
    amount: int,
) -> tuple[bool, str | None]:
    """Списывает ставку с обоих. Возвращает (успех, причина)."""
    if amount <= 0 or x_id == o_id:
        return False, "bad_request"
    now = int(time.time())
    with conn() as c:
        _ensure(c, x_id, None, now)
        if c.execute("SELECT 1 FROM game_bets WHERE id = ?", (bet_id,)).fetchone():
            return False, "duplicate"
        _ensure(c, o_id, None, now)
        rows = {
            int(row["user_id"]): int(row["coins"])
            for row in c.execute(
                "SELECT user_id, coins FROM users WHERE user_id IN (?, ?)",
                (x_id, o_id),
            ).fetchall()
        }
        if rows.get(x_id, 0) < amount:
            return False, "x_balance"
        if rows.get(o_id, 0) < amount:
            return False, "o_balance"

        for user_id in (x_id, o_id):
            c.execute(
                "UPDATE users SET coins = coins - ? WHERE user_id = ?",
                (amount, user_id),
            )
            c.execute(
                "INSERT INTO transactions (user_id, amount, reason, meta, created_at) "
                "VALUES (?, ?, 'game_bet', ?, ?)",
                (user_id, -amount, f"game={bet_id}", now),
            )

        c.execute(
            "INSERT INTO game_bets "
            "(id, chat_id, x_id, o_id, amount, status, winner_id, created_at, updated_at) "
            "VALUES (?, ?, ?, ?, ?, 'active', NULL, ?, ?)",
            (bet_id, chat_id, x_id, o_id, amount, now, now),
        )
        return True, None


def get_bet(bet_id: str) -> dict[str, Any] | None:
    row = conn().execute(
        "SELECT * FROM game_bets WHERE id = ?", (bet_id,)
    ).fetchone()
    return dict(row) if row else None


def finish_bet(bet_id: str, winner_id: int, payout: int) -> bool:
    """Закрывает ставку и начисляет выигрыш. False — уже закрыта."""
    now = int(time.time())
    with conn() as c:
        cursor = c.execute(
            "UPDATE game_bets SET status = 'finished', winner_id = ?, updated_at = ? "
            "WHERE id = ? AND status = 'active' AND ? IN (x_id, o_id) "
            "AND ? BETWEEN 0 AND 2 * amount",
            (winner_id, now, bet_id, winner_id, payout),
        )
        if not cursor.rowcount:
            return False
        if payout > 0:
            _ensure(c, winner_id, None, now)
            c.execute(
                "UPDATE users SET coins = coins + ? WHERE user_id = ?",
                (payout, winner_id),
            )
            c.execute(
                "INSERT INTO transactions (user_id, amount, reason, meta, created_at) "
                "VALUES (?, ?, 'game_win', ?, ?)",
                (winner_id, payout, f"game={bet_id}", now),
            )
        return True


def refund_bet(bet_id: str) -> bool:
    """Возвращает обе ставки. False — ставка уже закрыта."""
    now = int(time.time())
    with conn() as c:
        row = c.execute(
            "UPDATE game_bets SET status = 'refunded', updated_at = ? "
            "WHERE id = ? AND status = 'active' RETURNING x_id, o_id, amount",
            (now, bet_id),
        ).fetchone()
        if row is None:
            return False
        for user_id in (int(row["x_id"]), int(row["o_id"])):
            c.execute(
                "UPDATE users SET coins = coins + ? WHERE user_id = ?",
                (int(row["amount"]), user_id),
            )
            c.execute(
                "INSERT INTO transactions (user_id, amount, reason, meta, created_at) "
                "VALUES (?, ?, 'game_refund', ?, ?)",
                (user_id, int(row["amount"]), f"game={bet_id}", now),
            )
        return True


def get_active_bets() -> list[dict[str, Any]]:
    rows = conn().execute(
        "SELECT * FROM game_bets WHERE status = 'active' ORDER BY created_at ASC"
    ).fetchall()
    return [dict(row) for row in rows]


def get_stale_bets(before_epoch: int) -> list[dict[str, Any]]:
    rows = conn().execute(
        "SELECT * FROM game_bets "
        "WHERE status = 'active' AND created_at <= ? ORDER BY created_at ASC",
        (before_epoch,),
    ).fetchall()
    return [dict(row) for row in rows]

