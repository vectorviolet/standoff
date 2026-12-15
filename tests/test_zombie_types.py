"""Runner, tank and boss zombies (#48): the wave mix, each type's numbers and coins, the
wire form, the sprite and hit box, the boss bar, and a boss that fits through the Outpost."""

import json
import random

import pygame
import pytest

from app.game import Game
from app.gameplay_scene import GameplayScene
from gameplay.waves import WaveClock, wave_size, zombie_hp, zombie_speed_scale
from gameplay.zombies import has_boss, kind_of, known_kind, wave_mix
from gameplay.mob import Mob
from gameplay.pathfinding import Navigator, NavGrid
from pygamine import load_image
from net.commands import Command
from net.game_server import GameServer
from net.player_info import MobInfo
from net.room import Room
from util.constants import (
    BOSS_EVERY_WAVES,
    COINS_PER_KILL,
    CORE_ATTACK_COOLDOWN,
    CORE_DAMAGE,
    CORE_MAX_HP,
    DEFAULT_MAP,
    MOB_MAX_HP,
    WAVE_SPEED_CAP,
    ZOMBIE_KINDS,
    Mode,
)
from test_game_server import _connect, make_server
from test_mob import FakeWorld, make_mob
from test_outpost import CENTER, OUTPOST, _match, _zombie_at_the_base

# ── the numbers (the owner's spec of #48) ────────────────────────────────────


def test_each_type_has_the_specified_numbers():
    runner, tank, boss = (kind_of(n) for n in ("runner", "tank", "boss"))
    assert (runner.hp, runner.speed, runner.damage, runner.size, runner.coins) == (
        0.6,
        1.6,
        5,
        1.0,
        5,
    )
    assert (tank.hp, tank.speed, tank.damage, tank.size, tank.coins) == (
        4.0,
        0.6,
        25,
        1.4,
        20,
    )
    assert (boss.hp, boss.speed, boss.damage, boss.size, boss.coins) == (
        20.0,
        0.7,
        40,
        1.8,
        100,
    )
    assert (runner.from_wave, runner.share) == (3, 0.2)
    assert (tank.from_wave, tank.share) == (5, 0.1)
    assert BOSS_EVERY_WAVES == 10
    normal = kind_of("normal")
    assert (normal.hp, normal.speed, normal.damage, normal.size) == (1, 1, 10, 1)
    assert normal.coins == COINS_PER_KILL and normal.tint is None
    assert (
        runner.tint
        and tank.tint
        and boss.tint
        and len({runner.tint, tank.tint, boss.tint}) == 3
    )


def test_every_type_gets_the_waves_hp_and_speed_scaling_on_top_of_its_own():
    for name, kind in ZOMBIE_KINDS.items():
        assert zombie_hp(1, name) == round(MOB_MAX_HP * kind.hp)
        assert zombie_hp(11, name) == round(MOB_MAX_HP * 1.8 * kind.hp)
        assert zombie_speed_scale(1, name) == pytest.approx(kind.speed)
        assert zombie_speed_scale(11, name) == pytest.approx(1.3 * kind.speed)
        # the wave's part of the speed stops growing, the type's part stays
        assert zombie_speed_scale(500, name) == pytest.approx(
            (1 + WAVE_SPEED_CAP) * kind.speed
        )
    assert zombie_hp(10, "boss") == 3440 and zombie_hp(5, "tank") == 528
    assert zombie_hp(3, "runner") == 70  # 100 * 1.16 * 0.6


def test_an_unknown_type_is_a_normal_zombie_when_read_leniently():
    assert known_kind("boss") == "boss"
    for junk in ("dragon", None, 3, ["boss"], ""):
        assert known_kind(junk) == "normal"


# ── the wave mix ─────────────────────────────────────────────────────────────


@pytest.mark.parametrize(
    ("wave", "players", "expected"),
    [
        (1, 1, {"normal": 7}),
        (2, 1, {"normal": 10}),
        (3, 1, {"normal": 10, "runner": 3}),  # 20% of 13
        (4, 1, {"normal": 13, "runner": 3}),  # 20% of 16
        (5, 1, {"normal": 13, "runner": 4, "tank": 2}),  # of 19
        (9, 2, {"normal": 2 * 31 - 12 - 6, "runner": 12, "tank": 6}),
        (10, 1, {"normal": 24, "runner": 7, "tank": 3, "boss": 1}),  # on top of 34
        (20, 1, {"normal": 45, "runner": 13, "tank": 6, "boss": 1}),
    ],
)
def test_the_wave_mix_per_wave_number(wave, players, expected):
    mix = wave_mix(wave, wave_size(wave, players))

    assert {name: count for name, count in mix.items() if count} == expected
    assert sum(mix.values()) - mix["boss"] == wave_size(wave, players)


def test_only_every_tenth_wave_has_a_boss():
    assert [w for w in range(1, 41) if has_boss(w)] == [10, 20, 30, 40]
    assert all(
        wave_mix(w, wave_size(w, 1))["boss"] == (w % 10 == 0) for w in range(1, 41)
    )


class Sink:
    def __init__(self):
        self.kinds = []

    def __call__(self, wave, kind):
        self.kinds.append(kind)
        return True


def _begin_wave(wave, players=1):
    """A clock that has just begun wave `wave`, and what it has sent so far."""
    clock, sink = WaveClock(), Sink()
    if wave > 1:
        clock.wave, clock.break_left_ms = wave - 1, 1.0
    clock.update(16, players, 0, sink)
    assert clock.wave == wave
    return clock, sink


def test_the_clock_sends_the_mix_of_its_wave_and_the_boss_first():
    clock, sink = _begin_wave(10)
    for _ in range(60 * 60):
        clock.update(50, 1, 99, sink)

    assert sink.kinds[0] == "boss" and sink.kinds.count("boss") == 1
    assert len(sink.kinds) == 35 and clock.to_spawn == 0
    assert {n: sink.kinds.count(n) for n in ("normal", "runner", "tank")} == {
        "normal": 24,
        "runner": 7,
        "tank": 3,
    }


def test_a_plain_wave_has_only_normal_zombies_and_the_order_is_shuffled():
    clock, sink = _begin_wave(1)
    assert sink.kinds + clock.queue == ["normal"] * 7  # a first one came in at once

    order = []
    for seed in range(8):
        random.seed(seed)
        clock, _ = _begin_wave(5)
        order.append(tuple(clock.queue))
    assert len(set(order)) > 1  # not always the same order
    assert all(sorted(o) == sorted(order[0]) for o in order)  # but the same mix


def test_the_boss_wave_is_the_tenth_even_with_more_players():
    clock, _ = _begin_wave(10, players=3)

    assert clock.queue[0] == "boss" and clock.queue.count("boss") == 1
    assert len(clock.queue) - 1 == wave_size(10, 3)


# ── a room sends them ────────────────────────────────────────────────────────


def _room():
    return Room(1, "outpost", {1: (0, 0)}, False, outpost=OUTPOST)


@pytest.mark.parametrize("kind", list(ZOMBIE_KINDS))
def test_a_room_spawns_each_type_with_its_hp_speed_and_wave_scaling(kind):
    room, spawned = _room(), []

    room._spawn_one(spawned.append, 7, kind)

    mob = spawned[0]
    assert mob.kind == kind
    assert mob.hp == mob.max_hp == zombie_hp(7, kind)
    assert mob.speed_scale == pytest.approx(zombie_speed_scale(7, kind))


def test_a_room_asks_for_a_boss_on_wave_ten_through_the_whole_clock():
    room, spawned = _room(), []
    room.waves.wave, room.waves.break_left_ms = 9, 1.0

    room.update(spawned.append, 16, 0)  # the break ends, wave 10 begins
    room.update(spawned.append, 16, 0)  # its first zombie comes in

    assert [mob.kind for mob in spawned] == ["boss"]
    assert spawned[0].max_hp == zombie_hp(10, "boss")


# ── the wire ─────────────────────────────────────────────────────────────────


def test_a_zombies_type_travels_in_spawn():
    mob = MobInfo(1, None, (0, 0), (5, 5))
    mob.kind = "tank"

    back = MobInfo.from_dict(json.loads(json.dumps(mob.to_dict())))

    assert back.kind == "tank"


def test_a_spawn_from_an_older_server_is_a_normal_zombie():
    data = {"id": 1, "position": [5, 5], "size": 1, "target_base": [0, 0], "hp": 100}

    assert MobInfo.from_dict(data).kind == "normal"
    assert "kind" in MobInfo(1, None, (0, 0), (5, 5)).to_dict()  # ours always says


# ── the client's zombie: sprite, hit box, damage ─────────────────────────────


@pytest.mark.parametrize(
    ("kind", "size"), [("normal", 30), ("runner", 30), ("tank", 42), ("boss", 54)]
)
def test_the_hit_box_and_sprite_grow_with_the_type(assets, kind, size):
    world = FakeWorld(assets)
    normal = make_mob(assets, world)
    mob = Mob(2, "Mob 2", (500, 500), 1.0, (0, 0), "zombie", world, kind=kind)

    assert mob.hit_rect.size == (size, size)
    assert mob.hit_rect.center == mob.rect.center
    assert mob.original_image.get_width() == pytest.approx(
        normal.original_image.get_width() * kind_of(kind).size, abs=1
    )
    assert mob.damage == kind_of(kind).damage


def test_a_tinted_sprite_is_made_once_and_shared(assets):
    world = FakeWorld(assets)
    a = Mob(2, "a", (500, 500), 1.0, (0, 0), "zombie", world, kind="boss")
    b = Mob(3, "b", (600, 500), 1.0, (0, 0), "zombie", world, kind="boss")
    c = Mob(4, "c", (600, 500), 1.0, (0, 0), "zombie", world, kind="runner")
    plain = make_mob(assets, world)

    assert a.original_image is b.original_image  # one surface for every boss
    assert c.original_image is not plain.original_image  # tinted, so its own
    assert make_mob(assets, world, 9).original_image is plain.original_image
    # The boss's pixels are the plain sprite's, scaled the same, times the red tint.
    native = load_image(world.assets.image_path("char_zombie_idle"))
    w, h = native.get_size()
    scaled = pygame.transform.scale(native, (int(w * 1.8), int(h * 1.8)))
    tint = ZOMBIE_KINDS["boss"].tint
    checked = 0
    for x, y in (
        (w // 2, h // 2),
        (w // 3, h // 2),
        (w // 2, h // 3),
        (w // 2, h * 2 // 3),
    ):
        before, after = scaled.get_at((x, y)), a.original_image.get_at((x, y))
        if before.a < 255:
            continue
        checked += 1
        assert after.a == 255
        for have, was, mult in zip(after[:3], before[:3], tint):
            assert abs(have - was * mult / 255) <= 1
    assert checked >= 2


def test_a_boss_hits_a_player_for_forty_and_a_runner_for_five(assets, monkeypatch):
    from test_mob import FakePlayer

    monkeypatch.setattr(pygame.time, "get_ticks", lambda: 5000)
    for kind, damage in (("boss", 40), ("runner", 5), ("tank", 25), ("normal", 10)):
        world = FakeWorld(assets)
        player = FakePlayer((500, 500))
        world.players.append(player)
        mob = Mob(2, "m", (500, 500), 1.0, (0, 0), "zombie", world, kind=kind)

        mob._try_attack()

        assert player.hp_losses == [damage]


# ── the server: coins, base damage, the box ──────────────────────────────────


@pytest.mark.parametrize(
    ("kind", "coins"), [("normal", 5), ("runner", 5), ("tank", 20), ("boss", 100)]
)
def test_a_kill_pays_the_shooter_what_its_type_is_worth(kind, coins):
    gs = make_server(outpost=OUTPOST)
    host, guest, room = _match(gs)
    host_player = gs._players_by_connection[host]
    mob = MobInfo(1, room, CENTER, (10, 10))
    mob.kind = kind
    gs.spawn_mob(room, mob)
    mob.hp = 5

    gs._on_message(host, {"command": "!HIT_MOB", "value": (mob.id, 1_000_000)})

    assert mob.id not in gs.mobs
    assert room.economy.balance(host_player.id) == coins
    assert host.last_with(Command.COINS)["value"] == coins
    assert room.economy.balance(gs._players_by_connection[guest].id) == 0


@pytest.mark.parametrize(
    ("kind", "damage"), [("normal", 10), ("runner", 5), ("tank", 25), ("boss", 40)]
)
def test_a_zombie_at_the_base_takes_off_what_its_type_hits_for(kind, damage):
    gs = make_server(outpost=OUTPOST)
    host, guest, room = _match(gs)
    mob = _zombie_at_the_base(gs, room)
    mob.kind = kind

    gs._simulate_mobs(room, 0.05)

    assert room.core_hp == CORE_MAX_HP - damage
    assert (
        CORE_DAMAGE == 10 and CORE_ATTACK_COOLDOWN == 1000
    )  # the normal one is unchanged


# ── a boss fits through the Outpost ──────────────────────────────────────────


@pytest.mark.parametrize("kind", ["tank", "boss"])
def test_a_big_zombie_walks_from_every_entrance_to_the_base_on_the_real_map(kind):
    """The 1.8x boss (and the 1.4x tank) is not stopped by a doorway, a gap between houses
    or a crate: from each of the map's entrances it reaches and hits the base."""
    gs = GameServer()
    host = _connect(gs)
    gs._on_message(
        host, {"command": "!CREATE_ROOM", "value": (DEFAULT_MAP, {"1": [0, 0]})}
    )
    room = gs.room_list[1]
    assert room.outpost is not None
    gs._players_by_connection[host].alive = False  # nobody to chase
    assert len(room.outpost.entrances) >= 8
    for number, entrance in enumerate(room.outpost.entrances, 1):
        mob = MobInfo(number, room, room.outpost.core, entrance)
        mob.kind = kind
        gs.spawn_mob(room, mob)
        for _ in range(60 * 40):
            gs._simulate_mobs(room, 0.05)
            if mob.last_core_attack > float("-inf"):
                break
        assert mob.last_core_attack > float("-inf"), f"{kind} from {entrance} got stuck"
        del gs.mobs[mob.id]


def test_a_wide_zombie_routes_around_a_wall_end_a_normal_one_clears():
    """The wall's end cell reaches down to y=512. A line at y=530 clears it for a normal
    zombie's box (15 px to its edge) but the boss's box (27 px) would scrape it, so the
    boss steers away from the wall instead of heading straight."""
    grid = NavGrid(20, 20, 64, [(300.0, 0.0, 364.0, 500.0)])
    start, goal = (200.0, 530.0), (500.0, 530.0)

    assert grid.line_clear(start, goal, 15)
    assert not grid.line_clear(start, goal, 27)
    nav = Navigator(grid)
    assert nav.direction(start, goal, False) == pytest.approx((1.0, 0.0))
    assert nav.direction(start, goal, False, 27)[1] > 0.1  # heads down, off the wall


# ── the client: the boss bar and the coins offline ───────────────────────────


@pytest.fixture
def offline(monkeypatch):
    monkeypatch.setenv("SDL_AUDIODRIVER", "dummy")
    game = Game()
    game.mode = Mode.OFFLINE
    game.lobby.set_player("Tester", "robot")
    game.lobby.create_room(DEFAULT_MAP)
    scene = game.gameplay
    assert isinstance(scene, GameplayScene)
    return game, scene


def _boss(scene, hp=None):
    info = MobInfo(50, None, CENTER, (CENTER[0] + 200, CENTER[1] + 200))
    info.kind = "boss"
    info.hp = info.max_hp = zombie_hp(10, "boss")
    if hp is not None:
        info.hp = hp
    scene.mobs.add_mob(info)
    return scene.mobs[-1]


def _bar_pixels(scene):
    """What the window shows in the strip under the base bar."""
    bar = scene._core_bar.move(0, scene._core_bar.height + 16)
    return pygame.image.tobytes(scene.game.window.subsurface(bar.inflate(8, 8)), "RGB")


def test_the_boss_bar_shows_under_the_base_bar_only_while_a_boss_lives(offline):
    game, scene = offline
    scene.draw()
    without = _bar_pixels(scene)

    boss = _boss(scene)
    scene.draw()
    full = _bar_pixels(scene)
    boss.set_hp(boss.max_hp // 4)
    scene.draw()
    quarter = _bar_pixels(scene)

    assert full != without and quarter != full
    boss.kill()
    scene.draw()
    assert _bar_pixels(scene) == without


def test_an_offline_boss_kill_pays_100_and_a_runner_five(offline):
    game, scene = offline
    boss = _boss(scene, hp=10)
    runner_info = MobInfo(51, None, CENTER, (10, 10))
    runner_info.kind = "runner"
    scene.mobs.add_mob(runner_info)
    runner = scene.mobs[-1]

    scene.hit_mob(runner, 1000, scene.player)
    assert scene.coins == 5
    scene.hit_mob(boss, 1000, scene.player)
    assert scene.coins == 105
