"""Loopback-only authenticated control API; every command enters SessionService."""

from __future__ import annotations

import asyncio
import hmac
import json
import threading
from collections.abc import Callable, Mapping
from dataclasses import dataclass
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from typing import Any
from urllib.parse import parse_qs, unquote, urlsplit

from harness_adapters.observability.sinks import JSONLTraceSink
from harness_application.identity import AuthenticatedIdentity
from harness_application.sessions.run_admission import RunCapacityExceeded
from harness_application.sessions.service import (
    ExecutionUnavailable,
    SessionAccessDenied,
    SessionAdmissionFailed,
    SessionRunView,
    SessionService,
)
from harness_core.contracts.approval import ApprovalDecision
from harness_core.contracts.events import public_event
from harness_core.contracts.execution import PermissionMode, RunRequest, RunState, UserInput
from harness_core.contracts.reconciliation import ReconciliationOutcome
from harness_core.observability.metrics import project_run_metrics
from harness_core.observability.projection import project_run_trace
from harness_core.ports.admission import AdmissionUnavailable
from harness_core.runtime.admission import SessionBusy
from harness_core.runtime.approval import ApprovalCommandError, ApprovalReplayConflict
from harness_core.runtime.commands import CommandReplayConflict, CommandVersionConflict
from harness_core.runtime.engine import RunOutcome
from harness_core.state.recovery import RecoveryError

LOOPBACK_HOST = "127.0.0.1"
MAX_CONTROL_REQUEST_BYTES = 65_536
MAX_CONTROL_RESPONSE_BYTES = 262_144
MAX_EVENT_PAGE_SIZE = 64
MAX_STATUS_RUNS = 100
MAX_STATUS_STEPS = 64
MAX_SERVER_WORKERS = 16


@dataclass(frozen=True, slots=True)
class ControlResponse:
    status_code: int
    body: dict[str, Any]


class _InvalidRequest(ValueError):
    pass


class HostControlAPI:
    """Command surface with identity supplied only by trusted host configuration."""

    def __init__(
        self,
        *,
        identity: AuthenticatedIdentity,
        sessions: SessionService,
        trace_sink: JSONLTraceSink,
        health: Callable[[], Mapping[str, Any]] | None = None,
        capacity: Callable[[], Mapping[str, Any]] | None = None,
    ) -> None:
        self._identity = identity
        self._sessions = sessions
        self._trace_sink = trace_sink
        self._health = health
        self._capacity = capacity

    async def dispatch(
        self,
        method: str,
        target: str,
        body: Mapping[str, Any] | None = None,
    ) -> ControlResponse:
        try:
            return await self._dispatch(method.upper(), target, body)
        except _InvalidRequest:
            return ControlResponse(400, {"error": "invalid_request"})
        except RunCapacityExceeded as error:
            return ControlResponse(429, dict(error.to_body()))
        except SessionAccessDenied:
            return ControlResponse(404, {"error": "not_found"})
        except SessionBusy:
            return ControlResponse(409, {"error": "run_busy"})
        except SessionAdmissionFailed:
            return ControlResponse(409, {"error": "admission_failed"})
        except ExecutionUnavailable:
            return ControlResponse(503, {"error": "execution_unavailable"})
        except AdmissionUnavailable:
            return ControlResponse(409, {"error": "admission_unavailable"})
        except (CommandReplayConflict, CommandVersionConflict):
            return ControlResponse(409, {"error": "command_conflict"})
        except (ApprovalCommandError, ApprovalReplayConflict):
            return ControlResponse(409, {"error": "approval_conflict"})
        except RecoveryError:
            return ControlResponse(409, {"error": "reconciliation_required"})
        except (TypeError, ValueError):
            return ControlResponse(400, {"error": "invalid_request"})
        except Exception:
            return ControlResponse(500, {"error": "internal_error"})

    async def _dispatch(
        self,
        method: str,
        target: str,
        body: Mapping[str, Any] | None,
    ) -> ControlResponse:
        parsed = urlsplit(target)
        parts = [unquote(part) for part in parsed.path.strip("/").split("/") if part]
        query = parse_qs(parsed.query, keep_blank_values=True)

        if method == "GET" and parts == ["v1", "health"]:
            _require_query(query, allowed=set())
            snapshot: dict[str, Any] = {}
            if self._health is not None:
                snapshot.update(dict(self._health()))
            if self._capacity is not None:
                snapshot["capacity"] = dict(self._capacity())
            if self._health is None:
                return ControlResponse(200, {"healthy": True, "reason": "unobserved", **snapshot})
            healthy = snapshot.get("healthy") is True
            return ControlResponse(200 if healthy else 503, snapshot)

        if method == "GET" and parts == ["v1", "runs", "active"]:
            _require_query(query, allowed={"limit"})
            limit = _query_integer(query, "limit", default=100)
            if limit < 1 or limit > MAX_STATUS_RUNS:
                raise _InvalidRequest("invalid limit")
            views = await self._sessions.list_owned_active_runs(self._identity, limit=limit)
            return ControlResponse(
                200,
                {
                    "runs": [_run_view(view) for view in views],
                    "truncated": len(views) >= limit,
                },
            )

        if method == "POST" and parts == ["v1", "sessions"]:
            _require_fields(body, allowed=set())
            session = self._sessions.create_session(self._identity)
            return ControlResponse(201, {"session_id": session.session_id})

        if method == "POST" and parts == ["v1", "runs"]:
            request_body = _require_fields(
                body,
                allowed={"session_id", "client_request_id", "input", "permission_mode"},
                required={"session_id", "client_request_id", "input"},
            )
            request = _make_run_request(request_body)
            outcome = await self._sessions.run(self._identity, request)
            return ControlResponse(200, self._outcome_body(outcome))

        if (
            method == "POST"
            and len(parts) == 5
            and parts[:2] == ["v1", "runs"]
            and parts[3:] == ["admission", "fail"]
        ):
            _require_fields(body, allowed=set())
            admission = await self._sessions.fail_admission(self._identity, parts[2])
            return ControlResponse(
                200,
                {
                    "run_id": admission.run_id,
                    "admission_phase": admission.phase.value,
                    "failure_code": admission.failure_code,
                },
            )

        if (
            method == "GET"
            and len(parts) == 4
            and parts[:2] == ["v1", "sessions"]
            and parts[3] == "runs"
        ):
            _require_query(query, allowed=set())
            views = await self._sessions.list_runs(self._identity, parts[2])
            selected = views[-MAX_STATUS_RUNS:]
            return ControlResponse(
                200,
                {
                    "runs": [_run_view(view) for view in selected],
                    "truncated": len(views) > len(selected),
                },
            )

        if (
            method == "GET"
            and len(parts) == 6
            and parts[:2] == ["v1", "sessions"]
            and parts[3] == "runs"
            and parts[5] == "events"
        ):
            _require_query(query, allowed={"after", "limit"})
            after = _query_integer(query, "after", default=0)
            limit = min(
                _query_integer(query, "limit", default=MAX_EVENT_PAGE_SIZE),
                MAX_EVENT_PAGE_SIZE,
            )
            events = await self._sessions.list_events(
                self._identity,
                parts[2],
                parts[4],
                after=after,
                limit=limit + 1,
            )
            page, next_after = _event_page(events, after, limit=limit)
            return ControlResponse(
                200,
                {"events": page, "next_after": next_after, "has_more": next_after is not None},
            )

        if (
            method == "POST"
            and len(parts) == 4
            and parts[:2] == ["v1", "runs"]
            and parts[3] == "cancel"
        ):
            request_body = _require_fields(
                body,
                allowed={"session_id", "command_id", "expected_state_version"},
                required={"session_id", "command_id", "expected_state_version"},
            )
            state = await self._sessions.cancel_run(
                self._identity,
                parts[2],
                command_id=_string(request_body["command_id"]),
                expected_state_version=_integer(request_body["expected_state_version"], minimum=1),
            )
            return ControlResponse(200, _state_body(state))

        if (
            method == "POST"
            and len(parts) == 4
            and parts[:2] == ["v1", "runs"]
            and parts[3] == "pause"
        ):
            request_body = _require_fields(
                body,
                allowed={"session_id", "command_id", "expected_state_version"},
                required={"session_id", "command_id", "expected_state_version"},
            )
            state = await self._sessions.pause_run(
                self._identity,
                parts[2],
                command_id=_string(request_body["command_id"]),
                expected_state_version=_integer(request_body["expected_state_version"], minimum=1),
            )
            return ControlResponse(200, _state_body(state))

        if (
            method == "POST"
            and len(parts) == 4
            and parts[:2] == ["v1", "runs"]
            and parts[3] == "approve"
        ):
            request_body = _require_fields(
                body,
                allowed={
                    "session_id",
                    "approval_id",
                    "command_id",
                    "expected_state_version",
                    "decision",
                },
                required={
                    "session_id",
                    "approval_id",
                    "command_id",
                    "expected_state_version",
                    "decision",
                },
            )
            receipt = await self._sessions.approve_run(
                self._identity,
                parts[2],
                approval_id=_string(request_body["approval_id"]),
                command_id=_string(request_body["command_id"]),
                expected_state_version=_integer(request_body["expected_state_version"], minimum=1),
                decision=ApprovalDecision(_string(request_body["decision"])),
            )
            return ControlResponse(200, receipt.to_dict())

        if (
            method == "POST"
            and len(parts) == 4
            and parts[:2] == ["v1", "runs"]
            and parts[3] == "resume"
        ):
            request_body = _require_fields(
                body,
                allowed={"session_id", "client_request_id", "input"},
                required={"session_id", "client_request_id", "input"},
            )
            outcome = await self._sessions.resume_run(
                self._identity,
                parts[2],
                _make_run_request(request_body),
            )
            return ControlResponse(200, self._outcome_body(outcome))

        if (
            method == "POST"
            and len(parts) == 4
            and parts[:2] == ["v1", "runs"]
            and parts[3] == "reconcile"
        ):
            request_body = _require_fields(
                body,
                allowed={
                    "session_id",
                    "client_request_id",
                    "input",
                    "command_id",
                    "expected_state_version",
                    "outcome",
                    "output",
                },
                required={
                    "session_id",
                    "client_request_id",
                    "input",
                    "command_id",
                    "expected_state_version",
                },
            )
            output = request_body.get("output")
            if output is not None and not isinstance(output, Mapping):
                raise _InvalidRequest
            raw_outcome = request_body.get("outcome")
            outcome_value = (
                None if raw_outcome is None else ReconciliationOutcome(_string(raw_outcome))
            )
            outcome = await self._sessions.reconcile_run(
                self._identity,
                parts[2],
                _make_run_request(request_body),
                command_id=_string(request_body["command_id"]),
                expected_state_version=_integer(request_body["expected_state_version"], minimum=1),
                outcome=outcome_value,
                output=output,
            )
            return ControlResponse(200, self._outcome_body(outcome))

        if method not in {"GET", "POST"}:
            return ControlResponse(405, {"error": "method_not_allowed"})
        return ControlResponse(404, {"error": "not_found"})

    def _outcome_body(self, outcome: RunOutcome) -> dict[str, Any]:
        observed = True
        try:
            self._trace_sink.write(
                project_run_trace(outcome),
                project_run_metrics(outcome),
            )
        except OSError:
            observed = False
        answer = outcome.final_answer
        result = outcome.result
        return {
            "run_id": outcome.state.run_id,
            "status": outcome.state.status.value,
            "state_version": outcome.state.state_version,
            "permission_mode": outcome.state.permission_mode.value,
            "pending_approval_ref": outcome.state.pending_approval_ref,
            "pending_invocation_ref": outcome.state.pending_invocation_ref,
            "safe_error_code": None if result is None else result.safe_error_code,
            "final_disposition": None if answer is None else answer.disposition.value,
            "final_answer": None if answer is None else answer.content,
            "observability_status": "written" if observed else "write_failed",
        }


def _make_run_request(body: Mapping[str, Any]) -> RunRequest:
    text = _string(body["input"])
    request_id = _string(body["client_request_id"])
    try:
        permission_mode = PermissionMode(body.get("permission_mode", "manual"))
    except (TypeError, ValueError):
        raise _InvalidRequest from None
    return RunRequest(
        session_id=_string(body["session_id"]),
        input=UserInput(text=text, input_ref=f"input:{request_id}"),
        agent_profile_ref="harness-local-v1",
        client_request_id=request_id,
        permission_mode=permission_mode,
    )


def _require_fields(
    body: Mapping[str, Any] | None,
    *,
    allowed: set[str],
    required: set[str] | None = None,
) -> Mapping[str, Any]:
    if not isinstance(body, Mapping):
        raise _InvalidRequest
    if set(body) - allowed or (required is not None and required - set(body)):
        raise _InvalidRequest
    return body


def _require_query(query: Mapping[str, list[str]], *, allowed: set[str]) -> None:
    if set(query) - allowed or any(len(values) != 1 for values in query.values()):
        raise _InvalidRequest


def _query_integer(query: Mapping[str, list[str]], key: str, *, default: int) -> int:
    values = query.get(key)
    if values is None:
        return default
    try:
        value = int(values[0])
    except ValueError as error:
        raise _InvalidRequest from error
    if value < 0:
        raise _InvalidRequest
    return value


def _string(value: object) -> str:
    if not isinstance(value, str) or not value.strip():
        raise _InvalidRequest
    return value


def _integer(value: object, *, minimum: int) -> int:
    if type(value) is not int or value < minimum:
        raise _InvalidRequest
    return value


def _run_view(view: SessionRunView) -> dict[str, Any]:
    state = view.state
    if state is None:
        phase = view.admission_phase
        return {
            "run_id": view.run_id,
            "status": "admission_unknown" if phase is None else phase.value,
            "admission_phase": None if phase is None else phase.value,
            "admission_failure_code": view.admission_failure_code,
            "steps": [],
            "steps_truncated": False,
        }
    return {
        "run_id": state.run_id,
        "status": state.status.value,
        "state_version": state.state_version,
        "current_step_id": state.current_step_id,
        "last_durable_sequence": state.last_durable_sequence,
        "permission_mode": state.permission_mode.value,
        "pending_invocation_ref": state.pending_invocation_ref,
        "pending_approval_ref": state.pending_approval_ref,
        "terminal_error": state.terminal_error,
        "steps": [
            {"step_id": step.step_id, "kind": step.kind.value, "status": step.status.value}
            for step in view.steps[-MAX_STATUS_STEPS:]
        ],
        "steps_truncated": len(view.steps) > MAX_STATUS_STEPS,
    }


def _state_body(state: RunState) -> dict[str, Any]:
    return {
        "run_id": state.run_id,
        "status": state.status.value,
        "state_version": state.state_version,
        "current_step_id": state.current_step_id,
        "last_durable_sequence": state.last_durable_sequence,
        "permission_mode": state.permission_mode.value,
        "pending_invocation_ref": state.pending_invocation_ref,
        "pending_approval_ref": state.pending_approval_ref,
        "terminal_error": state.terminal_error,
    }


def _event_page(
    events: tuple[Any, ...],
    after: int,
    *,
    limit: int = MAX_EVENT_PAGE_SIZE,
) -> tuple[list[dict[str, Any]], int | None]:
    page: list[dict[str, Any]] = []
    encoded_size = 0
    candidates = [
        event for event in events if event.sequence is not None and event.sequence > after
    ]
    if not candidates:
        return page, None
    for event in candidates:
        projected = public_event(event).to_dict()
        size = len(json.dumps(projected, ensure_ascii=False, separators=(",", ":")).encode("utf-8"))
        if len(page) >= limit or encoded_size + size > MAX_CONTROL_RESPONSE_BYTES // 2:
            return page, (page[-1]["sequence"] if page else after)
        page.append(projected)
        encoded_size += size
    if len(candidates) > len(page):
        return page, page[-1]["sequence"]
    return page, None


def authorized_bearer(header: str | None, token: str) -> bool:
    prefix = "Bearer "
    if header is None or not header.startswith(prefix):
        return False
    supplied = header[len(prefix) :]
    return bool(supplied) and hmac.compare_digest(supplied, token)


class _BoundedHTTPServer(ThreadingHTTPServer):
    request_queue_size = 8
    # Drain active API commands before Host.close releases SQLite connections.
    daemon_threads = False
    block_on_close = True

    def __init__(self, address: tuple[str, int], handler: type[BaseHTTPRequestHandler]) -> None:
        self._worker_slots = threading.BoundedSemaphore(MAX_SERVER_WORKERS)
        super().__init__(address, handler)

    def process_request(self, request: Any, client_address: Any) -> None:
        if not self._worker_slots.acquire(blocking=False):
            self.shutdown_request(request)
            return
        try:
            super().process_request(request, client_address)
        except BaseException:
            self._worker_slots.release()
            raise

    def process_request_thread(self, request: Any, client_address: Any) -> None:
        try:
            super().process_request_thread(request, client_address)
        finally:
            self._worker_slots.release()


class ControlAPIServer:
    """Bounded-thread HTTP shell around HostControlAPI, fixed to IPv4 loopback."""

    def __init__(
        self,
        api: HostControlAPI,
        *,
        token: str,
        loop: asyncio.AbstractEventLoop,
        port: int,
    ) -> None:
        handler = _handler_for(api, token, loop)
        self._server = _BoundedHTTPServer((LOOPBACK_HOST, port), handler)

    @property
    def address(self) -> tuple[str, int]:
        host, port = self._server.server_address[:2]
        return str(host), int(port)

    async def serve_forever(self) -> None:
        await asyncio.to_thread(self._server.serve_forever, 0.2)

    async def shutdown(self) -> None:
        await asyncio.to_thread(self._server.shutdown)
        await asyncio.to_thread(self._server.server_close)


def _handler_for(
    api: HostControlAPI,
    token: str,
    loop: asyncio.AbstractEventLoop,
) -> type[BaseHTTPRequestHandler]:
    class Handler(BaseHTTPRequestHandler):
        protocol_version = "HTTP/1.1"

        def setup(self) -> None:
            super().setup()
            self.connection.settimeout(15)

        def do_GET(self) -> None:
            self._handle("GET")

        def do_POST(self) -> None:
            self._handle("POST")

        def log_message(self, _format: str, *_args: object) -> None:
            return

        def _handle(self, method: str) -> None:
            if not authorized_bearer(self.headers.get("Authorization"), token):
                self._send(401, {"error": "unauthorized"})
                return
            body: Mapping[str, Any] | None = None
            if method == "POST":
                body = self._read_body()
                if body is None:
                    return
            try:
                response = asyncio.run_coroutine_threadsafe(
                    api.dispatch(method, self.path, body), loop
                ).result()
            except Exception:
                self._send(500, {"error": "internal_error"})
                return
            self._send(response.status_code, response.body)

        def _read_body(self) -> Mapping[str, Any] | None:
            if self.headers.get("Transfer-Encoding") is not None:
                self._send(400, {"error": "invalid_request"})
                return None
            if len(self.headers.get_all("Content-Length", [])) != 1:
                self._send(400, {"error": "invalid_request"})
                return None
            if self.headers.get_content_type() != "application/json":
                self._send(415, {"error": "unsupported_media_type"})
                return None
            try:
                length = int(self.headers.get("Content-Length", ""))
            except ValueError:
                self._send(400, {"error": "invalid_request"})
                return None
            if length < 0 or length > MAX_CONTROL_REQUEST_BYTES:
                self._send(413, {"error": "request_too_large"})
                return None
            raw = self.rfile.read(length)
            if len(raw) != length:
                self._send(400, {"error": "invalid_request"})
                return None
            try:
                value = json.loads(raw.decode("utf-8"), object_pairs_hook=_unique_json_object)
            except (UnicodeDecodeError, json.JSONDecodeError, _InvalidRequest):
                self._send(400, {"error": "invalid_request"})
                return None
            if not isinstance(value, dict):
                self._send(400, {"error": "invalid_request"})
                return None
            return value

        def _send(self, status: int, body: Mapping[str, Any]) -> None:
            payload = json.dumps(
                body, ensure_ascii=False, sort_keys=True, separators=(",", ":")
            ).encode("utf-8")
            if len(payload) > MAX_CONTROL_RESPONSE_BYTES:
                status = 500
                payload = b'{"error":"response_too_large"}'
            try:
                self.send_response(status)
                self.send_header("Content-Type", "application/json; charset=utf-8")
                self.send_header("Content-Length", str(len(payload)))
                self.send_header("Cache-Control", "no-store")
                self.send_header("Connection", "close")
                self.end_headers()
                self.wfile.write(payload)
            except OSError:
                self.close_connection = True
            else:
                self.close_connection = True

    return Handler


def _unique_json_object(pairs: list[tuple[str, object]]) -> dict[str, object]:
    result: dict[str, object] = {}
    for key, value in pairs:
        if key in result:
            raise _InvalidRequest
        result[key] = value
    return result


__all__ = [
    "ControlAPIServer",
    "ControlResponse",
    "HostControlAPI",
    "LOOPBACK_HOST",
    "MAX_CONTROL_REQUEST_BYTES",
    "MAX_CONTROL_RESPONSE_BYTES",
    "MAX_SERVER_WORKERS",
    "authorized_bearer",
]
