"""Round-trip a synthetic STEP solid through the isolated OpenCascade process."""

import base64
import json
import math
from pathlib import Path

import pytest

from datumguard.cad_subprocess import CadWorkerFailure, run_cad_worker


def test_step_import_respects_length_unit_and_limits_mesh() -> None:
    fixture = Path(__file__).parents[1] / "fixtures/examples/solid_flange.json"
    generated = run_cad_worker(
        {"operation": "generate_solid", "contract": json.loads(fixture.read_text(encoding="utf8"))}
    )
    data = base64.b64decode(generated["step_base64"])
    mm = b"SI_UNIT(.MILLI.,.METRE.)"
    assert mm in data
    # Keep all numeric coordinates unchanged but declare centimetres.
    cm_data = data.replace(mm, b"SI_UNIT(.CENTI.,.METRE.)")
    audit = run_cad_worker(
        {"operation": "audit_step", "content_base64": base64.b64encode(cm_data).decode("ascii")}
    )
    summary = audit["summary"]
    assert summary["bounding_box_mm"]["size"] == pytest.approx([1600, 1600, 180])
    assert summary["volume_mm3"] == pytest.approx(math.pi * (800**2 - 350**2 - 8 * 70**2) * 180)
    mesh = audit["preview_mesh"]
    assert 0 < len(mesh["triangles"]) <= 3500
    assert mesh["truncated"] == (mesh["source_triangle_count"] > len(mesh["triangles"]))
    assert all(0 <= i < len(mesh["vertices"]) for tri in mesh["triangles"] for i in tri)


def test_worker_rejects_unreadable_step() -> None:
    with pytest.raises(CadWorkerFailure):
        run_cad_worker({"operation": "audit_step", "content_base64": "QUJD"})
