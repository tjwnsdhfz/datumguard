"""Exercise the local preflight with ordinary DXF entities and no DatumGuard metadata."""

import io
import subprocess
import sys
from pathlib import Path

import ezdxf
import pytest

SCRIPT = Path(__file__).resolve().parents[1] / "examples/check_file.py"


def run_cli(tmp_path: Path, data: bytes, suffix: str = ".DXF") -> tuple[int, str]:
    path = tmp_path / f"private project 도면{suffix}"
    path.write_bytes(data)
    result = subprocess.run(
        [sys.executable, "-B", str(SCRIPT), str(path)],
        cwd=tmp_path,
        capture_output=True,
        text=True,
        timeout=90,
    )
    output = result.stdout + result.stderr
    assert "private" not in output and "Traceback" not in output
    assert path.read_bytes() == data
    return result.returncode, output


@pytest.mark.parametrize("units, expected", [(4, 0), (0, 1)])
def test_ordinary_dxf(tmp_path: Path, units: int, expected: int) -> None:
    doc = ezdxf.new("R2013", units=units)
    doc.modelspace().add_line((0, 0), (12000, 0), dxfattribs={"layer": "private_layer"})
    stream = io.StringIO()
    doc.write(stream)
    code, output = run_cli(tmp_path, stream.getvalue().encode())
    assert code == expected
    assert "Modelspace entities: 1" in output
    if units:
        assert "DXF preflight: audited" in output and "Millimeters" in output
        assert "Comparison coverage: complete" in output
        assert "Confirm drawing units" not in output
    else:
        assert "needs_confirmation" in output and "DG_ARTIFACT_UNIT_CONFIRMATION_REQUIRED" in output
        assert "Comparison coverage: limited" in output
        assert "Declared units ($INSUNITS): unconfirmed" in output
        assert "Confirm drawing units" in output


def test_duplicate_units_do_not_report_the_last_declaration(tmp_path: Path) -> None:
    doc = ezdxf.new("R2013", units=4)
    doc.modelspace().add_line((0, 0), (10, 0))
    stream = io.StringIO()
    doc.write(stream)
    marker = "  9\n$INSUNITS\n"
    text = stream.getvalue()
    assert text.count(marker) == 1
    conflicting = text.replace(marker, marker + " 70\n1\n" + marker)
    code, output = run_cli(tmp_path, conflicting.encode())
    assert code == 1
    assert "Declared units ($INSUNITS): unconfirmed" in output
    assert "Millimeters" not in output
    assert "Comparison coverage: limited" in output
    assert "DG_ARTIFACT_UNIT_CONFIRMATION_REQUIRED" in output
    assert "Confirm drawing units" in output


@pytest.mark.parametrize(
    "data,suffix,reason",
    [
        (b"private invalid data\n", ".dxf", "DG_ARTIFACT_DXF_READ_FAILED"),
        (b"AC1027", ".dwg", "Export DWG"),
        (b"AutoCAD Binary DXF", ".dxf", "Export as ASCII DXF"),
    ],
)
def test_invalid_input(tmp_path: Path, data: bytes, suffix: str, reason: str) -> None:
    code, output = run_cli(tmp_path, data, suffix)
    assert code == 2 and reason in output
