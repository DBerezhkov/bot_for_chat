"""Приветствие новичка: как только человека добавили в чат клана (или он
зашёл сам по ссылке), бот тегает его и выкладывает правила клана.

Текст правил лежит в bot/content/welcome.txt: правится без кода,
{mention} в нём заменяется на тег новичка.
"""

import html
import logging

from aiogram import F, Router
from aiogram.types import Message, User

from bot import config
from bot.content.loader import CONTENT_DIR

log = logging.getLogger(__name__)
router = Router(name="welcome")


def mention(user: User) -> str:
    """Тег новичка. Исключения из тегов (config.NO_MENTION_*) соблюдаются."""
    name = html.escape(user.full_name)
    if (user.id in config.NO_MENTION_IDS
            or (user.username or "").lower() in config.NO_MENTION_USERNAMES):
        return name
    return f'<a href="tg://user?id={user.id}">{name}</a>'


def welcome_text(users: list[User]) -> str:
    rules = (CONTENT_DIR / "welcome.txt").read_text(encoding="utf-8").strip()
    return rules.replace("{mention}", ", ".join(mention(u) for u in users))


@router.message(F.new_chat_members)
async def greet(message: Message) -> None:
    # Правила клановые: в чужих чатах, куда позвали бота, молчим.
    if config.CLAN_CHAT_ID is not None and message.chat.id != config.CLAN_CHAT_ID:
        return
    newcomers = [u for u in message.new_chat_members if not u.is_bot]
    if not newcomers:
        return
    await message.answer(welcome_text(newcomers))
    log.info("Поприветствовал новичков: %s", [u.id for u in newcomers])
