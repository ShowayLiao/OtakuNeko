"""Core consumer for trusted Task Query admission and acknowledgement recovery."""

from __future__ import annotations

from collections.abc import Callable
from uuid import uuid4

from harness_core.contracts.codec import ContractValidationError, digest_json, require_non_empty_str
from harness_core.contracts.task_query import (
    TaskQueryAuthority,
    TaskQueryConflictError,
    TaskQueryReceipt,
    TaskQueryRecord,
    TaskQueryRequest,
    TaskQueryStatus,
)
from harness_core.ports.task_query import TaskQueryPort


class TaskQueryAdmission:
    """Accepts query envelopes without creating a Session or Run."""

    def __init__(
        self,
        store: TaskQueryPort,
        *,
        queue_capacity: int = 100,
        id_factory: Callable[[], str] | None = None,
    ) -> None:
        if (
            isinstance(queue_capacity, bool)
            or not isinstance(queue_capacity, int)
            or queue_capacity < 0
        ):
            raise ContractValidationError("queue_capacity must be a non-negative integer")
        self._store = store
        self._queue_capacity = queue_capacity
        self._id_factory = id_factory or (lambda: str(uuid4()))

    async def submit(
        self,
        authority: TaskQueryAuthority,
        request: TaskQueryRequest,
    ) -> TaskQueryReceipt:
        scope_key = authority.scope_key(request.submission_key)
        request_digest = digest_json(
            {"authority": authority.digest_fields(), "request": request.to_dict()}
        )

        existing = await self._store.get_by_submission(scope_key)
        if existing is not None:
            if existing.receipt.request_digest != request_digest:
                raise TaskQueryConflictError(
                    "submission key was already used for different content"
                )
            return existing.receipt

        query_id = require_non_empty_str(self._id_factory(), "query_id")
        if await self._store.get_by_id(query_id) is not None:
            raise TaskQueryConflictError("generated query_id is already in use")
        await self._validate_dependencies(authority, query_id, request.dependencies)

        receipt = TaskQueryReceipt(
            query_id=query_id,
            producer_id=authority.producer_id,
            tenant_id=authority.tenant_id,
            authorization_subject_ref=authority.authorization_subject_ref,
            submission_key=request.submission_key,
            request_digest=request_digest,
            status=(
                TaskQueryStatus.WAITING_DEPENDENCY
                if request.dependencies
                else TaskQueryStatus.ACCEPTED
            ),
        )
        record = TaskQueryRecord(authority=authority, request=request, receipt=receipt)
        return (await self._store.accept(record, queue_capacity=self._queue_capacity)).receipt

    async def get_by_submission(
        self,
        authority: TaskQueryAuthority,
        submission_key: str,
    ) -> TaskQueryReceipt | None:
        record = await self._store.get_by_submission(authority.scope_key(submission_key))
        if record is None or record.authority.digest_fields() != authority.digest_fields():
            return None
        return record.receipt

    async def _validate_dependencies(
        self,
        authority: TaskQueryAuthority,
        query_id: str,
        dependencies: tuple[str, ...],
    ) -> None:
        expected_scope = (
            authority.tenant_id,
            authority.producer_id,
            authority.authorization_subject_ref,
        )
        visited: set[str] = set()
        visiting: set[str] = set()
        pending = [(dependency_id, False) for dependency_id in dependencies]
        while pending:
            dependency_id, exiting = pending.pop()
            if exiting:
                visiting.remove(dependency_id)
                visited.add(dependency_id)
                continue
            if dependency_id == query_id:
                raise ContractValidationError("Task Query dependency cycle is not allowed")
            if dependency_id in visiting:
                raise ContractValidationError("Task Query dependency cycle is not allowed")
            if dependency_id in visited:
                continue
            dependency = await self._store.get_by_id(dependency_id)
            if dependency is None:
                raise ContractValidationError("dependencies must reference accepted Task Queries")
            dependency_scope = (
                dependency.authority.tenant_id,
                dependency.authority.producer_id,
                dependency.authority.authorization_subject_ref,
            )
            if dependency_scope != expected_scope:
                raise ContractValidationError(
                    "dependency is outside the producer authorization scope"
                )
            visiting.add(dependency_id)
            pending.append((dependency_id, True))
            pending.extend(
                (child_id, False) for child_id in reversed(dependency.request.dependencies)
            )


__all__ = ["TaskQueryAdmission"]
