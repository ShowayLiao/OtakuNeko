"""WEB-R1 acceptance: the real frontend HTTP configuration drives a real Run.

Chain covered end to end, from a fresh empty install, without pre-seeding
environment variables and without mocking the configuration path:

1. ``GET /api/v2/agent/web-retrieval/config`` reports unconfigured;
2. ``PATCH .../web-retrieval/config`` saves a provider Key into encrypted
   storage and applies the user's parameters immediately (no restart);
3. the very next Run, created through the same HTTP API, acquires the web
   capability and (after the always-forced human approval) makes exactly one
   outbound call carrying the saved Key;
4. the transcript projects the verified source citation for the chat answer;
5. ``pause`` blocks the next Run, ``save`` with a rotated Key resumes with the
   new Key, and ``remove`` returns the deployment to unconfigured.

The model is scripted and the provider is a MockTransport, so no network, no
real Key, and no paid provider are used. Everything else is real: the business
SQLite database, the encrypted credential table, the deployment service, the
default browser-agent composition with the web tool bundle, the engine approval
lifecycle, the journal, the run scope resolver, and the transcript projection.

The scenario runs in one asyncio loop through httpx's ASGI transport because the
synchronous SQLite adapters are thread-affine; building and using them inside a
single event-loop thread keeps production code untouched.
"""

from __future__ import annotations

import asyncio
import contextlib
import json
import re
import time
from dataclasses import replace
from pathlib import Path
from typing import Any

import httpx
import pytest
from tests.harness.integration.test_web_retrieval_run import (
    FETCH_PATH,
    SEARCH_PATH,
    _config,
    _proposal,
)

from harness_adapters.fakes.models import (
    ScriptedModel,
    ScriptedTurn,
    fake_model_capabilities,
)
from harness_adapters.web_retrieval import (
    WebRetrievalClient,
    WebRetrievalSettings,
)
from harness_adapters.web_retrieval import (
    build_web_retrieval_executor as build_executor,
)
from harness_core.contracts.models import (
    DecisionKind,
    Disposition,
    FinalAnswer,
    FinishReason,
    ModelDecision,
    ModelResponse,
)
from otakuneko_backend import browser_agent as browser_agent_module
from otakuneko_backend.composition import build_services
from otakuneko_backend.http_api import create_app

_SETUP_SECRET = "test-only-setup-secret"
_PROXY_SECRET = "test-only-frontend-proxy-secret-with-32-bytes"
_BASE_URL = "https://localhost:3443"
_API_KEY_A = "sk-test-deployment-key-aaaa"
_API_KEY_B = "sk-test-deployment-key-bbbb"
_MODEL_CREDENTIAL = "synthetic-acceptance-credential"
_SEARCH_PAYLOAD = {
    "results": [
        {
            "title": "Synthetic retrieval result",
            "url": "https://example.com/news",
            "snippet": "Synthetic snippet",
            "date": "2026-12-13T00:00:00Z",
        }
    ]
}
_FETCH_PAYLOAD = {"title": "Synthetic page", "content": "Public body"}


_SOURCE_ID = re.compile(r"web-[0-9a-f]{16}")


class _CitationModel(ScriptedModel):
    """Scripted model whose final answer cites the returned source_id token.

    The short ``source_id`` only exists after the provider response is
    committed, so the scripted final answer echoes the token found in the tool
    message. The server still derives URL and title from the ToolResult, which
    is exactly the WEB-P4 trust boundary this scenario exercises.
    """

    async def infer(self, request) -> ModelResponse:
        response = await super().infer(request)
        if response.decision.kind is not DecisionKind.FINAL:
            return response
        final = response.decision.final
        assert final is not None
        tokens = [
            token
            for message in request.messages
            for token in _SOURCE_ID.findall(message.content or "")
        ]
        if not tokens:
            return response
        return replace(
            response,
            decision=ModelDecision(
                kind=DecisionKind.FINAL,
                final=FinalAnswer(
                    disposition=final.disposition,
                    content=f"已根据检索结果整理：[{tokens[-1]}]",
                ),
            ),
        )


def _acceptance_model() -> ScriptedModel:
    turns = (
        ScriptedTurn(
            decision=ModelDecision(kind=DecisionKind.INVOKE, proposals=(_proposal("search"),)),
            finish_reason=FinishReason.TOOL_PROPOSALS,
        ),
        ScriptedTurn(
            decision=ModelDecision(
                kind=DecisionKind.FINAL,
                final=FinalAnswer(disposition=Disposition.ANSWERED, content="完成"),
            ),
            finish_reason=FinishReason.STOP,
        ),
    )
    return _CitationModel(
        provider_id="web-integration-fake",
        model_id="web-integration-script",
        turns=turns,
        capabilities=fake_model_capabilities(),
        per_run=True,
    )


class _AcceptanceProvider:
    """Mock provider that records the exact requests and credentials it sees."""

    def __init__(self) -> None:
        self.requests: list[httpx.Request] = []
        self.authorizations: list[str] = []

    def handler(self, request: httpx.Request) -> httpx.Response:
        self.requests.append(request)
        self.authorizations.append(request.headers.get("authorization", ""))
        body = json.loads(request.content or b"{}")
        assert isinstance(body, dict)
        if request.url.path == SEARCH_PATH:
            return httpx.Response(200, json=_SEARCH_PAYLOAD)
        assert request.url.path == FETCH_PATH
        return httpx.Response(200, json=_FETCH_PAYLOAD)


def _acceptance_config(tmp_path: Path):
    # The acceptance path must not depend on deployment environment variables:
    # the local owner is authorized by the persisted configuration alone.
    return replace(
        _config(tmp_path),
        web_retrieval_principals=frozenset(),
        public_origin=_BASE_URL,
        frontend_proxy_secret=_PROXY_SECRET,
        allow_local_auth_via_proxy=True,
    )


def _client(app) -> httpx.AsyncClient:
    return httpx.AsyncClient(
        transport=httpx.ASGITransport(app=app),
        base_url=_BASE_URL,
        headers={
            "Origin": _BASE_URL,
            "X-OtakuNeko-Frontend-Proxy-Secret": _PROXY_SECRET,
            "X-Model-Credential": _MODEL_CREDENTIAL,
        },
    )


async def _wait_for_status(
    client: httpx.AsyncClient,
    session_id: str,
    run_id: str,
    expected: set[str],
    *,
    timeout: float = 20.0,
) -> dict[str, Any]:
    deadline = time.monotonic() + timeout
    last: dict[str, Any] = {}
    while time.monotonic() < deadline:
        response = await client.get(f"/api/v2/agent/sessions/{session_id}/runs/{run_id}")
        assert response.status_code == 200, response.text
        last = response.json()
        if last["status"] in expected:
            return last
        if last["status"] in {"failed", "cancelled"}:
            raise AssertionError(f"unexpected terminal status: {last}")
        await asyncio.sleep(0.05)
    raise AssertionError(f"run did not reach {expected}: {last}")


async def _approve(
    client: httpx.AsyncClient, session_id: str, run_id: str, status: dict[str, Any]
) -> None:
    approval_id = status["pending_approval_ref"]
    command_id = f"web-r1-accept-{approval_id}"
    response = await client.post(
        f"/api/v2/agent/sessions/{session_id}/runs/{run_id}/approvals/{approval_id}",
        headers={"Idempotency-Key": command_id},
        json={
            "schema_version": "1.0",
            "command_id": command_id,
            "expected_state_version": status["state_version"],
            "decision": "approve",
        },
    )
    assert response.status_code == 200, response.text


async def _resume(
    client: httpx.AsyncClient, session_id: str, run_id: str, status: dict[str, Any]
) -> None:
    command_id = f"web-r1-resume-{run_id}-{status['state_version']}"
    response = await client.post(
        f"/api/v2/agent/sessions/{session_id}/runs/{run_id}/resume",
        headers={"Idempotency-Key": command_id},
        json={
            "schema_version": "1.0",
            "command_id": command_id,
            "expected_state_version": status["state_version"],
            "model": {"name": "scripted-web", "endpoint": "https://provider.example/v1"},
        },
    )
    assert response.status_code in {200, 202}, response.text


async def _status(client: httpx.AsyncClient, session_id: str, run_id: str) -> dict[str, Any]:
    response = await client.get(f"/api/v2/agent/sessions/{session_id}/runs/{run_id}")
    assert response.status_code == 200, response.text
    return response.json()


async def _create_session(client: httpx.AsyncClient, key: str) -> str:
    created = await client.post(
        "/api/v2/agent/sessions",
        headers={"Idempotency-Key": f"session-{key}"},
        json={},
    )
    assert created.status_code == 201, created.text
    return created.json()["session_id"]


def _run_body(request_id: str, text: str) -> dict[str, Any]:
    return {
        "schema_version": "1.0",
        "client_request_id": request_id,
        "input": {"text": text},
        "model": {"name": "scripted-web", "endpoint": "https://provider.example/v1"},
        "permission_mode": "manual",
        "web_retrieval": {"enabled": True},
    }


async def _run_with_web(
    client: httpx.AsyncClient, *, request_id: str, text: str
) -> tuple[str, str]:
    session_id = await _create_session(client, request_id)
    accepted = await client.post(
        f"/api/v2/agent/sessions/{session_id}/runs",
        headers={"Idempotency-Key": request_id},
        json=_run_body(request_id, text),
    )
    assert accepted.status_code == 202, accepted.text
    return session_id, accepted.json()["run_id"]


async def _scenario(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    import os

    os.environ.pop("OTAKUNEKO_WEB_RETRIEVAL_API_KEY", None)
    config = _acceptance_config(tmp_path)
    provider = _AcceptanceProvider()
    mock_client = WebRetrievalClient(
        WebRetrievalSettings(api_key_resolver=lambda: None),
        client=httpx.AsyncClient(transport=httpx.MockTransport(provider.handler)),
    )

    def _executor_factory(settings, *, client=None, **kwargs):
        # The default composition must build the production executor; only its
        # transport is replaced so outbound calls stay offline and countable.
        return build_executor(settings, client=mock_client, **kwargs)

    monkeypatch.setattr(browser_agent_module, "build_web_retrieval_executor", _executor_factory)
    services = build_services(config)
    app = create_app(
        config=config,
        services=services,
        agent_model=_acceptance_model(),
        agent_writes_enabled=True,
    )
    try:
        async with app.router.lifespan_context(app), _client(app) as client:
            owner = await client.post(
                "/api/v2/auth/setup",
                headers={"X-Local-Setup-Secret": _SETUP_SECRET},
                json={"display_name": "Synthetic Owner"},
            )
            assert owner.status_code == 201, owner.text

            # --- F01/F02: an empty install reports unconfigured, no key leaked.
            initial = await client.get("/api/v2/agent/web-retrieval/config")
            assert initial.status_code == 200, initial.text
            payload = initial.json()
            assert payload["schema_version"] == "2.0"
            view = payload["deployment"]
            assert view["available"] is False
            assert view["configured"] is False
            assert view["unavailable_reason"] == "web_retrieval_unconfigured"
            assert _API_KEY_A not in initial.text

            # --- F02/F04: save a key and tuned parameters through PATCH. The real
            # settings page sends the view's current revision, which is null for
            # an unconfigured deployment; the server must treat it as revision 0.
            assert view["revision"] is None
            saved = await client.patch(
                "/api/v2/agent/web-retrieval/config",
                json={
                    "action": "save",
                    "api_key": _API_KEY_A,
                    "expected_revision": view["revision"],
                    "parameters": {
                        "max_calls_per_run": 3,
                        "max_fetch_urls_per_run": 2,
                        "max_response_bytes": 65536,
                        "search_timeout_seconds": 15,
                        "fetch_timeout_seconds": 20,
                        "default_search_results": 3,
                    },
                },
            )
            assert saved.status_code == 200, saved.text
            assert _API_KEY_A not in saved.text
            saved_view = saved.json()["deployment"]
            assert saved_view["parameters"]["max_response_bytes"] == 65536
            assert saved_view["available"] is True
            assert saved_view["configured"] is True
            assert saved_view["enabled"] is True
            assert saved_view["revision"] == 1
            assert saved_view["parameters"]["default_search_results"] == 3
            assert saved_view["parameters"]["max_calls_per_run"] == 3

            # A stale tab that still observed "never configured" must conflict
            # instead of overwriting the deployment saved above.
            stale = await client.patch(
                "/api/v2/agent/web-retrieval/config",
                json={"action": "pause", "expected_revision": None},
            )
            assert stale.status_code == 409, stale.text
            assert "revision_mismatch" in stale.text

            # --- F03: the very next Run uses the saved key (no restart/env).
            session_id, run_id = await _run_with_web(
                client, request_id="web-r1-run-a", text="search the public news"
            )
            waiting = await _wait_for_status(client, session_id, run_id, {"waiting_approval"})
            assert provider.requests == []  # forced approval gates the call
            await _approve(client, session_id, run_id, waiting)
            after_approval = await _status(client, session_id, run_id)
            assert after_approval["status"] == "waiting_approval"
            await _resume(client, session_id, run_id, after_approval)
            finished = await _wait_for_status(client, session_id, run_id, {"succeeded"})
            assert finished["status"] == "succeeded"
            assert len(provider.requests) == 1
            assert provider.authorizations == [f"Bearer {_API_KEY_A}"]
            latest = await client.get("/api/v2/agent/web-retrieval/config")
            assert latest.json()["deployment"]["last_outcome"] == {"status": "succeeded"}
            transcript = await client.get(f"/api/v2/agent/sessions/{session_id}/transcript")
            assert transcript.status_code == 200, transcript.text
            replies = [
                item
                for item in transcript.json()["entries"]
                if item["role"] == "assistant" and item["run_id"] == run_id
            ]
            assert replies and replies[0].get("citations")
            assert replies[0]["citations"][0]["url"] == "https://example.com/news"

            # --- F05: pause blocks the next Run's capability acquisition.
            paused = await client.patch(
                "/api/v2/agent/web-retrieval/config",
                json={"action": "pause", "expected_revision": 1},
            )
            assert paused.status_code == 200, paused.text
            paused_view = paused.json()["deployment"]
            assert paused_view["paused"] is True
            assert len(provider.requests) == 1  # still no new outbound call
            blocked_session = await _create_session(client, "paused")
            rejected = await client.post(
                f"/api/v2/agent/sessions/{blocked_session}/runs",
                headers={"Idempotency-Key": "web-r1-run-paused"},
                json=_run_body("web-r1-run-paused", "should not run"),
            )
            assert rejected.status_code == 403, rejected.text
            assert rejected.json()["error"]["code"] == "web_retrieval_paused"

            # --- F05: a paused deployment must not be re-enabled by a save.
            save_while_paused = await client.patch(
                "/api/v2/agent/web-retrieval/config",
                json={
                    "action": "save",
                    "api_key": _API_KEY_B,
                    "expected_revision": paused_view["revision"],
                },
            )
            assert save_while_paused.status_code == 409, save_while_paused.text
            assert save_while_paused.json()["error"]["code"] == "web_retrieval_paused"

            # --- F05: resume, then rotate the Key on the live deployment.
            resumed = await client.patch(
                "/api/v2/agent/web-retrieval/config",
                json={
                    "action": "resume",
                    "expected_revision": paused_view["revision"],
                },
            )
            assert resumed.status_code == 200, resumed.text
            resumed_view = resumed.json()["deployment"]
            assert resumed_view["enabled"] is True
            assert resumed_view["paused"] is False
            rotated = await client.patch(
                "/api/v2/agent/web-retrieval/config",
                json={
                    "action": "replace_key",
                    "api_key": _API_KEY_B,
                    "expected_revision": resumed_view["revision"],
                },
            )
            assert rotated.status_code == 200, rotated.text
            rotated_view = rotated.json()["deployment"]
            assert rotated_view["configured"] is True
            session_b, run_b = await _run_with_web(
                client, request_id="web-r1-run-b", text="search again"
            )
            waiting_b = await _wait_for_status(client, session_b, run_b, {"waiting_approval"})
            await _approve(client, session_b, run_b, waiting_b)
            after_approval_b = await _status(client, session_b, run_b)
            assert after_approval_b["status"] == "waiting_approval"
            await _resume(client, session_b, run_b, after_approval_b)
            await _wait_for_status(client, session_b, run_b, {"succeeded"})
            assert len(provider.requests) == 2
            assert provider.authorizations[-1] == f"Bearer {_API_KEY_B}"

            # --- F05: removing the key returns to unconfigured, no key leaked.
            removed = await client.patch(
                "/api/v2/agent/web-retrieval/config",
                json={"action": "remove", "expected_revision": rotated_view["revision"]},
            )
            assert removed.status_code == 200, removed.text
            removed_view = removed.json()["deployment"]
            assert removed_view["configured"] is False
            assert removed_view["available"] is False
            assert _API_KEY_A not in removed.text
            assert _API_KEY_B not in removed.text
    finally:
        with contextlib.suppress(Exception):
            await mock_client.aclose()


def test_http_save_enable_run_rotate_pause_remove_without_environment(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    asyncio.run(_scenario(tmp_path, monkeypatch))


def test_transcript_reports_unresolved_citations_without_any_valid_source(
    tmp_path: Path,
) -> None:
    fabricated = "web-ffffffffffffffff"
    model = ScriptedModel(
        provider_id="web-r1-unresolved-citations",
        model_id="scripted-web",
        turns=(
            ScriptedTurn(
                decision=ModelDecision(
                    kind=DecisionKind.FINAL,
                    final=FinalAnswer(
                        disposition=Disposition.ANSWERED,
                        content=f"只引用了无法核实的来源 {fabricated}。",
                    ),
                ),
                finish_reason=FinishReason.STOP,
            ),
        ),
        capabilities=fake_model_capabilities(),
        per_run=True,
    )
    app = create_app(
        config=_acceptance_config(tmp_path),
        agent_model=model,
        agent_writes_enabled=True,
    )

    async def scenario() -> None:
        async with app.router.lifespan_context(app), _client(app) as client:
            owner = await client.post(
                "/api/v2/auth/setup",
                headers={"X-Local-Setup-Secret": _SETUP_SECRET},
                json={"display_name": "Synthetic Owner"},
            )
            assert owner.status_code == 201, owner.text
            session_id = await _create_session(client, "unresolved-only")
            accepted = await client.post(
                f"/api/v2/agent/sessions/{session_id}/runs",
                headers={"Idempotency-Key": "unresolved-only-run"},
                json={
                    "schema_version": "1.0",
                    "client_request_id": "unresolved-only-run",
                    "input": {"text": "回答并引用来源"},
                    "model": {
                        "name": "scripted-web",
                        "endpoint": "https://provider.example/v1",
                    },
                    "permission_mode": "manual",
                },
            )
            assert accepted.status_code == 202, accepted.text
            run_id = accepted.json()["run_id"]
            await _wait_for_status(client, session_id, run_id, {"succeeded"})
            transcript = await client.get(f"/api/v2/agent/sessions/{session_id}/transcript")
            assert transcript.status_code == 200, transcript.text
            answers = [
                item
                for item in transcript.json()["entries"]
                if item["run_id"] == run_id and item["role"] == "assistant"
            ]
            assert len(answers) == 1
            assert "citations" not in answers[0]
            assert answers[0]["unresolved_citation_count"] == 1

    asyncio.run(scenario())
