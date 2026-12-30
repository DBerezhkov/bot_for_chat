import html
import logging
import random
import re
from datetime import datetime, timedelta

from aiogram import Bot
from aiogram.exceptions import TelegramAPIError
from apscheduler.schedulers.asyncio import AsyncIOScheduler
from apscheduler.triggers.cron import CronTrigger
from apscheduler.triggers.date import DateTrigger
from apscheduler.triggers.interval import IntervalTrigger

from bot import config, db
from bot.content.loader import load
from bot.content.reminders import REMINDERS, SIEGE_EVERY_WEEKS, SIEGE_START, siege_text
from bot.game import boss as boss_game
from bot.handlers import boss as boss_handlers
from bot.services import roster

log = logging.getLogger(__name__)

JOKE_JOB_PREFIX = "joke_"
UNPIN_JOB_PREFIX = "unpin_"


async def _send_reminder(bot: Bot, scheduler: AsyncIOScheduler, job_id: str) -> None:
    reminder = next(r for r in REMINDERS if r.job_id == job_id)
    # Часть фраз начинает с {when} предложение — в начале сообщения или после
    # «!» и «.». Там срок нужен с заглавной, иначе выходит «Лентяи! через
    # полчаса Химера закроется».
    when = reminder.when
    text = re.sub(r"(^|[.!?…]\s+)\{when\}",
                  lambda m: m.group(1) + when[0].upper() + when[1:],
                  random.choice(reminder.texts))
    text = text.format(when=when)

    if reminder.pin_minutes:
        await pin_for(bot, scheduler, text, timedelta(minutes=reminder.pin_minutes))
        return

    # Напоминания за сутки и за 2 часа — без тегов, просто сообщением.
    await bot.send_message(config.CLAN_CHAT_ID, text)


async def _unpin(bot: Bot, chat_id: int, message_id: int) -> None:
    try:
        await bot.unpin_chat_message(chat_id, message_id=message_id)
    except TelegramAPIError as e:
        # Уже открепили руками или права отобрали — повторять незачем.
        log.warning("Не удалось открепить сообщение %s: %s", message_id, e)
    await db.drop_pending_unpin(chat_id, message_id)


def _schedule_unpin(bot: Bot, scheduler: AsyncIOScheduler,
                    chat_id: int, message_id: int, at: datetime) -> None:
    scheduler.add_job(
        _unpin, DateTrigger(run_date=max(at, datetime.now(config.TZ))),
        args=[bot, chat_id, message_id],
        id=f"{UNPIN_JOB_PREFIX}{chat_id}_{message_id}", replace_existing=True,
    )


async def pin_for(bot: Bot, scheduler: AsyncIOScheduler, text: str,
                  ttl: timedelta) -> None:
    """Пишет в клан-чат, закрепляет с уведомлением всем и через ttl открепляет.

    Без права «Закреплять сообщения» закреп не выйдет — сообщение остаётся
    обычным: напоминания никого не тегают.
    """
    chat_id = config.CLAN_CHAT_ID
    message = await bot.send_message(chat_id, text)
    try:
        await bot.pin_chat_message(chat_id, message.message_id,
                                   disable_notification=False)
    except TelegramAPIError as e:
        log.warning("Не удалось закрепить напоминание (нет прав?): %s", e)
        return

    unpin_at = datetime.now(config.TZ) + ttl
    await db.add_pending_unpin(chat_id, message.message_id, unpin_at)
    _schedule_unpin(bot, scheduler, chat_id, message.message_id, unpin_at)


def _mention(player: db.Player) -> str:
    if (player.tg_id in config.NO_MENTION_IDS
            or (player.username or "").lower() in config.NO_MENTION_USERNAMES):
        return html.escape(player.name)
    if player.username:
        return f"@{player.username}"
    return f'<a href="tg://user?id={player.tg_id}">{html.escape(player.name)}</a>'


async def _send_joke(bot: Bot) -> None:
    player = None
    if random.random() < config.JOKE_MENTION_CHANCE:
        player = await roster.random_present(bot, config.CLAN_CHAT_ID)

    if player:
        text = random.choice(load("phrases", "jokes", "personal.txt")).format(
            mention=_mention(player)
        )
    else:
        text = random.choice(load("phrases", "jokes", "general.txt"))

    await bot.send_message(config.CLAN_CHAT_ID, text)
    await db.mark_joke_sent()


async def _plan_jokes(bot: Bot, scheduler: AsyncIOScheduler) -> None:
    """Расставляет шутки на сегодня по случайным моментам внутри окна.

    Считает уже отправленные за сутки, иначе перезапуск бота днём завалил бы
    чат повтором тех шуток, что отряд уже слышал.
    """
    for job in scheduler.get_jobs():
        if job.id.startswith(JOKE_JOB_PREFIX):
            job.remove()

    today = random.randint(*config.JOKES_PER_DAY)
    left = today - await db.jokes_sent_today()
    if left <= 0:
        return

    now = datetime.now(config.TZ)
    hour_from, hour_to = config.JOKE_HOURS
    midnight = now.replace(hour=0, minute=0, second=0, microsecond=0)
    # Планируем только вперёд: иначе перезапуск в середине окна съел бы часть
    # нормы — моменты, выпавшие на уже прошедшие часы, просто терялись бы.
    start = max(now, midnight + timedelta(hours=hour_from))
    end = midnight + timedelta(hours=hour_to)
    if start >= end:
        return

    window = int((end - start).total_seconds() // 60)

    for i in range(left):
        at = start + timedelta(minutes=random.randint(0, window))
        scheduler.add_job(
            _send_joke, DateTrigger(run_date=at), args=[bot],
            id=f"{JOKE_JOB_PREFIX}{i}", replace_existing=True,
        )
        log.info("Шутка запланирована на %s", at.strftime("%H:%M"))


async def _send_greeting(bot: Bot, kind: str) -> None:
    """Доброе утро или доброй ночи: фразы идут по очереди, по кругу.

    Позиция хранится в базе, поэтому перезапуск не начинает круг заново.
    Сдвигаем её только после отправки: упавшая отправка не съест фразу.
    """
    phrases = load("phrases", "greetings", f"{kind}.txt")
    pos = await db.rotation_pos(kind)
    await bot.send_message(config.CLAN_CHAT_ID, phrases[pos % len(phrases)])
    await db.set_rotation_pos(kind, pos + 1)


async def _send_siege(bot: Bot) -> None:
    await bot.send_message(config.CLAN_CHAT_ID, siege_text())


async def _announce_bosses(bot: Bot) -> None:
    await bot.send_message(config.CLAN_CHAT_ID, boss_handlers.spawn_text())


async def _finish_boss_weeks(bot: Bot) -> None:
    current = boss_game.week_of(datetime.now(config.TZ))
    for week in await db.unclaimed_boss_weeks(before=current):
        try:
            await boss_handlers.finish_week(bot, week)
        except Exception:
            # Не роняем запуск бота: недоделанная раздача продолжится
            # со следующего старта или в следующую полночь на понедельник.
            log.exception("Итог боссов за %s не подведён", week)


async def setup(bot: Bot) -> AsyncIOScheduler:
    scheduler = AsyncIOScheduler(timezone=config.TZ)

    # Итог прошлой недели боссов — сразу после полуночи на понедельник. При
    # старте — итоги, пропущенные, пока бот лежал. Награды выдаются и без
    # клан-чата, поэтому это до проверки CLAN_CHAT_ID.
    if config.RPG_ENABLED:
        scheduler.add_job(
            _finish_boss_weeks, CronTrigger(day_of_week="mon", hour=0, minute=0, second=30,
                                            timezone=config.TZ),
            args=[bot], id="boss_finish",
        )
        await _finish_boss_weeks(bot)

    if config.CLAN_CHAT_ID is None:
        log.warning("CLAN_CHAT_ID не задан — напоминалки и шутки отключены. "
                    "Позовите бота в группу и выполните там /chatid.")
        scheduler.start()
        return scheduler

    for reminder in (REMINDERS if config.REMINDERS_ENABLED else ()):
        scheduler.add_job(
            _send_reminder,
            CronTrigger(
                day_of_week=reminder.weekday,
                hour=reminder.at.hour,
                minute=reminder.at.minute,
                timezone=config.TZ,
            ),
            args=[bot, scheduler, reminder.job_id],
            id=reminder.job_id,
        )

    # Памятка в начале осады: одно сообщение раз в 2 недели, без тегов и закрепов.
    # Отсчёт от даты, поэтому перезапуски не сбивают чередование недель.
    # Запас в час: следующий шанс только через 2 недели.
    scheduler.add_job(
        _send_siege,
        IntervalTrigger(weeks=SIEGE_EVERY_WEEKS, start_date=SIEGE_START,
                        timezone=config.TZ),
        args=[bot], id="siege", misfire_grace_time=3600,
    )

    # Закрепы, которые не успели открепить до перезапуска.
    for chat_id, message_id, at in await db.pending_unpins():
        _schedule_unpin(bot, scheduler, chat_id, message_id, at)

    if not config.REMINDERS_ENABLED:
        log.warning("Напоминалки выключены (REMINDERS_ENABLED=false). Шутки работают.")

    # Боссы недели появляются в понедельник в 12:00.
    if config.RPG_ENABLED:
        scheduler.add_job(
            _announce_bosses, CronTrigger(day_of_week="mon", hour=12, minute=0,
                                          timezone=config.TZ),
            args=[bot], id="boss_spawn",
        )

    # Без тегов и закрепов: просто сообщение всем, каждый день.
    for kind, (hour, minute) in config.GREETINGS.items():
        scheduler.add_job(
            _send_greeting, CronTrigger(hour=hour, minute=minute, timezone=config.TZ),
            args=[bot, kind], id=f"greeting_{kind}",
        )

    scheduler.add_job(
        _plan_jokes, CronTrigger(hour=0, minute=1, timezone=config.TZ),
        args=[bot, scheduler], id="plan_jokes",
    )

    scheduler.start()
    await _plan_jokes(bot, scheduler)
    return scheduler
