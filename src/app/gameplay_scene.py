"""In-world phase: the playable arena, entities, camera, and game loop.

This scene IS the "world" that entities depend on: Player, Mob, Bullet,
MuzzleFlash, Map and Wall read their surroundings (walls, players, mobs,
delta_time, camera, the mob grid, ...) off the scene passed to them, instead
of reaching into the whole Game. That narrow surface is what lets an entity be
exercised against a stand-in (see bench/bench_mobs.py) without a full Game.

Shared session state (client, player_info, mode, window, clock, keys) still
lives on Game and is read through self.game.
"""

from __future__ import annotations

import logging
import math
from collections.abc import Collection
from typing import TYPE_CHECKING

from util.constants import (
    BUILD_PRICE,
    BULLET_BORDER_COLOR,
    CORE_MAX_HP,
    FPS,
    MAX_DELTA_TIME,
    PLAYER_HIT_RECT,
    TILE_WIDTH,
    TILE_HEIGHT,
    AVOID_RADIUS,
    RESPAWN_DELAY,
    Mode,
    Red,
    Green,
    Yellow,
    White,
    Gray,
    SHOP_ITEMS,
    DEFAULT_WEAPON,
    WEAPON_ORDER,
    WEAPON_WHEEL_DEBOUNCE_MS,
    WEAPONS,
)
import pygame
from pygame.math import Vector2 as Vec

from pygamine import AssetManager
from pygamine import Debug
from pygamine import AssetPath
from pygamine import SpatialGrid
from pygamine import PanelManager
from pygamine import Transform
from pygamine import TextObject

from app.scene import Scene
from gameplay import economy
from gameplay.map import Map
from gameplay.bullet import Bullet
from gameplay.muzzle_flash import MuzzleFlash
from gameplay.attack import CODE_CHASE, NO_PLAYER
from gameplay.barricade_sprite import BarricadeSprite
from gameplay.barricades import (
    Barricades,
    REASON_BARRICADE,
    REASON_BASE,
    REASON_DEAD,
    REASON_FAR,
    REASON_LIMIT,
    REASON_MAP,
    REASON_MATCH,
    REASON_COINS,
    REASON_PLAYER,
    REASON_WALL,
    REASON_ZOMBIE,
    Cell,
)
from gameplay.building import (
    DEFAULT_KIND,
    REASON_QUEUED,
    REASON_UNREACHABLE,
    BuildSession,
    Order,
)
from gameplay.tiles import Obstacle
from gameplay.camera import Camera
from gameplay.player import Player, Players
from gameplay.controls import is_touch, make_controls
from gameplay.mob import Mob, Mobs
from gameplay.zombies import kind_of
from gameplay.pathfinding import NavGrid, Navigator
from net.commands import Command
from net.player_info import PlayerInfo
from net.room import Room
from ui import shop_panel
from ui.build_overlay import BuildOverlay
from ui.shop_panel import ShopPanel
from ui.widgets import ShapeButton

if TYPE_CHECKING:
    from app.game import Game

logger = logging.getLogger(__name__)

# What a refused placement says (PLACE_RESULT's reason).
PLACE_REFUSALS = {
    REASON_COINS: f"Not enough coins ({BUILD_PRICE['barricade']} for a barricade)",
    REASON_QUEUED: "Already queued",
    REASON_UNREACHABLE: "Can't walk there",
    REASON_MAP: "Not on the edge of the map",
    REASON_BASE: "Not on the base",
    REASON_WALL: "Not on a wall",
    REASON_BARRICADE: "A barricade is already there",
    REASON_LIMIT: "The room has the most barricades it allows",
    REASON_PLAYER: "A player is in the way",
    REASON_ZOMBIE: "A zombie is in the way",
    REASON_FAR: "Too far away",
    REASON_MATCH: "No match to place it in",
    REASON_DEAD: "You can't build while down",
}


SHOP_KEY = pygame.K_TAB  # B is build mode (#62)

_NUMBER_KEYS = tuple(getattr(pygame, f"K_{n}") for n in range(1, 10))


class GameplayScene(Scene):
    def __init__(self, game: "Game") -> None:
        super().__init__(game)

        self.gun_flashes = [game.assets.image_path(f"muzzle_{i + 1}") for i in range(5)]

        # Per-frame inputs, refreshed at the top of update(); entities read these.
        self.delta_time = 0.0
        self.mouse_position: tuple[float, float] = (0, 0)

        # walls must exist before Map builds Obstacles into it.
        self.walls: list[Obstacle] = []
        self.map = Map(self, AssetPath(self._room.map_name, "maps", "tmx"))
        self.map.render()
        # Walls are static, so grid them once. Mobs query this for collision.
        # of_static buckets each wall into every cell it overlaps (walls can be
        # bigger than a cell) so queries on those cells don't miss it.
        self.wall_grid = SpatialGrid.of_static(self.walls, max(TILE_WIDTH, TILE_HEIGHT))
        # Mobs steer around the walls with the same pathfinder the server uses.
        self.navigator = Navigator(
            NavGrid(
                self.map.cols,
                self.map.rows,
                self.map.tile_size,
                [
                    (w.rect.left, w.rect.top, w.rect.right, w.rect.bottom)
                    for w in self.walls
                ],
            )
        )
        if self.map.outpost is not None:
            self.navigator.set_core(self.map.outpost.core)  # the base is solid
        # The shared base of a map that has one (None: a base per player). Zombies read
        # core_rect; its HP is the room's offline, and the server's BASE_HP messages online.
        self.core_rect: pygame.Rect | None = self.map.core_rect
        self.core_hp = CORE_MAX_HP
        # The barricades standing (#49), by id: what the server's BARRICADES says online, what
        # the offline room says otherwise. Each is a solid tile in `walls` and `wall_grid`.
        self._init_barricades()
        # Online: True once the server has sent its zombies' attack state (MOB_ATTACKS), which
        # then times every lunge and hit on a player. Before that (an older server) each
        # client decides its own zombies' hits on players.
        self.server_attacks = False
        self._game_over_ms: int | None = None  # set when the base is destroyed
        self._bind_barricade_rules()
        self.players = Players(self)
        self.mobs = Mobs(self)
        self.mob_grid = SpatialGrid(AVOID_RADIUS)
        self.camera = Camera(game.size, self.map)
        self.bullets: list[Bullet] = []
        self.effects: list[MuzzleFlash] = []

        self.player = self.players.add_player(self._info, Green)
        self.player.is_local = True  # input-driven; the rest follow the network

        # Where the local player's move/aim/fire intent comes from: keyboard+mouse
        # on desktop, on-screen joystick+fire on Android (chosen by make_controls).
        self.controls = make_controls(
            size=self.game.size,
            assets=self.game.assets,
            get_keys=lambda: self.game.keys,
            get_mouse_pos=lambda: self.game.mouse.position,
        )
        self.player.controls = self.controls

        if game.mode == Mode.ONLINE:
            for player in self._room:
                if player.id != self.player.id:
                    self.players.add_player(player, Yellow)

        # Death/spectator state. _was_alive tracks the alive->dead transition;
        # _view_target is whose view the camera shows (self while alive, a living
        # team-mate while spectating).
        self._was_alive = True
        self._showing_death_panel = False
        self._spectate_index = 0
        self._view_target = self.player
        self._death_time = 0  # ticks at last death; gates the respawn timer
        self._respawn_secs_shown = -1  # last countdown second drawn on the button
        # Authoritative alive state per player id (local from self.player, remotes
        # from UPDATE_PLAYER) — drives which roster entries are grayed.
        self._alive_by_id = {info.id: True for info in self._room}
        self._build_death_ui()
        self._build_roster()
        self._paused = False
        self._build_pause_ui()
        self._build_core_ui()

        # The wave loop as this client shows it: the server's word online (WAVE, COINS,
        # UPGRADES, PURCHASE_RESULT), the offline room's own otherwise.
        self._init_waves()
        self.coins = 0
        self.upgrades: dict[int, economy.Counts] = {}  # player id -> purchase counts
        self.weapons: dict[int, str] = {}  # player id -> the weapon in hand (#26)
        self._wheel_ms = -WEAPON_WHEEL_DEBOUNCE_MS  # when the wheel last switched guns
        self.shop_open = False
        self._build_shop_ui()

    def _init_waves(self) -> None:
        self.wave = 0
        self.break_ms = 0.0  # > 0 between waves; counted down here online
        # Players ready to skip the break, of `ready_total` living ones, and whether this
        # player pressed N in it.
        self.ready_count = 0
        self.ready_total = 0
        self.local_ready = False

    def _init_barricades(self) -> None:
        self.barricade_sprites: dict[int, BarricadeSprite] = {}
        self._notice = ""  # a short line at the bottom (why a barricade was refused)
        self._notice_until = 0  # pygame ticks
        # Build mode (#62): the queue of tiles to build and the walk through it.
        self.build = BuildSession()
        self._mirror_grid: NavGrid | None = None  # see `_walk_grid`
        self._mirror_cells: frozenset[Cell] = frozenset()
        self._build_overlay: BuildOverlay | None = None

    def _bind_barricade_rules(self) -> None:
        """The rules the queue checks a tile with: the offline room's own (which also starts its match here), online a copy of the server's
        barricades (`set_barricades`)."""
        if self.game.mode == Mode.OFFLINE:
            self._barricade_rules = self._room.barricades
            self._barricade_rules.bind(self.navigator)
            self._room.reset_match()  # a restarted match: whole base, wave 1, no coins
        else:
            self._barricade_rules = Barricades(keep_routes=False)  # reads the map only
            self._barricade_rules.bind(self.navigator)

    def _build_death_ui(self) -> None:
        # A gray wash + "YOU DIED" + buttons, drawn over the live game while dead.
        # Positioned by fraction of the logical size so it fits any window
        # (fullscreen or the tiled test harness).
        screen = Transform((0, 0), self.game.size)
        w, h = self.game.size
        # Light gray overlay so the dead player's whole view reads as "downed".
        self._tint = pygame.Surface((w, h), pygame.SRCALPHA)
        self._tint.fill((120, 120, 120, 110))
        self._spectate_font = pygame.font.Font(None, max(20, h // 24))

        self._death_panel = PanelManager(starting_tab="death")
        self._death_panel.add_object(
            "death",
            "title",
            TextObject(
                screen,
                ("CENTER", int(h * 0.28)),
                "YOU DIED",
                pygame.font.Font(None, max(36, h // 12)),
                Red,
            ),
        )

        def button(label, y) -> ShapeButton:
            return ShapeButton(
                screen,
                ("CENTER", int(h * y)),
                (min(360, w - 40), 60),
                normal_color=Green,
                hover_color=Red,
                text=label,
                text_size=32,
            )

        self._respawn_button = button("RESPAWN", 0.42)
        self._restart_button = button("RESTART", 0.55)
        self._mainmenu_button = button("MAIN MENU", 0.68)
        self._death_panel.add_object("death", "respawn", self._respawn_button)
        self._death_panel.add_object("death", "restart", self._restart_button)
        self._death_panel.add_object("death", "mainmenu", self._mainmenu_button)

    def _build_pause_ui(self) -> None:
        # A top-left pause button (drawn during active play) and the panel it
        # opens: CONTINUE resumes, MAIN MENU leaves to the title menu. Sized/placed
        # by fraction of the logical window so it fits any resolution.
        w, h = self.game.size
        side = max(56, h // 12)
        margin = max(16, h // 36)
        self._pause_rect = pygame.Rect(margin, margin, side, side)

        screen = Transform((0, 0), self.game.size)

        def button(label, y) -> ShapeButton:
            return ShapeButton(
                screen,
                ("CENTER", int(h * y)),
                (min(360, w - 40), 60),
                normal_color=Green,
                hover_color=Red,
                text=label,
                text_size=32,
            )

        self._pause_panel = PanelManager(starting_tab="pause")
        self._pause_panel.add_object(
            "pause",
            "title",
            TextObject(
                screen,
                ("CENTER", int(h * 0.30)),
                "PAUSED",
                pygame.font.Font(None, max(48, h // 9)),
                White,
            ),
        )
        self._continue_button = button("CONTINUE", 0.47)
        self._pause_mainmenu_button = button("MAIN MENU", 0.60)
        self._pause_panel.add_object("pause", "continue", self._continue_button)
        self._pause_panel.add_object("pause", "mainmenu", self._pause_mainmenu_button)

    def _build_core_ui(self) -> None:
        # The base's HP bar (top center) and, once the base falls, the BASE DESTROYED
        # screen. Sized by fraction of the logical window like the other panels.
        w, h = self.game.size
        bar_w = min(560, int(w * 0.36))
        bar_h = max(22, h // 30)
        self._core_bar = pygame.Rect((w - bar_w) // 2, max(10, h // 80), bar_w, bar_h)
        self._core_font = pygame.font.Font(None, max(20, bar_h - 4))
        screen = Transform((0, 0), self.game.size)
        self._game_over_panel = PanelManager(starting_tab="game_over")
        self._game_over_panel.add_object(
            "game_over",
            "title",
            TextObject(
                screen,
                ("CENTER", int(h * 0.28)),
                "BASE DESTROYED",
                pygame.font.Font(None, max(36, h // 12)),
                Red,
            ),
        )
        self._game_over_panel.add_object(
            "game_over",
            "wave",
            TextObject(
                screen,
                ("CENTER", int(h * 0.40)),
                "Wave reached: 0",
                pygame.font.Font(None, max(28, h // 18)),
                White,
            ),
        )
        self._game_over_panel.add_object(
            "game_over",
            "time",
            TextObject(
                screen,
                ("CENTER", int(h * 0.48)),
                "Time survived: 0:00",
                pygame.font.Font(None, max(28, h // 18)),
                White,
            ),
        )
        self._game_over_menu_button = ShapeButton(
            screen,
            ("CENTER", int(h * 0.62)),
            (min(360, w - 40), 60),
            normal_color=Green,
            hover_color=Red,
            text="MAIN MENU",
            text_size=32,
        )
        self._game_over_panel.add_object(
            "game_over", "mainmenu", self._game_over_menu_button
        )

    def _build_shop_ui(self) -> None:
        w, h = self.game.size
        items = tuple(
            i for i in SHOP_ITEMS if i != "repair" or self.core_rect is not None
        )
        font_h = max(28, h // 14)
        self._wave_font = pygame.font.Font(None, font_h)
        self._wave_note_font = pygame.font.Font(None, max(22, font_h * 2 // 3))
        top = self._core_bar.bottom + 10 if self.core_rect is not None else 12
        self._wave_top = top
        self._coin_font = pygame.font.Font(None, max(26, h // 20))
        self._coin_pos = (self._pause_rect.left, self._pause_rect.bottom + 12)
        # The shop starts under the HUD's text: the coins and gun line, and the barricades line.
        self.hud_bottom = (
            self._coin_pos[1]
            + self._coin_font.get_height()
            + 8
            + self._wave_note_font.get_height()
            + 10
        )
        self._shop = ShopPanel(
            self.game.size, items, touch=is_touch(), top=self.hud_bottom
        )
        # The SHOP button sits under the wave line and its countdown while there is a break.
        self._shop.place_open_button(
            top + font_h + self._wave_note_font.get_height() + 14
        )

    @staticmethod
    def format_survived(milliseconds: int) -> str:
        """The time survived as m:ss (h:mm:ss from an hour)."""
        minutes, seconds = divmod(milliseconds // 1000, 60)
        hours, minutes = divmod(minutes, 60)
        if hours:
            return f"{hours}:{minutes:02d}:{seconds:02d}"
        return f"{minutes}:{seconds:02d}"

    @staticmethod
    def _grayscale(surface: pygame.Surface) -> pygame.Surface:
        try:
            return pygame.transform.grayscale(surface)
        except (AttributeError, ValueError, pygame.error):
            faded = surface.copy()  # fallback: darken if grayscale isn't available
            faded.fill((110, 110, 110, 255), special_flags=pygame.BLEND_RGB_MULT)
            return faded

    def _build_roster(self) -> None:
        # Top-right list of everyone in the room: a small character icon + name.
        # Each entry caches an alive and a grayed name/icon; _draw_roster picks per
        # the live alive state. Membership is NOT fixed — players leave (handled in
        # remove_player) and join in progress (_ensure_remote_player) — so both
        # paths keep this list in sync via _make_roster_entry.
        h = self.game.size[1]
        self._roster_icon_size = max(28, h // 18)
        self._roster_font = pygame.font.Font(None, max(18, h // 28))
        self._roster = [self._make_roster_entry(info) for info in self._room]

    def _make_roster_entry(self, info) -> dict:
        # `info` is anything carrying id/character_name/name (a PlayerInfo or a
        # Player entity). Builds the cached surfaces a roster row draws from.
        image = self.game.assets.get_image(f"char_{info.character_name}_idle")
        size = (self._roster_icon_size, self._roster_icon_size)
        icon = pygame.transform.smoothscale(image, size)
        return {
            "id": info.id,
            "icon": icon,
            "icon_dead": self._grayscale(icon),
            "name": self._roster_font.render(info.name, True, White),
            "name_dead": self._roster_font.render(info.name, True, Gray),
        }

    def _draw_roster(self, window) -> None:
        right = self.game.size[0] - 12
        y = 12
        for row in self._roster:
            alive = self._alive_by_id.get(row["id"], True)
            icon = row["icon"] if alive else row["icon_dead"]
            name = row["name"] if alive else row["name_dead"]
            window.blit(icon, (right - icon.get_width(), y))
            window.blit(
                name,
                (
                    right - icon.get_width() - 8 - name.get_width(),
                    y + (icon.get_height() - name.get_height()) // 2,
                ),
            )
            y += icon.get_height() + 6

    @property
    def _info(self) -> PlayerInfo:
        info = self.game.player_info
        assert info is not None, "a gameplay scene needs the local player's info"
        return info

    @property
    def _room(self) -> Room:
        room = self._info.room
        assert room is not None, "the local player must be in a room in-world"
        return room

    def _base_number(self) -> int:
        base_number = self._info.base_number
        assert base_number is not None, "the room assigns a base before play"
        return base_number

    # World surface read by entities (see module docstring).

    @property
    def assets(self) -> AssetManager:
        return self.game.assets

    @property
    def keys(self) -> pygame.key.ScancodeWrapper:
        return self.game.keys

    # Loop hooks (driven by Game while this scene is active)

    def handle_event(self, event) -> None:
        if self._game_over_ms is not None:
            mouse = self.game.mouse.position
            self._game_over_panel.handle_event(event, mouse)
            if self._game_over_menu_button.is_clicked(event, mouse):
                self._main_menu()
            return
        if self._paused:
            self._handle_pause_panel(event)
            return
        if self._pause_button_pressed(event):
            self._paused = True
            return
        if self.player.alive:
            if self._handle_shop_event(event):
                return
            if self._handle_build_mouse(event):
                return
            self.controls.handle_event(event)
            self._handle_touch_buttons()
        elif self._showing_death_panel:
            self._handle_death_panel(event)
        else:
            self._handle_spectate(event)

    def _handle_touch_buttons(self) -> None:
        if self.controls.take_build_request():
            self.toggle_build()
        tap = self.controls.take_tap()
        if tap is not None:
            self.tap_tile(self._cell_at(tap))
        if self.controls.take_weapon_request():
            self.cycle_weapon(1)
        if self.controls.take_ready_request():
            self.toggle_ready()

    def _pause_button_pressed(self, event) -> bool:
        # Pause is offered only during active play; the death screen has its own
        # menu. Touch taps arrive as MOUSEBUTTONDOWN on Android (SDL emulation).
        return (
            self.player.alive
            and event.type == pygame.MOUSEBUTTONDOWN
            and self._pause_rect.collidepoint(event.pos)
        )

    def _handle_shop_key(self, key) -> bool:
        """Tab toggles the shop; the number keys buy the row with that number while it is open
        and pick a weapon otherwise (1: pistol, 2: machine gun, 3: shotgun). True if the key
        was one of these."""
        if key == SHOP_KEY:
            self.toggle_shop()
            return True
        keys = _NUMBER_KEYS[: max(len(self._shop.items), len(WEAPON_ORDER))]
        if key not in keys:
            return False
        index = keys.index(key)
        if self.shop_open:
            if index < len(self._shop.items):
                self.buy(self._shop.items[index])
        elif index < len(WEAPON_ORDER):
            self.select_weapon(WEAPON_ORDER[index])
        return True

    def _handle_action_key(self, key) -> bool:
        """B toggles build mode, N is ready for the next wave. True if the key was one of
        these."""
        if key == pygame.K_b:
            self.toggle_build()
        elif key == pygame.K_n:
            self.toggle_ready()
        else:
            return False
        return True

    def _handle_shop_event(self, event) -> bool:
        """The shop's keys and clicks while the player is alive; True if it took the event
        (so the gun does not fire at a click on the panel)."""
        if event.type == pygame.KEYDOWN:
            return self._handle_action_key(event.key) or self._handle_shop_key(
                event.key
            )
        if event.type == pygame.MOUSEWHEEL:
            self._wheel_weapon(event.y)
            return True
        if not self.in_break:
            return False
        action = self._shop.handle_event(
            event, self.game.mouse.position, self.shop_open
        )
        if action == shop_panel.OPEN:
            self.open_shop()
        elif action == shop_panel.CLOSE:
            self.close_shop()
        elif action is not None:
            self.buy(action)
        # Only presses are swallowed: a release (mouse or finger) always reaches the
        # controls, so a held trigger or joystick can never stay stuck.
        if event.type == pygame.MOUSEBUTTONDOWN:
            return self._shop.covers(event.pos, self.shop_open)
        if event.type in (pygame.FINGERDOWN, pygame.FINGERMOTION):
            # Finger positions are 0..1 over the window; SDL also sends the emulated mouse event.
            w, h = self.game.size
            return self._shop.covers((event.x * w, event.y * h), self.shop_open)
        return False

    def _handle_pause_panel(self, event) -> None:
        mouse = self.game.mouse.position
        self._pause_panel.handle_event(event, mouse)
        if self._continue_button.is_clicked(event, mouse):
            self._paused = False
        elif self._pause_mainmenu_button.is_clicked(event, mouse):
            self._main_menu()

    def _count_down_break(self) -> None:
        """Online the server sent how long the break lasts and the countdown runs here, even
        while paused (the server's clock does not stop). Offline the room counts it."""
        if self.game.mode == Mode.ONLINE and self.break_ms > 0:
            self.break_ms = max(0.0, self.break_ms - self.game.clock.get_time())
            if self.break_ms == 0:
                self.close_shop()

    def update(self) -> None:
        # Clamp the timestep: a long frame (the first in-world frame, or any fps
        # dip on mobile) must not teleport entities through walls or destabilise
        # the mob velocity integrator (diverges past dt=2). See MAX_DELTA_TIME.
        self.delta_time = min(self.game.clock.get_time() * 0.001 * FPS, MAX_DELTA_TIME)
        self.mouse_position = self.game.mouse.position

        self._count_down_break()
        if self._paused:
            return  # frozen: skip world sim, networking, and spawning while paused
        if self._game_over_ms is not None:
            return  # the base fell: the world stays as it was under the end screen

        if self._was_alive and not self.player.alive:
            # Just died: surface the death panel and start the respawn cooldown.
            self._showing_death_panel = True
            self._spectate_index = 0
            self._death_time = pygame.time.get_ticks()
            self._respawn_secs_shown = -1
            self.close_shop()
            self.build.leave()  # a downed player builds nothing; the queue goes with them
            self.build.stop_working()
            self.build.queue.clear()
            self.player.auto_move = Vec()
        self._was_alive = self.player.alive
        self._alive_by_id[self._info.id] = self.player.alive  # for roster

        # Rebuild the mob grid from this frame's positions before anyone moves;
        # mob avoidance queries it instead of scanning every other mob.
        self.mob_grid = SpatialGrid.of(self.mobs, AVOID_RADIUS)
        for entity in (*self.players, *self.mobs, *self.bullets, *self.effects):
            entity.update()
        # Drop only the local player on death (they switch to spectate); keep
        # remote corpses in the list so they respawn in place and so set_player_alive
        # can keep them marked dead (mobs ignore them, can't be spectated).
        self.players[:] = [p for p in self.players if p.alive or not p.is_local]
        self.mobs[:] = [m for m in self.mobs if m.alive]
        self.bullets[:] = [b for b in self.bullets if b.alive]
        self.effects[:] = [e for e in self.effects if e.alive]

        if self.player.alive:
            self.controls.build_on = self.build.active
            self.controls.build_queued = len(self.build.queue)
            self.controls.weapon_slot = WEAPON_ORDER.index(self.player.weapon) + 1
            self.controls.ready_visible = self.in_break
            self.controls.ready_on = self.local_ready
            self.camera.follow(self.player.rect)
            self.player.is_shooting = (
                self.controls.is_firing() and not self.build.active
            )
            self.shoot()
            self.player.aim()
            self._tick_build()
            self.player.update_movement()
        else:
            self._update_death_ui()  # respawn-timer button state
            self._update_spectate()  # dead: ride a team-mate's view

        if self.game.mode == Mode.ONLINE:
            # Send our absolute position (not a delta) so a dropped packet can't
            # permanently desync us on the other clients — each update is truth.
            # alive lets the server stop steering mobs toward us once we die.
            self.game.client.send(
                Command.UPDATE_PLAYER,
                [
                    self._info.id,
                    self.player.rect.center,
                    self.player.angle,
                    self.player.alive,
                ],
            )
        elif self.game.mode == Mode.OFFLINE:
            waves = self._room.waves
            self._room.update(
                self.spawn_mob,
                self.game.clock.get_time(),
                sum(1 for mob in self.mobs if mob.alive),
            )
            self.set_wave(waves.wave, math.ceil(waves.break_left_ms))
            self.set_ready(*self._room.ready_status())
            if self.core_rect is not None:
                self._room.survived_ms += self.game.clock.get_time()
                if self._room.core_destroyed:
                    self.game_over(int(self._room.survived_ms))

    def debug_lines(self) -> list[str]:
        """F1: what the match holds."""
        return [
            f"Players: {len(self.players)}, zombies: {len(self.mobs)}",
            f"Bullets: {len(self.bullets)}, walls: {len(self.walls)}",
        ]

    def debug_panel_manager(self) -> PanelManager | None:
        """The pause or death panel while it is on screen, for the engine's F2
        outlines and F1 lines; None while playing."""
        if self._game_over_ms is not None:
            return self._game_over_panel
        if self._paused:
            return self._pause_panel
        if not self.player.alive and self._showing_death_panel:
            return self._death_panel
        return None

    def draw_debug_borders(self) -> None:
        """F2: outlines the match's sprites (the engine can't find them: they are
        drawn through the camera) and the pause button. Called only while F2 is on."""
        window, camera = self.game.window, self.camera
        if not self._paused and self.player.alive:
            hovered = self._pause_rect.collidepoint(self.game.mouse.position)
            Debug.draw_rect(
                window,
                self._pause_rect,
                Debug.HOVER_COLOR if hovered else Debug.GIZMO_COLOR,
                "pause button" if hovered else None,
                2 if hovered else 1,
            )
        for wall in self.walls:
            wall.draw_rect(window)
        for mob in self.mobs:
            mob.draw_rects(window, camera)
        for player in self.players:
            player.draw_rects(window, camera)
        for bullet in self.bullets:
            Debug.draw_rect(window, camera.apply(bullet.rect), BULLET_BORDER_COLOR)

    def draw(self) -> None:
        window, camera = self.game.window, self.camera

        camera.draw(window, [self.map])
        if self.core_rect is not None:
            self._draw_core(window)
        camera.draw(window, self.barricade_sprites.values())
        camera.draw(window, self.mobs)
        camera.draw(window, self.players)
        camera.draw(window, self.bullets)
        camera.draw(window, self.effects)

        for barricade in self.barricade_sprites.values():
            barricade.draw_health_bar(window, camera)
        for mob in self.mobs:
            mob.draw_name(window, camera)
            mob.draw_health_bar(window, camera)

        for player in self.players:
            player.draw_name(window, camera)
            player.draw_health_bar(window, camera)

        if self.core_rect is not None:
            self._draw_core_label(window)  # above the zombies standing on the base
        if self.build.active or self.build.queue:
            self._draw_build(window, camera)

        self._draw_screen_state(window)
        self._draw_roster(window)  # always on top, readable in any state
        if self.core_rect is not None:
            self._draw_core_bar(window)
        self._draw_boss_bar(window)
        self._draw_hud(window)

    def _draw_screen_state(self, window) -> None:
        # What covers the world: the end screen, the pause screen, the death screen, or (alive)
        # the touch controls, the pause button and the shop.
        if self._game_over_ms is not None:
            window.blit(self._tint, (0, 0))
            self._game_over_panel.draw(window)
        elif self._paused:
            self._draw_pause_ui(window)
        elif self.player.alive:
            self.controls.draw(window)  # touch HUD (no-op on desktop); hidden when dead
            self._draw_pause_button(window)
            if self.shop_open:
                self._shop.draw(window)
            elif self.in_break:
                self._shop.draw_open_button(window)
        else:
            self._draw_death_ui(window)

    def _draw_hud(self, window) -> None:
        # The wave (top center, under the base's bar), and the coins under the pause button.
        centerx = self.game.size[0] // 2
        if self.wave:
            if self.in_break:
                title = f"WAVE {self.wave} CLEARED"
                note = (
                    f"Next wave in {math.ceil(self.break_ms / 1000)} s"
                    f"   Ready {self.ready_count}/{self.ready_total}"
                )
            else:
                title, note = f"WAVE {self.wave}", None
            top = self._wave_top
            if self._boss() is not None:
                top = self._boss_bar_rect().bottom + 8  # under the boss's bar
            for text, font, color in (
                (title, self._wave_font, Yellow if self.in_break else White),
                (note, self._wave_note_font, White),
            ):
                if text is None:
                    continue
                label = font.render(text, True, color)
                shadow = font.render(text, True, (20, 20, 20))
                spot = label.get_rect(midtop=(centerx, top))
                window.blit(shadow, spot.move(2, 2))
                window.blit(label, spot)
                top = spot.bottom + 2
        coins = self._coin_font.render(str(self.coins), True, Yellow)
        shadow = self._coin_font.render(str(self.coins), True, (20, 20, 20))
        x, y = self._coin_pos
        radius = coins.get_height() // 2
        pygame.draw.circle(window, Yellow, (x + radius, y + radius), radius)
        pygame.draw.circle(window, (150, 110, 0), (x + radius, y + radius), radius, 2)
        window.blit(shadow, (x + 2 * radius + 10, y + 2))
        window.blit(coins, (x + 2 * radius + 8, y))
        gun = self._wave_note_font.render(
            WEAPONS[self.player.weapon].label, True, White
        )
        gun_shadow = self._wave_note_font.render(
            WEAPONS[self.player.weapon].label, True, (20, 20, 20)
        )
        gun_at = gun.get_rect(
            midleft=(x + 2 * radius + 8 + coins.get_width() + 24, y + radius)
        )
        window.blit(gun_shadow, gun_at.move(2, 2))
        window.blit(gun, gun_at)
        if not is_touch():  # on a phone the build button shows the count
            text = self._build_hint()
            line = self._wave_note_font.render(text, True, White)
            shadow = self._wave_note_font.render(text, True, (20, 20, 20))
            at = (x, y + coins.get_height() + 8)
            window.blit(shadow, (at[0] + 2, at[1] + 2))
            window.blit(line, at)
        if self._notice and pygame.time.get_ticks() < self._notice_until:
            line = self._wave_note_font.render(self._notice, True, White)
            shadow = self._wave_note_font.render(self._notice, True, (20, 20, 20))
            rect = line.get_rect(midbottom=(centerx, self.game.size[1] - 24))
            window.blit(shadow, rect.move(2, 2))
            window.blit(line, rect)

    def _draw_core(self, window) -> None:
        # The shared base: an outline over the map's 2x2 pad, so it reads as the thing
        # to protect (its label is drawn last, above the zombies: _draw_core_label).
        assert self.core_rect is not None
        rect = self.camera.apply(self.core_rect)
        pygame.draw.rect(window, White, rect.inflate(8, 8), 4, border_radius=10)

    def _draw_core_label(self, window) -> None:
        assert self.core_rect is not None
        rect = self.camera.apply(self.core_rect)
        label = self._core_font.render("BASE", True, White)
        shadow = self._core_font.render("BASE", True, (20, 20, 20))
        spot = label.get_rect(midbottom=(rect.centerx, rect.top - 8))
        window.blit(shadow, spot.move(2, 2))
        window.blit(label, spot)

    def _draw_core_bar(self, window) -> None:
        self._draw_bar(
            window,
            self._core_bar,
            self.core_hp,
            CORE_MAX_HP,
            f"BASE  {max(0, self.core_hp)} / {CORE_MAX_HP}",
        )

    def _boss(self) -> Mob | None:
        """The living boss, if there is one."""
        return next((m for m in self.mobs if m.alive and m.kind == "boss"), None)

    def _boss_bar_rect(self) -> pygame.Rect:
        """Where the boss's bar goes: under the base's (at the top on a map with no base)."""
        if self.core_rect is None:
            return self._core_bar
        return self._core_bar.move(0, self._core_bar.height + 16)

    def _draw_boss_bar(self, window) -> None:
        boss = self._boss()
        if boss is None:
            return
        self._draw_bar(
            window,
            self._boss_bar_rect(),
            boss.hp,
            boss.max_hp,
            f"BOSS  {max(0, round(boss.hp))} / {round(boss.max_hp)}",
        )

    def _draw_bar(self, window, bar, hp, max_hp, text) -> None:
        ratio = max(0.0, min(1.0, hp / max_hp))
        pygame.draw.rect(window, (20, 20, 20), bar.inflate(8, 8), border_radius=8)
        color = Green if ratio > 0.5 else Yellow if ratio > 0.25 else Red
        fill = bar.copy()
        fill.width = round(bar.width * ratio)
        if fill.width:
            pygame.draw.rect(window, color, fill, border_radius=5)
        label = self._core_font.render(text, True, White)
        window.blit(label, label.get_rect(center=bar.center))

    def _draw_pause_button(self, window) -> None:
        r = self._pause_rect
        chip = pygame.Surface(r.size, pygame.SRCALPHA)
        pygame.draw.rect(chip, (0, 0, 0, 130), chip.get_rect(), border_radius=8)
        bar_w = max(4, r.width // 7)
        bar_h = r.height // 2
        top = (r.height - bar_h) // 2
        cx = r.width // 2
        pygame.draw.rect(chip, White, (cx - 2 * bar_w, top, bar_w, bar_h))
        pygame.draw.rect(chip, White, (cx + bar_w, top, bar_w, bar_h))
        window.blit(chip, r.topleft)

    def _draw_pause_ui(self, window) -> None:
        window.blit(self._tint, (0, 0))  # reuse the gray wash to dim the world
        self._pause_panel.draw(window)

    # Death / spectator

    def _respawn_remaining_ms(self) -> int:
        return max(0, RESPAWN_DELAY - (pygame.time.get_ticks() - self._death_time))

    def _update_death_ui(self) -> None:
        # Gate the respawn button behind the cooldown and show the countdown.
        remaining = self._respawn_remaining_ms()
        ready = remaining == 0
        self._respawn_button.set_enabled(ready)
        secs = 0 if ready else remaining // 1000 + 1
        if secs != self._respawn_secs_shown:
            self._respawn_secs_shown = secs
            self._respawn_button.set_label("RESPAWN" if ready else f"RESPAWN ({secs})")

    def _living_players(self) -> list:
        return [p for p in self.players if p.alive]

    def _update_spectate(self) -> None:
        # Follow a living team-mate (cycled by _handle_spectate); if everyone is
        # down, sit on our own corpse.
        living = self._living_players()
        if living:
            self._spectate_index %= len(living)
            self._view_target = living[self._spectate_index]
        else:
            self._view_target = self.player
        self.camera.follow(self._view_target.rect)

    def _handle_death_panel(self, event) -> None:
        mouse = self.game.mouse.position
        self._death_panel.handle_event(event, mouse)
        if self._respawn_button.is_clicked(event, mouse):
            self._respawn()
        elif self._restart_button.is_clicked(event, mouse):
            self._restart_match()
        elif self._mainmenu_button.is_clicked(event, mouse):
            self._main_menu()

    def _handle_spectate(self, event) -> None:
        if event.type != pygame.KEYDOWN:
            return
        living = self._living_players()
        if event.key in (pygame.K_LEFT, pygame.K_a) and living:
            self._spectate_index = (self._spectate_index - 1) % len(living)
        elif event.key in (pygame.K_RIGHT, pygame.K_d) and living:
            self._spectate_index = (self._spectate_index + 1) % len(living)
        elif event.key in (pygame.K_SPACE, pygame.K_RETURN):
            self._respawn()
        elif event.key == pygame.K_r:
            self._main_menu()

    def _respawn(self) -> None:
        # Revive at our spawn base, full HP, motion cleared, and rejoin the active
        # players list (we were pruned on death). Online, the next UPDATE_PLAYER
        # carries alive=True so the server re-targets mobs and team-mates see us.
        if self._respawn_remaining_ms() > 0:
            return  # still on cooldown
        player = self.player
        player.alive = True
        player.set_hp(player.max_hp)
        player.is_shooting = False
        player.velocity = Vec()
        player.delta = Vec()
        player.knockback = Vec()
        player.update_position(
            self._clear_of_crates(self.map.spawn_points[self._base_number()])
        )
        if player not in self.players:
            self.players.append(player)
        self._showing_death_panel = False
        self._was_alive = True

    def _restart_match(self) -> None:
        # Fresh match: Game.start() builds a brand-new GameplayScene — map
        # re-rendered, mobs/bullets/effects cleared, the local player back at its
        # base at full HP. The old (dead) scene is dropped.
        self.game.start()

    def _main_menu(self) -> None:
        # The in-game MAIN MENU button: leave the match (notifying the server in
        # online play so we don't leave a frozen avatar behind) and go to the
        # title menu — to_lobby=False keeps this button on the main menu even in
        # multiplayer, unlike Esc/back which returns to the lobby hub.
        self.game.leave_match(to_lobby=False)

    def _draw_death_ui(self, window) -> None:
        window.blit(self._tint, (0, 0))  # gray wash whenever dead
        if self._showing_death_panel:
            self._death_panel.draw(window)
        else:
            name = getattr(self._view_target, "name", "")
            remaining = self._respawn_remaining_ms()
            respawn = (
                "respawn" if remaining == 0 else f"respawn ({remaining // 1000 + 1})"
            )
            hint = (
                f"Spectating {name}    Left/Right: switch    "
                f"Space: {respawn}    R: room    Esc: menu"
            )
            surface = self._spectate_font.render(hint, True, White)
            top = 18 if self.core_rect is None else self._core_bar.bottom + 14
            if self._boss() is not None:
                top = self._boss_bar_rect().bottom + 14
            window.blit(
                surface, (self.game.size[0] // 2 - surface.get_width() // 2, top)
            )

    # Gameplay actions (called by the loop + Game's network message router)

    def shoot(self) -> None:
        if self.player.is_shooting:
            if self.game.mode == Mode.ONLINE:
                self.game.client.send(Command.SHOOT, self.player.id)
            elif self.game.mode == Mode.OFFLINE:
                self.player.shoot()

    def select_weapon(self, weapon: str) -> None:
        """Take `weapon` in hand if the local player owns it: the server decides online (its
        WEAPON message changes the gun), the offline room itself otherwise."""
        counts = self.upgrades.get(self.player.id, economy.NO_PURCHASES)
        if weapon not in economy.owned_weapons(counts) or weapon == self.player.weapon:
            return
        if self.game.mode == Mode.ONLINE:
            self.game.client.send(Command.SET_WEAPON, weapon)
        elif self._room.economy.equip(self._info.id, weapon):
            self.set_weapon(self._info.id, weapon)

    def cycle_weapon(self, step: int) -> None:
        """The next (`step` 1) or previous (-1) weapon the local player owns, wrapping round."""
        counts = self.upgrades.get(self.player.id, economy.NO_PURCHASES)
        owned = economy.owned_weapons(counts)
        index = owned.index(self.player.weapon) if self.player.weapon in owned else 0
        self.select_weapon(owned[(index + step) % len(owned)])

    def _wheel_weapon(self, y: int) -> None:
        """A wheel turn: one gun by the sign of `y`; a sideways scroll (y 0) does nothing and
        turns closer than WEAPON_WHEEL_DEBOUNCE_MS to the last one are dropped."""
        now = pygame.time.get_ticks()
        if y == 0 or now - self._wheel_ms < WEAPON_WHEEL_DEBOUNCE_MS:
            return
        self._wheel_ms = now
        self.cycle_weapon(1 if y > 0 else -1)

    def set_weapon(self, player_id: int, weapon: str) -> None:
        """The weapon in a player's hand (the server's word online): their gun and pose follow."""
        self.weapons[player_id] = weapon
        player = (
            self.player
            if player_id == self.player.id
            else self.players.get_player_with_id(player_id)
        )
        if player:  # a remote player we have not seen yet gets it when first seen
            player.set_weapon(weapon)

    def play_sfx(self, key: str, position) -> None:
        """Plays combat sound `key` made at `position`, quieter the farther it is
        from the player whose view the camera shows: the local player, or the
        one being spectated after death (config/sfx.yaml)."""
        distance = (Vec(position) - Vec(self._view_target.position)).length()
        self.game.combat_sfx.play(key, distance)

    def hit_core(self, damage: int) -> None:
        """An offline zombie hits the base (online the server does, see set_core_hp)."""
        self._room.damage_core(damage)
        self.core_hp = self._room.core_hp

    def set_core_hp(self, hp: int) -> None:
        """The server's value of the base's HP."""
        self.core_hp = hp
        self._refresh_shop()

    def game_over(self, survived_ms: int) -> None:
        """The base is destroyed: show the end screen with the time the match lasted.
        The server's GAME_OVER online; the offline match calls it itself."""
        if self._game_over_ms is not None:
            return  # already over (a repeated message)
        self._game_over_ms = survived_ms
        logger.info(
            "Match over: wave %d reached, survived %s",
            self.wave,
            self.format_survived(survived_ms),
        )
        self.build.leave()
        self.build.stop_working()
        self.player.auto_move = Vec()
        self.core_hp = 0
        self.player.is_shooting = False
        self.break_ms = 0.0  # the base fell: no "wave cleared" over the end screen
        self.close_shop()
        self._game_over_panel["game_over"]["wave"].set_text(
            f"Wave reached: {self.wave}"
        )
        time_text = self._game_over_panel["game_over"]["time"]
        time_text.set_text(f"Time survived: {self.format_survived(survived_ms)}")

    def spawn_mob(self, mob_info) -> None:
        # The server answers every JOIN_GAME for a running match with one SPAWN
        # per live mob, so a mob we already have is refreshed, not added twice
        # (a copy would outlive its KILL_MOB).
        known = self.mobs.get_mob_from_id(mob_info.id)
        if known is not None:
            known.target_position = Vec(mob_info.position)
            known.set_hp(mob_info.hp)
            return
        mob = self.mobs.add_mob(mob_info)
        # Online, the server drives mob movement and we follow; offline the mob
        # runs its own AI.
        mob.is_network = self.game.mode == Mode.ONLINE

    def hit_mob(self, mob, damage, shooter) -> None:
        # Online the server owns mob HP, so just report the hit, and only for our own
        # bullets: every client flies every player's bullets, so the server hears of a hit
        # from the shooter alone, and that is who a kill pays. Offline we apply it locally
        # (and keep the old hit-stun) and pay the kill ourselves.
        if self.game.mode == Mode.ONLINE:
            if shooter.is_local:
                self.game.client.send(Command.HIT_MOB, (mob.id, damage))
            return
        was_alive = mob.alive  # a bullet can still meet a zombie killed this frame
        mob.velocity = Vec(0, 0)
        mob.lose_hp(damage)
        if was_alive and not mob.alive:
            self.set_coins(
                self._room.economy.earn(self._info.id, kind_of(mob.kind).coins)
            )

    # The wave loop (the server's messages online, the offline room's state otherwise)

    @property
    def in_break(self) -> bool:
        return self.break_ms > 0

    def set_wave(self, wave: int, break_ms: int) -> None:
        """The wave being fought (or just cleared, in a break) and the milliseconds of the
        break left. A new wave counts toward the player's best."""
        new_wave = wave != self.wave
        self.wave, self.break_ms = wave, float(break_ms)
        if new_wave and wave > 0:
            self.game.record_wave(wave)
        if not self.in_break:
            self.close_shop()
            self.local_ready = False
            self.ready_count = self.ready_total = 0

    def set_ready(self, ready_ids: Collection[int], total: int) -> None:
        """Who is ready to skip the break (player ids), of the `total` living players. This
        player's own ready (the lit button) is whether the server lists them."""
        self.ready_count, self.ready_total = len(ready_ids), total
        self.local_ready = self._info.id in ready_ids

    def toggle_ready(self) -> None:
        """N (or the touch button): mark this player ready for the next wave, or take it back.
        Only a break has one to skip. Online the server decides and tells the room the count;
        offline the one player's ready starts the wave on the next update."""
        if not self.in_break or not self.player.alive:
            return
        wanted = not self.local_ready
        if self.game.mode == Mode.ONLINE:
            # The lit button and the count are the server's word (WAVE_READY), not our guess.
            self.game.client.send(Command.SET_WAVE_READY, wanted)
        else:
            self._room.set_wave_ready(self._info.id, wanted)
            self.set_ready(*self._room.ready_status())

    def set_coins(self, coins: int) -> None:
        self.coins = coins
        self._refresh_shop()

    def set_upgrades(self, player_id: int, counts: economy.Counts) -> None:
        """What a player has bought (their gun and health follow it)."""
        self.upgrades[player_id] = counts
        player = (
            self.player
            if player_id == self.player.id
            else self.players.get_player_with_id(player_id)
        )
        if player:  # a remote player we have not seen yet gets them when first seen
            player.set_upgrades(counts)
        if player_id == self.player.id:
            self._refresh_shop()

    def _refresh_shop(self) -> None:
        counts = self.upgrades.get(self.player.id, economy.NO_PURCHASES)
        self._shop.refresh(self.coins, counts, core_full=self.core_hp >= CORE_MAX_HP)

    def open_shop(self) -> None:
        if self.in_break and self.player.alive and not self._paused:
            self.build.leave()  # the shop and build mode are one at a time (the walk waits)
            self.shop_open = True
            self._shop.set_message("", True)
            self._refresh_shop()

    def close_shop(self) -> None:
        self.shop_open = False

    def toggle_shop(self) -> None:
        if self.shop_open:
            self.close_shop()
        else:
            self.open_shop()

    def buy(self, item: str) -> None:
        """Ask for `item`: the server decides online, the room itself offline."""
        if self.game.mode == Mode.ONLINE:
            self.game.client.send(Command.BUY, item)
            return
        reason = self._room.buy(self._info.id, item)
        if not reason:
            self.set_coins(self._room.economy.balance(self._info.id))
            self.set_upgrades(self._info.id, self._room.economy.counts(self._info.id))
            self.set_weapon(self._info.id, self._room.economy.weapon(self._info.id))
            self.core_hp = self._room.core_hp
            self._refresh_shop()
        self.purchase_result(item, reason)

    def purchase_result(self, item: str, reason: str) -> None:
        """The answer to a purchase: "" when it went through, else why not."""
        if reason:
            self._shop.set_message(shop_panel.REFUSALS.get(reason, "Refused"), False)
        else:
            self._shop.set_message(f"Bought: {shop_panel.NAMES.get(item, item)}", True)

    # Build mode (#62)

    def toggle_build(self) -> None:
        """B (or the touch button): build mode on or off. Turning it on resumes the walk
        through a queue that is left; it closes the shop and stops the gun."""
        if not self.player.alive or self._game_over_ms is not None or self._paused:
            return
        if not self.build.active:
            self.close_shop()
        self.build.toggle()
        self.player.auto_move = Vec()

    def leave_build(self) -> None:
        """Esc: build mode off; the queue stays and the walk through it goes on."""
        self.build.leave()
        self.player.auto_move = Vec()

    def _walk_grid(self) -> NavGrid:
        """The map the walk to a queued tile goes round. Offline the navigator's grid holds the
        barricades; online the client's navigator never does (its copy of the server's list is
        read-only, `Barricades.mirror`), so the walk gets a grid with the walls and the
        mirrored crates, rebuilt only when the set of crate tiles changes (a BARRICADES message
        that only lowers a crate's HP leaves it alone)."""
        grid = self.navigator.grid
        if self.game.mode != Mode.ONLINE or not len(self._barricade_rules):
            return grid
        cells = frozenset(
            (column, row) for _id, column, row, _hp in self._barricade_rules.snapshot()
        )
        if self._mirror_grid is None or cells != self._mirror_cells:
            mirror = NavGrid(grid.cols, grid.rows, grid.tile, grid.walls)
            for cell in sorted(cells):
                mirror.add_barricade(cell)  # `mirror` only holds tiles that are open
            self._mirror_grid = mirror
            self._mirror_cells = cells
        return self._mirror_grid

    def _clear_of_crates(self, point) -> Vec:
        """`point`, or, when the player's box there would touch a barricade (a crate on the
        spawn tile), the center of the nearest free tile reached without crossing a wall."""
        box = PLAYER_HIT_RECT.copy()
        box.center = (round(point[0]), round(point[1]))
        if not any(box.colliderect(b.rect) for b in self.barricade_sprites.values()):
            return Vec(point)
        grid = self._walk_grid()
        free = grid.nearest_open_cell(
            grid.cell_of((point[0], point[1])), (point[0], point[1])
        )
        if free is None:  # walled in: nothing better than where the map put them
            return Vec(point)
        return Vec(grid.center_of(free[1] * grid.cols + free[0]))

    def _free_player_of_crates(self) -> None:
        """A crate that appeared on the local player (they joined a match in progress on a
        spawn tile that holds one) puts them on the nearest free tile."""
        player = self.player
        if not player.alive:
            return
        spot = self._clear_of_crates(player.hit_rect.center)
        if spot != Vec(player.hit_rect.center):
            player.update_position(spot)
            player.hit_rect.center = round(spot.x), round(spot.y)

    def _cell_at(self, screen_pos) -> Cell:
        """The tile under a point of the screen."""
        world = self.camera.screen_to_world(screen_pos)
        tile = self.navigator.grid.tile
        return math.floor(world[0] / tile), math.floor(world[1] / tile)

    def _handle_build_mouse(self, event) -> bool:
        """Desktop build mode: a left click queues the tile under the mouse, a right click
        takes a queued tile out. True if it took the click (the gun does not fire); a release
        always reaches the controls, so a held trigger can never stay stuck. On a phone the
        taps come through the controls (`take_tap`)."""
        if (
            not self.build.active
            or is_touch()
            or event.type != pygame.MOUSEBUTTONDOWN
            or event.button not in (1, 3)
        ):
            return False
        self.tap_tile(self._cell_at(event.pos), remove_only=event.button == 3)
        return True

    def tap_tile(self, cell: Cell, remove_only: bool = False) -> None:
        """Queue the tile, or take it out when it is queued already (a tap on a phone, a right
        click with `remove_only`). A refused tile says why and is not queued."""
        if not self.player.alive or not self.build.active:
            return
        if cell in self.build.queue:
            self.build.unqueue_tile(cell)
        elif not remove_only:
            reason = self.queue_refusal(cell)
            if reason:
                self.place_result(reason)
            else:
                self.build.queue_tile(cell, DEFAULT_KIND)

    def queue_refusal(self, cell: Cell) -> str:
        """Why `cell` can't be queued ("" when it can): the rules of the tile itself (the map,
        the base, walls, spawn tiles, barricades), the room's cap counting what is queued
        already. A player or a zombie standing there is no reason: it is checked when the
        tile is built."""
        if cell in self.build.queue:
            return REASON_QUEUED
        reason = self._barricade_rules.refusal(cell)
        if reason:
            return reason
        if len(self._barricade_rules) + len(self.build.queue) >= (
            self._barricade_rules.max_count
        ):
            return REASON_LIMIT
        return ""

    def _build_refusal(self, order: Order) -> str:
        """The check of the tile being built now, on this client's view of the barricades,
        players and zombies ("" when it can be built), and of the purse."""
        reason = self._barricade_rules.refusal(
            order.cell,
            [p.hit_rect for p in self.players if p.alive and p is not self.player],
            [m.hit_rect for m in self.mobs if m.alive],
        )
        if reason:
            return reason
        return "" if self.coins >= order.price else REASON_COINS

    def _tick_build(self) -> None:
        """Once a frame, with the player alive: walk and build through the queue, in build mode
        or not. Moving by hand stops it (B resumes); the shop open holds it."""
        player = self.player
        player.auto_move = Vec()
        if self.shop_open or not self.build.working:
            return
        if self.controls.movement().length_squared():
            self.build.stop_working()
            return
        result = self.build.tick(
            self.delta_time * 1000 / FPS,  # the movement's own clamped step
            self._walk_grid(),
            player.hit_rect.center,
            player.hit_rect,
            self._build_refusal,
        )
        player.auto_move = result.direction
        if result.skipped is not None:
            self.place_result(result.skipped[1])
        if result.done is not None:
            self._build_now(result.done)

    def _build_now(self, order: Order) -> None:
        """The player has finished `order`: build it for real. Online the server decides
        (PLACE_RESULT answers, BARRICADES and COINS follow); offline the room does it here."""
        assert order.kind == "barricade", "only barricades are built so far"
        if self.game.mode == Mode.ONLINE:
            self.game.client.send(Command.PLACE_BARRICADE, list(order.cell))
            return
        reason = self._room.place_barricade(
            self._info.id,
            order.cell,
            [p.hit_rect for p in self.players if p.alive and p is not self.player],
            [m.hit_rect for m in self.mobs if m.alive],
        )
        if not reason:
            self.set_barricades(self._room.barricades.snapshot())
            self.set_coins(self._room.economy.balance(self._info.id))
        self.place_result(reason)

    def _build_hint(self) -> str:
        """The HUD line under the coins: short, so it ends left of the SHOP button."""
        if self.build.active:
            return "Click queues, right click removes"
        queued = len(self.build.queue)
        return f"B: build mode, {queued} queued" if queued else "B: build mode"

    def _draw_build(self, window, camera) -> None:
        if self._build_overlay is None:
            self._build_overlay = BuildOverlay(
                self.game.assets.get_image("tiles_sheet"), self.game.size
            )
        cursor = None
        if self.build.active and not is_touch() and self.player.alive:
            cell = self._cell_at(self.game.mouse.position)
            cursor = (cell, bool(self.queue_refusal(cell)))
        grid = self.navigator.grid
        self._build_overlay.draw(
            window,
            camera,
            self.build,
            grid.tile,
            (grid.cols, grid.rows),
            cursor,
            show_grid=self.build.active,
        )

    def place_result(self, reason: str) -> None:
        """The answer to a placement: "" when it went through, else why not (a short note)."""
        if not reason:
            self._notice = ""
            return
        self._notice = PLACE_REFUSALS.get(reason, "Can't place it there")
        self._notice_until = pygame.time.get_ticks() + 2000

    def set_barricades(self, entries) -> None:
        """Show these barricades, (id, column, row, hp) each, and no others: the server's whole
        list online, the offline room's after every change. Solid tiles join or leave `walls`."""
        wanted = {entry[0]: entry for entry in entries}
        if self.game.mode == Mode.ONLINE:
            self._barricade_rules.mirror(wanted.values())
        for barricade_id in [i for i in self.barricade_sprites if i not in wanted]:
            sprite = self.barricade_sprites.pop(barricade_id)
            sprite.kill()
            self.walls.remove(sprite)
        sheet = self.game.assets.get_image("tiles_sheet")
        for barricade_id, column, row, hp in wanted.values():
            shown = self.barricade_sprites.get(barricade_id)
            if shown is None:
                shown = BarricadeSprite(self, barricade_id, (column, row), hp, sheet)
                self.barricade_sprites[barricade_id] = shown
            shown.hp = hp
        # Walls were gridded once for the map's own; the barricades come and go.
        self.wall_grid = SpatialGrid.of_static(self.walls, max(TILE_WIDTH, TILE_HEIGHT))
        self._free_player_of_crates()

    def barricade_at(self, cell: Cell) -> BarricadeSprite | None:
        """The barricade on `cell` (what an offline zombie's route names)."""
        return next(
            (b for b in self.barricade_sprites.values() if b.cell == cell), None
        )

    def hit_barricade(self, barricade_id: int, damage: int) -> None:
        """An offline zombie hits a barricade (online the server does: BARRICADES)."""
        self._room.barricades.damage(barricade_id, damage)
        self.set_barricades(self._room.barricades.snapshot())

    def update_mobs(self, mobs) -> None:
        for mob_id, position, hp in mobs:
            mob = self.mobs.get_mob_from_id(mob_id)
            if mob:  # ignore ids we've already killed locally
                mob.target_position = Vec(position)
                mob.set_hp(hp)  # server only sends living mobs, so hp > 0 (no kill)

    def update_mob_attacks(self, attacks) -> None:
        """The server's attack state of its zombies: (mob id, code, player id) for each one
        that is winding up or cooling down; any other zombie is chasing. The player id is
        who its hit lands on (NO_PLAYER for the base)."""
        if not self.server_attacks:
            self.server_attacks = True
            for mob in self.mobs:
                mob.attack.reset()  # what this client guessed until now is void
        states = {mob_id: (code, player_id) for mob_id, code, player_id in attacks}
        for mob in self.mobs:
            mob.set_attack_code(*states.get(mob.id, (CODE_CHASE, NO_PLAYER)))

    def kill_mob(self, mob_id) -> None:
        mob = self.mobs.get_mob_from_id(mob_id)
        if mob:
            if mob.alive:  # the server's kill; offline kills sound in set_hp
                self.play_sfx(mob.death_sound, mob.position)
            mob.kill()  # alive = False; pruned from the list next frame

    def _ensure_remote_player(self, player_id) -> Player | None:
        # A player who joined the match in progress is invisible to those already
        # in-world unless we add them on first sight. Their PlayerInfo rides in our
        # synced room copy (server pushes UPDATE_ROOM on join); build a remote,
        # network-driven Player from it the first time a message names their id.
        existing = self.players.get_player_with_id(player_id)
        if existing is not None or player_id == self.player.id:
            return existing
        info = next((p for p in self._room if p.id == player_id), None)
        if info is None:
            return None
        player = self.players.add_player(info, Yellow)
        if player_id in self.upgrades:
            player.set_upgrades(self.upgrades[player_id])
        player.set_weapon(self.weapons.get(player_id, DEFAULT_WEAPON))
        self._alive_by_id.setdefault(player_id, True)
        # Show the late joiner in the top-right roster too (built from the room
        # snapshot, which may predate their join).
        if not any(row["id"] == player_id for row in self._roster):
            self._roster.append(self._make_roster_entry(info))
        return player

    def update_player_position(self, player_id, position: tuple) -> None:
        player = self.players.get_player_with_id(
            player_id
        ) or self._ensure_remote_player(player_id)
        if player:  # may have just left; server can still relay stale updates
            player.target_position = Vec(position)

    def update_player_angle(self, player_id, angle) -> None:
        player = self.players.get_player_with_id(
            player_id
        ) or self._ensure_remote_player(player_id)
        if player:
            player.angle = angle

    def set_player_alive(self, player_id, alive) -> None:
        # Authoritative alive from a player's own client; grays its roster entry
        # and marks the remote Player so mobs stop attacking it and it drops out
        # of the spectate rotation (the local player is driven by its own HP).
        self._alive_by_id[player_id] = alive
        player = self.players.get_player_with_id(player_id)
        if player and not player.is_local:
            was_alive = player.alive
            player.set_alive(alive)  # also swaps to a gray corpse / back on respawn
            if was_alive and not alive:  # not already downed by a local hit
                self.play_sfx(player.death_sound, player.position)
            if alive and not was_alive:
                # Respawn edge: the owner is back at full HP, but UPDATE_PLAYER
                # carries no HP and remotes track it from their own local hit
                # detection — so without this the health bar would keep reading its
                # death-time value (0) on every other client. Reset only on the
                # dead->alive transition, not every frame (which would pin remote
                # HP to full and hide live damage).
                player.set_hp(player.max_hp)

    def remove_player(self, player_id) -> None:
        player = self.players.get_player_with_id(player_id)
        if player:
            self.players.remove(player)
        # Drop them from the top-right roster as well; it was built once, so a
        # player who left used to linger there.
        self._roster = [row for row in self._roster if row["id"] != player_id]
        self._alive_by_id.pop(player_id, None)
