"""Host-side read-only Run Inspector aggregation service (RI2).

The service consumes only committed Journal facts: it re-checks the Session/Run
read authorization first, then reads owner, RunState, Step and ordered events
inside a single read-only transaction slice, and finally projects them into the
v1 safe Trace. This module never repairs state, never triggers the Runtime and
never writes the Journal or Transcript.
"""

from __future__ import annotations

import base64
import hashlib
import hmac
import json
import os
from collections.abc import Callable, Mapping, Sequence
from dataclasses import dataclass, field, replace
from datetime import datetime
from typing import Any, Protocol

from harness_adapters.state.inspector_reads import InspectorRunRow, InspectorRunSlice
from harness_application.identity import AuthenticatedIdentity
from harness_application.sessions.service import SessionAccessDenied
from harness_core.contracts.codec import parse_utc, to_jsonable, utc_now
from harness_core.contracts.debug_capture import DebugCaptureFact
from harness_core.contracts.events import EventEnvelope, EventType
from harness_core.contracts.execution import (
    TERMINAL_RUN_STATUSES,
    RunState,
    RunStatus,
)
from harness_core.lifecycle.kernel import LifecycleCallRecord
from harness_host import run_inspector_contract as wire
from harness_host.debug_capture import (
    DEBUG_CAPTURE_READ_SCOPE,
    CaptureAccessRecord,
    CapturedPayloadDescriptor,
    DebugCaptureDenied,
    DebugCaptureRevoked,
    DebugCaptureUnavailable,
)
from harness_host.trace_integrity import check_trace_integrity

SNAPSHOT_PAGE_MAX = 200
EVENTS_PAGE_MAX = 1_000
EXPORT_MAX_EVENTS = 10_000
LIST_PAGE_MAX = 100
LIST_PAGE_DEFAULT = 50
EVENTS_PAGE_DEFAULT = 200

#: Wire filter vocabulary for ``GET /inspector/runs?state=``. Only the durable
#: Journal RunStatus names are accepted, so the filter always matches the
#: ``RunSummary.execution_state`` values returned in the same response; the
#: first-UI aggregate labels (``completed``/``waiting``) are rejected.
RUN_LIST_STATES: tuple[str, ...] = tuple(status.value for status in RunStatus)
_RUN_LIST_STATE_STATUSES: dict[str, tuple[str, ...]] = {
    status.value: (status.value,) for status in RunStatus
}

#: The durable Run lifecycle facts that establish the Run state visible at an
#: arbitrary historical prefix. Only these events may advance the frozen state.
_PREFIX_RUN_STATUS: dict[str, RunStatus] = {
    EventType.RUN_RESERVED.value: RunStatus.QUEUED,
    EventType.RUN_STARTED.value: RunStatus.RUNNING,
    EventType.RUN_RECOVERING.value: RunStatus.RUNNING,
    EventType.RUN_RESUMED.value: RunStatus.RUNNING,
    EventType.RUN_INTERRUPTED.value: RunStatus.INTERRUPTED,
    EventType.RUN_PAUSED.value: RunStatus.WAITING_PAUSE,
    EventType.RUN_CONTINUED.value: RunStatus.RUNNING,
    EventType.RUN_COMPLETED.value: RunStatus.SUCCEEDED,
    EventType.RUN_FAILED.value: RunStatus.FAILED,
    EventType.RUN_CANCELLED.value: RunStatus.CANCELLED,
    EventType.RUN_TIMED_OUT.value: RunStatus.TIMED_OUT,
}

_RUN_EXECUTION_STATE: dict[RunStatus, str] = {
    RunStatus.QUEUED: "intent_recorded",
    RunStatus.RUNNING: "started",
    RunStatus.SUCCEEDED: "completed",
    RunStatus.FAILED: "failed",
    RunStatus.CANCELLED: "cancelled",
    RunStatus.TIMED_OUT: "timed_out",
    RunStatus.WAITING_APPROVAL: "waiting",
    RunStatus.WAITING_INPUT: "waiting",
    RunStatus.WAITING_RECONCILIATION: "waiting",
    RunStatus.WAITING_CHILD: "waiting",
    RunStatus.WAITING_PAUSE: "waiting",
    RunStatus.INTERRUPTED: "interrupted",
    RunStatus.RECOVERING: "started",
}

_TOOL_EXECUTION_STATE = {
    "succeeded": "completed",
    "failed": "failed",
    "rejected": "rejected",
    "timed_out": "timed_out",
    "cancelled": "cancelled",
    "unknown_outcome": "unknown_outcome",
}

_APPROVAL_EXECUTION_STATE = {
    "pending": "waiting",
    "approved": "resolved",
    "rejected": "rejected",
    "expired": "timed_out",
    "revoked": "cancelled",
    "consumed": "resolved",
}

_QUESTION_EXECUTION_STATE = {
    "pending": "waiting",
    "answered": "resolved",
    "cancelled": "cancelled",
    "expired": "timed_out",
}


class InspectorError(Exception):
    """Base class for Host Inspector failures."""


class InspectorRunNotFound(InspectorError):
    """The Run is not visible to this identity/session (same result as absent)."""


class InspectorCursorError(InspectorError):
    """A cursor is syntactically valid but can no longer be used."""

    code = "invalid_cursor"


class InspectorSnapshotRequired(InspectorError):
    """The caller must reload a snapshot before continuing replay."""

    code = "snapshot_required"


class InspectorDebugForbidden(InspectorError):
    """Reading a captured body requires the independent debug read permission."""

    code = "debug_capture_forbidden"

    def __init__(self, code: str = "debug_capture_forbidden") -> None:
        super().__init__(code)
        self.code = code


class InspectorPayloadNotFound(InspectorError):
    """The requested payload slot does not exist for this Run."""

    code = "capture_not_found"


class InspectorPayloadUnavailable(InspectorError):
    """The payload slot exists but can no longer be read."""

    code = "capture_unavailable"

    def __init__(self, code: str = "capture_unavailable") -> None:
        super().__init__(code)
        self.code = code


class InspectorInvalidThrough(InspectorError):
    """The ``through`` replay bound is missing or not a positive integer."""

    code = "invalid_through"


class InspectorThroughOutOfRetention(InspectorError):
    """The requested ``through`` bound precedes the earliest retained fact.

    A historical prefix that no longer exists must not be presented as an empty
    past; callers need to reload the current authorized view instead.
    """

    code = "through_out_of_retention"


class RunInspectorCaptures(Protocol):
    """Optional Host capture surface used for controlled payload descriptors."""

    def descriptors_for(
        self, run_id: str, *, now: datetime | None = None
    ) -> tuple[CapturedPayloadDescriptor, ...]: ...

    def read(
        self,
        *,
        tenant_id: str,
        principal_id: str,
        run_id: str,
        capture_id: str,
        now: datetime | None = None,
    ) -> DebugCaptureFact: ...

    def audit_for(self, run_id: str) -> tuple[CaptureAccessRecord, ...]: ...

    @property
    def policy(self) -> object: ...


class RunInspectorLifecycle(Protocol):
    """Optional safe lifecycle-call diagnostics owned by the Host kernel."""

    @property
    def diagnostics(self) -> tuple[LifecycleCallRecord, ...]: ...


class RunInspectorAuthorizer(Protocol):
    async def authorize_inspector_list(self, identity: AuthenticatedIdentity) -> None: ...

    async def authorize_inspector_run(
        self, identity: AuthenticatedIdentity, session_id: str, run_id: str
    ) -> None: ...


class RunInspectorReader(Protocol):
    async def read_inspector_slice(
        self,
        *,
        tenant_id: str,
        owner_ref: str,
        session_id: str,
        run_id: str,
        event_limit: int,
        after_sequence: int = 0,
        through_sequence: int | None = None,
    ) -> InspectorRunSlice | None: ...

    async def list_inspector_runs(
        self,
        *,
        tenant_id: str,
        owner_ref: str,
        limit: int,
        after_sort_key: str | None = None,
        after_run_id: str | None = None,
        statuses: tuple[str, ...] | None = None,
        query: str | None = None,
        since: str | None = None,
        until: str | None = None,
    ) -> tuple[InspectorRunRow, ...]: ...


@dataclass(frozen=True, slots=True)
class ExportBundle:
    """A bounded, authorized export of the safe Trace projection."""

    generated_at: str
    run: wire.RunSummary
    through_sequence: int
    earliest_sequence: int
    truncated_events: bool
    health: wire.TraceHealth
    events: tuple[wire.TraceEvent, ...]
    operations: tuple[wire.TraceOperation, ...]
    relations: tuple[wire.TraceRelation, ...]

    def to_dict(self) -> dict[str, object]:
        return {
            "schema_version": wire.SCHEMA_VERSION,
            "generated_at": self.generated_at,
            "run": self.run.to_dict(),
            "through_sequence": self.through_sequence,
            "earliest_sequence": self.earliest_sequence,
            "truncated_events": self.truncated_events,
            "health": self.health.to_dict(),
            "events": [event.to_dict() for event in self.events],
            "operations": [operation.to_dict() for operation in self.operations],
            "relations": [relation.to_dict() for relation in self.relations],
        }


@dataclass(frozen=True, slots=True)
class HealthReport:
    health: wire.TraceHealth

    def to_dict(self) -> dict[str, object]:
        return {"schema_version": wire.SCHEMA_VERSION, "health": self.health.to_dict()}


@dataclass(frozen=True, slots=True)
class RunListPage:
    items: tuple[wire.RunSummary, ...]
    next_cursor: str | None

    def to_dict(self) -> dict[str, object]:
        return {
            "schema_version": wire.SCHEMA_VERSION,
            "items": [item.to_dict() for item in self.items],
            "next_cursor": self.next_cursor,
        }


@dataclass(frozen=True, slots=True)
class InspectorSnapshot:
    run: wire.RunSummary
    through_sequence: int
    resume_cursor: wire.ReplayCursor
    earliest_sequence: int
    events: tuple[wire.TraceEvent, ...]
    operations: tuple[wire.TraceOperation, ...]
    relations: tuple[wire.TraceRelation, ...]
    health: wire.TraceHealth
    next_page_token: str | None

    def to_dict(self) -> dict[str, object]:
        return {
            "schema_version": wire.SCHEMA_VERSION,
            "run": self.run.to_dict(),
            "through_sequence": self.through_sequence,
            "resume_cursor": self.resume_cursor.to_dict(),
            "earliest_sequence": self.earliest_sequence,
            "events": [event.to_dict() for event in self.events],
            "operations": [operation.to_dict() for operation in self.operations],
            "relations": [relation.to_dict() for relation in self.relations],
            "health": self.health.to_dict(),
            "next_page_token": self.next_page_token,
        }


@dataclass(frozen=True, slots=True)
class InspectorEventPage:
    events: tuple[wire.TraceEvent, ...]
    operation_upserts: tuple[wire.TraceOperation, ...]
    relation_upserts: tuple[wire.TraceRelation, ...]
    through_sequence: int
    next_cursor: wire.ReplayCursor
    next_page_token: str | None
    # Internal only: the state generation this page was projected against. The
    # per-event SSE cursor must pin the same generation, so it is carried here
    # without widening the wire payload.
    generation: int = 0

    def to_dict(self) -> dict[str, object]:
        return {
            "schema_version": wire.SCHEMA_VERSION,
            "events": [event.to_dict() for event in self.events],
            "operation_upserts": [operation.to_dict() for operation in self.operation_upserts],
            "relation_upserts": [relation.to_dict() for relation in self.relation_upserts],
            "through_sequence": self.through_sequence,
            "next_cursor": self.next_cursor.to_dict(),
            "next_page_token": self.next_page_token,
        }


@dataclass(frozen=True, slots=True)
class InspectorWatermark:
    """The verified durable head of a Run at one read transaction."""

    run: wire.RunSummary
    through_sequence: int
    checked_at: str

    def to_dict(self) -> dict[str, object]:
        return {
            "schema_version": wire.SCHEMA_VERSION,
            "run": self.run.to_dict(),
            "through_sequence": self.through_sequence,
            "checked_at": self.checked_at,
        }


@dataclass(frozen=True, slots=True)
class PayloadDescriptorList:
    descriptors: tuple[wire.PayloadDescriptor, ...]

    def to_dict(self) -> dict[str, object]:
        return {
            "schema_version": wire.SCHEMA_VERSION,
            "payloads": [descriptor.to_dict() for descriptor in self.descriptors],
        }


@dataclass(frozen=True, slots=True)
class PayloadBody:
    descriptor: wire.PayloadDescriptor
    content: str

    def to_dict(self) -> dict[str, object]:
        return {
            "schema_version": wire.SCHEMA_VERSION,
            "descriptor": self.descriptor.to_dict(),
            "body": {"encoding": "utf-8", "content": self.content},
        }


@dataclass(frozen=True, slots=True)
class CaptureAuditPage:
    records: tuple[CaptureAccessRecord, ...]

    def to_dict(self) -> dict[str, object]:
        return {
            "schema_version": wire.SCHEMA_VERSION,
            "records": [record.to_dict() for record in self.records],
        }


@dataclass(frozen=True, slots=True)
class LifecycleDiagnosticsPage:
    available: bool
    records: tuple[LifecycleCallRecord, ...]

    def to_dict(self) -> dict[str, object]:
        return {
            "schema_version": wire.SCHEMA_VERSION,
            "available": self.available,
            "records": [
                {
                    "point": str(record.point),
                    "run_id": record.run_id,
                    "operation": record.operation,
                    "outcome": record.outcome.value,
                    "occurred_at": record.occurred_at,
                    "elapsed_ms": record.elapsed_ms,
                    "extension_id": record.extension_id,
                    "extension_version": record.extension_version,
                }
                for record in self.records
            ],
        }


def _slot_operation_id(run_id: str, descriptor: CapturedPayloadDescriptor) -> str:
    if descriptor.kind in {"tool_dispatch", "tool_settlement"} and descriptor.invocation_id:
        return wire.operation_id(run_id, "tool", descriptor.invocation_id)
    if descriptor.model_call_id:
        return wire.operation_id(run_id, "model", descriptor.model_call_id)
    if descriptor.invocation_id:
        return wire.operation_id(run_id, "tool", descriptor.invocation_id)
    return ""


#: ``CapturedPayloadDescriptor.quality`` is one of ``ok|redacted|truncated|unknown``.
#: The wire contract carries independent ``redacted``/``truncated`` flags. A
#: truncated capture overwrote the REDACTED status beforehand, so its redaction
#: flag is unknowable and stays ``None`` instead of being guessed.
_WIRE_QUALITY: dict[str, dict[str, bool | None]] = {
    "ok": {"redacted": False, "truncated": False},
    "redacted": {"redacted": True, "truncated": False},
    "truncated": {"redacted": None, "truncated": True},
    "unknown": {"redacted": None, "truncated": None},
}
_UNKNOWN_WIRE_QUALITY: dict[str, bool | None] = {"redacted": None, "truncated": None}


def _wire_quality(quality: str) -> dict[str, bool | None]:
    return dict(_WIRE_QUALITY.get(quality, _UNKNOWN_WIRE_QUALITY))


def _to_wire_descriptor(
    run_id: str, descriptor: CapturedPayloadDescriptor
) -> wire.PayloadDescriptor:
    return wire.PayloadDescriptor(
        slot_id=descriptor.slot_id,
        run_id=run_id,
        operation_id=_slot_operation_id(run_id, descriptor),
        kind=descriptor.kind,
        boundary=descriptor.boundary,
        capture_state=descriptor.capture_state,
        quality=_wire_quality(descriptor.quality),
        captured_at=descriptor.captured_at,
        expires_at=descriptor.expires_at,
        safe_code=descriptor.safe_code,
        byte_count=descriptor.byte_count,
    )


def _attach_payload_slots(
    operations: tuple[wire.TraceOperation, ...],
    descriptors: tuple[wire.PayloadDescriptor, ...],
    relations: tuple[wire.TraceRelation, ...] = (),
) -> tuple[wire.TraceOperation, ...]:
    """Attach wire descriptors to the operations they evidence.

    The attachment carries the full descriptor (never a bare slot id) so the
    consumer can render kind/boundary/capture state without resolving the
    top-level ``payload_descriptors`` list. Descriptors without a derivable
    operation stay readable through the dedicated payloads endpoint but are not
    attached to a fabricated node. Context-contribution and model-request
    captures are additionally attached to the synthesized context node that
    ``context_input`` relations point at, so the context snapshot's payload is
    discoverable where analysts look for it.
    """

    if not descriptors:
        return operations
    context_targets: dict[str, list[str]] = {}
    for relation in relations:
        if relation.kind == "context_input":
            context_targets.setdefault(relation.from_operation_id, []).append(
                relation.to_operation_id
            )
    slots: dict[str, list[wire.PayloadDescriptor]] = {}
    for descriptor in descriptors:
        if not descriptor.operation_id:
            continue
        slots.setdefault(descriptor.operation_id, []).append(descriptor)
        if descriptor.kind in {"context_contribution", "model_request"}:
            for context_operation_id in context_targets.get(descriptor.operation_id, ()):
                slots.setdefault(context_operation_id, []).append(descriptor)
    if not slots:
        return operations
    attached: list[wire.TraceOperation] = []
    for operation in operations:
        operation_slots = slots.get(operation.operation_id)
        if operation_slots:
            attached.append(
                wire.TraceOperation(
                    operation_id=operation.operation_id,
                    run_id=operation.run_id,
                    kind=operation.kind,
                    role=operation.role,
                    ids=operation.ids,
                    execution_state=operation.execution_state,
                    evidence=operation.evidence,
                    timing=operation.timing,
                    extension=operation.extension,
                    safe_code=operation.safe_code,
                    facts=operation.facts,
                    payload_slots=tuple(operation.payload_slots) + tuple(operation_slots),
                )
            )
        else:
            attached.append(operation)
    return tuple(attached)


def _digest_value(value: object) -> str:
    encoded = json.dumps(
        value, ensure_ascii=False, sort_keys=True, separators=(",", ":"), default=str
    )
    return hashlib.sha256(encoded.encode("utf-8")).hexdigest()


def _diff_ms(start: str | None, end: str | None) -> int | None:
    if start is None or end is None:
        return None
    try:
        delta = parse_utc(end) - parse_utc(start)
    except ValueError:
        return None
    return max(0, int(delta.total_seconds() * 1000))


def _event_evidence(event: EventEnvelope) -> dict[str, object]:
    return {
        "source": "journal_event",
        "run_id": event.run_id,
        "event_id": event.event_id,
        "sequence": int(event.sequence or 0),
    }


def _state_evidence(state: RunState, through_sequence: int) -> dict[str, object]:
    return {
        "source": "journal_state",
        "run_id": state.run_id,
        "state_version": state.state_version,
        "through_sequence": through_sequence,
    }


def _payload(event: EventEnvelope) -> Mapping[str, Any]:
    return event.payload if isinstance(event.payload, Mapping) else {}


def _text(payload: Mapping[str, Any], key: str) -> str | None:
    value = payload.get(key)
    return value if isinstance(value, str) and value else None


def _integer(payload: Mapping[str, Any], key: str) -> int | None:
    value = payload.get(key)
    return value if isinstance(value, int) and not isinstance(value, bool) else None


def _safe_web_facts(value: object) -> dict[str, object]:
    """Whitelist the bounded web facts one tool event may expose (``WEB-P4``)."""

    return wire.safe_web_facts(value)


def _safe_usage(value: object) -> dict[str, int] | None:
    if not isinstance(value, Mapping):
        return None
    usage = {
        key: value[key]
        for key in wire.USAGE_KEYS
        if isinstance(value.get(key), int)
        and not isinstance(value.get(key), bool)
        and value[key] >= 0
    }
    return usage or None


def _prefix_state(
    state: RunState,
    events: Sequence[EventEnvelope],
    through_sequence: int,
) -> RunState:
    """Reconstruct the Run state provable at an immutable historical prefix.

    The current ``RunState`` is authoritative only at the durable head. A frozen
    prefix must derive its status/timing from lifecycle facts at or before
    ``through_sequence``; ``state_version=0`` marks "historical version not
    provable" so clients cannot mistake it for a resumed generation.
    """

    status = RunStatus.QUEUED
    updated_at = state.created_at
    terminal_error: str | None = None
    for event in events:
        mapped = _PREFIX_RUN_STATUS.get(str(event.event_type))
        if mapped is None:
            continue
        status = mapped
        updated_at = event.occurred_at
        if mapped in TERMINAL_RUN_STATUSES:
            terminal_error = _text(_payload(event), "error_code")
    return replace(
        state,
        status=status,
        updated_at=updated_at,
        last_durable_sequence=int(through_sequence),
        state_version=0,
        terminal_error=terminal_error,
    )


_MODEL_CAPTURE_KINDS = frozenset({"model_request", "model_response", "context_contribution"})
_TOOL_CAPTURE_KINDS = frozenset({"tool_dispatch", "tool_settlement", "approval_detail"})


def _prefix_capture_evidence(events: Sequence[EventEnvelope]) -> set[tuple[str, str, str]]:
    """Return capture slots provable by immutable facts inside a frozen prefix.

    A body captured after ``through`` must not appear through an operation slot:
    only the committed boundary event that produced the capture may advertise it.
    """

    evidenced: set[tuple[str, str, str]] = set()
    for event in events:
        payload = _payload(event)
        kind = str(event.event_type)
        model_call_id = _text(payload, "model_call_id") or event.model_call_id
        invocation_id = _text(payload, "invocation_id") or event.invocation_id
        if kind == EventType.MODEL_STARTED.value and model_call_id:
            evidenced.add(("model_call_id", model_call_id, "model_request"))
            evidenced.add(("model_call_id", model_call_id, "context_contribution"))
        if (
            kind in (EventType.MODEL_COMPLETED.value, EventType.MODEL_FAILED.value)
            and model_call_id
        ):
            evidenced.add(("model_call_id", model_call_id, "model_response"))
        if kind == EventType.TOOL_INTENT.value and invocation_id:
            evidenced.add(("invocation_id", invocation_id, "tool_dispatch"))
        if (
            kind
            in (
                EventType.TOOL_COMPLETED.value,
                EventType.TOOL_FAILED.value,
                EventType.TOOL_UNKNOWN_OUTCOME.value,
                EventType.TOOL_RECONCILED.value,
            )
            and invocation_id
        ):
            evidenced.add(("invocation_id", invocation_id, "tool_settlement"))
        if kind in (EventType.APPROVAL_REQUESTED.value, EventType.APPROVAL_RESOLVED.value):
            approval_id = _text(payload, "approval_id")
            if approval_id:
                evidenced.add(("approval_id", approval_id, "approval_detail"))
            if invocation_id:
                evidenced.add(("invocation_id", invocation_id, "approval_detail"))
    return evidenced


def _filter_prefix_descriptors(
    descriptors: Sequence[CapturedPayloadDescriptor],
    evidenced: set[tuple[str, str, str]],
) -> tuple[CapturedPayloadDescriptor, ...]:
    kept: list[CapturedPayloadDescriptor] = []
    for descriptor in descriptors:
        key: tuple[str, str, str] | None = None
        if descriptor.kind in _MODEL_CAPTURE_KINDS and descriptor.model_call_id:
            key = ("model_call_id", descriptor.model_call_id, descriptor.kind)
        elif descriptor.kind in _TOOL_CAPTURE_KINDS and descriptor.invocation_id:
            key = ("invocation_id", descriptor.invocation_id, descriptor.kind)
        if key is not None and key in evidenced:
            kept.append(descriptor)
    return tuple(kept)


def _normalize_filter_boundary(value: str) -> str:
    """Normalize a Run list date bound for lexicographic Ordering comparison.

    Journal timestamps may carry fractional seconds, so the list read compares
    only the fixed-width ``YYYY-MM-DDTHH:MM:SS`` prefix. Bounds therefore include
    the whole second, matching the inclusive contract at second granularity.
    """

    parsed = parse_utc(value)
    return f"{parsed:%Y-%m-%dT%H:%M:%S}"


@dataclass(slots=True)
class _Draft:
    operation_id: str
    kind: str
    role: str | None
    ids: dict[str, str]
    state: str = "unknown"
    evidence: list[dict[str, object]] = field(default_factory=list)
    start_at: str | None = None
    end_at: str | None = None
    duration_ms: int | None = None
    basis: str = "unknown"
    code: str | None = None
    facts: dict[str, object] = field(default_factory=dict)
    extension: dict[str, object] | None = None
    start_evidence: dict[str, object] | None = None
    end_evidence: dict[str, object] | None = None
    first_sequence: int = 0

    def touch(self, evidence: dict[str, object]) -> None:
        if evidence not in self.evidence:
            self.evidence.append(evidence)

    def begin(self, at: str, evidence: dict[str, object]) -> None:
        if self.start_at is None:
            self.start_at = at
            self.start_evidence = evidence
            self.basis = "committed_lifecycle"

    def finish(
        self,
        at: str,
        evidence: dict[str, object],
        *,
        state: str,
        duration_ms: int | None = None,
        basis: str | None = None,
    ) -> None:
        self.end_at = at
        self.end_evidence = evidence
        self.state = state
        if duration_ms is not None:
            self.duration_ms = duration_ms
            self.basis = basis or "measured_boundary"
        elif self.basis == "unknown":
            self.basis = basis or "committed_lifecycle"

    def timing(self) -> dict[str, object]:
        if self.duration_ms is None and self.start_at is not None and self.end_at is not None:
            computed = _diff_ms(self.start_at, self.end_at)
            if computed is not None:
                self.duration_ms = computed
                if self.basis == "unknown":
                    self.basis = "committed_lifecycle"
        return {
            "start_at": self.start_at,
            "end_at": self.end_at,
            "duration_ms": self.duration_ms,
            "basis": self.basis,
            "start_evidence": self.start_evidence,
            "end_evidence": self.end_evidence,
        }


class _TraceBuilder:
    """Incrementally project committed events into runs/operations/relations."""

    def __init__(self, run_id: str, state: RunState, through_sequence: int) -> None:
        self.run_id = run_id
        self._drafts: dict[str, _Draft] = {}
        self._order: list[str] = []
        self._relations: dict[str, wire.TraceRelation] = {}
        self._event_ops: dict[str, str] = {}
        self._open_pause: str | None = None
        self._through = through_sequence
        self._terminal = state.status in TERMINAL_RUN_STATUSES
        self._run_evidence = _state_evidence(state, through_sequence)
        root = self._ensure(
            wire.operation_id(run_id, "run", run_id),
            "run",
            None,
            {"run_id": run_id},
            first_sequence=0,
        )
        root.state = _RUN_EXECUTION_STATE.get(state.status, "unknown")
        root.evidence.append(self._run_evidence)
        root.begin(state.created_at, self._run_evidence)
        if state.status in TERMINAL_RUN_STATUSES:
            root.finish(
                state.updated_at,
                self._run_evidence,
                state=root.state,
                duration_ms=_diff_ms(state.created_at, state.updated_at),
                basis="committed_lifecycle",
            )

    # -- primitives ---------------------------------------------------------

    def _ensure(
        self,
        operation_id: str,
        kind: str,
        role: str | None,
        ids: dict[str, str],
        *,
        first_sequence: int,
    ) -> _Draft:
        draft = self._drafts.get(operation_id)
        if draft is None:
            draft = _Draft(
                operation_id=operation_id,
                kind=kind,
                role=role,
                ids=ids,
                first_sequence=first_sequence,
            )
            self._drafts[operation_id] = draft
            self._order.append(operation_id)
        else:
            draft.ids.update({key: value for key, value in ids.items() if value})
        return draft

    def _relate(
        self,
        from_operation_id: str,
        to_operation_id: str,
        kind: str,
        evidence: dict[str, object],
        *,
        occurred_at: str | None = None,
        message_phase: str | None = None,
        boundary: str | None = None,
    ) -> None:
        if from_operation_id not in self._drafts or to_operation_id not in self._drafts:
            return
        if from_operation_id == to_operation_id:
            return
        relation_id = f"{kind}:{from_operation_id}:{to_operation_id}"
        existing = self._relations.get(relation_id)
        if existing is not None:
            if evidence not in existing.evidence:
                self._relations[relation_id] = wire.TraceRelation(
                    relation_id=relation_id,
                    run_id=self.run_id,
                    from_operation_id=from_operation_id,
                    to_operation_id=to_operation_id,
                    kind=kind,
                    evidence=existing.evidence + (evidence,),
                    occurred_at=existing.occurred_at or occurred_at,
                    message_phase=existing.message_phase,
                    boundary=existing.boundary,
                )
            return
        self._relations[relation_id] = wire.TraceRelation(
            relation_id=relation_id,
            run_id=self.run_id,
            from_operation_id=from_operation_id,
            to_operation_id=to_operation_id,
            kind=kind,
            evidence=(evidence,),
            occurred_at=occurred_at,
            message_phase=message_phase,
            boundary=boundary,
        )

    def _root_id(self) -> str:
        return wire.operation_id(self.run_id, "run", self.run_id)

    def _cause(self, event: EventEnvelope, op_id: str, evidence: dict[str, object]) -> None:
        cause = event.causation_id
        if cause is None:
            return
        cause_op = self._event_ops.get(cause)
        if cause_op is None:
            return
        self._relate(cause_op, op_id, "caused", evidence, occurred_at=event.occurred_at)

    # -- event ingestion ----------------------------------------------------

    def add(self, event: EventEnvelope) -> wire.TraceEvent:
        evidence = _event_evidence(event)
        trace_event = wire.TraceEvent(
            event_id=event.event_id,
            run_id=event.run_id,
            sequence=str(int(event.sequence or 0)),
            occurred_at=event.occurred_at,
            event_type=wire.event_type_for_wire(event),
            source_schema_version=str(getattr(event, "schema_version", "1.0")),
            ids=wire.event_ids(event),
            data=wire.safe_event_data(event),
        )
        op_id = self._consume(event, evidence)
        if op_id is not None:
            self._event_ops[event.event_id] = op_id
            self._cause(event, op_id, evidence)
        return trace_event

    def _consume(self, event: EventEnvelope, evidence: dict[str, object]) -> str | None:
        kind = event.event_type
        payload = _payload(event)
        sequence = int(event.sequence or 0)
        if kind in (EventType.RUN_STARTED, EventType.RUN_RESERVED):
            root = self._drafts[self._root_id()]
            root.state = "started" if kind == EventType.RUN_STARTED else "intent_recorded"
            root.begin(event.occurred_at, evidence)
            root.touch(evidence)
            return root.operation_id
        if kind in (
            EventType.RUN_COMPLETED,
            EventType.RUN_FAILED,
            EventType.RUN_CANCELLED,
            EventType.RUN_TIMED_OUT,
        ):
            root = self._drafts[self._root_id()]
            state = {
                EventType.RUN_COMPLETED: "completed",
                EventType.RUN_FAILED: "failed",
                EventType.RUN_CANCELLED: "cancelled",
                EventType.RUN_TIMED_OUT: "timed_out",
            }[EventType(kind)]
            root.finish(event.occurred_at, evidence, state=state)
            root.touch(evidence)
            root.code = wire.safe_error(_text(payload, "error_code"))
            return root.operation_id
        if kind in (EventType.RUN_INTERRUPTED, EventType.RUN_RECOVERING, EventType.RUN_RESUMED):
            root = self._drafts[self._root_id()]
            root.state = {
                EventType.RUN_INTERRUPTED: "interrupted",
                EventType.RUN_RECOVERING: "started",
                EventType.RUN_RESUMED: "started",
            }[EventType(kind)]
            root.touch(evidence)
            return root.operation_id
        if kind == EventType.RUN_PAUSED:
            root = self._drafts[self._root_id()]
            root.state = "waiting"
            root.touch(evidence)
            pause_ref = _text(payload, "pause_ref") or f"sequence-{sequence}"
            pause_id = wire.operation_id(self.run_id, "pause_wait", pause_ref)
            pause = self._ensure(
                pause_id,
                "pause_wait",
                None,
                {"pause_ref": pause_ref},
                first_sequence=sequence,
            )
            pause.begin(event.occurred_at, evidence)
            pause.state = "waiting"
            pause.touch(evidence)
            self._open_pause = pause_id
            self._relate(
                self._root_id(), pause_id, "contains", evidence, occurred_at=event.occurred_at
            )
            return pause_id
        if kind == EventType.RUN_CONTINUED:
            root = self._drafts[self._root_id()]
            root.state = "started"
            root.touch(evidence)
            if self._open_pause is not None:
                pause = self._drafts[self._open_pause]
                pause.finish(event.occurred_at, evidence, state="resolved")
                pause.touch(evidence)
                self._open_pause = None
                return pause.operation_id
            return root.operation_id
        if kind in (EventType.MODEL_STARTED, EventType.MODEL_COMPLETED, EventType.MODEL_FAILED):
            return self._consume_model(event, evidence)
        if kind in (
            EventType.TOOL_INTENT,
            EventType.TOOL_COMPLETED,
            EventType.TOOL_FAILED,
            EventType.TOOL_UNKNOWN_OUTCOME,
            EventType.TOOL_RECONCILED,
        ):
            return self._consume_tool(event, evidence)
        if kind in (
            EventType.APPROVAL_REQUESTED,
            EventType.APPROVAL_RESOLVED,
        ):
            return self._consume_approval(event, evidence)
        if kind in (
            EventType.APPROVAL_REVIEW_STARTED,
            EventType.APPROVAL_REVIEW_RESOLVED,
            EventType.APPROVAL_REVIEW_APPLIED,
        ):
            return self._consume_review(event, evidence)
        if kind in (EventType.USER_INPUT_REQUESTED, EventType.USER_INPUT_ANSWERED):
            return self._consume_user_input(event, evidence)
        if kind in (
            EventType.CONTEXT_COMPACTION_STARTED,
            EventType.CONTEXT_COMPACTION_PROGRESS,
            EventType.CONTEXT_COMPACTION_COMPLETED,
            EventType.CONTEXT_COMPACTION_FAILED,
        ):
            return self._consume_compaction(event, evidence)
        return None

    def _consume_model(self, event: EventEnvelope, evidence: dict[str, object]) -> str:
        payload = _payload(event)
        model_call_id = _text(payload, "model_call_id") or event.model_call_id
        if model_call_id is None:
            model_call_id = f"unknown-{event.event_id}"
        op_id = wire.operation_id(self.run_id, "model", model_call_id)
        ids = {"model_call_id": model_call_id}
        if event.step_id:
            ids["step_id"] = event.step_id
        draft = self._ensure(
            op_id, "model", "model_call", ids, first_sequence=int(event.sequence or 0)
        )
        draft.touch(evidence)
        if event.event_type == EventType.MODEL_STARTED:
            draft.begin(event.occurred_at, evidence)
            draft.state = "started"
            for key in ("provider_id", "model_id", "compaction_count"):
                value = payload.get(key)
                if (
                    isinstance(value, str)
                    and value
                    or isinstance(value, int)
                    and not isinstance(value, bool)
                ):
                    draft.facts[key] = value
            call_kind = wire.safe_model_call_kind(payload.get("call_kind"))
            if call_kind is not None:
                draft.facts["call_kind"] = call_kind
            attempt = wire.safe_model_attempt(payload.get("attempt"))
            if attempt is not None:
                draft.facts["attempt"] = attempt
            snapshot_ref = _text(payload, "context_snapshot_ref")
            if snapshot_ref is not None:
                snapshot_hash = _text(payload, "context_snapshot_hash") or ""
                ctx_id = wire.operation_id(self.run_id, "context", snapshot_ref)
                context = self._ensure(
                    ctx_id,
                    "context",
                    "context_snapshot",
                    {
                        "context_snapshot_ref": snapshot_ref,
                        **({"context_snapshot_hash": snapshot_hash} if snapshot_hash else {}),
                    },
                    first_sequence=int(event.sequence or 0),
                )
                context.state = "completed"
                context.touch(evidence)
                self._relate(
                    op_id, ctx_id, "context_input", evidence, occurred_at=event.occurred_at
                )
                self._relate(
                    self._root_id(), ctx_id, "contains", evidence, occurred_at=event.occurred_at
                )
            self._relate(
                self._root_id(), op_id, "contains", evidence, occurred_at=event.occurred_at
            )
            return op_id
        if event.event_type == EventType.MODEL_COMPLETED:
            latency = _integer(payload, "latency_ms")
            draft.finish(
                event.occurred_at,
                evidence,
                state="completed",
                duration_ms=latency,
                basis="measured_boundary" if latency is not None else None,
            )
            finish_reason = _text(payload, "finish_reason")
            if finish_reason is not None:
                draft.facts["finish_reason"] = finish_reason
            decision = payload.get("decision")
            decision_kind: str | None = None
            if isinstance(decision, str) and decision:
                decision_kind = decision
            elif isinstance(decision, Mapping):
                decision_kind = _text(decision, "kind")
            if decision_kind is not None:
                draft.facts["decision_kind"] = decision_kind
            call_kind = wire.safe_model_call_kind(payload.get("call_kind"))
            if call_kind is not None:
                draft.facts["call_kind"] = call_kind
            attempt = wire.safe_model_attempt(payload.get("attempt"))
            if attempt is not None:
                draft.facts["attempt"] = attempt
            first_token_latency = _integer(payload, "first_token_latency_ms")
            if first_token_latency is not None:
                draft.facts["first_token_latency_ms"] = first_token_latency
            usage = _safe_usage(payload.get("usage"))
            if usage is not None:
                draft.facts["usage"] = usage
            provider_usage = wire.event_provider_usage(payload)
            if provider_usage is not None:
                draft.facts["provider_usage"] = provider_usage
        else:
            draft.finish(event.occurred_at, evidence, state="failed")
            draft.code = _text(payload, "error_code")
            call_kind = wire.safe_model_call_kind(payload.get("call_kind"))
            if call_kind is not None:
                draft.facts["call_kind"] = call_kind
            attempt = wire.safe_model_attempt(payload.get("attempt"))
            if attempt is not None:
                draft.facts["attempt"] = attempt
            for key in ("usage_source", "context_snapshot_ref"):
                value = _text(payload, key)
                if value is not None:
                    draft.facts[key] = value
            usage_complete = payload.get("usage_complete")
            if isinstance(usage_complete, bool):
                draft.facts["usage_complete"] = usage_complete
            usage = _safe_usage(payload.get("usage"))
            if usage is not None:
                draft.facts["usage"] = usage
            provider_usage = wire.event_provider_usage(payload)
            if provider_usage is not None:
                draft.facts["provider_usage"] = provider_usage
        self._relate(self._root_id(), op_id, "contains", evidence, occurred_at=event.occurred_at)
        return op_id

    def _consume_tool(self, event: EventEnvelope, evidence: dict[str, object]) -> str:
        payload = _payload(event)
        invocation_id = _text(payload, "invocation_id") or event.invocation_id
        if invocation_id is None:
            invocation_id = f"unknown-{event.event_id}"
        op_id = wire.operation_id(self.run_id, "tool", invocation_id)
        ids = {"invocation_id": invocation_id}
        for key in ("capability_id", "action_id"):
            value = _text(payload, key)
            if value is not None:
                ids[key] = value
        if event.model_call_id:
            ids["model_call_id"] = event.model_call_id
        if event.step_id:
            ids["step_id"] = event.step_id
        draft = self._ensure(
            op_id, "tool", "tool_invocation", ids, first_sequence=int(event.sequence or 0)
        )
        draft.touch(evidence)
        if event.event_type == EventType.TOOL_INTENT:
            draft.begin(event.occurred_at, evidence)
            draft.state = "intent_recorded"
            self._relate(
                self._root_id(), op_id, "contains", evidence, occurred_at=event.occurred_at
            )
            proposer = event.model_call_id
            if proposer is not None:
                model_op = wire.operation_id(self.run_id, "model", proposer)
                if model_op in self._drafts:
                    self._relate(
                        model_op, op_id, "model_proposed", evidence, occurred_at=event.occurred_at
                    )
            return op_id
        if event.event_type == EventType.TOOL_COMPLETED:
            status = _text(payload, "status") or "succeeded"
            latency = _integer(payload, "latency_ms")
            draft.finish(
                event.occurred_at,
                evidence,
                state=_TOOL_EXECUTION_STATE.get(status, "completed"),
                duration_ms=latency,
                basis="measured_boundary" if latency is not None else None,
            )
        elif event.event_type == EventType.TOOL_FAILED:
            status = _text(payload, "status") or "failed"
            latency = _integer(payload, "latency_ms")
            draft.finish(
                event.occurred_at,
                evidence,
                state=_TOOL_EXECUTION_STATE.get(status, "failed"),
                duration_ms=latency,
                basis="measured_boundary" if latency is not None else None,
            )
            draft.code = _text(payload, "error_code")
        elif event.event_type == EventType.TOOL_UNKNOWN_OUTCOME:
            latency = _integer(payload, "latency_ms")
            draft.finish(
                event.occurred_at,
                evidence,
                state="unknown_outcome",
                duration_ms=latency,
                basis="measured_boundary" if latency is not None else None,
            )
            wait_id = wire.operation_id(self.run_id, "reconciliation_wait", invocation_id)
            wait = self._ensure(
                wait_id,
                "reconciliation_wait",
                None,
                {"invocation_id": invocation_id},
                first_sequence=int(event.sequence or 0),
            )
            wait.begin(event.occurred_at, evidence)
            wait.state = "waiting"
            wait.touch(evidence)
            self._relate(
                self._root_id(), wait_id, "contains", evidence, occurred_at=event.occurred_at
            )
            self._relate(op_id, wait_id, "requested_wait", evidence, occurred_at=event.occurred_at)
            self._relate(
                self._root_id(), op_id, "contains", evidence, occurred_at=event.occurred_at
            )
            return op_id
        else:  # TOOL_RECONCILED
            outcome = _text(payload, "outcome") or "unknown"
            draft.state = "resolved" if outcome != "unknown" else "unknown_outcome"
            draft.touch(evidence)
            draft.facts["reconciliation_outcome"] = outcome
            source = _text(payload, "source")
            if source is not None:
                draft.facts["reconciliation_source"] = source
            wait_id = wire.operation_id(self.run_id, "reconciliation_wait", invocation_id)
            if wait_id in self._drafts:
                wait = self._drafts[wait_id]
                wait.finish(event.occurred_at, evidence, state="resolved")
                wait.touch(evidence)
                self._relate(wait_id, op_id, "reconciles", evidence, occurred_at=event.occurred_at)
        for key in ("status", "latency_ms", "output_digest", "error_category"):
            value = payload.get(key)
            if (
                isinstance(value, str)
                and value
                or isinstance(value, int)
                and not isinstance(value, bool)
            ):
                draft.facts[key] = value
        web_facts = _safe_web_facts(payload.get("web_facts"))
        if web_facts:
            draft.facts["web_facts"] = web_facts
        self._relate(self._root_id(), op_id, "contains", evidence, occurred_at=event.occurred_at)
        return op_id

    def _consume_approval(self, event: EventEnvelope, evidence: dict[str, object]) -> str:
        payload = _payload(event)
        approval_id = _text(payload, "approval_id") or f"unknown-{event.event_id}"
        invocation_id = _text(payload, "invocation_id") or event.invocation_id or ""
        op_id = wire.operation_id(self.run_id, "approval_wait", approval_id)
        ids = {"approval_id": approval_id}
        if invocation_id:
            ids["invocation_id"] = invocation_id
        draft = self._ensure(
            op_id, "approval_wait", "approval", ids, first_sequence=int(event.sequence or 0)
        )
        draft.touch(evidence)
        expires_at = _text(payload, "expires_at")
        if expires_at is not None:
            draft.facts["expires_at"] = expires_at
        if event.event_type == EventType.APPROVAL_REQUESTED:
            draft.begin(event.occurred_at, evidence)
            draft.state = "waiting"
            tool_op = (
                wire.operation_id(self.run_id, "tool", invocation_id) if invocation_id else None
            )
            if tool_op is not None:
                self._relate(
                    tool_op, op_id, "requested_wait", evidence, occurred_at=event.occurred_at
                )
        else:
            status = _text(payload, "status") or "pending"
            state = _APPROVAL_EXECUTION_STATE.get(status, "unknown")
            if state == "waiting":
                draft.state = "waiting"
            else:
                draft.finish(event.occurred_at, evidence, state=state)
            tool_op = (
                wire.operation_id(self.run_id, "tool", invocation_id) if invocation_id else None
            )
            if tool_op is not None and state != "waiting":
                self._relate(
                    op_id, tool_op, "resolved_wait", evidence, occurred_at=event.occurred_at
                )
        self._relate(self._root_id(), op_id, "contains", evidence, occurred_at=event.occurred_at)
        return op_id

    def _consume_review(self, event: EventEnvelope, evidence: dict[str, object]) -> str:
        payload = _payload(event)
        review_id = _text(payload, "review_id") or f"unknown-{event.event_id}"
        invocation_id = _text(payload, "invocation_id") or event.invocation_id or ""
        op_id = wire.operation_id(self.run_id, "hook", review_id)
        draft = self._ensure(
            op_id,
            "hook",
            "reviewer",
            {"review_id": review_id},
            first_sequence=int(event.sequence or 0),
        )
        draft.touch(evidence)
        reviewer_id = _text(payload, "reviewer_id")
        reviewer_version = _text(payload, "reviewer_version")
        if reviewer_id is not None:
            draft.ids["reviewer_id"] = reviewer_id
        if reviewer_version is not None:
            draft.ids["reviewer_version"] = reviewer_version
        extension = dict(draft.extension or {})
        extension.setdefault("point", "approval.review")
        extension["id"] = review_id
        if reviewer_version is not None:
            extension["version"] = reviewer_version
        if event.event_type == EventType.APPROVAL_REVIEW_STARTED:
            draft.begin(event.occurred_at, evidence)
            draft.state = "started"
            self._relate(
                self._root_id(), op_id, "contains", evidence, occurred_at=event.occurred_at
            )
        elif event.event_type == EventType.APPROVAL_REVIEW_RESOLVED:
            draft.finish(event.occurred_at, evidence, state="completed")
            elapsed = _integer(payload, "elapsed_ms")
            if elapsed is not None:
                draft.facts["elapsed_ms"] = elapsed
        else:  # APPLIED
            decision = _text(payload, "decision")
            if decision == "escalate":
                draft.state = "waiting"
                extension["returned_code"] = decision
            else:
                draft.state = "completed"
                extension["applied_code"] = decision or ""
        draft.extension = extension
        tool_op = wire.operation_id(self.run_id, "tool", invocation_id) if invocation_id else None
        if tool_op is not None and tool_op in self._drafts:
            self._relate(op_id, tool_op, "reviewed", evidence, occurred_at=event.occurred_at)
        return op_id

    def _consume_user_input(self, event: EventEnvelope, evidence: dict[str, object]) -> str:
        payload = _payload(event)
        question_id = _text(payload, "question_id") or f"unknown-{event.event_id}"
        invocation_id = _text(payload, "invocation_id") or event.invocation_id or ""
        op_id = wire.operation_id(self.run_id, "user_input_wait", question_id)
        ids = {"question_id": question_id}
        if invocation_id:
            ids["invocation_id"] = invocation_id
        draft = self._ensure(
            op_id, "user_input_wait", "user_input", ids, first_sequence=int(event.sequence or 0)
        )
        draft.touch(evidence)
        if event.event_type == EventType.USER_INPUT_REQUESTED:
            draft.begin(event.occurred_at, evidence)
            draft.state = "waiting"
            tool_op = (
                wire.operation_id(self.run_id, "tool", invocation_id) if invocation_id else None
            )
            if tool_op is not None:
                self._relate(
                    tool_op, op_id, "requested_wait", evidence, occurred_at=event.occurred_at
                )
        else:
            status = _text(payload, "status") or "pending"
            state = _QUESTION_EXECUTION_STATE.get(status, "unknown")
            if state == "waiting":
                draft.state = "waiting"
            else:
                draft.finish(event.occurred_at, evidence, state=state)
            tool_op = (
                wire.operation_id(self.run_id, "tool", invocation_id) if invocation_id else None
            )
            if tool_op is not None and state != "waiting":
                self._relate(
                    op_id, tool_op, "resolved_wait", evidence, occurred_at=event.occurred_at
                )
        self._relate(self._root_id(), op_id, "contains", evidence, occurred_at=event.occurred_at)
        return op_id

    def _consume_compaction(self, event: EventEnvelope, evidence: dict[str, object]) -> str:
        payload = _payload(event)
        operation_id = _text(payload, "operation_id") or f"unknown-{event.event_id}"
        op_id = wire.operation_id(self.run_id, "compaction", operation_id)
        ids = {"operation_id": operation_id}
        strategy = _text(payload, "strategy")
        if strategy is not None:
            ids["strategy"] = strategy
        draft = self._ensure(
            op_id, "compaction", "context_compaction", ids, first_sequence=int(event.sequence or 0)
        )
        draft.touch(evidence)
        for key in (
            "strategy",
            "ordinal",
            "phase",
            "estimated_tokens_before",
            "estimated_tokens_after",
            "entry_count",
            "summary_version",
            "duration_ms",
            "error_code",
            "model_call_id",
        ):
            value = payload.get(key)
            if (
                isinstance(value, str)
                and value
                or isinstance(value, int)
                and not isinstance(value, bool)
            ):
                draft.facts[key] = value
        if event.event_type == EventType.CONTEXT_COMPACTION_STARTED:
            draft.begin(event.occurred_at, evidence)
            draft.state = "started"
        elif event.event_type == EventType.CONTEXT_COMPACTION_PROGRESS:
            draft.state = "started"
            draft.touch(evidence)
        elif event.event_type == EventType.CONTEXT_COMPACTION_COMPLETED:
            duration = _integer(payload, "duration_ms")
            draft.finish(
                event.occurred_at,
                evidence,
                state="completed",
                duration_ms=duration,
                basis="measured_boundary" if duration is not None else None,
            )
        else:
            duration = _integer(payload, "duration_ms")
            draft.finish(
                event.occurred_at,
                evidence,
                state="failed",
                duration_ms=duration,
                basis="measured_boundary" if duration is not None else None,
            )
            draft.code = _text(payload, "error_code")
        self._relate(self._root_id(), op_id, "contains", evidence, occurred_at=event.occurred_at)
        return op_id

    # -- output -------------------------------------------------------------

    def finish(self) -> tuple[tuple[wire.TraceOperation, ...], tuple[wire.TraceRelation, ...]]:
        operations: list[wire.TraceOperation] = []
        ordered_ids = sorted(
            self._order, key=lambda item: (self._drafts[item].first_sequence, item)
        )
        for op_id in ordered_ids:
            draft = self._drafts[op_id]
            operations.append(
                wire.TraceOperation(
                    operation_id=draft.operation_id,
                    run_id=self.run_id,
                    kind=draft.kind,
                    role=draft.role,
                    ids=dict(draft.ids),
                    execution_state=draft.state,
                    evidence=tuple(draft.evidence),
                    timing=draft.timing(),
                    extension=draft.extension,
                    safe_code=draft.code,
                    facts=draft.facts or None,
                    payload_slots=(),
                )
            )
        return tuple(operations), tuple(self._relations.values())


def _run_summary(state: RunState, session_id: str, through_sequence: int) -> wire.RunSummary:
    state_evidence = _state_evidence(state, through_sequence)
    started_at = state.created_at if state.last_durable_sequence > 0 else None
    ended_at = state.updated_at if state.status in TERMINAL_RUN_STATUSES else None
    evidence = [state_evidence]
    return wire.RunSummary(
        run_id=state.run_id,
        session_id=session_id,
        run_kind=state.run_kind,
        state_version=state.state_version,
        execution_state=state.status.value,
        created_at=state.created_at,
        updated_at=state.updated_at,
        started_at=started_at,
        ended_at=ended_at,
        last_durable_sequence=state.last_durable_sequence,
        safe_error_code=wire.safe_error(state.terminal_error),
        usage=None,
        evidence=tuple(evidence),
    )


class RunInspectorReaderError(RuntimeError):
    """The Journal read path failed unexpectedly."""


def _build_health(
    *,
    state: RunState,
    events: Sequence[EventEnvelope],
    earliest_sequence: int,
    checked_through: int,
    has_more: bool,
    checked_at: str,
) -> wire.TraceHealth:
    issues: list[wire.TraceIssue] = []
    terminal = state.status in TERMINAL_RUN_STATUSES
    # A bounded page may not contain the terminal fact yet; claiming it is
    # missing would be a false positive, so it is only checked on a complete
    # prefix.
    complete_prefix = not has_more
    integrity = check_trace_integrity(events, expect_terminal=terminal and complete_prefix)
    rules = {issue.rule for issue in integrity.issues}

    sequences: dict[int, EventEnvelope] = {}
    seen_ids: dict[str, EventEnvelope] = {}
    previous: EventEnvelope | None = None
    first_gap: EventEnvelope | None = None
    first_duplicate: EventEnvelope | None = None
    first_conflict: EventEnvelope | None = None
    first_unknown_cause: EventEnvelope | None = None
    first_unsupported: EventEnvelope | None = None
    first_skew: EventEnvelope | None = None
    last_occurred: datetime | None = None
    for event in events:
        sequence = int(event.sequence or 0)
        if event.event_id in seen_ids:
            first_duplicate = first_duplicate or event
        seen_ids.setdefault(event.event_id, event)
        if sequence in sequences:
            first_conflict = first_conflict or event
        if previous is not None and sequence != int(previous.sequence or 0) + 1:
            first_gap = first_gap or event
        if event.causation_id is not None and event.causation_id not in seen_ids:
            # The cause may appear later in the same ordered prefix; re-checked below.
            first_unknown_cause = first_unknown_cause or event
        sequences[sequence] = event
        previous = event
        try:
            occurred = parse_utc(event.occurred_at)
        except ValueError:
            occurred = None
        if occurred is not None and last_occurred is not None and occurred < last_occurred:
            first_skew = first_skew or event
        if occurred is not None:
            last_occurred = occurred
        if wire.event_type_for_wire(event) == wire.UNMAPPED_EVENT_TYPE:
            first_unsupported = first_unsupported or event
    if "unknown_causation" in rules:
        known = set(seen_ids)
        first_unknown_cause = next(
            (
                event
                for event in events
                if event.causation_id is not None and event.causation_id not in known
            ),
            None,
        )
    else:
        first_unknown_cause = None

    if (
        "conflicting_duplicate" in rules
        or "duplicate_event" in rules
        or "duplicate_event_sequence" in rules
    ):
        evidence = _event_evidence(first_conflict or first_duplicate or events[0])
        issues.append(wire.TraceIssue("conflicting_duplicate", "error", (evidence,)))
    if "sequence_gap" in rules and first_gap is not None:
        evidence = _event_evidence(first_gap)
        issues.append(wire.TraceIssue("sequence_gap", "error", (evidence,)))
    if "missing_terminal_fact" in rules:
        evidence = _state_evidence(state, checked_through)
        issues.append(wire.TraceIssue("missing_terminal", "error", (evidence,)))
    if first_unknown_cause is not None:
        evidence = _event_evidence(first_unknown_cause)
        issues.append(wire.TraceIssue("unresolved_relation", "warning", (evidence,)))
    if earliest_sequence > 1:
        evidence = _state_evidence(state, checked_through)
        issues.append(
            wire.TraceIssue(
                "retained_history_partial",
                "info",
                (evidence,),
                range={"earliest_sequence": earliest_sequence, "through_sequence": checked_through},
            )
        )
    if first_unsupported is not None:
        evidence = _event_evidence(first_unsupported)
        issues.append(wire.TraceIssue("unsupported_event", "warning", (evidence,)))
    if first_skew is not None:
        evidence = _event_evidence(first_skew)
        issues.append(wire.TraceIssue("clock_skew", "warning", (evidence,)))

    # Operation-level checks use the same committed prefix the events page saw.
    builder = _TraceBuilder(state.run_id, state, checked_through)
    for event in events:
        builder.add(event)
    operations, _ = builder.finish()
    open_states = {"intent_recorded", "started", "waiting", "unknown"}
    if terminal and complete_prefix:
        for operation in operations:
            if operation.kind == "run":
                continue
            if operation.execution_state in open_states:
                evidence = (
                    operation.evidence[-1]
                    if operation.evidence
                    else _state_evidence(state, checked_through)
                )
                issues.append(wire.TraceIssue("incomplete_operation", "warning", (evidence,)))
    if terminal and complete_prefix:
        # Unknown outcomes only settle through the terminal prefix; on a
        # truncated page they are reported by the completed check instead.
        for operation in operations:
            if operation.execution_state == "unknown_outcome":
                evidence = (
                    operation.evidence[-1]
                    if operation.evidence
                    else _state_evidence(state, checked_through)
                )
                issues.append(wire.TraceIssue("unknown_effect", "warning", (evidence,)))

    deduped: list[wire.TraceIssue] = []
    seen: set[tuple[str, str]] = set()
    for issue in issues:
        key = (
            issue.code,
            json.dumps(issue.evidence[0] if issue.evidence else {}, sort_keys=True),
        )
        if key in seen:
            continue
        seen.add(key)
        deduped.append(issue)
    phase = "not_checked" if not events else wire.health_phase(tuple(deduped))
    return wire.TraceHealth(
        run_id=state.run_id,
        through_sequence=checked_through,
        checked_at=checked_at,
        phase=phase,
        coverage="durable_only",
        checked_range={
            "earliest_sequence": earliest_sequence,
            "through_sequence": checked_through,
        },
        issues=tuple(deduped),
    )


def _encode_token(payload: Mapping[str, object], key: bytes) -> str:
    raw = json.dumps(payload, sort_keys=True, separators=(",", ":")).encode("utf-8")
    signature = hmac.new(key, raw, hashlib.sha256).digest()
    return base64.urlsafe_b64encode(raw + signature).decode("ascii").rstrip("=")


def _decode_token(token: str, key: bytes) -> dict[str, object]:
    try:
        raw = base64.urlsafe_b64decode(token + "=" * (-len(token) % 4))
    except ValueError:
        raise InspectorCursorError("invalid_cursor") from None
    payload, signature = raw[:-32], raw[-32:]
    if not hmac.compare_digest(hmac.new(key, payload, hashlib.sha256).digest(), signature):
        raise InspectorCursorError("invalid_cursor")
    try:
        value = json.loads(payload)
    except ValueError:
        raise InspectorCursorError("invalid_cursor") from None
    if not isinstance(value, dict) or value.get("v") != wire.SCHEMA_VERSION:
        raise InspectorCursorError("invalid_cursor")
    canonical = base64.urlsafe_b64encode(payload + signature).decode("ascii").rstrip("=")
    if token != canonical:
        raise InspectorCursorError("invalid_cursor")
    return value


class RunInspectorService:
    """Read-only Run Inspector aggregate API used by the Host HTTP layer."""

    def __init__(
        self,
        *,
        authorizer: RunInspectorAuthorizer,
        reader: RunInspectorReader,
        captures: RunInspectorCaptures | None = None,
        lifecycle: RunInspectorLifecycle | None = None,
        cursor_key: bytes | None = None,
        clock: Callable[[], str] = utc_now,
    ) -> None:
        self._authorizer = authorizer
        self._reader = reader
        self._captures = captures
        self._lifecycle = lifecycle
        self._key = cursor_key or os.urandom(32)
        self._clock = clock

    # -- cursor helpers -----------------------------------------------------

    def _scope(self, identity: AuthenticatedIdentity) -> dict[str, object]:
        return {"tenant": identity.tenant_id, "owner": identity.owner_ref}

    def _token(self, kind: str, identity: AuthenticatedIdentity, **fields: object) -> str:
        payload: dict[str, object] = {
            "v": wire.SCHEMA_VERSION,
            "kind": kind,
            "iat": self._clock(),
        }
        payload.update(self._scope(identity))
        payload.update(fields)
        return _encode_token(payload, self._key)

    def _verify(
        self,
        token: str,
        *,
        kind: str,
        identity: AuthenticatedIdentity,
        run_id: str | None = None,
    ) -> dict[str, object]:
        value = _decode_token(token, self._key)
        if value.get("kind") != kind:
            raise InspectorCursorError("invalid_cursor")
        if value.get("tenant") != identity.tenant_id or value.get("owner") != identity.owner_ref:
            raise InspectorCursorError("invalid_cursor")
        if run_id is not None and value.get("run_id") != run_id:
            raise InspectorCursorError("invalid_cursor")
        return value

    async def _frozen_view(
        self,
        identity: AuthenticatedIdentity,
        slice_: InspectorRunSlice,
        *,
        session_id: str,
        run_id: str,
        effective_through: int,
    ) -> tuple[RunState, tuple[EventEnvelope, ...] | None]:
        """Return the prefix-provable RunState and the bounded prefix events.

        ``None`` events mean the projection is still at the durable head and must
        keep using the current RunState unchanged. A frozen prefix re-reads the
        bounded retained prefix because the paged slice may not contain the Run
        lifecycle facts needed to prove the historical state.
        """

        if effective_through >= int(slice_.completed_through):
            return slice_.state, None
        prefix = await self._reader.read_inspector_slice(
            tenant_id=identity.tenant_id,
            owner_ref=identity.owner_ref,
            session_id=session_id,
            run_id=run_id,
            event_limit=EXPORT_MAX_EVENTS,
            through_sequence=effective_through,
        )
        if prefix is not None and prefix.has_more:
            # A prefix that cannot be proven from one bounded read must fail
            # closed instead of projecting a silently truncated history.
            raise InspectorSnapshotRequired("replay prefix exceeds the bounded window")
        events = tuple(prefix.events) if prefix is not None else tuple(slice_.events)
        return _prefix_state(slice_.state, events, effective_through), events

    async def _list_run_visible(
        self, identity: AuthenticatedIdentity, row: InspectorRunRow
    ) -> bool:
        """Re-check the per-Run read authorization for one list row.

        Session deletion and delegation revocation must hide Runs from the list
        exactly like a direct Run read; the owner-scoped SQL scan alone cannot
        prove the Session still exists.
        """

        try:
            await self._authorizer.authorize_inspector_run(identity, row.session_id, row.run_id)
        except (SessionAccessDenied, InspectorRunNotFound):
            return False
        return True

    @staticmethod
    def _normalize_list_filter(
        *,
        state: str | None,
        query: str | None,
        since: str | None,
        until: str | None,
    ) -> dict[str, object]:
        """Validate and normalize the Run list filters bound into the cursor."""

        if state is not None and state not in RUN_LIST_STATES:
            raise ValueError("state filter is not supported")
        normalized_query: str | None = query.strip() if query is not None else ""
        if not normalized_query:
            normalized_query = None
        elif len(normalized_query) > 200 or any(ord(char) < 32 for char in normalized_query):
            raise ValueError("q filter is malformed")
        normalized_since = _normalize_filter_boundary(since) if since is not None else None
        normalized_until = _normalize_filter_boundary(until) if until is not None else None
        if (
            normalized_since is not None
            and normalized_until is not None
            and normalized_since > normalized_until
        ):
            raise ValueError("since must not be after until")
        return {
            "state": state,
            "q": normalized_query,
            "since": normalized_since,
            "until": normalized_until,
        }

    def issue_replay_cursor(
        self,
        identity: AuthenticatedIdentity,
        *,
        run_id: str,
        after_sequence: int,
        generation: int,
    ) -> wire.ReplayCursor:
        """Sign a replay cursor at ``after_sequence`` for SSE frame ids.

        The caller must be a service that already authorized and projected the
        same Run in the same request; this helper performs no I/O.
        """

        return wire.ReplayCursor(
            token=self._token(
                "replay",
                identity,
                run_id=run_id,
                after=int(after_sequence),
                generation=int(generation),
            ),
            run_id=run_id,
            after_sequence=int(after_sequence),
        )

    # -- list ---------------------------------------------------------------

    async def list_runs(
        self,
        identity: AuthenticatedIdentity,
        *,
        limit: int = LIST_PAGE_DEFAULT,
        cursor: str | None = None,
        state: str | None = None,
        query: str | None = None,
        since: str | None = None,
        until: str | None = None,
    ) -> RunListPage:
        if not 1 <= limit <= LIST_PAGE_MAX:
            raise ValueError("limit must be within 1..100")
        filters = self._normalize_list_filter(state=state, query=query, since=since, until=until)
        await self._authorizer.authorize_inspector_list(identity)
        after_sort_key: str | None = None
        after_run_id: str | None = None
        if cursor is not None:
            value = self._verify(cursor, kind="runs", identity=identity)
            after_sort_key_value = value.get("after_sort_key")
            after_run_id_value = value.get("after_run_id")
            if not isinstance(after_sort_key_value, str) or not isinstance(after_run_id_value, str):
                raise InspectorCursorError("invalid_cursor")
            if any(value.get(name) != filters[name] for name in filters):
                raise InspectorCursorError("invalid_cursor")
            after_sort_key = after_sort_key_value
            after_run_id = after_run_id_value
        statuses = _RUN_LIST_STATE_STATUSES[state] if isinstance(state, str) else None
        visible: list[InspectorRunRow] = []
        exhausted = False
        more_after_scan = False
        while len(visible) < limit:
            rows = await self._reader.list_inspector_runs(
                tenant_id=identity.tenant_id,
                owner_ref=identity.owner_ref,
                limit=limit + 1,
                after_sort_key=after_sort_key,
                after_run_id=after_run_id,
                statuses=statuses,
                query=filters["q"] if isinstance(filters["q"], str) else None,
                since=filters["since"] if isinstance(filters["since"], str) else None,
                until=filters["until"] if isinstance(filters["until"], str) else None,
            )
            if not rows:
                exhausted = True
                break
            batch_complete = len(rows) <= limit
            filled = False
            for index, row in enumerate(rows):
                after_sort_key = row.sort_key
                after_run_id = row.run_id
                if await self._list_run_visible(identity, row):
                    visible.append(row)
                if len(visible) >= limit:
                    more_after_scan = not (batch_complete and index == len(rows) - 1)
                    exhausted = batch_complete and index == len(rows) - 1
                    filled = True
                    break
            if filled:
                break
            if batch_complete:
                exhausted = True
                break
        items = tuple(
            _run_summary(row.state, row.session_id, row.state.last_durable_sequence)
            for row in visible
        )
        next_cursor = None
        if (more_after_scan or not exhausted) and after_run_id is not None:
            next_cursor = self._token(
                "runs",
                identity,
                after_sort_key=after_sort_key,
                after_run_id=after_run_id,
                **filters,
            )
        return RunListPage(items=items, next_cursor=next_cursor)

    # -- snapshot -----------------------------------------------------------

    async def snapshot(
        self,
        identity: AuthenticatedIdentity,
        *,
        session_id: str,
        run_id: str,
        page_size: int = SNAPSHOT_PAGE_MAX,
        through: int | None = None,
        page_token: str | None = None,
    ) -> InspectorSnapshot:
        await self._authorizer.authorize_inspector_run(identity, session_id, run_id)
        limit = max(1, min(page_size, SNAPSHOT_PAGE_MAX))
        after_sequence = 0
        generation: int | None = None
        pinned_through = through
        from_page_token = False
        if page_token is not None:
            value = self._verify(page_token, kind="page", identity=identity, run_id=run_id)
            token_after = value.get("after")
            token_through = value.get("through")
            token_generation = value.get("generation")
            if (
                not isinstance(token_after, int)
                or not isinstance(token_through, int)
                or not isinstance(token_generation, int)
            ):
                raise InspectorCursorError("invalid_cursor")
            if through is not None and int(through) != token_through:
                raise InspectorCursorError("invalid_cursor")
            after_sequence = token_after
            pinned_through = token_through
            generation = token_generation
            from_page_token = True
        if pinned_through is not None and int(pinned_through) < after_sequence:
            raise InspectorCursorError("invalid_cursor")
        slice_ = await self._reader.read_inspector_slice(
            tenant_id=identity.tenant_id,
            owner_ref=identity.owner_ref,
            session_id=session_id,
            run_id=run_id,
            event_limit=limit,
            after_sequence=after_sequence,
            through_sequence=pinned_through,
        )
        if slice_ is None:
            raise InspectorRunNotFound(run_id)
        if generation is not None and generation > slice_.state.state_version:
            raise InspectorSnapshotRequired("generation rolled back")
        if pinned_through is not None and int(pinned_through) < int(slice_.earliest_sequence):
            raise InspectorThroughOutOfRetention(str(pinned_through))
        if after_sequence > int(slice_.completed_through):
            raise InspectorSnapshotRequired("cursor is ahead of the durable head")
        if from_page_token and after_sequence < int(slice_.earliest_sequence) - 1:
            raise InspectorSnapshotRequired("cursor precedes retained history")
        if pinned_through is not None and int(pinned_through) > int(slice_.completed_through):
            if from_page_token:
                raise InspectorSnapshotRequired("watermark is ahead of the durable head")
            effective_through = int(slice_.completed_through)
        elif pinned_through is None:
            effective_through = int(slice_.completed_through)
        else:
            effective_through = int(pinned_through)
        state, prefix_events = await self._frozen_view(
            identity,
            slice_,
            session_id=session_id,
            run_id=run_id,
            effective_through=effective_through,
        )
        events, operations, relations = _project(slice_, state=state, through=effective_through)
        descriptor_wire = self._wire_descriptors(run_id, prefix_events=prefix_events)
        operations = _attach_payload_slots(operations, descriptor_wire, relations)
        loaded_through = (
            int(slice_.events[-1].sequence or 0)
            if slice_.events
            else max(after_sequence, int(slice_.earliest_sequence))
        )
        health = _build_health(
            state=state,
            events=slice_.events,
            earliest_sequence=slice_.earliest_sequence,
            checked_through=loaded_through,
            has_more=slice_.has_more or prefix_events is not None,
            checked_at=self._clock(),
        )
        resume_cursor = wire.ReplayCursor(
            token=self._token(
                "replay",
                identity,
                run_id=run_id,
                after=effective_through,
                generation=state.state_version,
            ),
            run_id=run_id,
            after_sequence=effective_through,
        )
        next_page_token = None
        if slice_.has_more and slice_.events:
            next_page_token = self._token(
                "page",
                identity,
                run_id=run_id,
                after=loaded_through,
                through=effective_through,
                generation=state.state_version,
            )
        return InspectorSnapshot(
            run=_run_summary(state, session_id, effective_through),
            through_sequence=effective_through,
            resume_cursor=resume_cursor,
            earliest_sequence=int(slice_.earliest_sequence),
            events=events,
            operations=operations,
            relations=relations,
            health=health,
            next_page_token=next_page_token,
        )

    # -- watermark ----------------------------------------------------------

    async def watermark(
        self,
        identity: AuthenticatedIdentity,
        *,
        session_id: str,
        run_id: str,
    ) -> InspectorWatermark:
        """Read the authorized durable head without loading any event page."""

        await self._authorizer.authorize_inspector_run(identity, session_id, run_id)
        slice_ = await self._reader.read_inspector_slice(
            tenant_id=identity.tenant_id,
            owner_ref=identity.owner_ref,
            session_id=session_id,
            run_id=run_id,
            event_limit=0,
        )
        if slice_ is None:
            raise InspectorRunNotFound(run_id)
        return InspectorWatermark(
            run=_run_summary(slice_.state, session_id, int(slice_.completed_through)),
            through_sequence=int(slice_.completed_through),
            checked_at=self._clock(),
        )

    # -- health and export (RI9) -------------------------------------------

    async def _read_bounded_run(
        self,
        identity: AuthenticatedIdentity,
        *,
        session_id: str,
        run_id: str,
        through: int | None = None,
    ) -> tuple[InspectorRunSlice, int]:
        await self._authorizer.authorize_inspector_run(identity, session_id, run_id)
        slice_ = await self._reader.read_inspector_slice(
            tenant_id=identity.tenant_id,
            owner_ref=identity.owner_ref,
            session_id=session_id,
            run_id=run_id,
            event_limit=EXPORT_MAX_EVENTS,
            through_sequence=through,
        )
        if slice_ is None:
            raise InspectorRunNotFound(run_id)
        loaded_through = (
            int(slice_.events[-1].sequence or 0) if slice_.events else int(slice_.earliest_sequence)
        )
        return slice_, loaded_through

    async def health(
        self,
        identity: AuthenticatedIdentity,
        *,
        session_id: str,
        run_id: str,
    ) -> HealthReport:
        """Trace Health over the bounded retained prefix at the durable head."""

        slice_, loaded_through = await self._read_bounded_run(
            identity, session_id=session_id, run_id=run_id
        )
        return HealthReport(
            health=_build_health(
                state=slice_.state,
                events=slice_.events,
                earliest_sequence=slice_.earliest_sequence,
                checked_through=loaded_through,
                has_more=slice_.has_more,
                checked_at=self._clock(),
            )
        )

    async def export(
        self,
        identity: AuthenticatedIdentity,
        *,
        session_id: str,
        run_id: str,
        through: int | None = None,
    ) -> ExportBundle:
        """One authorized, size-bounded export of the safe Trace projection.

        With ``through`` the export covers only the frozen prefix: the Run
        summary/operations are recomputed from the retained prefix facts and
        captures that are not yet evidenced inside it are not advertised.
        """

        slice_, loaded_through = await self._read_bounded_run(
            identity, session_id=session_id, run_id=run_id, through=through
        )
        if through is not None and int(through) < int(slice_.earliest_sequence):
            raise InspectorThroughOutOfRetention(str(through))
        effective_through = (
            int(slice_.completed_through)
            if through is None
            else min(int(through), int(slice_.completed_through))
        )
        state = slice_.state
        prefix_events: tuple[EventEnvelope, ...] | None = None
        if effective_through < int(slice_.completed_through):
            prefix_events = tuple(slice_.events)
            state = _prefix_state(slice_.state, prefix_events, effective_through)
        events, operations, relations = _project(slice_, state=state, through=effective_through)
        operations = _attach_payload_slots(
            operations, self._wire_descriptors(run_id, prefix_events=prefix_events), relations
        )
        return ExportBundle(
            generated_at=self._clock(),
            run=_run_summary(state, session_id, effective_through),
            through_sequence=effective_through,
            earliest_sequence=int(slice_.earliest_sequence),
            truncated_events=bool(slice_.has_more),
            health=_build_health(
                state=state,
                events=slice_.events,
                earliest_sequence=slice_.earliest_sequence,
                checked_through=loaded_through,
                has_more=slice_.has_more,
                checked_at=self._clock(),
            ),
            events=events,
            operations=operations,
            relations=relations,
        )

    # -- controlled payloads (RI8a) ----------------------------------------

    async def payload_descriptors(
        self,
        identity: AuthenticatedIdentity,
        *,
        session_id: str,
        run_id: str,
    ) -> PayloadDescriptorList:
        """Return safe capture metadata; ordinary Run read permission suffices."""

        await self._authorizer.authorize_inspector_run(identity, session_id, run_id)
        return PayloadDescriptorList(descriptors=self._wire_descriptors(run_id))

    async def payload(
        self,
        identity: AuthenticatedIdentity,
        *,
        session_id: str,
        run_id: str,
        slot_id: str,
    ) -> PayloadBody:
        """Read one captured body; requires the independent debug read scope."""

        await self._authorizer.authorize_inspector_run(identity, session_id, run_id)
        self._require_debug_scope(identity)
        store = self._require_captures()
        descriptor = next(
            (item for item in self._wire_descriptors(run_id) if item.slot_id == slot_id),
            None,
        )
        if descriptor is None:
            if not getattr(store.policy, "enabled", True):
                raise InspectorPayloadUnavailable("capture_unavailable")
            raise InspectorPayloadNotFound(slot_id)
        if descriptor.capture_state == "failed":
            # A failed capture never produced a body; the descriptor is the only
            # durable fact and the body error must not look like expiry.
            raise InspectorPayloadUnavailable("capture_unavailable")
        try:
            fact = store.read(
                tenant_id=identity.tenant_id,
                principal_id=identity.principal_id,
                run_id=run_id,
                capture_id=slot_id,
                now=parse_utc(self._clock()),
            )
        except DebugCaptureRevoked as error:
            raise InspectorPayloadUnavailable("capture_revoked") from error
        except DebugCaptureUnavailable as error:
            raise InspectorPayloadUnavailable("capture_expired") from error
        except DebugCaptureDenied as error:
            raise InspectorDebugForbidden("capture_source_acl_denied") from error
        return PayloadBody(
            descriptor=descriptor,
            content=json.dumps(
                to_jsonable(fact.payload),
                ensure_ascii=False,
                sort_keys=True,
                separators=(",", ":"),
            ),
        )

    async def payload_audit(
        self,
        identity: AuthenticatedIdentity,
        *,
        session_id: str,
        run_id: str,
    ) -> CaptureAuditPage:
        """Return bounded payload-access audit records for one Run."""

        await self._authorizer.authorize_inspector_run(identity, session_id, run_id)
        self._require_debug_scope(identity)
        store = self._require_captures()
        return CaptureAuditPage(records=store.audit_for(run_id))

    async def context_diff(
        self,
        identity: AuthenticatedIdentity,
        *,
        session_id: str,
        run_id: str,
        before_slot: str,
        after_slot: str,
    ) -> dict[str, object]:
        """Compare two authorized Context Contribution captures by top-level key.

        Only key presence and value digests are reported so the diff does not
        echo payload text beyond what the viewer is already allowed to read.
        """

        await self._authorizer.authorize_inspector_run(identity, session_id, run_id)
        self._require_debug_scope(identity)
        store = self._require_captures()
        before = self._read_context_capture(
            store, identity=identity, run_id=run_id, slot_id=before_slot
        )
        after = self._read_context_capture(
            store, identity=identity, run_id=run_id, slot_id=after_slot
        )
        before_payload = dict(before.payload)
        after_payload = dict(after.payload)
        before_keys = set(before_payload)
        after_keys = set(after_payload)
        changed = sorted(
            key
            for key in before_keys & after_keys
            if _digest_value(before_payload[key]) != _digest_value(after_payload[key])
        )
        return {
            "schema_version": wire.SCHEMA_VERSION,
            "run_id": run_id,
            "before_slot": before_slot,
            "after_slot": after_slot,
            "added_keys": sorted(after_keys - before_keys),
            "removed_keys": sorted(before_keys - after_keys),
            "changed_keys": changed,
            "same_keys": sorted(before_keys & after_keys) if not changed else [],
        }

    async def lifecycle_diagnostics(
        self,
        identity: AuthenticatedIdentity,
        *,
        session_id: str,
        run_id: str,
    ) -> LifecycleDiagnosticsPage:
        """Return safe lifecycle-call records for one authorized Run.

        Records carry extension identity, outcome and timing only; payloads and
        reviewer reasons stay on their own approval/evidence records.
        """

        await self._authorizer.authorize_inspector_run(identity, session_id, run_id)
        if self._lifecycle is None:
            return LifecycleDiagnosticsPage(available=False, records=())
        records = tuple(record for record in self._lifecycle.diagnostics if record.run_id == run_id)
        return LifecycleDiagnosticsPage(available=True, records=records)

    def _wire_descriptors(
        self,
        run_id: str,
        *,
        prefix_events: Sequence[EventEnvelope] | None = None,
    ) -> tuple[wire.PayloadDescriptor, ...]:
        if self._captures is None:
            return ()
        descriptors = self._captures.descriptors_for(run_id)
        if prefix_events is not None:
            descriptors = _filter_prefix_descriptors(
                descriptors, _prefix_capture_evidence(prefix_events)
            )
        return tuple(_to_wire_descriptor(run_id, descriptor) for descriptor in descriptors)

    def _require_captures(self) -> RunInspectorCaptures:
        if self._captures is None:
            raise InspectorPayloadUnavailable("capture_unavailable")
        return self._captures

    def _require_debug_scope(self, identity: AuthenticatedIdentity) -> None:
        scope = DEBUG_CAPTURE_READ_SCOPE
        if self._captures is not None:
            policy = self._captures.policy
            scope = getattr(policy, "read_scope", scope)
        if scope not in identity.scopes:
            raise InspectorDebugForbidden("debug_capture_forbidden")

    def _read_context_capture(
        self,
        store: RunInspectorCaptures,
        *,
        identity: AuthenticatedIdentity,
        run_id: str,
        slot_id: str,
    ) -> DebugCaptureFact:
        descriptor = next(
            (item for item in self._wire_descriptors(run_id) if item.slot_id == slot_id),
            None,
        )
        if descriptor is None:
            raise InspectorPayloadNotFound(slot_id)
        if descriptor.kind != "context_contribution":
            raise ValueError("context diff requires context_contribution captures")
        try:
            return store.read(
                tenant_id=identity.tenant_id,
                principal_id=identity.principal_id,
                run_id=run_id,
                capture_id=slot_id,
                now=parse_utc(self._clock()),
            )
        except DebugCaptureRevoked as error:
            raise InspectorPayloadUnavailable("capture_revoked") from error
        except DebugCaptureUnavailable as error:
            raise InspectorPayloadUnavailable("capture_expired") from error
        except DebugCaptureDenied as error:
            raise InspectorDebugForbidden("capture_source_acl_denied") from error

    # -- events -------------------------------------------------------------

    async def events(
        self,
        identity: AuthenticatedIdentity,
        *,
        session_id: str,
        run_id: str,
        after: str | None = None,
        through: int | None = None,
        limit: int = EVENTS_PAGE_DEFAULT,
        page_token: str | None = None,
    ) -> InspectorEventPage:
        if not 1 <= limit <= EVENTS_PAGE_MAX:
            raise ValueError("limit must be within 1..1000")
        await self._authorizer.authorize_inspector_run(identity, session_id, run_id)
        after_sequence = 0
        generation: int | None = None
        pinned_through = through
        from_page_token = False
        if page_token is not None:
            value = self._verify(page_token, kind="page", identity=identity, run_id=run_id)
            token_after = value.get("after")
            token_through = value.get("through")
            token_generation = value.get("generation")
            if (
                not isinstance(token_after, int)
                or not isinstance(token_through, int)
                or not isinstance(token_generation, int)
            ):
                raise InspectorCursorError("invalid_cursor")
            if through is not None and int(through) != token_through:
                raise InspectorCursorError("invalid_cursor")
            after_sequence = token_after
            pinned_through = token_through
            generation = token_generation
            from_page_token = True
        elif after is not None:
            value = self._verify(after, kind="replay", identity=identity, run_id=run_id)
            token_after = value.get("after")
            token_generation = value.get("generation")
            if not isinstance(token_after, int) or not isinstance(token_generation, int):
                raise InspectorCursorError("invalid_cursor")
            after_sequence = token_after
            generation = token_generation
        if pinned_through is not None and pinned_through < after_sequence:
            raise InspectorCursorError("invalid_cursor")
        slice_ = await self._reader.read_inspector_slice(
            tenant_id=identity.tenant_id,
            owner_ref=identity.owner_ref,
            session_id=session_id,
            run_id=run_id,
            event_limit=limit,
            after_sequence=after_sequence,
            through_sequence=pinned_through,
        )
        if slice_ is None:
            raise InspectorRunNotFound(run_id)
        if generation is not None and generation > slice_.state.state_version:
            raise InspectorSnapshotRequired("generation rolled back")
        if pinned_through is not None and pinned_through < int(slice_.earliest_sequence):
            raise InspectorThroughOutOfRetention(str(pinned_through))
        if after_sequence > int(slice_.completed_through):
            raise InspectorSnapshotRequired("cursor is ahead of the durable head")
        if after_sequence < int(slice_.earliest_sequence) - 1:
            raise InspectorSnapshotRequired("cursor precedes retained history")
        if pinned_through is not None and pinned_through > int(slice_.completed_through):
            if from_page_token:
                raise InspectorSnapshotRequired("watermark is ahead of the durable head")
            effective_through = int(slice_.completed_through)
        elif pinned_through is None:
            effective_through = int(slice_.completed_through)
        else:
            effective_through = int(pinned_through)
        state, prefix_events = await self._frozen_view(
            identity,
            slice_,
            session_id=session_id,
            run_id=run_id,
            effective_through=effective_through,
        )
        events, operations, relations = _project(slice_, state=state, through=effective_through)
        operations = _attach_payload_slots(
            operations, self._wire_descriptors(run_id, prefix_events=prefix_events), relations
        )
        last_sequence = int(slice_.events[-1].sequence or 0) if slice_.events else after_sequence
        next_cursor = wire.ReplayCursor(
            token=self._token(
                "replay",
                identity,
                run_id=run_id,
                after=last_sequence,
                generation=state.state_version,
            ),
            run_id=run_id,
            after_sequence=last_sequence,
        )
        next_page_token = None
        if slice_.has_more:
            next_page_token = self._token(
                "page",
                identity,
                run_id=run_id,
                after=last_sequence,
                through=effective_through,
                generation=state.state_version,
            )
        return InspectorEventPage(
            events=events,
            operation_upserts=operations,
            relation_upserts=relations,
            through_sequence=effective_through,
            next_cursor=next_cursor,
            next_page_token=next_page_token,
            generation=int(state.state_version),
        )


def _project(
    slice_: InspectorRunSlice,
    *,
    state: RunState | None = None,
    through: int | None = None,
) -> tuple[
    tuple[wire.TraceEvent, ...],
    tuple[wire.TraceOperation, ...],
    tuple[wire.TraceRelation, ...],
]:
    projection_state = slice_.state if state is None else state
    projection_through = int(slice_.completed_through) if through is None else int(through)
    builder = _TraceBuilder(slice_.state.run_id, projection_state, projection_through)
    events = tuple(builder.add(event) for event in slice_.events)
    operations, relations = builder.finish()
    return events, operations, relations


__all__ = [
    "CaptureAuditPage",
    "EVENTS_PAGE_DEFAULT",
    "EVENTS_PAGE_MAX",
    "EXPORT_MAX_EVENTS",
    "ExportBundle",
    "HealthReport",
    "InspectorCursorError",
    "InspectorDebugForbidden",
    "InspectorError",
    "InspectorEventPage",
    "InspectorInvalidThrough",
    "InspectorPayloadNotFound",
    "InspectorPayloadUnavailable",
    "InspectorRunNotFound",
    "InspectorSnapshot",
    "InspectorSnapshotRequired",
    "InspectorThroughOutOfRetention",
    "InspectorWatermark",
    "LifecycleDiagnosticsPage",
    "LIST_PAGE_DEFAULT",
    "LIST_PAGE_MAX",
    "PayloadBody",
    "PayloadDescriptorList",
    "RUN_LIST_STATES",
    "RunInspectorAuthorizer",
    "RunInspectorCaptures",
    "RunInspectorLifecycle",
    "RunInspectorReader",
    "RunInspectorService",
    "RunListPage",
    "SNAPSHOT_PAGE_MAX",
]
