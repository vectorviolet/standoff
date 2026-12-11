"""Combat sound effects (shoot, hurt, death) with distance falloff.

Sounds play through pygamine's SFX pool (`GameAudio.play_sfx`), so the SFX volume
slider covers them, and a sound is dropped when every pool channel is busy. The
falloff numbers live in config/sfx.yaml.
"""

from __future__ import annotations

from collections.abc import Callable
from dataclasses import dataclass

import pygame
import yaml

from pygamine import AssetManager, GameAudio
from util.paths import resource_path

SFX_CONFIG = "config/sfx.yaml"


@dataclass(frozen=True)
class Falloff:
    """Full volume up to `full_distance`, linear fade to silence at `silent_distance`."""

    full_distance: float
    silent_distance: float

    def __post_init__(self) -> None:
        if not 0 <= self.full_distance < self.silent_distance:
            raise ValueError(
                "falloff needs 0 <= full_distance < silent_distance, got "
                f"{self.full_distance} and {self.silent_distance}"
            )

    def gain(self, distance: float) -> float:
        """The volume factor (0-1) for a sound `distance` pixels from the listener."""
        if distance <= self.full_distance:
            return 1.0
        if distance >= self.silent_distance:
            return 0.0
        return (self.silent_distance - distance) / (
            self.silent_distance - self.full_distance
        )

    @classmethod
    def load(cls, path: str = SFX_CONFIG) -> Falloff:
        data = yaml.safe_load(resource_path(path).read_text("utf-8"))
        return cls(**data["falloff"])


class CombatSfx:
    """Plays combat sounds by asset key, quieter the farther they are."""

    def __init__(
        self,
        assets: AssetManager,
        falloff: Falloff,
        log: Callable[[str], None] = lambda _message: None,
    ) -> None:
        self.assets = assets
        self.falloff = falloff
        self._log = log
        self._unavailable: set[str] = set()

    def play(self, key: str, distance: float = 0.0) -> None:
        """Plays sound `key` at the falloff volume for `distance` pixels.

        A sound that is out of range, or finds no free channel, is dropped. A
        sound file that can't be loaded is logged once and then skipped, so a
        missing asset or no audio device never crashes the game.
        """
        gain = self.falloff.gain(distance)
        if gain == 0.0 or key in self._unavailable:
            return
        try:
            channel = GameAudio.play_sfx(self.assets.sound_path(key))
        except (pygame.error, OSError) as error:
            # pygame-ce raises FileNotFoundError (an OSError) for a missing file.
            self._unavailable.add(key)
            self._log(f"[AUDIO] sound '{key}' unavailable: {error}")
            return
        if channel is not None:  # None: every channel was busy, sound dropped
            channel.set_volume(GameAudio.effective_sfx_volume() * gain)
