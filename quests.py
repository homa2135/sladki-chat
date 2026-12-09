"""Представление доски заданий. Команды и кнопки обслуживает panel."""

from datetime import datetime
from math import ceil

import clock
import progression as progress
from ui import block, esc, fmt_num, progress_bar


def render(user_id: int, now: datetime) -> tuple[str, bool]:
    if not progress.enabled("quests"):
        return block("Задания", "Доска временно закрыта. Прогресс продолжает учитываться."), False

    seconds = max(0, int(clock.next_midnight(now).timestamp() - now.timestamp()))
    hours, minutes = divmod(ceil(seconds / 60), 60)
    remaining = f"{hours} ч {minutes} мин" if hours else f"{minutes} мин"
    board = progress.daily_board(user_id, now)
    complete = sum(count >= quest.target or claimed for quest, count, claimed in board)
    lines = [f"Готово <b>{complete}/{len(board)}</b> · следующая доска через <b>{remaining}</b>"]
    claimable = False
    event_open = progress.enabled("event")
    for quest, count, claimed in board:
        completed = count >= quest.target
        claimable |= completed and not claimed
        status = f"{count}/{quest.target}"
        if claimed:
            status = "получено"
        elif completed:
            status = "готово"
        elif quest.kind == "puzzle" and not event_open:
            status = "событие на паузе"
        lines.append(
            f"<b>{esc(quest.title)}</b> · {esc(quest.difficulty)} · {esc(quest.category)}\n"
            f"{esc(quest.hint)}\n"
            f"{progress_bar(count, quest.target, 6)}  {status}  ·  +{fmt_num(quest.reward)} 🪙"
        )
    return block("Задания", "\n\n".join(lines)), claimable
