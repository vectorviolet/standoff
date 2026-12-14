from __future__ import annotations

import pygame
import random

from util.constants import MAX_ROOM_SIZE, SPAWN_RATE, TILE_WIDTH, TILE_HEIGHT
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

        # Mob spawner
        self.mob_id = 0
        self.last_spawn = 0

    # Roster management. The room owns base-slot assignment because it owns
    # base_points; PlayerInfo just carries the resulting back-ref. Callers guard
    # capacity (len(room) < room.size) before add_player, so the slot search
    # below always finds a free number.
    def add_player(self, player: PlayerInfo, is_ruler: bool) -> None:
        player.is_ready = is_ruler
        player.is_ruler = is_ruler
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

    def handle_spawner(self, spawn_func) -> None:
        now = pygame.time.get_ticks()

        if now - self.last_spawn >= SPAWN_RATE:
            for player in self:
                if not player.alive:
                    continue  # dead players stop attracting mobs: no wave at their base
                assert player.base_point is not None  # set by add_player
                self.mob_id += 1
                spawn_point = (
                    player.base_point[0]
                    + random.choice([-1, +1])
                    * random.randint(10 * TILE_WIDTH, 20 * TILE_WIDTH),
                    player.base_point[1]
                    + random.choice([-1, +1])
                    * random.randint(10 * TILE_HEIGHT, 20 * TILE_HEIGHT),
                )
                mob_info = MobInfo(self.mob_id, self, player.base_point, spawn_point)

                if self.is_online:
                    spawn_func(self, mob_info)

                else:
                    spawn_func(mob_info)

            self.last_spawn = now

    def update(self, spawn_func) -> None:
        self.handle_spawner(spawn_func)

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
