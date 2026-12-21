"""Build mode (#62): the queue, the walk-and-build loop, and the scene's keys, clicks and drawing."""

from types import SimpleNamespace

import pygame
import pytest
from pygame.math import Vector2 as Vec

from app.game import Game
from app.gameplay_scene import GameplayScene
from gameplay.barricades import Barricades
from gameplay.building import (
    REASON_QUEUED,
    REASON_UNREACHABLE,
    Approach,
    BuildQueue,
    BuildSession,
)
from gameplay.controls import TouchControls
from gameplay.pathfinding import NavGrid
from util.constants import (
    BARRICADE_MAX,
    BUILD_PRICE,
    BUILD_TIME_MS,
    BUILD_WAIT_MS,
    BUILD_WALK_MS,
    DEFAULT_MAP,
    Mode,
)

TILE = 64


def center(cx, cy):
    return (cx + 0.5) * TILE, (cy + 0.5) * TILE


def box_at(cx, cy):
    box = pygame.Rect(0, 0, 35, 35)
    box.center = center(cx, cy)
    return box


def open_grid():
    return NavGrid(12, 8, TILE, [])


def run(session, grid, position, refusal=lambda _o: "", frames=400, dt=25):
    """Tick a session as a player would live it: follow the direction it asks for. Returns
    the position, what was built and what was skipped."""
    position = Vec(position)
    done, skipped = [], []
    for _ in range(frames):
        box = pygame.Rect(0, 0, 35, 35)
        box.center = (round(position.x), round(position.y))
        tick = session.tick(dt, grid, position, box, refusal)
        position += tick.direction * 5 * dt / 16
        if tick.done:
            done.append(tick.done)
        if tick.skipped:
            skipped.append(tick.skipped)
        if not session.queue:
            break
    return position, done, skipped


# ── the queue ────────────────────────────────────────────────────────────────


def test_the_queue_keeps_the_order_and_numbers_from_one():
    queue = BuildQueue()

    assert queue.add("barricade", (3, 3)) and queue.add("barricade", (5, 5))
    assert not queue.add("barricade", (3, 3))  # already queued: nothing changes
    assert queue.number_of((3, 3)) == 1 and queue.number_of((5, 5)) == 2
    assert queue.number_of((9, 9)) is None
    assert queue.remove((3, 3)) and not queue.remove((3, 3))
    assert queue.number_of((5, 5)) == 1 and (5, 5) in queue and len(queue) == 1


def test_an_unknown_kind_is_not_queued():
    with pytest.raises(AssertionError):
        BuildQueue().add("turret", (1, 1))


# ── walking and building ─────────────────────────────────────────────────────


def test_the_player_walks_next_to_the_tile_and_builds_it_in_about_a_second():
    session, grid = BuildSession(), open_grid()
    session.toggle()
    session.queue_tile((8, 3))

    position, done, skipped = run(session, grid, center(1, 3))

    assert [o.cell for o in done] == [(8, 3)] and not skipped
    column, row = grid.cell_of(position)
    assert max(abs(column - 8), abs(row - 3)) == 1  # beside the tile, not in it
    assert not box_at(column, row).colliderect(
        pygame.Rect(8 * TILE, 3 * TILE, TILE, TILE)
    )


def test_building_takes_build_time_while_standing_and_shows_progress():
    session, grid = BuildSession(), open_grid()
    session.toggle()
    session.queue_tile((4, 3))
    here = Vec(center(3, 3))
    box = box_at(3, 3)

    first = session.tick(BUILD_TIME_MS / 2, grid, here, box, lambda _o: "")
    assert first.done is None and session.progress == pytest.approx(0.5)
    last = session.tick(BUILD_TIME_MS / 2, grid, here, box, lambda _o: "")

    assert last.done is not None and last.done.cell == (4, 3)
    assert not session.queue and not session.working


def test_the_queue_is_worked_in_order():
    session, grid = BuildSession(), open_grid()
    session.toggle()
    for cell in ((6, 2), (2, 2), (9, 6)):
        session.queue_tile(cell)

    _, done, _ = run(session, grid, center(0, 0), frames=2000)

    assert [o.cell for o in done] == [(6, 2), (2, 2), (9, 6)]


def test_the_walk_goes_round_a_wall():
    wall = (
        5 * TILE,
        0,
        6 * TILE,
        7 * TILE,
    )  # a wall across the map with a gap at row 7
    grid = NavGrid(12, 8, TILE, [wall])
    session = BuildSession()
    session.toggle()
    session.queue_tile((8, 2))

    position, done, _ = run(session, grid, center(2, 2), frames=2000)

    assert [o.cell for o in done] == [(8, 2)]
    assert grid.cell_of(position)[0] >= 7  # it ended on the far side


def test_an_unreachable_tile_is_skipped_and_the_next_one_goes_on():
    walls = [(0, 3 * TILE, 12 * TILE, 4 * TILE)]  # splits the map in two
    grid = NavGrid(12, 8, TILE, walls)
    session = BuildSession()
    session.toggle()
    session.queue_tile((5, 6))  # on the other side
    session.queue_tile((5, 1))

    _, done, skipped = run(session, grid, center(2, 1), frames=2000)

    assert [o.cell for o, _ in skipped] == [(5, 6)]
    assert skipped[0][1] == REASON_UNREACHABLE
    assert [o.cell for o in done] == [(5, 1)]


def test_a_refused_tile_is_skipped_with_its_reason():
    session, grid = BuildSession(), open_grid()
    session.toggle()
    session.queue_tile((4, 3))
    session.queue_tile((6, 3))

    def refusal(order):
        return "coins" if order.cell == (4, 3) else ""

    _, done, skipped = run(session, grid, center(3, 3), refusal, frames=2000)

    assert [(o.cell, why) for o, why in skipped] == [((4, 3), "coins")]
    assert [o.cell for o in done] == [(6, 3)]


def test_somebody_on_the_tile_is_waited_for_then_skipped():
    session, grid = BuildSession(), open_grid()
    session.toggle()
    session.queue_tile((4, 3))
    here, box = Vec(center(3, 3)), box_at(3, 3)

    tick = session.tick(BUILD_WAIT_MS - 10, grid, here, box, lambda _o: "zombie")
    assert tick.skipped is None and session.progress == 0
    tick = session.tick(20, grid, here, box, lambda _o: "zombie")
    assert tick.skipped is not None and tick.skipped[1] == "zombie"

    session.queue_tile((4, 3))  # it left in time the second time round
    session.tick(BUILD_WAIT_MS - 10, grid, here, box, lambda _o: "zombie")
    tick = session.tick(BUILD_TIME_MS, grid, here, box, lambda _o: "")
    assert tick.done is not None


def test_a_tile_boxed_in_by_walls_has_no_stand_tile():
    walls = [
        (2 * TILE, 2 * TILE, 5 * TILE, 5 * TILE)
    ]  # one solid block; the middle tile is inside
    grid = NavGrid(12, 8, TILE, walls)

    assert Approach(grid, (3, 3)).step(center(8, 6), box_at(8, 6)) is None


def test_the_approach_is_rebuilt_when_a_crate_changes_the_map():
    grid = open_grid()
    approach = Approach(grid, (6, 3))
    assert not approach.is_stale_for(grid)

    grid.add_barricade((5, 3))

    assert approach.is_stale_for(grid)
    assert approach.is_stale_for(open_grid())  # another grid's walk is not this one's


# ── toggling ─────────────────────────────────────────────────────────────────


def test_turning_build_mode_off_keeps_the_queue_and_the_walk_going():
    session = BuildSession()
    session.toggle()
    session.queue_tile((4, 4))
    session.progress_ms = 400.0

    session.toggle()  # off: the grid goes, the walk and the half-built tile stay
    assert not session.active and session.working
    assert len(session.queue) == 1 and session.progress_ms == 400.0

    grid = open_grid()  # and it goes on building with build mode off
    _, done, _ = run(session, grid, center(3, 4))
    assert [o.cell for o in done] == [(4, 4)]


def test_turning_build_mode_on_resumes_a_stopped_walk():
    session = BuildSession()
    session.toggle()
    session.queue_tile((4, 4))
    session.stop_working()  # the player moved by hand
    assert not session.working and session.progress_ms == 0

    session.toggle()  # off
    session.toggle()  # on: resumes

    assert session.active and session.working


def test_removing_the_tile_in_hand_drops_its_progress():
    session = BuildSession()
    session.toggle()
    session.queue_tile((4, 4))
    session.queue_tile((6, 6))
    session.progress_ms = 700.0

    assert session.unqueue_tile((6, 6)) and session.progress_ms == 700.0
    assert session.unqueue_tile((4, 4)) and session.progress_ms == 0


# ── the scene ────────────────────────────────────────────────────────────────


@pytest.fixture
def match(monkeypatch):
    monkeypatch.setenv("SDL_AUDIODRIVER", "dummy")
    game = Game()
    game.mode = Mode.OFFLINE
    game.clock = SimpleNamespace(get_time=lambda: 25)
    game.lobby.set_player("Tester", "robot")
    game.lobby.create_room(DEFAULT_MAP)
    scene = game.gameplay
    assert isinstance(scene, GameplayScene)
    scene.delta_time = 1.5
    return scene


def _key(scene, key):
    scene.handle_event(pygame.event.Event(pygame.KEYDOWN, key=key))


def _click(scene, cell, button=1):
    point = scene.camera.world_to_screen(
        ((cell[0] + 0.5) * TILE, (cell[1] + 0.5) * TILE)
    )
    scene.game.mouse = SimpleNamespace(position=tuple(point))
    scene.handle_event(
        pygame.event.Event(pygame.MOUSEBUTTONDOWN, button=button, pos=tuple(point))
    )


def _stand_at(scene, cell):
    scene.player.update_position(center(*cell))
    scene.player.hit_rect.center = scene.player.rect.center
    scene.player.velocity = Vec()


def _coins(scene, barricades):
    scene._room.economy.earn(scene._info.id, BUILD_PRICE["barricade"] * barricades)
    scene.set_coins(scene._room.economy.balance(scene._info.id))


def test_b_toggles_build_mode_and_esc_leaves_it_with_the_queue_kept(match):
    scene = match
    _key(scene, pygame.K_b)
    assert scene.build.active
    _click(scene, (9, 20))
    assert len(scene.build.queue) == 1

    scene.game._handle_back()  # Esc

    assert not scene.build.active and len(scene.build.queue) == 1
    assert scene.build.working  # the walk goes on with the gun back in hand
    assert scene.game.gameplay is scene  # Esc did not leave the match


def test_left_click_queues_and_right_click_removes_and_a_click_does_not_fire(match):
    scene = match
    _key(scene, pygame.K_b)

    _click(scene, (9, 20))
    _click(scene, (10, 20))
    assert [o.cell for o in scene.build.queue] == [(9, 20), (10, 20)]
    _click(scene, (9, 20), button=3)
    assert [o.cell for o in scene.build.queue] == [(10, 20)]
    _click(
        scene, (11, 20), button=3
    )  # right click on a tile that is not queued: nothing
    assert len(scene.build.queue) == 1
    assert scene.controls.is_firing() is False  # the click never reached the gun


def test_the_gun_is_off_in_build_mode_even_with_the_trigger_held(match):
    scene = match
    scene.controls._firing = True  # held before B was pressed
    scene.update()
    assert scene.player.is_shooting
    _key(scene, pygame.K_b)

    scene.update()

    assert not scene.player.is_shooting


def test_the_queue_refuses_what_a_barricade_would_be_refused_and_says_why(match):
    scene = match
    _key(scene, pygame.K_b)
    core = scene.core_rect

    assert scene.queue_refusal((-1, 3)) == "map"
    assert scene.queue_refusal((core.left // TILE, core.top // TILE)) == "base"
    _click(scene, (9, 20))
    assert scene.queue_refusal((9, 20)) == REASON_QUEUED
    spawn = next(iter(scene.map.spawn_points.values()))
    assert (
        scene.queue_refusal((int(spawn[0] // TILE), int(spawn[1] // TILE))) == "spawn"
    )


def test_the_room_cap_counts_the_queued_tiles_too(match):
    scene = match
    _key(scene, pygame.K_b)
    for column in range(BARRICADE_MAX):
        scene.tap_tile((10 + column, 17))
    assert len(scene.build.queue) == BARRICADE_MAX

    assert scene.queue_refusal((10, 19)) == "limit"
    scene.tap_tile((10, 19))
    assert len(scene.build.queue) == BARRICADE_MAX and "most" in scene._notice


def test_a_ready_player_walks_to_every_queued_tile_builds_and_pays(match):
    scene = match
    _coins(scene, 2)
    _stand_at(scene, (5, 17))
    _key(scene, pygame.K_b)
    scene.tap_tile((9, 17))
    scene.tap_tile((9, 19))

    for _ in range(600):
        if not scene.build.queue:
            break
        scene.update()

    assert sorted(b.cell for b in scene.barricade_sprites.values()) == [
        (9, 17),
        (9, 19),
    ]
    assert scene.coins == 0


def test_moving_by_hand_stops_the_auto_walk_and_b_twice_resumes(match):
    scene = match
    _coins(scene, 1)
    _stand_at(scene, (5, 17))
    _key(scene, pygame.K_b)
    scene.tap_tile((12, 17))
    scene.update()
    assert scene.build.working and scene.player.auto_move.length() > 0

    scene.controls.movement = lambda: Vec(0, 1)  # the player takes the stick
    scene.update()
    assert not scene.build.working and len(scene.build.queue) == 1
    assert scene.player.auto_move.length() == 0

    del scene.controls.movement
    _key(scene, pygame.K_b)  # off
    assert not scene.build.working  # being out of build mode does not resume it
    _key(scene, pygame.K_b)  # on: resumes
    assert scene.build.working


def test_the_auto_walk_moves_the_player_toward_the_tile(match):
    scene = match
    _coins(scene, 1)
    _stand_at(scene, (5, 17))
    scene.toggle_build()
    scene.tap_tile((12, 17))
    before = scene.player.position.x

    for _ in range(40):
        scene.update()

    assert scene.player.position.x > before + 20


def test_build_mode_and_the_shop_are_one_at_a_time(match):
    scene = match
    scene.set_wave(1, 5000)
    scene._room.waves.wave, scene._room.waves.break_left_ms = 1, 5000.0
    scene.open_shop()
    assert scene.shop_open

    scene.toggle_build()
    assert scene.build.active and not scene.shop_open
    scene.open_shop()
    assert scene.shop_open and not scene.build.active


def test_dying_ends_build_mode_and_clears_the_queue(match):
    scene = match
    scene.toggle_build()
    scene.tap_tile((9, 20))

    scene.player.alive = False
    scene.update()

    assert not scene.build.active and not scene.build.queue


def test_the_overlay_draws_grid_ghosts_numbers_cursor_and_progress(match):
    scene = match
    scene.toggle_build()
    scene.tap_tile((9, 20))
    scene.tap_tile((10, 20))
    scene.build.progress_ms = BUILD_TIME_MS / 2
    scene.game.mouse = SimpleNamespace(position=(300, 300))
    scene.camera.follow(pygame.Rect(9 * TILE, 20 * TILE, TILE, TILE))
    window = scene.game.window
    window.fill((0, 0, 0))

    scene.draw()

    after_on = pygame.image.tobytes(window, "RGB")
    scene.leave_build()
    scene.build.queue.clear()
    scene.draw()
    assert (
        pygame.image.tobytes(window, "RGB") != after_on
    )  # build mode changed the picture


def test_a_refused_cursor_ghost_is_red(match):
    from ui.build_overlay import BuildOverlay

    scene = match
    overlay = BuildOverlay(scene.game.assets.get_image("tiles_sheet"), scene.game.size)

    image = overlay._refused
    pixels = [
        image.get_at((x, y))
        for x in range(image.get_width())
        for y in range(image.get_height())
    ]
    shown = [p for p in pixels if p.a > 0]
    assert shown and all((p.r, p.g, p.b) == (240, 10, 10) for p in shown)


# ── touch ────────────────────────────────────────────────────────────────────


@pytest.fixture
def touch(monkeypatch):
    monkeypatch.setenv("SDL_AUDIODRIVER", "dummy")
    game = Game()
    return TouchControls(game.size, game.assets)


def _finger(controls, x, y, finger_id=1):
    w, h = controls._w, controls._h
    controls.handle_event(
        pygame.event.Event(pygame.FINGERDOWN, finger_id=finger_id, x=x / w, y=y / h)
    )


def test_the_touch_build_button_asks_to_toggle_and_the_fire_button_is_off_in_build_mode(
    touch,
):
    _finger(touch, *touch._crate_center)
    assert touch.take_build_request() and not touch.take_build_request()

    touch.build_on = True
    _finger(touch, *touch._fire_center, finger_id=2)
    assert not touch.is_firing()


def test_a_tap_off_the_buttons_and_the_stick_is_a_tile_tap_in_build_mode_only(touch):
    spot = (touch._w * 0.4, touch._h * 0.15)  # left side, far from the stick
    _finger(touch, *spot)
    assert (
        touch.take_tap() is None and touch.movement().length() > 0
    )  # the stick took it
    touch._release(1)

    touch.build_on = True
    _finger(touch, *spot, finger_id=3)
    assert touch.take_tap() == pytest.approx(spot) and touch.take_tap() is None
    assert touch.movement().length() == 0


def test_emulated_mouse_events_of_a_touch_do_nothing_but_a_real_mouse_does(touch):
    touch.build_on = True
    spot = tuple(touch._crate_center)  # the build button
    _finger(touch, *spot)
    assert touch.take_build_request()
    touch._release(1)

    for event_type, extra in (
        (pygame.MOUSEBUTTONDOWN, {"button": 1}),
        (pygame.MOUSEBUTTONUP, {"button": 1}),
        (pygame.MOUSEMOTION, {"buttons": (1, 0, 0), "rel": (0, 0)}),
    ):
        touch.handle_event(
            pygame.event.Event(event_type, pos=spot, touch=True, **extra)
        )
    assert not touch.take_build_request()  # one tap toggles once, not on and off
    assert touch.take_tap() is None

    other = (touch._w * 0.4, touch._h * 0.15)
    touch.handle_event(
        pygame.event.Event(pygame.MOUSEBUTTONDOWN, button=1, pos=other, touch=False)
    )
    assert touch.take_tap() == pytest.approx(
        other
    )  # a real mouse (STANDOFF_TOUCH) taps
    touch.handle_event(
        pygame.event.Event(pygame.MOUSEBUTTONDOWN, button=1, pos=spot, touch=False)
    )
    assert touch.take_build_request()


def test_a_builder_in_a_tile_a_thin_wall_half_covers_steps_out_on_its_own_side():
    wall = (
        5 * TILE,
        3 * TILE,
        5 * TILE + 16,
        4 * TILE,
    )  # a thin wall: tile (5, 3) is blocked
    grid = NavGrid(12, 8, TILE, [wall])
    approach = Approach(grid, (8, 3))
    right_of_it = (5 * TILE + 40, 3 * TILE + 32)  # flush against its right side

    step = approach.step(right_of_it, box_at(5, 3))
    assert (
        step is not None and step[0].x > 0.5
    )  # toward the open tile on the right, not the
    # nearest one behind the wall
    behind = Approach(grid, (2, 3)).step(right_of_it, box_at(5, 3))
    assert (
        behind is not None and behind[0].x > 0
    )  # even for a tile on the far (left) side


def test_a_builder_with_no_open_tile_in_reach_is_unreachable_at_once():
    walls = [(4 * TILE, 2 * TILE, 7 * TILE, 5 * TILE)]  # a solid block
    grid = NavGrid(12, 8, TILE, walls)
    inside = (5 * TILE + 32, 3 * TILE + 32)

    assert Approach(grid, (9, 3)).step(inside, box_at(5, 3)) is None


def test_a_long_walk_is_not_cut_off_while_the_builder_keeps_entering_new_tiles():
    session, grid = BuildSession(), open_grid()
    session.toggle()
    session.queue_tile((11, 3))
    skipped = None

    for tick_number in range(30):  # 15 s in all, a new tile every 2 s
        here = center(tick_number // 4, 3)
        tick = session.tick(
            500, grid, Vec(here), box_at(*grid.cell_of(here)), lambda _o: ""
        )
        skipped = skipped or tick.skipped

    assert skipped is None and len(session.queue) == 1


def test_a_builder_pinned_where_the_walk_never_arrives_gives_the_tile_up():
    session, grid = BuildSession(), open_grid()
    session.toggle()
    session.queue_tile((8, 3))
    position, box = Vec(center(1, 3)), box_at(1, 3)  # the test never moves it
    skipped = None

    for _ in range(BUILD_WALK_MS // 100 + 2):
        tick = session.tick(100, grid, position, box, lambda _o: "")
        skipped = skipped or tick.skipped

    assert skipped is not None and skipped[1] == REASON_UNREACHABLE
    assert not session.queue


def test_online_the_walk_goes_round_crates_the_client_only_mirrors(match):
    scene = match
    scene._barricade_rules = Barricades(keep_routes=False)
    scene._barricade_rules.bind(scene.navigator)
    scene.game.mode = Mode.ONLINE
    scene.set_barricades([(1, 9, 17, 300)])

    walk = scene._walk_grid()

    assert scene.navigator.grid.is_open(9, 17)  # the client's own map never holds it
    assert not walk.is_open(9, 17) and walk.is_open(8, 17)
    assert scene._walk_grid() is walk  # kept until the list changes
    scene.set_barricades([(1, 9, 17, 120)])  # a zombie hit it: only its HP changed
    assert scene._walk_grid() is walk  # no rebuild for that
    scene.set_barricades([(1, 9, 17, 120), (2, 9, 18, 300)])
    assert scene._walk_grid() is not walk and not scene._walk_grid().is_open(9, 18)
    scene.set_barricades([])
    assert scene._walk_grid() is scene.navigator.grid
