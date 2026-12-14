"""Capture the README media from the current game.

Run from the repo root:

    uv run --group dev python scripts/capture_readme.py

Writes docs/preview.gif and docs/screenshots/01_main_menu.png, 02_character_select.png and
03_gameplay.png (the README's and the store page's). Needs Pillow (the `dev` group has it).

The game runs headless (dummy SDL drivers) and is driven by calling its own methods, the way
the key presses would. Nothing here touches a real save: the settings store opens in a
temporary folder (what tests/conftest.py does) and the game is never asked to exit. The random
numbers are seeded, the clock is a fake one that advances 1000 / FPS ms per frame, the zombies
are placed by hand (the timed spawner never runs and its thread is not started), and the player
is steered by a script, so two runs write the same pictures.
"""

from __future__ import annotations

import argparse
import os
import random
import sys
import tempfile
from pathlib import Path
from typing import TYPE_CHECKING

os.environ["SDL_VIDEODRIVER"] = "dummy"
os.environ["SDL_AUDIODRIVER"] = "dummy"
os.environ.pop("STANDOFF_TOUCH", None)  # the pictures show the desktop controls

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "src"))
sys.path.insert(0, str(ROOT / "src" / "pygamine"))
os.chdir(ROOT)  # the game reads config/ and assets/ relative to the repo root

import pygame  # noqa: E402
from PIL import Image  # noqa: E402
from pygame.math import Vector2 as Vec  # noqa: E402

from gameplay.controls import Controls  # noqa: E402
from net.player_info import MobInfo, PlayerInfo  # noqa: E402
from util.constants import CHARACTER_LIST, FPS, Mode  # noqa: E402

if TYPE_CHECKING:
    from app.gameplay_scene import GameplayScene

SEED = 7
# The canvas every picture is taken at (the game's authored size, 16:9).
RESOLUTION = (1920, 1080)
FRAME_MS = 1000 / FPS
GIF_WIDTH = 1920
PALETTE_SAMPLES = 12
# A GIF frame is taken every this many game frames; the clip is this many game frames long
# (five seconds), and the README's gameplay picture is the best frame of its second half.
CLIP_STRIDE = 5
CLIP_FRAMES = 300
# Where the fight is staged: the alley between the two buildings of level2, next to the
# first base (1568, 1568). Walls are drawn by the map; see assets/maps/level2.tmx.
PLAYER_START = (1640, 1860)
PLAYER_NAME = "Rook"
CHARACTER = "hitman"


class Studio:
    """A booted Game with a fake clock, and the helpers to drive it."""

    def __init__(self) -> None:
        from app.game import Game

        self.now_ms = 10_000.0
        pygame.time.get_ticks = lambda: int(self.now_ms)
        self.game = game = Game()
        # The dummy display is 1024x768 and a window may take 80% of it: tell the display
        # it is a bigger screen, so the authored 1920x1080 canvas fits.
        display = game.display
        display.fullscreen_size = (3 * RESOLUTION[0] // 2, 3 * RESOLUTION[1] // 2)
        display.fullscreen_width, display.fullscreen_height = display.fullscreen_size
        game.set_resolution(RESOLUTION)
        game.set_windowed()
        # The menus' version label would read "-dev" (this runs from source).
        game.version_label.enabled = False
        game.clock = FakeClock()  # type: ignore[assignment]

    def step(self, frames: int = 1) -> None:
        for _ in range(frames):
            self.now_ms += FRAME_MS
            self.game.update()

    def shot(self) -> Image.Image:
        """The current frame, drawn the way the main loop does and copied off the window."""
        self.game.draw()
        window = self.game.window
        return Image.frombytes(
            "RGB", window.get_size(), pygame.image.tobytes(window, "RGB")
        )


class FakeClock:
    """`Clock.get_time()` as the game reads it: the length of the last frame."""

    @staticmethod
    def get_time() -> float:
        return FRAME_MS

    @staticmethod
    def get_fps() -> float:
        return float(FPS)


class AutoAim(Controls):
    """Holds the trigger, faces the nearest zombie and backs away when one gets close, like a
    player kiting a swarm: of 16 directions it takes the one that keeps the most room to the
    zombies and does not run into a wall."""

    DIRECTIONS = [Vec(1, 0).rotate(22.5 * i) for i in range(16)]
    BACK_OFF_DISTANCE = 90  # a zombie nearer than this: move away
    LOOK_AHEAD = 70  # how far ahead a direction is judged, in pixels

    def __init__(self, scene) -> None:
        self.scene = scene

    def _zombies(self) -> list[Vec]:
        return [Vec(m.rect.center) for m in self.scene.mobs if m.alive]

    def _blocked(self, point: Vec) -> bool:
        box = pygame.Rect(0, 0, 70, 70)
        box.center = (round(point.x), round(point.y))
        return not self.scene.map.rect.contains(box) or any(
            box.colliderect(wall.rect) for wall in self.scene.walls
        )

    def movement(self) -> Vec:
        here = Vec(self.scene.player.rect.center)
        zombies = self._zombies()
        if (
            not zombies
            or min((z - here).length() for z in zombies) > self.BACK_OFF_DISTANCE
        ):
            return Vec()
        best, best_room = Vec(), -1.0
        for direction in self.DIRECTIONS:
            ahead = here + direction * self.LOOK_AHEAD
            if self._blocked(ahead) or self._blocked(here + direction * 30):
                continue
            room = sum(min((z - ahead).length(), 400) for z in zombies)
            if room > best_room:
                best, best_room = direction, room
        return best

    def aim_angle(self, player, camera) -> float:
        zombies = self._zombies()
        if not zombies:
            return player.angle
        here = Vec(player.rect.center)
        nearest = min(zombies, key=lambda z: (z - here).length_squared())
        return (nearest - here).angle_to(Vec(1, 0))

    def is_firing(self) -> bool:  # noqa: PLR6301 (the swarm is always shot at)
        return True


# -- the pictures --------------------------------------------------------------------


def main_menu(studio: Studio) -> Image.Image:
    studio.game.lobby.open_panel("main_menu")
    studio.step(2)
    return studio.shot()


def character_select(studio: Studio) -> Image.Image:
    lobby = studio.game.lobby
    lobby.open_panel("player_menu")
    lobby.selected_character = CHARACTER_LIST.index("robot")
    lobby._refresh_character()
    lobby.panel_manager["player_menu"]["name_input"].set_text(PLAYER_NAME)
    studio.step(2)
    return studio.shot()


def start_match(studio: Studio) -> GameplayScene:
    """An offline match on level2 (what PLAY OFFLINE builds), without the spawner thread."""
    import app.gameplay_scene as gameplay_scene

    game = studio.game
    game.mode = Mode.OFFLINE
    game.player_info = PlayerInfo(name=PLAYER_NAME, character_name=CHARACTER)
    real_thread = gameplay_scene.threading.Thread

    class NoThread:
        def __init__(self, *args, **kwargs) -> None:
            pass

        @staticmethod
        def start() -> None:
            pass

    gameplay_scene.threading.Thread = NoThread  # type: ignore[misc]
    try:
        game.lobby.create_room("level2")
    finally:
        gameplay_scene.threading.Thread = real_thread  # type: ignore[misc]
    scene = game.gameplay
    assert scene is not None and game.player_info.room is not None
    game.player_info.room.last_spawn = 10**12  # the timed spawner never fires
    scene.player.update_position(PLAYER_START)
    return scene


def spawn_zombies(scene, points: list[tuple[int, int]]) -> None:
    room = scene.game.player_info.room
    for i, point in enumerate(points, 1):
        scene.spawn_mob(MobInfo(i, room, scene.game.player_info.base_point, point))


# A group closing in from the east end of the alley, one after the other.
ZOMBIES = [
    (1930, 1800),
    (1990, 1910),
    (2080, 1840),
    (2200, 1790),
    (2330, 1900),
    (2460, 1830),
]


def on_screen_zombies(scene) -> int:
    view = pygame.Rect(0, 0, *RESOLUTION)
    return sum(
        1
        for m in scene.mobs
        if m.alive and view.colliderect(scene.camera.apply(m.rect))
    )


def fight(studio: Studio) -> tuple[list[Image.Image], Image.Image]:
    """The preview clip, and the best frame of its second half: a muzzle flash, a bullet in
    the air and as many zombies in view as possible."""
    scene = start_match(studio)
    scene.controls = scene.player.controls = AutoAim(scene)
    spawn_zombies(scene, ZOMBIES)
    clip: list[Image.Image] = []
    best: tuple[tuple[int, ...], Image.Image] | None = None
    for frame in range(1, CLIP_FRAMES + 1):
        studio.step()
        if frame % CLIP_STRIDE:
            continue
        image = studio.shot()
        clip.append(image)
        if frame > CLIP_FRAMES // 2:
            score = (
                min(on_screen_zombies(scene), 6),
                bool(scene.effects),
                bool(scene.bullets),
                int(scene.player.alive),
            )
            if best is None or score > best[0]:
                best = (score, image)
    assert best is not None and scene.player.alive, "the staged fight went wrong"
    return clip, best[1]


def resized(image: Image.Image, width: int) -> Image.Image:
    if image.width <= width:
        return image
    return image.resize(
        (width, round(image.height * width / image.width)), Image.Resampling.LANCZOS
    )


def save_png(image: Image.Image, path: Path) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    image.convert("RGB").save(path, optimize=True)
    print(f"Captured {path}")


def palette_indices(frame_count: int) -> list[int]:
    """Up to PALETTE_SAMPLES frame indices spread evenly over the clip, first and last included."""
    k = min(PALETTE_SAMPLES, frame_count)
    if k == 1:
        return [0]
    return sorted({round(i * (frame_count - 1) / (k - 1)) for i in range(k)})


def save_gif(frames: list[Image.Image], path: Path, width: int = GIF_WIDTH) -> None:
    """One 256-color palette for the whole clip, built from frames spread over it, so colors
    that only appear later (a health bar's yellow, the muzzle flash) are in it too."""
    frames = [resized(f, width) for f in frames]
    samples = [frames[i] for i in palette_indices(len(frames))]
    w, h = samples[0].size
    sheet = Image.new("RGB", (w, h * len(samples)))
    for i, sample in enumerate(samples):
        sheet.paste(sample, (0, i * h))
    palette = sheet.quantize(colors=256, method=Image.Quantize.MEDIANCUT)
    indexed = [f.quantize(palette=palette, dither=Image.Dither.NONE) for f in frames]
    path.parent.mkdir(parents=True, exist_ok=True)
    indexed[0].save(
        path,
        save_all=True,
        append_images=indexed[1:],
        duration=round(FRAME_MS * CLIP_STRIDE),
        loop=0,
        optimize=True,
        disposal=1,
    )
    print(f"Captured {path} ({path.stat().st_size / 1e6:.2f} MB, {len(frames)} frames)")


def parse_args() -> argparse.Namespace:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--docs", type=Path, default=ROOT / "docs")
    return parser.parse_args()


def main() -> None:
    args = parse_args()
    from pygamine import SaveStore

    # The settings store goes to a temp folder, never the real saves/.
    with tempfile.TemporaryDirectory() as temp:
        SaveStore.__init__.__defaults__ = (str(Path(temp) / "saves"),)  # type: ignore[misc]
        random.seed(SEED)
        studio = Studio()
        shots = args.docs / "screenshots"
        save_png(main_menu(studio), shots / "01_main_menu.png")
        save_png(character_select(studio), shots / "02_character_select.png")
        clip, frame = fight(studio)
        save_png(frame, shots / "03_gameplay.png")
        save_gif(clip, args.docs / "preview.gif")


if __name__ == "__main__":
    main()
