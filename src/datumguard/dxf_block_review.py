"""Bounded evidence about reachable, static DXF block definitions.

Hashes compare definition-local primitives and nested transforms. A model-space
INSERT is the lookup key; its own placement is compared by dxf_partial. Nothing
is exploded, rendered, loaded from an external path or promoted to full equality.
"""

from __future__ import annotations

import hashlib
import json
import re
from collections import Counter
from collections.abc import Callable
from dataclasses import dataclass
from typing import Any

from ezdxf.lldxf.const import DXFError

from .dxf_partial import _DigestWriter

_MAX_ROOTS = 10_000
_MAX_DEFINITIONS = 10_000
_MAX_ENTITIES = 250_000
_MAX_DEPTH = 16
_MAX_VISITS = 1_000_000
_MAX_ATTRIBS = 4096
# Do not pass arbitrary custom/proxy names through the public diagnostics.
_OTHER_TYPES = frozenset(
    "3DSOLID ACAD_PROXY_ENTITY ACAD_TABLE ATTRIB ATTDEF BODY DGNUNDERLAY DIMENSION DWFUNDERLAY "
    "HELIX IMAGE LEADER MESH MLEADER MLINE MULTILEADER OLE2FRAME OLEFRAME PDFUNDERLAY REGION RTEXT "
    "SHAPE UNDERLAY VIEWPORT WIPEOUT".split()
)
_BAD_DXF = (DXFError, ArithmeticError, AttributeError, LookupError, TypeError, ValueError)
type Payload = Callable[[Any], dict[str, Any]]


def _digest(data: object) -> str:
    encoded = json.dumps(data, allow_nan=False, sort_keys=True, separators=(",", ":"))
    return hashlib.sha256(encoded.encode("ascii")).hexdigest()


def _placement(ref: Any, issues: set[str]) -> str:
    """Capture the entire MINSERT grid symbolically, including reflections and OCS."""
    dxf = ref.dxf
    scale = (float(dxf.xscale), float(dxf.yscale), float(dxf.zscale))
    normal = tuple(dxf.extrusion)
    rows, columns = int(dxf.row_count), int(dxf.column_count)
    if not all(scale) or not any(normal) or min(rows, columns) < 1:
        raise ValueError("Invalid transform")
    if rows * columns > _MAX_ENTITIES:
        issues.add("array_limit")
    if ref.has_extension_dict:
        # This may include XCLIP or dynamic visibility data.
        issues.add("extension_dict")
    attributes = []
    if ref.attribs:
        issues.add("attributes")
        if len(ref.attribs) > _MAX_ATTRIBS:
            raise ValueError("Too many attributes")
        for attribute in ref.attribs:
            writer = _DigestWriter()
            attribute.export_entity(writer)
            attributes.append(writer.digest.hexdigest())
    return _digest(
        [
            tuple(dxf.insert),
            normal,
            scale,
            float(dxf.rotation),
            rows,
            columns,
            float(dxf.row_spacing),
            float(dxf.column_spacing),
            dxf.layer,
            dxf.invisible,
            sorted(attributes),
        ]
    )


@dataclass(frozen=True)
class _Definition:
    base: str
    leaves: list[str]
    children: list[tuple[str, str]]
    issues: set[str]


@dataclass(frozen=True)
class _Result:
    digest: str | None
    issues: frozenset[str]
    depth: int


def _skip(code: str) -> _Result:
    return _Result(None, frozenset([code]), 0)


def review_blocks(
    document: Any,
    entities: list[Any],
    entity_payload: Payload,
    hatch_payload: Payload,
) -> tuple[dict[str, Any], dict[str, str]]:
    """Return per-root counts and definition digests keyed only by unique root handles.

    The caller rejects unmeasured entity types via ValueError. Definition and
    primitive counts are unique source records, never multiplied by array sizes.
    Reasons overlap and count affected model-space INSERT records.
    """
    definitions: dict[str, _Definition | _Result] = {}
    cache: dict[str, _Result] = {}
    hatches: Counter[str] = Counter()
    reasons: Counter[str] = Counter()
    unsupported: Counter[str] = Counter()
    records = visits = measured = local = 0

    def read_definition(key: str) -> _Definition | _Result:
        nonlocal local, records, measured
        layout = document.blocks.get(key)
        if layout is None or layout.is_any_layout:
            return _skip("missing")
        block, record = layout.block, layout.block_record
        if record.is_xref or block.dxf.flags & 16 or block.dxf.xref_path:
            return _skip("xref")
        issues: set[str] = set()
        if record.has_xdata("AcDbDynamicBlockGUID") or record.has_xdata("AcDbBlockRepBTag"):
            issues.add("dynamic")
        if block.has_extension_dict or record.has_extension_dict:
            issues.add("extension_dict")
        base = _digest([tuple(block.dxf.base_point), record.dxf.units])
        local += 1
        leaves: list[str] = []
        children: list[tuple[str, str]] = []
        for item in layout:
            if records >= _MAX_ENTITIES:
                return _skip("entity_limit")
            records += 1
            kind = item.dxftype()
            try:
                if kind == "INSERT":
                    children.append((item.dxf.name.lower(), _placement(item, issues)))
                elif kind == "HATCH":
                    sample = hatch_payload(item)
                    status, token = sample["status"], sample["digest"]
                    if status not in ("checked", "approximate", "invalid", "skipped"):
                        raise ValueError("Unknown review status")
                    if not token:
                        raise ValueError("Unobserved boundary")
                    leaves.append(_digest(["HATCH", token]))
                    hatches[status] += 1
                    if status != "checked":
                        issues.add("hatch_" + status)
                else:
                    leaves.append(_digest([kind, entity_payload(item)]))
                    measured += 1
            except _BAD_DXF:
                if kind == "HATCH":
                    hatches["skipped"] += 1
                    issues.add("hatch_skipped")
                elif kind == "INSERT":
                    issues.add("invalid_transform")
                else:
                    issues.add("unsupported_entity")
                    unsupported[kind if kind in _OTHER_TYPES else "OTHER"] += 1
        if not leaves and not children and not issues:
            issues.add("empty")
        return _Definition(base, leaves, children, issues)

    def resolve(key: str, path: frozenset[str]) -> _Result:
        nonlocal visits
        visits += 1
        if visits > _MAX_VISITS:
            return _skip("visit_limit")
        if key in path:
            return _skip("cycle")
        if len(path) >= _MAX_DEPTH:
            return _skip("depth_limit")
        saved = cache.get(key)
        if saved and saved.depth + len(path) <= _MAX_DEPTH:
            return saved
        if key not in definitions:
            if len(definitions) >= _MAX_DEFINITIONS:
                return _skip("definition_limit")
            try:
                definitions[key] = read_definition(key)
            except _BAD_DXF:
                definitions[key] = _skip("invalid_definition")
        item = definitions[key]
        if isinstance(item, _Result):
            return item

        # Repeated visits to a path-limited graph must pay for rehashing
        # every included leaf, even when a cycle prevents memoization.
        visits += len(item.leaves)
        if visits > _MAX_VISITS:
            return _skip("visit_limit")
        issues = set(item.issues)
        tokens = item.leaves.copy()
        depth = 1
        for name, placement in item.children:
            child = resolve(name, path | {key})
            issues.update(child.issues)
            depth = max(depth, child.depth + 1)
            if child.digest:
                tokens.append(_digest(["INSERT", placement, child.digest]))
            if "visit_limit" in child.issues:
                return child
        signature = _digest([item.base, sorted(tokens)]) if tokens else None
        result = _Result(signature, frozenset(issues), depth)
        # Path-specific failures must not contaminate another, shallower root.
        if not issues.intersection({"cycle", "depth_limit"}):
            cache[key] = result
        return result

    roots = [e for e in entities if e.dxftype() == "INSERT"]
    handles = [str(e.dxf.handle or "").upper() for e in roots]
    counts = Counter(handles)
    outputs: dict[str, str] = {}
    attention: list[dict[str, Any]] = []
    checked = partial = max_depth = 0
    for index, (ref, handle) in enumerate(zip(roots, handles, strict=True)):
        if index >= _MAX_ROOTS:
            reasons["root_limit"] += len(roots) - index
            break
        if not re.fullmatch(r"[0-9A-F]{1,16}", handle) or int(handle, 16) == 0:
            reasons["invalid_handle"] += 1
            continue
        if counts[handle] > 1:
            reasons["duplicate_handle"] += 1
            continue
        warnings: set[str] = set()
        try:
            _placement(ref, warnings)
            key = ref.dxf.name.lower()
        except _BAD_DXF:
            reasons["invalid_transform"] += 1
            continue
        root = resolve(key, frozenset())
        max_depth = max(max_depth, root.depth)
        warnings.update(root.issues)
        reasons.update(warnings)
        if warnings and (not root.digest or len(attention) < 12) and len(attention) < 24:
            attention.append(
                {"handle": handle, "partial": bool(root.digest), "reasons": sorted(warnings)}
            )
        if root.digest:
            outputs[handle] = root.digest
            if warnings:
                partial += 1
            else:
                checked += 1

    return {
        "total": len(roots),
        "checked": checked,
        "partial": partial,
        "skipped": len(roots) - len(outputs),
        "definitions": local,
        "entities": records,
        "measured": measured,
        "hatches": dict(hatches),
        "reasons": dict(sorted(reasons.items())),
        "unsupported_types": dict(sorted(unsupported.items())),
        "max_depth": max_depth,
        "fingerprints": len(outputs),
        "attention": attention,
    }, outputs
