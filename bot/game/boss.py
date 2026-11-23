"""Боссы недели: общий запас здоровья, который клан сбивает за неделю.

Модель клан-босса из Raid. Босс появляется в понедельник в 12:00 и уходит
в воскресенье в полночь. У каждого игрока одна атака в сутки на всех боссов
вместе. Атака — соло-бой как в подземелье, но босса за один бой не убить:
бой идёт, пока игрок жив, а босс с каждым раундом звереет, так что падает
даже воин. Нанесённый урон списывается с недельного запаса.

Награды только за убитого босса и только в воскресенье: доля урона от его
здоровья решает, какой сундук. Бить можно и после убийства — урон идёт
в зачёт, иначе быстрый кил в понедельник оставлял бы без сундука всех, кто
не успел.

Ничего не знает ни про Telegram, ни про базу.
"""

import json
import random
from dataclasses import asdict, dataclass
from datetime import date, datetime, time, timedelta

from bot.game.classes import CLASSES
from bot.game.combat import SKILL_SCOUT, Fighter, Move, RoundResult, Side, resolve_round
from bot.game.world import Finding

# Каждый раунд урон босса растёт на столько: так бой обязан кончиться.
ENRAGE = 1.15
# Предохранитель на случай неубиваемого игрока.
MAX_ROUNDS = 30

# Пассивка хиллера в бою с боссом. Обычная лечит после убитой твари, а тут
# тварь одна и не умирает — без своей пассивки хиллер был бы вдвое слабее.
HEALER_REGEN_EVERY = 3
HEALER_REGEN = 0.15

# Урон по боссу засчитывается с поправкой класса. Классы ровняли под
# подземелья, а бой «до смерти против звереющего» им не равен: хрупкий маг
# падает раньше, разбойник с уколом снимает больше всех. Без поправки доля
# урона, а с ней и сундук, зависели бы от класса. Подобрано симуляцией
# (tools/boss_sim.py): средний урон за атаку у классов почти везде в пределах
# ±15%, перекос остаётся только у новичков на тролле.
CLASS_DAMAGE = {"warrior": 1.15, "rogue": 0.76, "mage": 0.9, "healer": 1.45}

# Пороги доли урона от здоровья босса: (доля, сундук).
TIERS: tuple[tuple[float, str], ...] = (
    (0.35, "gold"),
    (0.15, "silver"),
    (0.01, "bronze"),
)
TIER_LABELS = {"gold": "🟨 золотой", "silver": "⬜ серебряный", "bronze": "🟫 бронзовый"}

SPAWN_TIME = time(12, 0)  # понедельник


@dataclass(frozen=True)
class Chest:
    exp: int
    coins: int
    trophy_chance: float


@dataclass(frozen=True)
class Boss:
    key: str
    icon: str
    title: str
    level: int            # на какой уровень рассчитан — для пометки на кнопке
    hp: int               # запас на неделю
    atk: int
    defense: int
    # Повадки по фазам: до 66% здоровья, до 33% и до конца.
    phases: tuple[tuple[int, int, int], tuple[int, int, int], tuple[int, int, int]]
    chests: dict[str, Chest]
    trophy: Finding

    @property
    def label(self) -> str:
        return f"{self.icon} {self.title}"

    def verdict(self, level: int) -> str:
        if level < self.level:
            return "☠️"
        if level > self.level + 3:
            return "✅"
        return "🎯"

    def phase(self, hp_left: int) -> int:
        """0, 1 или 2: по остатку недельного запаса. Добитый — последняя фаза."""
        share = max(hp_left, 0) / self.hp
        if share > 2 / 3:
            return 0
        if share > 1 / 3:
            return 1
        return 2

    def choose(self, hp_left: int, rng: random.Random) -> Move:
        return rng.choices([Move.STRIKE, Move.PARRY, Move.THRUST],
                           weights=self.phases[self.phase(hp_left)])[0]

    def fighter(self, round_no: int) -> Fighter:
        """Боец на раунд `round_no` (с нуля). Здоровья у него на бой хватит
        с запасом: запас недельный и считается отдельно."""
        atk = round(self.atk * ENRAGE ** round_no)
        return Fighter(name=self.title, hp=10 ** 9, hp_max=10 ** 9,
                       atk=atk, defense=self.defense)


BOSSES: tuple[Boss, ...] = (
    Boss(
        key="troll", icon="🧌", title="Болотный тролль", level=1,
        hp=75, atk=4, defense=2,
        # Сначала машет дубиной, потом прячется за неё, в конце тычет.
        phases=((50, 25, 25), (20, 55, 25), (25, 20, 55)),
        chests={
            "bronze": Chest(exp=5, coins=30, trophy_chance=0.0),
            "silver": Chest(exp=10, coins=60, trophy_chance=0.10),
            "gold": Chest(exp=20, coins=100, trophy_chance=0.25),
        },
        trophy=Finding("troll_tusk", "🦷 Клык тролля", stat="atk", bonus=1, limit=3),
    ),
    Boss(
        key="golem", icon="🗿", title="Каменный страж", level=3,
        hp=280, atk=7, defense=4,
        # Стоит стеной, потом бьёт кулаками, в ярости колет обломками.
        phases=((20, 55, 25), (55, 25, 20), (25, 20, 55)),
        chests={
            "bronze": Chest(exp=15, coins=60, trophy_chance=0.0),
            "silver": Chest(exp=30, coins=120, trophy_chance=0.10),
            "gold": Chest(exp=60, coins=200, trophy_chance=0.25),
        },
        trophy=Finding("golem_core", "🪨 Сердце голема", stat="defense", bonus=1,
                       hp_bonus=3, limit=3),
    ),
    Boss(
        key="devourer", icon="🐉", title="Пожиратель курганов", level=6,
        hp=1000, atk=11, defense=6,
        # Хлещет хвостом, потом закрывается крыльями, в конце рвёт как попало.
        phases=((25, 20, 55), (20, 55, 25), (45, 30, 25)),
        chests={
            "bronze": Chest(exp=40, coins=100, trophy_chance=0.0),
            "silver": Chest(exp=80, coins=200, trophy_chance=0.15),
            "gold": Chest(exp=150, coins=350, trophy_chance=1.0),
        },
        trophy=Finding("devourer_heart", "🐉 Сердце пожирателя", stat="atk", bonus=2,
                       hp_bonus=5, limit=3),
    ),
)

BOSSES_BY_KEY = {b.key: b for b in BOSSES}


def tier_for(damage: int, boss: Boss) -> str | None:
    share = damage / boss.hp
    return next((tier for need, tier in TIERS if share >= need), None)


# --- неделя -----------------------------------------------------------------


def week_of(now: datetime) -> str:
    """Неделя босса — дата её понедельника. До 12:00 понедельника босса нет,
    но неделя уже новая: прошлая закрывается в полночь на понедельник."""
    monday = now.date() - timedelta(days=now.weekday())
    return monday.isoformat()


def is_open(now: datetime) -> bool:
    """Можно ли сейчас бить: всё, кроме утра понедельника до появления."""
    return not (now.weekday() == 0 and now.time() < SPAWN_TIME)


def spawn_at(now: datetime) -> datetime:
    monday = date.fromisoformat(week_of(now))
    return datetime.combine(monday, SPAWN_TIME, tzinfo=now.tzinfo)


# --- атака ------------------------------------------------------------------


@dataclass
class AttackState:
    boss: str
    week: str
    hp: int
    hp_left: int          # остаток запаса босса на начало атаки
    cls: str = ""
    charges: int = 0
    round: int = 0
    dealt: int = 0
    done: bool = False
    # Ход босса, если его уже подсмотрела Разведка.
    boss_move: str = ""

    def dumps(self) -> str:
        return json.dumps(asdict(self), ensure_ascii=False)

    @classmethod
    def loads(cls, raw: str) -> "AttackState":
        return cls(**json.loads(raw))

    @property
    def boss_hp_now(self) -> int:
        """Остаток запаса глазами игрока: без чужих атак, идущих параллельно."""
        return max(self.hp_left - self.dealt, 0)


def start(boss: Boss, week: str, hp: int, hp_left: int, cls: str) -> AttackState:
    return AttackState(boss=boss.key, week=week, hp=hp, hp_left=hp_left,
                       cls=cls, charges=CLASSES[cls].charges)


def can_use_skill(state: AttackState) -> bool:
    return state.charges > 0 and not state.done


def scout(state: AttackState, boss: Boss, rng: random.Random) -> Move:
    state.charges -= 1
    if not state.boss_move:
        state.boss_move = boss.choose(state.boss_hp_now, rng).value
    return Move(state.boss_move)


def fight_round(state: AttackState, player: Fighter, boss: Boss, move: Move | None,
                rng: random.Random, use_skill: bool = False) -> RoundResult:
    """Один обмен ударами. Урон по боссу копится в state.dealt."""
    their = Move(state.boss_move) if state.boss_move else boss.choose(state.boss_hp_now, rng)
    state.boss_move = ""

    skill = None
    if use_skill:
        skill = CLASSES[state.cls].skill
        assert skill != SKILL_SCOUT, "Разведка — не действие в раунде"
        state.charges -= 1

    enemy = boss.fighter(state.round)
    result = resolve_round(player, enemy, move, their, rng,
                           side_a=Side(cls=state.cls, skill=skill))
    credited = round(result.damage_to_b * CLASS_DAMAGE[state.cls])
    result.damage_to_b = credited
    state.dealt += credited
    state.round += 1

    if state.cls == "healer" and player.hp > 0 and state.round % HEALER_REGEN_EVERY == 0:
        player.hp = min(player.hp_max, player.hp + round(player.hp_max * HEALER_REGEN))
    state.hp = player.hp

    if state.hp <= 0 or state.round >= MAX_ROUNDS:
        state.done = True
    return result
