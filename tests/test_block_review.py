"""Synthetic, offline block diagnostics. No proprietary DXF inputs are required."""

from __future__ import annotations

import io
import json
from typing import Any

import pytest
from ezdxf import filemanagement

from datumguard import dxf_block_review as blocks


def _leaf(entity: Any) -> dict[str, Any]:
    if entity.dxftype() != "LINE":
        raise ValueError("Unsupported")
    return {"start": tuple(entity.dxf.start), "end": tuple(entity.dxf.end)}


def _hatch(item: Any) -> dict[str, Any]:
    return {"status": "checked", "digest": str(item.paths[0].vertices)}


def _review(doc: Any) -> tuple[dict[str, Any], dict[str, str]]:
    return blocks.review_blocks(doc, list(doc.modelspace()), _leaf, _hatch)


def _reopen(doc: Any) -> Any:
    stream = io.StringIO()
    doc.write(stream)
    stream.seek(0)
    return filemanagement.read(stream)


def _assembly() -> Any:
    doc = filemanagement.new("R2013")
    leaf = doc.blocks.new("Private_A")
    leaf.add_line((0, 0), (10, 10))
    leaf.add_line((5, 1), (5, 3))
    sub = doc.blocks.new("Private_B")
    sub.add_blockref("PRIVATE_A", (3, 2)).grid((2, 3), (10, 20))
    model = doc.modelspace()
    model.add_blockref("private_b", (3, 4))
    model.add_blockref("PRIVATE_B", (5, 8), dxfattribs={"xscale": -2.5})
    model.add_blockref("Private_A", (7, 8))
    unused = doc.blocks.new("Unused")
    unused.add_blockref("Unused", (0, 0))
    return doc


def test_internal_edit_affects_ancestors_and_direct_references_after_readback() -> None:
    doc = _assembly()
    metrics, old = _review(_reopen(doc))
    assert metrics["total"] == metrics["checked"] == 3
    assert metrics["definitions"] == metrics["max_depth"] == 2
    assert metrics["entities"] == 3 and metrics["measured"] == 2
    assert metrics["reasons"] == {}
    assert "private" not in json.dumps([metrics, old]).lower()
    a, b, c = [ref.dxf.handle for ref in doc.modelspace()]
    assert old[a] == old[b] != old[c]
    # Same enclosing extents and unchanged INSERT handles.
    doc.blocks["Private_A"][1].dxf.end = (5, 3.000000001)
    _, new = _review(_reopen(doc))
    assert old.keys() == new.keys() and all(old[h] != new[h] for h in old)
    doc.modelspace()[0].dxf.rotation = 15
    assert _review(_reopen(doc))[1] == new  # placement belongs to dxf_partial


@pytest.mark.parametrize(
    ("field", "value"),
    [
        ("xscale", -1.0),
        ("yscale", 1.00000001),
        ("zscale", 3),
        ("rotation", 1e-7),
        ("insert", (3, 2, 0.1)),
        ("extrusion", (0, 1, 0)),
        ("row_count", 3),
        ("row_spacing", 1.25),
        ("column_count", 8),
        ("column_spacing", 2.5),
    ],
)
def test_nested_transform_changes_only_the_assembly(field: str, value: object) -> None:
    doc = _assembly()
    _, old = _review(doc)
    setattr(doc.blocks["Private_B"][0].dxf, field, value)
    summary, new = _review(doc)
    assert summary["checked"] == 3
    assert [old[e.dxf.handle] != new[e.dxf.handle] for e in doc.modelspace()] == [True, True, False]


def test_order_and_handles_irrelevant_but_count_and_base_point_matter() -> None:
    doc = _assembly()
    leaf = doc.blocks["Private_A"]
    _, old = _review(doc)
    leaf.delete_entity(leaf[0])
    leaf.add_line((0, 0), (10, 10))
    assert _review(doc)[1] == old
    leaf.add_line((0, 0), (10, 10))
    _, duplicate = _review(doc)
    assert old != duplicate
    leaf.block.dxf.base_point = (1, 0, 0)
    assert _review(doc)[1] != duplicate


def test_hatch_checked_once_per_definition_and_propagated() -> None:
    doc = _assembly()
    hatch = doc.blocks["Private_A"].add_hatch()
    hatch.paths.add_polyline_path([(0, 0), (0, 2), (2, 2)], is_closed=True)
    summary, old = _review(doc)
    assert summary["hatches"] == {"checked": 1}
    hatch.paths[0].vertices[1] = (0, 1, 0)
    _, changed = _review(doc)
    assert all(old[h] != changed[h] for h in old)
    summary, observed = blocks.review_blocks(
        doc, list(doc.modelspace()), _leaf, lambda _: {"status": "invalid", "digest": "test"}
    )
    assert summary["hatches"] == {"invalid": 1}
    assert summary["partial"] == len(observed) == 3
    assert summary["reasons"] == {"hatch_invalid": 3}


def test_nested_attributes_and_unsupported_geometry_stay_partial() -> None:
    doc = _assembly()
    sub = doc.blocks["Private_B"]
    label = sub[0].add_attrib("LABEL", "PRIVATE_TEXT", (0, 1))
    sub.add_attdef("LABEL", (0, 0))
    summary, old = _review(doc)
    assert summary["checked"] == 1 and summary["partial"] == 2
    assert summary["unsupported_types"] == {"ATTDEF": 1}
    assert summary["reasons"] == {"attributes": 2, "unsupported_entity": 2}
    assert "PRIVATE_TEXT" not in json.dumps([summary, old])
    label.dxf.text = "updated"
    assert _review(doc)[1] != old


def test_empty_missing_and_cycle_are_never_accepted_as_checked() -> None:
    doc = filemanagement.new()
    doc.blocks.new("Empty")
    for block, target in [("One", "Two"), ("Two", "One")]:
        doc.blocks.new(block).add_blockref(target, (1, 0))
    for name in ["Empty", "Missing", "One"]:
        doc.modelspace().add_blockref(name, (0, 0))
    summary, digests = _review(doc)
    assert not digests and summary["skipped"] == 3
    assert summary["reasons"] == {"cycle": 1, "empty": 1, "missing": 1}
    doc.blocks["Two"].add_line((0, 1), (2, 3))
    summary, digests = _review(doc)
    assert len(digests) == summary["partial"] == 1 and summary["checked"] == 0


@pytest.mark.parametrize("flags", [4, 8, 16])
def test_external_content_is_never_enumerated(flags: int) -> None:
    doc = _assembly()
    doc.blocks["Private_A"].block.dxf.flags = flags
    summary, digests = _review(doc)
    assert not digests and not summary["measured"]
    assert summary["reasons"] == {"xref": 3}


def test_dynamic_and_clipping_data_kept_partial() -> None:
    doc = _assembly()
    doc.blocks["Private_A"].block_record.set_xdata("AcDbBlockRepBTag", [(1005, "FF")])
    doc.blocks["Private_B"][0].new_extension_dict()
    summary, digests = _review(doc)
    assert summary["partial"] == len(digests) == 3
    assert summary["reasons"] == {"dynamic": 3, "extension_dict": 2}


@pytest.mark.parametrize("reverse", [False, True])
def test_depth_budget_applies_even_on_cache_hits(
    monkeypatch: pytest.MonkeyPatch, reverse: bool
) -> None:
    doc = _assembly()
    monkeypatch.setattr(blocks, "_MAX_DEPTH", 1)
    model = list(doc.modelspace())
    if reverse:
        model.reverse()
    summary, digests = blocks.review_blocks(doc, model, _leaf, _hatch)
    assert summary["checked"] == len(digests) == 1
    assert summary["reasons"] == {"depth_limit": 2}


def test_oversize_array_is_bounded_without_explosion() -> None:
    doc = _assembly()
    doc.blocks["Private_B"][0].grid((30000, 30000), (20, 20))
    summary, _ = _review(doc)
    assert summary["partial"] == 2 and summary["reasons"] == {"array_limit": 2}
    assert summary["entities"] == 3


def test_duplicate_handle_missing_handle_and_invalid_transform() -> None:
    doc = _assembly()
    ref = doc.modelspace()[0]
    other = doc.modelspace()[1]
    other.dxf.rotation = float("nan")
    summary, digests = blocks.review_blocks(doc, [ref, ref, ref.copy(), other], _leaf, _hatch)
    assert not digests and summary["skipped"] == 4
    assert summary["reasons"] == {
        "duplicate_handle": 2,
        "invalid_handle": 1,
        "invalid_transform": 1,
    }


@pytest.mark.parametrize(
    ("budget", "issue", "skipped"),
    [
        ("_MAX_ROOTS", "root_limit", 2),
        ("_MAX_DEFINITIONS", "definition_limit", 3),
        ("_MAX_ENTITIES", "entity_limit", 3),
        ("_MAX_VISITS", "visit_limit", 3),
    ],
)
def test_limits_do_not_silently_accept_truncated_subtrees(
    monkeypatch: pytest.MonkeyPatch, budget: str, issue: str, skipped: int
) -> None:
    doc = _assembly()
    monkeypatch.setattr(blocks, budget, 1)
    summary, digests = _review(doc)
    assert summary["skipped"] == summary["reasons"][issue] == skipped
    assert summary["checked"] == len(digests) == 3 - skipped


def test_unresolved_hatch_does_not_drop_usable_siblings() -> None:
    doc = _assembly()
    doc.blocks["Private_A"].add_hatch()
    summary, digests = blocks.review_blocks(
        doc, list(doc.modelspace()), _leaf, lambda _: {"status": "skipped", "digest": ""}
    )
    assert summary["partial"] == len(digests) == 3
    assert summary["hatches"] == {"skipped": 1}
    assert summary["reasons"] == {"hatch_skipped": 3}


def test_unsupported_xref_path_never_opened_even_without_link_flags() -> None:
    doc = _assembly()
    doc.blocks["Private_A"].block.dxf.xref_path = "synthetic.dwg"
    summary, digests = _review(doc)
    assert not digests and summary["reasons"] == {"xref": 3}
    assert "synthetic" not in json.dumps(summary)


def test_deep_calls_once_per_leaf_even_when_referenced_by_many_arrays() -> None:
    doc = _assembly()
    for i in range(30):
        sub = doc.blocks["Private_B"].add_blockref("Private_A", (2 * i, 0))
        sub.grid((10, 10), (1, 1))
        doc.modelspace().add_blockref("PRIVATE_B", (0, i))
    calls = 0

    def count(entity: Any) -> dict[str, Any]:
        nonlocal calls
        calls += 1
        return _leaf(entity)

    summary, digests = blocks.review_blocks(doc, list(doc.modelspace()), count, _hatch)
    assert calls == summary["measured"] == 2
    assert summary["entities"] == len(digests) == 33
