"""Synthetic, in-memory tests for the HATCH boundary diagnostic."""

from __future__ import annotations

import io
import json
import math
from typing import Any

import pytest
from ezdxf.filemanagement import new, read

from datumguard import dxf_hatch_review as review


def _hatch() -> Any:
    return new("R2013", units=4).modelspace().add_hatch()


def _reopened(hatch: Any) -> Any:
    stream = io.StringIO()
    hatch.doc.write(stream)
    stream.seek(0)
    return read(stream).modelspace()[0]


@pytest.mark.parametrize(
    ("style", "active", "area", "holes"), [(0, 4, 72, 1), (1, 3, 68, 1), (2, 2, 104, 0)]
)
def test_islands_order_independent_and_style_aware(
    style: int, active: int, area: int, holes: int
) -> None:
    h = _hatch()
    h.dxf.hatch_style = style
    h.dxf.extrusion = (1, 0, 0)  # local area is not an XY projection
    h.paths.add_polyline_path([(4, 4), (6, 4), (6, 6), (4, 6)], flags=0)
    h.paths.add_polyline_path([(2, 2), (8, 2), (8, 8), (2, 8)], flags=16)
    h.paths.add_polyline_path([(0, 0), (10, 0), (10, 10), (0, 10)], flags=1)
    h.paths.add_polyline_path([(12, 0), (14, 0), (14, 2), (12, 2)], flags=1)
    assert review.review_hatch(_reopened(h)) == {
        "status": "checked",
        "reason": None,
        "loops": 4,
        "active_loops": active,
        "area": area,
        "holes": holes,
        "sampled": False,
        "contact_count": 0,
    }


@pytest.mark.parametrize("bulge", [1, -1, 0.5, -2])
def test_signed_bulge_segment(bulge: float) -> None:
    h = _hatch()
    poly = h.paths.add_polyline_path([(0, 0, bulge), (2, 0), (0, 0)])
    before = list(poly.vertices)
    result = review.review_hatch(h)
    angle = abs(4 * math.atan(bulge))
    radius = 1 / math.sin(angle / 2)
    expected_area = (angle - math.sin(angle)) * radius**2 / 2
    assert result["status"] == "approximate"
    assert result["area"] == pytest.approx(expected_area, rel=3e-4)
    assert poly.vertices == before


@pytest.mark.parametrize("ellipse", [False, True])
@pytest.mark.parametrize("ccw", [True, False])
def test_partial_curve_traversal_and_roundtrip(ellipse: bool, ccw: bool) -> None:
    h = _hatch()
    path = h.paths.add_edge_path()
    if ellipse:
        path.add_ellipse((1, 2), (4, 0), 0.5, start_angle=0, end_angle=180, ccw=ccw)
    else:
        path.add_arc((1, 2), 4, start_angle=0, end_angle=180, ccw=ccw)
    a, b = (-3, 2), (5, 2)
    start, end = (a, b) if ccw else (b, a)
    path.add_line(start, end)
    result = review.review_hatch(_reopened(h))
    assert result["status"] == "approximate"
    assert result["area"] == pytest.approx(math.pi * (4 if ellipse else 8), rel=1e-4)
    path.edges[0].ccw = not ccw
    assert review.review_hatch(h)["reason"] == "edge_gap"


def test_mixed_path_types_with_full_ellipse_cutout() -> None:
    h = _hatch()
    h.paths.add_polyline_path([(0, 0), (0, 10), (10, 10), (10, 0)])
    h.paths.add_edge_path(flags=16).add_ellipse((5, 5), (0, 2), 0.5, ccw=False)
    result = review.review_hatch(_reopened(h))
    assert result["holes"] == 1
    assert result["area"] == pytest.approx(100 - 2 * math.pi, abs=0.001)


def test_clamped_spline_and_unsupported_degree() -> None:
    h = _hatch()
    path = h.paths.add_edge_path()
    spline = path.add_spline(control_points=[(0, 0), (2, 2), (4, 0)], degree=2)
    path.add_line((4, 0), (0, 0))
    result = review.review_hatch(_reopened(h))
    assert result["status"] == "approximate"
    assert result["area"] == pytest.approx(8 / 3, rel=0.002)
    spline.knot_values = [0.0] * 6
    assert review.review_hatch(h)["status"] == "skipped"
    spline.degree = 97
    assert review.review_hatch(h)["reason"] == "unsupported_spline"


def test_edge_gaps_at_large_origin_and_no_automatic_bridge() -> None:
    h = _hatch()
    path = h.paths.add_edge_path()
    x = 1_000_000_000
    path.add_line((x, 0), (x + 10, 0))
    path.add_line((x + 10, 0), (x, 10))
    assert review.review_hatch(h)["reason"] == "open_boundary"
    last = path.add_line((x, 10), (x, 0))
    assert review.review_hatch(h)["area"] == 50
    last.start = last.start + (0.001, 0)
    result = review.review_hatch(h)
    assert result["reason"] == "edge_gap"
    assert result["area"] is None


def test_nonclosed_flag_allows_only_explicit_closure() -> None:
    h = _hatch()
    poly = h.paths.add_polyline_path([(0, 0), (10, 0), (0, 2)], is_closed=False)
    assert review.review_hatch(h)["reason"] == "open_boundary"
    poly.vertices.append((0, 0, 0))
    assert review.review_hatch(h)["area"] == 10


@pytest.mark.parametrize(
    ("points", "reason"),
    [
        ([(0, 0), (1, 1)], "degenerate_boundary"),
        ([(0, 0), (1, 1), (0, 1), (1, 0)], "self_intersection"),
        ([(0, 0), (1, 1), (0, math.nan)], "invalid_coordinate"),
    ],
)
def test_no_result_for_bad_polygons(points: list[tuple[float, float]], reason: str) -> None:
    h = _hatch()
    h.paths.add_polyline_path(points)
    result = review.review_hatch(h)
    assert result["status"] == "invalid"
    assert result["reason"] == reason and result["area"] is None
    json.dumps(result, allow_nan=False)


@pytest.mark.parametrize(
    ("inner", "reason"),
    [
        ([(0, 3), (0, 4), (3, 3)], "touching_loops"),  # shared segment
        ([(0, 5), (5, 4), (10, 5), (5, 6)], "touching_loops"),  # disconnected
        ([(-1, 3), (3, 2), (3, 8)], "intersecting_loops"),
    ],
)
def test_ambiguous_holes_are_inconclusive(inner: list[tuple[int, int]], reason: str) -> None:
    h = _hatch()
    h.paths.add_polyline_path([(0, 0), (10, 0), (10, 10), (0, 10)])
    h.paths.add_polyline_path(inner, flags=16)
    result = review.review_hatch(h)
    assert result["status"] == "skipped" and result["reason"] == reason
    assert result["area"] is None


def test_tangent_hole_and_shell_with_verified_topology() -> None:
    h = _hatch()
    h.paths.add_polyline_path([(0, 3), (3, 2), (3, 8)], flags=16)
    h.paths.add_polyline_path([(0, 0), (10, 0), (10, 10), (0, 10)])
    h.paths.add_polyline_path([(10, 10), (12, 10), (12, 12), (10, 12)])
    result = review.review_hatch(_reopened(h))
    assert result["contact_count"] == 2
    assert result["status"] == "checked" and result["area"] == 95
    assert result["holes"] == 1


def test_exact_crossing_with_a_bulged_edge_precedes_chord_sampling() -> None:
    h = _hatch()
    h.paths.add_polyline_path([(0, 0), (3, 3, 0.3), (0, 3), (3, 0)])
    result = review.review_hatch(h)
    assert not result["sampled"]
    assert result["reason"] == "analytic_crossing" and result["status"] == "invalid"
    assert result["crossings"] == 1 and result["area"] is None


def test_nearly_closed_arc_does_not_hide_a_large_gap() -> None:
    h = _hatch()
    h.paths.add_edge_path().add_arc((0, 0), 1e7, end_angle=359.999999999)
    assert review.review_hatch(h)["reason"] == "open_boundary"


@pytest.mark.parametrize("attribute", ["elevation", "extrusion"])
@pytest.mark.parametrize("bad", [math.inf, math.nan])
def test_nonfinite_hatch_plane_rejected_after_reopening(attribute: str, bad: float) -> None:
    h = _hatch()
    h.paths.add_polyline_path([(0, 0), (10, 0), (0, 10)])
    setattr(h.dxf, attribute, (1 if attribute == "extrusion" else 0, 0, bad))
    result = review.review_hatch(_reopened(h))
    assert result["status"] == "invalid" and result["reason"] == "invalid_coordinate"
    assert result["area"] is None


def test_zero_plane_normal_rejected() -> None:
    h = _hatch()
    h.paths.add_polyline_path([(0, 0), (10, 0), (0, 10)])
    # The usual setter repairs this before the reviewer sees it.
    h.dxf.unprotected_set("extrusion", (0, 0, 0))
    assert review.review_hatch(h)["reason"] == "invalid_coordinate"


def test_invalid_and_oversized_inputs_fail_closed(monkeypatch: pytest.MonkeyPatch) -> None:
    h = _hatch()
    assert review.review_hatch(h)["reason"] == "missing_boundary"
    circle = h.paths.add_edge_path().add_arc((1, 2), -1)
    assert review.review_hatch(h)["reason"] == "invalid_curve"
    circle.radius = 3
    monkeypatch.setattr(review, "_MAX_POINTS", 12)
    assert review.review_hatch(h)["reason"] == "hatch_budget"
    monkeypatch.setattr(review, "_MAX_PATHS", 0)
    assert review.review_hatch(h)["status"] == "skipped"
    assert review.review_hatch(None)["area"] is None
