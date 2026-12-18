"""Security tests for Task Query authority and dependency boundaries."""

from __future__ import annotations

import asyncio
import json
from pathlib import Path
from typing import Any

import pytest

from harness_adapters.state.inmemory import InMemoryTaskQueryStore
from harness_core.contracts.codec import ContractValidationError
from harness_core.contracts.execution import AuthorityFieldError
from harness_core.contracts.task_query import (
    TaskQueryAuthority,
    TaskQueryConflictError,
    TaskQueryRequest,
)
from harness_core.runtime.task_query import TaskQueryAdmission

FIXTURE = Path(__file__).resolve().parents[1] / "fixtures" / "contracts" / "task_query_v1.json"


def _fixture() -> dict[str, Any]:
    return json.loads(FIXTURE.read_text(encoding="utf-8"))


def _request(raw: dict[str, Any]) -> TaskQueryRequest:
    return TaskQueryRequest.from_dict(raw)


def _authority(data: dict[str, Any]) -> TaskQueryAuthority:
    return TaskQueryAuthority(**data)


def test_request_cannot_supply_identity_session_or_nested_authority_fields() -> None:
    request = _fixture()["request"]
    for forged in (
        {**request, "principal_id": "attacker"},
        {**request, "input_ref": {"kind": "input", "tenant_id": "tenant-2"}},
        {
            **request,
            "input_ref": {"kind": "input", "nested": {"authorization_subject_ref": "other"}},
        },
    ):
        with pytest.raises(AuthorityFieldError):
            _request(forged)

    with pytest.raises(ContractValidationError):
        _request({**request, "session_id": "forged-session"})


def test_task_query_authority_uses_valid_actor_subject_and_delegation_binding() -> None:
    base = _fixture()["trusted_producer"]

    with pytest.raises(ContractValidationError):
        _authority(
            {
                **base,
                "principal_id": "actor-2",
                "authorization_subject_ref": "user-1",
                "delegation_ref": None,
            }
        )

    with pytest.raises(ContractValidationError):
        _authority(
            {
                **base,
                "principal_id": "service-1",
                "principal_kind": "system",
                "authorization_subject_ref": "user-1",
                "delegation_ref": None,
            }
        )


def test_unknown_and_self_dependencies_are_rejected() -> None:
    fixture = _fixture()
    authority = _authority(fixture["trusted_producer"])
    admission = TaskQueryAdmission(InMemoryTaskQueryStore(), id_factory=lambda: "query-self")

    async def scenario() -> None:
        unknown = dict(fixture["request"])
        unknown["dependencies"] = ["query-missing"]
        with pytest.raises(ContractValidationError):
            await admission.submit(authority, _request(unknown))

        self_reference = dict(fixture["request"])
        self_reference["dependencies"] = ["query-self"]
        with pytest.raises(ContractValidationError):
            await admission.submit(authority, _request(self_reference))

    asyncio.run(scenario())


def test_dependency_from_another_producer_domain_is_rejected() -> None:
    fixture = _fixture()
    original_authority = _authority(fixture["trusted_producer"])
    other_domains = (
        _authority({**fixture["trusted_producer"], "producer_id": "other-producer"}),
        _authority({**fixture["trusted_producer"], "tenant_id": "tenant-2"}),
    )
    ids = iter(("query-original", "query-other-producer", "query-other-tenant"))
    admission = TaskQueryAdmission(InMemoryTaskQueryStore(), id_factory=lambda: next(ids))

    async def scenario() -> None:
        accepted = await admission.submit(original_authority, _request(fixture["request"]))
        for index, other_domain in enumerate(other_domains):
            dependent = dict(fixture["request"])
            dependent["submission_key"] = f"submission-cross-domain-{index}"
            dependent["dependencies"] = [accepted.query_id]
            with pytest.raises(ContractValidationError):
                await admission.submit(other_domain, _request(dependent))

    asyncio.run(scenario())


def test_actor_change_cannot_reuse_the_same_authorized_subject_submission_key() -> None:
    fixture = _fixture()
    original = _authority(fixture["trusted_producer"])
    delegated_actor = _authority(
        {
            **fixture["trusted_producer"],
            "principal_id": "service-1",
            "principal_kind": "system",
            "delegation_ref": "delegation-1",
        }
    )
    ids = iter(("query-original", "query-should-not-be-created"))
    admission = TaskQueryAdmission(InMemoryTaskQueryStore(), id_factory=lambda: next(ids))
    request = _request(fixture["request"])

    async def scenario() -> None:
        await admission.submit(original, request)
        with pytest.raises(TaskQueryConflictError):
            await admission.submit(delegated_actor, request)

    asyncio.run(scenario())


def test_receipt_lookup_requires_the_accepted_actor_delegation_and_auth_version() -> None:
    fixture = _fixture()
    base = fixture["trusted_producer"]
    accepted_authority = _authority(
        {
            **base,
            "principal_id": "service-1",
            "principal_kind": "system",
            "delegation_ref": "delegation-1",
        }
    )
    changed_authorities = (
        _authority(
            {
                **base,
                "principal_id": "service-2",
                "principal_kind": "system",
                "delegation_ref": "delegation-1",
            }
        ),
        _authority(
            {
                **base,
                "principal_id": "service-1",
                "principal_kind": "system",
                "delegation_ref": "delegation-2",
            }
        ),
        _authority(
            {
                **base,
                "principal_id": "service-1",
                "principal_kind": "system",
                "delegation_ref": "delegation-1",
                "authorization_version": "authorization-v2",
            }
        ),
    )
    admission = TaskQueryAdmission(InMemoryTaskQueryStore(), id_factory=lambda: "query-authorized")
    request = _request(fixture["request"])

    async def scenario() -> None:
        await admission.submit(accepted_authority, request)
        assert (
            await admission.get_by_submission(accepted_authority, request.submission_key)
            is not None
        )
        for changed_authority in changed_authorities:
            assert (
                await admission.get_by_submission(changed_authority, request.submission_key) is None
            )
            with pytest.raises(TaskQueryConflictError):
                await admission.submit(changed_authority, request)

    asyncio.run(scenario())
