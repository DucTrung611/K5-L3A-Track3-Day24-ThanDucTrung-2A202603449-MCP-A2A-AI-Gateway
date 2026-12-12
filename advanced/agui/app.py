"""AG-UI web app: ``POST /agent`` streams the investigation of a case as SSE.

Run from ``advanced/`` with the evidence server up (``day24 mock-server``)::

    python -m agui.app --root .. --port 8030      # then open http://127.0.0.1:8030/
"""

from __future__ import annotations

import argparse
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from pathlib import Path
from typing import Any

from ag_ui.core import RunAgentInput
from ag_ui.encoder import EventEncoder
from starlette.applications import Starlette
from starlette.requests import Request
from starlette.responses import HTMLResponse, JSONResponse, StreamingResponse
from starlette.routing import Route

from student_agent.cases import load_case_set
from student_agent.config import Settings
from student_agent.contracts import Contracts
from student_agent.mcp_gateway import connect_gateway
from student_agent.resilience import ResilientGateway
from student_agent.workflow import solve_case

from .runner import AguiRunner

INDEX_HTML = Path(__file__).with_name("index.html")


def build_runner(root: Path) -> tuple[AguiRunner, list[str]]:
    root = root.resolve()
    settings = Settings.load(root)
    contracts = Contracts(root / "contracts" / "schemas")
    case_set = load_case_set(root)

    @asynccontextmanager
    async def open_gateway() -> AsyncIterator[ResilientGateway]:
        async with connect_gateway(settings.mcp_endpoint, settings.team_api_key, contracts) as raw:
            yield ResilientGateway(raw)

    def load_case(case_id: str) -> dict[str, Any]:
        if case_id not in case_set.cases:
            raise ValueError(f"unknown case {case_id}")
        return case_set.cases[case_id]

    runner = AguiRunner(
        load_case=load_case,
        open_gateway=open_gateway,
        solver=solve_case,
        contracts=contracts,
        # demo trace stays apart from the graded traces/trace.jsonl
        trace_path=root / "traces" / "agui-trace.jsonl",
    )
    return runner, list(case_set.case_ids)


def build_app(runner: AguiRunner, case_ids: list[str]) -> Starlette:
    encoder = EventEncoder()

    async def index(_: Request) -> HTMLResponse:
        return HTMLResponse(INDEX_HTML.read_text(encoding="utf-8"))

    async def cases(_: Request) -> JSONResponse:
        return JSONResponse({"case_ids": case_ids})

    async def agent(request: Request) -> Any:
        try:
            run = RunAgentInput.model_validate(await request.json())
        except ValueError as exc:
            return JSONResponse({"error": str(exc)}, status_code=400)

        async def body() -> AsyncIterator[str]:
            async for event in runner.stream(run):
                yield encoder.encode(event)

        return StreamingResponse(
            body(), media_type=encoder.get_content_type(), headers={"cache-control": "no-cache"}
        )

    return Starlette(
        routes=[Route("/", index), Route("/cases", cases), Route("/agent", agent, methods=["POST"])]
    )


def main() -> None:
    parser = argparse.ArgumentParser(description="AG-UI investigation timeline + chat")
    parser.add_argument("--root", default=".")
    parser.add_argument("--host", default="127.0.0.1")
    parser.add_argument("--port", type=int, default=8030)
    args = parser.parse_args()
    import uvicorn

    print(f"AG-UI app: http://{args.host}:{args.port}/")
    uvicorn.run(
        build_app(*build_runner(Path(args.root))),
        host=args.host,
        port=args.port,
        log_level="warning",
    )


if __name__ == "__main__":
    main()
