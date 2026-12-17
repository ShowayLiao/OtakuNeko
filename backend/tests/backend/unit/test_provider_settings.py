"""Contract tests for source settings schemas, state and the settings service."""

from __future__ import annotations

from concurrent.futures import ThreadPoolExecutor
from dataclasses import FrozenInstanceError, replace
from datetime import UTC, datetime, timedelta
from threading import Event, Lock, get_ident
from typing import Any

import pytest
from tests.backend.support.source_settings_store import MemorySourceSettingsStore

from otakuneko_services.contracts import ServiceError, ServiceRequestContext
from otakuneko_services.provider_settings import (
    BANGUMI_ARCHIVE_SCHEMA,
    BANGUMI_PUBLIC_SCHEMA,
    BUILTIN_SOURCE_IDS,
    SECRET_PLACEHOLDER,
    TMDB_SOURCE_SCHEMA,
    SourceConfigurationError,
    SourceConfigurationField,
    SourceConfigurationSchema,
    SourceSettings,
    SourceSettingsService,
)


class _Clock:
    def __init__(self, value: datetime | None = None) -> None:
        self.value = value or datetime(2026, 1, 1, tzinfo=UTC)

    def __call__(self) -> datetime:
        current = self.value
        self.value = current + timedelta(seconds=1)
        return current


class _Holder:
    def __init__(self, initial: Any = "initial") -> None:
        self.registry = initial
        self.published: list[Any] = []
        self.failures: int = 0

    def snapshot(self) -> Any:
        return self.registry

    def publish(self, registry: Any) -> None:
        if self.failures:
            self.failures -= 1
            raise RuntimeError("publish failed")
        self.registry = registry
        self.published.append(registry)


class _SecretWriter:
    def __init__(self) -> None:
        self.saved: dict[str, list[str]] = {}
        self.deleted: list[str] = []

    def save(self, source_id: str, value: str) -> str:
        self.saved.setdefault(source_id, []).append(value)
        return f"srccred_{source_id}"

    def configured(self, source_id: str) -> bool:
        return bool(self.saved.get(source_id))

    def delete(self, source_id: str) -> None:
        self.deleted.append(source_id)
        self.saved.pop(source_id, None)


def _context(scopes: frozenset[str] = frozenset({"catalog.manage"})) -> ServiceRequestContext:
    return ServiceRequestContext(
        principal_id="principal-1",
        principal_kind="local_owner",
        tenant_id="tenant-1",
        scopes=scopes,
        auth_method="local_session",
        session_ref=None,
        authorization_subject_ref=None,
        request_id="request-1",
    )


def _defaults() -> tuple[SourceSettings, ...]:
    return tuple(
        SourceSettings(source_id=source_id, enabled=True, configuration={})
        for source_id in BUILTIN_SOURCE_IDS
    )


def _build(effective: Any) -> tuple[tuple[str, bool], ...]:
    return tuple(sorted((item.source_id, item.enabled) for item in effective))


def _service(
    *,
    store: MemorySourceSettingsStore | None = None,
    holder: _Holder | None = None,
    **kwargs: Any,
) -> tuple[SourceSettingsService, MemorySourceSettingsStore, _Holder]:
    store = store or MemorySourceSettingsStore()
    holder = holder or _Holder()
    service = SourceSettingsService(
        store=store,
        holder=holder,
        build_snapshot=_build,
        defaults=kwargs.pop("defaults", _defaults()),
        now=_Clock(),
        **kwargs,
    )
    return service, store, holder


def test_source_settings_are_immutable_and_validate_their_state() -> None:
    settings = SourceSettings(
        source_id="bangumi.public", enabled=True, configuration={"language": "zh-CN"}
    )
    assert settings.revision == 0
    with pytest.raises(FrozenInstanceError):
        settings.enabled = False  # type: ignore[misc]
    with pytest.raises(TypeError):
        settings.configuration["language"] = "en"  # type: ignore[index]
    with pytest.raises(ValueError):
        SourceSettings(source_id="", enabled=True)
    with pytest.raises(ValueError):
        SourceSettings(source_id="bangumi.public", enabled=True, revision=-1)


def test_BANGUMI_PUBLIC_SCHEMA_accepts_only_trusted_https_base_urls() -> None:
    assert BANGUMI_PUBLIC_SCHEMA.validate({}) == {}
    validated = BANGUMI_PUBLIC_SCHEMA.validate(
        {"base_url": "https://api.bgm.tv", "language": "zh-CN"}
    )
    assert dict(validated) == {"base_url": "https://api.bgm.tv", "language": "zh-CN"}
    for bad in (
        {"base_url": "http://api.bgm.tv"},
        {"base_url": "https://evil.example"},
        {"base_url": "https://user:pass@api.bgm.tv"},
        {"base_url": "https://api.bgm.tv:8443"},
        {"language": "not a language"},
        {"unknown": "field"},
    ):
        with pytest.raises(SourceConfigurationError):
            BANGUMI_PUBLIC_SCHEMA.validate(bad)


def test_bangumi_archive_schema_reuses_archive_host_validation() -> None:
    assert BANGUMI_ARCHIVE_SCHEMA.validate({}) == {}
    validated = BANGUMI_ARCHIVE_SCHEMA.validate(
        {"archive_url": "https://github.com/bangumi/archive/releases/download/v1.zip"}
    )
    assert dict(validated)["archive_url"].startswith("https://github.com/")
    release_asset = BANGUMI_ARCHIVE_SCHEMA.validate(
        {"archive_url": "https://release-assets.githubusercontent.com/bangumi/dump.zip"}
    )
    assert dict(release_asset)["archive_url"].startswith(
        "https://release-assets.githubusercontent.com/"
    )
    with pytest.raises(SourceConfigurationError):
        BANGUMI_ARCHIVE_SCHEMA.validate({"archive_url": "https://evil.example/v1.zip"})


def test_locked_and_secret_fields_never_leak_values() -> None:
    schema = SourceConfigurationSchema(
        source_id="bangumi.public",
        fields=(
            SourceConfigurationField(
                key="deployment", label="Deployment", type="string", locked=True
            ),
            SourceConfigurationField(key="token", label="Token", type="secret"),
        ),
    )
    schema.validate(
        {"deployment": "fixed", "token": "secret-value"},
        current={"deployment": "fixed"},
    )
    with pytest.raises(SourceConfigurationError):
        schema.validate({"deployment": "changed"}, current={"deployment": "fixed"})
    fields = schema.public_fields({"deployment": "fixed", "token": "secret-value"})
    by_key = {field["key"]: field for field in fields}
    assert "value" not in by_key["token"]
    assert by_key["token"]["secret"] is True
    assert by_key["deployment"]["locked"] is True
    assert by_key["deployment"]["value"] == "fixed"


def test_service_merges_defaults_and_marks_unpersisted_revision_zero() -> None:
    service, store, holder = _service()
    assert store.list_all() == ()
    listed = {item.source_id: item for item in service.list_all()}
    assert set(listed) == set(BUILTIN_SOURCE_IDS)
    assert all(item.revision == 0 for item in listed.values())
    assert holder.registry == "initial"


def test_service_update_persists_and_publishes_one_snapshot() -> None:
    service, store, holder = _service()
    updated = service.update(
        context=_context(),
        source_id="bangumi.public",
        enabled=False,
        configuration={"language": "zh-CN"},
    )
    assert updated.revision == 1
    assert updated.enabled is False
    assert dict(updated.configuration) == {"language": "zh-CN"}
    assert store.get("bangumi.public") == updated
    assert holder.registry == _build(service.list_all())
    assert len(holder.published) == 1


def test_service_rejects_unknown_sources_and_missing_scope() -> None:
    service, _store, _holder = _service()
    with pytest.raises(ServiceError) as missing:
        service.update(context=_context(), source_id="unknown.api", enabled=False)
    assert missing.value.code == "not_found"
    with pytest.raises(ServiceError) as denied:
        service.update(
            context=_context(scopes=frozenset()), source_id="bangumi.public", enabled=False
        )
    assert denied.value.code == "permission_denied"


def test_service_conflict_reports_current_revision_and_keeps_state() -> None:
    service, store, holder = _service()
    first = service.update(context=_context(), source_id="bangumi.public", enabled=False)
    published = list(holder.published)
    with pytest.raises(ServiceError) as stale:
        service.update(
            context=_context(),
            source_id="bangumi.public",
            enabled=True,
            expected_revision=first.revision - 1,
        )
    assert stale.value.code == "conflict"
    assert stale.value.current_revision == first.revision
    assert store.get("bangumi.public") == first
    assert holder.published == published


def test_service_converts_a_lost_race_into_a_conflict() -> None:
    store = MemorySourceSettingsStore()
    service, _store, holder = _service(store=store)
    published = list(holder.published)
    original_upsert = store.upsert

    def _racing_upsert(settings: SourceSettings, **kwargs: Any) -> SourceSettings:
        # Another writer commits revision 1 between our read and our CAS write.
        store._rows[settings.source_id] = SourceSettings(
            source_id=settings.source_id, enabled=True, configuration={}, revision=1
        )
        return original_upsert(settings, **kwargs)

    store.upsert = _racing_upsert  # type: ignore[method-assign]
    with pytest.raises(ServiceError) as conflict:
        service.update(context=_context(), source_id="bangumi.public", enabled=False)
    assert conflict.value.code == "conflict"
    assert conflict.value.current_revision == 1
    assert holder.published == published


def test_service_rejects_invalid_configuration_without_side_effects() -> None:
    service, store, holder = _service()
    with pytest.raises(ServiceError) as invalid:
        service.update(
            context=_context(),
            source_id="bangumi.archive",
            configuration={"archive_url": "https://evil.example/archive.zip"},
        )
    assert invalid.value.code == "invalid_request"
    assert store.list_all() == ()
    assert holder.published == []
    assert service.get("bangumi.archive").revision == 0  # type: ignore[union-attr]


def test_service_rebuilds_and_republishes_when_publish_fails() -> None:
    service, store, holder = _service()
    holder.failures = 1
    updated = service.update(context=_context(), source_id="bangumi.public", enabled=False)
    assert store.get("bangumi.public") == updated
    assert holder.registry == _build(service.list_all())
    assert len(holder.published) == 1


def test_service_enforces_deployment_locked_sources() -> None:
    service, _store, _holder = _service(forced_disabled_source_ids=frozenset({"bangumi.public"}))
    assert service.get("bangumi.public").enabled is False  # type: ignore[union-attr]
    with pytest.raises(ServiceError) as locked:
        service.update(context=_context(), source_id="bangumi.public", enabled=True)
    assert locked.value.code == "deployment_locked"


def test_service_noop_update_returns_current_without_persisting() -> None:
    service, store, holder = _service()
    current = service.get("bangumi.public")
    assert current is not None
    result = service.update(context=_context(), source_id="bangumi.public")
    assert result is current
    assert store.list_all() == ()
    assert holder.published == []


def test_tmdb_source_schema_validates_language_and_hides_secrets() -> None:
    assert dict(TMDB_SOURCE_SCHEMA.validate({"language": "zh-CN"})) == {"language": "zh-CN"}
    assert dict(TMDB_SOURCE_SCHEMA.validate({})) == {}
    for bad in (
        {"language": "not a language"},
        {"unknown": "field"},
    ):
        with pytest.raises(SourceConfigurationError):
            TMDB_SOURCE_SCHEMA.validate(bad)

    fields = {
        item["key"]: item
        for item in TMDB_SOURCE_SCHEMA.public_fields(
            {"language": "en-US", "access_token": SECRET_PLACEHOLDER}
        )
    }
    assert fields["language"]["value"] == "en-US"
    assert fields["access_token"]["secret"] is True
    assert "value" not in fields["access_token"]


def test_tmdb_secret_is_stored_out_of_band_and_never_persisted() -> None:
    writer = _SecretWriter()
    service, store, holder = _service(secret_writer=writer)

    updated = service.update(
        context=_context(),
        source_id="tmdb.api",
        configuration={"language": "zh-CN", "access_token": "tmdb-token-canary"},
    )

    assert dict(updated.configuration) == {"language": "zh-CN"}
    assert "tmdb-token-canary" not in repr(updated)
    assert writer.saved == {"tmdb.api": ["tmdb-token-canary"]}
    assert service.credential_configured("tmdb.api") is True
    assert store.get("tmdb.api") == updated
    assert holder.published

    # The masked placeholder keeps the stored credential while other fields change.
    service.update(
        context=_context(),
        source_id="tmdb.api",
        configuration={"access_token": SECRET_PLACEHOLDER, "language": "en-US"},
    )
    assert writer.saved == {"tmdb.api": ["tmdb-token-canary"]}
    assert dict(service.get("tmdb.api").configuration) == {"language": "en-US"}  # type: ignore[union-attr]

    cleared = service.clear_credential(context=_context(), source_id="tmdb.api")
    assert writer.deleted == ["tmdb.api"]
    assert cleared == service.get("tmdb.api")
    assert service.credential_configured("tmdb.api") is False


def test_tmdb_invalid_configuration_never_stores_a_secret() -> None:
    writer = _SecretWriter()
    service, store, holder = _service(secret_writer=writer)

    with pytest.raises(ServiceError) as invalid:
        service.update(
            context=_context(),
            source_id="tmdb.api",
            configuration={"language": "not a language", "access_token": "tmdb-token-canary"},
        )

    assert invalid.value.code == "invalid_request"
    assert writer.saved == {}
    assert store.list_all() == ()
    assert holder.published == []


def test_tmdb_secret_update_without_a_writer_is_actionable() -> None:
    service, _store, _holder = _service()

    with pytest.raises(ServiceError) as unavailable:
        service.update(
            context=_context(),
            source_id="tmdb.api",
            configuration={"access_token": "tmdb-token-canary"},
        )

    assert unavailable.value.code == "credential_unavailable"


def test_secret_probe_counts_deployment_material() -> None:
    service, _store, _holder = _service(secret_probe=lambda source_id: source_id == "tmdb.api")

    assert service.credential_configured("tmdb.api") is True
    assert service.credential_configured("bangumi.public") is False


def test_tmdb_source_is_locked_when_the_deployment_disallows_it() -> None:
    service, _store, _holder = _service(forced_disabled_source_ids=frozenset({"tmdb.api"}))

    assert service.get("tmdb.api").enabled is False  # type: ignore[union-attr]
    with pytest.raises(ServiceError) as locked:
        service.update(context=_context(), source_id="tmdb.api", enabled=True)
    assert locked.value.code == "deployment_locked"


def test_apply_persisted_publishes_the_effective_snapshot() -> None:
    store = MemorySourceSettingsStore(
        (
            SourceSettings("bangumi.public", False, {"language": "zh-CN"}, 4),
            SourceSettings("bangumi.archive", True, {}, 2),
        )
    )
    service, _store, holder = _service(store=store)
    effective = service.apply_persisted()
    assert holder.registry == _build(effective)
    assert service.get("bangumi.public").revision == 4  # type: ignore[union-attr]
    assert service.get("bangumi.public").enabled is False  # type: ignore[union-attr]


def test_updated_settings_use_the_injected_clock() -> None:
    clock = _Clock(datetime(2030, 5, 4, 3, 2, 1, tzinfo=UTC))
    service = SourceSettingsService(
        store=MemorySourceSettingsStore(),
        holder=_Holder(),
        build_snapshot=_build,
        defaults=_defaults(),
        now=clock,
    )
    updated = service.update(context=_context(), source_id="bangumi.public", enabled=False)
    assert updated.updated_at == "2030-05-04T03:02:01+00:00"
    assert replace(updated, revision=2).revision == 2


def test_concurrent_source_updates_publish_a_snapshot_containing_both_writes() -> None:
    store = MemorySourceSettingsStore()
    holder = _Holder()
    first_build_started = Event()
    release_first_build = Event()
    second_reader_entered = Event()
    second_thread_id: list[int] = []
    original_list_all = store.list_all

    def observed_list_all() -> Any:
        if second_thread_id and get_ident() == second_thread_id[0]:
            second_reader_entered.set()
        return original_list_all()

    store.list_all = observed_list_all  # type: ignore[method-assign]
    build_guard = Lock()
    should_block_first = True

    def blocked_build(effective: Any) -> Any:
        nonlocal should_block_first
        with build_guard:
            block = should_block_first and any(
                item.source_id == "bangumi.public" and not item.enabled for item in effective
            )
            if block:
                should_block_first = False
        if block:
            first_build_started.set()
            assert release_first_build.wait(timeout=2)
        return _build(effective)

    service = SourceSettingsService(
        store=store,
        holder=holder,
        build_snapshot=blocked_build,
        defaults=_defaults(),
    )

    def update_archive() -> SourceSettings:
        second_thread_id.append(get_ident())
        return service.update(context=_context(), source_id="bangumi.archive", enabled=False)

    with ThreadPoolExecutor(max_workers=2) as workers:
        first = workers.submit(
            service.update,
            context=_context(),
            source_id="bangumi.public",
            enabled=False,
        )
        assert first_build_started.wait(timeout=2)
        second = workers.submit(update_archive)
        try:
            assert not second_reader_entered.wait(timeout=0.1)
        finally:
            release_first_build.set()
        first.result(timeout=2)
        second.result(timeout=2)

    assert store.get("bangumi.public").enabled is False  # type: ignore[union-attr]
    assert store.get("bangumi.archive").enabled is False  # type: ignore[union-attr]
    assert holder.registry == _build(service.list_all())
