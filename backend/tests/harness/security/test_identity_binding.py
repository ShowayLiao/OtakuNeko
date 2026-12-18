"""End-to-end security checks for actor/subject/delegation binding."""

from __future__ import annotations

import asyncio

import pytest
from tests.harness.acceptance.test_batch06_approval import WRITE_CAPABILITY, _scripted_model
from tests.harness.batch02_support import make_run_request, make_runtime

from harness_adapters.fakes.models import (
    ScriptedModel,
    ScriptedTurn,
    fake_model_capabilities,
)
from harness_adapters.state.sqlite import SQLiteRunJournal
from harness_application.identity import AuthenticatedIdentity
from harness_application.sessions.service import SessionAccessDenied, SessionService
from harness_application.sessions.sqlite_transcript import SQLiteTranscript
from harness_application.sessions.transcript import TranscriptEntry
from harness_core.contracts.approval import (
    ApprovalDecision,
    ApprovalStatus,
    SubmitApprovalCommand,
)
from harness_core.contracts.codec import ContractValidationError
from harness_core.contracts.context import MessageRole
from harness_core.contracts.execution import RunStatus
from harness_core.contracts.models import (
    DecisionKind,
    Disposition,
    FinalAnswer,
    FinishReason,
    ModelDecision,
)
from harness_core.contracts.session import CancelRunCommand, CommandActor
from harness_core.contracts.tools import ToolInvocation, ToolResult, ToolStatus
from harness_core.runtime.admission import admission_request_fingerprint
from harness_core.runtime.commands import CommandRunNotFound, RuntimeCommandService
from harness_core.state.recovery import RecoveryError


class MutableDelegationVerifier:
    def __init__(self, *, current: bool) -> None:
        self.current = current
        self.valid_bindings = frozenset({("user-1", "grant-1")})
        self.seen: list[tuple[str | None, str | None]] = []

    async def is_current(self, context) -> bool:
        binding = (context.authorization_subject_ref, context.delegation_ref)
        self.seen.append(binding)
        return self.current and binding in self.valid_bindings


class SubjectAclWriteTool:
    def __init__(self) -> None:
        self.resource_owners = {"resource-user-1": "user-1"}
        self.effects: list[str] = []
        self.acl_checks: list[tuple[str | None, str]] = []

    async def invoke(self, invocation: ToolInvocation, context) -> ToolResult:
        resource_id = invocation.arguments["resource_id"]
        self.acl_checks.append((context.authorization_subject_ref, resource_id))
        if self.resource_owners.get(resource_id) != context.authorization_subject_ref:
            return ToolResult(
                invocation_id=invocation.invocation_id,
                status=ToolStatus.REJECTED,
                attempt=invocation.attempt,
                error_code="resource_acl_denied",
            )
        self.effects.append(resource_id)
        return ToolResult(
            invocation_id=invocation.invocation_id,
            status=ToolStatus.SUCCEEDED,
            attempt=invocation.attempt,
            output={"saved": True},
        )


class UnknownOutcomeWriteTool:
    async def invoke(self, invocation: ToolInvocation, context) -> ToolResult:
        return ToolResult(
            invocation_id=invocation.invocation_id,
            status=ToolStatus.UNKNOWN_OUTCOME,
            attempt=invocation.attempt,
        )


def _identity(
    *,
    principal_id: str,
    principal_kind: str = "user",
    subject_ref: str | None = None,
    delegation_ref: str | None = None,
    scopes: frozenset[str] = frozenset({"anime:read"}),
) -> AuthenticatedIdentity:
    return AuthenticatedIdentity(
        principal_id=principal_id,
        principal_kind=principal_kind,
        authorization_subject_ref=subject_ref,
        delegation_ref=delegation_ref,
        tenant_id="tenant-1",
        roles=frozenset({"user" if principal_kind == "user" else "agent"}),
        scopes=scopes,
        capability_allowlist=frozenset({"anime"}),
        policy_version="policy-1",
    )


def _delegated_agent(*, subject_ref: str = "user-1", delegation_ref: str = "grant-1"):
    return _identity(
        principal_id="system:agent-1",
        principal_kind="system",
        subject_ref=subject_ref,
        delegation_ref=delegation_ref,
        scopes=frozenset({"anime:write"}),
    )


def _approver(principal_id: str = "user-1"):
    return _identity(principal_id=principal_id, scopes=frozenset())


def _final_model() -> ScriptedModel:
    return ScriptedModel(
        provider_id="identity-fake",
        model_id="identity-script",
        turns=(
            ScriptedTurn(
                decision=ModelDecision(
                    kind=DecisionKind.FINAL,
                    final=FinalAnswer(
                        disposition=Disposition.ANSWERED,
                        content="已保存。",
                    ),
                ),
                finish_reason=FinishReason.STOP,
            ),
        ),
        capabilities=fake_model_capabilities(),
    )


def test_delegated_identity_binds_approval_and_survives_sqlite_resume(tmp_path) -> None:
    async def scenario() -> None:
        journal_path = tmp_path / "identity-journal.sqlite3"
        transcript_path = tmp_path / "identity-transcript.sqlite3"
        tool = SubjectAclWriteTool()
        verifier = MutableDelegationVerifier(current=True)
        subject = _approver()
        delegated = _delegated_agent()

        with (
            SQLiteRunJournal(journal_path) as journal,
            SQLiteTranscript(transcript_path) as transcript,
        ):
            runtime = make_runtime(
                model=_scripted_model(resource_id="resource-user-1"),
                definitions=(WRITE_CAPABILITY,),
                tool=tool,
                journal=journal,
                delegation_verifier=verifier,
            )
            service = SessionService(
                runtime=runtime.runtime,
                journal=journal,
                transcript=transcript,
                delegation_verifier=verifier,
            )
            session = service.create_session(subject)
            assert session.owner_ref == "user-1"
            request = make_run_request(
                session_id=session.session_id,
                client_request_id="delegated-approval-resume",
            )

            waiting = await service.run(delegated, request)
            assert waiting.state.status is RunStatus.WAITING_APPROVAL
            assert waiting.state.pending_invocation_ref is not None
            assert waiting.state.pending_approval_ref is not None

            invocation = await journal.load_invocation(waiting.state.pending_invocation_ref)
            approval = await journal.load_approval(waiting.state.pending_approval_ref)
            assert invocation is not None
            assert approval is not None and approval.status is ApprovalStatus.PENDING
            assert (
                invocation.trusted_principal_id,
                invocation.trusted_principal_kind,
                invocation.trusted_authorization_subject_ref,
                invocation.trusted_delegation_ref,
            ) == ("system:agent-1", "system", "user-1", "grant-1")
            assert (
                approval.principal_id,
                approval.principal_kind,
                approval.authorization_subject_ref,
                approval.delegation_ref,
            ) == ("system:agent-1", "system", "user-1", "grant-1")

            with pytest.raises(SessionAccessDenied):
                await service.approve_run(
                    _approver("user-2"),
                    waiting.state.run_id,
                    approval_id=approval.approval_id,
                    command_id="wrong-subject-approval",
                    expected_state_version=waiting.state.state_version,
                    decision=ApprovalDecision.APPROVE,
                )
            with pytest.raises(SessionAccessDenied):
                await service.resume_run(
                    _delegated_agent(subject_ref="user-2", delegation_ref="grant-2"),
                    waiting.state.run_id,
                    request,
                )
            commands = RuntimeCommandService(
                runtime=runtime.runtime,
                journal=journal,
                admission=journal,
            )
            with pytest.raises(CommandRunNotFound):
                await commands.cancel(
                    CancelRunCommand(
                        command_id="wrong-grant-cancel",
                        expected_state_version=waiting.state.state_version,
                        actor=_delegated_agent(delegation_ref="grant-2").actor(
                            session_id=session.session_id
                        ),
                        run_id=waiting.state.run_id,
                    )
                )
            assert tool.effects == []

            await service.approve_run(
                subject,
                waiting.state.run_id,
                approval_id=approval.approval_id,
                command_id="user-1-approval",
                expected_state_version=waiting.state.state_version,
                decision=ApprovalDecision.APPROVE,
            )

        verifier_after_restart = MutableDelegationVerifier(current=True)
        with (
            SQLiteRunJournal(journal_path) as journal,
            SQLiteTranscript(transcript_path) as transcript,
        ):
            runtime = make_runtime(
                model=_final_model(),
                definitions=(WRITE_CAPABILITY,),
                tool=tool,
                journal=journal,
                delegation_verifier=verifier_after_restart,
            )
            service = SessionService(
                runtime=runtime.runtime,
                journal=journal,
                transcript=transcript,
                delegation_verifier=verifier_after_restart,
            )
            persisted_invocation = await journal.load_invocation(
                waiting.state.pending_invocation_ref
            )
            persisted_approval = await journal.load_approval(waiting.state.pending_approval_ref)
            assert persisted_invocation is not None
            assert persisted_approval is not None
            assert (
                persisted_invocation.trusted_principal_id,
                persisted_invocation.trusted_principal_kind,
                persisted_invocation.trusted_authorization_subject_ref,
                persisted_invocation.trusted_delegation_ref,
            ) == ("system:agent-1", "system", "user-1", "grant-1")
            assert (
                persisted_approval.principal_id,
                persisted_approval.principal_kind,
                persisted_approval.authorization_subject_ref,
                persisted_approval.delegation_ref,
            ) == ("system:agent-1", "system", "user-1", "grant-1")
            resumed = await service.resume_run(
                delegated,
                waiting.state.run_id,
                request,
            )
            assert resumed.state.status is RunStatus.SUCCEEDED
            assert tool.effects == ["resource-user-1"]
            assert tool.acl_checks == [("user-1", "resource-user-1")]
            expected_binding = ("user-1", "grant-1")
            assert verifier_after_restart.seen[:2] == [expected_binding, expected_binding]
            assert verifier_after_restart.seen[2:4] == [expected_binding, expected_binding]

    asyncio.run(scenario())


def test_direct_user_can_approve_and_complete_own_operation(tmp_path) -> None:
    async def scenario() -> None:
        tool = SubjectAclWriteTool()
        identity = _identity(
            principal_id="user-1",
            scopes=frozenset({"anime:write"}),
        )
        with (
            SQLiteRunJournal(tmp_path / "direct-user-journal.sqlite3") as journal,
            SQLiteTranscript(tmp_path / "direct-user-transcript.sqlite3") as transcript,
        ):
            runtime = make_runtime(
                model=_scripted_model(resource_id="resource-user-1"),
                definitions=(WRITE_CAPABILITY,),
                tool=tool,
                journal=journal,
            )
            service = SessionService(
                runtime=runtime.runtime,
                journal=journal,
                transcript=transcript,
            )
            session = service.create_session(identity)
            request = make_run_request(
                session_id=session.session_id,
                client_request_id="direct-user-write",
            )

            waiting = await service.run(identity, request)
            assert waiting.state.status is RunStatus.WAITING_APPROVAL
            assert tool.effects == []
            assert waiting.state.pending_approval_ref is not None
            await service.approve_run(
                identity,
                waiting.state.run_id,
                approval_id=waiting.state.pending_approval_ref,
                command_id="direct-user-approval",
                expected_state_version=waiting.state.state_version,
                decision=ApprovalDecision.APPROVE,
            )
            completed = await service.resume_run(identity, waiting.state.run_id, request)

            assert completed.state.status is RunStatus.SUCCEEDED
            assert tool.effects == ["resource-user-1"]
            assert tool.acl_checks == [("user-1", "resource-user-1")]

    asyncio.run(scenario())


def test_delegated_session_reads_require_current_grant_and_read_scope(tmp_path) -> None:
    async def scenario() -> None:
        verifier = MutableDelegationVerifier(current=True)
        with (
            SQLiteRunJournal(tmp_path / "read-journal.sqlite3") as journal,
            SQLiteTranscript(tmp_path / "read-transcript.sqlite3") as transcript,
        ):
            runtime = make_runtime(model=_final_model(), journal=journal)
            service = SessionService(
                runtime=runtime.runtime,
                journal=journal,
                transcript=transcript,
                delegation_verifier=verifier,
            )
            session = service.create_session(_approver())
            transcript.append(
                session.session_id,
                TranscriptEntry(
                    entry_id="private-entry",
                    run_id="prior-run",
                    role=MessageRole.USER,
                    content="private conversation",
                ),
            )
            writer = _delegated_agent()
            with pytest.raises(SessionAccessDenied):
                await service.get_transcript(writer, session.session_id)

            reader = _identity(
                principal_id="system:agent-1",
                principal_kind="system",
                subject_ref="user-1",
                delegation_ref="grant-1",
                scopes=frozenset({"session:read"}),
            )
            assert [
                entry.content for entry in await service.get_transcript(reader, session.session_id)
            ] == ["private conversation"]

            owner_run = await service.run(
                _approver(),
                make_run_request(
                    text="owner-only history",
                    session_id=session.session_id,
                    client_request_id="owner-history",
                ),
            )
            assert owner_run.state.status is RunStatus.SUCCEEDED
            writer_model = _final_model()
            writer_runtime = make_runtime(model=writer_model, journal=journal)
            writer_service = SessionService(
                runtime=writer_runtime.runtime,
                journal=journal,
                transcript=transcript,
                delegation_verifier=verifier,
            )
            writer_run = await writer_service.run(
                writer,
                make_run_request(
                    text="perform delegated action",
                    session_id=session.session_id,
                    client_request_id="writer-without-history",
                ),
            )
            assert writer_run.state.status is RunStatus.SUCCEEDED
            assert not any(
                message.content == "owner-only history"
                for request in writer_model.requests
                for message in request.messages
            )
            verifier.current = False
            with pytest.raises(SessionAccessDenied):
                await service.get_transcript(reader, session.session_id)
            with pytest.raises(SessionAccessDenied):
                await service.list_runs(reader, session.session_id)
            with pytest.raises(SessionAccessDenied):
                await service.list_events(reader, session.session_id, owner_run.state.run_id)
            with pytest.raises(SessionAccessDenied):
                await service.run(reader, make_run_request(session_id=session.session_id))

    asyncio.run(scenario())


def test_subject_can_cancel_delegated_run_after_grant_revocation(tmp_path) -> None:
    async def scenario() -> None:
        verifier = MutableDelegationVerifier(current=True)
        subject = _approver()
        delegated = _delegated_agent()
        with (
            SQLiteRunJournal(tmp_path / "cancel-journal.sqlite3") as journal,
            SQLiteTranscript(tmp_path / "cancel-transcript.sqlite3") as transcript,
        ):
            runtime = make_runtime(
                model=_scripted_model(resource_id="resource-user-1"),
                definitions=(WRITE_CAPABILITY,),
                tool=UnknownOutcomeWriteTool(),
                journal=journal,
                delegation_verifier=verifier,
            )
            service = SessionService(
                runtime=runtime.runtime,
                journal=journal,
                transcript=transcript,
                delegation_verifier=verifier,
            )
            session = service.create_session(subject)
            waiting = await service.run(
                delegated,
                make_run_request(
                    session_id=session.session_id, client_request_id="delegated-cancel"
                ),
            )
            assert waiting.state.status is RunStatus.WAITING_APPROVAL
            assert waiting.state.pending_approval_ref is not None
            await service.approve_run(
                subject,
                waiting.state.run_id,
                approval_id=waiting.state.pending_approval_ref,
                command_id="approve-before-unknown",
                expected_state_version=waiting.state.state_version,
                decision=ApprovalDecision.APPROVE,
            )
            request = make_run_request(
                session_id=session.session_id, client_request_id="delegated-cancel"
            )
            with pytest.raises(RecoveryError, match="requires reconciliation"):
                await service.resume_run(delegated, waiting.state.run_id, request)
            uncertain = await journal.load_run(waiting.state.run_id)
            assert uncertain is not None
            assert uncertain.status is RunStatus.WAITING_RECONCILIATION
            assert uncertain.pending_invocation_ref is not None
            verifier.current = False
            with pytest.raises(SessionAccessDenied):
                await service.resume_run(delegated, waiting.state.run_id, request)
            with pytest.raises(SessionAccessDenied):
                await service.cancel_run(
                    _approver("user-2"),
                    waiting.state.run_id,
                    command_id="wrong-subject-cancel",
                    expected_state_version=uncertain.state_version,
                )
            await service.cancel_run(
                subject,
                waiting.state.run_id,
                command_id="subject-cancel",
                expected_state_version=uncertain.state_version,
            )
            cancelled = await journal.load_run(waiting.state.run_id)
            assert cancelled is not None and cancelled.status is RunStatus.CANCELLED
            unknown = await journal.load_result(uncertain.pending_invocation_ref)
            assert unknown is not None and unknown.status is ToolStatus.UNKNOWN_OUTCOME

            next_runtime = make_runtime(model=_final_model(), journal=journal)
            next_service = SessionService(
                runtime=next_runtime.runtime,
                journal=journal,
                transcript=transcript,
            )
            next_run = await next_service.run(
                subject,
                make_run_request(session_id=session.session_id, client_request_id="after-cancel"),
            )
            assert next_run.state.status is RunStatus.SUCCEEDED

    asyncio.run(scenario())


def test_revoked_delegation_is_denied_before_business_adapter() -> None:
    async def scenario() -> None:
        tool = SubjectAclWriteTool()
        verifier = MutableDelegationVerifier(current=False)
        delegated = _delegated_agent()
        runtime = make_runtime(
            model=_scripted_model(resource_id="resource-user-1"),
            definitions=(WRITE_CAPABILITY,),
            tool=tool,
            delegation_verifier=verifier,
        )
        request = make_run_request(client_request_id="revoked-delegation")
        waiting = await runtime.runtime.run(
            request,
            delegated.execution_context(
                run_id="run-revoked-delegation",
                trace_id="trace-revoked-delegation",
                session_id=request.session_id,
            ),
        )
        assert waiting.state.status is RunStatus.WAITING_APPROVAL
        assert waiting.state.pending_approval_ref is not None
        await runtime.runtime.submit_approval(
            SubmitApprovalCommand(
                command_id="revoked-grant-approval",
                expected_state_version=waiting.state.state_version,
                actor=CommandActor(
                    principal_id="user-1",
                    principal_kind="user",
                    authorization_subject_ref="user-1",
                    tenant_id="tenant-1",
                    session_id="session-1",
                ),
                run_id=waiting.state.run_id,
                approval_id=waiting.state.pending_approval_ref,
                decision=ApprovalDecision.APPROVE,
            )
        )
        await runtime.runtime.resume(
            request,
            delegated.execution_context(
                run_id=waiting.state.run_id,
                trace_id="trace-revoked-delegation",
                session_id=request.session_id,
            ),
        )
        assert verifier.seen == [("user-1", "grant-1")]
        assert tool.effects == []
        assert tool.acl_checks == []

    asyncio.run(scenario())


def test_delegation_grant_must_match_its_subject_before_tool_dispatch() -> None:
    async def scenario() -> None:
        tool = SubjectAclWriteTool()
        verifier = MutableDelegationVerifier(current=True)
        delegated = _delegated_agent(subject_ref="user-2", delegation_ref="grant-1")
        runtime = make_runtime(
            model=_scripted_model(resource_id="resource-user-1"),
            definitions=(WRITE_CAPABILITY,),
            tool=tool,
            delegation_verifier=verifier,
        )
        request = make_run_request(client_request_id="mismatched-delegation-binding")
        waiting = await runtime.runtime.run(
            request,
            delegated.execution_context(
                run_id="run-mismatched-delegation-binding",
                trace_id="trace-mismatched-delegation-binding",
                session_id=request.session_id,
            ),
        )
        assert waiting.state.status is RunStatus.WAITING_APPROVAL
        assert waiting.state.pending_approval_ref is not None

        await runtime.runtime.submit_approval(
            SubmitApprovalCommand(
                command_id="mismatched-grant-approval",
                expected_state_version=waiting.state.state_version,
                actor=CommandActor(
                    principal_id="user-2",
                    tenant_id="tenant-1",
                    session_id="session-1",
                ),
                run_id=waiting.state.run_id,
                approval_id=waiting.state.pending_approval_ref,
                decision=ApprovalDecision.APPROVE,
            )
        )
        await runtime.runtime.resume(
            request,
            delegated.execution_context(
                run_id=waiting.state.run_id,
                trace_id="trace-mismatched-delegation-binding",
                session_id=request.session_id,
            ),
        )

        assert verifier.seen == [("user-2", "grant-1")]
        assert tool.effects == []
        assert tool.acl_checks == []

    asyncio.run(scenario())


def test_context_rejects_delegation_without_a_subject() -> None:
    with pytest.raises(ContractValidationError):
        AuthenticatedIdentity(
            principal_id="system:agent-1",
            principal_kind="system",
            authorization_subject_ref=None,
            delegation_ref="grant-1",
            tenant_id="tenant-1",
            roles=frozenset({"agent"}),
            scopes=frozenset({"anime:write"}),
            capability_allowlist=frozenset({"anime"}),
            policy_version="policy-1",
        )

    with pytest.raises(ContractValidationError):
        _identity(
            principal_id="system:agent-1",
            principal_kind="system",
            subject_ref="user-1",
        )

    with pytest.raises(ContractValidationError):
        _identity(principal_id="user-1", subject_ref="user-2")

    direct_user = _identity(principal_id="user-1")
    system_operation = _identity(principal_id="system:maintenance", principal_kind="system")
    assert direct_user.authorization_subject_ref == "user-1"
    assert direct_user.delegation_ref is None
    assert system_operation.authorization_subject_ref is None
    assert system_operation.delegation_ref is None


def test_execution_context_scopes_scheduling_by_authorized_workspace() -> None:
    direct = _identity(principal_id="user-1")
    delegated = _delegated_agent()

    direct_context = direct.execution_context(
        run_id="run-direct-scope",
        trace_id="trace-direct-scope",
        session_id="session-direct-scope",
    )
    delegated_context = delegated.execution_context(
        run_id="run-delegated-scope",
        trace_id="trace-delegated-scope",
        session_id="session-delegated-scope",
    )

    assert direct_context.scheduler_scope_key == "workspace:user-1"
    assert delegated_context.scheduler_scope_key == "workspace:user-1"


def test_admission_fingerprint_binds_identity_fields_not_contract_minor_version() -> None:
    request = make_run_request(client_request_id="identity-fingerprint")
    actor = _delegated_agent().actor(session_id=request.session_id)
    newer_contract_actor = CommandActor(
        principal_id=actor.principal_id,
        principal_kind=actor.principal_kind,
        authorization_subject_ref=actor.authorization_subject_ref,
        delegation_ref=actor.delegation_ref,
        tenant_id=actor.tenant_id,
        session_id=actor.session_id,
        schema_version="1.99",
    )

    assert admission_request_fingerprint(request, actor) == admission_request_fingerprint(
        request,
        newer_contract_actor,
    )
