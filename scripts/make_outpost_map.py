"""Write assets/maps/outpost.tmx, the Outpost map.

Run from the repo root:

    uv run python scripts/make_outpost_map.py

The map is 40x40 tiles of 64 px: a 2x2 base in the exact center, four player spawn spots
around it, eight enterable houses (walls, a wooden floor, two doorways each), dirt streets,
and some crates and trees. Zombies come in at the entrances along the edges. The tiles are the
Kenney spritesheet the game already uses (assets/maps/tileset.tsx). The layout is written down
here, not hand-edited in the TMX, so it can be changed and regenerated; the output is the same
on every run (the random tile variants are seeded).

Tile numbers are the tileset's ids as Tiled counts them (the first tile is 1, 27 per row).
"""

from __future__ import annotations

import random
from collections.abc import Iterator
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
OUTPUT = ROOT / "assets" / "maps" / "outpost.tmx"

SIZE = 40  # tiles per side
TILE = 64  # pixels per tile
CENTER = SIZE // 2  # the base covers tiles CENTER-1 and CENTER, in x and y

GRASS = (1, 2, 3, 4)
DIRT = (5, 6)
FLOOR = 42  # wooden planks inside a house
# The base pad: an orange rug with a yellow border, 2x2 (top-left, top-right, bottom-left,
# bottom-right).
BASE_PAD = (343, 345, 424, 426)
CRATE = 129
TREE_GREEN = (181, 182, 208, 209)  # a 2x2 bush
TREE_ORANGE = (184, 185, 211, 212)
BUSH_GREEN = 183
BUSH_ORANGE = 186

# Wall tiles by what is around a cell. The key is, for each of the cell's four sides and
# four corners, whether its edge is drawn (T, R, B, L, TR, BR, BL, TL); a wall tile draws an
# edge on a side whose neighbor is not a wall, and a notch on a corner whose two sides are
# walls but whose diagonal neighbor is not. "orange" and "wood" are two looks of the same
# set; each house uses one. Found by reading the edge pixels of tiles 109 to 260.
ORANGE_WALLS = {
    (0, 0, 0, 0, 0, 0, 0, 0): 169,
    (0, 0, 0, 0, 0, 0, 0, 1): 191,
    (0, 0, 0, 0, 0, 0, 1, 0): 164,
    (0, 0, 0, 0, 0, 0, 1, 1): 193,
    (0, 0, 0, 0, 0, 1, 0, 0): 163,
    (0, 0, 0, 0, 0, 1, 0, 1): 250,
    (0, 0, 0, 0, 0, 1, 1, 0): 165,
    (0, 0, 0, 0, 0, 1, 1, 1): 244,
    (0, 0, 0, 0, 1, 0, 0, 0): 190,
    (0, 0, 0, 0, 1, 0, 0, 1): 166,
    (0, 0, 0, 0, 1, 0, 1, 0): 223,
    (0, 0, 0, 0, 1, 0, 1, 1): 217,
    (0, 0, 0, 0, 1, 1, 0, 0): 192,
    (0, 0, 0, 0, 1, 1, 0, 1): 218,
    (0, 0, 0, 0, 1, 1, 1, 0): 245,
    (0, 0, 0, 0, 1, 1, 1, 1): 170,
    (0, 0, 0, 1, 0, 0, 1, 1): 167,
    (0, 0, 0, 1, 0, 1, 1, 1): 246,
    (0, 0, 0, 1, 1, 0, 1, 1): 219,
    (0, 0, 0, 1, 1, 1, 1, 1): 139,
    (0, 0, 1, 0, 0, 1, 1, 0): 195,
    (0, 0, 1, 0, 0, 1, 1, 1): 248,
    (0, 0, 1, 0, 1, 1, 1, 0): 249,
    (0, 0, 1, 0, 1, 1, 1, 1): 113,
    (0, 0, 1, 1, 0, 1, 1, 1): 143,
    (0, 0, 1, 1, 1, 1, 1, 1): 136,
    (0, 1, 0, 0, 1, 1, 0, 0): 168,
    (0, 1, 0, 0, 1, 1, 0, 1): 220,
    (0, 1, 0, 0, 1, 1, 1, 0): 247,
    (0, 1, 0, 0, 1, 1, 1, 1): 140,
    (0, 1, 0, 1, 1, 1, 1, 1): 138,
    (0, 1, 1, 0, 1, 1, 1, 0): 144,
    (0, 1, 1, 0, 1, 1, 1, 1): 137,
    (0, 1, 1, 1, 1, 1, 1, 1): 115,
    (1, 0, 0, 0, 1, 0, 0, 1): 194,
    (1, 0, 0, 0, 1, 0, 1, 1): 221,
    (1, 0, 0, 0, 1, 1, 0, 1): 222,
    (1, 0, 0, 0, 1, 1, 1, 1): 112,
    (1, 0, 0, 1, 1, 0, 1, 1): 116,
    (1, 0, 0, 1, 1, 1, 1, 1): 109,
    (1, 0, 1, 0, 1, 1, 1, 1): 111,
    (1, 0, 1, 1, 1, 1, 1, 1): 142,
    (1, 1, 0, 0, 1, 1, 0, 1): 117,
    (1, 1, 0, 0, 1, 1, 1, 1): 110,
    (1, 1, 0, 1, 1, 1, 1, 1): 141,
    (1, 1, 1, 0, 1, 1, 1, 1): 114,
    (1, 1, 1, 1, 0, 0, 0, 0): 197,
    (1, 1, 1, 1, 1, 1, 1, 1): 196,
}
# The wood look is the orange set shifted: the same pieces, a different color.
WOOD_WALLS = {
    (0, 0, 0, 0, 0, 0, 0, 1): 200,
    (0, 0, 0, 0, 0, 0, 1, 0): 173,
    (0, 0, 0, 0, 0, 0, 1, 1): 202,
    (0, 0, 0, 0, 0, 1, 0, 0): 172,
    (0, 0, 0, 0, 0, 1, 0, 1): 259,
    (0, 0, 0, 0, 0, 1, 1, 0): 174,
    (0, 0, 0, 0, 0, 1, 1, 1): 253,
    (0, 0, 0, 0, 1, 0, 0, 0): 199,
    (0, 0, 0, 0, 1, 0, 0, 1): 175,
    (0, 0, 0, 0, 1, 0, 1, 0): 232,
    (0, 0, 0, 0, 1, 0, 1, 1): 226,
    (0, 0, 0, 0, 1, 1, 0, 0): 201,
    (0, 0, 0, 0, 1, 1, 0, 1): 227,
    (0, 0, 0, 0, 1, 1, 1, 0): 254,
    (0, 0, 0, 0, 1, 1, 1, 1): 179,
    (0, 0, 0, 1, 0, 0, 1, 1): 176,
    (0, 0, 0, 1, 0, 1, 1, 1): 255,
    (0, 0, 0, 1, 1, 0, 1, 1): 228,
    (0, 0, 0, 1, 1, 1, 1, 1): 148,
    (0, 0, 1, 0, 0, 1, 1, 0): 204,
    (0, 0, 1, 0, 0, 1, 1, 1): 257,
    (0, 0, 1, 0, 1, 1, 1, 0): 258,
    (0, 0, 1, 0, 1, 1, 1, 1): 122,
    (0, 0, 1, 1, 0, 1, 1, 1): 152,
    (0, 0, 1, 1, 1, 1, 1, 1): 145,
    (0, 1, 0, 0, 1, 1, 0, 0): 177,
    (0, 1, 0, 0, 1, 1, 0, 1): 229,
    (0, 1, 0, 0, 1, 1, 1, 0): 256,
    (0, 1, 0, 0, 1, 1, 1, 1): 149,
    (0, 1, 0, 1, 1, 1, 1, 1): 147,
    (0, 1, 1, 0, 1, 1, 1, 0): 153,
    (0, 1, 1, 0, 1, 1, 1, 1): 146,
    (0, 1, 1, 1, 1, 1, 1, 1): 124,
    (1, 0, 0, 0, 1, 0, 0, 1): 203,
    (1, 0, 0, 0, 1, 0, 1, 1): 230,
    (1, 0, 0, 0, 1, 1, 0, 1): 231,
    (1, 0, 0, 0, 1, 1, 1, 1): 121,
    (1, 0, 0, 1, 1, 0, 1, 1): 125,
    (1, 0, 0, 1, 1, 1, 1, 1): 118,
    (1, 0, 1, 0, 1, 1, 1, 1): 120,
    (1, 0, 1, 1, 1, 1, 1, 1): 151,
    (1, 1, 0, 0, 1, 1, 0, 1): 126,
    (1, 1, 0, 0, 1, 1, 1, 1): 119,
    (1, 1, 0, 1, 1, 1, 1, 1): 150,
    (1, 1, 1, 0, 1, 1, 1, 1): 123,
    (1, 1, 1, 1, 0, 0, 0, 0): 206,
    (1, 1, 1, 1, 1, 1, 1, 1): 205,
}
WALL_SETS = {"orange": ORANGE_WALLS, "wood": WOOD_WALLS}

# The houses: (look, left, top, width, height, doorways). Sizes include the walls. A doorway
# is a wall cell turned into floor; each opens to a path that runs straight to a street.
HOUSES = [
    ("orange", 3, 3, 7, 6, [(5, 8), (9, 5)]),
    ("wood", 11, 11, 6, 5, [(13, 15), (16, 13)]),
    ("wood", 30, 3, 7, 5, [(32, 7), (30, 5)]),
    ("orange", 24, 10, 6, 6, [(24, 12), (27, 15)]),
    ("wood", 3, 31, 6, 6, [(5, 31), (8, 33)]),
    ("orange", 10, 24, 7, 5, [(13, 24), (16, 26)]),
    ("orange", 31, 31, 6, 6, [(33, 31), (31, 33)]),
    ("wood", 24, 25, 6, 5, [(26, 25), (24, 27)]),
]

# Where the four players start: the corners around the base. The base covers CENTER-1 and
# CENTER, so these touch its corners.
PLAYER_SPAWNS = [
    (CENTER - 2, CENTER - 2),
    (CENTER + 1, CENTER - 2),
    (CENTER - 2, CENTER + 1),
    (CENTER + 1, CENTER + 1),
]

# Where zombies come in: the ends of the two streets and the four corners' sides.
ENTRANCES = [
    (CENTER - 1, 0),
    (CENTER, 0),
    (CENTER - 1, SIZE - 1),
    (CENTER, SIZE - 1),
    (0, CENTER - 1),
    (0, CENTER),
    (SIZE - 1, CENTER - 1),
    (SIZE - 1, CENTER),
    (2, 0),
    (SIZE - 3, 0),
    (2, SIZE - 1),
    (SIZE - 3, SIZE - 1),
    (0, 2),
    (SIZE - 1, 2),
    (0, SIZE - 3),
    (SIZE - 1, SIZE - 3),
]

SEED = 45
TREES = 34
CRATES = 18


def _walls_key(walls: set[tuple[int, int]], x: int, y: int) -> tuple[int, ...]:
    """The (T, R, B, L, TR, BR, BL, TL) key of the wall at (x, y)."""

    def open_(dx: int, dy: int) -> bool:
        return (x + dx, y + dy) not in walls

    top, right, bottom, left = open_(0, -1), open_(1, 0), open_(0, 1), open_(-1, 0)
    corners = (
        top or right or (open_(1, -1)),
        right or bottom or (open_(1, 1)),
        bottom or left or (open_(-1, 1)),
        left or top or (open_(-1, -1)),
    )
    return tuple(int(v) for v in (top, right, bottom, left, *corners))


def _path_cells(
    door: tuple[int, int], house: tuple[int, int, int, int]
) -> Iterator[tuple[int, int]]:
    """The cells from just outside a doorway, straight outward, to the street."""
    x, y = door
    left, top, width, height = house
    if y == top:
        step = (0, -1)
    elif y == top + height - 1:
        step = (0, 1)
    elif x == left:
        step = (-1, 0)
    else:
        step = (1, 0)
    x, y = x + step[0], y + step[1]
    while not _is_street(x, y) and 0 <= x < SIZE and 0 <= y < SIZE:
        yield x, y
        x, y = x + step[0], y + step[1]


def _is_street(x: int, y: int) -> bool:
    return x in (CENTER - 1, CENTER) or y in (CENTER - 1, CENTER)


class _Builder:
    """Fills the three tile layers step by step; the random calls happen in a fixed
    order, so the same seed always gives the same map."""

    def __init__(self) -> None:
        self.rng = random.Random(SEED)
        self.ground = [
            [self.rng.choice(GRASS) for _ in range(SIZE)] for _ in range(SIZE)
        ]
        self.walls = [[0] * SIZE for _ in range(SIZE)]
        self.decor = [[0] * SIZE for _ in range(SIZE)]
        self.wall_cells: dict[tuple[int, int], str] = {}
        self.keep_clear: set[tuple[int, int]] = set()  # no tree or crate on these
        self.blocked: set[tuple[int, int]] = (
            set()
        )  # ...and what they leave out of reach
        self.solid: list[tuple[int, int, int, int]] = []  # x, y, w, h in tiles

    def streets(self) -> None:
        """A cross through the base, to the edges."""
        for i in range(SIZE):
            for lane in (CENTER - 1, CENTER):
                self.ground[i][lane] = self.rng.choice(DIRT)
                self.ground[lane][i] = self.rng.choice(DIRT)

    def _house(
        self, look: str, left: int, top: int, width: int, height: int, doors
    ) -> None:
        for y in range(top, top + height):
            for x in range(left, left + width):
                edge = x in (left, left + width - 1) or y in (top, top + height - 1)
                if edge and (x, y) not in doors:
                    self.wall_cells[(x, y)] = look
                else:
                    self.ground[y][x] = FLOOR
                self.keep_clear.add((x, y))
        for door in doors:
            for x, y in _path_cells(door, (left, top, width, height)):
                self.ground[y][x] = self.rng.choice(DIRT)
                self.keep_clear.add((x, y))

    def houses(self) -> None:
        for house in HOUSES:
            self._house(*house)
        # A cell next to a house or a path is kept clear too, so a doorway is never blocked.
        for x, y in list(self.keep_clear):
            for dx in (-1, 0, 1):
                for dy in (-1, 0, 1):
                    self.keep_clear.add((x + dx, y + dy))
        wall_set = set(self.wall_cells)
        for (x, y), look in self.wall_cells.items():
            self.walls[y][x] = WALL_SETS[look][_walls_key(wall_set, x, y)]

    def base_pad(self) -> None:
        cells = [
            (CENTER - 1, CENTER - 1),
            (CENTER, CENTER - 1),
            (CENTER - 1, CENTER),
            (CENTER, CENTER),
        ]
        for (x, y), tile in zip(cells, BASE_PAD):
            self.decor[y][x] = tile

    def _block_out_of_reach(self) -> None:
        """Crates and trees go on free grass only, away from streets, houses, doorways,
        the base area (so the players' corners stay open) and the edges (so the
        entrances stay open)."""
        self.blocked = set(self.keep_clear)
        for x in range(SIZE):
            for y in range(SIZE):
                if _is_street(x, y) or abs(x - CENTER) < 6 and abs(y - CENTER) < 6:
                    self.blocked.add((x, y))
                if min(x, y, SIZE - 1 - x, SIZE - 1 - y) < 2:
                    self.blocked.add((x, y))
        for x, y in ENTRANCES:
            for dx in range(-3, 4):
                for dy in range(-3, 4):
                    self.blocked.add((x + dx, y + dy))

    def _place(self, x: int, y: int, width: int, height: int) -> bool:
        cells = {(x + i, y + j) for i in range(width) for j in range(height)}
        if cells & self.blocked or any(
            not (0 <= c < SIZE) for cell in cells for c in cell
        ):
            return False
        self.blocked.update(
            (cx + dx, cy + dy)
            for cx, cy in cells
            for dx in (-1, 0, 1)
            for dy in (-1, 0, 1)
        )
        self.solid.append((x, y, width, height))
        return True

    def trees_and_crates(self) -> None:
        self._block_out_of_reach()
        rng = self.rng
        placed = 0
        while placed < TREES:
            x, y = rng.randrange(SIZE), rng.randrange(SIZE)
            if rng.random() < 0.6:
                if self._place(x, y, 2, 2):
                    tiles = TREE_GREEN if rng.random() < 0.7 else TREE_ORANGE
                    for (i, j), tile in zip(((0, 0), (1, 0), (0, 1), (1, 1)), tiles):
                        self.decor[y + j][x + i] = tile
                    placed += 1
            elif self._place(x, y, 1, 1):
                self.decor[y][x] = BUSH_GREEN if rng.random() < 0.7 else BUSH_ORANGE
                placed += 1
        placed = 0
        while placed < CRATES:
            x, y = rng.randrange(SIZE), rng.randrange(SIZE)
            if self._place(x, y, 1, 1):
                self.decor[y][x] = CRATE
                placed += 1


def build() -> dict:
    """The layers and objects of the map, as plain data."""
    builder = _Builder()
    builder.streets()
    builder.houses()
    builder.base_pad()
    builder.trees_and_crates()
    return {
        "ground": builder.ground,
        "walls": builder.walls,
        "decor": builder.decor,
        "wall_cells": set(builder.wall_cells),
        "solid": builder.solid,
    }


def _wall_boxes(
    wall_cells: set[tuple[int, int]], solid
) -> list[tuple[int, int, int, int]]:
    """Collision boxes in tiles (x, y, width, height): runs of wall cells along a row, then
    the trees, bushes and crates."""
    boxes = []
    for y in range(SIZE):
        x = 0
        while x < SIZE:
            if (x, y) in wall_cells:
                start = x
                while (x, y) in wall_cells:
                    x += 1
                boxes.append((start, y, x - start, 1))
            else:
                x += 1
    return boxes + list(solid)


def _csv(layer: list[list[int]]) -> str:
    return ",\n".join(",".join(str(v) for v in row) for row in layer)


def write(path: Path = OUTPUT) -> None:
    data = build()
    objects: list[str] = []

    def add(name: str, x: int, y: int, width: int = 1, height: int = 1) -> None:
        objects.append(
            f'  <object id="{len(objects) + 1}" name="{name}" x="{x * TILE}" '
            f'y="{y * TILE}" width="{width * TILE}" height="{height * TILE}"/>'
        )

    for number, (x, y) in enumerate(PLAYER_SPAWNS, 1):
        add(f"base{number}", x, y)
        add(f"spawnPoint{number}", x, y)
    # The shared base: one object, the 2x2 pad; its center is the map's center.
    add("core", CENTER - 1, CENTER - 1, 2, 2)
    for number, (x, y) in enumerate(ENTRANCES, 1):
        add(f"entrance{number}", x, y)
    for x, y, width, height in _wall_boxes(data["wall_cells"], data["solid"]):
        add("wall", x, y, width, height)

    layers = []
    for layer_id, (name, key) in enumerate(
        (("Ground", "ground"), ("Walls", "walls"), ("Decor", "decor")), 1
    ):
        layers.append(
            f' <layer id="{layer_id}" name="{name}" width="{SIZE}" height="{SIZE}">\n'
            f'  <data encoding="csv">\n{_csv(data[key])}\n</data>\n </layer>'
        )
    text = (
        '<?xml version="1.0" encoding="UTF-8"?>\n'
        '<map version="1.10" tiledversion="1.12.1" orientation="orthogonal" '
        f'renderorder="right-down" width="{SIZE}" height="{SIZE}" tilewidth="{TILE}" '
        f'tileheight="{TILE}" infinite="0" nextlayerid="5" nextobjectid="{len(objects) + 1}">\n'
        ' <tileset firstgid="1" source="tileset.tsx"/>\n'
        + "\n".join(layers)
        + '\n <objectgroup id="4" name="Obstacles">\n'
        + "\n".join(objects)
        + "\n </objectgroup>\n</map>\n"
    )
    path.write_text(text, encoding="utf-8", newline="\n")


if __name__ == "__main__":
    write()
    print(f"wrote {OUTPUT.relative_to(ROOT)}")
