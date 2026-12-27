"""Game/lobby logic for the server, with no sockets in sight.

This is Layer 2: it owns players, rooms, and mobs, and it interprets the game
protocol (!JOIN_ROOM, !SHOOT, ...). It talks to the network only through a
BaseServer (Layer 1) via callbacks, and it never imports tkinter (Layer 3
subscribes to `on_status` if it wants a log). All the recv_all / struct / pickle
/ accept-loop / per-client-thread machinery lives down in the transport; what is
left here is purely "what should happen when a client says X".

Serialization note: the wire codec is built in `net.wire.make_protocol()` (shared
with the client). It's a JSON codec that round-trips PlayerInfo / Room / MobInfo
via their to_dict/from_dict, so a peer can never run code in our process the way
pickle allowed — this file is unaffected by the codec choice.
"""

from __future__ import annotations

import logging
import math
import threading
import time
from typing import Any, Callable, Iterable

import pygame

from gameplay.pathfinding import (
    Navigator,
    Outpost,
    load_map_bases,
    load_map_navigator,
    load_map_outpost,
)
from gameplay.attack import (
    NO_PLAYER,
    TARGET_BARRICADE,
    TARGET_BASE,
    TARGET_PLAYER,
    WINDUP,
)
from gameplay.barricades import REASON_DEAD, REASON_FAR, REASON_MATCH, within_reach
from gameplay.economy import bullet_damage
from gameplay.zombies import kind_of
from util.constants import (
    ATTACK_HOLD_PLAYER,
    ATTACK_REACH_BASE,
    ATTACK_REACH_PLAYER,
    MOB_HIT_RECT,
    SHOP_ONE_TIME,
    PLAYER_HIT_RECT,
    MOB_SPEEDS,
    RANGE_RADIUS,
    AVOID_RADIUS,
    MOB_SEPARATION,
)
from net.commands import Command
from net.fields import clean_name, is_map_name
from net.player_info import PlayerInfo, known_character
from util.constants import CHARACTER_LIST
from net.room import Room
from net.validate import base_number, check_from_client, split_envelope
from net.wire import make_protocol
from util.paths import resource_path
from pygamine import BaseServer, Connection

# How often the server pushes authoritative mob positions to a room (seconds).
MOB_SYNC_INTERVAL = 0.05


def _dist_sq(a, b) -> float:
    return (a[0] - b[0]) ** 2 + (a[1] - b[1]) ** 2


def load_room_navigator(map_name: str) -> Navigator:
    """The wall navigator for a lobby map name, read from assets/maps/<name>.tmx.

    The name arrives from a client, so only a plain file name is accepted.
    Raises ValueError for anything else (or a corrupt map) and FileNotFoundError for a missing one.
    """
    if not is_map_name(map_name):
        raise ValueError(f"invalid map name {map_name!r}")
    path = resource_path("assets", "maps", f"{map_name}.tmx")
    if not path.is_file():
        raise FileNotFoundError(f"no such map: {map_name!r}")
    return load_map_navigator(path)


def load_room_bases(map_name: str) -> dict[int, tuple[float, float]]:
    """The bases of a lobby map (see `load_room_navigator` for the name rules)."""
    if not is_map_name(map_name):
        raise ValueError(f"invalid map name {map_name!r}")
    path = resource_path("assets", "maps", f"{map_name}.tmx")
    if not path.is_file():
        raise FileNotFoundError(f"no such map: {map_name!r}")
    return load_map_bases(path)


def load_room_outpost(map_name: str) -> Outpost | None:
    """The shared base of a lobby map, None if it has one base per player (see
    `load_room_navigator` for the name rules)."""
    if not is_map_name(map_name):
        raise ValueError(f"invalid map name {map_name!r}")
    path = resource_path("assets", "maps", f"{map_name}.tmx")
    if not path.is_file():
        raise FileNotFoundError(f"no such map: {map_name!r}")
    return load_map_outpost(path)


def _base_of(player: PlayerInfo) -> tuple:
    """A room member's base point; Room.add_player sets it for every member."""
    assert player.base_point is not None
    return player.base_point


# A new connection must send a valid SET_PLAYER within this many seconds or it is closed
# (internet scanners on a public port, abandoned connects).
HANDSHAKE_TIMEOUT_S = 5.0


class GameServer:
    # See Game.reraise_handler_errors.
    reraise_handler_errors = False

    def __init__(
        self,
        on_status: Callable[[str], None] | None = None,
        navigator_loader: Callable[[str], Navigator] = load_room_navigator,
        bases_loader: Callable[[str], dict[int, tuple[float, float]]] = load_room_bases,
        outpost_loader: Callable[[str], Outpost | None] = load_room_outpost,
        handshake_timeout: float = HANDSHAKE_TIMEOUT_S,
    ) -> None:
        self._log = on_status or (lambda _msg: None)
        self._handshake_timeout = handshake_timeout
        # Builds a room's wall navigator from its map name (swapped out in tests).
        self._load_navigator = navigator_loader
        # The map's own bases, which a room's base numbers must be taken from.
        self._load_bases = bases_loader
        # The map's shared base and zombie entrances (None: a base per player).
        self._load_outpost = outpost_loader
        self._navigators: dict[int, Navigator] = {}  # room_id : its map's walls

        # Identity maps. A Connection is the network handle; PlayerInfo is the
        # game handle. We keep both directions plus the id-keyed dicts the rest
        # of the game logic expects.
        self._players_by_connection: dict[Connection, PlayerInfo] = {}
        self._connection_by_player_id: dict[int, Connection] = {}

        # Players that completed the handshake (a valid SET_PLAYER): only these are
        # counted and sent broadcasts. A connection that has not is "pending": it
        # is in the two maps above, but not here, and is closed after
        # `handshake_timeout` seconds.
        self.players: dict[int, PlayerInfo] = {}  # player_id : PlayerInfo
        self._handshake_timers: dict[Connection, threading.Timer] = {}
        self.room_list: dict[int, Room] = {}  # room_id   : Room
        self.mobs: dict[int, Any] = {}

        self._next_player_id = 0
        self._next_room_id = 0
        self._next_mob_id = 0  # server-global so mob ids never collide across rooms
        self._lock = threading.Lock()

        self._server: BaseServer | None = None

        # Command -> handler. Adding a message means adding a _cmd_* method and one
        # line here; _on_message itself never grows. Every handler takes the same
        # (player, value, connection) so dispatch stays uniform.
        self._handlers = {
            Command.SET_PLAYER: self._cmd_set_player,
            Command.JOIN_ROOM: self._cmd_join_room,
            Command.LIST_ROOMS: self._cmd_list_rooms,
            Command.CREATE_ROOM: self._cmd_create_room,
            Command.LEAVE_ROOM: self._cmd_leave_room,
            Command.GET_READY: self._cmd_get_ready,
            Command.GET_UNREADY: self._cmd_get_unready,
            Command.JOIN_GAME: self._cmd_join_game,
            Command.START_GAME: self._cmd_start_game,
            Command.SHOOT: self._cmd_shoot,
            Command.UPDATE_PLAYER: self._cmd_update_player,
            Command.HIT_MOB: self._cmd_hit_mob,
            Command.BUY: self._cmd_buy,
            Command.SET_WEAPON: self._cmd_set_weapon,
            Command.PLACE_BARRICADE: self._cmd_place_barricade,
            Command.SET_WAVE_READY: self._cmd_set_wave_ready,
            Command.DISCONNECT: self._cmd_disconnect,
        }

    def serve(self, address) -> None:
        """Build the transport, point its callbacks at us, and run. Blocking."""
        self._server = BaseServer(
            on_connect=self._on_connect,
            on_message=self._on_message,
            on_disconnect=self._on_disconnect,
            on_status=self._log,
            protocol=make_protocol(),
        )
        self._server.start(address)

    def close(self) -> None:
        if self._server:
            self._server.close()

    @property
    def is_running(self) -> bool:
        return self._server is not None and self._server.is_running

    def broadcast(self, command: str, value: Any = None) -> None:
        """Send a message to every connected player (used by the admin console)."""
        self._send(list(self.players.values()), command, value)

    def _send(
        self,
        players: PlayerInfo | Iterable[PlayerInfo],
        command: str,
        value: Any = None,
        exclude: Iterable[PlayerInfo] = (),
    ) -> None:
        """Send one message to one or many players, addressed by PlayerInfo.

        Accepts a single player or any iterable (including a Room), and resolves
        each to its Connection.
        """
        if isinstance(players, PlayerInfo):
            players = [players]

        excluded_ids = {p.id for p in exclude}
        message = {"command": command, "value": value}

        for player in list(players):
            if player.id in excluded_ids:
                continue
            connection = self._connection_by_player_id.get(player.id)
            if connection:
                connection.send(message)

    def _broadcast_player_count(self) -> None:
        self._send(
            list(self.players.values()), Command.SET_PLAYER_COUNT, len(self.players)
        )

    def _on_connect(self, connection: Connection) -> None:
        """A new connection is pending: it is not counted or sent anything until its
        first message, a valid SET_PLAYER, admits it (`_admit`)."""
        with self._lock:
            self._next_player_id += 1
            player_id = self._next_player_id
            player = PlayerInfo(
                player_id,
                connection.address,
                name=f"Player {player_id}",
                character_name=CHARACTER_LIST[0],
            )

            self._players_by_connection[connection] = player
            self._connection_by_player_id[player_id] = connection
            timer = threading.Timer(
                self._handshake_timeout, self._expire_handshake, (connection,)
            )
            timer.daemon = True
            self._handshake_timers[connection] = timer
        timer.start()

    def _expire_handshake(self, connection: Connection) -> None:
        # Whoever pops the connection's timer under the lock wins: either this (the
        # time is up) or _admit (the handshake arrived first).
        with self._lock:
            if self._handshake_timers.pop(connection, None) is None:
                return
            player = self._players_by_connection.get(connection)
        if player is not None:
            self._log(f"{player.IP}:{player.PORT} sent no handshake in time; closed.")
        connection.close()  # transport's _handle will run _on_disconnect

    def _admit(self, player: PlayerInfo, connection: Connection) -> None:
        """The player's first valid SET_PLAYER arrived: count and announce them,
        unless the handshake time ran out first (the connection is being closed)."""
        with self._lock:
            timer = self._handshake_timers.pop(connection, None)
            if timer is None:
                return
            self.players[player.id] = player
        timer.cancel()
        self._log(f"{player.IP}:{player.PORT} connected as player {player.id}.")
        self._log(f"Player count is now {len(self.players)}.")

        self._broadcast_player_count()
        self._send(player, Command.UPDATE_ROOM, player)

    def _on_disconnect(self, connection: Connection) -> None:
        with self._lock:
            player = self._players_by_connection.pop(connection, None)
            if player is None:
                return
            self._connection_by_player_id.pop(player.id, None)
            was_counted = self.players.pop(player.id, None) is not None
            timer = self._handshake_timers.pop(connection, None)
        if timer is not None:
            timer.cancel()
        if not was_counted:
            return  # never completed the handshake: nobody knew it was there

        if player.room:
            self.leave_room(player)

        self._send(list(self.players.values()), Command.DISCONNECT, player.id)
        self._broadcast_player_count()
        self._log(f"{player.name} ({player.IP}) disconnected.")
        self._log(f"Player count is now {len(self.players)}.")

    def _on_message(self, connection: Connection, message: Any) -> None:
        player = self._players_by_connection.get(connection)
        if player is None:
            return

        pending = player.id not in self.players
        try:
            command, value = split_envelope(message)
            check_from_client(command, value, player.id)
            if pending and command != Command.SET_PLAYER:
                raise ValueError(f"{command} before the SET_PLAYER handshake")
        except ValueError as exc:
            self._log(f"Dropped a bad message from {player.name} ({player.id}): {exc}")
            if pending:
                connection.close()  # not one of our clients
            return

        handler = self._handlers.get(command)
        if handler is None:
            self._log(f"Unknown command from {player.name}: {command!r}")
            return
        try:
            handler(player, value, connection)
        except Exception:
            # One bad message must not end the connection thread (and with it the
            # player's session); the tests re-raise to see our own bugs.
            if self.reraise_handler_errors:
                raise
            logging.exception("Handling %s from %s failed", command, player.name)
            self._log(f"Dropped {command} from {player.name} ({player.id}): it failed.")

    # Command handlers. All share the (player, value, connection) signature so
    # _on_message can dispatch them uniformly; each ignores the args it doesn't need.

    def _cmd_set_player(self, player: PlayerInfo, value, connection) -> None:
        player_name, character_name = value
        # Old clients (0.2.1) announce blanks; never hold an empty name or an
        # unknown character, as the match is built from them on every client. The
        # name is shown to the whole room: no control characters, a sane length.
        player.set_name(clean_name(player_name, f"Player {player.id}"))
        player.set_character_name(known_character(character_name))
        if player.id not in self.players:
            self._admit(player, connection)
        self._log(f"{player.name} ({player.id}) entered the lobby.")

    def _cmd_join_room(self, player: PlayerInfo, value, _connection) -> None:
        self._join_room(player, value)

    def _cmd_list_rooms(self, player: PlayerInfo, _value, _connection) -> None:
        # Reply with a lightweight summary of every public room (private rooms are
        # reachable only by id). The client renders these as the room browser; it
        # never needs the heavy Room payload (players, base_points) just to list.
        rooms = [
            self._room_summary(room)
            for room in self.room_list.values()
            if room.is_public
        ]
        self._send(player, Command.LIST_ROOMS, rooms)

    @staticmethod
    def _room_summary(room: Room) -> dict:
        return {
            "id": room.id,
            "map_name": room.map_name,
            "players": len(room),
            "size": room.size,
            "started": room.started,
        }

    def _cmd_create_room(self, player: PlayerInfo, value, _connection) -> None:
        try:
            self.create_room(*value)
        except (ValueError, OSError) as exc:  # bad or missing map name
            self._log(f"{player.name} ({player.id}) could not create a room: {exc}")
            self._send(player, Command.UPDATE_ROOM, False)
            return
        self.room_list[self._next_room_id].add_player(player, True)
        self._send(player, Command.UPDATE_ROOM, player)
        self._log(f"{player.name} ({player.id}) created room {self._next_room_id}.")

    def _cmd_leave_room(self, player: PlayerInfo, _value, _connection) -> None:
        self.leave_room(player)

    def _cmd_get_ready(self, player: PlayerInfo, _value, _connection) -> None:
        player.is_ready = True
        self._update_room_mates(player)

    def _cmd_get_unready(self, player: PlayerInfo, _value, _connection) -> None:
        player.is_ready = False
        self._update_room_mates(player)

    def _cmd_start_game(self, player: PlayerInfo, _value, _connection) -> None:
        room = player.room
        if room is None:
            self._log(f"{player.name} ({player.id}) sent START_GAME outside a room.")
            return
        if room.started:
            return  # a match is on: a second sim thread would double every zombie's step
        room.reset_match()
        room.started = True  # lets late joiners drop straight in (see _cmd_join_game)
        # Exactly the members who get START_GAME are in the match. A JOIN_ROOM handled after this
        # snapshot joins a started room and waits for JOIN_GAME; one handled before it is in it.
        members = list(room)
        for member in members:
            member.in_match = True
        self._send(members, Command.START_GAME)
        self._log(f"Room {room.id}: match started with {len(members)} players.")
        threading.Thread(target=self.handle_room, args=(room,), daemon=True).start()

    def _cmd_join_game(self, player: PlayerInfo, _value, _connection) -> None:
        # "Join Game" button. If the match is already running, drop this player in:
        # START_GAME builds their scene, then one SPAWN per live mob seeds the mobs
        # they missed (ongoing UPDATE_MOBS / UPDATE_PLAYER keep them in sync from
        # there). If it hasn't started, just ready up and wait for the ruler.
        room = player.room
        if room is None:
            return
        if room.started:
            player.in_match = True
            self._send(player, Command.START_GAME)
            if room.has_core:
                self._send(player, Command.BASE_HP, room.core_hp)
            self._send_wave(room, player)
            self._send(player, Command.WAVE_READY, self._ready_message(room))
            self._send(player, Command.COINS, room.economy.balance(player.id))
            for mate in room:
                self._send_upgrades(room, mate, player)
                self._send_weapon(room, mate, player)
            self._send_barricades(room, player)
            for mob in self._room_mobs(room):
                self._send(player, Command.SPAWN, mob)
        else:
            player.is_ready = True
            self._update_room_mates(player)

    def _cmd_shoot(self, player: PlayerInfo, value, _connection) -> None:
        room = player.room
        if room is None:
            return  # not in a room: nobody to relay to
        self._send(room, Command.SHOOT, value)

    def _cmd_update_player(self, player: PlayerInfo, value, _connection) -> None:
        # [id, position, angle, alive]; track position/alive so mobs chase only
        # living players, then relay to room mates unchanged.
        player.position = value[1]
        player.alive = value[3] if len(value) > 3 else True
        room = player.room
        if room is not None and room.started:
            player.in_match = True  # a client that reports its play is in the match
        if room is None:
            return  # not in a room: nobody to relay to
        self._send(room, Command.UPDATE_PLAYER, value)

    def _cmd_hit_mob(self, player: PlayerInfo, value, _connection) -> None:
        # The server owns mob HP: apply the reported damage, and if the mob dies,
        # drop it from the sim and tell the room so every client removes it.
        #
        # HIT_MOB arrives on a per-connection thread, so two clients reporting hits
        # on the same mob run this concurrently. Without the lock the read-modify-
        # write on mob.hp drops a hit (the mob shrugs off damage it took) and both
        # can `del` the same id. Guard the lookup+mutate+remove; the mob dict is
        # also mutated/iterated by the sim thread (spawn_mob / _room_mobs), all
        # under the same lock. Send KILL_MOB outside the lock to avoid holding it
        # across the network.
        #
        # Only the shooter's own client reports a bullet's hit, so the sender is the
        # shooter: a kill pays them. The damage is theirs too: what the client claims is
        # cut to what their purchases allow (a client can't hit harder than it paid for).
        mob_id, claimed = value
        room = player.room
        if room is None:
            return  # a client outside any room has nothing to hit
        killed = False
        coins = 0
        with self._lock:
            mob = self.mobs.get(mob_id)
            if mob is None or mob.room is not room:
                return  # already dead (another bullet got it, or a stale report)
            allowed = bullet_damage(
                room.economy.counts(player.id),
                room.economy.weapon(player.id),
                player.character_name,
            )
            mob.hp -= min(claimed, allowed)
            if mob.hp <= 0:
                del self.mobs[mob_id]
                killed = True
            coins = kind_of(mob.kind).coins
        if killed:
            self._send(room, Command.KILL_MOB, mob_id)
            room.economy.earn(player.id, coins)
            self._send_coins(room, player)

    def _cmd_buy(self, player: PlayerInfo, value, _connection) -> None:
        # The server owns the purse: it checks the room is in a break, the item is known,
        # the base is not whole (a repair) and the coins cover the price, answers the buyer
        # with PURCHASE_RESULT ("" when bought), and tells the room what changed.
        room = player.room
        if room is None or not room.started:
            self._send(player, Command.PURCHASE_RESULT, [value, "break"])
            return
        reason = room.buy(player.id, value)
        self._send(player, Command.PURCHASE_RESULT, [value, reason])
        if reason:
            return
        self._send_coins(room, player)
        self._send_upgrades(room, player)
        if value in SHOP_ONE_TIME:
            self._send_weapon(room, player)  # a bought weapon is in hand at once
        if room.has_core:
            self._send(room, Command.BASE_HP, room.core_hp)

    def _cmd_set_weapon(self, player: PlayerInfo, value, _connection) -> None:
        # The server owns what is in hand: a weapon the player does not own (an unknown name,
        # or a stale key press) changes nothing, and the sender is told what they hold.
        room = player.room
        if room is None or not room.started:
            return  # no match, no weapons
        if room.economy.equip(player.id, value):
            self._send_weapon(room, player)
        else:
            self._send_weapon(room, player, player)

    def _cmd_set_wave_ready(  # noqa: PLR6301 -- command handler signature
        self, player: PlayerInfo, value, _connection
    ) -> None:
        # The server decides when the break ends: it records the flag (a request outside a break,
        # or from a dead player, changes nothing), and handle_room starts the wave and tells
        # the room the count on its next tick.
        room = player.room
        if room is None or not room.started:
            return
        player.in_match = True  # a client that asks to skip is in the match
        room.set_wave_ready(player.id, value)

    def _cmd_place_barricade(self, player: PlayerInfo, value, _connection) -> None:
        # The server owns the barricades: the client sends the tile it has just finished
        # building (#62; its own position can be a step ahead of ours), we accept it only near
        # the position we know, check the tile and the purse, and answer the builder with
        # PLACE_RESULT ("" when built). A built one reaches the whole room, and the builder
        # gets their new coins.
        room = player.room
        navigator = None if room is None else self._navigators.get(room.id)
        if room is None or navigator is None or not room.started:
            self._send(player, Command.PLACE_RESULT, REASON_MATCH)
            return
        if not player.alive:
            self._send(player, Command.PLACE_RESULT, REASON_DEAD)
            return
        cell = (value[0], value[1])
        if not within_reach(player.position, cell, navigator.grid.tile):
            self._send(player, Command.PLACE_RESULT, REASON_FAR)
            return
        reason = room.place_barricade(
            player.id,
            cell,
            [self._player_box(p.position) for p in room if p.alive],
            [self._mob_box(mob.position, mob.kind) for mob in self._room_mobs(room)],
        )
        self._send(player, Command.PLACE_RESULT, reason)
        if not reason:
            self._send_barricades(room)
            self._send_coins(room, player)

    @staticmethod
    def _player_box(position) -> pygame.Rect:
        box = PLAYER_HIT_RECT.copy()
        box.center = (round(position[0]), round(position[1]))
        return box

    @staticmethod
    def _mob_box(position, kind: str) -> pygame.Rect:
        size = kind_of(kind).size
        box = pygame.Rect(
            0, 0, round(MOB_HIT_RECT.width * size), round(MOB_HIT_RECT.height * size)
        )
        box.center = (round(position[0]), round(position[1]))
        return box

    def _send_barricades(self, room: Room, to: PlayerInfo | None = None) -> None:
        """Tell the room (or just `to`) the barricades that stand now."""
        self._send(
            room if to is None else to, Command.BARRICADES, room.barricades.snapshot()
        )

    def _send_coins(self, room: Room, player: PlayerInfo) -> None:
        """Tell whoever owns the purse `player` pays into what is in it now."""
        owners = room if room.economy.shared_purse else [player]
        for owner in list(owners):
            self._send(owner, Command.COINS, room.economy.balance(owner.id))

    def _send_upgrades(
        self, room: Room, player: PlayerInfo, to: PlayerInfo | None = None
    ) -> None:
        """Tell the room (or just `to`) what `player` has bought."""
        self._send(
            room if to is None else to,
            Command.UPGRADES,
            [player.id, list(room.economy.counts(player.id))],
        )

    def _send_weapon(
        self, room: Room, player: PlayerInfo, to: PlayerInfo | None = None
    ) -> None:
        """Tell the room (or just `to`) which weapon `player` holds."""
        self._send(
            room if to is None else to,
            Command.WEAPON,
            [player.id, room.economy.weapon(player.id)],
        )

    @staticmethod
    def _ready_message(room: Room) -> list:
        ids, living = room.ready_status()
        return [list(ids), living]

    def _send_wave(self, room: Room, to: PlayerInfo | None = None) -> None:
        waves = room.waves
        self._send(
            room if to is None else to,
            Command.WAVE,
            [waves.wave, math.ceil(waves.break_left_ms)],
        )

    def _cmd_disconnect(  # noqa: PLR6301 -- command handler signature
        self, _player: PlayerInfo, _value, connection: Connection
    ) -> None:
        connection.close()  # transport's _handle will run _on_disconnect

    def _join_room(self, player: PlayerInfo, room_id: int) -> None:
        room = self.room_list.get(room_id)
        if room is not None and len(room) < room.size:
            room.add_player(player, False)
            self._log(f"{player.name} ({player.id}) joined room {room_id}.")
            self._update_room_mates(player)
        else:
            self._send(player, Command.UPDATE_ROOM, False)

    def create_room(self, map_name, base_points, is_public=True) -> None:
        # base_points arrives from the client as {base_number: (x, y)}, but JSON
        # turns the int keys into strings. The numbers must be the map's own (a
        # match looks its spawn point up by base number), and the points are the
        # map's, not the client's: a room needs hashable tuples (dead-base sets in
        # the mob sim) at the places the map says.
        # Load the map first: a bad map name or base must leave no half-made room.
        navigator = self._load_navigator(map_name)
        map_bases = self._load_bases(map_name)
        outpost = self._load_outpost(map_name)
        if outpost is not None:
            navigator.set_core(outpost.core)  # the base is solid, like a wall
        numbers = {base_number(key) for key in base_points}
        if None in numbers or not numbers <= set(map_bases):
            raise ValueError(f"base numbers do not match the map {map_name!r}")
        base_points = {
            number: tuple(map_bases[number])
            for number in sorted(n for n in numbers if n is not None)
        }
        with self._lock:
            self._next_room_id += 1
            room_id = self._next_room_id
        self._navigators[room_id] = navigator
        room = Room(
            room_id, map_name, base_points, is_public=is_public, outpost=outpost
        )
        # placed ones block this map's routes
        room.barricades.bind(navigator)
        self.room_list[room_id] = room

    def leave_room(self, player: PlayerInfo) -> None:
        room = player.room
        if not room:
            return

        room.remove_player(player)
        self._log(f"{player.name} ({player.IP}) left room {room.id}.")
        self._log(f"Room {room.id} now has {len(room)} players.")

        if len(room) == 0:
            self.room_list.pop(room.id, None)
            self._navigators.pop(room.id, None)
            self._log(f"Room {room.id} deleted.")
        else:
            room[0].is_ruler = True
            for room_mate in room:
                self._send(room_mate, Command.UPDATE_ROOM, room_mate)

        self._send(player, Command.LEAVE_ROOM, player)

    def _update_room_mates(self, player: PlayerInfo) -> None:
        """Push a fresh !UPDATE_ROOM to everyone sharing the player's room."""
        if player.room:
            for room_mate in player.room:
                self._send(room_mate, Command.UPDATE_ROOM, room_mate)

    def spawn_mob(self, room: Room, mob) -> None:
        # The room numbers its own mobs from 0, which would collide across rooms in
        # the shared self.mobs / id-keyed messages. Reassign a server-global id
        # before storing and sending, so every live mob is uniquely addressable.
        # Locked: the id counter and the dict are also touched by other rooms'
        # sim threads and by HIT_MOB on connection threads.
        # A spawn point inside a wall cell is moved to the nearest open cell.
        navigator = self._navigators.get(room.id)
        if navigator is None:
            return  # the room was deleted while its sim thread was between ticks
        mob.position = navigator.grid.open_point(mob.position)
        with self._lock:
            self._next_mob_id += 1
            mob.id = self._next_mob_id
            self.mobs[mob.id] = mob
        self._send(room, Command.SPAWN, mob)

    def handle_room(self, room: Room) -> None:
        # The server owns mob movement: it spawns, steps every mob toward the
        # nearest player (or its base) while spreading them apart, and pushes
        # positions so every client shows the same enemies. Clients
        # render/interpolate between these snapshots; they don't run mob AI. One
        # tick per broadcast (clients interpolate, so a faster sim buys nothing).
        last = time.time()
        ready_sent: tuple[tuple[int, ...], int] = ((), 0)  # what the room was last told
        while room.id in self.room_list:
            time.sleep(MOB_SYNC_INTERVAL)
            now = time.time()
            dt, last = now - last, now
            try:
                room.survived_ms += dt * 1000
                wave_before = (room.waves.wave, room.waves.in_break)
                room.update(self.spawn_mob, dt * 1000, len(self._room_mobs(room)))
                if (room.waves.wave, room.waves.in_break) != wave_before:
                    self._send_wave(room)
                ready_now = room.ready_status()
                if ready_now != ready_sent:
                    ready_sent = ready_now
                    self._send(
                        room, Command.WAVE_READY, [list(ready_sent[0]), ready_sent[1]]
                    )
                hp_before = room.core_hp
                self._simulate_mobs(room, dt)
                self._broadcast_mobs(room)
                if room.core_hp != hp_before:
                    self._send(room, Command.BASE_HP, room.core_hp)
                if room.core_destroyed:
                    self._end_match(room)
                    return  # this match is over; START_GAME begins a new one
            except Exception:
                # One failing tick must not end the room's simulation (the
                # mobs would freeze for everyone in it); the tests re-raise.
                if self.reraise_handler_errors:
                    raise
                logging.exception("Simulating room %s failed", room.id)

    def _end_match(self, room: Room) -> None:
        """The shared base is down: tell the room how long it held, drop its zombies
        and put the room back to waiting (like a fresh one: the ruler may start a new
        match, the others are not ready, the base is whole again). Players on the end
        screen keep it until they leave with MAIN MENU."""
        self._send(room, Command.GAME_OVER, int(room.survived_ms))
        self._log(
            f"Room {room.id}: the base was destroyed after "
            f"{int(room.survived_ms / 1000)} s, at wave {room.waves.wave}."
        )
        with self._lock:
            for mob_id in [m.id for m in self.mobs.values() if m.room is room]:
                del self.mobs[mob_id]
        room.started = False
        room.reset_match()  # also clears the barricades
        self._send_barricades(room)
        for member in room:
            member.is_ready = member.is_ruler
        for member in room:
            self._send(member, Command.UPDATE_ROOM, member)

    def _room_mobs(self, room: Room) -> list:
        # Snapshot under the lock: HIT_MOB can `del` from self.mobs on another
        # thread mid-iteration ("dictionary changed size during iteration").
        with self._lock:
            return [mob for mob in self.mobs.values() if mob.room is room]

    def _simulate_mobs(self, room: Room, dt: float) -> None:
        players = [p for p in room if p.alive]  # dead players stop attracting mobs
        shared_base = room.has_core  # one base for everyone: nobody's base is "down"
        alive_bases = [] if shared_base else [_base_of(p) for p in players]
        dead_bases = (
            set() if shared_base else {_base_of(p) for p in room if not p.alive}
        )
        mobs = self._room_mobs(room)
        navigator = self._navigators.get(room.id)
        if navigator is None:
            return  # the room was deleted while its sim thread was between ticks

        # Separation: each mob is pushed away from neighbors within AVOID_RADIUS
        # so they don't stack. Computed pairwise from this tick's positions (apply
        # each push to both mobs) before anyone moves.
        sep_x = [0.0] * len(mobs)
        sep_y = [0.0] * len(mobs)
        avoid_sq = AVOID_RADIUS * AVOID_RADIUS
        for i in range(len(mobs)):
            ax, ay = mobs[i].position
            for j in range(i + 1, len(mobs)):
                dx, dy = ax - mobs[j].position[0], ay - mobs[j].position[1]
                dist_sq = dx * dx + dy * dy
                if 0 < dist_sq < avoid_sq:
                    inv = 1.0 / math.sqrt(dist_sq)
                    ux, uy = dx * inv, dy * inv
                    sep_x[i] += ux
                    sep_y[i] += uy
                    sep_x[j] -= ux
                    sep_y[j] -= uy

        for i, mob in enumerate(mobs):
            target, victim = self._mob_target(mob, players, alive_bases, dead_bases)
            chasing = victim != NO_PLAYER

            # Unit chase direction routed around walls (none once basically on
            # target), blended with the separation push, then renormalized so
            # speed stays constant.
            # A bigger zombie (tank, boss) has a bigger box: its walls, its line of sight
            # and its reach at the base all use it.
            size = kind_of(mob.kind).size
            half_w, half_h = (
                MOB_HIT_RECT.width / 2 * size,
                MOB_HIT_RECT.height / 2 * size,
            )
            route = navigator.route(mob.position, target, chasing, half_w)
            cx, cy = route.direction

            in_reach = self._attack_step(
                room, mob, route, (target, victim), (half_w, half_h), dt
            )
            if in_reach:
                continue

            dir_x = cx + MOB_SEPARATION * sep_x[i]
            dir_y = cy + MOB_SEPARATION * sep_y[i]
            length = math.hypot(dir_x, dir_y)
            if length > 1e-6:
                # speed is px per 60fps-frame on the client; convert to px/second.
                step = MOB_SPEEDS[mob.id % len(MOB_SPEEDS)] * mob.speed_scale * 60 * dt
                # The grid stops the mob at walls (separation can push into them).
                mob.position = navigator.grid.move_box(
                    mob.position,
                    (dir_x / length * step, dir_y / length * step),
                    half_w,
                    half_h,
                )

    def _attack_step(
        self,
        room: Room,
        mob,
        route,
        goal: tuple[tuple, int],
        half: tuple[float, float],
        dt: float,
    ) -> bool:
        """One tick of a zombie's chase -> wind-up -> hit -> cooldown. In reach of its target
        (a player in range, else the shared base, else a barricade in its way) the zombie
        stands and attacks; a hit on the base or a barricade is taken off here, one on a player
        is applied by the clients. True when the zombie is in reach (and so stands still).

        A wind-up on a player holds up to ATTACK_HOLD_PLAYER (a player who fires is kicked
        back by every shot); a new one needs ATTACK_REACH_PLAYER."""
        (target, victim), (half_w, half_h) = goal, half
        chasing = victim != NO_PLAYER
        winding = mob.attack.phase == WINDUP and mob.attack.on_player
        in_reach = (
            self._player_in_reach(
                target,
                half_w,
                half_h,
                mob.position,
                ATTACK_HOLD_PLAYER if winding else ATTACK_REACH_PLAYER,
            )
            if chasing
            else room.has_core and self._at_core(room, mob, half_w, half_h)
        )
        kind = TARGET_PLAYER if chasing else TARGET_BASE
        target_id = victim  # named in MOB_ATTACKS, so the clients hit this one
        if not in_reach:
            barricade_id = self._barricade_in_reach(
                room, route, mob.position, half_w, half_h
            )
            if barricade_id is not None:
                in_reach, kind, target_id = True, TARGET_BARRICADE, barricade_id
        mob.attack_player = target_id
        if mob.attack.update(dt * 1000, in_reach, kind):
            self._land_hit(room, mob, kind, target_id)
        return in_reach

    @staticmethod
    def _mob_target(mob, players, alive_bases, dead_bases) -> tuple[tuple, int]:
        """Where a zombie heads this tick and the id of the player it chases (NO_PLAYER when
        it heads for a base)."""
        if not players:
            return mob.target_base, NO_PLAYER  # everyone down: fall back to spawn base
        nearest = min(players, key=lambda p: _dist_sq(p.position, mob.position))
        if _dist_sq(nearest.position, mob.position) < RANGE_RADIUS**2:
            return nearest.position, nearest.id  # in range: chase the player
        if mob.target_base in dead_bases:
            # Its base's owner is down: peel off to the nearest living base
            # instead of piling onto a corpse.
            return (
                min(alive_bases, key=lambda b: _dist_sq(b, mob.position)),
                NO_PLAYER,
            )
        return mob.target_base, NO_PLAYER  # keep defending its assigned base

    @staticmethod
    def _at_core(room: Room, mob, half_w: float, half_h: float) -> bool:
        box = pygame.Rect(0, 0, round(2 * half_w), round(2 * half_h))
        box.center = (round(mob.position[0]), round(mob.position[1]))
        return room.reaches_core(box)

    @staticmethod
    def _barricade_in_reach(
        room: Room, route, position, half_w: float, half_h: float
    ) -> int | None:
        """The id of the barricade in a zombie's way (`route.barricade`) when its box touches
        it (ATTACK_REACH_BASE of slack), else None."""
        if route.barricade is None:
            return None
        barricade = room.barricades.at(route.barricade)
        if barricade is None:
            return None
        box = pygame.Rect(0, 0, round(2 * half_w), round(2 * half_h))
        box.center = (round(position[0]), round(position[1]))
        reach = box.inflate(2 * ATTACK_REACH_BASE, 2 * ATTACK_REACH_BASE)
        return (
            barricade.id
            if reach.colliderect(room.barricades.tile_box(barricade.cell))
            else None
        )

    def _land_hit(self, room: Room, mob, kind: int, target_id: int) -> None:
        """A zombie's hit lands. On the base and on a barricade it is taken off here (a
        barricade's new HP, or its removal, goes to the room); one on a player is applied by
        that player's client."""
        damage = kind_of(mob.kind).damage
        if kind == TARGET_BASE:
            room.damage_core(damage)
        elif kind == TARGET_BARRICADE:
            room.barricades.damage(target_id, damage)
            self._send_barricades(room)

    @staticmethod
    def _player_in_reach(
        player_position, half_w: float, half_h: float, position, reach: int
    ) -> bool:
        """True if a zombie's box (centered at `position`) is within `reach` px of the
        box of a player at `player_position`."""
        box = pygame.Rect(0, 0, round(2 * half_w), round(2 * half_h))
        box.center = (round(position[0]), round(position[1]))
        player = PLAYER_HIT_RECT.copy()
        player.center = (round(player_position[0]), round(player_position[1]))
        return box.inflate(2 * reach, 2 * reach).colliderect(player)

    def _broadcast_mobs(self, room: Room) -> None:
        live = self._room_mobs(room)
        if not live:
            return
        self._send(
            room, Command.UPDATE_MOBS, [(mob.id, mob.position, mob.hp) for mob in live]
        )
        # Every tick, even with nobody attacking: a client takes the first one as "this
        # server decides the attacks" (an older server never sends it).
        self._send(
            room,
            Command.MOB_ATTACKS,
            [
                (mob.id, mob.attack.code, mob.attack_player)
                for mob in live
                if mob.attack.code
            ],
        )
