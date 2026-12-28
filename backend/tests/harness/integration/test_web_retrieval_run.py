"""WEB-P2a: browser-Agent wiring for the web-retrieval capability.

Covers the Host composition into ``build_browser_agent`` without any network
access: the deployment switch, the per-Run consent resolver, the profile upper
bound, standard permission-mode routing, and the per-model-call
external-call quota enforced by ``WebRetrievalBudgetExecutor``.
"""

from __future__ import annotations

import asyncio
import json
from dataclasses import replace
from pathlib import Path

import httpx
import pytest
from tests.harness.batch02_support import make_run_request

from harness_adapters.fakes.models import ScriptedModel, ScriptedTurn, fake_model_capabilities
from harness_adapters.web_retrieval import (
    FETCH_PATH,
    SEARCH_PATH,
    WebRetrievalClient,
    WebRetrievalSettings,
)
from harness_application.identity import AuthenticatedIdentity
from harness_core.contracts.approval import ApprovalDecision, ApprovalStatus
from harness_core.contracts.execution import (
    ExecutionContext,
    PermissionMode,
    RunRequest,
    RunStatus,
)
from harness_core.contracts.models import (
    DecisionKind,
    Disposition,
    FinalAnswer,
    FinishReason,
    ModelDecision,
    ToolProposal,
)
from harness_core.contracts.tools import ToolErrorCategory, ToolStatus
from harness_core.contracts.web_retrieval import (
    WEB_CONFIRM_SCOPE,
    WEB_EXECUTE_SCOPE,
    WEB_RETRIEVAL_CAPABILITY_ID,
    WEB_RETRIEVAL_CAPABILITY_VERSION,
)
from harness_core.runtime.engine import RunOutcome
from harness_host.tool_composition import ComposedTools
from otakuneko_backend.browser_agent import BrowserAgentComposition, build_browser_agent
from otakuneko_backend.config import BackendConfig
from otakuneko_backend.web_retrieval_access import (
    WEB_RETRIEVAL_DISABLED_CODE,
    WEB_RETRIEVAL_NOT_AUTHORIZED_CODE,
    make_web_retrieval_run_scope_resolver,
    web_retrieval_unavailable_reason,
)

WEB_API_KEY = "synthetic-web-deployment-key"
WEB_ENV = "OTAKUNEKO_WEB_RETRIEVAL_API_KEY"
SEARCH_QUERY = "今天的公开资讯"
FETCH_TARGET = "https://example.com/news"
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
FETCH_PAYLOAD = {"title": "合成页面", "content": "公开正文内容"}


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


def _identity(
    *,
    principal_id: str = "user-1",
    web_retrieval: bool = True,
) -> AuthenticatedIdentity:
    """Identity as ``http_api`` derives it from ``browser_agent_tool_grants``."""

    capabilities = {"anime"}
    scopes = {"anime:read"}
    if web_retrieval:
        capabilities.add(WEB_RETRIEVAL_CAPABILITY_ID)
        scopes.update({WEB_EXECUTE_SCOPE, WEB_CONFIRM_SCOPE})
    return AuthenticatedIdentity(
        principal_id=principal_id,
        principal_kind="user",
        tenant_id="tenant-1",
        roles=frozenset({"user"}),
        scopes=frozenset(scopes),
        capability_allowlist=frozenset(capabilities),
        policy_version="policy-1",
    )


class _WebProvider:
    """MockTransport handler recording exact requests."""

    def __init__(self, *, fail_after_send: bool = False) -> None:
        self.requests: list[httpx.Request] = []
        self.bodies: list[dict[str, object]] = []
        self.fail_after_send = fail_after_send

    def handler(self, request: httpx.Request) -> httpx.Response:
        self.requests.append(request)
        body = json.loads(request.content or b"{}")
        assert isinstance(body, dict)
        self.bodies.append(body)
        if self.fail_after_send:
            raise httpx.ReadTimeout("synthetic lost response", request=request)
        if request.url.path == SEARCH_PATH:
            return httpx.Response(200, json=SEARCH_PAYLOAD)
        assert request.url.path == FETCH_PATH
        return httpx.Response(200, json=FETCH_PAYLOAD)


class _RateLimitedProvider(_WebProvider):
    def handler(self, request: httpx.Request) -> httpx.Response:
        self.requests.append(request)
        body = json.loads(request.content or b"{}")
        assert isinstance(body, dict)
        self.bodies.append(body)
        return httpx.Response(429, json={"error": "synthetic rate limit"})


def _client(provider: _WebProvider) -> WebRetrievalClient:
    settings = WebRetrievalSettings(api_key_resolver=lambda: WEB_API_KEY)
    transport = httpx.MockTransport(provider.handler)
    return WebRetrievalClient(settings, client=httpx.AsyncClient(transport=transport))


def _proposal(action_id: str) -> ToolProposal:
    arguments: dict[str, object] = (
        {"query": SEARCH_QUERY, "max_results": 3}
        if action_id == "search"
        else {"url": FETCH_TARGET}
    )
    return ToolProposal(
        proposal_id=f"proposal-web-{action_id}",
        capability_id=WEB_RETRIEVAL_CAPABILITY_ID,
        capability_version=WEB_RETRIEVAL_CAPABILITY_VERSION,
        action_id=action_id,
        arguments=arguments,
    )


def _model(*actions: str, review: str | None = None) -> ScriptedModel:
    turns: list[ScriptedTurn] = [
        ScriptedTurn(
            decision=ModelDecision(kind=DecisionKind.INVOKE, proposals=(_proposal(action),)),
            finish_reason=FinishReason.TOOL_PROPOSALS,
        )
        for action in actions
    ]
    if review is not None:
        turns.append(
            ScriptedTurn(
                decision=ModelDecision(
                    kind=DecisionKind.FINAL,
                    final=FinalAnswer(disposition=Disposition.ANSWERED, content=review),
                ),
                finish_reason=FinishReason.STOP,
            )
        )
    turns.append(
        ScriptedTurn(
            decision=ModelDecision(
                kind=DecisionKind.FINAL,
                final=FinalAnswer(disposition=Disposition.ANSWERED, content="完成"),
            ),
            finish_reason=FinishReason.STOP,
        )
    )
    return ScriptedModel(
        provider_id="web-integration-fake",
        model_id="web-integration-script",
        turns=tuple(turns),
        capabilities=fake_model_capabilities(),
    )


def _run_request(
    session_id: str,
    *,
    run_options: dict[str, object] | None = None,
    permission_mode: PermissionMode = PermissionMode.MANUAL,
    client_request_id: str = "web-run-1",
) -> RunRequest:
    request = make_run_request(session_id=session_id, client_request_id=client_request_id)
    return replace(
        request,
        agent_profile_ref="harness-browser-v1",
        permission_mode=permission_mode,
        run_options=run_options if run_options is not None else {},
    )


def _narrowed_context(
    config: BackendConfig,
    identity: AuthenticatedIdentity,
    request: RunRequest,
) -> ExecutionContext:
    """The trusted Run context after the Host's per-Run web-consent narrowing."""

    context = identity.execution_context(
        run_id="run-web-catalog",
        trace_id="trace-web-catalog",
        session_id=request.session_id,
    )
    return make_web_retrieval_run_scope_resolver(config)(context, request)


def _visible_web_actions(tools: ComposedTools, context: ExecutionContext) -> set[str]:
    return {
        projection.action_id
        for projection in tools.registry.list_visible(context)
        if projection.capability_id == WEB_RETRIEVAL_CAPABILITY_ID
    }


async def _composition(
    config: BackendConfig,
    *,
    actions: tuple[str, ...],
    provider: _WebProvider | None = None,
    model: ScriptedModel | None = None,
) -> BrowserAgentComposition:
    composition = build_browser_agent(
        config,
        model=model if model is not None else _model(*actions),
        web_retrieval_client=_client(provider if provider is not None else _WebProvider()),
    )
    assert composition is not None
    await composition.startup()
    return composition


async def _approve_until_settled(
    composition: BrowserAgentComposition,
    identity: AuthenticatedIdentity,
    request: RunRequest,
    outcome: RunOutcome,
) -> RunOutcome:
    approvals = 0
    while outcome.state.status is RunStatus.WAITING_APPROVAL:
        approval_id = outcome.state.pending_approval_ref
        assert approval_id is not None
        await composition.sessions.approve_run(
            identity,
            outcome.state.run_id,
            approval_id=approval_id,
            command_id=f"approve-web-{approvals}",
            expected_state_version=outcome.state.state_version,
            decision=ApprovalDecision.APPROVE,
        )
        approvals += 1
        outcome = await composition.sessions.resume_run(
            identity,
            outcome.state.run_id,
            request,
        )
    return outcome


def test_enabled_bundle_executes_search_and_fetch_after_human_confirmation(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv(WEB_ENV, WEB_API_KEY)
    provider = _WebProvider()

    async def scenario() -> None:
        config = _config(tmp_path)
        composition = await _composition(config, actions=("search", "fetch"), provider=provider)
        try:
            identity = _identity()
            ref = composition.sessions.create_session(identity)
            request = _run_request(
                ref.session_id,
                run_options={"web_retrieval": {"enabled": True, "confirm_each_call": True}},
            )
            narrowed = _narrowed_context(config, identity, request)
            assert _visible_web_actions(composition.tools, narrowed) == {"search", "fetch"}
            assert {WEB_EXECUTE_SCOPE, WEB_CONFIRM_SCOPE} <= narrowed.scopes
            waiting = await composition.sessions.run(identity, request)
            assert waiting.state.status is RunStatus.WAITING_APPROVAL
            assert provider.requests == []
            approval_id = waiting.state.pending_approval_ref
            assert approval_id is not None
            approval = await composition.journal.load_approval(approval_id)
            assert approval is not None
            assert approval.display_arguments["query"] == SEARCH_QUERY

            settled = await _approve_until_settled(composition, identity, request, waiting)
            assert settled.state.status is RunStatus.SUCCEEDED
            assert len(provider.requests) == 2
            assert [item.url.path for item in provider.requests] == [SEARCH_PATH, FETCH_PATH]
            assert provider.bodies[0] == {
                "query": SEARCH_QUERY,
                "count": 3,
                "need_content": False,
            }
            assert provider.bodies[1] == {"url": FETCH_TARGET}
            assert all(
                item.headers["Authorization"] == f"Bearer {WEB_API_KEY}"
                for item in provider.requests
            )
            persisted = await composition.journal.request_for_run(settled.state.run_id)
            assert persisted is not None
            assert persisted.run_options["web_retrieval"]["confirm_each_call"] is True
        finally:
            await composition.aclose()

    asyncio.run(scenario())


def test_rejected_human_confirmation_never_reaches_the_provider(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv(WEB_ENV, WEB_API_KEY)
    provider = _WebProvider()

    async def scenario() -> None:
        config = _config(tmp_path)
        composition = await _composition(config, actions=("search",), provider=provider)
        try:
            identity = _identity()
            ref = composition.sessions.create_session(identity)
            request = _run_request(
                ref.session_id,
                run_options={"web_retrieval": {"enabled": True, "confirm_each_call": True}},
            )
            waiting = await composition.sessions.run(identity, request)
            assert waiting.state.status is RunStatus.WAITING_APPROVAL
            assert provider.requests == []
            approval_id = waiting.state.pending_approval_ref
            assert approval_id is not None

            await composition.sessions.approve_run(
                identity,
                waiting.state.run_id,
                approval_id=approval_id,
                command_id="reject-web-0",
                expected_state_version=waiting.state.state_version,
                decision=ApprovalDecision.REJECT,
            )
            rejected = await composition.sessions.resume_run(
                identity, waiting.state.run_id, request
            )
            assert rejected.state.status is RunStatus.SUCCEEDED
            assert rejected.final_answer is not None
            events = await composition.journal.list_events(waiting.state.run_id)
            assert any(
                event.event_type == "tool.failed"
                and event.payload.get("status") == ToolStatus.REJECTED.value
                and event.payload.get("error_code") == "approval_rejected"
                for event in events
            )
            assert provider.requests == []
            approval = await composition.journal.load_approval(approval_id)
            assert approval is not None and approval.status is ApprovalStatus.REJECTED
        finally:
            await composition.aclose()

    asyncio.run(scenario())


def test_disabled_deployment_hides_the_capability_and_never_dispatches(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.delenv(WEB_ENV, raising=False)
    provider = _WebProvider()

    async def scenario() -> None:
        config = replace(_config(tmp_path), web_retrieval_allowed=False)
        composition = await _composition(config, actions=("search",), provider=provider)
        try:
            assert (
                composition.tools.registry.get(
                    WEB_RETRIEVAL_CAPABILITY_ID, WEB_RETRIEVAL_CAPABILITY_VERSION, "search"
                )
                is None
            )
            identity = _identity(web_retrieval=False)
            ref = composition.sessions.create_session(identity)
            request = _run_request(
                ref.session_id,
                run_options={"web_retrieval": {"enabled": True, "confirm_each_call": True}},
            )
            narrowed = _narrowed_context(config, identity, request)
            assert _visible_web_actions(composition.tools, narrowed) == set()
            outcome = await composition.sessions.run(identity, request)
            assert outcome.state.status is RunStatus.SUCCEEDED
            assert provider.requests == []
        finally:
            await composition.aclose()

    asyncio.run(scenario())


def test_missing_run_consent_never_reaches_the_provider(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv(WEB_ENV, WEB_API_KEY)
    provider = _WebProvider()

    async def scenario() -> None:
        config = _config(tmp_path)
        composition = await _composition(config, actions=("search",), provider=provider)
        try:
            identity = _identity()
            ref = composition.sessions.create_session(identity)
            request = _run_request(ref.session_id)
            narrowed = _narrowed_context(config, identity, request)
            assert _visible_web_actions(composition.tools, narrowed) == set()
            assert WEB_EXECUTE_SCOPE not in narrowed.scopes
            outcome = await composition.sessions.run(identity, request)
            assert outcome.state.status is RunStatus.SUCCEEDED
            assert provider.requests == []
        finally:
            await composition.aclose()

    asyncio.run(scenario())


def test_run_consent_narrows_capability_and_scopes(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv(WEB_ENV, WEB_API_KEY)
    config = _config(tmp_path)
    identity = _identity()

    def resolve(run_options: dict[str, object]) -> ExecutionContext:
        return _narrowed_context(
            config,
            identity,
            _run_request("session-catalog", run_options=run_options),
        )

    async def scenario() -> None:
        composition = await _composition(config, actions=(), provider=_WebProvider())
        try:
            assert _visible_web_actions(composition.tools, resolve({})) == set()

            confirmed = resolve({"web_retrieval": {"enabled": True, "confirm_each_call": True}})
            assert _visible_web_actions(composition.tools, confirmed) == {"search", "fetch"}
            assert {WEB_EXECUTE_SCOPE, WEB_CONFIRM_SCOPE} <= confirmed.scopes

            unconfirmed = resolve({"web_retrieval": {"enabled": True, "confirm_each_call": False}})
            assert _visible_web_actions(composition.tools, unconfirmed) == {"search", "fetch"}
            # WEB-R1: the legacy opt-out cannot downgrade confirmation; the Run
            # keeps both scopes so every invocation is still confirmed.
            assert WEB_EXECUTE_SCOPE in unconfirmed.scopes
            assert WEB_CONFIRM_SCOPE in unconfirmed.scopes
        finally:
            await composition.aclose()

    asyncio.run(scenario())


def test_unauthorized_principal_and_disabled_deployment_hide_web_tools(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv(WEB_ENV, WEB_API_KEY)
    intruder = _identity(principal_id="user-2")
    request = _run_request(
        "session-unauthorized",
        run_options={"web_retrieval": {"enabled": True, "confirm_each_call": True}},
    )

    async def scenario() -> None:
        config = _config(tmp_path)
        assert (
            web_retrieval_unavailable_reason(config, principal_id="user-2")
            == WEB_RETRIEVAL_NOT_AUTHORIZED_CODE
        )
        composition = await _composition(config, actions=(), provider=_WebProvider())
        try:
            assert (
                _visible_web_actions(
                    composition.tools, _narrowed_context(config, intruder, request)
                )
                == set()
            )
        finally:
            await composition.aclose()

        disabled = replace(config, web_retrieval_allowed=False)
        assert (
            web_retrieval_unavailable_reason(disabled, principal_id="user-1")
            == WEB_RETRIEVAL_DISABLED_CODE
        )
        off = await _composition(disabled, actions=(), provider=_WebProvider())
        try:
            narrowed = _narrowed_context(disabled, _identity(), request)
            assert _visible_web_actions(off.tools, narrowed) == set()
        finally:
            await off.aclose()

    asyncio.run(scenario())


@pytest.mark.parametrize(
    "mode", [PermissionMode.MANUAL, PermissionMode.AUTO, PermissionMode.FULL_ACCESS]
)
def test_legacy_flag_defers_to_run_permission_mode(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    mode: PermissionMode,
) -> None:
    monkeypatch.setenv(WEB_ENV, WEB_API_KEY)
    provider = _WebProvider()

    async def scenario() -> None:
        review = '{"decision":"approve"}' if mode is PermissionMode.AUTO else None
        model = _model("search", review=review)
        composition = await _composition(
            _config(tmp_path), actions=("search",), provider=provider, model=model
        )
        try:
            identity = _identity()
            ref = composition.sessions.create_session(identity)
            request = _run_request(
                ref.session_id,
                run_options={"web_retrieval": {"enabled": True, "confirm_each_call": True}},
                permission_mode=mode,
            )
            waiting = await composition.sessions.run(identity, request)
            if mode is not PermissionMode.MANUAL:
                if mode is PermissionMode.AUTO:
                    assert len(model.requests) == 3
                    assert not model.requests[1].tool_definitions
                else:
                    assert len(model.requests) == 2
                assert waiting.state.status is RunStatus.SUCCEEDED
                assert len(provider.requests) == 1
                return
            assert waiting.state.status is RunStatus.WAITING_APPROVAL, mode
            assert provider.requests == []
            settled = await _approve_until_settled(composition, identity, request, waiting)
            assert settled.state.status is RunStatus.SUCCEEDED
            assert len(provider.requests) == 1
        finally:
            await composition.aclose()

    asyncio.run(scenario())


def test_next_model_call_has_a_fresh_web_budget(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv(WEB_ENV, WEB_API_KEY)
    provider = _WebProvider()

    async def scenario() -> None:
        config = replace(_config(tmp_path), web_retrieval_max_calls_per_run=1)
        composition = await _composition(config, actions=("search", "search"), provider=provider)
        try:
            identity = _identity()
            ref = composition.sessions.create_session(identity)
            request = _run_request(
                ref.session_id,
                run_options={"web_retrieval": {"enabled": True, "confirm_each_call": True}},
            )
            waiting = await composition.sessions.run(identity, request)
            settled = await _approve_until_settled(composition, identity, request, waiting)
            assert settled.state.status is RunStatus.SUCCEEDED
            assert len(provider.requests) == 2
        finally:
            await composition.aclose()

    asyncio.run(scenario())


def test_rate_limit_is_a_definite_failure_without_entering_reconciliation(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """An explicit provider refusal is a resolved failure, not an unknown side effect.

    The sent Search receives HTTP 429: the Run keeps the concrete
    ``web_rate_limited`` failure, records that an external attempt started, and
    continues to the scripted final answer instead of waiting for reconciliation.
    """

    monkeypatch.setenv(WEB_ENV, WEB_API_KEY)
    provider = _RateLimitedProvider()

    async def scenario() -> None:
        config = replace(_config(tmp_path), web_retrieval_max_calls_per_run=1)
        composition = await _composition(config, actions=("search",), provider=provider)
        try:
            identity = _identity()
            ref = composition.sessions.create_session(identity)
            request = _run_request(
                ref.session_id,
                run_options={"web_retrieval": {"enabled": True}},
                permission_mode=PermissionMode.FULL_ACCESS,
            )
            outcome = await composition.sessions.run(identity, request)
            assert outcome.state.status is RunStatus.SUCCEEDED
            assert len(provider.requests) == 1

            events = await composition.journal.list_events(outcome.state.run_id)
            invocation_ids = [
                str(event.payload["invocation_id"])
                for event in events
                if event.event_type == "tool.intent"
            ]
            assert len(invocation_ids) == 1
            rate_limited = await composition.journal.load_result(invocation_ids[0])
            assert rate_limited is not None
            assert rate_limited.status is ToolStatus.FAILED
            assert rate_limited.error_category is ToolErrorCategory.PROVIDER_ERROR
            assert rate_limited.error_code == "web_rate_limited"
            assert rate_limited.effect_started is True
            assert rate_limited.explicit_rejection is True
            assert rate_limited.retryable is False
        finally:
            await composition.aclose()

    asyncio.run(scenario())


def test_quota_counts_only_attempts_that_started_an_effect(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """A locally rejected pre-send attempt must not consume the per-Run quota.

    The fetch is blocked by adapter validation before any provider call
    (``effect_started=false``), so the following search still has the full
    single-call budget and is the only request the mock provider sees.
    """

    monkeypatch.setenv(WEB_ENV, WEB_API_KEY)
    provider = _WebProvider()
    blocked_fetch = ToolProposal(
        proposal_id="proposal-web-fetch",
        capability_id=WEB_RETRIEVAL_CAPABILITY_ID,
        capability_version=WEB_RETRIEVAL_CAPABILITY_VERSION,
        action_id="fetch",
        arguments={"url": "http://127.0.0.1/private"},
    )
    search = _proposal("search")
    custom_model = ScriptedModel(
        provider_id="web-integration-fake",
        model_id="web-integration-script",
        turns=(
            ScriptedTurn(
                decision=ModelDecision(kind=DecisionKind.INVOKE, proposals=(blocked_fetch,)),
                finish_reason=FinishReason.TOOL_PROPOSALS,
            ),
            ScriptedTurn(
                decision=ModelDecision(kind=DecisionKind.INVOKE, proposals=(search,)),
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

    async def scenario() -> None:
        config = replace(_config(tmp_path), web_retrieval_max_calls_per_run=1)
        composition = await _composition(config, actions=(), provider=provider, model=custom_model)
        try:
            identity = _identity()
            ref = composition.sessions.create_session(identity)
            request = _run_request(
                ref.session_id,
                run_options={"web_retrieval": {"enabled": True, "confirm_each_call": True}},
            )
            waiting = await composition.sessions.run(identity, request)
            settled = await _approve_until_settled(composition, identity, request, waiting)
            assert settled.state.status is RunStatus.SUCCEEDED

            # Only the search reached the provider; the blocked fetch never did.
            assert len(provider.requests) == 1
            assert provider.requests[0].url.path == SEARCH_PATH

            intents = [
                event.payload["invocation_id"]
                for event in await composition.journal.list_events(settled.state.run_id)
                if event.event_type == "tool.intent"
            ]
            assert len(intents) == 2
            fetch_rejected = await composition.journal.load_result(intents[0])
            assert fetch_rejected is not None
            assert fetch_rejected.status is ToolStatus.FAILED
            assert fetch_rejected.error_code == "web_blocked_target"
            assert fetch_rejected.effect_started is False
            search_result = await composition.journal.load_result(intents[1])
            assert search_result is not None
            assert search_result.status is ToolStatus.SUCCEEDED
        finally:
            await composition.aclose()

    asyncio.run(scenario())
