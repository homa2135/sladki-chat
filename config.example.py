"""Шаблон конфига без секретов — этот файл можно коммитить.

Скопируй в config.py и заполни:
    copy config.example.py config.py
"""

ADMIN_IDS = {0}                     # свой Telegram ID
CHAT_IDS: list[int] = []            # чаты, где работает бот (пусто = все)
LOG_CHANNEL_ID = 0                  # id приватного канала для отчётов

FLOOD_TOPICS: list[int] = []        # топики без модерации и активности

MIN_MSG_LEN = 15

DAILY_AMOUNT = 50
THANKS_AMOUNT = 5
THANKS_PER_DAY = 3
THANKS_WORDS = ("спасибо", "спс", "благодарю")
TOP_REWARDS = [50, 25, 10]
TOP_HOUR = 23
TOP_MINUTE = 59
TOP_CHECK_SECONDS = 30

PRICES = {
    "ask": 100,
    "prank_mute": 200,
    "tag": 150,
    "whisper": 10,
}
PRANK_MUTE_MINUTES = 5
TAG_DURATION_HOURS = 24
TAG_DURATION_SECONDS = TAG_DURATION_HOURS * 3600

# ---------- Приветствие и правила ----------
WELCOME_TEXT = (
    "👋 <b>Привет, {mention}!</b>\n"
    "────────────\n"
    "Ты попал в <b>чат папы</b>. Тут можно попросить о помощи "
    "и нельзя нарушать правила — их можно посмотреть по команде "
    "<code>!законы</code>.\n\n"
    "Удачного пребывания в чате! 🫶"
)

RULES_TEXT = (
    "📜 <b>ЗАКОНЫ ЧАТА ПАПЫ</b>\n"
    "────────────\n"
    "1️⃣ Уважай участников.\n"
    "2️⃣ Не спамь и не рекламируй без разрешения.\n"
    "3️⃣ Не публикуй и не пересылай паки из других ТГК.\n"
    "4️⃣ Не рекламируй платформы и сервисы скинченджеров.\n"
    "5️⃣ Не публикуй чужие личные данные.\n"
    "6️⃣ Не обманывай и не обходи наказания.\n"
    "7️⃣ Проси помощи в чате.\n"
    "8️⃣ Незнание правил не освобождает от ответственности.\n"
)

# ---------- Шёпот ----------
WHISPER_PRICE = PRICES["whisper"]
WHISPER_MAX_LEN = 190
WHISPER_TTL_HOURS = 24

# ---------- Антифлуд ----------
ANTIFLOOD_ENABLED = True
ANTIFLOOD_LIMIT = 6
ANTIFLOOD_WINDOW_SECONDS = 10
ANTIFLOOD_MUTE_MINUTES = 5
ANTIFLOOD_NOTICE_DELETE_SECONDS = 10

# ---------- Ежедневные квесты ----------
QUESTS = {
    "messages": {
        "title": "Активный",
        "emoji": "💬",
        "target": 10,
        "reward": 30,
        "hint": "написать 10 сообщений (от 15 символов)",
    },
    "daily": {
        "title": "Бонус дня",
        "emoji": "🎁",
        "target": 1,
        "reward": 10,
        "hint": "забрать /daily",
    },
    "thanks": {
        "title": "Спасибо",
        "emoji": "💛",
        "target": 1,
        "reward": 10,
        "hint": "поблагодарить реплаем",
    },
}

# ---------- Игры ----------
MINES_SIZE = 5
MINES_COUNT = 5
GAME_BET_MIN = 10
GAME_BET_MAX = 500
GAME_BET_COMMISSION_PERCENT = 10
GAME_IDLE_MINUTES = 60
GAME_WAITING_MINUTES = 15

DEEPSEEK_API_KEY = ""
DEEPSEEK_API_URL = "https://api.deepseek.com/chat/completions"
DEEPSEEK_MODEL = "deepseek-chat"
ASK_MAX_QUESTION = 500
ASK_COOLDOWN_SECONDS = 60
ASK_MAX_TOKENS = 400
ASK_MAX_ANSWER = 1500

PROXY_FILE_NAME = "proxy.txt"
TZ = "Europe/Moscow"
DB_FILE_NAME = "bot.db"
TOKEN_FILE_NAME = "token.txt"
