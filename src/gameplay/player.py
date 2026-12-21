from __future__ import annotations

from util.constants import (
    DEFAULT_WEAPON,
    PLAYER_FRICTION,
    REMOTE_SMOOTHING,
    REMOTE_SNAP_DISTANCE,
    BARREL_OFFSET,
    PELLET_JITTER,
    WEAPONS,
    KICKBACK,
    KNOCKBACK_DECAY,
    TILE_WIDTH,
    TILE_HEIGHT,
    PLAYER_HIT_RECT,
)
import pygame
from pygame.math import Vector2 as Vec
from gameplay import economy
from gameplay.controls import Controls
from gameplay.bullet import Bullet
from gameplay.entity import Entity
from gameplay.muzzle_flash import MuzzleFlash
from random import uniform

# The downed (gray) look of each pose, made once per color image. GameSprite.rotate caches rotations
# by the surface; this dict is keyed by id(), so it keeps the color image alive too: its address
# can't be reused by another surface while the entry exists.
_GRAY_IMAGES: dict[int, tuple[pygame.Surface, pygame.Surface]] = {}

BASE_MAX_SPEED = 5  # px per frame; a character's speed perk scales it


class Player(Entity):
    hurt_sound = "player_hurt"
    death_sound = "player_death"

    def __init__(
        self, entity_id, name, name_color, character, position, size, world
    ) -> None:
        super().__init__(
            entity_id,
            name,
            name_color,
            position,
            size,
            world.assets.image_path(f"char_{character}_{WEAPONS[DEFAULT_WEAPON].pose}"),
            economy.max_hp(economy.NO_PURCHASES, character),
            economy.max_hp(economy.NO_PURCHASES, character),
        )
        self.character, self.world = character, world

        # Shooting
        self.is_shooting = False
        # What the shop gave this player (the server's word online), the weapon in hand, and
        # what they did to the gun: set_upgrades and set_weapon keep these in step.
        self.upgrades: economy.Counts = economy.NO_PURCHASES
        self.weapon = DEFAULT_WEAPON
        self.shoot_rate: float = 0.0  # milliseconds between shots
        self.bullet_damage = 0
        self._refresh_gun()
        self.last_shoot_time = -1000

        self.map, self.camera = world.map, world.camera

        # Hit rect for collisions
        self.hit_rect = PLAYER_HIT_RECT.copy()
        self.hit_rect.center = self.rect.center

        # Source of move/aim/fire intent for the LOCAL player; the scene injects a
        # KeyboardMouseControls (desktop) or TouchControls (Android). Remote
        # players leave this None and are driven by the network instead.
        self.controls: Controls | None = None
        # Where the build queue (#62) walks the local player this frame (a unit vector, or
        # zero); the controls' own movement, when there is any, always wins over it.
        self.auto_move = Vec()

        self.force = Vec(3, 3)
        self.net_force = Vec()

        self.acceleration = Vec()
        self.max_acceleration = 5

        self.velocity = Vec()
        self.max_speed = BASE_MAX_SPEED * economy.speed_scale(character)

        self.force_rotation = Vec()
        self.delta = Vec()
        self.knockback = Vec()
        self.angle: float = 0

        # Local player is input-driven; remote players follow networked positions.
        # GameplayScene flips is_local on the one it owns. target_position is the
        # latest center received from the owner (see _follow_remote).
        self.is_local = False
        self.target_position = Vec(position)

        self.density = 25
        self.weight = (
            self.rect.width / TILE_WIDTH * self.rect.height / TILE_HEIGHT
        ) * self.density

        # Live vs downed appearance. Keep the color surface so we can swap back on
        # respawn; the gray one is built lazily the first time a player of this pose dies.
        self._color_image = self.original_image
        self._size = size
        self._pose_images = {WEAPONS[DEFAULT_WEAPON].pose: self._color_image}

    @staticmethod
    def _grayscale(surface: pygame.Surface) -> pygame.Surface:
        try:
            return pygame.transform.grayscale(surface)
        except (AttributeError, ValueError, pygame.error):
            faded = surface.copy()  # fallback: darken if grayscale isn't available
            faded.fill((110, 110, 110, 255), special_flags=pygame.BLEND_RGB_MULT)
            return faded

    def set_alive(self, alive: bool) -> None:
        # Drive the alive flag AND the look together, so a downed remote player
        # reads as a gray corpse instead of a still-living sprite. update() rotates
        # from original_image each frame, so swapping it is enough.
        if alive == self.alive:
            return
        self.alive = alive
        self._show_pose()

    def set_upgrades(self, counts: economy.Counts) -> None:
        """Apply the shop's purchases: a faster, harder-hitting gun and more health. Each
        extra max-HP purchase also heals a living player to full."""
        more_health = economy.bought(counts, "max_hp") > economy.bought(
            self.upgrades, "max_hp"
        )
        self.upgrades = counts
        self._refresh_gun()
        self.set_max_hp(economy.max_hp(counts, self.character))
        if more_health and self.alive:
            self.set_hp(self.max_hp)

    def _refresh_gun(self) -> None:
        """The damage and the time between shots of the weapon in hand, with the upgrades
        and the character's perk."""
        self.bullet_damage = economy.bullet_damage(
            self.upgrades, self.weapon, self.character
        )
        self.shoot_rate = economy.shoot_interval_ms(
            self.upgrades, self.weapon, self.character
        )

    def set_weapon(self, weapon: str) -> None:
        """Take `weapon` in hand: its pose, damage and fire rate. (Whether the player owns it
        is the shop's business: the room offline, the server online.)"""
        assert weapon in WEAPONS, f"no weapon {weapon!r}"
        self.weapon = weapon
        self._refresh_gun()
        pose = WEAPONS[weapon].pose
        if pose not in self._pose_images:
            self._pose_images[pose] = self.scaled_image(
                self.world.assets.image_path(f"char_{self.character}_{pose}"),
                self._size,
            )
        self._color_image = self._pose_images[pose]
        self._show_pose()

    def _show_pose(self) -> None:
        """Show the living (color) or the downed (gray) look of the pose in hand."""
        if self.alive:
            image = self._color_image
        else:
            pinned = _GRAY_IMAGES.get(id(self._color_image))
            if pinned is None:
                pinned = _GRAY_IMAGES[id(self._color_image)] = (
                    self._color_image,
                    self._grayscale(self._color_image),
                )
            image = pinned[1]
        self.set_image(image)

    def aim(self) -> None:
        # Face wherever the controls say (mouse cursor on desktop, auto-aim/stick
        # on touch). No controls (a remote player) keeps its networked angle.
        if self.controls:
            self.angle = self.controls.aim_angle(self, self.world.camera)

    def _update_force_rotation(self) -> None:
        # Movement intent comes from the controls as a unit (or zero) direction.
        if self.controls:
            self.force_rotation = self.controls.movement()
            if not self.force_rotation.length_squared():
                self.force_rotation = Vec(self.auto_move)

    def _apply_friction(self) -> None:
        # Brake any axis the player isn't actively driving so releasing the keys
        # stops you promptly instead of coasting (drag, not a force). Exponential
        # and scaled by delta_time, so the feel is frame-rate independent.
        damping = PLAYER_FRICTION**self.world.delta_time
        if self.force_rotation.x == 0:
            self.velocity.x *= damping
        if self.force_rotation.y == 0:
            self.velocity.y *= damping

    def _decay_knockback(self) -> None:
        # Smooth, decaying knock-back — applied through movement so it eases out
        # and still collides with walls (instead of an instant teleport).
        self.delta += self.knockback
        self.knockback *= KNOCKBACK_DECAY
        if self.knockback.length() < 0.1:
            self.knockback = Vec()

    def update_movement(self) -> None:
        self._update_force_rotation()

        self.net_force = self.force.elementwise() * self.force_rotation

        self.acceleration = self.net_force / self.weight
        self.acceleration.x = max(
            -self.max_acceleration, min(self.max_acceleration, self.acceleration.x)
        )
        self.acceleration.y = max(
            -self.max_acceleration, min(self.max_acceleration, self.acceleration.y)
        )

        self.velocity += self.acceleration * self.world.delta_time
        self._apply_friction()  # brake undriven axes (drag on velocity)
        if self.velocity.length() > self.max_speed:
            self.velocity.scale_to_length(self.max_speed)

        if abs(self.velocity.x) < 0.01:
            self.velocity.x = 0
        if abs(self.velocity.y) < 0.01:
            self.velocity.y = 0

        # Semi-implicit Euler: velocity is already advanced, so the step is just
        # velocity * dt (the old 0.5*a*dt**2 term double-counted acceleration).
        self.delta = self.velocity * self.world.delta_time
        self._decay_knockback()

    def apply_knockback(self, direction, distance) -> None:
        if direction.length() == 0:
            return
        # Initial impulse sized so the decaying per-frame series sums to ~distance px.
        self.knockback = direction.normalize() * distance * (1 - KNOCKBACK_DECAY)

    def _shot_angles(self) -> list[float]:
        """The direction of every bullet of one shot of the weapon in hand: one stray bullet
        within the weapon's spread, or the pellets fanned evenly across its cone."""
        weapon = WEAPONS[self.weapon]
        if weapon.pellets == 1:
            return [self.angle + uniform(-weapon.spread, weapon.spread)]
        step = 2 * weapon.spread / (weapon.pellets - 1)
        return [
            self.angle
            - weapon.spread
            + i * step
            + uniform(-PELLET_JITTER, PELLET_JITTER)
            for i in range(weapon.pellets)
        ]

    def shoot(self) -> None:
        now = pygame.time.get_ticks()

        if now - self.last_shoot_time > self.shoot_rate:
            weapon = WEAPONS[self.weapon]
            for angle in self._shot_angles():
                position = Vec(self.rect.center) + BARREL_OFFSET.rotate(-angle)
                Bullet(self, position, angle, weapon.range_px)
            MuzzleFlash(
                self.world,
                Vec(self.rect.center) + BARREL_OFFSET.rotate(-self.angle),
                self.angle,
            )

            self.velocity = Vec(-KICKBACK, 0).rotate(-self.angle)

            self.last_shoot_time = now
            self.world.play_sfx("shoot", self.position)

    def update(self) -> None:
        self.rotate(self.angle)
        if self.is_local:
            super().move(self.delta)  # input-driven, collides with walls
        else:
            self._follow_remote()  # network-driven, eased toward owner's position

    def _follow_remote(self) -> None:
        # Ease toward the latest position the owner sent, smoothing out network
        # jitter; snap on a large gap (respawn / big correction) instead of
        # sliding across the map. Frame-rate independent via delta_time.
        gap = self.target_position - self.position
        if gap.length() > REMOTE_SNAP_DISTANCE:
            new_position = Vec(self.target_position)
        else:
            t = 1 - REMOTE_SMOOTHING**self.world.delta_time
            new_position = self.position.lerp(self.target_position, t)
        self.update_position(new_position)


class Players(list):
    def __init__(self, world) -> None:
        super().__init__()
        self.world = world

    def add_player(self, player_info, name_color) -> Player:
        player = Player(
            player_info.id,
            player_info.name,
            name_color,
            player_info.character_name,
            self.world.map.spawn_points[player_info.base_number],
            player_info.size,
            self.world,
        )
        self.append(player)
        return player

    def get_player_with_id(self, player_id: int) -> Player | None:
        return next((player for player in self if player.id == player_id), None)
