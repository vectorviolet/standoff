"""Shape checks for received messages (net/validate.py), and what each side does
with a message that fails them (#39 review)."""

import math

import pytest

from net.commands import Command
from net.player_info import MobInfo, PlayerInfo
from net.room import Room
from net.validate import check_from_client, check_from_server, split_envelope
from test_game_app import FakeGameplay, connected_game, in_match
from test_game_server import _connect, _host_in_room, make_server
from util.constants import Mode

# -- from a client ------------------------------------------------------------

OK_FROM_CLIENT = [
    (Command.SET_PLAYER, ["Rook", "hitman"]),
    (Command.SET_PLAYER, ["", ""]),  # 0.2.1 clients; the server replaces them
    (Command.JOIN_ROOM, 3),
    (Command.CREATE_ROOM, ("level2", {0: (0, 0), 1: (10, 10)})),
    (Command.CREATE_ROOM, ["level2", {"0": [0, 0]}, False]),
    (Command.SHOOT, 7),
    (Command.UPDATE_PLAYER, [7, (1, 2), 30.5, True]),
    (Command.UPDATE_PLAYER, [7, [1, 2], 30]),  # 0.2.1: no alive value
    (Command.HIT_MOB, (4, 20)),
    (Command.BUY, "damage"),
    (Command.PLACE_BARRICADE, [3, 4]),
    (Command.PLACE_BARRICADE, (-1, 0)),  # the tile off the edge a player can face
    (Command.SET_WAVE_READY, True),
    (Command.SET_WAVE_READY, False),
    (Command.SET_WEAPON, "shotgun"),
    (Command.SET_WEAPON, "bazooka"),  # an unknown weapon is answered, not dropped
    (Command.BUY, "rocket"),  # an unknown item is answered with a refusal, not dropped
    (Command.LIST_ROOMS, None),
    (Command.START_GAME, None),
]


@pytest.mark.parametrize(("command", "value"), OK_FROM_CLIENT)
def test_the_messages_our_clients_send_pass(command, value):
    check_from_client(command, value, sender_id=7)


BAD_FROM_CLIENT = [
    (Command.SET_PLAYER, ["Rook"]),
    (Command.SET_PLAYER, [1, 2]),
    (Command.SET_PLAYER, None),
    (Command.JOIN_ROOM, "1"),
    (Command.JOIN_ROOM, [1]),
    (Command.JOIN_ROOM, True),
    (Command.CREATE_ROOM, None),
    (Command.CREATE_ROOM, ("level2", {})),
    (Command.CREATE_ROOM, ("level2", [])),
    (Command.CREATE_ROOM, ("level2", {0: (0,)})),
    (Command.CREATE_ROOM, ("level2", {"a": (0, 0)})),
    (Command.CREATE_ROOM, ("level2", {0: (0, math.nan)})),
    (Command.CREATE_ROOM, ("level2", {i: (0, 0) for i in range(500)})),
    (Command.SHOOT, 8),  # another player
    (Command.SHOOT, "7"),
    (Command.UPDATE_PLAYER, [2, (0, 0)]),  # the reviewer's example
    (Command.UPDATE_PLAYER, [7, (0, 0)]),
    (Command.UPDATE_PLAYER, [8, (0, 0), 0, True]),  # another player
    (Command.UPDATE_PLAYER, [7, (0,), 0, True]),
    (Command.UPDATE_PLAYER, [7, (math.inf, 0), 0, True]),
    (Command.UPDATE_PLAYER, [7, (0, 0), math.nan, True]),
    (Command.UPDATE_PLAYER, [7, (10**400, 0), 0, True]),  # no OverflowError
    (Command.UPDATE_PLAYER, [7, (1e300, 900), 0, True]),
    (Command.UPDATE_PLAYER, [7, (0, 0), 1e300, True]),
    (Command.UPDATE_PLAYER, [7, (0, 0), 10**400, True]),
    (Command.UPDATE_PLAYER, [10**400, (0, 0), 0, True]),
    (Command.SET_PLAYER, ["x" * 10_000, "robot"]),
    (Command.JOIN_ROOM, 10**400),
    (Command.HIT_MOB, (4, 1e300)),
    (Command.HIT_MOB, (10**400, 5)),
    (Command.CREATE_ROOM, ("level2", {"9" * 5000: (0, 0)})),
    (Command.CREATE_ROOM, ("level2", {0: (1e300, 0)})),
    (Command.UPDATE_PLAYER, [7, (0, 0), 0, "yes"]),
    (Command.UPDATE_PLAYER, [7, (0, 0), 0, True, 1]),
    (Command.UPDATE_PLAYER, 7),
    (Command.HIT_MOB, (4,)),
    (Command.HIT_MOB, (4, -5)),
    (Command.HIT_MOB, (4, math.inf)),
    (Command.HIT_MOB, ("4", 5)),
    (Command.PLACE_BARRICADE, None),
    (Command.PLACE_BARRICADE, "90"),
    (Command.PLACE_BARRICADE, 90),  # the old aim angle
    (Command.PLACE_BARRICADE, True),
    (Command.PLACE_BARRICADE, math.nan),
    (Command.PLACE_BARRICADE, [90]),
    (Command.PLACE_BARRICADE, [1, 2, 3]),
    (Command.PLACE_BARRICADE, [1.5, 2]),
    (Command.PLACE_BARRICADE, [True, 2]),
    (Command.PLACE_BARRICADE, [-2, 0]),
    (Command.PLACE_BARRICADE, [0, 1001]),
    (Command.SET_WAVE_READY, None),
    (Command.SET_WAVE_READY, 1),
    (Command.SET_WAVE_READY, "true"),
    (Command.SET_WAVE_READY, [True]),
    (Command.SET_WEAPON, None),
    (Command.SET_WEAPON, ""),
    (Command.SET_WEAPON, 2),
    (Command.SET_WEAPON, ["pistol"]),
    (Command.SET_WEAPON, "x" * 33),
    (Command.BUY, None),
    (Command.BUY, ""),
    (Command.BUY, 3),
    (Command.BUY, ["damage"]),
    (Command.BUY, "x" * 33),
]


@pytest.mark.parametrize(("command", "value"), BAD_FROM_CLIENT)
def test_malformed_values_from_a_client_fail(command, value):
    with pytest.raises(ValueError):
        check_from_client(command, value, sender_id=7)


@pytest.mark.parametrize("message", [None, [], "x", {"value": 1}, {"command": 5}])
def test_a_message_without_a_string_command_fails(message):
    with pytest.raises(ValueError):
        split_envelope(message)


def test_the_server_drops_a_bad_position_and_relays_nothing():
    gs = make_server()
    host = _host_in_room(gs)
    guest = _connect(gs)
    gs._on_message(guest, {"command": "!JOIN_ROOM", "value": 1})
    guest_id = gs._players_by_connection[guest].id
    before = len(host.sent)

    gs._on_message(guest, {"command": "!UPDATE_PLAYER", "value": [guest_id, [0, 0]]})

    assert len(host.sent) == before  # nothing relayed to the room
    assert gs._players_by_connection[guest].position != [0, 0]


def test_the_server_drops_an_update_that_names_another_player():
    gs = make_server()
    host = _host_in_room(gs)
    guest = _connect(gs)
    gs._on_message(guest, {"command": "!JOIN_ROOM", "value": 1})
    host_id = gs._players_by_connection[host].id
    before = len(host.sent)

    gs._on_message(
        guest, {"command": "!UPDATE_PLAYER", "value": [host_id, (5, 5), 0, True]}
    )

    assert len(host.sent) == before


def test_the_server_survives_a_malformed_create_room():
    gs = make_server()
    conn = _connect(gs)

    gs._on_message(conn, {"command": "!CREATE_ROOM", "value": "oops"})  # no raise

    assert gs.room_list == {}


def test_the_server_drops_a_message_that_is_not_an_object():
    gs = make_server()
    conn = _connect(gs)

    gs._on_message(conn, ["!SHOOT", 1])  # must not raise


# -- from the server ----------------------------------------------------------

ROOM = {"id": 1, "map_name": "level2", "players": 1, "size": 2, "started": False}
MOB = MobInfo(1, None, (0, 0), (5, 5))

OK_FROM_SERVER = [
    (Command.SET_PLAYER_COUNT, 3),
    (Command.LIST_ROOMS, [ROOM]),
    (Command.UPDATE_ROOM, PlayerInfo(2)),
    (Command.UPDATE_ROOM, False),
    (Command.SPAWN, MOB),
    (Command.UPDATE_MOBS, [[1, [3, 4], 50]]),
    (Command.UPDATE_MOBS, []),
    (Command.MOB_ATTACKS, [[1, 1, -1], (2, 2, 7), [3, 3, 0], [4, 4, 12]]),
    (Command.MOB_ATTACKS, []),
    (Command.UPDATE_PLAYER, [2, [0, 0], 10.0, True]),
    (Command.UPDATE_PLAYER, [2, [0, 0], 10]),  # a 0.2.1 host
    (Command.SHOOT, 2),
    (Command.KILL_MOB, 9),
    (Command.WAVE, [1, 0]),
    (Command.WAVE, (12, 20_000)),
    (Command.WAVE_READY, [[], 0]),
    (Command.WAVE_READY, ([1], 3)),
    (Command.WAVE_READY, [[1, 7], 3]),
    (Command.COINS, 0),
    (Command.COINS, 12_345),
    (Command.UPGRADES, [2, [0, 0, 0, 0, 0, 0, 0]]),
    (Command.UPGRADES, (2, (3, 1, 4, 1, 5, 0, 1))),
    (Command.WEAPON, [2, "pistol"]),
    (Command.WEAPON, (2, "shotgun")),
    (Command.PURCHASE_RESULT, ["damage", ""]),
    (Command.PURCHASE_RESULT, ("repair", "full")),
    (Command.BARRICADES, []),
    (Command.BARRICADES, [[1, 9, 20, 300], (2, 10, 20, 1)]),
    (Command.PLACE_RESULT, ""),
    (Command.PLACE_RESULT, "zombie"),
    (Command.PLACE_RESULT, "spawn"),
    (Command.DISCONNECT, 2),
    (Command.LEAVE_ROOM, PlayerInfo(2)),
    (Command.START_GAME, None),
]


@pytest.mark.parametrize(("command", "value"), OK_FROM_SERVER)
def test_the_messages_our_server_sends_pass(command, value):
    check_from_server(command, value)


BAD_FROM_SERVER = [
    (Command.SET_PLAYER_COUNT, "3"),
    (Command.LIST_ROOMS, ["room1"]),
    (Command.LIST_ROOMS, [{"id": 1}]),
    (Command.LIST_ROOMS, None),
    (Command.UPDATE_ROOM, None),
    (Command.UPDATE_ROOM, {"id": 1}),
    (Command.SPAWN, [1, 2]),
    (Command.UPDATE_MOBS, [[1, [3, 4]]]),
    (Command.UPDATE_MOBS, [[1, [math.nan, 4], 50]]),
    (Command.UPDATE_MOBS, None),
    (Command.MOB_ATTACKS, None),
    (Command.MOB_ATTACKS, [[1]]),
    (
        Command.MOB_ATTACKS,
        [[1, 2]],
    ),  # the two-value form is gone: a player id is needed
    (Command.MOB_ATTACKS, [[1, 5, -1]]),  # no such state
    (Command.MOB_ATTACKS, [[1, -1, -1]]),
    (Command.MOB_ATTACKS, [[1, True, -1]]),
    (Command.MOB_ATTACKS, [[1, 2, 3, 4]]),
    (Command.MOB_ATTACKS, [["1", 2, -1]]),
    (Command.MOB_ATTACKS, [[1, 2, -2]]),  # -1 is the only negative player id
    (Command.MOB_ATTACKS, [[1, 2, True]]),
    (Command.MOB_ATTACKS, [[1, 2, "3"]]),
    (Command.MOB_ATTACKS, [[1, 2, 10**400]]),
    (Command.MOB_ATTACKS, [[1, 10**400, -1]]),
    (Command.MOB_ATTACKS, [5]),
    (Command.UPDATE_PLAYER, [2, [0, 0]]),
    (Command.UPDATE_PLAYER, [2, [0, 0], "x", True]),
    (Command.UPDATE_PLAYER, [2, [10**400, 0], 0, True]),
    (Command.UPDATE_PLAYER, [2, [1e300, 900], 0, True]),
    (Command.UPDATE_PLAYER, [2, [0, 0], 1e300, True]),
    (Command.UPDATE_MOBS, [[1, [1e300, 0], 50]]),
    (Command.UPDATE_MOBS, [[1, [0, 0], 10**400]]),
    (Command.SHOOT, 10**400),
    (Command.SHOOT, None),
    (Command.KILL_MOB, [1]),
    (Command.WAVE, 3),
    (Command.WAVE, [1]),
    (Command.WAVE, [1, 0, 0]),
    (Command.WAVE, [-1, 0]),
    (Command.WAVE, [1, -5]),
    (Command.WAVE, [10**400, 0]),
    (Command.WAVE, [1, 10**7]),
    (Command.WAVE, ["1", 0]),
    (Command.WAVE, [1.5, 0]),
    (Command.WAVE, [True, 0]),
    (Command.WAVE_READY, 1),
    (Command.WAVE_READY, [[1]]),
    (Command.WAVE_READY, [[1], 2, 3]),
    (Command.WAVE_READY, [1, 2]),  # a count, not the ids
    (Command.WAVE_READY, [[1, 2, 3], 2]),  # more ready than living
    (Command.WAVE_READY, [[1, 1], 2]),  # the same player twice
    (Command.WAVE_READY, [[-1], 2]),
    (Command.WAVE_READY, [[1], 10**7]),
    (Command.WAVE_READY, [[10**400], 2]),
    (Command.WAVE_READY, [[True], 2]),
    (Command.WAVE_READY, [["1"], 2]),
    (Command.WAVE_READY, [list(range(1000)), 32]),
    (Command.COINS, -1),
    (Command.COINS, 10**12),
    (Command.COINS, "5"),
    (Command.COINS, 2.5),
    (Command.COINS, math.nan),
    (Command.COINS, None),
    (Command.UPGRADES, 2),
    (Command.UPGRADES, [2]),
    (Command.UPGRADES, [2, [0, 0, 0, 0, 0]]),  # one count per shop item
    (Command.UPGRADES, [2, [0, 0, 0, 0, 0, 0, 0, 0]]),
    (Command.UPGRADES, [2, [0, 0, 0, 0, 0, 0, -1]]),
    (Command.UPGRADES, [2, [0, 0, 0, 0, 0, 0, 10**7]]),
    (Command.UPGRADES, [2, [0, 0, 0, 0, 0, 0, math.nan]]),
    (Command.UPGRADES, [2, "0000"]),
    (Command.UPGRADES, ["2", [0, 0, 0, 0, 0, 0, 0]]),
    (Command.UPGRADES, [-2, [0, 0, 0, 0, 0, 0, 0]]),
    (Command.BARRICADES, None),
    (Command.BARRICADES, [[1, 9, 20]]),
    (Command.BARRICADES, [[1, 9, 20, 300, 5]]),
    (Command.BARRICADES, [[1, -1, 20, 300]]),
    (Command.BARRICADES, [[1, 9, 10**7, 300]]),
    (Command.BARRICADES, [[1, 9, 20, 0]]),  # a barricade with no HP is gone, not listed
    (Command.BARRICADES, [[1, 9, 20, math.nan]]),
    (Command.BARRICADES, [["1", 9, 20, 300]]),
    (Command.BARRICADES, [[1, True, 20, 300]]),
    (Command.BARRICADES, [None]),
    (Command.BARRICADES, [[1, 9, 20, 300]] * 101),
    (Command.PLACE_RESULT, None),
    (Command.PLACE_RESULT, 3),
    (Command.PLACE_RESULT, "x" * 33),
    (Command.WEAPON, "pistol"),
    (Command.WEAPON, [2]),
    (Command.WEAPON, [2, "pistol", 1]),
    (Command.WEAPON, ["2", "pistol"]),
    (Command.WEAPON, [-2, "pistol"]),
    (Command.WEAPON, [2, "rocket"]),  # a weapon the game does not have
    (Command.WEAPON, [2, None]),
    (Command.WEAPON, [2, ["pistol"]]),
    (Command.PURCHASE_RESULT, "damage"),
    (Command.PURCHASE_RESULT, ["damage"]),
    (Command.PURCHASE_RESULT, ["damage", 3]),
    (Command.PURCHASE_RESULT, [None, ""]),
    (Command.PURCHASE_RESULT, ["x" * 33, ""]),
    (Command.DISCONNECT, "2"),
]


@pytest.mark.parametrize(("command", "value"), BAD_FROM_SERVER)
def test_malformed_values_from_the_server_fail(command, value):
    with pytest.raises(ValueError):
        check_from_server(command, value)


def test_the_client_drops_a_malformed_position_and_logs_it(monkeypatch):
    game = connected_game(monkeypatch)
    scene = FakeGameplay()
    in_match(game, scene)
    game.mode = Mode.ONLINE

    game.client.on_message(
        {"command": Command.UPDATE_PLAYER, "value": [2, [0, 0]]}
    )  # the reviewer's example
    game.client.on_message({"command": Command.UPDATE_PLAYER, "value": [2, [3, 4], 5]})
    game.update()

    assert scene.calls == [
        ("update_player_position", (2, [3, 4])),
        ("update_player_angle", (2, 5)),
        ("set_player_alive", (2, True)),
        ("update",),
    ]  # the bad one did nothing, the next one still worked
    assert game._debug_text.startswith("[CLIENT] dropped a malformed message")


@pytest.mark.parametrize("data", [["!SHOOT", 1], {"value": 1}, {"command": 4}])
def test_the_client_drops_a_message_that_is_not_an_object(monkeypatch, data):
    game = connected_game(monkeypatch)

    game.get_data(data)  # must not raise

    assert game._debug_text.startswith("[CLIENT] dropped a malformed message")


# -- the decoders share the same limits ------------------------------------------


def test_a_decoded_name_is_cleaned():
    player = PlayerInfo.from_dict(
        {"id": 2, "name": "a\0b\n\u202e" + "x" * 100, "character_name": "robot"}
    )

    assert "\0" not in player.name and "\n" not in player.name
    assert "\u202e" not in player.name
    assert 0 < len(player.name) <= 32


def test_a_decoded_name_that_is_not_text_gets_the_default():
    assert PlayerInfo.from_dict({"id": 7, "name": 5}).name == "Player 7"
    assert PlayerInfo.from_dict({"id": 7, "name": " \0 "}).name == "Player 7"


@pytest.mark.parametrize(
    "data",
    [
        {"id": "2"},
        {"id": 10**400},
        {"id": 2, "size": "big"},
        {"id": 2, "size": 10**400},
        {"id": 2, "base_number": "a"},
        {"id": 2, "position": [math.nan, 0]},
        {"id": 2, "position": [1e300, 0]},
        {"id": 2, "position": [10**400, 0]},
        {"id": 2, "base_point": [0, math.inf]},
    ],
)
def test_a_malformed_player_object_fails_to_decode_with_a_value_error(data):
    with pytest.raises(ValueError):
        PlayerInfo.from_dict(data)


@pytest.mark.parametrize(
    "data",
    [
        {"id": "5", "position": [1, 2]},
        {"id": 5, "position": [math.nan, 2]},
        {"id": 5, "position": [1, 2], "size": "x"},
        {"id": 5, "position": [1, 2], "size": 10**400},
        {"id": 5, "position": [1, 2], "hp": "lots"},
        {"id": 5, "position": [1, 2], "hp": 1e300},
        {"id": 5, "position": [1, 2], "target_base": [1e300, 0]},
        {"id": 5, "position": [1, 2], "kind": "dragon"},
        {"id": 5, "position": [1, 2], "kind": None},
        {"id": 5, "position": [1, 2], "kind": ["boss"]},
        {"id": 5, "position": [1, 2], "kind": 3},
        {"id": 5, "position": [1, 2], "kind": "Boss"},
        {"id": 5, "position": [1, 2], "kind": "x" * 5000},
    ],
)
def test_a_malformed_mob_object_fails_to_decode_with_a_value_error(data):
    with pytest.raises(ValueError):
        MobInfo.from_dict(data)


@pytest.mark.parametrize(
    "data",
    [
        {"id": "r", "map_name": "level2"},
        {"id": 1, "map_name": "../../etc"},
        {"id": 1, "map_name": 5},
        {"id": 1, "map_name": "level2", "players": "x"},
        {"id": 1, "map_name": "level2", "base_points": "x"},
        {"id": 1, "map_name": "level2", "base_points": [["a", [0, 0]]]},
        {"id": 1, "map_name": "level2", "base_points": [[1, [0, 1e300]]]},
        {"id": 1, "map_name": "level2", "base_points": [[1, [0, 0]]] * 500},
    ],
)
def test_a_malformed_room_object_fails_to_decode_with_a_value_error(data):
    with pytest.raises(ValueError):
        Room.from_dict(data)


def test_a_buy_with_a_bad_value_changes_nothing_on_the_server():
    gs = make_server()
    host = _host_in_room(gs)
    before = len(host.sent)

    gs._on_message(host, {"command": "!BUY", "value": 5})  # must not raise

    assert len(host.sent) == before  # dropped: not even a refusal
