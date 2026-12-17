from __future__ import annotations

import asyncio
from dataclasses import replace
from datetime import UTC, datetime, timedelta
from typing import Any
from uuid import uuid4

from personal_p5_support import context

from harness_adapters.personal_task_query import PersonalTaskQuerySubmitter
from harness_core.contracts.codec import digest_json, parse_utc
from harness_core.contracts.task_query import TaskQueryReceipt, TaskQueryStatus
from otakuneko_personal.contracts import (
    EvidenceVersionRef,
    PersonalTask,
    SourceVersionRef,
)
from otakuneko_personal.coordinator import AnalysisTaskDispatch


class _ExistingAdmission:
    def __init__(self, receipt: TaskQueryReceipt) -> None:
        self.receipt = receipt
        self.lookups = 0
        self.submits = 0

    async def get_by_submission(self, authority: object, submission_key: str) -> TaskQueryReceipt:
        self.lookups += 1
        assert submission_key == self.receipt.submission_key
        return self.receipt

    async def submit(self, authority: object, request: object) -> TaskQueryReceipt:
        self.submits += 1
        raise AssertionError("existing submission must be reconciled before admission")


class _CapturingAdmission:
    def __init__(self) -> None:
        self.request: Any | None = None

    async def get_by_submission(self, authority: Any, submission_key: str) -> None:
        return None

    async def submit(self, authority: Any, request: Any) -> TaskQueryReceipt:
        self.request = request
        return TaskQueryReceipt(
            query_id=str(uuid4()),
            producer_id=authority.producer_id,
            tenant_id=authority.tenant_id,
            authorization_subject_ref=authority.authorization_subject_ref,
            submission_key=request.submission_key,
            request_digest=digest_json(
                {"authority": authority.digest_fields(), "request": request.to_dict()}
            ),
            status=TaskQueryStatus.ACCEPTED,
        )


def _task(trusted: Any) -> PersonalTask:
    context_value = trusted
    return PersonalTask(
        schema_version="1.0",
        task_id=str(uuid4()),
        tenant_id=context_value.tenant_id,
        subject_ref=context_value.subject_ref,
        task_kind="analysis",
        workflow_profile_ref="personal.analysis",
        workflow_profile_version=1,
        trigger_source="event",
        source_scope=(SourceVersionRef(str(uuid4()), "source-v1"),),
        exact_evidence_refs=(EvidenceVersionRef(str(uuid4()), 1),),
        authorization_ref=context_value.authorization_ref,
        authorization_version=context_value.authorization_version,
        budget_snapshot={"personal_learning": {"background": True}},
        status="queued",
        attempt=1,
        receipt_refs=(),
        linked_query_id=None,
        linked_run_id=None,
        result_ref=None,
        version=1,
        created_at=datetime.now(UTC).isoformat().replace("+00:00", "Z"),
        updated_at=datetime.now(UTC).isoformat().replace("+00:00", "Z"),
        audit_ref=context_value.audit_ref,
    )


def test_submitter_queries_stable_key_before_retrying_admission() -> None:
    trusted = context()
    task = _task(trusted)
    query_key = f"personal-task:{task.task_id}"
    # Use the public request/authority projections to prepare a realistic persisted receipt.
    submitter = PersonalTaskQuerySubmitter(object())  # type: ignore[arg-type]
    authority = submitter.authority(trusted)
    dispatch = AnalysisTaskDispatch(task=task, query_key=query_key, request_hash="")
    request = submitter.request(dispatch)
    receipt = TaskQueryReceipt(
        query_id=str(uuid4()),
        producer_id=authority.producer_id,
        tenant_id=authority.tenant_id,
        authorization_subject_ref=authority.authorization_subject_ref,
        submission_key=query_key,
        request_digest=digest_json(
            {"authority": authority.digest_fields(), "request": request.to_dict()}
        ),
        status=TaskQueryStatus.ACCEPTED,
    )
    admission = _ExistingAdmission(receipt)
    submitter = PersonalTaskQuerySubmitter(admission)  # type: ignore[arg-type]

    result = asyncio.run(submitter.submit(trusted, dispatch))

    assert result.query_id == receipt.query_id
    assert result.status == "accepted"
    assert admission.lookups == 1
    assert admission.submits == 0


def test_submitter_uses_the_task_dreaming_profile() -> None:
    trusted = context()
    task = _task(trusted)
    task = replace(
        task,
        workflow_profile_ref="personal.dreaming",
        task_kind="dreaming_consolidation",
    )
    submitter = PersonalTaskQuerySubmitter(object())  # type: ignore[arg-type]

    request = submitter.request(
        AnalysisTaskDispatch(
            task=task,
            query_key=f"personal-task:{task.task_id}",
            request_hash="",
            profile_id="personal.dreaming",
            profile_version=1,
        )
    )

    assert request.profile_id == "personal.dreaming"
    assert request.profile_version == "1.0"


def test_submitter_freezes_authorized_reasoning_in_the_task_query() -> None:
    trusted = context()
    task = _task(trusted)
    admission = _CapturingAdmission()
    submitter = PersonalTaskQuerySubmitter(
        admission,  # type: ignore[arg-type]
        reasoning_resolver=lambda tenant_id, subject_ref: (
            "high" if (tenant_id, subject_ref) == (trusted.tenant_id, trusted.subject_ref) else None
        ),
    )

    asyncio.run(
        submitter.submit(
            trusted,
            AnalysisTaskDispatch(
                task=task,
                query_key=f"personal-task:{task.task_id}",
                request_hash="",
            ),
        )
    )

    assert admission.request is not None
    assert admission.request.reasoning.value == "high"


def test_retry_deadline_is_measured_from_the_latest_attempt() -> None:
    trusted = context()
    now = datetime.now(UTC)
    created_at = (now - timedelta(hours=3)).isoformat().replace("+00:00", "Z")
    updated_at = (now - timedelta(minutes=1)).isoformat().replace("+00:00", "Z")
    task = replace(
        _task(trusted),
        attempt=2,
        version=2,
        created_at=created_at,
        updated_at=updated_at,
    )
    submitter = PersonalTaskQuerySubmitter(object())  # type: ignore[arg-type]

    request = submitter.request(
        AnalysisTaskDispatch(
            task=task,
            query_key=f"personal-task:{task.task_id}:attempt-2",
            request_hash="",
        )
    )

    expected = parse_utc(updated_at, "task.updated_at") + timedelta(hours=1)
    assert parse_utc(request.deadline, "deadline") == expected
