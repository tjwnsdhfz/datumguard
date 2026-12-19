"""Close the north corner, then test the south wall's centerline against its outline."""

import json
from base64 import b64decode
from hashlib import sha256
from io import BytesIO, StringIO
from pathlib import Path
from zipfile import ZipFile

import ezdxf

from datumguard.architecture_models import ArchitecturalPlanContract
from datumguard.architecture_service import run_architecture_design, verify_architecture_only


def south_wall(doc):
    """Require one LINE and one closed LWPOLYLINE for the same wall, in any order."""

    def find(query, kind):
        (entity,) = (
            item
            for item in doc.modelspace().query(query)
            if item.has_xdata("DATUMGUARD")
            and {"entity_id=wall-south", f"entity_type={kind}"}
            <= {tag.value for tag in item.get_xdata("DATUMGUARD") if tag.code == 1000}
        )
        return entity

    line = find('LINE[layer=="A-WALL-CENTER"]', "wall_centerline")
    outline = find('LWPOLYLINE[layer=="A-WALL"]', "wall")
    assert outline.closed
    return line, [(float(x), float(y)) for x, y in outline.get_points("xy")]


def main() -> None:
    source = Path("fixtures/examples/architecture_open_300mm.json")
    data = json.loads(source.read_text(encoding="utf-8"))
    plan = ArchitecturalPlanContract.model_validate(data)
    bad = run_architecture_design(plan, auto_repair=False)
    assert not bad.bundle_base64
    assert "DG_ARCH_EXTERIOR_OPEN" in {v.code for v in bad.violations}
    print("North wall: 300 mm gap, export blocked")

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

    # Both trials start from the same DXF. Only the second moves the south wall LINE.
    for offset in (0, 300):
        doc = ezdxf.read(StringIO(raw.decode("utf-8")))
        center, footprint = south_wall(doc)
        if offset:
            center.translate(0, offset, 0)
        stream = StringIO()
        doc.write(stream)
        saved = stream.getvalue()
        line, outline = south_wall(ezdxf.read(StringIO(saved)))
        assert outline == footprint
        assert line.dxf.start == (0, offset, 0) and line.dxf.end == (12000, offset, 0)
        print(f"wall-south LINE (mm): {line.dxf.start} -> {line.dxf.end}")
        print("Unchanged A-WALL LWPOLYLINE (mm):", outline)
        checked = verify_architecture_only(closed, saved.encode("utf-8"))
        codes = sorted({v.code for v in checked.violations})
        if offset == 0:
            assert checked.status.value == "passed" and not codes
        else:
            assert checked.status.value == "failed_verification"
            assert "DG_ARCH_WALL_CENTERLINE_MISMATCH" in codes
        print(f"Centerline offset {offset} mm:", checked.status.value, codes)


if __name__ == "__main__":
    main()
