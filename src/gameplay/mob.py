from __future__ import annotations

from typing import Any

import pygame
from pygame.math import Vector2 as Vec

from util.constants import (
    Red,
    DEFAULT_ZOMBIE_KIND,
    MOB_MAX_HP,
    MOB_HIT_RECT,
    RANGE_RADIUS,
    AVOID_RADIUS,
    MOB_SPEEDS,
    MOB_KNOCKBACK,
    ATTACK_COOLDOWN_MS,
    ATTACK_LUNGE,
    ATTACK_HOLD_PLAYER,
    ATTACK_REACH_BASE,
    ATTACK_REACH_PLAYER,
    FPS,
    REMOTE_SMOOTHING,
    REMOTE_SNAP_DISTANCE,
)
from gameplay.attack import (
    CODE_COOLDOWN,
    CODE_WINDUP_PLAYER,
    NO_PLAYER,
    TARGET_BARRICADE,
    TARGET_BASE,
    TARGET_PLAYER,
    WINDUP,
    Attack,
)
from gameplay.pathfinding import Route
from gameplay.entity import Entity
from gameplay.zombies import kind_of


class Mob(Entity):
    hurt_sound = "mob_hurt"
    death_sound = "mob_death"

    def __init__(
        self,
        entity_id,
        name,
        position,
        size,
        target_base,
        character,
        world,
        max_hp=MOB_MAX_HP,
        speed_scale=1.0,
        hp=None,
        kind=DEFAULT_ZOMBIE_KIND,
    ) -> None:
        # The type scales the sprite and tints it (one cached surface per type and size).
        stats = kind_of(kind)
        super().__init__(
            entity_id,
            name,
            Red,
            position,
            size * stats.size,
            world.assets.image_path(f"char_{character}_idle"),
            max_hp if hp is None else hp,
            max_hp,
            stats.tint,
        )
        self.kind = kind

        self.target_base, self.character, self.world = target_base, character, world
        self.map, self.camera = world.map, world.camera
        self.damage = stats.damage  # on a player and on the base
        self.range = RANGE_RADIUS

        # Hit rect for collisions. A spawn point inside a wall cell is moved to the
        # nearest open cell, so a mob never starts stuck in a wall.
        position = self.world.navigator.grid.open_point(position)
        self.set_position(position)
        self.hit_rect = pygame.Rect(
            0,
            0,
            round(MOB_HIT_RECT.width * stats.size),
            round(MOB_HIT_RECT.height * stats.size),
        )
        self.hit_rect.center = self.rect.center

        self.velocity = Vec()
        self.acceleration = Vec()
        self.delta = Vec()  # per-frame move vector; recomputed in update_movement
        self.heading = Vec()  # unit steering direction, routed around walls
        self.angle: float = 0
        # Keyed by the (server-assigned, synced) mob id rather than random, so
        # every client gives the same mob the same speed.
        self.speed = MOB_SPEEDS[entity_id % len(MOB_SPEEDS)] * speed_scale

        self.target = target_base  # current chase target; refreshed by check_range
        self.chasing_player = False  # target is a (moving) player, not the base
        # Chase -> wind-up -> hit -> cooldown (gameplay.attack). Offline this zombie decides;
        # online the server does (set_attack_code), and against a server that sends no
        # state (an older one) only this zombie's hits on players are decided here.
        self.attack = Attack(stats.windup_ms, ATTACK_COOLDOWN_MS)
        self.lunge_distance = ATTACK_LUNGE * stats.size
        # Who the wind-up is on, for a barricade: its id (offline this zombie picks it, online
        # the server says: MOB_ATTACKS), so the lunge can face it. A player's id otherwise.
        self.attack_target_id = NO_PLAYER

        # Online: the server owns mob movement and we follow target_position;
        # offline we run the local AI below. GameplayScene.spawn_mob sets is_network.
        self.is_network = False
        self.target_position = Vec(position)

    def check_range(self) -> None:
        if not self.world.players:
            self.target = self.target_base
            self.chasing_player = False
            return

        # Squared distances throughout — avoids a sqrt per player per frame.
        cx, cy = self.rect.center
        nearest = min(
            (player.rect.center for player in self.world.players),
            key=lambda c: (c[0] - cx) ** 2 + (c[1] - cy) ** 2,
        )
        nx, ny = nearest
        in_range = (nx - cx) ** 2 + (ny - cy) ** 2 < self.range * self.range
        self.target = nearest if in_range else self.target_base
        self.chasing_player = in_range

    def rotate_to_target(self) -> None:
        self.angle = (Vec(self.target) - Vec(self.rect.center)).angle_to(
            Vec(1, 0)
        )  # angle between difference vector and x axis
        self.rotate(self.angle)

    def avoid_mobs(self) -> None:
        # Only test mobs in nearby grid cells, not all of them (was O(N^2)).
        cx, cy = self.rect.center
        radius_sq = AVOID_RADIUS * AVOID_RADIUS
        for mob in self.world.mob_grid.query_radius((cx, cy), AVOID_RADIUS):
            if mob is self:
                continue
            dx, dy = cx - mob.rect.centerx, cy - mob.rect.centery
            dist_sq = dx * dx + dy * dy
            if 0 < dist_sq < radius_sq:
                self.acceleration += Vec(dx, dy).normalize()

    def _route(self) -> Route:
        """The way to the target around walls and barricades, and the barricade in the way."""
        return self.world.navigator.route(
            self.rect.center,
            self.target,
            self.chasing_player,
            self.hit_rect.width / 2,
        )

    def update_movement(self, route: Route | None = None) -> None:
        # Steer along the shared pathfinder's route around walls (not straight at
        # the target); the sprite still faces the target (rotate_to_target).
        self.heading = Vec((route or self._route()).direction)
        self.acceleration = Vec(self.heading)
        self.avoid_mobs()
        self.acceleration *= self.speed
        self.acceleration += self.velocity * -1
        self.velocity += self.acceleration * self.world.delta_time
        # Semi-implicit Euler: velocity is already advanced, so the step is just
        # velocity * dt (the old 0.5*a*dt**2 term double-counted acceleration).
        self.delta = self.velocity * self.world.delta_time
        super().move(self.delta)

    def _follow_remote(self) -> None:
        # Online: ease toward the server's authoritative position (snap on a large
        # gap), and face the way we're moving. No local AI, so all clients agree.
        gap = self.target_position - self.position
        if gap.length() > 1:
            self.angle = gap.angle_to(Vec(1, 0))
        self.rotate(self.angle)
        if gap.length() > REMOTE_SNAP_DISTANCE:
            new_position = Vec(self.target_position)
        else:
            t = 1 - REMOTE_SMOOTHING**self.world.delta_time
            new_position = self.position.lerp(self.target_position, t)
        self.update_position(new_position)

    def _frame_ms(self) -> float:
        """This frame's length in milliseconds (`delta_time` counts 60 FPS frames)."""
        return self.world.delta_time / FPS * 1000

    def _player_in_reach(self, reach_px: int = ATTACK_REACH_PLAYER) -> Any:
        """The nearest living player whose box is within `reach_px` of this zombie's."""
        reach = self.hit_rect.inflate(2 * reach_px, 2 * reach_px)
        cx, cy = self.hit_rect.center
        near = [
            p for p in self.world.players if p.alive and reach.colliderect(p.hit_rect)
        ]
        return min(
            near,
            key=lambda p: (
                (p.hit_rect.centerx - cx) ** 2 + (p.hit_rect.centery - cy) ** 2
            ),
            default=None,
        )

    def _at_core(self) -> bool:
        """True if this zombie is at the shared base (maps without one: never)."""
        core = self.world.core_rect
        return core is not None and core.inflate(
            2 * ATTACK_REACH_BASE, 2 * ATTACK_REACH_BASE
        ).colliderect(self.hit_rect)

    def _barricade_in_reach(self, route: Route) -> int | None:
        """The id of the barricade in this zombie's way (`Navigator.route`) when it is flush
        against it (ATTACK_REACH_BASE, like the base), else None."""
        if route.barricade is None:
            return None
        sprite = self.world.barricade_at(route.barricade)
        if sprite is None:
            return None
        reach = self.hit_rect.inflate(2 * ATTACK_REACH_BASE, 2 * ATTACK_REACH_BASE)
        return sprite.barricade_id if reach.colliderect(sprite.rect) else None

    def _in_reach(
        self, base_counts: bool, route: Route | None = None
    ) -> tuple[bool, int]:
        """(a target is in reach, what it is: TARGET_*). A player in reach comes first (players
        can pull zombies off the base), then the base (it counts only when `base_counts`),
        then a barricade in the zombie's way (only when its `route` is given). A wind-up on
        a player holds until the player is past ATTACK_HOLD_PLAYER (a player who fires is
        kicked back by every shot), a new one needs ATTACK_REACH_PLAYER."""
        if self._player_in_reach(self._player_reach()) is not None:
            return True, TARGET_PLAYER
        if base_counts and not self.chasing_player and self._at_core():
            return True, TARGET_BASE
        if route is not None:
            barricade_id = self._barricade_in_reach(route)
            if barricade_id is not None:
                self.attack_target_id = barricade_id
                return True, TARGET_BARRICADE
        return False, TARGET_BASE

    def _player_reach(self) -> int:
        """How far a player may be: the hold distance during a wind-up on a player, the
        normal reach otherwise."""
        winding = self.attack.phase == WINDUP and self.attack.on_player
        return ATTACK_HOLD_PLAYER if winding else ATTACK_REACH_PLAYER

    def _attack(self, in_reach: bool, target: int) -> None:
        """Run the attack state for this frame; land the hit when it is due."""
        dt_ms = self._frame_ms()
        if not self.attack.update(dt_ms, in_reach, target):
            return
        if target == TARGET_PLAYER:
            self._hit_player()
        elif target == TARGET_BARRICADE:
            self.world.hit_barricade(self.attack_target_id, self.damage)
        else:
            self.world.hit_core(self.damage)

    def _hit_player(self) -> None:
        # HP is client-local (not synced), so each client applies mob hits to its
        # own view of the players, same as bullets. The wind-up held up to the hold distance,
        # so the hit looks that far too.
        player = self._player_in_reach(ATTACK_HOLD_PLAYER)
        if player is not None:
            self._hurt(player)

    def _hurt(self, player: Any) -> None:
        """The zombie's hit on `player`: damage and a knockback away from the zombie."""
        away = Vec(player.hit_rect.center) - Vec(self.hit_rect.center)
        direction = away.normalize() if away else Vec(1, 0).rotate(-self.angle)
        player.lose_hp(self.damage)
        player.apply_knockback(direction, MOB_KNOCKBACK)

    def set_attack_code(self, code: int, player_id: int = NO_PLAYER) -> None:
        """Online: show the state the server decided (MOB_ATTACKS). The hit lands on the
        player the server names (`player_id`), on the step from a wind-up on a player to the
        cooldown, with no reach check of our own (our smoothed positions can lag); one on the
        base is the server's (BASE_HP)."""
        was_hit_windup = self.attack.code == CODE_WINDUP_PLAYER
        self.attack.set_code(code)
        self.attack_target_id = player_id
        if was_hit_windup and code == CODE_COOLDOWN:
            player = next((p for p in self.world.players if p.id == player_id), None)
            if player is not None and player.alive:  # gone or dead meanwhile: no hit
                self._hurt(player)

    def _face_attack_target(self) -> None:
        """While winding up face what is being hit, so the lunge points at it (a zombie that
        stopped sliding along the base would otherwise face along its side)."""
        if self.attack.target == TARGET_BARRICADE:
            sprite = self.world.barricade_sprites.get(self.attack_target_id)
            point = sprite.rect.center if sprite is not None else None
        elif self.attack.on_player:
            player = self._player_in_reach(ATTACK_HOLD_PLAYER)
            point = player.hit_rect.center if player is not None else None
        else:
            core = self.world.core_rect
            point = core.center if core is not None else None
        if point is not None:
            self.angle = (Vec(point) - Vec(self.rect.center)).angle_to(Vec(1, 0))
            self.rotate(self.angle)

    def _lunge(self) -> None:
        """Slide the sprite forward as the wind-up runs out. Only the picture moves: the
        zombie's position and boxes stay where the rules put them."""
        if self.attack.phase != WINDUP:
            return
        self._face_attack_target()
        progress = self.attack.progress
        offset = Vec(1, 0).rotate(-self.angle) * self.lunge_distance * progress
        self.rect.center = (
            int(self.position.x + offset.x),
            int(self.position.y + offset.y),
        )

    def update(self) -> None:
        dt_ms = self._frame_ms()
        if self.is_network:
            self._follow_remote()
            if self.world.server_attacks:
                self.attack.follow(dt_ms)
            else:
                self._attack(*self._in_reach(base_counts=False))
        else:
            self.check_range()
            self.rotate_to_target()
            route = self._route()
            in_reach, target = self._in_reach(base_counts=True, route=route)
            if in_reach:
                self.velocity = Vec()  # in reach: stand and attack
                self.delta = Vec()
            else:
                self.update_movement(route)
            self._attack(in_reach, target)
        self._lunge()


class Mobs(list):
    def __init__(self, world) -> None:
        super().__init__()
        self.world = world

    def add_mob(self, mob_info, character="zombie") -> "Mob":
        mob = Mob(
            mob_info.id,
            "Mob " + str(mob_info.id),
            mob_info.position,
            mob_info.size,
            mob_info.target_base,
            character,
            self.world,
            mob_info.max_hp,
            mob_info.speed_scale,
            mob_info.hp,  # a zombie met mid-fight (a late join) may be hurt already
            mob_info.kind,
        )
        self.append(mob)
        return mob

    def get_mob_from_id(self, mob_id: int) -> Mob | None:
        return next((mob for mob in self if mob.id == mob_id), None)
