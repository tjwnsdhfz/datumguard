"""Only synthetic drawings are used to exercise the partial DXF diagnostics."""

import io
import json

import ezdxf
import pytest

from datumguard import dxf_partial as partial


def _readback(doc: ezdxf.document.Drawing) -> partial.Fingerprints:
    stream = io.StringIO()
    doc.write(stream)
    stream.seek(0)
    reopened = ezdxf.read(stream)
    return partial.partial_fingerprints(list(reopened.modelspace()))


@pytest.mark.parametrize(
    ("key", "value"),
    [
        ("insert", (1_000_000_000.001, 0, 0)),
        ("name", "NEW_BLOCK"),
        ("rotation", 1e-7),
        ("extrusion", (0, 1, 0)),
        ("yscale", -1),
        ("row_count", 4),
        ("column_spacing", 15.5),
    ],
)
def test_placement_edits_have_diagnostics(key: str, value: object) -> None:
    doc = ezdxf.new("R2013", units=4)
    for name in ("OLD_BLOCK", "NEW_BLOCK"):
        doc.blocks.new(name).add_line((0, 0), (3, 0))
    item = doc.modelspace().add_blockref("OLD_BLOCK", (1_000_000_000, 0))
    item.grid((2, 3), (10, 15))
    before = _readback(doc)
    assert before == _readback(doc)
    setattr(item.dxf, key, value)
    after = _readback(doc)
    delta = partial.partial_changes(before, after)
    assert delta["INSERT"]["changed_handles"] == [item.dxf.handle]
    assert delta["INSERT"]["changed_handle_count"] == 1
    assert delta["HATCH"]["changed_handle_count"] == 0
    assert "OLD_BLOCK" not in json.dumps(before)
    assert "NEW_BLOCK" not in json.dumps(after)


def test_attributes_but_not_xdata_or_block_definition() -> None:
    doc = ezdxf.new("R2013")
    doc.appids.new("APP")
    block = doc.blocks.new("CHAIR")
    edge = block.add_line((0, 0), (300, 0))
    item = doc.modelspace().add_blockref("CHAIR", (5, 2))
    label = item.add_attrib("LABEL", "SYNTHETIC_TEXT")
    baseline = _readback(doc)
    assert "SYNTHETIC_TEXT" not in json.dumps(baseline)
    item.set_xdata("APP", [(1000, "extra data")])
    edge.dxf.end = (400, 0)
    delta = partial.partial_changes(baseline, _readback(doc))
    assert delta["diagnostic_only"] and not delta["block_definitions_checked"]
    assert delta["INSERT"]["changed_handle_count"] == 0
    label.dxf.text = "CHANGED"
    assert partial.partial_changes(baseline, _readback(doc))["INSERT"]["changed_handle_count"] == 1


@pytest.mark.parametrize("edit", ["boundary", "pattern", "seed"])
def test_hatch_body_edits_survive_readback(edit: str) -> None:
    doc = ezdxf.new("R2013")
    hatch = doc.modelspace().add_hatch()
    poly = hatch.paths.add_polyline_path([(0, 0), (10, 0), (10, 10)], is_closed=True)
    hatch.set_pattern_fill("ANSI31", scale=1)
    hatch.set_seed_points([(5, 2)])
    baseline = _readback(doc)
    assert baseline == _readback(doc)
    if edit == "boundary":
        poly.vertices[1] = (10.0000001, 0, 0)
    elif edit == "pattern":
        hatch.set_pattern_fill("ANSI31", scale=2)
    else:
        hatch.set_seed_points([(8, 3)])
    after = _readback(doc)
    assert partial.partial_changes(baseline, after)["HATCH"]["changed_handles"] == [
        hatch.dxf.handle
    ]


def test_handle_lists_are_capped_and_unobserved_records_are_explicit(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    doc = ezdxf.new("R2013")
    doc.blocks.new("B")
    items = [doc.modelspace().add_blockref("B", (i, 0)) for i in range(60)]
    before = partial.partial_fingerprints(items)
    delta = partial.partial_changes(before, {})
    assert delta["INSERT"]["removed_handle_count"] == 60
    assert len(delta["INSERT"]["removed_handles"]) == 50
    assert partial.partial_changes({}, before)["INSERT"]["added_handle_count"] == 60
    monkeypatch.setattr(partial, "_MAX_RECORDS", 2)
    limited = partial.partial_fingerprints(items)
    assert partial.partial_changes(before, limited)["INSERT"]["after_skipped"] == 58
    monkeypatch.setattr(partial, "_MAX_TAGS", 1)
    skipped = partial.partial_fingerprints(items[:1])
    assert skipped["INSERT"] == {}
    assert partial.partial_changes(skipped, {})["INSERT"]["before_skipped"] == 1


def test_duplicate_or_missing_handles_are_excluded() -> None:
    doc = ezdxf.new("R2013")
    item = doc.modelspace().add_blockref("TABLE", (0, 0))
    records = partial.partial_fingerprints([item, item, item.copy()])
    assert records["INSERT"] == {}
    assert records["_skipped"]["INSERT"] == "3"
