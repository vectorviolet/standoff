"""Pathfinding cost: flow-field builds, per-mob steering, and a server mob tick.

    uv run python bench/bench_pathfinding.py

Uses the real level2 wall layout. The numbers are MACHINE-RELATIVE (see
bench_mobs.py). A server tick runs every 50 ms (MOB_SYNC_INTERVAL), so a tick must
stay far below that.
"""

import random
import sys
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "src"))
sys.path.insert(0, str(ROOT / "src" / "pygamine"))

from gameplay.pathfinding import LOCAL_FIELD_COST, load_map_navigator  # noqa: E402
from net.game_server import MOB_SYNC_INTERVAL, GameServer  # noqa: E402
from net.player_info import MobInfo  # noqa: E402

MAP = ROOT / "assets" / "maps" / "level2.tmx"
COUNTS = [100, 400, 1600]


def _ms(fn, repeat: int) -> float:
    start = time.perf_counter()
    for _ in range(repeat):
        fn()
    return (time.perf_counter() - start) / repeat * 1000.0


def main() -> None:
    nav = load_map_navigator(MAP)
    grid = nav.grid
    goal = 20 * grid.cols + 20
    print(f"map {grid.cols}x{grid.rows} tiles, {len(grid.walls)} walls")
    print(f"base field (whole map):   {_ms(lambda: grid.flow_field(goal), 5):7.2f} ms")
    print(
        f"player field (cost<={LOCAL_FIELD_COST:.0f}): "
        f"{_ms(lambda: grid.flow_field(goal, LOCAL_FIELD_COST), 50):7.2f} ms"
    )

    random.seed(1234)
    w, h = grid.cols * grid.tile, grid.rows * grid.tile
    target = (w / 2, h / 2)
    print(
        f"\n{'mobs':>6} | {'steer ms/tick':>13} | {'server tick ms':>14} (budget {MOB_SYNC_INTERVAL * 1000:.0f})"
    )
    for n in COUNTS:
        points = [(random.uniform(0, w), random.uniform(0, h)) for _ in range(n)]
        nav.direction(points[0], target, False)  # warm the base field

        def steer() -> None:
            for p in points:
                nav.direction(p, target, False)

        server = GameServer(navigator_loader=lambda _name: nav)
        server.create_room("level2", {0: (1632, 1568), 1: (4768, 1632)})
        room = server.room_list[1]
        for i, p in enumerate(points):
            server.spawn_mob(room, MobInfo(i, room, (1632, 1568), p))
        server._simulate_mobs(room, 0.05)  # warm
        print(
            f"{n:>6} | {_ms(steer, 5):>13.2f} | "
            f"{_ms(lambda: server._simulate_mobs(room, 0.05), 3):>14.2f}"
        )


if __name__ == "__main__":
    main()
