from __future__ import annotations

import os
import pygame
from colorama import Fore
import socket
from dataclasses import dataclass
from enum import StrEnum
from pygame.math import Vector2 as Vec

# Colors
Black = (0, 0, 0)
White = (255, 255, 255)
Red = (255, 0, 0)
Blue = (0, 0, 255)
Yellow = (255, 255, 0)
Gray = (128, 128, 128)
Green = (0, 128, 0)
CustomBlue = (72, 218, 233)

SERVER_PREFIX = f"{Fore.CYAN}[SERVER] {Fore.RED}=> {Fore.YELLOW}"

# Window
WINDOW_TITLE = "Standoff"

# UI_REFERENCE_SIZE is the resolution config/panels.yaml was authored against;
# the lobby maps that layout onto the actual window so menus look right at any
# logical resolution.
UI_REFERENCE_SIZE = (1920, 1080)

_TOUCH = bool(os.environ.get("ANDROID_ARGUMENT")) or bool(
    os.environ.get("STANDOFF_TOUCH")
)

# No longer a design/render resolution -- Application's canvas is always
# sized off the real display now (see RENDER_SCALE for the actual
# render-resolution knob). This is just the preferred *windowed* size,
# relevant on desktop only (Android has no windowing concept; F11 never
# fires there).
WINDOW_SIZE = (1920, 1080)

# Fraction of the real display's pixels Application actually renders at
# (self.window), upscaled for free in _present(). On touch devices this
# renders at ~2/3 linear resolution (~44% of the pixels), roughly halving
# the per-frame software-blit cost -- the in-game bottleneck -- at the cost
# of a softer/more zoomed-in image (the camera viewport is the logical
# render size, so a lower RENDER_SCALE shows a tighter slice of the arena).
# Desktop renders 1:1. Raise this (e.g. 0.8) for less zoom at the cost of
# some FPS on weaker devices.
RENDER_SCALE = 2 / 3 if _TOUCH else 1.0

BACKGROUND_COLORS = {"menu": CustomBlue}

# Game
DEVELOP_MODE = False
FPS = 60

# Upper bound on the per-frame timestep multiplier (delta_time is 1.0 at FPS).
# A slow frame (notably the first in-world frame, which includes scene/map build
# time, or any fps dip on mobile) would otherwise make movement steps huge —
# entities teleport across the arena and tunnel through walls, and the mob
# velocity integrator v += (target - v)*dt actually diverges once dt > 2. Clamp
# below 2 so physics stay stable; below ~40 fps the sim just runs a touch slow
# instead of exploding. Desktop holds 60 fps (dt ~ 1), so this never bites there.
MAX_DELTA_TIME = 1.5


# Play modes (Game.mode)
class Mode(StrEnum):
    """How a session is played. StrEnum members are real strings, so a Mode
    compares equal to its value and still serializes/logs as 'online'/'offline'."""

    ONLINE = "online"
    OFFLINE = "offline"


MAX_ROOM_SIZE = 4
# The map the lobby creates rooms on (assets/maps/<name>.tmx).
DEFAULT_MAP = "outpost"
HEALTH_BAR_SIZE = (60, 15)

# Tile
TILE_SIZE = TILE_WIDTH, TILE_HEIGHT = 64, 64
BORDER_WIDTH = 2
MAP_GRID_SIZE = 2

# Player
PLAYER_MAX_HP = 100
PLAYER_SIZE = TILE_SIZE
CHARACTER_SIZE = 48, 48
PLAYER_HIT_RECT = pygame.Rect(0, 0, 35, 35)
# Per-(60fps)frame velocity retained on an axis with no input (0..1). Lower
# brakes faster (less ice-skating); 1.0 would coast frictionlessly.
PLAYER_FRICTION = 0.8
# Online: how a remote player eases toward the position sent by its owner.
# REMOTE_SMOOTHING is the fraction of the gap retained per (60fps)frame (0..1) —
# lower follows faster / smooths less. Gaps beyond REMOTE_SNAP_DISTANCE px snap
# instead of easing (respawns / large corrections).
REMOTE_SMOOTHING = 0.5
REMOTE_SNAP_DISTANCE = 150
# Milliseconds a dead player must wait before respawning.
RESPAWN_DELAY = 5000
CHARACTER_LIST = [
    "hitman",
    "man_blue",
    "man_brown",
    "man_old",
    "robot",
    "solider",
    "survivor",
    "woman_green",
]


# A character's perk (#26): one each, shown under the picture on the character page. `stat` is
# what it changes: "damage" and "fire_rate" and "speed" are multipliers (amount 0.15 is +15%),
# "max_hp" adds `amount` hit points.
@dataclass(frozen=True)
class Perk:
    stat: str
    amount: float

    @property
    def text(self) -> str:
        """The perk as the character page shows it, e.g. "+15% damage"."""
        if self.stat == "max_hp":
            return f"+{round(self.amount)} max HP"
        return f"+{round(self.amount * 100)}% {self.stat.replace('_', ' ')}"


_DAMAGE_PERK = Perk("damage", 0.15)
_SPEED_PERK = Perk("speed", 0.15)
_HEALTH_PERK = Perk("max_hp", 30)
_FIRE_RATE_PERK = Perk("fire_rate", 0.15)
CHARACTER_PERKS: dict[str, Perk] = {
    "hitman": _DAMAGE_PERK,
    "solider": _DAMAGE_PERK,
    "man_blue": _SPEED_PERK,
    "survivor": _SPEED_PERK,
    "robot": _HEALTH_PERK,
    "man_old": _HEALTH_PERK,
    "man_brown": _FIRE_RATE_PERK,
    "woman_green": _FIRE_RATE_PERK,
}

# Shooting
BARREL_OFFSET = Vec(30, 10)
SHOOT_RATE = 300
KICKBACK = 1
GUN_SPREAD = 5
BULLET_SPEED = 5
BULLET_DAMAGE = 10
FLASH_DURATOION = 40


# Weapons (#26). The pistol is everyone's from the start; the others are bought once in the shop
# (SHOP_BASE_PRICE has their prices) and equipped with the keys 1 to 3, the mouse wheel or the touch
# button. The numbers are first guesses: the balance is the owner's to tune. The damage and fire-rate
# upgrades of the shop and a character's perk apply to every weapon.
@dataclass(frozen=True)
class Weapon:
    label: str  # shown in the shop and the HUD
    rate: float  # shots per second, times the pistol's
    damage: float  # per bullet, times BULLET_DAMAGE
    pellets: int  # bullets per shot
    spread: float  # degrees: each bullet strays up to this far from the aim (a cone for pellets)
    range_px: float | None  # a bullet vanishes after flying this far; None: it flies on
    pose: str  # which of a character's sprites holds it ("gun" or "machine")


WEAPONS: dict[str, Weapon] = {
    "pistol": Weapon("Pistol", 1.0, 1.0, 1, GUN_SPREAD, None, "gun"),
    "machine_gun": Weapon("Machine gun", 2.5, 0.6, 1, 8, None, "machine"),
    "shotgun": Weapon("Shotgun", 1 / 1.5, 0.5, 5, 18, 6 * TILE_WIDTH, "machine"),
}
# Each pellet of a shotgun also strays this many degrees from its place in the cone.
PELLET_JITTER = 2
DEFAULT_WEAPON = "pistol"
# The mouse wheel (a touchpad sends many events per swipe) switches guns at most this often.
WEAPON_WHEEL_DEBOUNCE_MS = 150
# The weapons in the order the keys 1 to 3 and the wheel step through them.
WEAPON_ORDER = ("pistol", "machine_gun", "shotgun")

# Mob
MOB_MAX_HP = 100
MOB_HIT_RECT = pygame.Rect(0, 0, 30, 30)
RANGE_RADIUS = 5 * TILE_WIDTH  # aggro range: switch from base to nearest player
AVOID_RADIUS = 50
# How strongly mobs steer apart vs. toward their target (server-side separation).
# 0 = no avoidance (they stack); higher spreads them out more.
MOB_SEPARATION = 1.5
MOB_SPEEDS = [1.2, 1.3, 1.4, 1.1]
MOB_KNOCKBACK = 20  # total knockback distance (px), spread smoothly over frames
KNOCKBACK_DECAY = 0.8  # per-frame falloff of the knockback impulse (0..1)

# The shared base ("core") of a map that has one (the Outpost): every number that tunes it.
CORE_MAX_HP = 1000
CORE_DAMAGE = 10  # a normal zombie's hit on the base and on a player (ZOMBIE_KINDS has the others)
CORE_SIZE = 2 * TILE_WIDTH  # the base is 2x2 tiles, solid like a wall (#52)

# How a zombie attacks (#52): in reach of its target it stops, winds up (the type's
# `windup_ms` in ZOMBIE_KINDS, with a small forward lunge so it reads), hits once, then waits
# the cooldown before the next attack. A player who leaves reach during the wind-up
# cancels it. The base is hit from flush against it; a player is hit from a bit further, and
# a wind-up on a player is canceled only well beyond that (a player who fires is kicked back
# a few px by every shot and must not dodge the bite by standing still).
ATTACK_COOLDOWN_MS = 1000  # from a hit to the start of the next wind-up
ATTACK_REACH_BASE = 6  # px between the zombie's box and the base's box
ATTACK_REACH_PLAYER = (
    20  # px between the zombie's box and a player's box: a wind-up starts
)
# A wind-up on a player holds, and its hit lands, up to this factor times the player reach;
# past that it is canceled. So the gun's kickback alone never cancels it.
ATTACK_HOLD_FACTOR = 1.5
ATTACK_HOLD_PLAYER = round(ATTACK_REACH_PLAYER * ATTACK_HOLD_FACTOR)  # 30 px
ATTACK_LUNGE = (
    10  # px a normal zombie's sprite slides forward by the end of the wind-up
)

# Barricades (#49): built from a grid with the build queue (#62), paid when each is built
# (BUILD_PRICE). They block players and zombies (a bullet flies over them). A zombie attacks one only
# when it is in its way (see Navigator.route), from flush against it (ATTACK_REACH_BASE), with the
# attack state of #52: the zombie type's own damage per hit.
BARRICADE_HP = 300
BARRICADE_MAX = 10  # at most this many in a room at once
# A barricade whose HP is full shows no bar; a damaged one shows this bar over its tile (px).
BARRICADE_BAR_SIZE = (44, 7)

# Build mode (#62): a building costs this many coins, paid when it is built, never when it is
# queued. The keys of a building are its kind's name; only barricades so far.
BUILD_PRICE = {"barricade": 30}
BUILD_TIME_MS = 1000  # standing next to the tile, a building takes this long
# A tile with a player or a zombie on it can't be built on yet: the builder waits this long for
# it to clear, then skips the tile.
BUILD_WAIT_MS = 2000
# A builder walking to a queued tile that stays in one tile this long (pinned against something
# the walk did not see) gives the tile up: it is skipped as unreachable. Any tile entered
# starts the count again, so a long walk is never cut off.
BUILD_WALK_MS = 5000

# Waves, coins and the shop between waves (#47). Every number of the wave loop is here: the
# balance is the owner's to tune.
# Wave N sends WAVE_BASE_ZOMBIES + WAVE_ZOMBIES_PER_WAVE * N zombies per player in the room,
# spread over WAVE_SPAWN_SPAN_MS (but never closer together than WAVE_MIN_SPAWN_GAP_MS).
WAVE_BASE_ZOMBIES = 4
WAVE_ZOMBIES_PER_WAVE = 3
WAVE_SPAWN_SPAN_MS = 30_000
WAVE_MIN_SPAWN_GAP_MS = 250
# Wave 1 is plain; every later wave adds this much of the base HP and speed to each zombie.
# The speed bonus stops growing at WAVE_SPEED_CAP (0.5 = +50%).
WAVE_HP_STEP = 0.08
WAVE_SPEED_STEP = 0.03
WAVE_SPEED_CAP = 0.5
# The pause after a wave's last zombie dies: no zombies, the shop is open.
WAVE_BREAK_MS = 30_000
# A kill pays the shooter this many coins.
COINS_PER_KILL = 5
# False: every player has a purse of their own. True: the room shares one purse (a single
# switch: the earning, spending and sending all go through Economy.purse_key).
SHARED_PURSE = False
# The shop. SHOP_ITEMS is the order of every list of purchase counts (and of the shop's rows).
SHOP_ITEMS = (
    "repair",
    "damage",
    "fire_rate",
    "max_hp",
    "machine_gun",
    "shotgun",
)
# What the first purchase of each item costs; the n-th costs the base price times
# (1 + SHOP_PRICE_GROWTH * purchases so far), rounded, counted per player and item.
SHOP_BASE_PRICE = {
    "repair": 40,
    "damage": 50,
    "fire_rate": 50,
    "max_hp": 40,
    "machine_gun": 150,
    "shotgun": 200,
}
SHOP_PRICE_GROWTH = 0.2
# Items bought once (#26): a weapon. The item's slot in a player's purchase counts is 0 or 1, and a
# second purchase is refused.
SHOP_ONE_TIME = ("machine_gun", "shotgun")
# What one purchase gives. Damage and fire rate add to the multiplier (1 + step * purchases).
SHOP_REPAIR_HP = 200
SHOP_DAMAGE_STEP = 0.20
SHOP_FIRE_RATE_STEP = 0.15
SHOP_MAX_HP_STEP = 25  # also heals the buyer to full


# Zombie types (#48). One sprite for all of them: a type is a tint, a size and these multipliers
# on top of the wave's own HP and speed scaling. The balance is the owner's to tune; this table
# and BOSS_EVERY_WAVES are all there is to change.
@dataclass(frozen=True)
class ZombieKind:
    hp: float  # times the wave's zombie HP
    speed: float  # times the wave's zombie speed
    damage: int  # per hit, on a player and on the shared base
    size: float  # times the sprite and the hit box
    coins: int  # paid to whoever kills it
    tint: tuple[int, int, int] | None  # multiplied onto the sprite; None keeps it as is
    from_wave: int  # first wave it is part of (0: never part of a wave's mix)
    share: float  # about this share of a wave's zombies (the boss comes on top)
    windup_ms: int  # from stopping in reach of its target to the hit (#52)


ZOMBIE_KINDS: dict[str, ZombieKind] = {
    "normal": ZombieKind(1.0, 1.0, CORE_DAMAGE, 1.0, COINS_PER_KILL, None, 1, 0.0, 400),
    "runner": ZombieKind(0.6, 1.6, 5, 1.0, 5, (140, 255, 140), 3, 0.20, 400),
    "tank": ZombieKind(4.0, 0.6, 25, 1.4, 20, (90, 90, 110), 5, 0.10, 600),
    "boss": ZombieKind(20.0, 0.7, 40, 1.8, 100, (255, 90, 90), 0, 0.0, 600),
}
DEFAULT_ZOMBIE_KIND = "normal"
# Every this many waves one boss comes on top of the wave's zombies.
BOSS_EVERY_WAVES = 10

# Sprite layers
WALL_LAYER = 1

# F2 outlines in a match (the sprite's own box is pygamine's green).
HIT_RECT_BORDER_COLOR = (0, 200, 255)  # the box the walls and zombies collide with
WALL_BORDER_COLOR = (255, 0, 255)
BULLET_BORDER_COLOR = (255, 70, 50)
ENTITY_LAYER = 2
BULLET_LAYER = 3
EFFECT_LAYER = 4
GUI_LAYER = 5


# Sockets
def _local_ip() -> str:
    # Resolved at import time. On an Android device hostname resolution can raise
    # (no /etc/hosts entry for the device name), which would crash the app before
    # it starts, so fall back to loopback. The phone is a client and dials a real
    # server address anyway; this default only matters for local desktop play.
    try:
        return socket.gethostbyname(socket.gethostname())
    except OSError:
        return "127.0.0.1"


CLIENT_IP = _local_ip()
CLIENT_PORT = 5050
CLIENT_ADDR = (CLIENT_IP, CLIENT_PORT)

# The folder name of the saves and session logs.
GAME_NAME = "standoff"

SERVER_IP = _local_ip()
SERVER_PORT = 5050
SERVER_ADDR = (SERVER_IP, SERVER_PORT)

SERVER_TITLE = WINDOW_TITLE + " SERVER"
SERVER_SIZE = SERVER_WIDTH, SERVER_HEIGHT = 600, 800

FORMAT = "utf-8"
