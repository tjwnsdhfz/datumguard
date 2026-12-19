from __future__ import annotations

from datumguard.artifacts import generate_dxf
from datumguard.core import compute_artifact_hash, compute_contract_hash, normalize_to_mm
from datumguard.models import DesignContract, RunStatus
from datumguard.service import verify_only


def test_machine_dxf_newlines_preserve_raw_hash(sample_contract: DesignContract) -> None:
    contract = normalize_to_mm(sample_contract)
    lf = generate_dxf(contract, compute_contract_hash(contract)).replace(b"\r\n", b"\n")
    crlf = lf.replace(b"\n", b"\r\n")
    original = verify_only(contract, lf)
    windows = verify_only(contract, crlf)
    assert original.status == windows.status == RunStatus.PASSED
    assert original.measurements == windows.measurements
    assert original.artifact_hash == compute_artifact_hash(lf)
    assert windows.artifact_hash == compute_artifact_hash(crlf)
    assert windows.artifact_hash != original.artifact_hash
