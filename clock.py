"""Локальный календарь игры. Unix-время в базе остаётся абсолютным."""

from datetime import datetime, time, timedelta
from zoneinfo import ZoneInfo

import config


def now_local() -> datetime:
    return datetime.now(ZoneInfo(config.TZ))


def day_key(now: datetime | None = None) -> str:
    return (now if now is not None else now_local()).date().isoformat()


def day_start_epoch(now: datetime | None = None) -> int:
    local = now if now is not None else now_local()
    return int(datetime.combine(local.date(), time.min, local.tzinfo).timestamp())


def next_midnight(now: datetime) -> datetime:
    return datetime.combine(now.date() + timedelta(days=1), time.min, now.tzinfo)
