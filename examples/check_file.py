"""Read one local ASCII DXF without uploading it or editing the source file."""

import sys
from pathlib import Path

from datumguard.artifact_service import MAX_ARTIFACT_BYTES, audit_artifact

LIMIT = min(MAX_ARTIFACT_BYTES, 20 * 1024 * 1024)
USAGE = """Usage: python examples/check_file.py "path/to/plan.dxf"
Exit 0: audited. Exit 1: needs confirmation. Exit 2: invalid input or failed verification.
This checks the file structure and declared units. It cannot approve design dimensions."""


def fail(message: str) -> int:
    print(message, file=sys.stderr)
    return 2


def main(args: list[str]) -> int:
    if args in (["--help"], ["-h"]):
        print(USAGE)
        return 0
    if len(args) != 1:
        return fail(USAGE)
    path = Path(args[0])
    if path.suffix.lower() != ".dxf":
        return fail("Expected an ASCII DXF. Export DWG to DXF in your CAD application first.")
    try:
        if not path.is_file():
            return fail("Select a readable local DXF file.")
        with path.open("rb") as stream:
            data = stream.read(LIMIT + 1)
    except OSError:
        return fail("Cannot read the selected DXF. Check file access.")
    if len(data) > LIMIT:
        return fail(f"DXF exceeds the local limit of {LIMIT} bytes.")
    if data.startswith((b"AutoCAD Binary DXF", b"AC10")):
        return fail("Export as ASCII DXF first. Renaming a DWG or binary DXF will not work.")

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
    for code in sorted(issue_codes):
        print("Issue:", code)
    if confirm_units:
        print("Confirm drawing units in CAD before interpreting distances.")
    print("Informational only. Design dimensions are not verified.")
    return {"audited": 0, "needs_confirmation": 1, "failed_verification": 2}[result.status]


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
