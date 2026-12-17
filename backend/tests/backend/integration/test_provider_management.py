from __future__ import annotations

import asyncio
from dataclasses import replace
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

import pytest
from tests.backend.integration.test_archive_datasets import (
    _manage_context,
    _service,
    _write_archive,
)

from otakuneko_infrastructure.archive_dataset_repository import CatalogDatasetRepository
from otakuneko_infrastructure.provider_registry import ProviderConfig, build_registry
from otakuneko_infrastructure.source_connection_test_repository import (
    RepositorySourceConnectionTestStore,
)
from otakuneko_services.archive_datasets import ArchiveSource
from otakuneko_services.catalog import CatalogService
from otakuneko_services.contracts import ServiceError
from otakuneko_services.provider_contracts import (
    ProviderEntity,
    ProviderEntityRef,
    ProviderError,
    ProviderTitle,
)
from otakuneko_services.provider_management import ARCHIVE_PROVIDER_ID, ProviderManager

ARCHIVE_URL = "https://bangumi.github.io/bangumi-archive.zip"


class _FakeDescriptor:
    def __init__(
        self,
        provider_id: str,
        *,
        auth_kind: str = "none",
        capabilities: frozenset[str] = frozenset({"lookup_search"}),
    ) -> None:
        self.provider_id = provider_id
        self.provider_version = "test-v1"
        self.auth_kind = auth_kind
        self.capabilities = capabilities


class _FakeSource:
    def __init__(self, *, error: Exception | None = None) -> None:
        self.error = error
        self.requests: list[Any] = []

    async def search(self, request: Any) -> Any:
        self.requests.append(request)
        if self.error is not None:
            raise self.error
        return object()


class _FakeSourceDescriptor:
    def __init__(
        self,
        source_id: str,
        *,
        auth_kind: str = "none",
        capabilities: frozenset[str] = frozenset({"lookup_search"}),
        label: str = "",
        account_capabilities: tuple[str, ...] = (),
        priority: int = 100,
    ) -> None:
        self.source_id = source_id
        self.provider_id = source_id.split(".", 1)[0]
        self.kind = "online_api"
        self.auth_kind = auth_kind
        self.capabilities = capabilities
        self.account_capabilities = account_capabilities
        self.label = label
        self.priority = priority
        self.default_ttl_seconds = 86_400
        self.enabled_by_default = True
        self.media_types = frozenset({"anime"})
        self.entity_kinds = frozenset({"work"})

    def can(self, capability: str) -> bool:
        return capability in self.capabilities


class _FakeRegistry:
    def __init__(
        self,
        descriptors: tuple[_FakeDescriptor, ...],
        sources: dict[str, Any],
        *,
        probes: dict[str, Any] | None = None,
    ) -> None:
        self._descriptors = descriptors
        self._sources = sources
        self._probes = probes or {}

    def enabled_descriptors(self) -> tuple[_FakeDescriptor, ...]:
        return self._descriptors

    def descriptors(self) -> tuple[_FakeDescriptor, ...]:
        return self._descriptors

    def sources(self) -> tuple[Any, ...]:
        return tuple(self._sources.values())

    def source(self, source_id: str) -> Any:
        return self._sources.get(source_id)

    def lookup_source(self, source_id: str) -> Any:
        return self._probes.get(source_id) or self._sources[source_id]

    def account_connector(self, provider_id: str) -> Any:
        return None


class _FakeResponse:
    status_code = 200
    text = "b" * 64 + "  bangumi-archive.zip\n"


class _FakeHttpClient:
    def __init__(self) -> None:
        self.urls: list[str] = []

    async def __aenter__(self) -> _FakeHttpClient:
        return self

    async def __aexit__(self, *exc: object) -> None:
        return None

    async def get(self, url: str, timeout: Any = None) -> _FakeResponse:
        self.urls.append(url)
        return _FakeResponse()


def _manager(
    repositories: Any,
    data_root: Path,
    *,
    registry: Any = None,
    clock: Any = None,
    http_client_factory: Any = None,
    authorizable: frozenset[str] = frozenset(),
    archive_url: str | None = ARCHIVE_URL,
    connection_tests: Any = None,
) -> tuple[ProviderManager, Any]:
    sources = [
        ArchiveSource("bangumi.archive", "bangumi", "Bangumi Archive", archive_url=archive_url)
    ]
    service, _jobs, _lookup = _service(
        repositories,
        data_root,
        clock=clock,
        sources=sources,
        http_client_factory=http_client_factory,
    )
    manager = ProviderManager(
        registry=registry if registry is not None else build_registry(()),
        archive_datasets=service,
        authorizable=authorizable,
        connection_tests=connection_tests,
    )
    return manager, service


class Clock:
    def __init__(self) -> None:
        self.value = datetime(2026, 1, 1, tzinfo=UTC)
        self.calls = 0

    def __call__(self) -> datetime:
        self.calls += 1
        return self.value


def test_archive_is_listed_before_any_download(tmp_path: Path, sqlite_repositories: Any) -> None:
    manager, _service_instance = _manager(sqlite_repositories, tmp_path / "data")
    items = manager.list_providers()
    ids = [item["id"] for item in items]
    assert "bangumi.public" in ids
    assert "bangumi.account" in ids
    assert ids[-1] == ARCHIVE_PROVIDER_ID
    archive = items[-1]
    assert archive["name"] == "Bangumi Archive"
    assert archive["kind"] == "local_archive"
    assert archive["builtin"] is True
    assert archive["registered"] is True
    assert archive["enabled"] is True
    assert archive["availability"] == "not_ready"
    assert archive["resource"] == {
        "installed": False,
        "imported": False,
        "version": None,
        "record_count": None,
        "freshness_seconds": None,
        "active_dataset": None,
        "last_error_code": None,
        "update_available": None,
        "latest_version": None,
    }
    assert archive["available_actions"] == ["download"]
    assert archive["job"] is None
    assert archive["detail_path"] == "/console/settings/data-sources/bangumi.archive"


def test_archive_becomes_available_after_import(
    tmp_path: Path, sqlite_repositories: Any, owner_and_context: Any
) -> None:
    _, _, _, context = owner_and_context
    manage = _manage_context(context)
    manager, archive_service = _manager(sqlite_repositories, tmp_path / "data")

    archive = _write_archive(tmp_path / "v1.zip")
    job = asyncio.run(
        archive_service.install_from_path(manage, archive, version="v1", request_key="req-1")
    )
    assert job["status"] == "succeeded"

    view = manager.get_provider(ARCHIVE_PROVIDER_ID)
    assert view["availability"] == "available"
    resource = view["resource"]
    assert resource["installed"] is True
    assert resource["imported"] is True
    assert resource["version"] == "v1"
    assert resource["record_count"] == 2
    assert resource["active_dataset"] is not None
    assert "check_update" in view["available_actions"]
    assert "download" not in view["available_actions"]


def test_ready_dataset_offers_import_action(
    tmp_path: Path, sqlite_repositories: Any, owner_and_context: Any
) -> None:
    _, _, _, context = owner_and_context
    manage = _manage_context(context)
    manager, _service_instance = _manager(sqlite_repositories, tmp_path / "data")

    data_root = tmp_path / "data"
    data_root.mkdir(parents=True, exist_ok=True)
    index_path = data_root / "ready-index.sqlite3"
    index_path.write_bytes(b"")
    with sqlite_repositories.transaction() as transaction:
        row = CatalogDatasetRepository(transaction.executor).create_dataset(
            provider="bangumi",
            source_id="bangumi.archive",
            version="v2",
            checksum="c" * 64,
            now="2026-01-01T00:00:00+00:00",
            status="ready",
            index_path=str(index_path),
        )

    view = manager.get_provider(ARCHIVE_PROVIDER_ID)
    assert view["availability"] == "not_ready"
    assert view["resource"]["installed"] is True
    assert view["resource"]["imported"] is False
    assert view["available_actions"] == ["import"]

    status_code, payload = asyncio.run(
        manager.perform_action(manage, ARCHIVE_PROVIDER_ID, "import")
    )
    assert status_code == 200
    assert payload["status"] == "succeeded"
    assert payload["dataset"]["dataset_id"] == row["dataset_id"]

    activated = manager.get_provider(ARCHIVE_PROVIDER_ID)
    assert activated["availability"] == "available"
    assert activated["resource"]["version"] == "v2"
    assert activated["available_actions"] == ["check_update"]


def test_check_update_reports_update_and_reuses_cached_state(
    tmp_path: Path, sqlite_repositories: Any, owner_and_context: Any
) -> None:
    _, _, _, context = owner_and_context
    manage = _manage_context(context)
    clock = Clock()
    fake_client = _FakeHttpClient()
    manager, archive_service = _manager(
        sqlite_repositories,
        tmp_path / "data",
        clock=clock,
        http_client_factory=lambda: fake_client,
    )

    archive = _write_archive(tmp_path / "v1.zip")
    job = asyncio.run(
        archive_service.install_from_path(manage, archive, version="v1", request_key="req-1")
    )
    assert job["status"] == "succeeded"
    checksum = job["result"]["checksum"]
    assert isinstance(checksum, str)

    status_code, payload = asyncio.run(
        manager.perform_action(manage, ARCHIVE_PROVIDER_ID, "check_update")
    )
    assert status_code == 200
    assert payload["update_available"] is True
    assert payload["latest_version"] == "b" * 16
    assert payload["error_code"] is None
    assert fake_client.urls == [f"{ARCHIVE_URL}.sha256"]

    view = manager.get_provider(ARCHIVE_PROVIDER_ID)
    assert view["resource"]["update_available"] is True
    assert view["resource"]["latest_version"] == "b" * 16
    assert "update" in view["available_actions"]


def test_check_update_without_archive_url_is_reported(
    tmp_path: Path, sqlite_repositories: Any, owner_and_context: Any
) -> None:
    _, _, _, context = owner_and_context
    manage = _manage_context(context)
    manager, archive_service = _manager(sqlite_repositories, tmp_path / "data", archive_url=None)
    archive = _write_archive(tmp_path / "v1.zip")
    job = asyncio.run(
        archive_service.install_from_path(manage, archive, version="v1", request_key="req-1")
    )
    assert job["status"] == "succeeded"

    status_code, payload = asyncio.run(
        manager.perform_action(manage, ARCHIVE_PROVIDER_ID, "check_update")
    )
    assert status_code == 200
    assert payload["error_code"] == "archive_url_missing"
    assert payload["update_available"] is None


def test_actions_reject_unknown_or_unavailable_requests(
    tmp_path: Path, sqlite_repositories: Any, owner_and_context: Any
) -> None:
    _, _, _, context = owner_and_context
    manage = _manage_context(context)
    manager, _service_instance = _manager(sqlite_repositories, tmp_path / "data")

    with pytest.raises(ServiceError) as unknown:
        asyncio.run(manager.perform_action(manage, "missing.provider", "download"))
    assert unknown.value.code == "not_found"

    with pytest.raises(ServiceError) as unavailable:
        asyncio.run(manager.perform_action(manage, ARCHIVE_PROVIDER_ID, "import"))
    assert unavailable.value.code == "action_unavailable"

    with pytest.raises(ServiceError) as invalid_body:
        asyncio.run(
            manager.perform_action(manage, ARCHIVE_PROVIDER_ID, "download", {"unexpected": True})
        )
    assert invalid_body.value.code == "invalid_request"

    without_scope = replace(context, scopes=frozenset())
    with pytest.raises(ServiceError) as denied:
        asyncio.run(manager.perform_action(without_scope, ARCHIVE_PROVIDER_ID, "download"))
    assert denied.value.code == "permission_denied"


def test_online_provider_view_comes_only_from_registry(
    tmp_path: Path, sqlite_repositories: Any, owner_and_context: Any
) -> None:
    _, _, _, context = owner_and_context
    manage = _manage_context(context)
    source = _FakeSource()
    descriptor = _FakeSourceDescriptor("fake.api", label="Fake API")
    registry = _FakeRegistry(
        (_FakeDescriptor("fake"),), {"fake.api": descriptor}, probes={"fake.api": source}
    )
    manager, _service_instance = _manager(sqlite_repositories, tmp_path / "data", registry=registry)

    items = manager.list_providers()
    assert [item["id"] for item in items] == ["fake.api", ARCHIVE_PROVIDER_ID]
    online = items[0]
    assert online["name"] == "Fake API"
    assert online["kind"] == "online_api"
    assert online["builtin"] is False
    assert online["registered"] is True
    assert online["configured"] is True
    assert online["availability"] == "available"
    assert online["available_actions"] == ["test_connection"]

    status_code, payload = asyncio.run(
        manager.perform_action(manage, "fake.api", "test_connection")
    )
    assert status_code == 200
    assert payload["ok"] is True
    assert payload["state"] == "success"
    assert payload["error_code"] is None
    assert isinstance(payload["checked_at"], str)
    assert len(source.requests) == 1


def test_public_provider_view_has_no_account_state(
    tmp_path: Path, sqlite_repositories: Any
) -> None:
    descriptor = _FakeSourceDescriptor("bangumi.public", label="Bangumi 公开 API")
    registry = _FakeRegistry((_FakeDescriptor("bangumi"),), {"bangumi.public": descriptor})
    manager, _service_instance = _manager(sqlite_repositories, tmp_path / "data", registry=registry)
    online = manager.get_provider("bangumi.public")
    assert online["auth"] is None
    assert online["auth_kind"] == "none"
    assert online["configured"] is True
    assert online["availability"] == "available"
    assert online["available_actions"] == ["test_connection"]
    assert online["last_test"] == {
        "state": "untested",
        "ok": None,
        "error_code": None,
        "message": None,
        "checked_at": None,
    }


def test_public_test_connection_persists_last_test(
    tmp_path: Path, sqlite_repositories: Any, owner_and_context: Any
) -> None:
    _, _, _, context = owner_and_context
    manage = _manage_context(context)
    source = _FakeSource()
    descriptor = _FakeSourceDescriptor("bangumi.public", label="Bangumi 公开 API")
    registry = _FakeRegistry(
        (_FakeDescriptor("bangumi"),),
        {"bangumi.public": descriptor},
        probes={"bangumi.public": source},
    )
    manager, _service_instance = _manager(
        sqlite_repositories,
        tmp_path / "data",
        registry=registry,
        connection_tests=RepositorySourceConnectionTestStore(sqlite_repositories),
    )

    status_code, payload = asyncio.run(
        manager.perform_action(manage, "bangumi.public", "test_connection")
    )
    assert status_code == 200
    assert payload["state"] == "success"
    assert len(source.requests) == 1
    assert source.requests[0].limit == 1
    last_test = manager.get_provider(
        "bangumi.public",
        owner=(context.tenant_id, context.authorization_subject_ref or context.principal_id),
    )["last_test"]
    assert last_test["state"] == "success"
    assert last_test["ok"] is True
    assert isinstance(last_test["checked_at"], str)


def test_online_test_connection_reports_provider_error(
    tmp_path: Path, sqlite_repositories: Any, owner_and_context: Any
) -> None:
    _, _, _, context = owner_and_context
    manage = _manage_context(context)
    source = _FakeSource(error=ProviderError(kind="unavailable"))
    descriptor = _FakeSourceDescriptor("fake.api", label="Fake API")
    registry = _FakeRegistry(
        (_FakeDescriptor("fake"),), {"fake.api": descriptor}, probes={"fake.api": source}
    )
    manager, _service_instance = _manager(sqlite_repositories, tmp_path / "data", registry=registry)
    status_code, payload = asyncio.run(
        manager.perform_action(manage, "fake.api", "test_connection")
    )
    assert status_code == 200
    assert payload["ok"] is False
    assert payload["state"] == "failed"
    assert payload["error_code"] == "unavailable"


def test_real_registry_lists_public_account_and_archive_sources(
    tmp_path: Path, sqlite_repositories: Any
) -> None:
    registry = build_registry((ProviderConfig(provider_id="bangumi", enabled=True),))
    manager, _service_instance = _manager(sqlite_repositories, tmp_path / "data", registry=registry)
    ids = [item["id"] for item in manager.list_providers()]
    assert ids.index("bangumi.public") < ids.index("bangumi.account")
    assert ids.index("bangumi.account") < ids.index(ARCHIVE_PROVIDER_ID)

    public = manager.get_provider("bangumi.public")
    assert public["name"] == "Bangumi 公开 API"
    assert public["builtin"] is False
    assert public["configured"] is True
    assert public["availability"] == "available"
    assert public["available_actions"] == ["test_connection"]
    assert public["auth"] is None

    account = manager.get_provider("bangumi.account")
    assert account["name"] == "Bangumi 账户 API"
    assert account["auth"]["required"] is True
    assert account["auth"]["status"] == "disconnected"
    assert account["auth"]["oauth_available"] is False
    assert account["auth"]["oauth_hint"] == "尚未配置 OAuth 应用"
    assert [item["id"] for item in account["auth"]["capabilities"]] == [
        "account.identity.read",
        "collection.read",
        "progress.read",
        "collection.write",
    ]
    states = {item["id"]: item["state"] for item in account["auth"]["capabilities"]}
    assert states["collection.read"] == "pending_authorization"
    assert states["progress.read"] == "pending_authorization"
    assert states["collection.write"] == "not_implemented"
    assert account["available_actions"] == [
        "authorize",
        "authenticate",
        "test_connection",
    ]


def test_legacy_provider_id_is_no_longer_a_view_id(
    tmp_path: Path, sqlite_repositories: Any
) -> None:
    registry = build_registry((ProviderConfig(provider_id="bangumi", enabled=True),))
    manager, _service_instance = _manager(sqlite_repositories, tmp_path / "data", registry=registry)
    with pytest.raises(ServiceError) as missing:
        manager.get_provider("bangumi")
    assert missing.value.code == "not_found"
    with pytest.raises(ServiceError) as legacy:
        manager.get_provider("bangumi.api")
    assert legacy.value.code == "not_found"


def test_archive_import_and_api_reference_share_media_identity(
    tmp_path: Path, sqlite_repositories: Any, owner_and_context: Any
) -> None:
    _, _, _, context = owner_and_context
    maintain = replace(
        context,
        scopes=frozenset(context.scopes)
        | {"catalog.maintain", "catalog.read", "catalog.local.write"},
    )
    archive_path = _write_archive(tmp_path / "local.zip")
    registry = build_registry(
        (
            ProviderConfig(
                provider_id="bangumi",
                enabled=True,
                archive_paths=(archive_path,),
            ),
        )
    )
    catalog = CatalogService(sqlite_repositories, registry)
    ref = ProviderEntityRef("bangumi", "work", "123")
    entity = ProviderEntity(
        ref=ref,
        media_type="anime",
        entity_kind="work",
        titles=(ProviderTitle("Cowboy Bebop"),),
    )

    result = asyncio.run(
        catalog.import_entities(
            maintain,
            provider_id="bangumi",
            snapshot_version="archive-v1",
            entities=[entity],
            source_id="bangumi.archive",
        )
    )
    assert result.status == "active"
    assert result.created_media == 1

    imported = asyncio.run(catalog.resolve_external_ref(maintain, ref))
    assert imported is not None
    materialized = asyncio.run(catalog.ensure_external_entity(maintain, ref))
    assert materialized.media_id == imported.media_id
