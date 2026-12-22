"""Кто из реестра сейчас состоит в чате.

Реестр (players) только пополняется: в нём монеты и статистика, и ушедший,
вернувшись, найдёт их на месте. Поэтому перед тегом спрашиваем Telegram,
в чате ли человек. Так видны и те, кто ушёл, пока бот был выключен.
"""

import asyncio
import logging
import random

from aiogram import Bot
from aiogram.exceptions import TelegramAPIError

from bot import config, db

log = logging.getLogger(__name__)


async def is_present(bot: Bot, chat_id: int, tg_id: int) -> bool:
    if chat_id > 0:  # личка с ботом: состав смотрим по клан-чату
        if config.CLAN_CHAT_ID is None:
            return True
        chat_id = config.CLAN_CHAT_ID
    try:
        member = await bot.get_chat_member(chat_id, tg_id)
    except TelegramAPIError as error:
        # Не смогли убедиться, что человек в чате, значит не тегаем.
        log.warning("Не проверил, в чате ли %s: %s", tg_id, error)
        return False
    if member.status == "restricted":  # ограниченный в правах мог и уйти
        return member.is_member
    return member.status in ("creator", "administrator", "member")


async def present_players(bot: Bot, chat_id: int) -> list[db.Player]:
    players = await db.all_players()
    present = await asyncio.gather(*(is_present(bot, chat_id, p.tg_id) for p in players))
    return [p for p, here in zip(players, present) if here]


async def random_present(bot: Bot, chat_id: int) -> db.Player | None:
    """Случайный участник чата. None, если из реестра в чате никого."""
    players = await db.all_players()
    random.shuffle(players)
    for player in players:
        if await is_present(bot, chat_id, player.tg_id):
            return player
    return None
