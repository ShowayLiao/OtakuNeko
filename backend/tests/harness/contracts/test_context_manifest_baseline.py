"""Context source manifest baseline version/reason contracts (Ctx-P4).

The static/semi-static baseline is a Run-level fact: every model call records the
same ``baseline_version`` unless the trusted instruction/tool/policy inputs actually
change, in which case ``baseline_change_reason`` explains the move. A restore must
accept documented changes, reject silent ones, and ignore legacy payloads that
predate the fields.
"""

import asyncio
from types import SimpleNamespace

import pytest
from tests.harness.batch02_support import make_run_request, make_runtime
from tests.harness.support import make_context

from harness_adapters.fakes.models import FakeModelA
from harness_core.context.builder import ContextBuilder
from harness_core.contracts.codec import ContractValidationError
from harness_core.contracts.context import (
    ContextAcceptedFact,
    ContextSourceManifest,
    ContextSourceRemoval,
    ContextTimelineRevision,
    SourceKind,
)
from harness_core.contracts.events import EventType
from harness_core.contracts.execution import RunStatus
from harness_core.runtime.engine import CONTEXT_JOURNAL_FORMAT_KEY


def manifest(**overrides: object) -> ContextSourceManifest:
    values: dict[str, object] = {
        "session_history_version": "session:1",
        "journal_cursor": 1,
        "memory_scope_version": "memory:1",
        "visible_tool_definitions_version": "tools:1",
        "policy_template_version": "policy:1",
        "run_budget_version": "budget:1",
        "compaction_policy_version": "compaction:1",
    }
    values.update(overrides)
    return ContextSourceManifest(**values)  # type: ignore[arg-type]


def started(payload_manifest: ContextSourceManifest, *, call_id: str = "model-1"):
    return {
        "model_call_id": call_id,
        "context_source_versions": payload_manifest.to_dict(),
    }


class _LoopStub:
    context_summary_model_call_id = "summary-model"
    context_summary_status = "not_requested"


class _RestoreSession:
    def __init__(self, payloads) -> None:
        self.events = tuple(
            SimpleNamespace(event_type=EventType.MODEL_STARTED.value, payload=payload)
            for payload in payloads
        )
        self.history: tuple[object, ...] = ()
        self.loop = _LoopStub()
        self.session_order_version = ""
        self.baseline_tool_definitions_version: str | None = None
        self.baseline_context_version: str | None = None
        self.baseline_fragment_versions: dict[str, str] = {}
        self.accepted_context_facts: tuple[ContextAcceptedFact, ...] = ()
        self.context_timeline: tuple[ContextTimelineRevision, ...] = ()


def test_manifest_baseline_fields_are_optional_and_round_trip():
    legacy = manifest()
    assert "baseline_version" not in legacy.to_dict()
    assert "baseline_change_reason" not in legacy.to_dict()
    assert ContextSourceManifest.from_dict(legacy.to_dict()) == legacy

    documented = manifest(
        baseline_version="baseline:2",
        baseline_change_reason="instruction_baseline_changed",
    )
    serialized = documented.to_dict()
    assert serialized["baseline_version"] == "baseline:2"
    assert serialized["baseline_change_reason"] == "instruction_baseline_changed"
    assert ContextSourceManifest.from_dict(serialized) == documented


def test_manifest_rejects_a_reason_without_a_version_and_unsafe_codes():
    with pytest.raises(ContractValidationError, match="requires a baseline_version"):
        manifest(baseline_change_reason="instruction_baseline_changed")
    with pytest.raises(ContractValidationError, match="baseline_change_reason"):
        manifest(baseline_version="baseline:2", baseline_change_reason="Bad Reason")
    with pytest.raises(ContractValidationError):
        ContextSourceManifest.from_dict({**manifest().to_dict(), "baseline_extra": "x"})


def test_instruction_fingerprint_is_stable_and_content_bound():
    first = ContextBuilder("Policy", 8000, 256).instruction_fingerprint()
    again = ContextBuilder("Policy", 8000, 256).instruction_fingerprint()
    other = ContextBuilder("Policy v2", 8000, 256).instruction_fingerprint()

    assert first == again
    assert first != other
    assert first.startswith("sha256:")


def test_run_manifest_records_one_stable_context_baseline():
    async def scenario() -> None:
        harness = make_runtime(model=FakeModelA())
        outcome = await harness.runtime.run(make_run_request(), make_context())

        assert outcome.state.status is RunStatus.SUCCEEDED, outcome.result
        manifests = [
            ContextSourceManifest.from_dict(
                {
                    key: value
                    for key, value in event.payload["context_source_versions"].items()
                    if key != CONTEXT_JOURNAL_FORMAT_KEY
                }
            )
            for event in outcome.events
            if event.event_type == EventType.MODEL_STARTED.value
        ]
        assert len(manifests) == 2
        assert all(item.baseline_version for item in manifests)
        assert len({item.baseline_version for item in manifests}) == 1
        assert all(item.baseline_change_reason == "" for item in manifests)
        # The static prefix identity is stable across model calls (provider cache key).
        assert len({item.policy_template_version for item in manifests}) == 1

    asyncio.run(scenario())


def test_restore_accepts_documented_baseline_changes_and_ignores_legacy_payloads():
    runtime = make_runtime(model=FakeModelA()).runtime

    legacy = _RestoreSession((started(manifest()),))
    runtime._restore_context_baseline(legacy)
    assert legacy.baseline_context_version is None

    stable = _RestoreSession(
        (
            started(manifest(baseline_version="baseline:1")),
            started(manifest(baseline_version="baseline:1"), call_id="model-2"),
        )
    )
    runtime._restore_context_baseline(stable)
    assert stable.baseline_context_version == "baseline:1"

    changed = _RestoreSession(
        (
            started(manifest(baseline_version="baseline:1")),
            started(
                manifest(
                    baseline_version="baseline:2",
                    baseline_change_reason="instruction_baseline_changed",
                ),
                call_id="model-2",
            ),
        )
    )
    runtime._restore_context_baseline(changed)
    assert changed.baseline_context_version == "baseline:2"


def test_restore_rejects_a_silent_baseline_change():
    runtime = make_runtime(model=FakeModelA()).runtime
    session = _RestoreSession(
        (
            started(manifest(baseline_version="baseline:1")),
            started(manifest(baseline_version="baseline:2"), call_id="model-2"),
        )
    )
    with pytest.raises(ContractValidationError, match="without a recorded reason"):
        runtime._restore_context_baseline(session)


def test_restore_ignores_the_in_run_summary_manifest():
    runtime = make_runtime(model=FakeModelA()).runtime
    session = _RestoreSession(
        (started(manifest(baseline_version="baseline:summary"), call_id="summary-model"),)
    )
    runtime._restore_context_baseline(session)
    assert session.baseline_context_version is None


def _accepted_fact(memory_id: str = "memory:1", version: str = "v1") -> ContextAcceptedFact:
    digest = "a" if version == "v1" else "b"
    return ContextAcceptedFact(
        source_kind=SourceKind.MEMORY,
        source_ref=memory_id,
        fact_id=memory_id,
        content_version=version,
        content_sha256="sha256:" + digest * 64,
    )


def _journaled(payload, revision: ContextTimelineRevision, count: int):
    payload["context_timeline_revision"] = revision.to_dict()
    payload["context_timeline_revision_count"] = count
    return payload


def test_restore_replays_a_journaled_timeline_update():
    runtime = make_runtime(model=FakeModelA()).runtime
    fact = _accepted_fact(version="v2")
    update = ContextTimelineRevision(sequence=1, change_reason="source_updated", updated=(fact,))
    payload = _journaled(
        started(manifest(accepted_facts=(fact,), timeline_policy_version="append-timeline-v1")),
        update,
        1,
    )
    session = _RestoreSession((payload,))

    runtime._restore_context_baseline(session)

    assert session.accepted_context_facts == (fact,)
    assert session.context_timeline == (update,)


def test_restore_replays_a_journaled_timeline_removal():
    runtime = make_runtime(model=FakeModelA()).runtime
    fact = _accepted_fact()
    first_update = ContextTimelineRevision(
        sequence=1, change_reason="source_updated", updated=(fact,)
    )
    first = _journaled(
        started(manifest(accepted_facts=(fact,), timeline_policy_version="append-timeline-v1")),
        first_update,
        1,
    )
    removal = ContextTimelineRevision(
        sequence=2,
        change_reason="source_removed",
        removed=(
            ContextSourceRemoval(
                source_kind=SourceKind.MEMORY,
                source_ref=fact.source_ref,
                reason="source_removed",
            ),
        ),
    )
    second = _journaled(started(manifest(), call_id="model-2"), removal, 2)
    session = _RestoreSession((first, second))

    runtime._restore_context_baseline(session)

    # The explicit removal is replayed instead of being rejected as a rewritten prefix.
    assert session.accepted_context_facts == ()
    assert session.context_timeline == (first_update, removal)


def test_restore_rejects_a_timeline_revision_that_does_not_match_committed_facts():
    runtime = make_runtime(model=FakeModelA()).runtime
    committed = _accepted_fact(version="v2")
    other = _accepted_fact(version="v3")
    update = ContextTimelineRevision(
        sequence=1, change_reason="source_updated", updated=(committed,)
    )
    payload = _journaled(
        started(manifest(accepted_facts=(other,), timeline_policy_version="append-timeline-v1")),
        update,
        1,
    )

    with pytest.raises(ContractValidationError, match="does not match the committed facts"):
        runtime._restore_context_baseline(_RestoreSession((payload,)))


def test_restore_fails_closed_when_a_journaled_revision_was_lost():
    runtime = make_runtime(model=FakeModelA()).runtime
    payload = started(
        manifest(accepted_facts=(_accepted_fact(),), timeline_policy_version="append-timeline-v1")
    )
    payload["context_timeline_revision_count"] = 2

    with pytest.raises(ContractValidationError, match="lost before recovery"):
        runtime._restore_context_baseline(_RestoreSession((payload,)))
