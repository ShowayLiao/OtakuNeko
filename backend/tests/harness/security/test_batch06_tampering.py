"""Approval identity, replay, parameter, and execution-time permission tampering tests."""

from __future__ import annotations

import asyncio
from dataclasses import replace

import pytest
from tests.harness.acceptance.test_batch06_approval import (
    WRITE_CAPABILITY,
    SyntheticWriteTool,
    _command,
    _context,
    _scripted_model,
)
from tests.harness.batch02_support import make_run_request, make_runtime
from tests.harness.support import make_context

from harness_adapters.state.inmemory import InMemoryRunJournal
from harness_core.contracts.approval import (
    ApprovalDecision,
    ApprovalStatus,
)
from harness_core.contracts.execution import RunStatus
from harness_core.contracts.journal import JournalCommit, JournalError
from harness_core.contracts.session import CommandActor
from harness_core.policy.digests import approval_digest
from harness_core.runtime.approval import ApprovalCommandError, ApprovalReplayConflict


def test_cross_subject_approval_command_is_rejected_without_dispatch() -> None:
    async def scenario() -> None:
        tool = SyntheticWriteTool()
        journal = InMemoryRunJournal()
        request = make_run_request(client_request_id="approval-cross-subject")
        context = _context("run-approval-cross-subject")
        harness = make_runtime(
            model=_scripted_model(),
            definitions=(WRITE_CAPABILITY,),
            tool=tool,
            journal=journal,
        )
        waiting = await harness.runtime.run(request, context)
        command = _command(
            waiting,
            decision=ApprovalDecision.APPROVE,
            command_id="approve-cross-subject",
        )
        forged = replace(
            command,
            actor=CommandActor(
                principal_id="user-2",
                tenant_id="tenant-1",
                session_id="session-1",
            ),
        )

        with pytest.raises(ApprovalCommandError, match="does not own"):
            await harness.runtime.submit_approval(forged)
        assert tool.invocations == []

    asyncio.run(scenario())


def test_command_replay_with_changed_decision_is_rejected() -> None:
    async def scenario() -> None:
        tool = SyntheticWriteTool()
        journal = InMemoryRunJournal()
        request = make_run_request(client_request_id="approval-replay")
        context = _context("run-approval-replay")
        harness = make_runtime(
            model=_scripted_model(),
            definitions=(WRITE_CAPABILITY,),
            tool=tool,
            journal=journal,
        )
        waiting = await harness.runtime.run(request, context)
        command = _command(
            waiting,
            decision=ApprovalDecision.APPROVE,
            command_id="approval-replay-command",
        )
        await harness.runtime.submit_approval(command)
        replay = replace(command, decision=ApprovalDecision.REJECT)

        with pytest.raises(ApprovalReplayConflict):
            await harness.runtime.submit_approval(replay)
        assert tool.invocations == []

    asyncio.run(scenario())


def test_tampered_resource_binding_is_rejected_before_adapter_call() -> None:
    async def scenario() -> None:
        tool = SyntheticWriteTool()
        journal = InMemoryRunJournal()
        request = make_run_request(client_request_id="approval-tampered-resource")
        context = _context("run-approval-tampered-resource")
        harness = make_runtime(
            model=_scripted_model(),
            definitions=(WRITE_CAPABILITY,),
            tool=tool,
            journal=journal,
        )
        waiting = await harness.runtime.run(request, context)
        command = _command(
            waiting,
            decision=ApprovalDecision.APPROVE,
            command_id="approval-tamper-command",
        )
        await harness.runtime.submit_approval(command)

        approved = await journal.load_approval(command.approval_id)
        assert approved is not None and approved.status is ApprovalStatus.APPROVED
        journal._approvals[command.approval_id] = replace(
            approved,
            resource_digest=approval_digest({"resource_id": "different-resource"}),
        )

        outcome = await harness.runtime.resume(request, context)
        assert outcome.state.status.value == "failed"
        assert outcome.result is not None
        assert outcome.result.safe_error_code == "approval_binding_changed"
        assert tool.invocations == []

    asyncio.run(scenario())


def test_approved_arguments_cannot_be_swapped_to_another_resource() -> None:
    async def scenario() -> None:
        tool = SyntheticWriteTool()
        journal = InMemoryRunJournal()
        request = make_run_request(client_request_id="approval-tampered-arguments")
        context = _context("run-approval-tampered-arguments")
        harness = make_runtime(
            model=_scripted_model(),
            definitions=(WRITE_CAPABILITY,),
            tool=tool,
            journal=journal,
        )
        waiting = await harness.runtime.run(request, context)
        command = _command(
            waiting,
            decision=ApprovalDecision.APPROVE,
            command_id="approval-argument-tamper-command",
        )
        await harness.runtime.submit_approval(command)
        invocation = await journal.load_invocation(waiting.state.pending_invocation_ref)
        assert invocation is not None
        journal._intents[invocation.invocation_id] = replace(
            invocation,
            arguments={
                "resource_id": "resource-outside-approval",
                "mode": "save",
                "secret_note": "private note",
            },
            arguments_digest="",
        )

        outcome = await harness.runtime.resume(request, context)
        assert outcome.state.status.value == "failed"
        assert outcome.result is not None
        assert outcome.result.safe_error_code == "approval_binding_changed"
        assert tool.invocations == []

    asyncio.run(scenario())


def test_policy_permissions_are_rechecked_after_approval() -> None:
    async def scenario() -> None:
        tool = SyntheticWriteTool()
        journal = InMemoryRunJournal()
        request = make_run_request(client_request_id="approval-permission-revoked")
        context = _context("run-approval-permission-revoked")
        harness = make_runtime(
            model=_scripted_model(),
            definitions=(WRITE_CAPABILITY,),
            tool=tool,
            journal=journal,
        )
        waiting = await harness.runtime.run(request, context)
        command = _command(
            waiting,
            decision=ApprovalDecision.APPROVE,
            command_id="approval-permission-command",
        )
        await harness.runtime.submit_approval(command)
        fresh_context = make_context(
            run_id=context.run_id,
            scopes=frozenset(),
        )

        outcome = await harness.runtime.resume(request, fresh_context)
        assert outcome.state.status.value == "failed"
        assert outcome.result is not None
        assert outcome.result.safe_error_code == "approval_policy_changed"
        assert tool.invocations == []

    asyncio.run(scenario())


def test_journal_cannot_accept_an_approval_without_a_trusted_command_receipt() -> None:
    async def scenario() -> None:
        journal = InMemoryRunJournal()
        request = make_run_request(client_request_id="approval-forged-journal-transition")
        context = _context("run-approval-forged-journal-transition")
        harness = make_runtime(
            model=_scripted_model(),
            definitions=(WRITE_CAPABILITY,),
            tool=SyntheticWriteTool(),
            journal=journal,
        )
        waiting = await harness.runtime.run(request, context)
        approval_id = waiting.state.pending_approval_ref
        assert approval_id is not None
        approval = await journal.load_approval(approval_id)
        assert approval is not None
        approved = replace(
            approval,
            status=ApprovalStatus.APPROVED,
            resolved_at=approval.requested_at,
            resolved_by=approval.principal_id,
            command_id="forged-without-receipt",
        )
        forged_state = replace(
            waiting.state,
            state_version=waiting.state.state_version + 1,
            status=RunStatus.RUNNING,
            current_step_id=None,
            pending_invocation_ref=None,
            pending_approval_ref=None,
        )

        with pytest.raises(JournalError, match="trusted approval command"):
            await journal.commit(
                JournalCommit(
                    run_id=waiting.state.run_id,
                    expected_state_version=waiting.state.state_version,
                    new_state=forged_state,
                    approval_request=approved,
                )
            )

    asyncio.run(scenario())
