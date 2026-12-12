"""In-process tests of the case-review MCP Apps server (``mcp.Client(server)``)."""

from __future__ import annotations

import asyncio
import json
from pathlib import Path
from typing import Any

import pytest
from case_review.server import UI_URI, build_server
from mcp import Client

LINKED = "ev_TEST_linked_ref_00000000000001"
UNLINKED = "ev_TEST_unlinked_ref_000000000002"


def _output(case_id: str, refs: list[str]) -> dict[str, Any]:
    return {
        "schema_version": "day24-l3a-output-v2",
        "case_id": case_id,
        "assessment": {
            "primary_issue": "duplicate_charge",
            "case_status": "action_required",
            "confidence": 0.92,
        },
        "affected_entities": {
            "order_ids": ["o1"],
            "item_ids": [],
            "seller_ids": [],
            "payment_references": ["pay_1", "pay_2"],
            "shipment_ids": [],
        },
        "root_cause_analysis": {
            "ranked_causes": [{"cause_code": "DUPLICATE_CAPTURE", "rank": 1}],
            "responsible_parties": [{"party_type": "payment_provider", "party_id": None}],
        },
        "evidence_refs": refs,
        "data_conflicts": [],
        "financial_resolution": {
            "currency": "BRL",
            "recommended_refund_brl": 10.5,
            "refund_lines": [{"reason_code": "DUP", "amount_brl": 10.5, "entity_id": "pay_2"}],
        },
        "resolution_actions": ["REFUND_DUPLICATE_CAPTURE"],
    }


@pytest.fixture()
def root(tmp_path: Path) -> Path:
    (tmp_path / "outputs").mkdir()
    (tmp_path / "traces").mkdir()
    for case_id in ("CASE_001", "CASE_002"):
        (tmp_path / "outputs" / f"{case_id}.json").write_text(
            json.dumps(_output(case_id, [LINKED, UNLINKED])), encoding="utf-8"
        )
    events = [
        {
            "case_id": "CASE_001",
            "event_type": "case_received",
            "actor": "coordinator",
            "occurred_at": "2026-12-10T05:00:00Z",
        },
        {
            "case_id": "CASE_001",
            "event_type": "task_assigned",
            "actor": "coordinator",
            "target": "payment-agent",
            "decision_code": "CHECK_PAYMENTS",
            "occurred_at": "2026-12-10T05:00:01Z",
        },
        {
            "case_id": "CASE_001",
            "event_type": "tool_result_consumed",
            "actor": "payment-agent",
            "tool_name": "get_payments",
            "evidence_refs": [LINKED],
            "occurred_at": "2026-12-10T05:00:02Z",
        },
        {
            "case_id": "CASE_002",
            "event_type": "case_received",
            "actor": "coordinator",
            "occurred_at": "2026-12-10T05:00:03Z",
        },
    ]
    (tmp_path / "traces" / "trace.jsonl").write_text(
        "\n".join(json.dumps(e) for e in events) + "\n", encoding="utf-8"
    )
    (tmp_path / "secrets.json").write_text('{"token": "do-not-read"}', encoding="utf-8")
    return tmp_path


def run(coro: Any) -> Any:
    return asyncio.run(coro)


def _ui_meta(tool: Any) -> dict[str, Any]:
    meta = getattr(tool, "meta", None) or tool.model_dump(by_alias=True).get("_meta") or {}
    return meta.get("ui", {})


def test_tools_declare_ui_resource_and_app_visibility(root: Path) -> None:
    async def scenario() -> dict[str, Any]:
        async with Client(build_server(root)) as client:
            return {t.name: t for t in (await client.list_tools()).tools}

    tools = run(scenario())
    assert {"review_case", "flag_case", "list_cases", "list_flagged"} <= set(tools)
    assert _ui_meta(tools["review_case"])["resourceUri"] == UI_URI
    assert _ui_meta(tools["flag_case"])["visibility"] == ["app"]
    assert _ui_meta(tools["flag_case"])["resourceUri"] == UI_URI


def test_ui_resource_is_html_with_app_mime_type(root: Path) -> None:
    async def scenario() -> Any:
        async with Client(build_server(root)) as client:
            return await client.read_resource(UI_URI)

    contents = run(scenario()).contents[0]
    assert contents.mime_type == "text/html;profile=mcp-app"
    assert contents.text.lstrip().lower().startswith("<!doctype html>")
    assert "innerHTML" not in contents.text
    assert "event.source !== window.parent" in contents.text


def test_review_case_links_refs_to_consuming_agents(root: Path) -> None:
    async def scenario() -> Any:
        async with Client(build_server(root)) as client:
            return await client.call_tool("review_case", {"case_id": "CASE_001"})

    result = run(scenario())
    assert not result.is_error
    data = result.structured_content
    by_ref = {e["evidence_ref"]: e for e in data["evidence"]}
    assert by_ref[LINKED]["consumed_by"] == ["payment-agent"]
    assert by_ref[UNLINKED]["linked"] is False
    assert data["unlinked_refs"] == [UNLINKED]
    assert [t["event_type"] for t in data["timeline"]] == [
        "case_received",
        "task_assigned",
        "tool_result_consumed",
    ]
    assert "not linked to any tool_result_consumed: 1" in result.content[0].text


@pytest.mark.parametrize("bad", ["../secrets", "..\\secrets", "case_001", "A", "CASE_001/../x"])
def test_path_traversal_case_id_is_refused(root: Path, bad: str) -> None:
    async def scenario() -> Any:
        async with Client(build_server(root)) as client:
            return await client.call_tool("review_case", {"case_id": bad})

    result = run(scenario())
    assert result.is_error
    assert "do-not-read" not in json.dumps(result.model_dump(mode="json"))


def test_flag_case_is_idempotent_and_listed(root: Path) -> None:
    async def scenario() -> tuple[Any, Any, Any, Any]:
        async with Client(build_server(root)) as client:
            first = await client.call_tool(
                "flag_case", {"case_id": "CASE_001", "reason_code": "WRONG_REFUND_AMOUNT"}
            )
            second = await client.call_tool(
                "flag_case", {"case_id": "CASE_001", "reason_code": "WRONG_REFUND_AMOUNT"}
            )
            bad = await client.call_tool(
                "flag_case", {"case_id": "CASE_001", "reason_code": "bad code"}
            )
            flagged = await client.call_tool("list_flagged", {})
            return first, second, bad, flagged

    first, second, bad, flagged = run(scenario())
    assert first.structured_content["created"] is True
    assert second.structured_content["created"] is False
    assert bad.is_error
    lines = (root / "review" / "flags.jsonl").read_text(encoding="utf-8").splitlines()
    assert len(lines) == 1
    assert flagged.structured_content["flags"][0]["case_id"] == "CASE_001"


def test_list_cases_and_outputs_are_not_modified(root: Path) -> None:
    before = (root / "outputs" / "CASE_001.json").read_bytes()

    async def scenario() -> Any:
        async with Client(build_server(root)) as client:
            await client.call_tool(
                "flag_case", {"case_id": "CASE_001", "reason_code": "NEEDS_HUMAN_APPROVAL"}
            )
            return await client.call_tool("list_cases", {})

    cases = run(scenario()).structured_content["cases"]
    assert [c["case_id"] for c in cases] == ["CASE_001", "CASE_002"]
    assert (root / "outputs" / "CASE_001.json").read_bytes() == before
