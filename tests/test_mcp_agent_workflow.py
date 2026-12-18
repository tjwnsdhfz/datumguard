"""Exercise the real client boundary, not just Python calls into the tool functions."""

import asyncio
import hashlib
import json
import sys
from pathlib import Path
from typing import Any
from zipfile import ZipFile

import pytest
from mcp import ClientSession, StdioServerParameters
from mcp.client.stdio import stdio_client
from pydantic import AnyUrl

from datumguard import mcp_server as server

ROOT = Path(__file__).resolve().parents[1]
DRAWINGS = ("design_contract", "architecture_studio", "piping_utility")


def fixture(name: str) -> dict[str, Any]:
    return json.loads((ROOT / "fixtures" / "examples" / f"{name}.json").read_text(encoding="utf8"))


async def exercise_client(root: Path) -> None:
    params = StdioServerParameters(
        command=sys.executable,
        args=["-B", "-m", "datumguard.mcp_server"],
        env={"DATUMGUARD_MCP_TRANSPORT": "stdio", "PYTHONPATH": str(ROOT / "src")},
    )
    async with (
        asyncio.timeout(60),
        stdio_client(params) as (read, write),
        ClientSession(read, write) as client,
    ):
        await client.initialize()
        tools = {t.name: t for t in (await client.list_tools()).tools}
        assert len(tools) == 19
        assert all(
            t.annotations and t.annotations.readOnlyHint == (k != "export_bundle")
            for k, t in tools.items()
        )
        assert tools["export_bundle"].annotations.destructiveHint
        assert "verify_in_memory" in tools["drawing_generate"].inputSchema["properties"]
        resources = (await client.list_resources()).resources
        assert len(resources) == 5
        for r in resources:
            response = await client.read_resource(AnyUrl(str(r.uri)))
            assert json.loads(response.contents[0].text)["title"] == r.name

        async def call(name: str, **arguments: Any) -> dict[str, Any]:
            result = await client.call_tool(name, arguments)
            assert not result.isError, str(result.content)[:350]
            assert result.structuredContent is not None
            return result.structuredContent

        for name in DRAWINGS:
            contract = fixture(name)
            checked = await call("drawing_generate", contract=contract, verify_in_memory=True)
            assert checked["status"] == "passed" and checked["measurements"]
            assert "_base64" not in json.dumps(checked)
            assert not root.exists()
            args = dict(
                contract=contract,
                workspace=str(root),
                expected_contract_hash=checked["contract_hash"],
                expected_artifact_hash=checked["artifact_hash"],
            )
            result = await call("export_bundle", **args)
            assert result["status"] == "passed" and not result["bundle_base64"]
            path = Path(result["bundle_path"])
            assert path.is_relative_to(root)
            with ZipFile(path) as z:
                [drawing] = [n for n in z.namelist() if n.endswith(".dxf")]
                assert (
                    "sha256:" + hashlib.sha256(z.read(drawing)).hexdigest()
                    == checked["artifact_hash"]
                )
            root = root.with_name(f"next-{name}")


def test_agent_can_discover_review_and_export_over_stdio(tmp_path: Path) -> None:
    asyncio.run(exercise_client(tmp_path / "output"))


@pytest.mark.parametrize("name", DRAWINGS + ("frame_pipe_rack",))
def test_separate_notes_survive_forwarding(name: str) -> None:
    contract = fixture(name)
    contract.pop("intent_text", None)
    text = "  📏 두께 3/8in 정도"
    draft = server.design_contract_draft(contract, text)
    assert draft["status"] == "needs_confirmation"
    span = draft["violations"][0]["details"]["spans"][0]
    assert text[span["start"] : span["end"]] == "3/8in"
    normalized = draft["normalized_contract"]
    assert normalized["intent_text"] == text
    assert server.design_contract_validate(normalized)["status"] == "needs_confirmation"
    assert "intent_text" not in contract


@pytest.mark.parametrize(
    "missing", ["units", "datum", "datum.origin", "dimensions.0.tolerance_upper"]
)
def test_missing_inputs_cannot_be_defaulted_or_exported(tmp_path: Path, missing: str) -> None:
    contract = fixture("design_contract")
    target = contract
    *parts, key = missing.split(".")
    for part in parts:
        target = target[int(part) if part.isdigit() else part]
    del target[key]
    for result in (
        server.design_contract_draft(contract),
        server.drawing_generate(contract),
        server.export_bundle(contract, str(tmp_path)),
    ):
        assert result["status"] == "needs_confirmation"
        assert missing in result["error"]["details"]["fields"]
        assert not result.get("normalized_contract")
    assert not list(tmp_path.iterdir())


def test_invalid_contract_does_not_echo_values() -> None:
    contract = fixture("design_contract")
    contract["units"] = "private-project-label"
    result = server.drawing_generate(contract, verify_in_memory=True)
    assert result["error"]["code"] == "DG_INPUT_INVALID"
    assert "private-project-label" not in json.dumps(result)


def test_solid_requires_explicit_tolerance_and_current_hash() -> None:
    contract = fixture("solid_mounting_plate")
    contract["contract_hash"] = "sha256:" + "0" * 64
    blocked = server.solid_generate_verify(contract)
    assert blocked["violations"][0]["code"] == "DG_CONTRACT_HASH_MISMATCH"
    assert not blocked["bundle_base64"] and not blocked["step_base64"]
    del contract["tolerance_mm"]
    assert server.solid_generate_verify(contract)["status"] == "needs_confirmation"


def test_frame_tools_do_not_infer_units() -> None:
    contract = fixture("frame_pipe_rack")
    del contract["units"]
    for tool in (
        server.frame_analyze,
        server.frame_dxf_generate_verify,
        server.frame_repair_propose,
        server.frame_surrogate_predict,
    ):
        assert tool(contract)["status"] == "needs_confirmation"


@pytest.mark.parametrize("name", DRAWINGS)
def test_underconstrained_and_written_quantity(name: str) -> None:
    contract = fixture(name)
    result = server.design_contract_draft(contract, "지름 삼십밀리미터")
    assert result["status"] == "needs_confirmation"
    assert result["violations"][0]["details"]["numeric_mentions"] == ["삼십밀리미터"]
    contract["dimensions"] = []
    assert server.drawing_generate(contract, True)["status"] == "under_constrained"


def test_export_requires_both_reviewed_hashes_or_neither(tmp_path: Path) -> None:
    contract = fixture("design_contract")
    review = server.drawing_generate(contract, True)
    ch, ah = review["contract_hash"], review["artifact_hash"]
    assert review["status"] == "passed"
    for kwargs in ({"expected_contract_hash": ch}, {"expected_artifact_hash": ah}):
        assert (
            server.export_bundle(contract, str(tmp_path), **kwargs)["status"]
            == "needs_confirmation"
        )
    for field in ("artifact_hash", "contract_hash"):
        if field == "contract_hash":
            contract["metadata"]["revision"] = "review-changed"
        result = server.export_bundle(
            contract,
            str(tmp_path),
            expected_contract_hash=ch,
            expected_artifact_hash="sha256:" + "0" * 64 if field == "artifact_hash" else ah,
        )
        assert result["error"]["code"] == "DG_REVIEW_MISMATCH"
        assert field in result["error"]["details"]["fields"]
        assert result["bundle_base64"] is result["bundle_path"] is None
    assert not list(tmp_path.iterdir())
