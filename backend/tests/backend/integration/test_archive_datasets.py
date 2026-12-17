"""Integration tests for archive dataset install, activation, jobs and routes."""

from __future__ import annotations

import asyncio
import hashlib
import io
import json
import zipfile
from dataclasses import replace
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any
from uuid import uuid4

import httpx
import pytest
from starlette.applications import Starlette
from starlette.testclient import TestClient

from otakuneko_backend.dataset_api import create_dataset_routes
from otakuneko_infrastructure.archive_dataset_repository import CatalogDatasetRepository
from otakuneko_infrastructure.archive_index import (
    ArchiveIndexLookup,
    ArchiveIndexReader,
    import_archive_zip,
)
from otakuneko_infrastructure.business_job_repository import BusinessJobRepository
from otakuneko_services.archive_datasets import (
    DEFAULT_JOB_KIND,
    DEFAULT_RELEASE_MANIFEST_URL,
    PENDING_CLEANUP_MARKER,
    ArchiveDatasetService,
    ArchiveSource,
)
from otakuneko_services.business_jobs import BusinessJobService
from otakuneko_services.contracts import ServiceError, ServiceRequestContext
from otakuneko_services.provider_contracts import ProviderSearchRequest

ARCHIVE_URL = "https://bangumi.github.io/bangumi-archive.zip"
RELEASE_URL = (
    "https://github.com/bangumi/Archive/releases/download/archive/dump-2026-11-17.210420Z.zip"
)
RELEASE_CDN_URL = (
    "https://release-assets.githubusercontent.com/"
    "github-production-release-asset/dump-2026-11-17.210420Z.zip"
)


class Clock:
    def __init__(self) -> None:
        self.value = datetime(2026, 1, 1, tzinfo=UTC)

    def __call__(self) -> datetime:
        return self.value

    def advance(self, *, seconds: float) -> None:
        self.value = self.value + timedelta(seconds=seconds)


def _subject(subject_id: int, title: str, subject_type: int = 2) -> dict[str, Any]:
    return {
        "id": subject_id,
        "type": subject_type,
        "name": title,
        "name_cn": f"{title} 中文",
        "summary": f"{title} summary",
        "date": "2023-01-01",
        "platform": "TV",
        "eps": 2,
        "volumes": 0,
        "rating": {"score": 8.1, "count": 100},
        "tags": [{"name": "tag", "count": 1}],
        "images": {"large": "https://lain.bgm.tv/pic.jpg"},
    }


def _episode(episode_id: int, subject_id: int, ep: int = 1) -> dict[str, Any]:
    return {
        "id": episode_id,
        "subject_id": subject_id,
        "sort": float(ep),
        "name": f"Episode {ep}",
        "name_cn": f"第{ep}话",
        "airdate": "2023-01-01",
        "type": 0,
        "duration": "00:24:00",
        "ep": ep,
        "subject_type": 2,
        "dub": "",
        "crt": "",
    }


def _archive_bytes(
    *,
    subjects: list[dict[str, Any]],
    episodes: list[dict[str, Any]] | None = None,
    extras: dict[str, bytes] | None = None,
) -> bytes:
    buffer = io.BytesIO()
    with zipfile.ZipFile(buffer, "w") as archive:
        archive.writestr(
            "subject.jsonlines",
            "\n".join(json.dumps(record, ensure_ascii=False) for record in subjects) + "\n",
        )
        if episodes:
            archive.writestr(
                "episode.jsonlines",
                "\n".join(json.dumps(record, ensure_ascii=False) for record in episodes) + "\n",
            )
        for name, payload in (extras or {}).items():
            archive.writestr(name, payload)
    return buffer.getvalue()


def _write_archive(path: Path, *, subject_id: int = 1, title: str = "Frieren") -> Path:
    path.write_bytes(
        _archive_bytes(
            subjects=[_subject(subject_id, title)],
            episodes=[_episode(subject_id * 10 + 1, subject_id)],
        )
    )
    return path


def _service(
    repositories: Any,
    data_root: Path,
    *,
    clock: Clock | None = None,
    sources: list[ArchiveSource] | None = None,
    http_client_factory: Any = None,
    max_download_bytes: int | None = None,
    max_redirects: int = 3,
    checksum_required: bool = False,
    idle_wait_seconds: float = 0.2,
    release_manifest_url: str | None = None,
) -> tuple[ArchiveDatasetService, BusinessJobService, ArchiveIndexLookup]:
    clock = clock or Clock()
    jobs = BusinessJobService(repositories, BusinessJobRepository, now=clock)
    lookup = ArchiveIndexLookup()
    kwargs: dict[str, Any] = {
        "lookup": lookup,
        "import_archive_zip": import_archive_zip,
        "reader_factory": ArchiveIndexReader,
        "dataset_repository_factory": CatalogDatasetRepository,
        "sources": sources
        or [
            ArchiveSource(
                "bangumi.archive",
                "bangumi",
                "Bangumi Archive",
                archive_url=ARCHIVE_URL,
            )
        ],
        "now": clock,
        "http_client_factory": http_client_factory,
        "max_redirects": max_redirects,
        "checksum_required": checksum_required,
        "idle_wait_seconds": idle_wait_seconds,
        "release_discovery_enabled": release_manifest_url is not None,
    }
    if release_manifest_url is not None:
        kwargs["release_manifest_url"] = release_manifest_url
    if max_download_bytes is not None:
        kwargs["max_download_bytes"] = max_download_bytes
    service = ArchiveDatasetService(repositories, jobs, data_root, **kwargs)
    return service, jobs, lookup


def _manage_context(context: ServiceRequestContext) -> ServiceRequestContext:
    return replace(context, scopes=frozenset(context.scopes) | {"catalog.manage"})


def test_install_from_path_builds_and_activates_dataset(
    tmp_path: Path, sqlite_repositories: Any, owner_and_context: Any
) -> None:
    _, _, _, context = owner_and_context
    manage = _manage_context(context)
    service, jobs, lookup = _service(sqlite_repositories, tmp_path / "data")
    try:
        archive = _write_archive(tmp_path / "v1.zip")
        job = asyncio.run(
            service.install_from_path(manage, archive, version="v1", request_key="req-1")
        )
        assert job["status"] == "succeeded", job
        result = job["result"]
        assert result["version"] == "v1"
        assert result["subject_count"] == 1
        assert result["episode_count"] == 1
        assert result["record_count"] == 2

        index_path = Path(result["index_path"])
        expected_path = (tmp_path / "data" / "bangumi.archive" / "v1" / "index.sqlite3").resolve()
        assert index_path == expected_path
        assert index_path.is_file()
        assert lookup.active_index_path == index_path

        active = service.load_active()
        assert active["bangumi.archive"] == result["dataset_id"]
        page = asyncio.run(lookup.search(ProviderSearchRequest("Frieren")))
        assert [item.ref.external_id for item in page.items] == ["1"]

        stored = jobs.get(job["job_id"])
        assert stored["status"] == "succeeded"
        assert stored["phase"] == "completed"
        assert stored["result"]["dataset_id"] == result["dataset_id"]

        datasets = service.list_datasets(source_id="bangumi.archive")
        assert [(entry["version"], entry["status"]) for entry in datasets] == [("v1", "active")]
        sources = service.list_sources()
        assert sources[0]["active_dataset"]["version"] == "v1"
        assert sources[0]["freshness_seconds"] is not None
        assert service.get_dataset(result["dataset_id"])["is_active"] is True
    finally:
        asyncio.run(service.aclose())


def test_new_version_activation_switches_reader_atomically(
    tmp_path: Path, sqlite_repositories: Any, owner_and_context: Any
) -> None:
    _, _, _, context = owner_and_context
    manage = _manage_context(context)
    service, _, lookup = _service(sqlite_repositories, tmp_path / "data")
    old_reader: ArchiveIndexReader | None = None
    try:
        first = asyncio.run(
            service.install_from_path(
                manage, _write_archive(tmp_path / "v1.zip"), version="v1", request_key="v1"
            )
        )
        assert first["status"] == "succeeded", first
        old_index = Path(first["result"]["index_path"])
        old_reader = ArchiveIndexReader(old_index)
        old_page = asyncio.run(lookup.search(ProviderSearchRequest("Frieren")))
        assert [item.ref.external_id for item in old_page.items] == ["1"]
        # Warm the old reader so the pre-switch dataset handle stays usable.
        assert old_reader.lookup_subject("1")["title"] == "Frieren"

        second = asyncio.run(
            service.install_from_path(
                manage,
                _write_archive(tmp_path / "v2.zip", subject_id=2, title="Frieren Season 2"),
                version="v2",
                request_key="v2",
            )
        )
        assert second["status"] == "succeeded", second
        new_index = Path(second["result"]["index_path"])
        assert new_index != old_index
        assert lookup.active_index_path == new_index

        replacements = {entry["version"]: entry for entry in service.list_datasets()}
        assert replacements["v1"]["status"] == "superseded"
        assert replacements["v2"]["status"] == "active"

        new_page = asyncio.run(lookup.search(ProviderSearchRequest("")))
        assert [item.ref.external_id for item in new_page.items] == ["2"]

        # The reader opened before the switch keeps serving the previous dataset.
        assert old_reader.lookup_subject("1")["title"] == "Frieren"
        assert old_reader.stats()["subject_count"] == 1
    finally:
        if old_reader is not None:
            old_reader.close()
        asyncio.run(service.aclose())


def test_failed_build_keeps_previous_active_dataset(
    tmp_path: Path, sqlite_repositories: Any, owner_and_context: Any
) -> None:
    _, _, _, context = owner_and_context
    manage = _manage_context(context)
    service, jobs, lookup = _service(sqlite_repositories, tmp_path / "data")
    try:
        first = asyncio.run(
            service.install_from_path(
                manage, _write_archive(tmp_path / "v1.zip"), version="v1", request_key="v1"
            )
        )
        assert first["status"] == "succeeded"
        active_before = lookup.active_index_path
        assert active_before is not None

        broken = tmp_path / "broken.zip"
        broken.write_bytes(b"this is not a zip")
        failed = asyncio.run(
            service.install_from_path(manage, broken, version="v2", request_key="v2")
        )
        assert failed["status"] == "failed"
        assert failed["error_code"] == "invalid_archive"
        assert lookup.active_index_path == active_before

        replacements = {entry["version"]: entry for entry in service.list_datasets()}
        assert replacements["v1"]["status"] == "active"
        assert replacements["v2"]["status"] == "failed"
        assert replacements["v2"]["error_code"] == "invalid_archive"

        # A retry with the same version reuses the failed row instead of conflicting.
        retry = asyncio.run(
            service.install_from_path(
                manage,
                _write_archive(tmp_path / "retry.zip", subject_id=3),
                version="v2",
                request_key="v2-retry",
            )
        )
        assert retry["status"] == "succeeded", retry
        replacements = {entry["version"]: entry for entry in service.list_datasets()}
        assert replacements["v2"]["status"] == "active"
        assert replacements["v1"]["status"] == "superseded"
        assert jobs.list(job_kind=DEFAULT_JOB_KIND, status="failed")[0]["error_code"] == (
            "invalid_archive"
        )
    finally:
        asyncio.run(service.aclose())


def test_path_traversal_archive_is_rejected(
    tmp_path: Path, sqlite_repositories: Any, owner_and_context: Any
) -> None:
    _, _, _, context = owner_and_context
    service, _, lookup = _service(sqlite_repositories, tmp_path / "data")
    try:
        evil = tmp_path / "evil.zip"
        with zipfile.ZipFile(evil, "w") as archive:
            archive.writestr("../escape.jsonlines", '{"id": 1, "type": 2, "name": "Escape"}\n')
            archive.writestr("subject.jsonlines", '{"id": 1, "type": 2, "name": "Escape"}\n')
        job = asyncio.run(
            service.install_from_path(_manage_context(context), evil, request_key="evil")
        )
        assert job["status"] == "failed"
        assert job["error_code"] == "invalid_archive"
        assert lookup.active_index_path is None
        failed = service.list_datasets()
        assert [entry["status"] for entry in failed] == ["failed"]
        assert failed[0]["error_code"] == "invalid_archive"
        assert not (tmp_path / "escape.jsonlines").exists()
        assert not (tmp_path / "data" / "escape.jsonlines").exists()
    finally:
        asyncio.run(service.aclose())


@pytest.mark.parametrize(
    "bad_url",
    [
        "http://bangumi.github.io/archive.zip",
        "https://evil.example.com/archive.zip",
        "https://bangumi.github.io:8443/archive.zip",
        "https://user:secret@bangumi.github.io/archive.zip",
    ],
)
def test_install_rejects_untrusted_download_urls(
    tmp_path: Path, sqlite_repositories: Any, owner_and_context: Any, bad_url: str
) -> None:
    _, _, _, context = owner_and_context
    service, _, _ = _service(sqlite_repositories, tmp_path / "data")
    try:
        with pytest.raises(ServiceError) as captured:
            asyncio.run(
                service.install(
                    _manage_context(context), request_key="bad-url", archive_url=bad_url
                )
            )
        assert captured.value.code == "invalid_request"
    finally:
        asyncio.run(service.aclose())


def _manifest(
    payload: bytes,
    *,
    digest: str | None = None,
    name: str = "dump-2026-11-17.210420Z.zip",
    url: str = RELEASE_URL,
) -> dict[str, Any]:
    return {
        "browser_download_url": url,
        "content_type": "application/zip",
        "created_at": "2026-11-17T21:04:20Z",
        "name": name,
        "size": len(payload),
        "digest": f"sha256:{digest or hashlib.sha256(payload).hexdigest()}",
    }


def _release_transport(
    payload: bytes,
    manifest: dict[str, Any] | None = None,
    *,
    manifest_status: int = 200,
    requested: list[str] | None = None,
) -> httpx.MockTransport:
    manifest = manifest or _manifest(payload)

    async def handler(request: httpx.Request) -> httpx.Response:
        url = str(request.url)
        if requested is not None:
            requested.append(url)
        if request.url.path.endswith("/aux/latest.json"):
            return httpx.Response(manifest_status, json=manifest)
        return httpx.Response(200, content=payload, headers={"content-length": str(len(payload))})

    return httpx.MockTransport(handler)


def _default_source() -> list[ArchiveSource]:
    return [ArchiveSource("bangumi.archive", "bangumi", "Bangumi Archive")]


def test_install_discovers_trusted_release_without_configured_url(
    tmp_path: Path, sqlite_repositories: Any, owner_and_context: Any
) -> None:
    _, _, _, context = owner_and_context
    payload = _archive_bytes(
        subjects=[_subject(7, "Discovered Show")],
        episodes=[_episode(71, 7)],
    )
    requested: list[str] = []
    transport = _release_transport(payload, requested=requested)
    service, jobs, lookup = _service(
        sqlite_repositories,
        tmp_path / "data",
        sources=_default_source(),
        http_client_factory=lambda: httpx.AsyncClient(transport=transport),
        release_manifest_url=DEFAULT_RELEASE_MANIFEST_URL,
    )

    async def scenario() -> dict[str, Any]:
        job = await service.install(_manage_context(context), request_key="discover")
        return await service.wait_job(job["job_id"])

    try:
        final = asyncio.run(scenario())
        assert final["status"] == "succeeded", final
        result = final["result"]
        assert result["version"] == "2026-11-17.210420Z"
        assert result["release_version"] == "2026-11-17.210420Z"
        assert result["version_kind"] == "release"
        assert result["checksum_verified"] is True
        assert result["checksum_source"] == "release_manifest"
        assert lookup.active_index_path is not None
        # The publisher manifest was the only release discovery channel.
        assert requested[0] == DEFAULT_RELEASE_MANIFEST_URL
        assert all(
            httpx.URL(url).host in {"raw.githubusercontent.com", "github.com"} for url in requested
        )
        summary = service.get_dataset(result["dataset_id"])
        assert summary is not None
        assert summary["release_version"] == "2026-11-17.210420Z"
        assert summary["integrity"]["checksum_verified"] is True
        assert summary["integrity"]["content_checksum"] == hashlib.sha256(payload).hexdigest()
        assert summary["is_active"] is True
        assert [entry["status"] for entry in service.list_datasets()] == ["active"]
    finally:
        asyncio.run(service.aclose())


def test_install_follows_github_release_asset_redirect_to_trusted_cdn(
    tmp_path: Path, sqlite_repositories: Any, owner_and_context: Any
) -> None:
    _, _, _, context = owner_and_context
    payload = _archive_bytes(
        subjects=[_subject(8, "Redirected Show")],
        episodes=[_episode(81, 8)],
    )
    requested: list[str] = []

    async def handler(request: httpx.Request) -> httpx.Response:
        requested.append(str(request.url))
        if request.url.path.endswith("/aux/latest.json"):
            return httpx.Response(200, json=_manifest(payload))
        if request.url.host == "github.com":
            return httpx.Response(302, headers={"location": RELEASE_CDN_URL})
        return httpx.Response(200, content=payload, headers={"content-length": str(len(payload))})

    service, jobs, lookup = _service(
        sqlite_repositories,
        tmp_path / "data",
        sources=_default_source(),
        http_client_factory=lambda: httpx.AsyncClient(transport=httpx.MockTransport(handler)),
        release_manifest_url=DEFAULT_RELEASE_MANIFEST_URL,
    )

    async def scenario() -> dict[str, Any]:
        job = await service.install(_manage_context(context), request_key="cdn-redirect")
        return await service.wait_job(job["job_id"])

    try:
        final = asyncio.run(scenario())
        assert final["status"] == "succeeded", final
        result = final["result"]
        assert result["version"] == "2026-11-17.210420Z"
        assert result["checksum_verified"] is True
        assert result["checksum_source"] == "release_manifest"
        assert lookup.active_index_path is not None
        hosts = [httpx.URL(url).host for url in requested]
        # GitHub answers the asset URL with a redirect to its release CDN; the
        # downloader must re-validate and follow it with the default host set.
        assert hosts[0] == "raw.githubusercontent.com"
        assert "github.com" in hosts
        assert "release-assets.githubusercontent.com" in hosts
    finally:
        asyncio.run(service.aclose())


def test_install_reports_release_unavailable_when_discovery_fails(
    tmp_path: Path, sqlite_repositories: Any, owner_and_context: Any
) -> None:
    _, _, _, context = owner_and_context
    transport = _release_transport(b"", manifest_status=503)
    service, jobs, lookup = _service(
        sqlite_repositories,
        tmp_path / "data",
        sources=_default_source(),
        http_client_factory=lambda: httpx.AsyncClient(transport=transport),
        release_manifest_url=DEFAULT_RELEASE_MANIFEST_URL,
    )
    try:
        with pytest.raises(ServiceError) as captured:
            asyncio.run(service.install(_manage_context(context), request_key="no-release"))
        assert captured.value.code == "archive_release_unavailable"
        assert jobs.list(job_kind=DEFAULT_JOB_KIND) == []
        assert lookup.active_index_path is None
    finally:
        asyncio.run(service.aclose())


def test_install_reports_release_unavailable_when_manifest_is_invalid(
    tmp_path: Path, sqlite_repositories: Any, owner_and_context: Any
) -> None:
    _, _, _, context = owner_and_context

    async def handler(_request: httpx.Request) -> httpx.Response:
        return httpx.Response(200, content=b"{not json")

    service, jobs, _ = _service(
        sqlite_repositories,
        tmp_path / "data",
        sources=_default_source(),
        http_client_factory=lambda: httpx.AsyncClient(transport=httpx.MockTransport(handler)),
        release_manifest_url=DEFAULT_RELEASE_MANIFEST_URL,
    )
    try:
        with pytest.raises(ServiceError) as captured:
            asyncio.run(service.install(_manage_context(context), request_key="bad-manifest"))
        assert captured.value.code == "archive_release_unavailable"
        assert jobs.list(job_kind=DEFAULT_JOB_KIND) == []
    finally:
        asyncio.run(service.aclose())


def test_release_checksum_mismatch_fails_without_activating(
    tmp_path: Path, sqlite_repositories: Any, owner_and_context: Any
) -> None:
    _, _, _, context = owner_and_context
    payload = _archive_bytes(subjects=[_subject(8, "Mismatch Show")], episodes=[])
    wrong_digest = hashlib.sha256(b"different-content").hexdigest()
    transport = _release_transport(payload, _manifest(payload, digest=wrong_digest))
    service, _, lookup = _service(
        sqlite_repositories,
        tmp_path / "data",
        sources=_default_source(),
        http_client_factory=lambda: httpx.AsyncClient(transport=transport),
        release_manifest_url=DEFAULT_RELEASE_MANIFEST_URL,
    )

    async def scenario() -> dict[str, Any]:
        job = await service.install(_manage_context(context), request_key="mismatch")
        return await service.wait_job(job["job_id"])

    try:
        final = asyncio.run(scenario())
        assert final["status"] == "failed", final
        assert final["error_code"] == "checksum_mismatch"
        assert service.list_datasets() == []
        assert lookup.active_index_path is None
    finally:
        asyncio.run(service.aclose())


def test_duplicate_active_install_job_is_rejected(
    tmp_path: Path, sqlite_repositories: Any, owner_and_context: Any
) -> None:
    _, _, _, context = owner_and_context
    service, jobs, _ = _service(sqlite_repositories, tmp_path / "data")
    queued = jobs.create(
        job_kind=DEFAULT_JOB_KIND,
        provider="bangumi",
        payload={"source_id": "bangumi.archive"},
    )
    try:
        with pytest.raises(ServiceError) as captured:
            asyncio.run(
                service.install(
                    _manage_context(context), request_key="duplicate", archive_url=ARCHIVE_URL
                )
            )
        assert captured.value.code == "job_already_running"
    finally:
        jobs.cancel(queued["job_id"])
        asyncio.run(service.aclose())


def test_cancel_stops_running_download(
    tmp_path: Path, sqlite_repositories: Any, owner_and_context: Any
) -> None:
    _, _, _, context = owner_and_context

    async def handler(request: httpx.Request) -> httpx.Response:
        await asyncio.sleep(30)
        return httpx.Response(200, content=b"")

    transport = httpx.MockTransport(handler)
    service, jobs, _ = _service(
        sqlite_repositories,
        tmp_path / "data",
        http_client_factory=lambda: httpx.AsyncClient(transport=transport),
    )

    async def scenario() -> dict[str, Any]:
        job = await service.install(
            _manage_context(context), request_key="cancel-me", archive_url=ARCHIVE_URL
        )
        job_id = job["job_id"]
        for _ in range(500):
            current = jobs.get(job_id)
            if current["status"] == "running":
                break
            await asyncio.sleep(0.01)
        else:  # pragma: no cover - defensive
            raise AssertionError(f"job never started: {jobs.get(job_id)}")
        cancelled = await service.cancel(job_id)
        assert cancelled["status"] == "cancelled"
        return jobs.get(job_id)

    try:
        final = asyncio.run(scenario())
        assert final["status"] == "cancelled"
        assert service.list_datasets() == []
    finally:
        asyncio.run(service.aclose())


def test_recover_requeues_stale_running_job(
    tmp_path: Path, sqlite_repositories: Any, owner_and_context: Any
) -> None:
    _, _, _, context = owner_and_context
    clock = Clock()
    service, jobs, lookup = _service(sqlite_repositories, tmp_path / "data", clock=clock)
    archive = _write_archive(tmp_path / "recover.zip", subject_id=5)
    job = jobs.create(
        job_kind=DEFAULT_JOB_KIND,
        provider="bangumi",
        payload={
            "source_id": "bangumi.archive",
            "version": "v-recovered",
            "archive_path": str(archive.resolve()),
        },
    )
    jobs.claim(job["job_id"], lease_owner="dead-worker", lease_seconds=1)
    clock.advance(seconds=30)

    async def scenario() -> dict[str, Any]:
        scheduled = await service.recover()
        assert [entry["job_id"] for entry in scheduled] == [job["job_id"]]
        return await service.wait_job(job["job_id"])

    try:
        final = asyncio.run(scenario())
        assert final["status"] == "succeeded", final
        assert lookup.active_index_path is not None
        assert service.list_datasets()[0]["version"] == "v-recovered"
    finally:
        asyncio.run(service.aclose())


def test_recover_fails_exhausted_stale_job(
    tmp_path: Path, sqlite_repositories: Any, owner_and_context: Any
) -> None:
    _, _, _, context = owner_and_context
    clock = Clock()
    service, jobs, _ = _service(sqlite_repositories, tmp_path / "data", clock=clock)
    job = jobs.create(
        job_kind=DEFAULT_JOB_KIND,
        provider="bangumi",
        payload={"source_id": "bangumi.archive"},
        max_attempts=1,
    )
    jobs.claim(job["job_id"], lease_owner="dead-worker", lease_seconds=1)
    clock.advance(seconds=30)
    try:
        scheduled = asyncio.run(service.recover())
        assert scheduled == []
        final = jobs.get(job["job_id"])
        assert final["status"] == "failed"
        assert final["error_code"] == "lease_expired"
    finally:
        asyncio.run(service.aclose())


def test_download_install_verifies_checksum_and_activates(
    tmp_path: Path, sqlite_repositories: Any, owner_and_context: Any
) -> None:
    _, _, _, context = owner_and_context
    payload = _archive_bytes(
        subjects=[_subject(9, "Downloaded Show")],
        episodes=[_episode(91, 9)],
    )
    checksum = hashlib.sha256(payload).hexdigest()
    requested: list[str] = []

    async def handler(request: httpx.Request) -> httpx.Response:
        requested.append(str(request.url))
        if request.url.path.endswith(".sha256"):
            return httpx.Response(200, text=f"{checksum}  bangumi-archive.zip\n")
        return httpx.Response(200, content=payload, headers={"content-length": str(len(payload))})

    transport = httpx.MockTransport(handler)
    service, _, lookup = _service(
        sqlite_repositories,
        tmp_path / "data",
        http_client_factory=lambda: httpx.AsyncClient(transport=transport),
    )

    async def scenario() -> dict[str, Any]:
        job = await service.install(_manage_context(context), request_key="download")
        return await service.wait_job(job["job_id"])

    try:
        final = asyncio.run(scenario())
        assert final["status"] == "succeeded", final
        assert final["result"]["version"] == checksum[:16]
        assert final["result"]["checksum"] == checksum
        assert lookup.active_index_path is not None
        assert requested[0] == ARCHIVE_URL
        assert requested[-1].endswith(".sha256")
    finally:
        asyncio.run(service.aclose())


def test_oversized_download_is_rejected(
    tmp_path: Path, sqlite_repositories: Any, owner_and_context: Any
) -> None:
    _, _, _, context = owner_and_context

    async def handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(200, content=b"x" * 4096, headers={"content-length": "4096"})

    transport = httpx.MockTransport(handler)
    service, _, lookup = _service(
        sqlite_repositories,
        tmp_path / "data",
        http_client_factory=lambda: httpx.AsyncClient(transport=transport),
        max_download_bytes=1024,
    )

    async def scenario() -> dict[str, Any]:
        job = await service.install(_manage_context(context), request_key="too-big")
        return await service.wait_job(job["job_id"])

    try:
        final = asyncio.run(scenario())
        assert final["status"] == "failed"
        assert final["error_code"] == "payload_too_large"
        assert lookup.active_index_path is None
    finally:
        asyncio.run(service.aclose())


# ---------------------------------------------------------------------------
# dataset management routes with a fake service / job store
# ---------------------------------------------------------------------------


class _FakeDatasets:
    def __init__(self) -> None:
        self.calls: list[dict[str, Any]] = []
        self.install_error: str | None = None

    def list_sources(self) -> list[dict[str, Any]]:
        return [
            {
                "source_id": "bangumi.archive",
                "provider": "bangumi",
                "label": "Bangumi Archive",
                "kind": "offline_archive",
                "enabled": True,
                "active_dataset": None,
                "freshness_seconds": None,
            }
        ]

    def list_datasets(self, source_id: str | None = None) -> list[dict[str, Any]]:
        return [
            {
                "dataset_id": "dataset-1",
                "source_id": source_id or "bangumi.archive",
                "provider": "bangumi",
                "version": "v1",
                "status": "active",
                "record_count": 3,
                "is_active": True,
            }
        ]

    async def install(
        self,
        context: ServiceRequestContext,
        source_id: str = "bangumi.archive",
        *,
        request_key: str | None = None,
        version: str | None = None,
        archive_url: str | None = None,
    ) -> dict[str, Any]:
        if archive_url is not None and not archive_url.startswith("https://"):
            raise ServiceError("invalid_request")
        if self.install_error is not None:
            raise ServiceError(self.install_error)
        self.calls.append(
            {
                "source_id": source_id,
                "request_key": request_key,
                "version": version,
                "archive_url": archive_url,
            }
        )
        return {"job_id": "job-1", "status": "queued", "payload": {"version": version}}

    async def cancel(self, job_id: str, *, context: Any = None) -> dict[str, Any]:
        if job_id != "job-1":
            raise ServiceError("not_found")
        return {"job_id": job_id, "status": "cancelled"}

    async def uninstall(
        self,
        context: ServiceRequestContext,
        source_id: str = "bangumi.archive",
        *,
        mode: str = "delete_all",
        dataset_id: str | None = None,
    ) -> dict[str, Any]:
        if mode not in {"deactivate", "delete_version", "delete_all"}:
            raise ServiceError("invalid_request")
        self.calls.append(
            {"uninstall": True, "source_id": source_id, "mode": mode, "dataset_id": dataset_id}
        )
        return {
            "source_id": source_id,
            "mode": mode,
            "deactivated": mode in {"deactivate", "delete_all"},
            "removed_datasets": [] if mode == "deactivate" else ["dataset-1"],
            "removed_directories": 0,
            "pending_cleanup": [],
            "local_data_removed": mode != "deactivate",
        }


class _FakeJobs:
    def get(self, job_id: str, *, context: Any = None) -> dict[str, Any]:
        if job_id != "job-1":
            raise ServiceError("not_found")
        return {
            "job_id": "job-1",
            "status": "running",
            "phase": "download",
            "progress": {"phase": "download", "bytes": 10, "total": 100},
            "error_code": None,
        }


def _context_factory(context: ServiceRequestContext) -> Any:
    async def factory(_request: Any) -> ServiceRequestContext:
        return context

    return factory


def _client(datasets: _FakeDatasets, jobs: _FakeJobs, context_factory: Any) -> TestClient:
    routes = create_dataset_routes(context_factory=context_factory, datasets=datasets, jobs=jobs)
    return TestClient(Starlette(routes=routes))


def test_dataset_routes_manage_flow(owner_and_context: Any) -> None:
    _, _, _, context = owner_and_context
    datasets = _FakeDatasets()
    client = _client(datasets, _FakeJobs(), _context_factory(_manage_context(context)))

    sources = client.get("/api/v2/catalog/sources")
    assert sources.status_code == 200
    assert sources.json()["sources"][0]["source_id"] == "bangumi.archive"

    listed = client.get("/api/v2/catalog/datasets", params={"source_id": "bangumi.archive"})
    assert listed.status_code == 200
    assert listed.json()["datasets"][0]["is_active"] is True

    installed = client.post(
        "/api/v2/catalog/datasets/install",
        json={"source_id": "bangumi.archive", "version": "v2"},
        headers={"Idempotency-Key": "install-key"},
    )
    assert installed.status_code == 202
    body = installed.json()
    assert body["job_id"] == "job-1"
    assert body["status"] == "queued"
    assert body["version"] == "v2"
    assert datasets.calls == [
        {
            "source_id": "bangumi.archive",
            "request_key": "install-key",
            "version": "v2",
            "archive_url": None,
        }
    ]

    job = client.get("/api/v2/catalog/jobs/job-1")
    assert job.status_code == 200
    assert job.json()["job"]["phase"] == "download"

    cancelled = client.post("/api/v2/catalog/jobs/job-1/cancel")
    assert cancelled.status_code == 200
    assert cancelled.json()["job"]["status"] == "cancelled"

    uninstalled = client.post(
        "/api/v2/catalog/datasets/uninstall",
        json={
            "source_id": "bangumi.archive",
            "mode": "delete_version",
            "dataset_id": "dataset-1",
        },
    )
    assert uninstalled.status_code == 200
    assert uninstalled.json()["removed_datasets"] == ["dataset-1"]
    assert datasets.calls[-1] == {
        "uninstall": True,
        "source_id": "bangumi.archive",
        "mode": "delete_version",
        "dataset_id": "dataset-1",
    }

    bad_mode = client.post("/api/v2/catalog/datasets/uninstall", json={"mode": "everything"})
    assert bad_mode.status_code == 400
    assert bad_mode.json()["error"]["code"] == "invalid_request"

    unknown_field = client.post("/api/v2/catalog/datasets/uninstall", json={"dataset": "x"})
    assert unknown_field.status_code == 400


def test_dataset_routes_require_manage_scope(owner_and_context: Any) -> None:
    _, _, _, context = owner_and_context
    client = _client(_FakeDatasets(), _FakeJobs(), _context_factory(context))

    for response in (
        client.get("/api/v2/catalog/sources"),
        client.get("/api/v2/catalog/datasets"),
        client.get("/api/v2/catalog/jobs/job-1"),
        client.post("/api/v2/catalog/jobs/job-1/cancel"),
        client.post("/api/v2/catalog/datasets/uninstall", json={"mode": "delete_all"}),
    ):
        assert response.status_code == 403
        assert response.json()["error"]["code"] == "permission_denied"


def test_dataset_routes_map_authentication_failure(owner_and_context: Any) -> None:
    async def factory(_request: Any) -> ServiceRequestContext:
        raise ServiceError("authentication_required")

    client = _client(_FakeDatasets(), _FakeJobs(), factory)
    response = client.get("/api/v2/catalog/sources")
    assert response.status_code == 401
    assert response.json()["error"]["code"] == "authentication_required"


def test_dataset_routes_validate_install_payload(owner_and_context: Any) -> None:
    _, _, _, context = owner_and_context
    client = _client(_FakeDatasets(), _FakeJobs(), _context_factory(_manage_context(context)))

    plain = client.post(
        "/api/v2/catalog/datasets/install",
        content="{}",
        headers={"content-type": "text/plain"},
    )
    assert plain.status_code == 400

    unknown = client.post("/api/v2/catalog/datasets/install", json={"unexpected": True})
    assert unknown.status_code == 400
    assert unknown.json()["error"]["code"] == "invalid_request"

    insecure = client.post(
        "/api/v2/catalog/datasets/install",
        json={"archive_url": "http://bangumi.github.io/archive.zip"},
    )
    assert insecure.status_code == 400

    wrong_type = client.post("/api/v2/catalog/datasets/install", json={"version": 12})
    assert wrong_type.status_code == 400

    not_json = client.post(
        "/api/v2/catalog/datasets/install",
        content=b"not json",
        headers={"content-type": "application/json"},
    )
    assert not_json.status_code == 400


def test_dataset_routes_map_not_found_and_conflict(owner_and_context: Any) -> None:
    _, _, _, context = owner_and_context
    datasets = _FakeDatasets()
    client = _client(datasets, _FakeJobs(), _context_factory(_manage_context(context)))

    missing = client.get("/api/v2/catalog/jobs/unknown")
    assert missing.status_code == 404
    assert missing.json()["error"]["code"] == "not_found"

    datasets.install_error = "job_already_running"
    conflict = client.post(
        "/api/v2/catalog/datasets/install",
        json={"source_id": "bangumi.archive"},
    )
    assert conflict.status_code == 409
    assert conflict.json()["error"]["code"] == "job_already_running"


def _seed_business_data(repositories: Any, context: ServiceRequestContext) -> dict[str, str]:
    """Seed unrelated library data that uninstall must never touch."""
    ids = {
        "user": str(uuid4()),
        "media": str(uuid4()),
        "library": str(uuid4()),
        "progress": str(uuid4()),
    }
    stamp = "2026-11-20T00:00:00+00:00"
    payload = json.dumps(
        {"kind": "episodic", "payload_version": 1, "watched_count": 2, "total_units": None},
        sort_keys=True,
        separators=(",", ":"),
    )
    with repositories.database.transaction() as executor:
        executor.execute(
            "INSERT INTO users(user_id,tenant_id,display_name,status,created_at,updated_at) "
            "VALUES(?,?,?,'active',?,?)",
            (ids["user"], context.tenant_id, "Archive Test Owner", stamp, stamp),
        )
        executor.execute(
            "INSERT INTO media_items(media_id,media_type,entity_kind,visibility,tenant_id,owner_id,"
            "canonical_title,lifecycle,revision,created_at,updated_at) "
            "VALUES(?,?,'work','private',?,?,?,'active',1,?,?)",
            (
                ids["media"],
                "anime",
                context.tenant_id,
                ids["user"],
                "Preserved Show",
                stamp,
                stamp,
            ),
        )
        executor.execute(
            "INSERT INTO library_items(library_item_id,tenant_id,owner_id,media_id,status,rating,"
            "notes,source,revision,created_at,updated_at) VALUES(?,?,?,?,?,?,?,?,?,?,?)",
            (
                ids["library"],
                context.tenant_id,
                ids["user"],
                ids["media"],
                "planned",
                9,
                "keep this rating",
                "local",
                2,
                stamp,
                stamp,
            ),
        )
        executor.execute(
            "INSERT INTO progress_records(progress_id,tenant_id,owner_id,media_id,kind,unit_kind,"
            "payload_version,payload_json,revision,last_source,created_at,updated_at) "
            "VALUES(?,?,?,?,?,?,?,?,3,'sync',?,?)",
            (
                ids["progress"],
                context.tenant_id,
                ids["user"],
                ids["media"],
                "episodic",
                "episode",
                1,
                payload,
                stamp,
                stamp,
            ),
        )
    return ids


def _business_counts(repositories: Any) -> dict[str, int]:
    tables = ("users", "media_items", "library_items", "progress_records")
    with repositories.database.transaction() as executor:
        return {
            table: executor.execute(f"SELECT count(*) AS n FROM {table}").fetchone()["n"]
            for table in tables
        }


def test_install_request_key_is_idempotent_and_rejects_reuse(
    tmp_path: Path, sqlite_repositories: Any, owner_and_context: Any
) -> None:
    _, _, _, context = owner_and_context
    manage = _manage_context(context)
    service, jobs, _ = _service(sqlite_repositories, tmp_path / "data")
    try:
        archive = _write_archive(tmp_path / "v1.zip")
        first = asyncio.run(
            service.install_from_path(manage, archive, version="v1", request_key="same-key")
        )
        assert first["status"] == "succeeded", first

        retried = asyncio.run(
            service.install_from_path(manage, archive, version="v1", request_key="same-key")
        )
        assert retried["job_id"] == first["job_id"]
        assert len(jobs.list(job_kind=DEFAULT_JOB_KIND)) == 1

        with pytest.raises(ServiceError) as captured:
            asyncio.run(
                service.install_from_path(manage, archive, version="v2", request_key="same-key")
            )
        assert captured.value.code == "request_key_reused"
    finally:
        asyncio.run(service.aclose())


def test_recover_restores_active_index_and_fails_interrupted_build(
    tmp_path: Path, sqlite_repositories: Any, owner_and_context: Any
) -> None:
    _, _, _, context = owner_and_context
    manage = _manage_context(context)
    data_root = tmp_path / "data"
    service, _, lookup = _service(sqlite_repositories, data_root)
    try:
        installed = asyncio.run(
            service.install_from_path(
                manage,
                _write_archive(tmp_path / "v1.zip"),
                version="v1",
                request_key="v1",
            )
        )
        assert installed["status"] == "succeeded"
        active_path = Path(installed["result"]["index_path"])
    finally:
        asyncio.run(service.aclose())

    interrupted_path = data_root / "bangumi.archive" / "v9" / "index.sqlite3"
    with sqlite_repositories.database.transaction() as executor:
        CatalogDatasetRepository(executor).create_dataset(
            provider="bangumi",
            source_id="bangumi.archive",
            version="v9",
            checksum=None,
            now="2026-01-01T00:00:00+00:00",
            status="building",
            index_path=str(interrupted_path),
        )

    # A restart must rebuild the pointer from persisted state and clean up the
    # dataset rows that no live job owns any more.
    restarted, _, restarted_lookup = _service(sqlite_repositories, data_root)
    try:
        scheduled = asyncio.run(restarted.recover())
        assert scheduled == []
        assert restarted_lookup.active_index_path == active_path
        datasets = {entry["version"]: entry for entry in restarted.list_datasets()}
        assert datasets["v1"]["status"] == "active"
        assert datasets["v9"]["status"] == "failed"
        assert datasets["v9"]["error_code"] == "interrupted"
        assert restarted.load_active() == {"bangumi.archive": datasets["v1"]["dataset_id"]}
    finally:
        asyncio.run(restarted.aclose())


def test_update_keeps_inflight_reader_until_released_then_cleans_up(
    tmp_path: Path, sqlite_repositories: Any, owner_and_context: Any
) -> None:
    _, _, _, context = owner_and_context
    manage = _manage_context(context)
    service, _, lookup = _service(sqlite_repositories, tmp_path / "data")
    reader: ArchiveIndexReader | None = None
    try:
        first = asyncio.run(
            service.install_from_path(
                manage, _write_archive(tmp_path / "v1.zip"), version="v1", request_key="v1"
            )
        )
        assert first["status"] == "succeeded"
        old_path, old_reader = lookup.acquire()
        reader = old_reader
        old_directory = old_path.parent
        old_page = asyncio.run(lookup.search(ProviderSearchRequest("Frieren")))
        assert [item.ref.external_id for item in old_page.items] == ["1"]

        second = asyncio.run(
            service.install_from_path(
                manage,
                _write_archive(tmp_path / "v2.zip", subject_id=2, title="Frieren Season 2"),
                version="v2",
                request_key="v2",
            )
        )
        assert second["status"] == "succeeded"
        new_path = Path(second["result"]["index_path"])
        assert lookup.active_index_path == new_path
        assert lookup.path_in_use(old_path) is True
        # The superseded directory is not deleted under the live reader; it is
        # marked for a later retry instead.
        assert (old_directory / PENDING_CLEANUP_MARKER).is_file()
        assert old_directory.is_dir()

        new_page = asyncio.run(lookup.search(ProviderSearchRequest("")))
        assert [item.ref.external_id for item in new_page.items] == ["2"]
        # The in-flight query keeps its own reader valid across the switch.
        assert reader.lookup_subject("1")["title"] == "Frieren"

        lookup.release(old_path)
        assert lookup.path_in_use(old_path) is False
        reader.close()
        reader = None
        removed = service.cleanup_pending()
        assert str(old_directory) in removed
        assert not old_directory.exists()
    finally:
        if reader is not None:
            reader.close()
        asyncio.run(service.aclose())


def test_uninstall_deactivate_keeps_files_and_business_data(
    tmp_path: Path, sqlite_repositories: Any, owner_and_context: Any
) -> None:
    _, _, _, context = owner_and_context
    manage = _manage_context(context)
    data_root = tmp_path / "data"
    service, _, lookup = _service(sqlite_repositories, data_root)
    try:
        ids = _seed_business_data(sqlite_repositories, context)
        before = _business_counts(sqlite_repositories)
        installed = asyncio.run(
            service.install_from_path(
                manage, _write_archive(tmp_path / "v1.zip"), version="v1", request_key="v1"
            )
        )
        index_path = Path(installed["result"]["index_path"])

        result = asyncio.run(service.uninstall(manage, mode="deactivate"))
        assert result["deactivated"] is True
        assert result["removed_datasets"] == []
        assert result["local_data_removed"] is False
        assert lookup.active_index_path is None
        assert index_path.is_file()
        assert [entry["status"] for entry in service.list_datasets()] == ["superseded"]
        assert _business_counts(sqlite_repositories) == before
        assert ids["library"] in _library_ids(sqlite_repositories)
    finally:
        asyncio.run(service.aclose())


def _library_ids(repositories: Any) -> list[str]:
    with repositories.database.transaction() as executor:
        rows = executor.execute("SELECT library_item_id FROM library_items").fetchall()
    return [row["library_item_id"] for row in rows]


def test_uninstall_delete_version_removes_only_that_version(
    tmp_path: Path, sqlite_repositories: Any, owner_and_context: Any
) -> None:
    _, _, _, context = owner_and_context
    manage = _manage_context(context)
    service, _, lookup = _service(sqlite_repositories, tmp_path / "data")
    try:
        before = _business_counts(sqlite_repositories)
        first = asyncio.run(
            service.install_from_path(
                manage, _write_archive(tmp_path / "v1.zip"), version="v1", request_key="v1"
            )
        )
        second = asyncio.run(
            service.install_from_path(
                manage,
                _write_archive(tmp_path / "v2.zip", subject_id=2, title="Second"),
                version="v2",
                request_key="v2",
            )
        )
        old_directory = Path(first["result"]["index_path"]).parent
        new_index = Path(second["result"]["index_path"])

        result = asyncio.run(
            service.uninstall(
                manage,
                mode="delete_version",
                dataset_id=first["result"]["dataset_id"],
            )
        )
        assert result["removed_datasets"] == [first["result"]["dataset_id"]]
        assert not old_directory.exists()
        assert lookup.active_index_path == new_index
        assert new_index.is_file()
        assert [entry["version"] for entry in service.list_datasets()] == ["v2"]
        page = asyncio.run(lookup.search(ProviderSearchRequest("")))
        assert [item.ref.external_id for item in page.items] == ["2"]
        assert _business_counts(sqlite_repositories) == before
    finally:
        asyncio.run(service.aclose())


def test_uninstall_delete_all_defers_files_of_inflight_reader(
    tmp_path: Path, sqlite_repositories: Any, owner_and_context: Any
) -> None:
    _, _, _, context = owner_and_context
    manage = _manage_context(context)
    service, _, lookup = _service(sqlite_repositories, tmp_path / "data", idle_wait_seconds=0.05)
    reader: ArchiveIndexReader | None = None
    try:
        before = _business_counts(sqlite_repositories)
        installed = asyncio.run(
            service.install_from_path(
                manage, _write_archive(tmp_path / "v1.zip"), version="v1", request_key="v1"
            )
        )
        index_path = Path(installed["result"]["index_path"])
        directory = index_path.parent
        lease_path, reader = lookup.acquire()

        result = asyncio.run(service.uninstall(manage, mode="delete_all"))
        assert result["deactivated"] is True
        assert result["removed_datasets"] == [installed["result"]["dataset_id"]]
        assert result["local_data_removed"] is False
        assert str(directory) in result["pending_cleanup"]
        assert (directory / PENDING_CLEANUP_MARKER).is_file()
        assert lookup.active_index_path is None
        assert service.list_datasets() == []
        assert _business_counts(sqlite_repositories) == before

        lookup.release(lease_path)
        reader.close()
        reader = None
        removed = service.cleanup_pending()
        assert str(directory) in removed
        assert not directory.exists()
    finally:
        if reader is not None:
            reader.close()
        asyncio.run(service.aclose())


def test_uninstall_rejects_when_install_job_is_active(
    tmp_path: Path, sqlite_repositories: Any, owner_and_context: Any
) -> None:
    _, _, _, context = owner_and_context
    manage = _manage_context(context)
    service, jobs, _ = _service(sqlite_repositories, tmp_path / "data")
    try:
        job = jobs.create(
            job_kind=DEFAULT_JOB_KIND,
            provider="bangumi",
            payload={"source_id": "bangumi.archive"},
            tenant_id=context.tenant_id,
            request_key="busy",
        )
        with pytest.raises(ServiceError) as captured:
            asyncio.run(service.uninstall(manage, mode="delete_all"))
        assert captured.value.code == "conflict"
        jobs.cancel(job["job_id"], context=manage)

        with pytest.raises(ServiceError) as invalid:
            asyncio.run(service.uninstall(manage, mode="everything"))
        assert invalid.value.code == "invalid_request"

        with pytest.raises(ServiceError) as missing:
            asyncio.run(service.uninstall(manage, mode="delete_version"))
        assert missing.value.code == "invalid_request"
    finally:
        asyncio.run(service.aclose())


def test_job_read_and_cancel_are_scoped_for_app_level_jobs(
    tmp_path: Path, sqlite_repositories: Any, owner_and_context: Any
) -> None:
    _, _, _, context = owner_and_context
    manage = _manage_context(context)
    _, jobs, _ = _service(sqlite_repositories, tmp_path / "data")
    job = jobs.create(
        job_kind=DEFAULT_JOB_KIND,
        provider="bangumi",
        payload={"source_id": "bangumi.archive"},
        tenant_id=context.tenant_id,
        owner_id=None,
        request_key="scope-app",
    )
    job_id = job["job_id"]
    # A catalog dataset job is application level: managing it requires the
    # catalog.manage scope, and other tenants cannot even see it.
    assert jobs.get(job_id)["job_id"] == job_id
    assert jobs.get(job_id, context=manage)["job_id"] == job_id
    plain = replace(context, scopes=frozenset({"catalog.read"}))
    delegated_readers = (
        plain,
        replace(manage, auth_method="mcp_oauth2"),
        replace(manage, auth_method="internal_harness"),
    )
    for reader in delegated_readers:
        with pytest.raises(ServiceError) as denied:
            jobs.get(job_id, context=reader)
        assert denied.value.code == "permission_denied"
    with pytest.raises(ServiceError) as hidden:
        jobs.get(job_id, context=replace(manage, tenant_id="tenant-other"))
    assert hidden.value.code == "not_found"

    with pytest.raises(ServiceError) as denied_cancel:
        jobs.cancel(job_id, context=plain)
    assert denied_cancel.value.code == "permission_denied"
    with pytest.raises(ServiceError) as hidden_cancel:
        jobs.cancel(job_id, context=replace(manage, tenant_id="tenant-other"))
    assert hidden_cancel.value.code == "not_found"
    assert jobs.cancel(job_id, context=manage)["status"] == "cancelled"
    # Cancelling twice is idempotent.
    assert jobs.cancel(job_id, context=manage)["status"] == "cancelled"


def test_user_level_job_actions_follow_owner_isolation(
    tmp_path: Path, sqlite_repositories: Any, owner_and_context: Any
) -> None:
    _, _, _, context = owner_and_context
    _, jobs, _ = _service(sqlite_repositories, tmp_path / "data")
    job = jobs.create(
        job_kind="library.import",
        provider="library",
        payload={"user": "user-a"},
        tenant_id=context.tenant_id,
        owner_id="user-a",
        request_key="scope-user",
    )
    job_id = job["job_id"]
    owner_a = replace(
        context,
        principal_id="user-a",
        authorization_subject_ref="user-a",
        scopes=frozenset({"catalog.read"}),
    )
    owner_b = replace(
        context,
        principal_id="user-b",
        authorization_subject_ref="user-b",
        scopes=frozenset({"catalog.read"}),
    )
    assert jobs.get(job_id, context=owner_a)["job_id"] == job_id
    with pytest.raises(ServiceError) as hidden:
        jobs.get(job_id, context=owner_b)
    assert hidden.value.code == "not_found"
    with pytest.raises(ServiceError) as hidden_cancel:
        jobs.cancel(job_id, context=owner_b)
    assert hidden_cancel.value.code == "not_found"
    with pytest.raises(ServiceError) as hidden_tenant:
        jobs.get(job_id, context=replace(owner_a, tenant_id="tenant-other"))
    assert hidden_tenant.value.code == "not_found"
    assert jobs.cancel(job_id, context=owner_a)["status"] == "cancelled"
