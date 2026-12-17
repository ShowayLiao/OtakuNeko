"""Archive dataset lifecycle: trusted download, streaming build, atomic activation.

The service never writes business-database SQL itself: persistence is injected by
composition so that this module stays free of infrastructure imports.
"""

from __future__ import annotations

import asyncio
import hashlib
import json
import logging
import os
import re
import shutil
import uuid
from collections.abc import Callable, Iterable
from contextlib import suppress
from dataclasses import dataclass
from datetime import datetime
from pathlib import Path
from typing import Any
from urllib.parse import urljoin, urlparse

import httpx

from otakuneko_services.business_jobs import (
    CATALOG_MANAGE_SCOPE,
    BusinessJobService,
)
from otakuneko_services.context import require_scope
from otakuneko_services.contracts import ServiceError, ServiceRequestContext, utc_now

LOGGER = logging.getLogger(__name__)

DEFAULT_SOURCE_ID = "bangumi.archive"
DEFAULT_JOB_KIND = "catalog.dataset.install"
MANAGE_SCOPE = CATALOG_MANAGE_SCOPE
# The official Bangumi "Archive" release channel publishes a rolling GitHub
# release whose asset list is mirrored into ``aux/latest.json`` (verified
# 2026-11-24; see the P3 archive lifecycle report). The manifest entry carries
# the asset download URL plus its GitHub ``sha256:`` digest, so the backend can
# discover a downloadable release without any operator configuration.
DEFAULT_RELEASE_MANIFEST_URL = (
    "https://raw.githubusercontent.com/bangumi/Archive/master/aux/latest.json"
)
# Mirrors ``otakuneko_backend.config.DEFAULT_ARCHIVE_TRUSTED_HOSTS``; kept here
# so the service and the provider settings validator work without importing the
# backend layer. ``release-assets.githubusercontent.com`` is the GitHub release
# CDN that asset URLs redirect to (verified 2026-11-30).
DEFAULT_TRUSTED_HOSTS = frozenset(
    {
        "bangumi.github.io",
        "github.com",
        "objects.githubusercontent.com",
        "raw.githubusercontent.com",
        "release-assets.githubusercontent.com",
    }
)
DEFAULT_MAX_DOWNLOAD_BYTES = 2 * 1024 * 1024 * 1024
DEFAULT_MAX_RELEASE_MANIFEST_BYTES = 64 * 1024
DEFAULT_MIN_FREE_BYTES = 256 * 1024 * 1024
DEFAULT_DOWNLOAD_TIMEOUT_SECONDS = 120.0
DEFAULT_MAX_REDIRECTS = 3
DEFAULT_LEASE_SECONDS = 300
DEFAULT_IDLE_WAIT_SECONDS = 10.0
READ_CHUNK_SIZE = 1024 * 1024
PROGRESS_INTERVAL_BYTES = 4 * 1024 * 1024
PENDING_CLEANUP_MARKER = ".pending-cleanup"
INDEX_FILENAME = "index.sqlite3"
_RELEASE_ASSET_PATTERN = re.compile(
    r"^dump-(?P<version>[0-9]{4}-[0-9]{2}-[0-9]{2}\.[0-9]{6}Z)\.zip$"
)
_SHA256_PATTERN = re.compile(r"[0-9a-f]{64}")
_TERMINAL_STATUSES = frozenset({"succeeded", "failed", "cancelled"})
_VERSION_PATTERN = re.compile(r"^[0-9A-Za-z][0-9A-Za-z._-]{0,127}$")
_REDIRECT_STATUSES = frozenset({301, 302, 303, 307, 308})
_BUILDING_STATUSES = frozenset({"staged", "building"})


@dataclass(frozen=True, slots=True)
class ArchiveSource:
    """One configured offline-archive catalog source."""

    source_id: str
    provider: str
    label: str = ""
    kind: str = "offline_archive"
    archive_url: str | None = None
    enabled: bool = True

    def as_summary(self) -> dict[str, Any]:
        return {
            "source_id": self.source_id,
            "provider": self.provider,
            "label": self.label or self.source_id,
            "kind": self.kind,
            "enabled": self.enabled,
        }


@dataclass(frozen=True, slots=True)
class ArchiveRelease:
    """One discovered upstream archive release (publisher-defined version)."""

    version: str
    archive_url: str
    checksum: str
    name: str = ""
    size: int | None = None
    released_at: str | None = None
    manifest_url: str | None = None
    checksum_source: str = "release_manifest"

    def as_summary(self) -> dict[str, Any]:
        return {
            "version": self.version,
            "name": self.name,
            "size": self.size,
            "released_at": self.released_at,
            "checksum": self.checksum,
            "checksum_source": self.checksum_source,
            "archive_url": self.archive_url,
            "manifest_url": self.manifest_url,
        }


def _release_version(name: str, checksum: str) -> str:
    """Derive a stable dataset version from the published asset name.

    The official asset names embed the export timestamp (``dump-<stamp>.zip``);
    when an upstream uses another naming scheme the content digest prefix is
    used instead and the summary marks the version as digest-derived rather
    than pretending it is an official release number.
    """
    match = _RELEASE_ASSET_PATTERN.match(name)
    if match is not None:
        return _validate_version(match.group("version"))
    return checksum[:16]


def _manifest_release(payload: Any, manifest_url: str, max_bytes: int) -> ArchiveRelease:
    """Parse the trusted release manifest entry; raise on anything unexpected."""
    if not isinstance(payload, dict):
        raise ServiceError("archive_release_unavailable")
    archive_url = payload.get("browser_download_url")
    digest = payload.get("digest")
    name = payload.get("name") or ""
    if not isinstance(archive_url, str) or not isinstance(digest, str):
        raise ServiceError("archive_release_unavailable")
    token = digest.lower().removeprefix("sha256:")
    if not _SHA256_PATTERN.fullmatch(token):
        raise ServiceError("archive_release_unavailable")
    if not isinstance(name, str):
        raise ServiceError("archive_release_unavailable")
    size = payload.get("size")
    size_value = int(size) if isinstance(size, int) and size > 0 else None
    if size_value is not None and size_value > max_bytes:
        raise ServiceError("payload_too_large")
    released_at = payload.get("created_at")
    return ArchiveRelease(
        version=_release_version(name, token),
        archive_url=archive_url,
        checksum=token,
        name=name,
        size=size_value,
        released_at=released_at if isinstance(released_at, str) else None,
        manifest_url=manifest_url,
    )


def _validate_version(version: str) -> str:
    if not isinstance(version, str) or not _VERSION_PATTERN.fullmatch(version):
        raise ServiceError("invalid_request")
    if ".." in version:
        raise ServiceError("invalid_request")
    return version


def _stats_dict(stats: Any) -> dict[str, Any]:
    factory = getattr(stats, "as_dict", None)
    if callable(factory):
        result = factory()
        if isinstance(result, dict):
            return dict(result)
    return {
        "subject_count": int(getattr(stats, "subject_count", 0) or 0),
        "episode_count": int(getattr(stats, "episode_count", 0) or 0),
        "record_count": int(getattr(stats, "record_count", 0) or 0),
        "skipped_records": int(getattr(stats, "skipped_records", 0) or 0),
        "failed_records": int(getattr(stats, "failed_records", 0) or 0),
    }


class ArchiveDatasetService:
    """Install, activate, cancel and inspect offline archive datasets.

    Collaborators are injected by composition:

    * ``jobs``: :class:`otakuneko_services.business_jobs.BusinessJobService`
    * ``lookup``: object exposing ``set_active(index_path)`` and
      ``active_index_path`` (the ``CatalogLookup`` adapter)
    * ``import_archive_zip``: streaming importer
      (``otakuneko_infrastructure.archive_index.import_archive_zip``)
    * ``reader_factory``: callable ``(index_path) -> reader`` used to verify a
      freshly built index (``ArchiveIndexReader``)
    * ``dataset_repository_factory``: callable ``(executor) -> repository``
      (``CatalogDatasetRepository``)
    """

    def __init__(
        self,
        repositories: Any,
        jobs: BusinessJobService,
        data_root: str | Path,
        *,
        lookup: Any,
        import_archive_zip: Callable[..., Any],
        reader_factory: Callable[[Path], Any] | None = None,
        dataset_repository_factory: Callable[[Any], Any],
        sources: Iterable[ArchiveSource] | None = None,
        source_id: str = DEFAULT_SOURCE_ID,
        job_kind: str = DEFAULT_JOB_KIND,
        trusted_archive_hosts: frozenset[str] = DEFAULT_TRUSTED_HOSTS,
        max_download_bytes: int = DEFAULT_MAX_DOWNLOAD_BYTES,
        min_free_bytes: int = DEFAULT_MIN_FREE_BYTES,
        download_timeout_seconds: float = DEFAULT_DOWNLOAD_TIMEOUT_SECONDS,
        max_redirects: int = DEFAULT_MAX_REDIRECTS,
        checksum_required: bool = False,
        http_client_factory: Callable[[], Any] | None = None,
        batch_size: int = 1000,
        lease_seconds: int = DEFAULT_LEASE_SECONDS,
        default_archive_url: str | None = None,
        release_manifest_url: str | None = DEFAULT_RELEASE_MANIFEST_URL,
        release_discovery_enabled: bool = True,
        manifest_max_bytes: int = DEFAULT_MAX_RELEASE_MANIFEST_BYTES,
        idle_wait_seconds: float = DEFAULT_IDLE_WAIT_SECONDS,
        lookup_source_id: str = DEFAULT_SOURCE_ID,
        now: Callable[[], datetime] = utc_now,
    ) -> None:
        self._repositories = repositories
        self._jobs = jobs
        self._data_root = Path(data_root).resolve()
        self._lookup = lookup
        self._import_archive_zip = import_archive_zip
        self._reader_factory = reader_factory
        self._dataset_repository_factory = dataset_repository_factory
        self._job_kind = job_kind
        self._trusted_hosts = frozenset(host.lower().rstrip(".") for host in trusted_archive_hosts)
        self._max_download_bytes = int(max_download_bytes)
        self._min_free_bytes = int(min_free_bytes)
        self._download_timeout = float(download_timeout_seconds)
        self._max_redirects = int(max_redirects)
        self._checksum_required = bool(checksum_required)
        self._http_client_factory = http_client_factory
        self._batch_size = max(1, int(batch_size))
        self._lease_seconds = max(1, int(lease_seconds))
        self._release_manifest_url = release_manifest_url
        self._release_discovery_enabled = bool(release_discovery_enabled)
        self._manifest_max_bytes = max(1024, int(manifest_max_bytes))
        self._idle_wait_seconds = max(0.0, float(idle_wait_seconds))
        self._lookup_source_id = lookup_source_id
        self._now = now
        configured = (
            list(sources)
            if sources is not None
            else [
                ArchiveSource(
                    source_id=source_id,
                    provider="bangumi",
                    label="Bangumi Archive",
                    archive_url=default_archive_url,
                )
            ]
        )
        self._sources = {source.source_id: source for source in configured}
        self._tasks: dict[str, asyncio.Task[Any]] = {}
        self._cancel_requested: set[str] = set()
        self._lease_owners: dict[str, str] = {}

    # ------------------------------------------------------------------
    # job bookkeeping helpers
    # ------------------------------------------------------------------
    def _dataset_repo(self, executor: Any) -> Any:
        return self._dataset_repository_factory(executor)

    def _source(self, source_id: str) -> ArchiveSource:
        source = self._sources.get(source_id)
        if source is None:
            raise ServiceError("not_found")
        return source

    def _require_manage(self, context: ServiceRequestContext) -> None:
        require_scope(context, MANAGE_SCOPE)

    def _lease_owner(self, job_id: str) -> str:
        return f"archive-dataset:{job_id}:{uuid.uuid4().hex}"

    def _record_progress(
        self,
        job_id: str,
        lease_owner: str,
        phase: str,
        progress: dict[str, Any] | None = None,
    ) -> None:
        payload = {"phase": phase, **(progress or {})}
        with suppress(ServiceError):
            self._jobs.update_progress(
                job_id,
                phase=phase,
                progress=payload,
                lease_owner=lease_owner,
                lease_seconds=self._lease_seconds,
            )

    def _mark_failed(self, job_id: str, error_code: str) -> None:
        try:
            current = self._jobs.get(job_id)
            if current["status"] in _TERMINAL_STATUSES:
                return
            self._jobs.fail(job_id, error_code, lease_owner=self._lease_owners.get(job_id))
        except ServiceError:
            LOGGER.debug("could not mark archive dataset job %s failed", job_id)

    def _mark_cancelled(self, job_id: str) -> None:
        try:
            current = self._jobs.get(job_id)
            if current["status"] in _TERMINAL_STATUSES:
                return
            self._jobs.cancel(job_id)
        except ServiceError:
            LOGGER.debug("could not mark archive dataset job %s cancelled", job_id)

    def _mark_dataset_failed(self, dataset_id: str | None, error_code: str) -> None:
        if dataset_id is None:
            return
        now = self._now().isoformat()
        try:
            with self._repositories.transaction() as transaction:
                repo = self._dataset_repo(transaction.executor)
                current = repo.get_dataset(dataset_id)
                if current is None or current["status"] == "active":
                    return
                repo.update_dataset(
                    dataset_id,
                    status="failed",
                    error_code=error_code,
                    error_present=True,
                    now=now,
                )
        except Exception:  # pragma: no cover - best effort bookkeeping
            LOGGER.exception("could not mark archive dataset %s failed", dataset_id)

    def _create_or_reuse_job(
        self,
        context: ServiceRequestContext,
        source: ArchiveSource,
        payload: dict[str, Any],
        *,
        request_key: str | None,
    ) -> dict[str, Any]:
        """Create the install job, or replay a previous one for the same key."""
        if request_key:
            existing = self._jobs.find_by_request_key(
                request_key, job_kind=self._job_kind, provider=source.provider
            )
            if existing is not None:
                stored = existing.get("payload")
                stored = stored if isinstance(stored, dict) else {}
                compared = [
                    key
                    for key in ("source_id", "version", "archive_url", "archive_path")
                    if key in payload and key in stored
                ]
                if any(stored[key] != payload[key] for key in compared):
                    raise ServiceError("request_key_reused")
                return existing
        return self._jobs.create(
            job_kind=self._job_kind,
            provider=source.provider,
            payload=payload,
            tenant_id=context.tenant_id,
            owner_id=_uuid_or_none(context.principal_id),
            request_key=request_key,
        )

    # ------------------------------------------------------------------
    # trusted release discovery (P3.1)
    # ------------------------------------------------------------------
    def _client(self) -> Any:
        timeout = httpx.Timeout(self._download_timeout, connect=min(15.0, self._download_timeout))
        factory = self._http_client_factory
        return (
            factory()
            if factory is not None
            else httpx.AsyncClient(follow_redirects=False, timeout=timeout)
        )

    async def _discover_release(self) -> ArchiveRelease:
        """Read the maintained release manifest and derive one fetchable release."""
        manifest_url = self._release_manifest_url
        if not self._release_discovery_enabled or not manifest_url:
            raise ServiceError("archive_release_unavailable")
        try:
            self._validate_archive_url(manifest_url)
        except ServiceError as error:
            raise ServiceError("archive_release_unavailable") from error
        timeout = httpx.Timeout(self._download_timeout, connect=min(15.0, self._download_timeout))
        async with self._client() as client:
            try:
                response = await client.get(
                    manifest_url, headers={"accept": "application/json"}, timeout=timeout
                )
            except httpx.HTTPError as error:
                raise ServiceError("archive_release_unavailable") from error
            if response.status_code != 200:
                raise ServiceError("archive_release_unavailable")
            content = response.content[: self._manifest_max_bytes + 1]
        if len(content) > self._manifest_max_bytes:
            raise ServiceError("archive_release_unavailable")
        try:
            payload = json.loads(content.decode("utf-8"))
        except (UnicodeDecodeError, ValueError) as error:
            raise ServiceError("archive_release_unavailable") from error
        release = _manifest_release(payload, manifest_url, self._max_download_bytes)
        try:
            self._validate_archive_url(release.archive_url)
        except ServiceError as error:
            raise ServiceError("archive_release_unavailable") from error
        return release

    # ------------------------------------------------------------------
    # public management API
    # ------------------------------------------------------------------
    async def install(
        self,
        context: ServiceRequestContext,
        source_id: str = DEFAULT_SOURCE_ID,
        *,
        request_key: str | None = None,
        version: str | None = None,
        archive_url: str | None = None,
    ) -> dict[str, Any]:
        """Queue an install; without a URL the trusted release channel is used.

        When neither the request nor the configured source provides an archive
        URL the backend discovers the current release from the maintained
        release manifest. A discovery failure surfaces as
        ``archive_release_unavailable`` instead of inventing a version or
        reporting success.
        """
        self._require_manage(context)
        source = self._source(source_id)
        if not source.enabled:
            raise ServiceError("unsupported")
        if request_key is not None and (
            not isinstance(request_key, str) or not 1 <= len(request_key) <= 256
        ):
            raise ServiceError("invalid_request")
        if version is not None:
            _validate_version(version)
        release: ArchiveRelease | None = None
        if archive_url is None:
            archive_url = source.archive_url
        if archive_url is None:
            release = await self._discover_release()
            archive_url = release.archive_url
            if version is None:
                version = release.version
        if not isinstance(archive_url, str) or len(archive_url) > 2048:
            raise ServiceError("invalid_request")
        self._validate_archive_url(archive_url)
        if version is not None:
            _validate_version(version)
        payload: dict[str, Any] = {
            "source_id": source_id,
            "version": version,
            "archive_url": archive_url,
        }
        if release is not None:
            payload["release"] = release.as_summary()
            payload["expected_checksum"] = release.checksum
            payload["expected_size"] = release.size
        job = self._create_or_reuse_job(context, source, payload, request_key=request_key)
        if job.get("status") == "queued" and job["job_id"] not in self._tasks:
            self._schedule(job["job_id"], payload)
        return job

    async def install_from_path(
        self,
        context: ServiceRequestContext,
        archive_path: str | Path,
        *,
        source_id: str = DEFAULT_SOURCE_ID,
        version: str | None = None,
        request_key: str | None = None,
    ) -> dict[str, Any]:
        self._require_manage(context)
        source = self._source(source_id)
        if not source.enabled:
            raise ServiceError("unsupported")
        if version is not None:
            _validate_version(version)
        path = Path(archive_path)
        if not path.is_file():
            raise ServiceError("invalid_request")
        if request_key is not None and (
            not isinstance(request_key, str) or not 1 <= len(request_key) <= 256
        ):
            raise ServiceError("invalid_request")
        payload: dict[str, Any] = {
            "source_id": source_id,
            "version": version,
            "archive_path": str(path.resolve()),
        }
        job = self._create_or_reuse_job(context, source, payload, request_key=request_key)
        if job.get("status") == "queued" and job["job_id"] not in self._tasks:
            await self._run_job(job["job_id"], payload)
        return self._jobs.get(job["job_id"])

    async def wait_job(self, job_id: str, *, timeout: float | None = None) -> dict[str, Any]:
        task = self._tasks.get(job_id)
        if task is not None:
            with suppress(asyncio.CancelledError, TimeoutError, Exception):
                await asyncio.wait_for(asyncio.shield(task), timeout)
        return self._jobs.get(job_id)

    async def cancel(
        self, job_id: str, *, context: ServiceRequestContext | None = None
    ) -> dict[str, Any]:
        """Cancel one install job; ``context`` enforces job-management scope."""
        job = self._jobs.cancel(job_id, context=context)
        task = self._tasks.get(job_id)
        if task is not None and not task.done():
            self._cancel_requested.add(job_id)
            task.cancel()
            with suppress(asyncio.CancelledError, Exception):
                await task
        with suppress(ServiceError):
            return self._jobs.get(job_id)
        return job

    async def recover(self) -> list[dict[str, Any]]:
        """Restart-safe recovery for jobs, interrupted builds and cleanup.

        Stale running jobs are requeued or failed by lease expiry, so a crash
        never leaves a job displayed as running forever. Half-built dataset rows
        whose job no longer exists are failed explicitly, leftover cleanup
        markers are retried and the active index pointer is restored.
        """
        recovered = self._jobs.recover_stale(now=self._now())
        scheduled: list[dict[str, Any]] = []
        for job in recovered:
            if job.get("job_kind") != self._job_kind:
                continue
            if job["status"] != "queued":
                continue
            payload = job.get("payload") or {}
            if not isinstance(payload, dict):
                continue
            if job["job_id"] in self._tasks:
                continue
            self._schedule(job["job_id"], payload)
            scheduled.append(job)
        self._reconcile_interrupted_datasets()
        self.cleanup_pending()
        self.load_active()
        return scheduled

    def _reconcile_interrupted_datasets(self) -> None:
        """Fail staged/building rows that no live job owns any more."""
        now = self._now().isoformat()
        with self._repositories.transaction() as transaction:
            repo = self._dataset_repo(transaction.executor)
            for source in self._sources.values():
                live_versions = {
                    payload["version"]
                    for job in self._jobs.list(
                        job_kind=self._job_kind, provider=source.provider, limit=50
                    )
                    if job.get("status") not in _TERMINAL_STATUSES
                    for payload in [job.get("payload")]
                    if isinstance(payload, dict) and isinstance(payload.get("version"), str)
                }
                for row in repo.list_datasets(source_id=source.source_id, limit=200):
                    if row["status"] not in _BUILDING_STATUSES:
                        continue
                    if row["version"] in live_versions:
                        continue
                    repo.update_dataset(
                        row["dataset_id"],
                        now=now,
                        status="failed",
                        error_code="interrupted",
                        error_present=True,
                    )

    def cleanup_pending(self) -> list[str]:
        """Retry deletions of superseded/uninstalled dataset directories.

        A deletion that cannot finish while a query still holds the index (or
        while Windows still maps the file) leaves a ``.pending-cleanup`` marker
        instead of failing silently; this retries those markers on start and
        after every lifecycle change.
        """
        removed: list[str] = []
        with self._repositories.transaction() as transaction:
            repo = self._dataset_repo(transaction.executor)
            active_parents = {
                Path(str(source_row["index_path"])).resolve().parent
                for source in self._sources.values()
                for source_row in [repo.get_active(source.source_id)]
                if source_row is not None and isinstance(source_row.get("index_path"), str)
            }
        for source in self._sources.values():
            source_root = self._data_root / source.source_id
            for directory in self._pending_cleanup_dirs(source_root):
                if directory in active_parents:
                    self._clear_marker(directory)
                    continue
                if self._lookup_path_in_use(directory):
                    continue
                if self._remove_tree(directory):
                    removed.append(str(directory))
        return removed

    def _pending_cleanup_dirs(self, source_root: Path) -> list[Path]:
        if not source_root.is_dir():
            return []
        result: list[Path] = []
        for entry in source_root.iterdir():
            if entry.is_dir() and (entry / PENDING_CLEANUP_MARKER).is_file():
                result.append(entry)
        return result

    def _clear_marker(self, directory: Path) -> None:
        with suppress(OSError):
            (directory / PENDING_CLEANUP_MARKER).unlink()

    def _mark_pending_cleanup(self, directory: Path) -> None:
        with suppress(OSError):
            directory.mkdir(parents=True, exist_ok=True)
            (directory / PENDING_CLEANUP_MARKER).write_text("superseded\n", encoding="utf-8")

    def _lookup_path_in_use(self, path: Path) -> bool:
        in_use = getattr(self._lookup, "path_in_use", None)
        if not callable(in_use):
            return False
        with suppress(Exception):
            return bool(in_use(path))
        return False

    def _close_lookup_path(self, path: Path) -> bool:
        close_path = getattr(self._lookup, "close_path", None)
        if not callable(close_path):
            return True
        with suppress(Exception):
            return bool(close_path(path))
        return True

    def _remove_tree(self, directory: Path) -> bool:
        """Delete one managed dataset directory; mark pending when still mapped."""
        if not self._is_managed_directory(directory):
            LOGGER.warning("refusing to delete unmanaged dataset path %s", directory)
            return False
        if not directory.exists():
            return True
        index_path = directory / INDEX_FILENAME
        if self._lookup_path_in_use(index_path):
            self._mark_pending_cleanup(directory)
            return False
        self._close_lookup_path(index_path)
        try:
            shutil.rmtree(directory)
        except OSError:
            LOGGER.warning("dataset directory %s is still in use", directory)
            self._mark_pending_cleanup(directory)
            return False
        return True

    def _is_managed_directory(self, directory: Path) -> bool:
        try:
            resolved = directory.resolve()
        except OSError:  # pragma: no cover - defensive
            return False
        if resolved == self._data_root:
            return False
        if not _is_within(resolved, self._data_root):
            return False
        parent = resolved.parent
        return parent in {self._data_root / source.source_id for source in self._sources.values()}

    async def aclose(self) -> None:
        tasks = [task for task in self._tasks.values() if not task.done()]
        for task in tasks:
            task.cancel()
        for task in tasks:
            with suppress(asyncio.CancelledError, Exception):
                await task

    def load_active(self) -> dict[str, str | None]:
        """Point the lookup at the dataset rows currently marked active."""
        active_map: dict[str, str | None] = {}
        active_path: Path | None = None
        with self._repositories.transaction() as transaction:
            repo = self._dataset_repo(transaction.executor)
            for source in self._sources.values():
                row = repo.get_active(source.source_id)
                dataset_id = row["dataset_id"] if row else None
                active_map[source.source_id] = dataset_id
                if source.source_id != self._lookup_source_id or row is None:
                    continue
                index_path = row.get("index_path")
                if isinstance(index_path, str) and Path(index_path).is_file():
                    active_path = Path(index_path)
                else:
                    LOGGER.warning(
                        "active archive dataset %s has no readable index at %s",
                        dataset_id,
                        index_path,
                    )
        self._lookup.set_active(active_path)
        return active_map

    async def uninstall(
        self,
        context: ServiceRequestContext,
        source_id: str = DEFAULT_SOURCE_ID,
        *,
        mode: str = "delete_all",
        dataset_id: str | None = None,
    ) -> dict[str, Any]:
        """Remove local archive data without ever touching personal records.

        Modes:

        * ``deactivate``: drop the active pointer only; files and rows stay.
        * ``delete_version``: delete one dataset version (deactivating it first
          when it is the active one).
        * ``delete_all``: delete every local dataset and leftover index
          directory of the source.

        The active pointer is cleared first, in-flight queries are waited for,
        then the reader is released before any file is removed. Deletions are
        confined to managed dataset directories. Only ``catalog_datasets`` rows
        and archive index files are affected: ``media_items``,
        ``library_items``, progress/ratings/history tables are never touched.
        """
        self._require_manage(context)
        if mode not in {"deactivate", "delete_version", "delete_all"}:
            raise ServiceError("invalid_request")
        source = self._source(source_id)
        if self.active_job(source.source_id) is not None:
            raise ServiceError("conflict")
        if mode == "delete_version" and not isinstance(dataset_id, str):
            raise ServiceError("invalid_request")
        with self._repositories.transaction() as transaction:
            repo = self._dataset_repo(transaction.executor)
            active = repo.get_active(source.source_id)
            rows = repo.list_datasets(source_id=source.source_id, limit=200)
        active_path = _row_index_path(active)
        deactivated = False
        if active is not None and self._should_deactivate(mode, active, dataset_id):
            self._deactivate_active()
            deactivated = True
            # Persist the deactivation as well: a restart must not reactivate a
            # dataset the operator is removing or disabling.
            self._set_dataset_status(active["dataset_id"], "superseded")
            if active_path is not None:
                await self._wait_lookup_idle(active_path)
        if mode == "deactivate":
            if active is None:
                return self._uninstall_result(source, mode, deactivated, [], 0, [])
            return self._uninstall_result(source, mode, deactivated, [], 0, [])
        targets = self._uninstall_targets(mode, dataset_id, active, rows)
        removed_ids: list[str] = []
        removed_directories = 0
        pending: list[str] = []
        for row in targets:
            if row.get("status") == "removed":
                continue
            # The catalog record goes first: it is what makes the version
            # invisible to new requests. Files may still be mapped by an
            # in-flight reader, in which case they keep a pending marker.
            if self._remove_dataset_row(row["dataset_id"]):
                removed_ids.append(row["dataset_id"])
            row_path = _row_index_path(row)
            if row_path is None:
                continue
            directory = row_path.parent
            if not directory.exists():
                continue
            if not await self._wait_lookup_idle(row_path):
                self._mark_pending_cleanup(directory)
                pending.append(str(directory))
                continue
            if self._remove_tree(directory):
                removed_directories += 1
            else:
                pending.append(str(directory))
        if mode == "delete_all":
            scope_removed, scope_pending = await self._remove_untracked_directories(source)
            removed_directories += scope_removed
            pending.extend(scope_pending)
        return self._uninstall_result(
            source, mode, deactivated, removed_ids, removed_directories, pending
        )

    def _should_deactivate(self, mode: str, active: dict[str, Any], dataset_id: str | None) -> bool:
        if mode in {"deactivate", "delete_all"}:
            return True
        return mode == "delete_version" and active.get("dataset_id") == dataset_id

    def _uninstall_targets(
        self,
        mode: str,
        dataset_id: str | None,
        active: dict[str, Any] | None,
        rows: list[dict[str, Any]],
    ) -> list[dict[str, Any]]:
        if mode == "delete_version":
            target = next((row for row in rows if row["dataset_id"] == dataset_id), None)
            if target is None:
                raise ServiceError("not_found")
            return [target]
        return [row for row in rows if row.get("status") != "removed"]

    def _uninstall_result(
        self,
        source: ArchiveSource,
        mode: str,
        deactivated: bool,
        removed_ids: list[str],
        removed_directories: int,
        pending: list[str],
    ) -> dict[str, Any]:
        pending = sorted(set(pending))
        return {
            "source_id": source.source_id,
            "mode": mode,
            "deactivated": deactivated,
            "removed_datasets": removed_ids,
            "removed_directories": removed_directories,
            "pending_cleanup": pending,
            "local_data_removed": mode != "deactivate" and not pending,
        }

    def _deactivate_active(self) -> None:
        with suppress(Exception):
            self._lookup.set_active(None)

    def _set_dataset_status(self, dataset_id: str, status: str) -> bool:
        now = self._now().isoformat()
        with self._repositories.transaction() as transaction:
            repo = self._dataset_repo(transaction.executor)
            return repo.update_dataset(dataset_id, now=now, status=status) is not None

    def _remove_dataset_row(self, dataset_id: str) -> bool:
        now = self._now().isoformat()
        with self._repositories.transaction() as transaction:
            repo = self._dataset_repo(transaction.executor)
            return repo.remove_dataset(dataset_id, now=now) is not None

    async def _remove_untracked_directories(self, source: ArchiveSource) -> tuple[int, list[str]]:
        """Delete leftover version directories of one source after rows are gone."""
        source_root = self._data_root / source.source_id
        if not source_root.is_dir():
            return 0, []
        removed = 0
        pending: list[str] = []
        for entry in sorted(source_root.iterdir()):
            if not entry.is_dir():
                continue
            index_path = entry / INDEX_FILENAME
            if not await self._wait_lookup_idle(index_path):
                self._mark_pending_cleanup(entry)
                pending.append(str(entry))
                continue
            if self._remove_tree(entry):
                removed += 1
            else:
                pending.append(str(entry))
        return removed, pending

    async def _wait_lookup_idle(self, index_path: Path) -> bool:
        wait = getattr(self._lookup, "wait_idle", None)
        if not callable(wait):
            return True
        try:
            return bool(await wait(index_path, timeout=self._idle_wait_seconds))
        except Exception:  # noqa: BLE001 - lookup adapters are injected
            LOGGER.debug("could not wait for archive reader release", exc_info=True)
            return True

    def list_sources(self) -> list[dict[str, Any]]:
        result: list[dict[str, Any]] = []
        with self._repositories.transaction() as transaction:
            repo = self._dataset_repo(transaction.executor)
            for source in self._sources.values():
                active = repo.get_active(source.source_id)
                summary = source.as_summary()
                summary["active_dataset"] = None if active is None else _dataset_summary(active)
                summary["freshness_seconds"] = _freshness_seconds(active, self._now())
                if source.archive_url:
                    summary["archive_url"] = source.archive_url
                result.append(summary)
        return result

    def list_datasets(self, source_id: str | None = None) -> list[dict[str, Any]]:
        with self._repositories.transaction() as transaction:
            repo = self._dataset_repo(transaction.executor)
            rows = repo.list_datasets(source_id=source_id, limit=200)
        # ``removed`` rows are tombstones kept so that reinstalling the same
        # version cannot violate UNIQUE(source_id, version); they are not part
        # of the local dataset inventory any more.
        return [_dataset_summary(row) for row in rows if row.get("status") != "removed"]

    def get_dataset(self, dataset_id: str) -> dict[str, Any]:
        with self._repositories.transaction() as transaction:
            repo = self._dataset_repo(transaction.executor)
            row = repo.get_dataset(dataset_id)
        if row is None:
            raise ServiceError("not_found")
        return _dataset_summary(row)

    def active_job(self, source_id: str = DEFAULT_SOURCE_ID) -> dict[str, Any] | None:
        """Return the newest non-terminal install job for one source, if any."""
        source = self._source(source_id)
        for job in self._jobs.list(job_kind=self._job_kind, provider=source.provider, limit=50):
            if job.get("status") in _TERMINAL_STATUSES:
                continue
            payload = job.get("payload")
            if isinstance(payload, dict) and payload.get("source_id") == source_id:
                return job
        return None

    async def activate_ready(
        self, context: ServiceRequestContext, dataset_id: str
    ) -> dict[str, Any]:
        """Activate one already-built dataset row (the import/activate step)."""
        self._require_manage(context)
        now = self._now().isoformat()
        with self._repositories.transaction() as transaction:
            repo = self._dataset_repo(transaction.executor)
            row = repo.get_dataset(dataset_id)
            if row is None:
                raise ServiceError("not_found")
            if row["status"] == "active":
                return _dataset_summary(row)
            if row["status"] != "ready":
                raise ServiceError("conflict")
            index_path = row.get("index_path")
            if not isinstance(index_path, str) or not Path(index_path).is_file():
                raise ServiceError("invalid_archive")
            source = self._sources.get(str(row["source_id"]))
            if source is None:
                raise ServiceError("not_found")
            active = repo.activate(dataset_id, source_id=source.source_id, now=now)
            if active is None:
                raise ServiceError("conflict")
            superseded = repo.superseded_with_index(source.source_id)
        if source.source_id == self._lookup_source_id:
            self._lookup.set_active(Path(index_path))
        self._cleanup_superseded(source.source_id, Path(index_path), superseded)
        return self.get_dataset(dataset_id)

    async def check_update(
        self,
        source_id: str = DEFAULT_SOURCE_ID,
        *,
        archive_url: str | None = None,
    ) -> dict[str, Any]:
        """Compare the active dataset with the trusted upstream release."""
        source = self._source(source_id)
        checked_at = self._now().isoformat()
        with self._repositories.transaction() as transaction:
            repo = self._dataset_repo(transaction.executor)
            active = repo.get_active(source.source_id)
        active_version = active["version"] if active else None
        active_checksum = (active.get("checksum") or "").lower() if active else ""
        result: dict[str, Any] = {
            "update_available": None,
            "active_version": active_version,
            "active_checksum": active_checksum or None,
            "latest_version": None,
            "latest_checksum": None,
            "checked_at": checked_at,
            "release": None,
            "integrity": {"checksum_available": None, "checksum_source": None},
            "error_code": None,
        }
        try:
            release = await self._current_release(source, archive_url)
        except ServiceError as error:
            result["error_code"] = error.code
            return result
        except httpx.HTTPError:
            result["error_code"] = "archive_release_unavailable"
            return result
        result["release"] = release.as_summary()
        result["latest_version"] = release.version
        result["latest_checksum"] = release.checksum
        result["integrity"] = {
            "checksum_available": True,
            "checksum_source": release.checksum_source,
        }
        result["update_available"] = bool(active_checksum) and release.checksum != active_checksum
        return result

    async def _current_release(
        self, source: ArchiveSource, archive_url: str | None = None
    ) -> ArchiveRelease:
        """Resolve the release to install/compare for one configured source."""
        if archive_url:
            return await self._release_from_sidecar(archive_url)
        if source.archive_url:
            return await self._release_from_sidecar(source.archive_url)
        if self._release_discovery_enabled:
            return await self._discover_release()
        raise ServiceError("archive_url_missing")

    async def _release_from_sidecar(self, url: str) -> ArchiveRelease:
        self._validate_archive_url(url)
        timeout = httpx.Timeout(self._download_timeout, connect=min(15.0, self._download_timeout))
        async with self._client() as client:
            try:
                response = await client.get(f"{url}.sha256", timeout=timeout)
            except httpx.HTTPError as error:
                raise ServiceError("archive_release_unavailable") from error
        if response.status_code != 200:
            raise ServiceError("archive_release_unavailable")
        text = response.text[:4096].strip()
        token = text.split()[0].lower() if text else ""
        if not _SHA256_PATTERN.fullmatch(token):
            raise ServiceError("archive_release_unavailable")
        return ArchiveRelease(
            version=_release_version("", token),
            archive_url=url,
            checksum=token,
            checksum_source="sidecar",
        )

    # ------------------------------------------------------------------
    # URL / download helpers
    # ------------------------------------------------------------------
    def _validate_archive_url(self, url: str) -> str:
        parsed = urlparse(url)
        if parsed.scheme.lower() != "https":
            raise ServiceError("invalid_request")
        if parsed.username or parsed.password:
            raise ServiceError("invalid_request")
        if parsed.port not in (None, 443):
            raise ServiceError("invalid_request")
        host = (parsed.hostname or "").lower().rstrip(".")
        if not host or host not in self._trusted_hosts:
            raise ServiceError("invalid_request")
        return str(url)

    def _check_disk_space(self, path: Path) -> None:
        path.mkdir(parents=True, exist_ok=True)
        free = shutil.disk_usage(path).free
        if free < self._min_free_bytes:
            raise ServiceError("insufficient_storage")

    async def _download(
        self,
        url: str,
        destination: Path,
        job_id: str,
        lease_owner: str,
        *,
        expected_checksum: str | None = None,
        expected_source: str = "expected_checksum",
        expected_size: int | None = None,
    ) -> tuple[str, int, str | None]:
        self._validate_archive_url(url)
        destination.parent.mkdir(parents=True, exist_ok=True)
        timeout = httpx.Timeout(self._download_timeout, connect=min(15.0, self._download_timeout))
        async with self._client() as client:
            current = url
            for _attempt in range(self._max_redirects + 1):
                async with client.stream(
                    "GET",
                    current,
                    headers={"accept": "application/zip, application/octet-stream"},
                    timeout=timeout,
                ) as response:
                    if response.status_code in _REDIRECT_STATUSES:
                        location = response.headers.get("location")
                        if not location:
                            raise ServiceError("download_failed")
                        current = self._validate_archive_url(urljoin(current, location))
                        continue
                    if response.status_code != 200:
                        raise ServiceError("download_failed")
                    expected = _int_header(response.headers.get("content-length"))
                    if expected is not None and expected > self._max_download_bytes:
                        raise ServiceError("payload_too_large")
                    total = 0
                    reported = 0
                    hasher = hashlib.sha256()
                    with destination.open("wb") as handle:
                        async for chunk in response.aiter_bytes(READ_CHUNK_SIZE):
                            if job_id in self._cancel_requested:
                                raise ServiceError("cancelled")
                            total += len(chunk)
                            if total > self._max_download_bytes:
                                raise ServiceError("payload_too_large")
                            handle.write(chunk)
                            hasher.update(chunk)
                            if total - reported >= PROGRESS_INTERVAL_BYTES:
                                reported = total
                                self._record_progress(
                                    job_id,
                                    lease_owner,
                                    "download",
                                    {"bytes": total, "total": expected},
                                )
                    checksum = hasher.hexdigest()
                    if expected_size is not None and total != expected_size:
                        raise ServiceError("download_failed")
                    if expected_checksum is not None:
                        if checksum != expected_checksum.lower():
                            raise ServiceError("checksum_mismatch")
                        return checksum, total, expected_source
                    source = await self._verify_sidecar(client, current, checksum)
                    return checksum, total, source
        raise ServiceError("too_many_redirects")

    async def _verify_sidecar(self, client: Any, url: str, checksum: str) -> str | None:
        """Verify an operator-supplied URL against its optional ``.sha256`` sidecar.

        Without a trusted upstream digest this is the only integrity signal; a
        missing/invalid sidecar is reported as a capability limitation unless
        ``checksum_required`` is set.
        """
        sidecar_url = f"{url}.sha256"
        try:
            response = await client.get(sidecar_url, timeout=self._download_timeout)
        except httpx.HTTPError as error:
            if self._checksum_required:
                raise ServiceError("checksum_unavailable") from error
            return None
        if response.status_code != 200:
            if self._checksum_required:
                raise ServiceError("checksum_unavailable")
            return None
        text = response.text[:4096].strip()
        token = text.split()[0].lower() if text else ""
        if not re.fullmatch(r"[0-9a-f]{64}", token):
            if self._checksum_required:
                raise ServiceError("checksum_unavailable")
            return None
        if token != checksum.lower():
            raise ServiceError("checksum_mismatch")
        return "sidecar"

    # ------------------------------------------------------------------
    # build pipeline
    # ------------------------------------------------------------------
    def _schedule(self, job_id: str, payload: dict[str, Any]) -> None:
        loop = asyncio.get_running_loop()
        task = loop.create_task(self._run_job(job_id, payload), name=f"archive-dataset-{job_id}")
        self._tasks[job_id] = task

        def _finished(_task: asyncio.Task[Any]) -> None:
            self._tasks.pop(job_id, None)
            self._lease_owners.pop(job_id, None)
            self._cancel_requested.discard(job_id)

        task.add_done_callback(_finished)

    async def _run_job(self, job_id: str, payload: dict[str, Any]) -> None:
        lease_owner = self._lease_owner(job_id)
        self._lease_owners[job_id] = lease_owner
        try:
            self._jobs.claim(job_id, lease_owner=lease_owner, lease_seconds=self._lease_seconds)
        except ServiceError:
            LOGGER.warning("archive dataset job %s could not be claimed", job_id)
            return
        try:
            result = await self._execute(job_id, payload, lease_owner)
        except asyncio.CancelledError:
            self._mark_cancelled(job_id)
            raise
        except ServiceError as error:
            self._mark_failed(job_id, error.code)
        except Exception as error:  # noqa: BLE001 - job boundary converts failures
            LOGGER.exception("archive dataset job %s failed", job_id)
            if type(error).__name__ == "ArchiveImportError":
                self._mark_failed(job_id, "invalid_archive")
            else:
                self._mark_failed(job_id, "internal_error")
        else:
            try:
                self._jobs.complete(job_id, result, lease_owner=lease_owner)
            except ServiceError:
                LOGGER.warning("archive dataset job %s result was not recorded", job_id)

    async def _execute(
        self, job_id: str, payload: dict[str, Any], lease_owner: str
    ) -> dict[str, Any]:
        source = self._source(str(payload.get("source_id") or DEFAULT_SOURCE_ID))
        version_hint = payload.get("version")
        version_hint = _validate_version(version_hint) if isinstance(version_hint, str) else None
        release = payload.get("release") if isinstance(payload.get("release"), dict) else None
        if version_hint is None and release is not None:
            release_version = release.get("version")
            if isinstance(release_version, str):
                version_hint = _validate_version(release_version)
        expected_checksum = payload.get("expected_checksum")
        expected_checksum = (
            expected_checksum.lower()
            if isinstance(expected_checksum, str)
            and _SHA256_PATTERN.fullmatch(expected_checksum.lower())
            else None
        )
        expected_size = payload.get("expected_size")
        expected_size = (
            expected_size if isinstance(expected_size, int) and expected_size > 0 else None
        )
        data_root = self._data_root
        work_dir = data_root / ".jobs" / job_id
        dataset_id: str | None = None
        version: str | None = None
        checksum_source: str | None = None
        try:
            archive_path = payload.get("archive_path")
            if isinstance(archive_path, str):
                source_archive = Path(archive_path)
                if not source_archive.is_file():
                    raise ServiceError("invalid_request")
                self._record_progress(job_id, lease_owner, "verify")
                checksum = await asyncio.to_thread(_sha256_file, source_archive)
            else:
                archive_url = payload.get("archive_url")
                if not isinstance(archive_url, str):
                    raise ServiceError("invalid_request")
                self._record_progress(job_id, lease_owner, "download", {"bytes": 0})
                self._check_disk_space(work_dir.parent)
                source_archive = work_dir / "archive.zip"
                checksum, _total, checksum_source = await self._download(
                    archive_url,
                    source_archive,
                    job_id,
                    lease_owner,
                    expected_checksum=expected_checksum,
                    expected_source=(
                        "release_manifest" if release is not None else "expected_checksum"
                    ),
                    expected_size=expected_size,
                )
            self._record_progress(
                job_id, lease_owner, "checksum", {"verified": checksum_source is not None}
            )
            if release is not None:
                version_kind = "release"
            elif version_hint is not None:
                version_kind = "declared"
            else:
                version_kind = "content_digest"
            version = version_hint or checksum[:16]
            dataset_id = self._stage_dataset(job_id, lease_owner, source, version, checksum)
            manifest_extra = {
                "version_kind": version_kind,
                "release": release,
                "integrity": {
                    "content_checksum": checksum,
                    "checksum_verified": checksum_source is not None,
                    "checksum_source": checksum_source,
                    "expected_checksum": expected_checksum,
                    "expected_size": expected_size,
                    "upstream_checksum_available": checksum_source is not None,
                },
            }
            index_path, stats = await self._build_index(
                job_id,
                lease_owner,
                source,
                dataset_id,
                version,
                source_archive,
                manifest_extra=manifest_extra,
            )
            self._activate_dataset(job_id, lease_owner, source, dataset_id, index_path)
            return {
                "dataset_id": dataset_id,
                "source_id": source.source_id,
                "version": version,
                "release_version": (release or {}).get("version"),
                "version_kind": version_kind,
                "checksum": checksum,
                "checksum_verified": checksum_source is not None,
                "checksum_source": checksum_source,
                "record_count": stats.get("record_count", 0),
                "subject_count": stats.get("subject_count", 0),
                "episode_count": stats.get("episode_count", 0),
                "index_path": str(index_path),
            }
        except BaseException as error:
            if isinstance(error, asyncio.CancelledError):
                error_code = "cancelled"
            elif isinstance(error, ServiceError):
                error_code = error.code
            else:
                error_code = "internal_error"
            self._mark_dataset_failed(dataset_id, error_code)
            raise
        finally:
            with suppress(OSError):
                shutil.rmtree(work_dir, ignore_errors=True)

    def _stage_dataset(
        self,
        job_id: str,
        lease_owner: str,
        source: ArchiveSource,
        version: str,
        checksum: str,
    ) -> str:
        now = self._now().isoformat()
        self._record_progress(job_id, lease_owner, "staged", {"version": version})
        with self._repositories.transaction() as transaction:
            repo = self._dataset_repo(transaction.executor)
            existing = repo.get_by_version(source.source_id, version)
            if existing is not None:
                # ``staged``/``building`` rows may be leftovers from a process
                # that died mid-build (reconcile marks them failed only when no
                # live job owns the version). A new explicit install of the same
                # version takes the row over instead of being blocked forever.
                if existing["status"] in {"active", "ready"}:
                    raise ServiceError("conflict")
                dataset_id = str(existing["dataset_id"])
                repo.update_dataset(
                    dataset_id,
                    now=now,
                    status="staged",
                    checksum=checksum,
                    error_present=True,
                    error_code=None,
                    manifest_present=True,
                    manifest=None,
                )
                return dataset_id
            try:
                created = repo.create_dataset(
                    provider=source.provider,
                    source_id=source.source_id,
                    version=version,
                    checksum=checksum,
                    now=now,
                )
            except Exception as error:
                if getattr(error, "code", None) == "conflict":
                    raise ServiceError("conflict") from error
                raise
            return str(created["dataset_id"])

    async def _build_index(
        self,
        job_id: str,
        lease_owner: str,
        source: ArchiveSource,
        dataset_id: str,
        version: str,
        archive_path: Path,
        *,
        manifest_extra: dict[str, Any] | None = None,
    ) -> tuple[Path, dict[str, Any]]:
        now = self._now().isoformat()
        version_dir = self._data_root / source.source_id / version
        build_dir = version_dir / f".build-{uuid.uuid4().hex[:12]}"
        temp_index = build_dir / INDEX_FILENAME
        final_index = version_dir / INDEX_FILENAME
        with self._repositories.transaction() as transaction:
            repo = self._dataset_repo(transaction.executor)
            repo.update_dataset(dataset_id, now=now, status="building")
        self._record_progress(job_id, lease_owner, "building", {"version": version})
        try:
            build_dir.mkdir(parents=True, exist_ok=False)

            def _progress(stats: Any) -> None:
                if job_id in self._cancel_requested:
                    raise ServiceError("cancelled")
                self._record_progress(
                    job_id,
                    lease_owner,
                    "building",
                    _stats_dict(stats),
                )

            try:
                stats = await asyncio.to_thread(
                    self._import_archive_zip,
                    archive_path,
                    temp_index,
                    batch_size=self._batch_size,
                    progress_cb=_progress,
                )
            except Exception as error:
                if type(error).__name__ == "ArchiveImportError":
                    raise ServiceError("invalid_archive") from error
                raise
            stats_dict = _stats_dict(stats)
            if not temp_index.is_file() or temp_index.stat().st_size == 0:
                raise ServiceError("index_verification_failed")
            verified = self._verify_index(temp_index, stats_dict)
            version_dir.mkdir(parents=True, exist_ok=True)
            os.replace(temp_index, final_index)
            self._record_progress(
                job_id,
                lease_owner,
                "ready",
                {"version": version, "record_count": verified.get("record_count", 0)},
            )
            self._mark_dataset_ready(
                dataset_id, final_index, stats_dict, verified, manifest_extra=manifest_extra
            )
            return final_index, stats_dict
        finally:
            with suppress(OSError):
                shutil.rmtree(build_dir, ignore_errors=True)

    def _verify_index(self, index_path: Path, stats: dict[str, Any]) -> dict[str, Any]:
        expected_subjects = int(stats.get("subject_count") or 0)
        expected_episodes = int(stats.get("episode_count") or 0)
        expected_records = int(stats.get("record_count") or (expected_subjects + expected_episodes))
        result = {
            "subject_count": expected_subjects,
            "episode_count": expected_episodes,
            "record_count": expected_records,
        }
        if self._reader_factory is None:
            return result
        reader = self._reader_factory(index_path)
        try:
            actual = reader.stats()
        finally:
            close = getattr(reader, "close", None)
            if callable(close):
                close()
        actual_subjects = int(actual.get("subject_count") or 0)
        actual_episodes = int(actual.get("episode_count") or 0)
        if expected_records == 0:
            raise ServiceError("index_verification_failed")
        if expected_subjects and actual_subjects != expected_subjects:
            raise ServiceError("index_verification_failed")
        if expected_episodes and actual_episodes != expected_episodes:
            raise ServiceError("index_verification_failed")
        result.update(actual)
        return result

    def _mark_dataset_ready(
        self,
        dataset_id: str,
        index_path: Path,
        stats: dict[str, Any],
        verified: dict[str, Any],
        *,
        manifest_extra: dict[str, Any] | None = None,
    ) -> None:
        now = self._now().isoformat()
        manifest: dict[str, Any] = {
            "stats": stats,
            "verified": {
                "subject_count": int(verified.get("subject_count") or 0),
                "episode_count": int(verified.get("episode_count") or 0),
            },
            "index_path": str(index_path),
            "index_format_version": str(verified.get("schema_version") or ""),
        }
        if manifest_extra:
            manifest.update(manifest_extra)
        if not manifest["index_format_version"]:
            manifest["index_format_version"] = None
        with self._repositories.transaction() as transaction:
            repo = self._dataset_repo(transaction.executor)
            updated = repo.update_dataset(
                dataset_id,
                now=now,
                status="ready",
                record_count=int(stats.get("record_count") or 0),
                index_path=str(index_path),
                manifest=manifest,
                manifest_present=True,
            )
            if updated is None:
                raise ServiceError("conflict")

    def _activate_dataset(
        self,
        job_id: str,
        lease_owner: str,
        source: ArchiveSource,
        dataset_id: str,
        index_path: Path,
    ) -> None:
        now = self._now().isoformat()
        self._record_progress(job_id, lease_owner, "activating")
        superseded: list[dict[str, Any]] = []
        with self._repositories.transaction() as transaction:
            repo = self._dataset_repo(transaction.executor)
            active = repo.activate(dataset_id, source_id=source.source_id, now=now)
            if active is None:
                raise ServiceError("conflict")
            superseded = repo.superseded_with_index(source.source_id)
        if source.source_id == self._lookup_source_id:
            # New queries start using the new index immediately; readers that
            # are still serving in-flight queries stay open until released.
            self._lookup.set_active(index_path)
        self._cleanup_superseded(source.source_id, index_path, superseded)
        self._record_progress(job_id, lease_owner, "activated", {"dataset_id": dataset_id})

    def _cleanup_superseded(
        self, source_id: str, active_index: Path, superseded: list[dict[str, Any]]
    ) -> None:
        source_root = self._data_root / source_id
        active_parent = active_index.resolve().parent
        for row in superseded:
            index_path = row.get("index_path")
            if not isinstance(index_path, str):
                continue
            try:
                resolved = Path(index_path).resolve()
            except OSError:  # pragma: no cover - defensive
                continue
            parent = resolved.parent
            if parent == active_parent:
                continue
            if not _is_within(resolved, source_root) or parent == source_root:
                continue
            if self._lookup_path_in_use(resolved):
                self._mark_pending_cleanup(parent)
                continue
            if not self._remove_tree(parent):
                LOGGER.warning("archive dataset cleanup deferred for %s", parent)


def _int_header(value: str | None) -> int | None:
    if value is None:
        return None
    try:
        return int(value)
    except ValueError:
        return None


def _uuid_or_none(value: Any) -> str | None:
    if value is None:
        return None
    try:
        return str(uuid.UUID(str(value)))
    except (ValueError, TypeError, AttributeError):
        return None


def _sha256_file(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as handle:
        while chunk := handle.read(READ_CHUNK_SIZE):
            digest.update(chunk)
    return digest.hexdigest()


def _is_within(path: Path, root: Path) -> bool:
    try:
        path.relative_to(root)
    except ValueError:
        return False
    return True


def _freshness_seconds(dataset: dict[str, Any] | None, moment: datetime) -> int | None:
    if dataset is None:
        return None
    activated_at = dataset.get("activated_at")
    if not isinstance(activated_at, str):
        return None
    try:
        activated = datetime.fromisoformat(activated_at)
    except ValueError:
        return None
    if activated.tzinfo is None:
        return None
    return max(0, int((moment - activated).total_seconds()))


def _row_index_path(row: dict[str, Any] | None) -> Path | None:
    if row is None:
        return None
    index_path = row.get("index_path")
    if not isinstance(index_path, str) or not index_path:
        return None
    return Path(index_path)


def _dataset_summary(row: dict[str, Any]) -> dict[str, Any]:
    manifest = row.get("manifest")
    manifest = manifest if isinstance(manifest, dict) else {}
    release = manifest.get("release")
    release = release if isinstance(release, dict) else None
    integrity = manifest.get("integrity")
    integrity = integrity if isinstance(integrity, dict) else {}
    return {
        "dataset_id": row["dataset_id"],
        "source_id": row["source_id"],
        "provider": row["provider"],
        "version": row["version"],
        "version_kind": manifest.get("version_kind"),
        "release_version": release.get("version") if release is not None else None,
        "release": release,
        "status": row["status"],
        "record_count": int(row.get("record_count") or 0),
        "checksum": row.get("checksum"),
        "integrity": {
            "content_checksum": integrity.get("content_checksum") or row.get("checksum"),
            "checksum_verified": integrity.get("checksum_verified"),
            "checksum_source": integrity.get("checksum_source"),
            "upstream_checksum_available": integrity.get("upstream_checksum_available"),
        },
        "index_format_version": manifest.get("index_format_version"),
        "index_path": row.get("index_path"),
        "error_code": row.get("error_code"),
        "created_at": row.get("created_at"),
        "updated_at": row.get("updated_at"),
        "activated_at": row.get("activated_at"),
        "is_active": row.get("status") == "active",
    }


__all__ = [
    "ArchiveDatasetService",
    "ArchiveRelease",
    "ArchiveSource",
    "DEFAULT_IDLE_WAIT_SECONDS",
    "DEFAULT_JOB_KIND",
    "DEFAULT_MAX_DOWNLOAD_BYTES",
    "DEFAULT_MAX_RELEASE_MANIFEST_BYTES",
    "DEFAULT_RELEASE_MANIFEST_URL",
    "DEFAULT_SOURCE_ID",
    "DEFAULT_TRUSTED_HOSTS",
    "INDEX_FILENAME",
    "MANAGE_SCOPE",
    "PENDING_CLEANUP_MARKER",
]
