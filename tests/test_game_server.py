"""Unit tests for net.game_server.GameServer.

GameServer is socket-free, so we drive it directly through the same callbacks
the transport would call (_on_connect / _on_message / _on_disconnect) and assert
on what it sends back via a FakeConnection. Fast, deterministic, no threads.
"""

import time

import pytest

from gameplay.pathfinding import NavGrid, Navigator
from net.game_server import GameServer
from net.player_info import MobInfo
from util.constants import CHARACTER_LIST, RANGE_RADIUS
from _util import FakeConnection, wait_until


def make_server(walls=(), bases=None, outpost=None) -> GameServer:
    """A server whose rooms all get the same small map with the given walls, so
    tests don't depend on a real .tmx. Wall boxes are (left, top, right, bottom).
    `outpost` (an Outpost) gives the map a shared base; by default it has none."""
    return GameServer(
        navigator_loader=lambda _name: Navigator(NavGrid(100, 100, 64, walls)),
        bases_loader=lambda _name: bases or {i: (i * 10, i * 10) for i in range(33)},
        outpost_loader=lambda _name: outpost,
    )


def _connect(gs: GameServer) -> FakeConnection:
    """Register a fresh fake client, past the SET_PLAYER handshake, and return its connection."""
    conn = _connect_pending(gs)
    gs._on_message(conn, {"command": "!SET_PLAYER", "value": ["", ""]})
    return conn


def _connect_pending(gs: GameServer) -> FakeConnection:
    """A connection that has not sent its SET_PLAYER yet."""
    conn = FakeConnection()
    gs._on_connect(conn)
    return conn


def _host_in_room(gs: GameServer, base_points=None) -> FakeConnection:
    """Connect a client and have it create (and join, as ruler) a room."""
    conn = _connect(gs)
    base_points = base_points or {0: (0, 0), 1: (10, 10)}
    gs._on_message(conn, {"command": "!CREATE_ROOM", "value": ("map", base_points)})
    return conn


def test_a_new_connection_is_not_counted_or_sent_anything_until_it_says_who_it_is():
    gs = make_server()
    conn = _connect_pending(gs)

    assert len(gs.players) == 0
    assert conn.sent == []


def test_a_pending_connection_does_not_change_the_count_others_see():
    gs = make_server()
    real = _connect(gs)
    real.sent.clear()

    _connect_pending(gs)
    _connect_pending(gs)

    assert len(gs.players) == 1
    assert real.sent == []  # no count broadcast for a stranger


def test_the_handshake_counts_the_player_and_tells_everyone():
    gs = make_server()
    first = _connect(gs)
    first.sent.clear()
    conn = _connect_pending(gs)

    gs._on_message(conn, {"command": "!SET_PLAYER", "value": ["Bob", "robot"]})

    assert len(gs.players) == 2
    assert first.last_with("!SET_PLAYER_COUNT")["value"] == 2
    assert conn.last_with("!SET_PLAYER_COUNT")["value"] == 2
    assert "!UPDATE_ROOM" in conn.commands()


def test_a_second_set_player_renames_without_counting_twice():
    gs = make_server()
    conn = _connect(gs)

    gs._on_message(conn, {"command": "!SET_PLAYER", "value": ["Again", "robot"]})

    assert len(gs.players) == 1
    assert gs._players_by_connection[conn].name == "Again"


@pytest.mark.parametrize(
    "message",
    [
        {"command": "!LIST_ROOMS"},  # a real command, but before the handshake
        {"command": "!DISCONNECT"},
        {"command": "!SET_PLAYER", "value": "not a pair"},  # invalid handshake
        {"command": "!NO_SUCH_COMMAND", "value": 1},
        "not even an envelope",
    ],
)
def test_a_pending_connection_that_sends_anything_but_a_valid_handshake_is_closed(
    message,
):
    gs = make_server()
    conn = _connect_pending(gs)

    gs._on_message(conn, message)

    assert conn.is_open is False
    assert len(gs.players) == 0
    assert conn.sent == []


def test_a_pending_connection_that_drops_is_forgotten_without_a_broadcast():
    gs = make_server()
    real = _connect(gs)
    pending = _connect_pending(gs)
    real.sent.clear()

    gs._on_disconnect(pending)

    assert len(gs.players) == 1
    assert real.sent == []
    assert pending not in gs._players_by_connection
    assert gs._connection_by_player_id.keys() == {gs._players_by_connection[real].id}
    assert gs._handshake_timers.keys() == set()


def test_a_dropped_player_is_removed_from_the_count_others_see():
    gs = make_server()
    first = _connect(gs)
    second = _connect(gs)
    first.sent.clear()

    gs._on_disconnect(second)

    assert len(gs.players) == 1
    assert first.last_with("!SET_PLAYER_COUNT")["value"] == 1


def test_a_connection_that_sends_nothing_is_closed_after_the_timeout():
    gs = GameServer(handshake_timeout=0.05)
    conn = FakeConnection()
    gs._on_connect(conn)

    assert wait_until(lambda: not conn.is_open)
    assert len(gs.players) == 0


def test_a_handshake_after_the_timeout_won_does_not_admit_a_closing_connection():
    gs = make_server()
    conn = _connect_pending(gs)

    gs._expire_handshake(conn)  # the time is up: the connection is closed
    gs._on_message(conn, {"command": "!SET_PLAYER", "value": ["Late", "robot"]})

    assert conn.is_open is False
    assert len(gs.players) == 0
    assert conn.sent == []


def test_the_timeout_after_the_handshake_does_nothing():
    gs = make_server()
    conn = _connect(gs)

    gs._expire_handshake(conn)  # a timer that fired just after the admit

    assert conn.is_open is True
    assert len(gs.players) == 1


def test_a_player_who_shakes_hands_in_time_is_not_closed():
    gs = GameServer(handshake_timeout=0.2)
    conn = FakeConnection()
    gs._on_connect(conn)
    gs._on_message(conn, {"command": "!SET_PLAYER", "value": ["Al", "robot"]})

    time.sleep(0.4)  # well past the timeout

    assert conn.is_open
    assert len(gs.players) == 1


def test_connect_registers_player_and_announces_count():
    gs = make_server()
    conn = _connect(gs)

    assert len(gs.players) == 1
    # New client is told the player count and given an initial room update.
    assert "!SET_PLAYER_COUNT" in conn.commands()
    assert "!UPDATE_ROOM" in conn.commands()


def test_set_player_updates_name():
    gs = make_server()
    conn = _connect(gs)

    gs._on_message(conn, {"command": "!SET_PLAYER", "value": ["Alice", "robot"]})

    player = gs._players_by_connection[conn]
    assert player.name == "Alice"
    assert player.character_name == "robot"


def test_create_then_join_room_succeeds():
    gs = make_server()
    host = _connect(gs)
    gs._on_message(
        host, {"command": "!CREATE_ROOM", "value": ("map", {0: (0, 0), 1: (10, 10)})}
    )

    joiner = _connect(gs)
    gs._on_message(joiner, {"command": "!JOIN_ROOM", "value": 1})

    room = gs.room_list[1]
    assert len(room) == 2
    # The joiner was sent a populated room (not the rejection sentinel False).
    update = joiner.last_with("!UPDATE_ROOM")
    assert update is not None and update["value"] is not False


def test_join_full_room_is_rejected():
    gs = make_server()
    host = _connect(gs)
    # One base point -> room size 1, so it's full once the host is in it.
    gs._on_message(host, {"command": "!CREATE_ROOM", "value": ("map", {0: (0, 0)})})

    joiner = _connect(gs)
    gs._on_message(joiner, {"command": "!JOIN_ROOM", "value": 1})

    assert len(gs.room_list[1]) == 1
    # Rejection is signaled by !UPDATE_ROOM with value False.
    assert joiner.last_with("!UPDATE_ROOM")["value"] is False


def test_list_rooms_returns_public_room_summaries():
    gs = make_server()
    host = _connect(gs)
    gs._on_message(
        host, {"command": "!CREATE_ROOM", "value": ("map", {0: (0, 0), 1: (10, 10)})}
    )

    asker = _connect(gs)
    gs._on_message(asker, {"command": "!LIST_ROOMS"})

    rooms = asker.last_with("!LIST_ROOMS")["value"]
    assert len(rooms) == 1
    summary = rooms[0]
    assert summary["id"] == 1
    assert summary["map_name"] == "map"
    assert summary["players"] == 1  # the host
    assert summary["size"] == 2
    assert summary["started"] is False


def test_list_rooms_excludes_private_rooms():
    gs = make_server()
    host = _connect(gs)
    # A private room (is_public=False) must not surface in the browser.
    gs._on_message(
        host,
        {"command": "!CREATE_ROOM", "value": ("map", {0: (0, 0), 1: (10, 10)}, False)},
    )

    asker = _connect(gs)
    gs._on_message(asker, {"command": "!LIST_ROOMS"})

    assert asker.last_with("!LIST_ROOMS")["value"] == []
    # ...but it's still joinable by id (room 1 was created).
    gs._on_message(asker, {"command": "!JOIN_ROOM", "value": 1})
    assert len(gs.room_list[1]) == 2


def test_leaving_last_player_deletes_room():
    gs = make_server()
    host = _connect(gs)
    gs._on_message(host, {"command": "!CREATE_ROOM", "value": ("map", {0: (0, 0)})})
    assert 1 in gs.room_list

    gs._on_message(host, {"command": "!LEAVE_ROOM"})

    assert 1 not in gs.room_list
    assert host.last_with("!LEAVE_ROOM") is not None


def test_disconnect_cleans_up_all_maps():
    gs = make_server()
    conn = _connect(gs)
    player_id = gs._players_by_connection[conn].id

    gs._on_disconnect(conn)

    assert gs.players == {}
    assert conn not in gs._players_by_connection
    assert player_id not in gs._connection_by_player_id


def test_shoot_is_relayed_to_room_mates():
    gs = make_server()
    host = _connect(gs)
    gs._on_message(
        host, {"command": "!CREATE_ROOM", "value": ("map", {0: (0, 0), 1: (10, 10)})}
    )
    joiner = _connect(gs)
    gs._on_message(joiner, {"command": "!JOIN_ROOM", "value": 1})

    joiner_id = gs._players_by_connection[joiner].id
    gs._on_message(joiner, {"command": "!SHOOT", "value": joiner_id})

    # !SHOOT goes to everyone in the room (including the shooter, per current rules).
    assert host.last_with("!SHOOT")["value"] == joiner_id
    assert joiner.last_with("!SHOOT")["value"] == joiner_id


def test_shoot_and_update_player_outside_a_room_are_dropped():
    gs = make_server()
    lone_client = _connect(gs)  # connected, but never created or joined a room
    player = gs._players_by_connection[lone_client]
    sent_before = len(lone_client.sent)

    gs._on_message(lone_client, {"command": "!SHOOT", "value": 42})
    gs._on_message(
        lone_client,
        {"command": "!UPDATE_PLAYER", "value": [player.id, (5, 6), 0, True]},
    )

    # Nobody to relay to: nothing is sent, and the server keeps running...
    assert len(lone_client.sent) == sent_before
    # ...but the reported position is still recorded.
    assert player.position == (5, 6)


# ── Server-authoritative mobs ───────────────────────────────────────────────────


def test_update_player_records_position_and_alive_then_relays():
    gs = make_server()
    host = _host_in_room(gs)
    joiner = _connect(gs)
    gs._on_message(joiner, {"command": "!JOIN_ROOM", "value": 1})
    player = gs._players_by_connection[host]

    gs._on_message(
        host, {"command": "!UPDATE_PLAYER", "value": [player.id, (123, 456), 90, True]}
    )

    assert player.position == (123, 456)
    assert player.alive is True
    # Relayed verbatim to room mates so they can interpolate the remote player.
    assert joiner.last_with("!UPDATE_PLAYER")["value"][1] == (123, 456)

    # Death is reported the same way; the server records it for mob targeting.
    gs._on_message(
        host, {"command": "!UPDATE_PLAYER", "value": [player.id, (1, 2), 0, False]}
    )
    assert player.alive is False


def test_spawn_mob_assigns_unique_ids_across_rooms():
    gs = make_server()
    _host_in_room(gs)  # room 1 (host connection not needed here)
    h2 = _connect(gs)
    gs._on_message(
        h2, {"command": "!CREATE_ROOM", "value": ("map", {0: (0, 0)})}
    )  # room 2
    room1, room2 = gs.room_list[1], gs.room_list[2]

    # Both rooms number their own mob 1; the server must keep them distinct.
    mob1 = MobInfo(1, room1, (0, 0), (0, 0))
    mob2 = MobInfo(1, room2, (0, 0), (0, 0))
    gs.spawn_mob(room1, mob1)
    gs.spawn_mob(room2, mob2)

    assert mob1.id != mob2.id
    assert gs.mobs[mob1.id] is mob1
    assert gs.mobs[mob2.id] is mob2

    # Killing room 2's mob must not touch room 1's.
    mob2.hp = 10  # one bullet from dead
    gs._on_message(h2, {"command": "!HIT_MOB", "value": (mob2.id, 10)})
    assert mob1.id in gs.mobs
    assert mob2.id not in gs.mobs


def test_hit_mob_applies_damage_without_killing():
    gs = make_server()
    host = _host_in_room(gs)
    room = gs.room_list[1]
    mob = MobInfo(1, room, (0, 0), (0, 0))
    gs.spawn_mob(room, mob)
    full = mob.hp

    gs._on_message(host, {"command": "!HIT_MOB", "value": (mob.id, 10)})

    assert gs.mobs[mob.id].hp == full - 10
    assert host.last_with("!KILL_MOB") is None  # still alive


def test_hit_mob_lethal_removes_and_broadcasts_kill():
    gs = make_server()
    host = _host_in_room(gs)
    room = gs.room_list[1]
    mob = MobInfo(1, room, (0, 0), (0, 0))
    gs.spawn_mob(room, mob)
    mob.hp = 10  # one bullet from dead

    gs._on_message(host, {"command": "!HIT_MOB", "value": (mob.id, 10)})

    assert mob.id not in gs.mobs
    kill = host.last_with("!KILL_MOB")
    assert kill is not None and kill["value"] == mob.id


def test_hit_on_unknown_mob_is_ignored():
    gs = make_server()
    host = _host_in_room(gs)

    # A stale/duplicate hit on a mob that's already gone must be a safe no-op.
    gs._on_message(host, {"command": "!HIT_MOB", "value": (999, 10)})

    assert 999 not in gs.mobs


def test_simulate_mobs_chases_in_range_living_player():
    gs = make_server()
    host = _host_in_room(gs)
    gs._players_by_connection[host].position = (RANGE_RADIUS // 2, 0)  # in range
    room = gs.room_list[1]
    mob = MobInfo(1, room, (0, -100), (0, 0))  # base is up; player is to the right
    gs.spawn_mob(room, mob)

    gs._simulate_mobs(room, 0.1)

    assert gs.mobs[mob.id].position[0] > 0  # stepped toward the player (+x)


def test_simulate_mobs_ignores_dead_players():
    gs = make_server()
    host = _host_in_room(gs)
    player = gs._players_by_connection[host]
    player.position = (RANGE_RADIUS // 2, 0)  # in range, but...
    player.alive = False  # ...dead, so it must not attract the mob
    room = gs.room_list[1]
    mob = MobInfo(1, room, (0, -100), (0, 0))  # base is up (-y)
    gs.spawn_mob(room, mob)

    gs._simulate_mobs(room, 0.1)

    pos = gs.mobs[mob.id].position
    assert pos[1] < 0 and pos[0] == 0  # went to base, not the corpse


def test_simulate_mobs_out_of_range_returns_to_base():
    gs = make_server()
    host = _host_in_room(gs)
    gs._players_by_connection[host].position = (RANGE_RADIUS * 10, 0)  # far away
    room = gs.room_list[1]
    mob = MobInfo(1, room, (0, -100), (0, 0))  # base is up (-y)
    gs.spawn_mob(room, mob)

    gs._simulate_mobs(room, 0.1)

    assert gs.mobs[mob.id].position[1] < 0  # headed to base, not the distant player


def test_simulate_mobs_redirects_from_dead_players_base():
    gs = make_server(bases={0: (0, 0), 1: (100, 0)})
    host = _host_in_room(gs, base_points={0: (0, 0), 1: (100, 0)})
    joiner = _connect(gs)
    gs._on_message(joiner, {"command": "!JOIN_ROOM", "value": 1})

    host_player = gs._players_by_connection[host]
    joiner_player = gs._players_by_connection[joiner]
    host_player.alive = False  # base (0, 0) owner is down
    joiner_player.position = (100, RANGE_RADIUS * 10)  # alive but far out of range

    room = gs.room_list[1]
    mob = MobInfo(1, room, host_player.base_point, (50, 50))  # targeting the dead base
    gs.spawn_mob(room, mob)

    gs._simulate_mobs(room, 0.1)

    # Peeled off the dead (0, 0) base toward the only living base at (100, 0): +x.
    assert gs.mobs[mob.id].position[0] > 50


def test_broadcast_mobs_sends_id_position_and_hp():
    gs = make_server()
    host = _host_in_room(gs)
    room = gs.room_list[1]
    mob = MobInfo(1, room, (0, 0), (5, 6))
    gs.spawn_mob(room, mob)

    gs._broadcast_mobs(room)

    entries = host.last_with("!UPDATE_MOBS")["value"]
    assert entries == [(mob.id, (5, 6), mob.hp)]


# ── Join in progress ────────────────────────────────────────────────────────


def test_start_game_marks_room_started(monkeypatch):
    gs = make_server()
    host = _host_in_room(gs)
    # Don't spin up the real mob-sim thread; we only care about the flag + message.
    monkeypatch.setattr(gs, "handle_room", lambda room: None)

    gs._on_message(host, {"command": "!START_GAME"})

    assert gs.room_list[1].started is True
    assert host.last_with("!START_GAME") is not None


def test_join_game_in_progress_sends_start_and_live_mobs():
    gs = make_server()
    _host_in_room(gs)
    room = gs.room_list[1]
    room.started = True  # match already running
    # Mobs spawn while only the host is in the room, so the late joiner never saw
    # these SPAWNs — exactly the case that left them in an empty world.
    gs.spawn_mob(room, MobInfo(1, room, (0, 0), (5, 6)))
    gs.spawn_mob(room, MobInfo(2, room, (0, 0), (7, 8)))

    joiner = _connect(gs)
    gs._on_message(joiner, {"command": "!JOIN_ROOM", "value": 1})
    gs._on_message(joiner, {"command": "!JOIN_GAME"})

    assert joiner.last_with("!START_GAME") is not None  # builds their scene
    spawns = [m for m in joiner.sent if m["command"] == "!SPAWN"]
    assert len(spawns) == 2  # seeded with both live mobs they'd missed


def test_the_room_tells_a_guest_whether_the_match_runs():
    gs = make_server()
    host = _host_in_room(gs)
    early = _connect(gs)
    gs._on_message(early, {"command": "!JOIN_ROOM", "value": 1})
    assert early.last_with("!UPDATE_ROOM")["value"].room.started is False
    gs._on_message(early, {"command": "!LEAVE_ROOM"})  # the room has two places

    gs._on_message(host, {"command": "!START_GAME"})
    late = _connect(gs)
    gs._on_message(late, {"command": "!JOIN_ROOM", "value": 1})
    assert late.last_with("!UPDATE_ROOM")["value"].room.started is True


def test_join_game_before_start_just_readies_player():
    gs = make_server()
    _host_in_room(gs)
    joiner = _connect(gs)
    gs._on_message(joiner, {"command": "!JOIN_ROOM", "value": 1})
    joiner_player = gs._players_by_connection[joiner]
    assert joiner_player.is_ready is False

    gs._on_message(joiner, {"command": "!JOIN_GAME"})

    assert joiner_player.is_ready is True
    assert joiner.last_with("!START_GAME") is None  # not started -> no drop-in


def test_simulate_mobs_separates_stacked_mobs():
    gs = make_server()
    _host_in_room(gs)
    room = gs.room_list[1]
    a = MobInfo(1, room, (0, 0), (100, 100))
    b = MobInfo(1, room, (0, 0), (105, 100))  # 5px away, within AVOID_RADIUS
    gs.spawn_mob(room, a)
    gs.spawn_mob(room, b)

    def gap():
        pa, pb = gs.mobs[a.id].position, gs.mobs[b.id].position
        return ((pa[0] - pb[0]) ** 2 + (pa[1] - pb[1]) ** 2) ** 0.5

    before = gap()
    gs._simulate_mobs(room, 0.1)
    assert gap() > before  # separation pushed them apart


# ── walls and pathfinding ────────────────────────────────────────────────────

# 100x100 tile map; a wall in tile column 10 from the top down to row 8, so the
# only way across at y=500 is through the gap under it (y 576..640+).
_WALL = (640, 0, 704, 576)
_MOB_HALF = 15  # MOB_HIT_RECT is 30x30


def _hits_wall(position) -> bool:
    x, y = position
    return (
        x - _MOB_HALF < _WALL[2]
        and x + _MOB_HALF > _WALL[0]
        and y - _MOB_HALF < _WALL[3]
        and y + _MOB_HALF > _WALL[1]
    )


def test_simulated_mob_walks_around_a_wall_to_the_player_without_overlapping_it():
    gs = make_server(walls=[_WALL])
    host = _host_in_room(gs, base_points={0: (0, 0), 1: (10, 10)})
    gs._players_by_connection[host].position = (740, 500)  # right of the wall
    room = gs.room_list[1]
    mob = MobInfo(1, room, (0, 0), (600, 500))  # left of the wall, in range
    gs.spawn_mob(room, mob)

    reached = False
    for _ in range(400):
        gs._simulate_mobs(room, 0.05)
        assert not _hits_wall(mob.position)
        px, py = mob.position
        if (px - 740) ** 2 + (py - 500) ** 2 < 60**2:  # stopped in reach of the player
            reached = True
            break

    assert reached, f"mob stuck at {mob.position}"


def test_simulated_mob_spawned_inside_a_wall_is_moved_out():
    gs = make_server(walls=[_WALL])
    _host_in_room(gs)
    room = gs.room_list[1]
    mob = MobInfo(1, room, (0, 0), (670, 300))  # inside the wall

    gs.spawn_mob(room, mob)

    assert not _hits_wall(mob.position)


def test_create_room_with_an_unknown_map_makes_no_room():
    gs = GameServer()  # the real loader
    conn = _connect(gs)

    gs._on_message(
        conn, {"command": "!CREATE_ROOM", "value": ("../server", {0: (0, 0)})}
    )

    assert gs.room_list == {}
    assert gs._navigators == {}
    reply = conn.last_with("!UPDATE_ROOM")
    assert reply is not None and reply["value"] is False


def test_leaving_the_last_player_drops_the_room_navigator():
    gs = make_server()
    host = _host_in_room(gs)
    assert 1 in gs._navigators

    gs.leave_room(gs._players_by_connection[host])

    assert gs._navigators == {}


def test_sim_tick_after_the_room_is_deleted_is_harmless():
    # The sim thread sleeps between ticks; the last player can leave in between.
    gs = make_server()
    host = _host_in_room(gs)
    room = gs.room_list[1]
    gs.leave_room(gs._players_by_connection[host])
    assert gs._navigators == {}

    gs.spawn_mob(room, MobInfo(1, room, (0, 0), (5, 6)))  # must not raise
    gs._simulate_mobs(room, 0.05)  # must not raise

    assert gs.mobs == {}


def test_create_room_with_a_non_string_map_name_is_refused_not_raised():
    gs = GameServer()
    conn = _connect(gs)

    gs._on_message(conn, {"command": "!CREATE_ROOM", "value": (5, {0: (0, 0)})})

    assert gs.room_list == {}
    reply = conn.last_with("!UPDATE_ROOM")
    assert reply is not None and reply["value"] is False


# -- blank and unknown players (#40) ------------------------------------------


def test_a_new_connection_gets_a_default_name_and_character():
    gs = make_server()
    conn = _connect(gs)

    player = gs._players_by_connection[conn]
    assert player.name == f"Player {player.id}"
    assert player.character_name == CHARACTER_LIST[0]


@pytest.mark.parametrize(
    "value",
    [["", ""], ["   ", "nobody"], [None, None], [7, 3]],
)
def test_set_player_never_keeps_a_blank_name_or_unknown_character(value):
    gs = make_server()
    conn = _connect(gs)

    gs._on_message(conn, {"command": "!SET_PLAYER", "value": value})

    player = gs._players_by_connection[conn]
    assert player.name == f"Player {player.id}"
    assert player.character_name == CHARACTER_LIST[0]


def test_set_player_keeps_a_valid_name_with_a_blank_character():
    gs = make_server()
    conn = _connect(gs)

    gs._on_message(conn, {"command": "!SET_PLAYER", "value": ["Alice", ""]})

    player = gs._players_by_connection[conn]
    assert (player.name, player.character_name) == ("Alice", CHARACTER_LIST[0])


# -- untrusted values (second review of #39) ------------------------------------


def test_a_name_with_a_null_character_is_cleaned_before_it_reaches_the_room():
    gs = make_server()
    conn = _connect(gs)

    gs._on_message(conn, {"command": "!SET_PLAYER", "value": ["a\0b\n", "robot"]})

    assert gs._players_by_connection[conn].name == "ab"


def test_a_long_name_is_cut():
    gs = make_server()
    conn = _connect(gs)

    gs._on_message(conn, {"command": "!SET_PLAYER", "value": ["n" * 200, "robot"]})

    assert gs._players_by_connection[conn].name == "n" * 32


def test_a_room_with_base_numbers_the_map_does_not_have_is_refused():
    gs = make_server(bases={1: (5, 5), 2: (6, 6)})
    conn = _connect(gs)

    gs._on_message(conn, {"command": "!CREATE_ROOM", "value": ("level2", {0: (0, 0)})})

    assert gs.room_list == {}
    assert conn.last_with("!UPDATE_ROOM")["value"] is False


def test_a_room_takes_its_base_points_from_the_map():
    gs = make_server(bases={1: (5, 5), 2: (6, 6)})
    conn = _connect(gs)

    gs._on_message(
        conn, {"command": "!CREATE_ROOM", "value": ("level2", {1: (900, 900)})}
    )

    assert gs.room_list[1].base_points == {1: (5, 5)}


def test_create_room_with_a_real_map_uses_its_bases():
    gs = GameServer()
    conn = _connect(gs)

    gs._on_message(
        conn, {"command": "!CREATE_ROOM", "value": ("level2", {"0": [0, 0]})}
    )
    assert gs.room_list == {}  # level2 has bases 1 to 4

    gs._on_message(
        conn, {"command": "!CREATE_ROOM", "value": ("level2", {"1": [0, 0]})}
    )
    assert gs.room_list[1].base_points == {1: (1568.0, 1568.0)}


def test_start_game_outside_a_room_is_logged_and_dropped():
    logged = []
    gs = GameServer(on_status=logged.append)
    conn = _connect(gs)

    gs._on_message(conn, {"command": "!START_GAME"})

    assert any("START_GAME outside a room" in line for line in logged)


def test_a_failing_handler_does_not_end_the_connection_thread(monkeypatch):
    gs = make_server()
    monkeypatch.setattr(GameServer, "reraise_handler_errors", False)
    conn = _connect(gs)

    def broken(*_args):
        raise RuntimeError("a bug of ours")

    gs._handlers["!GET_READY"] = broken

    gs._on_message(conn, {"command": "!GET_READY"})  # logged, not raised


def test_our_own_handler_bug_still_fails_the_tests():
    gs = make_server()
    conn = _connect(gs)

    def broken(*_args):
        raise RuntimeError("a bug of ours")

    gs._handlers["!GET_READY"] = broken

    with pytest.raises(RuntimeError):
        gs._on_message(conn, {"command": "!GET_READY"})


def test_a_failing_tick_does_not_end_the_rooms_simulation(monkeypatch):
    gs = make_server()
    monkeypatch.setattr(GameServer, "reraise_handler_errors", False)
    _host_in_room(gs)
    room = gs.room_list[1]
    ticks = []

    def tick(_room, _dt):
        ticks.append(1)
        if len(ticks) == 1:
            raise OverflowError("a bad value")
        gs.room_list.clear()  # the room goes away: the loop ends

    gs._simulate_mobs = tick
    monkeypatch.setattr("net.game_server.time.sleep", lambda _s: None)

    gs.handle_room(room)

    assert len(ticks) == 2  # it carried on after the first tick failed
