"""Observers that turn ``solve_case``'s gateway calls and trace events into AG-UI events.

``solve_case`` is not modified: it receives these wrappers instead of the plain
``ResilientGateway`` / ``TraceWriter`` and keeps its normal behaviour.
"""

from __future__ import annotations

import asyncio
import json
import uuid
from typing import Any

from ag_ui.core import (
    BaseEvent,
    StateDeltaEvent,
    StepFinishedEvent,
    StepStartedEvent,
    ToolCallArgsEvent,
    ToolCallEndEvent,
    ToolCallResultEvent,
    ToolCallStartEvent,
)

from student_agent.resilience import GatewayError, ToolOutcome


def new_id(prefix: str) -> str:
    return f"{prefix}_{uuid.uuid4().hex[:16]}"


class ObservingGateway:
    """Same ``call`` / ``try_call`` interface as ``ResilientGateway``; reports every call.

    ``TOOL_CALL_RESULT`` carries only a summary (``evidence_ref``, ``domain``, ``found``,
    retries), never the evidence ``data`` itself.
    """

    def __init__(self, inner: Any, queue: asyncio.Queue[BaseEvent]) -> None:
        self._inner = inner
        self._queue = queue

    @property
    def stats(self) -> Any:
        return self._inner.stats

    async def list_tools(self) -> list[str]:
        return await self._inner.list_tools()

    def forget_case(self, case_id: str) -> None:
        self._inner.forget_case(case_id)

    def _retries(self) -> int:
        stats = getattr(self._inner, "stats", None)
        return int(getattr(stats, "retries", 0))

    def _start(self, tool_name: str, case_id: str, arguments: dict[str, str]) -> tuple[str, int]:
        call_id = new_id("tc")
        put = self._queue.put_nowait
        put(ToolCallStartEvent(tool_call_id=call_id, tool_call_name=tool_name))
        put(
            ToolCallArgsEvent(
                tool_call_id=call_id, delta=json.dumps({"case_id": case_id, **arguments})
            )
        )
        put(ToolCallEndEvent(tool_call_id=call_id))
        return call_id, self._retries()

    def _finish(
        self,
        call_id: str,
        tool_name: str,
        arguments: dict[str, str],
        retries_before: int,
        evidence: dict[str, Any] | None,
        error: str | None,
    ) -> None:
        data = (evidence or {}).get("data")
        summary = {
            "tool": tool_name,
            "ok": evidence is not None,
            "evidence_ref": (evidence or {}).get("evidence_ref"),
            "domain": (evidence or {}).get("domain"),
            "found": data.get("found", True) if isinstance(data, dict) else None,
            "retries": self._retries() - retries_before,
            "error": error,
        }
        self._queue.put_nowait(
            ToolCallResultEvent(
                message_id=new_id("msg"),
                tool_call_id=call_id,
                content=json.dumps(summary),
                role="tool",
            )
        )
        self._queue.put_nowait(
            StateDeltaEvent(
                delta=[
                    {
                        "op": "add",
                        "path": "/tool_calls/-",
                        "value": {"id": call_id, "args": arguments, **summary},
                    }
                ]
            )
        )

    async def call(self, tool_name: str, *, case_id: str, **arguments: str) -> dict[str, Any]:
        call_id, before = self._start(tool_name, case_id, arguments)
        try:
            evidence = await self._inner.call(tool_name, case_id=case_id, **arguments)
        except GatewayError as exc:
            self._finish(call_id, tool_name, arguments, before, None, str(exc.kind))
            raise
        self._finish(call_id, tool_name, arguments, before, evidence, None)
        return evidence

    async def try_call(self, tool_name: str, *, case_id: str, **arguments: str) -> ToolOutcome:
        call_id, before = self._start(tool_name, case_id, arguments)
        outcome = await self._inner.try_call(tool_name, case_id=case_id, **arguments)
        error = None if outcome.ok else str(outcome.error_kind)
        self._finish(call_id, tool_name, arguments, before, outcome.evidence, error)
        return outcome


class ObservingTrace:
    """Writes the trace as usual, then mirrors each event as ``STEP_*`` and ``STATE_DELTA``."""

    def __init__(self, inner: Any, queue: asyncio.Queue[BaseEvent]) -> None:
        self._inner = inner
        self._queue = queue
        self.open_steps: list[str] = []

    def emit(self, **kwargs: Any) -> dict[str, Any]:
        event = self._inner.emit(**kwargs)
        kind, actor = event["event_type"], event["actor"]
        if kind == "task_assigned" and event.get("target"):
            self._queue.put_nowait(StepStartedEvent(step_name=event["target"]))
            self.open_steps.append(event["target"])
        item = {
            key: event.get(key)
            for key in (
                "occurred_at",
                "event_type",
                "actor",
                "target",
                "tool_name",
                "decision_code",
                "evidence_refs",
            )
        }
        self._queue.put_nowait(
            StateDeltaEvent(delta=[{"op": "add", "path": "/timeline/-", "value": item}])
        )
        if kind in ("handoff", "verification_completed") and actor in self.open_steps:
            self.close_step(actor)
        return event

    def close_step(self, name: str) -> None:
        self.open_steps.remove(name)
        self._queue.put_nowait(StepFinishedEvent(step_name=name))

    def close_open_steps(self) -> None:
        for name in list(self.open_steps):
            self.close_step(name)
