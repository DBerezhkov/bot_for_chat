"""Расписание напоминалок: Гидра, Химера и памятка в начале осады.

Гидра обновляется раз в неделю, в среду с 08:00 до 13:00 UTC (11:00–16:00 МСК).
Ориентируемся на начало окна: после него ключи уже могут сгореть.
Бои с Химерой прекращаются в четверг ровно в 14:30 МСК.

Каждая строка ниже — один момент отправки: день недели, время и то, как назвать
срок в самом тексте ({when}). Никакой арифметики с минутами: и напоминание за
несколько суток, и напоминание за два часа читаются в тексте одинаково
естественно. Тексты берутся случайно из reminders/<key>.txt, а у последнего,
злого напоминания за полчаса — из reminders/<key>_angry.txt.
"""

from dataclasses import dataclass
from datetime import datetime, time

from bot.content.loader import CONTENT_DIR, load

MON, TUE, WED, THU, FRI, SAT, SUN = range(7)

# Осада: раз в 2 недели, со вторника по четверг, через неделю с клан-турниром.
# Здесь дата и время (по TZ) любой настоящей осады: от неё отсчитываются все
# следующие. Сдвинулся график в игре - поправить только эту строку.
SIEGE_START = datetime(2027, 1, 5, 15, 0)
SIEGE_EVERY_WEEKS = 2


def siege_text() -> str:
    return (CONTENT_DIR / "siege.txt").read_text(encoding="utf-8").strip()


@dataclass(frozen=True)
class Reminder:
    key: str
    weekday: int  # 0 — понедельник, как day_of_week в CronTrigger
    at: time
    when: str
    angry: bool = False
    # Напоминания никого не тегают. Больше нуля — бот закрепляет сообщение с
    # уведомлением всем и через столько минут открепляет.
    pin_minutes: int = 0

    @property
    def job_id(self) -> str:
        return f"reminder_{self.key}_{self.weekday}_{self.at:%H%M}"

    @property
    def texts(self) -> tuple[str, ...]:
        name = f"{self.key}_angry" if self.angry else self.key
        return load("phrases", "reminders", f"{name}.txt")


REMINDERS: tuple[Reminder, ...] = (
    # Гидра: за сутки и за 2 часа до обновления, за полчаса — уже со злостью.
    Reminder(key="hydra", weekday=TUE, at=time(11, 0), when="завтра в 11:00"),
    Reminder(key="hydra", weekday=WED, at=time(9, 0), when="через 2 часа"),
    Reminder(key="hydra", weekday=WED, at=time(10, 30), when="через полчаса", angry=True,
             pin_minutes=30),
    # Химера: так же, до закрытия боёв.
    Reminder(key="chimera", weekday=WED, at=time(14, 30), when="завтра в 14:30"),
    Reminder(key="chimera", weekday=THU, at=time(12, 30), when="через 2 часа"),
    Reminder(key="chimera", weekday=THU, at=time(14, 0), when="через полчаса", angry=True,
             pin_minutes=30),
)
