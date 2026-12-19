"""Analytic self-intersections of closed DXF HATCH polylines in their own plane.

All signs are exact for the supplied numeric values. This does not recover digits
lost on DXF import or decide which crossings a particular CAD tolerance merges.
"""

from __future__ import annotations

import math
from fractions import Fraction as Q
from itertools import combinations
from typing import Any, NamedTuple

_Vec = tuple[Q, Q]
_MAX_EDGES = 64
_NEAR_SQUARED = Q(1, 10**16)


def _sub(a: _Vec, b: _Vec) -> _Vec:
    return a[0] - b[0], a[1] - b[1]


def _add_scaled(a: _Vec, v: _Vec, t: Q) -> _Vec:
    return a[0] + t * v[0], a[1] + t * v[1]


def _normal(a: _Vec) -> _Vec:
    return -a[1], a[0]


def _dot(a: _Vec, b: _Vec) -> Q:
    return a[0] * b[0] + a[1] * b[1]


def _square(a: _Vec) -> Q:
    return _dot(a, a)


def _sign(x: Q) -> int:
    return int(x > 0) - int(x < 0)


def _radical_sign(a: Q, b: Q, d: Q) -> int:
    """Sign of a + b * sqrt(d) for nonnegative d."""
    if not b or not d:
        return _sign(a)
    if _sign(a) == _sign(b):
        return _sign(a)
    return _sign(b) * _sign(b * b * d - a * a)


class _Edge(NamedTuple):
    start: _Vec
    end: _Vec
    bulge: Q
    direction: _Vec
    length2: Q
    center: _Vec
    radius2: Q


def _edge(a: _Vec, b: _Vec, bulge: Q) -> _Edge:
    v = _sub(b, a)
    center = a
    if bulge:
        mid = _add_scaled(a, v, Q(1, 2))
        center = _add_scaled(mid, _normal(v), (1 / bulge - bulge) / 4)
    return _Edge(a, b, bulge, v, _square(v), center, _square(_sub(center, a)))


class _Root(NamedTuple):
    """One support intersection, base + offset * sqrt(d)."""

    base: _Vec
    offset: _Vec = (Q(0), Q(0))
    d: Q = Q(0)
    tangent: bool = False

    def location(self, edge: _Edge) -> int:
        """Return -1 outside, 0 on an endpoint, 1 in the relative interior."""
        w = _sub(self.base, edge.start)
        if edge.bulge:
            # Select the swept side of the chord, including major and clockwise arcs.
            n = _normal(edge.direction)
            return -_sign(edge.bulge) * _radical_sign(_dot(n, w), _dot(n, self.offset), self.d)
        a, b = _dot(w, edge.direction), _dot(self.offset, edge.direction)
        return min(_radical_sign(a, b, self.d), _radical_sign(edge.length2 - a, -b, self.d))

    def near(self, edge: _Edge) -> bool:
        for end in (edge.start, edge.end):
            delta = _sub(self.base, end)
            a = _square(delta) + self.d * _square(self.offset) - edge.length2 * _NEAR_SQUARED
            if _radical_sign(a, 2 * _dot(delta, self.offset), self.d) <= 0:
                return True
        return False


def _roots(a: _Edge, b: _Edge) -> list[_Root] | None:
    """Intersect support lines/circles. None denotes coincident supports."""
    if a.bulge and not b.bulge:
        a, b = b, a
    if not b.bulge:
        n = _normal(b.direction)
        numerator = _dot(n, _sub(b.start, a.start))
        denominator = _dot(n, a.direction)
        if not denominator:
            return [] if numerator else None
        return [_Root(_add_scaled(a.start, a.direction, numerator / denominator))]

    # Foot of the common chord on the line of centers, or of the perpendicular
    # from the circle center to a straight edge. The offset is perpendicular to
    # the former and parallel to the latter.
    if a.bulge:
        v = _sub(b.center, a.center)
        if not _square(v):
            return None if a.radius2 == b.radius2 else []
        t = (_square(v) + a.radius2 - b.radius2) / (2 * _square(v))
        foot, axis = _add_scaled(a.center, v, t), _normal(v)
    else:
        axis = a.direction
        t = _dot(_sub(b.center, a.start), axis) / a.length2
        foot = _add_scaled(a.start, axis, t)
    d = (b.radius2 - _square(_sub(foot, b.center))) / _square(axis)
    if d < 0:
        return []
    if not d:
        return [_Root(foot, tangent=True)]
    return [_Root(foot, axis, d), _Root(foot, (-axis[0], -axis[1]), d)]


def _overlap(a: _Edge, b: _Edge) -> bool:
    """Test finite extents on a common line or circle."""
    if {a.start, a.end} == {b.start, b.end}:
        if not a.bulge:
            return True
        return (a.start == b.start) == (_sign(a.bulge) == _sign(b.bulge))
    return any(
        _Root(p).location(other) > 0
        for edge, other in ((a, b), (b, a))
        for p in (edge.start, edge.end)
    )


def _report(status: str, reason: str, count: int = 0, near: bool = False) -> dict[str, Any]:
    return {"status": status, "reason": reason, "crossings": count, "near_endpoint": near}


def _valid(value: float) -> bool:
    return (
        type(value) in (int, float)
        and abs(value) <= 1e18
        and math.isfinite(value)
        and (not value or abs(value) >= 1e-30)
    )


def review_polyline(vertices: list[tuple[float, float, float]]) -> dict[str, Any]:
    """Check a closed sequence of (x, y, outgoing bulge) vertices.

    Counts transverse interior intersections per edge pair. The near-endpoint
    flag uses 1e-8 of either chord length and never changes the sign tests.
    A clear result concerns this loop only, without other loops or fill rules.
    """
    if len(vertices) > _MAX_EDGES + 1:
        return _report("review", "edge_limit")
    if any(
        not isinstance(v, (list, tuple)) or len(v) != 3 or not all(map(_valid, v)) for v in vertices
    ):
        return _report("review", "invalid_vertex")
    points = [(Q(x), Q(y)) for x, y, _ in vertices]
    if len(points) > 1 and points[-1] == points[0] and not vertices[-1][2]:
        points.pop()
    if len(points) > _MAX_EDGES:
        return _report("review", "edge_limit")
    if len(points) < 2 or len(set(points)) != len(points):
        return _report("review", "degenerate_or_repeated_vertex")
    edges = [
        _edge(p, points[(i + 1) % len(points)], Q(vertices[i][2])) for i, p in enumerate(points)
    ]
    count = 0
    near = False
    issue = ""
    for a, b in combinations(edges, 2):
        hits = _roots(a, b)
        if hits is None:
            if _overlap(a, b):
                issue = "overlap"
            continue
        for hit in hits:
            x, y = hit.location(a), hit.location(b)
            if min(x, y) < 0 or x == y == 0:
                # Distinct vertices guarantee that shared endpoints are adjacent.
                continue
            if not x or not y or hit.tangent:
                issue = issue or "touch"
                continue
            count += 1
            near = near or hit.near(a) or hit.near(b)
    if count:
        return _report("crossing", "proper_intersection", count, near)
    if issue:
        return _report("review", issue)
    return _report("clear", "simple_loop")
