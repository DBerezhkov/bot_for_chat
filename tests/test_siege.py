import os
import re
import sys
from datetime import datetime, timedelta

import pytest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
os.environ.setdefault("BOT_TOKEN", "test:token")
os.environ.setdefault("CLAN_CHAT_ID", "-1001234567890")

from bot import config, db  # noqa: E402
from bot.content.reminders import siege_text  # noqa: E402
from bot.services import scheduler  # noqa: E402

CLAN = -1001234567890


class FakeBot:
    def __init__(self):
        self.sent = []

    async def send_message(self, chat_id, text):
        self.sent.append((chat_id, text))


@pytest.fixture
async def trigger(tmp_path, monkeypatch):
    monkeypatch.setattr(config, "DB_PATH", str(tmp_path / "test.db"))
    monkeypatch.setattr(config, "CLAN_CHAT_ID", CLAN)
    monkeypatch.setattr(config, "REMINDERS_ENABLED", False)  # осада не зависит
    await db.init()
    sched = await scheduler.setup(FakeBot())
    yield sched.get_job("siege").trigger
    sched.shutdown(wait=False)


@pytest.mark.parametrize("now, expected", [
    ((2026, 12, 30, 20, 0), (2027, 1, 5)),
    ((2027, 1, 5, 14, 59), (2027, 1, 5)),
    ((2027, 1, 5, 15, 1), (2027, 1, 19)),   # перезапуск сразу после отправки
    ((2027, 1, 12, 14, 0), (2027, 1, 19)),  # вторник клан-турнира: молчим
    ((2027, 7, 1, 12, 0), (2027, 7, 6)),
])
async def test_siege_is_every_other_tuesday(trigger, now, expected):
    """Старт бота в любой момент не сбивает чередование недель."""
    at = trigger.get_next_fire_time(None, datetime(*now, tzinfo=config.TZ))
    assert (at.year, at.month, at.day) == expected
    assert (at.weekday(), at.hour, at.minute) == (1, 15, 0)
    assert at.utcoffset() == timedelta(hours=3)
    assert trigger.get_next_fire_time(at, at) - at == timedelta(weeks=2)


async def test_siege_sends_one_message(monkeypatch):
    monkeypatch.setattr(config, "CLAN_CHAT_ID", CLAN)
    bot = FakeBot()
    await scheduler._send_siege(bot)
    assert bot.sent == [(CLAN, siege_text())]


def test_siege_text():
    text = siege_text()
    for must in ("2, 8, 10, 15", "защитная башня 5", "защитная башня 2", "пост 16",
                 "святилище маны 2", "3/3"):
        assert must in text
    assert len(text) < 4096
    assert not re.search(r"[\u2013\u2014]", text)
    assert text.count("<b>") == text.count("</b>")
    assert not re.search(r"<(?!/?b>)", text)
