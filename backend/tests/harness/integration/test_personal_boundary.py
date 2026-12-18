"""Core-P6b boundary: Personal read adapters and analysis Task Query bridge.

These tests deliberately keep the two sides at arm's length: Personal domain
objects are created through the real Personal repositories, while the Core side
runs an ordinary offline Host.  Only the adapters in ``harness_adapters`` know
both contract families, which is what the Core dependency gate enforces.
"""

from __future__ import annotations

import asyncio
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

from tests.backend.personal_p5_support import (
    context as personal_context,
)
from tests.backend.personal_p5_support import (
    learning,
    make_task,
    seed,
)
from tests.backend.personal_retrieval_support import _context, _service
from tests.harness.support import make_context

from harness_adapters.fakes.memory import ScopedFakeMemory
from harness_adapters.fakes.models import FakeModelA
from harness_adapters.memory.personal_client import PersonalMemoryClient
from harness_adapters.personal_task_query import (
    DEFAULT_TASK_RUN_BUDGET,
    PersonalTaskOutcomeBridge,
    PersonalTaskQuerySubmitter,
    run_budget,
)
from harness_application.profiles import ProfileRegistry
from harness_core.contracts.context import (
    ContextProviderRequest,
    SourceKind,
    TrustLabel,
)
from harness_core.contracts.execution import ExecutionContext
from harness_core.contracts.memory import MemoryQuery
from harness_core.contracts.profile import Profile, ProfileContextPolicy
from harness_core.contracts.task_query import (
    TaskQueryAuthority,
    TaskQueryRecord,
    TaskQueryStatus,
    TaskRunStart,
)
from harness_host.composition import HostComposition, HostConfig, build_host
from otakuneko_infrastructure.database import SqliteDatabase
from otakuneko_personal.contracts import Evidence, MemoryRecord, SourceRef
from otakuneko_personal.coordinator import AnalysisTaskCoordinator

PROFILE_ID = "personal.analysis"
PROFILE_VERSION = "1.0"
FIXED_NOW = datetime(2026, 11, 22, 12, 0, tzinfo=UTC)


class FakeTaskInputReader:
    async def resolve_task_input(self, start: TaskRunStart, *, context: ExecutionContext) -> str:
        return "Analyze the frozen personal evidence range."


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
            required_capabilities=frozenset({"anime"}),
            capability_allowlist=frozenset({"anime"}),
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
    )


async def _revoked_task_context(
    authority: TaskQueryAuthority,
    start: TaskRunStart,
    run_id: str,
) -> ExecutionContext | None:
    return None


def _host(tmp_path: Path, *, revoked: bool = False) -> HostComposition:
    return build_host(
        HostConfig(data_dir=tmp_path, control_token="p" * 40),
        model=FakeModelA(),
        profile_registry=_registry(),
        task_input_reader=FakeTaskInputReader(),
        task_context_factory=_task_context if not revoked else _revoked_task_context,
    )


async def _wait_for_status(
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


def _personal_store(tmp_path: Path) -> tuple[SqliteDatabase, SourceRef, tuple[Evidence, ...]]:
    database = SqliteDatabase(tmp_path / "personal.sqlite3")
    source, evidence = seed(database)
    return database, source, evidence


def test_personal_task_query_submits_and_closes_through_core_runtime(
    tmp_path: Path,
) -> None:
    host_dir = tmp_path / "host"
    database, source, evidence = _personal_store(tmp_path)
    repository, _settings, planner, outcomes = learning(database)
    trusted = personal_context()

    async def scenario() -> tuple[TaskQueryRecord, Any, Any]:
        try:
            admission = host.task_query_admission
            assert admission is not None
            task = make_task(planner, trusted, source, evidence)
            coordinator = AnalysisTaskCoordinator(repository, PersonalTaskQuerySubmitter(admission))
            updated = await coordinator.dispatch(trusted, task.task_id)
            assert updated.status == "waiting_run"
            assert updated.linked_query_id is not None
            await host.startup()
            record = await _wait_for_status(
                host, updated.linked_query_id, frozenset({TaskQueryStatus.CLOSED})
            )
            bridge = PersonalTaskOutcomeBridge(
                queue=host.journal,
                journal=host.journal,
                outcomes=outcomes,
                learning=repository,
                receipts=lambda task, receipt, result: ("receipt-personal-1",),
                analyzed_evidence=lambda task, receipt, result: task.exact_evidence_refs,
                clock=lambda: FIXED_NOW,
            )
            first = await bridge.reconcile(trusted, task.task_id)
            replay = await bridge.reconcile(trusted, task.task_id)
            progress = repository.list_progress(
                trusted.tenant_id, trusted.subject_ref, task.task_id
            )
            return record, first, (replay, progress)
        finally:
            await host.aclose()

    host = _host(host_dir)
    record, first, extra = asyncio.run(scenario())
    replay, progress = extra

    assert record.authority.producer_id == "otakuneko.personal"
    assert record.authority.tenant_id == trusted.tenant_id
    assert record.authority.authorization_subject_ref == trusted.subject_ref
    assert record.request.profile_id == PROFILE_ID
    assert record.receipt.run_id is not None
    assert record.receipt.result_ref == f"run-result:{record.receipt.run_id}"
    assert first.status == "succeeded"
    assert first.linked_query_id == record.receipt.query_id
    assert len(first.receipt_refs) == 1
    assert replay.status == "succeeded"
    assert len(progress) == len(first.exact_evidence_refs)


def test_revoked_authorization_keeps_personal_task_terminal_without_a_run(
    tmp_path: Path,
) -> None:
    database, source, evidence = _personal_store(tmp_path)
    repository, _settings, planner, outcomes = learning(database)
    trusted = personal_context()
    host = _host(tmp_path / "host", revoked=True)

    async def scenario() -> tuple[TaskQueryRecord, Any]:
        try:
            admission = host.task_query_admission
            assert admission is not None
            task = make_task(planner, trusted, source, evidence)
            coordinator = AnalysisTaskCoordinator(repository, PersonalTaskQuerySubmitter(admission))
            updated = await coordinator.dispatch(trusted, task.task_id)
            assert updated.linked_query_id is not None
            await host.startup()
            record = await _wait_for_status(
                host, updated.linked_query_id, frozenset({TaskQueryStatus.REJECTED})
            )
            bridge = PersonalTaskOutcomeBridge(
                queue=host.journal,
                journal=host.journal,
                outcomes=outcomes,
                learning=repository,
            )
            final = await bridge.reconcile(trusted, task.task_id)
            return record, final
        finally:
            await host.aclose()

    record, final = asyncio.run(scenario())

    assert record.receipt.run_id is None
    assert record.receipt.result_ref is None
    assert final.status == "failed"
    assert final.result_ref is None


def test_personal_memory_client_maps_real_retrieval_to_untrusted_fragments() -> None:
    memory = MemoryRecord(
        **{
            "schema_version": "1.0",
            "memory_id": "60000000-0000-4000-8000-000000000001",
            "tenant_id": "11000000-0000-4000-8000-000000000001",
            "subject_ref": "10000000-0000-4000-8000-000000000001",
            "type_id": "personal_fact",
            "type_version": 1,
            "payload": {"statement": "Prefers concise summaries."},
            "applicability": {},
            "source_refs": ["30000000-0000-4000-8000-000000000001"],
            "evidence_refs": ["50000000-0000-4000-8000-000000000001"],
            "verification_state": "unverified",
            "status": "active",
            "version": 1,
            "created_at": "2026-11-01T00:00:03Z",
            "updated_at": "2026-11-01T00:00:03Z",
            "audit_ref": "40000000-0000-4000-8000-000000000004",
        }
    )
    retrieval = _service(records=(memory,))[0]
    client = PersonalMemoryClient(retrieval, context_factory=lambda _ctx: _context())

    query = asyncio.run(
        client.query(
            MemoryQuery(keywords=("concise",), limit=5, token_budget=1000),
            make_context(),
        )
    )
    assert [record.memory_id for record in query.records] == [memory.memory_id]
    assert "concise" in query.records[0].content
    assert query.records[0].source_kind is not None

    provided = asyncio.run(
        client.provide(
            ContextProviderRequest(
                run_id="run-1",
                model_call_id="call-1",
                run_kind="conversation",
                model_context_limit=4096,
                reserved_output_tokens=256,
                context_policy_version="1",
                source_allowlist=frozenset({"memory"}),
                memory_query_hint="concise",
            ),
            make_context(),
        )
    )
    assert provided.fragments
    assert all(fragment.trust is TrustLabel.UNTRUSTED_DATA for fragment in provided.fragments)
    assert all(fragment.source.kind is SourceKind.MEMORY for fragment in provided.fragments)

    not_allowed = asyncio.run(
        client.provide(
            ContextProviderRequest(
                run_id="run-1",
                model_call_id="call-1",
                run_kind="conversation",
                model_context_limit=4096,
                reserved_output_tokens=256,
                context_policy_version="1",
            ),
            make_context(),
        )
    )
    assert not_allowed.fragments == ()


def test_host_without_personal_service_keeps_fake_noop_defaults(tmp_path: Path) -> None:
    host = build_host(
        HostConfig(data_dir=tmp_path, control_token="n" * 40),
        model=FakeModelA(),
        task_input_reader=FakeTaskInputReader(),
    )
    assert isinstance(host.runtime._memory_reader, ScopedFakeMemory)  # noqa: SLF001
    assert not host.runtime._has_context_contributors()  # noqa: SLF001
    assert host.task_query_admission is None
    assert host.task_dispatcher is None

    async def close() -> None:
        await host.aclose()

    asyncio.run(close())


def test_task_query_budget_mapping_only_accepts_core_fields() -> None:
    assert run_budget(None) == DEFAULT_TASK_RUN_BUDGET
    mapped = run_budget(
        {
            "max_evidence_items_per_run": 20,
            "max_model_calls": 3,
            "max_steps": 5,
            "unknown_field": 99,
        }
    )
    assert mapped.max_model_calls == 3
    assert mapped.max_steps == 5
    assert mapped.max_tool_calls == DEFAULT_TASK_RUN_BUDGET.max_tool_calls
    assert not hasattr(mapped, "unknown_field")
