from __future__ import annotations

from dataclasses import replace

import pytest
from tests.harness.support import FIXED_NOW, make_budget, make_context

from harness_core.contracts.approval import ApprovalRequest
from harness_core.contracts.codec import ContractValidationError
from harness_core.contracts.execution import ExecutionContext
from harness_core.contracts.session import CancelRunCommand, CommandActor
from harness_core.contracts.task_query import (
    TaskQueryAuthority,
    TaskQueryReceipt,
    TaskQueryRecord,
    TaskQueryRequest,
    TaskQueryStatus,
)
from harness_core.runtime.approval import ApprovalCommandError, validate_approval_actor


def _request() -> TaskQueryRequest:
    return TaskQueryRequest(
        submission_key="task-1",
        profile_id="research",
        profile_version="3",
        input_ref={"kind": "analysis_task", "ref": "input-1"},
        input_version="7",
        budget=make_budget(),
        deadline="2026-11-17T00:00:00Z",
    )


def test_task_run_start_is_versioned_and_contains_no_authority() -> None:
    from harness_core.contracts.reasoning import ReasoningSelection
    from harness_core.contracts.task_query import TaskRunStart

    request = replace(_request(), reasoning=ReasoningSelection.HIGH)
    start = TaskRunStart.from_query(query_id="query-1", request=request)
    encoded = start.to_dict()

    assert encoded == {
        "schema_version": "1.0",
        "query_id": "query-1",
        "profile_id": "research",
        "profile_version": "3",
        "input_ref": {"kind": "analysis_task", "ref": "input-1"},
        "input_version": "7",
        "budget": _request().budget.to_dict(),
        "deadline": "2026-11-17T00:00:00Z",
        "reasoning": "high",
    }
    assert TaskRunStart.from_dict(encoded) == start
    assert TaskQueryRequest.from_dict(request.to_dict()) == request
    with pytest.raises(ContractValidationError, match="authority fields"):
        TaskRunStart.from_dict({**encoded, "principal_id": "forged-user"})

    with pytest.raises(ContractValidationError, match="reasoning"):
        replace(_request(), reasoning="untrusted-effort")


def test_execution_context_requires_kind_specific_session_binding() -> None:
    task_context = make_context(
        run_id="run-task",
        run_kind="task",
        session_id=None,
        task_query_id="query-1",
    )
    assert task_context.to_dict()["session_id"] is None
    assert task_context.to_dict()["task_query_id"] == "query-1"
    assert ExecutionContext.from_dict(task_context.to_dict()) == task_context

    with pytest.raises(ContractValidationError, match="session_id"):
        make_context(run_kind="conversation", session_id=None)
    with pytest.raises(ContractValidationError, match="session_id"):
        make_context(run_kind="task", session_id="session-1", task_query_id="query-1")


def test_task_actor_and_approval_bind_query_without_a_session() -> None:
    actor = CommandActor(
        principal_id="user-1",
        tenant_id="tenant-1",
        session_id=None,
        run_kind="task",
        task_query_id="query-1",
        authorization_subject_ref="user-1",
    )
    assert CommandActor.from_dict(actor.to_dict()) == actor
    task_cancel = CancelRunCommand(
        command_id="cancel-task-1",
        expected_state_version=1,
        actor=actor,
        run_id="run-task",
    )
    assert CancelRunCommand.from_dict(task_cancel.to_dict()) == task_cancel

    approval = ApprovalRequest(
        approval_id="approval-1",
        run_id="run-task",
        invocation_id="invocation-1",
        principal_id="user-1",
        tenant_id="tenant-1",
        session_id=None,
        task_query_id="query-1",
        run_kind="task",
        capability_id="catalog.write",
        capability_version="1",
        action_id="catalog.update",
        arguments_digest="approval-json-v1:sha256:" + "a" * 64,
        resource_digest="approval-json-v1:sha256:" + "b" * 64,
        policy_version="policy-1",
        requested_at=FIXED_NOW,
        expires_at="2026-11-17T00:00:00Z",
        display_arguments={},
        authorization_subject_ref="user-1",
    )
    assert ApprovalRequest.from_dict(approval.to_dict()) == approval
    authority = TaskQueryAuthority(
        producer_id="producer-1",
        tenant_id="tenant-1",
        principal_id="user-1",
        principal_kind="user",
        authorization_subject_ref="user-1",
        delegation_ref=None,
        authorization_version="grant-1",
    )
    request = _request()
    task_query = TaskQueryRecord(
        authority=authority,
        request=request,
        receipt=TaskQueryReceipt(
            query_id="query-1",
            producer_id=authority.producer_id,
            tenant_id=authority.tenant_id,
            authorization_subject_ref=authority.authorization_subject_ref,
            submission_key=request.submission_key,
            request_digest="sha256:" + "c" * 64,
            status=TaskQueryStatus.RUN_BOUND,
            run_id="run-task",
        ),
    )
    with pytest.raises(ApprovalCommandError, match="does not own"):
        validate_approval_actor(approval, actor)
    validate_approval_actor(approval, actor, task_query=task_query)
    with pytest.raises(ApprovalCommandError, match="does not own"):
        validate_approval_actor(
            approval,
            replace(actor, task_query_id="query-other"),
            task_query=task_query,
        )
    delegated_authority = replace(
        authority,
        principal_id="system-producer",
        principal_kind="system",
        delegation_ref="delegation-1",
    )
    delegated_query = replace(task_query, authority=delegated_authority)
    delegated_approval = replace(
        approval,
        principal_id="system-runner",
        principal_kind="system",
        delegation_ref="delegation-1",
    )
    with pytest.raises(ApprovalCommandError, match="does not own"):
        validate_approval_actor(delegated_approval, actor, task_query=delegated_query)

    with pytest.raises(ContractValidationError, match="task_query_id"):
        CommandActor(
            principal_id="user-1",
            tenant_id="tenant-1",
            session_id=None,
            run_kind="task",
        )
