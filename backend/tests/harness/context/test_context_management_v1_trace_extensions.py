"""CCO-P2/P3/R1 trace regressions: accepted facts, timeline revisions, projections.

The rebuild consumes committed Journal evidence only. These tests feed it real
``model.started`` envelopes produced by the Runtime and EventProjector, plus
real Session history projections, and assert that structured reference-level
changes expose facts, timeline revisions and projection bindings without raw
message bodies, reasoning or credentials.
"""

from __future__ import annotations

import asyncio
import json
import re
from collections.abc import Mapping, Sequence
from dataclasses import replace
from pathlib import Path
from typing import Any

from tests.harness.batch02_support import make_run_request, make_runtime
from tests.harness.support import FIXED_NOW, make_context

from harness_adapters.fakes.models import FakeModelA
from harness_application.sessions.context_projection import SessionContextProjection
from harness_application.sessions.transcript import InMemoryTranscript, TranscriptEntry
from harness_core.context.builder import CONTEXT_TIMELINE_POLICY_VERSION
from harness_core.context.trace import rebuild_context_trace
from harness_core.contracts.context import (
    ContextAcceptedFact,
    ContextSourceManifest,
    ContextSourceRemoval,
    ContextSummaryRequest,
    ContextTimelineRevision,
    MessageRole,
    SessionHistoryProjection,
    SourceKind,
)
from harness_core.contracts.context_trace import ContextChange, ContextChangeType
from harness_core.contracts.events import EventEnvelope
from harness_core.contracts.execution import ExecutionContext, RunStatus
from harness_core.contracts.memory import (
    MemoryQuery,
    MemoryQueryResult,
    MemoryRecord,
    MemoryStatus,
)
from harness_core.events.projector import EventProjector

RUN_ID = "run-trace"
NOW = "2026-12-02T00:00:00Z"
_SAFE_REASON = re.compile(r"^[A-Za-z0-9._:-]+$")
_FIXTURE = Path(__file__).parents[1] / "fixtures/contracts/vertical_slice.json"


def _digest(character: str) -> str:
    return "sha256:" + character * 64


def _fact(
    *,
    source_ref: str = "memory-1",
    fact_id: str | None = None,
    version: str = "memory-v1",
    digest: str = "a",
) -> ContextAcceptedFact:
    return ContextAcceptedFact(
        source_kind=SourceKind.MEMORY,
        source_ref=source_ref,
        fact_id=source_ref if fact_id is None else fact_id,
        content_version=version,
        content_sha256=_digest(digest),
    )


def _manifest(
    *,
    facts: Sequence[ContextAcceptedFact] = (),
    history_projection: SessionHistoryProjection | None = None,
    **overrides: Any,
) -> ContextSourceManifest:
    payload: dict[str, Any] = {
        "session_history_version": "history-v1",
        "journal_cursor": 1,
        "memory_scope_version": "memory-scope-v1",
        "visible_tool_definitions_version": "tools-v1",
        "policy_template_version": "policy-v1",
        "run_budget_version": "budget-v1",
        "compaction_policy_version": "compaction-v1",
        "session_order_version": "order-v1",
        "fragment_versions": {},
        "lifecycle_registry_digest": "registry-v1",
        "selection_policy_version": "selection-v1",
        "baseline_version": "baseline-v1",
        "accepted_facts": tuple(facts),
        "timeline_policy_version": CONTEXT_TIMELINE_POLICY_VERSION if facts else "",
        "history_projection": history_projection,
    }
    payload.update(overrides)
    return ContextSourceManifest(**payload)


def _journal_versions(
    manifest: ContextSourceManifest,
    *,
    compact_projection: bool = True,
) -> dict[str, Any]:
    """Mirror the Runtime journal shape (compact history projection)."""

    payload = manifest.to_dict()
    projection = manifest.history_projection
    if projection is not None and compact_projection:
        payload["history_projection"] = projection.with_entries().to_dict()
    payload["context_versions_format"] = "full-v1"
    payload.setdefault("accepted_facts", [])
    return payload


def _started(
    sequence: int,
    manifest: ContextSourceManifest,
    *,
    journal_versions: Mapping[str, Any] | None = None,
    timeline_revision: ContextTimelineRevision | None = None,
    run_id: str = RUN_ID,
    call_kind: str | None = None,
) -> EventEnvelope:
    revision = None if timeline_revision is None else timeline_revision.to_dict()
    return EventProjector().model_started(
        event_id=f"evt-{sequence}",
        run_id=run_id,
        sequence=sequence,
        occurred_at=NOW,
        model_call_id=f"model-call-{sequence}",
        snapshot_id=f"snapshot-{sequence}",
        snapshot_hash="sha256:abc",
        compaction_count=0,
        journal_source_versions=(
            _journal_versions(manifest) if journal_versions is None else journal_versions
        ),
        timeline_revision=revision,
        timeline_revision_count=None if timeline_revision is None else timeline_revision.sequence,
        context_budget={"input_tokens_limit": 4096},
        step_id="step-1",
        call_kind=call_kind,
    )


def test_summary_call_does_not_report_history_projection_removed_and_added() -> None:
    projection = SessionHistoryProjection(
        baseline_version=_digest("b"),
        policy_version="session-history-projection-v1",
        projection_version=1,
        journal_cursor=0,
        session_history_version=_digest("c"),
        entries=(),
        served_refs=(),
        retained_refs=(),
        excluded_refs=(),
    )
    main_manifest = _manifest(history_projection=projection)
    summary_versions = main_manifest.to_dict()
    summary_versions.pop("history_projection", None)
    summary_versions["context_versions_format"] = "full-v1"
    summary_versions.setdefault("accepted_facts", [])
    trace = rebuild_context_trace(
        [
            _started(1, main_manifest),
            _started(
                2,
                _manifest(),
                journal_versions=summary_versions,
                call_kind="summarization",
            ),
            _started(3, main_manifest),
        ]
    )
    assert len(trace.calls) == 3
    assert trace.calls[1].context_budget is not None
    assert not [change for change in trace.changes if change.key.startswith("history_projection")]


def _revision(
    sequence: int,
    reason: str,
    *,
    updated: Sequence[ContextAcceptedFact] = (),
    removed: Sequence[ContextSourceRemoval] = (),
) -> ContextTimelineRevision:
    return ContextTimelineRevision(
        sequence=sequence,
        change_reason=reason,
        updated=tuple(updated),
        removed=tuple(removed),
    )


def _by_reason(trace: Any, prefix: str) -> list[Any]:
    return [change for change in trace.changes if change.reason.startswith(prefix)]


def test_accepted_fact_add_update_remove_and_digest_only_update() -> None:
    first = _fact(version="memory-v1", digest="a")
    second = _fact(version="memory-v2", digest="b")
    digest_only = _fact(version="memory-v2", digest="c")
    trace = rebuild_context_trace(
        [
            _started(1, _manifest()),
            _started(2, _manifest(facts=(first,))),
            _started(3, _manifest(facts=(second,))),
            _started(4, _manifest(facts=(digest_only,))),
            _started(5, _manifest()),
        ]
    )

    fact_changes = [change for change in trace.changes if change.key.startswith("accepted_fact:")]
    assert [(change.change_type.value, change.reason) for change in fact_changes] == [
        ("added", "accepted_fact_added"),
        ("modified", "accepted_fact_updated"),
        ("modified", "accepted_fact_updated"),
        ("removed", "accepted_fact_removed"),
    ]
    assert fact_changes[0].before is None
    assert fact_changes[0].after == "memory-v1"
    assert fact_changes[1].before == "memory-v1"
    assert fact_changes[1].after == "memory-v2"
    # A digest change under the same version still changes the opaque binding.
    assert fact_changes[2].before == _digest("b")
    assert fact_changes[2].after == _digest("c")
    assert fact_changes[3].before == "memory-v2"
    assert fact_changes[3].after is None
    assert fact_changes[0].key == "accepted_fact:memory:memory-1:memory-1"
    for change in trace.changes:
        assert len(change.key) <= 256
        assert _SAFE_REASON.fullmatch(change.reason)


def test_long_fact_identity_keys_are_bounded_and_unique() -> None:
    first = _fact(source_ref="r" * 128, fact_id="a" * 128)
    second = _fact(source_ref="r" * 128, fact_id="b" * 128)
    trace = rebuild_context_trace(
        [
            _started(1, _manifest()),
            _started(2, _manifest(facts=(first, second))),
        ]
    )

    additions = _by_reason(trace, "accepted_fact_added")
    assert len(additions) == 2
    assert len({change.key for change in additions}) == 2
    for change in additions:
        assert len(change.key) <= 256
        assert re.fullmatch(r"accepted_fact:[0-9a-f]{64}", change.key)


def test_timeline_policy_and_revision_changes_are_structured() -> None:
    first = _fact()
    corrected = _fact(version="memory-v2", digest="b")
    trace = rebuild_context_trace(
        [
            _started(1, _manifest()),
            _started(
                2,
                _manifest(facts=(first,)),
                timeline_revision=_revision(1, "source_updated", updated=(first,)),
            ),
            _started(
                3,
                _manifest(facts=(corrected,)),
                timeline_revision=_revision(2, "source_updated", updated=(corrected,)),
            ),
        ]
    )

    policies = [change for change in trace.changes if change.key == "context.timeline_policy"]
    assert [(change.change_type.value, change.before, change.after) for change in policies] == [
        ("modified", None, CONTEXT_TIMELINE_POLICY_VERSION)
    ]
    assert policies[0].reason == "timeline_policy_changed"
    timeline = [change for change in trace.changes if change.key == "context.timeline"]
    assert [
        (change.change_type.value, change.before, change.after, change.reason)
        for change in timeline
    ] == [
        ("modified", None, "1", "timeline_source_updated"),
        ("modified", "1", "2", "timeline_source_updated"),
    ]
    assert "context.state" not in {change.key for change in trace.changes}


def test_revision_compact_and_delta_journal_forms_replay_fact_changes() -> None:
    first = _fact()
    added = _fact(source_ref="memory-2", version="memory-v1", digest="d")
    corrected = _fact(version="memory-v2", digest="b")
    first_manifest = _manifest(facts=(first,))
    delta_manifest = _manifest(facts=(first, added))
    delta_payload = _journal_versions(delta_manifest)
    delta_payload.pop("accepted_facts")
    delta_payload["context_versions_format"] = "delta-v1"
    delta_payload["accepted_fact_delta"] = [added.to_dict()]
    delta_payload["accepted_fact_count"] = 2
    compact_manifest = _manifest(facts=(corrected,))
    compact_payload = _journal_versions(compact_manifest)
    compact_payload.pop("accepted_facts")
    compact_payload.pop("timeline_policy_version")
    compact_payload["context_versions_format"] = "revision-v1"
    compact_payload["accepted_fact_count"] = 1
    trace = rebuild_context_trace(
        [
            _started(
                1,
                first_manifest,
                timeline_revision=_revision(1, "source_updated", updated=(first,)),
            ),
            _started(
                2,
                delta_manifest,
                journal_versions=delta_payload,
                timeline_revision=_revision(2, "source_updated", updated=(added,)),
            ),
            _started(
                3,
                compact_manifest,
                journal_versions=compact_payload,
                timeline_revision=_revision(
                    3,
                    "source_updated_and_removed",
                    updated=(corrected,),
                    removed=(
                        ContextSourceRemoval(
                            source_kind=SourceKind.MEMORY,
                            source_ref="memory-2",
                            reason="source_removed",
                        ),
                    ),
                ),
            ),
        ]
    )

    added_changes = _by_reason(trace, "accepted_fact_added")
    assert [(change.key, change.after) for change in added_changes] == [
        ("accepted_fact:memory:memory-2:memory-2", "memory-v1")
    ]
    removed_changes = _by_reason(trace, "accepted_fact_removed")
    assert [(change.key, change.before) for change in removed_changes] == [
        ("accepted_fact:memory:memory-2:memory-2", "memory-v1")
    ]
    updated_changes = _by_reason(trace, "accepted_fact_updated")
    assert [(change.before, change.after) for change in updated_changes] == [
        ("memory-v1", "memory-v2")
    ]
    timeline = [change for change in trace.changes if change.key == "context.timeline"]
    assert [(change.before, change.after, change.reason) for change in timeline] == [
        (None, "1", "timeline_source_updated"),
        ("1", "2", "timeline_source_updated"),
        ("2", "3", "timeline_source_updated_and_removed"),
    ]
    # A compact revision journal omits timeline_policy_version by design; that
    # omission must not be reported as the policy being withdrawn.
    assert not [
        change
        for change in trace.changes
        if change.key == "context.timeline_policy" and change.after is None
    ]


def test_unchanged_facts_and_compact_projection_keep_context_state_fallback() -> None:
    fact = _fact()
    projection = _projection_fixture().project().history_projection
    manifest = _manifest(facts=(fact,), history_projection=projection)
    trace = rebuild_context_trace([_started(1, manifest), _started(2, manifest)])

    assert trace.changes == (
        ContextChange(
            change_type=ContextChangeType.UNCHANGED,
            key="context.state",
            reason="context_unchanged",
        ),
    )


class _ProjectionFixture:
    def __init__(self, session_id: str = "session-projection") -> None:
        self.store = InMemoryTranscript()
        self.store.create_session(
            session_id,
            owner_ref="user-1",
            tenant_id="tenant-1",
            created_at=FIXED_NOW,
        )
        self.session_id = session_id
        self.projector = SessionContextProjection(self.store)
        self.entries = (
            TranscriptEntry(
                entry_id="entry-1",
                run_id="run-history",
                role=MessageRole.USER,
                content="first user turn",
            ),
            TranscriptEntry(
                entry_id="entry-2",
                run_id="run-history",
                role=MessageRole.ASSISTANT,
                content="first answer",
            ),
        )

    def project(self) -> Any:
        return self.projector.project(self.session_id, self.entries)

    def summarize_first(self) -> None:
        covered = self.entries[0]
        request = ContextSummaryRequest(
            summary_version=1,
            source_version=SessionContextProjection._entries_version((covered,)),
            entry_refs=(covered.entry_id,),
            source_messages=(covered.as_context_message(),),
        )
        self.projector.save_summary(
            self.session_id,
            request,
            text="summary of the first user turn",
            model_call_id="model-call-summary",
        )


def _projection_fixture() -> _ProjectionFixture:
    return _ProjectionFixture()


def _initial_projection() -> tuple[
    InMemoryTranscript, SessionHistoryProjection, SessionHistoryProjection
]:
    fixture = _projection_fixture()
    initial = fixture.project().history_projection
    assert initial is not None
    fixture.store.save_history_projection(fixture.session_id, initial)
    fixture.summarize_first()
    summarized = fixture.project().history_projection
    assert summarized is not None
    return fixture.store, initial, summarized


def test_compact_summary_projection_versions_emit_structured_changes_without_noise() -> None:
    _, initial, summarized = _initial_projection()
    assert initial.change_reason == "initial"
    assert summarized.change_reason == "summary_change"
    assert summarized.projection_version == initial.projection_version + 1
    assert summarized.summary_version == 1
    # The actual journal shape is compact: no entries or served refs.
    journaled = summarized.with_entries().to_dict()
    assert "entries" not in journaled
    assert "served_refs" not in journaled
    trace = rebuild_context_trace(
        [
            _started(1, _manifest(history_projection=initial)),
            _started(2, _manifest(history_projection=summarized)),
        ]
    )

    by_key = {change.key: change for change in trace.changes}
    version_change = by_key["history_projection.projection_version"]
    assert version_change.change_type is ContextChangeType.SUPERSEDED
    assert version_change.before == str(initial.projection_version)
    assert version_change.after == str(summarized.projection_version)
    reason_change = by_key["history_projection.change_reason"]
    assert reason_change.change_type is ContextChangeType.MODIFIED
    assert (reason_change.before, reason_change.after) == ("initial", "summary_change")
    assert by_key["history_projection.summary_version"].change_type is ContextChangeType.ADDED
    assert by_key["history_projection.summary_version"].after == "1"
    assert by_key["history_projection.summary_ref"].after == summarized.summary_ref
    assert by_key["history_projection.summary_digest"].after == summarized.summary_digest
    # Unchanged compact projection fields must not produce noise.
    assert "history_projection.baseline_version" not in by_key
    assert "history_projection.policy_version" not in by_key
    assert "history_projection.journal_cursor" not in by_key
    assert not [change for change in trace.changes if ".served_ref" in change.key]
    assert not [change for change in trace.changes if ".retained_ref" in change.key]
    assert not [change for change in trace.changes if ".excluded_ref" in change.key]
    for change in trace.changes:
        assert len(change.key) <= 256
        assert _SAFE_REASON.fullmatch(change.reason)
        assert change.reason != "context_unchanged"


def test_full_projection_exposes_served_and_retained_ref_changes() -> None:
    _, initial, summarized = _initial_projection()
    trace = rebuild_context_trace(
        [
            _started(
                1,
                _manifest(history_projection=initial),
                journal_versions=_journal_versions(
                    _manifest(history_projection=initial), compact_projection=False
                ),
            ),
            _started(
                2,
                _manifest(history_projection=summarized),
                journal_versions=_journal_versions(
                    _manifest(history_projection=summarized), compact_projection=False
                ),
            ),
        ]
    )

    changes = list(trace.changes)
    served_added = [
        change for change in changes if change.reason == "history_projection_served_ref_added"
    ]
    served_removed = [
        change for change in changes if change.reason == "history_projection_served_ref_removed"
    ]
    assert {change.after for change in served_added} == set(summarized.served_refs) - set(
        initial.served_refs
    )
    assert {change.before for change in served_removed} == set(initial.served_refs) - set(
        summarized.served_refs
    )
    retained_added = [
        change for change in changes if change.reason == "history_projection_retained_ref_added"
    ]
    retained_removed = [
        change for change in changes if change.reason == "history_projection_retained_ref_removed"
    ]
    assert {change.after for change in retained_added} == set(summarized.retained_refs) - set(
        initial.retained_refs
    )
    assert {change.before for change in retained_removed} == set(initial.retained_refs) - set(
        summarized.retained_refs
    )
    for change in changes:
        assert change.change_type is not ContextChangeType.UNCHANGED
        assert len(change.key) <= 256
        assert _SAFE_REASON.fullmatch(change.reason)
        assert "first user turn" not in (change.before or "")
        assert "first answer" not in (change.after or "")


def _record(**overrides: Any) -> MemoryRecord:
    data = json.loads(_FIXTURE.read_text(encoding="utf-8"))["memory_record"]
    return replace(MemoryRecord.from_dict(data), **overrides)


class _TrackedMemory:
    def __init__(self, batches: Sequence[Sequence[MemoryRecord]]) -> None:
        self._batches = tuple(tuple(items) for items in batches)
        self.calls = 0

    async def query(self, request: MemoryQuery, context: ExecutionContext) -> MemoryQueryResult:
        self.calls += 1
        batch = self._batches[min(self.calls - 1, len(self._batches) - 1)]
        active = tuple(record for record in batch if record.status is MemoryStatus.ACTIVE)
        source_refs: list[str] = []
        for record in active:
            for ref in record.source_refs:
                if ref not in source_refs:
                    source_refs.append(ref)
        return MemoryQueryResult(
            records=active,
            source_refs=tuple(source_refs),
            query_strategy="tracked-memory",
            retrieval_policy_version="tracked-memory-v1",
        )


def test_real_journaled_memory_update_appears_in_trace_without_bodies() -> None:
    canary = "SYNTHETIC-MEMORY-BODY-CANARY"
    first = _record(content=f"{canary}-v1", version=1)
    corrected = _record(content=f"{canary}-v2", version=2)
    harness = make_runtime(
        model=FakeModelA(), memory_reader=_TrackedMemory(((first,), (corrected,)))
    )

    outcome = asyncio.run(harness.runtime.run(make_run_request(), make_context()))

    assert outcome.state.status is RunStatus.SUCCEEDED, outcome.result
    started = [event for event in outcome.events if event.event_type == "model.started"]
    assert len(started) == 2
    assert "accepted_facts" in started[0].payload["context_source_versions"]
    assert "context_timeline_revision" in started[1].payload
    trace = rebuild_context_trace(outcome.events)

    updates = [
        change
        for change in _by_reason(trace, "accepted_fact_updated")
        if change.key.startswith("accepted_fact:memory:")
    ]
    assert len(updates) == 1
    assert updates[0].change_type is ContextChangeType.MODIFIED
    assert updates[0].before and updates[0].after and updates[0].before != updates[0].after
    timeline = [change for change in trace.changes if change.key == "context.timeline"]
    assert [(change.before, change.after, change.reason) for change in timeline] == [
        (None, "1", "timeline_source_updated"),
        ("1", "2", "timeline_source_updated"),
    ]
    assert "context.state" not in {change.key for change in trace.changes}
    serialized = json.dumps(trace.to_dict())
    assert canary not in serialized


def test_real_journaled_memory_removal_appears_in_trace_without_bodies() -> None:
    canary = "SYNTHETIC-MEMORY-BODY-CANARY"
    record = _record(content=f"{canary}-v1", version=1)
    harness = make_runtime(model=FakeModelA(), memory_reader=_TrackedMemory(((record,), ())))

    outcome = asyncio.run(harness.runtime.run(make_run_request(), make_context()))

    assert outcome.state.status is RunStatus.SUCCEEDED, outcome.result
    trace = rebuild_context_trace(outcome.events)

    removals = [
        change
        for change in _by_reason(trace, "accepted_fact_removed")
        if change.key.startswith("accepted_fact:memory:")
    ]
    assert len(removals) == 1
    assert removals[0].change_type is ContextChangeType.REMOVED
    assert removals[0].before
    assert removals[0].after is None
    timeline = [change for change in trace.changes if change.key == "context.timeline"]
    assert len(timeline) == 2
    assert (timeline[0].before, timeline[0].after) == (None, "1")
    assert (timeline[1].before, timeline[1].after) == ("1", "2")
    assert timeline[1].reason in {
        "timeline_source_removed",
        "timeline_source_updated_and_removed",
    }
    assert "context.state" not in {change.key for change in trace.changes}
    assert canary not in json.dumps(trace.to_dict())
