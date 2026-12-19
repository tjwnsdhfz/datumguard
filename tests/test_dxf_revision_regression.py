"""Regression checks on serialized DXF revisions, independent of the preview."""

from __future__ import annotations

import io
import re

import ezdxf
import pytest

from datumguard.artifact_service import _dxf_fingerprints, _has_single_dxf_unit, compare_artifacts


def _save(doc: ezdxf.document.Drawing) -> bytes:
    stream = io.StringIO()
    doc.write(stream)
    return stream.getvalue().encode("utf-8")


def _spline(weight: float = 1.0, knot: float = 0.5) -> bytes:
    doc = ezdxf.new("R2013", units=4)
    doc.modelspace().add_rational_spline(
        [(0, 0), (30, 60), (70, 10), (100, 0)],
        weights=[1, weight, 1, 1],
        degree=2,
        knots=[0, 0, 0, knot, 1, 1, 1],
    )
    return _save(doc)


@pytest.mark.parametrize(
    ("weight", "knot", "same"),
    [(1.0, 0.5, True), (3.0, 0.5, False), (1.0, 0.25, False), (1.0, 0.5000001, False)],
)
def test_spline_parameter_data(weight: float, knot: float, same: bool) -> None:
    before, _, base = _dxf_fingerprints(_spline())
    after, _, candidate = _dxf_fingerprints(_spline(weight, knot))
    assert base.comparison_complete and candidate.comparison_complete
    assert (before == after) is same


@pytest.mark.parametrize(
    ("attribute", "value"),
    [
        ("bulge", 1.0),
        ("bulge", -0.0000001),
        ("start_width", 2.0),
        ("end_width", 3.0),
        ("default_start_width", 1.5),
        ("default_end_width", 2.5),
    ],
)
def test_classic_polyline_segment_changes(attribute: str, value: float) -> None:
    doc = ezdxf.new("R2013", units=4)
    line = doc.modelspace().add_polyline2d([(0, 0), (100, 0), (100, 50)])
    before, old_handles, _ = _dxf_fingerprints(_save(doc))
    assert _dxf_fingerprints(_save(doc))[0] == before
    target = line if attribute.startswith("default_") else line.vertices[0]
    target.dxf.set(attribute, value)
    after, new_handles, complete = _dxf_fingerprints(_save(doc))
    assert complete.comparison_complete
    assert old_handles.keys() == new_handles.keys()
    assert old_handles != new_handles
    assert before != after


def test_classic_polyline_keeps_segment_widths_with_defaults() -> None:
    doc = ezdxf.new("R2013", units=4)
    line = doc.modelspace().add_polyline2d([(0, 0), (100, 0), (100, 50)])
    line.dxf.default_start_width = line.dxf.default_end_width = 2.0
    line.vertices[0].dxf.start_width = 3.0
    before, _, _ = _dxf_fingerprints(_save(doc))
    line.vertices[0].dxf.start_width = 4.0
    after, _, _ = _dxf_fingerprints(_save(doc))
    assert before != after


def _line(units: int, length: float) -> bytes:
    doc = ezdxf.new("R2013", units=units)
    doc.modelspace().add_line((0, 0), (length, 0))
    return _save(doc)


@pytest.mark.parametrize(
    ("before_units", "after_units", "length"),
    [(4, 1, 10), (4, 1, 254), (0, 0, 10), (4, 0, 10)],
)
def test_no_physical_comparison_without_common_units(
    before_units: int, after_units: int, length: float
) -> None:
    result = compare_artifacts(
        "before.dxf", _line(before_units, length), "after.dxf", _line(after_units, 10)
    )
    assert result.status == "needs_confirmation"
    assert result.comparison_complete is False
    geometry = result.comparison["geometry"]
    assert geometry["same_geometry_multiset"] is None
    assert geometry["measured_geometry_multiset_match"] is (length == 10)
    deltas = result.comparison["metric_deltas"]
    assert deltas["drawing-units"]["before"] == result.baseline.summary["units"]
    assert deltas["drawing-units"]["after"] == result.candidate.summary["units"]
    assert deltas["extent-x"] == {"before": length, "after": 10, "delta": None, "unit": None}
    assert deltas["entity-count"]["delta"] == 0


def test_comparable_dxf_lengths_keep_deltas_and_equality() -> None:
    data = _line(4, 10)
    result = compare_artifacts("before.dxf", data, "after.dxf", data)
    assert result.status == "audited"
    assert result.comparison_complete
    assert result.comparison["geometry"]["same_geometry_multiset"]
    assert result.comparison["metric_deltas"]["extent-x"]["delta"] == 0


@pytest.mark.parametrize("extra", [b"1", b"4"])
def test_repeated_dxf_unit_cannot_use_last_value(extra: bytes) -> None:
    clean = _line(4, 10)
    marker = b"  9\n$INSUNITS\n"
    duplicate = clean.replace(marker, marker + b" 70\n" + extra + b"\n" + marker)
    assert duplicate != clean
    result = compare_artifacts("before.dxf", clean, "after.dxf", duplicate)
    assert result.status == "needs_confirmation"
    assert result.candidate.summary["unit_code"] == 4
    assert not result.candidate.summary["comparison_complete"]
    assert "DG_ARTIFACT_UNIT_CONFIRMATION_REQUIRED" in {
        issue.code for issue in result.candidate.issues
    }
    assert not result.same_artifact
    assert result.comparison["geometry"]["same_geometry_multiset"] is None
    assert result.comparison["metric_deltas"]["extent-x"]["delta"] is None


def test_unit_validation_uses_header_tags_not_text_occurrences() -> None:
    doc = ezdxf.new("R2013", units=4)
    doc.modelspace().add_text("$INSUNITS")
    data = _save(doc)
    assert _has_single_dxf_unit(data.replace(b"\n", b"\r\n"), 4)
    assert not _has_single_dxf_unit(data.replace(b"$INSUNITS", b"$OTHER", 1), 4)
    assert not _has_single_dxf_unit(data, 0)
    assert not _has_single_dxf_unit(
        re.sub(rb"\$INSUNITS\n 70\n4\n", b"$INSUNITS\n 70\n99\n", data), 99
    )
    binary = io.BytesIO()
    doc.write(binary, fmt="bin")
    assert _has_single_dxf_unit(binary.getvalue(), 4)
