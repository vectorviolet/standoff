"""Unit tests for gameplay.pathfinding (wall grid, flow field, steering)."""

import math

import pytest

from gameplay.pathfinding import NavGrid, Navigator, load_map_navigator
from net.game_server import load_room_navigator

TILE = 64
# A 12x8 tile map with a vertical wall in column 5 from row 0 to row 5; the only
# way from the left half to the right half is through rows 6-7 at the bottom.
WALL = (5 * TILE, 0, 6 * TILE, 6 * TILE)


def make_grid(walls=(WALL,)) -> NavGrid:
    return NavGrid(12, 8, TILE, walls)


def center(cx, cy):
    return (cx + 0.5) * TILE, (cy + 0.5) * TILE


def test_wall_cells_are_blocked_including_a_wall_ending_on_a_cell_edge():
    grid = make_grid()

    assert all(not grid.is_open(5, row) for row in range(6))
    assert grid.is_open(5, 6)  # wall bottom is exactly on the row 5/6 edge
    assert grid.is_open(4, 0) and grid.is_open(6, 0)


def test_flow_field_leads_around_the_wall():
    grid = make_grid()
    start = grid.cell_of(center(2, 1))
    goal = grid.cell_of(center(9, 1))
    field = grid.flow_field(goal[1] * grid.cols + goal[0])

    cell = start[1] * grid.cols + start[0]
    visited = []
    while field[cell] != cell:
        cell = field[cell]
        visited.append(divmod(cell, grid.cols))

    assert visited[-1] == (goal[1], goal[0])
    assert all(grid.is_open(cx, cy) for cy, cx in visited)
    assert any(cy >= 6 for cy, _ in visited)  # went down through the gap


def test_flow_field_never_cuts_a_wall_corner():
    # Wall column ends at row 5; cell (4,5) -> (5,6) would squeeze past its corner
    # diagonally while (5,5) is blocked.
    grid = make_grid()
    field = grid.flow_field(6 * grid.cols + 7)

    assert field[5 * grid.cols + 4] != 6 * grid.cols + 5


def test_flow_field_max_cost_limits_the_search():
    grid = make_grid(walls=())
    goal = 4 * grid.cols + 6
    near = grid.flow_field(goal, max_cost=2)
    far = grid.flow_field(goal)

    assert len(near) < len(far) == 12 * 8
    assert 0 not in near  # corner is more than 2 steps away


def test_flow_field_reports_unreachable_cells_by_leaving_them_out():
    walls = [(0, 3 * TILE, 12 * TILE, 4 * TILE)]  # a full-width wall
    grid = make_grid(walls)
    field = grid.flow_field(6 * grid.cols + 6)  # below the wall

    assert 0 not in field  # top-left cell is cut off


def test_direction_goes_down_toward_the_gap_not_into_the_wall():
    nav = Navigator(make_grid())

    dx, dy = nav.direction(center(4, 1), center(7, 1), chasing=False)

    assert dy > 0.5  # heads for the gap at the bottom
    assert math.hypot(dx, dy) == pytest.approx(1)


def test_direction_is_straight_when_the_line_is_clear():
    nav = Navigator(make_grid())

    assert nav.direction(center(1, 1), center(3, 1), chasing=True) == (1.0, 0.0)


def test_direction_is_zero_on_the_target():
    nav = Navigator(make_grid())

    assert nav.direction((100, 100), (100.5, 100), chasing=False) == (0.0, 0.0)


def test_direction_falls_back_to_straight_when_unreachable():
    walls = [(0, 3 * TILE, 12 * TILE, 4 * TILE)]
    nav = Navigator(make_grid(walls))

    dx, dy = nav.direction(center(2, 0), center(2, 6), chasing=False)

    assert (dx, dy) == pytest.approx((0, 1))


def test_flow_fields_are_cached_per_goal_and_evicted():
    nav = Navigator(make_grid())
    nav.direction(center(1, 7), center(10, 7), chasing=False)
    nav.direction(center(2, 7), center(10, 7), chasing=False)
    assert len(nav._base_fields) == 1  # same goal cell: one field

    for cx in range(6, 12):
        for cy in range(8):
            nav.direction(center(1, 7), center(cx, cy), chasing=True)
    assert len(nav._player_fields) <= 32


def test_open_point_moves_a_wall_cell_point_to_the_nearest_open_cell():
    grid = make_grid()

    assert grid.open_point(center(5, 2)) == center(4, 2)  # tie broken toward nearest
    assert grid.open_point(center(1, 1)) == center(1, 1)  # open: unchanged
    assert grid.open_point((-50, -50)) == (-50, -50)  # off the map: unchanged


def test_move_box_stops_at_a_wall_and_slides_along_it():
    grid = make_grid()
    x, y = grid.move_box((5 * TILE - 20, 100), (30, 10), 15, 15)

    assert x == 5 * TILE - 15  # stopped against the wall's left side
    assert y == 110  # still slid along it


def test_move_box_cannot_tunnel_through_a_thin_wall_in_one_step():
    grid = make_grid()

    x, _ = grid.move_box((5 * TILE - 40, 100), (200, 0), 15, 15)

    assert x == 5 * TILE - 15


def test_load_map_navigator_reads_the_walls_of_a_real_map():
    nav = load_map_navigator("assets/maps/level2.tmx")

    assert (nav.grid.cols, nav.grid.rows, nav.grid.tile) == (100, 100, 64)
    assert len(nav.grid.walls) == 17
    assert not nav.grid.is_open(22, 30)  # wall at x=1408, y=1920


@pytest.mark.parametrize("name", ["", "..", "../level2", "a/b", "a\\b", "C:level2"])
def test_load_room_navigator_rejects_bad_map_names(name):
    with pytest.raises(ValueError):
        load_room_navigator(name)


def test_load_room_navigator_rejects_a_missing_map():
    with pytest.raises(FileNotFoundError):
        load_room_navigator("no_such_map")


def test_load_room_navigator_loads_a_lobby_map():
    assert len(load_room_navigator("level2").grid.walls) == 17


def test_line_clear_rejects_a_line_through_a_diagonal_wall_pinch():
    # Two walls touching only at the corner (192, 64): the gap there has no width.
    grid = make_grid([(128, 64, 192, 128), (192, 0, 256, 64)])

    assert not grid.line_clear(center(2, 0), center(3, 1))


def test_line_clear_rejects_a_line_that_grazes_a_wall_the_box_cannot_pass():
    grid = make_grid([(0, 3 * TILE, 12 * TILE, 3 * TILE + 8)])  # thin wall, row 3

    # The center line stays in row 2, but a 30 px mob would hit the wall's cell.
    assert not grid.line_clear((100, 3 * TILE - 5), (500, 3 * TILE - 5))
    assert grid.line_clear((100, 2 * TILE - 5), (500, 2 * TILE - 5))


def test_direction_does_not_cut_through_a_diagonal_wall_pinch():
    nav = Navigator(make_grid([(128, 64, 192, 128), (192, 0, 256, 64)]))

    dx, dy = nav.direction(center(2, 0), center(3, 1), chasing=True)

    assert abs(dx) != pytest.approx(abs(dy))  # not the straight diagonal


def test_base_fields_survive_any_number_of_player_fields():
    nav = Navigator(make_grid(walls=()))
    nav.direction(center(0, 0), center(11, 7), chasing=False)
    base = dict(nav._base_fields)

    for cx in range(12):
        for cy in range(8):
            nav.direction(center(0, 0), center(cx, cy), chasing=True)

    assert nav._base_fields == base
    assert len(nav._player_fields) <= 32


def test_load_map_navigator_reports_a_corrupt_map_as_value_error(tmp_path):
    bad = tmp_path / "bad.tmx"
    bad.write_text("<map><objectgroup", encoding="utf-8")

    with pytest.raises(ValueError, match="corrupt map"):
        load_map_navigator(bad)


@pytest.mark.parametrize("name", [None, 5, ["level2"], b"level2"])
def test_load_room_navigator_rejects_a_non_string_map_name(name):
    with pytest.raises(ValueError):
        load_room_navigator(name)
