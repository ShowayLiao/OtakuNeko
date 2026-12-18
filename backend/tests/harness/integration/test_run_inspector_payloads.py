"""RI8a: controlled payload descriptors and authorized payload reads.

The Inspector exposes capture *metadata* with the ordinary Run read permission,
while capture *bodies* require the independent ``debug:capture:read`` scope in
addition to the tenant/Session/Run owner check.  Captures are redacted and
bounded before they reach the store; expired, revoked and failed captures stay
visible as safe states instead of silently disappearing.
"""

from __future__ import annotations

import asyncio
import json
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any

import pytest
from tests.harness.batch02_support import make_run_request, make_runtime
from tests.harness.support import make_context, make_run_state

from harness_adapters.fakes.models import FakeModelB
from harness_adapters.state.sqlite import SQLiteRunJournal
from harness_application.identity import AuthenticatedIdentity
from harness_application.sessions.service import SessionService
from harness_application.sessions.sqlite_transcript import SQLiteTranscript
from harness_core.contracts.debug_capture import (
    DebugCaptureKind,
    create_debug_capture_fact,
)
from harness_core.contracts.events import EventDurability, EventEnvelope, EventType
from harness_core.contracts.execution import RunResult, RunStatus
from harness_core.contracts.journal import JournalCommit
from harness_core.contracts.session import CommandActor, CreateRunCommand
from harness_host.debug_capture import (
    DEBUG_CAPTURE_READ_SCOPE,
    DebugCapturePolicy,
    DebugCaptureStore,
)
from harness_host.run_inspector import (
    InspectorDebugForbidden,
    InspectorPayloadNotFound,
    InspectorPayloadUnavailable,
    RunInspectorService,
)
from harness_host.run_inspector_contract import PayloadDescriptor, TraceOperation

CURSOR_KEY = b"ri8a-test-cursor-key-00000000001"
CANARY = "RI8A-PRIVATE-PAYLOAD-CANARY"
_NOW = datetime(2026, 12, 2, 0, 0, tzinfo=UTC)


def _timestamp(seconds: int = 0) -> str:
    return (_NOW + timedelta(seconds=seconds)).isoformat().replace("+00:00", "Z")


def _identity(*, debug: bool = True, principal: str = "user-1", tenant: str = "tenant-1"):
    scopes = {"anime:read"}
    if debug:
        scopes.add(DEBUG_CAPTURE_READ_SCOPE)
    return AuthenticatedIdentity(
        principal_id=principal,
        principal_kind="user",
        tenant_id=tenant,
        roles=frozenset({"user"}),
        scopes=frozenset(scopes),
        capability_allowlist=frozenset({"anime"}),
        policy_version="policy-1",
    )


def _actor(identity: AuthenticatedIdentity, session_id: str) -> CommandActor:
    return CommandActor(
        principal_id=identity.principal_id,
        tenant_id=identity.tenant_id,
        session_id=session_id,
        run_kind="conversation",
        principal_kind="user",
        authorization_subject_ref=identity.principal_id,
    )


def _event(
    sequence: int,
    event_type: EventType,
    payload: dict[str, Any] | None = None,
    *,
    run_id: str = "run-1",
    **ids: Any,
) -> EventEnvelope:
    return EventEnvelope(
        event_id=f"{run_id}-evt-{sequence:04d}",
        run_id=run_id,
        sequence=sequence,
        occurred_at=_timestamp(sequence),
        event_type=event_type.value,
        payload_type=event_type.value,
        durability=EventDurability.DURABLE_FACT,
        payload=dict(payload or {}),
        **ids,
    )


class PayloadHarness:
    def __init__(self, tmp_path: Path, *, store: DebugCaptureStore | None = None) -> None:
        self.journal = SQLiteRunJournal(tmp_path / "journal.sqlite3")
        self.transcript = SQLiteTranscript(tmp_path / "transcript.sqlite3")
        self.runtime = make_runtime(model=FakeModelB(), journal=self.journal).runtime
        self.sessions = SessionService(
            runtime=self.runtime,
            journal=self.journal,
            transcript=self.transcript,
        )
        self.store = store or DebugCaptureStore(
            policy=DebugCapturePolicy(enabled=True),
            clock=lambda: _NOW,
        )
        self.inspector = RunInspectorService(
            authorizer=self.sessions,
            reader=self.journal,
            captures=self.store,
            cursor_key=CURSOR_KEY,
            clock=lambda: _timestamp(60),
        )
        self.user = _identity()
        self.no_debug = _identity(debug=False)
        self.session_id = self.sessions.create_session(self.user).session_id

    async def seed_run(self, run_id: str = "run-1") -> None:
        request_id = f"request-{run_id}"
        command = CreateRunCommand(
            command_id=request_id,
            expected_state_version=0,
            actor=_actor(self.user, self.session_id),
            request=make_run_request(
                session_id=self.session_id,
                client_request_id=request_id,
            ),
            execution_context=make_context(
                principal_id=self.user.principal_id,
                tenant_id=self.user.tenant_id,
                run_id=run_id,
                session_id=self.session_id,
            ),
        )
        await self.journal.reserve(command, run_id=run_id)
        await self._commit(
            run_id,
            version=1,
            last_sequence=1,
            events=(
                _event(
                    1,
                    EventType.RUN_STARTED,
                    {"status": "running"},
                    run_id=run_id,
                ),
            ),
        )
        await self._commit(
            run_id,
            version=2,
            last_sequence=3,
            events=(
                _event(
                    2,
                    EventType.MODEL_STARTED,
                    {
                        "model_call_id": "mc-1",
                        "context_snapshot_ref": "ctx-1",
                        "context_snapshot_hash": "hash-1",
                        "compaction_count": 0,
                    },
                    run_id=run_id,
                    model_call_id="mc-1",
                ),
                _event(
                    3,
                    EventType.MODEL_COMPLETED,
                    {
                        "model_call_id": "mc-1",
                        "decision": {"kind": "final"},
                        "finish_reason": "stop",
                        "usage": {"input_tokens": 10, "output_tokens": 4},
                        "latency_ms": 5,
                        "first_token_latency_ms": 2,
                    },
                    run_id=run_id,
                    model_call_id="mc-1",
                ),
            ),
        )

    async def _commit(
        self,
        run_id: str,
        *,
        version: int,
        last_sequence: int,
        events: tuple[EventEnvelope, ...],
        status: RunStatus = RunStatus.RUNNING,
    ) -> None:
        finished_at = _timestamp(last_sequence)
        state = make_run_state(
            run_id=run_id,
            state_version=version,
            status=status,
            last_durable_sequence=last_sequence,
            updated_at=finished_at,
        )
        result = None
        if status in {
            RunStatus.SUCCEEDED,
            RunStatus.FAILED,
            RunStatus.CANCELLED,
            RunStatus.TIMED_OUT,
        }:
            result = RunResult(run_id=run_id, status=status, finished_at=finished_at)
        await self.journal.commit(
            JournalCommit(
                run_id=run_id,
                expected_state_version=version - 1,
                new_state=state,
                events=events,
                run_result=result,
            )
        )

    async def finish_run(self, run_id: str = "run-1", *, last_sequence: int = 3) -> None:
        await self._commit(
            run_id,
            version=3,
            last_sequence=last_sequence,
            events=(),
            status=RunStatus.SUCCEEDED,
        )

    async def capture(
        self,
        capture_id: str,
        kind: DebugCaptureKind,
        payload: dict[str, Any],
        *,
        run_id: str = "run-1",
        occurred_at: str | None = None,
        **kwargs: Any,
    ) -> None:
        fact = create_debug_capture_fact(
            capture_id=capture_id,
            run_id=run_id,
            tenant_id=self.user.tenant_id,
            principal_id=self.user.principal_id,
            kind=kind,
            occurred_at=occurred_at or _timestamp(20),
            payload=payload,
            **kwargs,
        )
        await self.store.capture(fact)


def _run(coroutine: Any) -> Any:
    return asyncio.run(coroutine)


def test_descriptors_are_safe_metadata_attached_to_operations(tmp_path: Path) -> None:
    harness = PayloadHarness(tmp_path)
    _run(harness.seed_run())
    _run(harness.finish_run())
    _run(
        harness.capture(
            "model-call-1",
            DebugCaptureKind.MODEL_REQUEST,
            {
                "messages": [{"role": "user", "content": f"{CANARY} hello"}],
                "api_key": "sk-live-secret-value",
            },
            model_call_id="mc-1",
        )
    )
    _run(
        harness.capture(
            "model-call-1-response",
            DebugCaptureKind.MODEL_RESPONSE,
            {"text": f"{CANARY} response"},
            model_call_id="mc-1",
        )
    )

    descriptors = _run(
        harness.inspector.payload_descriptors(
            harness.no_debug, session_id=harness.session_id, run_id="run-1"
        )
    )
    rendered = json.dumps(descriptors.to_dict(), sort_keys=True)
    assert CANARY not in rendered
    assert "messages" not in rendered
    assert "sk-live-secret-value" not in rendered
    assert {item.kind for item in descriptors.descriptors} == {
        "model_request",
        "model_response",
    }
    for descriptor in descriptors.descriptors:
        assert descriptor.boundary == "model_adapter"
        assert descriptor.capture_state == "available"
        assert descriptor.operation_id == "model:run-1:mc-1"
        assert descriptor.byte_count > 0

    snapshot = _run(
        harness.inspector.snapshot(harness.no_debug, session_id=harness.session_id, run_id="run-1")
    )
    model = next(
        operation
        for operation in snapshot.operations
        if operation.operation_id == "model:run-1:mc-1"
    )
    assert {slot.slot_id for slot in model.payload_slots} == {
        "model-call-1",
        "model-call-1-response",
    }
    for slot in model.payload_slots:
        assert isinstance(slot, PayloadDescriptor)
        assert slot.kind in {"model_request", "model_response"}
        assert slot.boundary == "model_adapter"
        assert slot.capture_state == "available"
    rendered_slots = next(
        operation["payload_slots"]
        for operation in snapshot.to_dict()["operations"]
        if operation["operation_id"] == "model:run-1:mc-1"
    )
    assert sorted(slot["slot_id"] for slot in rendered_slots) == [
        "model-call-1",
        "model-call-1-response",
    ]
    assert all(isinstance(slot, dict) for slot in rendered_slots)


def test_model_request_is_attached_to_context_snapshot_node(tmp_path: Path) -> None:
    harness = PayloadHarness(tmp_path)
    _run(harness.seed_run())
    _run(harness.finish_run())
    _run(
        harness.capture(
            "model-request",
            DebugCaptureKind.MODEL_REQUEST,
            {"messages": [{"role": "user", "content": f"{CANARY} context"}]},
            model_call_id="mc-1",
        )
    )
    _run(
        harness.capture(
            "context-fragments",
            DebugCaptureKind.CONTEXT_CONTRIBUTION,
            {"fragments": []},
            model_call_id="mc-1",
        )
    )

    snapshot = _run(
        harness.inspector.snapshot(harness.no_debug, session_id=harness.session_id, run_id="run-1")
    )
    context = next(
        operation
        for operation in snapshot.operations
        if operation.operation_id == "context:run-1:ctx-1"
    )
    # The model request carries the actual prompt the model received, so it is
    # discoverable from the context snapshot node as well as from the model node.
    assert {slot.slot_id for slot in context.payload_slots} == {
        "model-request",
        "context-fragments",
    }
    assert all(isinstance(slot, PayloadDescriptor) for slot in context.payload_slots)
    model = next(
        operation
        for operation in snapshot.operations
        if operation.operation_id == "model:run-1:mc-1"
    )
    model_slots = {slot.slot_id: slot for slot in model.payload_slots}
    assert "model-request" in model_slots
    assert model_slots["model-request"].kind == "model_request"


def test_expired_capture_is_attached_as_an_expired_descriptor(tmp_path: Path) -> None:
    # The production store now keeps captures far longer, so exercise the
    # expired state with an explicit short TTL instead of the default policy.
    harness = PayloadHarness(
        tmp_path,
        store=DebugCaptureStore(
            policy=DebugCapturePolicy(enabled=True),
            ttl=timedelta(seconds=10),
            clock=lambda: _NOW,
        ),
    )
    _run(harness.seed_run())
    _run(harness.finish_run())
    _run(
        harness.capture(
            "expired-call",
            DebugCaptureKind.MODEL_REQUEST,
            {"content": f"{CANARY} stale"},
            occurred_at=_timestamp(-60),
            model_call_id="mc-1",
        )
    )

    snapshot = _run(
        harness.inspector.snapshot(harness.no_debug, session_id=harness.session_id, run_id="run-1")
    )
    model = next(
        operation
        for operation in snapshot.operations
        if operation.operation_id == "model:run-1:mc-1"
    )
    expired = {slot.slot_id: slot for slot in model.payload_slots}["expired-call"]
    assert isinstance(expired, PayloadDescriptor)
    assert expired.capture_state == "expired"
    assert expired.kind == "model_request"
    assert expired.boundary == "model_adapter"
    rendered = next(
        operation["payload_slots"]
        for operation in snapshot.to_dict()["operations"]
        if operation["operation_id"] == "model:run-1:mc-1"
    )
    assert rendered[0]["capture_state"] == "expired"
    assert rendered[0]["safe_code"] == "capture_expired"


def test_frozen_prefix_never_attaches_descriptors_evidenced_later(tmp_path: Path) -> None:
    harness = PayloadHarness(tmp_path)
    _run(harness.seed_run())
    _run(
        harness.capture(
            "model-call-1",
            DebugCaptureKind.MODEL_REQUEST,
            {"content": f"{CANARY} hello"},
            model_call_id="mc-1",
        )
    )

    frozen = _run(
        harness.inspector.snapshot(
            harness.no_debug,
            session_id=harness.session_id,
            run_id="run-1",
            through=1,
        )
    )
    assert all(operation.payload_slots == () for operation in frozen.operations)
    frozen_bundle = _run(
        harness.inspector.export(
            harness.no_debug,
            session_id=harness.session_id,
            run_id="run-1",
            through=1,
        )
    )
    assert all(operation.payload_slots == () for operation in frozen_bundle.operations)
    assert not any(
        isinstance(slot, dict)
        for operation in frozen.to_dict()["operations"]
        for slot in operation["payload_slots"]
    )

    live = _run(
        harness.inspector.snapshot(harness.no_debug, session_id=harness.session_id, run_id="run-1")
    )
    model = next(
        operation for operation in live.operations if operation.operation_id == "model:run-1:mc-1"
    )
    assert [slot.slot_id for slot in model.payload_slots] == ["model-call-1"]


def test_legacy_string_slots_still_serialize_as_strings() -> None:
    descriptor = PayloadDescriptor(
        slot_id="slot-1",
        run_id="run-1",
        operation_id="model:run-1:mc-1",
        kind="model_request",
        boundary="model_adapter",
        capture_state="available",
        quality={"redacted": False, "truncated": False},
    )
    operation = TraceOperation(
        operation_id="model:run-1:mc-1",
        run_id="run-1",
        kind="model",
        role=None,
        ids={},
        execution_state="completed",
        evidence=(),
        timing={},
        extension=None,
        safe_code=None,
        facts=None,
        payload_slots=("legacy-slot", descriptor),
    )
    encoded = operation.to_dict()["payload_slots"]
    assert isinstance(encoded, list)
    assert encoded[0] == "legacy-slot"
    assert isinstance(encoded[1], dict)
    assert encoded[1]["slot_id"] == "slot-1"


def test_payload_body_requires_the_debug_scope(tmp_path: Path) -> None:
    harness = PayloadHarness(tmp_path)
    _run(harness.seed_run())
    _run(
        harness.capture(
            "model-call-1",
            DebugCaptureKind.MODEL_REQUEST,
            {"content": f"{CANARY} text"},
            model_call_id="mc-1",
        )
    )

    with pytest.raises(InspectorDebugForbidden):
        _run(
            harness.inspector.payload(
                harness.no_debug,
                session_id=harness.session_id,
                run_id="run-1",
                slot_id="model-call-1",
            )
        )

    body = _run(
        harness.inspector.payload(
            harness.user,
            session_id=harness.session_id,
            run_id="run-1",
            slot_id="model-call-1",
        )
    )
    assert CANARY in body.to_dict()["body"]["content"]
    assert body.descriptor.slot_id == "model-call-1"


def test_payload_body_is_redacted_and_bounded(tmp_path: Path) -> None:
    harness = PayloadHarness(tmp_path)
    _run(harness.seed_run())
    _run(
        harness.capture(
            "redacted-call",
            DebugCaptureKind.MODEL_REQUEST,
            {
                "authorization": "Bearer super-secret-token-value",
                "reasoning": "internal chain of thought",
                "content": f"{CANARY} visible text",
            },
            model_call_id="mc-1",
        )
    )
    body = _run(
        harness.inspector.payload(
            harness.user,
            session_id=harness.session_id,
            run_id="run-1",
            slot_id="redacted-call",
        )
    )
    content = body.to_dict()["body"]["content"]
    assert CANARY in content
    assert "super-secret-token-value" not in content
    assert "chain of thought" not in content
    assert body.descriptor.quality == {"redacted": True, "truncated": False}

    with pytest.raises(InspectorPayloadNotFound):
        _run(
            harness.inspector.payload(
                harness.user,
                session_id=harness.session_id,
                run_id="run-1",
                slot_id="missing-capture",
            )
        )


def test_expired_and_revoked_captures_report_safe_states(tmp_path: Path) -> None:
    harness = PayloadHarness(
        tmp_path,
        store=DebugCaptureStore(
            policy=DebugCapturePolicy(enabled=True),
            ttl=timedelta(seconds=10),
            clock=lambda: _NOW,
        ),
    )
    _run(harness.seed_run())
    _run(
        harness.capture(
            "old-capture",
            DebugCaptureKind.MODEL_REQUEST,
            {"content": CANARY},
            occurred_at=_timestamp(-60),
            model_call_id="mc-1",
        )
    )
    _run(harness.capture("revoked-capture", DebugCaptureKind.MODEL_REQUEST, {"content": "x"}))

    descriptors = _run(
        harness.inspector.payload_descriptors(
            harness.user, session_id=harness.session_id, run_id="run-1"
        )
    )
    states = {item.slot_id: item.capture_state for item in descriptors.descriptors}
    assert states["old-capture"] == "expired"
    assert states["revoked-capture"] == "available"

    harness.store.revoke("run-1")
    revoked_descriptors = _run(
        harness.inspector.payload_descriptors(
            harness.user, session_id=harness.session_id, run_id="run-1"
        )
    )
    assert {item.capture_state for item in revoked_descriptors.descriptors} == {"revoked"}
    assert json.dumps(revoked_descriptors.to_dict(), sort_keys=True).find(CANARY) == -1

    with pytest.raises(InspectorPayloadUnavailable):
        _run(
            harness.inspector.payload(
                harness.user,
                session_id=harness.session_id,
                run_id="run-1",
                slot_id="old-capture",
            )
        )


def test_store_acl_denies_other_tenant_reads(tmp_path: Path) -> None:
    store = DebugCaptureStore(
        policy=DebugCapturePolicy(enabled=True),
        clock=lambda: _NOW,
    )
    store._facts[("run-1", "slot-1")] = (  # noqa: SLF001 - direct ACL probe bypasses capture
        create_debug_capture_fact(
            capture_id="slot-1",
            run_id="run-1",
            tenant_id="tenant-1",
            principal_id="user-1",
            kind=DebugCaptureKind.MODEL_REQUEST,
            occurred_at=_timestamp(1),
            payload={"content": CANARY},
        ),
        _NOW + timedelta(minutes=5),
    )
    from harness_host.debug_capture import DebugCaptureDenied

    with pytest.raises(DebugCaptureDenied):
        store.read(
            tenant_id="tenant-2",
            principal_id="user-1",
            run_id="run-1",
            capture_id="slot-1",
            now=_NOW,
        )
    with pytest.raises(DebugCaptureDenied):
        store.read(
            tenant_id="tenant-1",
            principal_id="user-2",
            run_id="run-1",
            capture_id="slot-1",
            now=_NOW,
        )


def test_payload_audit_records_results_without_bodies(tmp_path: Path) -> None:
    harness = PayloadHarness(tmp_path)
    _run(harness.seed_run())
    _run(
        harness.capture(
            "audited-call",
            DebugCaptureKind.MODEL_REQUEST,
            {"content": f"{CANARY} body"},
            model_call_id="mc-1",
        )
    )
    _run(
        harness.inspector.payload(
            harness.user,
            session_id=harness.session_id,
            run_id="run-1",
            slot_id="audited-call",
        )
    )
    audit = _run(
        harness.inspector.payload_audit(harness.user, session_id=harness.session_id, run_id="run-1")
    )
    rendered = json.dumps(audit.to_dict(), sort_keys=True)
    assert CANARY not in rendered
    assert audit.records
    assert audit.records[-1].result == "granted"
    assert audit.records[-1].slot_id == "audited-call"
    assert audit.records[-1].principal_id == "user-1"

    with pytest.raises(InspectorDebugForbidden):
        _run(
            harness.inspector.payload_audit(
                harness.no_debug, session_id=harness.session_id, run_id="run-1"
            )
        )


def test_policy_disabled_drops_payloads(tmp_path: Path) -> None:
    store = DebugCaptureStore(
        policy=DebugCapturePolicy(enabled=False),
        clock=lambda: _NOW,
    )
    harness = PayloadHarness(tmp_path, store=store)
    _run(harness.seed_run())
    _run(
        harness.capture(
            "blocked-call",
            DebugCaptureKind.MODEL_REQUEST,
            {"content": CANARY},
            model_call_id="mc-1",
        )
    )
    descriptors = _run(
        harness.inspector.payload_descriptors(
            harness.user, session_id=harness.session_id, run_id="run-1"
        )
    )
    assert descriptors.descriptors == ()
    assert store.policy_dropped == 1
    assert store.captured == 0
    assert store.to_dict()["enabled"] is False

    with pytest.raises(InspectorPayloadUnavailable):
        _run(
            harness.inspector.payload(
                harness.user,
                session_id=harness.session_id,
                run_id="run-1",
                slot_id="blocked-call",
            )
        )


def test_capture_failure_is_visible_as_unknown(tmp_path: Path) -> None:
    harness = PayloadHarness(tmp_path)
    _run(harness.seed_run())
    fact = create_debug_capture_fact(
        capture_id="failed-call",
        run_id="run-1",
        tenant_id=harness.user.tenant_id,
        principal_id=harness.user.principal_id,
        kind=DebugCaptureKind.TOOL_DISPATCH,
        occurred_at=_timestamp(5),
        payload={"content": CANARY},
        invocation_id="inv-1",
    )
    harness.store.capture_failure_for(fact)
    descriptors = _run(
        harness.inspector.payload_descriptors(
            harness.user, session_id=harness.session_id, run_id="run-1"
        )
    )
    failed = next(item for item in descriptors.descriptors if item.capture_state == "failed")
    assert failed.quality == {"redacted": None, "truncated": None}
    assert failed.operation_id == "tool:run-1:inv-1"
    assert json.dumps(descriptors.to_dict(), sort_keys=True).find(CANARY) == -1


def test_context_diff_reports_keys_without_values(tmp_path: Path) -> None:
    harness = PayloadHarness(tmp_path)
    _run(harness.seed_run())
    _run(
        harness.capture(
            "context-before",
            DebugCaptureKind.CONTEXT_CONTRIBUTION,
            {"query": "猫", "budget": 100, "removed": f"{CANARY} old", "same": "stable"},
            model_call_id="mc-1",
        )
    )
    _run(
        harness.capture(
            "context-after",
            DebugCaptureKind.CONTEXT_CONTRIBUTION,
            {"query": "狗", "budget": 100, "added": f"{CANARY} new", "same": "stable"},
            model_call_id="mc-1",
        )
    )
    diff = _run(
        harness.inspector.context_diff(
            harness.user,
            session_id=harness.session_id,
            run_id="run-1",
            before_slot="context-before",
            after_slot="context-after",
        )
    )
    rendered = json.dumps(diff, sort_keys=True)
    assert CANARY not in rendered
    assert diff["added_keys"] == ["added"]
    assert diff["removed_keys"] == ["removed"]
    assert diff["changed_keys"] == ["query"]
