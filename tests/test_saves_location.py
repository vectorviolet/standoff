"""Where the settings live: the user data folder in a packaged build, the cwd-relative
`saves/` from source; and the menus' version label."""

import sys
from pathlib import Path
from types import SimpleNamespace

import pygame
import pytest

import pygamine
from app.game import Game
from pygamine import user_data_dir
from pygamine.assets.version import game_version


@pytest.fixture
def quiet_game(monkeypatch):
    monkeypatch.setattr(pygamine.Application, "run", lambda self: None)


def test_packaged_game_stores_settings_in_the_user_data_folder(monkeypatch, tmp_path):
    for variable in ("APPDATA", "XDG_DATA_HOME"):
        monkeypatch.setenv(variable, str(tmp_path / "appdata"))
    for variable in ("HOME", "USERPROFILE"):
        monkeypatch.setenv(variable, str(tmp_path / "home"))
    monkeypatch.setattr(sys, "_MEIPASS", str(Path.cwd()), raising=False)

    store = Game._make_store("settings")

    expected = user_data_dir("standoff") / "saves"
    assert expected.parts[-3:] == ("VectorViolet", "standoff", "saves")
    assert store.directory == expected
    assert tmp_path in expected.parents  # never the real user folder in tests
    store.save({"sfx_volume": 0.5})
    assert (expected / "settings.json").exists()


def test_source_game_keeps_the_default_folder(monkeypatch, tmp_path):
    monkeypatch.delattr(sys, "_MEIPASS", raising=False)

    store = Game._make_store("settings")

    assert store.directory == tmp_path / "saves"  # conftest moved SaveStore's default


def test_menu_shows_the_dev_version_and_gameplay_does_not(quiet_game):
    pygame.display.set_mode((1280, 720))
    game = Game()

    assert game.version_label.enabled
    assert game.version_label.text == game_version()
    assert game.version_label.text.endswith("-dev")  # from source

    def frame() -> bytes:
        game.window.fill("black")
        game.draw()
        return pygame.image.tobytes(game.window, "RGB")

    game.version_label.enabled = True
    on = frame()
    game.version_label.enabled = False
    off = frame()
    assert on != off  # the menu draws it

    game.gameplay = SimpleNamespace(draw=lambda: game.window.fill("black"))  # type: ignore[assignment]
    game.active_scene = game.gameplay  # type: ignore[assignment]
    assert game.is_game_started
    game.version_label.enabled = True
    on_board = frame()
    game.version_label.enabled = False
    assert frame() == on_board  # never over the board


@pytest.mark.parametrize("size", [(1280, 720), (1920, 1080)])
def test_the_label_covers_no_menu_button(quiet_game, size):
    pygame.display.set_mode(size)
    game = Game()
    game.set_windowed()
    game.set_resolution(size)
    label = game.version_label.rect(game.window)
    for panel in game.lobby.panel_manager.keys():
        for name, obj in game.lobby.panel_manager[panel].items():
            if hasattr(obj, "rect") and getattr(obj, "active", True):
                assert not label.colliderect(obj.rect), (panel, name, size)


def test_android_hides_the_label_because_the_apk_has_no_pyproject(
    quiet_game, monkeypatch
):
    # game_version() reads pyproject.toml, which the APK doesn't bundle: showing the label
    # there would crash the first menu frame.
    monkeypatch.setenv("ANDROID_ARGUMENT", "1")
    monkeypatch.setattr(
        "pygamine.assets.version.project_file", lambda: Path("missing.toml")
    )
    pygame.display.set_mode((1280, 720))
    game = Game()

    assert not game.version_label.enabled
    game.draw()  # no version read, no crash
