"""WEB-P2b: Host-side web retrieval consent, authorization and Run context narrowing."""

from __future__ import annotations

import asyncio
import json
from pathlib import Path
from types import SimpleNamespace
from typing import Any

import pytest
from starlette.applications import Starlette
from starlette.requests import Request
from starlette.testclient import TestClient
from tests.harness.support import make_context

from harness_application.identity import AuthenticatedIdentity
from harness_core.contracts.execution import ExecutionContext, RunRequest, UserInput
from harness_core.contracts.web_retrieval import (
    WEB_CONFIRM_SCOPE,
    WEB_EXECUTE_SCOPE,
    WEB_RETRIEVAL_CAPABILITY_ID,
)
from otakuneko_backend.agent_http_api import create_agent_routes
from otakuneko_backend.config import BackendConfig
from otakuneko_backend.web_retrieval_access import (
    WEB_RETRIEVAL_API_KEY_ENV,
    WEB_RETRIEVAL_DISABLED_CODE,
    WEB_RETRIEVAL_NOT_AUTHORIZED_CODE,
    WEB_RETRIEVAL_UNCONFIGURED_CODE,
    make_web_retrieval_authorizer,
    make_web_retrieval_read_guard,
    make_web_retrieval_run_scope_resolver,
    web_retrieval_approval_policies,
    web_retrieval_call_limit,
)

_USER = "user-1"
_MODEL_ENDPOINT = "https://provider.example/v1"
_IDENTITY = AuthenticatedIdentity(
    principal_id=_USER,
    principal_kind="user",
    tenant_id="tenant-1",
    roles=frozenset(),
    scopes=frozenset(),
    capability_allowlist=frozenset(),
    policy_version="test-policy-v1",
)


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


def _run_request(*, options: dict[str, Any] | None) -> RunRequest:
    return RunRequest(
        session_id="session-1",
        input=UserInput(text="hello"),
        agent_profile_ref="harness-browser-v1",
        client_request_id="request-1",
        run_options={} if options is None else {"web_retrieval": options},
    )


# ---------------------------------------------------------------------------
# Configuration
# ---------------------------------------------------------------------------


def test_from_env_parses_web_retrieval_deployment_settings(
    tmp_path: Path, monkeypatch: Any
) -> None:
    monkeypatch.setenv("OTAKUNEKO_DB_BACKEND", "sqlite")
    monkeypatch.setenv("OTAKUNEKO_SQLITE_PATH", str(tmp_path / "business.sqlite3"))
    monkeypatch.setenv("OTAKUNEKO_WEB_RETRIEVAL_ALLOWED", "true")
    monkeypatch.setenv("OTAKUNEKO_WEB_RETRIEVAL_PRINCIPALS", "user-1, user-2")
    monkeypatch.setenv("OTAKUNEKO_WEB_RETRIEVAL_MAX_CALLS_PER_RUN", "3")
    monkeypatch.setenv(WEB_RETRIEVAL_API_KEY_ENV, "secret-provider-key")

    config = BackendConfig.from_env()

    assert config.web_retrieval_allowed is True
    assert config.web_retrieval_principals == frozenset({"user-1", "user-2"})
    assert config.web_retrieval_max_calls_per_run == 3
    # The provider key is resolved at call time only; it must never be copied
    # into the configuration object.
    assert "secret-provider-key" not in repr(config)


def test_from_env_defaults_to_enabled_with_optional_principal_restriction(
    tmp_path: Path, monkeypatch: Any
) -> None:
    """WEB-R1: principals are an optional deployment restriction, not a mandate.

    An empty principal set means "every authenticated principal of this local
    deployment"; the authorization surface stays fail-closed for anonymous or
    excluded principals. Enabling web retrieval from the environment therefore no
    longer requires an explicit principal list.
    """

    monkeypatch.setenv("OTAKUNEKO_DB_BACKEND", "sqlite")
    monkeypatch.setenv("OTAKUNEKO_SQLITE_PATH", str(tmp_path / "business.sqlite3"))
    monkeypatch.setenv("OTAKUNEKO_WEB_RETRIEVAL_ALLOWED", "true")
    monkeypatch.delenv("OTAKUNEKO_WEB_RETRIEVAL_PRINCIPALS", raising=False)
    monkeypatch.setenv(WEB_RETRIEVAL_API_KEY_ENV, "secret-provider-key")

    config = BackendConfig.from_env()

    assert config.web_retrieval_allowed is True
    assert config.web_retrieval_principals == frozenset()
    assert make_web_retrieval_authorizer(config)(_IDENTITY) is None
    assert "secret-provider-key" not in repr(config)


def test_from_env_rejects_call_budget_outside_contract_cap(
    tmp_path: Path, monkeypatch: Any
) -> None:
    monkeypatch.setenv("OTAKUNEKO_DB_BACKEND", "sqlite")
    monkeypatch.setenv("OTAKUNEKO_SQLITE_PATH", str(tmp_path / "business.sqlite3"))
    monkeypatch.setenv("OTAKUNEKO_WEB_RETRIEVAL_ALLOWED", "true")
    monkeypatch.setenv("OTAKUNEKO_WEB_RETRIEVAL_PRINCIPALS", "user-1")
    for raw in ("0", "9", "many"):
        monkeypatch.setenv("OTAKUNEKO_WEB_RETRIEVAL_MAX_CALLS_PER_RUN", raw)
        try:
            BackendConfig.from_env()
        except ValueError as error:
            assert "OTAKUNEKO_WEB_RETRIEVAL_MAX_CALLS_PER_RUN" in str(error)
        else:  # pragma: no cover
            raise AssertionError(f"call budget {raw!r} must be rejected")


def test_call_limit_clamps_to_frozen_contract_cap(tmp_path: Path) -> None:
    config = _config(
        tmp_path,
        web_retrieval_allowed=True,
        web_retrieval_principals=frozenset({"*"}),
        web_retrieval_max_calls_per_run=5,
    )
    assert web_retrieval_call_limit(config) == 5
    tighter = _config(
        tmp_path,
        web_retrieval_allowed=True,
        web_retrieval_principals=frozenset({"*"}),
        web_retrieval_max_calls_per_run=1,
    )
    assert web_retrieval_call_limit(tighter) == 1


# ---------------------------------------------------------------------------
# Principal authorization
# ---------------------------------------------------------------------------


def test_authorizer_fails_closed_code_by_code(tmp_path: Path, monkeypatch: Any) -> None:
    monkeypatch.delenv(WEB_RETRIEVAL_API_KEY_ENV, raising=False)

    # WEB-R1: `web_retrieval_allowed` defaults to True (a managed deployment is
    # enabled unless an operator disables the feature), so the disabled case must
    # be requested explicitly.
    disabled = _config(tmp_path, web_retrieval_allowed=False)
    assert make_web_retrieval_authorizer(disabled)(_IDENTITY) == WEB_RETRIEVAL_DISABLED_CODE

    not_listed = _config(
        tmp_path,
        web_retrieval_allowed=True,
        web_retrieval_principals=frozenset({"someone-else"}),
    )
    assert make_web_retrieval_authorizer(not_listed)(_IDENTITY) == WEB_RETRIEVAL_NOT_AUTHORIZED_CODE

    missing_key = _config(
        tmp_path,
        web_retrieval_allowed=True,
        web_retrieval_principals=frozenset({_USER}),
    )
    assert make_web_retrieval_authorizer(missing_key)(_IDENTITY) == WEB_RETRIEVAL_UNCONFIGURED_CODE

    monkeypatch.setenv(WEB_RETRIEVAL_API_KEY_ENV, " provider-key ")
    assert make_web_retrieval_authorizer(missing_key)(_IDENTITY) is None


def test_authorizer_wildcard_admits_any_authenticated_principal(
    tmp_path: Path, monkeypatch: Any
) -> None:
    monkeypatch.setenv(WEB_RETRIEVAL_API_KEY_ENV, "provider-key")
    config = _config(
        tmp_path,
        web_retrieval_allowed=True,
        web_retrieval_principals=frozenset({"*"}),
    )
    assert make_web_retrieval_authorizer(config)(_IDENTITY) is None


# ---------------------------------------------------------------------------
# Run context narrowing
# ---------------------------------------------------------------------------


_UPPER_BOUND_CONTEXT = {
    "principal_id": _USER,
    "capability_allowlist": (WEB_RETRIEVAL_CAPABILITY_ID,),
    "scopes": frozenset({WEB_EXECUTE_SCOPE, WEB_CONFIRM_SCOPE}),
}


def _granting_config(tmp_path: Path) -> BackendConfig:
    return _config(
        tmp_path,
        web_retrieval_allowed=True,
        web_retrieval_principals=frozenset({_USER}),
    )


def test_run_scope_resolver_keeps_granted_web_scopes(tmp_path: Path, monkeypatch: Any) -> None:
    monkeypatch.setenv(WEB_RETRIEVAL_API_KEY_ENV, "provider-key")
    resolver = make_web_retrieval_run_scope_resolver(_granting_config(tmp_path))
    context = make_context(**_UPPER_BOUND_CONTEXT)

    narrowed = resolver(
        context,
        _run_request(options={"enabled": True, "confirm_each_call": True}),
    )

    assert WEB_EXECUTE_SCOPE in narrowed.scopes
    assert WEB_CONFIRM_SCOPE in narrowed.scopes
    assert WEB_RETRIEVAL_CAPABILITY_ID in narrowed.capability_allowlist
    # The trusted upper bound itself is never mutated; a no-op narrowing keeps it.
    assert resolver(context, _run_request(options={"enabled": True})) == context


def test_run_scope_resolver_keeps_confirm_scope_when_client_opts_out(
    tmp_path: Path, monkeypatch: Any
) -> None:
    """WEB-R1: a legacy ``confirm_each_call=false`` client cannot downgrade.

    The request is still accepted (its frozen consent summary is kept), but the
    Run keeps both ``web.execute`` and ``web.confirm`` so every invocation still
    goes through per-call human confirmation.
    """

    monkeypatch.setenv(WEB_RETRIEVAL_API_KEY_ENV, "provider-key")
    narrowed = make_web_retrieval_run_scope_resolver(_granting_config(tmp_path))(
        make_context(**_UPPER_BOUND_CONTEXT),
        _run_request(options={"enabled": True, "confirm_each_call": False}),
    )
    assert WEB_EXECUTE_SCOPE in narrowed.scopes
    assert WEB_CONFIRM_SCOPE in narrowed.scopes
    assert WEB_RETRIEVAL_CAPABILITY_ID in narrowed.capability_allowlist


def test_run_scope_resolver_removes_web_grant_without_consent_or_authorization(
    tmp_path: Path, monkeypatch: Any
) -> None:
    monkeypatch.setenv(WEB_RETRIEVAL_API_KEY_ENV, "provider-key")
    context = make_context(**_UPPER_BOUND_CONTEXT)
    resolver = make_web_retrieval_run_scope_resolver(_granting_config(tmp_path))

    def assert_no_web_grant(narrowed: ExecutionContext) -> None:
        assert WEB_EXECUTE_SCOPE not in narrowed.scopes
        assert WEB_CONFIRM_SCOPE not in narrowed.scopes
        assert WEB_RETRIEVAL_CAPABILITY_ID not in narrowed.capability_allowlist

    # Without the frozen consent switch the capability disappears even though the
    # deployment upper bound contains it.
    assert_no_web_grant(resolver(context, _run_request(options=None)))
    # An omitted confirm flag defaults to the strict side: confirmation granted.
    assert WEB_CONFIRM_SCOPE in resolver(context, _run_request(options={"enabled": True})).scopes
    # Another principal may have the upper bound but not the authorization.
    other_principal = make_context(
        principal_id="user-2",
        capability_allowlist=(WEB_RETRIEVAL_CAPABILITY_ID,),
        scopes=frozenset({WEB_EXECUTE_SCOPE, WEB_CONFIRM_SCOPE}),
    )
    assert_no_web_grant(resolver(other_principal, _run_request(options={"enabled": True})))
    # A disabled deployment turns the capability off even with valid consent.
    disabled = make_web_retrieval_run_scope_resolver(_config(tmp_path, web_retrieval_allowed=False))
    assert_no_web_grant(disabled(context, _run_request(options={"enabled": True})))
    # The provider key is resolved at send time; a deployment claimed enabled but
    # without a key must still fail closed.
    monkeypatch.delenv(WEB_RETRIEVAL_API_KEY_ENV, raising=False)
    assert_no_web_grant(resolver(context, _run_request(options={"enabled": True})))


def test_run_scope_resolver_never_widens_beyond_trusted_upper_bound(
    tmp_path: Path, monkeypatch: Any
) -> None:
    monkeypatch.setenv(WEB_RETRIEVAL_API_KEY_ENV, "provider-key")
    resolver = make_web_retrieval_run_scope_resolver(_granting_config(tmp_path))
    # A Profile/identity that does not carry the capability is the upper bound.
    context = make_context(principal_id=_USER)
    narrowed = resolver(context, _run_request(options={"enabled": True}))
    assert narrowed == context
    assert WEB_RETRIEVAL_CAPABILITY_ID not in narrowed.capability_allowlist


def test_host_registers_the_confirmation_policy() -> None:
    policies = web_retrieval_approval_policies()
    assert [policy.policy_id for policy in policies] == ["web-retrieval.confirmation"]


# ---------------------------------------------------------------------------
# Committed-result read guard (WEB-R1: reads re-check current authorization)
# ---------------------------------------------------------------------------


def _web_invocation() -> Any:
    return SimpleNamespace(capability_id=WEB_RETRIEVAL_CAPABILITY_ID)


def test_read_guard_allows_authorized_web_reads_and_ignores_other_tools(
    tmp_path: Path, monkeypatch: Any
) -> None:
    monkeypatch.setenv(WEB_RETRIEVAL_API_KEY_ENV, "provider-key")
    guard = make_web_retrieval_read_guard(_granting_config(tmp_path))
    assert guard is not None

    # Non-web invocations are not the guard's concern.
    asyncio.run(guard(make_context(**_UPPER_BOUND_CONTEXT), SimpleNamespace(capability_id="anime")))
    # A currently authorized web read passes.
    asyncio.run(guard(make_context(**_UPPER_BOUND_CONTEXT), _web_invocation()))


def test_read_guard_blocks_when_run_scope_was_revoked(tmp_path: Path, monkeypatch: Any) -> None:
    monkeypatch.setenv(WEB_RETRIEVAL_API_KEY_ENV, "provider-key")
    guard = make_web_retrieval_read_guard(_granting_config(tmp_path))
    assert guard is not None
    revoked = make_context(
        principal_id=_USER,
        capability_allowlist=(WEB_RETRIEVAL_CAPABILITY_ID,),
        scopes=frozenset({WEB_CONFIRM_SCOPE}),
    )

    with pytest.raises(PermissionError, match="authorization was revoked"):
        asyncio.run(guard(revoked, _web_invocation()))


def test_read_guard_blocks_excluded_principal_and_disabled_deployment(
    tmp_path: Path, monkeypatch: Any
) -> None:
    monkeypatch.setenv(WEB_RETRIEVAL_API_KEY_ENV, "provider-key")
    context = make_context(**_UPPER_BOUND_CONTEXT)

    excluded = make_web_retrieval_read_guard(
        _config(
            tmp_path,
            web_retrieval_allowed=True,
            web_retrieval_principals=frozenset({"someone-else"}),
        )
    )
    assert excluded is not None
    with pytest.raises(PermissionError, match="not authorized"):
        asyncio.run(excluded(context, _web_invocation()))

    disabled = make_web_retrieval_read_guard(_config(tmp_path, web_retrieval_allowed=False))
    assert disabled is not None
    with pytest.raises(PermissionError, match=WEB_RETRIEVAL_DISABLED_CODE):
        asyncio.run(disabled(context, _web_invocation()))


# ---------------------------------------------------------------------------
# HTTP surface (accept_run)
# ---------------------------------------------------------------------------


class _View:
    run_id = "run-1"
    state = None


class _FakeSessions:
    def __init__(self) -> None:
        self.accepted: list[tuple[AuthenticatedIdentity, RunRequest]] = []

    async def accept_run(self, actor: AuthenticatedIdentity, request: RunRequest) -> _View:
        self.accepted.append((actor, request))
        return _View()


async def _payload_reader(request: Request) -> dict[str, Any]:
    payload: dict[str, Any] = json.loads(await request.body())
    return payload


def _client(
    sessions: _FakeSessions,
    authorizer: Any,
    *,
    writes_enabled: bool = True,
) -> TestClient:
    routes = create_agent_routes(
        sessions=lambda: sessions,
        identity=lambda request: _IDENTITY,
        payload_reader=_payload_reader,
        cursor_key=b"k" * 32,
        writes_enabled=writes_enabled,
        credential_channel=lambda request: True,
        model_endpoints=(_MODEL_ENDPOINT,),
        web_retrieval_authorizer=authorizer,
    )
    return TestClient(Starlette(routes=routes))


def _body(**extra: Any) -> dict[str, Any]:
    body: dict[str, Any] = {
        "schema_version": "1.0",
        "client_request_id": "request-1",
        "input": {"text": "hello"},
        "model": {"name": "fixture-model", "endpoint": _MODEL_ENDPOINT},
    }
    body.update(extra)
    return body


def _post(client: TestClient, body: dict[str, Any]) -> Any:
    return client.post(
        "/api/v2/agent/sessions/session-1/runs",
        headers={"idempotency-key": "request-1", "x-model-credential": "credential"},
        json=body,
    )


def test_accept_run_freezes_web_consent_into_run_options() -> None:
    sessions = _FakeSessions()
    seen: list[AuthenticatedIdentity] = []

    def authorizer(identity: AuthenticatedIdentity) -> None:
        seen.append(identity)
        return None

    with _client(sessions, authorizer) as client:
        response = _post(
            client,
            _body(web_retrieval={"enabled": True, "confirm_each_call": True}),
        )

    # The fake service returns no state, so the route answers conflict; reaching
    # that point proves authorization passed and the request was accepted.
    assert response.status_code == 409, response.text
    (actor, request) = sessions.accepted[0]
    assert actor is _IDENTITY
    assert [identity.principal_id for identity in seen] == [_USER]
    assert request.run_options == {"web_retrieval": {"enabled": True, "confirm_each_call": True}}


def test_accept_run_denies_web_consent_without_authorization() -> None:
    sessions = _FakeSessions()

    def authorizer(identity: AuthenticatedIdentity) -> str:
        return WEB_RETRIEVAL_NOT_AUTHORIZED_CODE

    with _client(sessions, authorizer) as client:
        response = _post(client, _body(web_retrieval={"enabled": True}))

    assert response.status_code == 403, response.text
    assert response.json()["error"]["code"] == WEB_RETRIEVAL_NOT_AUTHORIZED_CODE
    assert sessions.accepted == []


def test_accept_run_keeps_old_request_projection_without_web_consent() -> None:
    sessions = _FakeSessions()

    def authorizer(identity: AuthenticatedIdentity) -> None:  # pragma: no cover - not called
        raise AssertionError("authorizer must not be consulted without consent")

    with _client(sessions, authorizer) as client:
        response = _post(client, _body())

    assert response.status_code == 409, response.text
    assert sessions.accepted[0][1].run_options == {}


def test_accept_run_rejects_malformed_web_consent() -> None:
    sessions = _FakeSessions()

    def authorizer(identity: AuthenticatedIdentity) -> None:
        return None

    with _client(sessions, authorizer) as client:
        for payload in (
            {"enabled": False},
            {"confirm_each_call": True},
            {"enabled": True, "unexpected": 1},
            "yes",
        ):
            response = _post(client, _body(web_retrieval=payload))
            assert response.status_code == 400, (payload, response.text)
        response = _post(client, _body(web_retrieval_extra=True))
        assert response.status_code == 400, response.text
    assert sessions.accepted == []


def test_accept_run_requires_writes() -> None:
    sessions = _FakeSessions()
    with _client(sessions, lambda identity: None, writes_enabled=False) as client:
        response = _post(client, _body(web_retrieval={"enabled": True}))
    assert response.status_code == 503, response.text
