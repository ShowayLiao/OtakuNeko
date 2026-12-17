"""WEB-P2a: unknown-outcome recovery never re-dispatches an external call.

A search whose response is lost after the request was written must surface as
``UNKNOWN_OUTCOME`` and suspend the Run in ``WAITING_RECONCILIATION``. A resume
attempt (before or after a Host restart) reports the reconciliation requirement
instead of re-sending the request, because the capability is ``EXTERNAL_SIDE_EFFECT``
+ ``NO_RETRY``.
"""

from __future__ import annotations

import asyncio
import contextlib
import json
from dataclasses import replace
from pathlib import Path
from typing import Any

import httpx
import pytest
from tests.harness.batch02_support import make_run_request

from harness_adapters.fakes.models import ScriptedModel, ScriptedTurn, fake_model_capabilities
from harness_adapters.web_retrieval import WebRetrievalClient, WebRetrievalSettings
from harness_application.identity import AuthenticatedIdentity
from harness_core.contracts.approval import ApprovalDecision, ApprovalStatus
from harness_core.contracts.execution import PermissionMode, RunRequest, RunStatus
from harness_core.contracts.models import (
    DecisionKind,
    Disposition,
    FinalAnswer,
    FinishReason,
    ModelDecision,
    ToolProposal,
)
from harness_core.contracts.tools import ToolStatus
from harness_core.contracts.web_retrieval import (
    WEB_CONFIRM_SCOPE,
    WEB_EXECUTE_SCOPE,
    WEB_RETRIEVAL_CAPABILITY_ID,
    WEB_RETRIEVAL_CAPABILITY_VERSION,
)
from harness_core.state.recovery import RecoveryError
from otakuneko_backend.browser_agent import BrowserAgentComposition, build_browser_agent
from otakuneko_backend.config import BackendConfig
from otakuneko_backend.web_retrieval_deployment import (
    WebRetrievalDeploymentService,
    load_web_retrieval_cipher,
    web_retrieval_owner,
)
from otakuneko_infrastructure.database import SqliteDatabase
from otakuneko_infrastructure.repository_sets import SqliteRepositorySet

WEB_API_KEY = "synthetic-web-deployment-key"
WEB_ENV = "OTAKUNEKO_WEB_RETRIEVAL_API_KEY"
SEARCH_QUERY = "今天的公开资讯"
SEARCH_PAYLOAD = {
    "results": [
        {
            "title": "合成资讯标题",
            "url": "https://example.com/news",
            "snippet": "合成摘要",
            "date": "2026-12-13T00:00:00Z",
        }
    ]
}


def _config(tmp_path: Path) -> BackendConfig:
    return BackendConfig(
        database_backend="sqlite",
        sqlite_path=tmp_path / "business.sqlite3",
        postgres_dsn=None,
        local_setup_secret="test-only-setup-secret",
        trusted_issuers=frozenset(),
        allow_remote_registration=False,
        http_cursor_secret="test-only-http-cursor-secret-with-32-bytes",
        agent_data_dir=tmp_path / "browser-agent",
        public_origin="http://127.0.0.1:18000",
        frontend_proxy_secret="test-only-frontend-proxy-secret-with-32-bytes",
        allow_local_auth_via_proxy=True,
        agent_model_endpoints=("https://provider.example/v1",),
        web_retrieval_allowed=True,
        web_retrieval_principals=frozenset({"user-1"}),
        web_retrieval_max_calls_per_run=5,
    )


def _identity() -> AuthenticatedIdentity:
    return AuthenticatedIdentity(
        principal_id="user-1",
        principal_kind="user",
        tenant_id="tenant-1",
        roles=frozenset({"user"}),
        scopes=frozenset({"anime:read", WEB_EXECUTE_SCOPE, WEB_CONFIRM_SCOPE}),
        capability_allowlist=frozenset({"anime", WEB_RETRIEVAL_CAPABILITY_ID}),
        policy_version="policy-1",
    )


class _LostResponseProvider:
    """MockTransport handler that always drops the response after sending."""

    def __init__(self) -> None:
        self.requests: list[httpx.Request] = []

    def handler(self, request: httpx.Request) -> httpx.Response:
        self.requests.append(request)
        assert json.loads(request.content)["query"] == SEARCH_QUERY
        raise httpx.ReadTimeout("synthetic lost response", request=request)


def _model() -> ScriptedModel:
    proposal = ToolProposal(
        proposal_id="proposal-web-search",
        capability_id=WEB_RETRIEVAL_CAPABILITY_ID,
        capability_version=WEB_RETRIEVAL_CAPABILITY_VERSION,
        action_id="search",
        arguments={"query": SEARCH_QUERY},
    )
    return ScriptedModel(
        provider_id="web-recovery-fake",
        model_id="web-recovery-script",
        turns=(
            ScriptedTurn(
                decision=ModelDecision(kind=DecisionKind.INVOKE, proposals=(proposal,)),
                finish_reason=FinishReason.TOOL_PROPOSALS,
            ),
            ScriptedTurn(
                decision=ModelDecision(
                    kind=DecisionKind.FINAL,
                    final=FinalAnswer(disposition=Disposition.ANSWERED, content="完成"),
                ),
                finish_reason=FinishReason.STOP,
            ),
        ),
        capabilities=fake_model_capabilities(),
    )


def _run_request(session_id: str) -> RunRequest:
    return replace(
        make_run_request(session_id=session_id, client_request_id="web-recovery-run"),
        agent_profile_ref="harness-browser-v1",
        permission_mode=PermissionMode.MANUAL,
        run_options={"web_retrieval": {"enabled": True, "confirm_each_call": True}},
    )


def _build(
    config: BackendConfig,
    provider: _LostResponseProvider,
    *,
    deployment_service: WebRetrievalDeploymentService | None = None,
) -> BrowserAgentComposition:
    settings = WebRetrievalSettings(api_key_resolver=lambda: WEB_API_KEY)
    client = WebRetrievalClient(
        settings,
        client=httpx.AsyncClient(transport=httpx.MockTransport(provider.handler)),
    )
    composition = build_browser_agent(
        config,
        model=_model(),
        web_retrieval_client=client,
        web_retrieval_deployments=deployment_service,
    )
    assert composition is not None
    return composition


def test_unknown_outcome_suspends_and_restart_does_not_redispatch(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv(WEB_ENV, WEB_API_KEY)
    provider = _LostResponseProvider()
    config = _config(tmp_path)
    identity = _identity()

    async def scenario() -> None:
        composition = _build(config, provider)
        await composition.startup()
        run_id: str
        try:
            ref = composition.sessions.create_session(identity)
            request = _run_request(ref.session_id)
            waiting = await composition.sessions.run(identity, request)
            assert waiting.state.status is RunStatus.WAITING_APPROVAL
            run_id = waiting.state.run_id
            approval_id = waiting.state.pending_approval_ref
            assert approval_id is not None
            await composition.sessions.approve_run(
                identity,
                run_id,
                approval_id=approval_id,
                command_id="approve-web-recovery",
                expected_state_version=waiting.state.state_version,
                decision=ApprovalDecision.APPROVE,
            )

            with pytest.raises(RecoveryError, match="requires reconciliation"):
                await composition.sessions.resume_run(identity, run_id, request)
            assert len(provider.requests) == 1

            state = await composition.journal.load_run(run_id)
            assert state is not None
            assert state.status is RunStatus.WAITING_RECONCILIATION
            assert state.pending_invocation_ref is not None
            invocation = await composition.journal.load_invocation(state.pending_invocation_ref)
            assert invocation is not None
            result = await composition.journal.load_result(invocation.invocation_id)
            assert result is not None
            assert result.status is ToolStatus.UNKNOWN_OUTCOME
            assert result.retryable is False
        finally:
            await composition.aclose()

        restarted = _build(config, provider)
        await restarted.startup()
        try:
            state = await restarted.journal.load_run(run_id)
            assert state is not None
            assert state.status is RunStatus.WAITING_RECONCILIATION
            with contextlib.suppress(RecoveryError):
                resumed = await restarted.sessions.resume_run(identity, run_id, request)
                assert resumed.state.status is RunStatus.WAITING_RECONCILIATION
            # The lost-response call must never be re-sent, even after a restart.
            assert len(provider.requests) == 1
            state = await restarted.journal.load_run(run_id)
            assert state is not None
            assert state.status is RunStatus.WAITING_RECONCILIATION
        finally:
            await restarted.aclose()

    asyncio.run(scenario())


class _SuccessfulProvider:
    """MockTransport handler for the restored deployment after resume."""

    def __init__(self) -> None:
        self.requests: list[httpx.Request] = []

    def handler(self, request: httpx.Request) -> httpx.Response:
        self.requests.append(request)
        assert json.loads(request.content)["query"] == SEARCH_QUERY
        return httpx.Response(200, json=SEARCH_PAYLOAD)


def _deployment_service(
    config: BackendConfig,
) -> tuple[WebRetrievalDeploymentService, Any, Any]:
    database = SqliteDatabase(config.sqlite_path)
    SqliteRepositorySet(database).migrate()
    service = WebRetrievalDeploymentService(
        database,
        cipher_factory=lambda: load_web_retrieval_cipher(config.agent_data_dir),
    )
    owner = web_retrieval_owner(
        tenant_id="tenant-1",
        principal_id="user-1",
        principal_kind="user",
        authorization_subject_ref=None,
        delegation_ref=None,
    )
    snapshot = service.configure(
        owner,
        action="save",
        api_key=WEB_API_KEY,
        expected_revision=0,
    )
    return service, owner, snapshot


def test_pausing_deployment_revokes_approved_invocation_and_resume_restores_new_runs(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """WEB-R1/02B: revoking the deployment after approval must not dispatch.

    The Run is suspended on the mandatory human confirmation. Pausing the owner's
    deployment re-narrows the trusted Run context on resume; the approved
    invocation must then terminate locally (no provider request), the old
    approval must be revoked, and resuming the deployment must let a *new* Run
    proceed while the old one stays terminal.
    """

    monkeypatch.delenv(WEB_ENV, raising=False)
    provider = _LostResponseProvider()
    config = _config(tmp_path)
    identity = _identity()
    service, owner, snapshot = _deployment_service(config)

    async def scenario() -> None:
        composition = _build(config, provider, deployment_service=service)
        await composition.startup()
        old_run_id: str
        old_approval_id: str
        try:
            ref = composition.sessions.create_session(identity)
            request = _run_request(ref.session_id)
            old_request = request
            waiting = await composition.sessions.run(identity, request)
            assert waiting.state.status is RunStatus.WAITING_APPROVAL
            old_run_id = waiting.state.run_id
            old_approval_id = waiting.state.pending_approval_ref or ""
            assert old_approval_id

            await composition.sessions.approve_run(
                identity,
                old_run_id,
                approval_id=old_approval_id,
                command_id="approve-before-revocation",
                expected_state_version=waiting.state.state_version,
                decision=ApprovalDecision.APPROVE,
            )

            # The user pauses (revokes) the deployment before the tool dispatched.
            paused = service.configure(owner, action="pause", expected_revision=snapshot.revision)
            assert paused.enabled is False

            revoked = await composition.sessions.resume_run(identity, old_run_id, request)
            assert revoked.state.status is RunStatus.FAILED
            assert revoked.state.terminal_error == "approval_authorization_revoked"
            assert provider.requests == []

            approval = await composition.journal.load_approval(old_approval_id)
            assert approval is not None
            assert approval.status is ApprovalStatus.REVOKED

            invocation = await composition.journal.load_invocation(approval.invocation_id)
            assert invocation is not None
            # The invocation must not have been dispatched: the provider saw no
            # request above. Contract 11.3 also requires the runtime to persist a
            # local REJECTED/AUTHORIZATION result (effect_started=false).
            result = await composition.journal.load_result(invocation.invocation_id)
            assert result is not None
            assert result.status is ToolStatus.REJECTED
            assert result.error_code == "approval_authorization_revoked"
            assert result.effect_started is False
        finally:
            await composition.aclose()

        resumed = service.configure(
            owner,
            action="resume",
            expected_revision=snapshot.revision + 1,
        )
        assert resumed.enabled is True

        restored_provider = _SuccessfulProvider()
        restored = _build(config, restored_provider, deployment_service=service)
        await restored.startup()
        try:
            ref = restored.sessions.create_session(identity)
            request = _run_request(ref.session_id)
            outcome = await restored.sessions.run(identity, request)
            assert outcome.state.status is RunStatus.WAITING_APPROVAL
            approvals = 0
            while outcome.state.status is RunStatus.WAITING_APPROVAL:
                approval_id = outcome.state.pending_approval_ref
                assert approval_id is not None
                await restored.sessions.approve_run(
                    identity,
                    outcome.state.run_id,
                    approval_id=approval_id,
                    command_id=f"approve-restored-{approvals}",
                    expected_state_version=outcome.state.state_version,
                    decision=ApprovalDecision.APPROVE,
                )
                approvals += 1
                outcome = await restored.sessions.resume_run(
                    identity,
                    outcome.state.run_id,
                    request,
                )
            assert outcome.state.status is RunStatus.SUCCEEDED
            assert len(restored_provider.requests) == 1

            # The old, revoked approval can never revive: the old Run stays
            # terminal and re-resuming it dispatches nothing.
            old_state = await restored.journal.load_run(old_run_id)
            assert old_state is not None
            assert old_state.status is RunStatus.FAILED
            old_approval = await restored.journal.load_approval(old_approval_id)
            assert old_approval is not None
            assert old_approval.status is ApprovalStatus.REVOKED
            terminal = await restored.sessions.resume_run(identity, old_run_id, old_request)
            assert terminal.state.status is RunStatus.FAILED
            assert len(restored_provider.requests) == 1
        finally:
            await restored.aclose()

    asyncio.run(scenario())
