from __future__ import annotations

import asyncio
import base64
import contextlib
import hashlib
import hmac
import json
import logging
import re
import time
from collections import OrderedDict
from collections.abc import AsyncIterator, Awaitable, Callable, Mapping
from dataclasses import replace
from typing import TYPE_CHECKING, Any

from starlette.exceptions import HTTPException
from starlette.requests import Request
from starlette.responses import JSONResponse, Response, StreamingResponse
from starlette.routing import Route

from harness_adapters.model.credentials import use_model_credential
from harness_adapters.model.targets import (
    ModelTarget,
    model_target_from_payload,
    use_model_target,
)
from harness_application.identity import AuthenticatedIdentity
from harness_application.sessions.reference_resolution import (
    MessageReferenceRejected,
    ReferenceStatus,
)
from harness_application.sessions.run_admission import RunCapacityExceeded
from harness_application.sessions.service import (
    RetryRejected,
    SessionAccessDenied,
    SessionService,
)
from harness_application.sessions.titles import TitleGenerationError, TitleNotReady
from harness_application.sessions.transcript import RetryAttemptConflict
from harness_core.contracts.approval import (
    ApprovalCommandReceipt,
    ApprovalDecision,
    approval_projection,
)
from harness_core.contracts.codec import ContractValidationError
from harness_core.contracts.events import EventEnvelope, public_event
from harness_core.contracts.execution import (
    TERMINAL_RUN_STATUSES,
    RunRequest,
    RunStatus,
    UserInput,
)
from harness_core.contracts.interaction import UserInputAnswer, question_projection
from harness_core.contracts.message_input import (
    ATTACHMENT_REFERENCE_TYPES,
    UI_SELECTION_REFERENCE_TYPES,
    reference_item_from_dict,
    reference_items_to_dict,
)
from harness_core.contracts.reasoning import (
    ReasoningSelection,
    ReasoningSelectionInvalid,
    ReasoningSelectionUnsupported,
    available_selections,
    parse_reasoning_selection,
    selection_supported,
)
from harness_core.contracts.rich_output import (
    GENUI_SUPPORTED_SPEC_VERSIONS,
)
from harness_core.contracts.rich_output_v3 import (
    GENUI_V3_SUPPORTED_SPEC_VERSIONS,
    RICH_V3_SPEC_VERSION,
    genui_v3_run_option_for,
)
from harness_core.contracts.web_retrieval import parse_web_retrieval_options
from harness_core.ports.admission import AdmissionUnavailable
from harness_core.runtime.admission import IdempotencyConflict, SessionBusy
from harness_core.runtime.approval import ApprovalCommandError, ApprovalReplayConflict
from harness_core.runtime.commands import (
    CommandReplayConflict,
    CommandRunNotFound,
    CommandVersionConflict,
)
from harness_core.runtime.interaction import (
    UserInputCommandError,
    UserInputQuestionNotFound,
)
from harness_core.state.recovery import RecoveryError
from harness_host.model_probe import (
    ModelProbeError,
    probe_model_target,
    probe_model_tool_call,
)
from otakuneko_backend.background_model import BackgroundModelAuthorizations
from otakuneko_backend.browser_agent import BROWSER_AGENT_PROFILE_ID
from otakuneko_backend.web_retrieval_access import make_web_citation_projector
from otakuneko_backend.web_retrieval_settings import (
    WebRetrievalAgentDependencies,
    WebRetrievalAuthorizer,
)

if TYPE_CHECKING:
    from otakuneko_backend.rich_content_v3_provenance import ScheduleProvenanceProjector
    from otakuneko_backend.settings_tool_bridge import SettingsActionsProjector
    from otakuneko_backend.web_retrieval_access import (
        WebCitationProjection,
        WebCitationProjector,
    )
from otakuneko_backend.cloud_guard import CloudConcurrencyExceeded, RunConcurrencyGuard
from otakuneko_backend.trial_model import (
    TRIAL_MODEL_MAX_CONTEXT_TOKENS,
    TrialCallContext,
    TrialDisconnectWatcher,
    probe_managed_trial,
    trial_preflight,
    use_trial_context,
)
from otakuneko_services.contracts import ServiceError

IdentityResolver = Callable[[Request], AuthenticatedIdentity]
IdentityRevalidator = Callable[[], Awaitable[AuthenticatedIdentity]]
IdentityRevalidatorFactory = Callable[[Request], IdentityRevalidator]
PayloadReader = Callable[[Request], Awaitable[dict[str, Any]]]
SessionProvider = Callable[[], SessionService | None]
ModelProbeCallable = Callable[[ModelTarget, str], Awaitable[None]]
ModelToolProbeCallable = Callable[[ModelTarget, str], Awaitable[None]]
TrialModelProbeCallable = Callable[[Any, TrialCallContext], Awaitable[None]]
_SAFE_PROVIDER_ERRORS = frozenset(
    {
        "model_not_available",
        "provider_authentication_failed",
        "provider_network_failed",
        "provider_unavailable",
        "provider_stream_limit_exceeded",
        "provider_response_incomplete",
        "provider_timeout",
        "provider_transport_error",
        "provider_rate_limited",
        "provider_protocol_error",
        "provider_stream_protocol_error",
        "context_length_exceeded",
    }
)
_SAFE_TRIAL_ERRORS = frozenset(
    {
        "trial_service_disabled",
        "trial_service_paused",
        "trial_not_bound",
        "trial_account_suspended",
        "trial_quota_exhausted",
        "trial_global_budget_exhausted",
        "trial_ledger_unavailable",
    }
)
_SAFE_TERMINAL_ERRORS = (
    _SAFE_PROVIDER_ERRORS
    | _SAFE_TRIAL_ERRORS
    | {
        "context_capacity_exceeded",
        "context_recovery_exhausted",
        "budget_exhausted",
        "approval_rejected",
        "approval_revoked",
        "approval_expired",
        "internal_error",
    }
)
_BUDGET_DIMENSION_ORDER = ("model_calls", "steps", "tool_calls")
_logger = logging.getLogger(__name__)
_PROGRESS_DEDUPE_LIMIT = 2048


def _log_unexpected_error(error: BaseException) -> None:
    """Log safe diagnostic metadata without exception text, locals, or payloads."""

    tb = error.__traceback__
    last_frame = None
    while tb is not None:
        last_frame = tb.tb_frame
        tb = tb.tb_next
    if last_frame is not None:
        filename = last_frame.f_code.co_filename.rsplit("/", 1)[-1].rsplit("\\", 1)[-1]
        location = f"{last_frame.f_code.co_name}@{filename}:{last_frame.f_lineno}"
    else:
        location = "unknown"
    _logger.error(
        "agent HTTP unexpected error: type=%s module=%s location=%s",
        type(error).__name__,
        type(error).__module__,
        location,
    )


def build_web_retrieval_agent_dependencies() -> WebRetrievalAgentDependencies:
    """Compose the Harness-backed web-retrieval collaborator for full deployments."""

    return WebRetrievalAgentDependencies(citation_projector_factory=make_web_citation_projector)


def _budget_exhausted_dimension(state: Any) -> str | None:
    """Project which shared budget dimension blocked the run, from committed state only."""

    budget = state.budget_snapshot
    remaining = {
        "model_calls": budget.remaining_model_calls,
        "steps": budget.remaining_steps,
        "tool_calls": budget.remaining_tool_calls,
    }
    for dimension in _BUDGET_DIMENSION_ORDER:
        remaining_value = remaining[dimension]
        if remaining_value is not None and remaining_value <= 0:
            return dimension
    return None


def _error(code: str, status: int) -> JSONResponse:
    return JSONResponse({"error": {"code": code}}, status_code=status)


def _cursor(payload: Mapping[str, Any], key: bytes) -> str:
    raw = json.dumps(payload, sort_keys=True, separators=(",", ":")).encode("utf-8")
    signature = hmac.new(key, raw, hashlib.sha256).digest()
    return base64.urlsafe_b64encode(raw + signature).decode("ascii").rstrip("=")


_WEB_SOURCE_TOKEN_RE = re.compile(r"web-[0-9a-f]{16}")


def _transcript_cursor_offset(token: str | None, *, kind: str, owner: str, key: bytes) -> int:
    if token is None:
        return 0
    try:
        raw = base64.urlsafe_b64decode(token + "=" * (-len(token) % 4))
        payload, signature = raw[:-32], raw[-32:]
        if not hmac.compare_digest(hmac.new(key, payload, hashlib.sha256).digest(), signature):
            raise ValueError
        value = json.loads(payload)
        index = value["index"]
        if (
            value["kind"] != kind
            or value["owner"] != owner
            or type(index) is not int
            or index <= 0
            or type(value["expires"]) is not int
            or value["expires"] < time.time()
        ):
            raise ValueError
        return index
    except (ValueError, KeyError, TypeError, json.JSONDecodeError):
        raise HTTPException(400, detail="invalid_cursor") from None


def _decode_session_cursor(
    cursor: str | None, *, owner: str, key: bytes
) -> tuple[str | None, str] | None:
    if cursor is None:
        return None
    try:
        raw = base64.urlsafe_b64decode(cursor + "=" * (-len(cursor) % 4))
        payload, signature = raw[:-32], raw[-32:]
        if not hmac.compare_digest(hmac.new(key, payload, hashlib.sha256).digest(), signature):
            raise ValueError
        value = json.loads(payload)
        created_at = value["created_at"]
        session_id = value["session_id"]
        if (
            value["kind"] != "sessions"
            or value["owner"] != owner
            or (created_at is not None and not isinstance(created_at, str))
            or not isinstance(session_id, str)
            or type(value["expires"]) is not int
            or value["expires"] < time.time()
        ):
            raise ValueError
        return created_at, session_id
    except (ValueError, KeyError, TypeError, json.JSONDecodeError):
        raise HTTPException(400, detail="invalid_cursor") from None


def _cursor_index(token: str | None, *, kind: str, owner: str, count: int, key: bytes) -> int:
    if token is None:
        return 0
    try:
        raw = base64.urlsafe_b64decode(token + "=" * (-len(token) % 4))
        payload, signature = raw[:-32], raw[-32:]
        if not hmac.compare_digest(hmac.new(key, payload, hashlib.sha256).digest(), signature):
            raise ValueError
        value = json.loads(payload)
        index = value["index"]
        if (
            value["kind"] != kind
            or value["owner"] != owner
            or type(index) is not int
            or not 0 < index < count
            or type(value["expires"]) is not int
            or value["expires"] < time.time()
        ):
            raise ValueError
        return index
    except (ValueError, KeyError, TypeError, json.JSONDecodeError):
        raise HTTPException(400, detail="invalid_cursor") from None


def _page(
    values: list[dict[str, Any]],
    *,
    kind: str,
    owner: str,
    request: Request,
    key: bytes,
    limit_max: int,
    collection: str,
) -> dict[str, Any]:
    try:
        limit = int(request.query_params.get("limit", "20"))
    except ValueError:
        raise HTTPException(400, detail="invalid_request") from None
    if not 1 <= limit <= limit_max or set(request.query_params) - {"limit", "cursor"}:
        raise HTTPException(400, detail="invalid_request")
    start = _cursor_index(
        request.query_params.get("cursor"), kind=kind, owner=owner, count=len(values), key=key
    )
    result = values[start : start + limit]
    next_index = start + len(result)
    return {
        "schema_version": "1.0",
        collection: result,
        "next_cursor": (
            None
            if next_index >= len(values)
            else _cursor(
                {
                    "kind": kind,
                    "owner": owner,
                    "index": next_index,
                    "expires": int(time.time()) + 600,
                },
                key,
            )
        ),
    }


def _session_page(
    rows: list[dict[str, Any]],
    *,
    owner: str,
    request: Request,
    key: bytes,
) -> dict[str, Any]:
    try:
        limit = int(request.query_params.get("limit", "20"))
    except ValueError:
        raise HTTPException(400, detail="invalid_request") from None
    if not 1 <= limit <= 50 or set(request.query_params) - {"limit", "cursor"}:
        raise HTTPException(400, detail="invalid_request")
    cursor = request.query_params.get("cursor")
    start = 0
    if cursor is not None:
        try:
            raw = base64.urlsafe_b64decode(cursor + "=" * (-len(cursor) % 4))
            payload, signature = raw[:-32], raw[-32:]
            if not hmac.compare_digest(hmac.new(key, payload, hashlib.sha256).digest(), signature):
                raise ValueError
            value = json.loads(payload)
            created_at = value["created_at"]
            session_id = value["session_id"]
            if (
                value["kind"] != "sessions"
                or value["owner"] != owner
                or (created_at is not None and not isinstance(created_at, str))
                or not isinstance(session_id, str)
                or type(value["expires"]) is not int
                or value["expires"] < time.time()
            ):
                raise ValueError
            start = next(
                index + 1
                for index, row in enumerate(rows)
                if row["session_id"] == session_id and row["created_at"] == created_at
            )
        except (ValueError, KeyError, TypeError, StopIteration, json.JSONDecodeError):
            raise HTTPException(400, detail="invalid_cursor") from None
    items = rows[start : start + limit]
    next_index = start + len(items)
    next_cursor = None
    if next_index < len(rows) and items:
        last = items[-1]
        next_cursor = _cursor(
            {
                "kind": "sessions",
                "owner": owner,
                "created_at": last["created_at"],
                "session_id": last["session_id"],
                "expires": int(time.time()) + 600,
            },
            key,
        )
    return {"schema_version": "1.0", "items": items, "next_cursor": next_cursor}


def _view_status(view: Any, *, pending_question: Mapping[str, Any] | None = None) -> dict[str, Any]:
    state = view.state
    if state is None:
        raise ValueError("run has no committed state")
    status = state.status.value
    if status == "waiting_child":
        status = "running"
    body: dict[str, Any] = {
        "schema_version": "1.0",
        "run_id": state.run_id,
        "status": status,
        "state_version": state.state_version,
        "last_durable_sequence": state.last_durable_sequence,
        "permission_mode": state.permission_mode.value,
    }
    for name in ("pending_approval_ref", "pending_invocation_ref"):
        value = getattr(state, name)
        if value is not None:
            body[name] = value
    if pending_question is not None:
        body["pending_question"] = pending_question
    if state.status.value == "failed":
        # Match the model probe's public error for an upstream route/model miss.
        error = state.terminal_error
        if error == "provider_http_404":
            error = "model_not_available"
        body["safe_error_code"] = error if error in _SAFE_TERMINAL_ERRORS else "run_failed"
        if state.terminal_error == "budget_exhausted":
            dimension = _budget_exhausted_dimension(state)
            if dimension is not None:
                body["budget_dimension"] = dimension
    return body


async def _status_body(
    service: SessionService,
    actor: AuthenticatedIdentity,
    *,
    session_id: str,
    run_id: str,
    view: Any,
) -> dict[str, Any]:
    question = None
    if view.state is not None and view.state.status.value == "waiting_input":
        pending = await service.pending_question(actor, session_id, run_id)
        if pending is not None:
            question = question_projection(pending)
    return _view_status(view, pending_question=question)


async def _conflict_status_body(
    service: SessionService,
    actor: AuthenticatedIdentity,
    *,
    session_id: str,
    run_id: str,
    error_code: str = "conflict",
) -> dict[str, Any]:
    """Best-effort current Run status attached to a 409 so clients can resync."""

    try:
        selected = await service.get_run_view(actor, session_id, run_id)
        body = await _status_body(
            service, actor, session_id=session_id, run_id=run_id, view=selected
        )
    except Exception:
        return {"schema_version": "1.0", "error": {"code": error_code}}
    body["error"] = {"code": error_code}
    return body


def _session_row(item: Any) -> dict[str, Any]:
    """Session listing row plus the Run/unread projection the sidebar needs."""

    read_state = item.read_state
    row: dict[str, Any] = {
        "session_id": item.session_id,
        "created_at": item.created_at,
        "title": item.title,
        "fallback_title": item.fallback_title,
        "active_run_id": item.active_run_id,
        "read_position": read_state.read_position,
        "max_position": read_state.max_position,
        "unread_count": read_state.unread_count,
        "unread_run_id": read_state.unread_run_id,
    }
    last_run = item.last_run
    if last_run is not None:
        row["last_run"] = {
            "run_id": last_run.run_id,
            "status": last_run.status,
            "state_version": last_run.state_version,
            "last_durable_sequence": last_run.last_durable_sequence,
            "updated_at": last_run.updated_at,
            "safe_error_code": last_run.terminal_error,
        }
    return row


def _exception_response(error: Exception) -> JSONResponse:
    if isinstance(error, HTTPException):
        detail = error.detail
        response = _error(
            detail if isinstance(detail, str) else "invalid_request", error.status_code
        )
        if error.headers:
            response.headers.update(error.headers)
        return response
    if isinstance(error, ServiceError):
        status = (
            429
            if error.code == "rate_limited"
            else 403
            if error.code
            in {
                "trial_service_disabled",
                "trial_not_bound",
                "trial_profile_unavailable",
                "trial_account_suspended",
                "trial_code_revoked",
                "permission_denied",
            }
            else 402
            if error.code in {"trial_quota_exhausted", "trial_global_budget_exhausted"}
            else (
                503
                if error.code in {"trial_service_paused", "trial_ledger_unavailable"}
                else (
                    409
                    if error.code in {"model_call_already_reserved", "invite_code_already_used"}
                    else 400
                )
            )
        )
        response = _error(error.code, status)
        if error.retry_after_seconds is not None and error.retry_after_seconds > 0:
            response.headers["Retry-After"] = str(error.retry_after_seconds)
        return response
    if isinstance(error, SessionAccessDenied):
        return _error("not_found", 404)
    if isinstance(error, (CommandRunNotFound, UserInputQuestionNotFound)):
        return _error("not_found", 404)
    if isinstance(error, IdempotencyConflict):
        return _error("idempotency_conflict", 409)
    if isinstance(
        error,
        (
            SessionBusy,
            CommandReplayConflict,
            CommandVersionConflict,
            ApprovalCommandError,
            ApprovalReplayConflict,
            UserInputCommandError,
        ),
    ):
        return _error("conflict", 409)
    if isinstance(error, AdmissionUnavailable):
        return _error("conflict", 409)
    if isinstance(error, RecoveryError):
        return _error("reconciliation_required", 409)
    if isinstance(error, CloudConcurrencyExceeded):
        return JSONResponse(
            {"error": {"code": "rate_limited"}},
            status_code=429,
            headers={"Retry-After": str(error.retry_after_seconds)},
        )
    if isinstance(error, RunCapacityExceeded):
        return JSONResponse(error.to_body(), status_code=429)
    if isinstance(error, RetryRejected):
        return JSONResponse(
            {"error": {"code": "retry_conflict", "reason": error.reason}},
            status_code=409,
        )
    if isinstance(error, RetryAttemptConflict):
        return JSONResponse({"error": {"code": "retry_conflict"}}, status_code=409)
    if isinstance(error, MessageReferenceRejected):
        code = (
            "reference_invalid"
            if error.status is ReferenceStatus.INVALID
            else ("reference_unavailable")
        )
        return JSONResponse(
            {"error": {"code": code, "reason": error.reason}},
            status_code=400 if error.status is ReferenceStatus.INVALID else 409,
        )
    if isinstance(error, ReasoningSelectionInvalid):
        return _error("reasoning_invalid", 400)
    if isinstance(error, ReasoningSelectionUnsupported):
        return _error("reasoning_unsupported", 400)
    if isinstance(error, ValueError):
        return _error("invalid_request", 400)
    _log_unexpected_error(error)
    return _error("internal_error", 500)


_EVENT_PAGE_SIZE = 200


def _optional_limit(query_params: Mapping[str, str]) -> int:
    if set(query_params) - {"limit"}:
        raise ValueError("unsupported query parameter")
    raw = query_params.get("limit")
    if raw is None:
        return 100
    value = int(raw)
    if not 1 <= value <= 100:
        raise ValueError("invalid limit")
    return value


async def _event_stream(
    request: Request,
    service: SessionService,
    *,
    identity_resolver: IdentityResolver,
    session_id: str,
    run_id: str,
    after: int,
    initial_actor: AuthenticatedIdentity | None = None,
    revalidate_identity: IdentityRevalidator | None = None,
) -> AsyncIterator[str]:
    last_sequence = after
    sent_progress_ids: OrderedDict[str, None] = OrderedDict()
    current_actor = initial_actor
    first_cycle = True
    while True:
        if await request.is_disconnected():
            return
        try:
            # The route already resolved and authorized the opener once. Later
            # cycles only revalidate the session/delegation, on a worker thread
            # so synchronous database access never blocks the event loop.
            if current_actor is None or not first_cycle:
                current_actor = (
                    await revalidate_identity()
                    if revalidate_identity is not None
                    else await asyncio.to_thread(identity_resolver, request)
                )
            first_cycle = False
            while True:
                events = await service.list_events(
                    current_actor,
                    session_id,
                    run_id,
                    after=last_sequence,
                    limit=_EVENT_PAGE_SIZE,
                )
                for event in events:
                    try:
                        committed = (
                            event
                            if isinstance(event, EventEnvelope)
                            else EventEnvelope.from_dict(event.to_dict())
                        )
                        projected_event = public_event(committed)
                    except (ContractValidationError, TypeError, ValueError):
                        return
                    if (
                        projected_event.sequence is not None
                        and projected_event.sequence <= last_sequence
                    ):
                        continue
                    data = json.dumps(
                        projected_event.to_dict(), ensure_ascii=False, separators=(",", ":")
                    )
                    if projected_event.sequence is not None:
                        last_sequence = projected_event.sequence
                        yield f"id: {projected_event.sequence}\n"
                    yield "event: run.event\n"
                    yield f"data: {data}\n\n"
                if len(events) < _EVENT_PAGE_SIZE:
                    break
            for event in await service.list_progress(current_actor, session_id, run_id):
                if event.event_id in sent_progress_ids:
                    continue
                sent_progress_ids[event.event_id] = None
                if len(sent_progress_ids) > _PROGRESS_DEDUPE_LIMIT:
                    sent_progress_ids.popitem(last=False)
                data = json.dumps(event.to_dict(), ensure_ascii=False, separators=(",", ":"))
                # Ephemeral deltas carry an event_id in their envelope but never an SSE id.
                yield "event: run.event\n"
                yield f"data: {data}\n\n"
            view = await service.get_run_view(current_actor, session_id, run_id)
        except (HTTPException, SessionAccessDenied):
            return
        if view.state is not None and view.state.status in TERMINAL_RUN_STATUSES:
            if last_sequence < view.state.last_durable_sequence:
                # The terminal state can outrun the event fetch above; re-fetch the
                # committed events before closing the stream.
                continue
            return
        yield ": keep-alive\n\n"
        await asyncio.sleep(0.25)


_APPLICATION_EVENT_PAGE_SIZE = 200
_APPLICATION_EVENT_HEARTBEAT_SECONDS = 15.0
_APPLICATION_EVENT_IDLE_INTERVAL_SECONDS = 1.0


def _application_event_limit(query_params: Mapping[str, str]) -> int:
    if set(query_params) - {"limit", "after", "session_id"}:
        raise ValueError("unsupported query parameter")
    raw = query_params.get("limit")
    if raw is None:
        return 100
    value = int(raw)
    if not 1 <= value <= _APPLICATION_EVENT_PAGE_SIZE:
        raise ValueError("invalid limit")
    return value


async def _application_event_stream(
    request: Request,
    service: SessionService,
    *,
    identity_resolver: IdentityResolver,
    after: int,
    session_id: str | None,
    initial_actor: AuthenticatedIdentity | None = None,
    revalidate_identity: IdentityRevalidator | None = None,
) -> AsyncIterator[str]:
    """Owner-scoped global event stream.

    The outbox lives in the Journal database, so a committed Run transition and
    its event share one transaction. After the route's initial full identity and
    authorization check, idle cycles only revalidate the session/delegation (on a
    worker thread) and never recompute MCP tool capabilities or read user_settings.
    The stream only ever pages forward from the caller's cursor.
    """

    cursor = after
    last_heartbeat = time.monotonic()
    actor = initial_actor
    first_cycle = True
    while True:
        if await request.is_disconnected():
            return
        try:
            if actor is None or not first_cycle:
                actor = (
                    await revalidate_identity()
                    if revalidate_identity is not None
                    else await asyncio.to_thread(identity_resolver, request)
                )
            first_cycle = False
            head, earliest = await service.application_event_position(actor)
            if cursor < earliest - 1:
                # The cursor predates retained history; the caller must reload a
                # snapshot instead of silently skipping events.
                payload = json.dumps(
                    {"schema_version": "1.0", "head": head, "earliest": earliest},
                    ensure_ascii=False,
                    separators=(",", ":"),
                )
                yield "event: snapshot_required\n"
                yield f"data: {payload}\n\n"
                return
            if cursor > head:
                # The durable head moved backwards (restored or reset Journal
                # database). Waiting would never advance, so ask for a reload.
                payload = json.dumps(
                    {"schema_version": "1.0", "head": head, "earliest": earliest},
                    ensure_ascii=False,
                    separators=(",", ":"),
                )
                yield "event: snapshot_required\n"
                yield f"data: {payload}\n\n"
                return
            if cursor < head:
                events = await service.list_application_events(
                    actor,
                    after_sequence=cursor,
                    limit=_APPLICATION_EVENT_PAGE_SIZE,
                    session_id=session_id,
                )
                if events:
                    for event in events:
                        cursor = max(cursor, event.sequence)
                        data = json.dumps(
                            event.to_dict(), ensure_ascii=False, separators=(",", ":")
                        )
                        yield f"id: {event.sequence}\n"
                        yield "event: agent.event\n"
                        yield f"data: {data}\n\n"
                    last_heartbeat = time.monotonic()
                    continue
                # The owner has newer durable events, but none of them pass
                # this stream's Session filter. Skip the invisible page so the
                # loop idles on the heartbeat instead of busy-polling.
                cursor = head
        except (HTTPException, SessionAccessDenied):
            return
        now = time.monotonic()
        if now - last_heartbeat >= _APPLICATION_EVENT_HEARTBEAT_SECONDS:
            last_heartbeat = now
            yield ": keep-alive\n\n"
        # Idle global streams poll once per second. Both identity/settings
        # transactions and tool-capability computation leave this hot loop.
        await asyncio.sleep(_APPLICATION_EVENT_IDLE_INTERVAL_SECONDS)


async def _with_subscription(
    subscription: contextlib.AbstractContextManager[object],
    stream: AsyncIterator[str],
) -> AsyncIterator[str]:
    with subscription:
        async for chunk in stream:
            yield chunk


def create_agent_routes(
    *,
    sessions: SessionService | SessionProvider | None,
    identity: IdentityResolver,
    payload_reader: PayloadReader,
    cursor_key: bytes,
    writes_enabled: bool,
    credential_channel: Callable[[Request], bool],
    model_endpoints: tuple[str, ...],
    model_probe: ModelProbeCallable | None = None,
    model_tool_probe: ModelToolProbeCallable | None = None,
    trial_model_probe: TrialModelProbeCallable | None = None,
    background_model_authorizations: BackgroundModelAuthorizations | None = None,
    identity_revalidator: IdentityRevalidatorFactory | None = None,
    attachment_references_enabled: bool = False,
    debug_capture_enabled: bool = False,
    genui_enabled: bool = False,
    genui_v3_enabled: bool = True,
    unavailable_code: str = "agent_unavailable",
    web_retrieval_authorizer: WebRetrievalAuthorizer | None = None,
    web_citation_projector: WebCitationProjector | None = None,
    settings_actions_projector: SettingsActionsProjector | None = None,
    schedule_provenance_projector: ScheduleProvenanceProjector | None = None,
    trial_service: Any | None = None,
    run_guard: RunConcurrencyGuard | None = None,
    trial_disconnect_watcher: TrialDisconnectWatcher | None = None,
) -> list[Route]:
    probe = probe_model_target if model_probe is None else model_probe
    tool_probe = probe_model_tool_call if model_tool_probe is None else model_tool_probe
    trial_probe = probe_managed_trial if trial_model_probe is None else trial_model_probe
    background_authorizations = background_model_authorizations
    authorized_model_endpoints = frozenset(
        ModelTarget(endpoint_url=endpoint, model="authorized-endpoint").endpoint_url
        for endpoint in model_endpoints
    )

    def request_model_target(payload: object) -> ModelTarget:
        target = model_target_from_payload(payload)
        if target.endpoint_url not in authorized_model_endpoints:
            raise ValueError("model target is not authorized by the server")
        return target

    def request_model_mode(payload: object) -> str:
        if not isinstance(payload, Mapping):
            return "byok"
        model = payload.get("model")
        if not isinstance(model, Mapping):
            return "byok"
        mode = model.get("mode")
        if mode is None:
            return "byok"
        if mode == "managed_trial":
            if set(model) != {"mode"}:
                raise ValueError("managed_trial model must not include BYOK target fields")
            return "managed_trial"
        if mode == "byok":
            raise ValueError("explicit byok mode must not include a mode field")
        raise ValueError("unsupported model mode")

    def enforce_agent_rate(
        request: Request, actor: AuthenticatedIdentity, bucket: str, limit: int
    ) -> None:
        limiter = getattr(request.app.state, "rate_limiter", None)
        if limiter is None:
            return
        decision = limiter.check(bucket, actor.principal_id, limit=limit)
        if not decision.allowed:
            raise HTTPException(
                429,
                detail="rate_limited",
                headers={"Retry-After": str(decision.retry_after_seconds)},
            )

    async def resolve_trial(
        request: Request,
        actor: AuthenticatedIdentity,
        *,
        bucket: str = "agent_trial",
        limit: int = 6,
    ) -> TrialCallContext:
        if not credential_channel(request):
            raise HTTPException(403, detail="secure_transport_required")
        if request.headers.get("x-model-credential", "").strip():
            raise HTTPException(400, detail="invalid_request")
        enforce_agent_rate(request, actor, bucket, limit)
        return await trial_preflight(trial_service, actor.principal_id)

    def trial_target(context: TrialCallContext) -> ModelTarget:
        return ModelTarget(
            endpoint_url=context.profile.endpoint,
            model=context.profile.model_name,
            max_context_tokens=TRIAL_MODEL_MAX_CONTEXT_TOKENS,
            max_output_tokens=context.profile.max_output_tokens,
        )

    def require_sessions() -> SessionService:
        service = sessions() if callable(sessions) else sessions
        if service is None:
            raise HTTPException(503, detail=unavailable_code)
        return service

    def require_writes() -> None:
        if not writes_enabled:
            raise HTTPException(503, detail="agent_writes_unavailable")

    def request_model_credential(
        request: Request, actor: AuthenticatedIdentity | None = None
    ) -> str:
        if not credential_channel(request):
            raise HTTPException(403, detail="secure_transport_required")
        credential = request.headers.get("x-model-credential", "")
        if not credential.strip():
            raise HTTPException(401, detail="authentication_required")
        if actor is not None:
            enforce_agent_rate(request, actor, "agent_byok", 20)
        return credential

    async def check_model(request: Request) -> Response:
        try:
            actor = identity(request)
            data = await payload_reader(request)
            if (
                not isinstance(data, Mapping)
                or set(data) != {"schema_version", "model"}
                or data.get("schema_version") != "1.0"
            ):
                return _error("invalid_request", 400)
            mode = request_model_mode(data)
            if mode == "managed_trial":
                context = await resolve_trial(request, actor)
                await trial_probe(trial_service, context)
                return JSONResponse({"schema_version": "1.0", "status": "ok"})
            credential = request_model_credential(request, actor)
            target = request_model_target(data["model"])
            await probe(target, credential)
            return JSONResponse({"schema_version": "1.0", "status": "ok"})
        except ModelProbeError as error:
            return _error(error.code, error.status)
        except Exception as error:
            return _exception_response(error)

    async def model_capabilities(request: Request) -> Response:
        try:
            actor = identity(request)
            service = require_sessions()
            data = await payload_reader(request)
            if (
                not isinstance(data, Mapping)
                or set(data) != {"schema_version", "model"}
                or data.get("schema_version") != "1.0"
            ):
                return _error("invalid_request", 400)
            mode = request_model_mode(data)
            if mode == "managed_trial":
                # Session switches query metadata without invoking the provider.
                context = await resolve_trial(request, actor, bucket="agent_trial_capabilities")
                target = trial_target(context)
                context_manager = use_trial_context(context)
            else:
                target = request_model_target(data["model"])
                context_manager = use_trial_context(None)
            with use_model_target(target), context_manager:
                reasoning = service.reasoning_capabilities()
                model_capabilities = service.model_capabilities()
            return JSONResponse(
                {
                    "schema_version": "1.0",
                    "reasoning": {
                        "supported": reasoning.supported,
                        "selections": [
                            selection.value for selection in available_selections(reasoning)
                        ],
                        "default": "auto",
                    },
                    "image_input": {"supported": model_capabilities.supports_image_input},
                    "document_input": {
                        "supported_mime_types": list(
                            model_capabilities.supported_document_mime_types
                        )
                    },
                    **(
                        {
                            "genui": {
                                "spec_versions": list(
                                    GENUI_V3_SUPPORTED_SPEC_VERSIONS
                                    if genui_v3_enabled
                                    else GENUI_SUPPORTED_SPEC_VERSIONS
                                )
                            }
                        }
                        if genui_enabled
                        else {}
                    ),
                }
            )
        except Exception as error:
            return _exception_response(error)

    async def background_model_authorize(request: Request) -> Response:
        try:
            actor = identity(request)
            if background_authorizations is None:
                return _error("background_model_unavailable", 503)
            credential = request_model_credential(request, actor)
            data = await payload_reader(request)
            if (
                not isinstance(data, Mapping)
                or set(data) != {"schema_version", "model", "reasoning"}
                or data.get("schema_version") != "1.0"
            ):
                return _error("invalid_request", 400)
            target = request_model_target(data["model"])
            reasoning = parse_reasoning_selection(data["reasoning"])
            if reasoning is None:
                return _error("invalid_request", 400)
            service = require_sessions()
            with use_model_target(target):
                capabilities = service.reasoning_capabilities()
            if not selection_supported(reasoning, capabilities):
                return _error("reasoning_unsupported", 400)
            await probe(target, credential)
            await tool_probe(target, credential)
            background_authorizations.authorize(
                tenant_id=actor.tenant_id,
                subject_ref=actor.authorization_subject_ref or actor.principal_id,
                target=target,
                credential=credential,
                reasoning=reasoning.value,
            )
            return JSONResponse(
                {"schema_version": "1.0", "authorized": True},
                headers={"Cache-Control": "no-store"},
            )
        except ModelProbeError as error:
            return _error(error.code, error.status)
        except Exception as error:
            return _exception_response(error)

    async def background_model_revoke(request: Request) -> Response:
        try:
            actor = identity(request)
            if background_authorizations is None:
                return _error("background_model_unavailable", 503)
            background_authorizations.revoke(
                actor.tenant_id,
                actor.authorization_subject_ref or actor.principal_id,
            )
            return JSONResponse(
                {"schema_version": "1.0", "authorized": False},
                headers={"Cache-Control": "no-store"},
            )
        except Exception as error:
            return _exception_response(error)

    async def background_model_status(request: Request) -> Response:
        try:
            actor = identity(request)
            if background_authorizations is None:
                return _error("background_model_unavailable", 503)
            authorized = background_authorizations.is_authorized(
                actor.tenant_id,
                actor.authorization_subject_ref or actor.principal_id,
            )
            return JSONResponse(
                {"schema_version": "1.0", "authorized": authorized},
                headers={"Cache-Control": "no-store"},
            )
        except Exception as error:
            return _exception_response(error)

    async def create_session(request: Request) -> Response:
        try:
            actor = identity(request)
            service = require_sessions()
            require_writes()
            data = await payload_reader(request)
            if data != {}:
                return _error("invalid_request", 400)
            key = request.headers.get("idempotency-key", "")
            if not 1 <= len(key) <= 128:
                return _error("invalid_request", 400)
            ref = service.create_session(actor, idempotency_key=key)
            return JSONResponse(
                {"schema_version": "1.0", "session_id": ref.session_id}, status_code=201
            )
        except Exception as error:
            return _exception_response(error)

    async def list_sessions(request: Request) -> Response:
        try:
            actor = identity(request)
            service = require_sessions()
            try:
                limit = int(request.query_params.get("limit", "20"))
            except ValueError:
                raise HTTPException(400, detail="invalid_request") from None
            if not 1 <= limit <= 50 or set(request.query_params) - {"limit", "cursor"}:
                raise HTTPException(400, detail="invalid_request")
            owner = f"{actor.tenant_id}:{actor.owner_ref}"
            after = _decode_session_cursor(
                request.query_params.get("cursor"), owner=owner, key=cursor_key
            )
            service_any: Any = service
            if isinstance(service_any, SessionService):
                try:
                    summaries = await service_any.list_session_summaries(
                        actor, limit=limit + 1, after=after
                    )
                except ValueError:
                    raise HTTPException(400, detail="invalid_cursor") from None
                rows = [_session_row(item) for item in summaries]
                items = rows[:limit]
                next_cursor = None
                if len(rows) > limit and items:
                    last = items[-1]
                    next_cursor = _cursor(
                        {
                            "kind": "sessions",
                            "owner": owner,
                            "created_at": last["created_at"],
                            "session_id": last["session_id"],
                            "expires": int(time.time()) + 600,
                        },
                        cursor_key,
                    )
                return JSONResponse(
                    {"schema_version": "1.0", "items": items, "next_cursor": next_cursor}
                )
            rows = [_session_row(item) for item in await service_any.list_session_summaries(actor)]
            return JSONResponse(_session_page(rows, owner=owner, request=request, key=cursor_key))
        except HTTPException as error:
            return _exception_response(error)
        except Exception as error:
            return _exception_response(error)

    async def delete_session(request: Request) -> Response:
        try:
            actor = identity(request)
            service = require_sessions()
            require_writes()
            session_id = str(request.path_params["session_id"])
            await service.delete_session(actor, session_id)
            return Response(status_code=204)
        except Exception as error:
            return _exception_response(error)

    async def generate_title(request: Request) -> Response:
        try:
            actor = identity(request)
            service = require_sessions()
            require_writes()
            session_id = str(request.path_params["session_id"])
            data = await payload_reader(request)
            if (
                not isinstance(data, Mapping)
                or set(data) != {"schema_version", "model"}
                or data.get("schema_version") != "1.0"
            ):
                return _error("invalid_request", 400)
            if request_model_mode(data) == "managed_trial":
                context = await resolve_trial(request, actor)
                with use_trial_context(context), use_model_target(trial_target(context)):
                    title = await service.generate_rule_based_title(actor, session_id)
                return JSONResponse({"schema_version": "1.0", "title": title})
            credential = request_model_credential(request, actor)
            target = request_model_target(data["model"])
            with use_model_credential(credential), use_model_target(target):
                title = await service.generate_session_title(actor, session_id)
            return JSONResponse({"schema_version": "1.0", "title": title})
        except TitleNotReady:
            return _error("title_not_ready", 409)
        except TitleGenerationError as error:
            return _error(error.code, error.status)
        except Exception as error:
            return _exception_response(error)

    async def transcript(request: Request) -> Response:
        try:
            actor = identity(request)
            service = require_sessions()
            session_id = str(request.path_params["session_id"])
            try:
                limit = int(request.query_params.get("limit", "20"))
            except ValueError:
                raise HTTPException(400, detail="invalid_request") from None
            if not 1 <= limit <= 100 or set(request.query_params) - {"limit", "cursor"}:
                raise HTTPException(400, detail="invalid_request")
            owner = f"{actor.tenant_id}:{actor.owner_ref}:{session_id}"
            offset = _transcript_cursor_offset(
                request.query_params.get("cursor"),
                kind="transcript",
                owner=owner,
                key=cursor_key,
            )
            service_any: Any = service
            if isinstance(service_any, SessionService):
                entries, has_more = await service_any.get_transcript_page(
                    actor, session_id, offset=offset, limit=limit
                )
                if offset > 0 and not entries:
                    raise HTTPException(400, detail="invalid_cursor")
            else:
                all_entries = [
                    item
                    for item in await service_any.get_transcript(actor, session_id)
                    if item.role.value in {"user", "assistant"}
                ]
                if offset > 0 and offset >= len(all_entries):
                    raise HTTPException(400, detail="invalid_cursor")
                entries = tuple(all_entries[offset : offset + limit])
                has_more = offset + limit < len(all_entries)
            # One authorized indexed lookup resolves only this page's user-run keys.
            request_ids = await service.get_client_request_ids(
                actor,
                session_id,
                [item.run_id for item in entries if item.role.value == "user"],
            )
            citations_by_run: dict[str, WebCitationProjection] = {}
            if web_citation_projector is not None:
                assistant_run_ids = tuple(
                    dict.fromkeys(
                        item.run_id
                        for item in entries
                        if item.role.value == "assistant"
                        and _WEB_SOURCE_TOKEN_RE.search(item.content) is not None
                    )
                )
                # Citations are independent per-Run projections. Bound concurrency
                # so a long transcript does not serialize N Journal reads, while
                # never opening unbounded work against SQLite/PostgreSQL.
                if assistant_run_ids:
                    citation_slots = asyncio.Semaphore(4)

                    async def project_citations(run_id: str) -> WebCitationProjection | None:
                        async with citation_slots:
                            try:
                                return await web_citation_projector(run_id)
                            except Exception:
                                # Additive display projection: failure degrades to no
                                # rendered sources and never blocks the transcript.
                                return None

                    projections = await asyncio.gather(
                        *(project_citations(run_id) for run_id in assistant_run_ids)
                    )
                    citations_by_run = {
                        run_id: projection
                        for run_id, projection in zip(assistant_run_ids, projections, strict=True)
                        if projection is not None
                    }
            rows: list[dict[str, object]] = []
            for item in entries:
                if item.role.value not in {"user", "assistant"}:
                    continue
                row: dict[str, object] = {
                    "entry_id": item.entry_id,
                    "run_id": item.run_id,
                    "role": item.role.value,
                    "content": item.content,
                    "turn_id": item.resolved_turn_id,
                    "attempt_no": item.attempt_no,
                    "retry_of_run_id": item.retry_of_run_id,
                    "position": item.position,
                    "source_version": item.source_version,
                }
                if item.role.value == "user":
                    row["client_request_id"] = request_ids[item.run_id]
                if item.references:
                    row["references"] = reference_items_to_dict(item.references)
                if item.display:
                    row["display"] = [entry.to_dict() for entry in item.display]
                if item.interactive_ui_version is not None:
                    row["genui"] = {"spec_version": item.interactive_ui_version}
                if (
                    schedule_provenance_projector is not None
                    and item.role.value == "assistant"
                    and item.interactive_ui_version == RICH_V3_SPEC_VERSION
                    and "ScheduleTimeline" in item.content
                ):
                    try:
                        schedule_blocks = await schedule_provenance_projector(
                            actor.tenant_id,
                            actor.owner_ref,
                            session_id,
                            item.run_id,
                            item.content,
                        )
                    except Exception:
                        schedule_blocks = ()
                    if schedule_blocks:
                        row["schedule_provenance"] = list(schedule_blocks)
                projection = (
                    citations_by_run.get(item.run_id) if item.role.value == "assistant" else None
                )
                if projection is not None:
                    if projection.citations:
                        row["citations"] = [citation.to_dict() for citation in projection.citations]
                    if projection.unresolved:
                        row["unresolved_citation_count"] = len(projection.unresolved)
                rows.append(row)
            next_index = offset + len(rows)
            return JSONResponse(
                {
                    "schema_version": "1.0",
                    "entries": rows,
                    "next_cursor": (
                        None
                        if not has_more
                        else _cursor(
                            {
                                "kind": "transcript",
                                "owner": owner,
                                "index": next_index,
                                "expires": int(time.time()) + 600,
                            },
                            cursor_key,
                        )
                    ),
                }
            )
        except HTTPException as error:
            return _exception_response(error)
        except Exception as error:
            return _exception_response(error)

    async def accept_run(request: Request) -> Response:
        try:
            actor = identity(request)
            service = require_sessions()
            require_writes()
            data = await payload_reader(request)
            if not isinstance(data, Mapping) or set(data) - {
                "reasoning",
                "retry_of_run_id",
                "permission_mode",
                "web_retrieval",
                "genui",
            } != {
                "schema_version",
                "client_request_id",
                "input",
                "model",
            }:
                return _error("invalid_request", 400)
            key = request.headers.get("idempotency-key", "")
            if not key or key != data["client_request_id"]:
                return _error("invalid_request", 400)
            if data["schema_version"] != "1.0" or not isinstance(data["input"], Mapping):
                return _error("invalid_request", 400)
            raw_input = data["input"]
            if set(raw_input) - {"text", "references"} or "text" not in raw_input:
                return _error("invalid_request", 400)
            raw_references = raw_input.get("references", ())
            if isinstance(raw_references, (str, bytes, Mapping)) or not isinstance(
                raw_references, (list, tuple)
            ):
                return _error("invalid_request", 400)
            references = tuple(reference_item_from_dict(item) for item in raw_references)
            user_input = UserInput(text=raw_input["text"], references=references)
            if (
                any(item.type in ATTACHMENT_REFERENCE_TYPES for item in user_input.references)
                and not attachment_references_enabled
            ):
                # image/file 只接受受管附件 ID；受管上传设施未配置时明确不可用。
                return _error("reference_type_unavailable", 400)
            # Optional per-Run GenUI negotiation (ADR-0048/ADR-0049/ADR-0052). A
            # missing key means an old client: request bytes, fingerprint and
            # behavior stay unchanged. An explicit null is malformed, not absent.
            has_genui = "genui" in data
            genui_run_options: dict[str, object] = {}
            if has_genui:
                raw_genui = data["genui"]
                if (
                    not isinstance(raw_genui, Mapping)
                    or set(raw_genui) != {"spec_version"}
                    or type(raw_genui.get("spec_version")) is not int
                    or raw_genui.get("spec_version") not in GENUI_V3_SUPPORTED_SPEC_VERSIONS
                ):
                    # null / booleans / floats / strings / unknown keys are malformed
                    # in every deployment, so validate shape before checking the switch.
                    return _error("invalid_request", 400)
                requested_version = int(raw_genui["spec_version"])
                if not genui_enabled or (
                    requested_version == RICH_V3_SPEC_VERSION and not genui_v3_enabled
                ):
                    # Independent v3 kill-switch (OQ-2): zero silent downgrade.
                    return _error("genui_unavailable", 400)
                genui_run_options = dict(genui_v3_run_option_for(requested_version))
            if (
                any(item.type in UI_SELECTION_REFERENCE_TYPES for item in references)
                and not has_genui
            ):
                # Card selections are only authorized for a Run that negotiated the
                # capability; there is no implicit enablement from a reference.
                # Keep this distinct from attachment ``reference_type_unavailable``
                # so the client can invalidate a stale GenUI capability cache.
                return _error("genui_unavailable", 400)
            retry_of_run_id = data.get("retry_of_run_id")
            if retry_of_run_id is not None and (
                not isinstance(retry_of_run_id, str) or not retry_of_run_id
            ):
                return _error("invalid_request", 400)
            permission_mode = data.get("permission_mode", "manual")
            if permission_mode not in {"manual", "auto", "full_access"}:
                return _error("invalid_request", 400)
            try:
                web_retrieval = parse_web_retrieval_options(data.get("web_retrieval"))
            except ContractValidationError:
                return _error("invalid_request", 400)
            if web_retrieval is not None:
                # 只有部署开启、主体在 allowlist 且服务端已配置 key 时，Run 才拿到 web scopes。
                unavailable = (
                    "web_retrieval_disabled"
                    if web_retrieval_authorizer is None
                    else web_retrieval_authorizer(actor)
                )
                if unavailable is not None:
                    return _error(unavailable, 403)
            mode = request_model_mode(data)
            reasoning = parse_reasoning_selection(data.get("reasoning"))
            session_id = str(request.path_params["session_id"])
            run_request = RunRequest(
                session_id=session_id,
                input=user_input,
                agent_profile_ref=BROWSER_AGENT_PROFILE_ID,
                client_request_id=key,
                reasoning=reasoning,
                permission_mode=permission_mode,
                run_options={
                    **({"retry_of_run_id": retry_of_run_id} if retry_of_run_id is not None else {}),
                    **({"debug_capture": True} if debug_capture_enabled else {}),
                    **(
                        {"web_retrieval": web_retrieval.to_dict()}
                        if web_retrieval is not None
                        else {}
                    ),
                    **genui_run_options,
                },
            )
            active_lease = None
            if run_guard is not None:
                # Reconcile leases against durable active runs before rejecting.
                try:
                    # Reconcile against the authoritative unfinished set, not
                    # the retention/delegation-filtered user projection.
                    live = await service.list_active_run_ids_for_reconciliation(actor)
                    run_guard.reconcile_owner_runs(
                        tenant_id=actor.tenant_id,
                        owner_ref=actor.owner_ref,
                        active_run_ids=live,
                    )
                except Exception:
                    pass
                # Cloud's per-user cap protects the authorized subject's
                # resources. A delegated actor and the subject's direct
                # requests therefore share one (tenant, subject) quota.
                active_lease = run_guard.acquire(
                    tenant_id=actor.tenant_id,
                    owner_ref=actor.owner_ref,
                )
            try:
                if mode == "managed_trial":
                    context = await resolve_trial(request, actor)
                    with use_trial_context(context), use_model_target(trial_target(context)):
                        run_request = replace(
                            run_request,
                            reasoning=ReasoningSelection(context.profile.reasoning_policy),
                        )
                        view = await service.accept_run(actor, run_request)
                else:
                    credential = request_model_credential(request, actor)
                    target = request_model_target(data["model"])
                    with use_model_credential(credential), use_model_target(target):
                        view = await service.accept_run(actor, run_request)
            except BaseException:
                if run_guard is not None and active_lease is not None:
                    run_guard.release(active_lease)
                raise
            state = view.state
            if state is None:
                if run_guard is not None and active_lease is not None:
                    run_guard.release(active_lease)
                return _error("conflict", 409)
            if state.status in TERMINAL_RUN_STATUSES:
                if run_guard is not None and active_lease is not None:
                    run_guard.release(active_lease)
                if trial_disconnect_watcher is not None:
                    trial_disconnect_watcher.unregister(view.run_id)
            else:
                if run_guard is not None and active_lease is not None:
                    run_guard.bind_run(view.run_id, active_lease)
                if mode == "managed_trial" and trial_disconnect_watcher is not None:
                    trial_disconnect_watcher.register(actor, session_id, view.run_id)
            body = await _status_body(
                service, actor, session_id=session_id, run_id=view.run_id, view=view
            )
            body["session_id"] = session_id
            return JSONResponse(
                body,
                status_code=202,
            )
        except Exception as error:
            return _exception_response(error)

    async def run_status(request: Request) -> Response:
        try:
            actor = identity(request)
            service = require_sessions()
            session_id = str(request.path_params["session_id"])
            run_id = str(request.path_params["run_id"])
            selected = await service.get_run_view(actor, session_id, run_id)
            if selected.state is not None and selected.state.status in TERMINAL_RUN_STATUSES:
                if run_guard is not None:
                    run_guard.release_run(run_id)
                if trial_disconnect_watcher is not None:
                    trial_disconnect_watcher.unregister(run_id)
            body = await _status_body(
                service, actor, session_id=session_id, run_id=run_id, view=selected
            )
            if selected.state is not None and selected.state.status.value == "succeeded":
                entries = await service.get_transcript(actor, session_id)
                answer = next(
                    (
                        entry.content
                        for entry in entries
                        if entry.run_id == run_id and entry.role.value == "assistant"
                    ),
                    None,
                )
                if answer is not None:
                    body["final_answer"] = answer
            return JSONResponse(body)
        except Exception as error:
            return _exception_response(error)

    async def run_events(request: Request) -> Response:
        try:
            actor = identity(request)
            service = require_sessions()
            if "text/event-stream" not in request.headers.get("accept", ""):
                return _error("invalid_request", 400)
            if set(request.query_params) - {"after"}:
                return _error("invalid_request", 400)
            after_header = request.headers.get("last-event-id")
            after_query = request.query_params.get("after")
            if after_header is not None and after_query is not None and after_header != after_query:
                return _error("invalid_cursor", 400)
            raw_after = after_header if after_header is not None else (after_query or "0")
            if not raw_after.isdecimal():
                return _error("invalid_cursor", 400)
            after = int(raw_after)
            session_id = str(request.path_params["session_id"])
            run_id = str(request.path_params["run_id"])
            # Resolve authorization before response headers are committed.
            await service.list_events(
                actor,
                session_id,
                run_id,
                limit=1,
            )

            revalidate = identity_revalidator(request) if identity_revalidator is not None else None
            return StreamingResponse(
                _with_subscription(
                    trial_disconnect_watcher.subscribe(run_id)
                    if trial_disconnect_watcher is not None
                    else contextlib.nullcontext(),
                    _event_stream(
                        request,
                        service,
                        identity_resolver=identity,
                        session_id=session_id,
                        run_id=run_id,
                        after=after,
                        initial_actor=actor,
                        revalidate_identity=revalidate,
                    ),
                ),
                media_type="text/event-stream",
                headers={"Cache-Control": "no-store", "X-Accel-Buffering": "no"},
            )
        except Exception as error:
            return _exception_response(error)

    async def active_runs(request: Request) -> Response:
        try:
            actor = identity(request)
            service = require_sessions()
            limit = _optional_limit(request.query_params)
            views = await service.list_active_runs(actor, limit=limit)
            return JSONResponse(
                {
                    "runs": [
                        {
                            "session_id": view.session_id,
                            "admission_phase": (
                                None if view.admission_phase is None else view.admission_phase.value
                            ),
                            **_view_status(view),
                        }
                        for view in views
                    ]
                }
            )
        except Exception as error:
            return _exception_response(error)

    async def cancel_run(request: Request) -> Response:
        try:
            actor = identity(request)
            service = require_sessions()
            require_writes()
            session_id = str(request.path_params["session_id"])
            run_id = str(request.path_params["run_id"])
            data = await payload_reader(request)
            if (
                not isinstance(data, Mapping)
                or set(data) != {"schema_version", "command_id", "expected_state_version"}
                or data.get("schema_version") != "1.0"
            ):
                return _error("invalid_request", 400)
            key = request.headers.get("idempotency-key", "")
            if not key or key != data["command_id"]:
                return _error("invalid_request", 400)
            state = await service.cancel_run(
                actor,
                run_id,
                session_id=session_id,
                command_id=key,
                expected_state_version=data["expected_state_version"],
            )
            if state.status in TERMINAL_RUN_STATUSES:
                if run_guard is not None:
                    run_guard.release_run(state.run_id)
                if trial_disconnect_watcher is not None:
                    trial_disconnect_watcher.unregister(state.run_id)
            view = type("View", (), {"state": state, "run_id": state.run_id})()
            return JSONResponse(
                await _status_body(
                    service, actor, session_id=session_id, run_id=state.run_id, view=view
                )
            )
        except Exception as error:
            return _exception_response(error)

    async def approve_run(request: Request) -> Response:
        try:
            actor = identity(request)
            service = require_sessions()
            require_writes()
            run_id = str(request.path_params["run_id"])
            session_id = str(request.path_params["session_id"])
            data = await payload_reader(request)
            if (
                not isinstance(data, Mapping)
                or set(data)
                != {"schema_version", "command_id", "expected_state_version", "decision"}
                or data.get("schema_version") != "1.0"
            ):
                return _error("invalid_request", 400)
            key = request.headers.get("idempotency-key", "")
            if not key or key != data["command_id"]:
                return _error("invalid_request", 400)
            approval_id = str(request.path_params["approval_id"])
            try:
                receipt: ApprovalCommandReceipt = await service.approve_run(
                    actor,
                    run_id,
                    session_id=session_id,
                    approval_id=approval_id,
                    command_id=key,
                    expected_state_version=data["expected_state_version"],
                    decision=ApprovalDecision(data["decision"]),
                )
            except (
                SessionBusy,
                CommandReplayConflict,
                CommandVersionConflict,
                ApprovalCommandError,
                ApprovalReplayConflict,
                IdempotencyConflict,
            ):
                return JSONResponse(
                    await _conflict_status_body(
                        service, actor, session_id=session_id, run_id=run_id
                    ),
                    status_code=409,
                )
            approval = await service.approval_detail(actor, session_id, run_id, approval_id)
            return JSONResponse(
                {
                    "schema_version": "1.0",
                    "status": receipt.status.value,
                    "approval": approval_projection(approval),
                }
            )
        except Exception as error:
            return _exception_response(error)

    async def approval_detail(request: Request) -> Response:
        try:
            actor = identity(request)
            service = require_sessions()
            session_id = str(request.path_params["session_id"])
            run_id = str(request.path_params["run_id"])
            approval_id = str(request.path_params["approval_id"])
            approval = await service.approval_detail(actor, session_id, run_id, approval_id)
            return JSONResponse(
                {
                    "schema_version": "1.0",
                    "approval": approval_projection(approval),
                }
            )
        except Exception as error:
            return _exception_response(error)

    async def resume_run(request: Request) -> Response:
        try:
            actor = identity(request)
            service = require_sessions()
            require_writes()
            run_id = str(request.path_params["run_id"])
            session_id = str(request.path_params["session_id"])
            data = await payload_reader(request)
            if (
                not isinstance(data, Mapping)
                or set(data) != {"schema_version", "command_id", "expected_state_version", "model"}
                or data.get("schema_version") != "1.0"
            ):
                return _error("invalid_request", 400)
            expected_state_version = data["expected_state_version"]
            if type(expected_state_version) is not int or expected_state_version < 1:
                return _error("invalid_request", 400)
            key = request.headers.get("idempotency-key", "")
            if not key or key != data["command_id"]:
                return _error("invalid_request", 400)
            mode = request_model_mode(data)
            try:
                if mode == "managed_trial":
                    context = await resolve_trial(
                        request, actor, bucket="agent_trial_resume", limit=30
                    )
                    with use_trial_context(context), use_model_target(trial_target(context)):
                        try:
                            outcome = await service.resume_agent_run(
                                actor,
                                run_id,
                                command_id=key,
                                session_id=session_id,
                                agent_profile_ref=BROWSER_AGENT_PROFILE_ID,
                                expected_state_version=expected_state_version,
                            )
                        except ValueError as error:
                            # Request fields are already validated above; a ValueError
                            # (including ContractValidationError) escaping resume is an
                            # internal runtime failure, never a client 400.
                            _log_unexpected_error(error)
                            return _error("internal_error", 500)
                    if trial_disconnect_watcher is not None:
                        if (
                            outcome.state.status in TERMINAL_RUN_STATUSES
                            or outcome.state.status
                            in {
                                RunStatus.WAITING_APPROVAL,
                                RunStatus.WAITING_INPUT,
                            }
                        ):
                            trial_disconnect_watcher.unregister(outcome.state.run_id)
                        else:
                            trial_disconnect_watcher.register(
                                actor, session_id, outcome.state.run_id
                            )
                else:
                    credential = request_model_credential(request, actor)
                    target = request_model_target(data["model"])
                    with use_model_credential(credential), use_model_target(target):
                        try:
                            outcome = await service.resume_agent_run(
                                actor,
                                run_id,
                                command_id=key,
                                session_id=session_id,
                                agent_profile_ref=BROWSER_AGENT_PROFILE_ID,
                                expected_state_version=expected_state_version,
                            )
                        except ValueError as error:
                            _log_unexpected_error(error)
                            return _error("internal_error", 500)
            except RecoveryError:
                selected = await service.get_run_view(actor, session_id, run_id)
                if (
                    selected.state is not None
                    and selected.state.status is RunStatus.WAITING_RECONCILIATION
                ):
                    if trial_disconnect_watcher is not None and mode == "managed_trial":
                        trial_disconnect_watcher.unregister(selected.run_id)
                    return JSONResponse(
                        await _status_body(
                            service,
                            actor,
                            session_id=session_id,
                            run_id=selected.run_id,
                            view=selected,
                        )
                    )
                raise
            if run_guard is not None and outcome.state.status in TERMINAL_RUN_STATUSES:
                run_guard.release_run(outcome.state.run_id)
            return JSONResponse(
                await _status_body(
                    service,
                    actor,
                    session_id=session_id,
                    run_id=outcome.state.run_id,
                    view=type(
                        "View", (), {"state": outcome.state, "run_id": outcome.state.run_id}
                    )(),
                )
            )
        except Exception as error:
            return _exception_response(error)

    async def answer_question(request: Request) -> Response:
        try:
            actor = identity(request)
            service = require_sessions()
            require_writes()
            session_id = str(request.path_params["session_id"])
            run_id = str(request.path_params["run_id"])
            question_id = str(request.path_params["question_id"])
            data = await payload_reader(request)
            required = {"schema_version", "command_id", "expected_state_version", "model"}
            if (
                not isinstance(data, Mapping)
                or not required.issubset(data)
                or data.get("schema_version") != "1.0"
                or set(data) - required not in ({"answer"}, {"answers"})
            ):
                return _error("invalid_request", 400)
            expected_state_version = data["expected_state_version"]
            if type(expected_state_version) is not int or expected_state_version < 1:
                return _error("invalid_request", 400)
            key = request.headers.get("idempotency-key", "")
            if not key or key != data["command_id"]:
                return _error("invalid_request", 400)
            raw_answers = data.get("answers", data.get("answer"))
            if isinstance(raw_answers, Mapping):
                raw_answers = [raw_answers]
            if not isinstance(raw_answers, list) or not raw_answers:
                return _error("invalid_request", 400)
            answers: list[UserInputAnswer] = []
            try:
                for raw_answer in raw_answers:
                    if not isinstance(raw_answer, Mapping):
                        raise ContractValidationError("answer must be an object")
                    answers.append(UserInputAnswer.from_dict(raw_answer))
            except (ContractValidationError, TypeError, ValueError):
                return _error("invalid_request", 400)
            if len({answer.question_id for answer in answers}) != len(answers):
                return _error("invalid_request", 400)
            mode = request_model_mode(data)
            branch_credential: Any
            if mode == "managed_trial":
                trial_context = await resolve_trial(request, actor)
                branch_context = use_trial_context(trial_context)
                branch_credential = contextlib.nullcontext()
                target = trial_target(trial_context)
            else:
                branch_context = use_trial_context(None)
                branch_credential = use_model_credential(request_model_credential(request, actor))
                target = request_model_target(data["model"])
            with branch_credential, branch_context, use_model_target(target):
                try:
                    outcome, receipt = await service.answer_question(
                        actor,
                        run_id,
                        command_id=key,
                        question_id=question_id,
                        answers=tuple(answers),
                        agent_profile_ref=BROWSER_AGENT_PROFILE_ID,
                        expected_state_version=expected_state_version,
                        session_id=session_id,
                    )
                except (
                    SessionBusy,
                    CommandReplayConflict,
                    CommandVersionConflict,
                    UserInputCommandError,
                    IdempotencyConflict,
                ):
                    return JSONResponse(
                        await _conflict_status_body(
                            service, actor, session_id=session_id, run_id=run_id
                        ),
                        status_code=409,
                    )
                except ValueError as error:
                    _log_unexpected_error(error)
                    return _error("internal_error", 500)
            if mode == "managed_trial" and trial_disconnect_watcher is not None:
                if outcome.state.status in TERMINAL_RUN_STATUSES:
                    trial_disconnect_watcher.unregister(outcome.state.run_id)
                else:
                    trial_disconnect_watcher.register(actor, session_id, outcome.state.run_id)
            body = await _status_body(
                service,
                actor,
                session_id=session_id,
                run_id=run_id,
                view=type("View", (), {"state": outcome.state, "run_id": outcome.state.run_id})(),
            )
            body["receipt"] = receipt.to_dict()
            return JSONResponse(body)
        except Exception as error:
            return _exception_response(error)

    async def application_events(request: Request) -> Response:
        try:
            actor = identity(request)
            service = require_sessions()
            if set(request.query_params) - {"after", "limit", "session_id"}:
                return _error("invalid_request", 400)
            after_header = request.headers.get("last-event-id")
            after_query = request.query_params.get("after")
            if after_header is not None and after_query is not None and after_header != after_query:
                return _error("invalid_cursor", 400)
            raw_after = after_header if after_header is not None else (after_query or "0")
            if not raw_after.isdecimal():
                return _error("invalid_cursor", 400)
            after = int(raw_after)
            session_id = request.query_params.get("session_id")
            if "text/event-stream" in request.headers.get("accept", ""):
                # Resolve authorization before response headers are committed.
                await service.list_application_events(
                    actor, after_sequence=after, limit=1, session_id=session_id
                )
                revalidate = (
                    identity_revalidator(request) if identity_revalidator is not None else None
                )
                return StreamingResponse(
                    _with_subscription(
                        trial_disconnect_watcher.subscribe_session(session_id)
                        if trial_disconnect_watcher is not None and session_id is not None
                        else contextlib.nullcontext(),
                        _application_event_stream(
                            request,
                            service,
                            identity_resolver=identity,
                            after=after,
                            session_id=session_id,
                            initial_actor=actor,
                            revalidate_identity=revalidate,
                        ),
                    ),
                    media_type="text/event-stream",
                    headers={"Cache-Control": "no-store", "X-Accel-Buffering": "no"},
                )
            limit = _application_event_limit(request.query_params)
            events = await service.list_application_events(
                actor, after_sequence=after, limit=limit, session_id=session_id
            )
            head, earliest = await service.application_event_position(actor)
            return JSONResponse(
                {
                    "schema_version": "1.0",
                    "events": [event.to_dict() for event in events],
                    "next_cursor": events[-1].sequence if events else after,
                    "head": head,
                    "earliest": earliest,
                    "snapshot_required": after < earliest - 1 or after > head,
                }
            )
        except Exception as error:
            return _exception_response(error)

    async def application_events_snapshot(request: Request) -> Response:
        try:
            actor = identity(request)
            service = require_sessions()
            if set(request.query_params):
                return _error("invalid_request", 400)
            # Read the cursor first: every event after it is replayed on top of the
            # snapshot, so a snapshot that lags the head still converges.
            head, earliest = await service.application_event_position(actor)
            summaries = await service.list_session_summaries(actor)
            active = await service.list_active_runs(actor, limit=100)
            return JSONResponse(
                {
                    "schema_version": "1.0",
                    "cursor": head,
                    "earliest_cursor": earliest,
                    "sessions": [_session_row(item) for item in summaries],
                    "active_runs": [
                        {"session_id": view.session_id, **_view_status(view)} for view in active
                    ],
                }
            )
        except Exception as error:
            return _exception_response(error)

    async def run_statuses(request: Request) -> Response:
        try:
            actor = identity(request)
            service = require_sessions()
            data = await payload_reader(request)
            if (
                not isinstance(data, Mapping)
                or set(data) != {"schema_version", "run_ids"}
                or data.get("schema_version") != "1.0"
            ):
                return _error("invalid_request", 400)
            run_ids = data["run_ids"]
            if (
                not isinstance(run_ids, list)
                or not 1 <= len(run_ids) <= 100
                or not all(isinstance(run_id, str) and run_id for run_id in run_ids)
            ):
                return _error("invalid_request", 400)
            views = await service.run_statuses(actor, tuple(run_ids))
            return JSONResponse(
                {
                    "schema_version": "1.0",
                    "runs": [
                        {"session_id": view.session_id, **_view_status(view)} for view in views
                    ],
                }
            )
        except Exception as error:
            return _exception_response(error)

    async def run_settings_actions(request: Request) -> Response:
        try:
            actor = identity(request)
            service = require_sessions()
            if set(request.query_params):
                return _error("invalid_request", 400)
            run_id = str(request.path_params["run_id"])
            if not run_id:
                return _error("invalid_request", 400)
            views = await service.run_statuses(actor, (run_id,))
            if not views:
                return _error("not_found", 404)
            run_view = views[0]
            actions = (
                ()
                if settings_actions_projector is None
                else await settings_actions_projector(run_id)
            )
            return JSONResponse(
                {
                    "run_id": run_id,
                    "session_id": run_view.session_id,
                    "actions": list(actions),
                },
                headers={"Cache-Control": "no-store"},
            )
        except Exception as error:
            return _exception_response(error)

    async def mark_session_read(request: Request) -> Response:
        try:
            actor = identity(request)
            service = require_sessions()
            require_writes()
            session_id = str(request.path_params["session_id"])
            data = await payload_reader(request)
            if (
                not isinstance(data, Mapping)
                or set(data) != {"schema_version", "position"}
                or data.get("schema_version") != "1.0"
            ):
                return _error("invalid_request", 400)
            position = data["position"]
            if type(position) is not int or position < 0:
                return _error("invalid_request", 400)
            state = await service.mark_session_read(actor, session_id, position)
            return JSONResponse({"schema_version": "1.0", **state.to_dict()})
        except Exception as error:
            return _exception_response(error)

    routes = [
        Route("/api/v2/agent/sessions", create_session, methods=["POST"]),
        Route("/api/v2/agent/sessions", list_sessions, methods=["GET"]),
        Route("/api/v2/agent/events", application_events, methods=["GET"]),
        Route(
            "/api/v2/agent/events/snapshot",
            application_events_snapshot,
            methods=["GET"],
        ),
        Route("/api/v2/agent/runs/statuses", run_statuses, methods=["POST"]),
        Route("/api/v2/agent/runs/active", active_runs, methods=["GET"]),
        Route(
            "/api/v2/agent/runs/{run_id:str}/settings-actions",
            run_settings_actions,
            methods=["GET"],
        ),
        Route(
            "/api/v2/agent/sessions/{session_id:str}/read",
            mark_session_read,
            methods=["POST"],
        ),
        Route(
            "/api/v2/agent/sessions/{session_id:str}",
            delete_session,
            methods=["DELETE"],
        ),
        Route(
            "/api/v2/agent/sessions/{session_id:str}/title",
            generate_title,
            methods=["POST"],
        ),
        Route("/api/v2/agent/sessions/{session_id:str}/transcript", transcript, methods=["GET"]),
        Route("/api/v2/agent/sessions/{session_id:str}/runs", accept_run, methods=["POST"]),
        Route(
            "/api/v2/agent/sessions/{session_id:str}/runs/{run_id:str}",
            run_status,
            methods=["GET"],
        ),
        Route(
            "/api/v2/agent/sessions/{session_id:str}/runs/{run_id:str}/events",
            run_events,
            methods=["GET"],
        ),
        Route(
            "/api/v2/agent/sessions/{session_id:str}/runs/{run_id:str}/cancel",
            cancel_run,
            methods=["POST"],
        ),
        Route(
            "/api/v2/agent/sessions/{session_id:str}/runs/{run_id:str}/approvals/{approval_id:str}",
            approval_detail,
            methods=["GET"],
        ),
        Route(
            "/api/v2/agent/sessions/{session_id:str}/runs/{run_id:str}/approvals/{approval_id:str}",
            approve_run,
            methods=["POST"],
        ),
        Route(
            "/api/v2/agent/sessions/{session_id:str}/runs/{run_id:str}/resume",
            resume_run,
            methods=["POST"],
        ),
        Route(
            "/api/v2/agent/sessions/{session_id:str}/runs/{run_id:str}"
            "/questions/{question_id:str}/answer",
            answer_question,
            methods=["POST"],
        ),
        Route("/api/v2/agent/models/check", check_model, methods=["POST"]),
        Route("/api/v2/agent/models/capabilities", model_capabilities, methods=["POST"]),
        Route(
            "/api/v2/agent/background-model/authorization",
            background_model_authorize,
            methods=["POST"],
        ),
        Route(
            "/api/v2/agent/background-model/authorization",
            background_model_revoke,
            methods=["DELETE"],
        ),
        Route(
            "/api/v2/agent/background-model/authorization",
            background_model_status,
            methods=["GET"],
        ),
    ]
    return routes


__all__ = ["create_agent_routes"]
