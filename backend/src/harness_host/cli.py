"""Command line client for the authenticated loopback Host API."""

from __future__ import annotations

import argparse
import asyncio
import contextlib
import json
import os
import sys
from collections.abc import Sequence
from urllib.error import HTTPError, URLError
from urllib.parse import quote
from urllib.request import Request, urlopen
from uuid import uuid4

from harness_core.contracts.reasoning import ReasoningConfig
from harness_core.ports.models import ModelGateway

from .composition import build_host
from .config import HostConfig
from .control_api import ControlAPIServer
from .env_file import EnvFileError, load_env_file
from .model_injection import (
    API_KEY_ENV,
    HostModelConfigError,
    build_external_model,
    load_external_model_settings,
)


def _parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(prog="harness-host")
    parser.add_argument("--config", default=".harness-host.json")
    parser.add_argument(
        "--env-file",
        default=".env",
        help="local env file loaded before HostConfig; existing env wins",
    )
    commands = parser.add_subparsers(dest="command", required=True)

    commands.add_parser("serve", help="serve the Host API on IPv4 loopback")
    session = commands.add_parser("session", help="manage local sessions")
    session_commands = session.add_subparsers(dest="session_command", required=True)
    session_commands.add_parser("create")

    run = commands.add_parser("run", help="start a run through the Host API")
    run.add_argument("session_id")
    run.add_argument("input")
    run.add_argument("--request-id", default=None)

    status = commands.add_parser("status", help="list runs for a session")
    status.add_argument("session_id")

    events = commands.add_parser("events", help="list a safe page of run events")
    events.add_argument("session_id")
    events.add_argument("run_id")
    events.add_argument("--after", type=int, default=0)

    cancel = commands.add_parser("cancel", help="request run cancellation")
    _add_command_fields(cancel)

    approve = commands.add_parser("approve", help="resolve a pending approval")
    _add_command_fields(approve)
    approve.add_argument("approval_id")
    approve.add_argument("decision", choices=("approve", "reject", "revoke"))

    resume = commands.add_parser("resume", help="resume an owned run")
    resume.add_argument("run_id")
    resume.add_argument("session_id")
    resume.add_argument("input")
    resume.add_argument("--request-id", required=True)

    reconcile = commands.add_parser("reconcile", help="reconcile an uncertain tool outcome")
    reconcile.add_argument("run_id")
    reconcile.add_argument("session_id")
    reconcile.add_argument("--request-id", required=True)
    reconcile.add_argument("--input", required=True)
    reconcile.add_argument("--command-id", required=True)
    reconcile.add_argument("--expected-state-version", type=int, required=True)
    reconcile.add_argument(
        "--outcome",
        choices=("confirmed_succeeded", "confirmed_not_applied", "unknown"),
    )
    reconcile.add_argument("--output-json")
    return parser


def _add_command_fields(parser: argparse.ArgumentParser) -> None:
    parser.add_argument("run_id")
    parser.add_argument("session_id")
    parser.add_argument("--command-id", required=True)
    parser.add_argument("--expected-state-version", type=int, required=True)


async def _serve(
    config: HostConfig,
    model: ModelGateway | None = None,
    reasoning: ReasoningConfig | None = None,
) -> None:
    host = build_host(config, model=model, reasoning=reasoning)
    server: ControlAPIServer | None = None
    try:
        await host.startup()
        server = host.create_server(asyncio.get_running_loop())
        address = server.address
        print(f"Harness Host listening on http://{address[0]}:{address[1]}", flush=True)
        await server.serve_forever()
    finally:
        if server is not None:
            await server.shutdown()
        await host.aclose()


def _call(
    config: HostConfig,
    method: str,
    path: str,
    body: dict[str, object] | None,
    *,
    client_request_id: str | None = None,
) -> int:
    payload = None if body is None else json.dumps(body, ensure_ascii=False).encode("utf-8")
    request = Request(
        f"http://127.0.0.1:{config.port}{path}",
        data=payload,
        method=method,
        headers={
            "Authorization": f"Bearer {config.control_token}",
            "Accept": "application/json",
            **({"Content-Type": "application/json"} if payload is not None else {}),
        },
    )
    try:
        with urlopen(request, timeout=300) as response:
            raw = response.read()
            status = response.status
    except HTTPError as error:
        raw = error.read()
        status = error.code
    except URLError as error:
        print(f"Host API unavailable: {error.reason}", file=sys.stderr)
        return 2
    try:
        decoded = json.loads(raw.decode("utf-8"))
    except (UnicodeDecodeError, json.JSONDecodeError):
        print(f"Host API returned HTTP {status} with an invalid response", file=sys.stderr)
        return 2
    if client_request_id is not None and isinstance(decoded, dict):
        decoded["client_request_id"] = client_request_id
    print(json.dumps(decoded, ensure_ascii=False, indent=2))
    return 0 if status < 400 else 1


def main(argv: Sequence[str] | None = None) -> int:
    parser = _parser()
    args = parser.parse_args(argv)
    try:
        load_env_file(args.env_file)
    except EnvFileError as error:
        parser.error(str(error))
    try:
        config = HostConfig.load(args.config)
    except ValueError as error:
        parser.error(str(error))
    if args.command == "serve":
        model = None
        reasoning = None
        try:
            settings = load_external_model_settings()
            if settings is not None:
                os.environ.pop(API_KEY_ENV, None)
                model = build_external_model(settings)
                reasoning = settings.reasoning
        except HostModelConfigError as error:
            parser.error(str(error))
        with contextlib.suppress(KeyboardInterrupt):
            asyncio.run(_serve(config, model, reasoning))
        return 0
    if args.command == "session":
        return _call(config, "POST", "/v1/sessions", {})
    if args.command == "run":
        request_id = args.request_id or f"cli-{uuid4().hex}"
        return _call(
            config,
            "POST",
            "/v1/runs",
            {
                "session_id": args.session_id,
                "client_request_id": request_id,
                "input": args.input,
            },
            client_request_id=request_id,
        )
    if args.command == "status":
        path = f"/v1/sessions/{quote(args.session_id, safe='')}/runs"
        return _call(config, "GET", path, None)
    if args.command == "events":
        path = (
            f"/v1/sessions/{quote(args.session_id, safe='')}/runs/"
            f"{quote(args.run_id, safe='')}/events?after={args.after}"
        )
        return _call(config, "GET", path, None)
    if args.command == "cancel":
        return _call(
            config,
            "POST",
            f"/v1/runs/{quote(args.run_id, safe='')}/cancel",
            {
                "session_id": args.session_id,
                "command_id": args.command_id,
                "expected_state_version": args.expected_state_version,
            },
        )
    if args.command == "approve":
        return _call(
            config,
            "POST",
            f"/v1/runs/{quote(args.run_id, safe='')}/approve",
            {
                "session_id": args.session_id,
                "approval_id": args.approval_id,
                "command_id": args.command_id,
                "expected_state_version": args.expected_state_version,
                "decision": args.decision,
            },
        )
    if args.command == "resume":
        return _call(
            config,
            "POST",
            f"/v1/runs/{quote(args.run_id, safe='')}/resume",
            {
                "session_id": args.session_id,
                "client_request_id": args.request_id,
                "input": args.input,
            },
        )
    if args.command == "reconcile":
        output = None
        if args.output_json is not None:
            try:
                output = json.loads(args.output_json)
            except json.JSONDecodeError as error:
                parser.error(f"--output-json must be valid JSON: {error}")
            if not isinstance(output, dict):
                parser.error("--output-json must contain a JSON object")
        body: dict[str, object] = {
            "session_id": args.session_id,
            "client_request_id": args.request_id,
            "input": args.input,
            "command_id": args.command_id,
            "expected_state_version": args.expected_state_version,
        }
        if args.outcome is not None:
            body["outcome"] = args.outcome
        if output is not None:
            body["output"] = output
        return _call(
            config,
            "POST",
            f"/v1/runs/{quote(args.run_id, safe='')}/reconcile",
            body,
        )
    parser.error("unknown command")


if __name__ == "__main__":
    raise SystemExit(main())
