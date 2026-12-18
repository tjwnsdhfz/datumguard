"""Run from the DatumGuard repository root with Python 3.12."""

from copy import deepcopy
from math import isclose
from pathlib import Path
from unittest.mock import patch

from datumguard import solid_service as service
from datumguard.solid_models import SolidPartContract

fixture = Path("fixtures/examples/solid_mounting_plate.json")
spec = SolidPartContract.model_validate_json(fixture.read_bytes())
writer = service.run_cad_worker


def shift_one_hole(payload):
    # Change only the writer input. Keep the original spec for STEP readback.
    payload = deepcopy(payload)
    hole = next(h for h in payload["contract"]["geometry"]["holes"] if h["id"] == "mount-a")
    hole["center"][0] += 2.0
    return writer(payload)


baseline = service.run_solid_design(spec)
assert baseline.status.value == "passed" and baseline.bundle_base64
with patch.object(service, "run_cad_worker", shift_one_hole):
    shifted = service.run_solid_design(spec)

for result in (baseline, shifted):
    info = result.summary
    assert info["summary_source"] == "independent_step_reimport"
    assert info["valid_shape"] and info["solid_count"] == 1
    assert info["bounding_box_mm"]["size"] == [120, 80, 8]
    print(
        result.status.value,
        info["volume_mm3"],
        "mm^3",
        info["dimension_pass_count"],
        "checks passed",
    )

assert isclose(
    baseline.summary["volume_mm3"], shifted.summary["volume_mm3"], rel_tol=0, abs_tol=1e-6
)
assert shifted.status.value == "failed_verification"
assert shifted.step_base64 is None and shifted.bundle_base64 is None
(failure,) = [m for m in shifted.measurements if not m.passed]
assert failure.dimension_id == "mount-a-center-x"
assert (failure.target, failure.actual, failure.deviation) == (-45, -43, 2)
print(f"{failure.dimension_id}: {failure.target} -> {failure.actual} mm. STEP and ZIP withheld.")
