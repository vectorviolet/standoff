"""Shape checks for the messages each side receives (#39 review).

The wire codec only guarantees JSON with known `__type__` objects; a message of
the right command can still carry the wrong values (`[2, [0, 0]]` for
UPDATE_PLAYER), and a peer can send anything. Each side checks a message here
before it uses or relays it, and logs and drops one that fails: the check says
what is wrong in a ValueError. Only shapes are checked, never wrapped in a broad
`except`, so a bug in our own handlers still shows.

Compatible with 0.2.1: the fourth UPDATE_PLAYER value (alive) is optional, and
blank names or characters pass (the server replaces them, see GameServer).
"""

from __future__ import annotations

import math
from typing import Any

from net.commands import Command
from net.player_info import MobInfo, PlayerInfo

# A room has at most this many bases (the shipped maps have a handful).
MAX_BASES = 32


def _is_int(value: Any) -> bool:
    return isinstance(value, int) and not isinstance(value, bool)


def _is_number(value: Any) -> bool:
    return (
        isinstance(value, (int, float))
        and not isinstance(value, bool)
        and math.isfinite(value)
    )


def _is_point(value: Any) -> bool:
    return (
        isinstance(value, (list, tuple))
        and len(value) == 2
        and all(_is_number(n) for n in value)
    )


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
    _need(_is_int(value[0]), "player id is not an integer")
    _need(_is_point(value[1]), "position is not two finite numbers")
    _need(_is_number(value[2]), "angle is not a finite number")
    _need(len(value) == 3 or isinstance(value[3], bool), "alive is not a boolean")


def check_from_client(command: str, value: Any, sender_id: int) -> None:
    """Raise ValueError if `value` is not what a client sends with `command`.
    A player id inside the message must be the sender's own."""
    if command == Command.SET_PLAYER:
        _need(
            isinstance(value, (list, tuple))
            and len(value) == 2
            and all(isinstance(s, str) for s in value),
            "SET_PLAYER needs [name, character]",
        )
    elif command == Command.JOIN_ROOM:
        _need(_is_int(value), "room id is not an integer")
    elif command == Command.CREATE_ROOM:
        _need(
            isinstance(value, (list, tuple))
            and len(value) in (2, 3)
            and (len(value) == 2 or isinstance(value[2], bool)),
            "CREATE_ROOM needs (map name, base points(, is public))",
        )
        # The map name is checked (and refused with a reply) by GameServer.create_room.
        bases = value[1]
        _need(
            isinstance(bases, dict) and 0 < len(bases) <= MAX_BASES,
            "base points are not a small, non-empty table",
        )
        for number, point in bases.items():
            _need(
                _is_int(number) or (isinstance(number, str) and number.isdecimal()),
                "a base number is not an integer",
            )
            _need(_is_point(point), "a base point is not two finite numbers")
    elif command == Command.SHOOT:
        _need(value == sender_id and _is_int(value), "SHOOT names another player")
    elif command == Command.UPDATE_PLAYER:
        _player_update(value)
        _need(value[0] == sender_id, "UPDATE_PLAYER names another player")
    elif command == Command.HIT_MOB:
        _need(
            isinstance(value, (list, tuple))
            and len(value) == 2
            and _is_int(value[0])
            and _is_number(value[1])
            and value[1] > 0,
            "HIT_MOB needs (mob id, positive damage)",
        )


def check_from_server(command: str, value: Any) -> None:
    """Raise ValueError if `value` is not what the server sends with `command`."""
    if command == Command.SET_PLAYER_COUNT:
        _need(_is_int(value) and value >= 0, "player count is not a count")
    elif command == Command.LIST_ROOMS:
        _need(isinstance(value, list), "room list is not a list")
        for room in value:
            _need(
                isinstance(room, dict)
                and _is_int(room.get("id"))
                and _is_int(room.get("players"))
                and _is_int(room.get("size"))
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
    elif command == Command.UPDATE_MOBS:
        _need(isinstance(value, list), "UPDATE_MOBS is not a list")
        for mob in value:
            _need(
                isinstance(mob, (list, tuple))
                and len(mob) == 3
                and _is_int(mob[0])
                and _is_point(mob[1])
                and _is_number(mob[2]),
                "a mob update needs (id, position, hp)",
            )
    elif command == Command.UPDATE_PLAYER:
        _player_update(value)
    elif command in (Command.SHOOT, Command.KILL_MOB, Command.DISCONNECT):
        _need(_is_int(value), f"{command} does not carry an id")
