"""Cross-module tests with newly generated, non-project DXF data."""

import io
import json
import math
import subprocess
import sys
from pathlib import Path

import ezdxf

from datumguard import artifact_service as svc
from datumguard.dxf_hatch_review import CrossingBudget, review_hatch


def _serialize(doc: ezdxf.document.Drawing) -> bytes:
    stream = io.StringIO()
    doc.write(stream)
    return stream.getvalue().encode("utf-8")


def _line() -> bytes:
    doc = ezdxf.new("R2013", units=4)
    doc.modelspace().add_line((2, 1), (5, 2))
    return _serialize(doc)


def _add_node(data: bytes) -> bytes:
    marker = b"  2\nOBJECTS\n"
    assert data.count(marker) == 1
    content = (
        b"  0\nACDB_DYNAMICBLOCKPROXYNODE\n  5\nABCD\n330\nCDEF\n"
        b"100\nAcDbEvalExpr\n 90\n1\n 98\n7\n 99\n10\n"
    )
    return data.replace(marker, marker + content)


def test_proxy_loss_blocks_whole_drawing_equality_even_if_visible_lines_match() -> None:
    plain = _line()
    result = svc.compare_artifacts("a.dxf", _add_node(plain), "b.dxf", plain)
    assert result.error is None
    geo = result.comparison["geometry"]
    assert geo["measured_geometry_multiset_match"]
    assert geo["same_geometry_multiset"] is None and not result.comparison_complete
    assert not geo["baseline_completeness"]["comparison_complete"]
    changes = result.comparison["object_changes"]
    assert changes["status"] == "review"
    assert changes["tracked"] == changes["missing_definitions"] == 1


def test_public_object_cli_reports_missing_definition_without_paths(tmp_path: Path) -> None:
    a, b = tmp_path / "source_secret.dxf", tmp_path / "export_secret.dxf"
    plain = _line()
    a.write_bytes(_add_node(plain))
    b.write_bytes(plain)
    script = Path(__file__).resolve().parents[1] / "examples/check_file.py"
    done = subprocess.run(
        [sys.executable, "-B", str(script), "--objects", str(a), str(b)],
        timeout=90,
        capture_output=True,
        text=True,
    )
    assert done.returncode == 1
    assert json.loads(done.stdout)["missing_definitions"] == 1
    assert "secret" not in done.stdout + done.stderr
    assert a.read_bytes() == _add_node(plain) and b.read_bytes() == plain


def test_bulge_crossing_is_visible_in_audit_and_withholds_area() -> None:
    doc = ezdxf.new("R2013", units=4)
    hatch = doc.modelspace().add_hatch()
    hatch.paths.add_polyline_path(
        [(-2, 0, 1), (2, 0), (3, -3), (0, -3), (0, math.nextafter(-2, 0)), (-3, -3)]
    )
    info = review_hatch(hatch)
    assert info["near_endpoint"] and info["area"] is None
    report = svc.audit_artifact("hatch.dxf", _serialize(doc))
    scope = report.summary["deep_review"]["model_hatches"]
    assert scope["crossings"] == 2 and scope["near_endpoint_hatches"] == 1
    assert scope["skipped"] == 1 and scope["checked"] == 0
    assert any(i.code == "DG_DXF_HATCH_REVIEW_REQUIRED" for i in report.issues)


def test_exhausted_pair_budget_does_not_claim_analytic_coverage() -> None:
    hatch = ezdxf.new().modelspace().add_hatch()
    hatch.paths.add_polyline_path([(-2, 0, 1), (2, 0), (2, 1), (-2, 1)])
    budget = CrossingBudget(6)
    assert review_hatch(hatch, crossing_budget=budget)["analytic_loops"] == 1
    fallback = review_hatch(hatch, crossing_budget=budget)
    assert fallback["unresolved_curve_loops"] == 1
    assert not fallback.get("analytic_loops") and fallback["status"] == "approximate"


def test_custom_model_type_does_not_escape_deep_diagnostics() -> None:
    data = _line().replace(b"\nLINE\n", b"\nCUSTOM_SYNTHETIC_NAME\n")
    result = svc.audit_artifact("custom.dxf", data)
    assert result.summary["unavailable_layer_count"] == 1
    assert result.dxf_completeness and not result.dxf_completeness.comparison_complete
    deep = result.summary["deep_review"]
    assert deep["other_model_records"] == {"OTHER": 1}
    assert "CUSTOM_SYNTHETIC_NAME" not in json.dumps(deep)
