"""Rebuild the synthetic unit fixtures and embedded offline kit (ezdxf 1.4.5)."""

from __future__ import annotations

import base64
import io
import math
import re
import sys
import zipfile
from pathlib import Path

import ezdxf

HERE = Path(__file__).resolve().parent
SAMPLES = [
    ("01_mm.dxf", 4, 254, 1),
    ("02_inch.dxf", 1, 10, 0),
    ("03_unitless.dxf", 0, 10, 1),
    ("04_order_a.dxf", 1, 10, 1),
    ("05_order_b.dxf", 1, 10, 1),
]


def build(name: str, code: int, length: int, measurement: int) -> None:
    doc = ezdxf.new("R2013", units=code)
    doc.header["$MEASUREMENT"] = measurement
    space = doc.modelspace()
    doc.layers.add("REFERENCE", color=7)
    space.add_line((0, 1), (length, 1), dxfattribs={"layer": "REFERENCE"})
    doc.header["$EXTMIN"] = (0, 1, 0)
    doc.header["$EXTMAX"] = (length, 1, 0)
    space.dxf.extmin = (0, 1, 0)
    space.dxf.extmax = (length, 1, 0)
    doc.saveas(HERE / name)


def check(name: str, code: int, length: int, measurement: int) -> None:
    raw = (HERE / name).read_bytes()
    doc = ezdxf.read(io.StringIO(raw.decode("utf-8"), newline=None))
    audit = doc.audit()
    assert not audit.errors and not audit.fixes, (name, audit.errors, audit.fixes)
    assert doc.units == code and doc.header["$MEASUREMENT"] == measurement
    (line,) = doc.modelspace()
    assert line.dxftype() == "LINE" and line.dxf.layer == "REFERENCE"
    assert line.dxf.start == doc.header["$EXTMIN"] == (0, 1, 0)
    assert line.dxf.end == doc.header["$EXTMAX"] == (length, 1, 0)
    mm = length * {1: 25.4, 4: 1}.get(code, 0)
    assert (not code and not mm) or math.isclose(mm, 254)
    print(name, code, measurement, length, mm or "unknown", "no audit errors or fixes")


def reorder() -> bytes:
    original = (HERE / "04_order_a.dxf").read_bytes()
    pattern = rb"(?m)^ *9\r?\n\$(?:MEASUREMENT|INSUNITS)\r?\n *70\r?\n *1\r?\n"
    a, b = re.finditer(pattern, original)
    assert b"MEASUREMENT" in a.group()
    return (
        original[: a.start()]
        + b.group()
        + original[a.end() : b.start()]
        + a.group()
        + original[b.end() :]
    )


def archive() -> str:
    stream = io.BytesIO()
    with zipfile.ZipFile(stream, "w") as z:
        for name in [s[0] for s in SAMPLES] + ["README.md", "fixtures.py", "check_inkscape.py"]:
            z.writestr(zipfile.ZipInfo(name), (HERE / name).read_bytes(), zipfile.ZIP_DEFLATED)
    return base64.b64encode(stream.getvalue()).decode("ascii")


if __name__ == "__main__":
    if "--rebuild" in sys.argv:
        for sample in SAMPLES[:4]:
            build(*sample)
        (HERE / SAMPLES[-1][0]).write_bytes(reorder())
    for sample in SAMPLES:
        check(*sample)
    assert reorder() == (HERE / SAMPLES[-1][0]).read_bytes()
    if "--embed" in sys.argv:
        html = HERE.parents[1] / "web/public/dxf-units.html"
        content = html.read_text(encoding="utf-8")
        content, count = re.subn(
            r'const fixtureZip = "[^"]*";', 'const fixtureZip = "' + archive() + '";', content
        )
        assert count == 1
        html.write_text(content, encoding="utf-8", newline="\n")
