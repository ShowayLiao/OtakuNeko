"""Integration tests: persisted source settings drive registry and management views."""

from __future__ import annotations

from pathlib import Path
from typing import Any

import pytest
from tests.backend.integration.test_archive_datasets import (
    ARCHIVE_URL,
    _manage_context,
    _service,
    _write_archive,
)
from tests.backend.support.fake_provider import FakeLookup

from otakuneko_infrastructure.provider_registry import (
    ProviderConfig,
    ProviderRegistry,
    ProviderRegistryHolder,
    build_registry,
)
from otakuneko_infrastructure.source_settings_repository import (
    RepositorySourceSettingsStore,
)
from otakuneko_services.archive_datasets import ArchiveSource
from otakuneko_services.contracts import ServiceError
from otakuneko_services.provider_contracts import (
    SourceDescriptor,
    SourceRegistration,
)
from otakuneko_services.provider_management import ARCHIVE_PROVIDER_ID, ProviderManager
from otakuneko_services.provider_settings import (
    BUILTIN_SOURCE_IDS,
    SourceSettings,
    SourceSettingsService,
)

_OTHER_ARCHIVE_URL = "https://bangumi.github.io/other-archive.zip"

_ARCHIVE_SOURCE = SourceRegistration(
    SourceDescriptor(
        source_id="bangumi.archive",
        provider_id="bangumi",
        kind="offline_archive",
        capabilities=frozenset({"lookup_search", "lookup_detail"}),
        media_types=frozenset({"anime"}),
        entity_kinds=frozenset({"work"}),
        priority=10,
        label="Bangumi Archive",
    ),
    lookup=FakeLookup(),
)


def _defaults() -> tuple[SourceSettings, ...]:
    return tuple(
        SourceSettings(source_id=source_id, enabled=True, configuration={})
        for source_id in BUILTIN_SOURCE_IDS
    )


def _build_snapshot(effective: Any) -> ProviderRegistry:
    enabled = frozenset(item.source_id for item in effective if item.enabled)
    return build_registry(
        (ProviderConfig(provider_id="bangumi", enabled=True),),
        additional_sources=(_ARCHIVE_SOURCE,),
        enabled_source_ids=enabled,
    )


def _settings(
    repositories: Any,
    holder: ProviderRegistryHolder,
    *,
    defaults: tuple[SourceSettings, ...] | None = None,
) -> SourceSettingsService:
    return SourceSettingsService(
        store=RepositorySourceSettingsStore(repositories),
        holder=holder,
        build_snapshot=_build_snapshot,
        defaults=defaults or _defaults(),
    )


def _archive_service(repositories: Any, data_root: Path, *, http_client_factory: Any = None) -> Any:
    service, _jobs, _lookup = _service(
        repositories,
        data_root,
        sources=[
            ArchiveSource("bangumi.archive", "bangumi", "Bangumi Archive", archive_url=ARCHIVE_URL)
        ],
        http_client_factory=http_client_factory,
    )
    return service


def _manager(
    repositories: Any, data_root: Path
) -> tuple[ProviderManager, SourceSettingsService, ProviderRegistryHolder, Any]:
    archive = _archive_service(repositories, data_root)
    holder = ProviderRegistryHolder(_build_snapshot(_defaults()))
    settings = _settings(repositories, holder)
    settings.apply_persisted()
    manager = ProviderManager(registry=holder, archive_datasets=archive, settings=settings)
    return manager, settings, holder, archive


def _view(manager: ProviderManager, provider_id: str) -> dict[str, Any]:
    return manager.get_provider(provider_id)


def test_disabling_online_source_leaves_archive_registered_and_enabled(
    sqlite_repositories: Any, tmp_path: Path
) -> None:
    manager, settings, holder, _archive = _manager(sqlite_repositories, tmp_path)
    assert _view(manager, "bangumi.public")["enabled"] is True
    assert _view(manager, "bangumi.archive")["enabled"] is True

    settings.update(context=_manage_context(_context()), source_id="bangumi.public", enabled=False)

    online = _view(manager, "bangumi.public")
    archive = _view(manager, "bangumi.archive")
    assert online["enabled"] is False
    assert online["registered"] is True
    assert online["availability"] == "disabled"
    assert "test_connection" not in online["available_actions"]
    assert "enable" in online["actions"]
    assert archive["enabled"] is True
    assert archive["registered"] is True
    assert holder.lookup_source("bangumi.public") is None
    assert holder.lookup_source("bangumi.archive") is not None


def test_disabling_archive_leaves_online_lookup_available(
    sqlite_repositories: Any, tmp_path: Path
) -> None:
    manager, settings, holder, _archive = _manager(sqlite_repositories, tmp_path)

    settings.update(context=_manage_context(_context()), source_id="bangumi.archive", enabled=False)

    archive = _view(manager, "bangumi.archive")
    online = _view(manager, "bangumi.public")
    assert archive["enabled"] is False
    assert archive["registered"] is True
    assert archive["availability"] == "disabled"
    assert online["enabled"] is True
    assert holder.lookup_source("bangumi.archive") is None
    assert holder.lookup_source("bangumi.public") is not None


def test_management_view_exposes_real_enabled_and_schema(
    sqlite_repositories: Any, tmp_path: Path
) -> None:
    manager, _settings, _holder, _archive = _manager(sqlite_repositories, tmp_path)
    view = _view(manager, "bangumi.public")
    assert view["provider_id"] == "bangumi"
    assert view["source_id"] == "bangumi.public"
    assert view["revision"] == 0
    assert {field["key"] for field in view["configuration_schema"]} == {
        "base_url",
        "language",
    }
    assert view["last_test"] == {
        "state": "untested",
        "ok": None,
        "error_code": None,
        "message": None,
        "checked_at": None,
    }
    assert "apply" in view["actions"]
    assert view["detail_path"] == "/console/settings/data-sources/bangumi.public"

    archive = _view(manager, "bangumi.archive")
    assert archive["source_id"] == "bangumi.archive"
    assert archive["detail_path"] == "/console/settings/data-sources/bangumi.archive"
    assert {field["key"] for field in archive["configuration_schema"]} == {"archive_url"}


def test_source_ids_are_accepted_wherever_the_view_id_is(
    sqlite_repositories: Any, tmp_path: Path
) -> None:
    manager, _settings, _holder, _archive = _manager(sqlite_repositories, tmp_path)
    context = _manage_context(_context())

    assert _view(manager, "bangumi.public")["id"] == "bangumi.public"
    assert _view(manager, "bangumi.public")["source_id"] == "bangumi.public"
    assert manager.configuration("bangumi.public")["source_id"] == "bangumi.public"
    status, view = _run(
        manager.perform_action(
            context,
            "bangumi.public",
            "apply",
            {"configuration": {"language": "en"}, "expected_revision": 0},
        )
    )
    assert status == 200
    assert view["id"] == "bangumi.public"
    assert view["configuration"] == {"language": "en"}
    assert _view(manager, "bangumi.archive")["id"] == "bangumi.archive"


def test_enable_and_disable_actions_persist_and_rebuild_the_snapshot(
    sqlite_repositories: Any, tmp_path: Path
) -> None:
    manager, _settings, holder, _archive = _manager(sqlite_repositories, tmp_path)
    context = _manage_context(_context())

    _status, disabled = _run(manager.perform_action(context, "bangumi.public", "disable", {}))
    assert disabled["enabled"] is False
    assert holder.lookup_source("bangumi.public") is None

    _status, enabled = _run(
        manager.perform_action(context, "bangumi.public", "enable", {"expected_revision": 1})
    )
    assert enabled["enabled"] is True
    assert enabled["revision"] == 2
    assert holder.lookup_source("bangumi.public") is not None


def test_apply_action_persists_configuration_and_enforces_revision_cas(
    sqlite_repositories: Any, tmp_path: Path
) -> None:
    manager, settings, _holder, _archive = _manager(sqlite_repositories, tmp_path)
    context = _manage_context(_context())

    status, view = _run(
        manager.perform_action(
            context,
            "bangumi.public",
            "apply",
            {"configuration": {"language": "zh-CN"}, "expected_revision": 0},
        )
    )
    assert status == 200
    assert view["revision"] == 1
    assert view["configuration"] == {"language": "zh-CN"}
    assert settings.get("bangumi.public").revision == 1  # type: ignore[union-attr]

    with pytest.raises(ServiceError) as conflict:
        _run(
            manager.perform_action(
                context,
                "bangumi.public",
                "apply",
                {"configuration": {"language": "en"}, "expected_revision": 0},
            )
        )
    assert conflict.value.code == "conflict"
    assert conflict.value.current_revision == 1
    assert settings.get("bangumi.public").configuration["language"] == "zh-CN"  # type: ignore[union-attr]


def test_rejected_configuration_leaves_registry_and_state_intact(
    sqlite_repositories: Any, tmp_path: Path
) -> None:
    manager, settings, holder, _archive = _manager(sqlite_repositories, tmp_path)
    context = _manage_context(_context())
    before = holder.snapshot()

    with pytest.raises(ServiceError) as invalid:
        _run(
            manager.perform_action(
                context,
                "bangumi.public",
                "apply",
                {"configuration": {"base_url": "http://evil.example"}},
            )
        )
    assert invalid.value.code == "invalid_request"
    assert holder.snapshot() is before
    assert settings.get("bangumi.public").revision == 0  # type: ignore[union-attr]
    assert _view(manager, "bangumi.public")["enabled"] is True


def test_writes_require_manage_scope(
    sqlite_repositories: Any, tmp_path: Path, owner_and_context: Any
) -> None:
    manager, _settings, _holder, _archive = _manager(sqlite_repositories, tmp_path)
    _owner, _session, _identity, context = owner_and_context

    with pytest.raises(ServiceError) as denied:
        _run(manager.perform_action(context, "bangumi.public", "disable", {}))
    assert denied.value.code == "permission_denied"
    assert _view(manager, "bangumi.public")["enabled"] is True


def test_persisted_settings_survive_a_simulated_restart(
    sqlite_repositories: Any, tmp_path: Path
) -> None:
    first_manager, first_settings, _holder, _archive = _manager(sqlite_repositories, tmp_path)
    context = _manage_context(_context())
    _run(
        first_manager.perform_action(
            context,
            "bangumi.public",
            "apply",
            {"configuration": {"language": "zh-CN", "base_url": "https://api.bgm.tv"}},
        )
    )
    _run(first_manager.perform_action(context, "bangumi.archive", "disable", {}))

    archive = _archive_service(sqlite_repositories, tmp_path)
    restarted_holder = ProviderRegistryHolder(
        build_registry((ProviderConfig(provider_id="bangumi", enabled=True),))
    )
    restarted = _settings(sqlite_repositories, restarted_holder)
    restarted.apply_persisted()
    manager = ProviderManager(
        registry=restarted_holder, archive_datasets=archive, settings=restarted
    )

    online = _view(manager, "bangumi.public")
    archived = _view(manager, "bangumi.archive")
    assert online["configuration"] == {
        "language": "zh-CN",
        "base_url": "https://api.bgm.tv",
    }
    assert online["revision"] == 1
    assert online["enabled"] is True
    assert archived["enabled"] is False
    assert restarted_holder.lookup_source("bangumi.public") is not None
    assert restarted_holder.lookup_source("bangumi.archive") is None
    assert first_settings.get("bangumi.public").revision == 1  # type: ignore[union-attr]


def test_last_test_placeholder_matches_the_contract_shape(
    sqlite_repositories: Any, tmp_path: Path
) -> None:
    manager, _settings, _holder, _archive = _manager(sqlite_repositories, tmp_path)
    view = _view(manager, "bangumi.public")
    # No probe ran yet. The field is present with an explicit "never tested" shape,
    # matching the frontend contract instead of omitting it.
    assert view["last_test"] == {
        "state": "untested",
        "ok": None,
        "error_code": None,
        "message": None,
        "checked_at": None,
    }


def _context() -> Any:
    from otakuneko_services.contracts import ServiceRequestContext

    return ServiceRequestContext(
        principal_id="principal-1",
        principal_kind="local_owner",
        tenant_id="tenant-1",
        scopes=frozenset(),
        auth_method="local_session",
        session_ref=None,
        authorization_subject_ref=None,
        request_id="request-1",
    )


def _run(awaitable: Any) -> Any:
    import asyncio

    return asyncio.run(awaitable)


class _FakeChecksumResponse:
    status_code = 200
    text = "c" * 64 + "  other-archive.zip\n"


class _FakeHttpClient:
    def __init__(self) -> None:
        self.urls: list[str] = []

    async def __aenter__(self) -> _FakeHttpClient:
        return self

    async def __aexit__(self, *exc: object) -> None:
        return None

    async def get(self, url: str, timeout: Any = None) -> _FakeChecksumResponse:
        self.urls.append(url)
        return _FakeChecksumResponse()


_OTHER_ARCHIVE_URL = "https://bangumi.github.io/other-archive.zip"


def test_persisted_archive_url_drives_check_update(
    sqlite_repositories: Any, tmp_path: Path, owner_and_context: Any
) -> None:
    # The archive URL saved through the management configuration must be the
    # one used by update checks, instead of the deployment default.
    _, _, _, context = owner_and_context
    manage = _manage_context(context)
    fake_client = _FakeHttpClient()
    archive = _archive_service(
        sqlite_repositories, tmp_path / "data", http_client_factory=lambda: fake_client
    )
    holder = ProviderRegistryHolder(_build_snapshot(_defaults()))
    settings = _settings(sqlite_repositories, holder)
    settings.apply_persisted()
    manager = ProviderManager(registry=holder, archive_datasets=archive, settings=settings)
    installed = _run(
        archive.install_from_path(
            manage,
            _write_archive(tmp_path / "v1.zip"),
            version="v1",
            request_key="archive-url-check",
        )
    )
    assert installed["status"] == "succeeded", installed

    settings.update(
        context=manage,
        source_id="bangumi.archive",
        configuration={"archive_url": _OTHER_ARCHIVE_URL},
    )

    status_code, payload = _run(manager.perform_action(manage, ARCHIVE_PROVIDER_ID, "check_update"))

    assert status_code == 200
    assert payload["error_code"] is None
    assert fake_client.urls == [f"{_OTHER_ARCHIVE_URL}.sha256"]
