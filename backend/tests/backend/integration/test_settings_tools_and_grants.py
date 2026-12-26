from __future__ import annotations

import asyncio
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any
from urllib.parse import urlsplit

import pytest
from starlette.testclient import TestClient

from harness_core.contracts.execution import ExecutionContext, PermissionMode
from harness_core.contracts.models import ToolProposal
from harness_core.contracts.tools import (
    CapabilityDefinition,
    ConcurrencyClass,
    EffectClass,
    IdempotencyRequirement,
    RetryClass,
    RiskClass,
    ToolErrorCategory,
    ToolInvocation,
    ToolStatus,
)
from harness_core.tools.executor import ToolExecutor, ToolRejection
from harness_core.tools.registry import StaticCapabilityRegistry
from otakuneko_backend.composition import build_services
from otakuneko_backend.config import BackendConfig
from otakuneko_backend.http_api import create_app
from otakuneko_backend.settings_tool_bridge import (
    EDIT_SETTINGS_ACTION_ID,
    EDIT_SETTINGS_CAPABILITY,
    EDIT_SETTINGS_CAPABILITY_ID,
    OPEN_SETTINGS_ACTION_ID,
    OPEN_SETTINGS_CAPABILITY,
    OPEN_SETTINGS_CAPABILITY_ID,
    SETTINGS_CAPABILITIES,
    SETTINGS_TOOL_VERSION,
    create_settings_tool_bundle,
)
from otakuneko_services.contracts import ServiceError, ServiceRequestContext
from otakuneko_services.settings import (
    PRIMARY_COLOR_PRESETS,
    SETTING_DEFAULTS,
    SETTING_VERSIONS,
    validate_setting,
)
from otakuneko_services.settings_tools import (
    ALLOWED_OPEN_SETTINGS_TARGETS,
    DEFAULT_SETTINGS_EDIT_GRANT_TTL_SECONDS,
    SettingsEditGrantService,
    build_open_settings_result,
    validate_open_settings_args,
)


def _sqlite_config(database_path: Path) -> BackendConfig:
    return BackendConfig(
        database_backend="sqlite",
        sqlite_path=database_path,
        postgres_dsn=None,
        local_setup_secret="test-only-setup-secret",
        trusted_issuers=frozenset(),
        allow_remote_registration=False,
        http_cursor_secret="test-only-http-cursor-secret-with-32-bytes",
    )


_CLOUD_ORIGIN = "https://app.example.com"
_CLOUD_PROXY_SECRET = "synthetic-cloud-proxy-secret-with-at-least-32-bytes"


def _cloud_config(database_path: Path) -> BackendConfig:
    return BackendConfig(
        database_backend="sqlite",
        sqlite_path=database_path,
        postgres_dsn=None,
        local_setup_secret=None,
        trusted_issuers=frozenset(),
        allow_remote_registration=True,
        deployment_mode="server_multi_user",
        public_origin=_CLOUD_ORIGIN,
        reverse_proxy_secret=_CLOUD_PROXY_SECRET,
        http_cursor_secret="test-only-http-cursor-secret-with-32-bytes",
    )


def _client(app: Any, *, base_url: str = "http://127.0.0.1") -> TestClient:
    parsed = urlsplit(base_url)
    return TestClient(
        app,
        base_url=base_url,
        client=("127.0.0.1", 43120),
        headers={"Origin": f"{parsed.scheme}://{parsed.netloc}"},
    )


def _proxy_client(app: Any) -> TestClient:
    return TestClient(
        app,
        base_url=_CLOUD_ORIGIN,
        headers={
            "Origin": _CLOUD_ORIGIN,
            "X-Otakuneko-Proxy-Secret": _CLOUD_PROXY_SECRET,
        },
    )


def _exec_context(
    *,
    tenant_id: str,
    owner_ref: str,
    session_id: str | None = "session-1",
    run_kind: str = "conversation",
    scopes: frozenset[str] = frozenset({"settings.read", "settings.write"}),
    capability_allowlist: frozenset[str] | None = None,
) -> ExecutionContext:
    allowlist = (
        capability_allowlist
        if capability_allowlist is not None
        else frozenset({OPEN_SETTINGS_CAPABILITY_ID, EDIT_SETTINGS_CAPABILITY_ID})
    )
    return ExecutionContext(
        run_id="run-1",
        principal_id=owner_ref,
        principal_kind="user",
        tenant_id=tenant_id,
        roles=frozenset({"owner"}),
        scopes=scopes,
        capability_allowlist=allowlist,
        policy_version="1.0",
        trace_id="trace-1",
        session_id=session_id,
        run_kind=run_kind,  # type: ignore[arg-type]
    )


def _setup_local_owner(client: TestClient) -> dict[str, Any]:
    resp = client.post(
        "/api/v2/auth/setup",
        headers={"X-Local-Setup-Secret": "test-only-setup-secret"},
        json={"display_name": "P2 Test Owner"},
    )
    assert resp.status_code == 201, resp.text
    me = client.get("/api/v2/me")
    assert me.status_code == 200, me.text
    return dict(me.json())


def _create_owner_and_session(services: Any) -> tuple[ServiceRequestContext, str, str]:
    services.identity.initialize_local_owner(
        "test-only-setup-secret",
        display_name="Grant Test Owner",
    )
    token = services.identity.issue_local_session()
    ctx = services.identity.context_from_session(token)
    return ctx, ctx.tenant_id, ctx.principal_id


class _MutableClock:
    def __init__(self, start: datetime) -> None:
        self.now = start

    def __call__(self) -> datetime:
        return self.now

    def advance(self, seconds: int) -> None:
        self.now = self.now + timedelta(seconds=seconds)


def test_primary_color_validation_positive_and_negative() -> None:
    assert SETTING_VERSIONS["primary_color"] == "1"
    assert SETTING_DEFAULTS["primary_color"] == "#0072F5"

    for preset in PRIMARY_COLOR_PRESETS:
        validate_setting("primary_color", preset)
    for valid_hex in ("#000", "#fff", "#AbC", "#0072F5", "#722ed1", "#1a2b3c"):
        validate_setting("primary_color", valid_hex)

    for invalid in (
        "",
        " ",
        "blue",
        "#12",
        "#1234",
        "#12345",
        "#12345678",
        "#ggg",
        "0072F5",
        "#0072F5 ",
        " #0072F5",
        "#fff\n",
        "#0072F5\n",
        "javascript:alert(1)",
        "rgb(0,0,0)",
        None,
        123,
        ["#0072F5"],
    ):
        with pytest.raises(ServiceError) as exc_info:
            validate_setting("primary_color", invalid)
        assert exc_info.value.code == "invalid_setting", f"Expected failure for {invalid!r}"


def test_migrations_define_metadata_only_settings_edit_grants_schema() -> None:
    backend_root = Path(__file__).resolve().parents[3]
    sqlite_sql = (backend_root / "migrations/sqlite/0028_settings_edit_grants.sql").read_text(
        encoding="utf-8"
    )
    pg_sql = (backend_root / "migrations/postgresql/0027_settings_edit_grants.sql").read_text(
        encoding="utf-8"
    )
    required_columns = (
        "grant_id",
        "tenant_id",
        "owner_ref",
        "session_id",
        "card_id",
        "draft_id",
        "target_id",
        "allowed_fields_json",
        "base_revision",
        "draft_version",
        "issued_at",
        "expires_at",
        "revoked_at",
        "consumed_at",
    )
    for sql in (sqlite_sql, pg_sql):
        assert "CREATE TABLE settings_edit_grants" in sql
        for col in required_columns:
            assert col in sql
        assert "draft_payload" not in sql
        assert "patch_json" not in sql
        assert (
            "secret" not in sql.lower()
            or "no secret" in sql.lower()
            or "no credentials" in sql.lower()
        )
        assert "settings_edit_grants(tenant_id, owner_ref, session_id, card_id)" in sql


def test_open_settings_rejects_extra_fields_and_unknown_targets_with_zero_writes(
    tmp_path: Path,
) -> None:
    services = build_services(_sqlite_config(tmp_path / "open.sqlite3"))
    _, tenant_id, owner_id = _create_owner_and_session(services)
    _, _, bridge = create_settings_tool_bundle(services.settings_grants)
    ctx = _exec_context(tenant_id=tenant_id, owner_ref=owner_id)

    forbidden_extras = [
        {"target_id": "general.appearance", "preset": "geekblue"},
        {"target_id": "general.appearance", "value": "dark"},
        {"target_id": "general.appearance", "submit": True},
        {"target_id": "general.appearance", "url": "https://evil.example"},
        {"target_id": "general.appearance", "account_id": "acc-1"},
        {"target_id": "general.appearance", "redirect": "/evil"},
        {"target_id": "general.appearance", "auto_apply": True},
        {"target_id": "general.appearance", "extra": "nope"},
    ]
    for args in forbidden_extras:
        with pytest.raises(ServiceError) as exc:
            validate_open_settings_args(args)
        assert exc.value.code == "invalid_arguments", args

    for unknown in ("extensions.skills", "data.storage", "unknown.target", ""):
        with pytest.raises(ServiceError) as exc:
            validate_open_settings_args({"target_id": unknown})
        assert exc.value.code in {"settings_target_not_found", "invalid_arguments"}

    assert "general.appearance" in ALLOWED_OPEN_SETTINGS_TARGETS
    assert ALLOWED_OPEN_SETTINGS_TARGETS["general.appearance"].allowed_draft_fields == (
        "appearance",
        "primary_color",
    )

    spec, focus = validate_open_settings_args(
        {"target_id": "general.appearance", "focus_section": "theme"}
    )
    built = build_open_settings_result(spec, focus_section=focus)
    assert built["mode"] == "manual"
    assert built["target_id"] == "general.appearance"
    assert built["focus_section"] == "theme"

    # Invoke via bridge and verify zero writes to user_settings / settings_edit_grants.
    inv = ToolInvocation(
        invocation_id="inv-open-1",
        run_id=ctx.run_id,
        step_id="step-1",
        model_call_id="mc-1",
        capability_id=OPEN_SETTINGS_CAPABILITY_ID,
        capability_version=SETTINGS_TOOL_VERSION,
        action_id=OPEN_SETTINGS_ACTION_ID,
        arguments={"target_id": "general.appearance"},
        trusted_principal_id=owner_id,
        trusted_tenant_id=tenant_id,
        trusted_scopes=ctx.scopes,
        idempotency_key="open-1",
    )
    result = asyncio.run(bridge.invoke(inv, ctx))
    assert result.status is ToolStatus.SUCCEEDED
    assert result.output is not None
    assert result.output["target_id"] == "general.appearance"
    assert result.output["mode"] == "manual"

    with services.repositories.transaction() as tx:
        assert tx.execute("SELECT COUNT(*) AS n FROM user_settings").fetchone()["n"] == 0
        assert tx.execute("SELECT COUNT(*) AS n FROM settings_edit_grants").fetchone()["n"] == 0


def test_edit_settings_denied_without_grant_across_all_three_permission_modes(
    tmp_path: Path,
) -> None:
    services = build_services(_sqlite_config(tmp_path / "modes.sqlite3"))
    _, tenant_id, owner_id = _create_owner_and_session(services)
    capabilities, policy, bridge = create_settings_tool_bundle(services.settings_grants)
    ctx = _exec_context(tenant_id=tenant_id, owner_ref=owner_id)

    # Confirm no save/apply/delete capabilities are registered.
    cap_ids = {cap.capability_id for cap in capabilities}
    action_ids = {cap.action_id for cap in capabilities}
    assert cap_ids == {OPEN_SETTINGS_CAPABILITY_ID, EDIT_SETTINGS_CAPABILITY_ID}
    assert action_ids == {OPEN_SETTINGS_ACTION_ID, EDIT_SETTINGS_ACTION_ID}

    # Explicit defensive check: even a hypothetical save tool is denied.
    fake_save = CapabilityDefinition(
        capability_id="settings.save",
        capability_version="1.0.0",
        action_id="save_settings",
        description="forbidden",
        input_schema={"type": "object", "additionalProperties": False},
        output_schema={"type": "object", "additionalProperties": False},
        effect_class=EffectClass.WRITE,
        risk_class=RiskClass.HIGH,
        permission_requirements=("settings.write",),
        approval_policy_ref="none",
        timeout_seconds=5.0,
        retry_class=RetryClass.NO_RETRY,
        idempotency_requirement=IdempotencyRequirement.REQUIRED,
        concurrency_class=ConcurrencyClass.SERIAL,
    )
    assert (
        policy.authorize(fake_save, ctx, approved=True, approval_bypassed=True).reason_code
        == "settings_save_tool_forbidden"
    )

    # In manual, auto, AND full_access (approval_bypassed=True), missing grant => denied.
    registry = StaticCapabilityRegistry(SETTINGS_CAPABILITIES)
    executor = ToolExecutor(registry=registry, policy=policy, port=bridge)
    proposal = ToolProposal(
        proposal_id="call-1",
        capability_id=EDIT_SETTINGS_CAPABILITY_ID,
        capability_version=SETTINGS_TOOL_VERSION,
        action_id=EDIT_SETTINGS_ACTION_ID,
        arguments={
            "card_id": "card-1",
            "draft_id": "draft-1",
            "expected_draft_version": 1,
            "grant_id": "00000000-0000-0000-0000-000000000000",
            "patch": {"appearance": "dark"},
        },
    )

    for mode, approval_bypassed, approved in (
        (PermissionMode.MANUAL, False, False),
        (PermissionMode.AUTO, False, True),
        (PermissionMode.FULL_ACCESS, True, False),
        (PermissionMode.FULL_ACCESS, True, True),
    ):
        decision = policy.authorize(
            EDIT_SETTINGS_CAPABILITY,
            ctx,
            approved=approved,
            approval_bypassed=approval_bypassed,
        )
        assert not decision.allowed, f"Must deny edit_settings without grant in {mode}"
        assert decision.reason_code == "settings_edit_grant_required"

        prepared = executor.prepare(
            proposal=proposal,
            context=ctx,
            invocation_id=f"inv-{mode.value}-{approved}",
            step_id="step-1",
            model_call_id="mc-1",
            idempotency_key=f"idem-{mode.value}-{approved}",
            approval_bypassed=approval_bypassed,
        )
        assert isinstance(prepared, ToolRejection)
        assert prepared.error_category is ToolErrorCategory.AUTHORIZATION
        assert prepared.reason_code == "settings_edit_grant_required"

    # open_settings remains allowed and passes ToolExecutor.prepare cleanly.
    open_proposal = ToolProposal(
        proposal_id="call-open",
        capability_id=OPEN_SETTINGS_CAPABILITY_ID,
        capability_version=SETTINGS_TOOL_VERSION,
        action_id=OPEN_SETTINGS_ACTION_ID,
        arguments={"target_id": "general.appearance"},
    )
    open_prepared = executor.prepare(
        proposal=open_proposal,
        context=ctx,
        invocation_id="inv-open-ok",
        step_id="step-1",
        model_call_id="mc-1",
        idempotency_key="idem-open-ok",
    )
    assert not isinstance(open_prepared, ToolRejection)


def test_grant_bindings_expiry_revoke_consume_versioning_and_zero_settings_writes(
    tmp_path: Path,
) -> None:
    clock = _MutableClock(datetime(2026, 12, 26, 3, 0, 0, tzinfo=UTC))
    services = build_services(_sqlite_config(tmp_path / "grants.sqlite3"))
    grant_service = SettingsEditGrantService(services.repositories, clock=clock)
    user_ctx, tenant_id, owner_id = _create_owner_and_session(services)

    grant = grant_service.issue_grant(
        user_ctx,
        session_id="session-1",
        card_id="card-1",
        draft_id="draft-1",
        target_id="general.appearance",
        allowed_fields=["appearance", "primary_color"],
        base_revision=None,
    )
    assert grant.draft_version == 1
    assert (
        datetime.fromisoformat(grant.expires_at) - datetime.fromisoformat(grant.issued_at)
    ).total_seconds() == DEFAULT_SETTINGS_EDIT_GRANT_TTL_SECONDS

    # Delegated context cannot issue or revoke grants.
    delegated_ctx = ServiceRequestContext(
        principal_id="agent-1",
        principal_kind="system",
        tenant_id=tenant_id,
        scopes=frozenset({"settings.read", "settings.write"}),
        auth_method="delegated",
        session_ref=None,
        authorization_subject_ref=owner_id,
        request_id="req-delegated",
        delegation_ref="deleg-1",
    )
    with pytest.raises(ServiceError) as exc:
        grant_service.issue_grant(
            delegated_ctx,
            session_id="session-1",
            card_id="card-1",
            draft_id="draft-1",
            target_id="general.appearance",
            allowed_fields=["appearance"],
        )
    assert exc.value.code == "permission_denied"

    # Binding mismatch rejections.
    for overrides in (
        {"owner_ref": "99999999-9999-4999-8999-999999999999"},
        {"tenant_id": "other-tenant"},
        {"session_id": "session-other"},
        {"card_id": "card-other"},
        {"draft_id": "draft-other"},
    ):
        kwargs: dict[str, Any] = {
            "tenant_id": tenant_id,
            "owner_ref": owner_id,
            "grant_id": grant.grant_id,
            "session_id": "session-1",
            "card_id": "card-1",
            "draft_id": "draft-1",
            "expected_draft_version": 1,
            "patch": {"appearance": "dark"},
        }
        kwargs.update(overrides)
        with pytest.raises(ServiceError) as exc:
            grant_service.validate_and_advance_grant(**kwargs)
        assert exc.value.code == "grant_invalid", overrides

    # Out-of-scope / sensitive field rejected.
    for bad_patch in (
        {"api_key": "sk-secret"},
        {"timezone": "UTC"},
        {"appearance": "dark", "language": "en-US"},
    ):
        with pytest.raises(ServiceError) as exc:
            grant_service.validate_and_advance_grant(
                tenant_id=tenant_id,
                owner_ref=owner_id,
                grant_id=grant.grant_id,
                session_id="session-1",
                card_id="card-1",
                draft_id="draft-1",
                expected_draft_version=1,
                patch=bad_patch,
            )
        assert exc.value.code == "grant_field_not_allowed"

    # Invalid value rejected without advancing draft_version.
    with pytest.raises(ServiceError) as exc:
        grant_service.validate_and_advance_grant(
            tenant_id=tenant_id,
            owner_ref=owner_id,
            grant_id=grant.grant_id,
            session_id="session-1",
            card_id="card-1",
            draft_id="draft-1",
            expected_draft_version=1,
            patch={"primary_color": "not-a-color"},
        )
    assert exc.value.code == "invalid_setting"

    # Multi-round legal edits advance draft_version 1 -> 2 -> 3 with ZERO writes to user_settings.
    r1 = grant_service.validate_and_advance_grant(
        tenant_id=tenant_id,
        owner_ref=owner_id,
        grant_id=grant.grant_id,
        session_id="session-1",
        card_id="card-1",
        draft_id="draft-1",
        expected_draft_version=1,
        patch={"appearance": "dark"},
    )
    assert r1["draft_version"] == 2
    assert r1["persisted"] is False

    # Stale expected_draft_version=1 is rejected after advancing to 2.
    with pytest.raises(ServiceError) as exc:
        grant_service.validate_and_advance_grant(
            tenant_id=tenant_id,
            owner_ref=owner_id,
            grant_id=grant.grant_id,
            session_id="session-1",
            card_id="card-1",
            draft_id="draft-1",
            expected_draft_version=1,
            patch={"primary_color": "purple"},
        )
    assert exc.value.code == "grant_version_conflict"

    r2 = grant_service.validate_and_advance_grant(
        tenant_id=tenant_id,
        owner_ref=owner_id,
        grant_id=grant.grant_id,
        session_id="session-1",
        card_id="card-1",
        draft_id="draft-1",
        expected_draft_version=2,
        patch={"primary_color": "purple"},
    )
    assert r2["draft_version"] == 3
    assert r2["persisted"] is False

    with services.repositories.transaction() as tx:
        assert tx.execute("SELECT COUNT(*) AS n FROM user_settings").fetchone()["n"] == 0

    # Issuing a new grant on the same card revokes the old one.
    grant2 = grant_service.issue_grant(
        user_ctx,
        session_id="session-1",
        card_id="card-1",
        draft_id="draft-2",
        target_id="general.appearance",
        allowed_fields=["primary_color"],
        ttl_seconds=60,
    )
    with pytest.raises(ServiceError) as exc:
        grant_service.validate_and_advance_grant(
            tenant_id=tenant_id,
            owner_ref=owner_id,
            grant_id=grant.grant_id,
            session_id="session-1",
            card_id="card-1",
            draft_id="draft-1",
            expected_draft_version=3,
            patch={"appearance": "light"},
        )
    assert exc.value.code == "grant_revoked"

    # Field narrowed on grant2 rejects appearance.
    with pytest.raises(ServiceError) as exc:
        grant_service.validate_and_advance_grant(
            tenant_id=tenant_id,
            owner_ref=owner_id,
            grant_id=grant2.grant_id,
            session_id="session-1",
            card_id="card-1",
            draft_id="draft-2",
            expected_draft_version=1,
            patch={"appearance": "light"},
        )
    assert exc.value.code == "grant_field_not_allowed"

    # TTL expiry blocks edit_settings.
    clock.advance(61)
    assert (
        grant_service.get_active_grant(user_ctx, session_id="session-1", card_id="card-1") is None
    )
    with pytest.raises(ServiceError) as exc:
        grant_service.validate_and_advance_grant(
            tenant_id=tenant_id,
            owner_ref=owner_id,
            grant_id=grant2.grant_id,
            session_id="session-1",
            card_id="card-1",
            draft_id="draft-2",
            expected_draft_version=1,
            patch={"primary_color": "#0072F5"},
        )
    assert exc.value.code == "grant_expired"

    # Idempotent revoke & session-scoped revoke.
    g3 = grant_service.issue_grant(
        user_ctx,
        session_id="session-A",
        card_id="card-x",
        draft_id="draft-x",
        target_id="general.appearance",
        allowed_fields=["appearance"],
    )
    g4 = grant_service.issue_grant(
        user_ctx,
        session_id="session-B",
        card_id="card-y",
        draft_id="draft-y",
        target_id="general.appearance",
        allowed_fields=["appearance"],
    )
    revoked_first = grant_service.revoke_grant(user_ctx, g3.grant_id)
    revoked_second = grant_service.revoke_grant(user_ctx, g3.grant_id)
    assert revoked_first.revoked_at is not None
    assert revoked_second.revoked_at == revoked_first.revoked_at
    assert grant_service.revoke_session_grants(user_ctx, "session-B") == 1
    assert (
        grant_service.get_active_grant(user_ctx, session_id="session-B", card_id="card-y") is None
    )
    with pytest.raises(ServiceError) as exc:
        grant_service.validate_and_advance_grant(
            tenant_id=tenant_id,
            owner_ref=owner_id,
            grant_id=g4.grant_id,
            session_id="session-B",
            card_id="card-y",
            draft_id="draft-y",
            expected_draft_version=1,
            patch={"appearance": "dark"},
        )
    assert exc.value.code == "grant_revoked"


def test_http_settings_conflict_and_atomic_grant_consume(tmp_path: Path) -> None:
    app = create_app(config=_sqlite_config(tmp_path / "http-settings.sqlite3"))
    with _client(app) as client:
        _setup_local_owner(client)

        initial = client.get("/api/v2/settings")
        assert initial.status_code == 200
        assert initial.json()["settings"]["primary_color"] == "#0072F5"
        assert initial.json()["revisions"]["primary_color"] is None
        assert initial.json()["revisions"]["theme"] is None

        # Invalid primary_color rejected.
        bad_color = client.patch(
            "/api/v2/settings",
            headers={"Idempotency-Key": "bad-color-1"},
            json={"settings": {"primary_color": "invalid"}},
        )
        assert bad_color.status_code == 400

        # First save with expected_revisions matching initial nulls succeeds (flat response).
        first = client.patch(
            "/api/v2/settings",
            headers={"Idempotency-Key": "save-1"},
            json={
                "settings": {"theme": "dark", "primary_color": "purple"},
                "expected_revisions": {"theme": None, "primary_color": None},
            },
        )
        assert first.status_code == 200, first.text
        assert first.json() == {"theme": "dark", "primary_color": "purple"}

        after_first = client.get("/api/v2/settings").json()
        theme_rev = after_first["revisions"]["theme"]
        color_rev = after_first["revisions"]["primary_color"]
        assert theme_rev is not None
        assert color_rev is not None

        # Stale expected_revisions returns 409 settings_conflict with latest state.
        conflict = client.patch(
            "/api/v2/settings",
            headers={"Idempotency-Key": "save-conflict"},
            json={
                "settings": {"theme": "light"},
                "expected_revisions": {"theme": None},
            },
        )
        assert conflict.status_code == 409
        payload = conflict.json()
        assert payload["error"] == "settings_conflict"
        assert payload["current_settings"]["theme"] == "dark"
        assert payload["current_settings"]["primary_color"] == "purple"
        assert payload["current_revisions"]["theme"] == theme_rev
        assert payload["current_revisions"]["primary_color"] == color_rev

        # Issue grant via HTTP.
        issued = client.post(
            "/api/v2/settings/grants",
            json={
                "session_id": "sess-http-1",
                "card_id": "card-http-1",
                "draft_id": "draft-http-1",
                "target_id": "general.appearance",
                "allowed_fields": ["appearance", "primary_color"],
                "base_revision": theme_rev,
            },
        )
        assert issued.status_code == 201, issued.text
        grant = issued.json()["grant"]
        grant_id = grant["grant_id"]
        assert grant["draft_version"] == 1
        assert grant["consumed_at"] is None
        assert grant["revoked_at"] is None

        active = client.get(
            "/api/v2/settings/grants/active",
            params={"session_id": "sess-http-1", "card_id": "card-http-1"},
        )
        assert active.status_code == 200
        assert active.json()["grant"]["grant_id"] == grant_id

        # Out-of-scope field with grant is rejected and does NOT consume or persist.
        oob = client.patch(
            "/api/v2/settings",
            headers={"Idempotency-Key": "grant-oob"},
            json={
                "settings": {"language": "en-US"},
                "grant_id": grant_id,
            },
        )
        assert oob.status_code == 403
        assert oob.json()["error"]["code"] == "grant_field_not_allowed"
        assert client.get("/api/v2/settings").json()["settings"]["language"] == "zh-CN"

        # Valid PATCH with grant maps appearance->theme and primary_color, and consumes atomically.
        applied = client.patch(
            "/api/v2/settings",
            headers={"Idempotency-Key": "grant-apply-1"},
            json={
                "settings": {"theme": "light", "primary_color": "#0072F5"},
                "expected_revisions": {"theme": theme_rev, "primary_color": color_rev},
                "grant_id": grant_id,
            },
        )
        assert applied.status_code == 200, applied.text
        assert applied.json() == {"theme": "light", "primary_color": "#0072F5"}

        # Active grant is now null after atomic consumption.
        active_after = client.get(
            "/api/v2/settings/grants/active",
            params={"session_id": "sess-http-1", "card_id": "card-http-1"},
        )
        assert active_after.status_code == 200
        assert active_after.json()["grant"] is None

        # Re-using consumed grant with a new idempotency key fails with 409 grant_consumed.
        reused = client.patch(
            "/api/v2/settings",
            headers={"Idempotency-Key": "grant-apply-2"},
            json={
                "settings": {"theme": "dark"},
                "grant_id": grant_id,
            },
        )
        assert reused.status_code == 409
        assert reused.json()["error"]["code"] == "grant_consumed"

        # Revoke endpoint works and is idempotent.
        issued2 = client.post(
            "/api/v2/settings/grants",
            json={
                "session_id": "sess-http-2",
                "card_id": "card-http-2",
                "draft_id": "draft-http-2",
                "target_id": "general.appearance",
                "allowed_fields": ["appearance"],
            },
        )
        gid2 = issued2.json()["grant"]["grant_id"]
        rev1 = client.post(f"/api/v2/settings/grants/{gid2}/revoke")
        rev2 = client.post(f"/api/v2/settings/grants/{gid2}/revoke")
        assert rev1.status_code == 200
        assert rev2.status_code == 200
        assert rev1.json()["grant"]["revoked_at"] is not None
        assert rev2.json()["grant"]["revoked_at"] == rev1.json()["grant"]["revoked_at"]


def _legal_payload(client: TestClient) -> dict[str, Any]:
    legal = client.get("/api/v2/auth/legal")
    assert legal.status_code == 200, legal.text
    body = legal.json()
    return {
        "legal_accepted": True,
        "terms_version": body["terms_version"],
        "privacy_version": body["privacy_version"],
    }


def test_http_grant_cross_user_isolation(tmp_path: Path) -> None:
    app = create_app(config=_cloud_config(tmp_path / "cloud-grants.sqlite3"))
    with _proxy_client(app) as client_a:
        reg_a = client_a.post(
            "/api/v2/auth/register",
            json={
                "username": "user_alpha",
                "password": "StrongPassword!123",
                "display_name": "Alpha",
                **_legal_payload(client_a),
            },
        )
        assert reg_a.status_code == 201, reg_a.text
        issued = client_a.post(
            "/api/v2/settings/grants",
            json={
                "session_id": "shared-sess",
                "card_id": "shared-card",
                "draft_id": "draft-a",
                "target_id": "general.appearance",
                "allowed_fields": ["appearance", "primary_color"],
            },
        )
        assert issued.status_code == 201, issued.text
        grant_a_id = issued.json()["grant"]["grant_id"]

    with _proxy_client(app) as client_b:
        reg_b = client_b.post(
            "/api/v2/auth/register",
            json={
                "username": "user_beta",
                "password": "StrongPassword!456",
                "display_name": "Beta",
                **_legal_payload(client_b),
            },
        )
        assert reg_b.status_code == 201, reg_b.text

        # User B cannot see, revoke, or consume User A's grant.
        active_b = client_b.get(
            "/api/v2/settings/grants/active",
            params={"session_id": "shared-sess", "card_id": "shared-card"},
        )
        assert active_b.status_code == 200
        assert active_b.json()["grant"] is None

        revoke_b = client_b.post(f"/api/v2/settings/grants/{grant_a_id}/revoke")
        assert revoke_b.status_code == 404

        consume_b = client_b.patch(
            "/api/v2/settings",
            headers={"Idempotency-Key": "beta-steal-grant"},
            json={"settings": {"theme": "dark"}, "grant_id": grant_a_id},
        )
        assert consume_b.status_code == 403
        assert consume_b.json()["error"]["code"] == "grant_invalid"


def test_kill_switch_disables_edit_settings_while_keeping_open_settings(tmp_path: Path) -> None:
    services = build_services(_sqlite_config(tmp_path / "kill.sqlite3"))
    user_ctx, tenant_id, owner_id = _create_owner_and_session(services)
    grant = services.settings_grants.issue_grant(
        user_ctx,
        session_id="session-1",
        card_id="card-1",
        draft_id="draft-1",
        target_id="general.appearance",
        allowed_fields=["appearance"],
    )
    _, policy, bridge = create_settings_tool_bundle(
        services.settings_grants,
        edit_enabled=lambda: False,
    )
    ctx = _exec_context(tenant_id=tenant_id, owner_ref=owner_id)

    assert policy.authorize(OPEN_SETTINGS_CAPABILITY, ctx).allowed
    edit_decision = policy.authorize(EDIT_SETTINGS_CAPABILITY, ctx, approval_bypassed=True)
    assert not edit_decision.allowed
    assert edit_decision.reason_code == "settings_edit_disabled"

    inv = ToolInvocation(
        invocation_id="inv-edit-disabled",
        run_id=ctx.run_id,
        step_id="step-1",
        model_call_id="mc-1",
        capability_id=EDIT_SETTINGS_CAPABILITY_ID,
        capability_version=SETTINGS_TOOL_VERSION,
        action_id=EDIT_SETTINGS_ACTION_ID,
        arguments={
            "card_id": "card-1",
            "draft_id": "draft-1",
            "expected_draft_version": 1,
            "grant_id": grant.grant_id,
            "patch": {"appearance": "dark"},
        },
        trusted_principal_id=owner_id,
        trusted_tenant_id=tenant_id,
        trusted_scopes=ctx.scopes,
        idempotency_key="edit-disabled-1",
    )
    res = asyncio.run(bridge.invoke(inv, ctx))
    assert res.status is ToolStatus.REJECTED
    assert res.error_code == "settings_edit_disabled"
