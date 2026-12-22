"""Closure, area and room checks must agree on the reopened DXF."""

from __future__ import annotations

import json
import math
from pathlib import Path
from typing import Any

import pytest

from datumguard.architecture_artifacts import generate_architecture_drawing
from datumguard.architecture_core import compute_architecture_hash
from datumguard.architecture_models import ArchitecturalPlanContract
from datumguard.architecture_service import run_architecture_design
from datumguard.architecture_verifier import verify_architecture_dxf
from datumguard.models import RunStatus


def _plan(gap: float) -> dict[str, Any]:
    fixture = Path(__file__).parents[1] / "fixtures/examples/architecture_open_300mm.json"
    data: dict[str, Any] = json.loads(fixture.read_text(encoding="utf8"))
    data["walls"][2]["end"][0] = gap
    data["walls"].append(dict(data["walls"][1], id="split", start=[6000, 0], end=[6000, 8000]))
    data["constraints"][0]["entity_ids"].append("split")
    data["room_seeds"][0].update(point=[9000, 4000], expected_area=48_000_000)
    data["dimensions"] = [{"id": "dim-width", "path": "walls.wall-south.length", "target": 12000}]
    return data


@pytest.mark.parametrize("gap", [0, 0.0005, 0.5, 1])
def test_tolerated_gap_uses_whole_perimeter_for_area_and_rooms(gap: float) -> None:
    data = _plan(gap)
    data["room_seeds"].append(dict(data["room_seeds"][0], id="left", point=[3000, 4000]))
    contract = ArchitecturalPlanContract.model_validate(data)
    result = run_architecture_design(contract, auto_repair=False)
    assert result.status == RunStatus.PASSED
    assert result.bundle_base64
    assert result.summary["gross_area_m2"] == 96
    assert result.summary["closure_gaps_mm"] == ([gap] if gap else [])
    assert [r["area_m2"] for r in result.summary["room_areas"]] == [48, 48]
    assert contract.walls[2].end == (gap, 8000)


@pytest.mark.parametrize("gap", [1.0001, 1.1, 300])
def test_one_closed_face_cannot_mask_an_open_exterior(gap: float) -> None:
    data = _plan(gap)
    data["constraints"][0]["entity_ids"] = []
    result = run_architecture_design(ArchitecturalPlanContract.model_validate(data))
    assert result.status == RunStatus.FAILED
    assert not result.bundle_base64
    assert result.summary["gross_area_m2"] is None
    assert any(
        v.code == "DG_ARCH_EXTERIOR_OPEN" and v.constraint_id == "constraint-exterior"
        for v in result.violations
    )


def test_only_explicitly_selected_exterior_must_close() -> None:
    data = _plan(0)
    data["constraints"][0]["entity_ids"].remove("split")
    data["walls"][-1]["end"] = [6000, 4000]
    data["room_seeds"][0]["expected_area"] = 96_000_000
    data["constraints"].append(
        dict(data["constraints"][0], id="advisory", entity_ids=["split"], required=False)
    )
    contract = ArchitecturalPlanContract.model_validate(data)
    assert run_architecture_design(contract).status == RunStatus.PASSED
    data["constraints"][-1]["required"] = True
    blocked = run_architecture_design(ArchitecturalPlanContract.model_validate(data))
    assert any(v.constraint_id == "advisory" for v in blocked.violations)
    assert not blocked.bundle_base64


def test_ambiguous_endpoints_and_stricter_constraints_fail_closed() -> None:
    data = _plan(0.5)
    data["constraints"].append(
        dict(data["constraints"][0], id="strict", parameters={"tolerance": 0})
    )
    result = run_architecture_design(ArchitecturalPlanContract.model_validate(data))
    assert [v.constraint_id for v in result.violations] == ["strict"]
    assert not result.bundle_base64

    data["constraints"].pop()
    data["walls"].append(dict(data["walls"][3], id="branch", start=[0.2, 7999.8]))
    data["constraints"][0]["entity_ids"].append("branch")
    blocked = run_architecture_design(ArchitecturalPlanContract.model_validate(data))
    assert any(v.code == "DG_ARCH_EXTERIOR_OPEN" for v in blocked.violations)
    assert not blocked.bundle_base64
    issue = next(v for v in blocked.violations if v.code == "DG_ARCH_EXTERIOR_OPEN")
    assert issue.details["loose_end_count"] > 2
    assert "gap_mm" not in issue.details


def test_reopened_centerlines_override_the_contract_for_closure() -> None:
    nominal = ArchitecturalPlanContract.model_validate(_plan(0))
    changed = ArchitecturalPlanContract.model_validate(_plan(300))
    digest = compute_architecture_hash(nominal)
    drawing = generate_architecture_drawing(changed, digest)
    checked = verify_architecture_dxf(nominal, drawing.dxf_bytes, digest)
    assert checked.status == RunStatus.FAILED
    assert any(v.code == "DG_ARCH_EXTERIOR_OPEN" for v in checked.violations)
    assert checked.summary["gross_area_m2"] is None
    issue = next(v for v in checked.violations if v.code == "DG_ARCH_EXTERIOR_OPEN")
    assert issue.details["gap_mm"] == 300
    assert issue.details["gap_wall_ids"] == ["wall-north", "wall-west"]
    assert issue.details["endpoints_mm"] == [[300, 8000], [0, 8000]]
    assert issue.details["tolerance_mm"] == 1
    assert "300 mm" in issue.message


def test_overlapping_checks_do_not_duplicate_the_same_gap() -> None:
    data = _plan(1)
    data["constraints"].append(dict(data["constraints"][0], id="again", entity_ids=[]))
    result = run_architecture_design(ArchitecturalPlanContract.model_validate(data))
    assert result.status == RunStatus.PASSED
    assert result.summary["closure_gaps_mm"] == [1.0]
    assert result.summary["gross_area_m2"] == 96


@pytest.mark.parametrize("gap", [0.5, 1.0])
def test_two_tolerated_gaps_also_use_declared_connectivity_tolerance(gap: float) -> None:
    data = _plan(gap)
    data["walls"].pop()
    data["constraints"][0]["entity_ids"].remove("split")
    data["walls"][0]["end"][0] = 12000 - gap
    data["dimensions"][0]["target"] = 12000 - gap
    data["room_seeds"][0]["expected_area"] = 96_000_000
    result = run_architecture_design(ArchitecturalPlanContract.model_validate(data))
    assert result.status == RunStatus.PASSED
    assert result.summary["closure_gaps_mm"] == [gap, gap]
    assert result.summary["gross_area_m2"] == 96
    assert result.summary["room_areas"][0]["area_m2"] == 96
    assert result.bundle_base64

    data["constraints"].append(
        dict(data["constraints"][1], id="tight", parameters={"tolerance": gap - 0.0001})
    )
    blocked = run_architecture_design(ArchitecturalPlanContract.model_validate(data))
    assert not blocked.bundle_base64
    assert [(v.code, v.constraint_id) for v in blocked.violations] == [
        ("DG_ARCH_WALL_DISCONNECTED", "tight")
    ]


def test_scoped_connectivity_cannot_detour_through_other_walls() -> None:
    data = _plan(0.5)
    data["constraints"].append(
        dict(
            data["constraints"][1],
            entity_ids=["wall-north", "wall-west"],
            id="north-west",
            parameters={"tolerance": 0},
        )
    )
    blocked = run_architecture_design(ArchitecturalPlanContract.model_validate(data))
    assert not blocked.bundle_base64
    assert [(v.code, v.constraint_id) for v in blocked.violations] == [
        ("DG_ARCH_WALL_DISCONNECTED", "north-west")
    ]


@pytest.mark.parametrize("angle", [0, 30, 45, 60, 90])
@pytest.mark.parametrize(
    ("gap", "tolerance", "accepted"),
    [(1.0, 1.0, True), (1.000001, 1.0, False), (0.000001, 0.0, False)],
)
def test_rotated_wall_gap_after_dxf_round_trip(
    angle: int, gap: float, tolerance: float, accepted: bool
) -> None:
    data = _plan(gap)
    data["walls"].pop()
    data["room_seeds"] = []
    data["dimensions"] = []
    data["constraints"] = data["constraints"][:2]
    for constraint in data["constraints"]:
        constraint["entity_ids"] = ["wall-north", "wall-west"]
        constraint["parameters"]["tolerance"] = tolerance
    data["constraints"][0]["entity_ids"] = []
    c, s = math.cos(math.radians(angle)), math.sin(math.radians(angle))
    for wall in data["walls"]:
        for key in ("start", "end"):
            x, y = wall[key]
            wall[key] = [x * c - y * s, x * s + y * c]

    result = run_architecture_design(ArchitecturalPlanContract.model_validate(data))
    if accepted:
        assert result.status == RunStatus.PASSED
        assert result.summary["closure_gaps_mm"] == pytest.approx([gap], abs=1e-9)
        assert result.summary["gross_area_m2"] == 96
    else:
        assert not result.bundle_base64
        codes = {v.code for v in result.violations}
        assert {"DG_ARCH_EXTERIOR_OPEN", "DG_ARCH_WALL_DISCONNECTED"} <= codes
        issue = next(v for v in result.violations if v.code == "DG_ARCH_EXTERIOR_OPEN")
        assert issue.details["gap_mm"] == pytest.approx(gap, abs=1e-9)
