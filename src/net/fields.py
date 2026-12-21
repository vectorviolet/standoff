"""The one place that says what a value from the wire may look like.

Used by `net.validate` (messages) and the `from_dict` decoders in
`net.player_info` / `net.room` (objects), so both apply the same limits. Every
check is a plain comparison that can't raise: a range check comes before any
`math` call, so a huge integer (`10**400`) is just "out of range" and never an
OverflowError, and NaN fails every comparison. Limits are far above anything the
game produces and far below what overflows a square, a Rect or a rotation.
"""

from __future__ import annotations

import re
import unicodedata
from typing import Any

from util.constants import WEAPONS, ZOMBIE_KINDS

# World coordinates in pixels. The largest shipped map is 100 x 100 tiles of 64
# px (6400); this is about 15 times that.
MAX_COORD = 100_000
# Angles in degrees (any number of turns is fine; this keeps rotate() safe).
MAX_ANGLE = 100_000
# Ids (players, rooms, mobs) and the other small integers.
MAX_ID = 2**31 - 1
# Hit points and damage.
MAX_HP = 1_000_000
# A mob's or player's size factor.
MAX_SIZE = 64
# A player name, in characters. The name field itself has no limit; this is
# several times longer than a name that fits next to the room slots.
NAME_MAX = 32
# Coins, a wave number and one item's purchase count.
MAX_COINS = 1_000_000_000
MAX_WAVE = 1_000_000
MAX_PURCHASES = 100_000
# The pause between waves in milliseconds (an hour is far above any setting).
MAX_BREAK_MS = 3_600_000
# A shop item's name, a refusal's reason.
MAX_TAG = 32
# Barricades in one BARRICADES message (the room's cap is far below).
MAX_BARRICADES = 100
# A tile's column or row on the wire: 0 up to this (the largest map is 100 tiles), or -1 for
# the one off the map's edge a player can face.
MAX_CELL = 1000
# Bases in one room (the shipped maps have a handful).
MAX_BASES = 32


_MAP_NAME = re.compile(r"[A-Za-z0-9_-]{1,32}")


def is_map_name(value: Any) -> bool:
    """A plain map name (assets/maps/<name>.tmx): letters, digits, _ and -."""
    return isinstance(value, str) and _MAP_NAME.fullmatch(value) is not None


def is_zombie_kind(value: Any) -> bool:
    """A zombie type the game has (`util.constants.ZOMBIE_KINDS`)."""
    return isinstance(value, str) and value in ZOMBIE_KINDS


def is_weapon(value: Any) -> bool:
    """A weapon the game has (`util.constants.WEAPONS`)."""
    return isinstance(value, str) and value in WEAPONS


def is_int(value: Any, low: int = 0, high: int = MAX_ID) -> bool:
    """An integer (not a bool) in [low, high]."""
    return (
        isinstance(value, int) and not isinstance(value, bool) and low <= value <= high
    )


def is_number(value: Any, limit: float = MAX_COORD) -> bool:
    """A finite int or float with abs(value) <= limit (NaN and inf fail)."""
    return (
        isinstance(value, (int, float))
        and not isinstance(value, bool)
        and -limit <= value <= limit
    )


def is_point(value: Any) -> bool:
    """Two numbers within MAX_COORD, as a list or tuple."""
    return (
        isinstance(value, (list, tuple))
        and len(value) == 2
        and is_number(value[0])
        and is_number(value[1])
    )


def is_cell(value: Any) -> bool:
    """A tile as (column, row): two integers from -1 to MAX_CELL, as a list or tuple."""
    return (
        isinstance(value, (list, tuple))
        and len(value) == 2
        and is_int(value[0], -1, MAX_CELL)
        and is_int(value[1], -1, MAX_CELL)
    )


def is_angle(value: Any) -> bool:
    return is_number(value, MAX_ANGLE)


def clean_name(value: Any, default: str) -> str:
    """`value` as a player name: control and format characters (nulls, newlines,
    bidi marks) removed, trimmed, cut to NAME_MAX; `default` when nothing is left
    or `value` isn't text."""
    if not isinstance(value, str):
        return default
    kept = "".join(
        c for c in value if unicodedata.category(c) not in ("Cc", "Cf", "Cs")
    )
    return kept.strip()[:NAME_MAX].strip() or default
