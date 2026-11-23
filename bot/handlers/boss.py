"""Боссы недели: /boss.

Механика — в `bot/game/boss.py`, здесь Telegram и база. Бой, как и поход,
идёт во всплывающих окнах, которые видит только нажавший. Сам факт атаки
не прячем: босс — общее дело клана, итог каждой атаки публичный.
"""

import html
import logging
import random
from datetime import datetime

from aiogram import Bot, F, Router
from aiogram.exceptions import TelegramAPIError
from aiogram.filters import Command
from aiogram.types import CallbackQuery, InlineKeyboardButton, InlineKeyboardMarkup, Message

from bot import config, db
from bot.game import boss as boss_mod
from bot.game.boss import BOSSES, BOSSES_BY_KEY, TIER_LABELS, Boss
from bot.game.classes import CLASSES
from bot.game.combat import LABELS, SKILL_SCOUT, Move, RoundResult
from bot.handlers.raid import ALERT_LIMIT, hero_fighter, hero_stats
from bot.locks import per_player

log = logging.getLogger(__name__)

router = Router(name="boss")


def _now() -> datetime:
    return datetime.now(config.TZ)


def percent(damage: int, boss: Boss) -> str:
    """Вниз, а не к ближайшему: порог сундука считается по точной доле,
    и «15%» при 14,7% обещало бы серебро, которого не будет."""
    return f"{damage * 100 // boss.hp}%"


def hp_bar(left: int, total: int, width: int = 10) -> str:
    filled = round(width * max(left, 0) / total)
    return "▓" * filled + "░" * (width - filled)


def status_text(totals: dict[str, int], kills: dict[str, int],
                mine: dict[str, int]) -> str:
    lines = ["👹 <b>Боссы недели</b>"]
    for boss in BOSSES:
        dealt = totals.get(boss.key, 0)
        left = max(boss.hp - dealt, 0)
        lines.append("")
        lines.append(f"{boss.label} · на ур. {boss.level}+")
        if boss.key in kills:
            lines.append(f"💀 Повержен ({dealt}/{boss.hp}). Урон до воскресенья идёт в зачёт.")
        else:
            lines.append(f"{hp_bar(left, boss.hp)} {left}/{boss.hp}")
        if mine.get(boss.key):
            tier = boss_mod.tier_for(mine[boss.key], boss)
            chest = f" → сундук {TIER_LABELS[tier]}" if tier else ""
            lines.append(f"Твой урон: {mine[boss.key]} "
                         f"({percent(mine[boss.key], boss)}){chest}")
    lines.append("")
    lines.append("<i>Одна атака в день. Сундуки в воскресенье, только за убитых: "
                 "🟫 от 1% здоровья босса, ⬜ от 15%, 🟨 от 35%.</i>")
    return "\n".join(lines)


def _bosses_keyboard(uid: int, level: int) -> InlineKeyboardMarkup:
    return InlineKeyboardMarkup(inline_keyboard=[
        [InlineKeyboardButton(text=f"{b.verdict(level)} {b.label}",
                              callback_data=f"boss:go:{b.key}:{uid}")]
        for b in BOSSES
    ])


def _moves_keyboard(uid: int) -> InlineKeyboardMarkup:
    return InlineKeyboardMarkup(inline_keyboard=[
        [InlineKeyboardButton(text=LABELS[move], callback_data=f"boss:mv:{move.value}:{uid}")
         for move in Move],
        [InlineKeyboardButton(text="🎯 Навык", callback_data=f"boss:sk:{uid}")],
    ])


def health_line(state: boss_mod.AttackState, player: db.Player, boss: Boss) -> str:
    line = f"❤️ Ты {state.hp}/{hero_stats(player)[0]} · 🎯 {state.charges}"
    rage = boss_mod.ENRAGE ** state.round
    line += f"\n{boss.icon} {state.boss_hp_now}/{boss.hp} · ярость ×{rage:.1f}"
    return line


def round_alert(result: RoundResult, state: boss_mod.AttackState, player: db.Player,
                boss: Boss) -> str:
    healed = f" (+{result.healed_a} лечение)" if result.healed_a else ""
    return (
        f"{result.label_a}  ·  {result.label_b}\n"
        f"{result.description}\n"
        f"Тебе −{result.damage_to_a}{healed}, боссу −{result.damage_to_b}\n\n"
        f"{health_line(state, player, boss)}"
    )[:ALERT_LIMIT]


def attack_report(state: boss_mod.AttackState, player: db.Player, boss: Boss,
                  total: int) -> str:
    icon = CLASSES[state.cls].icon
    left = max(boss.hp - total, 0)
    tail = "💀 повержен" if left == 0 else f"{left}/{boss.hp}"
    return (f"{icon} {html.escape(player.name)} → {boss.label}: "
            f"−{state.dealt} за {state.round} р.\n"
            f"{hp_bar(left, boss.hp)} {tail}")


@router.message(Command("boss"))
@router.message(F.text.lower() == "босс")
async def boss_cmd(message: Message) -> None:
    player = await db.get_player(message.from_user.id)
    if player is None:
        await message.answer("Сначала /start, потом подвиги.")
        return
    if player.cls is None:
        await message.answer("Сначала выбери ремесло: /class")
        return

    raw = await db.load_boss_run(player.tg_id)
    if raw and await _stale(player, raw):
        await message.answer("Прошлая атака не закончилась до конца недели — "
                             "урон не засчитан.")
    elif raw:
        await message.answer(f"⚔️ {html.escape(player.name)} бьётся с боссом.",
                             reply_markup=_moves_keyboard(player.tg_id))
        return

    now = _now()
    if not boss_mod.is_open(now):
        await message.answer("Боссы недели появятся сегодня в 12:00.")
        return

    week = boss_mod.week_of(now)
    text = status_text(await db.boss_damage(week), await db.boss_kills(week),
                       await db.boss_damage_of(week, player.tg_id))
    if await db.boss_attack_used_today(player.tg_id):
        await message.answer(f"{text}\n\nСегодняшняя атака потрачена. "
                             f"Следующая через {db.next_reset()}")
        return
    await message.answer(text, reply_markup=_bosses_keyboard(player.tg_id, player.level))


async def _stale(player: db.Player, raw: str) -> bool:
    """Атака недели, итог которой уже подведён: её больше нельзя доиграть."""
    if not await db.boss_week_closed(boss_mod.AttackState.loads(raw).week):
        return False
    await db.drop_boss_run(player.tg_id)
    return True


async def _guard(callback: CallbackQuery, owner: str) -> db.Player | None:
    if str(callback.from_user.id) != owner:
        await callback.answer("Это чужая атака. Своя: /boss", show_alert=True)
        return None
    player = await db.get_player(callback.from_user.id)
    if player is None:
        await callback.answer("Сначала /start.", show_alert=True)
    return player


@router.callback_query(F.data.startswith("boss:go:"))
@per_player
async def start_attack(callback: CallbackQuery) -> None:
    _, _, key, owner = callback.data.split(":")
    player = await _guard(callback, owner)
    if player is None:
        return
    if player.cls is None:
        await callback.answer("Сначала выбери ремесло: /class", show_alert=True)
        return
    raw = await db.load_boss_run(player.tg_id)
    if raw and not await _stale(player, raw):
        await callback.answer("Ты уже бьёшься. Напиши /boss, чтобы вернуться.",
                              show_alert=True)
        return
    now = _now()
    if not boss_mod.is_open(now):
        await callback.answer("Боссы появятся в понедельник в 12:00.", show_alert=True)
        return
    if not await db.spend_boss_attack(player.tg_id):
        await callback.answer("Сегодняшняя атака уже потрачена.", show_alert=True)
        return

    boss = BOSSES_BY_KEY[key]
    week = boss_mod.week_of(now)
    left = boss.hp - (await db.boss_damage(week)).get(key, 0)
    state = boss_mod.start(boss, week, hp=hero_stats(player)[0], hp_left=left,
                           cls=player.cls)
    await db.save_boss_run(player.tg_id, state.dumps())

    await callback.answer(
        f"Ты выходишь против: {boss.title}. Бой до последнего, босс звереет "
        f"с каждым раундом.\n\n{health_line(state, player, boss)}"[:ALERT_LIMIT],
        show_alert=True,
    )
    try:
        await callback.message.edit_text(
            f"⚔️ {html.escape(player.name)} бьётся: {boss.label}.",
            reply_markup=_moves_keyboard(player.tg_id),
        )
    except TelegramAPIError:
        pass


async def _load(callback: CallbackQuery, owner: str):
    player = await _guard(callback, owner)
    if player is None:
        return None
    raw = await db.load_boss_run(player.tg_id)
    if raw is None:
        await callback.answer("Эта атака уже закончилась.", show_alert=True)
        return None
    if await _stale(player, raw):
        await callback.answer("Неделя закрылась раньше, чем кончился бой. "
                              "Урон не засчитан.", show_alert=True)
        return None
    state = boss_mod.AttackState.loads(raw)
    return player, state, BOSSES_BY_KEY[state.boss]


async def _advance(callback: CallbackQuery, state: boss_mod.AttackState,
                   player: db.Player, boss: Boss, alert: str) -> None:
    if not state.done:
        await db.save_boss_run(player.tg_id, state.dumps())
        await callback.answer(alert, show_alert=True)
        return

    # Сначала урон, потом удаление атаки: упади бот между ними, атака
    # останется и её можно будет доиграть, а не пропадёт вместе с уроном.
    killed = await db.record_boss_hit(state.week, boss.key, player.tg_id,
                                      state.dealt, boss.hp)
    await db.drop_boss_run(player.tg_id)
    if killed is None:
        end = "Неделя закрылась раньше, чем кончился бой. Урон не засчитан"
    elif state.hp <= 0:
        end = f"Силы кончились. Итог: −{state.dealt}"
    else:
        end = f"Бой затянулся, пора отходить. Итог: −{state.dealt}"
    tail = f"\n\n{end}."
    final = alert[:ALERT_LIMIT - len(tail)] + tail

    message = callback.message
    if killed is not None and message is not None:
        total = (await db.boss_damage(state.week)).get(boss.key, 0)
        try:
            await message.edit_text(attack_report(state, player, boss, total))
            if killed:
                await message.answer(
                    f"💥 <b>{boss.label} повержен!</b> Добивающий удар: "
                    f"{html.escape(player.name)}.\n"
                    "Сундуки в воскресенье всем, кто бил. До тех пор урон идёт в зачёт — "
                    "кто ещё не бил, успевай."
                )
        except (TelegramAPIError, AttributeError):
            pass   # недоступное старое сообщение: урон уже записан, это главное
    await callback.answer(final[:ALERT_LIMIT], show_alert=True)


@router.callback_query(F.data.startswith("boss:mv:"))
@per_player
async def make_move(callback: CallbackQuery) -> None:
    _, _, move_value, owner = callback.data.split(":")
    loaded = await _load(callback, owner)
    if loaded is None:
        return
    player, state, boss = loaded
    hero = hero_fighter(player, state.hp)
    result = boss_mod.fight_round(state, hero, boss, Move(move_value), random.Random())
    await _advance(callback, state, player, boss, round_alert(result, state, player, boss))


@router.callback_query(F.data.startswith("boss:sk:"))
@per_player
async def use_skill(callback: CallbackQuery) -> None:
    _, _, owner = callback.data.split(":")
    loaded = await _load(callback, owner)
    if loaded is None:
        return
    player, state, boss = loaded
    if not boss_mod.can_use_skill(state):
        await callback.answer("Зарядов не осталось.", show_alert=True)
        return

    rng = random.Random()
    if CLASSES[state.cls].skill == SKILL_SCOUT:
        if state.boss_move:
            await callback.answer("Ты уже подсмотрел этот раунд.", show_alert=True)
            return
        their = boss_mod.scout(state, boss, rng)
        await _advance(callback, state, player, boss,
                       (f"👁 {boss.title} готовит: {LABELS[their]}.\n\n"
                        f"{health_line(state, player, boss)}")[:ALERT_LIMIT])
        return

    hero = hero_fighter(player, state.hp)
    result = boss_mod.fight_round(state, hero, boss, None, rng, use_skill=True)
    await _advance(callback, state, player, boss, round_alert(result, state, player, boss))


# --- неделя: появление и итог ---------------------------------------------


def spawn_text() -> str:
    bosses = " · ".join(f"{b.label} ({b.hp} HP)" for b in BOSSES)
    return (f"👹 <b>Боссы недели вышли из тьмы</b>\n{bosses}\n\n"
            "Одна атака в день на всех. Добьём до воскресенья — будут сундуки "
            "по доле урона. Не добьём — ничего. /boss")


async def give_rewards(week: str, rng: random.Random) -> list[str]:
    """Раздаёт сундуки за неделю и возвращает строки итога.

    Сначала неделя закрывается для урона, потом сундук каждого отмечается
    перед выдачей, и только в конце итог помечается подведённым. Упади бот
    посреди раздачи — при старте он продолжит с того же места, никому не
    выдав дважды. Пустой список — итог уже подводили."""
    await db.close_boss_week(week)
    kills = await db.boss_kills(week)
    names = {p.tg_id: p.name for p in await db.all_players()}
    lines = ["🏁 <b>Итоги недели боссов</b>"]

    for boss in BOSSES:
        table = await db.boss_damage_table(week, boss.key)
        if not table:
            continue
        lines.append("")
        if boss.key not in kills:
            lines.append(f"{boss.label} ушёл непобеждённым. Наград нет.")
            continue
        killer = html.escape(names.get(kills[boss.key], "кто-то"))
        lines.append(f"{boss.label} повержен, добивающий удар: {killer}.")
        for tg_id, damage in table:
            tier = boss_mod.tier_for(damage, boss)
            if tier is None:
                continue
            chest = boss.chests[tier]
            if not await db.claim_boss_reward(week, boss.key, tg_id):
                continue
            await db.add_exp(tg_id, chest.exp)
            await db.add_coins(tg_id, chest.coins)
            line = (f"  {html.escape(names.get(tg_id, '?'))} — {damage} "
                    f"({percent(damage, boss)}), {TIER_LABELS[tier]}: "
                    f"+{chest.exp} ⭐ +{chest.coins} 🪙")
            trophy = boss.trophy
            had = (await db.get_findings(tg_id)).get(trophy.key, 0)
            if had < trophy.limit and rng.random() < chest.trophy_chance:
                await db.add_finding(tg_id, trophy.key, trophy.stat,
                                     trophy.bonus, trophy.hp_bonus)
                line += f" + {trophy.name}"
            lines.append(line)

    if not await db.claim_boss_week(week):
        return []
    return lines if len(lines) > 1 else []


MESSAGE_LIMIT = 4000   # у Telegram 4096, запас на разметку


def chunks(lines: list[str]) -> list[str]:
    """Режет итог по строкам на сообщения, которые Telegram примет."""
    parts, current = [], ""
    for line in lines:
        if current and len(current) + 1 + len(line) > MESSAGE_LIMIT:
            parts.append(current)
            current = line
        else:
            current = f"{current}\n{line}" if current else line
    if current:
        parts.append(current)
    return parts


async def finish_week(bot: Bot, week: str) -> None:
    lines = await give_rewards(week, random.Random())
    if not lines or config.CLAN_CHAT_ID is None:
        return
    for part in chunks(lines):
        await bot.send_message(config.CLAN_CHAT_ID, part)
