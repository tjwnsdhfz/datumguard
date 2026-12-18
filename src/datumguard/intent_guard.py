"""Conservative intent checks; never turn unconfirmed prose into CAD coordinates."""

from __future__ import annotations

import re
from typing import Protocol

from .models import ContractStatus, Evidence, Violation


class _Validation(Protocol):
    status: ContractStatus
    violations: list[Violation]
    evidence: list[Evidence]


class _IntentContract(Protocol):
    intent_text: str | None


class _Draft[Contract: _IntentContract](_Validation, Protocol):
    normalized_contract: Contract | None


def guard_draft_intent[Contract: _IntentContract](
    result: _Draft[Contract], embedded: str | None, separate: str | None
) -> None:
    """Keep outstanding draft instructions attached when a client forwards a contract."""
    if separate is None or separate == embedded:
        return
    before = len(result.violations)
    apply_intent_guard(result, separate, source="intent_text")
    if result.normalized_contract is None or not separate.strip():
        return
    if embedded and embedded.strip():
        # One field cannot represent two independent sources without changing citations.
        if len(result.violations) != before:
            result.normalized_contract = None
    else:
        # Validation supplies a normalized copy; the geometry and its hash stay unchanged.
        result.normalized_contract.intent_text = separate


# Do not use a word boundary before digits: Korean labels and Ø may touch the number.
# These are source citations only. Never parse, convert or round the user's lexemes.
_NUMBER = (
    r"(?:(?:\+/-|[+±−-])[ \t]*)?"
    r"(?:\d+(?:[ \t]+\d+)?[ \t]*[/⁄][ \t]*\d+"
    r"|\d*[¼½¾⅐-⅞]"
    r"|(?:(?:\d{1,3}(?:,\d{3})+|\d+)(?:\.\d+)?|\.\d+)(?:[eE][+−-]?\d+)?)"
    r"""(?:[ \t]*(?:(?:millimet(?:er|re)s?|inches|inch|in|feet|ft|mm|cm|µm|μm|um|m|deg|"""
    r"""kN|MPa|N)(?![a-z])|밀리미터|센티미터|미터|인치|피트|["'′″°%]))?"""
)
_AMBIGUITY = (
    r"대략|대충|적당|적절|알아서|정도|쯤|근처|가운데|약간|(?<![가-힣])약(?![가-힣])"
    r"|충분|비슷|대칭|균등|균일|같은\s*간격"
    r"|(?<![a-z])(?:about|roughly|approx(?:imately)?|around|suitable|enough|"
    r"somewhere|centered[- ]?ish|evenly\s+spaced|symmetric(?:al)?)(?![a-z])"
)
# Cite common written Korean quantities only when a unit is present. A free-standing
# syllable such as "이" may be a particle, not a design parameter.
_WRITTEN = (
    r"(?<![가-힣])(?:[영공일이삼사오육칠팔구십백천만]{1,16}(?:점[영공일이삼사오육칠팔구]{1,12})?"
    r"|한|두|세|네|다섯|여섯|일곱|여덟|아홉|열)[ \t]*(?:밀리미터|센티미터|미터|인치|피트|mm|cm|개)"
)
_MENTION = re.compile(
    rf"(?P<number>{_NUMBER}|{_WRITTEN})|(?P<ambiguity>{_AMBIGUITY})", re.IGNORECASE
)


def apply_intent_guard(
    result: _Validation, text: str | None, *, source: str = "contract.intent_text"
) -> None:
    """Append findings in-place without changing geometry, hash or a stronger failure."""
    if text is None:
        return
    if len(text) > 2000:
        raise ValueError("intent_text exceeds 2000 characters")
    if not text.strip():
        return
    # Offsets are half-open Unicode code-point indices into the *untrimmed* input.
    spans = [
        {"start": match.start(), "end": match.end(), "kind": match.lastgroup, "text": match[0]}
        for match in _MENTION.finditer(text)
    ]
    result.evidence.append(
        Evidence(
            type="intent_boundary",
            source="requirements_compiler_guard",
            locator=source,
            details={"geometry_modified": False, "text_present": True, "matches": len(spans)},
        )
    )
    if not spans:
        return
    if result.status == ContractStatus.READY:
        result.status = ContractStatus.NEEDS_CONFIRMATION
    result.violations.append(
        Violation(
            code="DG_NEEDS_CONFIRMATION",
            message="자연어 조건을 폼에 확정하고 해당 메모를 지운 뒤 다시 검증하세요.",
            details={
                "source": source,
                "numeric_mentions": [item["text"] for item in spans if item["kind"] == "number"],
                "ambiguous_tokens": [item["text"] for item in spans if item["kind"] == "ambiguity"],
                "spans": spans,
                "action": "Confirm values in structured form, then remove the unresolved note.",
            },
        )
    )
