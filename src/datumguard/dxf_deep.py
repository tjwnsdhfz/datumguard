"""Read-only observations on active DXF geometry. Never a whole-drawing certificate."""

from __future__ import annotations

import math
from collections import Counter
from collections.abc import Callable
from copy import copy
from typing import Any

from ezdxf.lldxf.const import DXFError

from .dxf_block_review import _OTHER_TYPES, review_blocks
from .dxf_hatch_review import CrossingBudget, contour_counts, review_hatch
from .dxf_partial import _HANDLE, Fingerprints, _DigestWriter

_MAX_HATCHES = 10000
_MAX_SAMPLES = 24
_BAD_RECORD = (DXFError, ArithmeticError, AttributeError, LookupError, TypeError, ValueError)


def _hatch_digest(item: Any, *, boundary_only: bool = False) -> str:
    writer = _DigestWriter()
    if boundary_only:
        # Stored contours, elevation and normal only. No pattern, style, seeds or gradient.
        writer.in_body = True
        writer.write_vertex(10, item.dxf.elevation)
        writer.write_vertex(210, item.dxf.extrusion)
        writer.write_tag2(91, len(item.paths))
        for path in item.paths:
            snapshot = copy(path)
            # Group 97 is also used for spline fit points; strip only references.
            snapshot.source_boundary_objects = []
            if hasattr(path, "edges"):
                snapshot.edges = [copy(edge) for edge in path.edges]
            snapshot.export_dxf(writer, "HATCH")
    else:
        item.export_entity(writer)
    if not writer.in_body or not writer.count:
        raise ValueError("No hatch geometry")
    return writer.digest.hexdigest()


def _handle(item: Any) -> str:
    h = str(item.dxf.handle or "").upper()
    return h if _HANDLE.fullmatch(h) and int(h, 16) else ""


class _Hatches:
    def __init__(self, budget: CrossingBudget) -> None:
        self.budget = budget
        self.stats: Counter[str] = Counter()
        self.reasons: Counter[str] = Counter()
        self.samples: list[dict[str, Any]] = []

    def examine(self, item: Any) -> dict[str, Any]:
        self.stats["total"] += 1
        if self.stats["total"] > _MAX_HATCHES:
            self.stats["skipped"] += 1
            self.reasons["hatch_count_limit"] += 1
            return {"status": "skipped", "digest": ""}
        result = review_hatch(item, crossing_budget=self.budget)
        for name in ("analytic_loops", "unresolved_curve_loops", "crossings"):
            self.stats[name] += result.get(name, 0)
        if result.get("near_endpoint"):
            self.stats["near_endpoint_hatches"] += 1
        status = result["status"]
        if status == "checked" and result["loops"] == result["active_loops"]:
            self.stats["linear_loops"] += result["loops"]
        else:
            self.stats.update(contour_counts(item))
        if result.get("adjacent_shells"):
            self.stats["adjacent_shells"] += 1
        self.stats[status] += 1
        for key in ("loops", "active_loops", "holes", "contact_count"):
            self.stats[key] += result[key]
        if result["reason"]:
            self.reasons[result["reason"]] += 1
        if status in ("invalid", "skipped") and len(self.samples) < _MAX_SAMPLES:
            self.samples.append(
                {"handle": _handle(item), "reason": result["reason"], "sampled": result["sampled"]}
            )
        return result

    def summary(self) -> dict[str, Any]:
        keys = (
            "total",
            "checked",
            "approximate",
            "invalid",
            "skipped",
            "loops",
            "active_loops",
            "holes",
            "contact_count",
            "linear_loops",
            "sampled_loops",
            "unresolved_loops",
            "adjacent_shells",
            "analytic_loops",
            "unresolved_curve_loops",
            "crossings",
            "near_endpoint_hatches",
        )
        return {
            **{k: self.stats[k] for k in keys},
            "reasons": dict(sorted(self.reasons.items())),
            "attention": self.samples,
        }


def _dimensions(entities: list[Any]) -> dict[str, int]:
    """Check available measurement inputs, not style, displayed value or design intent."""
    out: Counter[str] = Counter()
    for item in entities:
        if item.dxftype() != "DIMENSION":
            continue
        out["total"] += 1
        try:
            label = str(item.dxf.text or "")
            if label and "<>" not in label:
                out["custom_text"] += 1
            if item.dimtype not in (0, 1) or not all(
                item.dxf.hasattr(k) for k in ("defpoint2", "defpoint3")
            ):
                continue
            # Both extension origins are in WCS. For aligned dimensions, group
            # 50 may be absent, so projecting onto a default X axis loses height.
            delta = item.ocs().from_wcs(item.dxf.defpoint3 - item.dxf.defpoint2)
            if item.dimtype == 1:
                measured = math.hypot(delta.x, delta.y)
            else:
                angle = math.radians(item.dxf.angle)
                measured = abs(delta.x * math.cos(angle) + delta.y * math.sin(angle))
            if math.isfinite(measured):
                out["linear_readable"] += 1
                if item.dxf.hasattr("actual_measurement"):
                    stored = float(item.dxf.actual_measurement)
                    # Keep scaled matches separate from raw measurement matches.
                    if math.isfinite(stored) and stored >= 0:
                        out["stored"] += 1
                        if not math.isclose(measured, stored, rel_tol=1e-8, abs_tol=1e-7):
                            try:
                                scale = float(item.override().get("dimlfac", 1.0))
                            except _BAD_RECORD:
                                scale = 0.0
                            if (
                                scale > 0
                                and math.isfinite(scale)
                                and math.isclose(
                                    measured * scale, stored, rel_tol=1e-8, abs_tol=1e-7
                                )
                            ):
                                out["scale_matches"] += 1
                            else:
                                out["disagreements"] += 1
        except _BAD_RECORD:
            continue
    return {
        k: out[k]
        for k in (
            "total",
            "linear_readable",
            "custom_text",
            "stored",
            "scale_matches",
            "disagreements",
        )
    }


def review_drawing(
    document: Any,
    entities: list[Any],
    payload: Callable[[Any], dict[str, Any]],
    measured_types: frozenset[str],
    *,
    observations: Fingerprints | None = None,
) -> dict[str, Any]:
    """Audit model records and referenced INSERT definitions once per definition.

    In the comparison pass only produce hashes. The two audit passes already check
    topology. Neither pass reads XREFs or evaluates the CAD display engine.
    """
    budget = CrossingBudget()
    model, nested = _Hatches(budget), _Hatches(budget)
    hash_only = observations is not None

    def leaf(item: Any) -> dict[str, Any]:
        if item.dxftype() not in measured_types:
            raise ValueError("Unmeasured entity")
        return payload(item)

    def inside(item: Any) -> dict[str, Any]:
        result = {"status": "checked"} if hash_only else nested.examine(item)
        if result.get("digest") == "":
            return result
        return {"status": result["status"], "digest": _hatch_digest(item)}

    blocks, digests = review_blocks(document, entities, leaf, inside)
    if observations is not None:
        if digests:
            observations["block_content"] = digests
        # Use the same set of unambiguous handles as the existing model record check.
        accepted = observations.get("HATCH", {})
        boundaries: dict[str, str] = {}
        for item in entities:
            if item.dxftype() == "HATCH" and (h := _handle(item)) in accepted:
                try:
                    boundaries[h] = _hatch_digest(item, boundary_only=True)
                except _BAD_RECORD:
                    continue
        if boundaries:
            observations["hatch_boundary"] = boundaries
        return {}

    for item in entities:
        if item.dxftype() == "HATCH":
            model.examine(item)
    other = Counter(
        item.dxftype() if item.dxftype() in _OTHER_TYPES else "OTHER"
        for item in entities
        if item.dxftype() not in measured_types and item.dxftype() not in ("INSERT", "HATCH")
    )
    return {
        "diagnostic_only": True,
        "blocks": blocks,
        "model_hatches": model.summary(),
        "definition_hatches": nested.summary(),
        "dimensions": _dimensions(entities),
        "other_model_records": dict(sorted(other.items())),
    }


def definition_changes(before: Fingerprints, after: Fingerprints) -> dict[str, Any]:
    """Only compare pairs with stable handles and evidence on both sides."""
    out: dict[str, Any] = {"diagnostic_only": True}
    for kind in ("block_content", "hatch_boundary"):
        old, new = before.get(kind, {}), after.get(kind, {})
        common = old.keys() & new.keys()
        different = sorted(h for h in common if old[h] != new[h])
        out[kind] = {
            "paired": len(common),
            "before_unpaired": len(old) - len(common),
            "after_unpaired": len(new) - len(common),
            "changed_handle_count": len(different),
            "changed_handles": different[:50],
        }
    return out
