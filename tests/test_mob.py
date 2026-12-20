import pytest
import pygame
from pygame.math import Vector2 as Vec

from net.player_info import MobInfo
from gameplay.mob import Mob, Mobs
from gameplay.pathfinding import NavGrid, Navigator
from gameplay.attack import (
    CODE_CHASE,
    CODE_COOLDOWN,
    CODE_WINDUP_BASE,
    CODE_WINDUP_PLAYER,
    NO_PLAYER,
)
from util.constants import (
    ATTACK_HOLD_PLAYER,
    ATTACK_REACH_PLAYER,
    AVOID_RADIUS,
    MOB_KNOCKBACK,
    REMOTE_SNAP_DISTANCE,
)


class FakeGrid:
    def __init__(self, mobs=None):
        self._mobs = mobs or []

    def query_radius(self, center, radius):
        return self._mobs


class FakeWorld:
    def __init__(self, assets):
        self.assets = assets
        self.map = None
        self.camera = None
        self.players = []
        self.mob_grid = FakeGrid()
        self.delta_time = 1 / 60
        self.wall_grid = None
        self.walls = []
        self.core_rect = None  # a map without a shared base
        self.server_attacks = False  # no server decides the zombies' attacks
        self.core_hits = []  # damage of each hit on the base
        self.barricade_sprites = {}  # no barricades
        self.navigator = Navigator(NavGrid(100, 100, 64, []))
        self.sfx = []  # (key, position) of each sound a mob asked for

    @staticmethod
    def barricade_at(cell):
        return None

    def hit_core(self, damage):
        self.core_hits.append(damage)

    def play_sfx(self, key, position):
        self.sfx.append((key, Vec(position)))


class FakePlayer:
    def __init__(self, center, alive=True, player_id=1):
        self.id = player_id
        self.rect = pygame.Rect(0, 0, 20, 20)
        self.rect.center = center
        self.hit_rect = self.rect.copy()
        self.alive = alive
        self.hp_losses = []
        self.knockbacks = []

    def lose_hp(self, amount):
        self.hp_losses.append(amount)

    def apply_knockback(self, direction, distance):
        self.knockbacks.append((direction, distance))


def make_mob(assets, world, entity_id=1, position=(500, 500)):
    return Mob(entity_id, "Mob 1", position, 1.0, (0, 0), "zombie", world)


# ── targeting ────────────────────────────────────────────────────────────────


def test_check_range_falls_back_to_the_base_with_no_players(assets):
    world = FakeWorld(assets)
    mob = make_mob(assets, world)

    mob.check_range()

    assert mob.target == mob.target_base


def test_check_range_targets_the_nearest_player_within_range(assets):
    world = FakeWorld(assets)
    mob = make_mob(assets, world, position=(0, 0))
    close = FakePlayer((10, 0))
    far = FakePlayer((10_000, 0))
    world.players = [far, close]

    mob.check_range()

    assert mob.target == close.rect.center


def test_check_range_ignores_a_player_outside_the_aggro_radius(assets):
    world = FakeWorld(assets)
    mob = make_mob(assets, world, position=(0, 0))
    world.players = [FakePlayer((mob.range * 10, 0))]

    mob.check_range()

    assert mob.target == mob.target_base


def test_rotate_to_target_faces_the_current_target(assets):
    world = FakeWorld(assets)
    mob = make_mob(assets, world, position=(0, 0))
    mob.target = (100, 0)

    mob.rotate_to_target()

    assert mob.angle == 0
    assert mob.is_rotated is True


# ── movement ─────────────────────────────────────────────────────────────────


def test_avoid_mobs_pushes_away_from_a_nearby_mob(assets):
    world = FakeWorld(assets)
    mob = make_mob(assets, world, position=(0, 0))
    other = make_mob(assets, world, entity_id=2, position=(10, 0))
    world.mob_grid = FakeGrid([mob, other])  # includes self, must be skipped

    mob.avoid_mobs()

    # `other` sits to the right -- push direction is away from it, i.e. -x.
    assert mob.acceleration.x < 0


def test_avoid_mobs_ignores_mobs_outside_the_avoid_radius(assets):
    world = FakeWorld(assets)
    mob = make_mob(assets, world, position=(0, 0))
    far = make_mob(assets, world, entity_id=2, position=(AVOID_RADIUS * 10, 0))
    world.mob_grid = FakeGrid([mob, far])

    mob.avoid_mobs()

    assert mob.acceleration == Vec(0, 0)


def test_update_movement_advances_velocity_and_delta(assets):
    world = FakeWorld(assets)
    world.delta_time = 1.0
    mob = make_mob(assets, world, position=(0, 0))
    mob.target = (500, 0)  # accelerate along +x

    mob.update_movement()

    assert mob.velocity.length() > 0
    assert mob.delta == mob.velocity * world.delta_time


def test_follow_remote_snaps_on_a_large_gap(assets):
    world = FakeWorld(assets)
    mob = make_mob(assets, world, position=(0, 0))
    mob.target_position = Vec(REMOTE_SNAP_DISTANCE * 10, 0)

    mob._follow_remote()

    assert mob.position == mob.target_position


def test_follow_remote_eases_toward_a_small_gap(assets):
    world = FakeWorld(assets)
    world.delta_time = 1 / 60
    mob = make_mob(assets, world, position=(0, 0))
    mob.target_position = Vec(10, 0)

    mob._follow_remote()

    assert 0 < mob.position.x < 10


# ── attack ───────────────────────────────────────────────────────────────────


STEP_MS = 50  # a frame of these tests: 3 sixtieths of a second


def step(world, mob, count=1, frames=STEP_MS / 1000 * 60):
    """`count` updates of `frames` 60 FPS frames each (a walking zombie needs 1 or less)."""
    world.delta_time = frames
    for _ in range(count):
        mob.update()


def test_a_player_in_reach_stops_the_zombie_and_is_hit_after_the_windup(assets):
    world = FakeWorld(assets)
    mob = make_mob(assets, world, position=(0, 0))
    player = FakePlayer(mob.hit_rect.center)
    world.players = [player]

    step(world, mob, 8)  # the wind-up starts, 350 of its 400 ms
    assert player.hp_losses == []  # no damage on mere contact
    assert mob.attack.phase == "windup"
    step(world, mob)

    assert player.hp_losses == [mob.damage]
    assert len(player.knockbacks) == 1
    assert player.knockbacks[0][1] == MOB_KNOCKBACK
    assert mob.velocity == Vec() and mob.position == Vec(0, 0)  # it stood still


def test_a_zombie_ignores_a_dead_player(assets):
    world = FakeWorld(assets)
    mob = make_mob(assets, world, position=(0, 0))
    player = FakePlayer(mob.hit_rect.center, alive=False)
    world.players = [player]

    step(world, mob, 30)

    assert player.hp_losses == [] and mob.attack.phase == "chase"


def test_a_player_who_leaves_reach_during_the_windup_cancels_the_attack(assets):
    world = FakeWorld(assets)
    mob = make_mob(assets, world, position=(0, 0))
    player = FakePlayer(mob.hit_rect.center)
    world.players = [player]
    step(world, mob, 6)
    assert mob.attack.phase == "windup"

    player.rect.center = (100, 0)  # a step to the side: out of reach
    player.hit_rect.center = (100, 0)
    step(world, mob)
    assert mob.attack.phase == "chase" and mob.attack.progress == 0

    step(world, mob, 3, frames=1.0)  # it walks after the player, who is out of reach
    assert player.hp_losses == [] and mob.position.x > 0


def put_player(player, mob, gap):
    """`player` stands `gap` px to the right of the zombie's box (box to box)."""
    player.hit_rect.centery = mob.hit_rect.centery
    player.hit_rect.left = mob.hit_rect.right + gap
    player.rect.center = player.hit_rect.center


def test_a_windup_on_a_player_does_not_start_beyond_the_reach(assets):
    world = FakeWorld(assets)
    mob = make_mob(assets, world, position=(0, 0))
    player = FakePlayer((0, 0))
    world.players = [player]
    put_player(player, mob, ATTACK_REACH_PLAYER + 1)

    step(world, mob, 3, frames=0.1)  # too short to walk far

    assert mob.attack.phase == "chase"
    put_player(player, mob, ATTACK_REACH_PLAYER - 1)
    step(world, mob)
    assert mob.attack.phase == "windup"


def test_a_windup_holds_while_the_player_is_between_the_reach_and_the_hold_distance(
    assets,
):
    """A shooter is kicked back a few px by every shot: 20 to 30 px does not cancel the
    wind-up, the zombie stands still and the hit lands."""
    world = FakeWorld(assets)
    mob = make_mob(assets, world, position=(0, 0))
    player = FakePlayer((0, 0))
    world.players = [player]
    put_player(player, mob, ATTACK_REACH_PLAYER - 1)
    step(world, mob, 4)
    assert mob.attack.phase == "windup"

    put_player(player, mob, ATTACK_HOLD_PLAYER - 1)  # kicked back, still held
    step(world, mob, 5)  # the rest of the wind-up
    assert player.hp_losses == [mob.damage]
    assert mob.velocity == Vec() and mob.position == Vec(0, 0)  # it never walked


def test_a_player_past_the_hold_distance_cancels_the_windup(assets):
    world = FakeWorld(assets)
    mob = make_mob(assets, world, position=(0, 0))
    player = FakePlayer((0, 0))
    world.players = [player]
    put_player(player, mob, ATTACK_REACH_PLAYER - 1)
    step(world, mob, 4)
    assert mob.attack.phase == "windup"

    put_player(player, mob, ATTACK_HOLD_PLAYER + 1)  # a real step away
    step(world, mob)

    assert mob.attack.phase == "chase" and mob.attack.progress == 0
    assert player.hp_losses == []


def test_the_cooldown_is_one_second_between_hits(assets):
    world = FakeWorld(assets)
    mob = make_mob(assets, world, position=(0, 0))
    player = FakePlayer(mob.hit_rect.center)
    world.players = [player]

    step(world, mob, 9)
    assert player.hp_losses == [mob.damage]
    step(world, mob, 27)  # 20 steps of cooldown, then 7 of the next wind-up
    assert len(player.hp_losses) == 1
    step(world, mob)
    assert player.hp_losses == [mob.damage] * 2


def test_every_type_winds_up_for_its_own_time_and_hits_for_its_own_damage(assets):
    for kind, windup, damage in (
        ("normal", 400, 10),
        ("runner", 400, 5),
        ("tank", 600, 25),
        ("boss", 600, 40),
    ):
        world = FakeWorld(assets)
        mob = Mob(2, "m", (0, 0), 1.0, (0, 0), "zombie", world, kind=kind)
        player = FakePlayer(mob.hit_rect.center)
        world.players = [player]

        step(world, mob, windup // STEP_MS)  # one step short: the first starts it
        assert player.hp_losses == [], kind
        step(world, mob)
        assert player.hp_losses == [damage], kind


def test_the_sprite_lunges_forward_during_the_windup_and_back_after_the_hit(assets):
    world = FakeWorld(assets)
    mob = make_mob(assets, world, position=(500, 500))
    player = FakePlayer((500 + 25, 500))  # to the right, in reach
    world.players = [player]

    step(world, mob)
    assert mob.rect.center == (500, 500)  # the wind-up has just begun
    step(world, mob, 4)
    half = mob.rect.centerx - 500
    step(world, mob, 3)
    late = mob.rect.centerx - 500
    assert 0 < half < late <= mob.lunge_distance
    assert mob.rect.centery == 500 and mob.hit_rect.center == (
        500,
        500,
    )  # only the picture
    step(world, mob)  # the hit
    assert mob.rect.center == (500, 500)


def test_a_zombie_chasing_a_player_out_of_reach_keeps_walking(assets):
    world = FakeWorld(assets)
    mob = make_mob(assets, world, position=(0, 0))
    world.players = [FakePlayer((200, 0))]

    step(world, mob, 10, frames=1.0)

    assert mob.position.x > 0 and mob.attack.phase == "chase"


def test_a_server_that_decides_shows_the_lunge_and_lands_the_hit_on_the_cooldown(
    assets,
):
    world = FakeWorld(assets)
    world.server_attacks = True
    mob = make_mob(assets, world, position=(500, 500))
    mob.is_network = True
    mob.target_position = Vec(500, 500)
    player = FakePlayer((525, 500))
    world.players = [player]

    step(world, mob, 3)
    assert mob.attack.phase == "chase"  # the zombie decides nothing itself
    mob.set_attack_code(CODE_WINDUP_PLAYER, player.id)
    step(world, mob, 4)
    assert mob.rect.centerx > 500 and player.hp_losses == []
    mob.set_attack_code(CODE_COOLDOWN, player.id)  # the server's hit
    assert player.hp_losses == [mob.damage]
    step(world, mob)
    assert mob.rect.center == (500, 500)
    mob.set_attack_code(CODE_WINDUP_PLAYER, player.id)  # a wind-up the server cancels
    mob.set_attack_code(CODE_CHASE)  # no hit
    assert player.hp_losses == [mob.damage]


def test_a_hit_the_server_names_lands_even_when_our_view_has_the_player_far_away(
    assets,
):
    """Our smoothed positions lag the server's: the hit is the named player's, with no
    reach check of our own, and it knocks the player away from the zombie."""
    world = FakeWorld(assets)
    world.server_attacks = True
    mob = make_mob(assets, world, position=(500, 500))
    named, other = FakePlayer((700, 500), player_id=3), FakePlayer((505, 500))
    world.players = [other, named]

    mob.set_attack_code(CODE_WINDUP_PLAYER, named.id)
    mob.set_attack_code(CODE_COOLDOWN, named.id)

    assert named.hp_losses == [mob.damage] and other.hp_losses == []
    direction, distance = named.knockbacks[0]
    assert direction.x > 0.99 and distance == MOB_KNOCKBACK  # from the zombie to it


def test_each_hit_lands_once_and_a_late_joiner_does_not_apply_one(assets):
    world = FakeWorld(assets)
    world.server_attacks = True
    mob = make_mob(assets, world, position=(500, 500))
    player = FakePlayer((505, 500))
    world.players = [player]

    mob.set_attack_code(CODE_COOLDOWN, player.id)  # first seen in its cooldown
    assert player.hp_losses == []
    mob.set_attack_code(CODE_WINDUP_PLAYER, player.id)
    for _ in range(3):  # the wind-up goes on for several ticks
        mob.set_attack_code(CODE_WINDUP_PLAYER, player.id)
    mob.set_attack_code(CODE_COOLDOWN, player.id)
    for _ in range(20):  # the cooldown too
        mob.set_attack_code(CODE_COOLDOWN, player.id)

    assert player.hp_losses == [mob.damage]


@pytest.mark.parametrize("player_id", [99, NO_PLAYER])
def test_a_hit_on_an_unknown_player_is_ignored(assets, player_id):
    world = FakeWorld(assets)
    world.server_attacks = True
    mob = make_mob(assets, world, position=(500, 500))
    player = FakePlayer((505, 500))
    world.players = [player]

    mob.set_attack_code(CODE_WINDUP_PLAYER, player_id)
    mob.set_attack_code(CODE_COOLDOWN, player_id)

    assert player.hp_losses == []


def test_a_hit_on_a_dead_player_is_ignored(assets):
    world = FakeWorld(assets)
    world.server_attacks = True
    mob = make_mob(assets, world, position=(500, 500))
    player = FakePlayer((505, 500), alive=False)
    world.players = [player]

    mob.set_attack_code(CODE_WINDUP_PLAYER, player.id)
    mob.set_attack_code(CODE_COOLDOWN, player.id)

    assert player.hp_losses == []


def test_a_hit_on_the_base_by_the_server_hurts_no_player(assets):
    world = FakeWorld(assets)
    world.server_attacks = True
    mob = make_mob(assets, world, position=(500, 500))
    player = FakePlayer((505, 500))
    world.players = [player]

    mob.set_attack_code(CODE_WINDUP_BASE, NO_PLAYER)
    mob.set_attack_code(CODE_COOLDOWN, NO_PLAYER)

    assert player.hp_losses == []


def test_against_an_older_server_the_client_decides_the_hits_on_players(assets):
    world = FakeWorld(assets)  # server_attacks stays False
    mob = make_mob(assets, world, position=(500, 500))
    mob.is_network = True
    mob.target_position = Vec(500, 500)
    player = FakePlayer((505, 500))
    world.players = [player]

    step(world, mob, 9)

    assert player.hp_losses == [mob.damage]


# ── update dispatch ──────────────────────────────────────────────────────────


def test_update_runs_local_ai_when_not_networked(assets, monkeypatch):
    world = FakeWorld(assets)
    mob = make_mob(assets, world, position=(0, 0))
    mob.is_network = False
    monkeypatch.setattr(pygame.time, "get_ticks", lambda: 0)

    mob.update()  # must not raise, exercises check_range/rotate/update_movement/_try_attack


def test_update_follows_the_network_position_when_networked(assets, monkeypatch):
    world = FakeWorld(assets)
    mob = make_mob(assets, world, position=(0, 0))
    mob.is_network = True
    mob.target_position = Vec(50, 0)
    monkeypatch.setattr(pygame.time, "get_ticks", lambda: 0)

    mob.update()

    assert mob.position.x > 0  # eased toward target_position, not local AI


# ── Mobs container ───────────────────────────────────────────────────────────


def test_mobs_add_mob_and_lookup_by_id(assets):
    world = FakeWorld(assets)
    mobs = Mobs(world)
    info = MobInfo(7, None, (0, 0), (0, 0))

    mob = mobs.add_mob(info)

    assert mob in mobs
    assert mobs.get_mob_from_id(7) is mob
    assert mobs.get_mob_from_id(999) is None


# ── walls ────────────────────────────────────────────────────────────────────


class _Wall:
    def __init__(self, box):
        self.rect = pygame.Rect(box)


def test_mob_walks_around_a_wall_to_the_player_without_overlapping_it(
    assets, monkeypatch
):
    from pygamine import SpatialGrid

    # A tile-column-10 wall down to row 8; the gap is below it (y 576..640).
    wall = _Wall((640, 0, 64, 576))
    world = FakeWorld(assets)
    world.delta_time = 1.0
    world.walls = [wall]
    world.wall_grid = SpatialGrid.of_static(world.walls, 64)
    world.navigator = Navigator(NavGrid(100, 100, 64, [(640, 0, 704, 576)]))
    player = FakePlayer((740, 500))
    world.players = [player]
    mob = make_mob(assets, world, position=(600, 500))
    monkeypatch.setattr(pygame.time, "get_ticks", lambda: 0)

    reached = False
    for _ in range(600):
        mob.update()
        assert not mob.hit_rect.colliderect(wall.rect)
        if mob.attack.phase == "windup":  # it stopped in reach of the player
            reached = True
            break

    assert reached, f"mob stuck at {mob.position}"


def test_mob_spawned_inside_a_wall_cell_starts_in_the_nearest_open_cell(assets):
    world = FakeWorld(assets)
    world.navigator = Navigator(NavGrid(100, 100, 64, [(640, 0, 704, 576)]))

    mob = make_mob(assets, world, position=(670, 300))

    assert not pygame.Rect(640, 0, 64, 576).collidepoint(mob.rect.center)


def test_check_range_marks_whether_the_target_is_a_player(assets):
    world = FakeWorld(assets)
    mob = make_mob(assets, world, position=(0, 0))
    world.players = [FakePlayer((10, 0))]

    mob.check_range()
    assert mob.chasing_player is True

    world.players = []
    mob.check_range()
    assert mob.chasing_player is False


def test_a_mob_plays_its_own_hurt_and_death_sounds(assets):
    world = FakeWorld(assets)
    mob = make_mob(assets, world)

    mob.lose_hp(10)
    mob.lose_hp(mob.hp)

    assert [key for key, _ in world.sfx] == ["mob_hurt", "mob_death"]
