import os
from zoneinfo import ZoneInfo

from dotenv import load_dotenv

load_dotenv()


def _require(name: str) -> str:
    value = os.getenv(name)
    if not value:
        raise RuntimeError(f"Не задана переменная окружения {name} (см. .env.example)")
    return value


BOT_TOKEN = _require("BOT_TOKEN")

# Чат клана, куда бот сам пишет напоминалки и шутки. Пока не задан —
# всё остальное работает, но рассылать некуда: узнать ID можно командой
# /chatid прямо в группе.
_chat_id = os.getenv("CLAN_CHAT_ID", "").strip()
CLAN_CHAT_ID = int(_chat_id) if _chat_id else None

TZ = ZoneInfo(os.getenv("TZ", "Europe/Moscow"))

DB_PATH = os.getenv("DB_PATH", "data/bot.db")

def _flag(name: str, default: str = "true") -> bool:
    return os.getenv(name, default).strip().lower() in ("1", "true", "yes", "on")


# Напоминалки про Гидру и Химеру. Выключаются целиком, отдельно от шуток.
REMINDERS_ENABLED = _flag("REMINDERS_ENABLED")

# RPG: классы, походы в подземелье, боссы недели, дуэли. Пока выключена:
# команды не регистрируются, боссы не появляются и не подводят итоги.
# Код и прогресс игроков в базе не трогаются — включить обратно: RPG_ENABLED=true.
RPG_ENABLED = _flag("RPG_ENABLED", "false")

# Сколько раз в день бот шутит (число выбирается случайно в этих границах)
# и в каком окне (по TZ: «12» или «21:30»). Окно кончается до «доброй ночи»
# в 22:00, чтобы шутка не прилетала за минуту до неё.
JOKES_PER_DAY = (
    int(os.getenv("JOKES_PER_DAY_MIN", "2")),
    int(os.getenv("JOKES_PER_DAY_MAX", "3")),
)
def _hours(name: str, default: str) -> float:
    hour, _, minute = os.getenv(name, default).strip().partition(":")
    return int(hour) + int(minute or 0) / 60


JOKE_HOURS = (_hours("JOKE_HOUR_FROM", "12"), _hours("JOKE_HOUR_TO", "21:30"))

# Доброе утро и доброй ночи всем, каждый день (часы и минуты по TZ).
# Имя набора фраз → время: bot/content/phrases/greetings/<имя>.txt.
GREETINGS = {"morning": (9, 0), "night": (22, 0)}

# Вероятность, что шутка будет адресной — с тегом случайного участника.
JOKE_MENTION_CHANCE = float(os.getenv("JOKE_MENTION_CHANCE", "0.3"))

# Кого бот не тегает никогда: ни в шутках, ни в итогах игр, ни в ответах ИИ.
# Всё остальное для них как у всех — просто вместо тега пишется имя.
# ID держит исключение, даже если человек сменит ник.
# Исключённые из чата («исключить @ник») лежат в базе, db.init() добавляет их сюда.
NO_MENTION_IDS = {1097783764}
NO_MENTION_USERNAMES = {"a_n_d_y_555", "pizdabolman"}

# Особые собеседники Интенданта. По id: он не меняется вместе с ником.
LADY_ID = 1757816574  # Николь, @Nikol888888888: к ней только «Моя Госпожа»
BOSS_ID = 484854247   # Дима, @dbrzhkv: на его «я сказал» бот со всем соглашается

# Стартовые характеристики персонажа. Числа намеренно маленькие: в бою
# «камень-ножницы-бумага» статы двигают только пороги «сколько раундов надо
# выиграть», а пороги целые. При сотнях HP одно очко не значит ничего,
# при десятке — переводит бой из проигрышного в выигрышный.
START_HP = 10
START_ATK = 5
START_DEF = 0
MAX_ENERGY = 3

# Прибавка за уровень. Защита растёт вдвое медленнее: она делит входящий урон
# и в связке с HP работает мультипликативно, иначе перс быстро становится
# неубиваемым.
LEVEL_HP = 3
LEVEL_ATK = 1
LEVEL_DEF_EVERY = 2  # +1 защиты на каждом чётном уровне

# Собеседник на Gemini. Пустой ключ — функция выключена, остальное работает.
# Ключ: aistudio.google.com → Get API key.
GEMINI_API_KEY = os.getenv("GEMINI_API_KEY", "").strip()
GEMINI_MODEL = os.getenv("GEMINI_MODEL", "gemini-flash-lite-latest").strip()
# Общий дневной лимит ответов на чат держит запросы в бесплатной квоте.
AI_PER_CHAT_DAY = int(os.getenv("AI_PER_CHAT_DAY", "200"))
