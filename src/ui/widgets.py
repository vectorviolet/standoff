"""Project UI widgets for the panel system.

These are Standoff-specific widgets that plug into pygamine's panel
loader (each `make_*_factory()` returns a `(cfg, parent) -> object` callable to
register with PanelLoader). The engine has no button/input widget — buttons
there are image assets — so we vector-draw the pill/triangle look the project
already uses and register the surfaces via StateObject.add_surface().
"""

from __future__ import annotations

from collections.abc import Callable
from functools import lru_cache
from typing import Any

import pygame

from util.constants import Red, Blue, Gray, Black, White
from pygamine import StateObject, HoverableStateObject
from pygamine import SFX_CHANNEL
from pygamine import TextObject

_RADIUS = 25  # pill corner radius (matches the old EllipseButton)
_DEPTH = 5  # 3D "lip" height (matches the old EllipseButton/TriangleButton)


# pygame's default font is hinted: every glyph advance is a whole number of pixels, so at
# small sizes the gaps between letters come out visibly uneven (#66). Rendering at a
# multiple of the size and shrinking with smoothscale spaces the letters evenly.
_SMOOTH = 4


@lru_cache(maxsize=32)
def _big_font(size: int) -> pygame.font.Font:
    return pygame.font.Font(None, size * _SMOOTH)


def render_text(text: str, size: int, color) -> pygame.Surface:
    """`Font(None, size).render(text, True, color)` with even letter spacing."""
    big = _big_font(size).render(text, True, color)
    w, h = big.get_size()
    if w == 0 or h == 0:
        return big
    return pygame.transform.smoothscale(big, (round(w / _SMOOTH), round(h / _SMOOTH)))


def _blit_centered(surf, face, text, size, text_color) -> None:
    if not text or size is None:
        return
    ts = render_text(text, size, text_color)
    surf.blit(
        ts, (face.centerx - ts.get_width() / 2, face.centery - ts.get_height() / 2)
    )


def _pill_surface(
    size, color, pressed=False, text="", text_size=None, text_color=White
) -> pygame.Surface:
    w, h = size
    surf = pygame.Surface((w, h), pygame.SRCALPHA)
    up = pygame.Rect(0, 0, w, h - _DEPTH)
    down = pygame.Rect(0, _DEPTH, w, h - _DEPTH)
    pygame.draw.rect(surf, Black, down, 0, _RADIUS)  # bottom lip / shadow
    face = down if pressed else up  # pressed => face sits low
    pygame.draw.rect(surf, color, face, 0, _RADIUS)  # raised (or pushed) face
    pygame.draw.rect(surf, Black, face, 2, _RADIUS)  # face border
    _blit_centered(surf, face, text, text_size, text_color)  # label rides the face
    return surf


def _triangle_surface(size, color, rotation, pressed=False) -> pygame.Surface:
    w, h = size
    surf = pygame.Surface((w, h), pygame.SRCALPHA)
    if rotation == "LEFT":
        up = [(w, 0), (0, h / 2 - _DEPTH), (w, h - 2 * _DEPTH)]
        down = [(w, 2 * _DEPTH), (0, h / 2 + _DEPTH), (w, h)]
    else:  # RIGHT
        up = [(0, 0), (w, h / 2 - _DEPTH), (0, h - 2 * _DEPTH)]
        down = [(0, 2 * _DEPTH), (w, h / 2 + _DEPTH), (0, h)]
    pygame.draw.polygon(surf, Black, down)
    face = down if pressed else up
    pygame.draw.polygon(surf, color, face, 0)
    pygame.draw.polygon(surf, Black, face, 2)
    return surf


class ShapeButton(HoverableStateObject):
    """Vector-drawn pill or triangle button with a baked-in label. States: None
    (normal) and 'disabled'; hover uses the mouse-over color (keyboard focus
    reuses it). While the mouse is held down over the button the face drops and
    the label rides down with it (press effect), matching the old buttons.
    Clicks are suppressed while disabled."""

    _pressed_image: pygame.Surface  # baked by _render_surfaces()
    # Shared click feedback, played on press. Set once by the app via
    # set_click_sound(); None (the default) keeps buttons silent.
    click_sound: "pygame.mixer.Sound | None" = None

    @classmethod
    def set_click_sound(cls, sound: "pygame.mixer.Sound | None") -> None:
        cls.click_sound = sound

    def __init__(
        self,
        parent,
        pos,
        size,
        *,
        normal_color=Red,
        hover_color=Blue,
        disabled_color=Gray,
        shape="ellipse",
        rotation="RIGHT",
        enabled=True,
        anchor="top-left",
        text="",
        text_size=40,
        text_color=White,
    ) -> None:
        super().__init__(
            parent=parent, pos=pos, size=size, image_path=None, anchor=anchor
        )
        self._size = tuple(size)
        self._shape = shape
        self._rotation = rotation
        self._normal_color = normal_color
        self._hover_color = hover_color
        self._disabled_color = disabled_color
        self._text = text
        self._text_size = text_size
        self._text_color = text_color
        self._is_pressed = False
        # Whether this button plays the shared click on press. Off for buttons
        # whose feedback is handled by the caller (e.g. the ready/unready toggle).
        self.plays_click = True

        self._render_surfaces()
        self.enabled = enabled
        if not enabled:
            self.set_base_state("disabled")

    def _draw(self, color, pressed=False) -> pygame.Surface:
        if self._shape == "triangle":
            return _triangle_surface(self._size, color, self._rotation, pressed)
        return _pill_surface(
            self._size, color, pressed, self._text, self._text_size, self._text_color
        )

    def _render_surfaces(self) -> None:
        self.add_surface(None, self._draw(self._normal_color))
        self._hover_images[None] = self._draw(self._hover_color)
        self.add_surface("disabled", self._draw(self._disabled_color))
        self._hover_images["disabled"] = self._draw(
            self._disabled_color
        )  # disabled never highlights
        self._pressed_image = self._draw(self._hover_color, pressed=True)

    def set_label(self, text: str) -> None:
        self._text = text
        self._render_surfaces()
        self._renderer.set_image(self._active_surface)

    def set_enabled(self, value: bool) -> None:
        if value == self.enabled:
            return
        self.enabled = value
        self._is_pressed = False
        self.set_base_state("disabled" if not value else None)

    def handle_event(self, event, mouse_pos) -> None:
        super().handle_event(event, mouse_pos)  # MOUSEMOTION hover swap
        if not self.enabled:
            return
        if (
            event.type == pygame.MOUSEBUTTONDOWN
            and event.button == 1
            and self.is_mouse_over(mouse_pos)
        ):
            self._is_pressed = True
            self._renderer.set_image(self._pressed_image)
            if self.plays_click and ShapeButton.click_sound is not None:
                pygame.mixer.Channel(SFX_CHANNEL).play(ShapeButton.click_sound)
        elif event.type == pygame.MOUSEBUTTONUP and self._is_pressed:
            self._is_pressed = False
            self._renderer.set_image(self._active_surface)

    def is_clicked(self, event, mouse_pos) -> bool:
        return self.enabled and super().is_clicked(event, mouse_pos)


# Ctrl on Windows/Linux, Cmd (KMOD_META) on macOS.
_SHORTCUT_MODS = pygame.KMOD_CTRL | pygame.KMOD_META
_CLIPBOARD_KEYS = (pygame.K_v, pygame.K_c, pygame.K_x)


def _clipboard_get() -> str:
    """The clipboard text on one line, or "" when there is none or no clipboard."""
    try:
        if not pygame.scrap.get_init():
            pygame.scrap.init()
        text = pygame.scrap.get_text()
    except pygame.error:
        return ""
    return "".join(c for c in text if c.isprintable()).strip()


def _clipboard_put(text: str) -> None:
    try:
        if not pygame.scrap.get_init():
            pygame.scrap.init()
        pygame.scrap.put_text(text)
    except pygame.error:
        pass  # no clipboard here (headless, some Android builds): copy does nothing


# Longest text a field takes unless its config says less: a huge paste would make
# render_text allocate an enormous surface.
DEFAULT_MAX_LENGTH = 64


class InputObject(StateObject):
    """Single-line text input as a panel widget (ports gui/input_box.py):
    click to focus, type to edit, placeholder shown when empty + unfocused."""

    def __init__(
        self,
        parent,
        pos,
        size,
        *,
        font_size=32,
        max_length=DEFAULT_MAX_LENGTH,
        placeholder="",
        active_color=Blue,
        inactive_color=Gray,
        text_color=White,
        anchor="top-left",
    ) -> None:
        super().__init__(
            parent=parent, pos=pos, size=size, image_path=None, anchor=anchor
        )
        self._font_size = font_size
        self.max_length = max_length  # typing and pasting stop here
        self.text = ""
        self._swallow = (
            ""  # the letter of a clipboard shortcut, so TEXTINPUT can't type it
        )
        self.placeholder = placeholder
        self.editing = False
        self._active_color = active_color
        self._inactive_color = inactive_color
        self._text_color = text_color
        self._render()

    def _render(self) -> None:
        w, h = self.rect.size
        surf = pygame.Surface((w, h), pygame.SRCALPHA)
        border = self._active_color if self.editing else self._inactive_color
        pygame.draw.rect(surf, border, surf.get_rect(), 2)
        if self.text or self.editing:
            label, color = self.text, self._text_color
        else:
            label, color = self.placeholder, self._inactive_color
        ts = render_text(label, self._font_size, color)
        surf.blit(ts, (w / 2 - ts.get_width() / 2, h / 2 - ts.get_height() / 2))
        self.add_surface(None, surf)

    def set_text(self, text: str) -> None:
        """Set the field's contents (e.g. a default the user can edit)."""
        self.text = text[: self.max_length]
        self._render()

    def _clipboard_shortcut(self, key: int) -> None:
        """Ctrl/Cmd + V pastes, C copies the whole field, X cuts it (there is no selection)."""
        if key == pygame.K_v:
            pasted = _clipboard_get()
            if pasted:
                self.text = (self.text + pasted)[: self.max_length]
                self._render()
            return
        if not self.text:
            return
        _clipboard_put(self.text)
        if key == pygame.K_x:
            self.text = ""
            self._render()

    def handle_event(self, event, mouse_pos) -> None:
        if event.type == pygame.MOUSEBUTTONDOWN:
            self.editing = self.is_mouse_over(mouse_pos)
            self._render()
        elif not self.editing:
            return
        elif event.type == pygame.TEXTINPUT:
            # Typed characters arrive here, via the OS/IME — this is what makes the
            # Android soft keyboard work (KEYDOWN.unicode is empty there). The
            # scene starts/stops text input as fields gain/lose focus.
            if self._swallow and event.text.lower() == self._swallow:
                return  # the "v" of Ctrl+V, not a typed character
            self.text = (self.text + event.text)[: self.max_length]
            self._render()
        elif event.type == pygame.KEYUP:
            self._swallow = ""
        elif event.type == pygame.KEYDOWN:
            if event.mod & _SHORTCUT_MODS and event.key in _CLIPBOARD_KEYS:
                self._swallow = chr(event.key)
                self._clipboard_shortcut(event.key)
            elif event.key == pygame.K_BACKSPACE:
                self.text = self.text[:-1]
                self._render()
            elif event.key in (pygame.K_RETURN, pygame.K_KP_ENTER):
                self.editing = False  # commit / dismiss the keyboard
                self._render()


# ── panel-loader factories ────────────────────────────────────────────────────


def make_ellipse_button_factory() -> Callable[[dict, Any], ShapeButton]:
    def factory(cfg, parent) -> ShapeButton:
        return ShapeButton(
            parent,
            tuple(cfg["position"]),
            tuple(cfg["size"]),
            shape="ellipse",
            normal_color=tuple(cfg.get("color", Red)),
            hover_color=tuple(cfg.get("hover_color", Blue)),
            enabled=cfg.get("is_active", True),
            anchor=cfg.get("anchor", "top-left"),
            text=cfg.get("text", ""),
            text_size=cfg.get("text_size", 40),
            text_color=tuple(cfg.get("text_color", White)),
        )

    return factory


def make_triangle_button_factory() -> Callable[[dict, Any], ShapeButton]:
    def factory(cfg, parent) -> ShapeButton:
        return ShapeButton(
            parent,
            tuple(cfg["position"]),
            tuple(cfg["size"]),
            shape="triangle",
            rotation=cfg.get("rotation", "RIGHT"),
            normal_color=tuple(cfg.get("color", Blue)),
            hover_color=tuple(cfg.get("hover_color", Red)),
            enabled=cfg.get("is_active", True),
            anchor=cfg.get("anchor", "top-left"),
        )

    return factory


def make_input_factory() -> Callable[[dict, Any], InputObject]:
    def factory(cfg, parent) -> InputObject:
        return InputObject(
            parent,
            tuple(cfg["position"]),
            tuple(cfg["size"]),
            font_size=cfg.get("font_size", 32),
            max_length=cfg.get("max_length", DEFAULT_MAX_LENGTH),
            placeholder=cfg.get("placeholder", ""),
            anchor=cfg.get("anchor", "top-left"),
        )

    return factory


def make_text_factory() -> Callable[[dict, Any], TextObject]:
    """Text factory using pygame's default font (Font(None, size)) to match the
    original menu — the engine's load_font() falls back to SysFont('Arial')."""

    def factory(cfg, parent) -> TextObject:
        return TextObject(
            parent,
            cfg["position"],
            cfg.get("text", ""),
            pygame.font.Font(None, cfg.get("font_size", 32)),
            cfg.get("color", [255, 255, 255]),
            cfg.get("background_color"),
            padding=cfg.get("padding"),
            anchor=cfg.get("anchor", "top-left"),
            states=cfg.get("states"),
        )

    return factory
