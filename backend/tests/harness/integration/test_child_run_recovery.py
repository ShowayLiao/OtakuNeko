from __future__ import annotations

from dataclasses import replace
from datetime import UTC, datetime, timedelta

import pytest
from tests.harness.batch02_support import make_run_request
from tests.harness.support import make_budget, make_context

from harness_adapters.fakes.models import ScriptedModel, ScriptedTurn
from harness_adapters.fakes.tools import FAKE_SEARCH_CAPABILITY, FakeReadOnlySearchTool
from harness_adapters.state.sqlite import SQLiteRunJournal
from harness_application.identity import AuthenticatedIdentity
from harness_application.profiles import ProfileRegistry
from harness_application.sessions.service import SessionService
from harness_core.context.builder import ContextBuilder
from harness_core.contracts.approval import (
    ApprovalDecision,
    ApprovalStatus,
    SubmitApprovalCommand,
)
from harness_core.contracts.codec import ContractValidationError
from harness_core.contracts.events import EventType
from harness_core.contracts.execution import RunRequest, RunStatus, UserInput
from harness_core.contracts.models import (
    DecisionKind,
    Disposition,
    FinalAnswer,
    FinishReason,
    ModelDecision,
    ProviderCapabilities,
    ToolProposal,
    UsageAvailability,
)
from harness_core.contracts.profile import (
    ChildDelegationPolicy,
    Profile,
    ProfileContextPolicy,
    ProfileRef,
)
from harness_core.contracts.session import CommandActor
from harness_core.contracts.task_query import (
    TaskQueryAuthority,
    TaskQueryRequest,
    TaskRunStart,
)
from harness_core.contracts.tools import (
    CapabilityDefinition,
    ConcurrencyClass,
    EffectClass,
    IdempotencyRequirement,
    RetryClass,
    RiskClass,
    ToolInvocation,
    ToolResult,
    ToolStatus,
)
from harness_core.events.projector import EventProjector
from harness_core.policy.authorization import ToolPolicy
from harness_core.runtime.approval import ApprovalCommandError
from harness_core.runtime.dispatch import TaskQueryDispatcher
from harness_core.runtime.engine import AgentRuntime
from harness_core.runtime.task_query import TaskQueryAdmission
from harness_core.tools.executor import ToolExecutor
from harness_core.tools.registry import StaticCapabilityRegistry
from harness_host.composition import HostConfig, build_host


class _CrashAfterChildRunStart:
    def __init__(self, journal: SQLiteRunJournal) -> None:
        self._journal = journal
        self._tripped = False

    def __getattr__(self, name: str) -> object:
        return getattr(self._journal, name)

    async def commit(self, commit) -> None:
        await self._journal.commit(commit)
        if (
            not self._tripped
            and any(event.event_type == EventType.RUN_STARTED.value for event in commit.events)
            and commit.run_id != "parent-run"
        ):
            self._tripped = True
            raise RuntimeError("simulated process stop after durable child start")


def _profile_registry() -> tuple[ProfileRegistry, Profile, Profile]:
    registry = ProfileRegistry()
    child = Profile(
        profile_id="summarize",
        version="1.0",
        input_schema={"type": "string"},
        output_schema={"type": "string"},
        system_instruction="Summarize only the supplied findings.",
        context_policy=ProfileContextPolicy(source_allowlist=frozenset()),
        required_capabilities=frozenset(),
        child_delegation=ChildDelegationPolicy(),
    )
    parent = Profile(
        profile_id="research",
        version="1.0",
        input_schema={"type": "string"},
        output_schema={"type": "string"},
        system_instruction="Answer using the supplied information.",
        context_policy=ProfileContextPolicy(
            source_allowlist=frozenset({"session"}),
            include_session_history=True,
            max_history_messages=8,
        ),
        required_capabilities=frozenset({"anime"}),
        capability_allowlist=frozenset({"anime"}),
        child_delegation=ChildDelegationPolicy(
            allowed_profiles=(ProfileRef(profile_id="summarize", version="1.0"),),
            capability_allowlist=frozenset({"anime"}),
            source_allowlist=frozenset({"session"}),
            budget_limit=make_budget(max_model_calls=2, max_tool_calls=1, max_steps=4),
            max_depth=1,
        ),
    )
    registry.register(parent)
    registry.register(child)
    return registry, parent, child


def _model() -> ScriptedModel:
    delegate = ToolProposal(
        proposal_id="delegate-1",
        capability_id="harness.delegate",
        capability_version="1.0",
        action_id="start_child",
        arguments={
            "profile_id": "summarize",
            "profile_version": "1.0",
            "input_text": "Summarize the accepted findings.",
        },
    )
    return ScriptedModel(
        provider_id="scripted",
        model_id="core-p3-test",
        capabilities=ProviderCapabilities(
            supports_tools=True,
            supports_stream=False,
            supports_structured_output=False,
            supports_parallel_tool_calls=False,
            usage_availability=UsageAvailability.UNKNOWN,
        ),
        turns=(
            ScriptedTurn(
                decision=ModelDecision(kind=DecisionKind.INVOKE, proposals=(delegate,)),
                finish_reason=FinishReason.TOOL_PROPOSALS,
            ),
            ScriptedTurn(
                decision=ModelDecision(
                    kind=DecisionKind.FINAL,
                    final=FinalAnswer(disposition=Disposition.ANSWERED, content="short summary"),
                ),
                finish_reason=FinishReason.STOP,
            ),
            ScriptedTurn(
                decision=ModelDecision(
                    kind=DecisionKind.FINAL,
                    final=FinalAnswer(
                        disposition=Disposition.ANSWERED,
                        content="The child summary is short and complete.",
                    ),
                ),
                finish_reason=FinishReason.STOP,
            ),
        ),
    )


def _runtime(
    journal,
    model: ScriptedModel,
    profiles: ProfileRegistry,
    *,
    task_input_reader=None,
) -> AgentRuntime:
    registry = StaticCapabilityRegistry((FAKE_SEARCH_CAPABILITY,))
    executor = ToolExecutor(
        registry=registry,
        policy=ToolPolicy(),
        port=FakeReadOnlySearchTool(),
    )
    return AgentRuntime(
        journal=journal,
        model=model,
        registry=registry,
        tool_executor=executor,
        context_builder=ContextBuilder(
            system_instruction="Generic trusted test instruction.",
            model_context_limit=4096,
            reserved_output_tokens=256,
        ),
        projector=EventProjector(),
        budget=make_budget(
            max_model_calls=4, max_tool_calls=4, max_steps=8, max_input_tokens=16384
        ),
        profile_registry=profiles,
        task_input_reader=task_input_reader,
    )


WRITE_CAPABILITY = CapabilityDefinition(
    capability_id="anime",
    capability_version="1.0.0",
    action_id="save",
    description="Save a synthetic resource after approval.",
    input_schema={
        "type": "object",
        "properties": {"resource_id": {"type": "string"}},
        "required": ["resource_id"],
        "additionalProperties": False,
    },
    output_schema={"type": "object", "properties": {"saved": {"type": "boolean"}}},
    effect_class=EffectClass.WRITE,
    risk_class=RiskClass.MEDIUM,
    permission_requirements=("anime:write",),
    approval_policy_ref="synthetic-write-v1",
    timeout_seconds=5.0,
    retry_class=RetryClass.NO_RETRY,
    idempotency_requirement=IdempotencyRequirement.REQUIRED,
    concurrency_class=ConcurrencyClass.SERIAL,
)


class _SyntheticWriteTool:
    def __init__(self) -> None:
        self.invocations: list[ToolInvocation] = []

    async def invoke(self, invocation: ToolInvocation, context) -> ToolResult:
        self.invocations.append(invocation)
        return ToolResult(
            invocation_id=invocation.invocation_id,
            status=ToolStatus.SUCCEEDED,
            output={"saved": True},
        )


def _approval_profiles() -> tuple[ProfileRegistry, Profile, Profile]:
    registry = ProfileRegistry()
    child = Profile(
        profile_id="approved-writer",
        version="1.0",
        input_schema={"type": "string"},
        output_schema={"type": "string"},
        system_instruction="Save the requested synthetic resource.",
        context_policy=ProfileContextPolicy(),
        required_capabilities=frozenset({"anime"}),
        capability_allowlist=frozenset({"anime"}),
        child_delegation=ChildDelegationPolicy(),
    )
    parent = Profile(
        profile_id="delegating-writer",
        version="1.0",
        input_schema={"type": "string"},
        output_schema={"type": "string"},
        system_instruction="Delegate the save to the approved writer.",
        context_policy=ProfileContextPolicy(),
        required_capabilities=frozenset(),
        capability_allowlist=frozenset({"anime"}),
        child_delegation=ChildDelegationPolicy(
            allowed_profiles=(child.ref,),
            capability_allowlist=frozenset({"anime"}),
            budget_limit=make_budget(max_model_calls=3, max_tool_calls=1, max_steps=5),
            max_depth=1,
        ),
    )
    registry.register(parent)
    registry.register(child)
    return registry, parent, child


def _approval_model() -> ScriptedModel:
    delegate = ToolProposal(
        proposal_id="delegate-write",
        capability_id="harness.delegate",
        capability_version="1.0",
        action_id="start_child",
        arguments={
            "profile_id": "approved-writer",
            "profile_version": "1.0",
            "input_text": "Save resource-7.",
        },
    )
    save = ToolProposal(
        proposal_id="save-resource",
        capability_id="anime",
        capability_version="1.0.0",
        action_id="save",
        arguments={"resource_id": "resource-7"},
    )
    capabilities = ProviderCapabilities(
        supports_tools=True,
        supports_stream=False,
        supports_structured_output=False,
        supports_parallel_tool_calls=False,
        usage_availability=UsageAvailability.UNKNOWN,
    )
    return ScriptedModel(
        provider_id="scripted",
        model_id="child-approval",
        capabilities=capabilities,
        turns=(
            ScriptedTurn(
                decision=ModelDecision(kind=DecisionKind.INVOKE, proposals=(delegate,)),
                finish_reason=FinishReason.TOOL_PROPOSALS,
            ),
            ScriptedTurn(
                decision=ModelDecision(kind=DecisionKind.INVOKE, proposals=(save,)),
                finish_reason=FinishReason.TOOL_PROPOSALS,
            ),
            ScriptedTurn(
                decision=ModelDecision(
                    kind=DecisionKind.FINAL,
                    final=FinalAnswer(
                        disposition=Disposition.ANSWERED,
                        content="Saved resource-7.",
                    ),
                ),
                finish_reason=FinishReason.STOP,
            ),
            ScriptedTurn(
                decision=ModelDecision(
                    kind=DecisionKind.FINAL,
                    final=FinalAnswer(
                        disposition=Disposition.ANSWERED,
                        content="The requested save completed.",
                    ),
                ),
                finish_reason=FinishReason.STOP,
            ),
        ),
    )


def _approval_runtime(journal, model, profiles, tool) -> AgentRuntime:
    registry = StaticCapabilityRegistry((WRITE_CAPABILITY,))
    return AgentRuntime(
        journal=journal,
        model=model,
        registry=registry,
        tool_executor=ToolExecutor(
            registry=registry,
            policy=ToolPolicy(),
            port=tool,
        ),
        context_builder=ContextBuilder(
            system_instruction="Generic trusted test instruction.",
            model_context_limit=4096,
            reserved_output_tokens=256,
        ),
        projector=EventProjector(),
        budget=make_budget(
            max_model_calls=6, max_tool_calls=2, max_steps=12, max_input_tokens=16384
        ),
        profile_registry=profiles,
    )


def test_parent_restart_resumes_the_same_durable_child_and_observes_its_result(tmp_path) -> None:
    async def scenario() -> None:
        profiles, parent_profile, _child_profile = _profile_registry()
        model = _model()
        path = tmp_path / "child-recovery.sqlite3"
        context = make_context(run_id="parent-run")
        request = make_run_request()

        with SQLiteRunJournal(path) as journal:
            runtime = _runtime(_CrashAfterChildRunStart(journal), model, profiles)
            with pytest.raises(RuntimeError, match="durable child start"):
                await runtime.run(request, context, profile=parent_profile)

            parent_state = await journal.load_run(context.run_id)
            assert parent_state is not None
            assert parent_state.status is RunStatus.WAITING_CHILD
            events = await journal.list_events(context.run_id)
            child_requested = next(
                event for event in events if event.event_type == "child.run.requested"
            )
            child_run_id = child_requested.payload["child_run_id"]
            child_state = await journal.load_run(child_run_id)
            assert child_state is not None
            assert child_state.status is RunStatus.RUNNING
            assert len(model.requests) == 1

            restarted = _runtime(journal, model, profiles)
            outcome = await restarted.resume(request, context, profile=parent_profile)

            assert outcome.state.status is RunStatus.SUCCEEDED
            assert outcome.observations
            assert len(model.requests) == 3
            assert model.requests[1].run_id == child_run_id
            assert model.requests[2].run_id == context.run_id
            assert (await journal.load_run(child_run_id)).status is RunStatus.SUCCEEDED

    import asyncio

    asyncio.run(scenario())


def test_independent_task_run_starts_without_a_conversation_session(tmp_path) -> None:
    async def scenario() -> None:
        profiles, parent_profile, _child_profile = _profile_registry()
        # Deadline is relative so the Task Query stays dispatchable regardless of wall clock.
        deadline = (datetime.now(UTC) + timedelta(days=7)).strftime("%Y-%m-%dT%H:%M:%SZ")
        budget = make_budget(max_model_calls=2, max_tool_calls=1, max_steps=4)
        authority = TaskQueryAuthority(
            producer_id="scheduled-analysis",
            tenant_id="tenant-1",
            principal_id="user-1",
            principal_kind="user",
            authorization_subject_ref="user-1",
            delegation_ref=None,
            authorization_version="authz-v1",
        )
        task_request = TaskQueryRequest(
            submission_key="task-submission-1",
            profile_id=parent_profile.profile_id,
            profile_version=parent_profile.version,
            input_ref={"kind": "analysis_task", "ref": "task-input-1"},
            input_version="1",
            budget=budget,
            deadline=deadline,
        )

        class FakeTaskInputReader:
            def __init__(self) -> None:
                self.reads = []

            async def resolve_task_input(self, start, *, context):
                self.reads.append((dict(start.input_ref), start.input_version, context.run_id))
                return "Run this background analysis."

        model = ScriptedModel(
            provider_id="scripted",
            model_id="independent-task",
            capabilities=ProviderCapabilities(
                supports_tools=True,
                supports_stream=False,
                supports_structured_output=False,
                supports_parallel_tool_calls=False,
                usage_availability=UsageAvailability.UNKNOWN,
            ),
            turns=(
                ScriptedTurn(
                    decision=ModelDecision(
                        kind=DecisionKind.FINAL,
                        final=FinalAnswer(
                            disposition=Disposition.ANSWERED,
                            content="Background result.",
                        ),
                    ),
                    finish_reason=FinishReason.STOP,
                ),
            ),
        )
        with SQLiteRunJournal(tmp_path / "task-root.sqlite3") as journal:
            await TaskQueryAdmission(journal, id_factory=lambda: "task-query-1").submit(
                authority,
                task_request,
            )

            async def context_factory(trusted_authority, start, run_id):
                return make_context(
                    principal_id=trusted_authority.principal_id,
                    tenant_id=trusted_authority.tenant_id,
                    run_id=run_id,
                    run_kind="task",
                    session_id=None,
                    task_query_id=start.query_id,
                    authorization_subject_ref=trusted_authority.authorization_subject_ref,
                    delegation_ref=trusted_authority.delegation_ref,
                    capability_allowlist=("anime",),
                    profile_id=start.profile_id,
                    profile_version=start.profile_version,
                    deadline=start.deadline,
                )

            reservations = await TaskQueryDispatcher(
                journal,
                journal,
                context_factory=context_factory,
                run_id_factory=lambda: "task-run-1",
            ).dispatch_available()
            assert len(reservations) == 1
            reservation = reservations[0]
            assert isinstance(reservation.start, TaskRunStart)
            input_reader = FakeTaskInputReader()
            runtime = _runtime(
                journal,
                model,
                profiles,
                task_input_reader=input_reader,
            )
            forged_start = replace(
                reservation.start,
                input_ref={"kind": "analysis_task", "ref": "different-input"},
                input_version="2",
            )
            with pytest.raises(ContractValidationError, match="durable P2-authorized"):
                await runtime.run_task(
                    forged_start,
                    reservation.context,
                    profile=parent_profile,
                )
            assert input_reader.reads == []
            assert model.requests == ()
            outcome = await runtime.run_task(
                reservation.start,
                reservation.context,
                profile=parent_profile,
            )

        assert outcome.state.status is RunStatus.SUCCEEDED, outcome.result
        assert outcome.state.run_kind == "task"
        assert reservation.context.session_id is None
        assert reservation.context.task_query_id == "task-query-1"
        assert input_reader.reads == [
            ({"kind": "analysis_task", "ref": "task-input-1"}, "1", "task-run-1")
        ]
        assert len(model.requests) == 1
        assert model.requests[0].run_id == "task-run-1"

    import asyncio

    asyncio.run(scenario())


def test_session_admission_pins_the_registered_profile_version(tmp_path) -> None:
    async def scenario() -> None:
        profiles, parent_profile, _child_profile = _profile_registry()
        identity = AuthenticatedIdentity(
            principal_id="user-1",
            principal_kind="user",
            tenant_id="tenant-1",
            roles=frozenset({"user"}),
            scopes=frozenset({"anime:read"}),
            capability_allowlist=frozenset({"anime"}),
            policy_version="policy-1",
        )
        with SQLiteRunJournal(tmp_path / "profile-admission.sqlite3") as journal:
            runtime = _runtime(journal, _model(), profiles)
            service = SessionService(
                runtime=runtime,
                journal=journal,
                profile_registry=profiles,
                id_factory=lambda prefix: f"{prefix}-admission",
            )
            session = service.create_session(identity)
            request = RunRequest(
                session_id=session.session_id,
                input=UserInput(text="Research this topic.", input_ref="profile-input"),
                agent_profile_ref="research",
                client_request_id="profile-admission",
            )

            outcome = await service.run(identity, request)
            state = await journal.load_run(outcome.state.run_id)
            profiles.register(
                replace(
                    parent_profile,
                    version="2.0",
                    system_instruction="The second trusted version.",
                )
            )

        assert state is not None
        assert (state.profile_id, state.profile_version) == (
            parent_profile.profile_id,
            parent_profile.version,
        )
        assert outcome.state.run_kind == "conversation"

    import asyncio

    asyncio.run(scenario())


def test_host_composes_the_trusted_profile_registry_into_runtime_and_sessions(tmp_path) -> None:
    async def scenario() -> None:
        profiles, parent_profile, _child_profile = _profile_registry()
        host = build_host(
            HostConfig(data_dir=tmp_path, control_token="h" * 40),
            model=_model(),
            profile_registry=profiles,
        )
        try:
            session = host.sessions.create_session(host.identity)
            request = RunRequest(
                session_id=session.session_id,
                input=UserInput(text="Use this trusted profile.", input_ref="host-input"),
                agent_profile_ref="research@1.0",
                client_request_id="host-profile-admission",
            )
            outcome = await host.sessions.run(host.identity, request)
            state = await host.journal.load_run(outcome.state.run_id)
            assert host.runtime is not None
        finally:
            await host.aclose()

        assert state is not None
        assert (state.profile_id, state.profile_version) == (
            parent_profile.profile_id,
            parent_profile.version,
        )

    import asyncio

    asyncio.run(scenario())


def test_profile_output_schema_rejects_invalid_final_output(tmp_path) -> None:
    async def scenario() -> None:
        output_profile = Profile(
            profile_id="json-output",
            version="1.0",
            input_schema={"type": "string"},
            output_schema={"type": "object", "required": ["answer"]},
            system_instruction="Return one JSON object with answer.",
            context_policy=ProfileContextPolicy(),
            required_capabilities=frozenset(),
            capability_allowlist=frozenset(),
        )
        profiles = ProfileRegistry()
        profiles.register(output_profile)
        model = ScriptedModel(
            provider_id="scripted",
            model_id="invalid-profile-output",
            capabilities=ProviderCapabilities(
                supports_tools=False,
                supports_stream=False,
                supports_structured_output=False,
                supports_parallel_tool_calls=False,
                usage_availability=UsageAvailability.UNKNOWN,
            ),
            turns=(
                ScriptedTurn(
                    decision=ModelDecision(
                        kind=DecisionKind.FINAL,
                        final=FinalAnswer(
                            disposition=Disposition.ANSWERED,
                            content="This is not JSON.",
                        ),
                    ),
                    finish_reason=FinishReason.STOP,
                ),
            ),
        )
        context = make_context(
            run_id="invalid-profile-output-run",
            profile_id=output_profile.profile_id,
            profile_version=output_profile.version,
            capability_allowlist=(),
        )
        with SQLiteRunJournal(tmp_path / "invalid-profile-output.sqlite3") as journal:
            runtime = _runtime(journal, model, profiles)
            outcome = await runtime.run(
                make_run_request(client_request_id="invalid-profile-output"),
                context,
                profile=output_profile,
            )

        assert outcome.state.status is RunStatus.FAILED
        assert outcome.result is not None
        assert outcome.result.safe_error_code == "profile_output_invalid"
        assert outcome.final_answer is None

    import asyncio

    asyncio.run(scenario())


def test_child_failure_is_returned_as_a_structured_parent_observation(tmp_path) -> None:
    from dataclasses import replace

    async def scenario() -> None:
        profiles, parent_profile, child_profile = _profile_registry()
        invalid_child = replace(child_profile, output_schema={"type": "object"})
        profiles = ProfileRegistry()
        profiles.register(parent_profile)
        profiles.register(invalid_child)
        model = _model()
        context = make_context(run_id="child-output-failure-parent")
        request = make_run_request(client_request_id="child-output-failure")

        with SQLiteRunJournal(tmp_path / "child-output-failure.sqlite3") as journal:
            runtime = _runtime(journal, model, profiles)
            outcome = await runtime.run(request, context, profile=parent_profile)
            requested = next(
                event for event in outcome.events if event.event_type == "child.run.requested"
            )
            child_run_id = requested.payload["child_run_id"]
            child_state = await journal.load_run(child_run_id)

        assert child_state is not None and child_state.status is RunStatus.FAILED
        assert child_state.terminal_error == "profile_output_invalid"
        assert outcome.state.status is RunStatus.SUCCEEDED
        completed = next(
            event for event in outcome.events if event.event_type == "child.run.completed"
        )
        assert completed.payload["status"] == RunStatus.FAILED.value
        assert completed.payload["safe_error_code"] == "profile_output_invalid"
        assert outcome.observations

    import asyncio

    asyncio.run(scenario())


def test_child_approval_and_id_survive_parent_restart(tmp_path) -> None:
    async def scenario() -> None:
        profiles, parent_profile, _child_profile = _approval_profiles()
        model = _approval_model()
        tool = _SyntheticWriteTool()
        request = make_run_request(client_request_id="child-approval-recovery")
        context = make_context(
            run_id="child-approval-parent",
            scopes=frozenset({"anime:write"}),
        )
        path = tmp_path / "child-approval-recovery.sqlite3"

        with SQLiteRunJournal(path) as journal:
            runtime = _approval_runtime(journal, model, profiles, tool)
            waiting = await runtime.run(request, context, profile=parent_profile)
            assert waiting.state.status is RunStatus.WAITING_CHILD
            child_request_event = next(
                event for event in waiting.events if event.event_type == "child.run.requested"
            )
            child_run_id = child_request_event.payload["child_run_id"]
            child_state = await journal.load_run(child_run_id)
            assert child_state is not None
            assert child_state.status is RunStatus.WAITING_APPROVAL
            approval_id = child_state.pending_approval_ref
            assert approval_id is not None
            approval = await journal.load_approval(approval_id)
            assert approval is not None
            assert approval.run_kind == "child"
            assert approval.parent_run_id == context.run_id
            assert approval.parent_step_id == child_state.parent_step_id

            restarted = _approval_runtime(journal, model, profiles, tool)
            resumed = await restarted.resume(request, context, profile=parent_profile)
            assert resumed.state.status is RunStatus.WAITING_CHILD
            child_after_restart = await journal.load_run(child_run_id)
            assert child_after_restart is not None
            assert child_after_restart.pending_approval_ref == approval_id
            assert (
                len(
                    [
                        event
                        for event in await journal.list_events(child_run_id)
                        if event.event_type == EventType.APPROVAL_REQUESTED.value
                    ]
                )
                == 1
            )

            actor = CommandActor(
                principal_id="user-1",
                tenant_id="tenant-1",
                session_id=None,
                run_kind="child",
                parent_run_id=context.run_id,
                parent_step_id=child_state.parent_step_id,
            )
            wrong_parent_actor = replace(actor, parent_run_id="another-parent")
            with pytest.raises(ApprovalCommandError, match="authorized subject"):
                await restarted.submit_approval(
                    SubmitApprovalCommand(
                        command_id="approve-child-wrong-parent",
                        expected_state_version=child_after_restart.state_version,
                        actor=wrong_parent_actor,
                        run_id=child_run_id,
                        approval_id=approval_id,
                        decision=ApprovalDecision.APPROVE,
                    )
                )
            receipt = await restarted.submit_approval(
                SubmitApprovalCommand(
                    command_id="approve-child-write",
                    expected_state_version=child_after_restart.state_version,
                    actor=actor,
                    run_id=child_run_id,
                    approval_id=approval_id,
                    decision=ApprovalDecision.APPROVE,
                )
            )
            assert receipt.status is ApprovalStatus.APPROVED

            outcome = await restarted.resume(request, context, profile=parent_profile)

        assert outcome.state.status is RunStatus.SUCCEEDED
        assert len(tool.invocations) == 1
        assert len(model.requests) == 4
        assert model.requests[1].run_id == child_run_id
        assert model.requests[2].run_id == child_run_id
        assert model.requests[3].run_id == context.run_id

    import asyncio

    asyncio.run(scenario())


def test_cancelling_waiting_parent_cancels_child_and_records_observation(tmp_path) -> None:
    async def scenario() -> None:
        profiles, parent_profile, _child_profile = _approval_profiles()
        model = _approval_model()
        tool = _SyntheticWriteTool()
        request = make_run_request(client_request_id="cancel-child-parent")
        context = make_context(
            run_id="cancel-child-parent",
            scopes=frozenset({"anime:write"}),
        )
        with SQLiteRunJournal(tmp_path / "cancel-child-parent.sqlite3") as journal:
            runtime = _approval_runtime(journal, model, profiles, tool)
            waiting = await runtime.run(request, context, profile=parent_profile)
            child_request_event = next(
                event for event in waiting.events if event.event_type == "child.run.requested"
            )
            child_run_id = child_request_event.payload["child_run_id"]
            child_state = await journal.load_run(child_run_id)
            assert child_state is not None
            approval_id = child_state.pending_approval_ref
            assert approval_id is not None

            cancelled = await runtime.cancel(
                context.run_id,
                context=context,
                profile=parent_profile,
            )
            child_cancelled = await journal.load_run(child_run_id)
            approval = await journal.load_approval(approval_id)
            events = await journal.list_events(context.run_id)

        assert cancelled is not None and cancelled.status is RunStatus.CANCELLED
        assert child_cancelled is not None and child_cancelled.status is RunStatus.CANCELLED
        assert approval is not None and approval.status is ApprovalStatus.REVOKED
        assert tool.invocations == []
        completed = next(event for event in events if event.event_type == "child.run.completed")
        assert completed.payload["status"] == RunStatus.CANCELLED.value

    import asyncio

    asyncio.run(scenario())
