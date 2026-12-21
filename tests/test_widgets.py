import pygame
import pytest

from ui.widgets import (
    DEFAULT_MAX_LENGTH,
    InputObject,
    ShapeButton,
    make_ellipse_button_factory,
    make_input_factory,
    make_text_factory,
    make_triangle_button_factory,
    render_text,
)


def down_at(pos):
    return pygame.event.Event(pygame.MOUSEBUTTONDOWN, button=1, pos=pos)


def up_at(pos):
    return pygame.event.Event(pygame.MOUSEBUTTONUP, button=1, pos=pos)


def make_button(**overrides):
    kwargs = dict(parent=None, pos=(100, 100), size=(120, 60), anchor="top-left")
    kwargs.update(overrides)
    return ShapeButton(**kwargs)


def center_of(button):
    return button.rect.center


# ── ShapeButton construction ─────────────────────────────────────────────────


def test_enabled_button_starts_in_the_normal_state():
    button = make_button(enabled=True)
    assert button.enabled is True
    assert button.state is None


def test_disabled_button_starts_in_the_disabled_state():
    button = make_button(enabled=False)
    assert button.enabled is False
    assert button.state == "disabled"


def test_triangle_shape_renders_without_raising():
    make_button(shape="triangle", rotation="LEFT")
    make_button(shape="triangle", rotation="RIGHT")


# ── enable / disable ─────────────────────────────────────────────────────────


def test_set_enabled_false_switches_to_the_disabled_state():
    button = make_button(enabled=True)

    button.set_enabled(False)

    assert button.enabled is False
    assert button.state == "disabled"


def test_set_enabled_same_value_is_a_no_op():
    button = make_button(enabled=True)
    button._is_pressed = True  # would be reset by a real toggle

    button.set_enabled(True)

    assert button._is_pressed is True


# ── is_clicked ───────────────────────────────────────────────────────────────


def test_is_clicked_true_only_when_enabled_and_hit():
    # MouseInteractive.is_clicked tracks press-then-release -- a bare UP
    # with no prior DOWN never registers as a click.
    button = make_button(enabled=True)
    pos = center_of(button)

    button.is_clicked(down_at(pos), pos)
    assert button.is_clicked(up_at(pos), pos) is True


def test_is_clicked_false_when_disabled_even_on_a_hit():
    button = make_button(enabled=False)
    pos = center_of(button)

    button.is_clicked(down_at(pos), pos)

    assert button.is_clicked(up_at(pos), pos) is False


# ── press / release visuals ──────────────────────────────────────────────────


def test_pressing_and_releasing_toggles_the_pressed_flag():
    button = make_button(enabled=True)
    pos = center_of(button)

    button.handle_event(down_at(pos), pos)
    assert button._is_pressed is True

    button.handle_event(up_at(pos), pos)
    assert button._is_pressed is False


def test_pressing_outside_the_button_does_not_press_it():
    button = make_button(enabled=True)

    button.handle_event(down_at((-999, -999)), (-999, -999))

    assert button._is_pressed is False


def test_disabled_button_ignores_press_events():
    button = make_button(enabled=False)
    pos = center_of(button)

    button.handle_event(down_at(pos), pos)

    assert button._is_pressed is False


# ── label ────────────────────────────────────────────────────────────────────


def test_set_label_rerenders_with_the_new_text():
    button = make_button(text="")

    button.set_label("Go")

    assert button._text == "Go"
    assert button._active_surface.get_bounding_rect().width > 0


# ── InputObject ──────────────────────────────────────────────────────────────


def make_input(**overrides):
    kwargs = dict(parent=None, pos=(50, 50), size=(200, 40), anchor="top-left")
    kwargs.update(overrides)
    return InputObject(**kwargs)


def test_new_input_starts_empty_and_unfocused():
    field = make_input(placeholder="name")
    assert field.text == ""
    assert field.editing is False


def test_clicking_inside_focuses_the_field():
    field = make_input()
    pos = field.rect.center

    field.handle_event(down_at(pos), pos)

    assert field.editing is True


def test_clicking_outside_unfocuses_the_field():
    field = make_input()
    field.editing = True

    field.handle_event(down_at((-999, -999)), (-999, -999))

    assert field.editing is False


def test_text_input_only_applies_while_editing():
    field = make_input()
    field.editing = True

    field.handle_event(pygame.event.Event(pygame.TEXTINPUT, text="hi"), (0, 0))

    assert field.text == "hi"


def test_text_input_ignored_while_not_editing():
    field = make_input()
    field.editing = False

    field.handle_event(pygame.event.Event(pygame.TEXTINPUT, text="hi"), (0, 0))

    assert field.text == ""


def test_backspace_removes_the_last_character():
    field = make_input()
    field.editing = True
    field.text = "abc"

    field.handle_event(
        pygame.event.Event(pygame.KEYDOWN, key=pygame.K_BACKSPACE, mod=0), (0, 0)
    )

    assert field.text == "ab"


def test_enter_commits_and_stops_editing():
    field = make_input()
    field.editing = True
    field.text = "abc"

    field.handle_event(
        pygame.event.Event(pygame.KEYDOWN, key=pygame.K_RETURN, mod=0), (0, 0)
    )

    assert field.editing is False
    assert field.text == "abc"  # unchanged -- Enter commits, doesn't clear


def test_set_text_overwrites_the_current_contents():
    field = make_input()

    field.set_text("preset")

    assert field.text == "preset"


# ── panel-loader factories ───────────────────────────────────────────────────


def test_ellipse_button_factory_reads_cfg_fields():
    factory = make_ellipse_button_factory()
    cfg = {"position": (10, 10), "size": (100, 50), "text": "Play", "is_active": False}

    button = factory(cfg, None)

    assert isinstance(button, ShapeButton)
    assert button._shape == "ellipse"
    assert button.enabled is False
    assert button._text == "Play"


def test_triangle_button_factory_reads_rotation():
    factory = make_triangle_button_factory()
    cfg = {"position": (10, 10), "size": (40, 40), "rotation": "LEFT"}

    button = factory(cfg, None)

    assert button._shape == "triangle"
    assert button._rotation == "LEFT"


def test_input_factory_reads_placeholder():
    factory = make_input_factory()
    cfg = {"position": (10, 10), "size": (200, 40), "placeholder": "Room code"}

    field = factory(cfg, None)

    assert isinstance(field, InputObject)
    assert field.placeholder == "Room code"


def test_text_factory_reads_text_and_color():
    factory = make_text_factory()
    cfg = {"position": (10, 10), "text": "Hello", "color": [1, 2, 3]}

    text_obj = factory(cfg, None)

    assert text_obj.text == "Hello"


# ── key repeat is the lobby's; clipboard and spacing are the field's ─────────


def key_down(key, mod=0):
    return pygame.event.Event(pygame.KEYDOWN, key=key, mod=mod)


class FakeClipboard:
    def __init__(self, text=""):
        self.text = text
        self.puts = []

    def install(self, monkeypatch):
        monkeypatch.setattr(pygame.scrap, "get_init", lambda: True)
        monkeypatch.setattr(pygame.scrap, "get_text", lambda: self.text)
        monkeypatch.setattr(pygame.scrap, "put_text", self.puts.append)


@pytest.mark.parametrize("mod", [pygame.KMOD_CTRL, pygame.KMOD_META])
def test_ctrl_or_cmd_v_pastes_the_clipboard_on_one_line(monkeypatch, mod):
    FakeClipboard("stalling.tun.ply.gg\r\n").install(monkeypatch)
    field = make_input()
    field.editing = True
    field.text = "ip: "

    field.handle_event(key_down(pygame.K_v, mod), (0, 0))

    assert field.text == "ip: stalling.tun.ply.gg"


def test_the_v_of_ctrl_v_is_not_typed_but_later_letters_are(monkeypatch):
    FakeClipboard("abc").install(monkeypatch)
    field = make_input()
    field.editing = True

    field.handle_event(key_down(pygame.K_v, pygame.KMOD_CTRL), (0, 0))
    field.handle_event(pygame.event.Event(pygame.TEXTINPUT, text="v"), (0, 0))
    assert field.text == "abc"

    field.handle_event(pygame.event.Event(pygame.KEYUP, key=pygame.K_v), (0, 0))
    field.handle_event(pygame.event.Event(pygame.TEXTINPUT, text="v"), (0, 0))
    assert field.text == "abcv"


def test_ctrl_c_copies_the_whole_field_and_keeps_it(monkeypatch):
    clipboard = FakeClipboard()
    clipboard.install(monkeypatch)
    field = make_input()
    field.editing = True
    field.text = "127.0.0.1"

    field.handle_event(key_down(pygame.K_c, pygame.KMOD_CTRL), (0, 0))

    assert clipboard.puts == ["127.0.0.1"]
    assert field.text == "127.0.0.1"


def test_ctrl_x_cuts_the_whole_field(monkeypatch):
    clipboard = FakeClipboard()
    clipboard.install(monkeypatch)
    field = make_input()
    field.editing = True
    field.text = "5050"

    field.handle_event(key_down(pygame.K_x, pygame.KMOD_CTRL), (0, 0))

    assert clipboard.puts == ["5050"]
    assert field.text == ""


def test_a_missing_clipboard_never_crashes_the_field(monkeypatch):
    def broken(*_args):
        raise pygame.error("no clipboard")

    monkeypatch.setattr(pygame.scrap, "get_init", lambda: True)
    monkeypatch.setattr(pygame.scrap, "get_text", broken)
    monkeypatch.setattr(pygame.scrap, "put_text", broken)
    field = make_input()
    field.editing = True
    field.text = "keep"

    field.handle_event(key_down(pygame.K_v, pygame.KMOD_CTRL), (0, 0))
    field.handle_event(key_down(pygame.K_c, pygame.KMOD_CTRL), (0, 0))

    assert field.text == "keep"


def test_a_plain_v_key_is_not_a_shortcut(monkeypatch):
    FakeClipboard("pasted").install(monkeypatch)
    field = make_input()
    field.editing = True

    field.handle_event(key_down(pygame.K_v), (0, 0))
    field.handle_event(pygame.event.Event(pygame.TEXTINPUT, text="v"), (0, 0))

    assert field.text == "v"


def test_render_text_keeps_the_size_of_the_plain_font():
    plain = pygame.font.Font(None, 32).size("stalling-inspiring.tun.ply.gg")

    surface = render_text("stalling-inspiring.tun.ply.gg", 32, (255, 255, 255))

    # Same line height; the width differs by the spacing the hinted font lost.
    assert abs(surface.get_height() - plain[1]) <= 1
    assert abs(surface.get_width() - plain[0]) <= plain[0] * 0.1


def test_typing_and_pasting_stop_at_the_max_length(monkeypatch):
    FakeClipboard("x" * 10_000_000).install(monkeypatch)
    field = make_input(max_length=5)
    field.editing = True

    field.handle_event(pygame.event.Event(pygame.TEXTINPUT, text="abc"), (0, 0))
    field.handle_event(pygame.event.Event(pygame.TEXTINPUT, text="defg"), (0, 0))
    assert field.text == "abcde"

    field.text = "ab"
    field.handle_event(key_down(pygame.K_v, pygame.KMOD_CTRL), (0, 0))
    assert field.text == "abxxx"


def test_a_huge_paste_into_a_default_field_stays_small(monkeypatch):
    FakeClipboard("y" * 10_000_000).install(monkeypatch)
    field = make_input()
    field.editing = True

    field.handle_event(key_down(pygame.K_v, pygame.KMOD_CTRL), (0, 0))

    assert len(field.text) == DEFAULT_MAX_LENGTH
    field.set_text("z" * 1000)
    assert len(field.text) == DEFAULT_MAX_LENGTH


def test_input_factory_reads_max_length():
    field = make_input_factory()(
        {"position": [0, 0], "size": [100, 30], "max_length": 5}, None
    )
    assert field.max_length == 5


def test_render_text_of_nothing_does_not_crash():
    assert render_text("", 32, (255, 255, 255)).get_width() == 0
