from __future__ import annotations

import pygame
import random
import threading

from collections.abc import Iterable

from gameplay.barricades import (
    REASON_NONE_CARRIED,
    Barricades,
    Cell,
)
from gameplay import economy
from gameplay.economy import Economy
from gameplay.pathfinding import Outpost
from gameplay.waves import WaveClock, zombie_hp, zombie_speed_scale
from util.constants import (
    DEFAULT_ZOMBIE_KIND,
    CORE_MAX_HP,
    ATTACK_REACH_BASE,
    CORE_SIZE,
    MAX_ROOM_SIZE,
    SHOP_ITEMS,
    SHOP_ONE_TIME,
    SHOP_REPAIR_HP,
    TILE_WIDTH,
    TILE_HEIGHT,
)
from net.fields import MAX_BASES, is_int, is_map_name
from net.player_info import PlayerInfo, MobInfo, _require, _as_point


def _as_started(value) -> bool:
    """The wire's ``started`` flag (a 0.2.1 server does not send it)."""
    if not isinstance(value, bool):
        raise ValueError(f"started must be a boolean, got {value!r}")
    return value


class Room(list[PlayerInfo]):
    def __init__(
        self,
        room_id,
        map_name,
        base_points: dict[int, tuple],
        is_online=True,
        is_public=True,
        outpost: Outpost | None = None,
    ) -> None:
        super().__init__()

        if not pygame.get_init():
            pygame.init()

        self.id = room_id
        self.size = min(MAX_ROOM_SIZE, len(base_points))
        self.map_name = map_name
        self.base_points = base_points
        self.is_online = is_online
        # Public rooms appear in the room browser (LIST_ROOMS); private ones are
        # reachable only by typing their id. Listen-server games default public so
        # a LAN friend who connects sees the host's room without knowing its id.
        self.is_public = is_public
        # True once the match has started, so a player who joins (or readies up)
        # afterwards can be dropped straight into the game in progress instead of
        # being stranded in the lobby. Server-authoritative; sent to the clients,
        # whose room button depends on it (ready/unready or join game).
        self.started = False

        # The shared base of a map that has one (the Outpost), with the zombie
        # entrances; None for a map with a base per player. Server and offline only:
        # a client reads them from its own copy of the map, so they never cross the
        # wire. The base's HP is owned by whoever simulates the room (the server, or
        # the offline match) and reaches online clients in BASE_HP messages.
        self.outpost = outpost
        self.core_hp = CORE_MAX_HP
        self._core_lock = (
            threading.Lock()
        )  # the sim thread hurts it, a buyer repairs it
        # Milliseconds the match has run (counted by the simulation, not wall time,
        # so a paused offline match does not count the pause).
        self.survived_ms = 0.0

        # The match's waves, and the coins and purchases of its players (server and
        # offline: a client only shows what the server tells it).
        self.waves = WaveClock()
        self.economy = Economy()
        # The barricades standing in the match (#49): the server's, or the offline match's.
        # Whoever simulates the room binds the map's Navigator (`Barricades.bind`).
        self.barricades = Barricades()
        self.mob_id = 0

    # Roster management. The room owns base-slot assignment because it owns
    # base_points; PlayerInfo just carries the resulting back-ref. Callers guard
    # capacity (len(room) < room.size) before add_player, so the slot search
    # below always finds a free number.
    def add_player(self, player: PlayerInfo, is_ruler: bool) -> None:
        player.is_ready = is_ruler
        player.is_ruler = is_ruler
        player.in_match = not self.started  # a match in progress waits for JOIN_GAME
        player.room = self
        # Take the first base point not already claimed by a room mate (len()-based
        # numbering breaks when a player leaves and another joins). Compute over
        # the current members before appending, so the new player can't exclude
        # its own (still-unset) slot.
        used = {mate.base_number for mate in self if mate.base_number is not None}
        player.base_number = next(
            number for number in self.base_points if number not in used
        )
        player.base_point = self.base_points[player.base_number]
        player.position = player.base_point
        self.append(player)

    def remove_player(self, player: PlayerInfo) -> None:
        self.remove(player)
        player.room = None

    @property
    def has_core(self) -> bool:
        return self.outpost is not None

    @property
    def core_point(self) -> tuple[float, float]:
        assert self.outpost is not None, "this map has no shared base"
        return self.outpost.core

    @property
    def core_destroyed(self) -> bool:
        return self.has_core and self.core_hp <= 0

    def core_rect(self) -> pygame.Rect:
        rect = pygame.Rect(0, 0, CORE_SIZE, CORE_SIZE)
        rect.center = (round(self.core_point[0]), round(self.core_point[1]))
        return rect

    def reaches_core(self, box: pygame.Rect) -> bool:
        """True if a zombie's box touches the shared base (ATTACK_REACH_BASE px of slack)."""
        return (
            self.core_rect()
            .inflate(2 * ATTACK_REACH_BASE, 2 * ATTACK_REACH_BASE)
            .colliderect(box)
        )

    def damage_core(self, amount: int) -> None:
        """Take `amount` off the base's HP, which never goes below 0."""
        assert self.has_core, "this map has no shared base"
        with self._core_lock:
            self.core_hp = max(0, self.core_hp - amount)

    def reset_core(self) -> None:
        """A fresh match: full base HP and a clean clock."""
        self.core_hp = CORE_MAX_HP
        self.survived_ms = 0.0

    def reset_match(self) -> None:
        """A fresh match: the base whole, the clock at 0, wave 1 next, nobody has coins."""
        self.reset_core()
        self.waves = WaveClock()
        self.economy.reset()
        self.barricades.clear()
        for player in self:
            player.in_match = True  # a new match starts with everyone in the room

    def buy(self, player_id: int, item: str) -> str:
        """The player buys `item` from the shop. Returns "" when it is bought, else why not:
        "unknown" (no such item), "break" (the shop is open between waves only),
        "unavailable" (a repair on a map with no shared base), "full" (the base is whole),
        "owned" (a weapon the buyer has) or "coins". Nothing changes on a refusal. A bought
        weapon goes into the buyer's hand."""
        if item not in SHOP_ITEMS:
            return "unknown"
        if not self.waves.in_break:
            return "break"
        if (
            item in SHOP_ONE_TIME
            and economy.bought(self.economy.counts(player_id), item) > 0
        ):
            return "owned"
        if item != "repair":
            return "" if self.economy.spend(player_id, item) else "coins"
        if not self.has_core:
            return "unavailable"
        # The full-base check, the payment and the repair are one step: two buyers can't
        # both pay for the same missing HP. (Lock order: core, then the economy's own.)
        with self._core_lock:
            if self.core_hp >= CORE_MAX_HP:
                return "full"
            if not self.economy.spend(player_id, item):
                return "coins"
            self.core_hp = min(CORE_MAX_HP, self.core_hp + SHOP_REPAIR_HP)
        return ""

    def place_barricade(
        self,
        player_id: int,
        cell: Cell,
        players: Iterable[pygame.Rect] = (),
        zombies: Iterable[pygame.Rect] = (),
    ) -> str:
        """The player places one carried barricade on `cell`. Returns "" when it is placed, else
        why not (`gameplay.barricades.REASONS`). The tile is checked first: a refusal leaves the
        barricade in the player's hands. `players` and `zombies` are the living ones' boxes."""
        with self.barricades.lock:
            if economy.bought(self.economy.counts(player_id), "barricade") <= 0:
                return REASON_NONE_CARRIED
            reason = self.barricades.refusal(cell, players, zombies)
            if reason:
                return reason
            if not self.economy.use(player_id, "barricade"):
                return REASON_NONE_CARRIED
            self.barricades.add(cell)
        return ""

    def _spawn_one(
        self, spawn_func, wave: int, kind: str = DEFAULT_ZOMBIE_KIND
    ) -> bool:
        """Send one zombie of wave `wave` and type `kind` in: at an edge entrance of a map with a shared
        base, else near a living player's own base. False when nobody is alive to come for."""
        if self.outpost is not None:
            target = self.outpost.core
            spawn_point = random.choice(self.outpost.entrances)
        else:
            living = [player for player in self if player.alive]
            if not living:
                return False  # dead players stop attracting mobs: no wave at their base
            player = random.choice(living)
            assert player.base_point is not None  # set by add_player
            target = player.base_point
            spawn_point = (
                target[0]
                + random.choice([-1, +1])
                * random.randint(10 * TILE_WIDTH, 20 * TILE_WIDTH),
                target[1]
                + random.choice([-1, +1])
                * random.randint(10 * TILE_HEIGHT, 20 * TILE_HEIGHT),
            )
        self.mob_id += 1
        mob_info = MobInfo(self.mob_id, self, target, spawn_point)
        mob_info.kind = kind
        mob_info.hp = mob_info.max_hp = zombie_hp(wave, kind)
        mob_info.speed_scale = zombie_speed_scale(wave, kind)
        self._send_spawn(spawn_func, mob_info)
        return True

    def _send_spawn(self, spawn_func, mob_info) -> None:
        if self.is_online:
            spawn_func(self, mob_info)
        else:
            spawn_func(mob_info)

    def update(self, spawn_func, dt_ms: float, zombies_alive: int) -> None:
        """Run the match's waves for `dt_ms` of play. `spawn_func` takes (room, mob) online
        and just the mob offline; `zombies_alive` counts the room's zombies before this call."""
        self.waves.update(
            dt_ms,
            len(self),
            zombies_alive,
            lambda wave, kind: self._spawn_one(spawn_func, wave, kind),
            self._living_ids(),
        )

    def _living_ids(self) -> list[int]:
        """The players who can be ready: alive and in the match (not still in the lobby)."""
        return [player.id for player in self if player.alive and player.in_match]

    def set_wave_ready(self, player_id: int, ready: bool) -> bool:
        """A living player says they are (or are not) ready for the next wave; False when
        there is no break to skip or the player is not a living member of the room."""
        if player_id not in self._living_ids():
            return False
        return self.waves.set_ready(player_id, ready)

    def ready_status(self) -> tuple[tuple[int, ...], int]:
        """(ids of the ready players, how many players are living) of the break now running;
        ((), 0) outside one."""
        if not self.waves.in_break:
            return ((), 0)
        living = self._living_ids()
        return (tuple(sorted(self.waves.ready.intersection(living))), len(living))

    # Wire form (TypedJSONCodec). base_points is dict[int, tuple]; JSON can't keep
    # int keys or tuples, so it travels as [[number, [x, y]], ...] and is rebuilt
    # to dict[int, tuple]. Players are serialized without their room back-ref to
    # break the cycle, then re-pointed at this room on the way in.
    def to_dict(self) -> dict:
        return {
            "__type__": "Room",
            "id": self.id,
            "map_name": self.map_name,
            "size": self.size,
            "is_online": self.is_online,
            "is_public": self.is_public,
            "started": self.started,
            "base_points": [
                [number, list(point)] for number, point in self.base_points.items()
            ],
            "players": [player.to_dict(include_room=False) for player in self],
        }

    @classmethod
    def from_dict(cls, data: dict) -> "Room":
        # Decodes bytes from a possibly hostile peer: every malformed shape must
        # degrade to ValueError (a dropped message), never KeyError/TypeError
        # (a crashed decode thread). See the guards in player_info.py.
        entries = data.get("base_points", [])
        if not isinstance(entries, list) or len(entries) > MAX_BASES:
            raise ValueError("base_points must be a short list")
        base_points = {}
        for entry in entries:
            if not isinstance(entry, (list, tuple)) or len(entry) != 2:
                raise ValueError(f"malformed base_points entry {entry!r}")
            number, point = entry
            if not is_int(number):
                raise ValueError(f"base number must be an integer, got {number!r}")
            base_points[number] = _as_point(point)

        room_id = _require(data, "id")
        map_name = _require(data, "map_name")
        if not is_int(room_id):
            raise ValueError(f"room id must be an integer, got {room_id!r}")
        if not is_map_name(map_name):
            raise ValueError(f"not a map name: {map_name!r}")
        players = data.get("players", [])
        if not isinstance(players, list):
            raise ValueError("room players must be a list")
        room = cls(
            room_id,
            map_name,
            base_points,
            data.get("is_online", True),
            data.get("is_public", True),
        )
        room.started = _as_started(data.get("started", False))
        for player in players:  # already PlayerInfo (object_hook)
            if not isinstance(player, PlayerInfo):
                raise ValueError(
                    f"room players must be PlayerInfo, got {type(player).__name__}"
                )
            player.room = room
            room.append(player)
        return room
