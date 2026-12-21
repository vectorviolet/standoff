"""The zombie types: what a wave is made of and what each type is worth.

Pure rules with no pygame and no sockets. The numbers are `ZOMBIE_KINDS` and
`BOSS_EVERY_WAVES` in `util.constants`; a type travels on the wire as its name.
"""

from __future__ import annotations

from util.constants import (
    BOSS_EVERY_WAVES,
    DEFAULT_ZOMBIE_KIND,
    ZOMBIE_KINDS,
    ZombieKind,
)


def kind_of(name: str) -> ZombieKind:
    """The stats of the type called `name` (raises KeyError for an unknown one)."""
    return ZOMBIE_KINDS[name]


def known_kind(name: object) -> str:
    """`name` if it is a zombie type, else the normal one (a server that sends no type)."""
    return (
        name if isinstance(name, str) and name in ZOMBIE_KINDS else DEFAULT_ZOMBIE_KIND
    )


def has_boss(wave: int) -> bool:
    """Whether wave `wave` brings a boss: every BOSS_EVERY_WAVES-th one."""
    return wave % BOSS_EVERY_WAVES == 0


def wave_mix(wave: int, size: int) -> dict[str, int]:
    """How many zombies of each type wave `wave` sends, for `size` zombies without the
    boss: a type with `share` of them from its first wave on, the rest normal, and one
    boss on top of a boss wave."""
    mix = {name: 0 for name in ZOMBIE_KINDS}
    for name, kind in ZOMBIE_KINDS.items():
        if kind.share > 0 and 0 < kind.from_wave <= wave:
            mix[name] = round(kind.share * size)
    mix[DEFAULT_ZOMBIE_KIND] = size - sum(mix.values())
    if has_boss(wave):
        mix["boss"] = 1
    return mix
