"""Wall grid and flow-field pathfinding, shared by the server and the offline AI.

Pure Python: no pygame display, no images. The wall rectangles come from the map's
"wall" objects; the server reads them with `load_map_navigator` (pytmx without
loading any tile image), the client builds the grid from the Obstacles it already
made. See docs/decisions/0002-mob-pathfinding.md for why a flow field.

A *flow field* maps every cell to the next cell on the cheapest path to one goal
cell. Many mobs chasing the same target share one field, and a mob only does one
dict lookup per step.
"""

from __future__ import annotations

import heapq
import math
import threading
from collections import OrderedDict
from collections.abc import Iterable
from pathlib import Path
from typing import NamedTuple

import pytmx
from pygame.math import Vector2 as Vec2
from xml.etree import ElementTree

from util.constants import CORE_SIZE, MOB_HIT_RECT

# A wall as (left, top, right, bottom) in pixels.
Box = tuple[float, float, float, float]
Point = tuple[float, float]

_DIAGONAL = math.sqrt(2)
# 8 neighbors: (dx, dy, step cost). Diagonals are only taken when both
# orthogonal neighbors are open, so a path never cuts a wall corner.
_STEPS = (
    (1, 0, 1.0),
    (-1, 0, 1.0),
    (0, 1, 1.0),
    (0, -1, 1.0),
    (1, 1, _DIAGONAL),
    (1, -1, _DIAGONAL),
    (-1, 1, _DIAGONAL),
    (-1, -1, _DIAGONAL),
)

# A target this close (in tiles) with a clear straight line is approached directly.
LINE_OF_SIGHT_TILES = 6
# Fields toward moving targets (players) only cover this many cells of path cost;
# they are rebuilt whenever the target changes tile, so keeping them small matters.
# Base fields are unbounded: a base never moves, so one search serves the whole game.
LOCAL_FIELD_COST = 20.0
_CACHE_SIZE = 32  # player fields kept; base fields are never evicted
# A mob is this far from its center to its box edge. Line-of-sight is checked for the
# whole box, so a line through a diagonal wall pinch (zero gap) is not "clear".
MOB_HALF = MOB_HIT_RECT.width / 2


class Route(NamedTuple):
    """Which way a zombie steers (a unit vector) and the barricade, if any, that is in its way:
    the (column, row) of the barricade the zombie meets next when no route is open around the
    barricades (see `Navigator.route`)."""

    direction: Point
    barricade: tuple[int, int] | None = None


def is_wall_object(obj) -> bool:
    """True for a Tiled object that is a wall (the map names them "wall")."""
    return "wall" in (obj.name or "")


def is_core_object(obj) -> bool:
    """True for the Tiled object that is the shared base (named "core")."""
    return (obj.name or "") == "core"


def is_entrance_object(obj) -> bool:
    """True for a Tiled object that is a zombie entrance ("entrance1", ...)."""
    return (obj.name or "").startswith("entrance")


def core_box(center: Point) -> Box:
    """The solid box of the shared base (CORE_SIZE square) around its center."""
    half = CORE_SIZE / 2
    return (center[0] - half, center[1] - half, center[0] + half, center[1] + half)


def wall_box(obj) -> Box:
    return (obj.x, obj.y, obj.x + obj.width, obj.y + obj.height)


class NavGrid:
    """Which cells of the map are blocked by walls, plus wall collision for boxes."""

    def __init__(self, cols: int, rows: int, tile: int, walls: Iterable[Box]) -> None:
        self.cols, self.rows, self.tile = cols, rows, tile
        self.walls: tuple[Box, ...] = ()
        self.blocked = bytearray(cols * rows)
        self._cell_walls: dict[int, list[Box]] = {}
        # Cells with a barricade (#49): blocked like a wall cell, but a zombie's route may
        # still lead through one when the barricades leave no other (`flow_field`).
        self.barricade_cells: set[int] = set()
        for wall in walls:
            self.add_wall(wall)

    def add_wall(self, wall: Box) -> None:
        """Block `wall` (a box in pixels) too: cells, collision and line of sight."""
        if wall in self.walls:
            return
        self.walls += (wall,)
        for cy in range(*self._span(wall[1], wall[3], self.rows)):
            for cx in range(*self._span(wall[0], wall[2], self.cols)):
                index = cy * self.cols + cx
                self.blocked[index] = 1
                # Lists are replaced, never changed in place: the server's simulation
                # thread reads them while another thread places or breaks a barricade.
                self._cell_walls[index] = [*self._cell_walls.get(index, ()), wall]

    def remove_wall(self, wall: Box) -> None:
        """Unblock a wall added with `add_wall` (the cells another wall covers stay blocked)."""
        assert wall in self.walls, f"no such wall: {wall!r}"
        self.walls = tuple(w for w in self.walls if w != wall)
        for cy in range(*self._span(wall[1], wall[3], self.rows)):
            for cx in range(*self._span(wall[0], wall[2], self.cols)):
                index = cy * self.cols + cx
                left = [w for w in self._cell_walls.get(index, ()) if w != wall]
                if left:
                    self._cell_walls[index] = left
                else:
                    self._cell_walls.pop(index, None)
                    self.blocked[index] = 0

    def cell_box(self, cell: tuple[int, int]) -> Box:
        """The pixel box of one cell."""
        left, top = cell[0] * self.tile, cell[1] * self.tile
        return (left, top, left + self.tile, top + self.tile)

    def add_barricade(self, cell: tuple[int, int]) -> None:
        """Block one (open, in-bounds) cell with a barricade."""
        assert self.is_open(*cell), f"no open cell at {cell!r}"
        self.add_wall(self.cell_box(cell))
        self.barricade_cells.add(cell[1] * self.cols + cell[0])

    def remove_barricade(self, cell: tuple[int, int]) -> None:
        """Open a cell blocked by `add_barricade`."""
        index = cell[1] * self.cols + cell[0]
        assert index in self.barricade_cells, f"no barricade at {cell!r}"
        self.barricade_cells.discard(index)
        self.remove_wall(self.cell_box(cell))

    def _span(self, low: float, high: float, limit: int) -> tuple[int, int]:
        """Cell index range [first, stop) a wall edge pair covers, clamped to the map."""
        first = max(0, math.floor(low / self.tile))
        stop = min(limit, max(first + 1, math.ceil(high / self.tile)))
        return first, stop

    def cell_of(self, point: Point) -> tuple[int, int]:
        return math.floor(point[0] / self.tile), math.floor(point[1] / self.tile)

    def in_bounds(self, cx: int, cy: int) -> bool:
        return 0 <= cx < self.cols and 0 <= cy < self.rows

    def is_open(self, cx: int, cy: int) -> bool:
        return self.in_bounds(cx, cy) and not self.blocked[cy * self.cols + cx]

    def _passable(self, cx: int, cy: int) -> bool:
        """Open, or blocked only by a barricade (`flow_field` with `through_barricades`)."""
        if not self.in_bounds(cx, cy):
            return False
        index = cy * self.cols + cx
        return not self.blocked[index] or index in self.barricade_cells

    def center_of(self, index: int) -> Point:
        cy, cx = divmod(index, self.cols)
        return (cx + 0.5) * self.tile, (cy + 0.5) * self.tile

    def open_point(self, point: Point) -> Point:
        """`point`, or the center of the nearest open cell if it sits in a wall cell.

        Points outside the map are returned unchanged (mobs may spawn off the map
        and walk in), so only wall cells are relocated.
        """
        cx, cy = self.cell_of(point)
        if not self.in_bounds(cx, cy) or self.is_open(cx, cy):
            return point
        for radius in range(1, max(self.cols, self.rows)):
            best: tuple[float, Point] | None = None
            for ny in range(cy - radius, cy + radius + 1):
                for nx in range(cx - radius, cx + radius + 1):
                    if max(abs(nx - cx), abs(ny - cy)) != radius:
                        continue
                    if self.is_open(nx, ny):
                        center = self.center_of(ny * self.cols + nx)
                        dist = math.dist(center, point)
                        if best is None or dist < best[0]:
                            best = (dist, center)
            if best is not None:
                return best[1]
        raise ValueError("the map has no open cell")

    def nearest_open_cell(
        self, cell: tuple[int, int], point: Point | None = None
    ) -> tuple[int, int] | None:
        """`cell` itself when it is open, else the nearest open cell reached by stepping
        through open cells and barricade cells (never through a wall), so a tile boxed in by
        crates still finds the free one behind them; None when there is none. Among the open
        cells at the fewest steps the one whose center is nearest `point` (default: the
        center of `cell`) wins, so a player pushed out of a crate stays on their own side."""
        here = (
            Vec2(point)
            if point is not None
            else Vec2(self.center_of(cell[1] * self.cols + cell[0]))
        )
        layer, seen = [cell], {cell}
        while layer:
            free = [c for c in layer if self.is_open(*c)]
            if free:
                return min(
                    free,
                    key=lambda c: here.distance_to(
                        self.center_of(c[1] * self.cols + c[0])
                    ),
                )
            following = []
            for column, row in layer:
                for dx, dy in ((1, 0), (-1, 0), (0, 1), (0, -1)):
                    step = (column + dx, row + dy)
                    if step not in seen and self._passable(*step):
                        seen.add(step)
                        following.append(step)
            layer = following
        return None

    def line_clear(self, a: Point, b: Point, half: float = MOB_HALF) -> bool:
        """True if a box `half` px from its center to its edge (a zombie's by default)
        can slide along a-b without touching a wall cell.

        The box is smaller than a cell, so it touches a wall cell only if one of its
        four corners is in one; the samples are closer together than the box is wide,
        so no cell can be skipped.
        """
        length = math.dist(a, b)
        steps = max(1, math.ceil(length / half))
        for i in range(steps + 1):
            t = i / steps
            x, y = a[0] + (b[0] - a[0]) * t, a[1] + (b[1] - a[1]) * t
            for cx, cy in {
                self.cell_of((x + sx * half, y + sy * half))
                for sx in (-1, 1)
                for sy in (-1, 1)
            }:
                if self.in_bounds(cx, cy) and self.blocked[cy * self.cols + cx]:
                    return False
        return True

    def move_box(
        self, center: Point, delta: Point, half_w: float, half_h: float
    ) -> Point:
        """Move a box (given by its center and half size) by `delta`, sliding along
        walls. Same axis-by-axis resolution as gameplay.collision.collide, so the
        server and the client agree on where walls stop a mob."""
        # Substeps well under a wall's thickness, so a long step (a laggy server
        # tick) can't jump over a wall.
        pieces = max(1, math.ceil(max(abs(delta[0]), abs(delta[1])) / (self.tile / 4)))
        x, y = center
        for _ in range(pieces):
            x += delta[0] / pieces
            for wall in self._walls_near(x, y, half_w, half_h):
                if _overlaps(x, y, half_w, half_h, wall):
                    x = (
                        wall[0] - half_w
                        if x < (wall[0] + wall[2]) / 2
                        else wall[2] + half_w
                    )
            y += delta[1] / pieces
            for wall in self._walls_near(x, y, half_w, half_h):
                if _overlaps(x, y, half_w, half_h, wall):
                    y = (
                        wall[1] - half_h
                        if y < (wall[1] + wall[3]) / 2
                        else wall[3] + half_h
                    )
        return x, y

    def _walls_near(self, x: float, y: float, half_w: float, half_h: float) -> list:
        found: list[Box] = []
        for cy in range(
            math.floor((y - half_h) / self.tile),
            math.floor((y + half_h) / self.tile) + 1,
        ):
            for cx in range(
                math.floor((x - half_w) / self.tile),
                math.floor((x + half_w) / self.tile) + 1,
            ):
                if self.in_bounds(cx, cy):
                    found.extend(self._cell_walls.get(cy * self.cols + cx, ()))
        return found

    def flow_field(
        self,
        goal: int | Iterable[int],
        max_cost: float | None = None,
        through_barricades: bool = False,
    ) -> dict[int, int]:
        """Map cell index -> next cell index on the cheapest path to `goal` (one cell, or
        several: the nearest one counts).

        Dijkstra outward from the goal, so each cell's entry points back toward it.
        A goal is always included, even if its own cell is partly walled. With
        `max_cost`, cells farther than that (in cell steps) are left out. With
        `through_barricades` a cell with a barricade counts as open: the route a zombie would
        take if the barricades were not there.
        """
        is_open = self._passable if through_barricades else self.is_open
        cols = self.cols
        goals = [goal] if isinstance(goal, int) else list(goal)
        cost = {g: 0.0 for g in goals}
        field = {g: g for g in goals}
        heap = [(0.0, g) for g in goals]
        while heap:
            dist, current = heapq.heappop(heap)
            if dist > cost[current]:
                continue
            cy, cx = divmod(current, cols)
            for dx, dy, step in _STEPS:
                nx, ny = cx + dx, cy + dy
                if not is_open(nx, ny):
                    continue
                if dx and dy and not (is_open(cx + dx, cy) and is_open(cx, cy + dy)):
                    continue
                new = dist + step
                if max_cost is not None and new > max_cost:
                    continue
                n = ny * cols + nx
                if new < cost.get(n, math.inf):
                    cost[n] = new
                    field[n] = current
                    heapq.heappush(heap, (new, n))
        return field


def _overlaps(x: float, y: float, half_w: float, half_h: float, wall: Box) -> bool:
    return (
        x - half_w < wall[2]
        and x + half_w > wall[0]
        and y - half_h < wall[3]
        and y + half_h > wall[1]
    )


class Navigator:
    """Steering directions toward targets, with flow fields cached per goal cell.

    A field is rebuilt only when a target is in a goal cell nobody asked about yet,
    i.e. when a chased player changes tile. Everything else is a dict lookup.

    Barricades (#49) come and go while a match runs: `add_barricade` and `remove_barricade`
    block and unblock a cell and drop every cached field (they are rebuilt, one per goal, the
    next time a zombie asks). A route goes around barricades while there is one. When the
    barricades leave none, it leads through them, and the barricade it meets next is the one
    "in the zombie's way" (`route`).
    """

    def __init__(self, grid: NavGrid) -> None:
        self.grid = grid
        # Online, a barricade is placed on a client's connection thread while the room's
        # simulation thread steers zombies: `route` and every change of the map take this lock,
        # so a route never reads a half-changed cache and a field built before a change can't be
        # stored after it (the change waits for the build to finish, then drops the cache).
        self._lock = threading.RLock()
        # Base fields (whole map, ~50 ms each) never move, so they are kept for good (until a
        # barricade changes the map). Player fields are rebuilt per tile entered, so only the
        # recent ones are kept.
        self._base_fields: dict[int, dict[int, int]] = {}
        self._player_fields: OrderedDict[int, dict[int, int]] = OrderedDict()
        # The same fields as if the barricades were not there, built only for a zombie that
        # has no route around them (and only while there is a barricade).
        self._through_fields: OrderedDict[tuple[int, bool], dict[int, int]] = (
            OrderedDict()
        )
        # The shared base is solid (set_core): the cells it covers, the open cells around
        # it (where a zombie at the base stands; `_core_ring` is those before any barricade) and
        # the fields that lead to them: around the barricades, and through them.
        self._core_cells: frozenset[int] = frozenset()
        self._core_ring: frozenset[int] = frozenset()
        self._core_field: dict[int, int] | None = None
        self._core_through_field: dict[int, int] | None = None
        # Connected pieces of the open map, for `_cut_off`; dropped with the fields.
        self._labels: list[int] | None = None

    def set_core(self, center: Point) -> None:
        """Make the shared base around `center` a solid block (like a wall) for walking and
        for routes. Zombies then aim for the open cells around it, not for its center."""
        with self._lock:
            self._set_core(center)

    def _set_core(self, center: Point) -> None:
        grid = self.grid
        box = core_box(center)
        grid.add_wall(box)
        covered = {
            cy * grid.cols + cx
            for cy in range(*grid._span(box[1], box[3], grid.rows))
            for cx in range(*grid._span(box[0], box[2], grid.cols))
        }
        ring = set()
        for index in covered:
            cy, cx = divmod(index, grid.cols)
            for dx, dy, _step in _STEPS:
                if grid.is_open(cx + dx, cy + dy):
                    ring.add((cy + dy) * grid.cols + cx + dx)
        self._core_cells = frozenset(covered)
        self._core_ring = frozenset(ring)
        self._forget_fields()

    def is_core_cell(self, cell: tuple[int, int]) -> bool:
        """True if `cell` is one the shared base covers."""
        return cell[1] * self.grid.cols + cell[0] in self._core_cells

    def _forget_fields(self) -> None:
        """Drop every cached field: the map changed under them."""
        self._base_fields.clear()
        self._player_fields.clear()
        self._through_fields.clear()
        self._core_field = None
        self._core_through_field = None
        self._labels = None

    def add_barricade(self, cell: tuple[int, int]) -> None:
        """Block `cell` with a barricade (walking and routes); the cached fields are rebuilt
        when next asked for."""
        with self._lock:
            self.grid.add_barricade(cell)
            self._forget_fields()

    def remove_barricade(self, cell: tuple[int, int]) -> None:
        """Open the cell of a barricade that was broken or cleared."""
        with self._lock:
            self.grid.remove_barricade(cell)
            self._forget_fields()

    def _toward_core(self, position: Point, target: Point) -> Route:
        """The route to the solid base: along the way to the cells around it, then straight
        at it (walking into it stops the zombie flush against its side)."""
        grid = self.grid
        cell = grid.cell_of(position)
        index = cell[1] * grid.cols + cell[0]
        dx, dy = target[0] - position[0], target[1] - position[1]
        dist = math.hypot(dx, dy)
        direct = (dx / dist, dy / dist) if dist > 1e-6 else (0.0, 0.0)
        if (
            index in self._core_ring
            or index in self._core_cells
            or not grid.in_bounds(*cell)
        ):
            return Route(direct)
        if self._core_field is None:
            # A cell of the ring with a barricade on it is no place to stand.
            goals = self._core_ring - grid.barricade_cells
            self._core_field = grid.flow_field(goals)
        nxt = self._core_field.get(index)
        through = False
        if nxt is None and grid.barricade_cells:
            if self._core_through_field is None:
                self._core_through_field = grid.flow_field(
                    self._core_ring, through_barricades=True
                )
            nxt, through = self._core_through_field.get(index), True
        if nxt is None:
            return Route(direct)
        return self._step_to(position, grid.center_of(nxt), nxt, through, direct)

    def _step_to(
        self,
        position: Point,
        waypoint: Point,
        cell_index: int,
        through: bool,
        fallback: Point,
    ) -> Route:
        """The unit vector to `waypoint`. `cell_index` is the cell it is in; on a route
        `through` the barricades, a barricade there is the one in the way."""
        wx, wy = waypoint[0] - position[0], waypoint[1] - position[1]
        wdist = math.hypot(wx, wy)
        direction = (wx / wdist, wy / wdist) if wdist > 1e-6 else fallback
        blocking = through and cell_index in self.grid.barricade_cells
        cols = self.grid.cols
        return Route(
            direction, (cell_index % cols, cell_index // cols) if blocking else None
        )

    def _field(self, goal: int, chasing: bool) -> dict[int, int]:
        if not chasing:
            field = self._base_fields.get(goal)
            if field is None:
                field = self._base_fields[goal] = self.grid.flow_field(goal)
            return field
        field = self._player_fields.get(goal)
        if field is None:
            field = self.grid.flow_field(goal, LOCAL_FIELD_COST)
            self._player_fields[goal] = field
            if len(self._player_fields) > _CACHE_SIZE:
                self._player_fields.popitem(last=False)
        else:
            self._player_fields.move_to_end(goal)
        return field

    def _through_field(self, goal: int, chasing: bool) -> dict[int, int]:
        key = (goal, chasing)
        field = self._through_fields.get(key)
        if field is None:
            field = self.grid.flow_field(
                goal, LOCAL_FIELD_COST if chasing else None, through_barricades=True
            )
            self._through_fields[key] = field
            if len(self._through_fields) > _CACHE_SIZE:
                self._through_fields.popitem(last=False)
        else:
            self._through_fields.move_to_end(key)
        return field

    def direction(
        self, position: Point, target: Point, chasing: bool, half: float = MOB_HALF
    ) -> Point:
        """The unit vector of `route`: from `position` toward `target`, routed around walls."""
        return self.route(position, target, chasing, half).direction

    def _cut_off(self, index: int, goal: int) -> bool:
        """True if the open cells (barricades count as closed) of `index` and `goal` are not
        connected: no route around the barricades exists, however long. A chase field only
        reaches LOCAL_FIELD_COST steps, so its silence says nothing about a longer way round."""
        if self._labels is None:
            grid = self.grid
            labels = [-1] * (grid.cols * grid.rows)
            label = 0
            for start in range(len(labels)):
                if labels[start] != -1 or grid.blocked[start]:
                    continue
                labels[start] = label
                stack = [start]
                while stack:
                    cy, cx = divmod(stack.pop(), grid.cols)
                    for nx, ny in (
                        (cx + 1, cy),
                        (cx - 1, cy),
                        (cx, cy + 1),
                        (cx, cy - 1),
                    ):
                        n = ny * grid.cols + nx
                        if grid.is_open(nx, ny) and labels[n] == -1:
                            labels[n] = label
                            stack.append(n)
                label += 1
            self._labels = labels
        here, there = self._labels[index], self._labels[goal]
        return here != there and here >= 0 and there >= 0

    def route(
        self, position: Point, target: Point, chasing: bool, half: float = MOB_HALF
    ) -> Route:
        """Unit vector from `position` toward `target`, routed around walls and barricades,
        and the barricade in the way.

        `chasing` is True for a moving target (a player) and False for a base. A base made
        solid with `set_core` is approached through the cells around it.
        Returns (0, 0) once basically on the target. With no known path (the mob
        is off the map or in a wall cell, or the target is out of the chase field's
        reach) it heads straight for the target and wall collision does the rest.
        `half` is the zombie's half width: a bigger one (a boss) only goes straight when
        its whole box has a clear line. The flow fields take a box up to one cell wide
        through any open cell, so a bigger zombie needs no routes of its own.

        A barricade is *in the way* when no route around the barricades reaches the target
        (the zombie's side is walled in by them) and the route as if they were not there
        steps into a barricade next. Then the zombie follows that route up to the barricade
        and `Route.barricade` is the barricade's cell: the zombie may break it (#49). While a
        route around exists, the zombie takes it and no barricade is in the way, however
        close one is.
        """
        with self._lock:
            return self._route(position, target, chasing, half)

    def _route(
        self, position: Point, target: Point, chasing: bool, half: float
    ) -> Route:
        grid = self.grid
        dx, dy = target[0] - position[0], target[1] - position[1]
        dist = math.hypot(dx, dy)
        if dist <= 1:
            return Route((0.0, 0.0))
        direct = (dx / dist, dy / dist)

        cell = grid.cell_of(position)
        goal_cell = grid.cell_of(target)
        if (
            not chasing
            and self._core_cells
            and goal_cell[1] * grid.cols + goal_cell[0] in self._core_cells
        ):
            return self._toward_core(position, target)
        if cell == goal_cell or not grid.in_bounds(*goal_cell):
            return Route(direct)
        if dist <= LINE_OF_SIGHT_TILES * grid.tile and grid.line_clear(
            position, target, half
        ):
            return Route(direct)
        if not grid.in_bounds(*cell):
            return Route(direct)

        goal = goal_cell[1] * grid.cols + goal_cell[0]
        index = cell[1] * grid.cols + cell[0]
        nxt = self._field(goal, chasing).get(index)
        through = False
        if (
            nxt is None
            and grid.barricade_cells
            and (not chasing or self._cut_off(index, goal))
        ):
            nxt, through = self._through_field(goal, chasing).get(index), True
        if nxt is None:
            return Route(direct)
        waypoint = target if nxt == goal else grid.center_of(nxt)
        return self._step_to(position, waypoint, nxt, through, direct)


def load_map_navigator(tmx_path: str | Path) -> Navigator:
    """Build a Navigator from a .tmx file without a display or tile images."""
    try:
        tmx = pytmx.TiledMap(str(tmx_path))
        walls = [wall_box(obj) for obj in tmx.objects if is_wall_object(obj)]
        return Navigator(NavGrid(tmx.width, tmx.height, tmx.tilewidth, walls))
    except (ElementTree.ParseError, KeyError, AttributeError, TypeError) as exc:
        raise ValueError(f"corrupt map {tmx_path}: {exc!r}") from exc


def load_map_bases(tmx_path: str | Path) -> dict[int, tuple[float, float]]:
    """The bases of a .tmx map, {number: (x, y)}, as `gameplay.map.Map` reads them
    (the object's tile center). Only numbers that also have a spawn point are
    listed: a match indexes the map's spawn points by base number."""
    try:
        tmx = pytmx.TiledMap(str(tmx_path))
        half_w, half_h = tmx.tilewidth / 2, tmx.tileheight / 2
        bases: dict[int, tuple[float, float]] = {}
        spawns: set[int] = set()
        for obj in tmx.objects:
            name = obj.name or ""
            if "base" in name:
                bases[int(name[-1:])] = (obj.x + half_w, obj.y + half_h)
            if "spawnPoint" in name:
                spawns.add(int(name[-1:]))
        return {n: point for n, point in bases.items() if n in spawns}
    except (
        ElementTree.ParseError,
        KeyError,
        AttributeError,
        TypeError,
        ValueError,
    ) as exc:
        raise ValueError(f"corrupt map {tmx_path}: {exc!r}") from exc


class Outpost(NamedTuple):
    """The shared base of a map and where zombies come in (see `load_map_outpost`)."""

    core: tuple[float, float]  # the base's center
    entrances: tuple[Point, ...]  # tile centers


def outpost_of(tmx) -> Outpost | None:
    """The Outpost of a loaded pytmx map, None when it has no "core" object."""
    core: tuple[float, float] | None = None
    entrances = []
    for obj in tmx.objects:
        if is_core_object(obj):
            core = (obj.x + obj.width / 2, obj.y + obj.height / 2)
        elif is_entrance_object(obj):
            entrances.append((obj.x + tmx.tilewidth / 2, obj.y + tmx.tileheight / 2))
    if core is None:
        return None
    if not entrances:
        raise ValueError("a map with a core needs zombie entrances")
    return Outpost(core, tuple(entrances))


def load_map_outpost(tmx_path: str | Path) -> Outpost | None:
    """The shared base and the zombie entrances of a .tmx map; None for a map with
    one base per player (no "core" object)."""
    try:
        return outpost_of(pytmx.TiledMap(str(tmx_path)))
    except (
        ElementTree.ParseError,
        KeyError,
        AttributeError,
        TypeError,
        ValueError,
    ) as exc:
        raise ValueError(f"corrupt map {tmx_path}: {exc!r}") from exc
