from __future__ import annotations

import logging
import queue
import threading
import time
from typing import Any, NamedTuple, override

import pygame

from util.constants import (
    WINDOW_TITLE,
    WINDOW_SIZE,
    RENDER_SCALE,
    BACKGROUND_COLORS,
    FPS,
    CLIENT_ADDR,
    SERVER_PORT,
    UI_REFERENCE_SIZE,
    Black,
    GAME_NAME,
    Mode,
)
from pygamine import Application
from pygamine import AssetManager
from pygamine import PanelManager
from pygamine import SplashScreen, standard_splash_media
from pygamine import SaveStore, VersionLabelStyle, packaged_data_dir
from pygamine import GameAudio

from pygamine import BaseClient
from net.game_server import GameServer
from net.wire import make_protocol
from app.combat_sfx import CombatSfx, Falloff
from app.lobby_scene import LobbyScene
from app.gameplay_scene import GameplayScene
from net.commands import Command
from net.fields import MAX_WAVE, is_int
from net.validate import check_from_server, split_envelope
from net.player_info import PlayerInfo
from app.scene import Scene
from gameplay.controls import is_android
from ui.widgets import ShapeButton

logger = logging.getLogger(__name__)

# The version label sits on the light blue menu background: dark text, faded but readable.
VERSION_LABEL_OPACITY = 200


class _NetworkEvent(NamedTuple):
    """One thing a network client's thread reports, queued for the main loop."""

    client: BaseClient  # who reported it: events of a replaced client are dropped
    kind: str  # "message", "status" or "lost"
    payload: Any = None


class Game(Application):
    client: BaseClient  # created in start_client(), which __init__ calls
    _server_address: tuple[str, int]  # the server `client` dials, set with it
    # Whether an exception in a message's handler ends the connection (False,
    # what the player gets) or propagates like any bug (True: the tests set it, so
    # our own bugs fail them instead of being logged away).
    reraise_handler_errors = False

    def __init__(self) -> None:
        super().__init__(WINDOW_SIZE, WINDOW_TITLE, FPS, render_scale=RENDER_SCALE)

        self.settings_store = self._make_store("settings")
        self._saved_settings = self.settings_store.load()
        # The best wave this player has reached, on this PC (online games too).
        self.progress_store = self._make_store("progress")
        self.best_wave = self._load_best_wave()
        self.restore_window_settings(self._saved_settings)

        self.assets = AssetManager()
        self.assets.load_manifest("config/assets.yaml")
        missing = self.assets.validate()
        if missing:
            raise FileNotFoundError("Missing assets:\n  " + "\n  ".join(missing))

        self._debug_text = ""
        # The server room we are in, for the log (None: not in one).
        self._room_id: int | None = None

        # self.window is the offscreen logical render target -- only
        # Application._present() (run() loop) blits it onto the real screen,
        # which hasn't started yet here, so fill the real display directly.
        self.display_surface.fill(BACKGROUND_COLORS["menu"])
        pygame.display.update()

        # GameAudio owns the music/sfx channel volumes (Settings menu controls
        # these); there's no music asset yet, so it never gets a music_path --
        # set_music_volume() still works, it just has nothing to apply to
        # until a track exists.
        self.audio = GameAudio()
        self.audio.set_music_volume(self._saved_settings.get("music_volume", 1.0))
        self.audio.set_sfx_volume(self._saved_settings.get("sfx_volume", 1.0))

        # After the audio setup, so the publisher clip plays at the saved
        # music volume.
        self.splash = SplashScreen(
            standard_splash_media(self.audio), skip_completely=True
        )

        # UI sound effects, loaded once (the mixer is up via Application). Each
        # load is guarded so a missing/disabled audio device degrades to silence
        # instead of crashing. Scenes play these by key off self.sounds, via the
        # SFX channel (SFX_CHANNEL) so GameAudio's volume control reaches them;
        # the shared button click is also handed to ShapeButton the same way.
        self.sounds: dict[str, pygame.mixer.Sound] = {}
        for key in ("click", "switch_ready", "switch_unready"):
            try:
                self.sounds[key] = pygame.mixer.Sound(str(self.assets.sound_path(key)))
            except (pygame.error, OSError) as error:
                # pygame-ce raises FileNotFoundError (an OSError), not
                # pygame.error, when a sound file can't be opened — catch both so
                # a missing/disabled audio asset degrades to silence, never a crash.
                self.debug_log(f"[AUDIO] sound '{key}' unavailable: {error}")
        ShapeButton.set_click_sound(self.sounds.get("click"))
        # Shoot, hurt and death sounds (distance falloff from config/sfx.yaml).
        self.combat_sfx = CombatSfx(self.assets, Falloff.load(), self.debug_log)

        # Session state shared across scenes.
        self.mode: Mode | None = None
        # What the server sends (UPDATE_ROOM) replaces player_info, so the name and
        # character the player chose are kept apart: (name, character), set by
        # LobbyScene.set_player and announced on every new connection.
        self.profile: tuple[str, str] | None = None
        self.player_info: PlayerInfo | None = None

        # When the player hosts from the menu we run a GameServer in-process (a
        # "listen server"); the host plays through the same loopback socket as a
        # remote client, so it's never privileged. None when we're a pure client.
        self.server: GameServer | None = None

        # What the network client's thread reports waits here until the main loop
        # handles it (_handle_network_events), so game state only ever changes on
        # the main thread.
        self._network_events: queue.SimpleQueue[_NetworkEvent] = queue.SimpleQueue()
        # The client whose events count. Events of any other are dropped: a client
        # we replaced (reconnect), or the one we left on purpose
        # (disconnect_from_server), whose queued messages would otherwise change
        # the menus after the player has gone back.
        self._listening: BaseClient | None = None
        # True from our LEAVE_ROOM until the server answers it: a START_GAME that
        # arrives meanwhile was sent before the server saw us leave.
        self._leave_room_pending = False

        # Game owns the active scene and forwards the loop to it. The lobby is
        # persistent (kept across a play session so we can return to it); the
        # gameplay scene is created on start() and dropped on back-to-menu.
        self.lobby = LobbyScene(self)
        self.gameplay: GameplayScene | None = None
        self.active_scene: Scene = self.lobby

        # Incoming server message -> handler. Mirrors the server's _handlers dict;
        # both dispatch on the shared net.commands.Command names. Lobby-phase
        # messages go to self.lobby; gameplay-phase ones are routed to
        # self.gameplay (and no-op when not in-world). They run on the main
        # loop, from _handle_network_events.
        self._message_handlers = {
            Command.SET_PLAYER_COUNT: self.lobby.update_player_count,
            Command.LIST_ROOMS: self._on_list_rooms,
            Command.UPDATE_ROOM: self._on_update_room,
            Command.LEAVE_ROOM: self._on_leave_room,
            Command.START_GAME: self._on_start_game,
            Command.UPDATE_PLAYER: self._on_update_player,
            Command.SHOOT: self._on_shoot,
            Command.SPAWN: self._on_spawn,
            Command.UPDATE_MOBS: self._on_update_mobs,
            Command.MOB_ATTACKS: self._on_mob_attacks,
            Command.KILL_MOB: self._on_kill_mob,
            Command.BASE_HP: self._on_base_hp,
            Command.GAME_OVER: self._on_game_over,
            Command.WAVE: self._on_wave,
            Command.WAVE_READY: self._on_wave_ready,
            Command.COINS: self._on_coins,
            Command.UPGRADES: self._on_upgrades,
            Command.WEAPON: self._on_weapon,
            Command.PURCHASE_RESULT: self._on_purchase_result,
            Command.BARRICADES: self._on_barricades,
            Command.PLACE_RESULT: self._on_place_result,
            Command.DISCONNECT: self._on_disconnect_message,
        }

        # The menus show the version bottom right; gameplay never does (draw()).
        self.version_label.style = VersionLabelStyle(
            color=Black, opacity=VERSION_LABEL_OPACITY
        )
        # Hidden on Android: game_version() reads pyproject.toml, which the APK doesn't
        # bundle, and it would show "-dev" there (the engine only knows PyInstaller as packaged).
        self.version_label.enabled = not is_android()
        self._sync_version_label()

        self.start_client()
        self.lobby.open_panel("main_menu")

    @staticmethod
    def _make_store(name: str) -> SaveStore:
        """The save file `name` (``settings``, ``progress``): in the user data folder in a
        packaged build, or SaveStore's own default (the cwd-relative ``saves/``) from
        source. A method of its own so tests can check both."""
        directory = packaged_data_dir(GAME_NAME, "saves")
        if directory is None:
            return SaveStore(name)
        return SaveStore(name, directory=directory)

    def _load_best_wave(self) -> int:
        """The saved best wave; 0 for a missing, corrupt or hand-edited file."""
        best = self.progress_store.load().get("best_wave", 0)
        return best if is_int(best, 0, MAX_WAVE) else 0

    def record_wave(self, wave: int) -> None:
        """The player reached `wave`: if it beats their best, keep it (saved at once, so
        leaving the match or closing the game never loses it) and show it in the menu."""
        if wave <= self.best_wave:
            return
        self.best_wave = wave
        self.lobby.show_best_wave(wave)
        try:
            self.progress_store.update(best_wave=wave)
        except OSError as error:  # read-only or full disk, a locked file: keep playing
            self.debug_log(f"[SAVE] could not save the best wave: {error}")

    def _sync_version_label(self) -> None:
        """Scales the version label with the menus (they're authored for
        UI_REFERENCE_SIZE)."""
        self.version_label.ui_scale = self.size[1] / UI_REFERENCE_SIZE[1]

    @property
    def is_game_started(self) -> bool:
        return self.gameplay is not None and self.active_scene is self.gameplay

    # Settings persistence (SaveStore-backed). Window mode/resolution
    # persistence itself lives in Application now (restore_window_settings/
    # window_settings/reset_window_settings) -- these just merge that with
    # this project's own audio settings.

    def _save_settings(self) -> None:
        self.settings_store.save(
            {
                **self.window_settings(),
                "sfx_volume": self.audio.sfx_volume(),
                "music_volume": self.audio.music_volume(),
            }
        )

    def _reset_settings(self) -> None:
        """Restores window mode/size and both volumes to the shipped
        defaults, then persists immediately -- Reset is a deliberate
        action, not a live drag, so it shouldn't wait for the player to
        also press Back."""
        self.reset_window_settings()
        self.audio.set_sfx_volume(1.0)
        self.audio.set_music_volume(1.0)
        self._save_settings()

    # Networking / game flow (called by the lobby + client callbacks)

    def debug_log(self, text) -> None:
        """Shows `text` in the F1 panel and writes it to the session log. Also the
        embedded server's `on_status`, so it is called from its threads too."""
        self._debug_text = str(text)
        logger.info("%s", text)

    def start_client(self) -> None:
        # Connect to the default address at startup (a server on this machine, for
        # local play). The SERVER menu can re-point us elsewhere via
        # connect_to_server — e.g. a phone dialing a desktop host.
        self._connect(CLIENT_ADDR)

    def connect_to_server(self, ip: str, port: int) -> None:
        """(Re)connect the client to a chosen address (the SERVER menu)."""
        if getattr(self, "client", None) is not None:
            self._drop_client()
        self._connect((ip, port))

    def _drop_client(self) -> None:
        """Close our connection on purpose (not a lost one)."""
        if self.client.is_connected:
            logger.info("Disconnecting from %s:%s", *self._server_address)
        self.client.disconnect()

    def host_server(self, port: int = SERVER_PORT) -> bool:
        """Start an in-process server on this machine, then dial our own client
        at it. Returns whether the server came up.

        Binds to 0.0.0.0 ("") so LAN friends (or an ngrok tunnel on the same
        port) can reach it, while our local client always connects via loopback.
        Idempotent: calling it again while already hosting is a no-op.
        """
        if self.server is not None and self.server.is_running:
            return True

        self.server = GameServer(on_status=self.debug_log)
        threading.Thread(
            target=self.server.serve, args=(("", port),), daemon=True
        ).start()

        # serve() binds+listens before flipping is_running; wait briefly so our
        # client doesn't dial the loopback port before accept() is up (which
        # would just fail the connect). A local bind needs only a few ms.
        deadline = time.time() + 1.0
        while not self.server.is_running and time.time() < deadline:
            time.sleep(0.01)
        if not self.server.is_running:
            self.debug_log("[HOST] server did not start (port already in use?)")
            self.server = None
            return False

        logger.info("Hosting started on port %s", port)
        self.connect_to_server("127.0.0.1", port)
        return True

    def stop_hosting(self) -> None:
        if self.server is not None:
            self.server.close()
            self.server = None
            logger.info("Hosting stopped")

    def cancel_connect(self) -> None:
        """Give up on the dial in progress: drop only our client, leave an embedded
        server (and the friends on it) alone. A dial that lands later is closed by
        `_dial`, as `_listening` no longer names it."""
        if not self.client.is_connected:
            logger.info("Gave up connecting to %s:%s", *self._server_address)
        self._drop_client()
        self._listening = None

    def disconnect_from_server(self) -> None:
        """Leave the current server from the lobby (the DISCONNECT button).

        Politely tell the server we're going, drop our socket, then tear down the
        embedded server if we were the host. From then on the old client's events
        are dropped, the ones already queued too: they would open room pages after
        the player went back to the menu. (Nothing the teardown needs is queued:
        it only sends and closes.)
        """
        if self.client.is_connected:
            self.client.send(Command.DISCONNECT)
        self._drop_client()
        self._listening = None
        self._room_id = None
        self.stop_hosting()

    def _connect(self, address) -> None:
        # The transport client is game-unaware: it pumps decoded messages,
        # connection status and the connection loss to callbacks on ITS thread.
        # They only queue an event (tagged with this client, so the events of a
        # client we've already replaced can be dropped); the main loop handles it
        # in _handle_network_events. Connect off-thread so a slow/refused connect
        # never blocks the game loop. The codec comes from net.wire so client and
        # server can never drift apart.
        events = self._network_events
        host, port = address

        def on_status(text: str) -> None:
            # Logged here, on the client's thread: the event of a client we have
            # replaced or given up on is dropped, but its failure belongs in the log.
            logger.info("%s (server %s:%s)", text, host, port)
            events.put(_NetworkEvent(client, "status", text))

        client = BaseClient(
            on_message=lambda data: events.put(_NetworkEvent(client, "message", data)),
            on_disconnect=lambda: events.put(_NetworkEvent(client, "lost")),
            on_status=on_status,
            protocol=make_protocol(),
        )
        self.client = client
        self._server_address = address
        self._listening = client
        self._room_id = None
        self._leave_room_pending = False  # a new connection has no earlier leave
        threading.Thread(target=self._dial, args=(client, address), daemon=True).start()

    def _dial(self, client: BaseClient, address) -> None:
        """Connect `client` (on a thread of its own). A dial that is still pending
        when a newer client replaces this one (the startup connection when the
        player hosts, say) finishes later: drop it then, or it would join the new
        server as a second, blank player. `connect_to_server()`'s `disconnect()`
        can't stop a connect that hasn't finished."""
        client.connect(address)
        if client is not self._listening:
            client.disconnect()

    def _handle_network_events(self) -> None:
        """Handle what the network thread queued, in arrival order, once per
        frame before the scene updates (so movement lags by at most one frame).

        Handles the events queued when the frame started; whatever arrives
        meanwhile waits for the next frame, so a burst can't hold a frame up
        forever. Nothing is merged or skipped: a pile of old position updates
        (a dragged window, a long load) is replayed in order. This is the only
        consumer, so every counted event is there to get. An event of a client
        we've since replaced is dropped. An exception in a message's handler (not
        in anything else here) is logged and ends the connection, as it did before
        the queue; `reraise_handler_errors` lets the tests see it.
        """
        for _ in range(self._network_events.qsize()):
            event = self._network_events.get_nowait()
            if event.client is not self._listening:
                continue  # replaced by a reconnect, or left on purpose
            if event.kind == "message":
                try:
                    self.get_data(event.payload)
                except Exception:
                    if self.reraise_handler_errors:
                        raise
                    logging.exception("Handling a network message failed")
                    self._abandon_connection(
                        "Connection closed: bad data from the server"
                    )
            elif event.kind == "status":
                self._debug_text = event.payload  # already logged by on_status
            else:
                self._on_server_lost()

    def _abandon_connection(self, reason: str) -> None:
        """A message could not be handled: leave the server, go to the main menu
        and say why (the safety net of _handle_network_events). The rest of the
        queue is of the connection we just left and is dropped."""
        in_match = self.is_game_started
        self.disconnect_from_server()
        if in_match:
            self.leave_match(to_lobby=False)  # not connected: the main menu
        else:
            self.lobby.open_panel("main_menu")
        self.notice.show("connection_closed", reason)

    def _on_server_lost(self) -> None:
        host, port = self._server_address
        self.debug_log(f"[CLIENT] connection lost (server {host}:{port})")
        # The server vanished mid-match (e.g. a listen-server host quit). Without
        # this the remote players just froze in a dead world; bail out. We're no
        # longer connected, so leave_match lands on the main menu.
        if self.is_game_started:
            self.leave_match(to_lobby=True)

    def leave_match(self, to_lobby: bool) -> None:
        """Tear down the gameplay scene and leave the current match.

        Online: tell the server we're leaving the room so it frees our slot and
        room-mates see us go (otherwise our avatar freezes in their world); then,
        while still connected, drop to the lobby hub if `to_lobby` else the main
        menu. Offline — or once the server is already gone — there's nothing to
        notify and no lobby to return to, so go straight to the main menu.
        """
        online = self.mode == Mode.ONLINE
        if self.gameplay is not None:
            logger.info("Left the match at wave %d", self.gameplay.wave)
        self.gameplay = None
        self.active_scene = self.lobby
        if online and self.client.is_connected:
            self.request_leave_room()
            if to_lobby:
                # Still on the server, just out of the room -> the server lobby.
                self.lobby.open_panel("server_lobby_menu")
                return
        self.lobby.open_panel("main_menu")

    def request_leave_room(self) -> None:
        """Ask the server to take us out of our room (the lobby's Leave Room
        button, and quitting a match)."""
        if self._room_id is not None:
            logger.info("Leaving room %s", self._room_id)
            self._room_id = None
        self._leave_room_pending = True
        self.client.send(Command.LEAVE_ROOM)

    def start(self) -> None:
        self.lobby.on_exit()
        self.gameplay = GameplayScene(self)
        self.active_scene = self.gameplay
        logger.info("Match started (%s)", self.mode.name if self.mode else "-")

    def get_data(self, data) -> None:
        if not data:
            return
        try:
            command, value = split_envelope(data)
            check_from_server(command, value)
        except ValueError as exc:
            self.debug_log(f"[CLIENT] dropped a malformed message: {exc}")
            return
        handler = self._message_handlers.get(command)
        if handler:
            handler(value)

    def _on_list_rooms(self, value) -> None:
        self.lobby.show_room_list(value or [])

    def _on_update_room(self, value) -> None:
        if value:
            self.player_info = value
            self._log_joined_room(value)
            self.lobby.update_room()

    def _log_joined_room(self, player: PlayerInfo) -> None:
        room = player.room
        # An update sent before the server saw us leave still names the old room.
        if room is None or self._leave_room_pending or room.id == self._room_id:
            return
        self._room_id = room.id
        logger.info("Joined room %s", room.id)

    def _on_start_game(self, _value) -> None:
        if self.player_info is None or self.player_info.room is None:
            # No room to play in (the server's player has none until we create or
            # join one): there is no match to build.
            self.debug_log("[CLIENT] START_GAME without a room, dropped")
            return
        if self._leave_room_pending:
            # The server sent this before it saw us leave the room; it has no
            # match for us (the START_GAME message carries no room to check).
            return
        if self.is_game_started:
            # A guest's JOIN_GAME that reaches the server after the ruler's
            # START_GAME is answered with a second START_GAME; the match is on.
            return
        self.start()

    def _on_leave_room(self, _value) -> None:
        self._leave_room_pending = False  # the server has seen us leave
        # The lobby "Leave Room" button lives on room_menu and wants the hub next.
        # When LEAVE_ROOM was instead part of quitting a match (leave_match), we've
        # already chosen our destination, so don't let this async reply override it.
        if self.lobby.panel_manager.current_panel == "room_menu":
            self.lobby.open_panel("server_lobby_menu")

    def _on_update_player(self, value) -> None:
        if self.gameplay:
            self.gameplay.update_player_position(value[0], value[1])
            self.gameplay.update_player_angle(value[0], value[2])
            self.gameplay.set_player_alive(
                value[0], value[3] if len(value) > 3 else True
            )

    def _on_shoot(self, value) -> None:
        if self.gameplay:
            player = self.gameplay.players.get_player_with_id(value)
            if player:
                player.shoot()

    def _on_spawn(self, value) -> None:
        if self.gameplay:
            self.gameplay.spawn_mob(value)

    def _on_update_mobs(self, value) -> None:
        if self.gameplay:
            self.gameplay.update_mobs(value)

    def _on_mob_attacks(self, value) -> None:
        if self.gameplay:
            self.gameplay.update_mob_attacks(value)

    def _on_kill_mob(self, value) -> None:
        if self.gameplay:
            self.gameplay.kill_mob(value)

    def _on_base_hp(self, value) -> None:
        if self.gameplay:
            self.gameplay.set_core_hp(value)

    def _on_game_over(self, value) -> None:
        if self.gameplay:
            self.gameplay.game_over(value)

    def _on_wave(self, value) -> None:
        if self.gameplay:
            self.gameplay.set_wave(value[0], value[1])

    def _on_wave_ready(self, value) -> None:
        if self.gameplay:
            self.gameplay.set_ready(value[0], value[1])

    def _on_coins(self, value) -> None:
        if self.gameplay:
            self.gameplay.set_coins(value)

    def _on_upgrades(self, value) -> None:
        if self.gameplay:
            self.gameplay.set_upgrades(value[0], tuple(value[1]))

    def _on_weapon(self, value) -> None:
        if self.gameplay:
            self.gameplay.set_weapon(value[0], value[1])

    def _on_purchase_result(self, value) -> None:
        if self.gameplay:
            self.gameplay.purchase_result(value[0], value[1])

    def _on_barricades(self, value) -> None:
        if self.gameplay:
            self.gameplay.set_barricades(value)

    def _on_place_result(self, value) -> None:
        if self.gameplay:
            self.gameplay.place_result(value)

    def _on_disconnect_message(self, value) -> None:
        if self.player_info and self.player_info.id == value:
            # Server told us we're gone: drop the socket first so exit() doesn't
            # try to send a redundant !DISCONNECT back.
            self._drop_client()
            self.exit()
        elif self.gameplay:
            self.gameplay.remove_player(value)

    # Application overrides

    @override
    def on_canvas_resized(self, new_size: tuple[int, int]) -> None:
        # Fires during Application.__init__ (via restore_window_settings(), called
        # before self.lobby is built) as well as later from the settings menu's
        # window mode/resolution picker or F11 -- only the latter needs a reflow;
        # __init__ builds the lobby fresh against the already-current size anyway.
        if not hasattr(self, "lobby"):
            return
        self._sync_version_label()
        self.lobby.reflow()
        # GameplayScene doesn't reflow (out of scope for the settings menu --
        # it has its own camera/HUD layout this doesn't touch), so a resize
        # mid-match may leave it visually stale until the next leave_match().

    @override
    def on_exit_request(self) -> None:
        # Esc and closing the window go back one step (match -> menu, menu -> previous
        # menu), not a hard exit. The base class handles F1 (info panel), F2 (borders)
        # and F11 (window mode) and calls this for Esc and the window's close button.
        self._handle_back()

    @property
    def panel_manager(self) -> PanelManager | None:
        """The panels on screen, for the engine's F2 outlines and F1 lines: the
        lobby's in the menus, the scene's pause or death panel in a match (None
        when a match shows none)."""
        scene = self._match_scene()
        if scene is None:
            return self.lobby.panel_manager
        return scene.debug_panel_manager()

    def _match_scene(self) -> GameplayScene | None:
        """The running match, or None."""
        scene = self.gameplay
        if scene is not None and self.active_scene is scene:
            return scene
        return None

    def _handle_back(self) -> None:
        scene = self._match_scene()
        if scene is not None and scene.shop_open:
            scene.close_shop()  # Esc shuts the shop first; a second Esc leaves
        elif scene is not None and scene.build.active:
            scene.leave_build()  # likewise build mode: only it goes away, the queue stays
        elif scene is not None:
            # Esc/back out of a match: to the multiplayer lobby online, else menu.
            self.leave_match(to_lobby=True)
        else:
            self.lobby.handle_back()

    @override
    def handle_event(self, event: pygame.event.Event) -> None:
        self.active_scene.handle_event(event)

    @override
    def update(self) -> None:
        # Runs every frame, in the menus, a match and while paused (the pause is
        # inside the scene's update).
        self._handle_network_events()
        self.active_scene.update()

    @override
    def draw(self) -> None:
        self.active_scene.draw()
        if not self.is_game_started:
            self.version_label.draw(self.window)

    @override
    def debug_lines(self) -> list[str]:
        """F1: Standoff's lines below the engine's panel."""
        lines = [
            f"Mode: {self.mode.name if self.mode else '-'}",
            f"Mouse: {tuple(self.mouse.position)}",
            f"Log: {self._debug_text or '-'}",
        ]
        scene = self._match_scene()
        if scene is not None:
            lines += scene.debug_lines()
        return lines

    @override
    def draw_debug_borders(self) -> None:
        """F2: outlines the match's sprites and pause button. Panels (the menus',
        the pause and death screens') are outlined by the engine through
        `panel_manager`."""
        scene = self._match_scene()
        if scene is not None:
            scene.draw_debug_borders()

    @override
    def exit(self) -> None:
        self._save_settings()  # safety net -- normally already saved on leaving settings_menu
        # Best-effort notify the server, then always tear down the socket and exit -
        # don't depend on the server echoing !DISCONNECT back to close the window.
        if self.client.is_connected:
            self.client.send(Command.DISCONNECT)
        self._drop_client()
        self.stop_hosting()  # tear down the embedded server if we were hosting
        super().exit()
