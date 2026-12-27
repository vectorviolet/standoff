"""What goes to the session log (pygamine's `logs`), and the LOGS button.

The tests that need the real `logs.setup()` run it in a process of their own: it can't
be undone through pygamine's public API."""

import logging
import os
import runpy
import subprocess
import sys
from pathlib import Path
from types import SimpleNamespace

import pytest
from pygamine import game_version
from pygamine.app import logs
from test_game_app import FakeBaseClient, FakeGameplay, make_game
from test_game_server import _host_in_room, make_server

from app.lobby_scene import LobbyScene
from net.commands import Command
from util.session_log import start_session_log

ROOT = Path(__file__).resolve().parent.parent


@pytest.fixture(autouse=True)
def info_logging(caplog):
    caplog.set_level(logging.INFO)


# ── setup ────────────────────────────────────────────────────────────────────


@pytest.mark.parametrize(
    "android, version", [(False, game_version()), (True, "unknown version")]
)
def test_the_session_log_gets_the_version_labels_text(monkeypatch, android, version):
    calls = []
    monkeypatch.setattr(logs, "setup", lambda *args: calls.append(args))
    monkeypatch.setattr("util.session_log.is_android", lambda: android)

    start_session_log()

    assert calls == [("standoff", version)]


@pytest.mark.parametrize(
    "entry, game",
    [
        ("__main__.py", "standoff"),
        ("main.py", "standoff"),
        ("server.py", "standoff-server"),
    ],
)
def test_each_entry_point_sets_the_log_up_before_running_guarded(
    monkeypatch, entry, game
):
    calls = []
    monkeypatch.setattr(logs, "setup", lambda name, _version: calls.append(name))
    monkeypatch.setattr(logs, "run_guarded", lambda main: calls.append("run"))
    monkeypatch.setattr(sys, "path", list(sys.path))
    monkeypatch.chdir(ROOT)

    runpy.run_path(str(ROOT / entry), run_name="__main__")

    assert calls == [game, "run"]


def test_a_failing_message_handler_and_a_crash_land_in_the_file(tmp_path):
    script = """
import logging
from pygamine.app import logs
from util.session_log import start_session_log

start_session_log()

def main():
    try:
        raise ValueError("handled one")
    except ValueError:
        logging.exception("Handling a network message failed")
    raise RuntimeError("crashed one")

logs.run_guarded(main)
"""
    paths = [ROOT / "src", ROOT / "src" / "pygamine"]
    env = dict(
        os.environ,
        PYTHONPATH=os.pathsep.join(map(str, paths)),
        SDL_VIDEODRIVER="dummy",  # no message box to wait on
    )
    result = subprocess.run(
        [sys.executable, "-c", script],
        cwd=tmp_path,
        env=env,
        capture_output=True,
        timeout=60,
    )

    assert result.returncode == 1
    [file] = (tmp_path / "logs").glob("*.log")
    text = file.read_text(encoding="utf-8")
    assert f"standoff {game_version()}" in text
    assert "Handling a network message failed" in text
    assert "ValueError: handled one" in text
    assert "RuntimeError: crashed one" in text


# ── what the game logs ───────────────────────────────────────────────────────


def test_debug_log_also_writes_to_the_log(caplog):
    game = make_game()

    game.debug_log("[SAVE] disk full")

    assert game._debug_text == "[SAVE] disk full"
    assert caplog.messages == ["[SAVE] disk full"]


def test_a_replaced_clients_connect_failure_is_still_logged_with_its_address(
    monkeypatch, caplog
):
    monkeypatch.setattr("app.game.BaseClient", FakeBaseClient)
    monkeypatch.setattr(
        "app.game.threading.Thread", lambda **kw: SimpleNamespace(start=lambda: None)
    )
    game = make_game()
    game._connect(("10.0.0.7", 5050))
    old = game.client
    game._connect(("10.0.0.8", 5050))

    old.on_status("[CLIENT] connect failed: timed out")

    assert caplog.messages == [
        "[CLIENT] connect failed: timed out (server 10.0.0.7:5050)"
    ]


def test_losing_and_leaving_a_server_are_logged_with_its_address(caplog):
    game = make_game()
    game._server_address = ("10.0.0.7", 5050)
    game._on_server_lost()
    game.stop_hosting = lambda: None
    game.disconnect_from_server()

    assert caplog.messages == [
        "[CLIENT] connection lost (server 10.0.0.7:5050)",
        "Disconnecting from 10.0.0.7:5050",
    ]


def room_update(room_id):
    return SimpleNamespace(room=SimpleNamespace(id=room_id))


def test_joining_and_leaving_a_room_are_logged_once(caplog):
    game = make_game()

    game._on_update_room(room_update(4))
    game._on_update_room(room_update(4))  # someone else got ready
    game.request_leave_room()
    game._on_update_room(room_update(4))  # sent before the server saw us leave
    game._on_leave_room(None)
    game._on_update_room(room_update(4))  # back again

    assert caplog.messages == ["Joined room 4", "Leaving room 4", "Joined room 4"]
    assert (Command.LEAVE_ROOM, None) in game.client.sent


def test_a_match_start_and_the_wave_it_was_left_at_are_logged(monkeypatch, caplog):
    monkeypatch.setattr("app.game.GameplayScene", lambda _game: FakeGameplay())
    game = make_game()

    game.start()
    game.leave_match(to_lobby=False)

    assert caplog.messages == ["Match started (-)", "Left the match at wave 3"]


# ── the LOGS button ──────────────────────────────────────────────────────────


def settings_page(assets, monkeypatch, can_open):
    monkeypatch.setattr(logs, "can_open_logs_folder", lambda: can_open)
    scene = object.__new__(LobbyScene)
    scene.game = SimpleNamespace(size=(1920, 1080), assets=assets, best_wave=0)
    scene._recompute_ui_scale()
    scene._load_panels()
    return scene.panel_manager["settings_menu"]


def test_the_settings_page_has_a_logs_button_above_back(assets, monkeypatch):
    panel = settings_page(assets, monkeypatch, can_open=True)

    assert panel["logs"].visible
    assert panel["reset"].rect.bottom < panel["logs"].rect.top
    assert panel["logs"].rect.bottom < panel["back"].rect.top
    assert panel["back"].rect.bottom <= panel["panel_bg"].rect.bottom


def test_without_a_logs_folder_back_takes_the_buttons_place(assets, monkeypatch):
    shown = settings_page(assets, monkeypatch, can_open=True)
    place = shown["logs"].rect.y

    panel = settings_page(assets, monkeypatch, can_open=False)

    assert not panel["logs"].visible and not panel["logs"].active
    assert panel["back"].rect.y == place


# ── the server's lines ───────────────────────────────────────────────────────


def test_the_server_reports_a_matchs_start_and_end(monkeypatch):
    lines = []
    gs = make_server()
    gs._log = lines.append
    host = _host_in_room(gs)
    monkeypatch.setattr(gs, "handle_room", lambda room: None)

    gs._on_message(host, {"command": Command.START_GAME})
    room = gs.room_list[1]
    room.survived_ms = 61_000
    gs._end_match(room)

    assert "Room 1: match started with 1 players." in lines
    assert "Room 1: the base was destroyed after 61 s, at wave 0." in lines


def test_starting_and_stopping_to_host_are_logged(monkeypatch, caplog):
    class RunningServer:
        def __init__(self, on_status):
            self.is_running = True

        def serve(self, address):
            pass

        def close(self):
            pass

    monkeypatch.setattr("app.game.GameServer", RunningServer)
    game = make_game()
    game.connect_to_server = lambda ip, port: None

    assert game.host_server(port=5050)
    game.stop_hosting()

    assert caplog.messages == ["Hosting started on port 5050", "Hosting stopped"]
