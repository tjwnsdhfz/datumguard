"""Synthetic ASCII records only. No CAD runtime or external drawings required."""

import json

import pytest

from datumguard.dxf_object_review import compare_objects, review_objects

OWNER = "0\nDICTIONARY\n5\nB\n330\n0\n"
PROXY = "0\nACAD_PROXY_OBJECT\n5\nC\n330\nB\n100\nAcDbProxyObject\n"
ENTITY = "0\nACAD_PROXY_ENTITY\n5\nF\n330\nB\n"
NODE = "0\nACDB_DYNAMICBLOCKPROXYNODE\n5\nE\n330\nB\n99\n5\n"
IMAGE = "0\nIMAGE\n5\nD\n330\nB\n340\nA\n"
IMAGE_DEF = "0\nIMAGEDEF\n5\nA\n330\nB\n1\n//private.invalid/map.bmp\n"


def _drawing(objects: str = "", entities: str = "") -> bytes:
    return (
        f"0\nSECTION\n2\nENTITIES\n{entities}0\nENDSEC\n"
        f"0\nSECTION\n2\nOBJECTS\n{objects}{OWNER}0\nENDSEC\n0\nEOF\n"
    ).encode("ascii")


def test_inventory_counts_definitions_only() -> None:
    data = _drawing(PROXY + NODE + IMAGE_DEF, ENTITY + IMAGE)
    report = review_objects(data)
    assert report["status"] == "observed"
    assert report["proxy_objects"] == report["proxy_entities"] == 1
    assert report["dynamic_nodes"] == report["images"] == report["image_definitions"] == 1
    assert report["orphan_images"] == 0
    match = compare_objects(data, data.replace(b"\n", b"\r\n"))
    assert match["status"] == "observed" and match["tracked"] == match["matched"] == 3
    assert "private" not in json.dumps([report, match])


@pytest.mark.parametrize("code", [330, 340, 350, 360])
def test_pointer_cannot_replace_a_definition(code: int) -> None:
    target = _drawing(f"0\nDICTIONARY\n5\n8\n{code}\n0c\n")
    result = compare_objects(_drawing(PROXY), target)
    assert result["status"] == "review" and result["matched"] == 0
    assert result["missing_definitions"] == result["referenced_only"] == 1


def test_native_transition_retains_handle_but_is_not_identity() -> None:
    native = _drawing("0\nCUSTOM_NATIVE\n5\n00c\n330\nB\n")
    result = compare_objects(_drawing(PROXY), native)
    assert result["status"] == "review"
    assert result["matched"] == result["native_transitions"] == 1
    assert result["missing_definitions"] == result["owner_changes"] == 0


def test_changed_fields_and_nested_owner() -> None:
    wrapper = "102\n{ACAD_REACTORS\n330\n4\n102\n}\n"
    source = _drawing(NODE + PROXY + "310\nABCD\n311\n12\n")
    node = NODE.replace("330\nB", wrapper + "330\nB").replace("99\n5", "99\n6")
    proxy = PROXY.replace("330\nB", "330\nA")
    after = _drawing(node + proxy + "310\nABCD\n311\n13\n")
    result = compare_objects(source, after)
    assert result["status"] == "review"
    assert result["owner_changes"] == result["group99_changes"] == result["payload_changes"] == 1


def test_binary_chunking_and_hex_case_are_ignored() -> None:
    source = _drawing(PROXY + "310\nABCD\n311\n12\n")
    chunks = _drawing(PROXY + "310\nab\n310\ncd\n311\n12\n")
    moved = _drawing(PROXY + "310\nAB\n311\nCD12\n")
    assert compare_objects(source, chunks)["status"] == "observed"
    assert compare_objects(source, moved)["payload_changes"] == 1


def test_orphan_images_include_wrong_target_type_and_missing_pointer() -> None:
    wrong = _drawing("0\nDICTIONARY\n5\nA\n", IMAGE)
    orphan = IMAGE.replace("340\nA\n", "")
    assert review_objects(wrong)["orphan_images"] == 1
    assert review_objects(_drawing(IMAGE_DEF, orphan))["orphan_images"] == 1
    report = compare_objects(_drawing(IMAGE_DEF, IMAGE), wrong)
    assert report["status"] == "review" and report["orphan_images_after"] == 1


def test_duplicate_and_missing_handles_are_inconclusive() -> None:
    result = compare_objects(_drawing(PROXY), _drawing(PROXY + PROXY))
    assert result["duplicate_handles"] == result["ambiguous_definitions"] == 1
    assert result["status"] == "review" and result["matched"] == 0
    assert review_objects(_drawing("0\nACAD_PROXY_OBJECT\n"))["invalid_records"] == 1
    assert review_objects(_drawing(PROXY.replace("330\nB", "330\n0")))["unresolved_owners"] == 1


@pytest.mark.parametrize(
    "data",
    [
        b"",
        b"AutoCAD Binary DXF\r\n\x1a\x00",
        _drawing(PROXY)[:-5],
        _drawing(PROXY) + _drawing(),
        _drawing(PROXY + "310\nZZ\n"),
        _drawing(PROXY + "310\nA\n"),
        _drawing(PROXY + "5\nC\n"),
        _drawing(PROXY.replace("330\nB", "330\nnot-a-handle")),
        _drawing(NODE + "99\n2\n"),
        _drawing(PROXY + "97\n2\n97\n3\n"),
        _drawing(PROXY + "97\nbad\n"),
        _drawing(PROXY + "161\n-2\n"),
    ],
)
def test_incomplete_or_ambiguous_framing(data: bytes) -> None:
    assert review_objects(data)["status"] == "unavailable"
    assert compare_objects(data, _drawing())["status"] == "unavailable"


def test_group_97_is_independent_from_group_99_and_payload() -> None:
    before = _drawing(PROXY + "97\n1\n310\nFE\n")
    after = _drawing(PROXY + "97\n2\n310\nFE\n")
    report = compare_objects(before, after)
    assert report["status"] == "review" and report["group97_changes"] == 1
    assert report["group99_changes"] == report["payload_changes"] == 0
    assert compare_objects(before, _drawing(PROXY + "310\nFE\n"))["group97_changes"] == 1


def test_nonzero_owner_needs_a_unique_definition() -> None:
    source = _drawing(PROXY)
    assert review_objects(source)["dangling_owners"] == 0
    for replacement in ("", OWNER + OWNER):
        after = source.replace(OWNER.encode(), replacement.encode())
        report = review_objects(after)
        assert report["status"] == "review" and report["dangling_owners"] == 1
        assert report["unresolved_owners"] == 0
        diff = compare_objects(source, after)
        assert diff["status"] == "review" and diff["dangling_owners"] == 1
        assert diff["owner_changes"] == 0
    null = review_objects(_drawing(PROXY.replace("330\nB", "330\n0")))
    assert null["unresolved_owners"] == 1 and null["dangling_owners"] == 0


def test_transition_still_requires_an_owner_definition() -> None:
    native = _drawing("0\nCUSTOM_NATIVE\n5\nC\n330\n6\n")
    report = compare_objects(_drawing(PROXY), native)
    assert report["native_transitions"] == report["dangling_owners"] == 1


def test_utf8_bom_does_not_change_the_inventory() -> None:
    plain = _drawing(PROXY + NODE)
    marked = b"\xef\xbb\xbf" + plain
    assert review_objects(marked) == review_objects(plain)
    assert compare_objects(plain, marked)["status"] == "observed"
