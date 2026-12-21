"""Barricades (#49): buying and carrying, placing (and every refusal), blocking, the pathfinder
going around, zombies breaking one that is in their way, offline and on the server."""

import threading
from types import SimpleNamespace

import pygame
import pytest
from pygame.math import Vector2 as Vec

from app.game import Game
from app.gameplay_scene import GameplayScene
from gameplay import economy
from gameplay.attack import (
    CODE_WINDUP_BARRICADE,
    TARGET_BARRICADE,
    WINDUP,
    Attack,
)
from gameplay.barricades import (
    REASON_BARRICADE,
    REASON_BASE,
    REASON_LIMIT,
    REASON_MAP,
    REASON_NONE_CARRIED,
    REASON_PLAYER,
    REASON_SPAWN,
    REASON_WALL,
    REASON_ZOMBIE,
    PLACEMENT_REACH,
    Barricades,
    PlacementRefused,
    facing_cell,
    placement_cell,
    within_reach,
)
from gameplay.bullet import Bullet
from gameplay.mob import Mob
from gameplay.pathfinding import NavGrid, Navigator, Outpost
from net.commands import Command
from net.game_server import GameServer
from net.player_info import MobInfo, PlayerInfo
from net.room import Room
from util.constants import (
    ATTACK_COOLDOWN_MS,
    BARRICADE_HP,
    BARRICADE_MAX,
    DEFAULT_MAP,
    SHOP_BASE_PRICE,
    WAVE_BREAK_MS,
    ZOMBIE_KINDS,
    Mode,
)

from test_game_server import _connect, make_server

TILE = 64


def center(cx, cy):
    return (cx + 0.5) * TILE, (cy + 0.5) * TILE


def box_at(cx, cy, size=30):
    box = pygame.Rect(0, 0, size, size)
    box.center = center(cx, cy)
    return box


# A 12 x 8 map with a vertical wall in column 5 and a one-tile door in row 3; and the same with
# a second door in row 6. A barricade in the (only) door seals the left half.
DOORWAY = [(5 * TILE, 0, 6 * TILE, 3 * TILE), (5 * TILE, 4 * TILE, 6 * TILE, 8 * TILE)]
TWO_DOORS = [
    (5 * TILE, 0, 6 * TILE, 3 * TILE),
    (5 * TILE, 4 * TILE, 6 * TILE, 6 * TILE),
]


def navigator(walls) -> Navigator:
    return Navigator(NavGrid(12, 8, TILE, walls))


def bound(walls=DOORWAY, **kwargs) -> tuple[Barricades, Navigator]:
    nav = navigator(walls)
    barricades = Barricades(**kwargs)
    barricades.bind(nav)
    return barricades, nav


# ── buying and carrying ──────────────────────────────────────────────────────


def test_a_barricade_costs_thirty_and_the_price_never_rises():
    bank = economy.Economy()
    bank.earn(1, 200)

    for _ in range(3):
        assert bank.spend(1, "barricade")

    assert SHOP_BASE_PRICE["barricade"] == 30
    assert bank.balance(1) == 200 - 3 * 30
    assert bank.price(1, "barricade") == 30  # the other items would cost more by now


def test_a_player_carries_what_they_bought_and_using_one_takes_one():
    bank = economy.Economy()
    bank.earn(1, 200)
    bank.spend(1, "barricade")
    bank.spend(1, "barricade")
    assert bank.spend(1, "damage")

    assert economy.bought(bank.counts(1), "barricade") == 2
    assert bank.use(1, "barricade") and bank.use(1, "barricade")
    assert economy.bought(bank.counts(1), "barricade") == 0
    assert not bank.use(1, "barricade")  # none left: nothing changed
    assert economy.bought(bank.counts(1), "damage") == 1  # an upgrade is kept
    assert not bank.use(2, "barricade")  # somebody who bought none


def test_the_room_sells_a_barricade_in_a_break_only():
    room = Room(1, "x", {1: (1.0, 1.0)}, is_online=False)
    room.add_player(PlayerInfo(1), True)
    room.economy.earn(1, 100)

    assert room.buy(1, "barricade") == "break"
    room.waves.wave, room.waves.break_left_ms = 1, WAVE_BREAK_MS
    assert room.buy(1, "barricade") == ""
    assert economy.bought(room.economy.counts(1), "barricade") == 1
    assert room.economy.balance(1) == 70


# ── placing ──────────────────────────────────────────────────────────────────


def test_the_tile_you_face_is_the_neighbor_in_the_aim_direction():
    here = center(4, 4)

    assert facing_cell(here, 0, TILE) == (5, 4)  # right
    assert facing_cell(here, 90, TILE) == (4, 3)  # up (the screen's y grows downward)
    assert facing_cell(here, 180, TILE) == (3, 4)
    assert facing_cell(here, -90, TILE) == (4, 5)
    assert facing_cell(here, 45, TILE) == (5, 3)  # a diagonal
    assert facing_cell(here, 10, TILE) == (5, 4)  # nearly right is still right
    assert facing_cell((4 * TILE + 60, 4 * TILE + 5), 0, TILE) == (
        5,
        4,
    )  # snapped to the grid


def test_a_barricade_is_placed_with_full_hp_and_blocks_the_cell():
    barricades, nav = bound()

    barricade = barricades.place((5, 3))

    assert barricade.hp == BARRICADE_HP == 300
    assert not nav.grid.is_open(5, 3)
    assert barricades.at((5, 3)) is barricade and len(barricades) == 1
    assert barricades.snapshot() == [(barricade.id, 5, 3, 300)]


@pytest.mark.parametrize(
    ("cell", "reason"),
    [
        ((12, 3), REASON_MAP),
        ((-1, 3), REASON_MAP),
        ((3, 8), REASON_MAP),
        ((5, 0), REASON_WALL),
        ((5, 7), REASON_WALL),
    ],
)
def test_a_barricade_is_refused_off_the_map_and_on_a_wall(cell, reason):
    barricades, nav = bound()

    with pytest.raises(PlacementRefused) as refused:
        barricades.place(cell)

    assert refused.value.reason == reason
    assert len(barricades) == 0


def test_a_barricade_is_refused_on_the_base():
    nav = navigator([])
    nav.set_core((6 * TILE, 4 * TILE))  # covers columns 5-6, rows 3-4
    barricades = Barricades()
    barricades.bind(nav)

    assert barricades.refusal((5, 3)) == REASON_BASE
    assert barricades.refusal((6, 4)) == REASON_BASE
    assert barricades.refusal((7, 4)) == ""  # next to it is fine


def test_a_barricade_is_refused_on_a_barricade():
    barricades, _ = bound()
    barricades.place((5, 3))

    assert barricades.refusal((5, 3)) == REASON_BARRICADE


def test_a_barricade_is_refused_under_a_player_or_a_zombie_but_not_beside_one():
    barricades, _ = bound([])

    assert barricades.refusal((3, 3), players=[box_at(3, 3, 35)]) == REASON_PLAYER
    assert barricades.refusal((3, 3), zombies=[box_at(3, 3)]) == REASON_ZOMBIE
    # a box overlapping the tile's edge counts; one just outside does not
    edge = pygame.Rect(3 * TILE - 10, 3 * TILE + 20, 15, 15)
    assert barricades.refusal((3, 3), zombies=[edge]) == REASON_ZOMBIE
    outside = pygame.Rect(3 * TILE - 20, 3 * TILE + 20, 15, 15)
    assert barricades.refusal((3, 3), players=[outside], zombies=[outside]) == ""


def test_at_most_ten_barricades_stand_in_a_room():
    assert BARRICADE_MAX == 10
    barricades, _ = bound([])
    for column in range(BARRICADE_MAX):
        barricades.place((column, 1))

    assert barricades.refusal((0, 5)) == REASON_LIMIT
    barricades.damage(
        barricades.at((0, 1)).id, BARRICADE_HP
    )  # one breaks: room for one more
    assert barricades.refusal((0, 5)) == ""


def test_a_refused_placement_changes_nothing_and_a_broken_barricade_opens_its_tile():
    barricades, nav = bound()
    barricades.place((5, 3))
    before = barricades.snapshot()

    assert barricades.refusal((5, 3)) == REASON_BARRICADE
    assert barricades.snapshot() == before

    assert barricades.damage(barricades.at((5, 3)).id, 100) is False
    assert barricades.at((5, 3)).hp == 200
    assert (
        barricades.damage(barricades.at((5, 3)).id, 500) is True
    )  # broke, never below 0
    assert barricades.at((5, 3)) is None and nav.grid.is_open(5, 3)
    assert barricades.damage(99, 10) is False  # an id already gone


def test_clearing_opens_every_tile_and_binding_a_new_map_clears_the_old_one():
    barricades, nav = bound([])
    barricades.place((1, 1))
    barricades.place((2, 1))

    barricades.clear()
    assert len(barricades) == 0 and nav.grid.is_open(1, 1) and nav.grid.is_open(2, 1)

    barricades.place((1, 1))
    other = navigator([])
    barricades.bind(other)
    assert len(barricades) == 0 and nav.grid.is_open(1, 1)


def test_removing_a_wall_keeps_the_cells_another_wall_still_covers():
    grid = NavGrid(4, 4, TILE, [(0, 0, 2 * TILE, TILE)])
    extra = (TILE, 0, 3 * TILE, TILE)
    grid.add_wall(extra)

    grid.remove_wall(extra)

    assert not grid.is_open(0, 0) and not grid.is_open(1, 0)  # the first wall's
    assert grid.is_open(2, 0)


def test_the_tile_is_one_further_when_the_placers_own_box_touches_the_faced_one():
    # 35 px box: off-center by more than 14 px toward the tile it reaches into it
    off_center = (4 * TILE + 32 + 20, 4 * TILE + 32)
    assert facing_cell(off_center, 0, TILE) == (5, 4)
    assert placement_cell(off_center, 0, TILE) == (6, 4)
    assert placement_cell(center(4, 4), 0, TILE) == (5, 4)  # centered: the neighbor
    corner = (4 * TILE + 60, 4 * TILE + 60)
    assert placement_cell(corner, -45, TILE) == (6, 6)  # diagonal near the corner
    assert placement_cell((4 * TILE + 4, 4 * TILE + 4), 135, TILE) == (2, 2)


def test_a_barricade_is_refused_on_a_spawn_tile():
    nav = navigator([])
    barricades = Barricades()
    barricades.bind(
        nav, [center(3, 3), (9 * TILE, 2 * TILE)]
    )  # tile centers or corners

    assert barricades.refusal((3, 3)) == REASON_SPAWN
    assert barricades.refusal((9, 2)) == REASON_SPAWN
    assert barricades.refusal((4, 3)) == ""


def _room_with_carrier(carried=1):
    room = Room(1, "x", {1: (1.0, 1.0)}, is_online=False)
    room.add_player(PlayerInfo(1), True)
    room.barricades.bind(navigator([]))
    room.economy.earn(1, 30 * carried)
    for _ in range(carried):
        room.economy.spend(1, "barricade")
    return room


def test_placing_uses_up_one_carried_barricade_and_a_refusal_keeps_it():
    room = _room_with_carrier(2)

    assert room.place_barricade(1, (12, 3)) == REASON_MAP  # off the map
    assert economy.bought(room.economy.counts(1), "barricade") == 2
    assert room.place_barricade(1, (3, 3)) == ""
    assert economy.bought(room.economy.counts(1), "barricade") == 1
    assert room.place_barricade(1, (3, 3)) == REASON_BARRICADE
    assert economy.bought(room.economy.counts(1), "barricade") == 1


def test_a_player_who_carries_none_places_none():
    room = _room_with_carrier(0)

    assert room.place_barricade(1, (3, 3)) == REASON_NONE_CARRIED
    assert len(room.barricades) == 0


def test_a_fresh_match_clears_the_barricades_and_what_was_carried():
    room = _room_with_carrier(1)
    room.place_barricade(1, (3, 3))

    room.reset_match()

    assert len(room.barricades) == 0 and room.barricades.navigator.grid.is_open(3, 3)


# ── the pathfinder ───────────────────────────────────────────────────────────


def test_a_route_goes_around_a_barricade_when_another_way_is_open():
    barricades, nav = bound(TWO_DOORS)
    start, goal = center(2, 3), center(8, 3)
    before = nav.route(start, goal, chasing=False)
    assert before.barricade is None and abs(before.direction[1]) < 0.3  # straight on

    barricades.place((5, 3))
    after = nav.route(start, goal, chasing=False)

    assert after.barricade is None  # a way around: no barricade is "in the way"
    assert after.direction[1] > 0.3  # it heads down toward the second door


def test_with_no_way_around_the_route_leads_into_the_barricade_in_the_way():
    barricades, nav = bound()
    barricades.place((5, 3))
    goal = center(9, 3)

    far = nav.route(center(1, 3), goal, chasing=False)
    assert far.barricade is None and far.direction[0] > 0.9  # still walking up to it
    next_to = nav.route(center(4, 3), goal, chasing=False)
    assert next_to.barricade == (5, 3) and next_to.direction[0] > 0.9


def test_a_route_through_a_barricade_is_found_for_a_chased_player_too():
    barricades, nav = bound()
    barricades.place((5, 3))

    route = nav.route(center(4, 3), center(7, 3), chasing=True)

    assert route.barricade == (5, 3)


def test_a_broken_barricade_opens_the_route():
    barricades, nav = bound()
    barricade = barricades.place((5, 3))
    assert nav.route(center(4, 3), center(9, 3), chasing=False).barricade == (5, 3)

    barricades.damage(barricade.id, BARRICADE_HP)

    after = nav.route(center(4, 3), center(9, 3), chasing=False)
    assert after.barricade is None and after.direction[0] > 0.9


def test_a_base_walled_in_by_barricades_is_reached_through_them():
    nav = navigator([])
    nav.set_core((6 * TILE, 4 * TILE))  # columns 5-6, rows 3-4
    barricades = Barricades(max_count=20)  # the ring is twelve tiles
    barricades.bind(nav)
    ring = [
        (c, r)
        for c in range(4, 8)
        for r in range(2, 6)
        if not (5 <= c <= 6 and 3 <= r <= 4)
    ]
    for cell in ring:
        barricades.place(cell)
    goal = (6 * TILE, 4 * TILE)

    near = nav.route(center(2, 4), goal, chasing=False)
    assert near.barricade is None and near.direction[0] > 0.5
    next_to = nav.route(center(3, 4), goal, chasing=False)
    assert next_to.barricade == (4, 4)


def test_a_barricade_placed_while_a_field_is_being_built_is_not_lost_to_the_stale_field():
    # Online the placement arrives on another thread than the room's simulation (#58 review).
    barricades, nav = bound()
    real = nav.grid.flow_field
    state = {"during": None}

    def slow_build(*args, **kwargs):
        if state["during"] is None:
            placer = threading.Thread(target=nav.add_barricade, args=((5, 3),))
            placer.start()
            placer.join(0.3)
            state["during"] = not placer.is_alive()  # it must wait for the build
            state["placer"] = placer
        return real(*args, **kwargs)

    nav.grid.flow_field = slow_build
    goal = center(8, 5)
    nav.route(center(2, 1), goal, chasing=False)  # builds the goal's field, door open
    state["placer"].join(2)

    assert state["during"] is False
    after = nav.route(center(4, 3), goal, chasing=False)
    assert after.barricade == (5, 3)  # the field was rebuilt with the barricade in it


def test_a_chasing_zombie_does_not_attack_a_barricade_with_a_long_way_around():
    # The chase field reaches only LOCAL_FIELD_COST steps: its silence is not "no way around".
    walls = [
        (5 * TILE, 0, 6 * TILE, 2 * TILE),
        (5 * TILE, 3 * TILE, 6 * TILE, 39 * TILE),
    ]
    nav = Navigator(
        NavGrid(12, 40, TILE, walls)
    )  # a door at row 2, a way round at row 39
    barricades = Barricades()
    barricades.bind(nav)
    barricades.place((5, 2))

    route = nav.route(center(4, 2), center(7, 2), chasing=True)
    assert route.barricade is None

    nav.add_barricade((5, 39))  # now the way round is shut too: truly walled in
    assert nav.route(center(4, 2), center(7, 2), chasing=True).barricade == (5, 2)


def test_the_fields_are_rebuilt_when_a_barricade_changes_and_not_before():
    barricades, nav = bound(TWO_DOORS)
    nav.route(center(2, 3), center(8, 3), chasing=False)
    nav.route(center(1, 3), center(8, 3), chasing=False)
    assert len(nav._base_fields) == 1  # one field serves both zombies

    barricades.place((5, 3))
    assert len(nav._base_fields) == 0  # the map changed: nothing stale is kept

    nav.route(center(2, 3), center(8, 3), chasing=False)
    nav.route(center(1, 3), center(8, 3), chasing=False)
    assert len(nav._base_fields) == 1


# ── a zombie attacking a barricade (offline, one Mob) ────────────────────────


class _Sprite:
    def __init__(self, barricade):
        self.barricade_id = barricade.id
        self.rect = pygame.Rect(
            barricade.cell[0] * TILE, barricade.cell[1] * TILE, TILE, TILE
        )


class _World:
    """What a Mob reads of its scene, with real barricades on a real Navigator."""

    def __init__(self, assets, walls):
        self.assets = assets
        self.map = None
        self.camera = None
        self.players = []
        self.mob_grid = SimpleNamespace(query_radius=lambda c, r: [])
        self.delta_time = 1.5  # 25 ms
        self.wall_grid = None
        self.walls = []
        self.core_rect = None
        self.server_attacks = False
        self.barricades, self.navigator = bound(walls)
        self.barricade_sprites = {}
        self.hits = []

    def sync(self):
        self.barricade_sprites = {
            b.id: _Sprite(b)
            for b in (self.barricades.at(c) for c in self._cells())
            if b
        }
        self.walls = [s for s in self.barricade_sprites.values()]

    @staticmethod
    def _cells():
        return [(c, r) for c in range(12) for r in range(8)]

    def barricade_at(self, cell):
        barricade = self.barricades.at(cell)
        return _Sprite(barricade) if barricade else None

    def hit_barricade(self, barricade_id, damage):
        self.hits.append((barricade_id, damage))
        self.barricades.damage(barricade_id, damage)
        self.sync()

    @staticmethod
    def hit_core(damage):
        raise AssertionError("no base on this map")

    @staticmethod
    def play_sfx(key, position):
        pass


def _zombie(assets, world, cell, target):
    mob = Mob(1, "Mob 1", center(*cell), 1.0, target, "zombie", world)
    mob.is_network = False
    return mob


def test_a_zombie_walled_in_by_a_barricade_winds_up_on_it_and_breaks_it(assets):
    world = _World(assets, DOORWAY)
    world.barricades.place((5, 3))
    world.sync()
    mob = _zombie(assets, world, (3, 3), center(9, 3))
    mob.hit_rect.center = (round(center(3, 3)[0]), round(center(3, 3)[1]))
    frames = 0

    while mob.attack.phase != WINDUP and frames < 600:
        mob.update()
        frames += 1
    assert mob.attack.target == TARGET_BARRICADE  # flush against it, winding up on it
    assert world.hits == []  # nothing hurt yet: the wind-up comes first
    assert mob.hit_rect.right <= 5 * TILE + 1

    while not world.hits and frames < 1200:
        mob.update()
        frames += 1
    assert world.hits == [(1, mob.damage)]  # one hit of the zombie type's damage
    assert world.barricades.at((5, 3)).hp == BARRICADE_HP - mob.damage
    first_hit_frame = frames

    # the cooldown comes before the next wind-up and the next hit
    while len(world.hits) < 2 and frames < 3000:
        mob.update()
        frames += 1
    gap_ms = (frames - first_hit_frame) * 25
    windup_ms = ZOMBIE_KINDS["normal"].windup_ms
    assert gap_ms >= ATTACK_COOLDOWN_MS + windup_ms - 50


def test_a_zombie_breaks_through_and_the_route_opens(assets):
    world = _World(assets, DOORWAY)
    world.barricades.hp = 20  # two hits
    world.barricades.place((5, 3))
    world.sync()
    mob = _zombie(assets, world, (4, 3), center(9, 3))

    for _ in range(4000):
        mob.update()
        if mob.hit_rect.centerx > 7 * TILE:
            break

    assert world.barricades.at((5, 3)) is None  # broken and removed
    assert mob.hit_rect.centerx > 7 * TILE  # and the zombie is through the door
    assert len(world.hits) == 2


def test_a_zombie_does_not_attack_a_barricade_that_is_not_in_its_way(assets):
    world = _World(assets, TWO_DOORS)
    world.barricades.place((5, 3))  # the other door (row 6) is open
    world.sync()
    mob = _zombie(assets, world, (4, 3), center(9, 3))  # right next to the barricade

    for _ in range(3000):
        mob.update()
        assert mob.attack.target != TARGET_BARRICADE or mob.attack.phase != WINDUP
        if mob.hit_rect.centerx > 7 * TILE:
            break

    assert mob.hit_rect.centerx > 7 * TILE  # it walked around, through the open door
    assert world.hits == []
    assert world.barricades.at((5, 3)).hp == BARRICADE_HP


def test_a_player_in_reach_comes_before_a_barricade(assets):
    world = _World(assets, DOORWAY)
    world.barricades.place((5, 3))
    world.sync()
    mob = _zombie(assets, world, (4, 3), center(9, 3))
    player = SimpleNamespace(
        id=7,
        alive=True,
        rect=box_at(4, 3, 20),
        hit_rect=box_at(4, 3, 20).move(-30, 0),
        hp_losses=[],
    )
    player.lose_hp = player.hp_losses.append
    player.apply_knockback = lambda *_: None
    world.players = [player]

    for _ in range(40):
        mob.update()
        if mob.attack.phase == WINDUP:
            break

    assert mob.attack.phase == WINDUP and mob.attack.on_player
    assert world.hits == []


def test_the_wire_code_of_a_windup_on_a_barricade_comes_back():
    zombie = Attack(400, ATTACK_COOLDOWN_MS)
    zombie.update(0, True, TARGET_BARRICADE)
    assert zombie.code == CODE_WINDUP_BARRICADE

    client = Attack(400, ATTACK_COOLDOWN_MS)
    client.set_code(zombie.code)

    assert client.phase == WINDUP and client.target == TARGET_BARRICADE


# ── offline: the real scene ──────────────────────────────────────────────────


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


def _carry(scene, count):
    room = scene._room
    room.economy.earn(scene._info.id, 30 * count)
    room.waves.wave, room.waves.break_left_ms = 1, WAVE_BREAK_MS
    scene.set_wave(1, WAVE_BREAK_MS)
    for _ in range(count):
        scene.buy("barricade")


def _place_with_e(scene):
    """E twice: the first press shows the preview, the second places on it."""
    scene.place_barricade()
    scene.place_barricade()


def _stand_at(scene, cell, angle):
    scene.player.update_position(center(*cell))
    scene.player.angle = angle


def test_offline_you_buy_barricades_carry_them_and_place_one_on_the_tile_you_face(
    match,
):
    scene = match
    _carry(scene, 2)
    assert scene.barricades_carried == 2 and scene.coins == 0

    _stand_at(scene, (8, 20), 0)  # facing right
    _place_with_e(scene)

    assert scene.barricades_carried == 1
    sprite = scene.barricade_sprites[1]
    assert sprite.cell == (9, 20) and sprite.hp == BARRICADE_HP
    assert sprite.rect.topleft == (9 * TILE, 20 * TILE)  # snapped to the grid
    assert sprite in scene.walls and not sprite.blocks_bullets


def test_offline_a_refused_placement_says_why_and_keeps_the_barricade(match):
    scene = match
    _carry(scene, 1)

    _stand_at(scene, (0, 20), 180)  # facing off the map
    _place_with_e(scene)
    assert scene.barricades_carried == 1 and not scene.barricade_sprites
    assert "map" in scene._notice.lower()

    core = scene.core_rect
    _stand_at(scene, (core.left // TILE - 1, core.top // TILE), 0)  # facing the base
    _place_with_e(scene)
    assert not scene.barricade_sprites and "base" in scene._notice.lower()

    _stand_at(scene, (8, 20), 0)
    scene.mobs.add_mob(MobInfo(1, None, (0, 0), center(9, 20)))  # a zombie on the tile
    _place_with_e(scene)
    assert not scene.barricade_sprites and "zombie" in scene._notice.lower()
    assert scene.barricades_carried == 1


def test_offline_placing_with_none_carried_is_refused(match):
    scene = match
    _stand_at(scene, (8, 20), 0)

    _place_with_e(scene)

    assert not scene.barricade_sprites and scene.barricades_carried == 0
    assert "carry no barricade" in scene._notice


def test_a_clients_mirror_of_the_servers_barricades_refuses_like_the_server():
    nav = navigator([])
    mirror = Barricades(keep_routes=False)
    mirror.bind(nav)

    mirror.mirror([(7, 3, 3, 120), (9, 4, 4, 300)])

    assert mirror.snapshot() == [(7, 3, 3, 120), (9, 4, 4, 300)]
    assert mirror.refusal((3, 3)) == REASON_BARRICADE
    mirror.mirror([(9, 4, 4, 300)])  # the server's whole list again: the first is gone
    assert mirror.snapshot() == [(9, 4, 4, 300)]
    assert mirror.refusal((3, 3)) == ""


def test_mirroring_leaves_the_navigators_cells_and_caches_alone():
    nav = navigator([])
    nav.route((10, 10), (500, 300), True)  # builds a cached field
    blocked, cached = bytes(nav.grid.blocked), dict(nav._player_fields)
    nav.add_barricade = nav.remove_barricade = lambda *_: pytest.fail("touched the map")
    mirror = Barricades(keep_routes=False)
    mirror.bind(nav)

    mirror.mirror([(1, 3, 3, 300), (2, 4, 4, 300)])
    mirror.mirror([(2, 4, 4, 300)])
    mirror.clear()

    assert bytes(nav.grid.blocked) == blocked and not nav.grid.barricade_cells
    assert nav._player_fields == cached


def test_a_mirror_skips_entries_it_can_not_hold():
    nav = navigator([])
    mirror = Barricades(keep_routes=False)
    mirror.bind(nav)

    mirror.mirror(
        [(1, -1, 0, 5), (2, 99, 99, 5), (3, 2, 2, 5), (3, 5, 5, 5), (4, 2, 2, 5)]
    )

    assert mirror.snapshot() == [
        (3, 2, 2, 5)
    ]  # off the map, a repeated id, a repeated tile


# ── the two-press placement and its preview ──────────────────────────────────


def _running_clock(scene, step_ms):
    """A clock the test steps: every frame lasts `step_ms`."""
    scene.game.clock = SimpleNamespace(get_time=lambda: step_ms)


def test_the_first_press_shows_a_preview_and_places_nothing(match):
    scene = match
    _carry(scene, 1)
    _stand_at(scene, (8, 20), 0)

    scene.place_barricade()

    assert scene.previewing and scene.preview_cell() == (9, 20)
    assert not scene.barricade_sprites and scene.barricades_carried == 1
    assert not scene.preview_refusal()


def test_the_second_press_places_on_the_previewed_tile(match):
    scene = match
    _carry(scene, 1)
    _stand_at(scene, (8, 20), 0)
    scene.place_barricade()
    previewed = scene.preview_cell()

    scene.place_barricade()

    assert not scene.previewing
    assert [b.cell for b in scene.barricade_sprites.values()] == [previewed]
    assert scene.barricades_carried == 0


def test_the_preview_follows_the_player_and_the_aim(match):
    scene = match
    _carry(scene, 1)
    _stand_at(scene, (8, 20), 0)
    scene.place_barricade()
    assert scene.preview_cell() == (9, 20)

    scene.player.angle = 90  # up
    assert scene.preview_cell() == (8, 19)
    _stand_at(scene, (12, 22), 180)
    assert scene.preview_cell() == (11, 22)
    scene.place_barricade()  # the second press lands where the preview was last

    assert [b.cell for b in scene.barricade_sprites.values()] == [(11, 22)]


def test_the_preview_draws_a_see_through_crate_red_when_refused(match):
    scene = match
    _carry(scene, 1)
    window = scene.game.window
    camera = scene.camera
    _stand_at(scene, (8, 20), 0)
    camera.follow(scene.player.rect)
    scene.place_barricade()

    def preview_pixel():
        window.fill((0, 0, 0))
        scene._draw_preview(window, camera)
        middle = pygame.Rect(9 * TILE + TILE // 2, 20 * TILE + TILE // 2, 1, 1)
        return window.get_at(camera.apply(middle).topleft)

    normal = preview_pixel()
    assert normal != (0, 0, 0, 255)
    scene.mobs.add_mob(MobInfo(1, None, (0, 0), center(9, 20)))  # now it is refused
    assert scene.preview_refusal() == REASON_ZOMBIE
    red = preview_pixel()
    assert red != normal and red[1] < normal[1] and red[2] < normal[2]


def test_escape_cancels_the_preview_and_nothing_else(match):
    scene = match
    game = scene.game
    game.active_scene = scene
    game.leave_match = lambda **_: pytest.fail("Esc left the match")
    _carry(scene, 1)
    _stand_at(scene, (8, 20), 0)
    scene.place_barricade()

    game._handle_back()

    assert not scene.previewing and not scene._paused
    assert not scene.barricade_sprites and scene.barricades_carried == 1


def test_a_second_escape_leaves_the_match_as_before(match):
    scene = match
    game = scene.game
    game.active_scene = scene
    left = []
    game.leave_match = lambda **kwargs: left.append(kwargs)

    game._handle_back()  # no preview: Esc leaves

    assert left == [{"to_lobby": True}]


def test_the_preview_goes_away_after_three_seconds(match):
    scene = match
    _carry(scene, 1)
    _stand_at(scene, (8, 20), 0)
    _running_clock(scene, 1000)
    scene.place_barricade()

    scene._tick_preview()
    scene._tick_preview()
    assert scene.previewing  # 2 s
    scene._tick_preview()
    assert not scene.previewing  # 3 s
    scene.place_barricade()  # a press now starts a new preview, it places nothing
    assert scene.previewing and not scene.barricade_sprites


def test_a_refused_preview_says_why_on_the_second_press_and_stays(match):
    scene = match
    _carry(scene, 1)
    _stand_at(scene, (8, 17), 0)
    scene.mobs.add_mob(MobInfo(1, None, (0, 0), center(9, 17)))
    scene.place_barricade()
    assert scene.preview_refusal() == REASON_ZOMBIE

    scene.place_barricade()

    assert "zombie" in scene._notice.lower()
    assert scene.previewing and not scene.barricade_sprites
    assert scene.barricades_carried == 1
    _stand_at(scene, (3, 17), 0)  # step aside: the same press now works
    scene.place_barricade()
    assert [b.cell for b in scene.barricade_sprites.values()] == [(4, 17)]


def test_online_the_second_press_sends_even_on_a_red_preview(match):
    """Our zombies lag the server's, so a tile we see a zombie on may be free there."""
    scene = match
    _carry(scene, 1)
    _stand_at(scene, (8, 20), 0)
    sent = []
    scene.game.mode = Mode.ONLINE
    scene.game.client = SimpleNamespace(send=lambda *args: sent.append(args))
    scene.mobs.add_mob(MobInfo(1, None, (0, 0), center(9, 20)))
    scene.place_barricade()
    assert scene.preview_refusal() == REASON_ZOMBIE  # red

    scene.place_barricade()

    assert sent == [(Command.PLACE_BARRICADE, [9, 20])]  # the previewed tile
    assert not scene.previewing and not scene.barricade_sprites


def test_no_preview_when_nothing_is_carried(match):
    scene = match
    _stand_at(scene, (8, 20), 0)

    scene.place_barricade()

    assert not scene.previewing
    assert "carry no barricade" in scene._notice


def test_no_preview_when_dead_or_in_the_shop_and_it_ends_with_them(match):
    scene = match
    _carry(scene, 1)
    _stand_at(scene, (8, 20), 0)

    scene.open_shop()
    scene.place_barricade()
    assert scene.shop_open and not scene.previewing
    scene.close_shop()

    scene.place_barricade()
    assert scene.previewing
    scene.open_shop()  # opening the shop ends it
    assert not scene.previewing
    scene.close_shop()

    scene.place_barricade()
    scene.player.alive = False  # died with the preview up
    scene._tick_preview()
    assert not scene.previewing
    scene.place_barricade()
    assert not scene.previewing  # and a dead player gets none

    scene.player.alive = True
    scene.place_barricade()
    scene.game_over(1000)
    assert not scene.previewing


def test_the_preview_ends_when_the_carried_barricade_is_gone(match):
    scene = match
    _carry(scene, 1)
    _stand_at(scene, (8, 20), 0)
    scene.place_barricade()

    scene.set_upgrades(scene._info.id, economy.NO_PURCHASES)  # e.g. a new match
    scene._tick_preview()

    assert not scene.previewing


def test_android_two_taps_preview_then_place(match):
    scene = match
    _carry(scene, 1)
    _stand_at(scene, (8, 20), 0)

    class Taps:
        """The touch controls after a tap on the crate button."""

        barricades_carried = 1
        tapped = False

        def handle_event(self, event):
            pass

        def take_place_request(self):
            tapped, self.tapped = self.tapped, False
            return tapped

        @staticmethod
        def take_weapon_request():
            return False

        @staticmethod
        def take_ready_request():
            return False

    taps = scene.controls = Taps()
    event = pygame.event.Event(pygame.MOUSEBUTTONUP, pos=(0, 0))

    taps.tapped = True
    scene.handle_event(event)
    assert scene.previewing and not scene.barricade_sprites
    scene.handle_event(event)  # no tap: nothing happens
    assert scene.previewing and not scene.barricade_sprites
    taps.tapped = True
    scene.handle_event(event)
    assert not scene.previewing and len(scene.barricade_sprites) == 1


def test_offline_a_barricade_blocks_a_player_and_a_bullet_flies_over_it(match):
    scene = match
    _carry(scene, 1)
    _stand_at(scene, (8, 20), 0)
    _place_with_e(scene)
    tile = scene.barricade_sprites[1].rect

    scene.player.update_position(center(7, 20))
    for _ in range(60):
        scene.player.move(Vec(5, 0))
        assert not scene.player.hit_rect.colliderect(tile)
    assert scene.player.hit_rect.right >= tile.left - 2  # it walked up to it

    bullet = Bullet(scene.player, Vec(tile.left - 20, tile.centery), 0)
    for _ in range(12):  # 5 px a step: through the tile and out the other side
        bullet.update()
    assert bullet.alive and bullet.position.x > tile.right
    assert not scene.barricade_sprites[1].blocks_bullets


def test_offline_a_barricade_blocks_a_zombie_and_the_pathfinder_goes_around(match):
    scene = match
    _carry(scene, 1)
    _stand_at(scene, (8, 20), 0)
    _place_with_e(scene)
    scene.player.update_position((100, 100))
    scene.player.hit_rect.center = (100, 100)
    tile = scene.barricade_sprites[1].rect
    start = center(7, 20)
    zombie = scene.mobs.add_mob(MobInfo(2, None, (2560, 1312), start))
    zombie.is_network = False
    zombie.target, zombie.chasing_player = center(11, 20), False
    zombie.check_range = lambda: None  # hold the target
    scene.mobs[:] = [zombie]

    for _ in range(400):
        zombie.update()
        assert not zombie.hit_rect.colliderect(tile)
        if zombie.hit_rect.centerx > tile.right:
            break

    assert zombie.hit_rect.centerx > tile.right  # around it (a way around exists)
    assert scene._room.barricades.at((9, 20)).hp == BARRICADE_HP  # and it hit nothing


def test_offline_the_barricades_are_gone_in_a_new_match(match):
    scene = match
    _carry(scene, 1)
    _stand_at(scene, (8, 20), 0)
    _place_with_e(scene)
    game = scene.game

    game.start()

    assert not game.gameplay.barricade_sprites
    assert len(game.gameplay._room.barricades) == 0
    assert (
        game.gameplay._room.economy.counts(game.gameplay._info.id)
        == economy.NO_PURCHASES
    )


# ── the server ───────────────────────────────────────────────────────────────

# A map 100 x 100 with a wall across column 10 and one door, at row 20. The base is on the
# right side of it, the zombies come in on the left.
DOOR = (10, 20)
WALL_ABOVE = (10 * TILE, 0, 11 * TILE, 20 * TILE)
WALL_BELOW = (10 * TILE, 21 * TILE, 11 * TILE, 100 * TILE)
BASE = (1600.0, 1344.0)
OUTPOST = Outpost(BASE, ((0.0, 0.0),))


def _walled_server(walls=(WALL_ABOVE, WALL_BELOW)):
    return make_server(walls=walls, outpost=OUTPOST)


def _match(gs):
    host, guest = _connect(gs), _connect(gs)
    gs._on_message(
        host,
        {
            "command": "!CREATE_ROOM",
            "value": ("map", {1: (1, 1), 2: (2, 2), 3: (3, 3)}),
        },
    )
    gs._on_message(guest, {"command": "!JOIN_ROOM", "value": 1})
    room = gs.room_list[1]
    room.started = True
    for conn in (host, guest):
        conn.sent.clear()
    return host, guest, room


def _far_away(gs):
    for player in gs.players.values():
        player.position = (100.0, 100.0)


def _carry_on_server(room, player_id, count=1):
    room.economy.earn(player_id, 30 * count)
    for _ in range(count):
        assert room.economy.spend(player_id, "barricade")


def _place(gs, conn, angle=0, cell=None):
    """The client's request: the tile its preview showed, which for a player the server has
    where the client does is the one `placement_cell` gives for the aim `angle`."""
    if cell is None:
        player = gs._players_by_connection[conn]
        cell = placement_cell(player.position, angle, TILE)
    gs._on_message(conn, {"command": Command.PLACE_BARRICADE, "value": list(cell)})


def test_the_server_places_a_barricade_and_tells_the_room_and_the_placer():
    gs = _walled_server()
    host, guest, room = _match(gs)
    _far_away(gs)
    player = gs._players_by_connection[host]
    _carry_on_server(room, player.id)
    player.position = center(9, 20)

    _place(gs, host)

    assert host.last_with(Command.PLACE_RESULT)["value"] == ""
    assert guest.last_with(Command.PLACE_RESULT) is None  # the answer is the placer's
    for conn in (host, guest):
        assert conn.last_with(Command.BARRICADES)["value"] == [
            (1, 10, 20, BARRICADE_HP)
        ]
    count = host.last_with(Command.UPGRADES)["value"]
    assert count == [player.id, [0, 0, 0, 0, 0, 0, 0]]  # none carried now
    assert not gs._navigators[1].grid.is_open(*DOOR)


def _on_the_map_edge(gs, room, player, other):
    player.position = center(0, 5)
    return 180


def _facing_a_wall(gs, room, player, other):
    player.position = center(9, 5)
    return 0


def _facing_the_base(gs, room, player, other):
    player.position = center(24, 22)  # the base covers columns 24-25, rows 20-21
    return 90


def _player_in_the_way(gs, room, player, other):
    other.position = center(10, 20)
    return 0


def _zombie_in_the_way(gs, room, player, other):
    gs.spawn_mob(room, MobInfo(1, room, BASE, center(10, 20)))
    return 0


def _barricade_there(gs, room, player, other):
    room.barricades.add(DOOR)
    return 0


def _room_is_full(gs, room, player, other):
    for column in range(BARRICADE_MAX):
        room.barricades.add((20 + column, 2))
    return 0


def _player_is_down(gs, room, player, other):
    player.alive = False
    return 0


def _no_match_yet(gs, room, player, other):
    room.started = False
    return 0


def _nothing_special(gs, room, player, other):
    return 0


_SETUPS = {
    "none": _nothing_special,
    "map": _on_the_map_edge,
    "wall": _facing_a_wall,
    "base": _facing_the_base,
    "player": _player_in_the_way,
    "zombie": _zombie_in_the_way,
    "barricade": _barricade_there,
    "limit": _room_is_full,
    "dead": _player_is_down,
    "lobby": _no_match_yet,
}


@pytest.mark.parametrize(
    ("setup", "reason"),
    [
        ("none", "none"),
        ("map", "map"),
        ("wall", "wall"),
        ("base", "base"),
        ("player", "player"),
        ("zombie", "zombie"),
        ("barricade", "barricade"),
        ("limit", "limit"),
        ("dead", "dead"),
        ("lobby", "match"),
    ],
)
def test_the_server_refuses_each_bad_placement_and_keeps_the_barricade(setup, reason):
    gs = _walled_server()
    host, guest, room = _match(gs)
    _far_away(gs)
    player = gs._players_by_connection[host]
    other = gs._players_by_connection[guest]
    _carry_on_server(room, player.id, 0 if setup == "none" else 1)
    player.position = center(9, 20)  # facing right: the door tile
    angle = _SETUPS[setup](gs, room, player, other)
    carried = economy.bought(room.economy.counts(player.id), "barricade")
    stands = len(room.barricades)
    host.sent.clear()

    _place(gs, host, angle)

    assert host.last_with(Command.PLACE_RESULT)["value"] == reason
    assert len(room.barricades) == stands
    assert economy.bought(room.economy.counts(player.id), "barricade") == carried
    assert host.last_with(Command.BARRICADES) is None  # nothing changed: nothing sent


def test_the_server_places_on_the_sent_tile_when_the_player_is_near_it():
    gs = _walled_server()
    host, _guest, room = _match(gs)
    _far_away(gs)
    player = gs._players_by_connection[host]
    _carry_on_server(room, player.id)
    player.position = center(30, 30)

    _place(gs, host, cell=(32, 31))

    assert room.barricades.at((32, 31)) is not None
    assert len(room.barricades) == 1


def test_a_moving_players_crate_lands_on_the_previewed_tile_not_one_behind():
    """The server has the player a tile behind the client (column 8): the client faced
    right from column 9 and previewed the door at column 10, two tiles from the server's."""
    gs = _walled_server()
    host, _guest, room = _match(gs)
    _far_away(gs)
    player = gs._players_by_connection[host]
    _carry_on_server(room, player.id)
    player.position = center(8, 20)

    _place(gs, host, cell=DOOR)

    assert host.last_with(Command.PLACE_RESULT)["value"] == ""
    assert room.barricades.at(DOOR) is not None
    assert room.barricades.at((9, 20)) is None


@pytest.mark.parametrize("cell", [(13, 20), (8, 16), (8, 20), (-1, -1), (500, 500)])
def test_the_server_refuses_a_tile_too_far_or_the_players_own(cell):
    gs = _walled_server()
    host, _guest, room = _match(gs)
    _far_away(gs)
    player = gs._players_by_connection[host]
    _carry_on_server(room, player.id)
    player.position = center(8, 20)
    host.sent.clear()

    _place(gs, host, cell=cell)

    assert host.last_with(Command.PLACE_RESULT)["value"] == "far"
    assert len(room.barricades) == 0
    assert economy.bought(room.economy.counts(player.id), "barricade") == 1
    assert host.last_with(Command.BARRICADES) is None


def test_a_late_joiner_is_told_the_barricades_that_stand():
    gs = _walled_server()
    host, _guest, room = _match(gs)
    room.barricades.add(DOOR)
    late = _connect(gs)
    gs._on_message(late, {"command": "!JOIN_ROOM", "value": 1})
    late.sent.clear()

    gs._on_message(late, {"command": "!JOIN_GAME", "value": None})

    assert late.last_with(Command.BARRICADES)["value"] == [(1, 10, 20, BARRICADE_HP)]


def test_a_server_zombie_walled_in_breaks_the_barricade_and_comes_through():
    gs = _walled_server()
    host, guest, room = _match(gs)
    _far_away(gs)
    room.barricades.hp = 20  # two hits of a normal zombie (10)
    room.barricades.add(DOOR)
    nav = gs._navigators[1]
    assert not nav.grid.is_open(*DOOR)
    mob = MobInfo(1, room, BASE, center(5, 20))
    gs.spawn_mob(room, mob)
    seen = {"windup": False}

    for _ in range(3000):
        gs._simulate_mobs(room, 0.05)
        if mob.attack.phase == WINDUP and mob.attack.target == TARGET_BARRICADE:
            seen["windup"] = True
            assert mob.attack_player == 1  # MOB_ATTACKS names the barricade
            assert mob.attack.code == CODE_WINDUP_BARRICADE
        if mob.position[0] > 12 * TILE:
            break

    assert seen["windup"]
    assert mob.position[0] > 12 * TILE  # through the door, on its way to the base
    assert nav.grid.is_open(*DOOR) and len(room.barricades) == 0
    lists = [m["value"] for m in host.sent if m["command"] == Command.BARRICADES]
    assert lists[0] == [(1, 10, 20, 10)]  # the first hit: 10 of 20 HP left
    assert lists[-1] == []  # the second broke it, and both screens were told
    assert [
        m["value"] for m in guest.sent if m["command"] == Command.BARRICADES
    ] == lists


def test_a_server_zombie_does_not_attack_a_barricade_that_is_not_in_its_way():
    gs = make_server(outpost=OUTPOST)  # open ground: nothing walls the zombie in
    host, _guest, room = _match(gs)
    _far_away(gs)
    room.barricades.add((7, 20))
    mob = MobInfo(
        1, room, BASE, center(6, 20)
    )  # flush against the barricade, base beyond it
    gs.spawn_mob(room, mob)
    mob.position = (7 * TILE - 15.0, 20 * TILE + 32.0)

    for _ in range(300):
        gs._simulate_mobs(room, 0.05)
        assert mob.attack.target != TARGET_BARRICADE or mob.attack.phase != WINDUP
        if mob.position[0] > 8 * TILE:
            break

    assert mob.position[0] > 8 * TILE  # around it
    assert room.barricades.at((7, 20)).hp == BARRICADE_HP


def test_the_end_of_a_match_clears_the_barricades_for_the_room():
    gs = _walled_server()
    host, guest, room = _match(gs)
    room.barricades.add(DOOR)
    room.core_hp = 0
    host.sent.clear()
    guest.sent.clear()

    gs._end_match(room)

    assert len(room.barricades) == 0 and gs._navigators[1].grid.is_open(*DOOR)
    for conn in (host, guest):
        assert conn.last_with(Command.BARRICADES)["value"] == []


def test_the_server_places_beyond_the_doorway_when_the_placer_stands_off_center_toward_it():
    gs = _walled_server()
    host, _guest, room = _match(gs)
    _far_away(gs)
    player = gs._players_by_connection[host]
    _carry_on_server(room, player.id)
    player.position = (
        9 * TILE + 32 + 25,
        20 * TILE + 32,
    )  # the box reaches into tile 10

    _place(gs, host)

    assert host.last_with(Command.PLACE_RESULT)["value"] == ""
    barricade = next(iter(room.barricades.snapshot()))
    assert barricade[1:3] == (
        11,
        20,
    )  # one further: the placer is never inside the crate
    assert not room.barricades.tile_box((11, 20)).colliderect(
        GameServer._player_box(player.position)
    )


def test_the_server_still_refuses_a_tile_another_player_stands_in():
    gs = _walled_server()
    host, guest, room = _match(gs)
    _far_away(gs)
    player = gs._players_by_connection[host]
    _carry_on_server(room, player.id)
    player.position = center(9, 20)
    gs._players_by_connection[guest].position = center(10, 20)

    _place(gs, host)

    assert host.last_with(Command.PLACE_RESULT)["value"] == REASON_PLAYER


def test_the_server_refuses_a_spawn_tile():
    gs = make_server(
        bases={1: center(30, 30), 2: center(40, 30), 3: center(50, 30)}, outpost=OUTPOST
    )
    host, _guest, room = _match(gs)
    _far_away(gs)
    player = gs._players_by_connection[host]
    _carry_on_server(room, player.id)
    player.position = center(29, 30)  # facing the tile players spawn on

    _place(gs, host)

    assert host.last_with(Command.PLACE_RESULT)["value"] == REASON_SPAWN
    assert len(room.barricades) == 0


def test_offline_the_placer_is_never_left_inside_the_crate_and_spawn_tiles_are_refused(
    match,
):
    scene = match
    _carry(scene, 2)
    scene.player.update_position((8 * TILE + 32 + 25, 20 * TILE + 32))
    scene.player.angle = 0

    _place_with_e(scene)

    sprite = next(iter(scene.barricade_sprites.values()))
    assert sprite.cell == (10, 20) and not sprite.rect.colliderect(
        scene.player.hit_rect
    )

    spawn = next(iter(scene.map.spawn_points.values()))
    cell = (int(spawn[0] // TILE), int(spawn[1] // TILE))
    _stand_at(scene, (cell[0] - 1, cell[1]), 0)
    _place_with_e(scene)
    assert len(scene.barricade_sprites) == 1 and "spawn" in scene._notice.lower()


def test_a_tile_two_steps_out_still_lands_with_the_server_one_tile_behind():
    """placement_cell can pick the tile two steps out (the placer's box touches the faced one),
    and the server's copy of the position can be a tile behind: three tiles, still accepted."""
    tile = 64
    server_position = (
        8 * tile + 32,
        20 * tile + 32,
    )  # the client is already at column 9
    assert within_reach(server_position, (11, 20), tile)
    assert not within_reach(server_position, (8 + PLACEMENT_REACH + 1, 20), tile)


def test_a_placed_barricade_is_tinted_orange_unlike_the_maps_crates():
    import pygame

    from gameplay.barricade_sprite import (
        BARRICADE_TINT,
        CRATE_COLUMN,
        CRATE_ROW,
        SHEET_STRIDE,
        crate_image,
    )

    sheet = pygame.Surface((30 * SHEET_STRIDE, 6 * SHEET_STRIDE), pygame.SRCALPHA)
    sheet.fill((100, 80, 60, 255))
    crate = crate_image(sheet)

    plain = sheet.get_at((CRATE_COLUMN * SHEET_STRIDE, CRATE_ROW * SHEET_STRIDE))
    tinted = crate.get_at((0, 0))
    assert tuple(tinted)[:3] == tuple(
        min(255, c + t) for c, t in zip(tuple(plain)[:3], BARRICADE_TINT)
    )
