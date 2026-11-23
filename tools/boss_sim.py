"""Симуляция атак на боссов недели: средний урон за атаку по классам.

По ней подобраны поправки CLASS_DAMAGE и запас здоровья боссов:

    .venv/bin/python -m tools.boss_sim

«Наугад» — случайный приём и навык в случайный момент. «С умом» — бить
против любимого приёма босса в текущей фазе.
"""

import random
import statistics

from bot.game import boss as boss_mod
from bot.game.classes import CLASSES
from bot.game.combat import BEATS, SKILL_SCOUT, Fighter, Move
from bot.game.progression import stats_at

# Чем бить приём his.
COUNTER = {his: mine for mine, his in BEATS.items()}
MOVES = [Move.STRIKE, Move.PARRY, Move.THRUST]


def attack(level: int, cls: str, boss: boss_mod.Boss, smart: bool,
           rng: random.Random) -> int:
    hp, atk, defense = CLASSES[cls].apply(*stats_at(level))
    state = boss_mod.start(boss, "sim", hp, boss.hp, cls)
    skill = CLASSES[cls].skill
    while not state.done:
        weights = boss.phases[boss.phase(state.boss_hp_now)]
        move = COUNTER[MOVES[weights.index(max(weights))]] if smart else rng.choice(MOVES)
        use = boss_mod.can_use_skill(state) and rng.random() < 0.3
        if use and skill == SKILL_SCOUT:
            move = COUNTER[boss_mod.scout(state, boss, rng)]
            use = False
        hero = Fighter("p", state.hp, hp, atk, defense)
        boss_mod.fight_round(state, hero, boss, None if use else move, rng, use_skill=use)
    return state.dealt


def table(level: int, boss: boss_mod.Boss, smart: bool, n: int,
          rng: random.Random) -> dict[str, float]:
    return {cls: statistics.mean(attack(level, cls, boss, smart, rng) for _ in range(n))
            for cls in CLASSES}


def main() -> None:
    rng = random.Random(1)
    n = 3000
    for boss in boss_mod.BOSSES:
        print(f"\n{boss.label} · HP {boss.hp} · рассчитан на ур. {boss.level}")
        for level in sorted({boss.level, boss.level + 3, 10}):
            for smart in (False, True):
                row = table(level, boss, smart, n, rng)
                mean = statistics.mean(row.values())
                spread = " | ".join(f"{c[:4]} {v:5.1f} ({v / mean - 1:+.0%})"
                                    for c, v in row.items())
                kind = "с умом " if smart else "наугад"
                print(f"  ур.{level:>2} {kind}: среднее {mean:5.1f} · "
                      f"атак на убийство {boss.hp / mean:5.1f} · {spread}")


if __name__ == "__main__":
    main()
