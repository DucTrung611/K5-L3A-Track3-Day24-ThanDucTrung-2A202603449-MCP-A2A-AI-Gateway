"""MCP Apps server ``case-review``: human review of the agent's outputs before submission.

Read-only over ``outputs/`` and ``traces/trace.jsonl``; the only write is ``review/flags.jsonl``.
It never calls the Evidence Gateway and never creates or edits an ``evidence_ref``.

Run (Streamable HTTP, for a host such as ext-apps ``basic-host`` or ``dev_host.py``)::

    python -m case_review.server --root . --port 8020
"""

from __future__ import annotations

import argparse
import json
import re
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

from mcp.server.apps import Apps
from mcp.server.mcpserver import MCPServer
from mcp.server.mcpserver.exceptions import ToolError
from mcp.types import CallToolResult, TextContent

from student_agent.cases import CASE_ID_PATTERN

UI_URI = "ui://case-review/review.html"
REASON_PATTERN = re.compile(r"^[A-Z][A-Z0-9_]{2,79}$")
HTML_PATH = Path(__file__).with_name("review.html")
TIMELINE_FIELDS = ("occurred_at", "actor", "event_type", "target", "tool_name", "decision_code")


class CaseStore:
    """File access for the review server; every path is derived from a validated case_id."""

    def __init__(self, root: Path) -> None:
        self.root = root.resolve()
        self.outputs = self.root / "outputs"
        self.trace_path = self.root / "traces" / "trace.jsonl"
        self.flags_path = self.root / "review" / "flags.jsonl"

    @staticmethod
    def check_case_id(case_id: str) -> str:
        if not isinstance(case_id, str) or not CASE_ID_PATTERN.fullmatch(case_id):
            raise ToolError(f"invalid case_id {case_id!r}")
        return case_id

    def output(self, case_id: str) -> dict[str, Any]:
        path = self.outputs / f"{self.check_case_id(case_id)}.json"
        if path.resolve().parent != self.outputs or not path.is_file():
            raise ToolError(f"no output for case {case_id}")
        return json.loads(path.read_text(encoding="utf-8"))

    def case_ids(self) -> list[str]:
        return sorted(
            p.stem for p in self.outputs.glob("*.json") if CASE_ID_PATTERN.fullmatch(p.stem)
        )

    def events(self, case_id: str) -> list[dict[str, Any]]:
        if not self.trace_path.is_file():
            return []
        found = []
        for line in self.trace_path.read_text(encoding="utf-8").splitlines():
            if line.strip():
                event = json.loads(line)
                if event.get("case_id") == case_id:
                    found.append(event)
        return found

    def flags(self) -> list[dict[str, Any]]:
        if not self.flags_path.is_file():
            return []
        return [
            json.loads(line)
            for line in self.flags_path.read_text(encoding="utf-8").splitlines()
            if line.strip()
        ]

    def add_flag(self, case_id: str, reason_code: str) -> tuple[dict[str, Any], bool]:
        for flag in self.flags():
            if flag["case_id"] == case_id and flag["reason_code"] == reason_code:
                return flag, False  # idempotent: same (case_id, reason_code) is one line
        flag = {
            "case_id": case_id,
            "reason_code": reason_code,
            "flagged_at": datetime.now(UTC).isoformat().replace("+00:00", "Z"),
        }
        self.flags_path.parent.mkdir(parents=True, exist_ok=True)
        with self.flags_path.open("a", encoding="utf-8") as handle:
            handle.write(json.dumps(flag, ensure_ascii=False) + "\n")
        return flag, True


def review_payload(store: CaseStore, case_id: str) -> dict[str, Any]:
    output = store.output(case_id)
    events = store.events(case_id)
    consumers: dict[str, list[str]] = {}
    for event in events:
        if event.get("event_type") == "tool_result_consumed":
            for ref in event.get("evidence_refs") or []:
                consumers.setdefault(ref, []).append(event["actor"])
    evidence = [
        {"evidence_ref": ref, "consumed_by": consumers.get(ref, []), "linked": ref in consumers}
        for ref in output.get("evidence_refs", [])
    ]
    finance = output["financial_resolution"]
    return {
        "case_id": case_id,
        "assessment": output["assessment"],
        "recommended_refund_brl": finance["recommended_refund_brl"],
        "refund_lines": finance["refund_lines"],
        "responsible_parties": output["root_cause_analysis"]["responsible_parties"],
        "data_conflicts": output.get("data_conflicts", []),
        "resolution_actions": output.get("resolution_actions", []),
        "timeline": [{k: e.get(k) for k in TIMELINE_FIELDS} for e in events],
        "evidence": evidence,
        "unlinked_refs": [item["evidence_ref"] for item in evidence if not item["linked"]],
        "flags": [f for f in store.flags() if f["case_id"] == case_id],
    }


def summary_text(payload: dict[str, Any]) -> str:
    a = payload["assessment"]
    parties = (
        ", ".join(
            f"{p['party_type']}" + (f" ({p['party_id']})" if p["party_id"] else "")
            for p in payload["responsible_parties"]
        )
        or "none"
    )
    lines = [
        f"Case {payload['case_id']}: {a['primary_issue']} / {a['case_status']} "
        f"(confidence {a['confidence']}).",
        f"Refund: {payload['recommended_refund_brl']} BRL "
        f"in {len(payload['refund_lines'])} line(s).",
        f"Responsible: {parties}. Data conflicts: {len(payload['data_conflicts'])}.",
        f"Trace: {len(payload['timeline'])} events; evidence refs: {len(payload['evidence'])}, "
        f"not linked to any tool_result_consumed: {len(payload['unlinked_refs'])}.",
    ]
    return "\n".join(lines)


def build_server(root: Path) -> MCPServer:
    store = CaseStore(root)
    apps = Apps()

    @apps.tool(
        resource_uri=UI_URI,
        description="Review one case: conclusion, refund, trace "
        "timeline and which agent consumed each evidence_ref.",
    )
    def review_case(case_id: str) -> CallToolResult:
        payload = review_payload(store, case_id)
        return CallToolResult(
            content=[TextContent(type="text", text=summary_text(payload))],
            structured_content=payload,
        )

    @apps.tool(
        resource_uri=UI_URI,
        visibility=["app"],
        description="Flag a case for manual review (UI only, idempotent).",
    )
    def flag_case(case_id: str, reason_code: str) -> dict[str, Any]:
        store.check_case_id(case_id)
        if not isinstance(reason_code, str) or not REASON_PATTERN.fullmatch(reason_code):
            raise ToolError(f"invalid reason_code {reason_code!r}")
        store.output(case_id)  # only cases that exist can be flagged
        flag, created = store.add_flag(case_id, reason_code)
        return {"flag": flag, "created": created}

    apps.add_html_resource(
        UI_URI, HTML_PATH.read_text(encoding="utf-8"), title="Case review", prefers_border=True
    )

    server = MCPServer(
        "case-review",
        instructions="Read-only review of the Day 24 agent outputs. Use list_cases, then "
        "review_case(case_id). Flags are set by the operator from the UI.",
        extensions=[apps],
    )

    @server.tool(description="All reviewed cases with their primary issue and refund.")
    def list_cases() -> dict[str, Any]:
        rows = []
        for case_id in store.case_ids():
            output = store.output(case_id)
            rows.append(
                {
                    "case_id": case_id,
                    **output["assessment"],
                    "refund_brl": output["financial_resolution"]["recommended_refund_brl"],
                }
            )
        return {"cases": rows}

    @server.tool(description="Cases an operator flagged for manual review.")
    def list_flagged() -> dict[str, Any]:
        return {"flags": store.flags()}

    return server


def main() -> None:
    parser = argparse.ArgumentParser(description="case-review MCP Apps server")
    parser.add_argument("--root", default=".")
    parser.add_argument("--host", default="127.0.0.1")
    parser.add_argument("--port", type=int, default=8020)
    args = parser.parse_args()
    import uvicorn

    app = build_server(Path(args.root)).streamable_http_app(stateless_http=True, json_response=True)
    print(f"case-review MCP server: http://{args.host}:{args.port}/mcp")
    uvicorn.run(app, host=args.host, port=args.port, log_level="warning")


if __name__ == "__main__":
    main()
