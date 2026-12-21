from __future__ import annotations

from typing import TYPE_CHECKING, Any

if TYPE_CHECKING:
    from net.room import Room

from net.fields import (
    MAX_HP,
    MAX_ID,
    MAX_SIZE,
    clean_name,
    is_int,
    is_number,
    is_point,
    is_zombie_kind,
)
from gameplay.attack import NO_PLAYER, Attack
from gameplay.zombies import kind_of
from util.constants import (
    ATTACK_COOLDOWN_MS,
    CHARACTER_LIST,
    DEFAULT_ZOMBIE_KIND,
    MOB_MAX_HP,
)


def known_character(name: object) -> str:
    """`name` if it is a character the game has art for, else the default (the
    first of CHARACTER_LIST). An unknown or blank one would otherwise reach the
    asset lookup and close the game."""
    return (
        name if isinstance(name, str) and name in CHARACTER_LIST else CHARACTER_LIST[0]
    )


# --- Wire-decoding guards ------------------------------------------------------
# from_dict runs inside the codec's json.loads(object_hook=...) on bytes from a
# possibly hostile peer. A raw data["id"] / tuple(data["position"]) would raise
# KeyError/TypeError, which json.loads propagates straight up and crashes the
# decode thread. Protocol.recv only catches ValueError (-> ProtocolError, a
# cleanly dropped message), so these helpers funnel every "malformed payload"
# case into ValueError. The promise in wire.py ("a peer can send bad data but
# never run code") only holds if bad data degrades to a dropped message.


def _require(data: dict, key: str) -> Any:
    """Return a mandatory wire field, or raise ValueError if it's absent."""
    if not isinstance(data, dict) or key not in data:
        raise ValueError(f"wire payload missing required field {key!r}")
    return data[key]


def _as_point(value) -> tuple:
    """Coerce a wire ``[x, y]`` back into a numeric ``(x, y)`` tuple.

    JSON has no tuples, so points arrive as 2-element lists; a hostile/buggy peer
    could send the wrong shape, non-numbers, NaN, infinity or a coordinate far
    outside any map (net.fields.MAX_COORD), so validate rather than trust.
    """
    if not is_point(value):
        raise ValueError(f"expected an [x, y] point inside the world, got {value!r}")
    return (value[0], value[1])


def _opt_point(value) -> tuple | None:
    """_as_point, but a nullable field: None passes through untouched."""
    return None if value is None else _as_point(value)


class PlayerInfo:
    name: str  # set via set_name(), which __init__ calls
    character_name: str  # set via set_character_name(), which __init__ calls
    position: tuple
    room: Room | None
    base_number: int | None
    base_point: tuple | None

    def __init__(self, player_id=1, address=(0, 0), name="", character_name="") -> None:
        self.id = player_id
        self.address = self.IP, self.PORT = address
        self.size = 1
        self.set_name(name)
        self.set_character_name(character_name)

        # Latest center the client reported (UPDATE_PLAYER); the server reads it
        # to steer mobs toward players. Seeded to the spawn base by Room.add_player.
        self.position = (0, 0)
        self.alive = True  # client reports this; mobs ignore dead players
        # Server only: whether the player is in the running match. One who joined the room of a
        # match in progress is not until JOIN_GAME, so they don't hold up the wave skip.
        self.in_match = True

        # Room membership — populated by Room.add_player(), cleared by
        # Room.remove_player(). PlayerInfo just holds the back-ref; the room owns
        # the roster logic (base-slot assignment, ruler handover).
        self.room = None
        self.is_ready = False
        self.is_ruler = False
        self.base_number = None
        self.base_point = None

    def set_name(self, name: str) -> None:
        self.name = name

    def set_character_name(self, name: str) -> None:
        self.character_name = name

    # Wire form (TypedJSONCodec). Tuples become lists and dict keys become strings
    # over JSON, so to_dict/from_dict coerce back. `include_room` breaks the
    # PlayerInfo<->Room cycle: the player the server sends carries the whole room,
    # but the players listed *inside* that room are serialized without it.
    def to_dict(self, include_room: bool = True) -> dict:
        data = {
            "__type__": "PlayerInfo",
            "id": self.id,
            "name": self.name,
            "character_name": self.character_name,
            "base_number": self.base_number,
            "base_point": list(self.base_point)
            if self.base_point is not None
            else None,
            "is_ready": self.is_ready,
            "is_ruler": self.is_ruler,
            "size": self.size,
            "position": list(self.position),
            "alive": self.alive,
        }
        if include_room and self.room is not None:
            data["room"] = self.room.to_dict()
        return data

    @classmethod
    def from_dict(cls, data: dict) -> "PlayerInfo":
        player_id = _require(data, "id")
        if not is_int(player_id):
            raise ValueError(f"player id must be an integer, got {player_id!r}")
        player = cls(
            player_id,
            name=clean_name(data.get("name"), f"Player {player_id}"),
            character_name=known_character(data.get("character_name")),
        )
        base_number = data.get("base_number")
        if base_number is not None and not is_int(base_number, 0, MAX_ID):
            raise ValueError(f"base number must be an integer, got {base_number!r}")
        player.base_number = base_number
        player.base_point = _opt_point(data.get("base_point"))
        player.is_ready = bool(data.get("is_ready", False))
        player.is_ruler = bool(data.get("is_ruler", False))
        size = data.get("size", 1)
        if not is_int(size, 1, MAX_SIZE):
            raise ValueError(f"size must be a small integer, got {size!r}")
        player.size = size
        player.position = _as_point(data.get("position", (0, 0)))
        player.alive = bool(data.get("alive", True))
        # Already a Room (object_hook ran on the nested dict) or absent. A peer
        # could send a dict that isn't a tagged Room; reject it rather than store
        # a half-object the game logic will choke on later. Local import to dodge
        # the room <-> player_info import cycle.
        room = data.get("room")
        if room is not None:
            from net.room import Room

            if not isinstance(room, Room):
                raise ValueError(
                    f"expected a Room for 'room', got {type(room).__name__}"
                )
        player.room = room
        return player


class MobInfo:
    def __init__(self, mob_id, room, target_base, position, target_player=None) -> None:
        (
            self.id,
            self.room,
            self.target_base,
            self.position,
            self.size,
            self.target_player,
        ) = mob_id, room, target_base, position, 1, target_player
        # Server-authoritative; clients display, don't decide. max_hp is what a full
        # bar means: it grows with the wave (gameplay.waves.zombie_hp).
        self.hp = self.max_hp = MOB_MAX_HP
        # Which zombie type this is (util.constants.ZOMBIE_KINDS); it travels in SPAWN.
        self.kind = DEFAULT_ZOMBIE_KIND
        # Server and offline only (a client's zombie follows the server's positions):
        # what the zombie's speed is multiplied by (gameplay.waves.zombie_speed_scale).
        self.speed_scale = 1.0
        # Server only: this zombie's attack state (see the `attack` property).
        self._attack: Attack | None = None
        # Server only: the player this zombie chases (NO_PLAYER: it heads for a base); sent
        # with its attack state so the clients hit that player.
        self.attack_player = NO_PLAYER

    @property
    def attack(self) -> Attack:
        """Server only: the zombie's chase -> wind-up -> hit -> cooldown, made when first
        asked, so it uses the type the zombie was given (`kind` is set after the zombie is)."""
        if self._attack is None:
            self._attack = Attack(kind_of(self.kind).windup_ms, ATTACK_COOLDOWN_MS)
        return self._attack

    # Wire form (TypedJSONCodec). The client only needs id/position/size/target_base
    # to spawn a mob; room/target_player are server-only, so they don't cross.
    def to_dict(self) -> dict:
        return {
            "__type__": "MobInfo",
            "id": self.id,
            "position": list(self.position),
            "size": self.size,
            "target_base": list(self.target_base)
            if self.target_base is not None
            else None,
            "hp": self.hp,
            "max_hp": self.max_hp,
            "kind": self.kind,
        }

    @classmethod
    def from_dict(cls, data: dict) -> "MobInfo":
        mob_id = _require(data, "id")
        if not is_int(mob_id):
            raise ValueError(f"mob id must be an integer, got {mob_id!r}")
        mob = cls(
            mob_id,
            None,
            _opt_point(data.get("target_base")),
            _as_point(_require(data, "position")),
        )
        size = data.get("size", 1)
        # 0.2.1 sends no max_hp: a full bar is the base HP.
        max_hp = data.get("max_hp", MOB_MAX_HP)
        hp = data.get("hp", max_hp)
        if not is_int(size, 1, MAX_SIZE):
            raise ValueError(f"size must be a small integer, got {size!r}")
        if not is_number(hp, MAX_HP):
            raise ValueError(f"hp must be a number, got {hp!r}")
        if not is_number(max_hp, MAX_HP) or max_hp <= 0:
            raise ValueError(f"max_hp must be a positive number, got {max_hp!r}")
        # 0.2.1 and the 0.3.0 servers before the types send no kind: a normal zombie.
        kind = data.get("kind", DEFAULT_ZOMBIE_KIND)
        if not is_zombie_kind(kind):
            raise ValueError(f"not a zombie type: {kind!r}")
        mob.size = size
        mob.kind = kind
        mob.hp = hp
        mob.max_hp = max_hp
        return mob
