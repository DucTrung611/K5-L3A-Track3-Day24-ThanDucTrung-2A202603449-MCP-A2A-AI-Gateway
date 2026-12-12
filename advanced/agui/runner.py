"""AG-UI run loop: investigate one case with ``solve_case``, or chat about the last result.

``AguiRunner.stream(RunAgentInput)`` yields AG-UI events:

- investigate (``forwardedProps.case_id`` set): ``RUN_STARTED`` → ``STATE_SNAPSHOT`` →
  (``STEP_*`` / ``TOOL_CALL_*`` / ``STATE_DELTA``)* → ``STATE_DELTA`` (output, status) →
  ``TEXT_MESSAGE_*`` summary → ``RUN_FINISHED``;
- chat (no ``case_id``): ``RUN_STARTED`` → ``TEXT_MESSAGE_*`` answer → ``RUN_FINISHED``.

Any error becomes a final ``RUN_ERROR``; nothing is sent after it.
"""

from __future__ import annotations

import asyncio
import re
from collections.abc import AsyncIterator, Awaitable, Callable
from contextlib import AbstractAsyncContextManager
from pathlib import Path
from typing import Any

from ag_ui.core import (
    BaseEvent,
    RunAgentInput,
    RunErrorEvent,
    RunFinishedEvent,
    RunStartedEvent,
    StateDeltaEvent,
    StateSnapshotEvent,
    TextMessageContentEvent,
    TextMessageEndEvent,
    TextMessageStartEvent,
)

from student_agent.cases import CASE_ID_PATTERN
from student_agent.contracts import Contracts
from student_agent.trace import TraceWriter

from .observing import ObservingGateway, ObservingTrace, new_id

Solver = Callable[[dict[str, Any], Any, Any], Awaitable[dict[str, Any]]]
_DONE = object()


def text_message(text: str) -> list[BaseEvent]:
    """One assistant message, streamed in small chunks like a model would."""
    message_id = new_id("msg")
    chunks = [text[i : i + 80] for i in range(0, len(text), 80)] or [" "]
    return [
        TextMessageStartEvent(message_id=message_id, role="assistant"),
        *(TextMessageContentEvent(message_id=message_id, delta=c) for c in chunks),
        TextMessageEndEvent(message_id=message_id),
    ]


def summarize(output: dict[str, Any]) -> str:
    a = output["assessment"]
    refund = output["financial_resolution"]["recommended_refund_brl"]
    return (
        f"Case {output['case_id']}: {a['primary_issue']} ({a['case_status']}, "
        f"confidence {a['confidence']}). Hoàn {refund} BRL. "
        f"{len(output['evidence_refs'])} evidence ref được trích dẫn."
    )


def answer_from_output(output: dict[str, Any] | None, question: str) -> str:
    """Rule-based answer that uses only the finished output of this thread."""
    if output is None:
        return (
            "Chưa có kết quả điều tra trong cuộc hội thoại này: hãy chạy điều tra một case trước."
        )
    q = question.lower()
    a = output["assessment"]
    finance = output["financial_resolution"]
    parts: list[str] = []
    if re.search(r"hoàn|bao nhiêu|refund|tiền|amount|how much", q):
        lines = (
            "; ".join(
                f"{line['reason_code']} {line['amount_brl']} BRL ({line['entity_id']})"
                for line in finance["refund_lines"]
            )
            or "không có dòng hoàn nào"
        )
        parts.append(
            f"Số tiền hoàn đề xuất: {finance['recommended_refund_brl']} BRL. Chi tiết: {lines}."
        )
    if re.search(r"\bai\b|chịu trách nhiệm|trách nhiệm|responsib|who|lỗi", q):
        parties = ", ".join(
            p["party_type"] + (f" ({p['party_id']})" if p["party_id"] else "")
            for p in output["root_cause_analysis"]["responsible_parties"]
        )
        parts.append(f"Bên chịu trách nhiệm: {parties or 'không bên nào (không có lỗi)'}.")
    if re.search(r"bằng chứng|chứng cứ|evidence|\bref", q):
        refs = ", ".join(output["evidence_refs"]) or "không có"
        parts.append(f"Evidence đã trích dẫn ({len(output['evidence_refs'])}): {refs}.")
    if re.search(r"xung đột|conflict|nguồn", q):
        conflicts = (
            "; ".join(
                f"{c['field']}: {' vs '.join(c['sources'])} → {c['selected_source']}"
                for c in output["data_conflicts"]
            )
            or "không có"
        )
        parts.append(f"Xung đột dữ liệu: {conflicts}.")
    if re.search(r"vấn đề|kết luận|issue|status|trạng thái|confidence|tin cậy", q) or not parts:
        parts.append(
            f"Kết luận: {a['primary_issue']}, trạng thái {a['case_status']}, "
            f"confidence {a['confidence']}; hành động: "
            f"{', '.join(output['resolution_actions']) or 'không có'}."
        )
    return " ".join(parts)


class AguiRunner:
    def __init__(
        self,
        *,
        load_case: Callable[[str], dict[str, Any]],
        open_gateway: Callable[[], AbstractAsyncContextManager[Any]],
        solver: Solver,
        contracts: Contracts,
        trace_path: Path,
    ) -> None:
        self.load_case = load_case
        self.open_gateway = open_gateway
        self.solver = solver
        self.contracts = contracts
        self.trace_path = trace_path
        self.threads: dict[str, dict[str, Any]] = {}  # threadId -> last output of that thread

    async def stream(self, run: RunAgentInput) -> AsyncIterator[BaseEvent]:
        yield RunStartedEvent(thread_id=run.thread_id, run_id=run.run_id)
        props = run.forwarded_props if isinstance(run.forwarded_props, dict) else {}
        try:
            if props.get("case_id"):
                async for event in self._investigate(run, str(props["case_id"])):
                    yield event
            else:
                for event in text_message(
                    answer_from_output(self.threads.get(run.thread_id), _last_user_text(run))
                ):
                    yield event
        except Exception as exc:  # any failure ends the run with RUN_ERROR, never a hang
            yield RunErrorEvent(message=f"{type(exc).__name__}: {exc}", code="RUN_FAILED")
            return
        yield RunFinishedEvent(thread_id=run.thread_id, run_id=run.run_id)

    async def _investigate(self, run: RunAgentInput, case_id: str) -> AsyncIterator[BaseEvent]:
        if not CASE_ID_PATTERN.fullmatch(case_id):
            raise ValueError(f"invalid case_id {case_id!r}")
        case = self.load_case(case_id)
        yield StateSnapshotEvent(
            snapshot={
                "case_id": case_id,
                "status": "running",
                "timeline": [],
                "tool_calls": [],
                "output": None,
            }
        )
        queue: asyncio.Queue[Any] = asyncio.Queue()
        async with self.open_gateway() as raw_gateway:
            gateway = ObservingGateway(raw_gateway, queue)
            trace = ObservingTrace(TraceWriter(self.trace_path, self.contracts), queue)
            trace.emit(case_id=case_id, event_type="case_received", actor="coordinator")

            async def solve() -> dict[str, Any]:
                try:
                    return await self.solver(case, gateway, trace)
                finally:
                    queue.put_nowait(_DONE)

            task = asyncio.create_task(solve())
            try:
                while (item := await queue.get()) is not _DONE:
                    yield item
                output = await task  # re-raises the solver's error → RUN_ERROR
            finally:
                if not task.done():  # client went away: stop the investigation
                    task.cancel()
            gateway.forget_case(case_id)
            self.contracts.validate_output(output, f"output of {case_id}")
            trace.close_open_steps()
            trace.emit(case_id=case_id, event_type="case_finalized", actor="coordinator")
            while not queue.empty():
                yield queue.get_nowait()
        self.threads[run.thread_id] = output
        yield StateDeltaEvent(
            delta=[
                {"op": "replace", "path": "/output", "value": output},
                {"op": "replace", "path": "/status", "value": "done"},
            ]
        )
        for event in text_message(summarize(output)):
            yield event


def _last_user_text(run: RunAgentInput) -> str:
    for message in reversed(run.messages):
        if getattr(message, "role", None) == "user":
            content = message.content
            if isinstance(content, str):
                return content
            return " ".join(getattr(part, "text", "") for part in content)
    return ""
