"""The Outpost map and the shared base: the map's layout, the base's HP (server and
offline), the end of the match, and the messages that carry them."""

import logging
from types import SimpleNamespace

import pygame
import pytest

from app.game import Game
from app.gameplay_scene import GameplayScene
from gameplay.map import Map
from gameplay.pathfinding import (
    Outpost,
    load_map_bases,
    load_map_navigator,
    load_map_outpost,
)
from net.commands import Command
from net.game_server import GameServer
from net.player_info import MobInfo, PlayerInfo
from net.room import Room
from net.validate import check_from_server
from util.constants import (
    ATTACK_COOLDOWN_MS,
    CORE_DAMAGE,
    CORE_MAX_HP,
    DEFAULT_MAP,
    Mode,
)
from _util import FakeConnection
from test_game_server import _connect, make_server

OUTPOST_TMX = "assets/maps/outpost.tmx"
LEVEL2_TMX = "assets/maps/level2.tmx"
CENTER = (1280.0, 1280.0)  # the middle of 40x40 tiles of 64 px


class Walls:
    def __init__(self):
        self.walls = []


# ── the map ──────────────────────────────────────────────────────────────────


def test_the_lobby_builds_rooms_on_the_outpost():
    assert DEFAULT_MAP == "outpost"


def test_the_base_is_two_by_two_tiles_in_the_exact_center():
    outpost = load_map_outpost(OUTPOST_TMX)

    assert outpost is not None
    assert outpost.core == CENTER
    core = Map(Walls(), OUTPOST_TMX).core_rect
    assert core is not None
    assert core.size == (128, 128) and core.center == (1280, 1280)


def test_there_are_four_player_spawns_around_the_base():
    bases = load_map_bases(OUTPOST_TMX)
    spawns = Map(Walls(), OUTPOST_TMX).spawn_points

    assert set(bases) == set(spawns) == {1, 2, 3, 4}
    for point in spawns.values():
        # Right around the base: within three tiles of its center, outside the base.
        assert 128 / 2 < max(abs(point[0] - 1280), abs(point[1] - 1280)) <= 3 * 64


def test_zombies_enter_along_the_edges():
    outpost = load_map_outpost(OUTPOST_TMX)

    assert outpost is not None
    assert len(outpost.entrances) >= 8
    for x, y in outpost.entrances:
        assert min(x, y, 2560 - x, 2560 - y) < 64  # in the outermost tile ring


def test_every_entrance_has_a_way_to_the_base_and_every_cell_inside_a_house_too():
    navigator = load_map_navigator(OUTPOST_TMX)
    outpost = load_map_outpost(OUTPOST_TMX)
    grid = navigator.grid
    assert outpost is not None
    goal_cell = grid.cell_of(outpost.core)
    field = grid.flow_field(goal_cell[1] * grid.cols + goal_cell[0])

    for entrance in outpost.entrances:
        cx, cy = grid.cell_of(entrance)
        assert grid.is_open(cx, cy)
        assert cy * grid.cols + cx in field, f"entrance {entrance} is walled off"
    open_cells = sum(1 for cell in grid.blocked if not cell)
    # The field reaches every open cell: no sealed room, no boxed-in corner.
    assert len(field) == open_cells


def test_the_map_has_enterable_houses():
    grid = load_map_navigator(OUTPOST_TMX).grid
    # A house is a closed ring of wall cells; a flood from outside cannot reach its
    # inside except through a doorway, so the inside cells are reached only via one.
    # Count them as the open cells that have walls on every side within 4 tiles.
    houses = 0
    seen: set[tuple[int, int]] = set()
    for y in range(grid.rows):
        for x in range(grid.cols):
            if (x, y) in seen or not grid.is_open(x, y):
                continue
            # Flood this open region without passing through any doorway cell:
            # doorways are the open cells with walls on two opposite sides.
            region, todo = set(), [(x, y)]
            while todo:
                cx, cy = todo.pop()
                if (cx, cy) in region or not grid.is_open(cx, cy):
                    continue
                if not grid.in_bounds(cx, cy):
                    continue
                opposite = (
                    not grid.is_open(cx - 1, cy) and not grid.is_open(cx + 1, cy)
                ) or (not grid.is_open(cx, cy - 1) and not grid.is_open(cx, cy + 1))
                if opposite:
                    continue
                region.add((cx, cy))
                todo += [(cx + 1, cy), (cx - 1, cy), (cx, cy + 1), (cx, cy - 1)]
            seen |= region
            on_edge = any(
                cx in (0, grid.cols - 1) or cy in (0, grid.rows - 1)
                for cx, cy in region
            )
            if not on_edge and 4 <= len(region) <= 40:
                houses += 1
    assert houses == 8


def test_a_map_without_a_core_keeps_a_base_per_player():
    assert load_map_outpost(LEVEL2_TMX) is None
    level2 = Map(Walls(), LEVEL2_TMX)
    assert level2.core_rect is None and level2.outpost is None
    assert set(load_map_bases(LEVEL2_TMX)) == {1, 2, 3, 4}


# ── the room's spawner and the base's HP ─────────────────────────────────────


def _room(outpost=None):
    bases = {1: (100.0, 100.0), 2: (200.0, 100.0)}
    room = Room(1, "x", bases, is_online=False, outpost=outpost)
    room.add_player(PlayerInfo(1, name="A", character_name="robot"), True)
    return room


def test_with_a_shared_base_zombies_come_in_at_an_entrance_and_head_for_the_base():
    entrances = ((0.0, 0.0), (2560.0, 5.0))
    room = _room(Outpost((1280.0, 1280.0), entrances))
    spawned = []

    room.update(spawned.append, 16, 0)

    assert len(spawned) == 1
    assert spawned[0].position in entrances
    assert spawned[0].target_base == (1280.0, 1280.0)


def test_a_dead_player_still_has_zombies_coming_at_the_shared_base():
    room = _room(Outpost((1280.0, 1280.0), ((0.0, 0.0),)))
    room[0].alive = False
    spawned = []

    room.update(spawned.append, 16, 0)

    assert len(spawned) == 1  # the base still stands; the wave does not wait


def test_without_a_shared_base_a_zombie_still_comes_for_a_players_own_base():
    room = _room()
    spawned = []

    room.update(spawned.append, 16, 0)

    assert spawned[0].target_base == (100.0, 100.0)


def test_the_base_loses_hp_and_never_goes_below_zero():
    room = _room(Outpost(CENTER, ((0.0, 0.0),)))
    assert room.core_hp == CORE_MAX_HP == 1000 and not room.core_destroyed

    room.damage_core(CORE_DAMAGE)
    assert room.core_hp == 990

    room.damage_core(5000)
    assert room.core_hp == 0 and room.core_destroyed

    room.reset_core()
    assert room.core_hp == CORE_MAX_HP and not room.core_destroyed


def test_a_room_without_a_shared_base_is_never_destroyed():
    assert not _room().core_destroyed


# ── the server owns the base's HP ────────────────────────────────────────────

OUTPOST = Outpost(CENTER, ((0.0, 0.0),))


def _match(gs: GameServer):
    """A room of two players that has room for a third."""
    host, guest = _connect(gs), _connect(gs)
    bases = {1: (1, 1), 2: (2, 2), 3: (3, 3)}
    gs._on_message(host, {"command": "!CREATE_ROOM", "value": ("map", bases)})
    gs._on_message(guest, {"command": "!JOIN_ROOM", "value": 1})
    for conn in (host, guest):
        conn.sent.clear()
    return host, guest, gs.room_list[1]


def _zombie_at_the_base(gs, room, offset=(0, 80)):
    """A normal zombie standing flush against the base's lower side (it is solid, so a
    zombie can't stand in it): 64 px to its edge plus the zombie's 15."""
    mob = MobInfo(1, room, CENTER, (CENTER[0] + offset[0], CENTER[1] + offset[1]))
    gs.spawn_mob(room, mob)
    return mob


def _ticks(gs, room, count):
    for _ in range(count):
        gs._simulate_mobs(room, 0.05)


def test_a_zombie_at_the_base_winds_up_then_hits_it_once_a_second():
    gs = make_server(outpost=OUTPOST)
    host, guest, room = _match(gs)
    mob = _zombie_at_the_base(gs, room)

    _ticks(gs, room, 8)  # 7 steps of wind-up so far: 350 of 400 ms
    assert room.core_hp == CORE_MAX_HP  # no damage on mere contact
    _ticks(gs, room, 1)
    assert room.core_hp == CORE_MAX_HP - CORE_DAMAGE  # the hit, once

    _ticks(gs, room, 27)  # the cooldown (20 ticks) and 7 steps of the next wind-up
    assert room.core_hp == CORE_MAX_HP - CORE_DAMAGE
    _ticks(gs, room, 1)
    assert room.core_hp == CORE_MAX_HP - 2 * CORE_DAMAGE
    assert ATTACK_COOLDOWN_MS == 1000 and mob.id in gs.mobs


def test_a_zombie_far_from_the_base_does_not_hit_it():
    gs = make_server(outpost=OUTPOST)
    _host, _guest, room = _match(gs)
    _zombie_at_the_base(gs, room, offset=(0, 500))

    gs._simulate_mobs(room, 0.05)

    assert room.core_hp == CORE_MAX_HP


def test_a_zombie_standing_at_the_base_stays_there():
    gs = make_server(outpost=OUTPOST)
    _host, _guest, room = _match(gs)
    mob = _zombie_at_the_base(gs, room, offset=(0, 80))  # at the base's edge

    for _ in range(5):
        gs._simulate_mobs(room, 0.05)

    assert mob.position == (CENTER[0], CENTER[1] + 80)


def test_a_zombie_chases_a_player_who_comes_close_even_at_the_base():
    gs = make_server(outpost=OUTPOST)
    host, _guest, room = _match(gs)
    player = gs._players_by_connection[host]
    player.position = (CENTER[0] + 200, CENTER[1] + 80)
    mob = _zombie_at_the_base(gs, room)

    gs._simulate_mobs(room, 0.05)

    assert mob.position[0] > CENTER[0]  # moved toward the player


def test_a_dead_players_base_is_not_a_reason_to_leave_the_shared_base():
    gs = make_server(outpost=OUTPOST)
    host, guest, room = _match(gs)
    gs._players_by_connection[host].alive = False
    gs._players_by_connection[guest].position = (CENTER[0], CENTER[1] + 3000)
    mob = _zombie_at_the_base(gs, room)

    gs._simulate_mobs(room, 0.05)

    assert mob.position == (CENTER[0], CENTER[1] + 80)


def test_both_players_get_the_base_hp_when_it_changes_and_game_over_at_zero(
    monkeypatch,
):
    gs = make_server(outpost=OUTPOST)
    host, guest, room = _match(gs)
    _zombie_at_the_base(gs, room)
    room.core_hp = CORE_DAMAGE  # one hit from the end
    room.survived_ms = 93_500
    monkeypatch.setattr(room, "update", lambda spawn, dt_ms, alive: None)
    monkeypatch.setattr("net.game_server.time.sleep", lambda _s: None)

    gs.handle_room(room)  # runs until the base is down, then returns

    for conn in (host, guest):
        assert conn.last_with(Command.BASE_HP)["value"] == 0
        assert conn.last_with(Command.GAME_OVER)["value"] >= 93_500
        assert conn.commands().index(Command.BASE_HP) < conn.commands().index(
            Command.GAME_OVER
        )
    assert not [m for m in gs.mobs.values() if m.room is room]  # the zombies are gone


def _end_a_match(gs, room, monkeypatch):
    """Run the room's simulation until the base falls (one zombie at it, one hit left)."""
    _zombie_at_the_base(gs, room)
    room.core_hp = CORE_DAMAGE
    room.survived_ms = 93_500
    monkeypatch.setattr(room, "update", lambda spawn, dt_ms, alive: None)
    monkeypatch.setattr("net.game_server.time.sleep", lambda _s: None)
    gs.handle_room(room)


def test_after_game_over_the_room_waits_again_like_a_fresh_one(monkeypatch):
    gs = make_server(outpost=OUTPOST)
    host, guest, room = _match(gs)
    room.started = True
    gs._players_by_connection[guest].is_ready = True
    _end_a_match(gs, room, monkeypatch)

    assert not room.started
    assert room.core_hp == CORE_MAX_HP and room.survived_ms == 0
    assert [p.is_ready for p in room] == [True, False]  # the ruler, then the guest
    for conn in (host, guest):  # the room page shows READY / START GAME again
        assert conn.commands()[-1] == "!UPDATE_ROOM"
    listed = _connect(gs)
    gs._on_message(listed, {"command": "!LIST_ROOMS", "value": None})
    assert listed.last_with("!LIST_ROOMS")["value"][0]["started"] is False


def test_a_member_who_stayed_on_the_room_page_can_join_and_the_ruler_can_restart(
    monkeypatch,
):
    gs = make_server(outpost=OUTPOST)
    host, guest, room = _match(gs)
    late = _connect(gs)
    gs._on_message(late, {"command": "!JOIN_ROOM", "value": 1})
    room.started = True
    _end_a_match(gs, room, monkeypatch)
    late.sent.clear()

    gs._on_message(late, {"command": "!JOIN_GAME", "value": None})  # ready up
    started = []
    monkeypatch.setattr(gs, "handle_room", lambda r: started.append(r))
    gs._on_message(host, {"command": "!START_GAME", "value": None})

    assert gs._players_by_connection[late].is_ready
    assert late.last_with("!UPDATE_ROOM")["value"] is not False
    assert room.started and started == [room]
    assert room.core_hp == CORE_MAX_HP and room.survived_ms == 0
    assert late.last_with("!START_GAME") is not None
    newcomer = _connect(gs)  # the room is full (three bases): answered, not ignored
    gs._on_message(newcomer, {"command": "!JOIN_ROOM", "value": 1})
    assert len(room) == 3
    assert newcomer.last_with("!UPDATE_ROOM")["value"] is False


def test_a_player_who_joins_a_running_match_is_told_the_base_hp():
    gs = make_server(outpost=OUTPOST)
    host, _guest, room = _match(gs)
    room.started = True
    room.core_hp = 640
    late = _connect(gs)
    gs._on_message(late, {"command": "!JOIN_ROOM", "value": 1})
    late.sent.clear()

    gs._on_message(late, {"command": "!JOIN_GAME", "value": None})

    assert late.last_with(Command.BASE_HP)["value"] == 640


def test_a_server_creates_the_outposts_room_with_its_base_from_the_map():
    gs = GameServer()
    conn = FakeConnection()
    gs._on_connect(conn)
    gs._on_message(conn, {"command": "!SET_PLAYER", "value": ["", ""]})

    gs._on_message(
        conn, {"command": "!CREATE_ROOM", "value": (DEFAULT_MAP, {"1": [0, 0]})}
    )

    room = gs.room_list[1]
    assert room.outpost is not None and room.outpost.core == CENTER
    assert set(room.base_points) == {1}


# ── the messages ─────────────────────────────────────────────────────────────


@pytest.mark.parametrize(
    "command, value",
    [(Command.BASE_HP, 0), (Command.BASE_HP, 1000), (Command.GAME_OVER, 123_456)],
)
def test_the_client_accepts_the_base_messages(command, value):
    check_from_server(command, value)


@pytest.mark.parametrize(
    "command, value",
    [
        (Command.BASE_HP, -1),
        (Command.BASE_HP, 10**7),
        (Command.BASE_HP, "800"),
        (Command.BASE_HP, True),
        (Command.BASE_HP, float("nan")),
        (Command.BASE_HP, None),
        (Command.BASE_HP, [1]),
        (Command.GAME_OVER, -5),
        (Command.GAME_OVER, 2**40),
        (Command.GAME_OVER, "9"),
        (Command.GAME_OVER, 1.5),
        (Command.GAME_OVER, None),
    ],
)
def test_the_client_drops_a_bad_base_message(command, value):
    with pytest.raises(ValueError):
        check_from_server(command, value)


# ── the client ───────────────────────────────────────────────────────────────


@pytest.fixture
def offline_match(monkeypatch):
    monkeypatch.setenv("SDL_AUDIODRIVER", "dummy")
    clock = [0]
    monkeypatch.setattr(pygame.time, "get_ticks", lambda: clock[0])
    game = Game()
    game.mode = Mode.OFFLINE
    game.clock = SimpleNamespace(
        get_time=lambda: 25
    )  # every frame is 25 ms: the longest the scene steps
    game.lobby.set_player("Tester", "robot")
    game.lobby.create_room(DEFAULT_MAP)
    assert isinstance(game.gameplay, GameplayScene)
    return game, game.gameplay, clock


def test_an_offline_zombie_at_the_base_hits_it_and_the_hp_bar_follows(offline_match):
    game, scene, clock = offline_match
    assert scene.core_rect is not None and scene.core_hp == CORE_MAX_HP
    scene.player.update_position((100, 100))  # far away: the zombie is not after them
    scene.mobs.add_mob(MobInfo(1, None, CENTER, (CENTER[0], CENTER[1] + 80)))

    for _ in range(16):  # the wind-up: no damage yet
        scene.update()
    assert scene.core_hp == CORE_MAX_HP
    scene.update()

    assert scene.core_hp == CORE_MAX_HP - CORE_DAMAGE
    assert scene._room.core_hp == scene.core_hp
    scene.draw()  # the bar draws without error


def test_offline_game_over_shows_the_time_survived_and_freezes_the_world(offline_match):
    game, scene, clock = offline_match
    scene._room.core_hp = CORE_DAMAGE
    scene._room.survived_ms = 61_000
    scene.player.update_position((100, 100))  # far away: the zombie is not after them
    scene.mobs.add_mob(MobInfo(1, None, CENTER, (CENTER[0], CENTER[1] + 80)))

    for _ in range(17):
        scene.update()

    assert scene.core_hp == 0
    assert scene._game_over_ms is not None and scene._game_over_ms >= 61_000
    assert scene._game_over_panel["game_over"]["time"].text == "Time survived: 1:01"
    position = scene.player.position.copy()
    scene.update()
    assert scene.player.position == position  # frozen under the end screen
    scene.draw()


def test_the_main_menu_button_of_the_end_screen_leaves_the_match(offline_match):
    game, scene, _clock = offline_match
    scene.game_over(5000)
    button = scene._game_over_menu_button
    game.mouse.position = button.rect.center
    for kind in (pygame.MOUSEBUTTONDOWN, pygame.MOUSEBUTTONUP):
        scene.handle_event(pygame.event.Event(kind, button=1, pos=button.rect.center))

    assert game.gameplay is None


def test_a_restarted_offline_match_starts_with_a_whole_base(offline_match):
    game, scene, _clock = offline_match
    scene.hit_core(CORE_DAMAGE * 5)
    assert scene._room.core_hp < CORE_MAX_HP

    game.start()

    assert game.gameplay is not scene
    assert (
        game.gameplay.core_hp == CORE_MAX_HP
        and game.gameplay._room.core_hp == CORE_MAX_HP
    )


def test_online_the_clients_follow_the_servers_messages(offline_match):
    game, scene, _clock = offline_match

    game.get_data({"command": Command.BASE_HP, "value": 420})
    assert scene.core_hp == 420

    game.get_data({"command": Command.GAME_OVER, "value": 125_000})
    game.get_data(
        {"command": Command.GAME_OVER, "value": 999}
    )  # a repeat changes nothing
    assert scene._game_over_ms == 125_000
    assert scene.core_hp == 0
    assert scene._game_over_panel["game_over"]["time"].text == "Time survived: 2:05"


@pytest.mark.parametrize(
    "ms, text",
    [(0, "0:00"), (59_999, "0:59"), (3_600_000, "1:00:00"), (3_725_000, "1:02:05")],
)
def test_time_survived_is_formatted_as_minutes_and_seconds(ms, text):
    assert GameplayScene.format_survived(ms) == text


def test_a_zombie_from_every_entrance_walks_to_the_base_and_hits_it():
    """The real map, one zombie at a time: none gets stuck on a house corner, a tree
    or a crate on its way."""
    gs = GameServer()
    host = _connect(gs)
    gs._on_message(
        host, {"command": "!CREATE_ROOM", "value": (DEFAULT_MAP, {"1": [0, 0]})}
    )
    room = gs.room_list[1]
    assert room.outpost is not None
    gs._players_by_connection[host].alive = False  # nobody to chase
    for number, entrance in enumerate(room.outpost.entrances, 1):
        mob = MobInfo(number, room, room.outpost.core, entrance)
        gs.spawn_mob(room, mob)
        hp = room.core_hp
        for _ in range(60 * 20):  # up to a minute, 20 ticks a second
            gs._simulate_mobs(room, 0.05)
            if room.core_hp < hp:
                break
        assert room.core_hp < hp, f"{entrance} never got there"
        del gs.mobs[mob.id]


def test_the_end_of_a_match_is_logged_once(offline_match, caplog):
    _game, scene, _clock = offline_match
    scene.wave = 4
    caplog.set_level(logging.INFO)

    scene.game_over(61_000)
    scene.game_over(61_000)  # a repeated message

    assert caplog.messages == ["Match over: wave 4 reached, survived 1:01"]
