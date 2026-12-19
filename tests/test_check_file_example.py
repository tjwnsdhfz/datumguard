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
    assert "Modelspace entities: 1" in output and "Comparison coverage: complete" in output
    if units:
        assert "DXF preflight: audited" in output and "Millimeters" in output
    else:
        assert "needs_confirmation" in output and "DG_ARTIFACT_UNIT_CONFIRMATION_REQUIRED" in output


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
