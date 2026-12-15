"""The wave loop: how big a wave is, how tough its zombies are, and the clock that
spawns it, ends it and runs the break after it.

Pure game rules with no pygame and no sockets: whoever simulates a room (the server online,
the offline match otherwise) feeds `WaveClock.update` the elapsed time. Every number is in
`util.constants`.
"""

from __future__ import annotations

from collections.abc import Callable

from util.constants import (
    MOB_MAX_HP,
    WAVE_BASE_ZOMBIES,
    WAVE_BREAK_MS,
    WAVE_HP_STEP,
    WAVE_MIN_SPAWN_GAP_MS,
    WAVE_SPAWN_SPAN_MS,
    WAVE_SPEED_CAP,
    WAVE_SPEED_STEP,
    WAVE_ZOMBIES_PER_WAVE,
)


def wave_size(wave: int, players: int) -> int:
    """The zombies of wave `wave` (1 is the first) for `players` players."""
    return players * (WAVE_BASE_ZOMBIES + WAVE_ZOMBIES_PER_WAVE * wave)


def zombie_hp(wave: int) -> int:
    """A zombie's HP in wave `wave`: the base HP plus WAVE_HP_STEP of it per wave after the first."""
    return round(MOB_MAX_HP * (1 + WAVE_HP_STEP * (wave - 1)))


def zombie_speed_scale(wave: int) -> float:
    """What a zombie's speed is multiplied by in wave `wave` (capped at 1 + WAVE_SPEED_CAP)."""
    return 1 + min(WAVE_SPEED_CAP, WAVE_SPEED_STEP * (wave - 1))


class WaveClock:
    """Waves one after another: wave `wave` spawns its zombies spread over time, ends when
    the last one is dead, then `break_left_ms` counts down to the next wave.

    `wave` is 0 until the first `update` of a match begins wave 1.
    """

    def __init__(self) -> None:
        self.wave = 0
        self.break_left_ms = 0.0  # > 0 while the break after `wave` runs
        self.to_spawn = 0  # zombies of this wave still to come in
        self._spawn_gap_ms = float(WAVE_MIN_SPAWN_GAP_MS)
        self._spawn_timer_ms = 0.0

    @property
    def in_break(self) -> bool:
        return self.break_left_ms > 0

    def update(
        self,
        dt_ms: float,
        players: int,
        zombies_alive: int,
        spawn_one: Callable[[int], bool],
    ) -> None:
        """Advance by `dt_ms`. `spawn_one(wave)` sends one zombie in and returns whether
        it did (False: nobody to send it after yet; the zombie waits). `zombies_alive` is
        how many zombies were alive before this call."""
        if self.wave == 0:
            self._begin(1, players)
        if self.in_break:
            self.break_left_ms -= dt_ms
            if self.break_left_ms <= 0:
                self.break_left_ms = 0.0
                self._begin(self.wave + 1, players)
            return
        spawned = False
        self._spawn_timer_ms += dt_ms
        while self.to_spawn > 0 and self._spawn_timer_ms >= self._spawn_gap_ms:
            if not spawn_one(self.wave):
                self._spawn_timer_ms = self._spawn_gap_ms  # keep the next one ready
                break
            self.to_spawn -= 1
            self._spawn_timer_ms -= self._spawn_gap_ms
            spawned = True
        # A zombie sent in just now is not in `zombies_alive`: the wave can't end this tick.
        if self.to_spawn == 0 and zombies_alive == 0 and not spawned:
            self.break_left_ms = float(WAVE_BREAK_MS)

    def _begin(self, wave: int, players: int) -> None:
        self.wave = wave
        self.to_spawn = wave_size(wave, max(1, players))
        self._spawn_gap_ms = max(
            float(WAVE_MIN_SPAWN_GAP_MS), WAVE_SPAWN_SPAN_MS / self.to_spawn
        )
        self._spawn_timer_ms = self._spawn_gap_ms  # the first zombie comes in at once
