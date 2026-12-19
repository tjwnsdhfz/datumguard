"""Verify serialized DXF differences and when an equality verdict must be withheld."""

from __future__ import annotations

import io
import math

import ezdxf
import pytest

from datumguard.artifact_service import _dxf_fingerprints, _read_dxf, compare_artifacts


def _serialize(doc: ezdxf.document.Drawing) -> bytes:
    stream = io.StringIO()
    doc.write(stream)
    return stream.getvalue().encode()


def _assert_change(before: bytes, after: bytes) -> None:
    original, old_handles, old = _dxf_fingerprints(before)
    revised, new_handles, new = _dxf_fingerprints(after)
    assert old.comparison_complete and new.comparison_complete
    assert old_handles.keys() == new_handles.keys()
    assert original != revised and old_handles != new_handles
    assert _dxf_fingerprints(after)[0] == revised


def test_binary_and_ascii_line_can_be_compared_on_windows() -> None:
    drawing = ezdxf.new("R2013", units=4)
    drawing.modelspace().add_line((0, 0), (254, 0))
    binary = io.BytesIO()
    drawing.write(binary, fmt="bin")
    result = compare_artifacts("a.dxf", _serialize(drawing), "b.dxf", binary.getvalue())
    assert result.status == "audited"
    assert not result.same_artifact and result.comparison_complete
    assert result.comparison["geometry"]["same_geometry_multiset"] is True
    assert result.comparison["metric_deltas"]["extent-x"]["delta"] == 0


def test_ocs_axis_switch_retains_normal_precision() -> None:
    drawing = ezdxf.new("R2013", units=4)
    line = drawing.modelspace().add_lwpolyline([(0, 0), (1000, 0)])
    endpoints = []
    files = []
    for x in (1 / 64 - 1e-7, 1 / 64 + 1e-7):
        line.dxf.extrusion = (x, 0, math.sqrt(1 - x * x))
        files.append(_serialize(drawing))
        reopened, _ = _read_dxf(files[-1])
        endpoints.append(list(reopened.modelspace()[0].vertices_in_wcs())[-1])
    assert endpoints[0].distance(endpoints[1]) == pytest.approx(math.sqrt(2) * 1000)
    _assert_change(*files)


@pytest.mark.parametrize("field", ["s", "e", "b"])
def test_small_lwpolyline_parameters_survive_serialization(field: str) -> None:
    drawing = ezdxf.new("R2013", units=4)
    line = drawing.modelspace().add_lwpolyline([(0, 0), (10_000_000, 0)])
    before = _serialize(drawing)
    # A bulge of 4e-7 on this chord gives a 2 mm sagitta.
    line.set_points([(0, 0, 4e-7), (10_000_000, 0, 0)], format="xy" + field)
    after = _serialize(drawing)
    if field == "b":
        reopened, _ = _read_dxf(after)
        points = reopened.modelspace()[0].get_points("xyb")
        assert (points[1][0] - points[0][0]) * points[0][2] / 2 == pytest.approx(2)
    _assert_change(before, after)


@pytest.mark.parametrize("change", ["diagonal", "hidden_edge"])
def test_polyface_keeps_signed_face_indices(change: str) -> None:
    drawing = ezdxf.new("R2013", units=4)
    mesh = drawing.modelspace().add_polyface()
    a, b, c, d = (0, 0, 0), (100, 0, 0), (100, 100, 30), (0, 100, 0)
    mesh.append_faces([(a, b, c), (a, c, d)])
    before = _serialize(drawing)
    if change == "diagonal":
        # At the center of the square, AC gives Z=15 while BD gives Z=0.
        mesh.vertices[-2].dxf.vtx2 = 4
        mesh.vertices[-1].dxf.vtx0 = 2
    else:
        mesh.vertices[-1].dxf.vtx0 = -1
    _assert_change(before, _serialize(drawing))


@pytest.mark.parametrize("case", ["empty", "repaired"])
def test_empty_and_repaired_files_do_not_grant_equality(case: str) -> None:
    drawing = ezdxf.new("R2013", units=4)
    if case == "repaired":
        line = drawing.modelspace().add_line((0, 0), (254, 0))
        candidate = _serialize(drawing)
        line.dxf.linetype = "ABSENT"
    else:
        candidate = _serialize(drawing)
    source = _serialize(drawing)
    result = compare_artifacts("a.dxf", source, "b.dxf", candidate)
    if case == "empty":
        assert result.status == "failed_verification"
        assert any(i.code == "DG_ARTIFACT_DXF_EMPTY" for i in result.baseline.issues)
    else:
        assert result.status == "needs_confirmation"
        assert any(i.code.startswith("DG_DXF_RECOVERED_") for i in result.baseline.issues)
        assert result.candidate.summary["comparison_complete"] is True
    assert result.baseline.summary["comparison_complete"] is False
    assert result.comparison_complete is False
    geometry = result.comparison["geometry"]
    assert geometry["baseline_completeness"]["comparison_complete"] is False
    assert geometry["same_geometry_multiset"] is None
    assert geometry["measured_geometry_multiset_match"] is True


@pytest.mark.parametrize("mode", ["control", "fit"])
def test_spline_points_do_not_depend_on_array_display_precision(mode: str) -> None:
    def drawing(offset: int) -> bytes:
        doc = ezdxf.new("R2013", units=4)
        x = 1_000_000_000
        points = [(x - 100, 0), (x + offset, 35), (x + 200, 40), (x + 300, 0)]
        if mode == "control":
            doc.modelspace().add_rational_spline(
                points, weights=[1, 2, 1, 1], degree=2, knots=[0, 0, 0, 0.5, 1, 1, 1]
            )
        else:
            doc.modelspace().add_spline(points)
        return _serialize(doc)

    before, after = drawing(0), drawing(2)
    for data, offset in ((before, 0), (after, 2)):
        reopened, _ = _read_dxf(data)
        curve = reopened.modelspace()[0]
        points = curve.control_points if mode == "control" else curve.fit_points
        assert points[1][0] == 1_000_000_000 + offset
    _assert_change(before, after)
