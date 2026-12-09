import os
import re
import sys
from html.parser import HTMLParser

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
os.environ.setdefault("BOT_TOKEN", "test:token")

from aiogram.types import User  # noqa: E402

from bot import config  # noqa: E402
from bot.handlers import welcome  # noqa: E402

CLAN = -1001234567890


class FakeChat:
    def __init__(self, chat_id):
        self.id = chat_id


class FakeMessage:
    def __init__(self, chat_id, users):
        self.chat = FakeChat(chat_id)
        self.new_chat_members = users
        self.answers = []

    async def answer(self, text):
        self.answers.append(text)


def user(uid, name, username=None, is_bot=False):
    return User(id=uid, is_bot=is_bot, first_name=name, username=username)


async def test_newcomer_tagged_and_gets_rules(monkeypatch):
    monkeypatch.setattr(config, "CLAN_CHAT_ID", CLAN)
    msg = FakeMessage(CLAN, [user(42, "Вася <3>")])
    await welcome.greet(msg)

    assert len(msg.answers) == 1
    text = msg.answers[0]
    assert '<a href="tg://user?id=42">Вася &lt;3&gt;</a>' in text
    assert "{mention}" not in text
    for must in ("[SR]", "<code>ˢʳ</code>", "Гидр", "Химер", "красным меткам", "реванш", "Николь, глава клана", "@dbrhzkv", "180+", "300+"):
        assert must in text


async def test_bots_and_foreign_chats_ignored(monkeypatch):
    monkeypatch.setattr(config, "CLAN_CHAT_ID", CLAN)
    only_bot = FakeMessage(CLAN, [user(7, "Бот", is_bot=True)])
    await welcome.greet(only_bot)
    assert only_bot.answers == []

    foreign = FakeMessage(-100999, [user(42, "Вася")])
    await welcome.greet(foreign)
    assert foreign.answers == []


async def test_several_newcomers_one_message_and_no_mention_respected(monkeypatch):
    monkeypatch.setattr(config, "CLAN_CHAT_ID", CLAN)
    msg = FakeMessage(CLAN, [
        user(1, "Аня"), user(2, "Энди", username="A_N_D_Y_555"),
        user(3, "Робот", is_bot=True),
    ])
    await welcome.greet(msg)

    text = msg.answers[0]
    assert 'tg://user?id=1">Аня</a>, Энди' in text
    assert "id=2" not in text and "id=3" not in text


def test_welcome_html_is_valid_and_has_no_dashes():
    text = welcome.welcome_text([user(1, "Аня")])
    assert not re.search(r"[\u2013\u2014]", text)
    assert len(text) < 4096, "не влезет в одно сообщение Telegram"

    allowed = {"b", "i", "a", "code"}
    stack = []

    class Check(HTMLParser):
        def handle_starttag(self, tag, attrs):
            assert tag in allowed, tag
            stack.append(tag)

        def handle_endtag(self, tag):
            assert stack and stack.pop() == tag, tag

    Check().feed(text)
    assert stack == []
    # Голые < и > Telegram в HTML-режиме не примет.
    assert not re.search(r"<(?!/?(b|i|a|code)[ >])", text)
