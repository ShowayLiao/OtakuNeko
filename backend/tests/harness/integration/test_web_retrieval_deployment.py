"""WEB-R1 §11.2: owner-managed web retrieval deployment and its HTTP surface.

These tests pin the persisted deployment service (encrypted Key at rest,
optimistic revision, pause/resume, Key replacement, remove, multi-owner
isolation, bounded parameters) and the ``GET/PATCH
/api/v2/agent/web-retrieval/config`` routes (owner-only, 409 conflict codes,
400 argument validation, and no Key plaintext in any response).
"""

from __future__ import annotations

import json
import sqlite3
import threading
from collections.abc import Iterator, Sequence
from concurrent.futures import ThreadPoolExecutor
from contextlib import contextmanager
from dataclasses import replace
from pathlib import Path
from typing import Any

import pytest
from starlette.testclient import TestClient
from tests.backend.integration.test_http_media import _client
from tests.backend.integration.test_http_media import _config as _http_config

from otakuneko_backend.config import BackendConfig
from otakuneko_backend.http_api import create_app
from otakuneko_backend.web_retrieval_access import (
    WEB_RETRIEVAL_PAUSED_CODE,
    WEB_RETRIEVAL_UNCONFIGURED_CODE,
    web_retrieval_settings_view,
)
from otakuneko_backend.web_retrieval_deployment import (
    WEB_RETRIEVAL_CREDENTIAL_TABLE,
    WEB_RETRIEVAL_DEPLOYMENT_TABLE,
    WEB_RETRIEVAL_PARAMETER_LIMITS,
    WebRetrievalDeploymentService,
    load_web_retrieval_cipher,
    normalize_web_retrieval_parameters,
    validate_api_key,
    web_retrieval_credential_key_path,
    web_retrieval_owner,
)
from otakuneko_infrastructure.database import SqlExecutor, SqliteDatabase
from otakuneko_infrastructure.repository_sets import SqliteRepositorySet
from otakuneko_services.contracts import ServiceError

CONFIG_PATH = "/api/v2/agent/web-retrieval/config"
_API_KEY = "sk-test-provider-key-123456"
_NEW_API_KEY = "sk-rotated-provider-key-654321"
_ROUTE_API_KEY = "sk-route-provider-key-abcdef"


def _config(tmp_path: Path, **overrides: Any) -> BackendConfig:
    values: dict[str, Any] = {
        "database_backend": "sqlite",
        "sqlite_path": tmp_path / "business.sqlite3",
        "postgres_dsn": None,
        "local_setup_secret": None,
        "trusted_issuers": frozenset(),
        "allow_remote_registration": False,
        "agent_data_dir": tmp_path / "browser-agent",
    }
    values.update(overrides)
    return BackendConfig(**values)


def _owner(principal_id: str = "user-1", tenant_id: str = "tenant-1") -> Any:
    return web_retrieval_owner(
        tenant_id=tenant_id,
        principal_id=principal_id,
        principal_kind="user",
        authorization_subject_ref=None,
        delegation_ref=None,
    )


def _service(
    tmp_path: Path,
) -> tuple[BackendConfig, WebRetrievalDeploymentService]:
    config = _config(tmp_path)
    database = SqliteDatabase(config.sqlite_path)
    SqliteRepositorySet(database).migrate()
    service = WebRetrievalDeploymentService(
        database,
        cipher_factory=lambda: load_web_retrieval_cipher(config.agent_data_dir),
    )
    return config, service


def _database_bytes(sqlite_path: Path) -> bytes:
    parts = [sqlite_path.read_bytes()]
    for suffix in ("-wal", "-shm"):
        sidecar = Path(f"{sqlite_path}{suffix}")
        if sidecar.exists():
            parts.append(sidecar.read_bytes())
    return b"".join(parts)


class _BarrierExecutor(SqlExecutor):
    def __init__(self, wrapped: SqlExecutor, barrier: threading.Barrier | None) -> None:
        super().__init__(wrapped.connection, wrapped.dialect)
        self._barrier = barrier
        self._wait_once = barrier is not None

    def execute(self, sql: str, parameters: Sequence[Any] = ()) -> Any:
        if self._wait_once and sql.startswith(
            "SELECT deployment_id, enabled, params_json, revision"
        ):
            self._wait_once = False
            assert self._barrier is not None
            self._barrier.wait(timeout=10)
        return super().execute(sql, parameters)


class _BarrierDatabase(SqliteDatabase):
    def __init__(self, path: str | Path) -> None:
        super().__init__(path)
        self.read_barrier: threading.Barrier | None = None

    @contextmanager
    def transaction(self, *, foreign_keys: bool = True) -> Iterator[SqlExecutor]:
        with super().transaction(foreign_keys=foreign_keys) as executor:
            yield _BarrierExecutor(executor, self.read_barrier)


# ---------------------------------------------------------------------------
# Deployment service
# ---------------------------------------------------------------------------


def test_first_save_encrypts_the_key_and_persists_only_nonsecret_facts(
    tmp_path: Path,
) -> None:
    config, service = _service(tmp_path)

    snapshot = service.configure(
        _owner(),
        action="save",
        api_key=_API_KEY,
        parameters={"max_calls_per_run": 3},
        expected_revision=0,
    )

    assert snapshot.revision == 1
    assert snapshot.enabled is True
    assert snapshot.credential_configured is True
    assert snapshot.parameters.max_calls_per_run == 3
    assert service.resolve_api_key(snapshot) == _API_KEY

    # The Key is never persisted as plaintext: not in the database (including
    # the WAL/shm sidecars) and not in the auto-created Key-encryption file.
    assert _API_KEY.encode() not in _database_bytes(config.sqlite_path)
    key_path = web_retrieval_credential_key_path(config.agent_data_dir)
    assert key_path.exists()
    assert _API_KEY.encode() not in key_path.read_bytes()
    with sqlite3.connect(config.sqlite_path) as connection:
        ciphertext = connection.execute(
            f"SELECT ciphertext FROM {WEB_RETRIEVAL_CREDENTIAL_TABLE}"
        ).fetchone()[0]
        deployment_row = connection.execute(
            "SELECT deployment_id, params_json, credential_id "
            f"FROM {WEB_RETRIEVAL_DEPLOYMENT_TABLE}"
        ).fetchone()
    assert _API_KEY not in ciphertext
    assert _API_KEY not in json.dumps(deployment_row)
    assert deployment_row[0].startswith("wrd_")
    assert str(deployment_row[2]).startswith("wrc_")

    # Reloading from a fresh service instance (restart) keeps the deployment and
    # can still decrypt the Key.
    restarted = WebRetrievalDeploymentService(
        SqliteDatabase(config.sqlite_path),
        cipher_factory=lambda: load_web_retrieval_cipher(config.agent_data_dir),
    )
    reloaded = restarted.state(_owner(), refresh=True)
    assert reloaded is not None
    assert reloaded.revision == 1
    assert restarted.resolve_api_key(reloaded) == _API_KEY


def test_revision_mismatch_is_reported_with_the_current_revision(tmp_path: Path) -> None:
    _, service = _service(tmp_path)
    first = service.configure(_owner(), action="save", api_key=_API_KEY, expected_revision=0)
    assert first.revision == 1

    with pytest.raises(ServiceError) as caught:
        service.configure(
            _owner(),
            action="save",
            api_key=_NEW_API_KEY,
            expected_revision=0,
        )
    assert caught.value.code == "revision_mismatch"
    assert caught.value.current_revision == 1
    assert service.state(_owner()).revision == 1


def test_concurrent_save_and_pause_cannot_overwrite_each_other(tmp_path: Path) -> None:
    config = _config(tmp_path)
    database = _BarrierDatabase(config.sqlite_path)
    SqliteRepositorySet(database).migrate()
    service = WebRetrievalDeploymentService(
        database,
        cipher_factory=lambda: load_web_retrieval_cipher(config.agent_data_dir),
    )
    owner = _owner()
    configured = service.configure(owner, action="save", api_key=_API_KEY, expected_revision=0)
    database.read_barrier = threading.Barrier(2)
    outcomes: list[tuple[str, Any]] = []
    conflicts: list[tuple[str, ServiceError]] = []

    def run(action: str, call: Any) -> None:
        try:
            outcomes.append((action, call()))
        except ServiceError as error:
            conflicts.append((action, error))

    def pause() -> Any:
        return service.configure(owner, action="pause", expected_revision=configured.revision)

    def save() -> Any:
        return service.configure(
            owner,
            action="save",
            parameters={"max_calls_per_run": 2},
            expected_revision=configured.revision,
        )

    with ThreadPoolExecutor(max_workers=2) as pool:
        futures = [
            pool.submit(run, "pause", pause),
            pool.submit(run, "save", save),
        ]
        for future in futures:
            future.result(timeout=15)
    database.read_barrier = None

    assert len(outcomes) == 1
    assert len(conflicts) == 1
    winner, snapshot = outcomes[0]
    loser, conflict = conflicts[0]
    assert loser != winner
    assert snapshot.revision == configured.revision + 1
    assert conflict.code == "revision_mismatch"
    assert conflict.current_revision == snapshot.revision
    persisted = service.state(owner, refresh=True)
    assert persisted is not None
    assert persisted.revision == snapshot.revision
    assert persisted.enabled is (winner == "save")


def test_concurrent_first_save_keeps_only_the_winning_credential(tmp_path: Path) -> None:
    config = _config(tmp_path)
    database = _BarrierDatabase(config.sqlite_path)
    SqliteRepositorySet(database).migrate()
    service = WebRetrievalDeploymentService(
        database,
        cipher_factory=lambda: load_web_retrieval_cipher(config.agent_data_dir),
    )
    owner = _owner()
    database.read_barrier = threading.Barrier(2)
    outcomes: list[tuple[str, Any]] = []
    conflicts: list[tuple[str, ServiceError]] = []

    def run(label: str, api_key: str) -> None:
        try:
            outcomes.append(
                (
                    label,
                    service.configure(owner, action="save", api_key=api_key, expected_revision=0),
                )
            )
        except ServiceError as error:
            conflicts.append((label, error))

    with ThreadPoolExecutor(max_workers=2) as pool:
        futures = [
            pool.submit(run, "first", _API_KEY),
            pool.submit(run, "second", _NEW_API_KEY),
        ]
        for future in futures:
            future.result(timeout=15)
    database.read_barrier = None

    assert len(outcomes) == 1
    assert len(conflicts) == 1
    winner, snapshot = outcomes[0]
    loser, conflict = conflicts[0]
    assert loser != winner
    assert snapshot.revision == 1
    assert conflict.code == "revision_mismatch"
    assert conflict.current_revision == 1
    persisted = service.state(owner, refresh=True)
    assert persisted is not None
    assert persisted.revision == 1
    assert service.resolve_api_key(persisted) == (_API_KEY if winner == "first" else _NEW_API_KEY)


def test_paused_deployment_blocks_save_and_replace_key_until_resumed(
    tmp_path: Path,
) -> None:
    _, service = _service(tmp_path)
    configured = service.configure(_owner(), action="save", api_key=_API_KEY, expected_revision=0)
    paused = service.configure(_owner(), action="pause", expected_revision=configured.revision)
    assert paused.enabled is False
    assert paused.revision == 2
    assert paused.credential_configured is True

    for action, keyword in (
        ("save", {"parameters": {"max_calls_per_run": 2}}),
        ("replace_key", {"api_key": _NEW_API_KEY}),
    ):
        with pytest.raises(ServiceError) as caught:
            service.configure(_owner(), action=action, expected_revision=2, **keyword)
        assert caught.value.code == "web_retrieval_paused"

    assert service.state(_owner()).enabled is False

    resumed = service.configure(_owner(), action="resume", expected_revision=2)
    assert resumed.enabled is True
    assert resumed.revision == 3
    updated = service.configure(
        _owner(),
        action="save",
        parameters={"max_calls_per_run": 2},
        expected_revision=3,
    )
    assert updated.enabled is True
    assert updated.revision == 4
    assert updated.parameters.max_calls_per_run == 2
    assert service.resolve_api_key(updated) == _API_KEY


def test_replace_key_rotates_the_encrypted_credential(tmp_path: Path) -> None:
    _, service = _service(tmp_path)
    original = service.configure(_owner(), action="save", api_key=_API_KEY, expected_revision=0)
    rotated = service.configure(
        _owner(), action="replace_key", api_key=_NEW_API_KEY, expected_revision=1
    )
    assert rotated.revision == 2
    assert service.resolve_api_key(rotated) == _NEW_API_KEY
    assert original.credential_id == rotated.credential_id
    with pytest.raises(ServiceError, match="invalid_arguments"):
        service.configure(_owner(), action="replace_key", expected_revision=2)


def test_remove_clears_the_credential_and_reads_as_unconfigured(tmp_path: Path) -> None:
    config, service = _service(tmp_path)
    configured = service.configure(_owner(), action="save", api_key=_API_KEY, expected_revision=0)
    removed = service.configure(_owner(), action="remove", expected_revision=configured.revision)
    assert removed.enabled is False
    assert removed.credential_configured is False
    assert removed.revision == 2
    assert service.resolve_api_key(removed) is None

    view = web_retrieval_settings_view(
        config, principal_id="user-1", tenant_id="tenant-1", service=service
    )
    deployment = view["deployment"]
    assert deployment["owner_managed"] is True
    assert deployment["configured"] is False
    assert deployment["key_configured"] is False
    assert deployment["unavailable_reason"] == WEB_RETRIEVAL_UNCONFIGURED_CODE

    # Remove keeps the deployment row; a subsequent save reuses it.
    restored = service.configure(_owner(), action="save", api_key=_NEW_API_KEY, expected_revision=2)
    assert restored.enabled is True
    assert restored.revision == 3
    assert service.resolve_api_key(restored) == _NEW_API_KEY


def test_unconfigured_owner_cannot_pause_resume_or_remove(tmp_path: Path) -> None:
    _, service = _service(tmp_path)

    for action in ("pause", "resume", "remove"):
        with pytest.raises(ServiceError) as caught:
            service.configure(_owner(), action=action, expected_revision=0)
        assert caught.value.code == "web_retrieval_unconfigured"

    assert service.state(_owner()) is None
    with pytest.raises(ServiceError, match="invalid_arguments"):
        service.configure(_owner(), action="save", expected_revision=0)


def test_unknown_action_is_rejected(tmp_path: Path) -> None:
    _, service = _service(tmp_path)
    with pytest.raises(ServiceError, match="invalid_arguments"):
        service.configure(_owner(), action="delete_everything")


def test_multi_owner_isolated(tmp_path: Path) -> None:
    _, service = _service(tmp_path)
    owner_a = _owner("user-a", "tenant-a")
    owner_b = _owner("user-b", "tenant-b")

    snapshot_a = service.configure(owner_a, action="save", api_key=_API_KEY, expected_revision=0)
    snapshot_b = service.configure(
        owner_b, action="save", api_key=_NEW_API_KEY, expected_revision=0
    )
    assert snapshot_a.revision == 1
    assert snapshot_b.revision == 1
    assert snapshot_a.deployment_id != snapshot_b.deployment_id
    assert service.resolve_api_key(service.state(owner_a)) == _API_KEY
    assert service.resolve_api_key(service.state(owner_b)) == _NEW_API_KEY

    service.configure(owner_a, action="pause", expected_revision=1)
    state_a = service.state(owner_a)
    state_b = service.state(owner_b)
    assert state_a.enabled is False
    assert state_b.enabled is True
    assert service.resolve_api_key(state_b) == _NEW_API_KEY

    service.configure(owner_a, action="remove", expected_revision=2)
    assert service.state(owner_a).credential_configured is False
    assert service.state(owner_b).enabled is True


def test_owner_helper_rejects_delegated_and_non_user_principals() -> None:
    direct = _owner()
    assert direct.tenant_id == "tenant-1"
    assert direct.owner_id == "user-1"

    for kwargs in (
        {
            "tenant_id": "tenant-1",
            "principal_id": "user-1",
            "principal_kind": "service",
            "authorization_subject_ref": None,
            "delegation_ref": None,
        },
        {
            "tenant_id": "tenant-1",
            "principal_id": "user-1",
            "principal_kind": "user",
            "authorization_subject_ref": None,
            "delegation_ref": "grant-1",
        },
        {
            "tenant_id": "tenant-1",
            "principal_id": "user-1",
            "principal_kind": "user",
            "authorization_subject_ref": "user-2",
            "delegation_ref": None,
        },
        {
            "tenant_id": "",
            "principal_id": "user-1",
            "principal_kind": "user",
            "authorization_subject_ref": None,
            "delegation_ref": None,
        },
    ):
        with pytest.raises(ServiceError, match="permission_denied"):
            web_retrieval_owner(**kwargs)


def test_parameters_are_validated_at_their_inclusive_bounds() -> None:
    for name, (minimum, maximum) in WEB_RETRIEVAL_PARAMETER_LIMITS.items():
        low = normalize_web_retrieval_parameters({name: minimum})
        high = normalize_web_retrieval_parameters({name: maximum})
        assert getattr(low, name) == minimum
        assert getattr(high, name) == maximum
        for invalid in (minimum - 1, maximum + 1, True, "5", 1.5):
            with pytest.raises(ServiceError, match="invalid_arguments"):
                normalize_web_retrieval_parameters({name: invalid})
    with pytest.raises(ServiceError, match="invalid_arguments"):
        normalize_web_retrieval_parameters({"unknown_knob": 1})


def test_service_rejects_out_of_range_parameters_without_touching_state(
    tmp_path: Path,
) -> None:
    _, service = _service(tmp_path)
    configured = service.configure(_owner(), action="save", api_key=_API_KEY, expected_revision=0)
    with pytest.raises(ServiceError, match="invalid_arguments"):
        service.configure(
            _owner(),
            action="save",
            parameters={"max_calls_per_run": 99},
            expected_revision=configured.revision,
        )
    state = service.state(_owner())
    assert state.revision == 1
    assert state.parameters.max_calls_per_run == 5


def test_api_key_validation_rejects_masked_and_blank_values() -> None:
    assert validate_api_key(_API_KEY) == _API_KEY
    for invalid in ("short", " with space", "key\twith-tab", "*" * 8, "•" * 8, "k" * 513):
        with pytest.raises(ServiceError, match="invalid_arguments"):
            validate_api_key(invalid)
    with pytest.raises(ServiceError, match="invalid_arguments"):
        validate_api_key(None)


def test_record_outcome_persists_only_safe_facts(tmp_path: Path) -> None:
    config, service = _service(tmp_path)
    service.configure(_owner(), action="save", api_key=_API_KEY, expected_revision=0)

    snapshot = service.state(_owner(), refresh=True)
    assert snapshot is not None
    service.record_outcome(snapshot, {"status": "succeeded"})
    state = service.state(_owner(), refresh=True)
    assert state.last_outcome == {"status": "succeeded"}
    assert service.state(_owner()).last_outcome == {"status": "succeeded"}

    service.record_outcome(snapshot, {"status": "failed", "error_code": "web_provider_unavailable"})
    state = service.state(_owner(), refresh=True)
    assert state.last_outcome == {
        "status": "failed",
        "error_code": "web_provider_unavailable",
    }
    view = web_retrieval_settings_view(
        config, principal_id="user-1", tenant_id="tenant-1", service=service
    )
    assert view["deployment"]["last_outcome"] == {
        "status": "failed",
        "error_code": "web_provider_unavailable",
    }
    with pytest.raises(ServiceError, match="invalid_arguments"):
        service.record_outcome(snapshot, {"status": "hooray"})
    service.configure(
        _owner(), action="replace_key", api_key=_API_KEY + "2", expected_revision=snapshot.revision
    )
    service.record_outcome(snapshot, {"status": "succeeded"})
    assert service.state(_owner(), refresh=True).last_outcome is None


# ---------------------------------------------------------------------------
# HTTP routes (GET/PATCH /api/v2/agent/web-retrieval/config)
# ---------------------------------------------------------------------------


def _route_app(tmp_path: Path, **overrides: Any) -> TestClient:
    config = replace(
        _http_config(tmp_path / "business.sqlite3"),
        **overrides,
    )
    return _client(create_app(config=config))


def _setup_owner(client: TestClient) -> None:
    response = client.post(
        "/api/v2/auth/setup",
        headers={"X-Local-Setup-Secret": "test-only-setup-secret"},
        json={"display_name": "Web Retrieval Owner"},
    )
    assert response.status_code == 201, response.text


def _error_code(response: Any) -> str:
    body = response.json()
    return body["error"]["code"]


def test_config_routes_require_an_authenticated_session(tmp_path: Path) -> None:
    with _route_app(tmp_path) as client:
        get_response = client.get(CONFIG_PATH)
        assert get_response.status_code == 401
        assert _error_code(get_response) == "authentication_required"

        patch_response = client.patch(CONFIG_PATH, json={"expected_revision": 0, "action": "save"})
        assert patch_response.status_code == 401
        assert _error_code(patch_response) == "authentication_required"


def test_get_and_patch_round_trip_projects_the_owner_deployment(tmp_path: Path) -> None:
    with _route_app(tmp_path) as client:
        _setup_owner(client)

        before = client.get(CONFIG_PATH)
        assert before.status_code == 200, before.text
        view = before.json()
        assert view["schema_version"] == "2.0"
        assert view["deployment"]["owner_managed"] is True
        assert view["deployment"]["configured"] is False
        assert view["deployment"]["available"] is False
        assert view["deployment"]["unavailable_reason"] == WEB_RETRIEVAL_UNCONFIGURED_CODE

        saved = client.patch(
            CONFIG_PATH,
            json={
                "expected_revision": 0,
                "action": "save",
                "api_key": _ROUTE_API_KEY,
                "parameters": {"max_calls_per_run": 3},
            },
        )
        assert saved.status_code == 200, saved.text
        deployment = saved.json()["deployment"]
        assert deployment["configured"] is True
        assert deployment["key_configured"] is True
        assert deployment["enabled"] is True
        assert deployment["revision"] == 1
        assert deployment["available"] is True
        assert deployment["max_calls_per_run"] == 3
        assert deployment["parameters"]["max_calls_per_run"] == 3

        after = client.get(CONFIG_PATH)
        assert after.status_code == 200
        assert after.json()["deployment"]["revision"] == 1
        assert after.json()["deployment"]["available"] is True


def test_patch_revision_mismatch_returns_409(tmp_path: Path) -> None:
    with _route_app(tmp_path) as client:
        _setup_owner(client)
        first = client.patch(
            CONFIG_PATH,
            json={"expected_revision": 0, "action": "save", "api_key": _ROUTE_API_KEY},
        )
        assert first.status_code == 200, first.text

        stale = client.patch(
            CONFIG_PATH,
            json={"expected_revision": 0, "action": "save", "parameters": {"max_calls_per_run": 2}},
        )
        assert stale.status_code == 409
        assert _error_code(stale) == "revision_mismatch"
        assert stale.json()["error"]["current_revision"] == 1


def test_patch_unconfigured_and_paused_deployments_return_409(tmp_path: Path) -> None:
    with _route_app(tmp_path) as client:
        _setup_owner(client)

        unconfigured = client.patch(CONFIG_PATH, json={"expected_revision": 0, "action": "pause"})
        assert unconfigured.status_code == 409
        assert _error_code(unconfigured) == WEB_RETRIEVAL_UNCONFIGURED_CODE

        saved = client.patch(
            CONFIG_PATH,
            json={"expected_revision": 0, "action": "save", "api_key": _ROUTE_API_KEY},
        )
        assert saved.status_code == 200, saved.text
        paused = client.patch(CONFIG_PATH, json={"expected_revision": 1, "action": "pause"})
        assert paused.status_code == 200, paused.text
        assert paused.json()["deployment"]["paused"] is True

        blocked = client.patch(
            CONFIG_PATH,
            json={
                "expected_revision": 2,
                "action": "save",
                "api_key": _NEW_API_KEY,
            },
        )
        assert blocked.status_code == 409
        assert _error_code(blocked) == WEB_RETRIEVAL_PAUSED_CODE


def test_patch_invalid_arguments_return_400(tmp_path: Path) -> None:
    with _route_app(tmp_path) as client:
        _setup_owner(client)

        missing_revision = client.patch(
            CONFIG_PATH, json={"action": "save", "api_key": _ROUTE_API_KEY}
        )
        assert missing_revision.status_code == 400
        assert _error_code(missing_revision) == "invalid_arguments"

        unknown_field = client.patch(
            CONFIG_PATH,
            json={
                "expected_revision": 0,
                "action": "save",
                "api_key": _ROUTE_API_KEY,
                "colour": "red",
            },
        )
        assert unknown_field.status_code == 400
        assert _error_code(unknown_field) == "invalid_arguments"

        missing_key = client.patch(CONFIG_PATH, json={"expected_revision": 0, "action": "save"})
        assert missing_key.status_code == 400
        assert _error_code(missing_key) == "invalid_arguments"

        bad_parameters = client.patch(
            CONFIG_PATH,
            json={
                "expected_revision": 0,
                "action": "save",
                "api_key": _ROUTE_API_KEY,
                "parameters": {"max_calls_per_run": 99},
            },
        )
        assert bad_parameters.status_code == 400
        assert _error_code(bad_parameters) == "invalid_arguments"


def test_patch_rejects_delegated_callers_with_403(tmp_path: Path) -> None:
    with _route_app(tmp_path) as client:
        _setup_owner(client)
        response = client.patch(
            CONFIG_PATH,
            headers={"x-delegation-ref": "missing-delegation-grant"},
            json={"expected_revision": 0, "action": "save", "api_key": _ROUTE_API_KEY},
        )
        assert response.status_code == 403
        assert _error_code(response) == "permission_denied"


def test_disabled_feature_returns_503(tmp_path: Path) -> None:
    with _route_app(tmp_path, web_retrieval_allowed=False) as client:
        _setup_owner(client)
        response = client.patch(
            CONFIG_PATH,
            json={"expected_revision": 0, "action": "save", "api_key": _ROUTE_API_KEY},
        )
        assert response.status_code == 503
        assert _error_code(response) == "web_retrieval_disabled"


def test_route_responses_never_include_the_key_plaintext(tmp_path: Path) -> None:
    with _route_app(tmp_path) as client:
        _setup_owner(client)
        saved = client.patch(
            CONFIG_PATH,
            json={"expected_revision": 0, "action": "save", "api_key": _ROUTE_API_KEY},
        )
        assert saved.status_code == 200, saved.text
        fetched = client.get(CONFIG_PATH)
        assert fetched.status_code == 200

        for response in (saved, fetched):
            assert _ROUTE_API_KEY not in response.text
            assert "http" not in response.text.lower()


def test_settings_view_reads_one_owner_snapshot_and_projects_one_revision(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    config, service = _service(tmp_path)
    saved = service.configure(
        _owner(),
        action="save",
        api_key=_API_KEY,
        expected_revision=0,
        parameters={"max_calls_per_run": 3, "max_fetch_urls_per_run": 2},
    )
    calls: list[Any] = []
    original_state = service.state

    def counted_state(owner: Any, *, refresh: bool = False) -> Any:
        calls.append(owner)
        return original_state(owner, refresh=refresh)

    monkeypatch.setattr(service, "state", counted_state)
    view = web_retrieval_settings_view(
        config, principal_id="user-1", tenant_id="tenant-1", service=service
    )
    assert len(calls) == 1
    assert calls[0] == _owner()
    assert view["deployment"]["available"] is True
    assert view["deployment"]["unavailable_reason"] is None
    assert view["deployment"]["revision"] == saved.revision
    assert view["deployment"]["max_calls_per_run"] == 3
    assert view["deployment"]["max_fetch_urls_per_run"] == 2
    assert view["deployment"]["parameters"]["max_calls_per_run"] == 3

    # Pausing changes availability and limits from the same single read.
    paused = service.configure(_owner(), action="pause", expected_revision=saved.revision)
    calls.clear()
    paused_view = web_retrieval_settings_view(
        config, principal_id="user-1", tenant_id="tenant-1", service=service
    )
    assert len(calls) == 1
    assert paused_view["deployment"]["revision"] == paused.revision
    assert paused_view["deployment"]["unavailable_reason"] == "web_retrieval_paused"
    assert paused_view["deployment"]["available"] is False
    assert paused_view["deployment"]["max_calls_per_run"] == 3
    assert paused_view["deployment"]["parameters"]["max_fetch_urls_per_run"] == 2

    # Another account still gets its own empty snapshot with one read; no cache.
    calls.clear()
    other = web_retrieval_settings_view(
        config, principal_id="user-2", tenant_id="tenant-1", service=service
    )
    assert len(calls) == 1
    assert calls[0] != _owner()
    assert other["deployment"]["owner_managed"] is True
    assert other["deployment"]["configured"] is False
    assert other["deployment"]["unavailable_reason"] == "web_retrieval_unconfigured"
