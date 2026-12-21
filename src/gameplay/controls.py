"""Player input as intent, not device.

Gameplay asks *what the player wants* — which way to move, where to aim, whether
to fire — and a backend decides how to read it. ``KeyboardMouseControls`` reads
the desktop keyboard+mouse (the original Player behavior, unchanged);
``TouchControls`` will read an on-screen joystick + auto-aim for Android.
Swapping backends never touches Player or the scene — that's the whole point of
this seam, and it's the first step toward the Android (buildozer) port.

Only the *local* player has a Controls; remote players are driven by the network.
"""

from __future__ import annotations

import math
import os

import pygame
from pygame.math import Vector2 as Vec

from gameplay.barricade_sprite import crate_image
from util.constants import BARREL_OFFSET


def is_android() -> bool:
    """True when running under python-for-android (buildozer sets this env var)."""
    return bool(os.environ.get("ANDROID_ARGUMENT"))


def is_touch() -> bool:
    """True when the game is played by touch: on Android, or on desktop with STANDOFF_TOUCH
    set so the on-screen controls can be play-tested with the mouse."""
    return is_android() or bool(os.environ.get("STANDOFF_TOUCH"))


def make_controls(*, size, assets, get_keys, get_mouse_pos) -> Controls:
    """Pick the input backend for this device.

    Touch on Android, or on desktop when STANDOFF_TOUCH is set so the on-screen
    controls can be play-tested with the mouse before there's a phone in hand.
    """
    if is_touch():
        return TouchControls(size, assets)
    return KeyboardMouseControls(get_keys, get_mouse_pos)


class Controls:
    """Interface the local Player reads each frame. One instance per session.

    The defaults are inert (no movement, keep facing, never fire) so a partial
    backend is still safe to plug in.
    """

    def movement(self) -> Vec:  # noqa: PLR6301 -- interface default, backends override
        """Unit movement direction in screen space, or a zero vector when idle."""
        return Vec()

    def aim_angle(self, player, camera) -> float:  # noqa: PLR6301 -- interface default, backends override
        """Angle in degrees (measured from +x) the player should face."""
        return player.angle

    def is_firing(self) -> bool:  # noqa: PLR6301 -- interface default, backends override
        """Whether the fire control is held this frame."""
        return False

    # Build mode (#62), kept up to date by the scene: whether it is on (the touch build button
    # is lit, the fire button is off and a tap off the buttons and the stick is a tile tap) and
    # how many tiles are queued (the button shows the count).
    build_on = False
    build_queued = 0
    # The slot (1 to 3) of the weapon in hand, kept up to date by the scene (the touch button
    # shows it).
    weapon_slot = 1
    # The touch "ready" button of the break between waves: shown only in a break, lit while the
    # player is ready; kept up to date by the scene.
    ready_visible = False
    ready_on = False

    def handle_event(self, event) -> None:
        """Feed a raw pygame event (button edges on desktop, finger lifts on
        touch). Polled state (movement/aim/firing) is read separately each frame.
        """

    def take_build_request(self) -> bool:  # noqa: PLR6301 -- interface default, backends override
        """True once after the build button was pressed (a touch backend; on desktop the scene
        reads the B key itself)."""
        return False

    def take_tap(self) -> tuple[float, float] | None:  # noqa: PLR6301 -- interface default, backends override
        """The screen position of a tap made in build mode off every button and the stick, once
        (a touch backend; on desktop the scene reads the mouse itself)."""
        return None

    def take_weapon_request(self) -> bool:  # noqa: PLR6301 -- interface default, backends override
        """True once after the weapon button was pressed (a touch backend; on desktop the scene
        reads the number keys and the mouse wheel itself)."""
        return False

    def take_ready_request(self) -> bool:  # noqa: PLR6301 -- interface default, backends override
        """True once after the ready button was pressed (a touch backend; on desktop the scene
        reads the N key itself)."""
        return False

    def draw(self, window) -> None:
        """Draw any on-screen controls (HUD). No-op for physical devices."""


class KeyboardMouseControls(Controls):
    """Desktop backend: WASD/arrows to move, mouse to aim, left button to fire (the scene keeps
    the mouse buttons from it in build mode, #62).

    Reads live device state through two callables the scene passes in, so it
    stays decoupled from how the app happens to store keys/mouse. The movement
    and aim math are lifted verbatim from the old Player methods, so desktop
    feel is unchanged.
    """

    def __init__(self, get_keys, get_mouse_pos) -> None:
        self._get_keys = get_keys
        self._get_mouse_pos = get_mouse_pos
        self._firing = False

    def movement(self) -> Vec:
        keys = self._get_keys()
        move = Vec()
        if keys[pygame.K_LEFT] or keys[pygame.K_a]:
            move.x = -1
        elif keys[pygame.K_RIGHT] or keys[pygame.K_d]:
            move.x = 1
        if keys[pygame.K_UP] or keys[pygame.K_w]:
            move.y = -1
        elif keys[pygame.K_DOWN] or keys[pygame.K_s]:
            move.y = 1
        if move.length_squared():
            move.normalize_ip()  # diagonals stay unit length, not ~41% faster
        return move

    def aim_angle(self, player, camera) -> float:
        # Angle between the player->cursor vector and the x axis, in screen space.
        mouse = Vec(self._get_mouse_pos())
        center = Vec(camera.apply(player.rect).center)
        return (mouse - center).angle_to(Vec(1, 0))

    def is_firing(self) -> bool:
        return self._firing

    def handle_event(self, event) -> None:
        # Fire is a held state edged by the left mouse button.
        if event.type == pygame.MOUSEBUTTONDOWN and event.button == 1:
            self._firing = True
        elif event.type == pygame.MOUSEBUTTONUP and event.button == 1:
            self._firing = False


class TouchControls(Controls):
    """Android backend: a left-thumb virtual joystick, auto-aim, and a fire button.

    Movement is analog (push further = move faster). Aim is automatic — the
    player faces the nearest mob — so the only buttons needed are "move" and
    "fire", which suits a twin-corner phone layout. Multi-touch is tracked by
    finger id so moving and firing at once works; the mouse is accepted too
    (one "finger") so the HUD can be exercised on desktop via STANDOFF_TOUCH.

    All geometry is in the game's logical (SCALED) coordinates, the same space
    the scene draws in, so finger positions and sprite blits line up.
    """

    _DEAD_ZONE = 0.15  # fraction of the base radius ignored, to stop drift

    def __init__(self, size, assets) -> None:
        self._w, self._h = size

        base_r = int(self._h * 0.16)
        knob_r = int(base_r * 0.5)
        fire_r = int(self._h * 0.11)
        margin = int(self._h * 0.05)

        self._base_img = self._fit(assets.get_image("touch_joystick_base"), base_r, 190)
        # Lighten the knob so it reads against the same-colored base.
        knob = assets.get_image("touch_joystick_knob").copy()
        knob.fill((45, 45, 55, 0), special_flags=pygame.BLEND_RGB_ADD)
        self._knob_img = self._fit(knob, knob_r, 230)
        self._fire_img = self._fit(assets.get_image("touch_fire_button"), fire_r, 190)
        self._fire_img_pressed = self._fire_img.copy()
        self._fire_img_pressed.fill((70, 30, 30, 0), special_flags=pygame.BLEND_RGB_ADD)

        self._base_r = base_r
        self._base_center = Vec(margin + base_r, self._h - margin - base_r)
        self._fire_r = fire_r
        self._fire_center = Vec(self._w - margin - fire_r, self._h - margin - fire_r)
        # The build button sits left of the fire button: the same art, smaller, with a crate
        # and the number of queued tiles on it; lit while build mode is on.
        crate_r = self._init_build_button(assets, fire_r, margin)
        # The weapon button sits above the fire button: the same art, with the slot's number.
        weapon_r = int(fire_r * 0.7)
        self._weapon_r = weapon_r
        self._weapon_center = Vec(
            self._fire_center.x, self._fire_center.y - fire_r - margin - weapon_r
        )
        self._weapon_img = self._fit(
            assets.get_image("touch_fire_button"), weapon_r, 190
        )
        self._weapon_img.fill((0, 40, 60, 0), special_flags=pygame.BLEND_RGB_ADD)
        self._weapon_font = pygame.font.Font(None, max(24, int(weapon_r * 1.3)))
        self._weapon_pending = False
        self._weapon_finger = None
        # The ready button (break between waves) sits above the build button, clear of the
        # weapon button; only in a break.
        ready_r = int(fire_r * 0.7)
        self._ready_r = ready_r
        self._ready_center = Vec(
            self._crate_center.x, self._crate_center.y - crate_r - margin - ready_r
        )
        self._ready_img = self._fit(assets.get_image("touch_fire_button"), ready_r, 190)
        self._ready_img.fill((0, 60, 20, 0), special_flags=pygame.BLEND_RGB_ADD)
        self._ready_img_on = self._ready_img.copy()
        self._ready_img_on.fill((40, 80, 0, 0), special_flags=pygame.BLEND_RGB_ADD)
        self._ready_font = pygame.font.Font(None, max(20, int(ready_r * 0.9)))
        self._ready_pending = False
        self._ready_finger = None

        self._move = Vec()
        self._knob_offset = Vec()  # knob pixel offset from base center, for drawing
        self._firing = False
        self._from_touch = False  # the last mouse press was SDL's emulation of a touch
        self._move_finger = None  # finger id currently driving the stick
        self._fire_finger = None  # finger id currently holding fire

    def _init_build_button(self, assets, fire_r: int, margin: int) -> int:
        """The build button's geometry and art; returns its radius."""
        crate_r = int(fire_r * 0.7)
        self._crate_r = crate_r
        self._crate_center = Vec(
            self._fire_center.x - fire_r - margin - crate_r, self._fire_center.y
        )
        self._crate_img = self._fit(assets.get_image("touch_fire_button"), crate_r, 190)
        self._crate_img.fill((60, 40, 0, 0), special_flags=pygame.BLEND_RGB_ADD)
        crate_icon = crate_image(assets.get_image("tiles_sheet"))
        side = int(crate_r * 1.1)
        self._crate_icon = pygame.transform.smoothscale(crate_icon, (side, side))
        self._count_font = pygame.font.Font(None, max(20, crate_r))
        self._crate_img_on = self._crate_img.copy()
        self._crate_img_on.fill((50, 70, 0, 0), special_flags=pygame.BLEND_RGB_ADD)
        self._build_pending = False
        self._crate_finger = None
        self._tap: tuple[float, float] | None = None
        return crate_r

    @staticmethod
    def _fit(surface, radius, opacity) -> pygame.Surface:
        """Scale a sprite to a diameter and apply an overall opacity (so the HUD
        sits lightly over the game). BLEND_RGBA_MULT scales the per-pixel alpha,
        which set_alpha can't do on a per-pixel surface."""
        img = pygame.transform.smoothscale(surface, (radius * 2, radius * 2))
        img.fill((255, 255, 255, opacity), special_flags=pygame.BLEND_RGBA_MULT)
        return img

    # --- intent the Player reads ---

    def movement(self) -> Vec:
        return Vec(self._move)

    def aim_angle(self, player, camera) -> float:  # noqa: PLR6301 -- Controls interface; this backend needs no state
        # Auto-aim the nearest mob (camera is translation-only, so world and screen
        # directions share the same angle). No mobs -> hold facing.
        mobs = getattr(player.world, "mobs", None)
        if not mobs:
            return player.angle

        nearest = min(
            mobs, key=lambda m: (Vec(m.position) - player.position).length_squared()
        )
        to_target = Vec(nearest.position) - player.position
        base = to_target.angle_to(Vec(1, 0))

        # Aim the GUN BARREL at the mob, not the player center. A bullet leaves
        # from center + BARREL_OFFSET.rotate(-angle), so a center->target angle
        # makes it fly parallel to that line but offset by the barrel's
        # perpendicular component (BARREL_OFFSET.y) — a constant miss at any range.
        # Rotating the aim by asin(side / distance) puts the barrel's ray on the
        # target (verified to land the shot dead-on from point-blank to long range).
        distance = to_target.length()
        side = BARREL_OFFSET.y
        if distance > abs(side):
            base += math.degrees(math.asin(side / distance))
        return base

    def is_firing(self) -> bool:
        return self._firing

    # --- input ---

    def handle_event(self, event) -> None:
        if event.type == pygame.FINGERDOWN:
            self._press(event.finger_id, self._finger_pos(event))
        elif event.type == pygame.FINGERMOTION:
            self._drag(event.finger_id, self._finger_pos(event))
        elif event.type == pygame.FINGERUP:
            self._release(event.finger_id)
        # Mouse mirror, for desktop play-testing only.
        elif event.type == pygame.MOUSEBUTTONDOWN and event.button == 1:
            # On a phone SDL also emulates a mouse press for every touch; its `touch` flag
            # keeps the tile tap from counting twice (the finger event made it already).
            self._from_touch = bool(getattr(event, "touch", False))
            self._press("mouse", Vec(event.pos))
        elif event.type == pygame.MOUSEMOTION and event.buttons[0]:
            self._drag("mouse", Vec(event.pos))
        elif event.type == pygame.MOUSEBUTTONUP and event.button == 1:
            self._release("mouse")

    def _finger_pos(self, event) -> Vec:
        # FINGER* events are normalized [0, 1] over the window; map to logical px.
        return Vec(event.x * self._w, event.y * self._h)

    def _press(self, finger, pos: Vec) -> None:
        if self.ready_visible and pos.distance_to(self._ready_center) <= self._ready_r:
            self._ready_finger = finger
            self._ready_pending = True
        elif pos.distance_to(self._weapon_center) <= self._weapon_r:
            self._weapon_finger = finger
            self._weapon_pending = True
        elif pos.distance_to(self._crate_center) <= self._crate_r:
            self._crate_finger = finger
            self._build_pending = True
        elif pos.distance_to(self._fire_center) <= self._fire_r:
            if not self.build_on:  # no shooting while building
                self._fire_finger = finger
                self._firing = True
        elif pos.x < self._w * 0.55 and (
            not self.build_on
            or pos.distance_to(self._base_center) <= self._base_r * 1.5
        ):  # left side claims the stick (in build mode only around the stick itself)
            self._move_finger = finger
            self._update_move(pos)
        elif self.build_on and (finger != "mouse" or not self._from_touch):
            self._tap = (pos.x, pos.y)

    def _drag(self, finger, pos: Vec) -> None:
        if finger == self._move_finger:
            self._update_move(pos)

    def _release(self, finger) -> None:
        if finger == self._move_finger:
            self._move_finger = None
            self._move = Vec()
            self._knob_offset = Vec()
        if finger == self._fire_finger:
            self._fire_finger = None
            self._firing = False
        if finger == self._crate_finger:
            self._crate_finger = None
        if finger == self._weapon_finger:
            self._weapon_finger = None
        if finger == self._ready_finger:
            self._ready_finger = None

    def take_build_request(self) -> bool:
        pending, self._build_pending = self._build_pending, False
        return pending

    def take_tap(self) -> tuple[float, float] | None:
        tap, self._tap = self._tap, None
        return tap

    def take_weapon_request(self) -> bool:
        pending, self._weapon_pending = self._weapon_pending, False
        return pending

    def take_ready_request(self) -> bool:
        pending, self._ready_pending = self._ready_pending, False
        return pending

    def _update_move(self, pos: Vec) -> None:
        offset = pos - self._base_center
        if offset.length() > self._base_r:
            offset.scale_to_length(self._base_r)
        self._knob_offset = offset
        analog = offset / self._base_r
        self._move = Vec() if analog.length() < self._DEAD_ZONE else analog

    # --- HUD ---

    def draw(self, window) -> None:
        window.blit(self._base_img, self._base_img.get_rect(center=self._base_center))
        knob_center = self._base_center + self._knob_offset
        window.blit(self._knob_img, self._knob_img.get_rect(center=knob_center))
        fire = self._fire_img_pressed if self._firing else self._fire_img
        window.blit(fire, fire.get_rect(center=self._fire_center))
        self._draw_build_button(window)
        self._draw_weapon_button(window)
        if self.ready_visible:
            self._draw_ready_button(window)

    def _draw_ready_button(self, window) -> None:
        image = self._ready_img_on if self.ready_on else self._ready_img
        window.blit(image, image.get_rect(center=self._ready_center))
        label = self._ready_font.render("GO", True, (255, 255, 255))
        window.blit(label, label.get_rect(center=self._ready_center))

    def _draw_weapon_button(self, window) -> None:
        window.blit(
            self._weapon_img, self._weapon_img.get_rect(center=self._weapon_center)
        )
        number = self._weapon_font.render(str(self.weapon_slot), True, (255, 255, 255))
        window.blit(number, number.get_rect(center=self._weapon_center))

    def _draw_build_button(self, window) -> None:
        button = self._crate_img_on if self.build_on else self._crate_img
        window.blit(button, button.get_rect(center=self._crate_center))
        window.blit(
            self._crate_icon, self._crate_icon.get_rect(center=self._crate_center)
        )
        if not self.build_queued:
            return
        text = str(self.build_queued)
        count = self._count_font.render(text, True, (255, 255, 255))
        shadow = self._count_font.render(text, True, (20, 20, 20))
        spot = count.get_rect(
            bottomright=(
                self._crate_center.x + self._crate_r,
                self._crate_center.y + self._crate_r,
            )
        )
        window.blit(shadow, spot.move(2, 2))
        window.blit(count, spot)
