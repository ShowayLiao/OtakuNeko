"""Integration and security tests for #59 item 13 / RFC-59 account lifecycle (U6)."""

from __future__ import annotations

import asyncio
from dataclasses import replace
from datetime import UTC, datetime, timedelta
from pathlib import Path
from types import SimpleNamespace
from typing import Any
from uuid import uuid4

from starlette.testclient import TestClient
from tests.backend.integration.test_cloud_auth_http import (
    _ORIGIN,
    _PROXY_SECRET,
    _cloud_config,
    _legal_payload,
    _proxy_client,
    _register,
)

from harness_core.contracts.execution import ExecutionContext
from harness_core.contracts.tools import CapabilityDefinition
from harness_core.policy.authorization import PolicyDecision
from harness_core.runtime.admission import SessionBusy
from otakuneko_backend.http_api import create_app
from otakuneko_backend.settings_tool_bridge import OPEN_SETTINGS_CAPABILITY, SettingsToolPolicy
from otakuneko_services.account_lifecycle import (
    ACCOUNT_LIFECYCLE_SCOPE_VERSION,
    CLEAR_DATA_CONFIRM_TEXT,
    DELETE_ACCOUNT_CONFIRM_TEXT,
    RETAINED_CLEAR_DATA_SETTING_KEYS,
    AccountLifecycleConfirmationStore,
)
from otakuneko_services.settings import SettingsService
from otakuneko_services.settings_tools import ALLOWED_OPEN_SETTINGS_TARGETS


def _cookie_headers(token: str) -> dict[str, str]:
    return {"Cookie": f"otakuneko_session={token}"}


def _login(client: TestClient, username: str, password: str = "CorrectHorse1") -> str:
    response = client.post(
        "/api/v2/auth/login",
        json={"username": username, "password": password, **_legal_payload(client)},
    )
    assert response.status_code == 200, response.text
    token = response.cookies.get("otakuneko_session")
    assert token
    return token


def _user_id_for_session(app: Any, token: str) -> tuple[str, str]:
    context = app.state.backend_services.identity.context_from_session(token)
    assert context is not None
    return context.tenant_id, context.principal_id


def _seed_user_data(
    app: Any,
    *,
    tenant_id: str,
    user_id: str,
    label: str,
    public_media_id: str,
    include_full_graph: bool = True,
) -> dict[str, str]:
    repositories = app.state.backend_services.repositories
    now = datetime.now(UTC).isoformat()
    private_media_id = str(uuid4())
    library_item_id = str(uuid4())
    tag_id = str(uuid4())
    progress_id = str(uuid4())
    binding_id = str(uuid4())
    credential_id = str(uuid4())
    grant_id = str(uuid4())
    delegation_id = str(uuid4())
    idem_key = f"idem-{label}"
    source_ref_id = str(uuid4())
    evidence_id = str(uuid4())
    memory_id = str(uuid4())
    snapshot_id = str(uuid4())

    with repositories.transaction() as tx:
        uid = tx.executor.id_value(user_id)
        for key, value in (
            ("language", "en-US"),
            ("theme", "dark"),
            ("primary_color", "#ff0055"),
            ("timezone", "Asia/Tokyo"),
            ("default_media_type", "manga"),
            ("privacy", {"memory": True, "activity": True, "analytics": False}),
            ("onboarding", {"dismissed": True}),
        ):
            tx.save_setting(tenant_id, user_id, key, value, "1", now)

        tx.execute(
            "INSERT INTO media_items(media_id,tenant_id,owner_id,media_type,entity_kind,"
            "visibility,canonical_title,lifecycle,created_at,updated_at) "
            "VALUES(?,?,?,?,?,?,?,?,?,?)",
            (
                tx.executor.id_value(private_media_id),
                tenant_id,
                uid,
                "anime",
                "work",
                "private",
                f"Private-{label}",
                "active",
                now,
                now,
            ),
        )
        tx.execute(
            "INSERT INTO library_items(library_item_id,tenant_id,owner_id,media_id,status,"
            "source,revision,created_at,updated_at) VALUES(?,?,?,?,?,?,?,?,?)",
            (
                tx.executor.id_value(library_item_id),
                tenant_id,
                uid,
                tx.executor.id_value(private_media_id),
                "in_progress",
                "local",
                1,
                now,
                now,
            ),
        )
        tx.execute(
            "INSERT INTO settings_edit_grants(grant_id,tenant_id,owner_ref,session_id,"
            "card_id,draft_id,target_id,allowed_fields_json,base_revision,draft_version,"
            "issued_at,expires_at) VALUES(?,?,?,?,?,?,?,?,?,?,?,?)",
            (
                tx.executor.id_value(grant_id),
                tenant_id,
                uid,
                f"sess-{label}",
                f"card-{label}",
                f"draft-{label}",
                "general.appearance",
                '["appearance"]',
                None,
                1,
                now,
                (datetime.now(UTC) + timedelta(minutes=15)).isoformat(),
            ),
        )
        tx.execute(
            "INSERT INTO source_credentials(credential_id,ciphertext,key_version,"
            "created_at,updated_at) VALUES(?,?,?,?,?)",
            (f"srccred_tmdb.{user_id}", "ciphertext-synthetic", "v0000001", now, now),
        )
        if include_full_graph:
            tx.execute(
                "INSERT INTO library_tags(tag_id,tenant_id,owner_id,name,normalized_name,"
                "created_at) VALUES(?,?,?,?,?,?)",
                (
                    tx.executor.id_value(tag_id),
                    tenant_id,
                    uid,
                    f"Tag-{label}",
                    f"tag-{label}",
                    now,
                ),
            )
            tx.execute(
                "INSERT INTO progress_records(progress_id,tenant_id,owner_id,media_id,kind,"
                "unit_kind,payload_version,payload_json,revision,last_source,created_at,"
                "updated_at) VALUES(?,?,?,?,?,?,?,?,?,?,?,?)",
                (
                    tx.executor.id_value(progress_id),
                    tenant_id,
                    uid,
                    tx.executor.id_value(public_media_id),
                    "episodic",
                    "episode",
                    1,
                    '{"completed_count":3}',
                    1,
                    "local",
                    now,
                    now,
                ),
            )
            tx.execute(
                "INSERT INTO account_credentials(credential_id,ciphertext,key_version,"
                "created_at,updated_at) VALUES(?,?,?,?,?)",
                (credential_id, "ciphertext-bangumi-synthetic", "v0000001", now, now),
            )
            tx.execute(
                "INSERT INTO account_bindings(binding_id,tenant_id,owner_id,provider,"
                "external_account_id,credential_ref,granted_scopes_json,pull_fields_json,"
                "status,revision,created_at,updated_at) VALUES(?,?,?,?,?,?,?,?,?,?,?,?)",
                (
                    tx.executor.id_value(binding_id),
                    tenant_id,
                    uid,
                    "bangumi",
                    f"bgm-{label}",
                    credential_id,
                    '["read"]',
                    '["collection"]',
                    "active",
                    1,
                    now,
                    now,
                ),
            )
            tx.execute(
                "INSERT INTO delegation_grants(delegation_id,tenant_id,owner_id,"
                "delegate_principal_id,scopes_json,authorization_source,audit_id,"
                "expires_at,created_at) VALUES(?,?,?,?,?,?,?,?,?)",
                (
                    tx.executor.id_value(delegation_id),
                    tenant_id,
                    uid,
                    f"agent-{label}",
                    '["library.read"]',
                    "user_explicit",
                    str(uuid4()),
                    (datetime.now(UTC) + timedelta(hours=1)).isoformat(),
                    now,
                ),
            )
            tx.execute(
                "INSERT INTO idempotency_records(record_id,tenant_id,actor_principal_id,"
                "authorization_subject_ref,authorization_subject_key,delegation_ref,"
                "delegation_key,owner_id,action,request_key,request_digest,status,"
                "result_json,created_at,completed_at) VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)",
                (
                    tx.executor.id_value(str(uuid4())),
                    tenant_id,
                    user_id,
                    user_id,
                    user_id,
                    None,
                    "",
                    uid,
                    "test.action",
                    idem_key,
                    "0" * 64,
                    "completed",
                    "{}",
                    now,
                    now,
                ),
            )
            tx.execute(
                "INSERT INTO source_connection_tests(tenant_id,owner_id,source_id,state,"
                "error_code,message,checked_at) VALUES(?,?,?,?,?,?,?)",
                (tenant_id, uid, "bangumi.account", "success", None, "ok", now),
            )
            tx.execute(
                "INSERT INTO provider_profile_snapshots(snapshot_id,tenant_id,owner_id,"
                "provider,external_account_id,profile_json,observed_at) "
                "VALUES(?,?,?,?,?,?,?)",
                (
                    tx.executor.id_value(snapshot_id),
                    tenant_id,
                    uid,
                    "bangumi",
                    f"bgm-{label}",
                    '{"nickname":"synthetic"}',
                    now,
                ),
            )
            tx.execute(
                "INSERT OR IGNORE INTO personal_information_types(type_id,type_version,"
                "owner_service,payload_schema_json,allowed_operations_json,"
                "registered_tenant_id,registered_by,authorization_ref,"
                "authorization_version,audit_ref,registered_at,schema_version) "
                "VALUES(?,?,?,?,?,?,?,?,?,?,?,?)",
                (
                    "preference",
                    1,
                    "memory",
                    "{}",
                    '["create"]',
                    tenant_id,
                    user_id,
                    "auth-ref",
                    1,
                    "audit-type",
                    now,
                    "1.0",
                ),
            )
            tx.execute(
                "INSERT INTO personal_sources(source_ref_id,tenant_id,subject_ref,"
                "owner_service,source_kind,source_id,source_version,access_scope,"
                "observed_at,audit_ref,schema_version) VALUES(?,?,?,?,?,?,?,?,?,?,?)",
                (
                    source_ref_id,
                    tenant_id,
                    uid,
                    "session",
                    "conversation",
                    f"sess-{label}",
                    "1",
                    "self",
                    now,
                    "audit-src",
                    "1.0",
                ),
            )
            tx.execute(
                "INSERT INTO personal_evidence(evidence_id,tenant_id,subject_ref,"
                "source_ref_id,source_span_ref,relation,excerpt_or_digest,valid_status,"
                "version,registered_at,audit_ref,schema_version) "
                "VALUES(?,?,?,?,?,?,?,?,?,?,?,?)",
                (
                    evidence_id,
                    tenant_id,
                    uid,
                    source_ref_id,
                    "span-1",
                    "support",
                    "digest-1",
                    "valid",
                    1,
                    now,
                    "audit-ev",
                    "1.0",
                ),
            )
            tx.execute(
                "INSERT INTO personal_memories(memory_id,tenant_id,subject_ref,type_id,"
                "type_version,payload_json,applicability_json,source_refs_json,"
                "evidence_refs_json,verification_state,status,version,created_at,"
                "updated_at,audit_ref,schema_version) "
                "VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)",
                (
                    memory_id,
                    tenant_id,
                    uid,
                    "preference",
                    1,
                    '{"note":"sci-fi"}',
                    "{}",
                    f'["{source_ref_id}"]',
                    f'["{evidence_id}"]',
                    "user_confirmed",
                    "active",
                    1,
                    now,
                    now,
                    "audit-mem",
                    "1.0",
                ),
            )
    return {
        "private_media_id": private_media_id,
        "library_item_id": library_item_id,
        "binding_id": binding_id,
        "credential_id": credential_id,
        "grant_id": grant_id,
    }


def _seed_public_media(app: Any) -> str:
    media_id = str(uuid4())
    now = datetime.now(UTC).isoformat()
    with app.state.backend_services.repositories.transaction() as tx:
        tx.execute(
            "INSERT INTO media_items(media_id,tenant_id,owner_id,media_type,entity_kind,"
            "visibility,canonical_title,lifecycle,created_at,updated_at) "
            "VALUES(?,?,?,?,?,?,?,?,?,?)",
            (
                tx.executor.id_value(media_id),
                None,
                None,
                "anime",
                "work",
                "public",
                "Shared Public Work",
                "active",
                now,
                now,
            ),
        )
    return media_id


def _confirm_action(
    client: TestClient,
    session_token: str,
    *,
    action: str,
    password: str = "CorrectHorse1",
    scope_version: str = ACCOUNT_LIFECYCLE_SCOPE_VERSION,
) -> dict[str, Any]:
    response = client.post(
        "/api/v2/account/confirm-action",
        headers=_cookie_headers(session_token),
        json={
            "action": action,
            "current_password": password,
            "scope_version": scope_version,
        },
    )
    assert response.status_code == 200, response.text
    assert response.headers["cache-control"] == "no-store"
    return response.json()


class _FakeAttachments:
    def __init__(self, *, fail: bool = False) -> None:
        self.fail = fail
        self.purged: list[tuple[str, str]] = []

    def purge_owner(self, identity: Any) -> int:
        if self.fail:
            raise RuntimeError("disk offline secret path /var/private")
        self.purged.append((identity.tenant_id, identity.owner_ref))
        return 2


class _FakeAssistStore:
    def __init__(self, *, fail: bool = False) -> None:
        self.fail = fail
        self.purged: list[tuple[str, str]] = []

    async def purge_owner(self, *, tenant_id: str, principal_id: str) -> None:
        if self.fail:
            raise RuntimeError("assist db error")
        self.purged.append((tenant_id, principal_id))


class _FakeSessions:
    def __init__(self, *, busy: bool = False, fail_cancel: bool = False) -> None:
        self.busy = busy
        self.fail_cancel = fail_cancel
        self.cancelled: list[str] = []
        self.deleted: list[str] = []

    async def list_owned_active_runs(self, _actor: Any, *, limit: int = 100) -> list[Any]:
        del limit
        return [
            SimpleNamespace(
                run_id="run-a-1",
                session_id="sess-a-1",
                state=SimpleNamespace(status="running", state_version=2),
            )
        ]

    async def cancel_run(self, _actor: Any, run_id: str, **_kwargs: Any) -> None:
        if self.fail_cancel:
            raise RuntimeError("cancel failed")
        self.cancelled.append(run_id)

    async def list_sessions(self, _actor: Any) -> list[Any]:
        return [SimpleNamespace(session_id="sess-a-1")]

    async def delete_session(self, _actor: Any, session_id: str) -> None:
        if self.busy:
            raise SessionBusy("session still active")
        self.deleted.append(session_id)


def test_lifecycle_summary_requires_auth_and_exposes_single_scope(tmp_path: Path) -> None:
    config = replace(_cloud_config(tmp_path), conversation_retention_days=30)
    app = create_app(config=config)
    with _proxy_client(app) as client:
        assert client.get("/api/v2/account/lifecycle-summary").status_code == 401
        token_a, _ = _register(client, "summaryalice")
        summary_res = client.get(
            "/api/v2/account/lifecycle-summary",
            headers=_cookie_headers(token_a),
        )
        assert summary_res.status_code == 200, summary_res.text
        assert summary_res.headers["cache-control"] == "no-store"
        body = summary_res.json()
        assert body["scope_version"] == ACCOUNT_LIFECYCLE_SCOPE_VERSION
        assert body["confirmation_storage"] == "single_process_ephemeral"
        assert body["confirmation_ttl_seconds"] == 300
        assert body["clear_data"]["keeps_session"] is True
        assert body["clear_data"]["confirm_text"] == CLEAR_DATA_CONFIRM_TEXT
        assert set(body["clear_data"]["retained_setting_keys"]) == RETAINED_CLEAR_DATA_SETTING_KEYS
        assert body["delete_account"]["keeps_session"] is False
        assert body["delete_account"]["confirm_text"] == DELETE_ACCOUNT_CONFIRM_TEXT
        assert body["conversation_retention"] == {"status": "enabled", "days": 30}
        assert body["backup_retention_note"]
        assert "CorrectHorse1" not in summary_res.text


def test_clear_data_isolates_user_a_preserves_identity_and_preferences(tmp_path: Path) -> None:
    config = _cloud_config(tmp_path)
    app = create_app(config=config)
    fake_attachments = _FakeAttachments()
    fake_assist = _FakeAssistStore()
    fake_sessions = _FakeSessions()
    app.state.backend_services = replace(app.state.backend_services, attachments=fake_attachments)
    app.state.assist_store = fake_assist
    app.state.agent_composition = SimpleNamespace(
        sessions=fake_sessions,
        journal=None,
        catalog_store=None,
    )

    with _proxy_client(app) as client:
        token_a, _ = _register(client, "clearalice")
        token_b, _ = _register(client, "clearbob")
        tenant_a, user_a = _user_id_for_session(app, token_a)
        tenant_b, user_b = _user_id_for_session(app, token_b)
        public_media_id = _seed_public_media(app)
        _seed_user_data(
            app,
            tenant_id=tenant_a,
            user_id=user_a,
            label="alice",
            public_media_id=public_media_id,
            include_full_graph=True,
        )
        _seed_user_data(
            app,
            tenant_id=tenant_b,
            user_id=user_b,
            label="bob",
            public_media_id=public_media_id,
            include_full_graph=False,
        )

        # Ensure app uses our fake attachments on the request handler closure by recreating?
        # No, create_app captured runtime_services before mutation, so pass services directly
        # in the partial failure test too; here let's assert via a fresh app built with services.

    # Re-run cleanly with fake attachments passed before create_app.
    services = replace(app.state.backend_services, attachments=fake_attachments)
    app2 = create_app(config=config, services=services)
    with _proxy_client(app2) as client:
        # Inject runtime fakes after Starlette lifespan completes.
        app2.state.assist_store = fake_assist
        app2.state.agent_composition = SimpleNamespace(
            sessions=fake_sessions,
            journal=None,
            catalog_store=None,
        )
        token_a = _login(client, "clearalice")
        tenant_a, user_a = _user_id_for_session(app2, token_a)
        token_b = _login(client, "clearbob")
        tenant_b, user_b = _user_id_for_session(app2, token_b)

        confirm = _confirm_action(client, token_a, action="clear_data")
        cleared = client.post(
            "/api/v2/account/clear-data",
            headers=_cookie_headers(token_a),
            json={
                "confirmation_token": confirm["confirmation_token"],
                "scope_version": confirm["scope_version"],
                "confirm_text": CLEAR_DATA_CONFIRM_TEXT,
            },
        )
        assert cleared.status_code == 200, cleared.text
        assert cleared.headers["cache-control"] == "no-store"
        payload = cleared.json()
        assert payload["status"] == "completed"
        assert payload["keeps_session"] is True
        assert payload["deferred_steps"] == []
        assert payload["steps"]["database"] == "completed"
        assert payload["steps"]["attachments"] == "completed"
        assert payload["steps"]["active_runs"] == "completed"
        assert payload["steps"]["sessions"] == "completed"
        assert payload["steps"]["assist_store"] == "completed"

        # User A stays logged in and can also re-login with existing credentials.
        assert client.get("/api/v2/me", headers=_cookie_headers(token_a)).status_code == 200
        assert _login(client, "clearalice")

        # Verify external cleanup ran strictly for A.
        assert fake_attachments.purged == [(tenant_a, user_a)]
        assert fake_assist.purged == [(tenant_a, user_a)]
        assert fake_sessions.cancelled == ["run-a-1"]
        assert fake_sessions.deleted == ["sess-a-1"]

        with app2.state.backend_services.repositories.transaction() as tx:
            uid_a = tx.executor.id_value(user_a)
            uid_b = tx.executor.id_value(user_b)
            # A identity and legal_consents survive.
            assert tx.get_user_by_id(user_a) is not None
            assert len(tx.list_legal_consents(user_a)) >= 2
            # A retains ONLY language, theme, primary_color settings.
            a_settings = {
                row["setting_key"]: row["value"] for row in tx.list_settings(tenant_a, user_a)
            }
            assert a_settings == {
                "language": "en-US",
                "theme": "dark",
                "primary_color": "#ff0055",
            }
            # A business data, credentials, bindings, and grants are wiped.
            for table, owner_col in (
                ("library_items", "owner_id"),
                ("library_tags", "owner_id"),
                ("progress_records", "owner_id"),
                ("account_bindings", "owner_id"),
                ("delegation_grants", "owner_id"),
                ("settings_edit_grants", "owner_ref"),
                ("source_connection_tests", "owner_id"),
                ("provider_profile_snapshots", "owner_id"),
                ("user_profiles", "owner_id"),
                ("idempotency_records", "owner_id"),
                ("personal_sources", "subject_ref"),
                ("personal_evidence", "subject_ref"),
                ("personal_memories", "subject_ref"),
                ("media_items", "owner_id"),
            ):
                count = tx.execute(
                    f"SELECT COUNT(*) AS n FROM {table} WHERE tenant_id=? AND {owner_col}=?",
                    (tenant_a, uid_a),
                ).fetchone()["n"]
                assert int(count) == 0, f"expected {table} cleared for A, got {count}"
            assert (
                tx.execute(
                    "SELECT COUNT(*) AS n FROM source_credentials WHERE credential_id=?",
                    (f"srccred_tmdb.{user_a}",),
                ).fetchone()["n"]
                == 0
            )
            assert tx.execute("SELECT COUNT(*) AS n FROM account_credentials").fetchone()["n"] == 0

            # Shared public catalog work is untouched.
            pub = tx.execute(
                "SELECT visibility FROM media_items WHERE media_id=?",
                (tx.executor.id_value(public_media_id),),
            ).fetchone()
            assert pub is not None and pub["visibility"] == "public"

            # User B is completely untouched (1 register + 1 login consent).
            assert tx.get_user_by_id(user_b) is not None
            assert len(tx.list_legal_consents(user_b)) == 2
            b_settings = {row["setting_key"] for row in tx.list_settings(tenant_b, user_b)}
            assert {"language", "theme", "primary_color", "timezone", "privacy"} <= b_settings
            assert (
                int(
                    tx.execute(
                        "SELECT COUNT(*) AS n FROM library_items WHERE tenant_id=? AND owner_id=?",
                        (tenant_b, uid_b),
                    ).fetchone()["n"]
                )
                == 1
            )
            assert (
                int(
                    tx.execute(
                        "SELECT COUNT(*) AS n FROM settings_edit_grants "
                        "WHERE tenant_id=? AND owner_ref=?",
                        (tenant_b, uid_b),
                    ).fetchone()["n"]
                )
                == 1
            )
            assert (
                int(
                    tx.execute(
                        "SELECT COUNT(*) AS n FROM source_credentials WHERE credential_id=?",
                        (f"srccred_tmdb.{user_b}",),
                    ).fetchone()["n"]
                )
                == 1
            )

        # SettingsService returns defaults for cleared keys and retained values for kept keys.
        ctx_a = app2.state.backend_services.identity.context_from_session(token_a)
        settings_snapshot = asyncio.run(
            SettingsService(app2.state.backend_services.repositories).get_settings(ctx_a)
        )
        assert settings_snapshot["settings"]["language"] == "en-US"
        assert settings_snapshot["settings"]["theme"] == "dark"
        assert settings_snapshot["settings"]["primary_color"] == "#ff0055"
        assert settings_snapshot["settings"]["timezone"] == "Asia/Shanghai"


def test_confirmation_token_security_matrix(tmp_path: Path) -> None:
    now = [datetime(2026, 12, 26, 12, 0, tzinfo=UTC)]
    app = create_app(config=_cloud_config(tmp_path))
    store = AccountLifecycleConfirmationStore(ttl_seconds=300, clock=lambda: now[0])
    app.state.account_lifecycle_confirmations = store

    with _proxy_client(app) as client:
        token_a1, _ = _register(client, "secalice")
        token_a2 = _login(client, "secalice")
        token_b, _ = _register(client, "secbob")

        # Wrong password rejected on confirm-action.
        bad_pw = client.post(
            "/api/v2/account/confirm-action",
            headers=_cookie_headers(token_a1),
            json={
                "action": "clear_data",
                "current_password": "WrongPassword1",
                "scope_version": ACCOUNT_LIFECYCLE_SCOPE_VERSION,
            },
        )
        assert bad_pw.status_code == 401
        assert bad_pw.json()["error"]["code"] == "invalid_credentials"

        # Stale scope rejected on confirm-action.
        stale_confirm = client.post(
            "/api/v2/account/confirm-action",
            headers=_cookie_headers(token_a1),
            json={
                "action": "clear_data",
                "current_password": "CorrectHorse1",
                "scope_version": "1999-01-01.old",
            },
        )
        assert stale_confirm.status_code == 409
        assert stale_confirm.json()["error"]["code"] == "lifecycle_scope_outdated"

        # Issue clear_data token bound to A session 1.
        clear_tok = _confirm_action(client, token_a1, action="clear_data")["confirmation_token"]
        # Store keeps ONLY SHA-256 digest, never raw token.
        assert clear_tok not in store._records

        # Cross-user rejected.
        cross_user = client.post(
            "/api/v2/account/clear-data",
            headers=_cookie_headers(token_b),
            json={
                "confirmation_token": clear_tok,
                "scope_version": ACCOUNT_LIFECYCLE_SCOPE_VERSION,
                "confirm_text": CLEAR_DATA_CONFIRM_TEXT,
            },
        )
        assert cross_user.status_code == 409
        assert cross_user.json()["error"]["code"] == "confirmation_invalid"

        # Cross-session (same user A, different session) rejected.
        cross_sess = client.post(
            "/api/v2/account/clear-data",
            headers=_cookie_headers(token_a2),
            json={
                "confirmation_token": clear_tok,
                "scope_version": ACCOUNT_LIFECYCLE_SCOPE_VERSION,
                "confirm_text": CLEAR_DATA_CONFIRM_TEXT,
            },
        )
        assert cross_sess.status_code == 409
        assert cross_sess.json()["error"]["code"] == "confirmation_invalid"

        # Wrong-action (clear_data token used on DELETE /api/v2/account) rejected.
        wrong_action = client.request(
            "DELETE",
            "/api/v2/account",
            headers=_cookie_headers(token_a1),
            json={
                "confirmation_token": clear_tok,
                "scope_version": ACCOUNT_LIFECYCLE_SCOPE_VERSION,
            },
        )
        assert wrong_action.status_code == 409
        assert wrong_action.json()["error"]["code"] == "confirmation_invalid"

        # Wrong confirm_text rejected without burning valid token.
        bad_text = client.post(
            "/api/v2/account/clear-data",
            headers=_cookie_headers(token_a1),
            json={
                "confirmation_token": clear_tok,
                "scope_version": ACCOUNT_LIFECYCLE_SCOPE_VERSION,
                "confirm_text": "错误口令",
            },
        )
        assert bad_text.status_code == 409
        assert bad_text.json()["error"]["code"] == "confirmation_invalid"

        # Stale scope on clear-data rejected without burning valid token.
        stale_exec = client.post(
            "/api/v2/account/clear-data",
            headers=_cookie_headers(token_a1),
            json={
                "confirmation_token": clear_tok,
                "scope_version": "1999-01-01.old",
                "confirm_text": CLEAR_DATA_CONFIRM_TEXT,
            },
        )
        assert stale_exec.status_code == 409
        assert stale_exec.json()["error"]["code"] == "lifecycle_scope_outdated"

        # Valid consume succeeds once.
        ok = client.post(
            "/api/v2/account/clear-data",
            headers=_cookie_headers(token_a1),
            json={
                "confirmation_token": clear_tok,
                "scope_version": ACCOUNT_LIFECYCLE_SCOPE_VERSION,
                "confirm_text": CLEAR_DATA_CONFIRM_TEXT,
            },
        )
        assert ok.status_code == 200, ok.text

        # Reuse rejected.
        reused = client.post(
            "/api/v2/account/clear-data",
            headers=_cookie_headers(token_a1),
            json={
                "confirmation_token": clear_tok,
                "scope_version": ACCOUNT_LIFECYCLE_SCOPE_VERSION,
                "confirm_text": CLEAR_DATA_CONFIRM_TEXT,
            },
        )
        assert reused.status_code == 409
        assert reused.json()["error"]["code"] == "confirmation_invalid"

        # Expired token rejected.
        exp_tok = _confirm_action(client, token_a1, action="clear_data")["confirmation_token"]
        now[0] = now[0] + timedelta(seconds=301)
        expired = client.post(
            "/api/v2/account/clear-data",
            headers=_cookie_headers(token_a1),
            json={
                "confirmation_token": exp_tok,
                "scope_version": ACCOUNT_LIFECYCLE_SCOPE_VERSION,
                "confirm_text": CLEAR_DATA_CONFIRM_TEXT,
            },
        )
        assert expired.status_code == 403
        assert expired.json()["error"]["code"] == "confirmation_expired"


def test_delete_account_two_step_and_cascades_grants_and_consents(tmp_path: Path) -> None:
    app = create_app(config=_cloud_config(tmp_path))
    with _proxy_client(app) as client:
        token_a, _ = _register(client, "delalice")
        token_b, _ = _register(client, "delbob")
        tenant_a, user_a = _user_id_for_session(app, token_a)
        tenant_b, user_b = _user_id_for_session(app, token_b)
        pub = _seed_public_media(app)
        _seed_user_data(
            app,
            tenant_id=tenant_a,
            user_id=user_a,
            label="delalice",
            public_media_id=pub,
            include_full_graph=True,
        )
        _seed_user_data(
            app,
            tenant_id=tenant_b,
            user_id=user_b,
            label="delbob",
            public_media_id=pub,
            include_full_graph=False,
        )

        # Cannot skip re-auth by omitting both password and confirmation_token.
        skip = client.request(
            "DELETE",
            "/api/v2/account",
            headers=_cookie_headers(token_a),
            json={"scope_version": ACCOUNT_LIFECYCLE_SCOPE_VERSION},
        )
        assert skip.status_code == 400

        del_tok = _confirm_action(client, token_a, action="delete_account")["confirmation_token"]

        # Supplying wrong current_password alongside valid confirmation_token rejects.
        bad_pw = client.request(
            "DELETE",
            "/api/v2/account",
            headers=_cookie_headers(token_a),
            json={
                "confirmation_token": del_tok,
                "scope_version": ACCOUNT_LIFECYCLE_SCOPE_VERSION,
                "current_password": "WrongPassword1",
            },
        )
        assert bad_pw.status_code == 401

        deleted = client.request(
            "DELETE",
            "/api/v2/account",
            headers=_cookie_headers(token_a),
            json={
                "confirmation_token": del_tok,
                "scope_version": ACCOUNT_LIFECYCLE_SCOPE_VERSION,
                "confirm_text": DELETE_ACCOUNT_CONFIRM_TEXT,
            },
        )
        assert deleted.status_code == 204, deleted.text
        assert client.get("/api/v2/me", headers=_cookie_headers(token_a)).status_code == 401
        assert client.get("/api/v2/me", headers=_cookie_headers(token_b)).status_code == 200

        with app.state.backend_services.repositories.transaction() as tx:
            assert tx.get_user_by_id(user_a) is None
            assert tx.list_legal_consents(user_a) == []
            assert (
                int(
                    tx.execute(
                        "SELECT COUNT(*) AS n FROM settings_edit_grants "
                        "WHERE tenant_id=? AND owner_ref=?",
                        (tenant_a, tx.executor.id_value(user_a)),
                    ).fetchone()["n"]
                )
                == 0
            )
            assert tx.get_user_by_id(user_b) is not None
            assert len(tx.list_legal_consents(user_b)) == 1
            assert (
                int(
                    tx.execute(
                        "SELECT COUNT(*) AS n FROM settings_edit_grants "
                        "WHERE tenant_id=? AND owner_ref=?",
                        (tenant_b, tx.executor.id_value(user_b)),
                    ).fetchone()["n"]
                )
                == 1
            )


def test_clear_data_reports_partial_cleanup_deferred_honestly(tmp_path: Path) -> None:
    from otakuneko_backend.composition import build_services

    config = _cloud_config(tmp_path)
    services = replace(build_services(config), attachments=_FakeAttachments(fail=True))
    app = create_app(config=config, services=services)
    with _proxy_client(app) as client:
        # Inject runtime fakes after Starlette lifespan completes.
        app.state.assist_store = _FakeAssistStore(fail=True)
        app.state.agent_composition = SimpleNamespace(
            sessions=_FakeSessions(busy=True),
            journal=None,
            catalog_store=None,
        )
        token_a, _ = _register(client, "partialalice")
        confirm = _confirm_action(client, token_a, action="clear_data")
        res = client.post(
            "/api/v2/account/clear-data",
            headers=_cookie_headers(token_a),
            json={
                "confirmation_token": confirm["confirmation_token"],
                "scope_version": confirm["scope_version"],
                "confirm_text": CLEAR_DATA_CONFIRM_TEXT,
            },
        )
        assert res.status_code == 200, res.text
        body = res.json()
        assert body["status"] == "partial_cleanup_deferred"
        assert body["steps"]["database"] == "completed"
        assert body["steps"]["attachments"] == "deferred"
        assert body["steps"]["sessions"] == "deferred"
        assert body["steps"]["assist_store"] == "deferred"
        assert set(body["deferred_steps"]) == {"attachments", "sessions", "assist_store"}
        # Must not leak exception internals or filesystem paths.
        assert "/var/private" not in res.text
        assert "disk offline" not in res.text
        assert "assist db error" not in res.text


def test_account_lifecycle_actions_never_exposed_as_ai_tools(tmp_path: Path) -> None:
    del tmp_path
    # Neither target may expose editable draft fields to AI.
    assert ALLOWED_OPEN_SETTINGS_TARGETS["account.clear_data"].allowed_draft_fields == ()
    assert ALLOWED_OPEN_SETTINGS_TARGETS["account.delete"].allowed_draft_fields == ()

    class _AllowAllInner:
        def authorize(
            self,
            _definition: CapabilityDefinition,
            _ctx: ExecutionContext,
            *,
            approved: bool = False,
            approval_bypassed: bool = False,
        ) -> PolicyDecision:
            del approved, approval_bypassed
            return PolicyDecision.allow()

    policy = SettingsToolPolicy(inner=_AllowAllInner(), grant_service=SimpleNamespace())
    ctx = ExecutionContext(
        principal_id="user-1",
        principal_kind="user",
        tenant_id="tenant-1",
        roles=frozenset(),
        scopes=frozenset({"settings.read", "settings.write", "identity.manage"}),
        run_id="run-1",
        trace_id="trace-1",
        session_id="sess-1",
        capability_allowlist=frozenset(
            {"account.delete", "account.clear_data", "settings.open", "settings.edit"}
        ),
        policy_version="test",
    )
    for capability_id, action_id in (
        ("account.delete", "delete_account"),
        ("account.clear_data", "clear_data"),
        ("account.clear_data", "clear_personal_data"),
    ):
        definition = replace(
            OPEN_SETTINGS_CAPABILITY,
            capability_id=capability_id,
            action_id=action_id,
        )
        decision = policy.authorize(definition, ctx, approved=True, approval_bypassed=True)
        assert decision.allowed is False
        assert decision.reason_code == "settings_save_tool_forbidden"


def test_account_lifecycle_routes_reject_local_mode_and_cross_origin(tmp_path: Path) -> None:
    from tests.backend.integration.test_http_media import _config

    local_app = create_app(config=_config(tmp_path / "local.sqlite3"))
    with TestClient(
        local_app,
        client=("127.0.0.1", 43120),
        base_url="http://127.0.0.1",
        headers={"Origin": "http://127.0.0.1"},
    ) as client:
        assert client.get("/api/v2/account/lifecycle-summary").status_code in {403, 404}
        assert client.post(
            "/api/v2/account/confirm-action",
            json={
                "action": "clear_data",
                "current_password": "CorrectHorse1",
                "scope_version": ACCOUNT_LIFECYCLE_SCOPE_VERSION,
            },
        ).status_code in {403, 404}
        assert client.post(
            "/api/v2/account/clear-data",
            json={
                "confirmation_token": "tok",
                "scope_version": ACCOUNT_LIFECYCLE_SCOPE_VERSION,
                "confirm_text": CLEAR_DATA_CONFIRM_TEXT,
            },
        ).status_code in {403, 404}

    cloud_app = create_app(config=_cloud_config(tmp_path / "cloud"))
    with TestClient(
        cloud_app,
        base_url="http://app.example.com",
        headers={
            "Origin": "https://evil.example.com",
            "X-Otakuneko-Proxy-Secret": _PROXY_SECRET,
        },
    ) as client:
        res = client.post(
            "/api/v2/account/confirm-action",
            json={
                "action": "clear_data",
                "current_password": "CorrectHorse1",
                "scope_version": ACCOUNT_LIFECYCLE_SCOPE_VERSION,
            },
        )
        assert res.status_code == 403
        assert res.json()["error"]["code"] == "csrf_rejected"
    assert _ORIGIN.startswith("https://")
