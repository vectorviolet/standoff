"""Shape checks for the messages each side receives (#39 review).

The wire codec only guarantees JSON with known `__type__` objects; a message of
the right command can still carry the wrong values (`[2, [0, 0]]` for
UPDATE_PLAYER), and a peer can send anything. Each side checks a message here
before it uses or relays it, and logs and drops one that fails: the check says
what is wrong in a ValueError. Only shapes are checked, never wrapped in a broad
`except`, so a bug in our own handlers still shows.

Compatible with 0.2.1: the fourth UPDATE_PLAYER value (alive) is optional, and
blank names or characters pass (the server replaces them, see GameServer).
The primitives (ranges, names) are in `net.fields`, shared with the decoders.
"""

from __future__ import annotations

from typing import Any

from net.commands import Command
from net.fields import (
    MAX_BARRICADES,
    MAX_BASES,
    MAX_BREAK_MS,
    MAX_COINS,
    MAX_COORD,
    MAX_HP,
    MAX_ID,
    MAX_PURCHASES,
    MAX_TAG,
    MAX_WAVE,
    is_angle,
    is_cell,
    is_int,
    is_number,
    is_point,
    is_weapon,
)
from gameplay.attack import MAX_CODE, NO_PLAYER
from net.player_info import MobInfo, PlayerInfo
from util.constants import SHOP_ITEMS

# Raw text a client may send in SET_PLAYER (the server cleans and cuts it after).
MAX_RAW_TEXT = 256
# Rooms in a LIST_ROOMS reply, mobs in an UPDATE_MOBS tick.
MAX_ROOMS = 1000
MAX_MOBS = 10_000


def _need(ok: bool, what: str) -> None:
    if not ok:
        raise ValueError(what)


def split_envelope(message: Any) -> tuple[Any, Any]:
    """(command, value) of a message in the {command, value} shape."""
    _need(isinstance(message, dict), "not a {command, value} object")
    command = message.get("command")
    _need(isinstance(command, str), "command is not a string")
    return command, message.get("value")


def _player_update(value: Any) -> None:
    # [id, position, angle] or [id, position, angle, alive]
    _need(isinstance(value, (list, tuple)), "UPDATE_PLAYER is not a list")
    _need(len(value) in (3, 4), "UPDATE_PLAYER needs [id, position, angle(, alive)]")
    _need(is_int(value[0]), "player id is not an integer")
    _need(is_point(value[1]), "position is not two numbers inside the world")
    _need(is_angle(value[2]), "angle is not a number in range")
    _need(len(value) == 3 or isinstance(value[3], bool), "alive is not a boolean")


def base_number(key: Any) -> int | None:
    """A base number as sent: an int, or the digits of one (JSON turns the int
    keys of the base table into strings); None for anything else."""
    if is_int(key, 0, MAX_BASES):
        return key
    if isinstance(key, str) and key.isascii() and key.isdecimal() and len(key) <= 3:
        return int(key) if int(key) <= MAX_BASES else None
    return None


# Client messages that carry one short name: what is wrong when it is not.
_NAMES_FROM_CLIENT = {
    Command.BUY: "BUY needs the item's name as short text",
    Command.SET_WEAPON: "SET_WEAPON needs the weapon's name as short text",
}


def _check_action_from_client(command: str, value: Any) -> None:
    if command == Command.PLACE_BARRICADE:
        _need(is_cell(value), "PLACE_BARRICADE needs a tile (column, row)")
    else:
        _need(isinstance(value, bool), "SET_WAVE_READY needs true or false")


def check_from_client(command: str, value: Any, sender_id: int) -> None:
    """Raise ValueError if `value` is not what a client sends with `command`.
    A player id inside the message must be the sender's own."""
    if command == Command.SET_PLAYER:
        _need(
            isinstance(value, (list, tuple))
            and len(value) == 2
            and all(isinstance(s, str) and len(s) <= MAX_RAW_TEXT for s in value),
            "SET_PLAYER needs [name, character] as short text",
        )
    elif command == Command.JOIN_ROOM:
        _need(is_int(value), "room id is not an integer")
    elif command == Command.CREATE_ROOM:
        _need(
            isinstance(value, (list, tuple))
            and len(value) in (2, 3)
            and (len(value) == 2 or isinstance(value[2], bool)),
            "CREATE_ROOM needs (map name, base points(, is public))",
        )
        # The map name and the base numbers are checked against the map (and
        # refused with a reply) by GameServer.create_room.
        bases = value[1]
        _need(
            isinstance(bases, dict) and 0 < len(bases) <= MAX_BASES,
            "base points are not a small, non-empty table",
        )
        for number, point in bases.items():
            _need(base_number(number) is not None, "a base number is not valid")
            _need(is_point(point), "a base point is not two numbers inside the world")
    elif command == Command.SHOOT:
        _need(is_int(value) and value == sender_id, "SHOOT names another player")
    elif command == Command.UPDATE_PLAYER:
        _player_update(value)
        _need(value[0] == sender_id, "UPDATE_PLAYER names another player")
    elif command == Command.HIT_MOB:
        _need(
            isinstance(value, (list, tuple))
            and len(value) == 2
            and is_int(value[0])
            and is_number(value[1], MAX_HP)
            and value[1] > 0,
            "HIT_MOB needs (mob id, positive damage)",
        )
    elif command in (Command.PLACE_BARRICADE, Command.SET_WAVE_READY):
        _check_action_from_client(command, value)
    elif command in _NAMES_FROM_CLIENT:
        # An unknown item or weapon is not a bad message: the server answers it with a refusal
        # (BUY) or with what is in hand (SET_WEAPON).
        _need(
            isinstance(value, str) and 0 < len(value) <= MAX_TAG,
            _NAMES_FROM_CLIENT[command],
        )


# Messages from the server that carry one integer: (what is wrong, the largest value).
_SERVER_INTS = {
    Command.SET_PLAYER_COUNT: ("player count is not a count", MAX_ID),
    Command.BASE_HP: ("base HP is not a number in range", MAX_HP),
    Command.GAME_OVER: ("survived time is not a number in range", MAX_ID),
    Command.COINS: ("coins are not a number in range", MAX_COINS),
    Command.SHOOT: ("SHOOT does not carry an id", MAX_ID),
    Command.KILL_MOB: ("KILL_MOB does not carry an id", MAX_ID),
    Command.DISCONNECT: ("DISCONNECT does not carry an id", MAX_ID),
}


def check_from_server(command: str, value: Any) -> None:
    """Raise ValueError if `value` is not what the server sends with `command`.
    Objects (PlayerInfo, MobInfo, Room) were checked field by field when they
    were decoded (`net.player_info`, `net.room`)."""
    if command in _SERVER_INTS:
        what, high = _SERVER_INTS[command]
        _need(is_int(value, 0, high), what)
    elif command == Command.LIST_ROOMS:
        _need(
            isinstance(value, list) and len(value) <= MAX_ROOMS,
            "room list is not a short list",
        )
        for room in value:
            _need(
                isinstance(room, dict)
                and is_int(room.get("id"))
                and is_int(room.get("players"), 0, MAX_BASES)
                and is_int(room.get("size"), 0, MAX_BASES)
                and isinstance(room.get("started"), bool),
                "a listed room needs id, players, size and started",
            )
    elif command == Command.UPDATE_ROOM:
        _need(
            value is False or isinstance(value, PlayerInfo),
            "UPDATE_ROOM is neither a player nor False",
        )
    elif command == Command.SPAWN:
        _need(isinstance(value, MobInfo), "SPAWN is not a mob")
    elif command in (Command.UPDATE_MOBS, Command.MOB_ATTACKS):
        _check_mobs_from_server(command, value)
    elif command == Command.UPDATE_PLAYER:
        _player_update(value)
    else:
        _check_wave_loop_from_server(command, value)


def _check_mobs_from_server(command: str, value: Any) -> None:
    """The per-tick zombie messages: positions with HP, and the attack states."""
    _need(
        isinstance(value, list) and len(value) <= MAX_MOBS,
        f"{command} is not a list",
    )
    for mob in value:
        if command == Command.UPDATE_MOBS:
            _need(
                isinstance(mob, (list, tuple))
                and len(mob) == 3
                and is_int(mob[0])
                and is_point(mob[1])
                and is_number(mob[2], MAX_HP),
                "a mob update needs (id, position, hp)",
            )
        else:
            _need(
                isinstance(mob, (list, tuple))
                and len(mob) == 3
                and is_int(mob[0])
                and is_int(mob[1], 0, MAX_CODE)
                and is_int(mob[2], NO_PLAYER),
                "a mob attack needs (id, state code, player id)",
            )


def _check_wave_loop_from_server(command: str, value: Any) -> None:
    """The messages of the wave loop (waves, coins, purchases)."""
    if command == Command.WAVE:
        _need(
            isinstance(value, (list, tuple))
            and len(value) == 2
            and is_int(value[0], 0, MAX_WAVE)
            and is_int(value[1], 0, MAX_BREAK_MS),
            "WAVE needs (wave number, break milliseconds left)",
        )
    elif command == Command.WAVE_READY:
        _need(
            isinstance(value, (list, tuple))
            and len(value) == 2
            and isinstance(value[0], (list, tuple))
            and len(value[0]) <= MAX_BASES
            and all(is_int(player_id) for player_id in value[0])
            and is_int(value[1], 0, MAX_BASES)
            and len(set(value[0])) == len(value[0]) <= value[1],
            "WAVE_READY needs (ids of the ready players, how many are living)",
        )
    elif command == Command.UPGRADES:
        _need(
            isinstance(value, (list, tuple))
            and len(value) == 2
            and is_int(value[0])
            and isinstance(value[1], (list, tuple))
            and len(value[1]) == len(SHOP_ITEMS)
            and all(is_int(n, 0, MAX_PURCHASES) for n in value[1]),
            "UPGRADES needs (player id, one purchase count per shop item)",
        )
    elif command == Command.WEAPON:
        _need(
            isinstance(value, (list, tuple))
            and len(value) == 2
            and is_int(value[0])
            and is_weapon(value[1]),
            "WEAPON needs (player id, a weapon's name)",
        )
    elif command == Command.BARRICADES:
        _need(
            isinstance(value, (list, tuple)) and len(value) <= MAX_BARRICADES,
            "BARRICADES is not a short list",
        )
        for barricade in value:
            _need(
                isinstance(barricade, (list, tuple))
                and len(barricade) == 4
                and is_int(barricade[0])
                and is_int(barricade[1], 0, MAX_COORD)
                and is_int(barricade[2], 0, MAX_COORD)
                and is_int(barricade[3], 1, MAX_HP),
                "a barricade needs (id, column, row, hp)",
            )
    elif command == Command.PLACE_RESULT:
        _need(
            isinstance(value, str) and len(value) <= MAX_TAG,
            "PLACE_RESULT needs the reason as short text",
        )
    elif command == Command.PURCHASE_RESULT:
        _need(
            isinstance(value, (list, tuple))
            and len(value) == 2
            and all(isinstance(s, str) and len(s) <= MAX_TAG for s in value),
            "PURCHASE_RESULT needs (item, reason) as short text",
        )
