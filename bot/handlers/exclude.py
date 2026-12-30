"""«Исключить @vasya»: бот перестаёт тегать человека и пишет просто имя.

Работает ответом на сообщение бота или с обращением: «бот, исключи @vasya».
Список хранится в базе и дополняет постоянный из config.NO_MENTION_*.
"""

import html
import re

from aiogram import Bot, F, Router
from aiogram.types import Message

from bot import db
from bot.handlers.ai_chat import addressed_to_me, courtesy

router = Router(name="exclude")

KEYWORD = r"(?i)\bисключ(и|ите|ить)\b"
NICK = re.compile(r"(?<!\w)@(\w{4,32})")


@router.message(F.text.regexp(KEYWORD, mode="search"), addressed_to_me)
async def exclude(message: Message, bot: Bot) -> None:
    me = await bot.me()
    # (id, ник, как назвать в ответе). У людей без ника тег приходит с id.
    targets = [(e.user.id, e.user.username, e.user.full_name)
               for e in message.entities or () if e.type == "text_mention" and e.user]
    players = {p.username.lower(): p for p in await db.all_players() if p.username}
    for nick in NICK.findall(message.text):
        if nick.lower() == (me.username or "").lower():
            continue
        # Знакомого запоминаем и по id: смена ника исключение не снимет.
        player = players.get(nick.lower())
        targets.append((player.tg_id if player else None, nick, nick))

    if not targets:
        await message.reply(courtesy(
            message.from_user, "Кого исключить-то? Пиши с тегом: «исключить @ник из рассылки»."))
        return
    for tg_id, username, _ in targets:
        await db.add_no_mention(tg_id, username)
    names = ", ".join(html.escape(name) for *_, name in targets)
    await message.reply(courtesy(
        message.from_user, f"Вычеркнул из рассылки: {names}. Больше не тегаю."))
