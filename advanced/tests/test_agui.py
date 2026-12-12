"""AG-UI stream tests: the real ``solve_case`` on a fake evidence source (no server needed)."""

from __future__ import annotations

import asyncio
import copy
import json
import secrets
from contextlib import asynccontextmanager
from pathlib import Path
from typing import Any

import pytest
from ag_ui.core import RunAgentInput
from agui.runner import AguiRunner

from student_agent.contracts import Contracts
from student_agent.resilience import ResilientGateway, RetryPolicy
from student_agent.workflow import solve_case

ROOT = Path(__file__).resolve().parents[2]
CASE_ID = "AGUI_TEST_001"
ORDER = "o_test_0001"
CASE = {
    "case_id": CASE_ID,
    "channel": "chat",
    "received_at": "2018-01-25T10:00:00Z",
    "customer_id": "c1",
    "referenced_order_ids": [ORDER],
    "customer_message": f"Order {ORDER} arrived 5 days late. I want compensation.",
}
WORLD: dict[str, tuple[str, Any]] = {
    "get_order": (
        "order",
        {
            "order_id": ORDER,
            "customer_id": "c1",
            "order_status": "delivered",
            "order_purchase_timestamp": "2018-01-01 09:00:00",
            "order_approved_at": "2018-01-01 09:10:00",
            "order_delivered_carrier_date": "2018-01-05 10:00:00",
            "order_delivered_customer_date": "2018-01-20 10:00:00",
            "order_estimated_delivery_date": "2018-01-15 00:00:00",
        },
    ),
    "get_order_items": (
        "item",
        {
            "order_id": ORDER,
            "found": True,
            "items": [
                {
                    "item_id": f"{ORDER}#1",
                    "order_item_id": 1,
                    "product_id": "p1",
                    "seller_id": "s1",
                    "shipping_limit_date": "2018-01-03 10:00:00",
                    "price": 100.0,
                    "freight_value": 20.0,
                }
            ],
        },
    ),
    "get_payments": (
        "payment",
        {
            "order_id": ORDER,
            "found": True,
            "payments": [
                {
                    "payment_reference": "pay_1",
                    "authorization_id": "auth_1",
                    "payment_sequential": 1,
                    "payment_type": "credit_card",
                    "payment_installments": 1,
                    "payment_value": 120.0,
                    "status": "captured",
                    "captured_at": "2018-01-01 09:10:00",
                }
            ],
        },
    ),
    "get_shipment": (
        "shipment",
        {
            "shipment_id": "shp_1",
            "order_id": ORDER,
            "carrier_id": "carrier_x",
            "carrier_name": "X",
            "handed_to_carrier_at": "2018-01-05 10:00:00",
            "shipping_limit_date": "2018-01-03 10:00:00",
            "estimated_delivery_date": "2018-01-15 00:00:00",
            "delivered_at": "2018-01-20 10:00:00",
            "status": "delivered",
            "tracking": [],
        },
    ),
    "get_refunds": ("refund", {"order_id": ORDER, "found": True, "refunds": []}),
}
POLICIES = {
    "late_delivery": {"compensation": "Refund the total freight_value of the order."},
    "data_sources": {"delivery_date": "shipment is authoritative"},
}
REQUIRED = {"case_received", "task_assigned", "handoff", "verification_completed", "case_finalized"}


class FakeEvidence:
    """Evidence source with the server's envelope; ``faults[tool]`` 503s before answering."""

    def __init__(self, faults: dict[str, int] | None = None) -> None:
        self.faults = dict(faults or {})

    async def list_tools(self) -> list[str]:
        return sorted([*WORLD, "get_policy"])

    async def call(self, tool_name: str, *, case_id: str, **arguments: str) -> dict[str, Any]:
        if self.faults.get(tool_name, 0) > 0:
            self.faults[tool_name] -= 1
            raise RuntimeError(f"MCP tool {tool_name} failed: 503 service unavailable, try again")
        if tool_name == "get_policy":
            domain, data = "policy", {"topic": arguments["topic"], **POLICIES[arguments["topic"]]}
        else:
            domain, data = WORLD[tool_name]
        return {
            "schema_version": "day24-mcp-evidence-v1",
            "evidence_ref": "ev_FAKE_" + secrets.token_urlsafe(18),
            "result_hash": "sha256:" + "0" * 64,
            "domain": domain,
            "data": copy.deepcopy(data),
        }


async def _no_sleep(_: float) -> None:
    return None


def make_runner(
    tmp_path: Path, *, solver: Any = solve_case, faults: dict[str, int] | None = None
) -> AguiRunner:
    @asynccontextmanager
    async def open_gateway() -> Any:
        yield ResilientGateway(FakeEvidence(faults), RetryPolicy(base_delay=0.0), sleep=_no_sleep)

    def load_case(case_id: str) -> dict[str, Any]:
        assert case_id == CASE_ID
        return CASE

    return AguiRunner(
        load_case=load_case,
        open_gateway=open_gateway,
        solver=solver,
        contracts=Contracts(ROOT / "contracts" / "schemas"),
        trace_path=tmp_path / "agui-trace.jsonl",
    )


def run_input(thread: str, props: dict[str, Any], question: str | None = None) -> RunAgentInput:
    messages = [{"id": "u1", "role": "user", "content": question}] if question else []
    return RunAgentInput.model_validate(
        {
            "threadId": thread,
            "runId": "run_" + secrets.token_hex(4),
            "state": {},
            "messages": messages,
            "tools": [],
            "context": [],
            "forwardedProps": props,
        }
    )


def collect(runner: AguiRunner, run: RunAgentInput) -> list[dict[str, Any]]:
    async def go() -> list[dict[str, Any]]:
        return [
            json.loads(e.model_dump_json(by_alias=True, exclude_none=True))
            async for e in runner.stream(run)
        ]

    return asyncio.run(go())


def assert_ordering(events: list[dict[str, Any]]) -> None:
    types = [e["type"] for e in events]
    assert types[0] == "RUN_STARTED"
    assert types[-1] in ("RUN_FINISHED", "RUN_ERROR")
    assert sum(t in ("RUN_FINISHED", "RUN_ERROR") for t in types) == 1
    messages: dict[str, list[str]] = {}
    tool_calls: dict[str, list[str]] = {}
    open_steps: list[str] = []
    for e in events:
        if e["type"].startswith("TEXT_MESSAGE_"):
            messages.setdefault(e["messageId"], []).append(e["type"])
        if e["type"].startswith("TOOL_CALL_"):
            tool_calls.setdefault(e["toolCallId"], []).append(e["type"])
        if e["type"] == "STEP_STARTED":
            open_steps.append(e["stepName"])
        if e["type"] == "STEP_FINISHED":
            assert e["stepName"] in open_steps, f"STEP_FINISHED without start: {e['stepName']}"
            open_steps.remove(e["stepName"])
    for seq in messages.values():
        assert seq[0] == "TEXT_MESSAGE_START" and seq[-1] == "TEXT_MESSAGE_END"
        assert set(seq[1:-1]) == {"TEXT_MESSAGE_CONTENT"} and len(seq) >= 3
    for seq in tool_calls.values():
        assert seq == ["TOOL_CALL_START", "TOOL_CALL_ARGS", "TOOL_CALL_END", "TOOL_CALL_RESULT"]
    if types[-1] == "RUN_FINISHED":
        assert open_steps == []


def apply_patch(doc: Any, ops: list[dict[str, Any]]) -> Any:
    for op in ops:
        *parents, last = op["path"].split("/")[1:]
        target = doc
        for key in parents:
            target = target[int(key)] if isinstance(target, list) else target[key]
        if isinstance(target, list):
            index = len(target) if last == "-" else int(last)
            if op["op"] == "add":
                target.insert(index, op["value"])
            else:
                target[index] = op["value"]
        else:
            target[last] = op["value"]
    return doc


def test_investigation_stream_follows_ordering_rules(tmp_path: Path) -> None:
    events = collect(make_runner(tmp_path), run_input("t1", {"case_id": CASE_ID}))
    assert_ordering(events)
    types = [e["type"] for e in events]
    assert types[-1] == "RUN_FINISHED"
    assert types[1] == "STATE_SNAPSHOT"
    started = [e["stepName"] for e in events if e["type"] == "STEP_STARTED"]
    assert {
        "order-agent",
        "payment-agent",
        "shipment-agent",
        "refund-agent",
        "policy-agent",
        "verifier",
    } <= set(started)
    results = [json.loads(e["content"]) for e in events if e["type"] == "TOOL_CALL_RESULT"]
    assert results and all(r["evidence_ref"].startswith("ev_FAKE_") for r in results)
    assert all("items" not in r and "price" not in json.dumps(r) for r in results)


def test_snapshot_plus_deltas_rebuild_final_state(tmp_path: Path) -> None:
    events = collect(make_runner(tmp_path), run_input("t1", {"case_id": CASE_ID}))
    state: Any = None
    for e in events:
        if e["type"] == "STATE_SNAPSHOT":
            state = copy.deepcopy(e["snapshot"])
        elif e["type"] == "STATE_DELTA":
            apply_patch(state, e["delta"])
    assert state["status"] == "done"
    assert state["output"]["case_id"] == CASE_ID
    assert state["output"]["assessment"]["primary_issue"] == "late_delivery_seller"
    assert state["output"]["financial_resolution"]["recommended_refund_brl"] == 20.0
    assert {item["event_type"] for item in state["timeline"]} >= REQUIRED
    assert len(state["tool_calls"]) == sum(e["type"] == "TOOL_CALL_START" for e in events)
    written = [
        json.loads(line)
        for line in (tmp_path / "agui-trace.jsonl").read_text(encoding="utf-8").splitlines()
    ]
    assert {e["event_type"] for e in written} >= REQUIRED


def test_follow_up_question_is_answered_from_the_thread_output(tmp_path: Path) -> None:
    runner = make_runner(tmp_path)
    collect(runner, run_input("thread-A", {"case_id": CASE_ID}))
    events = collect(runner, run_input("thread-A", {}, "Hoàn bao nhiêu và ai chịu trách nhiệm?"))
    assert_ordering(events)
    answer = "".join(e["delta"] for e in events if e["type"] == "TEXT_MESSAGE_CONTENT")
    assert "20.0 BRL" in answer and "seller (s1)" in answer
    other = collect(runner, run_input("thread-B", {}, "Hoàn bao nhiêu?"))
    assert "Chưa có kết quả" in "".join(e.get("delta", "") for e in other)


def test_solver_error_ends_with_run_error(tmp_path: Path) -> None:
    async def broken(case: Any, gateway: Any, trace: Any) -> Any:
        await gateway.try_call("get_order", case_id=case["case_id"], order_id=ORDER)
        raise NotImplementedError("Implement the L3A multi-agent workflow in solve_case()")

    events = collect(make_runner(tmp_path, solver=broken), run_input("t1", {"case_id": CASE_ID}))
    assert_ordering(events)
    assert events[-1]["type"] == "RUN_ERROR"
    assert "NotImplementedError" in events[-1]["message"]
    assert not any(e["type"] == "RUN_FINISHED" for e in events)


@pytest.mark.parametrize("bad", ["../etc", "x"])
def test_invalid_case_id_is_a_run_error(tmp_path: Path, bad: str) -> None:
    events = collect(make_runner(tmp_path), run_input("t1", {"case_id": bad}))
    assert [e["type"] for e in events] == ["RUN_STARTED", "RUN_ERROR"]


def test_retried_tool_call_is_visible_and_run_completes(tmp_path: Path) -> None:
    runner = make_runner(tmp_path, faults={"get_shipment": 2})
    events = collect(runner, run_input("t1", {"case_id": CASE_ID}))
    assert_ordering(events)
    assert events[-1]["type"] == "RUN_FINISHED"
    results = {
        json.loads(e["content"])["tool"]: json.loads(e["content"])
        for e in events
        if e["type"] == "TOOL_CALL_RESULT"
    }
    assert results["get_shipment"]["retries"] == 2 and results["get_shipment"]["ok"]
    assert results["get_order"]["retries"] == 0
