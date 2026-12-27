"""Game (app/game.py) -- constructing a real Game() needs the full asset/
audio/client/threading stack for no benefit here (same reasoning as every
other project's app-level test suite this session). These build a bare Game
instance via object.__new__(Game), which skips __init__ entirely, then
attach only what the method under test touches.
"""

import queue
from types import SimpleNamespace

import pygame
import pytest

from app.game import Game
from net.commands import Command
from pygamine import Application
from util.constants import Mode


class Spy:
    def __init__(self):
        self.calls = []

    def __call__(self, *args, **kwargs):
        self.calls.append((args, kwargs))


class FakeClient:
    def __init__(self, is_connected=True):
        self.is_connected = is_connected
        self.sent = []
        self.disconnect_calls = 0

    def send(self, command, value=None):
        self.sent.append((command, value))

    def disconnect(self):
        self.disconnect_calls += 1
        self.is_connected = False


class FakeLobby:
    def __init__(self):
        self.calls = []
        self.panel_manager = SimpleNamespace(current_panel="main_menu")

    def on_exit(self):
        self.calls.append(("on_exit",))

    def open_panel(self, tab):
        self.calls.append(("open_panel", tab))
        self.panel_manager.current_panel = tab

    def update_player_count(self, value):
        self.calls.append(("update_player_count", value))

    def show_room_list(self, value):
        self.calls.append(("show_room_list", value))

    def update_room(self):
        self.calls.append(("update_room",))

    def reflow(self):
        self.calls.append(("reflow",))

    def update(self):
        self.calls.append(("update",))

    def handle_back(self):
        self.calls.append(("handle_back",))


class FakePlayer:
    def __init__(self):
        self.shoot_calls = 0

    def shoot(self):
        self.shoot_calls += 1


class FakeGameplay:
    def __init__(self):
        self.calls = []
        self._player = FakePlayer()
        self.wave = 3
        self.panels = SimpleNamespace(current_panel="pause")
        self.shop_open = False
        self.build = SimpleNamespace(active=False)

    def update_player_position(self, *a):
        self.calls.append(("update_player_position", a))

    def update_player_angle(self, *a):
        self.calls.append(("update_player_angle", a))

    def set_player_alive(self, *a):
        self.calls.append(("set_player_alive", a))

    def spawn_mob(self, value):
        self.calls.append(("spawn_mob", value))

    def update_mobs(self, value):
        self.calls.append(("update_mobs", value))

    def kill_mob(self, value):
        self.calls.append(("kill_mob", value))

    def remove_player(self, value):
        self.calls.append(("remove_player", value))

    def draw_debug_borders(self):
        self.calls.append(("draw_debug_borders",))

    def update(self):
        self.calls.append(("update",))

    @staticmethod
    def debug_lines():
        return ["scene line"]

    def debug_panel_manager(self):
        return self.panels

    @property
    def players(self):
        return SimpleNamespace(
            get_player_with_id=lambda pid: self._player if pid == 1 else None
        )


class FakeBaseClient:
    """Stands in for BaseClient in `_connect`: keeps the callbacks the game gave it."""

    def __init__(self, on_message, on_disconnect=None, on_status=None, protocol=None):
        self.on_message = on_message
        self.on_disconnect = on_disconnect
        self.on_status = on_status
        self.is_connected = True
        self.sent = []
        self.addresses = []

    def connect(self, address):
        self.addresses.append(address)
        return True

    def send(self, command, value=None):
        self.sent.append((command, value))

    def disconnect(self):
        self.is_connected = False


ROOM = {"id": 1, "map_name": "level2", "players": 1, "size": 2, "started": False}


def make_game(**overrides):
    game = object.__new__(Game)
    game.client = FakeClient()
    game.lobby = FakeLobby()
    game.gameplay = None
    game.active_scene = game.lobby
    game.mode = None
    game.player_info = None
    game.server = None
    game.display = SimpleNamespace(window=object())
    game.version_label = SimpleNamespace(draw=Spy())
    game._debug_text = ""
    game._network_events = queue.SimpleQueue()
    game._leave_room_pending = False
    game._listening = game.client
    game._server_address = ("127.0.0.1", 5050)
    game._room_id = None
    game.notice = SimpleNamespace(show=Spy())
    game._is_in_debug_mode = False
    game._message_handlers = {
        Command.SET_PLAYER_COUNT: lambda v: game.lobby.update_player_count(v),
        Command.LIST_ROOMS: game._on_list_rooms,
        Command.UPDATE_ROOM: game._on_update_room,
        Command.LEAVE_ROOM: game._on_leave_room,
        Command.START_GAME: game._on_start_game,
        Command.UPDATE_PLAYER: game._on_update_player,
        Command.SHOOT: game._on_shoot,
        Command.SPAWN: game._on_spawn,
        Command.UPDATE_MOBS: game._on_update_mobs,
        Command.KILL_MOB: game._on_kill_mob,
        Command.DISCONNECT: game._on_disconnect_message,
    }
    for key, value in overrides.items():
        setattr(game, key, value)
    return game


# ── properties ───────────────────────────────────────────────────────────────


def test_is_game_started_true_only_when_the_gameplay_scene_is_active():
    game = make_game()
    assert game.is_game_started is False

    gameplay = FakeGameplay()
    game.gameplay = gameplay
    game.active_scene = gameplay
    assert game.is_game_started is True

    game.active_scene = (
        game.lobby
    )  # gameplay exists but isn't active (e.g. mid-teardown)
    assert game.is_game_started is False


# ── settings ─────────────────────────────────────────────────────────────────


def test_save_settings_merges_window_and_audio_settings():
    game = make_game()
    game.window_settings = lambda: {"window_mode": "windowed"}
    game.audio = SimpleNamespace(sfx_volume=lambda: 0.4, music_volume=lambda: 0.6)
    game.settings_store = SimpleNamespace(save=Spy())

    game._save_settings()

    (saved,), _ = game.settings_store.save.calls[0]
    assert saved == {"window_mode": "windowed", "sfx_volume": 0.4, "music_volume": 0.6}


def test_reset_settings_restores_defaults_and_saves():
    game = make_game()
    game.reset_window_settings = Spy()
    game.audio = SimpleNamespace(set_sfx_volume=Spy(), set_music_volume=Spy())
    game._save_settings = Spy()

    game._reset_settings()

    assert len(game.reset_window_settings.calls) == 1
    assert game.audio.set_sfx_volume.calls == [((1.0,), {})]
    assert game.audio.set_music_volume.calls == [((1.0,), {})]
    assert len(game._save_settings.calls) == 1


def test_debug_log_stores_the_latest_message():
    game = make_game()

    game.debug_log("hello")

    assert game._debug_text == "hello"


# ── connection lifecycle ─────────────────────────────────────────────────────


def test_connect_to_server_disconnects_the_old_client_first():
    game = make_game()
    old_client = game.client
    game._connect = Spy()

    game.connect_to_server("1.2.3.4", 9999)

    assert old_client.disconnect_calls == 1
    assert game._connect.calls == [((("1.2.3.4", 9999),), {})]


def test_connect_to_server_with_no_existing_client_does_not_raise():
    game = make_game()
    del game.client
    game._connect = Spy()

    game.connect_to_server("1.2.3.4", 9999)

    assert len(game._connect.calls) == 1


def test_stop_hosting_closes_and_clears_the_server():
    game = make_game()
    server = SimpleNamespace(close=Spy())
    game.server = server

    game.stop_hosting()

    assert len(server.close.calls) == 1
    assert game.server is None


def test_stop_hosting_with_no_server_is_a_no_op():
    game = make_game(server=None)
    game.stop_hosting()  # must not raise
    assert game.server is None


def test_host_server_is_idempotent_while_already_running():
    game = make_game()
    running_server = SimpleNamespace(is_running=True)
    game.server = running_server

    result = game.host_server(port=12345)

    assert result is True
    assert game.server is running_server  # untouched, no new server spun up


def test_disconnect_from_server_notifies_and_tears_down(monkeypatch):
    game = make_game()
    game.client.is_connected = True
    game.stop_hosting = Spy()

    game.disconnect_from_server()

    assert (Command.DISCONNECT, None) in game.client.sent
    assert game.client.disconnect_calls == 1
    assert len(game.stop_hosting.calls) == 1


def test_cancel_connect_drops_only_the_client_and_keeps_the_server():
    game = make_game()
    game.client.is_connected = False
    running = SimpleNamespace(close=Spy())
    game.server = running
    game._listening = game.client

    game.cancel_connect()

    assert game.client.disconnect_calls == 1
    assert game._listening is None  # a late success is dropped by _dial
    assert game.server is running and running.close.calls == []


def test_disconnect_from_server_skips_the_message_when_not_connected():
    game = make_game()
    game.client.is_connected = False
    game.stop_hosting = Spy()

    game.disconnect_from_server()

    assert game.client.sent == []
    assert game.client.disconnect_calls == 1


# ── server-lost handling ─────────────────────────────────────────────────────


def test_on_server_lost_leaves_the_match_when_mid_game():
    game = make_game()
    gameplay = FakeGameplay()
    game.gameplay = gameplay
    game.active_scene = gameplay
    game.leave_match = Spy()

    game._on_server_lost()

    assert game.leave_match.calls == [((), {"to_lobby": True})]


def test_on_server_lost_does_nothing_from_the_lobby():
    game = make_game()
    game.leave_match = Spy()

    game._on_server_lost()

    assert game.leave_match.calls == []


# ── leave_match ──────────────────────────────────────────────────────────────


def test_leave_match_offline_goes_straight_to_the_main_menu():
    game = make_game(mode=Mode.OFFLINE)
    gameplay = FakeGameplay()
    game.gameplay, game.active_scene = gameplay, gameplay

    game.leave_match(to_lobby=True)

    assert game.gameplay is None
    assert game.active_scene is game.lobby
    assert ("open_panel", "main_menu") in game.lobby.calls


def test_leave_match_online_to_lobby_sends_leave_room_and_opens_server_lobby():
    game = make_game(mode=Mode.ONLINE)
    game.client.is_connected = True
    gameplay = FakeGameplay()
    game.gameplay, game.active_scene = gameplay, gameplay

    game.leave_match(to_lobby=True)

    assert (Command.LEAVE_ROOM, None) in game.client.sent
    assert ("open_panel", "server_lobby_menu") in game.lobby.calls
    assert ("open_panel", "main_menu") not in game.lobby.calls


def test_leave_match_online_not_to_lobby_goes_to_the_main_menu():
    game = make_game(mode=Mode.ONLINE)
    game.client.is_connected = True
    gameplay = FakeGameplay()
    game.gameplay, game.active_scene = gameplay, gameplay

    game.leave_match(to_lobby=False)

    assert ("open_panel", "main_menu") in game.lobby.calls


def test_leave_match_online_but_disconnected_goes_to_the_main_menu():
    game = make_game(mode=Mode.ONLINE)
    game.client.is_connected = False
    gameplay = FakeGameplay()
    game.gameplay, game.active_scene = gameplay, gameplay

    game.leave_match(to_lobby=True)

    assert game.client.sent == []
    assert ("open_panel", "main_menu") in game.lobby.calls


# ── start ────────────────────────────────────────────────────────────────────


def test_start_builds_and_activates_a_gameplay_scene(monkeypatch):
    game = make_game()
    fake_scene = FakeGameplay()
    monkeypatch.setattr("app.game.GameplayScene", lambda g: fake_scene)

    game.start()

    assert game.gameplay is fake_scene
    assert game.active_scene is fake_scene
    assert ("on_exit",) in game.lobby.calls  # the lobby lets go of key repeat


# ── message dispatch ─────────────────────────────────────────────────────────


def test_get_data_ignores_falsy_payloads():
    game = make_game()
    game.get_data(None)
    game.get_data({})
    assert game.lobby.calls == []


def test_get_data_dispatches_to_the_matching_handler():
    game = make_game()

    game.get_data({"command": Command.LIST_ROOMS, "value": [ROOM]})

    assert ("show_room_list", [ROOM]) in game.lobby.calls


def test_get_data_unknown_command_is_ignored():
    game = make_game()
    game.get_data({"command": "!NOT_A_REAL_COMMAND", "value": 1})  # must not raise


def test_on_list_rooms_defaults_to_an_empty_list():
    game = make_game()
    game._on_list_rooms(None)
    assert ("show_room_list", []) in game.lobby.calls


def test_on_update_room_stores_player_info_and_refreshes():
    game = make_game()
    info = SimpleNamespace(room=None)

    game._on_update_room(info)

    assert game.player_info is info
    assert ("update_room",) in game.lobby.calls


def test_on_update_room_ignores_a_falsy_value():
    game = make_game()
    game.player_info = "existing"

    game._on_update_room(None)

    assert game.player_info == "existing"
    assert game.lobby.calls == []


def in_room(game):
    game.player_info = SimpleNamespace(id=1, room=object())


def test_on_start_game_calls_start(monkeypatch):
    game = make_game()
    in_room(game)
    game.start = Spy()

    game._on_start_game(None)

    assert len(game.start.calls) == 1


def test_on_leave_room_reopens_the_hub_only_from_room_menu():
    game = make_game()
    game.lobby.panel_manager.current_panel = "room_menu"

    game._on_leave_room(None)

    assert ("open_panel", "server_lobby_menu") in game.lobby.calls


def test_on_leave_room_does_nothing_when_already_navigated_elsewhere():
    game = make_game()
    game.lobby.panel_manager.current_panel = "main_menu"

    game._on_leave_room(None)

    assert game.lobby.calls == []


def test_on_update_player_forwards_position_angle_and_alive(monkeypatch):
    game = make_game()
    gameplay = FakeGameplay()
    game.gameplay = gameplay

    game._on_update_player([1, (10, 20), 45, False])

    assert ("update_player_position", (1, (10, 20))) in gameplay.calls
    assert ("update_player_angle", (1, 45)) in gameplay.calls
    assert ("set_player_alive", (1, False)) in gameplay.calls


def test_on_update_player_defaults_alive_true_when_omitted():
    game = make_game()
    gameplay = FakeGameplay()
    game.gameplay = gameplay

    game._on_update_player([1, (10, 20), 45])

    assert ("set_player_alive", (1, True)) in gameplay.calls


def test_on_update_player_is_a_no_op_outside_a_match():
    game = make_game()
    game.gameplay = None
    game._on_update_player([1, (10, 20), 45])  # must not raise


def test_on_shoot_calls_shoot_on_the_matching_player():
    game = make_game()
    gameplay = FakeGameplay()
    game.gameplay = gameplay

    game._on_shoot(1)

    assert gameplay._player.shoot_calls == 1


def test_on_shoot_ignores_an_unknown_player_id():
    game = make_game()
    gameplay = FakeGameplay()
    game.gameplay = gameplay

    game._on_shoot(999)  # must not raise

    assert gameplay._player.shoot_calls == 0


def test_on_spawn_update_mobs_kill_mob_forward_when_in_a_match():
    game = make_game()
    gameplay = FakeGameplay()
    game.gameplay = gameplay

    game._on_spawn("mob1")
    game._on_update_mobs(["mob1", "mob2"])
    game._on_kill_mob("mob1")

    assert ("spawn_mob", "mob1") in gameplay.calls
    assert ("update_mobs", ["mob1", "mob2"]) in gameplay.calls
    assert ("kill_mob", "mob1") in gameplay.calls


def test_on_spawn_update_mobs_kill_mob_are_no_ops_outside_a_match():
    game = make_game()
    game.gameplay = None
    game._on_spawn("mob1")
    game._on_update_mobs([])
    game._on_kill_mob("mob1")  # none of these should raise


def test_on_disconnect_message_for_us_disconnects_and_exits():
    game = make_game()
    game.player_info = SimpleNamespace(id=7)
    game.exit = Spy()

    game._on_disconnect_message(7)

    assert game.client.disconnect_calls == 1
    assert len(game.exit.calls) == 1


def test_on_disconnect_message_for_someone_else_removes_that_player():
    game = make_game()
    game.player_info = SimpleNamespace(id=7)
    gameplay = FakeGameplay()
    game.gameplay = gameplay

    game._on_disconnect_message(99)

    assert ("remove_player", 99) in gameplay.calls
    assert game.client.disconnect_calls == 0


# ── canvas resize / core events ──────────────────────────────────────────────


def test_on_canvas_resized_before_lobby_exists_is_a_no_op():
    game = object.__new__(Game)  # deliberately no `lobby` attribute yet

    game.on_canvas_resized((800, 600))  # must not raise


def test_on_canvas_resized_reflows_the_lobby():
    game = make_game()
    game._sync_version_label = Spy()

    game.on_canvas_resized((800, 600))

    assert ("reflow",) in game.lobby.calls
    assert len(game._sync_version_label.calls) == 1


@pytest.mark.parametrize(
    "event",
    [
        pygame.event.Event(pygame.QUIT),
        pygame.event.Event(pygame.KEYDOWN, key=pygame.K_ESCAPE),
    ],
)
def test_core_event_quit_or_escape_triggers_back_navigation(event):
    game = make_game()
    game._handle_back = Spy()

    game._handle_core_event(event)

    assert len(game._handle_back.calls) == 1


def key(code):
    return pygame.event.Event(pygame.KEYDOWN, key=code)


def test_f1_turns_on_the_info_panel_only():
    game = make_game()

    game._handle_core_event(key(pygame.K_F1))

    assert game._is_in_debug_mode is True
    assert game._show_debug_borders is False


def test_f2_turns_on_the_borders_only():
    game = make_game()

    game._handle_core_event(key(pygame.K_F2))

    assert game._show_debug_borders is True
    assert game._is_in_debug_mode is False


def test_f1_and_f2_work_together_and_toggle_off_again():
    game = make_game()

    for code in (pygame.K_F1, pygame.K_F2):
        game._handle_core_event(key(code))
    assert (game._is_in_debug_mode, game._show_debug_borders) == (True, True)

    game._handle_core_event(key(pygame.K_F1))
    assert (game._is_in_debug_mode, game._show_debug_borders) == (False, True)


def test_f11_goes_to_the_engines_window_mode_handler():
    # The engine's handler cycles the mode and shows the mode label.
    game = make_game()
    game._handle_f11 = Spy()

    game._handle_core_event(key(pygame.K_F11))

    assert len(game._handle_f11.calls) == 1


def test_the_menu_panels_are_exposed_to_the_engine_outside_a_match():
    game = make_game()

    assert game.panel_manager is game.lobby.panel_manager


def test_the_scenes_panel_is_exposed_during_a_match():
    game = make_game()
    gameplay = FakeGameplay()
    game.gameplay, game.active_scene = gameplay, gameplay

    assert game.panel_manager is gameplay.panels


def test_no_panel_is_exposed_when_the_match_shows_none():
    game = make_game()
    gameplay = FakeGameplay()
    gameplay.panels = None
    game.gameplay, game.active_scene = gameplay, gameplay

    assert game.panel_manager is None


def test_borders_in_a_match_are_the_gameplay_scenes():
    game = make_game()
    gameplay = FakeGameplay()
    game.gameplay, game.active_scene = gameplay, gameplay

    game.draw_debug_borders()

    assert ("draw_debug_borders",) in gameplay.calls


def test_no_match_borders_in_the_menus():
    game = make_game()
    gameplay = FakeGameplay()
    game.gameplay = gameplay  # a scene exists, but the lobby is active

    game.draw_debug_borders()

    assert gameplay.calls == []


def test_info_lines_in_the_menus_are_standoffs_own():
    game = make_game(mouse=SimpleNamespace(position=(3, 4)), _debug_text="hello")

    assert game.debug_lines() == ["Mode: -", "Mouse: (3, 4)", "Log: hello"]


def test_info_lines_in_a_match_add_the_scenes_counts():
    game = make_game(mouse=SimpleNamespace(position=(3, 4)), mode=Mode.OFFLINE)
    gameplay = FakeGameplay()
    game.gameplay, game.active_scene = gameplay, gameplay

    assert game.debug_lines() == [
        "Mode: OFFLINE",
        "Mouse: (3, 4)",
        "Log: -",
        "scene line",
    ]


def test_handle_back_leaves_the_match_when_started():
    game = make_game()
    gameplay = FakeGameplay()
    game.gameplay, game.active_scene = gameplay, gameplay
    game.leave_match = Spy()

    game._handle_back()

    assert game.leave_match.calls == [((), {"to_lobby": True})]


def test_handle_back_delegates_to_the_lobby_otherwise():
    game = make_game()

    game._handle_back()

    assert ("handle_back",) in game.lobby.calls


# ── loop dispatch ────────────────────────────────────────────────────────────


def test_handle_event_update_draw_dispatch_to_the_active_scene():
    game = make_game()
    scene = SimpleNamespace(handle_event=Spy(), update=Spy(), draw=Spy())
    game.active_scene = scene

    event = pygame.event.Event(pygame.MOUSEMOTION, pos=(0, 0))
    game.handle_event(event)
    game.update()
    game.draw()

    assert scene.handle_event.calls == [((event,), {})]
    assert len(scene.update.calls) == 1
    assert len(scene.draw.calls) == 1
    assert game.version_label.draw.calls == [
        ((game.window,), {})
    ]  # a menu: label drawn


def test_draw_leaves_the_version_label_off_the_board():
    game = make_game()
    game.gameplay = SimpleNamespace(draw=Spy())
    game.active_scene = game.gameplay

    game.draw()

    assert len(game.gameplay.draw.calls) == 1
    assert game.version_label.draw.calls == []


# ── exit ─────────────────────────────────────────────────────────────────────


def test_exit_notifies_the_server_and_tears_everything_down(monkeypatch):
    game = make_game()
    game._save_settings = Spy()
    game.stop_hosting = Spy()
    game.client.is_connected = True
    base_exit = Spy()
    monkeypatch.setattr(Application, "exit", lambda self: base_exit())

    game.exit()

    assert len(game._save_settings.calls) == 1
    assert (Command.DISCONNECT, None) in game.client.sent
    assert game.client.disconnect_calls == 1
    assert len(game.stop_hosting.calls) == 1
    assert len(base_exit.calls) == 1


def test_exit_skips_the_disconnect_message_when_not_connected(monkeypatch):
    game = make_game()
    game._save_settings = Spy()
    game.stop_hosting = Spy()
    game.client.is_connected = False
    monkeypatch.setattr(Application, "exit", lambda self: None)

    game.exit()

    assert game.client.sent == []
    assert game.client.disconnect_calls == 1


# -- network messages are handled on the main loop (#37) ----------------------


class MatchEndsMidHandler(FakeGameplay):
    """What the old code could hit: the main thread leaves the match between a
    handler's `if self.gameplay:` and its next use of `self.gameplay`."""

    def __init__(self, game):
        super().__init__()
        self.game = game

    def update_player_position(self, *args):
        super().update_player_position(*args)
        self.game.leave_match(to_lobby=False)


def connected_game(monkeypatch):
    """A game whose `_connect` built a FakeBaseClient; calling its callbacks
    stands in for the network thread."""
    monkeypatch.setattr("app.game.BaseClient", FakeBaseClient)
    monkeypatch.setattr("app.game.make_protocol", lambda: None)
    game = make_game()
    game._connect(("127.0.0.1", 1))
    return game


def in_match(game, scene):
    game.gameplay, game.active_scene = scene, scene
    game.mode = Mode.OFFLINE


def move(position=(1, 2)):
    return {"command": Command.UPDATE_PLAYER, "value": [1, position, 0, True]}


def test_the_network_thread_only_queues_a_message(monkeypatch):
    game = connected_game(monkeypatch)
    scene = MatchEndsMidHandler(game)
    in_match(game, scene)

    game.client.on_message(move())  # runs on the network thread

    assert scene.calls == []  # nothing ran there
    assert game.gameplay is scene  # and the match is untouched


def test_a_message_that_arrives_after_leaving_the_match_does_nothing(monkeypatch):
    game = connected_game(monkeypatch)
    scene = FakeGameplay()
    in_match(game, scene)
    game.client.on_message(move())

    game.leave_match(to_lobby=False)
    game.update()  # must not raise

    assert scene.calls == []
    assert game.active_scene is game.lobby


def test_the_main_loop_handles_queued_messages_before_the_scene_update(monkeypatch):
    game = connected_game(monkeypatch)
    scene = FakeGameplay()
    in_match(game, scene)
    game.client.on_message(move((1, 1)))
    game.client.on_message(move((2, 2)))
    game.client.on_message(move((3, 3)))

    game.update()

    assert [call for call in scene.calls if call[0] == "update_player_position"] == [
        ("update_player_position", (1, (1, 1))),
        ("update_player_position", (1, (2, 2))),
        ("update_player_position", (1, (3, 3))),
    ]
    assert scene.calls[-1] == ("update",)  # all handled first, in arrival order


def test_messages_and_the_lost_connection_keep_their_order(monkeypatch):
    game = connected_game(monkeypatch)
    scene = FakeGameplay()
    in_match(game, scene)
    game.mode = Mode.ONLINE
    game.client.is_connected = False
    game.client.on_message(move())
    game.client.on_disconnect()

    game.update()

    assert ("update_player_position", (1, (1, 2))) in scene.calls  # before the loss
    assert game.gameplay is None  # the match ended on this frame, not on the thread
    assert ("open_panel", "main_menu") in game.lobby.calls


def test_a_lost_connection_waits_for_the_main_loop(monkeypatch):
    game = connected_game(monkeypatch)
    scene = FakeGameplay()
    in_match(game, scene)
    game.mode = Mode.ONLINE
    game.client.is_connected = False

    game.client.on_disconnect()

    assert game.gameplay is scene  # still in the match until the next frame
    game.update()
    assert game.gameplay is None
    assert ("open_panel", "main_menu") in game.lobby.calls


def test_items_of_a_replaced_client_are_dropped(monkeypatch):
    game = connected_game(monkeypatch)
    old_client = game.client
    game._connect(("127.0.0.1", 2))  # the SERVER menu points us elsewhere
    scene = FakeGameplay()
    in_match(game, scene)
    game.mode = Mode.ONLINE

    old_client.on_message(move())
    old_client.on_disconnect()
    old_client.on_status("old status")
    game.update()

    assert scene.calls == [("update",)]  # only the scene's own update ran
    assert game.gameplay is scene
    assert game._debug_text != "old status"


def test_the_client_status_reaches_the_log_on_the_main_loop(monkeypatch):
    game = connected_game(monkeypatch)

    game.client.on_status("[CLIENT] connected")
    assert game._debug_text == ""
    game.update()

    assert game._debug_text == "[CLIENT] connected"


def test_only_what_is_queued_at_the_frame_start_is_handled(monkeypatch):
    game = connected_game(monkeypatch)
    scene = FakeGameplay()
    in_match(game, scene)
    handled = []

    def feed(_value):  # a message whose handler makes the network thread add more
        handled.append("feed")
        game.client.on_message({"command": "!FEED"})

    game._message_handlers["!FEED"] = feed
    game.client.on_message({"command": "!FEED"})

    game.update()
    assert handled == ["feed"]  # the one queued at the start, not the one it added
    game.update()
    assert handled == ["feed", "feed"]


def test_a_burst_of_stale_positions_is_all_handled_in_order(monkeypatch):
    game = connected_game(monkeypatch)
    scene = FakeGameplay()
    in_match(game, scene)
    for i in range(5000):
        game.client.on_message(move((i, i)))

    game.update()

    positions = [c[1][1] for c in scene.calls if c[0] == "update_player_position"]
    assert positions == [(i, i) for i in range(5000)]


def test_the_menus_get_their_messages_too(monkeypatch):
    game = connected_game(monkeypatch)

    game.client.on_message({"command": Command.LIST_ROOMS, "value": [ROOM]})
    assert game.lobby.calls == []
    game.update()

    assert ("show_room_list", [ROOM]) in game.lobby.calls


def test_a_message_that_raises_does_not_drop_the_rest(monkeypatch):
    game = connected_game(monkeypatch)
    scene = FakeGameplay()
    in_match(game, scene)

    def boom(_value):
        raise ValueError("bad payload")

    game._message_handlers["!BOOM"] = boom
    game.client.on_message({"command": "!BOOM"})
    game.client.on_message(move())

    with pytest.raises(ValueError):
        game.update()
    game.update()  # the next frame carries on with the queue

    assert ("update_player_position", (1, (1, 2))) in scene.calls


def test_exit_requested_by_the_server_runs_on_the_main_loop(monkeypatch):
    game = connected_game(monkeypatch)
    game.player_info = SimpleNamespace(id=7)
    game.exit = Spy()
    client = game.client

    client.on_message({"command": Command.DISCONNECT, "value": 7})
    assert game.exit.calls == []
    game.update()

    assert len(game.exit.calls) == 1
    assert client.is_connected is False


# A late START_GAME after the player left the room must not start a match.


def test_a_start_game_that_crosses_our_leave_room_does_not_start_a_match(monkeypatch):
    game = connected_game(monkeypatch)
    game.start = Spy()
    game.request_leave_room()  # the player clicked Leave Room ...
    assert (Command.LEAVE_ROOM, None) in game.client.sent

    # ... while the server's START_GAME was already on its way, ahead of its answer.
    game.client.on_message({"command": Command.START_GAME})
    game.client.on_message({"command": Command.LEAVE_ROOM, "value": None})
    game.update()

    assert game.start.calls == []


def test_start_game_after_the_leave_was_answered_starts_a_match(monkeypatch):
    game = connected_game(monkeypatch)
    in_room(game)
    game.start = Spy()
    game.request_leave_room()
    game.client.on_message({"command": Command.LEAVE_ROOM, "value": None})
    game.client.on_message({"command": Command.START_GAME})  # joined another room
    game.update()

    assert len(game.start.calls) == 1


def test_a_reconnect_forgets_a_leave_that_was_never_answered(monkeypatch):
    game = connected_game(monkeypatch)
    in_room(game)
    game.start = Spy()
    game.request_leave_room()

    game._connect(("127.0.0.1", 2))
    game.client.on_message({"command": Command.START_GAME})
    game.update()

    assert len(game.start.calls) == 1


# -- a dial still pending when the client is replaced (#40) --------------------


def test_a_dial_that_finishes_after_the_client_was_replaced_is_dropped(monkeypatch):
    game = connected_game(monkeypatch)
    old_client = game.client
    game._connect(("127.0.0.1", 2))  # hosting replaces the startup client

    game._dial(old_client, ("127.0.0.1", 1))  # the old connect finishes now

    assert old_client.is_connected is False  # it must not join the new server


def test_a_dial_of_the_current_client_stays_connected(monkeypatch):
    game = connected_game(monkeypatch)

    game._dial(game.client, ("127.0.0.1", 1))

    assert game.client.is_connected is True


# -- leaving a server on purpose (#39 review) ----------------------------------


def test_events_queued_before_a_deliberate_disconnect_are_dropped(monkeypatch):
    game = connected_game(monkeypatch)
    game.client.on_message({"command": Command.LIST_ROOMS, "value": [ROOM]})
    game.client.on_message({"command": Command.SET_PLAYER_COUNT, "value": 2})
    game.client.on_status("[CLIENT] something")

    game.disconnect_from_server()
    game.client.on_message({"command": Command.LIST_ROOMS, "value": [ROOM]})  # late
    game.client.on_disconnect()  # its own teardown
    game.update()

    assert game.lobby.calls == [("update",)]
    assert game._debug_text == ""


def test_the_teardown_of_a_deliberate_disconnect_still_runs(monkeypatch):
    game = connected_game(monkeypatch)
    client = game.client
    game.server = SimpleNamespace(close=Spy())

    game.disconnect_from_server()

    assert (Command.DISCONNECT, None) in client.sent
    assert client.is_connected is False
    assert game.server is None


def test_a_dial_that_finishes_after_a_deliberate_disconnect_is_dropped(monkeypatch):
    game = connected_game(monkeypatch)
    client = game.client
    client.is_connected = False  # still dialing
    game.disconnect_from_server()

    game._dial(client, ("127.0.0.1", 1))  # connects now

    assert client.is_connected is False


def test_a_new_connection_listens_again_after_a_deliberate_disconnect(monkeypatch):
    game = connected_game(monkeypatch)
    game.disconnect_from_server()

    game._connect(("127.0.0.1", 2))
    game.client.on_message({"command": Command.LIST_ROOMS, "value": [ROOM]})
    game.update()

    assert ("show_room_list", [ROOM]) in game.lobby.calls


def test_a_second_start_game_does_not_restart_the_running_match(monkeypatch):
    game = connected_game(monkeypatch)
    scene = FakeGameplay()
    in_match(game, scene)
    game.start = Spy()

    game.client.on_message({"command": Command.START_GAME})
    game.update()

    assert game.start.calls == []
    assert game.gameplay is scene


# -- the safety net around a message's handler (second review of #39) ------------


def boom_game(monkeypatch, in_a_match):
    game = connected_game(monkeypatch)
    monkeypatch.setattr(Game, "reraise_handler_errors", False)
    game.notice = SimpleNamespace(show=Spy())

    def boom(_value):
        raise RuntimeError("a handler failed")

    game._message_handlers["!BOOM"] = boom
    if in_a_match:
        scene = FakeGameplay()
        in_match(game, scene)
        game.mode = Mode.ONLINE
    return game


@pytest.mark.parametrize("in_a_match", [False, True])
def test_a_failing_handler_ends_the_connection_and_shows_the_main_menu(
    monkeypatch, in_a_match
):
    game = boom_game(monkeypatch, in_a_match)
    client = game.client
    client.on_message({"command": "!BOOM"})
    client.on_message(move())  # of the connection we leave: dropped

    game.update()  # must not raise

    assert client.is_connected is False
    assert game.gameplay is None
    assert game.lobby.panel_manager.current_panel == "main_menu"
    ((key, text), _) = game.notice.show.calls[0]
    assert "bad data" in text
    game.update()
    assert len(game.notice.show.calls) == 1


def test_a_failing_handler_still_fails_the_tests(monkeypatch):
    game = connected_game(monkeypatch)  # the fixture's reraise_handler_errors=True
    game._message_handlers["!BOOM"] = lambda _v: 1 / 0
    game.client.on_message({"command": "!BOOM"})

    with pytest.raises(ZeroDivisionError):
        game.update()


def test_a_start_game_without_a_room_builds_no_scene(monkeypatch):
    game = connected_game(monkeypatch)
    game.player_info = SimpleNamespace(id=1, room=None)  # right after connecting
    game.start = Spy()

    game.client.on_message({"command": Command.START_GAME})
    game.update()

    assert game.start.calls == []
    assert "without a room" in game._debug_text
