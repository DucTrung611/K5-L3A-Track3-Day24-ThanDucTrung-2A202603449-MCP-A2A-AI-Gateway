"""Minimal MCP Apps host for the demo: a page that embeds ``ui://case-review/review.html`` in a
sandboxed iframe and speaks the host side of the ext-apps ``postMessage`` protocol.

The browser never talks MCP directly: ``/api/*`` forwards to the case-review server through the
in-process ``mcp.Client``. Run: ``python -m case_review.dev_host --root . --port 8021``.
"""

from __future__ import annotations

import argparse
from pathlib import Path
from typing import Any

from mcp import Client
from starlette.applications import Starlette
from starlette.requests import Request
from starlette.responses import HTMLResponse, JSONResponse
from starlette.routing import Route

from .server import UI_URI, build_server

HOST_HTML = Path(__file__).with_name("host.html")
ALLOWED_TOOLS = {"list_cases", "review_case", "flag_case", "list_flagged"}


def build_app(root: Path) -> Starlette:
    server = build_server(root)

    async def index(_: Request) -> HTMLResponse:
        return HTMLResponse(HOST_HTML.read_text(encoding="utf-8"))

    async def resource(_: Request) -> JSONResponse:
        async with Client(server) as client:
            contents = (await client.read_resource(UI_URI)).contents[0]
        return JSONResponse({"uri": UI_URI, "mimeType": contents.mime_type, "text": contents.text})

    async def call(request: Request) -> JSONResponse:
        body: dict[str, Any] = await request.json()
        name = body.get("name")
        if name not in ALLOWED_TOOLS:
            return JSONResponse({"error": f"unknown tool {name!r}"}, status_code=400)
        async with Client(server) as client:
            result = await client.call_tool(name, body.get("arguments") or {})
        return JSONResponse(result.model_dump(mode="json", by_alias=True, exclude_none=True))

    return Starlette(
        routes=[
            Route("/", index),
            Route("/api/resource", resource),
            Route("/api/call", call, methods=["POST"]),
        ]
    )


def main() -> None:
    parser = argparse.ArgumentParser(description="demo MCP Apps host for case-review")
    parser.add_argument("--root", default=".")
    parser.add_argument("--host", default="127.0.0.1")
    parser.add_argument("--port", type=int, default=8021)
    args = parser.parse_args()
    import uvicorn

    print(f"case-review demo host: http://{args.host}:{args.port}/")
    uvicorn.run(build_app(Path(args.root)), host=args.host, port=args.port, log_level="warning")


if __name__ == "__main__":
    main()
