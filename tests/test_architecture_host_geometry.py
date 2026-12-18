from __future__ import annotations

import io
from pathlib import Path

import pytest
from ezdxf.document import Drawing
from ezdxf.entities.line import Line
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


def studio() -> tuple[ArchitecturalPlanContract, Drawing]:
    path = Path(__file__).parents[1] / "fixtures" / "examples" / "architecture_studio.json"
    contract = ArchitecturalPlanContract.model_validate_json(path.read_bytes())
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


@pytest.mark.parametrize(
    ("layer", "dx", "dy", "kind"),
    [
        ("A-DOOR", 0, 700, "opening"),
        ("A-WIND", 0, 700, "opening"),
        ("A-DOOR", 120, 0, "opening"),
        ("A-GRID", 700, 700, "grid"),
        ("A-GRID", 0, 700, "grid"),
    ],
)
def test_moved_geometry_is_blocked_even_when_locked_dimensions_pass(
    layer: str, dx: float, dy: float, kind: str
) -> None:
    contract, document = studio()
    entity = next(e for e in document.modelspace() if e.dxf.layer == layer)
    entity.translate(dx, dy, 0)
    result = verify(contract, document)
    assert len(result.measurements) == 4 and all(item.passed for item in result.measurements)
    assert result.status == RunStatus.FAILED
    assert f"DG_ARCH_{kind.upper()}_GEOMETRY_MISMATCH" in {item.code for item in result.violations}
    checks = result.evidence[-1].details["host_geometry_checks"]
    assert [item["type"] for item in checks if not item["passed"]] == [kind]


@pytest.mark.parametrize("layer", ["A-DOOR", "A-WIND", "A-GRID"])
def test_reordered_vertices_and_translation_boundary(layer: str) -> None:
    contract, document = studio()
    entity = next(e for e in document.modelspace() if e.dxf.layer == layer)
    if isinstance(entity, Line):
        entity.dxf.start, entity.dxf.end = entity.dxf.end, entity.dxf.start
    else:
        assert isinstance(entity, LWPolyline)
        entity.set_points(list(reversed(entity.get_points("xy"))), format="xy")
    entity.translate(0, 0.001, 0)
    assert verify(contract, document).status == RunStatus.PASSED
    entity.translate(0, 0.00001, 0)
    assert verify(contract, document).status == RunStatus.FAILED


def test_edited_wall_thickness_cannot_approve_a_detached_opening() -> None:
    contract, document = studio()
    wall = next(e for e in document.modelspace() if e.dxf.layer == "A-WALL")
    assert isinstance(wall, LWPolyline)
    wall.set_points([(x, 1.1 * y) for x, y in wall.get_points("xy")], format="xy")
    result = verify(contract, document)
    assert result.status == RunStatus.FAILED
    assert "DG_ARCH_WALL_GEOMETRY_MISMATCH" in {item.code for item in result.violations}
