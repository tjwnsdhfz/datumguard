"""Local regression cases for large drawings. No project data is required."""

from __future__ import annotations

import io

import ezdxf
import pytest

from datumguard import artifact_service as service
from datumguard.cad_subprocess import CadWorkerFailure


def _save(doc: ezdxf.document.Drawing) -> bytes:
    stream = io.StringIO()
    doc.write(stream)
    return stream.getvalue().encode("utf-8")


def test_nested_array_skips_preview_and_keeps_structural_counts(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    def unexpected(*_args: object, **_kwargs: object) -> None:
        pytest.fail("Blocked previews must not expand geometry")

    doc = ezdxf.new("R2013", units=4)
    block = doc.blocks.new("SmallItem")
    block.add_line((0, 0), (50, 20))
    outer = doc.blocks.new("Assembly")
    ref = outer.add_blockref("smallitem", (0, 0))
    ref.grid((101, 100), (100, 100))
    doc.modelspace().add_blockref("ASSEMBLY", (0, 0)).grid((3, 2), (20000, 20000))
    monkeypatch.setattr(service, "_render_dxf_svg", unexpected)
    monkeypatch.setattr(service.bbox, "extents", unexpected)
    data = _save(doc)
    result = service._audit_dxf("x.dxf", data, service._sha256(data))
    assert result.status == "needs_confirmation"
    assert result.dxf_completeness is not None
    assert not result.dxf_completeness.render_eligible
    assert result.dxf_completeness.estimated_expanded_entity_count >= 60_600
    assert not result.dxf_completeness.comparison_complete
    assert result.preview_svg is None
    assert result.summary["entity_count"] == 1
    assert "DG_DXF_EXPANDED_PREVIEW_LIMIT" in {i.code for i in result.issues}


def test_anonymous_block_opaque_content_prevents_preview() -> None:
    doc = ezdxf.new("R2013", units=4)
    block = doc.blocks.new_anonymous_block("U")
    block.add_wipeout([(0, 0), (0, 1), (1, 1), (1, 0)])
    doc.modelspace().add_blockref(block.name, (0, 0))
    data = _save(doc)
    result = service._audit_dxf("x.dxf", data, service._sha256(data))
    assert result.dxf_completeness is not None
    assert not result.dxf_completeness.render_eligible
    assert any(item.entity_type == "WIPEOUT" for item in result.dxf_completeness.entity_support)


def test_timeout_is_not_reported_as_damaged_file(monkeypatch: pytest.MonkeyPatch) -> None:
    def timeout(_payload: object) -> None:
        raise CadWorkerFailure("local path", {"failure": "timeout", "stderr": "private"})

    monkeypatch.setattr(service, "run_parser_worker", timeout)
    result = service.audit_artifact("x.dxf", b"data")
    assert result.error and result.error.code == "DG_ARTIFACT_PARSER_TIMEOUT"
    assert "private" not in result.model_dump_json()


def test_revision_exposes_insert_and_hatch_diagnostics_without_equality() -> None:
    doc = ezdxf.new("R2013", units=4)
    doc.blocks.new("Fixture").add_line((0, 0), (1, 1))
    model = doc.modelspace()
    model.add_line((1, 1), (10, 10))
    ref = model.add_blockref("Fixture", (0, 0))
    hatch = model.add_hatch()
    hatch.paths.add_polyline_path([(0, 0), (10, 0), (10, 10)], is_closed=True)
    before = _save(doc)
    ref.translate(100, 0, 0)
    hatch.translate(0, 150, 0)
    result = service.compare_artifacts("a.dxf", before, "b.dxf", _save(doc))
    geometry = result.comparison["geometry"]
    assert not result.comparison_complete and geometry["same_geometry_multiset"] is None
    assert geometry["changed_handle_count"] == 0
    changes = geometry["partial_changes"]
    assert changes["diagnostic_only"] and not changes["block_definitions_checked"]
    assert changes["INSERT"]["changed_handles"] == [ref.dxf.handle]
    assert changes["HATCH"]["changed_handles"] == [hatch.dxf.handle]


def test_array_attributes_count_even_when_block_is_empty() -> None:
    doc = ezdxf.new("R2013", units=4)
    doc.blocks.new("Tag")
    ref = doc.modelspace().add_blockref("Tag", (0, 0))
    ref.add_attrib("LABEL", "A", (2, 4))
    ref.grid((501, 101), (10, 10))
    _, _, c = service._dxf_fingerprints(_save(doc))
    assert not c.render_eligible
    assert c.estimated_expanded_entity_count == 501 * 101 * 2


def test_distinct_block_names_preserve_table_lookup() -> None:
    doc = ezdxf.new("R2013", units=4)
    block = doc.blocks.new("Straße")
    block.add_line((0, 0), (10, 0))
    block.add_line((0, 0), (0, 10))
    doc.blocks.new("Strasse").add_line((0, 0), (10, 0))
    doc.modelspace().add_blockref("Straße", (0, 0)).grid((301, 100), (20, 20))
    _, _, c = service._dxf_fingerprints(_save(doc))
    assert not c.render_eligible
    assert c.estimated_expanded_entity_count == 301 * 100 * 3


def _explicit_zero(data: bytes) -> bytes:
    # ezdxf omits zeros on save. Emulate DXFOUT's explicit group 43.
    marker = b"AcDbPolyline\n 90\n2\n 70\n0\n"
    assert data.count(marker) == 1
    return data.replace(marker, marker + b" 43\n0.0\n")


def test_export_defaults_preserve_actual_differences() -> None:
    doc = ezdxf.new("R2013", units=4)
    m = doc.modelspace()
    line = m.add_lwpolyline([(0, 0), (1, 2)])
    curve = m.add_ellipse((0, 0), (10, 0, 0), 0.4)
    saved = _save(doc)
    baseline = service._dxf_fingerprints(saved)[0]
    explicit = _explicit_zero(saved).replace(
        b"AcDbEllipse\n", b"AcDbEllipse\n210\n0.0\n220\n0.0\n230\n1.0\n"
    )
    model = service._read_dxf(explicit)[0].modelspace()
    assert model[0].dxf.hasattr("const_width") and model[1].dxf.hasattr("extrusion")
    assert service._dxf_fingerprints(explicit)[0] == baseline
    line.dxf.const_width = 1e-9
    assert service._dxf_fingerprints(_save(doc))[0] != baseline
    line.dxf.const_width = 0.0
    curve.dxf.extrusion = (0, 0, -1)
    assert service._dxf_fingerprints(_save(doc))[0] != baseline


def test_vertex_widths_preserve_constant_width_precedence() -> None:
    doc = ezdxf.new("R2013", units=4)
    doc.modelspace().add_lwpolyline([(0, 0, 3, 4), (10, 0, 0, 0)], format="xyse")
    saved = _save(doc)
    baseline = service._dxf_fingerprints(saved)[0]
    assert service._dxf_fingerprints(_explicit_zero(saved))[0] != baseline
