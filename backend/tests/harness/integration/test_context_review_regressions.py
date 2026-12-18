"""Regression cases for session projection, wire ordering and cache experiments."""

import asyncio
import sqlite3
from dataclasses import replace

import pytest
from tests.harness.context import test_cache_epoch_compaction as epoch
from tests.harness.integration import test_chat_retry_attempts as retry
from tests.harness.integration import test_context_append_timeline as timeline
from tests.harness.integration import test_context_refresh_policy as refresh
from tests.harness.integration import test_session_projection_reuse as sessions

from harness_core.context.builder import ContextBuilder
from harness_core.contracts.context import ContextSummaryRequest, InjectionPoint, MessageRole
from harness_core.contracts.execution import RunStatus
from harness_core.runtime.engine import _timeline_revision_for


def test_retry_keeps_original_position_for_next_request(tmp_path):
    async def run():
        finish = retry.FinishReason
        fixture = retry._Service(retry._scripted(finish.ERROR, *([finish.STOP] * 3)), tmp_path)
        for key, text, target in [
            ("1", "A", None),
            ("2", "B", None),
            ("3", "A", "run-1"),
            ("4", "C", None),
        ]:
            await fixture.service.run(
                retry._identity(), fixture.request(key=key, text=text, retry_of=target)
            )
        assert [
            m.content for m in fixture.model.requests[-1].messages if m.role is MessageRole.USER
        ] == ["A", "B", "C"]

    asyncio.run(run())


def test_projection_failure_preserves_answer(monkeypatch):
    store = sessions.InMemoryTranscript()
    service, _, _ = sessions._service(store, "answer")
    actor = sessions._identity()
    session = service.create_session(actor)

    async def fail(*args, **kwargs):
        raise sqlite3.OperationalError("projection unavailable")

    monkeypatch.setattr(store, "save_history_projection_async", fail)
    request = sessions.make_run_request(
        session_id=session.session_id, client_request_id="test", text="first"
    )
    outcome = asyncio.run(service.run(actor, request))
    assert outcome.state.status is RunStatus.SUCCEEDED
    assert store.snapshot(session.session_id)[-1].content == "answer"


def test_empty_full_manifest_cannot_hide_revision():
    harness, events, _ = refresh._real_memory_update()

    def clear(payload):
        versions = dict(payload["context_source_versions"])
        versions["accepted_facts"] = []
        versions.pop("timeline_policy_version", None)
        payload["context_source_versions"] = versions

    with pytest.raises(refresh.ContractValidationError, match="committed facts"):
        refresh._restore(harness, [events[0], refresh._tampered_event(events[1], clear)])


def test_recovery_rejects_removed_fact_reappearing():
    harness, events, outcome = refresh._real_memory_update()
    original = outcome.snapshots[0].source_versions.accepted_facts
    surviving = tuple(
        f
        for f in outcome.snapshots[1].source_versions.accepted_facts
        if f.identity != original[0].identity
    )

    def event(seq, before, after):
        def change(payload):
            versions = dict(payload["context_source_versions"])
            versions["accepted_facts"] = [f.to_dict() for f in after]
            payload["context_source_versions"] = versions
            payload["context_timeline_revision"] = _timeline_revision_for(
                before, after, sequence=seq
            ).to_dict()
            payload["context_timeline_revision_count"] = seq

        return refresh._tampered_event(events[1], change)

    with pytest.raises(refresh.ContractValidationError, match="reappeared"):
        refresh._restore(
            harness,
            [events[0], event(2, original, surviving), event(3, surviving, surviving + original)],
        )


def test_late_hook_cannot_reopen_empty_layout():
    b = ContextBuilder("Policy", 8000, 256)
    first = timeline.build(b)
    m = timeline.memory("late")
    rule = timeline.placement(m.source, InjectionPoint.DYNAMIC_BEFORE_USER_INPUT)
    with pytest.raises(refresh.ContractValidationError, match="cannot re-insert"):
        timeline.build(b, previous_snapshot=first, source_rules=(rule,), memory_candidates=(m,))


def test_index_reuses_only_unchanged_segments(monkeypatch):
    fixture = sessions._SessionFixture()
    projector = fixture.projector
    sid = fixture.session_id
    projector.project(sid, fixture.entries)
    seen = []
    tokenize = projector._terms

    def track(text):
        seen.append(text)
        return tokenize(text)

    monkeypatch.setattr(projector, "_terms", track)
    entries = (*fixture.entries, sessions._entry("entry-3", "deadline tomorrow"))
    projector.project(sid, entries)
    assert seen == ["deadline tomorrow"]
    revised = (sessions._entry("entry-1", "corrected"), *entries[1:])
    assert projector.search(sid, revised, query="corrected", limit=1)[0].entry_ref == "entry-1"
    assert not projector.search(sid, revised, query="user", limit=1)


def test_frozen_summary_index_and_long_range_recall():
    fixture = sessions._SessionFixture()
    project = fixture.projector
    sid = fixture.session_id
    entries = tuple(
        sessions._entry(f"entry-{i}", f"project phase {i} marker{i} deadline {i + 100}")
        for i in range(128)
    )
    covered = entries[:64]
    request = ContextSummaryRequest(
        summary_version=1,
        source_version=project._entries_version(covered),
        entry_refs=tuple(e.entry_id for e in covered),
        source_messages=tuple(e.as_context_message() for e in covered),
    )
    project.save_summary(sid, request, text="project deadlines by phase", model_call_id="summary")
    prefix = project.project(sid, entries[:80]).messages
    assert project.project(sid, entries).messages[: len(prefix)] == prefix
    for i in (0, 31, 63, 80, 127):
        hits = project.search(sid, entries, query=f"marker{i}", limit=5)
        assert entries[i].entry_id in {h.entry_ref for h in hits}
        detail = project.expand(sid, entries, entry_ref=entries[i].entry_id, offset=0, limit=256)
        assert detail.text == entries[i].content


def test_equal_excerpts_have_distinct_coverage():
    history = tuple(
        replace(m, content="identical prefix " * 30 + str(i))
        for i, m in enumerate(epoch._turn_history(24))
    )
    snapshot = epoch._build(
        ContextBuilder("Policy", 4096, 256, cache_epoch_turns=4), history, "continue"
    )
    index = snapshot.build_metadata["compaction"]["original_index"]["entries"]
    assert len({e["compressed_ref"] for e in index}) == 6
    assert [ref for e in index for ref in e["original_refs"]] == [m.source.ref_id for m in history]


def test_short_cjk_result_cannot_suppress_large_ascii_compaction():
    b = ContextBuilder("Policy", 60000, 256, tool_microcompact_threshold_chars=512)

    def obs(key, text):
        return epoch.Observation(
            invocation_id=key,
            capability_id="library_query",
            action_id="search",
            status=epoch.ToolStatus.SUCCEEDED,
            content=text,
        )

    snapshot = timeline.build(b, observations=(obs("large", "a" * 900), obs("small", "中" * 480)))
    assert [
        v.source.ref_id
        for v in snapshot.blocks
        if v.content_version == "extractive-v1:microcompact"
    ] == ["large"]
