"""Локальные реакции на явные обращения. Чужие реплики и цитаты игнорируются."""

from collections import OrderedDict, deque
import random
import re
import time

from aiogram import Bot, F, Router
from aiogram.filters import Command
from aiogram.types import Message

import progression as progress

router = Router(name="personality")
_ADDRESS = re.compile(r"^(?:papa[ -]?bot|папа[ -]?бот|бот)\s*[,!:]\s*", re.I)
_INSULT = re.compile(
    r"(?:(?:ну |какой же )?ты\s+(?:тупой(?: бот)?|дурак|идиот|бесполезный(?: бот)?|дебил)"
    r"|(?:тупой|бесполезный) бот)[.!?\s]*", re.I,
)
_REPORT = re.compile(r"\b(?:ошибк\w*|сломал[а-я]*|не\s+(?:работает|открывается|начислил[а-я]*))\b", re.I)
_QUOTE = re.compile(r'[«»"“”>\n]|\b(?:сказал[аи]?|написал[аи]?|цитата)\b', re.I)

_REPLIES = {
    "normal": (
        "Я выдержу. Если застрял, загляни в /help.",
        "Ладно, начнём заново. Чем помочь?",
        "Оценку записал на воображаемую доску. Дальше что делаем?",
        "Направим этот запал в сапёр? /mines",
        "Я тут по делу. Что открыть: /menu или /help?",
    ),
    "bold": (
        "Три очка за напор. За аргумент пока ноль.",
        "Обратная связь дошла. Премию за конструктив пока придержу.",
        "Если это вызов, у меня есть поле три на три. /ttt",
        "Сильный заход. Осталось придумать, зачем мы спорим.",
        "Я бы поспорил, но у сапёра уже открыта вакансия.",
    ),
    "roast": (
        "Ты пришёл прожарить код, а код уже греет тебе место у плиты.",
        "В шкале от «помоги» до «выключи и включи» ты выбрал «поспорь с чайником».",
        "Срочно вызывайте жюри. Кто-то только что победил текстовое поле.",
        "Это был аргумент или разминка перед /ttt? Доска ждёт.",
        "Защита диплома по спору с калькулятором закончена. Переходим к делу?",
    ),
}
_DAILY = {
    "normal": ("Касса открыта", "Бонус уже у тебя", "Заход дня засчитан"),
    "bold": ("Заглянул вовремя", "Казна переживёт", "Так и быть, касса открыта"),
    "roast": ("Ладно, казна сдаётся", "Операция «добыть халяву» удалась", "Касса пережила ещё один налёт"),
}
_RECENT: dict[tuple[int, str], deque[str]] = {}
_COOLDOWN: OrderedDict[tuple[str, int], float] = OrderedDict()


def varied(user_id: int, category: str, choices: tuple[str, ...]) -> str:
    if len(_RECENT) >= 2048:
        _RECENT.pop(next(iter(_RECENT)))
    recent = _RECENT.setdefault((user_id, category), deque(maxlen=2))
    choice = random.choice([value for value in choices if value not in recent] or choices)
    recent.append(choice)
    return choice


def daily_line(user_id: int) -> str:
    tone, _ = progress.settings(user_id)
    return varied(user_id, "daily", _DAILY[tone])


def classify(text: str, username: str, reply_to_bot: bool, private: bool) -> str | None:
    text = text.strip().lower().replace("ё", "е")
    if len(text) > 250 or text.startswith(("/", "!")) or _QUOTE.search(text):
        return None
    mention = re.match(rf"^@{re.escape(username.lower())}(?!\w)\s*[,!:\s]*", text) if username else None
    address = _ADDRESS.match(text)
    explicit = reply_to_bot or mention is not None or (
        address is not None and (private or address.group().startswith(("папа", "papa")))
    )
    if not explicit and not private:
        return None
    prefix = mention or address
    content = text[prefix.end():].strip() if prefix else text
    if "@" in content:
        return None
    if _REPORT.search(content):
        return "report"
    if _INSULT.fullmatch(content):
        return "insult"
    return None


def _allow_reply(chat_id: int, user_id: int) -> bool:
    now = time.monotonic()
    keys = [(("chat", chat_id), 25), (("user", user_id), 90)]
    if any(now < _COOLDOWN.get(key, 0) for key, _ in keys):
        return False
    for key, duration in keys:
        _COOLDOWN[key] = now + duration
        _COOLDOWN.move_to_end(key)
    while len(_COOLDOWN) > 4096:
        _COOLDOWN.popitem(last=False)
    return True


@router.message(Command("basement"))
async def basement(message: Message) -> None:
    user = message.from_user
    if user is not None and _allow_reply(message.chat.id, user.id):
        progress.record(user.id, "easter", "basement")
        await message.reply("В подвале лежит карта подвала. Теперь у тебя есть достижение «Картограф подвала».")


@router.message(F.text)
async def react(message: Message, bot: Bot) -> None:
    user = message.from_user
    if user is None or user.is_bot or message.forward_origin or message.quote or message.is_automatic_forward:
        return
    reply = message.reply_to_message
    sender = reply.from_user if reply else None
    if sender is not None and sender.id != bot.id:
        return
    text = message.text or ""
    if not text or text.startswith(("/", "!")):
        return
    addressed = sender is not None and sender.id == bot.id
    username = ((await bot.me()).username or "") if text.lstrip().startswith("@") else ""
    kind = classify(text, username, addressed, message.chat.type == "private")
    if kind is None or not progress.enabled("banter") or not _allow_reply(message.chat.id, user.id):
        return
    if kind == "report":
        await message.reply("Расскажи, какая команда дала сбой и что ты увидел. Список команд — /help. Токены и ключи в чат не присылай.")
        return
    tone, _ = progress.settings(user.id)
    await message.reply(varied(user.id, f"insult:{tone}", _REPLIES[tone]))
