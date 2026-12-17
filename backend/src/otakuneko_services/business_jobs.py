"""Persistent business job service: create/claim/lease/progress/complete/fail/cancel."""

from __future__ import annotations

from collections.abc import Callable, Sequence
from datetime import datetime, timedelta
from typing import Any, cast
from uuid import uuid4

from otakuneko_services.context import require_scope
from otakuneko_services.contracts import (
    ServiceError,
    ServiceRequestContext,
    utc_now,
)

DEFAULT_LEASE_SECONDS = 300
TERMINAL_STATUSES = frozenset({"succeeded", "failed", "cancelled"})
CATALOG_MANAGE_SCOPE = "catalog.manage"
# Delegated (MCP / agent harness) identities never manage background jobs: a job
# is an operator-facing resource, not a model-facing one.
DELEGATED_AUTH_METHODS = frozenset({"mcp_oauth2", "internal_harness"})
_APP_LEVEL_JOB_PREFIXES = ("catalog.",)


class BusinessJobService:
    """Thin orchestration over a job repository supplied by composition.

    ``repository_factory`` receives an ``SqlExecutor`` and returns an object with
    the repository methods used below (see
    ``otakuneko_infrastructure.business_job_repository.BusinessJobRepository``).
    """

    def __init__(
        self,
        repositories: Any,
        repository_factory: Callable[[Any], Any],
        *,
        now: Callable[[], datetime] = utc_now,
    ) -> None:
        self._repositories = repositories
        self._repository_factory = repository_factory
        self._now = now

    # -- helpers ---------------------------------------------------------
    def _repo(self, executor: Any) -> Any:
        return self._repository_factory(executor)

    def _clock(self) -> tuple[str, datetime]:
        moment = self._now()
        return moment.isoformat(), moment

    def _get(self, repo: Any, job_id: str) -> dict[str, Any]:
        job = repo.get_job(job_id)
        if job is None:
            raise ServiceError("not_found")
        return cast(dict[str, Any], job)

    def _authorize(self, job: dict[str, Any], context: ServiceRequestContext | None) -> None:
        """Enforce job-management scope for an external caller context.

        ``context`` is ``None`` only for in-process callers (the owning service
        driving its own job); every HTTP/API surface must pass the caller
        context. Delegated (MCP/agent) identities are always rejected: they may
        not inspect or cancel background jobs. Application-level (``catalog.*``)
        jobs additionally require the catalog management scope, while other jobs
        are isolated by tenant and owner.
        """
        if context is None:
            return
        if context.auth_method in DELEGATED_AUTH_METHODS:
            raise ServiceError("permission_denied")
        tenant_id = job.get("tenant_id")
        if tenant_id is not None and str(tenant_id) != context.tenant_id:
            raise ServiceError("not_found")
        if self.is_app_level(job):
            require_scope(context, CATALOG_MANAGE_SCOPE)
            return
        owner_id = job.get("owner_id")
        if owner_id is not None:
            owners = {context.principal_id, context.authorization_subject_ref}
            if str(owner_id) not in owners:
                raise ServiceError("not_found")

    @staticmethod
    def is_app_level(job: dict[str, Any]) -> bool:
        job_kind = str(job.get("job_kind") or "")
        return job_kind.startswith(_APP_LEVEL_JOB_PREFIXES)

    # -- public API ------------------------------------------------------
    def create(
        self,
        *,
        job_kind: str,
        provider: str | None = None,
        payload: dict[str, Any] | None = None,
        tenant_id: str | None = None,
        owner_id: str | None = None,
        request_key: str | None = None,
        max_attempts: int = 3,
        job_id: str | None = None,
    ) -> dict[str, Any]:
        if not job_kind or len(job_kind) > 64:
            raise ServiceError("invalid_request")
        if max_attempts < 1:
            raise ServiceError("invalid_request")
        now, _ = self._clock()
        with self._repositories.transaction() as transaction:
            repo = self._repo(transaction.executor)
            active = repo.find_active_job(job_kind, provider)
            if active is not None:
                raise ServiceError("job_already_running")
            try:
                return cast(
                    dict[str, Any],
                    repo.create_job(
                        job_id=job_id or str(uuid4()),
                        job_kind=job_kind,
                        provider=provider,
                        payload=dict(payload or {}),
                        tenant_id=tenant_id,
                        owner_id=owner_id,
                        request_key=request_key,
                        max_attempts=max_attempts,
                        now=now,
                    ),
                )
            except Exception as error:
                if getattr(error, "code", None) == "job_already_running":
                    raise ServiceError("job_already_running") from error
                raise

    def get(self, job_id: str, *, context: ServiceRequestContext | None = None) -> dict[str, Any]:
        with self._repositories.transaction() as transaction:
            job = self._get(self._repo(transaction.executor), job_id)
        self._authorize(job, context)
        return job

    def find_by_request_key(
        self,
        request_key: str,
        *,
        job_kind: str | None = None,
        provider: str | None = None,
    ) -> dict[str, Any] | None:
        """Return the newest job created with this idempotency key, if any."""
        if not request_key:
            return None
        with self._repositories.transaction() as transaction:
            return cast(
                dict[str, Any] | None,
                self._repo(transaction.executor).get_job_by_request_key(
                    request_key, job_kind=job_kind, provider=provider
                ),
            )

    def list(
        self,
        *,
        status: str | None = None,
        job_kind: str | None = None,
        provider: str | None = None,
        limit: int = 50,
    ) -> list[dict[str, Any]]:
        if limit < 1:
            limit = 1
        if limit > 200:
            limit = 200
        with self._repositories.transaction() as transaction:
            return cast(
                list[dict[str, Any]],
                self._repo(transaction.executor).list_jobs(
                    status=status, job_kind=job_kind, provider=provider, limit=limit
                ),
            )

    def claim(
        self,
        job_id: str,
        *,
        lease_owner: str,
        lease_seconds: int = DEFAULT_LEASE_SECONDS,
    ) -> dict[str, Any]:
        if not lease_owner or lease_seconds < 1:
            raise ServiceError("invalid_request")
        now, moment = self._clock()
        lease_expires_at = (moment + timedelta(seconds=lease_seconds)).isoformat()
        with self._repositories.transaction() as transaction:
            repo = self._repo(transaction.executor)
            job = self._get(repo, job_id)
            if job["status"] in TERMINAL_STATUSES:
                raise ServiceError("conflict")
            attempt = int(job.get("attempt") or 0)
            max_attempts = int(job.get("max_attempts") or 1)
            if attempt >= max_attempts:
                repo.fail_stale_job(
                    job_id,
                    error_code="max_attempts_exceeded",
                    now=now,
                )
                raise ServiceError("conflict")
            claimed = repo.claim_job(
                job_id,
                lease_owner=lease_owner,
                lease_expires_at=lease_expires_at,
                now=now,
            )
            if claimed is None:
                raise ServiceError("conflict")
            return cast(dict[str, Any], claimed)

    def update_progress(
        self,
        job_id: str,
        *,
        phase: str | None = None,
        progress: dict[str, Any] | None = None,
        lease_owner: str | None = None,
        lease_seconds: int = DEFAULT_LEASE_SECONDS,
    ) -> dict[str, Any]:
        moment = self._now()
        now = moment.isoformat()
        lease_expires_at = (
            (moment + timedelta(seconds=max(1, lease_seconds))).isoformat()
            if lease_owner is not None
            else None
        )
        with self._repositories.transaction() as transaction:
            repo = self._repo(transaction.executor)
            current = self._get(repo, job_id)
            if current["status"] in TERMINAL_STATUSES:
                raise ServiceError("conflict")
            updated = repo.update_job_progress(
                job_id,
                phase=phase,
                progress=progress,
                now=now,
                lease_owner=lease_owner,
                lease_expires_at=lease_expires_at,
            )
            if updated is None:
                raise ServiceError("conflict")
            return cast(dict[str, Any], updated)

    def complete(
        self,
        job_id: str,
        result: dict[str, Any] | None = None,
        *,
        lease_owner: str | None = None,
    ) -> dict[str, Any]:
        now, _ = self._clock()
        with self._repositories.transaction() as transaction:
            repo = self._repo(transaction.executor)
            current = self._get(repo, job_id)
            if current["status"] in TERMINAL_STATUSES:
                raise ServiceError("conflict")
            completed = repo.complete_job(job_id, result=result, now=now, lease_owner=lease_owner)
            if completed is None:
                raise ServiceError("conflict")
            return cast(dict[str, Any], completed)

    def fail(
        self, job_id: str, error_code: str, *, lease_owner: str | None = None
    ) -> dict[str, Any]:
        if not error_code:
            raise ServiceError("invalid_request")
        now, _ = self._clock()
        with self._repositories.transaction() as transaction:
            repo = self._repo(transaction.executor)
            current = self._get(repo, job_id)
            if current["status"] in TERMINAL_STATUSES:
                return current
            failed = repo.fail_job(job_id, error_code=error_code, now=now, lease_owner=lease_owner)
            if failed is None:
                raise ServiceError("conflict")
            return cast(dict[str, Any], failed)

    def cancel(
        self, job_id: str, *, context: ServiceRequestContext | None = None
    ) -> dict[str, Any]:
        now, _ = self._clock()
        with self._repositories.transaction() as transaction:
            repo = self._repo(transaction.executor)
            current = self._get(repo, job_id)
            self._authorize(current, context)
            if current["status"] == "cancelled":
                return current
            if current["status"] in TERMINAL_STATUSES:
                raise ServiceError("conflict")
            cancelled = repo.cancel_job(job_id, now=now)
            if cancelled is None:
                raise ServiceError("conflict")
            return cast(dict[str, Any], cancelled)

    def recover_stale(self, *, now: datetime | None = None) -> Sequence[dict[str, Any]]:
        """Requeue (or fail) running jobs whose lease expired; returns updated rows."""
        moment = now or self._now()
        now_iso = moment.isoformat()
        recovered: list[dict[str, Any]] = []
        with self._repositories.transaction() as transaction:
            repo = self._repo(transaction.executor)
            for job in repo.stale_running_jobs(now=now_iso):
                attempt = int(job.get("attempt") or 0)
                max_attempts = int(job.get("max_attempts") or 1)
                if attempt >= max_attempts:
                    updated = repo.fail_stale_job(
                        job["job_id"], error_code="lease_expired", now=now_iso
                    )
                else:
                    updated = repo.requeue_stale_job(job["job_id"], now=now_iso)
                if updated is not None:
                    recovered.append(updated)
        return recovered


__all__ = [
    "BusinessJobService",
    "CATALOG_MANAGE_SCOPE",
    "DEFAULT_LEASE_SECONDS",
    "DELEGATED_AUTH_METHODS",
    "TERMINAL_STATUSES",
]
