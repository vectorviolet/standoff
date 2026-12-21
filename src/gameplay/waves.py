"""The wave loop: how big a wave is, how tough its zombies are, and the clock that
spawns it, ends it and runs the break after it.

Pure game rules with no pygame and no sockets: whoever simulates a room (the server online,
the offline match otherwise) feeds `WaveClock.update` the elapsed time. Every number is in
`util.constants`.
"""

from __future__ import annotations

import random
import threading
from collections.abc import Callable, Collection

from gameplay.zombies import kind_of, wave_mix
from util.constants import (
    DEFAULT_ZOMBIE_KIND,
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


def zombie_hp(wave: int, kind: str = DEFAULT_ZOMBIE_KIND) -> int:
    """A zombie's HP in wave `wave`: the base HP plus WAVE_HP_STEP of it per wave after the
    first, times its type's HP."""
    return round(MOB_MAX_HP * (1 + WAVE_HP_STEP * (wave - 1)) * kind_of(kind).hp)


def zombie_speed_scale(wave: int, kind: str = DEFAULT_ZOMBIE_KIND) -> float:
    """What a zombie's speed is multiplied by in wave `wave` (the wave's part capped at
    1 + WAVE_SPEED_CAP), times its type's speed."""
    wave_scale = 1 + min(WAVE_SPEED_CAP, WAVE_SPEED_STEP * (wave - 1))
    return wave_scale * kind_of(kind).speed


class WaveClock:
    """Waves one after another: wave `wave` spawns its zombies spread over time, ends when
    the last one is dead, then `break_left_ms` counts down to the next wave.

    `wave` is 0 until the first `update` of a match begins wave 1.
    """

    def __init__(self) -> None:
        self.wave = 0
        self.break_left_ms = 0.0  # > 0 while the break after `wave` runs
        self.queue: list[str] = []  # the types of this wave's zombies still to come in
        self._spawn_gap_ms = float(WAVE_MIN_SPAWN_GAP_MS)
        self._spawn_timer_ms = 0.0
        # Players who pressed "ready" in this break; the next wave starts at once when
        # every living player is in it. Emptied when a wave begins.
        self.ready: set[int] = set()
        # Held while a break ends and the next wave begins, and while a ready is recorded: a
        # request from a connection thread can't land after the wave began and outlive it.
        self._lock = threading.Lock()

    def set_ready(self, player_id: int, ready: bool) -> bool:
        """Mark a player ready (or not) for the next wave. Only a break has one to skip:
        returns False, and changes nothing, outside a break."""
        with self._lock:
            if not self.in_break:
                return False
            if ready:
                self.ready.add(player_id)
            else:
                self.ready.discard(player_id)
            return True

    def ready_count(self, living: Collection[int]) -> int:
        """How many of the `living` players are ready (a player who died or left does not count)."""
        return len(self.ready.intersection(living))

    @property
    def to_spawn(self) -> int:
        """Zombies of this wave still to come in."""
        return len(self.queue)

    @property
    def in_break(self) -> bool:
        return self.break_left_ms > 0

    def update(
        self,
        dt_ms: float,
        players: int,
        zombies_alive: int,
        spawn_one: Callable[[int, str], bool],
        living: Collection[int] = (),
    ) -> None:
        """Advance by `dt_ms`. `spawn_one(wave, kind)` sends one zombie of that type in and returns whether
        it did (False: nobody to send it after yet; the zombie waits). `zombies_alive` is
        how many zombies were alive before this call. `living` holds the ids of the players
        who can still be ready: a break ends at once when all of them are (none: it never
        does)."""
        if self.wave == 0:
            self._begin(1, players)
        if self.in_break:
            self.break_left_ms -= dt_ms
            with self._lock:
                if self.break_left_ms <= 0 or (
                    living and self.ready_count(living) == len(set(living))
                ):
                    self.break_left_ms = 0.0
                    self._begin(self.wave + 1, players)
            return
        spawned = False
        self._spawn_timer_ms += dt_ms
        while self.to_spawn > 0 and self._spawn_timer_ms >= self._spawn_gap_ms:
            if not spawn_one(self.wave, self.queue[0]):
                self._spawn_timer_ms = self._spawn_gap_ms  # keep the next one ready
                break
            del self.queue[0]
            self._spawn_timer_ms -= self._spawn_gap_ms
            spawned = True
        # A zombie sent in just now is not in `zombies_alive`: the wave can't end this tick.
        if self.to_spawn == 0 and zombies_alive == 0 and not spawned:
            self.break_left_ms = float(WAVE_BREAK_MS)

    def _begin(self, wave: int, players: int) -> None:
        self.wave = wave
        self.ready.clear()
        mix = wave_mix(wave, wave_size(wave, max(1, players)))
        boss = ["boss"] * mix.pop("boss")
        crowd = [name for name, count in mix.items() for _ in range(count)]
        random.shuffle(crowd)
        self.queue = boss + crowd  # a boss walks in first
        self._spawn_gap_ms = max(
            float(WAVE_MIN_SPAWN_GAP_MS), WAVE_SPAWN_SPAN_MS / self.to_spawn
        )
        self._spawn_timer_ms = self._spawn_gap_ms  # the first zombie comes in at once
