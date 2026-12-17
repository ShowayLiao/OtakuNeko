from __future__ import annotations

import asyncio
import json
from dataclasses import replace
from pathlib import Path
from typing import Any

from tests.harness.batch02_support import make_run_request, make_runtime
from tests.harness.support import make_budget, make_invocation

from harness_adapters.fakes.models import ScriptedModel, ScriptedTurn, fake_model_capabilities
from harness_adapters.personal_memory import (
    PERSONAL_MEMORY_PROPOSE_CAPABILITY_ID,
    PersonalMemoryProposalAdapter,
    personal_memory_proposal_definition,
)
from harness_core.contracts.approval import ApprovalDecision, SubmitApprovalCommand
from harness_core.contracts.execution import ExecutionContext, RunStatus
from harness_core.contracts.models import (
    DecisionKind,
    Disposition,
    FinalAnswer,
    FinishReason,
    ModelDecision,
    ToolProposal,
)
from harness_core.contracts.reconciliation import ReconciliationOutcome
from harness_core.contracts.session import CommandActor
from harness_core.contracts.tools import (
    ToolErrorCategory,
    ToolInvocation,
    ToolResult,
    ToolStatus,
)
from otakuneko_infrastructure.database import SqliteDatabase
from otakuneko_personal.contracts import Evidence, SourceRef, TrustedPersonalContext
from otakuneko_personal.errors import PersonalAccessDenied
from otakuneko_personal.service import PersonalMemoryService
from otakuneko_personal.tool import PersonalMemoryProposalToolService
from otakuneko_personal.types import BUILTIN_PERSONAL_TYPES, PersonalInformationTypeRegistry
from otakuneko_personal_infrastructure.repository import PersonalRepository

FIXTURE_PATH = Path(__file__).parents[1] / "fixtures" / "personal_memory_p1_v1.json"


class _SourceAuthority:
    def __init__(self, source: SourceRef) -> None:
        self._version = source.source_version

    def current_source_version(
        self, context: TrustedPersonalContext, source: SourceRef
    ) -> str | None:
        del context
        return self._version if source.source_version == self._version else None


class _PersonalContextAuthority:
    def __init__(self, trusted: TrustedPersonalContext) -> None:
        self._trusted = trusted

    def trusted_personal_context(self, execution_context: object) -> TrustedPersonalContext:
        if not isinstance(execution_context, ExecutionContext):
            raise PermissionError("trusted execution context required")
        if (
            execution_context.tenant_id != self._trusted.tenant_id
            or execution_context.authorization_subject_ref != self._trusted.subject_ref
            or execution_context.principal_id != self._trusted.actor_ref
        ):
            raise PermissionError("execution identity does not match the Personal subject")
        return self._trusted


class _DeniedPersonalContextAuthority:
    def trusted_personal_context(self, execution_context: object) -> TrustedPersonalContext:
        del execution_context
        raise PersonalAccessDenied("current Personal authorization was revoked")


class _CapturingAdapter:
    def __init__(self, adapter: PersonalMemoryProposalAdapter) -> None:
        self.adapter = adapter
        self.invocation: ToolInvocation | None = None

    async def invoke(self, invocation: ToolInvocation, context: ExecutionContext) -> ToolResult:
        self.invocation = invocation
        return await self.adapter.invoke(invocation, context)


def test_harness_memory_proposal_requires_approval_then_reaches_service(
    tmp_path: Path,
) -> None:
    async def scenario() -> None:
        fixture: dict[str, Any] = json.loads(FIXTURE_PATH.read_text(encoding="utf-8"))
        personal_context = TrustedPersonalContext(
            **{
                **fixture["context"],
                "actor_ref": fixture["context"]["subject_ref"],
                "scopes": frozenset(fixture["context"]["scopes"]),
            }
        )
        source = SourceRef(**fixture["source"])
        repository = PersonalRepository(SqliteDatabase(tmp_path / "personal-tool.sqlite3"))
        repository.migrate()
        repository.add_source(source)
        repository.add_evidence(Evidence(**fixture["evidence"]))
        service = PersonalMemoryService(
            repository,
            PersonalInformationTypeRegistry(BUILTIN_PERSONAL_TYPES),
            source_authority=_SourceAuthority(source),
        )
        service.register_builtin_types(personal_context)
        personal_tool_service = PersonalMemoryProposalToolService(
            service,
            _PersonalContextAuthority(personal_context),
        )
        adapter = PersonalMemoryProposalAdapter(personal_tool_service)
        tool = _CapturingAdapter(adapter)

        execution_context = ExecutionContext(
            principal_id=personal_context.actor_ref,
            principal_kind="user",
            authorization_subject_ref=personal_context.subject_ref,
            delegation_ref=personal_context.delegation_ref,
            tenant_id=personal_context.tenant_id,
            roles=frozenset({"user"}),
            scopes=frozenset({"personal.memory.write"}),
            run_id="run-personal-memory",
            trace_id="trace-personal-memory",
            session_id="session-personal-memory",
            capability_allowlist=frozenset({PERSONAL_MEMORY_PROPOSE_CAPABILITY_ID}),
            policy_version="policy-personal-memory",
        )
        memory = fixture["memory"]
        proposal = ToolProposal(
            proposal_id="personal-memory-proposal",
            capability_id=PERSONAL_MEMORY_PROPOSE_CAPABILITY_ID,
            capability_version="1.0.0",
            action_id="propose",
            arguments={
                "operation": "create",
                "memory_id": memory["memory_id"],
                "type_id": memory["type_id"],
                "type_version": memory["type_version"],
                "payload": memory["payload"],
                "source_refs": memory["source_refs"],
                "evidence_refs": memory["evidence_refs"],
                "applicability": memory["applicability"],
                "expected_version": 0,
            },
        )
        model = ScriptedModel(
            provider_id="personal-memory-fake",
            model_id="personal-memory-script",
            turns=(
                ScriptedTurn(
                    decision=ModelDecision(kind=DecisionKind.INVOKE, proposals=(proposal,)),
                    finish_reason=FinishReason.TOOL_PROPOSALS,
                ),
                ScriptedTurn(
                    decision=ModelDecision(
                        kind=DecisionKind.FINAL,
                        final=FinalAnswer(
                            disposition=Disposition.ANSWERED,
                            content="Personal memory proposal saved.",
                        ),
                    ),
                    finish_reason=FinishReason.STOP,
                ),
            ),
            capabilities=fake_model_capabilities(),
        )
        runtime = make_runtime(
            model=model,
            definitions=(personal_memory_proposal_definition(),),
            tool=tool,
            budget=make_budget(max_input_tokens=16_384),
            context_limit=16_384,
        )
        request = make_run_request(
            session_id=execution_context.session_id,
            client_request_id="personal-memory-write-request",
        )

        waiting = await runtime.runtime.run(request, execution_context)
        assert waiting.state.status is RunStatus.WAITING_APPROVAL
        assert waiting.state.pending_approval_ref is not None
        assert (
            repository.get_memory(
                personal_context.tenant_id, personal_context.subject_ref, memory["memory_id"]
            )
            is None
        )
        approval = SubmitApprovalCommand(
            command_id="approve-personal-memory-proposal",
            expected_state_version=waiting.state.state_version,
            actor=CommandActor(
                principal_id=execution_context.principal_id,
                principal_kind=execution_context.principal_kind,
                authorization_subject_ref=execution_context.authorization_subject_ref,
                delegation_ref=execution_context.delegation_ref,
                tenant_id=execution_context.tenant_id,
                session_id=execution_context.session_id,
            ),
            run_id=execution_context.run_id,
            approval_id=waiting.state.pending_approval_ref,
            decision=ApprovalDecision.APPROVE,
        )
        await runtime.runtime.submit_approval(approval)
        outcome = await runtime.runtime.resume(request, execution_context)
        invocation = tool.invocation

        assert outcome.state.status is RunStatus.SUCCEEDED, (
            f"terminal_error={outcome.state.terminal_error!r}; "
            f"budget={outcome.state.budget_snapshot!r}; "
            f"result={outcome.result!r}; observations={outcome.observations!r}"
        )
        assert invocation is not None and invocation.approval_ref is not None
        definition = personal_memory_proposal_definition()
        assert definition.approval_policy_ref == "personal-memory-proposal-v1"
        assert set(definition.input_schema["properties"]) == {
            "operation",
            "memory_id",
            "type_id",
            "type_version",
            "payload",
            "source_refs",
            "evidence_refs",
            "applicability",
            "expected_version",
            "validity",
        }
        assert "operation_key" not in definition.input_schema["properties"]
        assert "assertion_origin" not in definition.input_schema["properties"]
        record = repository.get_memory(
            personal_context.tenant_id, personal_context.subject_ref, memory["memory_id"]
        )
        assert record is not None and record.assertion_origin == "model_inference"
        receipt = repository.get_memory_operation_receipt(
            personal_context, invocation.idempotency_key
        )
        assert receipt is not None
        assert receipt.operation_key == invocation.idempotency_key
        reconciled = await adapter.query_outcome(invocation, execution_context)
        assert reconciled.outcome is ReconciliationOutcome.CONFIRMED_SUCCEEDED
        assert reconciled.output is not None
        assert reconciled.output["receipt_id"] == receipt.receipt_id

        denied_context = replace(execution_context, scopes=frozenset())
        denied_by_harness = await adapter.invoke(invocation, denied_context)
        assert denied_by_harness.status is ToolStatus.FAILED
        assert denied_by_harness.error_category is ToolErrorCategory.AUTHORIZATION

        revoked_adapter = PersonalMemoryProposalAdapter(
            PersonalMemoryProposalToolService(service, _DeniedPersonalContextAuthority())
        )
        denied_by_personal = await revoked_adapter.invoke(invocation, execution_context)
        assert denied_by_personal.status is ToolStatus.FAILED
        assert denied_by_personal.error_category is ToolErrorCategory.AUTHORIZATION

    asyncio.run(scenario())


def _personal_tool_fixture(
    tmp_path: Path,
    *,
    type_versions: dict[str, int] | None = None,
) -> tuple[
    PersonalRepository,
    PersonalMemoryProposalAdapter,
    ExecutionContext,
    TrustedPersonalContext,
    dict[str, Any],
]:
    """Build the proposal adapter over an isolated database and its fixture identity."""

    fixture: dict[str, Any] = json.loads(FIXTURE_PATH.read_text(encoding="utf-8"))
    personal_context = TrustedPersonalContext(
        **{
            **fixture["context"],
            "actor_ref": fixture["context"]["subject_ref"],
            "scopes": frozenset(fixture["context"]["scopes"]),
        }
    )
    source = SourceRef(**fixture["source"])
    repository = PersonalRepository(SqliteDatabase(tmp_path / "personal-tool.sqlite3"))
    repository.migrate()
    repository.add_source(source)
    repository.add_evidence(Evidence(**fixture["evidence"]))
    service = PersonalMemoryService(
        repository,
        PersonalInformationTypeRegistry(BUILTIN_PERSONAL_TYPES),
        source_authority=_SourceAuthority(source),
    )
    service.register_builtin_types(personal_context)
    adapter = PersonalMemoryProposalAdapter(
        PersonalMemoryProposalToolService(service, _PersonalContextAuthority(personal_context)),
        type_versions=type_versions,
    )
    execution_context = ExecutionContext(
        principal_id=personal_context.actor_ref,
        principal_kind="user",
        authorization_subject_ref=personal_context.subject_ref,
        delegation_ref=personal_context.delegation_ref,
        tenant_id=personal_context.tenant_id,
        roles=frozenset({"user"}),
        scopes=frozenset({"personal.memory.write"}),
        run_id="run-personal-memory",
        trace_id="trace-personal-memory",
        session_id="session-personal-memory",
        capability_allowlist=frozenset({PERSONAL_MEMORY_PROPOSE_CAPABILITY_ID}),
        policy_version="policy-personal-memory",
    )
    return repository, adapter, execution_context, personal_context, fixture["memory"]


def _proposal_invocation(
    execution_context: ExecutionContext,
    memory: dict[str, Any],
    *,
    type_id: str | None = None,
    type_version: int | None = None,
) -> ToolInvocation:
    return make_invocation(
        invocation_id="inv-personal-memory",
        run_id=execution_context.run_id,
        capability_id=PERSONAL_MEMORY_PROPOSE_CAPABILITY_ID,
        action_id="propose",
        principal_id=execution_context.principal_id,
        tenant_id=execution_context.tenant_id,
        arguments={
            "operation": "create",
            "memory_id": memory["memory_id"],
            "type_id": memory["type_id"] if type_id is None else type_id,
            "type_version": memory["type_version"] if type_version is None else type_version,
            "payload": memory["payload"],
            "source_refs": memory["source_refs"],
            "evidence_refs": memory["evidence_refs"],
            "applicability": memory["applicability"],
            "expected_version": 0,
        },
        trusted_scopes=frozenset({"personal.memory.write"}),
        approval_ref="approval-personal-memory",
    )


def test_definition_enumerates_registered_types() -> None:
    definition = personal_memory_proposal_definition(
        type_versions={"preference": 1, "personal_fact": 2}
    )
    type_property = definition.input_schema["properties"]["type_id"]
    assert list(type_property["enum"]) == ["personal_fact", "preference"]
    assert "personal_fact@2" in definition.description
    assert "preference@1" in definition.description

    typed = personal_memory_proposal_definition(type_definitions=BUILTIN_PERSONAL_TYPES)
    assert list(typed.input_schema["properties"]["type_id"]["enum"]) == [
        "habit",
        "interest_hypothesis",
        "personal_fact",
        "preference",
        "temporary_note",
    ]
    assert "interest_hypothesis@1" in typed.description
    assert "confidence_level:string one of 极低|低|中|高|极高" in typed.description
    assert "evidence_set_version:integer" in typed.description
    assert "topic:string" in typed.description

    untyped = personal_memory_proposal_definition().input_schema["properties"]["type_id"]
    assert "enum" not in untyped


def test_repository_lists_registered_type_definitions(tmp_path: Path) -> None:
    repository, *_rest = _personal_tool_fixture(tmp_path)

    definitions = repository.list_type_definitions()

    assert [item.type_id for item in definitions] == [
        "habit",
        "interest_hypothesis",
        "personal_fact",
        "preference",
        "temporary_note",
    ]
    interest = next(item for item in definitions if item.type_id == "interest_hypothesis")
    assert [field.name for field in interest.payload_schema] == [
        "topic",
        "confidence_level",
        "evidence_set_version",
    ]


def test_adapter_rejects_unregistered_type_without_writing(tmp_path: Path) -> None:
    async def scenario() -> None:
        repository, adapter, execution_context, personal_context, memory = _personal_tool_fixture(
            tmp_path, type_versions={"preference": 1}
        )
        invocation = _proposal_invocation(
            execution_context, memory, type_id="basic_preference", type_version=1
        )

        result = await adapter.invoke(invocation, execution_context)

        assert result.status is ToolStatus.FAILED
        assert result.error_category is ToolErrorCategory.VALIDATION
        assert result.error_code == "unregistered_personal_type"
        assert (
            repository.get_memory(
                execution_context.tenant_id,
                execution_context.authorization_subject_ref,
                memory["memory_id"],
            )
            is None
        )
        assert (
            repository.get_memory_operation_receipt(personal_context, invocation.idempotency_key)
            is None
        )

    asyncio.run(scenario())


def test_query_outcome_reports_not_applied_before_any_receipt(tmp_path: Path) -> None:
    async def scenario() -> None:
        repository, adapter, execution_context, _personal_context, memory = _personal_tool_fixture(
            tmp_path
        )
        invocation = _proposal_invocation(execution_context, memory)

        observation = await adapter.query_outcome(invocation, execution_context)

        assert observation.outcome is ReconciliationOutcome.CONFIRMED_NOT_APPLIED
        assert observation.output is None

    asyncio.run(scenario())
