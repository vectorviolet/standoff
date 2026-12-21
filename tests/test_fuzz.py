"""Seeded fuzz test: mutated values for every command, in both directions, through
the real decoder and the real `Game.get_data` / `GameServer._on_message`, then one
update and one draw. Nothing may raise, with the safety nets switched off (the
`our_own_errors_fail_tests` fixture), so a bad value has to be stopped by the
checks (`net/validate.py`, the decoders), not by the nets."""

import copy
import json
import random

import pygame
import pytest

from app.game import Game
from net.commands import Command
from gameplay.pathfinding import load_map_bases
from net.player_info import PlayerInfo
from net.room import Room
from net.wire import WIRE_TYPES
from pygamine import TypedJSONCodec
from util.constants import Mode

from test_game_server import _connect, _host_in_room, make_server

SEED = 37
MUTATIONS = 40  # per command and direction

JUNK = [
    "x" * 5000,
    "a\0b",
    "\n\r\t",
    "",
    None,
    [],
    {},
    [[]],
    [None, None],
    [1, 2, 3],
    {"a": {"b": [1]}},
    float("nan"),
    float("inf"),
    float("-inf"),
    1e300,
    -1e300,
    10**400,
    -(10**400),
    2**63,
    -1,
    0,
    True,
    False,
    "7",
]

PLAYER = {
    "__type__": "PlayerInfo",
    "id": 3,
    "name": "Bob",
    "character_name": "robot",
    "position": [10, 20],
    "size": 1,
    "base_number": 1,
    "base_point": [100, 100],
    "is_ready": True,
    "is_ruler": False,
    "alive": True,
}
MOB = {
    "__type__": "MobInfo",
    "id": 5,
    "position": [300, 300],
    "size": 1,
    "target_base": [100, 100],
    "hp": 2000,
    "max_hp": 2000,
    "kind": "boss",
}
ROOM_SUMMARY = {
    "id": 1,
    "map_name": "level2",
    "players": 1,
    "size": 2,
    "started": False,
}

# What the server sends, per command (the JSON forms the decoder gets).
TO_CLIENT = {
    Command.SET_PLAYER_COUNT: 3,
    Command.LIST_ROOMS: [ROOM_SUMMARY],
    Command.UPDATE_ROOM: {
        **PLAYER,
        "room": {
            "__type__": "Room",
            "id": 1,
            "map_name": "level2",
            "size": 2,
            "is_online": True,
            "is_public": True,
            "started": False,
            "base_points": [[1, [100, 100]], [2, [200, 200]]],
            "players": [PLAYER],
        },
    },
    Command.START_GAME: None,
    Command.LEAVE_ROOM: None,
    Command.UPDATE_PLAYER: [3, [10, 20], 30.5, True],
    Command.SHOOT: 3,
    Command.SPAWN: MOB,
    Command.UPDATE_MOBS: [[5, [310, 310], 90]],
    Command.MOB_ATTACKS: [[5, 2, 1], [6, 3, -1]],
    Command.KILL_MOB: 5,
    Command.BASE_HP: 640,
    Command.GAME_OVER: 95_000,
    Command.WAVE: [4, 12_000],
    Command.WAVE_READY: [[1], 2],
    Command.COINS: 45,
    Command.UPGRADES: [3, [0, 1, 2, 1, 3, 0, 1]],
    Command.BARRICADES: [[1, 9, 20, 300], [2, 10, 20, 140]],
    Command.PLACE_RESULT: "spawn",
    Command.PURCHASE_RESULT: ["damage", "coins"],
    Command.WEAPON: [3, "shotgun"],
    Command.DISCONNECT: 3,
}

# What a client sends, per command (the sender is player 1, in room 1).
TO_SERVER = {
    Command.SET_PLAYER: ["Rook", "hitman"],
    Command.JOIN_ROOM: 1,
    Command.LIST_ROOMS: None,
    Command.CREATE_ROOM: ["level2", {"1": [0, 0], "2": [5, 5]}, True],
    Command.LEAVE_ROOM: None,
    Command.GET_READY: None,
    Command.GET_UNREADY: None,
    Command.JOIN_GAME: None,
    Command.START_GAME: None,
    Command.SHOOT: 1,
    Command.UPDATE_PLAYER: [1, [10, 20], 30.5, True],
    Command.HIT_MOB: [1, 20],
    Command.BUY: "damage",
    Command.SET_WEAPON: "shotgun",
    Command.PLACE_BARRICADE: [5, 6],
    Command.SET_WAVE_READY: True,
}


def mutate(value, rng):
    """`value` with one random part replaced by junk."""
    value = copy.deepcopy(value)
    if not isinstance(value, (list, dict)) or not value:
        return rng.choice(JUNK)
    holder = value
    while True:
        key = rng.choice(
            list(holder) if isinstance(holder, dict) else range(len(holder))
        )
        child = holder[key]
        if isinstance(child, (list, dict)) and child and rng.random() < 0.6:
            holder = child
            continue
        holder[key] = rng.choice(JUNK)
        return value


def wire(command, value):
    """The message as the codec's decoder returns it (or None if it rejects it)."""
    raw = json.dumps({"command": command, "value": value}).encode()
    try:
        return TypedJSONCodec(WIRE_TYPES).decode(raw)
    except (ValueError, TypeError):
        # ValueError: Protocol.recv turns it into a ProtocolError. TypeError (an
        # unhashable "__type__", pygamine's codec) ends the receive thread; either
        # way the connection is closed, which the game handles as a lost
        # connection. Neither reaches the game's own code.
        return None


@pytest.fixture
def match(monkeypatch):
    monkeypatch.setenv("SDL_AUDIODRIVER", "dummy")
    game = Game()
    game.mode = Mode.ONLINE
    game.lobby.set_player("Tester", "robot")
    # What the server's UPDATE_ROOM gives a player who started a match online.
    bases = load_map_bases("assets/maps/level2.tmx")
    room = Room(1, "level2", bases, True)
    me = PlayerInfo(2, name="Tester", character_name="robot")
    room.add_player(me, True)
    other = PlayerInfo(3, name="Bob", character_name="robot")
    room.add_player(other, False)
    game.player_info = me
    game.start()
    assert game.is_game_started
    return game


def test_the_client_survives_mutated_messages_of_every_command(match):
    rng = random.Random(SEED)
    game = match
    for command, value in TO_CLIENT.items():
        for _ in range(MUTATIONS):
            message = wire(command, mutate(value, rng))
            if message is not None:
                game.get_data(message)
        game.update()
        game.draw()
    assert pygame.display.get_init()


def test_the_client_survives_the_same_messages_in_the_menus(match):
    rng = random.Random(SEED + 1)
    game = match
    game.leave_match(to_lobby=False)
    for command, value in TO_CLIENT.items():
        for _ in range(MUTATIONS):
            message = wire(command, mutate(value, rng))
            if message is not None:
                game.get_data(message)
        game.update()
        game.draw()


def test_the_server_survives_mutated_messages_of_every_command():
    rng = random.Random(SEED + 2)
    gs = make_server()
    host = _host_in_room(gs, base_points={1: (0, 0), 2: (5, 5)})
    guest = _connect(gs)
    gs._on_message(guest, {"command": "!JOIN_ROOM", "value": 1})
    room = gs.room_list[1]
    for command, value in TO_SERVER.items():
        for _ in range(MUTATIONS):
            sender = rng.choice([host, guest])
            message = json.loads(
                json.dumps({"command": command, "value": mutate(value, rng)})
            )
            gs._on_message(sender, message)
        # The simulation must still be able to run for the room.
        if gs.room_list.get(room.id) is room:
            gs._simulate_mobs(room, 0.05)
            gs._broadcast_mobs(room)
