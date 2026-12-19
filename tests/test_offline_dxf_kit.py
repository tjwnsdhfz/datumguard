"""Keep the embedded, downloadable DXF examples aligned with the reviewed files."""

from __future__ import annotations

import base64
import io
import re
import zipfile
from pathlib import Path

import ezdxf

ROOT = Path(__file__).resolve().parents[1]


def test_offline_kit_has_reviewed_sources_and_measurable_lines() -> None:
    html = (ROOT / "web/public/dxf-units.html").read_text(encoding="utf-8")
    (encoded,) = re.findall(r'const fixtureZip = "([^"]+)";', html)
    samples = ROOT / "examples/dxf-units"
    lengths = {
        "01_mm.dxf": (4, 254),
        "02_inch.dxf": (1, 10),
        "03_unitless.dxf": (0, 10),
        "04_order_a.dxf": (1, 10),
        "05_order_b.dxf": (1, 10),
    }
    with zipfile.ZipFile(io.BytesIO(base64.b64decode(encoded, validate=True))) as kit:
        assert sorted(kit.namelist()) == sorted(
            [*lengths, "README.md", "fixtures.py", "check_inkscape.py"]
        )
        for name in kit.namelist():
            raw = kit.read(name)
            assert raw == (samples / name).read_bytes()
            if name not in lengths:
                continue
            unit, span = lengths[name]
            drawing = ezdxf.read(io.StringIO(raw.decode("utf-8"), newline=None))
            audit = drawing.audit()
            assert not audit.errors and not audit.fixes
            (line,) = drawing.modelspace()
            assert line.dxftype() == "LINE" and line.dxf.layer == "REFERENCE"
            assert drawing.units == unit
            assert line.dxf.start == drawing.header["$EXTMIN"]
            assert line.dxf.end == drawing.header["$EXTMAX"]
            assert line.dxf.start.distance(line.dxf.end) == span
