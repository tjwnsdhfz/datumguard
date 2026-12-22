from __future__ import annotations

import base64
import hashlib
import importlib
import io
import json
import math
import os
import re
import struct
import sys
import tempfile
import uuid
from collections import Counter
from itertools import chain, islice
from pathlib import Path
from typing import Any, cast

import ezdxf
from ezdxf import bbox, recover
from ezdxf.filemanagement import readfile
from ezdxf.lldxf.const import DXFError
from ezdxf.lldxf.tagger import ascii_tags_loader, binary_tags_loader

from .artifact_models import (
    ArtifactAuditResponse,
    ArtifactComparisonResponse,
    ArtifactFormat,
    ArtifactMetric,
    AuditIssue,
    DxfCompleteness,
    DxfEntitySupport,
    DxfSupportLevel,
    PreviewMesh,
)
from .cad_subprocess import CadWorkerFailure, run_cad_worker, run_parser_worker
from .dxf_deep import definition_changes, review_drawing
from .dxf_object_review import compare_objects, review_objects
from .dxf_partial import Fingerprints, partial_changes, partial_fingerprints
from .dxf_preview import render_dxf_svg as _render_dxf_svg
from .models import ErrorInfo, Evidence, Violation
from .operations import ARTIFACT_SINGLE_FLIGHT


def _configured_artifact_limit() -> int:
    raw = os.getenv("DATUMGUARD_MAX_ARTIFACT_BYTES", "").strip()
    try:
        configured = int(raw) if raw else 20 * 1024 * 1024
    except ValueError:
        configured = 20 * 1024 * 1024
    return min(max(configured, 1024), 64 * 1024 * 1024)


MAX_ARTIFACT_BYTES = _configured_artifact_limit()
MAX_PAIRED_DXF_BYTES = 1024 * 1024
MAX_PREVIEW_TRIANGLES = 3500
MAX_ISSUES = 100
DXF_SUPPORT_MATRIX_VERSION = "2026-07-13.1"
MAX_DXF_MODELSPACE_ENTITIES = 100_000
MAX_DXF_BLOCK_DEFINITIONS = 10_000
MAX_DXF_NESTED_ENTITIES = 250_000
MAX_DXF_EXPANDED_ENTITIES = 250_000
MAX_DXF_INSERTS = 10_000
MAX_DXF_NESTING_DEPTH = 16
MAX_DXF_RENDER_ENTITIES = 50_000

_DXF_MEASURED_TYPES = frozenset(
    {
        "3DFACE",
        "ARC",
        "CIRCLE",
        "ELLIPSE",
        "LINE",
        "LWPOLYLINE",
        "MTEXT",
        "POINT",
        "POLYLINE",
        "RAY",
        "SOLID",
        "SPLINE",
        "TEXT",
        "TRACE",
        "XLINE",
    }
)
_DXF_RENDER_ONLY_TYPES = frozenset(
    {
        "ACAD_TABLE",
        "ATTRIB",
        "ATTDEF",
        "DIMENSION",
        "HATCH",
        "HELIX",
        "INSERT",
        "LEADER",
        "MESH",
        "MLEADER",
        "MLINE",
        "MULTILEADER",
        "SHAPE",
        "VIEWPORT",
    }
)
_DXF_UNSUPPORTED_TYPES = frozenset(
    {
        "ACAD_PROXY_ENTITY",
        "BODY",
        "DGNUNDERLAY",
        "DWFUNDERLAY",
        "IMAGE",
        "OLE2FRAME",
        "OLEFRAME",
        "PDFUNDERLAY",
        "REGION",
        "UNDERLAY",
        "WIPEOUT",
    }
)

_FORMAT_MEDIA_TYPES: dict[ArtifactFormat, str] = {
    "dxf": "image/vnd.dxf",
    "step": "model/step",
    "ifc": "application/x-step",
}


def _sha256(data: bytes) -> str:
    return f"sha256:{hashlib.sha256(data).hexdigest()}"


def _safe_filename(filename: str) -> str:
    return (Path(filename).name or "artifact")[0:255]


def _detect_format(filename: str, data: bytes) -> ArtifactFormat | None:
    suffix = Path(filename).suffix.lower()
    if suffix == ".dxf" or data.startswith(b"AutoCAD Binary DXF"):
        return "dxf"
    if suffix == ".ifc":
        return "ifc"
    if suffix in {".step", ".stp", ".p21"} or data.lstrip().startswith(b"ISO-10303-21"):
        return "step"
    if b"FILE_SCHEMA" in data[:8192] and b"IFC" in data[:8192].upper():
        return "ifc"
    return None


def _error_info(code: str, message: str, details: dict[str, Any]) -> ErrorInfo:
    return ErrorInfo(
        code=code,
        message=message,
        details=details,
        correlation_id=str(uuid.uuid4()),
    )


def _failed_audit(
    filename: str,
    data: bytes,
    *,
    code: str,
    message: str,
    details: dict[str, Any] | None = None,
    artifact_format: ArtifactFormat | None = None,
) -> ArtifactAuditResponse:
    safe_name = _safe_filename(filename)
    detail_payload = details or {}
    issue = AuditIssue(code=code, severity="error", message=message, details=detail_payload)
    return ArtifactAuditResponse(
        status="failed_verification",
        artifact_hash=_sha256(data) if data else None,
        format=artifact_format,
        filename=safe_name,
        media_type=(
            _FORMAT_MEDIA_TYPES[artifact_format]
            if artifact_format is not None
            else "application/octet-stream"
        ),
        byte_size=len(data),
        issues=[issue],
        violations=[Violation(code=code, message=message, details=detail_payload)],
        error=_error_info(code, message, detail_payload),
    )


def _issue_to_violation(issue: AuditIssue) -> Violation:
    return Violation(
        code=issue.code,
        message=issue.message,
        entity_ids=issue.entity_ids,
        repairable=False,
        details=issue.details,
    )


def _status_from_issues(issues: list[AuditIssue]) -> str:
    if any(issue.severity == "error" for issue in issues):
        return "failed_verification"
    if any(issue.severity == "warning" for issue in issues):
        return "needs_confirmation"
    return "audited"


def _auditor_issues(auditor: Any) -> list[AuditIssue]:
    issues: list[AuditIssue] = []
    for item in list(getattr(auditor, "errors", []))[:MAX_ISSUES]:
        issues.append(
            AuditIssue(
                code=f"DG_DXF_AUDIT_{getattr(item, 'code', 'ERROR')}",
                severity="error",
                message=str(item),
                details={"audit_kind": "unrecoverable_error"},
            )
        )
    remaining = max(0, MAX_ISSUES - len(issues))
    for item in list(getattr(auditor, "fixes", []))[:remaining]:
        issues.append(
            AuditIssue(
                code=f"DG_DXF_RECOVERED_{getattr(item, 'code', 'FIX')}",
                severity="warning",
                message=str(item),
                details={"audit_kind": "automatic_recovery", "original_file_modified": False},
            )
        )
    return issues


def _read_dxf(data: bytes) -> tuple[Any, Any]:
    if data.startswith(b"AutoCAD Binary DXF"):
        # readfile() opens the same path again. On Windows the default
        # delete-on-close handle prevents that second open.
        with tempfile.NamedTemporaryFile(suffix=".dxf", delete_on_close=False) as temporary:
            temporary.write(data)
            temporary.flush()
            document = readfile(temporary.name)
            return document, document.audit()
    return recover.read(io.BytesIO(data), errors="strict")


def _has_single_dxf_unit(data: bytes, unit_code: int) -> bool:
    """Check the raw HEADER, since the document reader collapses duplicate keys."""
    if not unit_code or ezdxf.units.unit_name(unit_code) == "unitless":
        return False
    if data.startswith(b"AutoCAD Binary DXF"):
        tags = binary_tags_loader(data)
    else:
        stream = io.TextIOWrapper(io.BytesIO(data), encoding="utf-8-sig", errors="surrogateescape")
        tags = ascii_tags_loader(stream)

    found = False
    in_header = False
    try:
        for code, value in tags:
            if code == 0:
                if in_header:
                    return found and value == "ENDSEC"
                if value != "SECTION":
                    return False
                section = next(tags)
                in_header = section.code == 2 and section.value == "HEADER"
                if not in_header:
                    return False
            elif in_header and code == 9 and value.strip().upper() == "$INSUNITS":
                if found:
                    return False
                unit = next(tags)
                if unit.code != 70 or int(unit.value) != unit_code:
                    return False
                found = True
    except (DXFError, StopIteration, ValueError, TypeError, IndexError, struct.error):
        return False
    return False


def _datumguard_xdata(entities: list[Any]) -> tuple[int, str | None]:
    count = 0
    design_kind: str | None = None
    for entity in entities:
        try:
            tags = entity.get_xdata("DATUMGUARD")
        except (DXFError, ValueError):
            continue
        count += 1
        for tag in tags:
            value = str(getattr(tag, "value", ""))
            if value.startswith("design_kind="):
                design_kind = value.split("=", 1)[1]
    return count, design_kind


def _canonical_value(value: Any, *, digits: int | None = None) -> Any:
    if isinstance(value, bool | int | str) or value is None:
        return value
    if isinstance(value, float):
        if not math.isfinite(value):
            if digits is None:
                raise ValueError("DXF geometry contains a non-finite number")
            return str(value)
        # DXF parameters such as extrusion directions and bulges can change
        # world geometry substantially even below the display precision.
        if digits is None:
            return 0.0 if value == 0.0 else value
        return round(value, digits)
    if hasattr(value, "x") and hasattr(value, "y"):
        coordinates = [float(value.x), float(value.y)]
        if hasattr(value, "z"):
            coordinates.append(float(value.z))
        return [_canonical_value(item, digits=digits) for item in coordinates]
    if isinstance(value, dict):
        return {
            str(key): _canonical_value(item, digits=digits) for key, item in sorted(value.items())
        }
    if isinstance(value, (list, tuple)):
        return [_canonical_value(item, digits=digits) for item in value]
    return str(value)


def _dxf_attributes(entity: Any) -> dict[str, Any]:
    return {
        key: _canonical_value(value)
        for key, value in entity.dxfattribs().items()
        if key not in {"handle", "owner", "paperspace"}
    }


def _entity_payload(entity: Any) -> dict[str, Any]:
    attributes = _dxf_attributes(entity)
    entity_type = entity.dxftype()
    if entity_type == "LWPOLYLINE":
        points = list(entity.get_points("xyseb"))
        attributes["points"] = _canonical_value(points)
        # AutoCAD DXFOUT can explicitly write the zero constant width. With
        # nonzero per-vertex widths, retain the original precedence information.
        if attributes.get("const_width") == 0 and not any(p[2] or p[3] for p in points):
            del attributes["const_width"]
    elif entity_type == "ELLIPSE":
        # The default extrusion of an ellipse is exactly +Z. Never round
        # near-vertical normals or change the sign of a supplied normal.
        if attributes.get("extrusion") == [0.0, 0.0, 1.0]:
            del attributes["extrusion"]
    elif entity_type == "POLYLINE":
        # VERTEX records carry widths, bulges and tangents for classic
        # polylines, or signed face indices (71–74) for polyface meshes.
        # Preserve record order and distinguish omitted widths from zero.
        attributes["vertices"] = [_dxf_attributes(vertex) for vertex in entity.vertices]
    elif entity_type == "SPLINE":
        # Rows can be NumPy arrays. Their display strings can make distinct
        # survey coordinates look identical, so serialize numeric components.
        attributes["control_points"] = _canonical_value([tuple(p) for p in entity.control_points])
        attributes["fit_points"] = _canonical_value([tuple(p) for p in entity.fit_points])
        # Rounding a knot or weight can hide a change to the curve itself.
        attributes["knots"] = list(entity.knots)
        attributes["weights"] = list(entity.weights)
    elif entity_type in {"TEXT", "MTEXT"}:
        try:
            attributes["plain_text"] = entity.plain_text()
        except (AttributeError, TypeError):
            pass
    return {"type": entity_type, "attributes": attributes}


def _entity_support(
    entity: Any,
    xref_names: set[str],
) -> tuple[str, DxfSupportLevel, str]:
    entity_type = str(entity.dxftype()).upper()
    if entity_type == "INSERT":
        block_name = str(getattr(entity.dxf, "name", "") or "")
        if block_name.lower() in xref_names:
            return (
                "INSERT[XREF]",
                "UNSUPPORTED",
                "External reference content is not available for deterministic comparison.",
            )
        return (
            entity_type,
            "RENDER_ONLY",
            "Block placement can be rendered, but nested geometry is not flattened for equality.",
        )
    if entity_type in _DXF_MEASURED_TYPES:
        return (
            entity_type,
            "MEASURED",
            "Canonical DXF attributes and explicit geometry payload are fingerprinted.",
        )
    if entity_type in _DXF_RENDER_ONLY_TYPES:
        return (
            entity_type,
            "RENDER_ONLY",
            "The entity can contribute to preview but is not a complete geometry fingerprint.",
        )
    if entity_type in _DXF_UNSUPPORTED_TYPES:
        return (
            entity_type,
            "UNSUPPORTED",
            "External, opaque, raster, proxy, or clipping content is not measured.",
        )
    return (
        entity_type,
        "UNSUPPORTED",
        "This entity type is not present in the current support matrix.",
    )


def _block_analysis(
    document: Any,
    modelspace_entities: list[Any],
) -> tuple[int, int, int, int, int, bool, set[str], list[Any], list[str]]:
    layouts = list(islice(iter(document.blocks), MAX_DXF_BLOCK_DEFINITIONS + 1))
    budget_exceeded: list[str] = []
    if len(layouts) > MAX_DXF_BLOCK_DEFINITIONS:
        layouts = layouts[:MAX_DXF_BLOCK_DEFINITIONS]
        budget_exceeded.append("block_definitions")

    def references(items: list[Any]) -> tuple[Counter[str], int]:
        refs: Counter[str] = Counter()
        extra = 0
        for item in items:
            if item.dxftype() == "INSERT":
                key = str(item.dxf.get("name", "") or "").lower()
                # Match ezdxf's block table keys. One INSERT record is already
                # counted, but repeated placements and their attributes are not.
                cells = max(1, int(item.mcount))
                extra += cells - 1 + cells * len(item.attribs)
                if key:
                    refs[key] += cells
        return refs, extra

    graph: dict[str, Counter[str]] = {}
    direct_entity_counts: dict[str, int] = {}
    xref_names: set[str] = set()
    nested_entities: list[Any] = []
    nested_entity_count = 0
    insert_count = sum(1 for entity in modelspace_entities if entity.dxftype() == "INSERT")
    for block_layout in layouts:
        name = str(getattr(block_layout, "name", "") or "")
        if not name or block_layout.is_any_layout:
            continue
        block_entity = getattr(block_layout, "block", None)
        block_record = getattr(block_layout, "block_record", None)
        if bool(getattr(block_entity, "is_xref", False)) or bool(
            getattr(block_record, "is_xref", False)
        ):
            xref_names.add(name)
        remaining = MAX_DXF_NESTED_ENTITIES - nested_entity_count
        if remaining <= 0:
            if "nested_entities" not in budget_exceeded:
                budget_exceeded.append("nested_entities")
            break
        block_entities = list(islice(iter(block_layout), remaining + 1))
        if len(block_entities) > remaining:
            block_entities = block_entities[:remaining]
            budget_exceeded.append("nested_entities")
        nested_entity_count += len(block_entities)
        nested_entities.extend(block_entities)
        nested_inserts = [entity for entity in block_entities if entity.dxftype() == "INSERT"]
        insert_count += len(nested_inserts)
        key = name.lower()
        graph[key], extra = references(nested_inserts)
        direct_entity_counts[key] = len(block_entities) + extra

    cyclic = False
    expanded_cap = MAX_DXF_EXPANDED_ENTITIES + 1
    visited: dict[str, tuple[int, int]] = {}

    def traverse(key: str, path: frozenset[str]) -> tuple[int, int]:
        nonlocal cyclic
        if key in path:
            cyclic = True
            return MAX_DXF_NESTING_DEPTH + 1, expanded_cap
        if len(path) > MAX_DXF_NESTING_DEPTH:
            return MAX_DXF_NESTING_DEPTH + 1, expanded_cap
        if key in visited:
            return visited[key]
        depth = 1
        total = direct_entity_counts.get(key, 0)
        for child, multiplicity in graph.get(key, Counter()).items():
            child_depth, count = traverse(child, path | {key})
            depth = max(depth, 1 + child_depth)
            total = min(expanded_cap, total + multiplicity * count)
        visited[key] = (depth, total)
        return depth, total

    max_depth = 0
    roots, extra = references(modelspace_entities)
    expanded_entity_count = min(expanded_cap, len(modelspace_entities) + extra)
    for root_name, multiplicity in roots.items():
        depth, count = traverse(root_name, frozenset())
        max_depth = max(max_depth, depth)
        expanded_entity_count = min(expanded_cap, expanded_entity_count + multiplicity * count)
    if insert_count > MAX_DXF_INSERTS:
        budget_exceeded.append("insert_count")
    if max_depth > MAX_DXF_NESTING_DEPTH:
        budget_exceeded.append("nesting_depth")
    if expanded_entity_count > MAX_DXF_EXPANDED_ENTITIES:
        budget_exceeded.append("expanded_entities")
    if cyclic:
        budget_exceeded.append("cyclic_block_reference")
    return (
        len(graph),
        nested_entity_count,
        expanded_entity_count,
        insert_count,
        max_depth,
        cyclic,
        xref_names,
        nested_entities,
        sorted(set(budget_exceeded)),
    )


def _dxf_completeness(
    document: Any,
    entities: list[Any],
    modelspace_entity_count: int,
    *,
    units_known: bool,
    audit_clean: bool,
) -> DxfCompleteness:
    analysis_truncated = modelspace_entity_count > MAX_DXF_MODELSPACE_ENTITIES
    analyzed_entities = entities[:MAX_DXF_MODELSPACE_ENTITIES]
    (
        block_definition_count,
        nested_entity_count,
        expanded_entity_count,
        insert_count,
        max_depth,
        cyclic,
        xref_names,
        nested_entities,
        budget_exceeded,
    ) = _block_analysis(document, analyzed_entities)
    if analysis_truncated:
        budget_exceeded.append("modelspace_entities")

    xref_keys = {name.lower() for name in xref_names}
    support_counts: Counter[tuple[str, DxfSupportLevel, str]] = Counter(
        _entity_support(entity, xref_keys) for entity in chain(analyzed_entities, nested_entities)
    )
    support_records = [
        DxfEntitySupport(
            entity_type=entity_type,
            support_level=support_level,
            entity_count=count,
            reason=reason,
        )
        for (entity_type, support_level, reason), count in sorted(support_counts.items())
    ]
    unsupported = any(item.support_level == "UNSUPPORTED" for item in support_records)
    render_only = any(item.support_level == "RENDER_ONLY" for item in support_records)
    budgets = {
        "max_modelspace_entities": MAX_DXF_MODELSPACE_ENTITIES,
        "max_block_definitions": MAX_DXF_BLOCK_DEFINITIONS,
        "max_nested_entities": MAX_DXF_NESTED_ENTITIES,
        "max_expanded_entities": MAX_DXF_EXPANDED_ENTITIES,
        "max_inserts": MAX_DXF_INSERTS,
        "max_nesting_depth": MAX_DXF_NESTING_DEPTH,
        "max_render_entities": MAX_DXF_RENDER_ENTITIES,
    }
    # An empty multiset or a reader-repaired model cannot establish
    # equality of the two original drawings, even for supported entities.
    comparison_complete = (
        modelspace_entity_count > 0
        and units_known
        and audit_clean
        and not (analysis_truncated or unsupported or render_only or budget_exceeded or cyclic)
    )
    render_eligible = not (
        unsupported or budget_exceeded or cyclic or expanded_entity_count > MAX_DXF_RENDER_ENTITIES
    )
    return DxfCompleteness(
        support_matrix_version=DXF_SUPPORT_MATRIX_VERSION,
        comparison_complete=comparison_complete,
        render_eligible=render_eligible,
        analysis_truncated=analysis_truncated,
        modelspace_entity_count=modelspace_entity_count,
        block_definition_count=block_definition_count,
        nested_block_entity_count=nested_entity_count,
        estimated_expanded_entity_count=expanded_entity_count,
        insert_count=insert_count,
        max_nesting_depth=(
            MAX_DXF_NESTING_DEPTH + 1
            if cyclic and max_depth <= MAX_DXF_NESTING_DEPTH
            else max_depth
        ),
        cyclic_block_references=cyclic,
        xref_names=sorted(xref_names),
        entity_support=support_records,
        budget_exceeded=sorted(set(budget_exceeded)),
        budgets=budgets,
    )


def _completeness_issues(completeness: DxfCompleteness) -> list[AuditIssue]:
    issues: list[AuditIssue] = []
    unsupported = [
        item.entity_type
        for item in completeness.entity_support
        if item.support_level == "UNSUPPORTED"
    ]
    render_only = [
        item.entity_type
        for item in completeness.entity_support
        if item.support_level == "RENDER_ONLY"
    ]
    if unsupported:
        issues.append(
            AuditIssue(
                code="DG_DXF_ENTITY_UNSUPPORTED",
                severity="warning",
                message="일부 DXF entity는 현재 버전에서 측정하거나 완전 비교할 수 없습니다.",
                details={"entity_types": unsupported},
            )
        )
    if render_only:
        issues.append(
            AuditIssue(
                code="DG_DXF_COMPARISON_INCOMPLETE",
                severity="warning",
                message=(
                    "일부 DXF entity는 preview만 가능하므로 geometry equality를 주장하지 않습니다."
                ),
                details={"entity_types": render_only},
            )
        )
    if completeness.budget_exceeded:
        issues.append(
            AuditIssue(
                code="DG_DXF_COMPLEXITY_BUDGET_EXCEEDED",
                severity="warning",
                message="DXF 복잡도가 안전한 분석 예산을 넘어 완전 비교를 중단했습니다.",
                details={"budgets": completeness.budgets, "exceeded": completeness.budget_exceeded},
            )
        )
    return issues


def _dxf_fingerprints(
    data: bytes,
    *,
    observations: Fingerprints | None = None,
) -> tuple[Counter[str], dict[str, str], DxfCompleteness]:
    document, auditor = _read_dxf(data)
    modelspace = document.modelspace()
    entity_count = len(modelspace)
    entities = list(islice(iter(modelspace), MAX_DXF_MODELSPACE_ENTITIES + 1))
    completeness = _dxf_completeness(
        document,
        entities,
        entity_count,
        units_known=_has_single_dxf_unit(data, int(document.units)),
        audit_clean=not (auditor.has_errors or auditor.has_fixes),
    )
    return _fingerprints_from_document(document, entities, completeness, observations)


def _fingerprints_from_document(
    document: Any,
    entities: list[Any],
    completeness: DxfCompleteness,
    observations: Fingerprints | None,
) -> tuple[Counter[str], dict[str, str], DxfCompleteness]:
    xref_names = {name.lower() for name in completeness.xref_names}
    fingerprints: Counter[str] = Counter()
    handles: dict[str, str] = {}
    for entity in entities[:MAX_DXF_MODELSPACE_ENTITIES]:
        _entity_type, support_level, _reason = _entity_support(entity, xref_names)
        if support_level != "MEASURED":
            continue
        payload = _entity_payload(entity)
        serialized = json.dumps(
            payload, ensure_ascii=True, sort_keys=True, allow_nan=False, separators=(",", ":")
        )
        fingerprint = hashlib.sha256(serialized.encode("utf-8")).hexdigest()
        fingerprints[fingerprint] += 1
        handle = str(getattr(entity.dxf, "handle", "") or "")
        if handle:
            handles[handle] = fingerprint
    if observations is not None:
        scoped = entities[:MAX_DXF_MODELSPACE_ENTITIES]
        observations.update(partial_fingerprints(scoped))
        review_drawing(
            document, scoped, _entity_payload, _DXF_MEASURED_TYPES, observations=observations
        )
    return fingerprints, handles, completeness


def _audit_dxf(
    filename: str,
    data: bytes,
    artifact_hash: str,
    *,
    revision: dict[str, Any] | None = None,
) -> ArtifactAuditResponse:
    try:
        document, auditor = _read_dxf(data)
    except (OSError, UnicodeError, DXFError, ValueError) as exc:
        return _failed_audit(
            filename,
            data,
            code="DG_ARTIFACT_DXF_READ_FAILED",
            message="DXF 파일을 구조적으로 읽을 수 없습니다.",
            details={"exception": type(exc).__name__},
            artifact_format="dxf",
        )

    modelspace = document.modelspace()
    modelspace_entity_count = len(modelspace)
    entities = list(islice(iter(modelspace), MAX_DXF_MODELSPACE_ENTITIES + 1))
    unit_code = int(document.units)
    units_known = _has_single_dxf_unit(data, unit_code)
    completeness = _dxf_completeness(
        document,
        entities,
        modelspace_entity_count,
        units_known=units_known,
        audit_clean=not (auditor.has_errors or auditor.has_fixes),
    )
    entities = entities[:MAX_DXF_MODELSPACE_ENTITIES]
    if revision is not None:
        # Capture stored geometry before extents or preview rendering touches the document.
        observations: Fingerprints = {}
        records, handles, fingerprint_scope = _fingerprints_from_document(
            document, entities, completeness, observations
        )
        revision.update(
            observations=observations,
            fingerprints=dict(records),
            handles=handles,
            completeness=fingerprint_scope.model_dump(mode="json"),
        )
    entity_counts = Counter(entity.dxftype() for entity in entities)
    # Opaque DXFTagStorage records may not expose a layer attribute. Keep them
    # in coverage and object diagnostics without inventing a default layer.
    layer_counts = Counter(
        str(layer)
        for entity in entities
        if (layer := getattr(entity.dxf, "layer", None)) is not None
    )
    issues = [*_auditor_issues(auditor), *_completeness_issues(completeness)]
    if not entities:
        issues.append(
            AuditIssue(
                code="DG_ARTIFACT_DXF_EMPTY",
                severity="error",
                message="DXF modelspace에 검토할 entity가 없습니다.",
            )
        )

    unit_name = "unitless" if unit_code == 0 else ezdxf.units.unit_name(unit_code)
    if not units_known:
        issues.append(
            AuditIssue(
                code="DG_ARTIFACT_UNIT_CONFIRMATION_REQUIRED",
                severity="warning",
                message="DXF의 $INSUNITS가 누락, 중복 또는 불명확합니다. 단위를 확인하세요.",
                details={"parsed_unit_code": unit_code},
            )
        )

    if completeness.estimated_expanded_entity_count > MAX_DXF_RENDER_ENTITIES:
        issues.append(
            AuditIssue(
                code="DG_DXF_EXPANDED_PREVIEW_LIMIT",
                severity="info",
                message="블록 전개 예상량이 미리보기 한도를 넘어 구조 정보만 제공합니다.",
                details={
                    "estimated": completeness.estimated_expanded_entity_count,
                    "limit": MAX_DXF_RENDER_ENTITIES,
                },
            )
        )
    deep = review_drawing(document, entities, _entity_payload, _DXF_MEASURED_TYPES)
    if not data.startswith(b"AutoCAD Binary DXF"):
        objects = review_objects(data)
        deep["objects"] = objects
        if objects["status"] != "observed" or any(
            objects[k]
            for k in (
                "proxy_objects",
                "proxy_entities",
                "dynamic_nodes",
                "images",
                "image_definitions",
            )
        ):
            # DXF modelspace can appear identical even after OBJECTS records vanish.
            completeness = completeness.model_copy(update={"comparison_complete": False})
            issues.append(
                AuditIssue(
                    code="DG_DXF_OBJECT_REVIEW_REQUIRED",
                    severity="warning",
                    message="Object records or image links require separate review.",
                    details=objects,
                )
            )
    for scope in ("model_hatches", "definition_hatches"):
        check = deep[scope]
        if check["invalid"] or check["skipped"]:
            issues.append(
                AuditIssue(
                    code="DG_DXF_HATCH_REVIEW_REQUIRED",
                    severity="warning",
                    message="Stored hatch boundaries need review in their local plane.",
                    details={
                        "scope": scope,
                        "invalid": check["invalid"],
                        "skipped": check["skipped"],
                    },
                )
            )
    extents_payload: dict[str, Any] | None = None
    try:
        if not completeness.render_eligible:
            raise ValueError("DXF completeness gate blocked extents expansion")
        box = bbox.extents(entities, fast=True)
        if box.has_data:
            extents_payload = {
                "minimum": [round(box.extmin.x, 6), round(box.extmin.y, 6), round(box.extmin.z, 6)],
                "maximum": [round(box.extmax.x, 6), round(box.extmax.y, 6), round(box.extmax.z, 6)],
                "size": [
                    round(box.size.x, 6),
                    round(box.size.y, 6),
                    round(box.size.z, 6),
                ],
            }
    except (DXFError, ValueError, TypeError):
        issues.append(
            AuditIssue(
                code="DG_ARTIFACT_EXTENTS_UNAVAILABLE",
                severity="warning",
                message="일부 entity에서 안전한 전체 extents를 계산하지 못했습니다.",
            )
        )

    xdata_count, design_kind = _datumguard_xdata(entities)
    preview_svg = _render_dxf_svg(document) if completeness.render_eligible else None
    if preview_svg is None:
        issues.append(
            AuditIssue(
                code="DG_ARTIFACT_PREVIEW_PARTIAL",
                severity="info",
                message="SVG preview를 생성하지 못했지만 구조 감사 결과는 유지됩니다.",
            )
        )

    summary: dict[str, Any] = {
        "dxf_version": document.dxfversion,
        "units": unit_name,
        "unit_code": unit_code,
        "entity_count": modelspace_entity_count,
        "entity_types": dict(sorted(entity_counts.items())),
        "layer_count": len(layer_counts),
        "unavailable_layer_count": len(entities) - layer_counts.total(),
        "layers": dict(sorted(layer_counts.items())),
        "extents": extents_payload,
        "datumguard_xdata_entities": xdata_count,
        "detected_design_kind": design_kind,
        "audit_error_count": len(getattr(auditor, "errors", [])),
        "audit_fix_count": len(getattr(auditor, "fixes", [])),
        "binary_dxf": data.startswith(b"AutoCAD Binary DXF"),
        "support_matrix_version": completeness.support_matrix_version,
        "comparison_complete": completeness.comparison_complete,
        "entity_type_counts_truncated": completeness.analysis_truncated,
        "deep_review": deep,
        "recovery_counts": dict(Counter(str(i.code) for i in auditor.fixes)),
    }
    metrics = [
        ArtifactMetric(
            metric_id="entity-count",
            label="Modelspace entities",
            value=modelspace_entity_count,
        ),
        ArtifactMetric(metric_id="layer-count", label="Layers used", value=len(layer_counts)),
        ArtifactMetric(
            metric_id="xdata-count", label="Traceable XDATA entities", value=xdata_count
        ),
    ]
    if extents_payload:
        size = extents_payload["size"]
        metrics.extend(
            [
                ArtifactMetric(
                    metric_id="extent-x", label="Extent X", value=size[0], unit=unit_name
                ),
                ArtifactMetric(
                    metric_id="extent-y", label="Extent Y", value=size[1], unit=unit_name
                ),
                ArtifactMetric(
                    metric_id="extent-z", label="Extent Z", value=size[2], unit=unit_name
                ),
            ]
        )
    status = _status_from_issues(issues)
    return ArtifactAuditResponse(
        status=status,  # type: ignore[arg-type]
        artifact_hash=artifact_hash,
        measurements=metrics,
        violations=[_issue_to_violation(issue) for issue in issues if issue.severity == "error"],
        evidence=[
            Evidence(
                type="artifact_audit",
                source="ezdxf_recover_and_auditor",
                details={"original_preserved": True, "normalized_for_preview_only": True},
            )
        ],
        format="dxf",
        filename=filename,
        media_type=_FORMAT_MEDIA_TYPES["dxf"],
        byte_size=len(data),
        summary=summary,
        issues=issues,
        preview_svg=preview_svg,
        dxf_completeness=completeness,
    )


def _step_unit(text: str) -> str | None:
    compact = re.sub(r"\s+", "", text.upper())
    if "SI_UNIT(.MILLI.,.METRE.)" in compact:
        return "mm"
    if "SI_UNIT(.CENTI.,.METRE.)" in compact:
        return "cm"
    if "SI_UNIT($,.METRE.)" in compact:
        return "m"
    if "CONVERSION_BASED_UNIT('INCH'" in compact or 'CONVERSION_BASED_UNIT("INCH"' in compact:
        return "inch"
    return None


def _audit_step(filename: str, data: bytes, artifact_hash: str) -> ArtifactAuditResponse:
    text = data.decode("ascii", errors="ignore")
    schema_match = re.search(r"FILE_SCHEMA\s*\(\s*\(\s*['\"]([^'\"]+)", text, re.IGNORECASE)
    schema = schema_match.group(1) if schema_match else "unknown"
    original_unit = _step_unit(text)
    issues: list[AuditIssue] = []
    if original_unit is None:
        issues.append(
            AuditIssue(
                code="DG_ARTIFACT_UNIT_CONFIRMATION_REQUIRED",
                severity="warning",
                message="STEP header에서 길이 단위를 확정하지 못했습니다.",
            )
        )

    try:
        worker_result = run_cad_worker(
            {
                "operation": "audit_step",
                "content_base64": base64.b64encode(data).decode("ascii"),
            }
        )
        kernel_summary = dict(worker_result["summary"])
        valid = bool(kernel_summary["valid_shape"])
        solid_count = int(kernel_summary["solid_count"])
        face_count = int(kernel_summary["face_count"])
        edge_count = int(kernel_summary["edge_count"])
        vertex_count = int(kernel_summary["vertex_count"])
        bounds = dict(kernel_summary["bounding_box_mm"])
        volume = float(kernel_summary["volume_mm3"])
        area = float(kernel_summary["surface_area_mm2"])
        cylinders = list(kernel_summary["cylindrical_surfaces"])
        mesh_payload = worker_result.get("preview_mesh")
        mesh = PreviewMesh.model_validate(mesh_payload) if mesh_payload else None
    except (CadWorkerFailure, KeyError, ValueError, TypeError) as exc:
        return _failed_audit(
            filename,
            data,
            code="DG_ARTIFACT_STEP_READ_FAILED",
            message="OpenCascade가 STEP geometry를 읽지 못했습니다.",
            details={
                "exception": type(exc).__name__,
                "isolated_worker": True,
                "failure": (
                    str(exc.details.get("failure", "worker_failure"))
                    if isinstance(exc, CadWorkerFailure)
                    else "invalid_result"
                ),
            },
            artifact_format="step",
        )

    if not valid:
        issues.append(
            AuditIssue(
                code="DG_STEP_SOLID_INVALID",
                severity="error",
                message="OpenCascade BRepCheck에서 유효하지 않은 shape로 판정했습니다.",
            )
        )
    if solid_count == 0:
        issues.append(
            AuditIssue(
                code="DG_STEP_NO_SOLID",
                severity="warning",
                message="STEP에 닫힌 solid가 없습니다. Surface model 여부를 확인해야 합니다.",
            )
        )

    if mesh is None:
        issues.append(
            AuditIssue(
                code="DG_ARTIFACT_PREVIEW_PARTIAL",
                severity="info",
                message="STEP tessellation preview를 생성하지 못했습니다.",
            )
        )
    summary = {
        "step_schema": schema,
        "original_length_unit": original_unit,
        "normalized_kernel_unit": "mm",
        "valid_shape": valid,
        "solid_count": solid_count,
        "face_count": face_count,
        "edge_count": edge_count,
        "vertex_count": vertex_count,
        "bounding_box_mm": bounds,
        "center_of_mass_mm": kernel_summary["center_of_mass_mm"],
        "volume_mm3": round(volume, 6),
        "surface_area_mm2": round(area, 6),
        "cylindrical_surfaces": cylinders,
    }
    metrics = [
        ArtifactMetric(metric_id="solid-count", label="Solids", value=solid_count),
        ArtifactMetric(metric_id="face-count", label="Faces", value=face_count),
        ArtifactMetric(metric_id="volume", label="Volume", value=round(volume, 6), unit="mm³"),
        ArtifactMetric(
            metric_id="surface-area", label="Surface area", value=round(area, 6), unit="mm²"
        ),
        ArtifactMetric(
            metric_id="bbox-x", label="Bounding box X", value=bounds["size"][0], unit="mm"
        ),
        ArtifactMetric(
            metric_id="bbox-y", label="Bounding box Y", value=bounds["size"][1], unit="mm"
        ),
        ArtifactMetric(
            metric_id="bbox-z", label="Bounding box Z", value=bounds["size"][2], unit="mm"
        ),
        ArtifactMetric(
            metric_id="cylinder-count", label="Cylindrical surfaces", value=len(cylinders)
        ),
    ]
    status = _status_from_issues(issues)
    return ArtifactAuditResponse(
        status=status,  # type: ignore[arg-type]
        artifact_hash=artifact_hash,
        measurements=metrics,
        violations=[_issue_to_violation(issue) for issue in issues if issue.severity == "error"],
        evidence=[
            Evidence(
                type="artifact_audit",
                source="isolated_ocp_opencascade_step_reimport",
                details={
                    "normalized_unit": "mm",
                    "original_preserved": True,
                    "isolated_process": True,
                },
            )
        ],
        format="step",
        filename=filename,
        media_type=_FORMAT_MEDIA_TYPES["step"],
        byte_size=len(data),
        summary=summary,
        issues=issues,
        preview_mesh=mesh,
    )


def _ifc_entity_signature(entity: Any) -> str:
    fields: dict[str, Any] = {"ifc_class": entity.is_a()}
    for key in ("Name", "Description", "ObjectType", "Tag", "PredefinedType"):
        if hasattr(entity, key):
            fields[key] = _canonical_value(getattr(entity, key, None), digits=6)
    relationships = getattr(entity, "ContainedInStructure", None) or []
    if relationships:
        container = relationships[0].RelatingStructure
        fields["container"] = getattr(container, "GlobalId", None)
    serialized = json.dumps(fields, ensure_ascii=True, sort_keys=True, separators=(",", ":"))
    return hashlib.sha256(serialized.encode("utf-8")).hexdigest()


def _ifc_index(data: bytes) -> tuple[Any, dict[str, str]]:
    ifcopenshell: Any = importlib.import_module("ifcopenshell")
    model = ifcopenshell.file.from_string(data.decode("utf-8-sig", errors="strict"))
    index: dict[str, str] = {}
    for entity in model.by_type("IfcRoot"):
        guid = str(getattr(entity, "GlobalId", "") or "")
        if guid:
            index[guid] = _ifc_entity_signature(entity)
    return model, index


def _audit_ifc(filename: str, data: bytes, artifact_hash: str) -> ArtifactAuditResponse:
    try:
        model, root_index = _ifc_index(data)
        validate_module: Any = importlib.import_module("ifcopenshell.validate")
        unit_module: Any = importlib.import_module("ifcopenshell.util.unit")
        logger = validate_module.json_logger()
        validate_module.validate(model, logger, express_rules=False)
    except (ImportError, UnicodeError, RuntimeError, ValueError, TypeError, AttributeError) as exc:
        return _failed_audit(
            filename,
            data,
            code="DG_ARTIFACT_IFC_READ_FAILED",
            message="IfcOpenShell이 IFC 모델을 읽지 못했습니다.",
            details={"exception": type(exc).__name__},
            artifact_format="ifc",
        )

    issues: list[AuditIssue] = []
    validation_statements = list(getattr(logger, "statements", []))
    for statement in validation_statements[:MAX_ISSUES]:
        message = str(statement.get("message", "IFC schema validation error"))
        issues.append(
            AuditIssue(
                code="DG_IFC_SCHEMA_VALIDATION",
                severity="error",
                message=message,
                details={"instance": str(statement.get("instance", ""))},
            )
        )

    roots = list(model.by_type("IfcRoot"))
    guid_counts = Counter(str(getattr(entity, "GlobalId", "") or "") for entity in roots)
    duplicate_guids = sorted(guid for guid, count in guid_counts.items() if guid and count > 1)
    if duplicate_guids:
        issues.append(
            AuditIssue(
                code="DG_IFC_DUPLICATE_GLOBAL_ID",
                severity="error",
                message="IFC 모델에 중복 GlobalId가 있습니다.",
                entity_ids=duplicate_guids[:25],
                details={"duplicate_count": len(duplicate_guids)},
            )
        )

    projects = list(model.by_type("IfcProject"))
    if len(projects) != 1:
        issues.append(
            AuditIssue(
                code="DG_IFC_PROJECT_CARDINALITY",
                severity="error" if not projects else "warning",
                message="IFC 파일은 하나의 IfcProject를 가져야 합니다.",
                details={"project_count": len(projects)},
            )
        )

    try:
        project_unit = unit_module.get_project_unit(model, "LENGTHUNIT")
        unit_scale = float(unit_module.calculate_unit_scale(model, "LENGTHUNIT"))
        unit_name = str(getattr(project_unit, "Name", "") or "")
        unit_prefix = str(getattr(project_unit, "Prefix", "") or "")
        length_unit = f"{unit_prefix}{unit_name}".lower() if project_unit else None
    except (RuntimeError, ValueError, TypeError, AttributeError):
        length_unit = None
        unit_scale = 1.0
    if not length_unit:
        issues.append(
            AuditIssue(
                code="DG_ARTIFACT_UNIT_CONFIRMATION_REQUIRED",
                severity="warning",
                message="IFC project length unit를 확정하지 못했습니다.",
            )
        )

    products = list(model.by_type("IfcProduct"))
    type_counts = Counter(str(entity.is_a()) for entity in products)
    spatial = [
        {
            "ifc_class": entity.is_a(),
            "global_id": str(getattr(entity, "GlobalId", "") or ""),
            "name": str(getattr(entity, "Name", "") or ""),
        }
        for entity in model.by_type("IfcSpatialElement")
    ]
    elements = list(model.by_type("IfcElement"))
    orphan_elements = [
        str(getattr(entity, "GlobalId", "") or "")
        for entity in elements
        if entity.is_a() not in {"IfcOpeningElement", "IfcVoidingFeature"}
        and not (getattr(entity, "ContainedInStructure", None) or [])
    ]
    if orphan_elements:
        issues.append(
            AuditIssue(
                code="DG_IFC_ORPHAN_ELEMENT",
                severity="warning",
                message="공간 구조에 배치되지 않은 IfcElement가 있습니다.",
                entity_ids=orphan_elements[:25],
                details={"orphan_count": len(orphan_elements)},
            )
        )

    summary = {
        "ifc_schema": model.schema,
        "length_unit": length_unit,
        "length_scale_to_m": unit_scale,
        "root_count": len(roots),
        "global_id_count": len(root_index),
        "product_count": len(products),
        "element_count": len(elements),
        "type_counts": dict(sorted(type_counts.items())),
        "spatial_structure": spatial[:100],
        "property_set_count": len(model.by_type("IfcPropertySet")),
        "relationship_count": len(model.by_type("IfcRelationship")),
        "orphan_element_count": len(orphan_elements),
        "validation_statement_count": len(validation_statements),
        "has_map_conversion": bool(model.by_type("IfcCoordinateOperation")),
    }
    metrics = [
        ArtifactMetric(metric_id="ifc-products", label="IFC products", value=len(products)),
        ArtifactMetric(metric_id="ifc-elements", label="IFC elements", value=len(elements)),
        ArtifactMetric(metric_id="ifc-spatial", label="Spatial containers", value=len(spatial)),
        ArtifactMetric(
            metric_id="ifc-property-sets",
            label="Property sets",
            value=len(model.by_type("IfcPropertySet")),
        ),
        ArtifactMetric(
            metric_id="ifc-orphans", label="Orphan elements", value=len(orphan_elements)
        ),
    ]
    status = _status_from_issues(issues)
    return ArtifactAuditResponse(
        status=status,  # type: ignore[arg-type]
        artifact_hash=artifact_hash,
        measurements=metrics,
        violations=[_issue_to_violation(issue) for issue in issues if issue.severity == "error"],
        evidence=[
            Evidence(
                type="artifact_audit",
                source="ifcopenshell_schema_and_spatial_audit",
                details={"original_preserved": True, "geometry_code_compliance": False},
            )
        ],
        format="ifc",
        filename=filename,
        media_type=_FORMAT_MEDIA_TYPES["ifc"],
        byte_size=len(data),
        summary=summary,
        issues=issues,
    )


def _audit_in_parser_worker(
    filename: str,
    data: bytes,
    artifact_hash: str,
    artifact_format: ArtifactFormat,
) -> ArtifactAuditResponse:
    try:
        result = run_parser_worker(
            {
                "operation": f"audit_{artifact_format}",
                "filename": filename,
                "content_base64": base64.b64encode(data).decode("ascii"),
                "artifact_hash": artifact_hash,
            }
        )
        return ArtifactAuditResponse.model_validate(result)
    except (CadWorkerFailure, ValueError, TypeError, KeyError) as exc:
        return _parser_failure(filename, data, artifact_format, exc)


def _parser_failure(
    filename: str, data: bytes, artifact_format: ArtifactFormat, exc: Exception
) -> ArtifactAuditResponse:
    if isinstance(exc, CadWorkerFailure) and exc.details.get("failure") == "timeout":
        return _failed_audit(
            filename,
            data,
            code="DG_ARTIFACT_PARSER_TIMEOUT",
            message="검사 시간 한도를 초과했습니다. 파일 손상 여부는 확인되지 않았습니다.",
            details={"isolated_worker": True, "failure": "timeout"},
            artifact_format=artifact_format,
        )
    return _failed_audit(
        filename,
        data,
        code=f"DG_ARTIFACT_{artifact_format.upper()}_READ_FAILED",
        message="격리된 CAD parser가 파일을 안전하게 처리하지 못했습니다.",
        details={
            "isolated_worker": True,
            "failure": (
                str(exc.details.get("failure", "worker_failure"))
                if isinstance(exc, CadWorkerFailure)
                else "invalid_result"
            ),
        },
        artifact_format=artifact_format,
    )


def _audit_artifact_uncached(filename: str, data: bytes) -> ArtifactAuditResponse:
    safe_name = _safe_filename(filename)
    if not data:
        return _failed_audit(
            safe_name,
            data,
            code="DG_ARTIFACT_EMPTY",
            message="업로드한 CAD 파일이 비어 있습니다.",
        )
    if len(data) > MAX_ARTIFACT_BYTES:
        return _failed_audit(
            safe_name,
            data,
            code="DG_ARTIFACT_TOO_LARGE",
            message=f"CAD 파일이 검사 한도({MAX_ARTIFACT_BYTES:,} bytes)를 초과했습니다.",
            details={"max_bytes": MAX_ARTIFACT_BYTES, "actual_bytes": len(data)},
        )
    artifact_format = _detect_format(safe_name, data)
    if artifact_format is None:
        return _failed_audit(
            safe_name,
            data,
            code="DG_ARTIFACT_FORMAT_UNSUPPORTED",
            message="지원 형식은 ASCII/Binary DXF, STEP/STP, IFC입니다.",
        )
    artifact_hash = _sha256(data)
    if artifact_format == "dxf":
        return _audit_in_parser_worker(safe_name, data, artifact_hash, artifact_format)
    if artifact_format == "step":
        return _audit_step(safe_name, data, artifact_hash)
    return _audit_in_parser_worker(safe_name, data, artifact_hash, artifact_format)


def audit_artifact(filename: str, data: bytes) -> ArtifactAuditResponse:
    suffix = Path(filename).suffix.lower()[0:16]
    flight_key = f"audit:{suffix}:{_sha256(data)}"
    return cast(
        ArtifactAuditResponse,
        ARTIFACT_SINGLE_FLIGHT.run(
            flight_key,
            lambda: _audit_artifact_uncached(filename, data),
        ),
    )


def _metric_deltas(
    baseline: ArtifactAuditResponse,
    candidate: ArtifactAuditResponse,
) -> dict[str, Any]:
    baseline_metrics = {item.metric_id: item for item in baseline.measurements}
    candidate_metrics = {item.metric_id: item for item in candidate.measurements}
    deltas: dict[str, Any] = {}
    for metric_id in sorted(set(baseline_metrics) | set(candidate_metrics)):
        before = baseline_metrics.get(metric_id)
        after = candidate_metrics.get(metric_id)
        before_value = before.value if before else None
        after_value = after.value if after else None
        delta: float | None = None
        if isinstance(before_value, int | float) and isinstance(after_value, int | float):
            delta = round(float(after_value) - float(before_value), 6)
        deltas[metric_id] = {
            "before": before_value,
            "after": after_value,
            "delta": delta,
            "unit": (after.unit if after else before.unit if before else None),
        }
    return deltas


def _comparison_inputs(before: bytes, after: bytes, *, include_objects: bool) -> dict[str, Any]:
    # Large drawings retain independent process memory and output budgets.
    result = {
        key: run_parser_worker(
            {
                "operation": "dxf_fingerprints",
                "content_base64": base64.b64encode(data).decode("ascii"),
            }
        )
        for key, data in (("before", before), ("after", after))
    }
    if include_objects:
        result["object_changes"] = run_parser_worker(
            {
                "operation": "dxf_objects",
                "content_base64": base64.b64encode(before).decode("ascii"),
                "after_base64": base64.b64encode(after).decode("ascii"),
            }
        )
    return result


def _unpack_fingerprints(
    result: dict[str, Any],
) -> tuple[Counter[str], dict[str, str], DxfCompleteness, Fingerprints]:
    fingerprints = Counter(
        {str(key): int(value) for key, value in dict(result["fingerprints"]).items()}
    )
    handles = {str(key): str(value) for key, value in dict(result["handles"]).items()}
    completeness = DxfCompleteness.model_validate(result["completeness"])
    return fingerprints, handles, completeness, result["observations"]


def _isolated_ifc_index(data: bytes) -> dict[str, str]:
    result = run_parser_worker(
        {
            "operation": "ifc_index",
            "content_base64": base64.b64encode(data).decode("ascii"),
        }
    )
    return {str(key): str(value) for key, value in dict(result["index"]).items()}


def _compare_artifacts_uncached(
    baseline_filename: str,
    baseline_data: bytes,
    candidate_filename: str,
    candidate_data: bytes,
) -> ArtifactComparisonResponse:
    before = _safe_filename(baseline_filename)
    after = _safe_filename(candidate_filename)
    limit = min(MAX_PAIRED_DXF_BYTES, MAX_ARTIFACT_BYTES)
    if (
        0 < len(baseline_data) <= limit
        and 0 < len(candidate_data) <= limit
        and _detect_format(before, baseline_data) == "dxf"
        and _detect_format(after, candidate_data) == "dxf"
    ):
        try:
            result = run_parser_worker(
                {
                    "operation": "dxf_pair",
                    "filename": before,
                    "after_filename": after,
                    "content_base64": base64.b64encode(baseline_data).decode("ascii"),
                    "after_base64": base64.b64encode(candidate_data).decode("ascii"),
                }
            )
            return ArtifactComparisonResponse.model_validate(result)
        except (CadWorkerFailure, ValueError, TypeError, KeyError) as exc:
            # Never retry a timed-out or oversized comparison by spawning more workers.
            return _assemble_comparison(
                _parser_failure(before, baseline_data, "dxf", exc),
                _parser_failure(after, candidate_data, "dxf", exc),
                baseline_data,
                candidate_data,
                paired={},
            )
    return _assemble_comparison(
        audit_artifact(before, baseline_data),
        audit_artifact(after, candidate_data),
        baseline_data,
        candidate_data,
    )


def _assemble_comparison(
    baseline: ArtifactAuditResponse,
    candidate: ArtifactAuditResponse,
    baseline_data: bytes,
    candidate_data: bytes,
    *,
    paired: dict[str, Any] | None = None,
) -> ArtifactComparisonResponse:
    baseline_hash = baseline.artifact_hash or "sha256:unavailable"
    candidate_hash = candidate.artifact_hash or "sha256:unavailable"
    same_artifact = baseline_hash == candidate_hash and baseline_hash != "sha256:unavailable"
    issues: list[AuditIssue] = []
    comparison: dict[str, Any] = {"metric_deltas": _metric_deltas(baseline, candidate)}
    support_matrix_version: str | None = None
    comparison_complete: bool | None = None
    units_need_confirmation = False

    if baseline.format is None or candidate.format is None or baseline.format != candidate.format:
        issues.append(
            AuditIssue(
                code="DG_ARTIFACT_FORMAT_MISMATCH",
                severity="error",
                message="같은 CAD 형식끼리만 revision을 비교할 수 있습니다.",
                details={"baseline": baseline.format, "candidate": candidate.format},
            )
        )
    elif baseline.format == "dxf":
        support_matrix_version = DXF_SUPPORT_MATRIX_VERSION
        comparison_complete = False
        before_code = baseline.summary.get("unit_code")
        units_need_confirmation = (
            not before_code
            or before_code != candidate.summary.get("unit_code")
            or any(
                issue.code == "DG_ARTIFACT_UNIT_CONFIRMATION_REQUIRED"
                for issue in chain(baseline.issues, candidate.issues)
            )
        )
        if units_need_confirmation:
            # Preserve the raw coordinate comparison and counts, but never
            # subtract lengths or assert equality without known common units.
            deltas = comparison["metric_deltas"]
            deltas["drawing-units"] = {
                "before": baseline.summary.get("units"),
                "after": candidate.summary.get("units"),
                "delta": None,
                "unit": "$INSUNITS",
            }
            for metric_id, row in deltas.items():
                if metric_id.startswith("extent-"):
                    row["delta"] = None
                    row["unit"] = None
        try:
            before_limited, after_limited = (
                any(i.code == "DG_DXF_OBJECT_REVIEW_REQUIRED" for i in audit.issues)
                for audit in (baseline, candidate)
            )
            if paired is None:
                inputs = _comparison_inputs(
                    baseline_data, candidate_data, include_objects=before_limited or after_limited
                )
            else:
                if not paired.get("before") or not paired.get("after"):
                    raise ValueError("Incomplete DXF pair")
                inputs = paired
                if before_limited or after_limited:
                    inputs["object_changes"] = compare_objects(baseline_data, candidate_data)
            (
                baseline_fingerprints,
                baseline_handles,
                baseline_completeness,
                before_observations,
            ) = _unpack_fingerprints(inputs["before"])
            (
                candidate_fingerprints,
                candidate_handles,
                candidate_completeness,
                after_observations,
            ) = _unpack_fingerprints(inputs["after"])
            if before_limited or after_limited:
                if before_limited:
                    baseline_completeness = baseline_completeness.model_copy(
                        update={"comparison_complete": False}
                    )
                if after_limited:
                    candidate_completeness = candidate_completeness.model_copy(
                        update={"comparison_complete": False}
                    )
                comparison["object_changes"] = inputs["object_changes"]
            comparison_complete = (
                not units_need_confirmation
                and baseline.status != "failed_verification"
                and candidate.status != "failed_verification"
                and baseline_completeness.comparison_complete
                and candidate_completeness.comparison_complete
            )
            added = candidate_fingerprints - baseline_fingerprints
            removed = baseline_fingerprints - candidate_fingerprints
            common_handles = set(baseline_handles) & set(candidate_handles)
            changed_handles = sorted(
                handle
                for handle in common_handles
                if baseline_handles[handle] != candidate_handles[handle]
            )
            comparison["geometry"] = {
                "added_entity_count": sum(added.values()),
                "removed_entity_count": sum(removed.values()),
                "changed_handle_count": len(changed_handles),
                "changed_handles": changed_handles[:50],
                "same_geometry_multiset": (
                    not added and not removed if comparison_complete else None
                ),
                "measured_geometry_multiset_match": not added and not removed,
                "comparison_complete": comparison_complete,
                "support_matrix_version": support_matrix_version,
                "baseline_completeness": baseline_completeness.model_dump(mode="json"),
                "candidate_completeness": candidate_completeness.model_dump(mode="json"),
            }
            if any(any(obs.values()) for obs in (before_observations, after_observations)):
                comparison["geometry"]["definition_changes"] = definition_changes(
                    before_observations, after_observations
                )
                comparison["geometry"]["partial_changes"] = partial_changes(
                    before_observations, after_observations
                )
        except (
            CadWorkerFailure,
            OSError,
            UnicodeError,
            DXFError,
            ValueError,
            TypeError,
            AttributeError,
            KeyError,
        ) as exc:
            issues.append(
                AuditIssue(
                    code="DG_ARTIFACT_COMPARE_FAILED",
                    severity="error",
                    message="DXF geometry fingerprint 비교를 완료하지 못했습니다.",
                    details={"exception": type(exc).__name__},
                )
            )
    elif baseline.format == "ifc":
        try:
            baseline_index = _isolated_ifc_index(baseline_data)
            candidate_index = _isolated_ifc_index(candidate_data)
            baseline_ids = set(baseline_index)
            candidate_ids = set(candidate_index)
            common_ids = baseline_ids & candidate_ids
            comparison["ifc_revision"] = {
                "added_global_ids": sorted(candidate_ids - baseline_ids)[:100],
                "deleted_global_ids": sorted(baseline_ids - candidate_ids)[:100],
                "changed_global_ids": sorted(
                    guid for guid in common_ids if baseline_index[guid] != candidate_index[guid]
                )[:100],
            }
        except (
            CadWorkerFailure,
            ImportError,
            UnicodeError,
            RuntimeError,
            ValueError,
            TypeError,
            KeyError,
        ) as exc:
            issues.append(
                AuditIssue(
                    code="DG_ARTIFACT_COMPARE_FAILED",
                    severity="error",
                    message="IFC GlobalId revision 비교를 완료하지 못했습니다.",
                    details={"exception": type(exc).__name__},
                )
            )

    if (
        issues
        or baseline.status == "failed_verification"
        or candidate.status == "failed_verification"
    ):
        status = "failed_verification"
    elif (
        units_need_confirmation
        or baseline.status == "needs_confirmation"
        or candidate.status == "needs_confirmation"
    ):
        status = "needs_confirmation"
    else:
        status = "audited"
    violations = [
        *baseline.violations,
        *candidate.violations,
        *(_issue_to_violation(issue) for issue in issues if issue.severity == "error"),
    ]
    return ArtifactComparisonResponse(
        status=status,  # type: ignore[arg-type]
        artifact_hash=candidate.artifact_hash,
        measurements=candidate.measurements,
        violations=violations,
        evidence=[
            Evidence(
                type="artifact_revision_comparison",
                source="format_specific_deterministic_comparator",
                details={"originals_preserved": True},
            )
        ],
        format=candidate.format if baseline.format == candidate.format else None,
        baseline_hash=baseline_hash,
        candidate_hash=candidate_hash,
        same_artifact=same_artifact,
        support_matrix_version=support_matrix_version,
        comparison_complete=comparison_complete,
        comparison=comparison,
        baseline=baseline,
        candidate=candidate,
        error=(
            _error_info(
                issues[0].code,
                issues[0].message,
                issues[0].details,
            )
            if issues
            else None
        ),
    )


def compare_artifacts(
    baseline_filename: str,
    baseline_data: bytes,
    candidate_filename: str,
    candidate_data: bytes,
) -> ArtifactComparisonResponse:
    baseline_hash = _sha256(baseline_data)
    candidate_hash = _sha256(candidate_data)
    format_key = (
        f"{Path(baseline_filename).suffix.lower()}:{Path(candidate_filename).suffix.lower()}"
    )
    flight_key = f"compare:{format_key[0:32]}:{baseline_hash}:{candidate_hash}"
    return cast(
        ArtifactComparisonResponse,
        ARTIFACT_SINGLE_FLIGHT.run(
            flight_key,
            lambda: _compare_artifacts_uncached(
                baseline_filename,
                baseline_data,
                candidate_filename,
                candidate_data,
            ),
        ),
    )


def _fingerprint_payload(data: bytes) -> dict[str, Any]:
    observations: Fingerprints = {}
    fingerprints, handles, completeness = _dxf_fingerprints(data, observations=observations)
    return {
        "observations": observations,
        "fingerprints": dict(fingerprints),
        "handles": handles,
        "completeness": completeness.model_dump(mode="json"),
    }


def parser_worker_main() -> None:
    payload = json.loads(sys.stdin.buffer.read().decode("utf-8"))
    if not isinstance(payload, dict):
        raise ValueError("parser worker payload must be an object")
    operation = str(payload.get("operation", ""))
    content = base64.b64decode(str(payload.get("content_base64", "")), validate=True)
    if len(content) > MAX_ARTIFACT_BYTES:
        raise ValueError("parser worker content exceeds the artifact limit")
    if operation == "audit_dxf":
        filename = _safe_filename(str(payload.get("filename", "artifact.dxf")))
        artifact_hash = str(payload.get("artifact_hash") or _sha256(content))
        result: dict[str, Any] = _audit_dxf(
            filename,
            content,
            artifact_hash,
        ).model_dump(mode="json")
    elif operation == "audit_ifc":
        filename = _safe_filename(str(payload.get("filename", "artifact.ifc")))
        artifact_hash = str(payload.get("artifact_hash") or _sha256(content))
        result = _audit_ifc(filename, content, artifact_hash).model_dump(mode="json")
    elif operation in {"dxf_objects", "dxf_pair"}:
        candidate = base64.b64decode(str(payload.get("after_base64", "")), validate=True)
        if len(candidate) > MAX_ARTIFACT_BYTES:
            raise ValueError("parser worker candidate exceeds the artifact limit")
        if operation == "dxf_pair":
            if max(len(content), len(candidate)) > MAX_PAIRED_DXF_BYTES:
                raise ValueError("DXF pair exceeds the small-file limit")
            # Process one document at a time in this disposable worker. Return
            # only the final response, not the intermediate fingerprint maps.
            pair: dict[str, Any] = {"before": {}, "after": {}}
            before = _audit_dxf(
                _safe_filename(str(payload["filename"])),
                content,
                _sha256(content),
                revision=pair["before"],
            )
            after = _audit_dxf(
                _safe_filename(str(payload["after_filename"])),
                candidate,
                _sha256(candidate),
                revision=pair["after"],
            )
            result = _assemble_comparison(
                before, after, content, candidate, paired=pair
            ).model_dump(mode="json")
        else:
            result = compare_objects(content, candidate)
    elif operation == "dxf_fingerprints":
        result = _fingerprint_payload(content)
    elif operation == "ifc_index":
        _model, index = _ifc_index(content)
        result = {"index": index}
    else:
        raise ValueError("unsupported parser worker operation")
    sys.stdout.write(json.dumps(result, ensure_ascii=True, separators=(",", ":")))


__all__ = [
    "MAX_ARTIFACT_BYTES",
    "audit_artifact",
    "compare_artifacts",
    "parser_worker_main",
]
