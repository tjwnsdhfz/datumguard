"""Check stored DXF HATCH contours in their own 2D coordinate system, without repair."""

from __future__ import annotations

import math
from collections import Counter
from dataclasses import dataclass
from itertools import pairwise
from typing import Any

from ezdxf.entities.boundary_paths import (
    ArcEdge,
    EdgePath,
    EllipseEdge,
    LineEdge,
    PolylinePath,
    SplineEdge,
)
from ezdxf.lldxf.const import DXFError
from shapely.errors import ShapelyError
from shapely.geometry import MultiPolygon, Polygon
from shapely.ops import unary_union
from shapely.strtree import STRtree

from .dxf_hatch_crossing import review_polyline

type Point = tuple[float, float]
_JOIN = 1e-7  # absolute drawing units; a large map origin must not hide a real gap
_MAX_PATHS = 512
_MAX_POINTS = 32_768


class _Stop(Exception):
    def __init__(self, reason: str, status: str = "invalid") -> None:
        self.reason = reason
        self.status = status


@dataclass
class _Budget:
    remaining: int
    curved: bool = False

    def spend(self, size: int) -> None:
        self.remaining -= size
        if self.remaining < 0:
            raise _Stop("hatch_budget", "skipped")


def _point(value: Any) -> Point:
    x, y = float(value[0]), float(value[1])
    # Keep products used in geometric predicates within double precision range.
    if not (abs(x) <= 1e60 and abs(y) <= 1e60):
        raise _Stop("invalid_coordinate")
    return x, y


def _polyline(path: PolylinePath, budget: _Budget) -> list[Point]:
    vertices = path.vertices
    budget.spend(len(vertices))
    if len(vertices) < 2:
        raise _Stop("degenerate_boundary")
    points = [_point(v) for v in vertices]
    if not path.is_closed and math.dist(points[-1], points[0]) > _JOIN:
        raise _Stop("open_boundary")
    end = len(points) if path.is_closed else len(points) - 1
    result = [points[0]]
    for i in range(end):
        a, b = points[i], points[(i + 1) % len(points)]
        bulge = vertices[i][2]
        if bulge:
            if a == b or not math.isfinite(bulge):
                raise _Stop("invalid_curve")
            budget.curved = True
            # Evaluate the signed arc in the chord frame. This avoids adding a
            # very distant centre to a similarly large radius for small bulges.
            span = 4 * math.atan(bulge)
            n = max(2, math.ceil(abs(math.degrees(span))))
            budget.spend(n - 1)
            dx, dy = b[0] - a[0], b[1] - a[1]
            offset = (1 / bulge - bulge) / 4
            for j in range(1, n):
                angle = span * j / n
                sine, delta = math.sin(angle), 2 * math.sin(angle / 2) ** 2
                u, v = delta / 2 + offset * sine, offset * delta - sine / 2
                result.append(_point((a[0] + u * dx - v * dy, a[1] + u * dy + v * dx)))
        result.append(b)
    result[-1] = points[0]
    return result


def _conic(edge: ArcEdge | EllipseEdge, budget: _Budget) -> list[Point]:
    sweep = edge.end_angle - edge.start_angle
    if not 0 < abs(sweep) <= 360:
        raise _Stop("invalid_curve")
    full = abs(sweep) == 360
    start = math.radians(edge.start_angle)
    span = math.tau if full else math.radians(sweep % 360)
    if isinstance(edge, ArcEdge):
        if not math.isfinite(edge.radius) or edge.radius <= 0:
            raise _Stop("invalid_curve")
        x, y, ratio = edge.radius, 0.0, 1.0
    else:
        x, y = _point(edge.major_axis)
        ratio = edge.ratio
        if not 0 < ratio <= 1 or (x == 0 and y == 0):
            raise _Stop("invalid_curve")
        start = edge.start_param
        span = math.tau if full else (edge.end_param - start) % math.tau
    cx, cy = _point(edge.center)
    n = max(2, math.ceil(math.degrees(span)))
    budget.spend(n)
    result = []
    for i in range(n + 1):
        angle = start + span * i / n
        u, v = math.cos(angle), ratio * math.sin(angle)
        result.append(_point((cx + u * x - v * y, cy + u * y + v * x)))
    if full:
        result[-1] = result[0]
    if not edge.ccw:
        result.reverse()
    return result


def _spline(edge: SplineEdge, budget: _Budget) -> list[Point]:
    # Only evaluate continuous, clamped, bounded-order splines with complete data.
    count, degree = len(edge.control_points), edge.degree
    if edge.periodic or not 1 <= degree <= 8 or not count or count > 512:
        raise _Stop("unsupported_spline", "skipped")
    knots, weights = edge.knot_values, edge.weights
    if (
        not edge.is_valid()
        or len(weights) not in (0, count)
        or bool(weights) != bool(edge.rational)
    ):
        raise _Stop("invalid_curve")
    if any(not 1e-50 <= w <= 1e50 for w in weights):
        raise _Stop("invalid_curve")
    if any(not math.isfinite(k) for k in knots) or knots != sorted(knots):
        raise _Stop("invalid_curve")
    mult = Counter(knots)
    if (
        len(mult) < 2
        or mult.pop(knots[0]) != degree + 1
        or mult.pop(knots[-1]) != degree + 1
        or any(n > degree for n in mult.values())
    ):
        raise _Stop("unsupported_spline", "skipped")
    domain = knots[-1] - knots[0]
    if not 1e-50 <= domain <= 1e50 or any(
        (b - a) / domain < 1e-12 for a, b in pairwise(dict.fromkeys(knots))
    ):
        raise _Stop("unsupported_spline", "skipped")
    for p in edge.control_points:
        _point(p)
    curve = edge.construction_tool()
    # Sample each knot interval, including short spans that uniform sampling misses.
    breaks = list(dict.fromkeys(curve.knots()))
    budget.spend(32 * (len(breaks) - 1))
    params = [a + (b - a) * i / 32 for a, b in pairwise(breaks) for i in range(32)]
    params.append(breaks[-1])
    return [_point(p) for p in curve.points(params)]


def _edges(path: EdgePath, budget: _Budget) -> list[Point]:
    points: list[Point] = []
    for edge in path.edges:
        if isinstance(edge, LineEdge):
            budget.spend(1)
            segment = [_point(edge.start), _point(edge.end)]
        elif isinstance(edge, ArcEdge | EllipseEdge):
            budget.curved = True
            segment = _conic(edge, budget)
        elif isinstance(edge, SplineEdge):
            budget.curved = True
            segment = _spline(edge, budget)
        else:
            raise _Stop("unsupported_edge", "skipped")
        if points and math.dist(points[-1], segment[0]) > _JOIN:
            raise _Stop("edge_gap")
        points.extend(segment[1:] if points else segment)
    if not points:
        raise _Stop("degenerate_boundary")
    if math.dist(points[-1], points[0]) > _JOIN:
        raise _Stop("open_boundary")
    points[-1] = points[0]
    return points


def _polygon(path: Any, budget: _Budget) -> Polygon:
    if isinstance(path, PolylinePath):
        points = _polyline(path, budget)
    elif isinstance(path, EdgePath):
        points = _edges(path, budget)
    else:
        raise _Stop("unsupported_edge", "skipped")
    if len(set(points)) < 3:
        raise _Stop("degenerate_boundary")
    polygon = Polygon(points)
    if not polygon.is_valid:
        raise _Stop("self_intersection")
    if not math.isfinite(polygon.area) or polygon.area <= 0:
        raise _Stop("degenerate_boundary")
    return polygon


def _nesting(rings: list[Polygon], *, sampled: bool) -> tuple[list[int], int]:
    depths = [0] * len(rings)
    parent: dict[int, int] = {}
    contacts = 0
    tree = STRtree(rings)
    borders = [polygon.exterior for polygon in rings]
    budget = _Budget(1_000_000)
    for i, polygon in enumerate(rings):
        for j in tree.query(polygon):
            if i <= j:
                continue
            budget.spend(len(borders[i].coords) + len(borders[j].coords))
            if borders[i].intersects(borders[j]):
                if polygon.overlaps(rings[j]) or polygon.equals(rings[j]):
                    raise _Stop("intersecting_loops", "skipped")
                # A hole can touch the shell at a point. Do not infer this
                # from sampled curves, or accept any shared line segments.
                if sampled or not borders[i].relate_pattern(borders[j], "0********"):
                    raise _Stop("touching_loops", "skipped")
                contacts += 1
            if polygon.contains(rings[j]):
                outer, inner = i, j
            elif rings[j].contains(polygon):
                outer, inner = j, i
            else:
                continue
            depths[inner] += 1
            if inner not in parent or rings[outer].area < rings[parent[inner]].area:
                parent[inner] = outer
    if contacts:
        # Pairwise tests alone cannot rule out contacts forming a chain of
        # holes that splits a shell. Validate the complete even/odd fill.
        filled = MultiPolygon(
            [
                Polygon(borders[i], [borders[j] for j, k in parent.items() if k == i])
                for i, depth in enumerate(depths)
                if depth % 2 == 0
            ]
        )
        if not filled.is_valid:
            raise _Stop("touching_loops", "skipped")
    return depths, contacts


def _adjacent_shells(paths: list[Any], rings: list[Polygon]) -> bool:
    """A shared straight segment between adjacent shells does not erase either area.

    This is strictly a test of disjoint interiors and additive planar area. Never
    dissolve a hole, fix a self-intersection or merge a chain of overlapping rings.
    """
    if not 2 <= len(rings) <= 64 or sum(len(r.exterior.coords) for r in rings) > 8192:
        return False
    if not all(p.path_type_flags & 1 for p in paths):
        return False
    tree = STRtree(rings)
    for i, polygon in enumerate(rings):
        for j in tree.query(polygon):
            if i > j and not polygon.relate_pattern(rings[j], "F********"):
                return False
    area = math.fsum(r.area for r in rings)
    union = unary_union(rings)
    return bool(union.is_valid and math.isclose(union.area, area, rel_tol=1e-12, abs_tol=0))


def contour_counts(entity: Any) -> dict[str, int]:
    """Check even filtered-out source contours separately, without inferring fill."""
    stats = {"linear_loops": 0, "sampled_loops": 0, "unresolved_loops": len(entity.paths)}
    if len(entity.paths) > _MAX_PATHS:
        return stats
    budget = _Budget(_MAX_POINTS)
    for path in entity.paths:
        budget.curved = False
        try:
            _polygon(path, budget)
        except (
            _Stop,
            DXFError,
            ArithmeticError,
            AttributeError,
            LookupError,
            ShapelyError,
            TypeError,
            ValueError,
        ):
            if budget.remaining < 0:
                break
            continue
        stats["sampled_loops" if budget.curved else "linear_loops"] += 1
        stats["unresolved_loops"] -= 1
    return stats


@dataclass
class CrossingBudget:
    """Share a pair-test limit across the whole drawing, including nested blocks."""

    remaining: int = 12000

    def check(self, path: PolylinePath) -> dict[str, Any]:
        n = len(path.vertices)
        work = n * (n - 1) // 2
        if n > 65 or work > self.remaining:
            return {"status": "review", "reason": "pair_budget"}
        self.remaining -= work
        return review_polyline([(float(x), float(y), float(b)) for x, y, b in path.vertices])


def review_hatch(entity: Any, *, crossing_budget: CrossingBudget | None = None) -> dict[str, Any]:
    """Report boundary area in OCS units². No display, association or pattern validation.

    Straight contours use polygon geometry. Rounded contours are sampled at up
    to one degree per chord or 32 segments per spline knot interval. Neither
    curved area nor interactions between rings are claimed to be exact. For
    closed bulged polylines, also test self-intersections before sampling.
    The predicates use parsed coordinates, not the original decimal spelling.
    """
    result: dict[str, Any] = {
        "loops": 0,
        "active_loops": 0,
        "holes": 0,
        "area": None,
        "contact_count": 0,
    }
    budget = _Budget(_MAX_POINTS)
    try:
        if entity.dxftype() != "HATCH":
            raise _Stop("malformed_hatch", "skipped")
        result["loops"] = len(entity.paths)
        if result["loops"] > _MAX_PATHS:
            raise _Stop("hatch_budget", "skipped")
        if not result["loops"]:
            raise _Stop("missing_boundary")
        elevation = tuple(getattr(entity.dxf, "elevation", (0, 0, 0)))
        normal = tuple(getattr(entity.dxf, "extrusion", (0, 0, 1)))
        if (
            len(elevation) != 3
            or len(normal) != 3
            or not all(math.isfinite(v) for v in elevation + normal)
            or not 0 < math.hypot(*normal) < math.inf
        ):
            raise _Stop("invalid_coordinate")
        style = entity.dxf.hatch_style
        if style not in (0, 1, 2):
            raise _Stop("hatch_style", "skipped")
        # DXF outermost and ignore styles filter by boundary flags before parity.
        paths = list(entity.paths.rendering_paths(style))
        result["active_loops"] = len(paths)
        if not paths:
            raise _Stop("hatch_style", "skipped")
        checks = crossing_budget or CrossingBudget()
        for path in paths:
            if not isinstance(path, PolylinePath) or not path.is_closed:
                continue
            if len(path.vertices) > _MAX_POINTS:
                raise _Stop("hatch_budget", "skipped")
            if not any(v[2] for v in path.vertices):
                continue
            if any(not math.isfinite(v[2]) for v in path.vertices):
                raise _Stop("invalid_curve")
            evidence = checks.check(path)
            if evidence["status"] == "review":
                result["unresolved_curve_loops"] = result.get("unresolved_curve_loops", 0) + 1
                if evidence["reason"] == "pair_budget":
                    # Area may still be sampled; never call this an analytic clearance.
                    continue
                raise _Stop("ambiguous_curve", "skipped")
            result["analytic_loops"] = result.get("analytic_loops", 0) + 1
            if evidence["status"] == "crossing":
                result["crossings"] = evidence["crossings"]
                result["near_endpoint"] = evidence["near_endpoint"]
                if evidence["near_endpoint"]:
                    raise _Stop("endpoint_sensitive_crossing", "skipped")
                raise _Stop("analytic_crossing")
        rings = [_polygon(path, budget) for path in paths]
        try:
            depths, contacts = _nesting(rings, sampled=budget.curved)
        except _Stop as exc:
            if (
                exc.reason != "touching_loops"
                or budget.curved
                or not _adjacent_shells(paths, rings)
            ):
                raise
            depths, contacts = [0] * len(rings), 0
            result["adjacent_shells"] = True
        if style and max(depths) > 2 - style:
            raise _Stop("hatch_style", "skipped")
        holes = [depth % 2 for depth in depths]
        area = math.fsum(-p.area if h else p.area for p, h in zip(rings, holes, strict=True))
        if not math.isfinite(area) or area <= 0:
            raise _Stop("degenerate_boundary")
        result.update(
            holes=sum(holes),
            contact_count=contacts,
            area=area,
            status="approximate" if budget.curved else "checked",
            reason="curve_sampling" if budget.curved else None,
        )
    except _Stop as exc:
        status = exc.status
        if budget.curved and exc.reason in ("self_intersection", "degenerate_boundary"):
            # The chord approximation itself may introduce a spurious crossing.
            status = "skipped"
        result.update(status=status, reason=exc.reason)
    except (
        DXFError,
        ArithmeticError,
        AttributeError,
        LookupError,
        ShapelyError,
        TypeError,
        ValueError,
    ):
        result.update(status="skipped", reason="malformed_hatch")
    result["sampled"] = budget.curved
    return result
