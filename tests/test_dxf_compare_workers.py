"""Compare paired DXF inspection against the split worker protocol."""

import base64
import io
from typing import Any

import pytest
from ezdxf.filemanagement import new

from datumguard import artifact_service as service
from datumguard.cad_subprocess import CadWorkerFailure, run_parser_worker


@pytest.mark.parametrize("proxy", [False, True])
def test_small_pair_matches_split_workers(monkeypatch: pytest.MonkeyPatch, proxy: bool) -> None:
    doc = new("R2013", units=4)
    doc.modelspace().add_line((0, 0), (125, 20))
    stream = io.StringIO()
    doc.write(stream)
    before = stream.getvalue().encode("ascii")
    after = before.replace(b"125.0\n", b"120.0\n")
    assert before != after
    if proxy:
        section = b"  2\nOBJECTS\n"
        node = b"  0\nACDB_DYNAMICBLOCKPROXYNODE\n  5\nBBBA\n330\nCCCA\n100\nAcDbEvalExpr\n"
        before = before.replace(section, section + node)
    calls: list[str] = []

    def record(payload: dict[str, Any]) -> dict[str, Any]:
        calls.append(payload["operation"])
        return run_parser_worker(payload)

    monkeypatch.setattr(service, "run_parser_worker", record)
    paired = service.compare_artifacts("old.dxf", before, "new.dxf", after)
    assert calls == ["dxf_pair"]
    assert paired.comparison["geometry"]["removed_entity_count"] == 1
    assert ("object_changes" in paired.comparison) == proxy
    calls.clear()
    monkeypatch.setattr(service, "MAX_PAIRED_DXF_BYTES", 1)
    split = service.compare_artifacts("old.dxf", before, "new.dxf", after)
    assert calls == ["audit_dxf", "audit_dxf", "dxf_fingerprints", "dxf_fingerprints"] + (
        ["dxf_objects"] if proxy else []
    )
    # Independent audit messages may contain process-specific ezdxf reprs.
    # Compare all revision evidence and both audit outcomes.
    exclude = {"baseline", "candidate"}
    assert paired.model_dump(exclude=exclude) == split.model_dump(exclude=exclude)
    assert paired.baseline.status == split.baseline.status
    assert paired.candidate.status == split.candidate.status


@pytest.mark.parametrize("large_key", ["content_base64", "after_base64"])
def test_pair_worker_caps_each_input(large_key: str) -> None:
    payload = {
        "filename": "a.dxf",
        "after_filename": "b.dxf",
        "operation": "dxf_pair",
        "content_base64": "",
        "after_base64": "",
    }
    payload[large_key] = base64.b64encode(b" " * (service.MAX_PAIRED_DXF_BYTES + 1)).decode()
    with pytest.raises(CadWorkerFailure) as exc:
        run_parser_worker(payload)
    assert exc.value.details["failure"] == "worker_exit"


def test_pair_timeout_is_not_retried(monkeypatch: pytest.MonkeyPatch) -> None:
    calls = []

    def timeout(payload: dict[str, Any]) -> dict[str, Any]:
        calls.append(payload["operation"])
        raise CadWorkerFailure("private details", {"failure": "timeout"})

    monkeypatch.setattr(service, "run_parser_worker", timeout)
    result = service.compare_artifacts("a.dxf", b"a", "b.dxf", b"b")
    assert calls == ["dxf_pair"]
    assert not result.comparison_complete
    assert "geometry" not in result.comparison
    assert "private details" not in result.model_dump_json()
    for side in (result.baseline, result.candidate):
        assert side.issues[0].code == "DG_ARTIFACT_PARSER_TIMEOUT"


def test_pair_keeps_valid_audit_if_other_input_is_broken() -> None:
    doc = new("R2013", units=4)
    doc.modelspace().add_line((0, 0), (125, 20))
    stream = io.StringIO()
    doc.write(stream)
    result = service.compare_artifacts(
        "bad.dxf", b"not a DXF", "ok.dxf", stream.getvalue().encode("ascii")
    )
    assert not result.comparison_complete
    assert result.baseline.status == "failed_verification"
    assert result.candidate.status == "audited"
    assert "geometry" not in result.comparison
