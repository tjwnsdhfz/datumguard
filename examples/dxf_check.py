"""Reopen a DXF, move a single wall centerline, then verify the saved bytes again."""

import json
from base64 import b64decode
from hashlib import sha256
from io import BytesIO, StringIO
from pathlib import Path
from zipfile import ZipFile

import ezdxf

from datumguard.architecture_models import ArchitecturalPlanContract
from datumguard.architecture_service import run_architecture_design, verify_architecture_only


def main() -> None:
    source = Path("fixtures/examples/architecture_open_300mm.json")
    data = json.loads(source.read_text(encoding="utf-8"))
    plan = ArchitecturalPlanContract.model_validate(data)
    bad = run_architecture_design(plan, auto_repair=False)
    assert not bad.bundle_base64
    assert "DG_ARCH_EXTERIOR_OPEN" in {v.code for v in bad.violations}
    print("300 mm gap: export blocked")

    # Make a new input revision explicitly. Do not move a locked wall automatically.
    north = next(w for w in data["walls"] if w["id"] == "wall-north")
    north["end"][0] = 0
    data["metadata"].update(project_name="Closed rectangle", revision="B", notes="")
    closed = ArchitecturalPlanContract.model_validate(data)
    good = run_architecture_design(closed, auto_repair=False)
    assert good.bundle_base64
    with ZipFile(BytesIO(b64decode(good.bundle_base64))) as archive:
        raw = archive.read("architectural-plan.dxf")
    assert "sha256:" + sha256(raw).hexdigest() == good.artifact_hash
    check = verify_architecture_only(closed, raw)
    assert check.status.value == "passed" and check.summary["gross_area_m2"] == 96
    print("Closed plan: 96 m², exported DXF hash matches")

    # Change the DXF without touching the reviewed input or its metadata.
    doc = ezdxf.read(StringIO(raw.decode("utf-8")))
    center = next(e for e in doc.modelspace() if e.dxf.layer == "A-WALL-CENTER")
    for offset in (0, 300):
        center.translate(0, offset, 0)
        stream = StringIO()
        doc.write(stream)
        checked = verify_architecture_only(closed, stream.getvalue().encode("utf-8"))
        codes = sorted({v.code for v in checked.violations})
        if offset == 0:
            assert checked.status.value == "passed" and not codes
        else:
            assert checked.status.value == "failed_verification"
            assert "DG_ARCH_WALL_CENTERLINE_MISMATCH" in codes
        print(f"Centerline offset {offset} mm:", checked.status.value, codes)


if __name__ == "__main__":
    main()
