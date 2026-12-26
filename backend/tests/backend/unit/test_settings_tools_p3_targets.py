from __future__ import annotations

import asyncio
from pathlib import Path
from typing import Any
from urllib.parse import urlsplit

import pytest
from starlette.testclient import TestClient
from tests.backend.integration.test_settings_tools_and_grants import (
    _create_owner_and_session as _create_owner,
)
from tests.backend.integration.test_settings_tools_and_grants import (
    _sqlite_config,
)

from harness_core.contracts.execution import ExecutionContext
from harness_core.contracts.tools import ToolInvocation, ToolStatus
from otakuneko_backend.composition import build_services
from otakuneko_backend.http_api import create_app
from otakuneko_backend.settings_tool_bridge import (
    EDIT_SETTINGS_ACTION_ID,
    EDIT_SETTINGS_CAPABILITY_ID,
    OPEN_SETTINGS_CAPABILITY_ID,
    SETTINGS_TOOL_VERSION,
    create_settings_tool_bundle,
)
from otakuneko_services.contracts import ServiceError
from otakuneko_services.settings_tools import (
    ALLOWED_OPEN_SETTINGS_TARGETS,
    STYLE_PRESET_IDS,
    WEB_RETRIEVAL_DEFAULT_SEARCH_RESULTS_RANGE,
    WEB_RETRIEVAL_MAX_CALLS_PER_RUN_RANGE,
)


def _exec_context(
    *, tenant_id: str, owner_ref: str, session_id: str = "sess-p3"
) -> ExecutionContext:
    return ExecutionContext(
        run_id="run-p3",
        principal_id=owner_ref,
        principal_kind="user",
        tenant_id=tenant_id,
        roles=frozenset({"owner"}),
        scopes=frozenset({"settings.read", "settings.write"}),
        capability_allowlist=frozenset({OPEN_SETTINGS_CAPABILITY_ID, EDIT_SETTINGS_CAPABILITY_ID}),
        policy_version="1.0",
        trace_id="trace-p3",
        session_id=session_id,
        run_kind="conversation",
    )


def _local_client(app: Any) -> TestClient:
    parsed = urlsplit("http://127.0.0.1")
    return TestClient(
        app,
        base_url="http://127.0.0.1",
        client=("127.0.0.1", 43120),
        headers={"Origin": f"{parsed.scheme}://{parsed.netloc}"},
    )


def test_p3_targets_whitelist_metadata_and_key_dialog_lockdown() -> None:
    assert ALLOWED_OPEN_SETTINGS_TARGETS["ai.web_retrieval"].allowed_draft_fields == (
        "allow_paid_calls",
        "confirm_each_call",
        "max_calls_per_run",
        "default_search_results",
    )
    assert "api_key" not in ALLOWED_OPEN_SETTINGS_TARGETS["ai.web_retrieval"].allowed_draft_fields
    assert ALLOWED_OPEN_SETTINGS_TARGETS["ai.web_retrieval.key_dialog"].allowed_draft_fields == ()

    assert ALLOWED_OPEN_SETTINGS_TARGETS["ai.memory"].allowed_draft_fields == (
        "privacy.memory",
        "privacy.activity",
        "privacy.analytics",
    )
    assert ALLOWED_OPEN_SETTINGS_TARGETS["ai.styles"].allowed_draft_fields == ("preset_id",)
    assert set(STYLE_PRESET_IDS) == {"default", "natural", "professional", "direct"}
    assert WEB_RETRIEVAL_MAX_CALLS_PER_RUN_RANGE == (1, 8)
    assert WEB_RETRIEVAL_DEFAULT_SEARCH_RESULTS_RANGE == (1, 10)


def test_web_retrieval_edit_settings_allows_non_sensitive_rejects_api_key_and_oob(
    tmp_path: Path,
) -> None:
    services = build_services(_sqlite_config(tmp_path / "wr.sqlite3"))
    user_ctx, tenant_id, owner_id = _create_owner(services)
    _, _, bridge = create_settings_tool_bundle(services.settings_grants)
    exec_ctx = _exec_context(tenant_id=tenant_id, owner_ref=owner_id)

    # Key dialog target can never receive an edit grant.
    with pytest.raises(ServiceError) as exc:
        services.settings_grants.issue_grant(
            user_ctx,
            session_id="sess-p3",
            card_id="card-key",
            draft_id="draft-key",
            target_id="ai.web_retrieval.key_dialog",
            allowed_fields=["api_key"],
        )
    assert exc.value.code == "grant_target_not_editable"

    # Attempting to grant api_key or non-whitelisted fields on ai.web_retrieval is rejected.
    for bad_field in ("api_key", "credential", "enabled", "search_timeout_seconds"):
        with pytest.raises(ServiceError) as exc:
            services.settings_grants.issue_grant(
                user_ctx,
                session_id="sess-p3",
                card_id="card-wr",
                draft_id="draft-wr",
                target_id="ai.web_retrieval",
                allowed_fields=[bad_field],
            )
        assert exc.value.code == "grant_field_not_allowed", bad_field

    grant = services.settings_grants.issue_grant(
        user_ctx,
        session_id="sess-p3",
        card_id="card-wr",
        draft_id="draft-wr",
        target_id="ai.web_retrieval",
        allowed_fields=[
            "allow_paid_calls",
            "confirm_each_call",
            "max_calls_per_run",
            "default_search_results",
        ],
    )

    # Attempting to patch api_key is rejected via bridge.
    bad_key_inv = ToolInvocation(
        invocation_id="inv-wr-key",
        run_id=exec_ctx.run_id,
        step_id="step-1",
        model_call_id="mc-1",
        capability_id=EDIT_SETTINGS_CAPABILITY_ID,
        capability_version=SETTINGS_TOOL_VERSION,
        action_id=EDIT_SETTINGS_ACTION_ID,
        arguments={
            "card_id": "card-wr",
            "draft_id": "draft-wr",
            "expected_draft_version": 1,
            "grant_id": grant.grant_id,
            "patch": {"api_key": "synthetic-forbidden-value"},
        },
        trusted_principal_id=owner_id,
        trusted_tenant_id=tenant_id,
        trusted_scopes=exec_ctx.scopes,
        idempotency_key="wr-key-1",
    )
    bad_key_res = asyncio.run(bridge.invoke(bad_key_inv, exec_ctx))
    assert bad_key_res.status is ToolStatus.REJECTED
    assert bad_key_res.error_code == "grant_field_not_allowed"

    # Out-of-bounds and wrong-type values are rejected without advancing draft_version.
    for invalid_patch in (
        {"max_calls_per_run": 0},
        {"max_calls_per_run": -1},
        {"max_calls_per_run": 9},
        {"max_calls_per_run": True},
        {"max_calls_per_run": "4"},
        {"default_search_results": 0},
        {"default_search_results": 11},
        {"default_search_results": False},
        {"default_search_results": 5.5},
        {"allow_paid_calls": "true"},
        {"allow_paid_calls": 1},
        {"confirm_each_call": None},
    ):
        with pytest.raises(ServiceError) as exc:
            services.settings_grants.validate_and_advance_grant(
                tenant_id=tenant_id,
                owner_ref=owner_id,
                grant_id=grant.grant_id,
                session_id="sess-p3",
                card_id="card-wr",
                draft_id="draft-wr",
                expected_draft_version=1,
                patch=invalid_patch,
            )
        assert exc.value.code == "invalid_setting", invalid_patch

    # Valid non-sensitive patch succeeds with zero persistence writes.
    valid_inv = ToolInvocation(
        invocation_id="inv-wr-ok",
        run_id=exec_ctx.run_id,
        step_id="step-2",
        model_call_id="mc-2",
        capability_id=EDIT_SETTINGS_CAPABILITY_ID,
        capability_version=SETTINGS_TOOL_VERSION,
        action_id=EDIT_SETTINGS_ACTION_ID,
        arguments={
            "card_id": "card-wr",
            "draft_id": "draft-wr",
            "expected_draft_version": 1,
            "grant_id": grant.grant_id,
            "patch": {
                "allow_paid_calls": True,
                "confirm_each_call": False,
                "max_calls_per_run": 6,
                "default_search_results": 8,
            },
        },
        trusted_principal_id=owner_id,
        trusted_tenant_id=tenant_id,
        trusted_scopes=exec_ctx.scopes,
        idempotency_key="wr-ok-1",
    )
    ok_res = asyncio.run(bridge.invoke(valid_inv, exec_ctx))
    assert ok_res.status is ToolStatus.SUCCEEDED
    assert ok_res.output is not None
    assert ok_res.output["draft_version"] == 2
    assert ok_res.output["persisted"] is False
    assert ok_res.output["patch"] == {
        "allow_paid_calls": True,
        "confirm_each_call": False,
        "default_search_results": 8,
        "max_calls_per_run": 6,
    }

    with services.repositories.transaction() as tx:
        assert tx.execute("SELECT COUNT(*) AS n FROM user_settings").fetchone()["n"] == 0


def test_memory_edit_settings_allows_privacy_booleans_rejects_credentials_and_content(
    tmp_path: Path,
) -> None:
    services = build_services(_sqlite_config(tmp_path / "mem.sqlite3"))
    user_ctx, tenant_id, owner_id = _create_owner(services)

    for forbidden_field in (
        "api_key",
        "background_model_key",
        "model_credential",
        "memory_content",
        "preferences",
        "temporary_note",
        "learning.enabled",
    ):
        with pytest.raises(ServiceError) as exc:
            services.settings_grants.issue_grant(
                user_ctx,
                session_id="sess-p3",
                card_id="card-mem",
                draft_id="draft-mem",
                target_id="ai.memory",
                allowed_fields=[forbidden_field],
            )
        assert exc.value.code == "grant_field_not_allowed", forbidden_field

    grant = services.settings_grants.issue_grant(
        user_ctx,
        session_id="sess-p3",
        card_id="card-mem",
        draft_id="draft-mem",
        target_id="ai.memory",
        allowed_fields=["privacy.memory", "privacy.activity", "privacy.analytics"],
    )

    for forbidden_patch in (
        {"background_model_key": "synthetic-bg-value"},
        {"api_key": "synthetic-bg-value"},
        {"memory_content": "injected memory"},
    ):
        with pytest.raises(ServiceError) as exc:
            services.settings_grants.validate_and_advance_grant(
                tenant_id=tenant_id,
                owner_ref=owner_id,
                grant_id=grant.grant_id,
                session_id="sess-p3",
                card_id="card-mem",
                draft_id="draft-mem",
                expected_draft_version=1,
                patch=forbidden_patch,
            )
        assert exc.value.code == "grant_field_not_allowed"

    for bad_value in ("true", 1, 0, None, ["memory"]):
        with pytest.raises(ServiceError) as exc:
            services.settings_grants.validate_and_advance_grant(
                tenant_id=tenant_id,
                owner_ref=owner_id,
                grant_id=grant.grant_id,
                session_id="sess-p3",
                card_id="card-mem",
                draft_id="draft-mem",
                expected_draft_version=1,
                patch={"privacy.memory": bad_value},
            )
        assert exc.value.code == "invalid_setting", bad_value

    result = services.settings_grants.validate_and_advance_grant(
        tenant_id=tenant_id,
        owner_ref=owner_id,
        grant_id=grant.grant_id,
        session_id="sess-p3",
        card_id="card-mem",
        draft_id="draft-mem",
        expected_draft_version=1,
        patch={
            "privacy.memory": True,
            "privacy.activity": False,
            "privacy.analytics": True,
        },
    )
    assert result["draft_version"] == 2
    assert result["persisted"] is False
    assert result["patch"] == {
        "privacy.activity": False,
        "privacy.analytics": True,
        "privacy.memory": True,
    }

    with services.repositories.transaction() as tx:
        assert tx.execute("SELECT COUNT(*) AS n FROM user_settings").fetchone()["n"] == 0


def test_styles_edit_settings_validates_preset_id_with_zero_writes(tmp_path: Path) -> None:
    services = build_services(_sqlite_config(tmp_path / "styles.sqlite3"))
    user_ctx, tenant_id, owner_id = _create_owner(services)

    for forbidden_field in ("api_key", "customInstructions", "tone", "name"):
        with pytest.raises(ServiceError) as exc:
            services.settings_grants.issue_grant(
                user_ctx,
                session_id="sess-p3",
                card_id="card-styles",
                draft_id="draft-styles",
                target_id="ai.styles",
                allowed_fields=[forbidden_field],
            )
        assert exc.value.code == "grant_field_not_allowed", forbidden_field

    grant = services.settings_grants.issue_grant(
        user_ctx,
        session_id="sess-p3",
        card_id="card-styles",
        draft_id="draft-styles",
        target_id="ai.styles",
        allowed_fields=["preset_id"],
    )

    for bad_preset in ("", "custom-1", "lively", "../etc", 123, None):
        with pytest.raises(ServiceError) as exc:
            services.settings_grants.validate_and_advance_grant(
                tenant_id=tenant_id,
                owner_ref=owner_id,
                grant_id=grant.grant_id,
                session_id="sess-p3",
                card_id="card-styles",
                draft_id="draft-styles",
                expected_draft_version=1,
                patch={"preset_id": bad_preset},
            )
        assert exc.value.code == "invalid_setting", bad_preset

    expected_version = 1
    for preset in ("natural", "professional", "direct", "default"):
        res = services.settings_grants.validate_and_advance_grant(
            tenant_id=tenant_id,
            owner_ref=owner_id,
            grant_id=grant.grant_id,
            session_id="sess-p3",
            card_id="card-styles",
            draft_id="draft-styles",
            expected_draft_version=expected_version,
            patch={"preset_id": preset},
        )
        expected_version += 1
        assert res["draft_version"] == expected_version
        assert res["persisted"] is False
        assert res["patch"] == {"preset_id": preset}

    with services.repositories.transaction() as tx:
        assert tx.execute("SELECT COUNT(*) AS n FROM user_settings").fetchone()["n"] == 0


def test_http_settings_patch_enforces_subkey_grant_scope_for_privacy_and_web_retrieval(
    tmp_path: Path,
) -> None:
    app = create_app(config=_sqlite_config(tmp_path / "http-p3.sqlite3"))
    with _local_client(app) as client:
        setup_cfg = _sqlite_config(tmp_path / "unused")
        setup = client.post(
            "/api/v2/auth/setup",
            headers={"X-Local-Setup-Secret": setup_cfg.local_setup_secret or ""},
            json={"display_name": "P3 HTTP Owner"},
        )
        assert setup.status_code == 201, setup.text

        # Grant only privacy.memory -> trying to change privacy.activity must fail 403.
        mem_grant = client.post(
            "/api/v2/settings/grants",
            json={
                "session_id": "sess-http-p3",
                "card_id": "card-mem-1",
                "draft_id": "draft-mem-1",
                "target_id": "ai.memory",
                "allowed_fields": ["privacy.memory"],
            },
        )
        assert mem_grant.status_code == 201, mem_grant.text
        mem_grant_id = mem_grant.json()["grant"]["grant_id"]

        denied_mem = client.patch(
            "/api/v2/settings",
            headers={"Idempotency-Key": "p3-mem-oob"},
            json={
                "settings": {"privacy": {"memory": True, "activity": True, "analytics": False}},
                "grant_id": mem_grant_id,
            },
        )
        assert denied_mem.status_code == 403
        assert denied_mem.json()["error"]["code"] == "grant_field_not_allowed"

        ok_mem = client.patch(
            "/api/v2/settings",
            headers={"Idempotency-Key": "p3-mem-ok"},
            json={
                "settings": {"privacy": {"memory": True, "activity": False, "analytics": False}},
                "grant_id": mem_grant_id,
            },
        )
        assert ok_mem.status_code == 200, ok_mem.text
        assert ok_mem.json()["privacy"] == {
            "memory": True,
            "activity": False,
            "analytics": False,
        }

        # Grant only max_calls_per_run -> trying to patch web_retrieval booleans fails 403.
        wr_limit_only_grant = client.post(
            "/api/v2/settings/grants",
            json={
                "session_id": "sess-http-p3",
                "card_id": "card-wr-1",
                "draft_id": "draft-wr-1",
                "target_id": "ai.web_retrieval",
                "allowed_fields": ["max_calls_per_run"],
            },
        )
        assert wr_limit_only_grant.status_code == 201, wr_limit_only_grant.text
        wr_limit_gid = wr_limit_only_grant.json()["grant"]["grant_id"]

        denied_wr = client.patch(
            "/api/v2/settings",
            headers={"Idempotency-Key": "p3-wr-oob"},
            json={
                "settings": {
                    "web_retrieval": {"allow_paid_calls": True, "confirm_each_call": True}
                },
                "grant_id": wr_limit_gid,
            },
        )
        assert denied_wr.status_code == 403
        assert denied_wr.json()["error"]["code"] == "grant_field_not_allowed"

        # Grant allow_paid_calls -> updating allow_paid_calls succeeds and consumes grant.
        wr_paid_grant = client.post(
            "/api/v2/settings/grants",
            json={
                "session_id": "sess-http-p3",
                "card_id": "card-wr-1",
                "draft_id": "draft-wr-2",
                "target_id": "ai.web_retrieval",
                "allowed_fields": ["allow_paid_calls"],
            },
        )
        assert wr_paid_grant.status_code == 201, wr_paid_grant.text
        wr_paid_gid = wr_paid_grant.json()["grant"]["grant_id"]

        ok_wr = client.patch(
            "/api/v2/settings",
            headers={"Idempotency-Key": "p3-wr-ok"},
            json={
                "settings": {
                    "web_retrieval": {"allow_paid_calls": True, "confirm_each_call": True}
                },
                "grant_id": wr_paid_gid,
            },
        )
        assert ok_wr.status_code == 200, ok_wr.text
        assert ok_wr.json()["web_retrieval"] == {
            "allow_paid_calls": True,
            "confirm_each_call": True,
        }
