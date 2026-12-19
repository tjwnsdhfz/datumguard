"""Read one local ASCII DXF without uploading it or editing the source file."""

import json
import sys
from pathlib import Path

from datumguard.artifact_service import MAX_ARTIFACT_BYTES, audit_artifact
from datumguard.dxf_object_review import compare_objects

LIMIT = min(MAX_ARTIFACT_BYTES, 20 * 1024 * 1024)
USAGE = """Usage: python examples/check_file.py "path/to/plan.dxf"
       python examples/check_file.py --objects before.dxf after.dxf
The second form checks proxy definitions and IMAGE links in two ASCII DXFs.
Exit 0: audited. Exit 1: needs confirmation. Exit 2: invalid input or failed verification.
This checks the file structure and declared units. It cannot approve design dimensions."""


def fail(message: str) -> int:
    print(message, file=sys.stderr)
    return 2


def read_file(path: Path) -> bytes:
    if path.suffix.lower() != ".dxf":
        raise ValueError("Expected an ASCII DXF. Export DWG to DXF in your CAD application first.")
    if not path.is_file():
        raise ValueError("Select a readable local DXF file.")
    with path.open("rb") as stream:
        data = stream.read(LIMIT + 1)
    if len(data) > LIMIT:
        raise ValueError(f"DXF exceeds the local limit of {LIMIT} bytes.")
    if data.startswith((b"AutoCAD Binary DXF", b"AC10")):
        raise ValueError("Export as ASCII DXF first. Renaming a DWG or binary DXF will not work.")
    return data


def main(args: list[str]) -> int:
    if args in (["--help"], ["-h"]):
        print(USAGE)
        return 0
    pair = len(args) == 3 and args[0] == "--objects"
    if not pair and len(args) != 1:
        return fail(USAGE)
    try:
        if pair:
            report = compare_objects(read_file(Path(args[1])), read_file(Path(args[2])))
            print(json.dumps(report, sort_keys=True))
            return {"observed": 0, "review": 1, "unavailable": 2}[report["status"]]
        data = read_file(Path(args[0]))
    except OSError:
        return fail("Cannot read the selected DXF. Check file access.")
    except ValueError as exc:
        return fail(str(exc))

    # Keep the real path out of the parser and report. Omit layer names, text and previews.
    result = audit_artifact("input.dxf", data)
    print(f"DXF preflight: {result.status}")
    issue_codes = {issue.code for issue in result.issues}
    confirm_units = "DG_ARTIFACT_UNIT_CONFIRMATION_REQUIRED" in issue_codes
    if result.dxf_completeness:
        coverage = result.dxf_completeness
        units = "unconfirmed" if confirm_units else result.summary.get("units", "unknown")
        print(f"Declared units ($INSUNITS): {units}")
        print(f"Modelspace entities: {coverage.modelspace_entity_count}")
        print("Comparison coverage:", "complete" if coverage.comparison_complete else "limited")
    deep = result.summary.get("deep_review", {})
    if deep:
        blocks = deep["blocks"]
        if blocks["total"]:
            print(
                f"Block placements: {blocks['checked']} checked, {blocks['partial']} partial, "
                f"{blocks['skipped']} skipped"
            )
        for name, scope in (("Model", "model_hatches"), ("Block", "definition_hatches")):
            item = deep[scope]
            if item["total"]:
                print(
                    f"{name} hatches: {item['total']}, approximate: {item['approximate']}, "
                    f"invalid: {item['invalid']}, skipped: {item['skipped']}"
                )
                print(
                    f"Confirmed crossings found: {item['crossings']}, "
                    f"near-endpoint hatches: {item['near_endpoint_hatches']}, "
                    f"unchecked curved loops: {item['unresolved_curve_loops']}"
                )
        if "DG_DXF_OBJECT_REVIEW_REQUIRED" in issue_codes:
            print("DXF object inventory:", json.dumps(deep["objects"], sort_keys=True))
    for code in sorted(issue_codes):
        print("Issue:", code)
    if confirm_units:
        print("Confirm drawing units in CAD before interpreting distances.")
    print("Informational only. Design dimensions are not verified.")
    return {"audited": 0, "needs_confirmation": 1, "failed_verification": 2}[result.status]


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
