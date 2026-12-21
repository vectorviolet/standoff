"""A zombie's attack as an explicit state: chase -> wind-up -> hit -> cooldown (#52).

Pure rules with no pygame and no sockets, so the server's simulation, the offline game and a
client that follows the server all use the same one. `Attack.update` decides (whoever
simulates the zombie calls it every tick); `Attack.follow` and `Attack.set_code` only show
what somebody else decided (a client that is told the server's state).

A zombie in reach of its target stops and winds up. When the wind-up is over the hit lands
once and the cooldown starts; when that is over the zombie chases (or winds up again). A
wind-up is canceled when its target leaves reach or changes (a player coming into range pulls
a zombie off the base). What "in reach" means is the caller's: for a wind-up on a player it is
wider than for starting one (the caller passes the hold distance, see `Mob._player_reach`).
"""

from __future__ import annotations

CHASE = "chase"
WINDUP = "windup"
COOLDOWN = "cooldown"

# The state on the wire (MOB_ATTACKS): what a client needs to show the lunge and to land a hit
# on a player at the right moment. A zombie that is chasing is simply not listed.
CODE_CHASE = 0
CODE_WINDUP_BASE = 1
CODE_WINDUP_PLAYER = 2
CODE_COOLDOWN = 3
CODE_WINDUP_BARRICADE = 4  # (#49)
MAX_CODE = CODE_WINDUP_BARRICADE
# What a wind-up is on.
TARGET_BASE = 0
TARGET_PLAYER = 1
TARGET_BARRICADE = 2
# A MOB_ATTACKS entry is (mob id, code, target id): the player a wind-up or a hit is on, or
# NO_PLAYER (the base, or nobody); for a wind-up on a barricade, that barricade's id. The client
# lands the hit on exactly that player; a barricade's HP is the server's (BARRICADES).
NO_PLAYER = -1


_WINDUP_CODES = {
    TARGET_BASE: CODE_WINDUP_BASE,
    TARGET_PLAYER: CODE_WINDUP_PLAYER,
    TARGET_BARRICADE: CODE_WINDUP_BARRICADE,
}
_WINDUP_TARGETS = {code: target for target, code in _WINDUP_CODES.items()}


class Attack:
    """One zombie's attack state. `windup_ms` is the zombie type's, `cooldown_ms` is shared."""

    def __init__(self, windup_ms: float, cooldown_ms: float) -> None:
        self.windup_ms = windup_ms
        self.cooldown_ms = cooldown_ms
        self.phase = CHASE
        self.elapsed = 0.0  # ms in the current phase
        self.target = TARGET_BASE  # what the wind-up is on (TARGET_*)

    def reset(self) -> None:
        """Back to chasing, as if nothing had happened."""
        self.phase = CHASE
        self.elapsed = 0.0
        self.target = TARGET_BASE

    @property
    def on_player(self) -> bool:
        return self.target == TARGET_PLAYER

    def update(self, dt_ms: float, in_reach: bool, target: int) -> bool:
        """Advance by `dt_ms`. `in_reach` is whether the zombie's current target is in reach
        and `target` what it is (TARGET_BASE, TARGET_PLAYER or TARGET_BARRICADE). True when
        the hit lands in this call."""
        if self.phase == COOLDOWN:
            self.elapsed += dt_ms
            if self.elapsed < self.cooldown_ms:
                return False
            self.reset()
        if self.phase == WINDUP:
            if not in_reach or target != self.target:
                self.reset()  # the player dodged, or something else took the zombie's attention
            else:
                self.elapsed += dt_ms
                if self.elapsed >= self.windup_ms:
                    self.phase = COOLDOWN
                    self.elapsed = 0.0
                    return True
                return False
        if self.phase == CHASE and in_reach:
            self.phase = WINDUP
            self.elapsed = 0.0
            self.target = target
        return False

    @property
    def progress(self) -> float:
        """How far the wind-up is, 0 (not winding up, or just started) to 1 (about to hit)."""
        if self.phase != WINDUP or self.windup_ms <= 0:
            return 0.0
        return min(1.0, self.elapsed / self.windup_ms)

    @property
    def code(self) -> int:
        """The state as sent in MOB_ATTACKS."""
        if self.phase == WINDUP:
            return _WINDUP_CODES[self.target]
        return CODE_COOLDOWN if self.phase == COOLDOWN else CODE_CHASE

    def set_code(self, code: int) -> None:
        """Take the server's state (a client does not decide: see `update`)."""
        if code == self.code:
            return
        self.reset()
        if code == CODE_COOLDOWN:
            self.phase = COOLDOWN
        elif code in _WINDUP_TARGETS:
            self.phase = WINDUP
            self.target = _WINDUP_TARGETS[code]

    def follow(self, dt_ms: float) -> None:
        """Let time pass for a state somebody else decides: the wind-up's progress grows
        (to the end and no further, the server says when the hit lands)."""
        if self.phase == WINDUP:
            self.elapsed = min(self.windup_ms, self.elapsed + dt_ms)
