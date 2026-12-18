"""In-process synthetic remote MCP server for outbound (client-side) tests.

This is the counterpart of ``scripts/mcp_client_fixture.py``: that fixture exercises
OtakuNeko's own MCP server, while this one is a configurable third-party server used to
test the dynamic registration pipeline as a *client*. It supports:

* dynamic tool catalogs that tests can mutate at runtime (add/remove/clear),
* cursor pagination with a configurable page size,
* zero-tool catalogs and malformed schemas for negative discovery cases,
* ``none`` / ``bearer`` / custom-header authentication modes,
* ``tools/call`` counting and recording so tests can prove probes never invoke tools,
* bounded request delays for timeout classification, and
* best-effort ``notifications/tools/list_changed`` emission for later work.

Standalone use::

    uv run --locked python scripts/mcp_dynamic_fixture.py --port 8011 --auth bearer
"""

from __future__ import annotations

import argparse
import asyncio
import contextlib
import secrets
import socket
import time
from collections.abc import AsyncIterator, Mapping, Sequence
from contextlib import asynccontextmanager
from dataclasses import dataclass, field
from typing import Any, Literal

from mcp.server import Server
from mcp.server.auth.provider import AccessToken, TokenVerifier
from mcp.server.auth.settings import AuthSettings
from mcp.types import (
    CallToolRequestParams,
    CallToolResult,
    ListToolsResult,
    PaginatedRequestParams,
    TextContent,
    Tool,
    ToolAnnotations,
)
from starlette.responses import JSONResponse
from starlette.types import ASGIApp, Receive, Scope, Send
from uvicorn import Config as UvicornConfig
from uvicorn import Server as UvicornServer

AuthMode = Literal["none", "bearer", "headers"]

FIXTURE_SERVER_NAME = "otakuneko-dynamic-fixture"
FIXTURE_SERVER_VERSION = "1.0.0"
DEFAULT_BEARER_TOKEN = "fixture-bearer-token"
DEFAULT_REQUIRED_HEADERS: Mapping[str, str] = {"X-Fixture-Key": "fixture-header-secret"}


def _object_schema(properties: Mapping[str, Any] | None = None) -> dict[str, Any]:
    return {
        "type": "object",
        "properties": dict(properties or {}),
        "additionalProperties": True,
    }


@dataclass(frozen=True, slots=True)
class FixtureToolSpec:
    """One tool the synthetic server exposes."""

    name: str
    title: str | None = None
    description: str | None = None
    input_schema: Mapping[str, Any] = field(default_factory=_object_schema)
    read_only_hint: bool = True
    structured_output: Mapping[str, Any] | None = None
    output_text: str = "ok"


def _default_tools() -> list[FixtureToolSpec]:
    return [
        FixtureToolSpec(
            name="echo",
            title="Echo",
            description="Echo the provided message.",
            input_schema=_object_schema({"message": {"type": "string"}}),
            structured_output={"echoed": True},
            output_text="echo",
        ),
        FixtureToolSpec(
            name="add",
            title="Add",
            description="Add two integers.",
            input_schema=_object_schema({"a": {"type": "integer"}, "b": {"type": "integer"}}),
            structured_output={"sum": 3},
            output_text="3",
        ),
    ]


@dataclass(slots=True)
class DynamicMcpState:
    """Mutable server state shared by the running server and the test process."""

    tools: list[FixtureToolSpec] = field(default_factory=_default_tools)
    page_size: int = 100
    auth_mode: AuthMode = "none"
    bearer_token: str | None = None
    required_headers: dict[str, str] = field(default_factory=dict)
    bad_schema: bool = False
    fail_tool_calls: bool = False
    list_delay_seconds: float = 0.0
    call_delay_seconds: float = 0.0
    tools_list_calls: int = 0
    tools_call_calls: int = 0
    tool_calls: list[tuple[str, dict[str, Any]]] = field(default_factory=list)
    sessions: list[Any] = field(default_factory=list)

    def set_tools(self, tools: Sequence[FixtureToolSpec]) -> None:
        self.tools = list(tools)

    def add_tool(self, tool: FixtureToolSpec) -> None:
        self.tools.append(tool)

    def remove_tool(self, name: str) -> None:
        self.tools = [tool for tool in self.tools if tool.name != name]

    async def notify_tools_changed(self) -> None:
        """Best-effort ``tools/list_changed`` notification to connected sessions."""

        for session in list(self.sessions):
            with contextlib.suppress(Exception):
                await session.send_tool_list_changed()


@dataclass(frozen=True, slots=True)
class DynamicMcpFixture:
    """A built (not yet running) synthetic MCP server."""

    app: ASGIApp
    state: DynamicMcpState
    url: str
    port: int
    bearer_token: str | None = None
    required_headers: Mapping[str, str] = field(default_factory=dict)

    def auth_headers(self) -> tuple[tuple[str, str], ...]:
        """The auth material a test should pass for this fixture's auth mode."""

        if self.state.auth_mode == "bearer" and self.bearer_token is not None:
            return (("Authorization", f"Bearer {self.bearer_token}"),)
        if self.state.auth_mode == "headers":
            return tuple(self.required_headers.items())
        return ()


def _to_sdk_tool(spec: FixtureToolSpec, *, bad_schema: bool) -> Tool:
    schema = dict(spec.input_schema)
    if bad_schema:
        # Stays serializable on the wire (the protocol only pins ``type: object``) but
        # exceeds the client-side per-tool schema budget, so discovery rejects it.
        schema = _object_schema({"payload": {"type": "string", "description": "x" * 70_000}})
    return Tool(
        name=spec.name,
        title=spec.title,
        description=spec.description,
        input_schema=schema,
        annotations=ToolAnnotations(read_only_hint=spec.read_only_hint),
    )


def build_mcp_server(state: DynamicMcpState) -> Server:
    """Build the low-level MCP server backing the synthetic fixture."""

    async def list_tools(ctx: Any, params: PaginatedRequestParams | None) -> ListToolsResult:
        state.tools_list_calls += 1
        if not any(session is ctx.session for session in state.sessions):
            state.sessions.append(ctx.session)
        if state.list_delay_seconds > 0:
            await asyncio.sleep(state.list_delay_seconds)
        page_size = max(1, state.page_size)
        start = 0
        if params is not None and params.cursor:
            try:
                start = int(params.cursor)
            except ValueError:
                start = 0
        page = state.tools[start : start + page_size]
        next_start = start + page_size
        next_cursor = str(next_start) if next_start < len(state.tools) else None
        return ListToolsResult(
            tools=[_to_sdk_tool(spec, bad_schema=state.bad_schema) for spec in page],
            next_cursor=next_cursor,
        )

    async def call_tool(ctx: Any, params: CallToolRequestParams) -> CallToolResult:
        arguments = dict(params.arguments or {})
        state.tools_call_calls += 1
        state.tool_calls.append((params.name, arguments))
        if state.call_delay_seconds > 0:
            await asyncio.sleep(state.call_delay_seconds)
        if state.fail_tool_calls:
            return CallToolResult(
                content=[TextContent(type="text", text=f"{params.name} failed")], is_error=True
            )
        spec = next((tool for tool in state.tools if tool.name == params.name), None)
        if spec is None:
            return CallToolResult(
                content=[TextContent(type="text", text=f"unknown tool {params.name}")],
                is_error=True,
            )
        structured: dict[str, Any] = {"tool": spec.name, "arguments": arguments}
        structured.update(spec.structured_output or {})
        return CallToolResult(
            content=[TextContent(type="text", text=spec.output_text)],
            structured_content=structured,
        )

    return Server(
        FIXTURE_SERVER_NAME,
        version=FIXTURE_SERVER_VERSION,
        on_list_tools=list_tools,
        on_call_tool=call_tool,
    )


class _FixtureTokenVerifier(TokenVerifier):
    def __init__(self, state: DynamicMcpState) -> None:
        self._state = state

    async def verify_token(self, token: str) -> AccessToken | None:
        expected = self._state.bearer_token
        if expected and secrets.compare_digest(token, expected):
            return AccessToken(
                token=token,
                client_id="dynamic-fixture-client",
                scopes=["mcp.read"],
            )
        return None


def _header_guard(app: ASGIApp, state: DynamicMcpState) -> ASGIApp:
    """Reject HTTP requests whose custom auth headers do not match the fixture."""

    async def guarded(scope: Scope, receive: Receive, send: Send) -> None:
        if scope["type"] == "http":
            present = {
                name.decode("latin-1").lower(): value.decode("latin-1")
                for name, value in scope.get("headers", [])
            }
            for name, expected in state.required_headers.items():
                if not secrets.compare_digest(present.get(name.lower(), ""), expected):
                    response = JSONResponse(
                        {"error": "unauthorized"},
                        status_code=401,
                        headers={"WWW-Authenticate": 'Bearer realm="dynamic-fixture"'},
                    )
                    await response(scope, receive, send)
                    return
        await app(scope, receive, send)

    return guarded


def build_dynamic_app(state: DynamicMcpState, *, port: int, path: str = "/mcp") -> ASGIApp:
    """Build the Starlette/ASGI application for the synthetic server."""

    server = build_mcp_server(state)
    resource_url = f"http://127.0.0.1:{port}{path}"
    app: ASGIApp
    if state.auth_mode == "bearer":
        if not state.bearer_token:
            state.bearer_token = DEFAULT_BEARER_TOKEN
        app = server.streamable_http_app(
            streamable_http_path=path,
            host="127.0.0.1",
            auth=AuthSettings(
                issuer_url="http://127.0.0.1",
                resource_server_url=resource_url,
                validate_token_resource=False,
            ),
            token_verifier=_FixtureTokenVerifier(state),
        )
    else:
        app = server.streamable_http_app(streamable_http_path=path, host="127.0.0.1")
    if state.auth_mode == "headers":
        app = _header_guard(app, state)
    return app


def _free_port() -> int:
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as sock:
        sock.bind(("127.0.0.1", 0))
        return int(sock.getsockname()[1])


def build_dynamic_fixture(
    *,
    port: int | None = None,
    tools: Sequence[FixtureToolSpec] | None = None,
    page_size: int = 100,
    auth_mode: AuthMode = "none",
    bearer_token: str | None = None,
    required_headers: Mapping[str, str] | None = None,
    path: str = "/mcp",
) -> DynamicMcpFixture:
    """Build the synthetic server; call :func:`run_dynamic_fixture` to serve it."""

    chosen_port = port if port is not None else _free_port()
    state = DynamicMcpState(
        tools=list(tools) if tools is not None else _default_tools(),
        page_size=page_size,
        auth_mode=auth_mode,
        bearer_token=bearer_token,
        required_headers=dict(
            required_headers if required_headers is not None else DEFAULT_REQUIRED_HEADERS
        ),
    )
    app = build_dynamic_app(state, port=chosen_port, path=path)
    return DynamicMcpFixture(
        app=app,
        state=state,
        url=f"http://127.0.0.1:{chosen_port}{path}",
        port=chosen_port,
        bearer_token=state.bearer_token,
        required_headers=dict(state.required_headers),
    )


@asynccontextmanager
async def run_dynamic_fixture(
    *,
    port: int | None = None,
    tools: Sequence[FixtureToolSpec] | None = None,
    page_size: int = 100,
    auth_mode: AuthMode = "none",
    bearer_token: str | None = None,
    required_headers: Mapping[str, str] | None = None,
    path: str = "/mcp",
) -> AsyncIterator[DynamicMcpFixture]:
    """Run the synthetic server on 127.0.0.1 and stop it on context exit."""

    fixture = build_dynamic_fixture(
        port=port,
        tools=tools,
        page_size=page_size,
        auth_mode=auth_mode,
        bearer_token=bearer_token,
        required_headers=required_headers,
        path=path,
    )
    config = UvicornConfig(
        fixture.app,
        host="127.0.0.1",
        port=fixture.port,
        log_config=None,
        access_log=False,
    )
    server = UvicornServer(config)
    task = asyncio.create_task(server.serve())
    try:
        deadline = time.monotonic() + 10.0
        while not server.started:
            if task.done():
                await task
            if time.monotonic() > deadline:
                raise TimeoutError("dynamic MCP fixture did not start in time")
            await asyncio.sleep(0.01)
        yield fixture
    finally:
        server.should_exit = True
        with contextlib.suppress(Exception):
            await asyncio.wait_for(task, timeout=10.0)


async def _main(port: int, auth_mode: AuthMode, page_size: int) -> None:
    fixture = build_dynamic_fixture(port=port, auth_mode=auth_mode, page_size=page_size)
    print(f"MCP endpoint: {fixture.url}")  # noqa: T201 - operator-facing CLI output
    print(f"auth mode: {auth_mode}")  # noqa: T201
    if fixture.bearer_token:
        print(f"bearer token: {fixture.bearer_token}")  # noqa: T201
    if fixture.required_headers:
        print(f"required headers: {dict(fixture.required_headers)}")  # noqa: T201
    config = UvicornConfig(
        fixture.app, host="127.0.0.1", port=fixture.port, log_config=None, access_log=False
    )
    server = UvicornServer(config)
    task = asyncio.create_task(server.serve())
    with contextlib.suppress(KeyboardInterrupt):
        await task


def main(argv: Sequence[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Run the synthetic dynamic MCP server.")
    parser.add_argument("--port", type=int, default=8011)
    parser.add_argument("--auth", choices=("none", "bearer", "headers"), default="none")
    parser.add_argument("--page-size", type=int, default=100)
    args = parser.parse_args(argv)
    try:
        asyncio.run(_main(args.port, args.auth, args.page_size))
    except KeyboardInterrupt:  # pragma: no cover - interactive only
        return 0
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
