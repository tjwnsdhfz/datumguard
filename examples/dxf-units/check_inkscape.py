"""Optional check. Supply a local copy of Inkscape's tested Python extension."""

from __future__ import annotations

import hashlib
import math
import re
import subprocess
import sys
import tempfile
from pathlib import Path
from xml.etree import ElementTree as ET

REFERENCE = "839aa9ce77ad02e5deac83e7b45e46b475afff57d1bb812c58cf983d57c4a904"
HERE = Path(__file__).resolve().parent


def check(extension: Path, folder: Path) -> None:
    if hashlib.sha256(extension.read_bytes()).hexdigest() != REFERENCE:
        raise SystemExit("Expected the dxf_input.py revision documented in README.md")
    for name in ("01_mm", "02_inch", "03_unitless", "04_order_a", "05_order_b"):
        source = HERE / (name + ".dxf")
        for mode in ("auto", "file", "manual"):
            dest = folder / f"{name}-{mode}.svg"
            subprocess.run(
                [
                    sys.executable,
                    "-B",
                    str(extension),
                    "--scalemethod=" + mode,
                    str(source),
                    "--output",
                    str(dest),
                ],
                check=True,
                timeout=30,
            )
            # Exclude paths in the SVG's marker and hatch definitions.
            (line,) = ET.parse(dest).getroot().findall("./{*}g/{*}path")
            numbers = re.findall(r"[+-]?\d+(?:\.\d+)?(?:e[+-]?\d+)?", line.attrib["d"])
            x, y, end_x, end_y = map(float, numbers)
            mm = math.hypot(end_x - x, end_y - y) * 25.4 / 96
            expected = 10
            if mode == "auto":
                expected = 210
            elif name == "01_mm" or (name == "02_inch" and mode == "file"):
                expected = 254
            print(name, mode, round(mm, 4), "mm")
            if not math.isclose(mm, expected, abs_tol=0.01):
                raise ValueError(f"Unexpected import length for {name} in {mode} mode")


if __name__ == "__main__":
    if len(sys.argv) != 2:
        raise SystemExit("python check_inkscape.py /path/to/dxf_input.py")
    with tempfile.TemporaryDirectory() as temporary:
        check(Path(sys.argv[1]).resolve(), Path(temporary))
