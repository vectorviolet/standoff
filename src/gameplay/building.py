"""Build mode (#62): the queue of tiles a player wants built and the walk-and-build loop that
works through it, with no sockets and no display.

The player queues tiles on a grid (`BuildQueue`); `BuildSession.tick` then walks them, in order,
to a tile next to the first one (a flow field to the open tiles around it, so it goes round
walls and crates), stands there while the building takes BUILD_TIME_MS, and hands the finished
order back to the caller, who builds it for real: the offline room or, online, the server (which
decides, `Room.place_barricade`). The queue lives on the client, per player. A tile that has
become refused, unaffordable or unreachable is skipped and the caller says why.

A building is a *kind* (`BUILD_KINDS`): its name is the key of its price (`BUILD_PRICE`). Only
barricades exist; a new kind (turrets, #54) is one more entry there and one more branch in the
room's build step, the queue and the walking do not change.
"""

from __future__ import annotations

from collections.abc import Callable, Iterator
from dataclasses import dataclass

import pygame
from pygame.math import Vector2 as Vec

from gameplay.barricades import REASON_PLAYER, REASON_ZOMBIE, Cell
from gameplay.pathfinding import NavGrid
from util.constants import BUILD_PRICE, BUILD_TIME_MS, BUILD_WAIT_MS, BUILD_WALK_MS

# Why a tile can't be queued or built, beside `gameplay.barricades.REASONS`. Both are the
# client's own: the server never sends them.
REASON_QUEUED = "queued"  # the tile is already in the queue
REASON_UNREACHABLE = "unreachable"  # no open tile next to it can be walked to

# The building kinds a player can queue. A kind's price is BUILD_PRICE[name].
BUILD_KINDS = tuple(BUILD_PRICE)
DEFAULT_KIND = BUILD_KINDS[0]

# Refusals that clear by themselves (somebody walks off the tile): the builder waits for them.
_TRANSIENT = (REASON_PLAYER, REASON_ZOMBIE)

# The eight tiles around one, as (dx, dy).
_AROUND = tuple((dx, dy) for dy in (-1, 0, 1) for dx in (-1, 0, 1) if dx or dy)


@dataclass(frozen=True)
class Order:
    """One queued building: its kind (a key of BUILD_PRICE) and the tile it goes on."""

    kind: str
    cell: Cell

    @property
    def price(self) -> int:
        return BUILD_PRICE[self.kind]


class BuildQueue:
    """The tiles waiting to be built, in the order they were queued."""

    def __init__(self) -> None:
        self._orders: list[Order] = []

    def __len__(self) -> int:
        return len(self._orders)

    def __iter__(self) -> Iterator[Order]:
        return iter(self._orders)

    def __contains__(self, cell: object) -> bool:
        return any(order.cell == cell for order in self._orders)

    @property
    def first(self) -> Order | None:
        return self._orders[0] if self._orders else None

    def number_of(self, cell: Cell) -> int | None:
        """The place of `cell` in the queue, counting from 1 (what its ghost shows)."""
        for number, order in enumerate(self._orders, 1):
            if order.cell == cell:
                return number
        return None

    def add(self, kind: str, cell: Cell) -> bool:
        """Queue a building of `kind` on `cell`. False (nothing changed) when the tile is
        queued already."""
        assert kind in BUILD_PRICE, f"no building kind {kind!r}"
        if cell in self:
            return False
        self._orders.append(Order(kind, cell))
        return True

    def remove(self, cell: Cell) -> bool:
        """Take the order on `cell` out. False when there is none."""
        for order in self._orders:
            if order.cell == cell:
                self._orders.remove(order)
                return True
        return False

    def pop_first(self) -> Order:
        return self._orders.pop(0)

    def clear(self) -> None:
        self._orders.clear()


class Approach:
    """The way to stand next to one tile: a flow field to every open tile around it (the
    nearest counts), so the walk goes round walls and crates. It is made for one grid and is
    stale when that grid's walls change (a crate built or broken) or another grid is asked."""

    def __init__(self, grid: NavGrid, cell: Cell) -> None:
        self.grid = grid
        self.cell = cell
        self._walls = grid.walls
        goals = [
            (cell[1] + dy) * grid.cols + cell[0] + dx
            for dx, dy in _AROUND
            if grid.is_open(cell[0] + dx, cell[1] + dy)
        ]
        self._field = grid.flow_field(goals) if goals else {}

    def is_stale_for(self, grid: NavGrid) -> bool:
        return grid is not self.grid or grid.walls is not self._walls

    def step(
        self, position: Vec | tuple[float, float], box: pygame.Rect
    ) -> tuple[Vec, bool] | None:
        """Where a builder at `position` (its hit `box` around it) goes: the unit direction to
        walk, and whether it has arrived (stands next to the tile with its box clear of it).
        None when no tile next to this one can be reached from here. A builder whose center
        is in a blocked tile (flush against a wall) is taken to the nearest open one."""
        grid = self.grid
        point = (position[0], position[1])
        column, row = grid.cell_of(point)
        if not grid.in_bounds(column, row):
            return None
        if not grid.is_open(column, row):
            column, row = grid.cell_of(grid.open_point(point))
        index = row * grid.cols + column
        nxt = self._field.get(index)
        if nxt is None:
            return None
        if nxt == index:  # on a tile next to the one to build
            if not box.colliderect(pygame.Rect(*self._tile_rect())):
                return Vec(), True
            target = grid.center_of(index)  # step to the middle, clear of the tile
        else:
            target = grid.center_of(nxt)
        direction = Vec(target) - Vec(position)
        if direction.length_squared() > 1:
            direction.normalize_ip()
        return direction, False

    def _tile_rect(self) -> tuple[int, int, int, int]:
        tile = self.grid.tile
        return self.cell[0] * tile, self.cell[1] * tile, tile, tile


@dataclass
class Tick:
    """What one `BuildSession.tick` asks of its caller: walk in `direction` (zero: stand still),
    build `done` for real, and/or tell the player `skipped` (an order and why it was dropped)."""

    direction: Vec
    done: Order | None = None
    skipped: tuple[Order, str] | None = None


class BuildSession:
    """One player's build mode: whether it is on, the queue, and the walk-and-build state of
    the first order."""

    def __init__(self) -> None:
        self.active = False
        self.queue = BuildQueue()
        # Walking and building through the queue, in or out of build mode. Off while the
        # player moves by hand: turning build mode on (`toggle`) resumes.
        self.working = False
        self.progress_ms = 0.0  # of the first order's BUILD_TIME_MS
        self._waited_ms = (
            0.0  # standing ready while a player or a zombie is on the tile
        )
        self._walked_ms = 0.0  # walking to the order in hand without arriving
        self._approach: Approach | None = None

    @property
    def progress(self) -> float:
        """How much of the building in hand is done, 0 to 1."""
        return min(1.0, self.progress_ms / BUILD_TIME_MS)

    def toggle(self) -> None:
        """B: build mode on (and the walk through the queue resumes) or off (the queue stays
        and the walk goes on without it)."""
        if self.active:
            self.leave()
        else:
            self.active = True
            self.working = len(self.queue) > 0

    def leave(self) -> None:
        """Build mode off (the grid and the ghost go, the gun is back); the player keeps
        walking and building through the queue."""
        self.active = False

    def stop_working(self) -> None:
        """Stop walking and building; the queue stays and the half-built tile starts over."""
        self.working = False
        self._reset_order()

    def _reset_order(self) -> None:
        self.progress_ms = 0.0
        self._waited_ms = 0.0
        self._walked_ms = 0.0
        self._approach = None

    def queue_tile(self, cell: Cell, kind: str = DEFAULT_KIND) -> bool:
        """Queue a building and start on it when nothing else is being built."""
        added = self.queue.add(kind, cell)
        if added:
            self.working = True
        return added

    def unqueue_tile(self, cell: Cell) -> bool:
        """Take a tile out of the queue (the one in hand too: its progress is lost)."""
        first = self.queue.first
        removed = self.queue.remove(cell)
        if removed and first is not None and first.cell == cell:
            self._reset_order()
        return removed

    def tick(
        self,
        dt_ms: float,
        grid: NavGrid,
        position: Vec | tuple[float, float],
        box: pygame.Rect,
        refusal: Callable[[Order], str],
    ) -> Tick:
        """Advance the first order by `dt_ms`. `refusal(order)` is the caller's check of the
        tile now ("" when it can be built; a reason of `gameplay.barricades.REASONS`
        otherwise, including the purse's "coins")."""
        order = self.queue.first
        if not self.working or order is None:
            return Tick(Vec())
        reason = refusal(order)
        if reason and reason not in _TRANSIENT:
            return self._skip(order, reason)
        if self._approach is None or self._approach.is_stale_for(grid):
            self._approach = Approach(grid, order.cell)
        step = self._approach.step(position, box)
        if step is None:
            return self._skip(order, REASON_UNREACHABLE)
        direction, arrived = step
        if not arrived:
            self.progress_ms = 0.0
            self._walked_ms += dt_ms
            if self._walked_ms >= BUILD_WALK_MS:  # pinned somewhere: give the tile up
                return self._skip(order, REASON_UNREACHABLE)
            return Tick(direction)
        if reason:  # somebody is on the tile: wait for them to leave, but not for long
            self._waited_ms += dt_ms
            if self._waited_ms >= BUILD_WAIT_MS:
                return self._skip(order, reason)
            return Tick(Vec())
        self._waited_ms = 0.0
        self.progress_ms += dt_ms
        if self.progress_ms < BUILD_TIME_MS:
            return Tick(Vec())
        self.queue.pop_first()
        self._reset_order()
        self.working = len(self.queue) > 0
        return Tick(Vec(), done=order)

    def _skip(self, order: Order, reason: str) -> Tick:
        self.queue.pop_first()
        self._reset_order()
        self.working = len(self.queue) > 0
        return Tick(Vec(), skipped=(order, reason))
