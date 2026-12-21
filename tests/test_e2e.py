"""End-to-end tests: a real GameServer with real BaseClients over loopback.

These are the slow, few tests at the top of the pyramid. They prove the whole
stack agrees (framing, the shared JSON codec on both ends, lobby logic, broadcast
fan-out) for the handful of flows that matter most. Everything finer-grained is
covered cheaply by the unit/integration layers.
"""

import queue
import dataclasses
from types import SimpleNamespace
import time

import pytest

from gameplay import economy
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
    client.send(
        "!SET_PLAYER", ["", ""]
    )  # the handshake: until then the server ignores us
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


def _guest_joins_server(guest, host, both, port) -> bool:
    """Dial like the lobby does: its poll sends the SET_PLAYER handshake once connected."""
    guest.connect_to_server("127.0.0.1", port)
    guest.lobby._begin_connect()
    return both(lambda: len(host.server.players) == 2)


def _raw_socket(port):
    import socket

    sock = socket.create_connection(("127.0.0.1", port), timeout=2.0)
    return sock


def test_strangers_on_the_port_are_not_counted_and_are_closed(free_port):
    """#67: internet scanners on a public tunnel port counted as players."""
    import struct

    gs = GameServer(handshake_timeout=0.3)
    start_in_thread(gs.serve, ("127.0.0.1", free_port))
    assert wait_until(lambda: gs.is_running)
    client, inbox = _client(free_port)
    silent = _raw_socket(free_port)
    garbage = _raw_socket(free_port)
    garbage.sendall(struct.pack("!I", 5) + b"\xff\xfe\x00\x01\x02")  # not JSON
    http = _raw_socket(free_port)
    http.sendall(b"GET / HTTP/1.1\r\nHost: x\r\n\r\n")  # a scanner's probe

    try:
        assert wait_until(lambda: len(gs.players) == 1)
        # Garbage is dropped at once, the silent one after the timeout.
        assert wait_until(lambda: len(gs._players_by_connection) == 1, timeout=3.0)
        assert len(gs.players) == 1
        assert _get_until(inbox, "!SET_PLAYER_COUNT")["value"] == 1
        silent.settimeout(2.0)
        assert silent.recv(10) == b""  # the server closed it
    finally:
        for sock in (silent, garbage, http):
            sock.close()
        client.disconnect()
        gs.close()


def test_a_hostname_in_the_ip_field_connects(free_port):
    gs = _serve(free_port)
    client = BaseClient(on_message=lambda _m: None, protocol=make_protocol())
    try:
        assert client.connect(("localhost", free_port))
        client.send("!SET_PLAYER", ["Host", "robot"])
        assert wait_until(lambda: len(gs.players) == 1)
    finally:
        client.disconnect()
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


def _send_players_away(scenes, room, both) -> bool:
    """Put the players in a far corner and wait until the server knows: a zombie chases a
    player in range, and these tests want it at the base."""
    for scene in scenes:
        scene.player.update_position((100, 100))
    return both(lambda: all(p.position[0] < 200 for p in room))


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
        assert _guest_joins_server(guest, host, both, free_port)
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

        assert host.gameplay is not None and guest.gameplay is not None
        assert _send_players_away((host.gameplay, guest.gameplay), room, both)
        room.core_hp = 60  # three hits from the end
        for i in range(3):
            core_x, core_y = room.core_point
            mob = MobInfo(
                900 + i, room, room.core_point, (core_x + 70 * (i - 1), core_y + 70)
            )
            host.server.spawn_mob(room, mob)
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


def _outpost_match(free_port, monkeypatch):
    """A host and a guest in a started match on the Outpost, with a stepper that runs both."""
    import pygame

    from app.game import Game
    from net.commands import Command
    from util.constants import DEFAULT_MAP, ZOMBIE_KINDS, Mode

    monkeypatch.setattr("gameplay.waves.WAVE_SPAWN_SPAN_MS", 700)
    monkeypatch.setitem(
        ZOMBIE_KINDS, "normal", dataclasses.replace(ZOMBIE_KINDS["normal"], coins=20)
    )
    host, frames, _ = _hosting_game(free_port, monkeypatch)
    guest = Game()
    guest.mode = Mode.ONLINE

    def both(done, timeout=10.0):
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
        assert _guest_joins_server(guest, host, both, free_port)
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
        yield host, guest, both
    finally:
        host.stop_hosting()
        host.client.disconnect()
        guest.client.disconnect()


@pytest.fixture
def outpost_match(free_port, monkeypatch):
    yield from _outpost_match(free_port, monkeypatch)


@pytest.fixture
def boss_match(free_port, monkeypatch):
    """The same match, but wave 1 already has a boss and every type (the real waves reach
    them at 10, 3 and 5)."""
    from util.constants import ZOMBIE_KINDS

    monkeypatch.setattr("gameplay.zombies.BOSS_EVERY_WAVES", 1)
    for name in ("runner", "tank"):
        monkeypatch.setitem(
            ZOMBIE_KINDS, name, dataclasses.replace(ZOMBIE_KINDS[name], from_wave=1)
        )
    yield from _outpost_match(free_port, monkeypatch)


def test_waves_coins_and_the_shop_online_for_a_host_and_a_guest(outpost_match):
    """A host and a guest play wave 1 on the Outpost: both see the same wave, the kills pay
    the shooter only, the shop changes the buyer alone, and a repair raises the one base for
    both. (Small stand-ins: a short wave span so the wave comes in at once, and a kill that
    pays enough to buy two items.)"""
    from net.commands import Command
    from util.constants import CORE_MAX_HP, SHOP_REPAIR_HP

    host, guest, both = outpost_match
    assert host.server is not None
    server = host.server
    room = server.room_list[1]
    host_scene, guest_scene = host.gameplay, guest.gameplay
    assert host_scene is not None and guest_scene is not None
    guest_id = guest_scene.player.id

    # Both see wave 1 and the zombies come in.
    assert both(lambda: host_scene.wave == 1 and guest_scene.wave == 1)
    assert both(lambda: len(guest_scene.mobs) >= 1)
    assert not host_scene.in_break and not guest_scene.in_break

    # Only the guest shoots: every zombie they see dies to one reported hit.
    def guest_kills_what_it_sees():
        for mob in list(guest_scene.mobs):
            server_mob = server.mobs.get(mob.id)
            if server_mob is not None and mob.alive:
                server_mob.hp = 10
                guest_scene.hit_mob(mob, 10, guest_scene.player)
        return host_scene.in_break and guest_scene.in_break

    assert both(guest_kills_what_it_sees, timeout=20.0)
    assert host_scene.wave == guest_scene.wave == 1  # the same wave, now cleared
    kills = room.economy.balance(guest_id) // 20
    assert kills == 14  # a wave of 4 + 3 zombies for each of the two players
    assert both(lambda: guest_scene.coins == 20 * kills)
    assert host_scene.coins == 0  # the host shot nothing: their purse is untouched
    assert room.economy.balance(host_scene.player.id) == 0

    # The base took a beating; the guest pays for a repair.
    room.damage_core(700)
    server._send(room, Command.BASE_HP, room.core_hp)
    assert both(lambda: host_scene.core_hp == 300 and guest_scene.core_hp == 300)
    guest_scene.buy("repair")
    assert both(
        lambda: (
            host_scene.core_hp == 300 + SHOP_REPAIR_HP
            and guest_scene.core_hp == 300 + SHOP_REPAIR_HP
        )
    )
    assert both(lambda: guest_scene.coins == 20 * kills - 40)
    assert host_scene.coins == 0

    # An upgrade changes the buyer's gun on both screens, and only the buyer's.
    guest_scene.buy("damage")
    assert both(lambda: guest_scene.coins == 20 * kills - 40 - 50)
    assert both(
        lambda: (
            host_scene.upgrades.get(guest_id) == (1, 1, 0, 0, 0, 0, 0)
            and guest_scene.upgrades.get(guest_id) == (1, 1, 0, 0, 0, 0, 0)
        )
    )
    bought_damage = (1, 1, 0, 0, 0, 0, 0)  # the repair and the damage upgrade
    for scene in (host_scene, guest_scene):
        guest_player = scene.players.get_player_with_id(guest_id)
        assert guest_player.bullet_damage == economy.bullet_damage(
            bought_damage, "pistol", guest_player.character
        )
        assert guest_player.bullet_damage > economy.bullet_damage(
            economy.NO_PURCHASES, "pistol", guest_player.character
        )
    host_player = host_scene.player  # nothing bought
    assert host_player.bullet_damage == economy.bullet_damage(
        economy.NO_PURCHASES, "pistol", host_player.character
    )
    assert host_scene.coins == 0

    # A refusal is answered to the one who asked.
    guest_scene.buy("rocket")
    assert both(lambda: guest_scene._shop.message == "No such item")

    # The break ends and both are in wave 2.
    room.waves.break_left_ms = 100.0
    assert both(lambda: host_scene.wave == 2 and guest_scene.wave == 2)
    assert not host_scene.in_break and not guest_scene.in_break
    assert room.core_hp == 300 + SHOP_REPAIR_HP < CORE_MAX_HP


def test_a_bought_gun_is_in_the_buyers_hand_on_both_screens(outpost_match):
    """The guest buys a machine gun in a break: both screens show it in the guest's hand (its pose
    and damage), the host's own hand is untouched, the guest can switch back (the server decides),
    and a gun they do not own stays out of reach."""
    from net.commands import Command
    from util.constants import WAVE_BREAK_MS

    host, guest, both = outpost_match
    assert host.server is not None
    room = host.server.room_list[1]
    host_scene, guest_scene = host.gameplay, guest.gameplay
    assert host_scene is not None and guest_scene is not None
    guest_id = guest_scene.player.id
    room.waves.wave, room.waves.break_left_ms = 1, WAVE_BREAK_MS  # the shop is open
    room.economy.earn(guest_id, 500)

    guest_scene.buy("machine_gun")

    def guest_holds(weapon):
        return both(
            lambda: all(
                sc.players.get_player_with_id(guest_id).weapon == weapon
                for sc in (host_scene, guest_scene)
            )
        )

    assert guest_holds("machine_gun")
    assert host_scene.player.weapon == "pistol"
    guest_scene.select_weapon("pistol")
    assert guest_holds("pistol")
    guest_scene.select_weapon("shotgun")  # not owned: the scene does not even ask
    assert room.economy.weapon(guest_id) == "pistol"
    guest_scene.game.client.send(
        Command.SET_WEAPON, "shotgun"
    )  # a client that asks anyway
    guest_scene.select_weapon("machine_gun")
    assert guest_holds(
        "machine_gun"
    )  # the refused shotgun changed nothing; this switch is taken


def test_both_players_see_the_same_zombie_types_and_the_boss_pays_its_killer(
    boss_match,
):
    """Wave 1 of a boss match has runners, tanks and a boss. Host and guest see the same type
    for every zombie, the boss bar shows on both, and the guest's boss kill pays the guest 100
    (and only the guest)."""
    from util.constants import ZOMBIE_KINDS

    host, guest, both = boss_match
    assert host.server is not None
    server = host.server
    host_scene, guest_scene = host.gameplay, guest.gameplay
    assert host_scene is not None and guest_scene is not None

    def kinds(scene):
        return {mob.id: mob.kind for mob in scene.mobs}

    # A wave of 7 for each of two players is 14 zombies, and the boss is on top of them.
    assert both(lambda: len(host_scene.mobs) == 15 and len(guest_scene.mobs) == 15)
    assert kinds(host_scene) == kinds(guest_scene)
    assert {server_mob.id: server_mob.kind for server_mob in server.mobs.values()} == (
        kinds(host_scene)
    )
    counts = {
        name: list(kinds(host_scene).values()).count(name) for name in ZOMBIE_KINDS
    }
    assert counts == {"boss": 1, "runner": 3, "tank": 1, "normal": 10}
    for scene in (host_scene, guest_scene):
        boss = next(mob for mob in scene.mobs if mob.kind == "boss")
        assert boss.max_hp == 2000 and boss.hit_rect.width == 54  # 20x HP, 1.8x size
        assert next(m for m in scene.mobs if m.kind == "tank").hit_rect.width == 42

    # Hurt, the boss shows its bar (drawn under the base bar) on both screens.
    for scene in (host_scene, guest_scene):
        scene.update()
        scene.draw()

    # The guest kills the boss: 100 coins to the guest, nothing to the host.
    boss_id = next(
        mob_id for mob_id, kind in kinds(guest_scene).items() if kind == "boss"
    )
    server.mobs[boss_id].hp = 10
    guest_scene.hit_mob(
        guest_scene.mobs.get_mob_from_id(boss_id), 10, guest_scene.player
    )
    assert both(lambda: guest_scene.coins == 100)
    assert host_scene.coins == 0
    assert both(
        lambda: all(
            mob.kind != "boss"
            for scene in (host_scene, guest_scene)
            for mob in scene.mobs
        )
    )


def test_both_players_see_the_same_lunge_and_the_base_hp_when_a_zombie_hits_the_base(
    outpost_match, monkeypatch
):
    """The server times the wind-up and the hit on the base: host and guest both see the
    zombie lunge before the base loses HP, and both read the same HP afterwards."""
    from pygame.math import Vector2 as Vec

    from gameplay.attack import WINDUP
    from net.player_info import MobInfo
    from util.constants import CORE_DAMAGE, CORE_MAX_HP

    host, guest, both = outpost_match
    assert host.server is not None
    server = host.server
    room = server.room_list[1]
    scenes = (host.gameplay, guest.gameplay)
    assert all(scene is not None for scene in scenes)
    monkeypatch.setattr(room, "update", lambda spawn, dt_ms, alive: None)  # no waves
    for scene in scenes:
        scene.mobs.clear()
    server.mobs.clear()
    assert _send_players_away(scenes, room, both)

    core_x, core_y = room.core_point
    zombie = MobInfo(1, room, room.core_point, (core_x, core_y + 80))
    server.spawn_mob(room, zombie)
    assert both(lambda: all(s.mobs.get_mob_from_id(zombie.id) for s in scenes))

    lunged = [
        0.0,
        0.0,
    ]  # the farthest each screen showed the sprite from the zombie's spot

    def watch():
        for i, scene in enumerate(scenes):
            scene.game.clock = SimpleNamespace(get_time=lambda: 5)  # one loop is 5 ms
            scene.update()
            mob = scene.mobs.get_mob_from_id(zombie.id)
            if mob.attack.phase == WINDUP:
                assert scene.core_hp == CORE_MAX_HP  # no damage during the wind-up
                lunged[i] = max(
                    lunged[i], (Vec(mob.rect.center) - mob.position).length()
                )
        return all(scene.core_hp == CORE_MAX_HP - CORE_DAMAGE for scene in scenes)

    assert both(watch)
    assert min(lunged) > 3  # both screens saw it lunge forward
    assert scenes[0].core_hp == scenes[1].core_hp == room.core_hp


class _FireAt:
    """Controls of a player who stands still and fires at `target()` (a mob) while `firing`."""

    firing = True

    def __init__(self, target):
        self.target = target

    def __getattr__(self, name):  # every other control: no-op
        return lambda *args, **kwargs: None

    def is_firing(self):
        return self.firing

    def aim_angle(self, player, camera):  # noqa: PLR6301 -- Controls interface
        from pygame.math import Vector2 as Vec

        mob = self.target()
        return (Vec(mob.rect.center) - Vec(player.rect.center)).angle_to(Vec(1, 0))

    def movement(self):  # noqa: PLR6301 -- Controls interface
        from pygame.math import Vector2 as Vec

        return Vec()


def test_a_player_who_stands_still_and_fires_is_bitten_once_per_hit_on_both_screens(
    outpost_match, monkeypatch
):
    """Every shot kicks the shooter back a few px. The server's zombie must still hit, and
    the host's and the guest's client each take exactly one hit off the player per server
    hit (the play-test of #55: the zombie never bit a shooter)."""
    import random
    from types import SimpleNamespace

    from gameplay.attack import TARGET_PLAYER
    from net.player_info import MobInfo

    host, guest, both = outpost_match
    assert host.server is not None
    server = host.server
    room = server.room_list[1]
    host_scene, guest_scene = host.gameplay, guest.gameplay
    assert host_scene is not None and guest_scene is not None
    scenes = (host_scene, guest_scene)
    monkeypatch.setattr(room, "update", lambda spawn, dt_ms, alive: None)  # no waves
    for scene in scenes:
        scene.mobs.clear()
    server.mobs.clear()
    random.seed(1)  # the gun's spread
    assert _send_players_away(scenes, room, both)

    shooter = host_scene.player
    spot = (1000, 1000)
    shooter.update_position(spot)
    zombie = MobInfo(1, room, room.core_point, (spot[0] - 50, spot[1]))
    server.spawn_mob(room, zombie)
    server_zombie = server.mobs[zombie.id]
    assert both(lambda: all(s.mobs.get_mob_from_id(zombie.id) for s in scenes))
    watchers = [
        scene.players.get_player_with_id(shooter.id) for scene in scenes
    ]  # the shooter as each screen sees it
    assert watchers[0] is shooter and watchers[1] is not None

    controls = _FireAt(lambda: host_scene.mobs.get_mob_from_id(zombie.id))
    host_scene.controls = shooter.controls = controls
    hits = [[], []]  # per screen: the damage of each hit on the shooter
    for i, watcher in enumerate(watchers):
        monkeypatch.setattr(watcher, "lose_hp", hits[i].append)
    server_hits = []
    real_update = server_zombie.attack.update

    def counting_update(dt_ms, in_reach, target):
        landed = real_update(dt_ms, in_reach, target)
        if landed and target == TARGET_PLAYER:
            server_hits.append(dt_ms)
        return landed

    monkeypatch.setattr(server_zombie.attack, "update", counting_update)

    def fight():
        server_zombie.hp = server_zombie.max_hp = 5000  # survives the bullets
        for scene in scenes:
            scene.game.clock = SimpleNamespace(get_time=lambda: 5)
            scene.update()
        return len(server_hits) >= 2

    assert both(fight, timeout=15.0)
    shooter.update_position((100, 100))  # no more hits: walk away and let it settle
    controls.firing = False

    def settled():
        for scene in scenes:
            scene.game.clock = SimpleNamespace(get_time=lambda: 5)
            scene.update()
        return len(hits[0]) == len(hits[1]) == len(server_hits)

    assert both(settled, timeout=5.0)
    assert len(hits[0]) >= 2


def _host_places_a_barricade(outpost_match, monkeypatch, host_info) -> None:
    """The host carries one, stands left of the tile (6, 17) facing it and places it: the
    server accepts and both screens show it, solid and with the server's HP."""
    host, guest, both = outpost_match
    server = host.server
    room = server.room_list[1]
    scenes = (host.gameplay, guest.gameplay)
    host_scene = host.gameplay
    host_id = host_scene.player.id
    nav = server._navigators[1]
    assert all(nav.grid.is_open(c, 17) for c in range(5, 9)) and nav.grid.is_open(7, 18)
    assert not nav.grid.is_open(7, 16)  # a wall tile: the pocket's fourth side
    room.economy.earn(host_id, 30)
    assert room.economy.spend(host_id, "barricade")
    server._send_upgrades(room, host_info)
    assert both(lambda: host_scene.barricades_carried == 1)
    spot = (5 * 64 + 32, 17 * 64 + 32)
    host_scene.player.update_position(spot)
    monkeypatch.setattr(host_scene.controls, "aim_angle", lambda *_: 0)  # aim right
    assert both(
        lambda: tuple(host_info.position) == spot and host_scene.player.angle == 0
    )
    host_scene.place_barricade()  # E: the preview
    assert host_scene.previewing and host_scene.preview_refusal() == ""
    host_scene.place_barricade()  # E again: place

    assert both(lambda: all(len(s.barricade_sprites) == 1 for s in scenes))
    assert host_scene.barricades_carried == 0
    for scene in scenes:
        sprite = next(iter(scene.barricade_sprites.values()))
        assert sprite.cell == (6, 17) and sprite.hp == 20
        assert sprite in scene.walls and not sprite.blocks_bullets
    # The host's preview knows the server's barricade, so it shows (and refuses) the tile.
    assert not host_scene.previewing
    assert host_scene.navigator.grid.is_open(
        6, 17
    )  # the view never blocks the client's map
    assert host_scene.preview_cell() == (6, 17)
    assert host_scene.preview_refusal() == "barricade"


def test_both_players_see_the_same_barricades_and_a_zombie_breaks_one(
    outpost_match, monkeypatch
):
    """The host places a barricade: the server checks it and both screens get the same one,
    solid for the guest too. A server zombie walled in by barricades winds up on one, both
    screens show the lunge facing it and its HP going down, and the break takes it off both
    screens."""
    from gameplay.attack import TARGET_BARRICADE, WINDUP
    from net.player_info import MobInfo

    host, guest, both = outpost_match
    assert host.server is not None
    server = host.server
    room = server.room_list[1]
    scenes = (host.gameplay, guest.gameplay)
    host_scene, guest_scene = host.gameplay, guest.gameplay
    assert host_scene is not None and guest_scene is not None
    monkeypatch.setattr(room, "update", lambda spawn, dt_ms, alive: None)  # no waves
    for scene in scenes:
        scene.mobs.clear()
    server.mobs.clear()
    assert _send_players_away(scenes, room, both)
    host_id = host_scene.player.id
    host_info = next(p for p in room if p.id == host_id)
    room.barricades.hp = 20  # two hits of a normal zombie

    _host_places_a_barricade(outpost_match, monkeypatch, host_info)

    # A zombie on tile (7, 17) with a barricade or a wall on each side of it has no way out.
    for cell in ((8, 17), (7, 18)):
        room.barricades.add(cell)
    server._send_barricades(room)
    assert both(lambda: all(len(s.barricade_sprites) == 3 for s in scenes))
    zombie = MobInfo(1, room, room.core_point, (7 * 64 + 32, 17 * 64 + 32))
    server.spawn_mob(room, zombie)
    assert both(lambda: all(s.mobs.get_mob_from_id(zombie.id) for s in scenes))

    lunged_at_a_barricade = [False, False]

    def watch():
        for i, scene in enumerate(scenes):
            mob = scene.mobs.get_mob_from_id(zombie.id)
            if mob.attack.phase == WINDUP and mob.attack.target == TARGET_BARRICADE:
                target = scene.barricade_sprites.get(mob.attack_target_id)
                assert target is not None  # the barricade the server named is there
                lunged_at_a_barricade[i] = True
        return all(lunged_at_a_barricade)

    assert both(watch)
    assert both(lambda: all(len(s.barricade_sprites) == 2 for s in scenes))  # one broke

    # Both screens show what the server holds, HP included.
    def same():
        held = {b[0]: (b[1], b[2], b[3]) for b in room.barricades.snapshot()}
        return all(
            {i: (*s.cell, s.hp) for i, s in scene.barricade_sprites.items()} == held
            for scene in scenes
        )

    assert both(same)
