"""Offline tests of deep DXF diagnostics. All geometry is synthetic."""

import io
import json
import math

import ezdxf
import pytest
from ezdxf.filemanagement import new

from datumguard import artifact_service as svc
from datumguard.dxf_deep import definition_changes, review_drawing
from datumguard.dxf_hatch_review import contour_counts, review_hatch
from datumguard.dxf_partial import Fingerprints

SQUARE = [(0, 0), (4, 0), (4, 4), (0, 4)]


def _bytes(doc: ezdxf.document.Drawing) -> bytes:
    stream = io.StringIO()
    doc.write(stream)
    return stream.getvalue().encode("utf8")


def _observe(doc: ezdxf.document.Drawing) -> Fingerprints:
    obs: Fingerprints = {}
    svc._dxf_fingerprints(_bytes(doc), observations=obs)
    return obs


def test_nested_change_is_not_a_placement_edit_or_whole_drawing_proof() -> None:
    doc = new("R2013", units=4)
    inside = doc.blocks.new("PRIVATE_INNER")
    inside.add_line((0, 0), (10, 10))
    line = inside.add_line((2, 1), (3, 3))
    hatch = inside.add_hatch()
    hatch.paths.add_polyline_path(SQUARE)
    outside = doc.blocks.new("PRIVATE_PARENT")
    outside.add_blockref(inside.name, (0, 0), dxfattribs={"xscale": -2, "rotation": 45})
    top = doc.modelspace()
    refs = [top.add_blockref(outside.name, (x, 0)) for x in (10, 30)]
    plain = doc.blocks.new("UNRELATED")
    plain.add_circle((0, 0), 2)
    top.add_blockref(plain.name, (0, 0))
    before = _bytes(doc)
    line.dxf.end = (2, 3)
    result = svc.compare_artifacts("a.dxf", before, "b.dxf", _bytes(doc))
    assert result.error is None
    geom = result.comparison["geometry"]
    assert not result.comparison_complete and geom["same_geometry_multiset"] is None
    assert geom["partial_changes"]["INSERT"]["changed_handle_count"] == 0
    info = geom["definition_changes"]["block_content"]
    assert info["changed_handles"] == sorted(i.dxf.handle for i in refs)
    assert info["paired"] == 3
    report = result.candidate.summary["deep_review"]
    assert report["blocks"]["checked"] == 3 and report["blocks"]["definitions"] == 3
    assert report["definition_hatches"]["checked"] == 1
    assert report["model_hatches"]["total"] == 0
    assert "PRIVATE" not in json.dumps(report)
    prior = _observe(doc)
    hatch.translate(1, 0, 0)
    assert definition_changes(prior, _observe(doc))["block_content"]["changed_handle_count"] == 2


def test_boundary_check_ignores_link_count_and_pattern_only_edits() -> None:
    doc = new("R2013", units=4)
    model = doc.modelspace()
    polygon = model.add_lwpolyline(SQUARE, close=True)
    hatch = model.add_hatch()
    path = hatch.paths.add_polyline_path(SQUARE)
    original = _observe(doc)
    hatch.associate(path, [polygon])
    linked = _observe(doc)
    assert original["hatch_boundary"] == linked["hatch_boundary"]
    hatch.set_pattern_fill("ANSI31", angle=30, scale=1.25)
    patterned = _observe(doc)
    assert linked["HATCH"] != patterned["HATCH"]
    assert linked["hatch_boundary"] == patterned["hatch_boundary"]
    path.vertices[0] = (-1, 0, 0)
    after = _observe(doc)
    assert after["hatch_boundary"] != patterned["hatch_boundary"]
    assert len(path.source_boundary_objects) == 1


@pytest.mark.parametrize("value", [math.nan, math.inf, -math.inf])
def test_bad_definition_not_counted_as_checked(value: float) -> None:
    doc = new()
    b = doc.blocks.new("BAD")
    b.add_line((0, 0), (value, 2))
    doc.modelspace().add_blockref(b.name, (0, 0))
    reopened, _ = svc._read_dxf(_bytes(doc))
    summary = review_drawing(
        reopened, list(reopened.modelspace()), svc._entity_payload, svc._DXF_MEASURED_TYPES
    )
    assert summary["blocks"]["checked"] == 0


def test_adjacent_shells_with_disjoint_interiors_only() -> None:
    doc = new()
    h = doc.modelspace().add_hatch()
    h.paths.add_polyline_path(SQUARE, flags=1)
    p = h.paths.add_polyline_path([(4, 0), (7, 0), (7, 4), (4, 4)], flags=1)
    result = review_hatch(h)
    assert result["adjacent_shells"] and result["area"] == 28
    p.vertices[0] = (3, 1, 0)
    assert review_hatch(h)["status"] == "skipped"
    assert contour_counts(h)["linear_loops"] == 2


def test_hidden_contour_checked_separately_from_active_style() -> None:
    doc = new()
    h = doc.modelspace().add_hatch()
    h.dxf.hatch_style = 2
    h.paths.add_polyline_path(SQUARE, flags=1)
    h.paths.add_polyline_path([(1, 1), (2, 2), (2, 1)], flags=0, is_closed=False)
    assert review_hatch(h)["area"] == 16
    assert contour_counts(h) == {"linear_loops": 1, "sampled_loops": 0, "unresolved_loops": 1}


def test_aligned_vertical_stored_scale_and_real_measurement_difference() -> None:
    doc = new("R2013", units=4)
    override = doc.modelspace().add_aligned_dim((2, 3), (2, 1003), 2, override={"dimlfac": 0.001})
    override.render()
    d = override.dimension
    d.dxf.dimtype = 33
    d.dxf.discard("angle")
    d.dxf.actual_measurement = 1.0

    def check() -> dict[str, int]:
        reopened, _ = svc._read_dxf(_bytes(doc))
        stats = review_drawing(
            reopened, list(reopened.modelspace()), svc._entity_payload, svc._DXF_MEASURED_TYPES
        )
        return dict(stats["dimensions"])

    assert check()["scale_matches"] == 1
    d.dxf.actual_measurement = 2.0
    assert check()["disagreements"] == 1
