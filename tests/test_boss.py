import os
import random
import statistics
import sys
from datetime import datetime

import pytest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

os.environ.setdefault("BOT_TOKEN", "test:token")
os.environ.setdefault("CLAN_CHAT_ID", "-1001234567890")

from bot import config, db  # noqa: E402
from bot.game import boss as boss_mod  # noqa: E402
from bot.game.boss import BOSSES, BOSSES_BY_KEY, MAX_ROUNDS  # noqa: E402
from bot.game.classes import CLASSES  # noqa: E402
from bot.game.combat import Fighter, Move  # noqa: E402
from bot.game.progression import stats_at  # noqa: E402
from bot.handlers import boss as boss_handlers  # noqa: E402
from bot.handlers.raid import ALERT_LIMIT  # noqa: E402
from tools import boss_sim  # noqa: E402

START_COINS = db.START_COINS

TROLL = BOSSES_BY_KEY["troll"]
WEEK = "2026-11-23"


def at(text: str) -> datetime:
    return datetime.fromisoformat(text).replace(tzinfo=config.TZ)


# --- неделя -------------------------------------------------------------------

def test_week_is_named_by_its_monday():
    assert boss_mod.week_of(at("2026-11-23 12:00")) == WEEK   # понедельник
    assert boss_mod.week_of(at("2026-11-29 23:59")) == WEEK   # воскресенье
    assert boss_mod.week_of(at("2026-11-30 00:01")) == "2026-11-30"


def test_bosses_appear_on_monday_noon():
    assert not boss_mod.is_open(at("2026-11-23 11:59"))
    assert boss_mod.is_open(at("2026-11-23 12:00"))
    assert boss_mod.is_open(at("2026-11-29 23:59"))
    assert boss_mod.is_open(at("2026-11-24 03:00"))


# --- босс ---------------------------------------------------------------------

def test_phases_follow_weekly_pool():
    assert TROLL.phase(TROLL.hp) == 0
    assert TROLL.phase(TROLL.hp // 2) == 1
    assert TROLL.phase(1) == 2
    assert TROLL.phase(-10) == 2   # добитый — последняя фаза


def test_each_phase_has_its_own_favourite_move():
    """Иначе смена фаз ничего не меняет для игрока."""
    for boss in BOSSES:
        favourites = [w.index(max(w)) for w in boss.phases]
        assert len(set(favourites)) >= 2, boss.key


@pytest.mark.parametrize("share, tier", [
    (0.0, None), (0.009, None), (0.01, "bronze"), (0.149, "bronze"),
    (0.15, "silver"), (0.35, "gold"), (2.0, "gold"),
])
def test_chest_tiers_by_share_of_boss_health(share, tier):
    boss = BOSSES_BY_KEY["devourer"]
    assert boss_mod.tier_for(round(boss.hp * share), boss) == tier


def test_bigger_chest_is_never_worse():
    for boss in BOSSES:
        chests = [boss.chests[t] for t in ("bronze", "silver", "gold")]
        for low, high in zip(chests, chests[1:]):
            assert high.exp >= low.exp and high.coins >= low.coins
            assert high.trophy_chance >= low.trophy_chance


# --- бой ----------------------------------------------------------------------

def attack_state(boss=TROLL, cls="warrior", level=1):
    hp, atk, defense = CLASSES[cls].apply(*stats_at(level))
    state = boss_mod.start(boss, WEEK, hp, boss.hp, cls)
    return state, (hp, atk, defense)


def fight(state, stats, boss=TROLL, rng=None, move=Move.STRIKE):
    rng = rng or random.Random(0)
    hp, atk, defense = stats
    while not state.done:
        hero = Fighter("p", state.hp, hp, atk, defense)
        boss_mod.fight_round(state, hero, boss, move, rng)
    return state


@pytest.mark.parametrize("cls", list(CLASSES))
@pytest.mark.parametrize("level", [1, 10, 40])
def test_attack_always_ends(cls, level):
    """Босс звереет: даже перекачанный игрок падает или упирается в предохранитель."""
    state, stats = attack_state(cls=cls, level=level)
    fight(state, stats)
    assert state.done and state.round <= MAX_ROUNDS
    assert state.hp <= 0 or state.round == MAX_ROUNDS


def test_boss_grows_angrier_every_round():
    hits = [TROLL.fighter(r).atk for r in range(10)]
    assert hits == sorted(hits) and hits[-1] > hits[0] * 3


def test_damage_is_credited_with_class_correction():
    state, stats = attack_state(cls="healer")
    hero = Fighter("p", state.hp, stats[0], stats[1], stats[2])
    # Против парирования укол выигрывает всегда.
    state.boss_move = Move.PARRY.value
    result = boss_mod.fight_round(state, hero, TROLL, Move.THRUST, random.Random(0))
    assert result.damage_to_b > 0
    assert state.dealt == result.damage_to_b


def test_healer_regenerates_every_third_round():
    state, stats = attack_state(cls="healer", level=5)
    hp_max = stats[0]
    for i in range(3):
        state.hp = hp_max // 2 if i == 2 else state.hp
        hero = Fighter("p", state.hp, hp_max, stats[1], stats[2])
        # Ничья — урона нет ни у кого, видно только лечение.
        state.boss_move = Move.STRIKE.value
        boss_mod.fight_round(state, hero, TROLL, Move.STRIKE, random.Random(0))
    assert state.hp == hp_max // 2 + round(hp_max * boss_mod.HEALER_REGEN)


def test_scout_fixes_the_next_boss_move():
    state, stats = attack_state(cls="rogue")
    seen = boss_mod.scout(state, TROLL, random.Random(3))
    assert state.charges == CLASSES["rogue"].charges - 1
    hero = Fighter("p", state.hp, stats[0], stats[1], stats[2])
    result = boss_mod.fight_round(state, hero, TROLL, Move.STRIKE, random.Random(99))
    assert result.move_b == seen and state.boss_move == ""


def test_state_survives_serialization():
    state, stats = attack_state(cls="mage")
    state.dealt, state.round = 7, 2
    assert boss_mod.AttackState.loads(state.dumps()) == state


def test_classes_deal_about_the_same_to_bosses():
    """Сундук — по доле урона, значит класс не должен решать, какой он будет."""
    rng = random.Random(5)
    for boss in BOSSES:
        row = boss_sim.table(boss.level + 3, boss, smart=False, n=400, rng=rng)
        mean = statistics.mean(row.values())
        for cls, value in row.items():
            assert abs(value / mean - 1) < 0.25, (boss.key, cls, value, mean)


def test_boss_health_matches_the_brief():
    """Тролля один новичок берёт за ~5 атак, стража — ~15 атак 3-го уровня,
    пожирателя — ~40 атак 6-го (наугад, в среднем по классам)."""
    rng = random.Random(6)
    targets = {"troll": 5, "golem": 15, "devourer": 40}
    for boss in BOSSES:
        mean = statistics.mean(boss_sim.table(boss.level, boss, smart=False, n=400,
                                              rng=rng).values())
        assert 0.75 < boss.hp / mean / targets[boss.key] < 1.3, (boss.key, boss.hp / mean)


# --- тексты -------------------------------------------------------------------

def make_player(**kwargs) -> db.Player:
    base = dict(tg_id=1, username=None, name="Дима", hp_max=10, atk=5, defense=0,
                level=1, exp=0, energy=3, energy_date="", cls="mage")
    return db.Player(**base | kwargs)


def test_alerts_fit_telegram_limit():
    player = make_player(name="Д" * 60)
    for boss in BOSSES:
        state, stats = attack_state(boss=boss, cls="mage")
        state.round = 29
        hero = Fighter("p", state.hp, stats[0], stats[1], stats[2])
        result = boss_mod.fight_round(state, hero, boss, Move.STRIKE, random.Random(1))
        assert len(boss_handlers.round_alert(result, state, player, boss)) <= ALERT_LIMIT


def test_status_shows_kill_and_my_chest():
    text = boss_handlers.status_text(totals={"troll": 90}, kills={"troll": 1},
                                     mine={"troll": 30})
    assert "Повержен" in text and "🟨 золотой" in text
    assert "280/280" in text   # страж не тронут


# --- база ---------------------------------------------------------------------

@pytest.fixture
async def clan(tmp_path, monkeypatch):
    monkeypatch.setattr(config, "DB_PATH", str(tmp_path / "test.db"))
    await db.init()
    for tg_id, name in ((1, "Дима"), (2, "Оля"), (3, "Петя")):
        await db.upsert_player(tg_id, name, None)
    return [1, 2, 3]


async def coins_gained(tg_id: int) -> int:
    """Сколько монет сверх стартового кошелька."""
    return await db.balance(tg_id) - START_COINS


async def test_one_boss_attack_per_day(clan):
    assert not await db.boss_attack_used_today(1)
    assert await db.spend_boss_attack(1)
    assert not await db.spend_boss_attack(1)
    assert await db.boss_attack_used_today(1)
    assert await db.spend_boss_attack(2)   # у других своя


async def test_boss_attack_does_not_spend_raids(clan):
    await db.spend_boss_attack(1)
    assert (await db.get_player(1)).energy == config.MAX_ENERGY


async def test_exactly_one_hit_kills_the_boss(clan):
    assert not await db.record_boss_hit(WEEK, "troll", 1, 50, TROLL.hp)
    assert await db.record_boss_hit(WEEK, "troll", 2, 30, TROLL.hp)
    assert not await db.record_boss_hit(WEEK, "troll", 3, 30, TROLL.hp)
    assert await db.boss_kills(WEEK) == {"troll": 2}
    assert await db.boss_damage(WEEK) == {"troll": 110}
    assert await db.boss_damage_of(WEEK, 1) == {"troll": 50}


async def test_no_rewards_for_a_boss_that_survived(clan):
    await db.record_boss_hit(WEEK, "golem", 1, 200, 280)
    lines = await boss_handlers.give_rewards(WEEK, random.Random(0))
    assert "Наград нет" in "\n".join(lines)
    assert (await db.get_player(1)).exp == 0
    assert await coins_gained(1) == 0


async def test_rewards_go_by_share_including_hits_after_kill(clan):
    await db.record_boss_hit(WEEK, "troll", 1, 70, TROLL.hp)
    await db.record_boss_hit(WEEK, "troll", 2, 10, TROLL.hp)   # добила, 13%
    await db.record_boss_hit(WEEK, "troll", 3, 30, TROLL.hp)   # после убийства, 40%
    lines = await boss_handlers.give_rewards(WEEK, random.Random(0))

    text = "\n".join(lines)
    assert "добивающий удар: Оля" in text
    assert await coins_gained(1) == TROLL.chests["gold"].coins
    assert await coins_gained(2) == TROLL.chests["bronze"].coins
    assert await coins_gained(3) == TROLL.chests["gold"].coins


async def test_rewards_are_given_once(clan):
    await db.record_boss_hit(WEEK, "troll", 1, 80, TROLL.hp)
    assert await boss_handlers.give_rewards(WEEK, random.Random(0))
    assert await boss_handlers.give_rewards(WEEK, random.Random(0)) == []
    assert await coins_gained(1) == TROLL.chests["gold"].coins


async def test_trophy_respects_its_limit(clan):
    boss = BOSSES_BY_KEY["devourer"]   # у золота трофей гарантирован
    trophy = boss.trophy
    for _ in range(trophy.limit):
        await db.add_finding(1, trophy.key, trophy.stat, trophy.bonus, trophy.hp_bonus)
    await db.record_boss_hit(WEEK, boss.key, 1, boss.hp, boss.hp)
    await boss_handlers.give_rewards(WEEK, random.Random(0))
    assert (await db.get_findings(1))[trophy.key] == trophy.limit


async def test_gold_on_the_last_boss_gives_trophy(clan):
    boss = BOSSES_BY_KEY["devourer"]
    await db.record_boss_hit(WEEK, boss.key, 1, boss.hp, boss.hp)
    before = (await db.get_player(1)).atk
    await boss_handlers.give_rewards(WEEK, random.Random(0))
    assert (await db.get_findings(1))[boss.trophy.key] == 1
    assert (await db.get_player(1)).atk > before


async def test_missed_weeks_are_found_after_downtime(clan):
    await db.record_boss_hit("2026-11-09", "troll", 1, 5, TROLL.hp)
    await db.record_boss_hit("2026-11-16", "troll", 1, 5, TROLL.hp)
    await db.record_boss_hit(WEEK, "troll", 1, 5, TROLL.hp)
    assert await db.unclaimed_boss_weeks(before=WEEK) == ["2026-11-09", "2026-11-16"]
    await db.claim_boss_week("2026-11-09")
    assert await db.unclaimed_boss_weeks(before=WEEK) == ["2026-11-16"]


async def test_boss_run_is_stored_like_a_raid(clan):
    state, _ = attack_state()
    await db.save_boss_run(1, state.dumps())
    assert boss_mod.AttackState.loads(await db.load_boss_run(1)) == state
    await db.drop_boss_run(1)
    assert await db.load_boss_run(1) is None


# --- исправления по ревью -------------------------------------------------------

async def test_hit_into_a_closed_week_is_refused(clan):
    """Атаку начали в воскресенье, кончили после итога: урон не пишется."""
    await db.close_boss_week(WEEK)
    assert await db.record_boss_hit(WEEK, "troll", 1, 100, TROLL.hp) is None
    assert await db.boss_damage(WEEK) == {}
    assert await db.boss_kills(WEEK) == {}


async def test_interrupted_payout_resumes_without_doubling(clan):
    await db.record_boss_hit(WEEK, "troll", 1, 50, TROLL.hp)
    await db.record_boss_hit(WEEK, "troll", 2, 50, TROLL.hp)
    # Бот упал, успев выдать сундук только первому.
    await db.close_boss_week(WEEK)
    await db.claim_boss_reward(WEEK, "troll", 1)
    await db.add_coins(1, TROLL.chests["gold"].coins)

    assert await db.unclaimed_boss_weeks(before="2026-11-30") == [WEEK]
    assert await boss_handlers.give_rewards(WEEK, random.Random(0))
    assert await coins_gained(1) == TROLL.chests["gold"].coins
    assert await coins_gained(2) == TROLL.chests["gold"].coins
    assert await db.unclaimed_boss_weeks(before="2026-11-30") == []


def test_long_summary_is_split_for_telegram():
    lines = ["🏁 Итоги"] + [f"  Игрок {i} — " + "x" * 80 for i in range(120)]
    parts = boss_handlers.chunks(lines)
    assert len(parts) > 1
    assert all(len(p) <= boss_handlers.MESSAGE_LIMIT for p in parts)
    assert "\n".join(parts) == "\n".join(lines)


def test_percent_is_rounded_down_like_the_chest():
    assert boss_handlers.percent(11, TROLL) == "14%"   # 14,67% — ещё бронза
    assert boss_mod.tier_for(11, TROLL) == "bronze"


async def test_final_alert_keeps_the_result_line(clan, monkeypatch):
    from types import SimpleNamespace
    from unittest.mock import AsyncMock

    await db.set_class(1, "mage")
    player = await db.get_player(1)
    state, _ = attack_state(cls="mage")
    state.done, state.hp, state.dealt = True, 0, 17
    callback = SimpleNamespace(answer=AsyncMock(),
                               message=SimpleNamespace(edit_text=AsyncMock(), answer=AsyncMock()))
    await boss_handlers._advance(callback, state, player, TROLL, "x" * 300)
    text = callback.answer.call_args.args[0]
    assert len(text) <= ALERT_LIMIT and text.endswith("Итог: −17.")
    assert await db.boss_damage(WEEK) == {"troll": 17}
    assert await db.load_boss_run(1) is None
