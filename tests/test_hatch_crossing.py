"""Synthetic closed loops. All coordinates are invented for these tests."""

from __future__ import annotations

import math

import pytest

from datumguard.dxf_hatch_crossing import review_polyline


def test_shared_endpoints_and_redundant_closure() -> None:
    loop = [(0.0, 0.0, 0.0), (1.0, 0.0, 0.0), (2.0, 0.0, 0.0), (1.0, 1.0, 0.0)]
    assert (
        review_polyline(loop)
        == review_polyline(loop + [loop[0]])
        == {
            "status": "clear",
            "reason": "simple_loop",
            "crossings": 0,
            "near_endpoint": False,
        }
    )


def test_bow_tie_and_translation() -> None:
    for offset in (0, 10**12):
        result = review_polyline(
            [(offset + x, offset + y, 0) for x, y in [(0, 0), (2, 2), (2, 0), (0, 2)]]
        )
        assert result == {
            "status": "crossing",
            "crossings": 1,
            "reason": "proper_intersection",
            "near_endpoint": False,
        }


@pytest.mark.parametrize("direction", [-1, 1])
def test_finite_arc_crossing_one_float_step_inside_and_outside(direction: int) -> None:
    # A semicircle of radius 2 meets the vertical segment at x=0.
    loop = [
        (-2.0, 0.0, float(direction)),
        (2.0, 0.0, 0.0),
        (3.0, -3.0 * direction, 0.0),
        (0.0, -3.0 * direction, 0.0),
    ]
    tail = [(-3.0, -3.0 * direction, 0.0)]
    inside = review_polyline(loop + [(0.0, direction * math.nextafter(-2, 0), 0.0)] + tail)
    assert inside["status"] == "crossing" and inside["crossings"] == 2
    assert inside["near_endpoint"]
    outside = review_polyline(loop + [(0.0, direction * math.nextafter(-2, -3), 0.0)] + tail)
    assert outside["status"] == "clear"
    touch = review_polyline(loop + [(0.0, direction * -2.0, 0.0)] + tail)
    assert touch["status"] == "review" and touch["reason"] == "touch"


def test_unselected_half_of_circle_and_major_arc() -> None:
    assert review_polyline([(-2, 0, 1), (2, 0, 0), (0, 3, 0)])["status"] == "clear"
    major = [
        (-2.0, 0.0, 2.0),
        (2.0, 0.0, 0.0),
        (8.0, -5.0, 0.0),
        (0.0, -5.0, 0.0),
        (0.0, -3.0, 0.0),
    ]
    assert review_polyline(major)["crossings"] == 1


def test_tangent_and_nonadjacent_endpoint_are_not_proper_crossings() -> None:
    tangent = review_polyline([(-2, 0, 1), (2, 0, 0), (3, -2, 0), (-3, -2, 0)])
    assert tangent["status"] == "review" and tangent["reason"] == "touch"
    tee = review_polyline([(0, 0, 0), (4, 0, 0), (4, 2, 0), (2, 0, 0), (0, 2, 0)])
    assert tee["status"] == "review" and tee["crossings"] == 0


def test_arc_arc_pair_can_have_two_crossings() -> None:
    result = review_polyline([(-2, 0, 1), (2, 0, 0), (2, -3, 1), (-2, -3, 0)])
    assert result["status"] == "crossing" and result["crossings"] == 2


def test_adjacent_edges_can_cross_away_from_shared_vertex() -> None:
    result = review_polyline([(-2, 0, 1), (2, 0, 0), (0, -3, 0)])
    assert result["crossings"] == 2


def test_common_support_and_backtracking() -> None:
    assert review_polyline([(-1, 0, 1), (1, 0, 1)])["status"] == "clear"
    assert review_polyline([(-1, 0, 1), (1, 0, -1)])["reason"] == "overlap"
    assert review_polyline([(0, 0, 0), (3, 0, 0), (1, 0, 0), (0, 1, 0)])["reason"] == "overlap"


@pytest.mark.parametrize(
    "vertices",
    [
        [],
        [(0, 0, 0)],
        [(0, 0, 0), (0, 0, 1), (1, 1, 0)],
        [(0, 0, 0), (1, 1, math.nan), (1, 0, 0)],
        [(0, 0, 0), (math.inf, 1, 0), (1, 0, 0)],
        [(x, x, 0) for x in range(100)],
    ],
)
def test_invalid_or_over_budget_is_inconclusive(vertices: list[tuple[float, float, float]]) -> None:
    assert review_polyline(vertices)["status"] == "review"
