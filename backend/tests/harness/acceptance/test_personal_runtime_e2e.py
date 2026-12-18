"""G2-H acceptance: one unified runtime drives the real Personal service end to end.

The test keeps the two sides honest at their real boundaries: the Personal side
is the real SQLite repository + ``PersonalMemoryService`` + coordinator/outcome
bridge, while the Core side is an ordinary offline Host with a scripted model.
No Harness package is imported by Personal code and no MCP transport is used.
"""

from __future__ import annotations

import asyncio
from dataclasses import replace
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

from tests.backend.personal_forget_support import request as forget_request
from tests.backend.personal_p5_support import (
    context as personal_context,
)
from tests.backend.personal_p5_support import (
    learning,
    make_task,
    seed,
)
from tests.backend.personal_retrieval_support import FakeAccessAuthority, FakeSourceAuthority
from tests.harness.support import make_context

from harness_adapters.fakes.memory import ScopedFakeMemory
from harness_adapters.fakes.models import (
    FakeModelB,
    ScriptedModel,
    ScriptedTurn,
    fake_model_capabilities,
)
from harness_adapters.memory.personal_client import PersonalMemoryClient
from harness_adapters.personal_memory import personal_memory_proposal_bundle
from harness_adapters.personal_task_query import (
    PersonalTaskOutcomeBridge,
    PersonalTaskQuerySubmitter,
)
from harness_application.profiles import ProfileRegistry
from harness_core.contracts.approval import ApprovalDecision
from harness_core.contracts.context import ContextProviderRequest
from harness_core.contracts.execution import ExecutionContext, RunStatus
from harness_core.contracts.models import (
    DecisionKind,
    Disposition,
    FinalAnswer,
    FinishReason,
    ModelDecision,
    ModelUsage,
    ToolProposal,
)
from harness_core.contracts.profile import Profile, ProfileContextPolicy
from harness_core.contracts.task_query import (
    TaskQueryAuthority,
    TaskQueryRecord,
    TaskQueryStatus,
    TaskRunStart,
)
from harness_host.composition import HostComposition, HostConfig, build_host
from otakuneko_backend.personal_context import personal_context_from_execution
from otakuneko_infrastructure.database import SqliteDatabase
from otakuneko_personal.contracts import (
    Evidence,
    MemoryChangeProposal,
    SourceRef,
    TrustedPersonalContext,
)
from otakuneko_personal.coordinator import AnalysisTaskCoordinator
from otakuneko_personal.errors import IdempotencyConflict
from otakuneko_personal.forget import PersonalForgetService
from otakuneko_personal.retrieval import PersonalRetrievalService, RetrievalQuery
from otakuneko_personal.service import PersonalMemoryService
from otakuneko_personal.tool import PersonalMemoryProposalToolService
from otakuneko_personal.types import BUILTIN_PERSONAL_TYPES, PersonalInformationTypeRegistry
from otakuneko_personal_infrastructure.memory_repository import MemoryRepository
from otakuneko_personal_infrastructure.repository import PersonalRepository

PROFILE_ID = "personal.analysis"
PROFILE_VERSION = "1.0"
FIXED_NOW = datetime(2026, 11, 22, 12, 0, tzinfo=UTC)
NEW_MEMORY_ID = "60000000-0000-4000-8000-0000000000b1"
LEARNING_SCOPES = frozenset(
    {"personal.learning.read", "personal.learning.write", "personal.task.read"}
)
PERSONAL_SCOPES = frozenset(
    {
        "personal.memory.read",
        "personal.memory.write",
        "personal.memory.write.user_asserted",
        "personal.memory.confirm",
        "personal.memory.forget",
        "personal.memory.search",
        "personal.types.manage",
    }
)


class FakeTaskInputReader:
    async def resolve_task_input(self, start: TaskRunStart, *, context: ExecutionContext) -> str:
        return "Analyze the frozen personal evidence range."


class _ExecutionContextAuthority:
    """Resolve the Runtime's trusted execution context into Personal identity."""

    def trusted_personal_context(self, execution_context: object) -> TrustedPersonalContext:
        assert isinstance(execution_context, ExecutionContext)
        return personal_context_from_execution(execution_context)


class ProposalRecorder:
    """Record tool proposals/receipts while delegating to the real service."""

    def __init__(self, inner: PersonalMemoryProposalToolService) -> None:
        self._inner = inner
        self.proposals: list[dict[str, Any]] = []
        self.receipts: list[dict[str, Any]] = []

    async def apply_agent_proposal(self, execution_context: object, proposal: Any) -> Any:
        self.proposals.append(dict(proposal))
        receipt = await self._inner.apply_agent_proposal(execution_context, proposal)
        self.receipts.append(dict(receipt))
        return receipt


class PersonalProposalModel(ScriptedModel):
    """Propose one Personal Memory write, then finish after the approval decision."""

    def __init__(self, *, source_ref_id: str, evidence_id: str) -> None:
        proposal = ToolProposal(
            proposal_id="proposal-personal-memory-1",
            capability_id="personal.memory.propose",
            capability_version="1.0.0",
            action_id="propose",
            arguments={
                "operation": "create",
                "memory_id": NEW_MEMORY_ID,
                "type_id": "personal_fact",
                "type_version": 1,
                "payload": {"statement": "The user prefers concise summaries."},
                "source_refs": [source_ref_id],
                "evidence_refs": [evidence_id],
                "applicability": {},
                "expected_version": 0,
            },
        )
        turns = (
            ScriptedTurn(
                decision=ModelDecision(kind=DecisionKind.INVOKE, proposals=(proposal,)),
                finish_reason=FinishReason.TOOL_PROPOSALS,
            ),
            ScriptedTurn(
                decision=ModelDecision(
                    kind=DecisionKind.FINAL,
                    final=FinalAnswer(
                        disposition=Disposition.ANSWERED,
                        content="Personal memory proposal completed after approval.",
                    ),
                ),
                finish_reason=FinishReason.STOP,
                usage=ModelUsage(input_tokens=96, output_tokens=12),
                latency_ms=8,
            ),
        )
        super().__init__(
            provider_id="fake-personal",
            model_id="scripted-personal",
            turns=turns,
            capabilities=fake_model_capabilities(),
        )


class _QueueReturning:
    def __init__(self, record: TaskQueryRecord) -> None:
        self._record = record

    async def get_by_id(self, query_id: str) -> TaskQueryRecord | None:
        return self._record if query_id == self._record.receipt.query_id else None


class _JournalWithoutRunResult:
    async def load_run_result(self, run_id: str) -> None:
        return None


def _registry() -> ProfileRegistry:
    registry = ProfileRegistry()
    registry.register(
        Profile(
            profile_id=PROFILE_ID,
            version=PROFILE_VERSION,
            input_schema={"type": "string"},
            output_schema={"type": "string"},
            system_instruction="Analyze the frozen personal evidence range offline.",
            context_policy=ProfileContextPolicy(
                source_allowlist=frozenset({"memory"}),
                include_session_history=False,
            ),
            required_capabilities=frozenset(),
            capability_allowlist=frozenset({"personal.memory.propose"}),
        )
    )
    return registry


async def _task_context(
    authority: TaskQueryAuthority,
    start: TaskRunStart,
    run_id: str,
) -> ExecutionContext:
    return make_context(
        principal_id=authority.principal_id,
        tenant_id=authority.tenant_id,
        run_id=run_id,
        run_kind="task",
        session_id=None,
        task_query_id=start.query_id,
        authorization_subject_ref=authority.authorization_subject_ref,
        delegation_ref=authority.delegation_ref,
        deadline=start.deadline,
        profile_id=start.profile_id,
        profile_version=start.profile_version,
        scopes=PERSONAL_SCOPES | frozenset({"session:read"}),
        capability_allowlist=frozenset({"personal.memory.propose"}),
    )


def _trusted() -> TrustedPersonalContext:
    # The fixture context is a delegated/owner pair; bind the actor to the
    # subject so direct service reads satisfy require_consistent_context.
    base = personal_context(scopes=PERSONAL_SCOPES | LEARNING_SCOPES)
    return replace(base, actor_ref=base.subject_ref)


def _personal_store(tmp_path: Path) -> tuple[SqliteDatabase, SourceRef, tuple[Evidence, ...]]:
    database = SqliteDatabase(tmp_path / "personal.sqlite3")
    source, evidence = seed(database)
    return database, source, evidence


def _memory_service(database: SqliteDatabase, source: SourceRef) -> PersonalMemoryService:
    repository = PersonalRepository(database)
    service = PersonalMemoryService(
        repository,
        PersonalInformationTypeRegistry(BUILTIN_PERSONAL_TYPES),
        source_authority=FakeSourceAuthority((source,)),
    )
    return service


def _host(
    tmp_path: Path,
    model: ScriptedModel,
    tool_service: ProposalRecorder,
) -> HostComposition:
    return build_host(
        HostConfig(data_dir=tmp_path / "host", control_token="h" * 40),
        model=model,
        profile_registry=_registry(),
        task_input_reader=FakeTaskInputReader(),
        task_context_factory=_task_context,
        tool_bundles=(personal_memory_proposal_bundle(tool_service),),
    )


def _bridge(host: HostComposition, repository: Any, outcomes: Any) -> PersonalTaskOutcomeBridge:
    return PersonalTaskOutcomeBridge(
        queue=host.journal,
        journal=host.journal,
        outcomes=outcomes,
        learning=repository,
        receipts=lambda task, receipt, result: ("receipt-personal-e2e",),
        analyzed_evidence=lambda task, receipt, result: task.exact_evidence_refs,
        clock=lambda: FIXED_NOW,
    )


async def _wait_query_status(
    host: HostComposition, query_id: str, expected: frozenset[TaskQueryStatus]
) -> TaskQueryRecord:
    loop = asyncio.get_running_loop()
    deadline = loop.time() + 10.0
    while True:
        record = await host.journal.get_by_id(query_id)
        if record is not None and record.receipt.status in expected:
            return record
        if loop.time() >= deadline:
            raise AssertionError(
                f"Task Query {query_id} did not reach {sorted(item.value for item in expected)}"
            )
        await asyncio.sleep(0.01)


async def _wait_task_settled(host: HostComposition, run_id: str) -> None:
    """Wait until the Run's background task stops before approving.

    A streamed approval request becomes durable while the Loop is still
    finishing the model call, so resolving it earlier can race the Run's own
    final commit. The runtime's task registry makes the settle point visible.
    """
    loop = asyncio.get_running_loop()
    deadline = loop.time() + 10.0
    while True:
        background = host.sessions._tasks.get(run_id)  # noqa: SLF001
        if background is None or background.done():
            return
        if loop.time() >= deadline:
            raise AssertionError(f"Run {run_id} did not settle after its approval request")
        await asyncio.sleep(0.01)


def test_personal_memory_proposal_runs_through_task_run_approval(tmp_path: Path) -> None:
    database, source, evidence = _personal_store(tmp_path)
    repository, _settings, planner, outcomes = learning(database)
    personal_repository = PersonalRepository(database)
    trusted = _trusted()
    memory_service = _memory_service(database, source)
    memory_service.register_builtin_types(trusted)
    recorder = ProposalRecorder(
        PersonalMemoryProposalToolService(memory_service, _ExecutionContextAuthority())
    )
    host = _host(
        tmp_path,
        PersonalProposalModel(
            source_ref_id=source.source_ref_id, evidence_id=evidence[0].evidence_id
        ),
        recorder,
    )
    task = make_task(planner, trusted, source, evidence)

    async def scenario() -> tuple[TaskQueryRecord, Any, Any, str]:
        try:
            admission = host.task_query_admission
            assert admission is not None
            coordinator = AnalysisTaskCoordinator(repository, PersonalTaskQuerySubmitter(admission))
            updated = await coordinator.dispatch(trusted, task.task_id)
            assert updated.status == "waiting_run"
            query_id = updated.linked_query_id
            assert query_id is not None
            replay = await coordinator.dispatch(trusted, task.task_id)
            assert replay.linked_query_id == query_id
            await host.startup()
            await host.dispatch_once()
            bound = await _wait_query_status(host, query_id, frozenset({TaskQueryStatus.RUN_BOUND}))
            run_id = bound.receipt.run_id
            assert run_id is not None
            waiting_state = None
            loop = asyncio.get_running_loop()
            deadline = loop.time() + 10.0
            while loop.time() < deadline:
                state = await host.journal.load_run(run_id)
                if state is not None and state.status is RunStatus.WAITING_APPROVAL:
                    waiting_state = state
                    break
                await asyncio.sleep(0.01)
            assert waiting_state is not None
            await _wait_task_settled(host, run_id)
            waiting_state = await host.journal.load_run(run_id)
            assert waiting_state is not None
            assert waiting_state.status is RunStatus.WAITING_APPROVAL
            approval_id = waiting_state.pending_approval_ref
            assert approval_id is not None
            await host.sessions.approve_task_run(
                run_id,
                approval_id=approval_id,
                command_id="g2h-approve-1",
                expected_state_version=waiting_state.state_version,
                decision=ApprovalDecision.APPROVE,
            )
            record = await _wait_query_status(host, query_id, frozenset({TaskQueryStatus.CLOSED}))
            final = await _bridge(host, repository, outcomes).reconcile(trusted, task.task_id)
            progress = repository.list_progress(
                trusted.tenant_id, trusted.subject_ref, task.task_id
            )
            return record, final, progress, run_id
        finally:
            await host.aclose()

    record, final, progress, run_id = asyncio.run(scenario())
    assert record.receipt.status is TaskQueryStatus.CLOSED
    assert record.receipt.result_ref == f"run-result:{run_id}"
    assert final.status == "succeeded"
    assert len(final.receipt_refs) == 1
    assert len(progress) == len(final.exact_evidence_refs) >= 1

    memory = personal_repository.get_memory(trusted.tenant_id, trusted.subject_ref, NEW_MEMORY_ID)
    assert memory is not None
    assert memory.version == 1
    assert memory.evidence_refs == (evidence[0].evidence_id,)
    assert len(recorder.proposals) == 1
    assert recorder.proposals[0]["operation"] == "create"
    receipt = recorder.receipts[0]
    assert receipt["memory_id"] == NEW_MEMORY_ID
    assert receipt["memory_version"] == 1
    assert receipt["receipt_id"]
    assert receipt["effect_id"]
    assert receipt["evidence_refs"] == [evidence[0].evidence_id]
    stored = personal_repository.get_memory_operation_receipt(
        trusted, recorder.proposals[0]["operation_key"]
    )
    assert stored is not None
    assert stored.receipt_id == receipt["receipt_id"]
    assert stored.submission_status == "committed"


def test_duplicate_dispatch_is_idempotent_and_restart_does_not_duplicate_outcome(
    tmp_path: Path,
) -> None:
    database, source, evidence = _personal_store(tmp_path)
    repository, _settings, planner, outcomes = learning(database)
    trusted = _trusted()
    task = make_task(planner, trusted, source, evidence)

    first_host = _host(
        tmp_path,
        FakeModelB(),
        ProposalRecorder(
            PersonalMemoryProposalToolService(
                _memory_service(database, source), _ExecutionContextAuthority()
            )
        ),
    )

    async def scenario() -> tuple[str, Any, int]:
        try:
            admission = first_host.task_query_admission
            assert admission is not None
            coordinator = AnalysisTaskCoordinator(repository, PersonalTaskQuerySubmitter(admission))
            updated = await coordinator.dispatch(trusted, task.task_id)
            query_id = updated.linked_query_id
            assert query_id is not None
            replay = await coordinator.dispatch(trusted, task.task_id)
            assert replay.linked_query_id == query_id
            await first_host.startup()
            await first_host.dispatch_once()
            record = await _wait_query_status(
                first_host, query_id, frozenset({TaskQueryStatus.CLOSED})
            )
            final = await _bridge(first_host, repository, outcomes).reconcile(trusted, task.task_id)
            assert final.status == "succeeded"
            progress = repository.list_progress(
                trusted.tenant_id, trusted.subject_ref, task.task_id
            )
            return query_id, record, len(progress)
        finally:
            await first_host.aclose()

    query_id, record, progress_count = asyncio.run(scenario())
    assert record.receipt.status is TaskQueryStatus.CLOSED

    restarted_host = _host(
        tmp_path,
        FakeModelB(),
        ProposalRecorder(
            PersonalMemoryProposalToolService(
                _memory_service(database, source), _ExecutionContextAuthority()
            )
        ),
    )

    async def restart_scenario() -> tuple[Any, int]:
        try:
            assert await restarted_host.journal.get_by_id(query_id) is not None
            replayed = await _bridge(restarted_host, repository, outcomes).reconcile(
                trusted, task.task_id
            )
            return replayed, len(
                repository.list_progress(trusted.tenant_id, trusted.subject_ref, task.task_id)
            )
        finally:
            await restarted_host.aclose()

    replayed, restarted_progress = asyncio.run(restart_scenario())
    assert replayed.status == "succeeded"
    assert restarted_progress == progress_count
    current = repository.get_task(trusted.tenant_id, trusted.subject_ref, task.task_id)
    assert current is not None
    assert current.linked_query_id == query_id


def test_closed_query_without_run_result_stays_unknown_and_fails_closed(
    tmp_path: Path,
) -> None:
    database, source, evidence = _personal_store(tmp_path)
    repository, _settings, planner, outcomes = learning(database)
    trusted = _trusted()
    task = make_task(planner, trusted, source, evidence)
    host = _host(
        tmp_path,
        FakeModelB(),
        ProposalRecorder(
            PersonalMemoryProposalToolService(
                _memory_service(database, source), _ExecutionContextAuthority()
            )
        ),
    )

    async def scenario() -> tuple[Any, Any, int, Any, Any, Any]:
        try:
            admission = host.task_query_admission
            assert admission is not None
            coordinator = AnalysisTaskCoordinator(repository, PersonalTaskQuerySubmitter(admission))
            updated = await coordinator.dispatch(trusted, task.task_id)
            query_id = updated.linked_query_id
            assert query_id is not None
            await host.startup()
            await host.dispatch_once()
            record = await _wait_query_status(host, query_id, frozenset({TaskQueryStatus.CLOSED}))
            run_id = record.receipt.run_id
            assert run_id is not None
            unknown_bridge = PersonalTaskOutcomeBridge(
                queue=_QueueReturning(record),
                journal=_JournalWithoutRunResult(),
                outcomes=outcomes,
                learning=repository,
                clock=lambda: FIXED_NOW,
            )
            unknown = await unknown_bridge.reconcile(trusted, task.task_id)
            unknown_progress = len(
                repository.list_progress(trusted.tenant_id, trusted.subject_ref, task.task_id)
            )
            replay = await unknown_bridge.reconcile(trusted, task.task_id)
            replay_progress = len(
                repository.list_progress(trusted.tenant_id, trusted.subject_ref, task.task_id)
            )
            persisted = repository.get_outcome(trusted.tenant_id, trusted.subject_ref, run_id)
            conflict: Exception | None = None
            try:
                await _bridge(host, repository, outcomes).reconcile(trusted, task.task_id)
            except IdempotencyConflict as error:
                conflict = error
            late_progress = len(
                repository.list_progress(trusted.tenant_id, trusted.subject_ref, task.task_id)
            )
            current = repository.get_task(trusted.tenant_id, trusted.subject_ref, task.task_id)
            return (
                unknown,
                replay,
                unknown_progress,
                persisted,
                conflict,
                (replay_progress, late_progress, current),
            )
        finally:
            await host.aclose()

    unknown, replay, unknown_progress, persisted, conflict, tail = asyncio.run(scenario())
    replay_progress, late_progress, current = tail
    assert unknown.status == "waiting_run"
    assert replay.status == "waiting_run"
    assert unknown_progress == 0
    assert replay_progress == 0
    assert persisted is not None
    assert persisted.status == "unknown"
    # A later terminal result cannot silently overwrite the recorded unknown
    # outcome for the same run: the failure is fail-closed, not a lost write.
    assert isinstance(conflict, IdempotencyConflict)
    assert late_progress == 0
    assert current is not None
    assert current.status == "waiting_run"


def test_forgotten_source_fails_closed_for_retrieval_and_proposals(tmp_path: Path) -> None:
    database, source, evidence = _personal_store(tmp_path)
    repository = PersonalRepository(database)
    trusted = _trusted()
    memory_service = _memory_service(database, source)
    memory_service.register_builtin_types(trusted)
    memory_service.apply(
        trusted,
        MemoryChangeProposal(
            schema_version="1.0",
            operation="create",
            memory_id=NEW_MEMORY_ID,
            type_id="personal_fact",
            type_version=1,
            payload={"statement": "The user prefers concise summaries."},
            source_refs=(source.source_ref_id,),
            evidence_refs=(evidence[0].evidence_id,),
            applicability={},
            expected_version=0,
            operation_key="g2h-forget-seed",
        ),
    )
    retrieval = PersonalRetrievalService(
        MemoryRepository(database),
        MemoryRepository(database),
        access_authority=FakeAccessAuthority(),
        source_authority=FakeSourceAuthority((source,)),
    )
    before = asyncio.run(retrieval.search(trusted, RetrievalQuery(keywords=("concise",), limit=10)))
    assert before.fragments

    PersonalForgetService(repository).forget(
        trusted,
        forget_request("source", source.source_ref_id, operation_key="g2h-forget-source"),
    )

    after = asyncio.run(retrieval.search(trusted, RetrievalQuery(keywords=("concise",), limit=10)))
    assert after.fragments == ()
    assert repository.get_memory(trusted.tenant_id, trusted.subject_ref, NEW_MEMORY_ID) is None
    assert (
        repository.get_memory(
            trusted.tenant_id, trusted.subject_ref, NEW_MEMORY_ID, include_forgotten=True
        )
        is not None
    )

    client = PersonalMemoryClient(retrieval, context_factory=lambda _ctx: trusted)
    provided = asyncio.run(
        client.provide(
            ContextProviderRequest(
                run_id="run-forget",
                model_call_id="call-forget",
                run_kind="task",
                model_context_limit=4096,
                reserved_output_tokens=256,
                context_policy_version="1",
                source_allowlist=frozenset({"memory"}),
                memory_query_hint="concise",
            ),
            make_context(
                principal_id=trusted.subject_ref,
                tenant_id=trusted.tenant_id,
                run_id="run-forget",
                scopes=PERSONAL_SCOPES,
            ),
        )
    )
    assert provided.fragments == ()

    tool_service = PersonalMemoryProposalToolService(memory_service, _ExecutionContextAuthority())
    execution_context = make_context(
        principal_id=trusted.subject_ref,
        tenant_id=trusted.tenant_id,
        run_id="run-forget-proposal",
        scopes=PERSONAL_SCOPES,
        capability_allowlist=frozenset({"personal.memory.propose"}),
    )
    try:
        asyncio.run(
            tool_service.apply_agent_proposal(
                execution_context,
                {
                    "operation": "create",
                    "memory_id": "60000000-0000-4000-8000-0000000000b2",
                    "type_id": "personal_fact",
                    "type_version": 1,
                    "payload": {"statement": "stale fact"},
                    "source_refs": [source.source_ref_id],
                    "evidence_refs": [evidence[0].evidence_id],
                    "applicability": {},
                    "expected_version": 0,
                    "validity": {},
                    "operation_key": "g2h-forget-rejected",
                },
            )
        )
    except ValueError as error:
        assert "rejected" in str(error) or "denied" in str(error)
    else:  # pragma: no cover - the proposal must be rejected after source revocation
        raise AssertionError("proposal over a forgotten source must fail closed")


def test_host_without_personal_service_keeps_fake_noop_defaults(tmp_path: Path) -> None:
    host = build_host(
        HostConfig(data_dir=tmp_path, control_token="n" * 40),
        model=FakeModelB(),
        task_input_reader=FakeTaskInputReader(),
    )
    assert isinstance(host.runtime._memory_reader, ScopedFakeMemory)  # noqa: SLF001
    assert not host.runtime._has_context_contributors()  # noqa: SLF001
    assert host.task_query_admission is None
    assert host.task_dispatcher is None
    asyncio.run(host.aclose())
