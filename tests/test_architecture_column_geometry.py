from __future__ import annotations

import io
import json
import math
from pathlib import Path

import pytest
from ezdxf.document import Drawing
from ezdxf.entities.circle import Circle
from ezdxf.entities.lwpolyline import LWPolyline
from ezdxf.filemanagement import read

from datumguard.architecture_artifacts import generate_architecture_drawing
from datumguard.architecture_core import compute_architecture_hash
from datumguard.architecture_models import ArchitecturalPlanContract
from datumguard.architecture_verifier import (
    ArchitecturalVerificationResult,
    verify_architecture_dxf,
)
from datumguard.models import RunStatus


def drawing(
    *, square: bool = False, circle: bool = False
) -> tuple[ArchitecturalPlanContract, Drawing]:
    path = Path(__file__).parents[1] / "fixtures" / "examples" / "architecture_studio.json"
    data = json.loads(path.read_text(encoding="utf-8"))
    if circle:
        data["columns"][0] = {
            "id": "column-a",
            "center": [4000, 4000],
            "diameter": 400,
            "type": "circular_column",
        }
    else:
        data["columns"][0].update(width=600, depth=600 if square else 300, rotation_deg=42.5)
    contract = ArchitecturalPlanContract.model_validate(data)
    generated = generate_architecture_drawing(contract, compute_architecture_hash(contract))
    return contract, read(io.StringIO(generated.dxf_bytes.decode("utf-8")))


def verify(
    contract: ArchitecturalPlanContract, document: Drawing
) -> ArchitecturalVerificationResult:
    stream = io.StringIO(newline="\n")
    document.write(stream, fmt="asc")
    return verify_architecture_dxf(
        contract, stream.getvalue().encode(), compute_architecture_hash(contract)
    )


def rectangle(document: Drawing) -> LWPolyline:
    item = next(e for e in document.modelspace() if e.dxf.layer == "A-COLS")
    assert isinstance(item, LWPolyline)
    return item


@pytest.mark.parametrize(
    ("square", "degrees", "approved"),
    [
        (False, 0, True),
        (False, 180, True),
        (False, 23, False),
        (False, 90, False),
        (True, 90, True),
        (True, 45, False),
    ],
)
def test_serialized_rotation_respects_footprint_symmetry(
    square: bool,
    degrees: int,
    approved: bool,
) -> None:
    contract, document = drawing(square=square)
    column = rectangle(document)
    column.translate(-4000, -4000, 0).rotate_z(math.radians(degrees)).translate(4000, 4000, 0)
    points = list(column.get_points("xy"))
    column.set_points(list(reversed(points[2:] + points[:2])), format="xy")
    result = verify(contract, document)
    # The fixture locks only X for this column. All declared dimensions still pass.
    assert len(result.measurements) == 4 and all(m.passed for m in result.measurements)
    assert result.status == (RunStatus.PASSED if approved else RunStatus.FAILED)
    check = result.evidence[-1].details["column_shape_checks"][0]
    assert check["passed"] is approved
    assert check["method"] == "ordered_corners_and_edge_lengths"
    if not approved:
        assert "DG_ARCH_COLUMN_GEOMETRY_MISMATCH" in {v.code for v in result.violations}
        assert check["errors"]["max_corner_mm"] > 0.001


@pytest.mark.parametrize(("delta", "approved"), [(0.001, True), (0.00101, False)])
def test_unlocked_axis_must_still_match_serialized_center(delta: float, approved: bool) -> None:
    contract, document = drawing()
    rectangle(document).translate(0, delta, 0)
    result = verify(contract, document)
    assert result.status == (RunStatus.PASSED if approved else RunStatus.FAILED)
    assert result.evidence[-1].details["column_shape_checks"][0]["passed"] is approved


@pytest.mark.parametrize("mutation", ["width", "extra_vertex", "primitive"])
def test_wrong_footprints_cannot_pass_by_retaining_identity(mutation: str) -> None:
    contract, document = drawing()
    column = rectangle(document)
    points = list(column.get_points("xy"))
    if mutation == "width":
        column.set_points([(4000 + (x - 4000) * 1.02, y) for x, y in points], format="xy")
    elif mutation == "extra_vertex":
        x0, y0 = points[0]
        x1, y1 = points[1]
        points.insert(1, ((x0 + x1) / 2, (y0 + y1) / 2))
        column.set_points(points, format="xy")
    else:
        modelspace = document.modelspace()
        replacement = modelspace.add_circle((4000, 4000), 200, dxfattribs={"layer": "A-COLS"})
        replacement.set_xdata("DATUMGUARD", column.get_xdata("DATUMGUARD"))
        modelspace.delete_entity(column)
    result = verify(contract, document)
    assert result.status == RunStatus.FAILED
    assert "DG_ARCH_COLUMN_GEOMETRY_MISMATCH" in {v.code for v in result.violations}


def test_circular_column_radius_is_remeasured_without_a_diameter_lock() -> None:
    contract, document = drawing(circle=True)
    assert verify(contract, document).status == RunStatus.PASSED
    column = next(e for e in document.modelspace() if e.dxf.layer == "A-COLS")
    assert isinstance(column, Circle)
    column.dxf.radius += 0.1
    result = verify(contract, document)
    assert result.status == RunStatus.FAILED
    assert result.evidence[-1].details["column_shape_checks"][0]["errors"][
        "diameter_mm"
    ] == pytest.approx(0.2)
