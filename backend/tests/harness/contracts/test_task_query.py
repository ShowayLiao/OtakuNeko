"""Contract tests for the Core-P1 Task Query admission slice."""

from __future__ import annotations

import asyncio
import json
from pathlib import Path
from typing import Any

import pytest

from harness_adapters.state.inmemory import InMemoryTaskQueryStore
from harness_core.contracts.codec import ContractValidationError, digest_json
from harness_core.contracts.execution import RunBudget
from harness_core.contracts.task_query import (
    TaskQueryAuthority,
    TaskQueryConflictError,
    TaskQueryReceipt,
    TaskQueryRecord,
    TaskQueryRequest,
    TaskQueryStatus,
)
from harness_core.runtime.task_query import TaskQueryAdmission

FIXTURE = Path(__file__).resolve().parents[1] / "fixtures" / "contracts" / "task_query_v1.json"


def _fixture() -> dict[str, Any]:
    return json.loads(FIXTURE.read_text(encoding="utf-8"))


def _authority(data: dict[str, Any]) -> TaskQueryAuthority:
    return TaskQueryAuthority(**data)


def _request(data: dict[str, Any]) -> TaskQueryRequest:
    return TaskQueryRequest.from_dict(data)


def _admission(*query_ids: str) -> TaskQueryAdmission:
    ids = iter(query_ids)
    return TaskQueryAdmission(InMemoryTaskQueryStore(), id_factory=lambda: next(ids))


def test_fixture_freezes_task_query_contract_and_real_admission_receipt() -> None:
    fixture = _fixture()
    authority = _authority(fixture["trusted_producer"])
    request = _request(fixture["request"])
    admission = _admission("query-fixture-1")

    receipt = asyncio.run(admission.submit(authority, request))

    assert request.schema_version == fixture["schema_version"]
    assert receipt.to_dict() == fixture["expected_receipt"]
    assert receipt.status is TaskQueryStatus.ACCEPTED
    assert receipt.run_id is None
    assert receipt.result_ref is None


def test_same_scoped_key_and_canonical_content_reuses_original_query() -> None:
    fixture = _fixture()
    authority = _authority(fixture["trusted_producer"])
    raw_request = fixture["request"]
    reordered = dict(reversed(list(raw_request.items())))
    reordered["input_ref"] = dict(reversed(list(raw_request["input_ref"].items())))
    admission = _admission("query-first")

    async def submit_both() -> tuple[Any, Any]:
        first = await admission.submit(authority, _request(raw_request))
        replay = await admission.submit(authority, _request(reordered))
        return first, replay

    first, replay = asyncio.run(submit_both())

    assert first.query_id == replay.query_id == "query-first"
    assert first.request_digest == replay.request_digest


def test_concurrent_same_key_submissions_are_atomic_in_one_process() -> None:
    fixture = _fixture()
    authority = _authority(fixture["trusted_producer"])
    admission = _admission("query-one", "query-two")
    request = _request(fixture["request"])

    async def scenario() -> tuple[Any, Any]:
        return await asyncio.gather(
            admission.submit(authority, request),
            admission.submit(authority, request),
        )

    first, second = asyncio.run(scenario())

    assert first.query_id == second.query_id
    assert first.request_digest == second.request_digest


def test_same_scoped_key_with_changed_content_conflicts() -> None:
    fixture = _fixture()
    authority = _authority(fixture["trusted_producer"])
    admission = _admission("query-first")

    async def scenario() -> None:
        await admission.submit(authority, _request(fixture["request"]))
        changed = dict(fixture["request"])
        changed["profile_version"] = "1.3"
        with pytest.raises(TaskQueryConflictError):
            await admission.submit(authority, _request(changed))

    asyncio.run(scenario())


def test_acceptance_acknowledgement_loss_can_be_reconciled_by_scoped_key() -> None:
    fixture = _fixture()
    authority = _authority(fixture["trusted_producer"])
    admission = _admission("query-first")

    async def scenario() -> tuple[Any, Any]:
        accepted = await admission.submit(authority, _request(fixture["request"]))
        recovered = await admission.get_by_submission(authority, "submission-001")
        return accepted, recovered

    accepted, recovered = asyncio.run(scenario())

    assert recovered == accepted


def test_dependencies_must_be_accepted_and_remain_in_the_same_producer_scope() -> None:
    fixture = _fixture()
    authority = _authority(fixture["trusted_producer"])
    admission = _admission("query-parent", "query-child")

    async def scenario() -> tuple[Any, Any]:
        parent = await admission.submit(authority, _request(fixture["request"]))
        child_raw = dict(fixture["request"])
        child_raw["submission_key"] = "submission-child"
        child_raw["dependencies"] = [parent.query_id]
        child = await admission.submit(authority, _request(child_raw))
        return parent, child

    parent, child = asyncio.run(scenario())

    assert parent.status is TaskQueryStatus.ACCEPTED
    assert child.status is TaskQueryStatus.WAITING_DEPENDENCY


def test_dependency_graph_with_a_cycle_is_rejected() -> None:
    fixture = _fixture()
    authority = _authority(fixture["trusted_producer"])
    store = InMemoryTaskQueryStore()

    def record(query_id: str, request_raw: dict[str, Any]) -> TaskQueryRecord:
        request = _request(request_raw)
        digest = digest_json({"authority": authority.digest_fields(), "request": request.to_dict()})
        receipt = TaskQueryReceipt(
            query_id=query_id,
            producer_id=authority.producer_id,
            tenant_id=authority.tenant_id,
            authorization_subject_ref=authority.authorization_subject_ref,
            submission_key=request.submission_key,
            request_digest=digest,
            status=TaskQueryStatus.WAITING_DEPENDENCY,
        )
        return TaskQueryRecord(authority=authority, request=request, receipt=receipt)

    query_a_raw = dict(fixture["request"])
    query_a_raw["submission_key"] = "submission-a"
    query_a_raw["dependencies"] = ["query-b"]
    query_b_raw = dict(fixture["request"])
    query_b_raw["submission_key"] = "submission-b"
    query_b_raw["dependencies"] = ["query-a"]
    admission = TaskQueryAdmission(store, id_factory=lambda: "query-new")

    async def scenario() -> None:
        await store.accept(record("query-a", query_a_raw))
        await store.accept(record("query-b", query_b_raw))
        request_raw = dict(fixture["request"])
        request_raw["submission_key"] = "submission-new"
        request_raw["dependencies"] = ["query-a"]
        with pytest.raises(ContractValidationError, match="cycle"):
            await admission.submit(authority, _request(request_raw))

    asyncio.run(scenario())


def test_budget_round_trips_as_the_existing_versioned_run_budget() -> None:
    fixture = _fixture()

    request = _request(fixture["request"])

    assert isinstance(request.budget, RunBudget)
    assert request.budget.to_dict() == fixture["request"]["budget"]
