import os
import sys
from datetime import datetime
from types import SimpleNamespace

import pytest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
os.environ.setdefault("BOT_TOKEN", "test:token")

from aiogram import Bot, Dispatcher  # noqa: E402
from aiogram.exceptions import TelegramBadRequest  # noqa: E402
from aiogram.types import Chat, Message, MessageEntity, Update, User  # noqa: E402

from bot import config, db  # noqa: E402
from bot.handlers import ai_chat, common, exclude, fun  # noqa: E402
from bot.middlewares import RegisterPlayer  # noqa: E402
from bot.services import roster, scheduler  # noqa: E402

CLAN = -100500
ME = User(id=999, is_bot=True, first_name="Интендант", username="intendant_bot")
DIMA = User(id=1, is_bot=False, first_name="Дима", username="dima")


@pytest.fixture(autouse=True)
async def fresh(tmp_path, monkeypatch):
    monkeypatch.setattr(config, "DB_PATH", str(tmp_path / "test.db"))
    monkeypatch.setattr(config, "CLAN_CHAT_ID", CLAN)
    monkeypatch.setattr(config, "JOKE_MENTION_CHANCE", 1.0)
    monkeypatch.setattr(config, "NO_MENTION_IDS", {1097783764})
    monkeypatch.setattr(config, "NO_MENTION_USERNAMES", {"a_n_d_y_555", "pizdabolman"})
    monkeypatch.setattr(fun, "REVEAL_DELAY", 0)
    await db.init()


class FakeBot:
    """members: id → статус; кого нет, на того Telegram отвечает ошибкой."""

    def __init__(self, members):
        self.members, self.sent = members, []

    async def get_chat_member(self, chat_id, user_id):
        assert chat_id == CLAN
        if user_id not in self.members:
            raise TelegramBadRequest(method=None, message="member not found")
        status = self.members[user_id]
        return SimpleNamespace(status=status.split(":")[0], is_member=status.endswith(":in"))

    async def send_message(self, chat_id, text):
        self.sent.append(text)

    async def me(self):
        return ME


class FakeMessage:
    def __init__(self, bot):
        self.bot, self.chat, self.sent = bot, SimpleNamespace(id=CLAN), []

    async def answer(self, text, **_):
        self.sent.append(text)


@pytest.mark.parametrize("status, here", [
    ("member", True), ("administrator", True), ("creator", True),
    ("restricted:in", True), ("restricted:out", False), ("left", False), ("kicked", False),
])
async def test_presence_by_status(status, here):
    bot = FakeBot({1: status})
    assert await roster.is_present(bot, CLAN, 1) is here
    assert await roster.is_present(bot, CLAN, 2) is False
    assert await roster.is_present(bot, 777, 1) is here, "в личке смотрим состав клан-чата"


async def test_departed_never_picked_and_returned_is_back():
    await db.upsert_player(1, "Дима", "dima")
    await db.upsert_player(2, "Вася", "vasya")
    await db.add_coins(2, 50)
    bot = FakeBot({1: "member", 2: "left"})

    for _ in range(20):
        await scheduler._send_joke(bot)
        msg = FakeMessage(bot)
        await fun.who(msg, SimpleNamespace(args="спит"))
        assert "Вася" not in msg.sent[0]
    assert all("@dima" in t and "@vasya" not in t for t in bot.sent)

    msg = FakeMessage(bot)
    await fun.hero(msg)
    assert "@dima" in msg.sent[-1]

    msg = FakeMessage(bot)
    msg.bot.get_chat_administrators = _no_admins
    await common.init_squad(msg)
    assert "Дима" in msg.sent[0] and "Вася" not in msg.sent[0]

    assert await db.balance(2) == db.START_COINS + 50, "монеты ушедшего целы"
    bot.members[2] = "member"
    assert {p.tg_id for p in await roster.present_players(bot, CLAN)} == {1, 2}


async def _no_admins(chat_id):
    return []


async def test_joke_without_anyone_present_has_no_tag():
    await db.upsert_player(2, "Вася", "vasya")
    bot = FakeBot({})
    await scheduler._send_joke(bot)
    assert len(bot.sent) == 1 and "vasya" not in bot.sent[0]


async def test_ai_answer_does_not_tag_departed_or_excluded():
    await db.upsert_player(1, "Дима", "dima")
    await db.upsert_player(2, "Вася", "Vasya")
    text = await ai_chat._untag("@dima @vasya @PizdaBolMan", FakeBot({1: "member"}), CLAN)
    assert text == "@dima vasya PizdaBolMan"


# --- Через настоящий диспетчер: сообщение → нужный обработчик ---------------

class OfflineBot(Bot):
    def __init__(self):
        super().__init__("42:TEST")
        self.sent = []

    async def me(self):
        return ME

    async def __call__(self, method, request_timeout=None):
        self.sent.append(method.text)


def message(text=None, to_bot=False, **extra):
    base = {"date": datetime.now(), "chat": Chat(id=CLAN, type="supergroup")}
    reply = Message(message_id=1, from_user=ME, text="шутка", **base) if to_bot else None
    return Message(message_id=2, from_user=DIMA, text=text, reply_to_message=reply,
                   **base, **extra)


async def feed(msg):
    bot, dp = OfflineBot(), Dispatcher()
    dp.message.outer_middleware(RegisterPlayer())
    exclude.router._parent_router = None
    dp.include_router(exclude.router)
    await dp.feed_update(bot, Update(update_id=1, message=msg))
    return bot.sent


async def test_added_person_gets_into_roster():
    await feed(message(new_chat_members=[
        User(id=5, is_bot=False, first_name="Новичок", username="newbie"), ME]))
    assert {p.tg_id for p in await db.all_players()} == {1, 5}


@pytest.mark.parametrize("text, to_bot", [
    ("исключить @Vasya из рассылки", True),
    ("бот, исключить @vasya из рассылки", True),
    ("Бот, исключи @vasya", False),
    ("@intendant_bot исключить @vasya", False),
])
async def test_exclude_by_nick_survives_restart_and_nick_change(text, to_bot):
    await db.upsert_player(2, "Вася", "Vasya")
    [answer] = await feed(message(text, to_bot))
    assert "asya" in answer and "@" not in answer
    assert "intendant_bot" not in config.NO_MENTION_USERNAMES
    assert scheduler._mention(await db.get_player(2)) == "Вася"

    config.NO_MENTION_IDS.clear()
    config.NO_MENTION_USERNAMES.clear()
    await db.init()  # перезапуск
    assert "vasya" in config.NO_MENTION_USERNAMES
    await db.upsert_player(2, "Вася", "another")
    assert scheduler._mention(await db.get_player(2)) == "Вася"


async def test_exclude_person_without_nick():
    petya = User(id=3, is_bot=False, first_name="Петя")
    [answer] = await feed(message("исключить Петя", True, entities=[
        MessageEntity(type="text_mention", offset=10, length=4, user=petya)]))
    assert "Петя" in answer and 3 in config.NO_MENTION_IDS


async def test_exclude_without_target_and_not_addressed():
    [answer] = await feed(message("исключить Васю", True))
    assert "Кого" in answer
    before = set(config.NO_MENTION_USERNAMES)
    assert await feed(message("исключить @vasya из клана")) == []
    assert config.NO_MENTION_USERNAMES == before
