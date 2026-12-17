"""Read-only HTTP surface for the Harness Run Inspector (RI3).

The routes only expose projections produced by :class:`RunInspectorService`
from committed Journal facts. Every request re-resolves the trusted identity;
the per-Run event stream re-verifies scoped authorization on every poll, emits
only allowlisted Trace payloads and never writes Journal or Transcript state.
"""

from __future__ import annotations

import asyncio
import json
import time
from collections.abc import AsyncIterator, Callable, Mapping
from typing import Any

from starlette.exceptions import HTTPException
from starlette.requests import Request
from starlette.responses import JSONResponse, Response, StreamingResponse
from starlette.routing import Route

from harness_application.identity import AuthenticatedIdentity
from harness_application.sessions.service import SessionAccessDenied
from harness_host.run_inspector import (
    InspectorCursorError,
    InspectorDebugForbidden,
    InspectorInvalidThrough,
    InspectorPayloadNotFound,
    InspectorPayloadUnavailable,
    InspectorRunNotFound,
    InspectorSnapshotRequired,
    InspectorThroughOutOfRetention,
    RunInspectorService,
)

IdentityResolver = Callable[[Request], AuthenticatedIdentity]
InspectorProvider = Callable[[], RunInspectorService | None]

INSPECTOR_EVENT_PAGE_SIZE = 200
INSPECTOR_WATERMARK_INTERVAL = 5.0
INSPECTOR_HEARTBEAT_INTERVAL = 10.0
_TERMINAL_EXECUTION_STATES = frozenset({"succeeded", "failed", "cancelled", "timed_out"})
_NO_STORE_HEADERS = {"Cache-Control": "no-store", "X-Accel-Buffering": "no"}


def _error(code: str, status: int) -> JSONResponse:
    return JSONResponse({"error": {"code": code}}, status_code=status, headers=_NO_STORE_HEADERS)


def _handle_error(error: Exception) -> Response:
    if isinstance(error, HTTPException):
        detail = str(error.detail)
        return _error(detail, error.status_code)
    if isinstance(error, (InspectorRunNotFound, SessionAccessDenied)):
        # Unauthorized and absent are indistinguishable on purpose.
        return _error("not_found", 404)
    if isinstance(error, InspectorCursorError):
        return _error("invalid_cursor", 400)
    if isinstance(error, (InspectorInvalidThrough, InspectorThroughOutOfRetention)):
        return _error(error.code, 400)
    if isinstance(error, InspectorSnapshotRequired):
        return _error("snapshot_required", 409)
    if isinstance(error, InspectorPayloadNotFound):
        return _error("capture_not_found", 404)
    if isinstance(error, InspectorDebugForbidden):
        return _error(error.code, 403)
    if isinstance(error, InspectorPayloadUnavailable):
        return _error(error.code, 410)
    if isinstance(error, (ValueError, TypeError, KeyError)):
        return _error("invalid_request", 400)
    return _error("internal_error", 500)


def _optional_int(
    request: Request, name: str, *, minimum: int = 0, maximum: int | None = None
) -> int | None:
    raw = request.query_params.get(name)
    if raw is None:
        return None
    if not raw.isdecimal():
        raise InspectorCursorError("invalid_cursor")
    value = int(raw)
    if value < minimum or (maximum is not None and value > maximum):
        raise InspectorCursorError("invalid_cursor")
    return value


def _optional_through(request: Request) -> int | None:
    """Parse the optional 1-based inclusive replay bound."""

    raw = request.query_params.get("through")
    if raw is None:
        return None
    if not raw.isdecimal():
        raise InspectorInvalidThrough("through must be a positive integer")
    value = int(raw)
    if value < 1:
        raise InspectorInvalidThrough("through must be a positive integer")
    return value


def _frame(event_name: str, frame_id: str | None, payload: Mapping[str, Any]) -> str:
    lines: list[str] = []
    if frame_id is not None:
        lines.append(f"id: {frame_id}")
    lines.append(f"event: {event_name}")
    lines.append("data: " + json.dumps(dict(payload), sort_keys=True, separators=(",", ":")))
    return "\n".join(lines) + "\n\n"


def _evidence_sequences(item: Any) -> frozenset[int]:
    sequences: set[int] = set()
    for evidence in getattr(item, "evidence", ()):
        if not isinstance(evidence, Mapping):
            continue
        if evidence.get("source") != "journal_event":
            continue
        sequence = evidence.get("sequence")
        if isinstance(sequence, int):
            sequences.add(sequence)
    return frozenset(sequences)


def _touched(items: tuple[Any, ...], sequence: int) -> list[Any]:
    return [item for item in items if sequence in _evidence_sequences(item)]


async def _inspector_stream(
    request: Request,
    service: RunInspectorService,
    *,
    identity_resolver: IdentityResolver,
    session_id: str,
    run_id: str,
    token: str,
) -> AsyncIterator[str]:
    last_watermark = 0.0
    last_heartbeat = time.monotonic()
    while True:
        if await request.is_disconnected():
            return
        try:
            actor = identity_resolver(request)
            page = await service.events(
                actor,
                session_id=session_id,
                run_id=run_id,
                after=token,
                limit=INSPECTOR_EVENT_PAGE_SIZE,
            )
            mark = await service.watermark(actor, session_id=session_id, run_id=run_id)
        except InspectorSnapshotRequired:
            yield _frame("snapshot_required", None, {"reason": "snapshot_required"})
            return
        except (InspectorCursorError, InspectorRunNotFound, SessionAccessDenied, HTTPException):
            return
        now = time.monotonic()
        if page.events:
            for index, event in enumerate(page.events):
                operations = (
                    page.operation_upserts
                    if index == 0
                    else tuple(_touched(page.operation_upserts, int(event.sequence or 0)))
                )
                relations = (
                    page.relation_upserts
                    if index == 0
                    else tuple(_touched(page.relation_upserts, int(event.sequence or 0)))
                )
                cursor = service.issue_replay_cursor(
                    actor,
                    run_id=run_id,
                    after_sequence=int(event.sequence or 0),
                    generation=page.generation,
                )
                yield _frame(
                    "trace.event",
                    cursor.token,
                    {
                        "schema_version": page.to_dict()["schema_version"],
                        "event": event.to_dict(),
                        "operation_upserts": [item.to_dict() for item in operations],
                        "relation_upserts": [item.to_dict() for item in relations],
                        "through_sequence": page.through_sequence,
                    },
                )
            token = page.next_cursor.token
            last_watermark = now
            yield _frame("trace.watermark", None, mark.to_dict())
            if mark.run.execution_state in _TERMINAL_EXECUTION_STATES:
                yield _frame("stream.end", None, {"through_sequence": mark.through_sequence})
                return
            continue
        if mark.run.execution_state in _TERMINAL_EXECUTION_STATES:
            yield _frame("trace.watermark", None, mark.to_dict())
            yield _frame("stream.end", None, {"through_sequence": mark.through_sequence})
            return
        if now - last_watermark >= INSPECTOR_WATERMARK_INTERVAL:
            last_watermark = now
            yield _frame("trace.watermark", None, mark.to_dict())
        if now - last_heartbeat >= INSPECTOR_HEARTBEAT_INTERVAL:
            last_heartbeat = now
            yield ": keep-alive\n\n"
        await asyncio.sleep(0.25)


def create_inspector_routes(
    *,
    inspector: InspectorProvider,
    identity: IdentityResolver,
    unavailable_code: str = "inspector_unavailable",
) -> list[Route]:
    """Build the read-only Inspector routes for the Browser Agent app."""

    def service() -> RunInspectorService:
        resolved = inspector()
        if resolved is None:
            raise HTTPException(503, unavailable_code)
        return resolved

    async def list_runs(request: Request) -> Response:
        try:
            actor = identity(request)
            allowed = {"limit", "cursor", "state", "q", "since", "until"}
            if set(request.query_params) - allowed:
                return _error("invalid_request", 400)
            limit = _optional_int(request, "limit", minimum=1, maximum=100)
            cursor = request.query_params.get("cursor") or None
            page = await service().list_runs(
                actor,
                limit=50 if limit is None else limit,
                cursor=cursor,
                state=request.query_params.get("state") or None,
                query=request.query_params.get("q"),
                since=request.query_params.get("since"),
                until=request.query_params.get("until"),
            )
            return JSONResponse(page.to_dict(), headers=_NO_STORE_HEADERS)
        except Exception as error:
            return _handle_error(error)

    async def run_snapshot(request: Request) -> Response:
        try:
            actor = identity(request)
            allowed = {"page_size", "through", "page_token"}
            if set(request.query_params) - allowed:
                return _error("invalid_request", 400)
            page_size = _optional_int(request, "page_size", minimum=1, maximum=200)
            snapshot = await service().snapshot(
                actor,
                session_id=str(request.path_params["session_id"]),
                run_id=str(request.path_params["run_id"]),
                page_size=200 if page_size is None else page_size,
                through=_optional_through(request),
                page_token=request.query_params.get("page_token") or None,
            )
            return JSONResponse(snapshot.to_dict(), headers=_NO_STORE_HEADERS)
        except Exception as error:
            return _handle_error(error)

    async def run_events(request: Request) -> Response:
        try:
            actor = identity(request)
            allowed = {"after", "through", "limit", "page_token"}
            if set(request.query_params) - allowed:
                return _error("invalid_request", 400)
            limit = _optional_int(request, "limit", minimum=1, maximum=1000)
            through = _optional_through(request)
            after = request.query_params.get("after") or None
            page_token = request.query_params.get("page_token") or None
            page = await service().events(
                actor,
                session_id=str(request.path_params["session_id"]),
                run_id=str(request.path_params["run_id"]),
                after=after,
                through=through,
                limit=200 if limit is None else limit,
                page_token=page_token,
            )
            return JSONResponse(page.to_dict(), headers=_NO_STORE_HEADERS)
        except Exception as error:
            return _handle_error(error)

    async def run_payloads(request: Request) -> Response:
        try:
            actor = identity(request)
            descriptors = await service().payload_descriptors(
                actor,
                session_id=str(request.path_params["session_id"]),
                run_id=str(request.path_params["run_id"]),
            )
            return JSONResponse(descriptors.to_dict(), headers=_NO_STORE_HEADERS)
        except Exception as error:
            return _handle_error(error)

    async def run_payload_audit(request: Request) -> Response:
        try:
            actor = identity(request)
            page = await service().payload_audit(
                actor,
                session_id=str(request.path_params["session_id"]),
                run_id=str(request.path_params["run_id"]),
            )
            return JSONResponse(page.to_dict(), headers=_NO_STORE_HEADERS)
        except Exception as error:
            return _handle_error(error)

    async def run_payload(request: Request) -> Response:
        try:
            actor = identity(request)
            body = await service().payload(
                actor,
                session_id=str(request.path_params["session_id"]),
                run_id=str(request.path_params["run_id"]),
                slot_id=str(request.path_params["slot_id"]),
            )
            return JSONResponse(body.to_dict(), headers=_NO_STORE_HEADERS)
        except Exception as error:
            return _handle_error(error)

    async def run_context_diff(request: Request) -> Response:
        try:
            actor = identity(request)
            return JSONResponse(
                await service().context_diff(
                    actor,
                    session_id=str(request.path_params["session_id"]),
                    run_id=str(request.path_params["run_id"]),
                    before_slot=str(request.query_params.get("before_slot", "")),
                    after_slot=str(request.query_params.get("after_slot", "")),
                ),
                headers=_NO_STORE_HEADERS,
            )
        except Exception as error:
            return _handle_error(error)

    async def run_diagnostics(request: Request) -> Response:
        try:
            actor = identity(request)
            page = await service().lifecycle_diagnostics(
                actor,
                session_id=str(request.path_params["session_id"]),
                run_id=str(request.path_params["run_id"]),
            )
            return JSONResponse(page.to_dict(), headers=_NO_STORE_HEADERS)
        except Exception as error:
            return _handle_error(error)

    async def run_health(request: Request) -> Response:
        try:
            actor = identity(request)
            report = await service().health(
                actor,
                session_id=str(request.path_params["session_id"]),
                run_id=str(request.path_params["run_id"]),
            )
            return JSONResponse(report.to_dict(), headers=_NO_STORE_HEADERS)
        except Exception as error:
            return _handle_error(error)

    async def run_export(request: Request) -> Response:
        try:
            actor = identity(request)
            bundle = await service().export(
                actor,
                session_id=str(request.path_params["session_id"]),
                run_id=str(request.path_params["run_id"]),
                through=_optional_through(request),
            )
            return JSONResponse(bundle.to_dict(), headers=_NO_STORE_HEADERS)
        except Exception as error:
            return _handle_error(error)

    async def run_stream(request: Request) -> Response:
        try:
            actor = identity(request)
            resolved = service()
            if "text/event-stream" not in request.headers.get("accept", ""):
                return _error("invalid_request", 400)
            if set(request.query_params) - {"after"}:
                return _error("invalid_request", 400)
            header_token = request.headers.get("last-event-id")
            query_token = request.query_params.get("after")
            if header_token is not None and query_token is not None and header_token != query_token:
                return _error("invalid_cursor", 400)
            token = header_token if header_token is not None else query_token
            session_id = str(request.path_params["session_id"])
            run_id = str(request.path_params["run_id"])
            if not token:
                # A stream always resumes from a snapshot-issued cursor.
                return _error("snapshot_required", 409)
            # Resolve authorization and cursor validity before committing headers.
            await resolved.events(actor, session_id=session_id, run_id=run_id, after=token, limit=1)
            return StreamingResponse(
                _inspector_stream(
                    request,
                    resolved,
                    identity_resolver=identity,
                    session_id=session_id,
                    run_id=run_id,
                    token=token,
                ),
                media_type="text/event-stream",
                headers=_NO_STORE_HEADERS,
            )
        except Exception as error:
            return _handle_error(error)

    return [
        Route("/api/v2/agent/inspector/runs", list_runs, methods=["GET"]),
        Route(
            "/api/v2/agent/sessions/{session_id}/runs/{run_id}/inspector/snapshot",
            run_snapshot,
            methods=["GET"],
        ),
        Route(
            "/api/v2/agent/sessions/{session_id}/runs/{run_id}/inspector/events",
            run_events,
            methods=["GET"],
        ),
        Route(
            "/api/v2/agent/sessions/{session_id}/runs/{run_id}/inspector/payloads",
            run_payloads,
            methods=["GET"],
        ),
        Route(
            "/api/v2/agent/sessions/{session_id}/runs/{run_id}/inspector/payloads/audit",
            run_payload_audit,
            methods=["GET"],
        ),
        Route(
            "/api/v2/agent/sessions/{session_id}/runs/{run_id}/inspector/payloads/{slot_id}",
            run_payload,
            methods=["GET"],
        ),
        Route(
            "/api/v2/agent/sessions/{session_id}/runs/{run_id}/inspector/context-diff",
            run_context_diff,
            methods=["GET"],
        ),
        Route(
            "/api/v2/agent/sessions/{session_id}/runs/{run_id}/inspector/diagnostics",
            run_diagnostics,
            methods=["GET"],
        ),
        Route(
            "/api/v2/agent/sessions/{session_id}/runs/{run_id}/inspector/health",
            run_health,
            methods=["GET"],
        ),
        Route(
            "/api/v2/agent/sessions/{session_id}/runs/{run_id}/inspector/export",
            run_export,
            methods=["GET"],
        ),
        Route(
            "/api/v2/agent/sessions/{session_id}/runs/{run_id}/inspector/stream",
            run_stream,
            methods=["GET"],
        ),
    ]


__all__ = ["create_inspector_routes"]
