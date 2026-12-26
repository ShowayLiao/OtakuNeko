"""End-to-end backend wiring tests for open_settings / edit_settings in chat Runtime (ADR-0051)."""

from __future__ import annotations

import asyncio
import json
import time
from collections.abc import Callable
from dataclasses import replace
from pathlib import Path
from typing import Any

from starlette.testclient import TestClient
from tests.backend.integration.test_http_media import _config

from harness_adapters.fakes.models import fake_model_capabilities
from harness_core.contracts.context import SourceKind, TrustLabel
from harness_core.contracts.events import EventDurability, EventEnvelope, EventType
from harness_core.contracts.models import (
    DecisionKind,
    Disposition,
    FinalAnswer,
    FinishReason,
    ModelDecision,
    ModelRequest,
    ModelResponse,
    ModelUsage,
    ToolProposal,
)
from harness_core.contracts.tools import ToolErrorCategory, ToolInvocation, ToolResult, ToolStatus
from harness_core.ports.models import ModelGateway
from otakuneko_backend.browser_agent import (
    BROWSER_AGENT_PROFILE_ID,
    browser_agent_tool_grants,
    build_browser_agent,
)
from otakuneko_backend.composition import build_services
from otakuneko_backend.config import BackendConfig
from otakuneko_backend.http_api import create_app
from otakuneko_backend.settings_tool_bridge import (
    EDIT_SETTINGS_ACTION_ID,
    EDIT_SETTINGS_CAPABILITY_ID,
    OPEN_SETTINGS_ACTION_ID,
    OPEN_SETTINGS_CAPABILITY_ID,
    SETTINGS_TOOL_VERSION,
    SettingsToolPolicy,
    project_run_settings_actions,
)

_PROXY_SECRET = "synthetic-frontend-proxy-secret-with-32-bytes"
_CLOUD_ORIGIN = "https://app.example.com"
_CLOUD_PROXY_SECRET = "synthetic-cloud-proxy-secret-with-at-least-32-bytes"
_MODEL_CREDENTIAL = "SYNTHETIC_SETTINGS_CHAT_TEST_CREDENTIAL"
_MODEL_TARGET = {"name": "fixture-model", "endpoint": "https://provider.example/v1"}
_TERMINAL_STATUSES = frozenset({"succeeded", "failed", "cancelled", "timed_out"})


class _CallbackModel(ModelGateway):
    """Offline ModelGateway whose scripted turn can inspect the exact ModelRequest."""

    def __init__(self, handlers: list[Callable[[ModelRequest], ModelDecision]]) -> None:
        self._handlers = list(handlers)
        self._capabilities = replace(fake_model_capabilities(), supports_stream=False)
        self.requests: list[ModelRequest] = []

    @property
    def provider_id(self) -> str:
        return "settings-chat-test"

    @property
    def capabilities(self):  # type: ignore[override]
        return self._capabilities

    async def infer(self, request: ModelRequest) -> ModelResponse:
        self.requests.append(request)
        if not self._handlers:
            raise AssertionError("unexpected extra model call")
        decision = self._handlers.pop(0)(request)
        finish_reason = (
            FinishReason.TOOL_PROPOSALS
            if decision.kind is DecisionKind.INVOKE
            else FinishReason.STOP
        )
        return ModelResponse(
            model_call_id=request.model_call_id,
            provider_id="settings-chat-test",
            model_id="fixture-model",
            decision=decision,
            usage=ModelUsage(input_tokens=64, output_tokens=32),
            finish_reason=finish_reason,
        )


def _final_decision(text: str) -> ModelDecision:
    return ModelDecision(
        kind=DecisionKind.FINAL,
        final=FinalAnswer(disposition=Disposition.ANSWERED, content=text),
    )


def _agent_config(tmp_path: Path) -> BackendConfig:
    return replace(
        _config(tmp_path / "business.sqlite3"),
        agent_data_dir=tmp_path / "browser-agent",
        agent_model_endpoints=("https://provider.example/v1",),
        public_origin="https://localhost:3443",
        frontend_proxy_secret=_PROXY_SECRET,
        allow_local_auth_via_proxy=True,
    )


def _cloud_agent_config(tmp_path: Path) -> BackendConfig:
    return BackendConfig(
        database_backend="sqlite",
        sqlite_path=tmp_path / "cloud-business.sqlite3",
        agent_data_dir=tmp_path / "cloud-browser-agent",
        agent_model_endpoints=("https://provider.example/v1",),
        postgres_dsn=None,
        local_setup_secret=None,
        trusted_issuers=frozenset(),
        allow_remote_registration=True,
        deployment_mode="server_multi_user",
        public_origin=_CLOUD_ORIGIN,
        reverse_proxy_secret=_CLOUD_PROXY_SECRET,
        http_cursor_secret="test-only-http-cursor-secret-with-32-bytes",
    )


def _local_client(app: Any) -> TestClient:
    return TestClient(
        app,
        client=("127.0.0.1", 43120),
        base_url="https://localhost:3443",
        headers={
            "Origin": "https://localhost:3443",
            "X-OtakuNeko-Frontend-Proxy-Secret": _PROXY_SECRET,
            "X-Model-Credential": _MODEL_CREDENTIAL,
        },
    )


def _cloud_client(app: Any) -> TestClient:
    return TestClient(
        app,
        base_url=_CLOUD_ORIGIN,
        headers={
            "Origin": _CLOUD_ORIGIN,
            "X-Otakuneko-Proxy-Secret": _CLOUD_PROXY_SECRET,
            "X-Model-Credential": _MODEL_CREDENTIAL,
        },
    )


def _setup_owner(client: TestClient) -> None:
    response = client.post(
        "/api/v2/auth/setup",
        headers={"X-Local-Setup-Secret": "test-only-setup-secret"},
        json={"display_name": "Settings Chat Owner"},
    )
    assert response.status_code == 201, response.text


def _register_cloud_user(client: TestClient, username: str, password: str) -> None:
    legal = client.get("/api/v2/auth/legal")
    assert legal.status_code == 200, legal.text
    legal_body = legal.json()
    reg = client.post(
        "/api/v2/auth/register",
        json={
            "username": username,
            "password": password,
            "display_name": username,
            "legal_accepted": True,
            "terms_version": legal_body["terms_version"],
            "privacy_version": legal_body["privacy_version"],
        },
    )
    assert reg.status_code == 201, reg.text


def _create_session(client: TestClient, key: str) -> str:
    resp = client.post(
        "/api/v2/agent/sessions",
        headers={"Idempotency-Key": key},
        json={},
    )
    assert resp.status_code == 201, resp.text
    return str(resp.json()["session_id"])


def _start_run(
    client: TestClient,
    session_id: str,
    *,
    key: str,
    text: str,
    permission_mode: str = "manual",
) -> str:
    resp = client.post(
        f"/api/v2/agent/sessions/{session_id}/runs",
        headers={"Idempotency-Key": key},
        json={
            "schema_version": "1.0",
            "client_request_id": key,
            "input": {"text": text},
            "model": _MODEL_TARGET,
            "permission_mode": permission_mode,
        },
    )
    assert resp.status_code == 202, resp.text
    return str(resp.json()["run_id"])


def _wait_for_terminal(client: TestClient, session_id: str, run_id: str) -> dict[str, Any]:
    last: dict[str, Any] = {}
    for _ in range(2000):
        resp = client.get(f"/api/v2/agent/sessions/{session_id}/runs/{run_id}")
        assert resp.status_code == 200, resp.text
        last = resp.json()
        if last["status"] in _TERMINAL_STATUSES:
            return last
        time.sleep(0.01)
    raise AssertionError(f"run did not terminate: {last}")


def _extract_grants_from_request(request: ModelRequest) -> list[dict[str, Any]]:
    for message in request.messages:
        if (
            message.source.kind is SourceKind.CONTEXT_PROVIDER
            and message.source.ref_id == "settings_edit_grants"
        ):
            assert message.trust is TrustLabel.AUTHORIZED_DATA
            _, envelope_json = message.content.split("\n", 1)
            envelope = json.loads(envelope_json)
            content = envelope["content"]
            marker = "Grants="
            assert marker in content
            raw = content.split(marker, 1)[1]
            parsed = json.loads(raw)
            assert isinstance(parsed, list)
            return parsed
    return []


def test_build_browser_agent_wires_settings_bundle_policy_and_contributor(tmp_path: Path) -> None:
    config = _agent_config(tmp_path)
    services = build_services(config)
    model = _CallbackModel([lambda _req: _final_decision("ok")])
    composition = build_browser_agent(
        config,
        model=model,
        settings_grants=services.settings_grants,
    )
    assert composition is not None
    try:
        cap_ids = {entry.capability_id for entry in composition.tools.catalog.entries}
        action_ids = {entry.action_id for entry in composition.tools.catalog.entries}
        assert OPEN_SETTINGS_CAPABILITY_ID in cap_ids
        assert EDIT_SETTINGS_CAPABILITY_ID in cap_ids
        assert not (
            {
                "settings.save",
                "settings.apply",
                "settings.update",
                "settings.delete",
                "account.delete",
                "account.clear_data",
            }
            & cap_ids
        )
        assert not (
            {
                "save_settings",
                "apply_settings",
                "update_settings",
                "delete_settings",
                "delete_account",
                "clear_personal_data",
            }
            & action_ids
        )

        profile = composition.sessions._profile_registry.resolve_current(  # type: ignore[union-attr]
            BROWSER_AGENT_PROFILE_ID
        )
        assert {OPEN_SETTINGS_CAPABILITY_ID, EDIT_SETTINGS_CAPABILITY_ID} <= (
            profile.capability_allowlist
        )
        assert "context_provider" in profile.context_policy.source_allowlist

        grants_caps, grants_scopes = browser_agent_tool_grants(config, settings_enabled=True)
        assert {OPEN_SETTINGS_CAPABILITY_ID, EDIT_SETTINGS_CAPABILITY_ID} <= grants_caps
        assert {"settings.read", "settings.write"} <= grants_scopes

        # Policy chain must be wrapped by SettingsToolPolicy.
        executor = composition.runtime._tool_executor  # type: ignore[attr-defined]
        assert isinstance(executor._policy, SettingsToolPolicy)
    finally:
        composition.close()


def test_settings_chat_wiring_end_to_end_open_deny_grant_and_edit(tmp_path: Path) -> None:
    config = _agent_config(tmp_path)
    services = build_services(config)
    captured_edit_grants: list[dict[str, Any]] = []

    def _run1_open(_req: ModelRequest) -> ModelDecision:
        return ModelDecision(
            kind=DecisionKind.INVOKE,
            proposals=(
                ToolProposal(
                    proposal_id="call-open-1",
                    capability_id=OPEN_SETTINGS_CAPABILITY_ID,
                    capability_version=SETTINGS_TOOL_VERSION,
                    action_id=OPEN_SETTINGS_ACTION_ID,
                    arguments={
                        "target_id": "general.appearance",
                        "focus_section": "theme",
                    },
                ),
            ),
        )

    def _run2_unauthorized_edit(_req: ModelRequest) -> ModelDecision:
        return ModelDecision(
            kind=DecisionKind.INVOKE,
            proposals=(
                ToolProposal(
                    proposal_id="call-edit-unauth",
                    capability_id=EDIT_SETTINGS_CAPABILITY_ID,
                    capability_version=SETTINGS_TOOL_VERSION,
                    action_id=EDIT_SETTINGS_ACTION_ID,
                    arguments={
                        "card_id": "forged-card",
                        "draft_id": "forged-draft",
                        "expected_draft_version": 1,
                        "grant_id": "00000000-0000-4000-8000-000000000000",
                        "patch": {"appearance": "dark"},
                    },
                ),
            ),
        )

    def _run3_authorized_edit(req: ModelRequest) -> ModelDecision:
        grants = _extract_grants_from_request(req)
        assert len(grants) == 1
        grant = grants[0]
        captured_edit_grants.append(grant)
        return ModelDecision(
            kind=DecisionKind.INVOKE,
            proposals=(
                ToolProposal(
                    proposal_id="call-edit-auth",
                    capability_id=EDIT_SETTINGS_CAPABILITY_ID,
                    capability_version=SETTINGS_TOOL_VERSION,
                    action_id=EDIT_SETTINGS_ACTION_ID,
                    arguments={
                        "card_id": grant["card_id"],
                        "draft_id": grant["draft_id"],
                        "expected_draft_version": grant["expected_draft_version"],
                        "grant_id": grant["grant_id"],
                        "patch": {
                            "appearance": "dark",
                            "primary_color": "geekblue",
                        },
                    },
                ),
            ),
        )

    model = _CallbackModel(
        [
            # Run 1: open_settings -> final answer
            _run1_open,
            lambda _req: _final_decision("已为你打开外观与主题设置卡片。"),
            # Run 2: full_access without Grant -> edit_settings rejected -> final answer
            _run2_unauthorized_edit,
            lambda _req: _final_decision("目前没有临时编辑授权，无法修改草稿。"),
            # Run 3: with active Grant -> edit_settings succeeds -> final answer
            _run3_authorized_edit,
            lambda _req: _final_decision("已更新草稿为深色与极客蓝，请确认应用以保存。"),
        ]
    )

    app = create_app(config=config, services=services, agent_model=model)
    with _local_client(app) as client:
        _setup_owner(client)
        session_id = _create_session(client, "settings-wiring-sess-1")

        # ------------------------------------------------------------------
        # Run 1: model calls settings.open(target_id="general.appearance")
        # ------------------------------------------------------------------
        run1_id = _start_run(
            client,
            session_id,
            key="settings-run-1",
            text="帮我打开外观设置",
            permission_mode="manual",
        )
        run1_status = _wait_for_terminal(client, session_id, run1_id)
        assert run1_status["status"] == "succeeded"

        # Verify Run 1 model request exposed settings.open but NOT settings.edit,
        # and injected no grant fragment.
        run1_tools = {d.capability_id for d in model.requests[0].tool_definitions}
        assert OPEN_SETTINGS_CAPABILITY_ID in run1_tools
        assert EDIT_SETTINGS_CAPABILITY_ID not in run1_tools
        assert _extract_grants_from_request(model.requests[0]) == []

        # Zero writes to user_settings.
        with services.repositories.transaction() as tx:
            assert tx.execute("SELECT COUNT(*) AS n FROM user_settings").fetchone()["n"] == 0

        # Committed settings-actions projection returns the open action.
        actions1_resp = client.get(f"/api/v2/agent/runs/{run1_id}/settings-actions")
        assert actions1_resp.status_code == 200, actions1_resp.text
        assert actions1_resp.headers.get("cache-control") == "no-store"
        actions1_body = actions1_resp.json()
        assert actions1_body["run_id"] == run1_id
        assert actions1_body["session_id"] == session_id
        assert len(actions1_body["actions"]) == 1
        open_action = actions1_body["actions"][0]
        assert set(open_action) == {
            "invocation_id",
            "sequence",
            "kind",
            "card_id",
            "target_id",
            "focus_section",
            "route",
            "label",
            "allowed_draft_fields",
        }
        assert open_action["kind"] == "open"
        assert open_action["target_id"] == "general.appearance"
        assert open_action["focus_section"] == "theme"
        assert open_action["route"] == "/console/appearance"
        assert open_action["label"] == "外观与主题"
        assert open_action["allowed_draft_fields"] == ["appearance", "primary_color"]
        card_id = open_action["card_id"]
        assert isinstance(card_id, str) and card_id

        # ------------------------------------------------------------------
        # Run 2: full_access mode, NO Grant -> edit_settings deterministically denied
        # ------------------------------------------------------------------
        run2_id = _start_run(
            client,
            session_id,
            key="settings-run-2",
            text="直接改成深色主题",
            permission_mode="full_access",
        )
        run2_status = _wait_for_terminal(client, session_id, run2_id)
        assert run2_status["status"] == "succeeded"
        assert run2_status["permission_mode"] == "full_access"

        # Second call of Run 2 receives the deterministic policy denial observation.
        run2_tool_results = [
            msg.content
            for msg in model.requests[3].messages
            if msg.source.kind is SourceKind.TOOL_RESULT
        ]
        assert any("settings_edit_grant_required" in content for content in run2_tool_results), (
            run2_tool_results
        )

        actions2_resp = client.get(f"/api/v2/agent/runs/{run2_id}/settings-actions")
        assert actions2_resp.status_code == 200, actions2_resp.text
        assert actions2_resp.headers.get("cache-control") == "no-store"
        assert actions2_resp.json() == {
            "run_id": run2_id,
            "session_id": session_id,
            "actions": [],
        }

        with services.repositories.transaction() as tx:
            assert tx.execute("SELECT COUNT(*) AS n FROM user_settings").fetchone()["n"] == 0

        # ------------------------------------------------------------------
        # User issues Grant via POST /api/v2/settings/grants -> Run 3
        # ------------------------------------------------------------------
        grant_resp = client.post(
            "/api/v2/settings/grants",
            json={
                "session_id": session_id,
                "card_id": card_id,
                "draft_id": "draft-appearance-1",
                "target_id": "general.appearance",
                "allowed_fields": ["appearance", "primary_color"],
            },
        )
        assert grant_resp.status_code == 201, grant_resp.text
        issued_grant = grant_resp.json()["grant"]
        grant_id = issued_grant["grant_id"]
        assert issued_grant["draft_version"] == 1

        run3_id = _start_run(
            client,
            session_id,
            key="settings-run-3",
            text="帮我调成深色主题配极客蓝主色",
            permission_mode="manual",
        )
        run3_status = _wait_for_terminal(client, session_id, run3_id)
        assert run3_status["status"] == "succeeded", run3_status

        # Run 3 saw both settings.open and settings.edit, and received the exact grant metadata.
        run3_tools = {d.capability_id for d in model.requests[4].tool_definitions}
        assert {OPEN_SETTINGS_CAPABILITY_ID, EDIT_SETTINGS_CAPABILITY_ID} <= run3_tools
        assert len(captured_edit_grants) == 1
        assert captured_edit_grants[0] == {
            "grant_id": grant_id,
            "card_id": card_id,
            "draft_id": "draft-appearance-1",
            "target_id": "general.appearance",
            "allowed_fields": ["appearance", "primary_color"],
            "expected_draft_version": 1,
        }

        # Grant draft_version advanced to 2 in DB, while user_settings still has 0 writes.
        active_grant_resp = client.get(
            "/api/v2/settings/grants/active",
            params={"session_id": session_id, "card_id": card_id},
        )
        assert active_grant_resp.status_code == 200
        assert active_grant_resp.json()["grant"]["draft_version"] == 2
        with services.repositories.transaction() as tx:
            assert tx.execute("SELECT COUNT(*) AS n FROM user_settings").fetchone()["n"] == 0

        # Committed settings-actions projection returns the edit action with sanitized patch.
        actions3_resp = client.get(f"/api/v2/agent/runs/{run3_id}/settings-actions")
        assert actions3_resp.status_code == 200, actions3_resp.text
        assert actions3_resp.headers.get("cache-control") == "no-store"
        actions3_body = actions3_resp.json()
        assert actions3_body["run_id"] == run3_id
        assert actions3_body["session_id"] == session_id
        assert len(actions3_body["actions"]) == 1
        edit_action = actions3_body["actions"][0]
        assert set(edit_action) == {
            "invocation_id",
            "sequence",
            "kind",
            "grant_id",
            "card_id",
            "draft_id",
            "target_id",
            "draft_version",
            "patch",
        }
        assert edit_action["kind"] == "edit"
        assert edit_action["grant_id"] == grant_id
        assert edit_action["card_id"] == card_id
        assert edit_action["draft_id"] == "draft-appearance-1"
        assert edit_action["target_id"] == "general.appearance"
        assert edit_action["draft_version"] == 2
        assert edit_action["patch"] == {
            "appearance": "dark",
            "primary_color": "geekblue",
        }


def test_settings_actions_endpoint_denies_cross_account_and_unauthenticated_access(
    tmp_path: Path,
) -> None:
    model = _CallbackModel(
        [
            lambda _req: ModelDecision(
                kind=DecisionKind.INVOKE,
                proposals=(
                    ToolProposal(
                        proposal_id="call-open-alpha",
                        capability_id=OPEN_SETTINGS_CAPABILITY_ID,
                        capability_version=SETTINGS_TOOL_VERSION,
                        action_id=OPEN_SETTINGS_ACTION_ID,
                        arguments={"target_id": "general.appearance"},
                    ),
                ),
            ),
            lambda _req: _final_decision("opened"),
        ]
    )
    app = create_app(config=_cloud_agent_config(tmp_path), agent_model=model)

    with _cloud_client(app) as client_a:
        _register_cloud_user(client_a, "settings_alpha", "StrongPassword!123")
        session_a = _create_session(client_a, "alpha-sess-1")
        run_a = _start_run(client_a, session_a, key="alpha-run-1", text="open appearance")
        assert _wait_for_terminal(client_a, session_a, run_a)["status"] == "succeeded"

        own_resp = client_a.get(f"/api/v2/agent/runs/{run_a}/settings-actions")
        assert own_resp.status_code == 200
        assert len(own_resp.json()["actions"]) == 1

    # Unauthenticated caller is rejected with 401.
    with _cloud_client(app) as anon_client:
        anon_resp = anon_client.get(f"/api/v2/agent/runs/{run_a}/settings-actions")
        assert anon_resp.status_code == 401

    # Different authenticated user is rejected with 404 (matching GET /runs/{run_id}).
    with _cloud_client(app) as client_b:
        _register_cloud_user(client_b, "settings_beta", "StrongPassword!456")
        cross_resp = client_b.get(f"/api/v2/agent/runs/{run_a}/settings-actions")
        assert cross_resp.status_code == 404
        assert cross_resp.json()["error"]["code"] == "not_found"


def test_project_run_settings_actions_enforces_strict_whitelist_and_sequence_order() -> None:
    class _FakeJournal:
        def __init__(
            self,
            events: tuple[EventEnvelope, ...],
            invocations: dict[str, ToolInvocation],
            results: dict[str, ToolResult],
        ) -> None:
            self._events = events
            self._invocations = invocations
            self._results = results

        async def list_events(self, run_id: str, **_kwargs: Any) -> tuple[EventEnvelope, ...]:
            return tuple(e for e in self._events if e.run_id == run_id)

        async def load_invocation(self, invocation_id: str) -> ToolInvocation | None:
            return self._invocations.get(invocation_id)

        async def load_result(self, invocation_id: str) -> ToolResult | None:
            return self._results.get(invocation_id)

    def _inv(inv_id: str, cap_id: str, action_id: str, run_id: str = "run-proj") -> ToolInvocation:
        return ToolInvocation(
            invocation_id=inv_id,
            run_id=run_id,
            step_id="step-1",
            model_call_id="mc-1",
            capability_id=cap_id,
            capability_version=SETTINGS_TOOL_VERSION,
            action_id=action_id,
            arguments={},
            trusted_principal_id="u-1",
            trusted_tenant_id="local",
            trusted_scopes=frozenset({"settings.read", "settings.write"}),
            idempotency_key=f"idem-{inv_id}",
        )

    def _ev(seq: int, ev_type: EventType, inv_id: str) -> EventEnvelope:
        return EventEnvelope(
            event_id=f"ev-{seq}",
            run_id="run-proj",
            sequence=seq,
            event_type=ev_type,
            payload_type="tool_event",
            durability=EventDurability.DURABLE_FACT,
            occurred_at="2026-12-26T00:00:00Z",
            invocation_id=inv_id,
            payload={"invocation_id": inv_id},
        )

    invocations = {
        "inv-open": _inv("inv-open", OPEN_SETTINGS_CAPABILITY_ID, OPEN_SETTINGS_ACTION_ID),
        "inv-failed": _inv("inv-failed", EDIT_SETTINGS_CAPABILITY_ID, EDIT_SETTINGS_ACTION_ID),
        "inv-uncommitted": _inv(
            "inv-uncommitted", EDIT_SETTINGS_CAPABILITY_ID, EDIT_SETTINGS_ACTION_ID
        ),
        "inv-edit": _inv("inv-edit", EDIT_SETTINGS_CAPABILITY_ID, EDIT_SETTINGS_ACTION_ID),
    }
    results = {
        "inv-open": ToolResult(
            invocation_id="inv-open",
            status=ToolStatus.SUCCEEDED,
            attempt=1,
            output={
                "card_id": "card-1",
                "target_id": "general.appearance",
                "mode": "manual",
                "route": "/console/appearance",
                "label": "外观与主题",
                "allowed_draft_fields": ["appearance", "primary_color"],
                "unexpected_secret": "do-not-leak",
            },
        ),
        "inv-failed": ToolResult(
            invocation_id="inv-failed",
            status=ToolStatus.FAILED,
            attempt=1,
            error_category=ToolErrorCategory.AUTHORIZATION,
            error_code="grant_expired",
        ),
        "inv-uncommitted": ToolResult(
            invocation_id="inv-uncommitted",
            status=ToolStatus.SUCCEEDED,
            attempt=1,
            output={
                "grant_id": "g-uncommitted",
                "card_id": "card-1",
                "draft_id": "draft-1",
                "target_id": "general.appearance",
                "draft_version": 2,
                "patch": {"appearance": "dark"},
            },
        ),
        "inv-edit": ToolResult(
            invocation_id="inv-edit",
            status=ToolStatus.SUCCEEDED,
            attempt=1,
            output={
                "grant_id": "g-1",
                "card_id": "card-1",
                "draft_id": "draft-1",
                "target_id": "general.appearance",
                "draft_version": 2,
                "patch": {
                    "appearance": "dark",
                    "api_key": "synthetic-disallowed-value",
                },
                "extra_field": "drop-me",
            },
        ),
    }
    events = (
        _ev(1, EventType.TOOL_COMPLETED, "inv-open"),
        _ev(2, EventType.TOOL_FAILED, "inv-failed"),
        _ev(3, EventType.TOOL_INTENT, "inv-uncommitted"),
        _ev(4, EventType.TOOL_COMPLETED, "inv-edit"),
    )
    journal = _FakeJournal(events, invocations, results)

    actions = asyncio.run(project_run_settings_actions(journal, run_id="run-proj"))  # type: ignore[arg-type]
    assert len(actions) == 2
    assert actions[0] == {
        "invocation_id": "inv-open",
        "sequence": 1,
        "kind": "open",
        "card_id": "card-1",
        "target_id": "general.appearance",
        "focus_section": None,
        "route": "/console/appearance",
        "label": "外观与主题",
        "allowed_draft_fields": ["appearance", "primary_color"],
    }
    assert actions[1] == {
        "invocation_id": "inv-edit",
        "sequence": 4,
        "kind": "edit",
        "grant_id": "g-1",
        "card_id": "card-1",
        "draft_id": "draft-1",
        "target_id": "general.appearance",
        "draft_version": 2,
        "patch": {"appearance": "dark"},
    }
