"""End-to-end tests: a real GameServer with real BaseClients over loopback.

These are the slow, few tests at the top of the pyramid. They prove the whole
stack agrees (framing, the shared JSON codec on both ends, lobby logic, broadcast
fan-out) for the handful of flows that matter most. Everything finer-grained is
covered cheaply by the unit/integration layers.
"""

import queue
import time

import pytest

from net.game_server import GameServer
from net.wire import make_protocol
from pygamine import BaseClient
from _util import wait_until, start_in_thread

# Full-stack, slowest tier — CI only; the pre-commit hook skips via `-m "not e2e"`.
pytestmark = pytest.mark.e2e


def _serve(port) -> GameServer:
    gs = GameServer()
    start_in_thread(gs.serve, ("127.0.0.1", port))
    assert wait_until(lambda: gs.is_running), "GameServer never started"
    return gs


def _client(port) -> tuple[BaseClient, queue.Queue]:
    inbox: queue.Queue = queue.Queue()
    # Must match GameServer's codec — both come from net.wire, which is the point.
    client = BaseClient(on_message=inbox.put, protocol=make_protocol())
    assert client.connect(("127.0.0.1", port))
    return client, inbox


def _get_until(inbox: queue.Queue, command: str, timeout: float = 2.0):
    """Drain messages until one with `command` arrives; fail if it never does."""
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        try:
            message = inbox.get(timeout=deadline - time.monotonic())
        except queue.Empty:
            break
        if message.get("command") == command:
            return message
    raise AssertionError(f"never received {command}")


def test_connect_receives_player_count_and_room_update(free_port):
    gs = _serve(free_port)
    client, inbox = _client(free_port)

    try:
        assert _get_until(inbox, "!SET_PLAYER_COUNT")["value"] == 1
        assert _get_until(inbox, "!UPDATE_ROOM") is not None
        assert wait_until(lambda: len(gs.players) == 1)
    finally:
        client.disconnect()
        gs.close()


def test_two_clients_create_and_join_a_room(free_port):
    gs = _serve(free_port)
    host, host_inbox = _client(free_port)
    joiner, joiner_inbox = _client(free_port)

    try:
        host.send("!SET_PLAYER", ["Host", "knight"])
        host.send("!CREATE_ROOM", ("level2", {1: (0, 0), 2: (10, 10)}))
        # Host is placed into the new room.
        created = _get_until(host_inbox, "!UPDATE_ROOM")
        assert created["value"] is not False
        assert wait_until(lambda: 1 in gs.room_list)

        joiner.send("!SET_PLAYER", ["Joiner", "mage"])
        joiner.send("!JOIN_ROOM", 1)

        # The join fans out an !UPDATE_ROOM to both room mates, and the server
        # state shows two players in the room.
        assert _get_until(joiner_inbox, "!UPDATE_ROOM")["value"] is not False
        assert wait_until(lambda: len(gs.room_list[1]) == 2)
    finally:
        host.disconnect()
        joiner.disconnect()
        gs.close()


def test_disconnect_decrements_server_player_count(free_port):
    gs = _serve(free_port)
    a, _ = _client(free_port)
    b, _ = _client(free_port)

    assert wait_until(lambda: len(gs.players) == 2)
    a.disconnect()
    assert wait_until(lambda: len(gs.players) == 1), "server did not drop the player"

    b.disconnect()
    gs.close()


def _hosting_game(free_port, monkeypatch):
    """A real Game that hosts on `free_port` through the lobby's own steps."""
    import functools
    import threading

    import pygame

    from app.game import Game

    monkeypatch.setenv("SDL_AUDIODRIVER", "dummy")
    game = Game()
    # The startup client dials the default port and fails; keep it from racing.
    game.host_server = functools.partial(game.host_server, free_port)

    def frames(done, timeout=5.0):
        deadline = time.monotonic() + timeout
        while time.monotonic() < deadline and not done():
            pygame.event.pump()
            game.update()
            time.sleep(0.005)
        return done()

    return game, frames, threading


@pytest.mark.parametrize("first_message_first", [False, True])
def test_hosting_through_the_menus_keeps_the_name_and_starts_a_match(
    free_port, monkeypatch, first_message_first
):
    """#40: the server's first UPDATE_ROOM replaced the chosen name and
    character, and the poll then announced a blank player."""
    from net.commands import Command

    game, frames, _ = _hosting_game(free_port, monkeypatch)
    try:
        game.lobby.set_player("Rook", "hitman")
        game.lobby.open_panel("mode_menu")
        game.lobby._host_game()
        if first_message_first:
            # The server's UPDATE_ROOM is already queued when the connection
            # is noticed: the order that blanked the player.
            assert wait_until(lambda: game._network_events.qsize() >= 2)
        assert frames(
            lambda: game.lobby.panel_manager.current_panel == "server_lobby_menu"
        )
        game.lobby.create_room("level2")
        assert frames(lambda: game.lobby.panel_manager.current_panel == "room_menu")
        server = game.server
        assert server is not None
        assert [(p.name, p.character_name) for p in server.players.values()] == [
            ("Rook", "hitman")
        ], "one player: the startup connection must not join as a second one"
        game.client.send(Command.START_GAME)
        assert frames(lambda: game.is_game_started)
        assert game.gameplay is not None
        assert game.gameplay.player.name == "Rook"
    finally:
        game.stop_hosting()
        game.client.disconnect()


def test_a_destroyed_base_ends_the_match_for_both_players(free_port, monkeypatch):
    """A host and a guest in one match on the Outpost: the server's zombies take the
    base's HP down, both players see the same value, and GAME_OVER reaches both."""
    import pygame

    from app.game import Game
    from net.commands import Command
    from net.player_info import MobInfo
    from util.constants import CORE_MAX_HP, DEFAULT_MAP, Mode

    host, frames, _ = _hosting_game(free_port, monkeypatch)
    guest = Game()
    guest.mode = Mode.ONLINE

    def both(done, timeout=8.0):
        deadline = time.monotonic() + timeout
        while time.monotonic() < deadline and not done():
            pygame.event.pump()
            host.update()
            guest.update()
            time.sleep(0.005)
        return done()

    try:
        host.lobby.set_player("Rook", "hitman")
        host.lobby.open_panel("mode_menu")
        host.lobby._host_game()
        assert frames(
            lambda: host.lobby.panel_manager.current_panel == "server_lobby_menu"
        )
        host.lobby.create_room(DEFAULT_MAP)
        assert frames(lambda: host.lobby.panel_manager.current_panel == "room_menu")
        guest.lobby.set_player("Bob", "robot")
        guest.connect_to_server("127.0.0.1", free_port)
        assert both(lambda: guest.client.is_connected)
        guest.lobby.join_room(1)
        assert both(
            lambda: (
                guest.player_info is not None
                and guest.player_info.room is not None
                and len(guest.player_info.room) == 2
            )
        )
        guest.client.send(Command.GET_READY)
        host.client.send(Command.START_GAME)
        assert both(lambda: host.is_game_started and guest.is_game_started)
        assert host.server is not None
        room = host.server.room_list[1]

        room.core_hp = 60  # three hits from the end
        for i in range(3):
            core_x, core_y = room.core_point
            mob = MobInfo(
                900 + i, room, room.core_point, (core_x + 70 * (i - 1), core_y + 70)
            )
            host.server.spawn_mob(room, mob)
        assert host.gameplay is not None and guest.gameplay is not None
        assert both(lambda: host.gameplay.core_hp < 60 and guest.gameplay.core_hp < 60)
        assert both(lambda: host.gameplay._game_over_ms is not None)
        assert both(lambda: guest.gameplay._game_over_ms is not None)

        assert host.gameplay.core_hp == guest.gameplay.core_hp == 0
        assert host.gameplay._game_over_ms == guest.gameplay._game_over_ms
        assert not room.started and room.core_hp == CORE_MAX_HP  # waiting again
    finally:
        host.stop_hosting()
        host.client.disconnect()
        guest.client.disconnect()
