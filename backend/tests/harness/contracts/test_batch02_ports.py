"""Batch02 合同测试：Ports、Loop 纯状态、Snapshot、Journal、Budget 与 Projector。"""

from __future__ import annotations

import asyncio
import json
import tempfile
from dataclasses import replace
from pathlib import Path

import pytest
from scripts.check import _check_junit
from tests.harness.batch02_support import make_run_request, make_runtime
from tests.harness.support import FIXED_NOW, make_budget, make_context

from harness_adapters.fakes.models import FakeModelA, FakeModelB
from harness_adapters.fakes.tools import (
    FAKE_SEARCH_CAPABILITY,
    FAKE_SYNTHETIC_WRITE_CAPABILITY,
    FakeReadOnlySearchTool,
)
from harness_adapters.state.inmemory import InMemoryRunJournal
from harness_core.context.budget import ContextBudgetExceeded
from harness_core.context.builder import ContextBuilder
from harness_core.contracts.context import ContextSnapshot
from harness_core.contracts.events import EventEnvelope, EventType
from harness_core.contracts.execution import RunStatus
from harness_core.contracts.models import (
    DecisionKind,
    Disposition,
    FinalAnswer,
    ModelDecision,
    ModelUsage,
    ToolProposal,
)
from harness_core.contracts.tools import (
    EffectClass,
    ToolErrorCategory,
    ToolResult,
    ToolStatus,
)
from harness_core.events.observations import Observation
from harness_core.events.projector import EventProjector
from harness_core.loop.intents import CallModel, Finish, InvokeTool
from harness_core.loop.state import (
    CommittedToolResultRef,
    initial_loop_state,
    record_model_response,
    record_observation,
    record_rejected_observation,
)
from harness_core.loop.strategy import DefaultLoopStrategy
from harness_core.policy.authorization import ToolPolicy
from harness_core.ports.journal import RunJournalPort
from harness_core.ports.models import ModelGateway
from harness_core.ports.tools import CapabilityRegistry, ToolExecutionPort
from harness_core.runtime.budget import BudgetExhausted, RunBudgetTracker
from harness_core.tools.executor import PreparedTool, ToolExecutor, ToolRejection
from harness_core.tools.registry import StaticCapabilityRegistry


def _proposal(arguments: dict[str, object] | None = None) -> ToolProposal:
    return ToolProposal(
        proposal_id="proposal-1",
        capability_id="anime",
        capability_version="1.0.0",
        action_id="search",
        arguments={"query": "科幻"} if arguments is None else arguments,
    )


def test_ports_are_runtime_checkable() -> None:
    registry = StaticCapabilityRegistry((FAKE_SEARCH_CAPABILITY,))
    journal = InMemoryRunJournal()
    assert isinstance(FakeModelA(), ModelGateway)
    assert isinstance(registry, CapabilityRegistry)
    assert isinstance(FakeReadOnlySearchTool(), ToolExecutionPort)
    assert isinstance(journal, RunJournalPort)


def test_runtime_journal_has_contiguous_sequences_and_invocation_facts() -> None:
    harness = make_runtime(model=FakeModelA())
    outcome = asyncio.run(harness.runtime.run(make_run_request(), make_context()))
    events = asyncio.run(harness.journal.list_events("run-1"))
    state = asyncio.run(harness.journal.load_run("run-1"))
    assert state is not None
    assert state.status is RunStatus.SUCCEEDED
    assert [event.sequence for event in events] == list(range(1, len(events) + 1))
    assert state.last_durable_sequence == len(events)
    assert {event.event_id for event in events} == {event.event_id for event in outcome.events}

    intent_event = next(
        event for event in events if event.event_type == EventType.TOOL_INTENT.value
    )
    assert intent_event.invocation_id is not None
    intent = asyncio.run(harness.journal.load_invocation(intent_event.invocation_id))
    result = asyncio.run(harness.journal.load_result(intent_event.invocation_id))
    assert intent is not None
    assert result is not None
    assert intent.invocation_id == result.invocation_id
    assert result.output is not None


def test_every_model_request_matches_a_snapshot() -> None:
    harness = make_runtime(model=FakeModelA())
    outcome = asyncio.run(harness.runtime.run(make_run_request(), make_context()))
    assert len(outcome.model_requests) == 2
    assert len(outcome.snapshots) == 2
    for request, snapshot in zip(outcome.model_requests, outcome.snapshots, strict=True):
        assert request.context_snapshot_ref == snapshot.snapshot_id
        assert snapshot.snapshot_hash == ContextBuilder.hash_inputs(
            snapshot.blocks,
            snapshot.projected_tool_definitions,
            snapshot.reserved_output_tokens,
            source_versions=snapshot.source_versions,
        )
        assert request.messages == ContextBuilder.messages_from_snapshot(snapshot)
        assert request.tool_definitions == snapshot.projected_tool_definitions


def test_context_snapshot_round_trips() -> None:
    harness = make_runtime(model=FakeModelB())
    outcome = asyncio.run(harness.runtime.run(make_run_request(), make_context()))
    snapshot = outcome.snapshots[0]
    payload = snapshot.to_dict()
    assert ContextSnapshot.from_dict(payload).to_dict() == payload
    assert json.loads(json.dumps(payload, ensure_ascii=False)) == payload


def test_loop_transitions_are_pure_and_model_agnostic() -> None:
    strategy = DefaultLoopStrategy()
    state = initial_loop_state()
    assert isinstance(strategy.next_intent(state), CallModel)

    invoke = ModelDecision(
        kind=DecisionKind.INVOKE,
        proposals=(_proposal(),),
    )
    state = record_model_response(state, invoke, "model-1")
    intent = strategy.next_intent(state)
    assert isinstance(intent, InvokeTool)

    rejected = Observation.rejected(
        invocation_id="inv-rejected",
        capability_id="anime",
        action_id="search",
        error_code="capability_not_allowed",
        error_category=ToolErrorCategory.AUTHORIZATION,
    )
    state = record_rejected_observation(
        state,
        CommittedToolResultRef(
            fact_id="evt-rejected",
            model_call_id="model-1",
            invocation_id=rejected.invocation_id,
            capability_id=rejected.capability_id,
            action_id=rejected.action_id,
            status=rejected.status,
        ),
    )
    assert isinstance(strategy.next_intent(state), CallModel)

    result = ToolResult(
        invocation_id="inv-1",
        status=ToolStatus.SUCCEEDED,
        output={"items": []},
    )
    observation = Observation.from_result(
        capability_id="anime",
        action_id="search",
        result=result,
    )
    state = record_model_response(
        state,
        ModelDecision(
            kind=DecisionKind.INVOKE,
            proposals=(_proposal(),),
        ),
        "model-2",
    )
    state = record_observation(
        state,
        CommittedToolResultRef(
            fact_id="evt-result",
            model_call_id="model-2",
            invocation_id=observation.invocation_id,
            capability_id=observation.capability_id,
            action_id=observation.action_id,
            status=observation.status,
        ),
    )
    assert isinstance(strategy.next_intent(state), CallModel)

    state = record_model_response(
        state,
        ModelDecision(
            kind=DecisionKind.FINAL,
            final=FinalAnswer(disposition=Disposition.ANSWERED, content="ok"),
        ),
        "model-3",
    )
    final_intent = strategy.next_intent(state)
    assert isinstance(final_intent, Finish)
    assert final_intent.final.content == "ok"


def test_budget_tracker_reserves_before_and_settles_after() -> None:
    tracker = RunBudgetTracker(make_budget(max_model_calls=1, max_tool_calls=1, max_steps=2))
    tracker.start_model(
        input_tokens=10,
        output_tokens=20,
        estimator_version="utf8-bytes-v1",
    )
    assert tracker.budget.reserved_model_calls == 1
    assert tracker.budget.reserved_input_tokens == 10
    assert tracker.budget.used_steps == 1
    tracker.finish_model(usage=ModelUsage(input_tokens=10, output_tokens=20))
    assert tracker.budget.used_model_calls == 1
    assert tracker.budget.reserved_model_calls == 0
    tracker.start_tool()
    tracker.finish_tool()
    assert tracker.budget.used_tool_calls == 1
    with pytest.raises(BudgetExhausted) as excinfo:
        tracker.start_model(
            input_tokens=1,
            output_tokens=1,
            estimator_version="utf8-bytes-v1",
        )
    assert excinfo.value.resource == "model_calls"


def test_budget_tracker_rejects_step_exhaustion() -> None:
    tracker = RunBudgetTracker(make_budget(max_steps=1))
    tracker.start_model(
        input_tokens=1,
        output_tokens=1,
        estimator_version="utf8-bytes-v1",
    )
    tracker.finish_model(usage=ModelUsage(input_tokens=1, output_tokens=1))
    with pytest.raises(BudgetExhausted) as excinfo:
        tracker.start_tool()
    assert excinfo.value.resource == "steps"


def test_event_projector_round_trips_and_keeps_payload_safe() -> None:
    projector = EventProjector()
    event = projector.tool_finished(
        event_id="evt-1",
        run_id="run-1",
        sequence=1,
        occurred_at=FIXED_NOW,
        result=ToolResult(
            invocation_id="inv-1",
            status=ToolStatus.FAILED,
            error_category=ToolErrorCategory.INTERNAL,
            error_code="tool_adapter_error",
        ),
    )
    assert event.durability.value == "durable_fact"
    assert event.payload_type == "ToolFailed"
    assert "output" not in event.payload
    assert EventEnvelope.from_dict(event.to_dict()).to_dict() == event.to_dict()

    final_event = projector.run_finished(
        event_id="evt-2",
        run_id="run-1",
        sequence=2,
        occurred_at=FIXED_NOW,
        status=RunStatus.SUCCEEDED,
        final_answer="完成",
    )
    assert final_event.event_type == EventType.RUN_COMPLETED.value
    assert final_event.payload["final_answer"] == "完成"


def test_observation_separates_model_data_from_public_events() -> None:
    result = ToolResult(
        invocation_id="inv-1",
        status=ToolStatus.SUCCEEDED,
        output={"items": [{"title": "星际牛仔"}]},
    )
    observation = Observation.from_result(
        capability_id="anime",
        action_id="search",
        result=result,
    )
    assert observation.status is ToolStatus.SUCCEEDED
    assert "星际牛仔" in observation.content
    assert json.loads(observation.content)["output"]["items"][0]["title"] == "星际牛仔"


def test_tool_executor_prepare_builds_trusted_invocation_and_rejects_bad_cases() -> None:
    registry = StaticCapabilityRegistry((FAKE_SEARCH_CAPABILITY,))
    executor = ToolExecutor(
        registry=registry,
        policy=ToolPolicy(),
        port=FakeReadOnlySearchTool(),
    )
    context = make_context()
    prepared = executor.prepare(
        proposal=_proposal(),
        context=context,
        invocation_id="inv-1",
        step_id="step-1",
        model_call_id="model-1",
        idempotency_key="idem-1",
    )
    assert isinstance(prepared, PreparedTool)
    assert prepared.invocation.trusted_principal_id == context.principal_id
    assert prepared.invocation.trusted_tenant_id == context.tenant_id
    assert prepared.invocation.arguments_digest.startswith("sha256:")

    empty = executor.prepare(
        proposal=_proposal(),
        context=make_context(capability_allowlist=()),
        invocation_id="inv-2",
        step_id="step-2",
        model_call_id="model-2",
        idempotency_key="idem-2",
    )
    assert isinstance(empty, ToolRejection)
    assert empty.reason_code == "capability_not_allowed"

    invalid = executor.prepare(
        proposal=_proposal(arguments={}),
        context=context,
        invocation_id="inv-3",
        step_id="step-3",
        model_call_id="model-3",
        idempotency_key="idem-3",
    )
    assert isinstance(invalid, ToolRejection)
    assert invalid.reason_code == "invalid_arguments"


def test_static_registry_pins_versions_and_projects_only_allowed_public_definitions() -> None:
    search_v2 = replace(FAKE_SEARCH_CAPABILITY, capability_version="2.0.0")
    external_effect = replace(
        FAKE_SYNTHETIC_WRITE_CAPABILITY,
        capability_id="synthetic-external",
        effect_class=EffectClass.EXTERNAL_SIDE_EFFECT,
    )
    disabled = replace(FAKE_SYNTHETIC_WRITE_CAPABILITY, capability_id="disabled")
    registry = StaticCapabilityRegistry(
        (
            FAKE_SEARCH_CAPABILITY,
            search_v2,
            FAKE_SYNTHETIC_WRITE_CAPABILITY,
            external_effect,
            disabled,
        )
    )
    context = make_context(capability_allowlist=("anime", "synthetic", "synthetic-external"))

    visible = registry.list_visible(context)

    assert {
        (definition.capability_id, definition.capability_version, definition.action_id)
        for definition in visible
    } == {
        ("anime", "1.0.0", "search"),
        ("anime", "2.0.0", "search"),
        ("synthetic", "1.0.0", "write"),
        ("synthetic-external", "1.0.0", "write"),
    }
    assert registry.get("anime", "1.0.0", "search") is FAKE_SEARCH_CAPABILITY
    assert registry.get("anime", "2.0.0", "search") is search_v2
    assert registry.get("anime", "3.0.0", "search") is None
    assert all(
        set(definition.to_dict())
        == {
            "schema_version",
            "capability_id",
            "capability_version",
            "action_id",
            "description",
            "input_schema",
        }
        for definition in visible
    )


def test_context_builder_refuses_capacity_overflow() -> None:
    builder = ContextBuilder(
        system_instruction="system",
        model_context_limit=128,
        reserved_output_tokens=16,
    )
    with pytest.raises(ContextBudgetExceeded):
        builder.build(
            execution_context=make_context(),
            model_call_id="model-1",
            user_text="x" * 1000,
            user_ref="input-1",
        )


def test_oversized_arguments_are_not_accepted_by_executor() -> None:
    definition = replace(FAKE_SEARCH_CAPABILITY, input_bounds=10)
    executor = ToolExecutor(
        registry=StaticCapabilityRegistry((definition,)),
        policy=ToolPolicy(),
        port=FakeReadOnlySearchTool(),
    )
    prepared = executor.prepare(
        proposal=_proposal(),
        context=make_context(),
        invocation_id="inv-1",
        step_id="step-1",
        model_call_id="model-1",
        idempotency_key="idem-1",
    )
    assert isinstance(prepared, ToolRejection)
    assert prepared.reason_code == "invalid_arguments"


def test_required_test_file_fails_when_any_case_is_skipped() -> None:
    module = "tests.harness.security.test_batch02_dispatch"
    junit = (
        "<testsuite>"
        f'<testcase classname="{module}" name="test_one_pass" />'
        f'<testcase classname="{module}" name="test_required_security_case">'
        '<skipped message="not run" />'
        "</testcase></testsuite>"
    )
    with tempfile.TemporaryDirectory(prefix="harness-junit-gate-") as directory:
        report = Path(directory) / "junit.xml"
        report.write_text(junit, encoding="utf-8")

        result = _check_junit(
            report,
            [{"required_tests": ["tests/harness/security/test_batch02_dispatch.py"]}],
        )

    assert not result.passed
    assert "test_required_security_case" in result.detail


def test_required_test_file_accepts_only_explicitly_allowed_skips() -> None:
    module = "tests.harness.contracts.test_batch01_contracts"
    skipped_id = f"{module}::test_unknown_major_version_is_rejected[run_budget]"
    junit = (
        "<testsuite>"
        f'<testcase classname="{module}" name="test_one_pass" />'
        f'<testcase classname="{module}" name="test_unknown_major_version_is_rejected[run_budget]">'
        '<skipped message="no schema version" />'
        "</testcase></testsuite>"
    )
    with tempfile.TemporaryDirectory(prefix="harness-junit-gate-") as directory:
        report = Path(directory) / "junit.xml"
        report.write_text(junit, encoding="utf-8")

        result = _check_junit(
            report,
            [{"required_tests": ["tests/harness/contracts/test_batch01_contracts.py"]}],
            allowed_skips=[skipped_id],
        )

    assert result.passed


def test_required_test_file_rejects_a_stale_skip_allowlist_entry() -> None:
    module = "tests.harness.contracts.test_batch01_contracts"
    stale_id = f"{module}::test_removed_case[run_budget]"
    junit = f'<testsuite><testcase classname="{module}" name="test_one_pass" /></testsuite>'
    with tempfile.TemporaryDirectory(prefix="harness-junit-gate-") as directory:
        report = Path(directory) / "junit.xml"
        report.write_text(junit, encoding="utf-8")

        result = _check_junit(
            report,
            [{"required_tests": ["tests/harness/contracts/test_batch01_contracts.py"]}],
            allowed_skips=[stale_id],
        )

    assert not result.passed
    assert "allowlisted skip not found" in result.detail
