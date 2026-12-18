"""A declared interval is not the interval plus another DXF grid step."""

import json
from pathlib import Path

import pytest

from datumguard.core import within_dimension_tolerance
from datumguard.mcp_server import design_contract_validate, drawing_generate


@pytest.mark.parametrize("name", ["design_contract", "architecture_studio", "piping_utility"])
@pytest.mark.parametrize(
    "delta, accepted", [(0.001, True), (-0.001, True), (0.0015, False), (-0.0015, False)]
)
def test_locked_dimensions_have_inclusive_non_additive_limits(name, delta, accepted):
    path = Path(__file__).parents[1] / "fixtures" / "examples" / f"{name}.json"
    contract = json.loads(path.read_text(encoding="utf8"))
    dim = contract["dimensions"][0]
    assert dim["locked"]
    dim.update(target=dim["target"] - delta, tolerance_lower=-0.001, tolerance_upper=0.001)
    validation = design_contract_validate(contract)
    result = drawing_generate(contract, verify_in_memory=True)
    if accepted:
        assert validation["status"] == "ready"
        assert result["status"] == "passed"
        measured = next(m for m in result["measurements"] if m["dimension_id"] == dim["id"])
        assert measured["deviation"] == pytest.approx(delta)
        assert measured["passed"]
    else:
        assert validation["status"] == result["status"] == "infeasible"
        assert not result.get("dxf_base64")


def test_unilateral_and_nominal_only_intervals():
    assert not within_dimension_tolerance(-0.0001, 0, 0.1)
    assert not within_dimension_tolerance(0.0001, -0.1, 0)
    assert within_dimension_tolerance(0.001, 0, 0)
    assert not within_dimension_tolerance(0.0011, 0, 0)
