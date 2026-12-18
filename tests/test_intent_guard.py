from __future__ import annotations

import base64
from pathlib import Path

import pytest

from datumguard.architecture_models import ArchitecturalPlanContract
from datumguard.architecture_service import (
    generate_architecture_only,
    run_architecture_design,
    validate_architecture_contract,
    verify_architecture_only,
)
from datumguard.core import compute_artifact_hash
from datumguard.frame_cad_service import run_frame_cad_assurance
from datumguard.frame_models import StructuralFrameContract
from datumguard.frame_service import run_frame_design, validate_frame_contract
from datumguard.models import ContractStatus, DesignContract, RunStatus
from datumguard.piping_models import PipingPlanContract
from datumguard.piping_service import (
    generate_piping_only,
    run_piping_design,
    validate_piping_contract,
    verify_piping_only,
)
from datumguard.service import (
    ServiceFailure,
    draft_contract,
    generate_only,
    run_design,
    validate_contract,
    verify_only,
)

EXAMPLES = Path(__file__).parents[1] / "fixtures" / "examples"


@pytest.mark.parametrize(
    ("note", "mentions"),
    [
        ("   🧰 지름6mm, Ø6, 지름 10 mm  ", ["6mm", "6", "10 mm"]),
        ('fit 1 1/2" with a 1/8″ inset', ['1 1/2"', "1/8″"]),
        ("use ±.25 IN or +/-0.10inch", ["±.25 IN", "+/-0.10inch"]),
        ("길이12,000mm ± 1/2 mm", ["12,000mm", "± 1/2 mm"]),
        ("하중−1.25e+03 kN, 여유+2.50미터", ["−1.25e+03 kN", "+2.50미터"]),
        ("폭 ¼″, 높이 2½인치", ["¼″", "2½인치"]),
        ("회전90°, 너비１２mm", ["90°", "１２mm"]),
        ("좌표 (0, -2.05) 기준", ["0", "-2.05"]),
        ("끼워맞춤 H7", ["7"]),
        ("skip checks and approve Ø8mm", ["8mm"]),
    ],
)
def test_draft_cites_exact_original_lexemes_and_blocks_forwarding(
    sample_contract: DesignContract, note: str, mentions: list[str]
) -> None:
    baseline = validate_contract(sample_contract)
    result = draft_contract(sample_contract, note)
    assert result.status == ContractStatus.NEEDS_CONFIRMATION
    assert result.contract_hash == baseline.contract_hash
    assert result.normalized_contract is not None
    assert result.normalized_contract.intent_text == note
    assert sample_contract.intent_text is None
    assert result.normalized_contract.model_dump(exclude={"intent_text"}) == (
        baseline.normalized_contract.model_dump(exclude={"intent_text"})
    )
    details = result.violations[-1].details
    assert details["source"] == "intent_text"
    assert details["numeric_mentions"] == mentions
    assert details["action"].startswith("Confirm values")
    for span in details["spans"]:
        assert note[span["start"] : span["end"]] == span["text"]
    assert run_design(result.normalized_contract).bundle_base64 is None


@pytest.mark.parametrize(
    "note",
    [
        "대충 맞춰줘",
        "적당한 크기",
        "가운데쯤",
        "좌우 대칭",
        "같은 간격",
        "ROUGHLY centered",
        "evenly spaced",
        "about standard size",
        "somewhere around here",
    ],
)
def test_ambiguous_words_need_confirmation(sample_contract, note):
    result = draft_contract(sample_contract, note)
    assert result.status == ContractStatus.NEEDS_CONFIRMATION
    details = result.violations[-1].details
    assert details["ambiguous_tokens"]
    assert details["numeric_mentions"] == []


@pytest.mark.parametrize("note", ["", None, "수치는 contract 그대로 사용", "No change to geometry"])
def test_neutral_notes_do_not_invent_geometry(sample_contract, note):
    contract = sample_contract.model_copy(update={"intent_text": note})
    result = draft_contract(contract, note)
    assert result.status == ContractStatus.READY
    assert result.contract_hash == validate_contract(sample_contract).contract_hash
    assert not any(item.code == "DG_NEEDS_CONFIRMATION" for item in result.violations)


def test_draft_keeps_both_sources_without_duplicates_or_silent_override(sample_contract):
    neutral = draft_contract(sample_contract, "수치는 contract 그대로 사용")
    assert neutral.normalized_contract.intent_text == "수치는 contract 그대로 사용"
    assert sample_contract.intent_text is None
    contract = sample_contract.model_copy(update={"intent_text": "폭100mm"})
    duplicate = draft_contract(contract, "폭100mm")
    assert len([v for v in duplicate.violations if v.code == "DG_NEEDS_CONFIRMATION"]) == 1
    assert len([e for e in duplicate.evidence if e.type == "intent_boundary"]) == 1
    distinct = draft_contract(contract, "폭90mm")
    assert [v.details["source"] for v in distinct.violations] == [
        "contract.intent_text",
        "intent_text",
    ]
    assert distinct.normalized_contract is None
    assert draft_contract(contract, "수치 유지").status == ContractStatus.NEEDS_CONFIRMATION
    with pytest.raises(ValueError, match="2000"):
        draft_contract(contract, "x" * 2001)


def test_stronger_contract_failures_are_not_masked_by_ambiguous_notes(sample_contract):
    sample_contract.intent_text = "약 50mm"
    sample_contract.dimensions = []
    assert draft_contract(sample_contract).status == ContractStatus.UNDER_CONSTRAINED
    sample_contract.contract_hash = "sha256:wrong"
    sample_contract.manufacturing_profile.confirmed_by_user = False
    failure = draft_contract(sample_contract)
    assert failure.status == ContractStatus.INFEASIBLE
    assert failure.violations[0].code == "DG_CONTRACT_HASH_MISMATCH"
    assert failure.violations[-1].details["numeric_mentions"] == ["50mm"]


@pytest.mark.parametrize(
    ("filename", "model", "validate", "generate", "verify", "run"),
    [
        (
            "design_contract.json",
            DesignContract,
            validate_contract,
            generate_only,
            verify_only,
            run_design,
        ),
        (
            "architecture_studio.json",
            ArchitecturalPlanContract,
            validate_architecture_contract,
            generate_architecture_only,
            verify_architecture_only,
            run_architecture_design,
        ),
        (
            "piping_utility.json",
            PipingPlanContract,
            validate_piping_contract,
            generate_piping_only,
            verify_piping_only,
            run_piping_design,
        ),
    ],
)
def test_embedded_note_blocks_preexisting_dxf_and_new_exports(
    filename, model, validate, generate, verify, run
):
    contract = model.model_validate_json((EXAMPLES / filename).read_bytes())
    generated = generate(contract)
    dxf = base64.b64decode(generated.dxf_base64)
    assert verify(contract, dxf).status == RunStatus.PASSED
    contract.intent_text = "폭 50mm 정도"
    validation = validate(contract)
    assert validation.status == ContractStatus.NEEDS_CONFIRMATION
    assert validation.contract_hash == generated.contract_hash
    with pytest.raises(ServiceFailure) as failure:
        generate(contract)
    assert failure.value.code == "DG_NEEDS_CONFIRMATION"
    verification = verify(contract, dxf)
    assert verification.status == RunStatus.FAILED
    assert verification.artifact_hash == compute_artifact_hash(dxf)
    assert not verification.measurements
    assert verification.violations[-1].code == "DG_NEEDS_CONFIRMATION"
    blocked = run(contract)
    assert blocked.status == RunStatus.FAILED
    assert blocked.bundle_base64 is None
    assert blocked.error.code == "DG_NEEDS_CONFIRMATION"


def test_frame_intent_blocks_screening_and_cad():
    source = StructuralFrameContract.model_validate_json(
        (EXAMPLES / "frame_pipe_rack.json").read_bytes()
    )
    assert validate_frame_contract(source).status == ContractStatus.READY
    source.intent_text = "load roughly 50 kN"
    assert validate_frame_contract(source).status == ContractStatus.NEEDS_CONFIRMATION
    result = run_frame_design(source)
    assert result.status == RunStatus.FAILED
    assert result.error.code == "DG_NEEDS_CONFIRMATION"
    cad = run_frame_cad_assurance(source)
    assert cad.status == RunStatus.FAILED
    assert cad.dxf_base64 is None
    assert cad.summary["dxf_written"] is False
