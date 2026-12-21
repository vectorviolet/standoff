"""The solid base and the zombie attack state (#52): the state machine, the base as a block
for walkers and routes, the attack timeline offline and on the server, and the messages that
show the server's state to the clients."""

from types import SimpleNamespace

import pytest
from pygame.math import Vector2 as Vec

from app.game import Game
from app.gameplay_scene import GameplayScene
from gameplay.attack import (
    TARGET_BASE,
    TARGET_PLAYER,
    CHASE,
    CODE_CHASE,
    CODE_COOLDOWN,
    CODE_WINDUP_BASE,
    CODE_WINDUP_PLAYER,
    COOLDOWN,
    NO_PLAYER,
    WINDUP,
    Attack,
)
from gameplay.pathfinding import NavGrid, Navigator
from net.commands import Command
from net.player_info import MobInfo
from util.constants import (
    ATTACK_COOLDOWN_MS,
    ATTACK_REACH_BASE,
    CORE_DAMAGE,
    CORE_MAX_HP,
    CORE_SIZE,
    DEFAULT_MAP,
    ZOMBIE_KINDS,
    Mode,
)
from test_game_server import make_server
from test_outpost import CENTER, OUTPOST, _match, _zombie_at_the_base

# ── the state machine ────────────────────────────────────────────────────────


def test_a_zombie_in_reach_winds_up_hits_once_and_waits_its_cooldown():
    attack = Attack(400, ATTACK_COOLDOWN_MS)
    hits = []
    phases = []
    for _ in range(40):  # 50 ms each: 2 seconds
        hits.append(attack.update(50, True, TARGET_PLAYER))
        phases.append(attack.phase)

    assert hits.index(True) == 8  # started on the first call, 8 steps of 50 ms later
    assert phases[:8] == [WINDUP] * 8 and phases[8] == COOLDOWN
    assert sum(hits) == 2  # the next one lands 1000 ms of cooldown + 400 ms later
    assert hits.index(True, 9) == 8 + 20 + 9 - 1


def test_the_hit_lands_only_when_the_windup_is_over():
    attack = Attack(600, 1000)
    attack.update(0, True, TARGET_BASE)  # starts
    assert attack.update(599, True, TARGET_BASE) is False
    assert attack.progress == pytest.approx(599 / 600)
    assert attack.update(1, True, TARGET_BASE) is True
    assert attack.phase == COOLDOWN and attack.progress == 0


def test_no_target_in_reach_means_no_attack():
    attack = Attack(400, 1000)

    assert not any(attack.update(50, False, TARGET_PLAYER) for _ in range(100))
    assert attack.phase == CHASE


def test_leaving_reach_cancels_the_windup_and_a_new_one_starts_from_zero():
    attack = Attack(400, 1000)
    attack.update(0, True, TARGET_PLAYER)
    attack.update(300, True, TARGET_PLAYER)
    assert attack.progress == 0.75

    assert attack.update(50, False, TARGET_PLAYER) is False
    assert attack.phase == CHASE and attack.progress == 0

    attack.update(50, True, TARGET_PLAYER)  # back in reach: starts over
    assert attack.phase == WINDUP and attack.progress == 0
    assert attack.update(399, True, TARGET_PLAYER) is False
    assert attack.update(1, True, TARGET_PLAYER) is True


def test_a_player_coming_into_range_takes_a_zombie_off_the_base():
    attack = Attack(400, 1000)
    attack.update(0, True, TARGET_BASE)  # winding up on the base
    attack.update(300, True, TARGET_BASE)

    attack.update(
        50, True, TARGET_PLAYER
    )  # now a player is the target: the base attack is void
    assert attack.on_player and attack.progress == 0
    assert attack.update(400, True, TARGET_PLAYER) is True


def test_a_cooldown_that_ends_lets_the_next_windup_start_in_the_same_step():
    attack = Attack(400, 1000)
    attack.update(0, True, TARGET_PLAYER)
    attack.update(400, True, TARGET_PLAYER)
    assert attack.phase == COOLDOWN

    attack.update(1000, True, TARGET_PLAYER)

    assert attack.phase == WINDUP and attack.elapsed == 0


@pytest.mark.parametrize(
    ("phase", "on_player", "code"),
    [
        (CHASE, False, CODE_CHASE),
        (WINDUP, False, CODE_WINDUP_BASE),
        (WINDUP, True, CODE_WINDUP_PLAYER),
        (COOLDOWN, True, CODE_COOLDOWN),
    ],
)
def test_the_state_travels_as_a_code_and_comes_back(phase, on_player, code):
    attack = Attack(400, 1000)
    attack.phase = phase
    attack.target = TARGET_PLAYER if on_player else TARGET_BASE
    assert attack.code == code

    other = Attack(400, 1000)
    other.set_code(code)
    assert other.code == code and other.phase == phase


def test_following_the_server_lets_the_windup_grow_to_its_end_and_no_further():
    attack = Attack(400, 1000)
    attack.set_code(CODE_WINDUP_PLAYER)
    attack.follow(100)
    assert attack.progress == 0.25
    attack.follow(10_000)  # the server is late with the hit: the lunge waits at its end
    assert attack.progress == 1 and attack.phase == WINDUP
    attack.set_code(CODE_WINDUP_PLAYER)  # the same state again changes nothing
    assert attack.progress == 1


def test_every_type_has_its_windup_in_the_table():
    assert {n: k.windup_ms for n, k in ZOMBIE_KINDS.items()} == {
        "normal": 400,
        "runner": 400,
        "tank": 600,
        "boss": 600,
    }


# ── the base is a block for routes ───────────────────────────────────────────

TILE = 64


def navigator_with_core():
    navigator = Navigator(NavGrid(20, 20, TILE, []))
    navigator.set_core((10 * TILE, 10 * TILE))  # cells 9-10, like the Outpost's 2x2
    return navigator


def test_the_base_blocks_its_cells_and_lines_through_it():
    navigator = navigator_with_core()
    grid = navigator.grid

    assert not any(grid.is_open(x, y) for x in (9, 10) for y in (9, 10))
    assert grid.is_open(8, 9) and grid.is_open(11, 11)
    assert not grid.line_clear((3 * TILE, 10 * TILE), (17 * TILE, 10 * TILE))


def test_a_base_field_aims_at_the_cells_around_the_base_and_then_at_the_base():
    navigator = navigator_with_core()
    target = (10 * TILE, 10 * TILE)
    ring = {(8, 8), (11, 11), (8, 11), (11, 8), (10, 8), (8, 10)}
    assert all(
        navigator._core_ring & {y * 20 + x} for x, y in ring
    )  # 12 open cells around it
    assert len(navigator._core_ring) == 12

    # From far away on the left, the route ends in a ring cell, never inside the base.
    position = (2.5 * TILE, 10 * TILE)
    cells = []
    for _ in range(400):
        dx, dy = navigator.direction(position, target, False)
        position = (position[0] + dx * 10, position[1] + dy * 10)
        cell = navigator.grid.cell_of(position)
        assert cell not in {(9, 9), (10, 9), (9, 10), (10, 10)} or cells[-1] in ring
        cells.append(cell)
        if cell in ring:
            break
    assert cells[-1] in ring


def test_a_walker_from_every_side_ends_up_at_the_base_without_entering_it():
    navigator = navigator_with_core()
    grid = navigator.grid
    target = (10 * TILE, 10 * TILE)
    for start in [
        (1, 1),
        (18, 1),
        (1, 18),
        (18, 18),
        (10, 1),
        (1, 10),
        (18, 10),
        (10, 18),
    ]:
        x, y = (start[0] + 0.5) * TILE, (start[1] + 0.5) * TILE
        for _ in range(600):
            dx, dy = navigator.direction((x, y), target, False)
            x, y = grid.move_box((x, y), (dx * 4, dy * 4), 15, 15)
            core = (9 * TILE, 9 * TILE, 11 * TILE, 11 * TILE)
            assert not (
                core[0] < x + 15
                and x - 15 < core[2]
                and core[1] < y + 15
                and y - 15 < core[3]
            )
        gap = max(abs(x - 10 * TILE), abs(y - 10 * TILE)) - CORE_SIZE / 2 - 15
        assert 0 <= gap < ATTACK_REACH_BASE, f"{start}: {gap}"


def test_a_chase_past_the_base_goes_around_it():
    navigator = navigator_with_core()
    grid = navigator.grid
    start, player = (
        (7.5 * TILE, 10 * TILE),
        (13 * TILE, 10 * TILE),
    )  # the base in between
    x, y = start
    top = bottom = y
    for _ in range(400):
        dx, dy = navigator.direction((x, y), player, True)
        x, y = grid.move_box((x, y), (dx * 4, dy * 4), 15, 15)
        top, bottom = min(top, y), max(bottom, y)
        if abs(x - player[0]) < 10:
            break
    assert abs(x - player[0]) < 10, f"stuck at {(x, y)}"
    assert top < 9 * TILE - 15 or bottom > 11 * TILE + 15  # went over or under it


# ── the base is solid for walkers ────────────────────────────────────────────


@pytest.fixture
def match(monkeypatch):
    monkeypatch.setenv("SDL_AUDIODRIVER", "dummy")
    game = Game()
    game.mode = Mode.OFFLINE
    game.clock = SimpleNamespace(
        get_time=lambda: 25
    )  # the longest frame the scene steps
    game.lobby.set_player("Tester", "robot")
    game.lobby.create_room(DEFAULT_MAP)
    assert isinstance(game.gameplay, GameplayScene)
    game.gameplay.delta_time = (
        1.5  # what a 25 ms frame sets; the tests step mobs by hand
    )
    return game.gameplay


def test_a_player_cannot_walk_into_the_base(match):
    scene = match
    core = scene.core_rect
    assert core is not None
    for start, step in [
        ((core.centerx, core.bottom + 60), Vec(0, -5)),
        ((core.centerx, core.top - 60), Vec(0, 5)),
        ((core.left - 60, core.centery), Vec(5, 0)),
        ((core.right + 60, core.centery), Vec(-5, 0)),
    ]:
        scene.player.update_position(start)
        for _ in range(60):
            scene.player.move(step)
            assert not scene.player.hit_rect.colliderect(core)
        assert scene.player.hit_rect.inflate(2, 2).colliderect(
            core
        )  # it got to the wall


def test_a_bullet_still_flies_over_the_base(match):
    scene = match
    base = next(w for w in scene.walls if not w.blocks_bullets)

    assert base.rect == scene.core_rect
    assert all(w.blocks_bullets for w in scene.walls if w is not base)


def test_an_offline_zombie_walks_to_the_base_and_stops_against_it(match):
    scene = match
    scene.player.update_position((100, 100))
    mob = scene.mobs.add_mob(
        MobInfo(1, None, CENTER, (CENTER[0] - 400, CENTER[1] + 30))
    )
    scene.mobs[:] = [mob]
    for _ in range(600):
        mob.update()
        assert not mob.hit_rect.colliderect(scene.core_rect)
        if mob.attack.phase == WINDUP:
            break
    assert mob.attack.phase == WINDUP and mob._at_core()


def test_an_offline_zombie_chasing_a_player_behind_the_base_goes_around_it(match):
    scene = match
    core = scene.core_rect
    scene.player.update_position((core.right + 150, core.centery))
    mob = scene.mobs.add_mob(MobInfo(1, None, CENTER, (core.left - 150, core.centery)))
    mob.is_network = False
    scene.mobs[:] = [mob]
    ys = []
    for _ in range(900):
        mob.update()
        assert not mob.hit_rect.colliderect(core)
        ys.append(mob.hit_rect.centery)
        if mob.attack.phase == WINDUP:
            break
    assert mob.attack.phase == WINDUP and mob.chasing_player
    assert mob.hit_rect.centerx > core.right  # it is on the player's side now
    assert min(ys) < core.top or max(ys) > core.bottom


def test_no_damage_on_mere_contact_offline(match):
    scene = match
    player = scene.player
    player.update_position((600, 600))
    start_hp = player.hp
    mob = scene.mobs.add_mob(MobInfo(1, None, CENTER, (600, 600)))  # on top of them
    scene.mobs[:] = [mob]

    for _ in range(15):  # 15 of the 16 steps of a 400 ms wind-up
        mob.update()
    assert player.hp == start_hp and mob.attack.phase == WINDUP
    mob.update()
    mob.update()

    assert player.hp == start_hp - mob.damage


# ── the server's simulation ──────────────────────────────────────────────────


def _box_hits_base(position, half=15):
    return (
        abs(position[0] - CENTER[0]) < CORE_SIZE / 2 + half
        and abs(position[1] - CENTER[1]) < CORE_SIZE / 2 + half
    )


def _players_far_away(gs):
    for player in gs.players.values():
        player.position = (100, 100)


def test_a_server_zombie_walks_to_the_base_and_stops_against_it():
    gs = make_server(outpost=OUTPOST)
    _host, _guest, room = _match(gs)
    _players_far_away(gs)
    mob = _zombie_at_the_base(gs, room, offset=(-400, 30))

    for _ in range(400):
        gs._simulate_mobs(room, 0.05)
        assert not _box_hits_base(mob.position)
        if mob.attack.phase == WINDUP:
            break

    assert mob.attack.phase == WINDUP
    assert abs(mob.position[0] - (CENTER[0] - 64 - 15)) < ATTACK_REACH_BASE


def test_a_server_zombie_chasing_a_player_behind_the_base_goes_around_it():
    gs = make_server(outpost=OUTPOST)
    host, guest, room = _match(gs)
    _players_far_away(gs)
    gs._players_by_connection[host].position = (CENTER[0] + 150, CENTER[1])
    mob = _zombie_at_the_base(gs, room, offset=(-150, 0))
    ys = []

    for _ in range(600):
        gs._simulate_mobs(room, 0.05)
        assert not _box_hits_base(mob.position)
        ys.append(mob.position[1])
        if mob.attack.phase == WINDUP:
            break

    assert mob.attack.phase == WINDUP and mob.attack.on_player
    assert mob.position[0] > CENTER[0] + 64  # on the player's side
    assert min(ys) < CENTER[1] - 64 or max(ys) > CENTER[1] + 64


def test_the_server_cancels_a_windup_on_a_player_who_steps_away():
    gs = make_server(outpost=OUTPOST)
    host, guest, room = _match(gs)
    _players_far_away(gs)
    player = gs._players_by_connection[host]
    player.position = (1000.0, 1000.0)
    mob = MobInfo(1, room, CENTER, (1000.0 - 30, 1000.0))  # next to the player
    gs.spawn_mob(room, mob)

    for _ in range(5):
        gs._simulate_mobs(room, 0.05)
    assert mob.attack.phase == WINDUP and mob.attack.on_player
    player.position = (1000.0, 1000.0 + 150)  # still in range, out of reach
    gs._simulate_mobs(room, 0.05)

    assert mob.attack.phase == CHASE
    assert mob.position[1] > 1000.0 or mob.position != (
        1000.0 - 30,
        1000.0,
    )  # it moves again


def _next_to_a_player(gs, gap_x):
    """A match with one zombie at (950, 1000) and the host's player `gap_x` px from
    x=1000 (the boxes are 30 and 35 px wide: their gap is 18 px at gap_x 0)."""
    host, _guest, room = _match(gs)
    _players_far_away(gs)
    player = gs._players_by_connection[host]
    player.position = (1000.0 + gap_x, 1000.0)
    mob = MobInfo(1, room, CENTER, (950.0, 1000.0))
    gs.spawn_mob(room, mob)
    return room, player, mob


def test_a_server_windup_on_a_player_needs_the_reach_to_start():
    gs = make_server(outpost=OUTPOST)
    room, player, mob = _next_to_a_player(gs, 5)  # 23 px: past the 20 px reach

    gs._simulate_mobs(room, 0.05)
    assert mob.attack.phase == CHASE
    player.position = (1000.0, 1000.0)  # 18 px
    gs._simulate_mobs(room, 0.05)
    assert mob.attack.phase == WINDUP and mob.attack.on_player


def test_a_server_windup_holds_between_the_reach_and_the_hold_distance():
    gs = make_server(outpost=OUTPOST)
    room, player, mob = _next_to_a_player(gs, 0)
    for _ in range(3):
        gs._simulate_mobs(room, 0.05)
    assert mob.attack.phase == WINDUP
    position = mob.position

    player.position = (1010.0, 1000.0)  # kicked back to 28 px: still held
    for _ in range(6):
        gs._simulate_mobs(room, 0.05)

    assert mob.attack.phase == COOLDOWN and mob.attack_player == player.id
    assert mob.position == position  # the zombie stood still


def test_a_server_windup_is_canceled_past_the_hold_distance():
    gs = make_server(outpost=OUTPOST)
    room, player, mob = _next_to_a_player(gs, 0)
    for _ in range(3):
        gs._simulate_mobs(room, 0.05)
    assert mob.attack.phase == WINDUP

    player.position = (1014.0, 1000.0)  # 32 px: a real step away
    gs._simulate_mobs(room, 0.05)

    assert mob.attack.phase == CHASE


def test_the_server_tells_the_room_each_zombies_state_every_tick():
    gs = make_server(outpost=OUTPOST)
    host, guest, room = _match(gs)
    _players_far_away(gs)
    base_zombie = _zombie_at_the_base(gs, room)
    player = gs._players_by_connection[host]
    player.position = (1000.0, 1000.0)
    on_player = MobInfo(2, room, CENTER, (1000.0 - 30, 1000.0))
    gs.spawn_mob(room, on_player)
    far = MobInfo(3, room, CENTER, (200.0, 200.0))
    gs.spawn_mob(room, far)

    gs._broadcast_mobs(room)
    for conn in (host, guest):
        assert conn.last_with(Command.MOB_ATTACKS)["value"] == []  # nobody attacks yet
    gs._simulate_mobs(room, 0.05)
    gs._broadcast_mobs(room)
    for conn in (host, guest):
        sent = {i: (c, p) for i, c, p in conn.last_with(Command.MOB_ATTACKS)["value"]}
        assert sent == {
            base_zombie.id: (CODE_WINDUP_BASE, NO_PLAYER),
            on_player.id: (CODE_WINDUP_PLAYER, player.id),  # who the hit lands on
        }  # the zombie far away is not listed: it is chasing
    for _ in range(8):
        gs._simulate_mobs(room, 0.05)
    gs._broadcast_mobs(room)
    assert {i: (c, p) for i, c, p in host.last_with(Command.MOB_ATTACKS)["value"]} == {
        base_zombie.id: (CODE_COOLDOWN, NO_PLAYER),
        on_player.id: (CODE_COOLDOWN, player.id),
    }
    assert room.core_hp == CORE_MAX_HP - CORE_DAMAGE  # only the base was taken off here
    assert host.commands().index(Command.UPDATE_MOBS) < host.commands().index(
        Command.MOB_ATTACKS
    )


# ── a client follows the server ──────────────────────────────────────────────


def test_a_client_shows_the_servers_state_and_stops_guessing_its_own(match):
    game, scene = match_game(match)
    scene.player.update_position((600, 600))
    mob = scene.mobs.add_mob(MobInfo(7, None, CENTER, (600, 600)))
    mob.is_network = True
    mob.target_position = Vec(600, 600)
    assert not scene.server_attacks
    for _ in range(5):
        mob.update()  # an older server: the client winds up on its own
    assert mob.attack.phase == WINDUP

    game.get_data(
        {"command": Command.MOB_ATTACKS, "value": []}
    )  # a server that decides
    assert scene.server_attacks and mob.attack.phase == CHASE
    hp = scene.player.hp
    for _ in range(40):
        mob.update()
    assert mob.attack.phase == CHASE and scene.player.hp == hp  # waits for the server

    game.get_data({"command": Command.MOB_ATTACKS, "value": [[7, 2, PLAYER_ID]]})
    for _ in range(8):
        mob.update()
    assert mob.attack.phase == WINDUP and mob.rect.center != (600, 600)
    game.get_data(
        {"command": Command.MOB_ATTACKS, "value": [[7, 3, PLAYER_ID]]}
    )  # the hit
    assert scene.player.hp == hp - mob.damage
    mob.update()
    assert mob.rect.center == (600, 600)  # the lunge is over


PLAYER_ID = 1  # the local player's id in a match


def match_game(scene):
    return scene.game, scene


def test_a_bad_attack_message_is_dropped(match):
    game, scene = match_game(match)

    game.get_data({"command": Command.MOB_ATTACKS, "value": [[1, 9, -1]]})

    assert not scene.server_attacks


# ── a player who fires is still bitten (play-test of #55) ────────────────────


class _FiringControls:
    """Stands still and fires at a target; every other input does nothing."""

    def __init__(self, target):
        self.target = target

    def is_firing(self):  # noqa: PLR6301 -- Controls interface
        return True

    def aim_angle(self, player, camera):
        return (Vec(self.target.rect.center) - Vec(player.rect.center)).angle_to(
            Vec(1, 0)
        )

    def movement(self):  # noqa: PLR6301 -- Controls interface
        return Vec()

    def __getattr__(self, name):  # every other control: no-op
        return lambda *args, **kwargs: None


@pytest.mark.parametrize("kind", ["normal", "tank"])
def test_a_zombie_still_bites_a_player_who_stands_still_and_fires_at_it(
    match, monkeypatch, kind
):
    """Every shot kicks the shooter back a few px. That must not take the player out of the
    zombie's reach and cancel each wind-up (the play-test of #55: the zombie never hit)."""
    import random

    import pygame

    random.seed(1)  # the gun's spread
    frame_ms = 1000 / 60
    now = [10_000.0]
    monkeypatch.setattr(pygame.time, "get_ticks", lambda: int(now[0]))
    scene = match
    scene.game.clock = SimpleNamespace(get_time=lambda: frame_ms, get_fps=lambda: 60)
    core = scene.core_rect
    assert core is not None
    player = scene.player
    player.update_position((core.centerx, core.bottom + 250))
    scene.mobs.clear()
    info = MobInfo(1, None, core.center, (player.position.x - 150, player.position.y))
    info.kind = kind
    zombie = scene.mobs.add_mob(info)
    zombie.max_hp = zombie.hp = 10**6  # survives the whole fight
    scene.controls = player.controls = _FiringControls(zombie)
    hits = []
    monkeypatch.setattr(player, "lose_hp", hits.append)
    shots = []
    real_hit_mob = scene.hit_mob

    def hit_mob(mob, damage, shooter):
        shots.append(damage)
        mob.velocity = Vec()  # a bullet's push must not decide the test
        real_hit_mob(mob, damage, shooter)

    monkeypatch.setattr(scene, "hit_mob", hit_mob)

    for _ in range(60 * 6):
        now[0] += frame_ms
        scene.update()
        scene.mobs[:] = [zombie]  # no wave
    assert len(shots) > 5  # the bullets did land on it
    assert len(hits) >= 3, f"{kind}: bitten {len(hits)} times in 6 s"
