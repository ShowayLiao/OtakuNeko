"""WEB-P4 集成：真实 Runtime + Journal 上的引用校验、Artifact 回读与 Inspector 事实。

覆盖计划第 150 行：引用由服务端从已提交结果派生并校验、长文 Artifact 可回读、
Inspector 只看到有界事实、全文/查询/URL 不进入安全投影。全部离线，使用
``httpx.MockTransport``，不访问网络。
"""

from __future__ import annotations

import asyncio
import re
from collections.abc import Callable, Mapping
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

import httpx

from harness_adapters.fakes.models import (
    ScriptedModel,
    ScriptedTurn,
    fake_model_capabilities,
)
from harness_adapters.web_retrieval import (
    FETCH_PATH,
    SEARCH_PATH,
    WEB_RETRIEVAL_API_BASE_URL,
    WebRetrievalClient,
    WebRetrievalSettings,
    WebRetrievalToolExecutor,
)
from harness_core.contracts.context import SourceKind
from harness_core.contracts.events import EventType
from harness_core.contracts.execution import PermissionMode, RunRequest, UserInput
from harness_core.contracts.models import (
    DecisionKind,
    Disposition,
    FinalAnswer,
    FinishReason,
    ModelDecision,
    ModelResponse,
    ToolProposal,
)
from harness_core.contracts.tools import ToolResult
from harness_core.contracts.web_retrieval import (
    WEB_EXECUTE_SCOPE,
    WEB_RETRIEVAL_CAPABILITY_ID,
    WEB_RETRIEVAL_CAPABILITY_VERSION,
)
from harness_core.tools.web_retrieval import WEB_RETRIEVAL_DEFINITIONS, web_result_facts
from harness_host.composition import HostConfig, build_host
from harness_host.run_inspector_contract import safe_event_data
from harness_host.tool_composition import ToolBundle
from otakuneko_backend.web_retrieval_access import project_run_web_citations

FIXED_NOW = datetime(2026, 12, 13, 0, 0, 0, tzinfo=UTC)
SECRET_KEY = "sk-test-web-p4-secret"
SEARCH_PROVIDER_PAYLOAD: dict[str, Any] = {
    "results": [
        {
            "title": "示例标题一",
            "url": "https://example.com/news/one?q=private#fragment",
            "snippet": "示例摘要一",
        },
        {
            "title": "示例标题二",
            "url": "https://example.org/news/two",
            "snippet": "示例摘要二",
        },
    ]
}
FETCH_TARGET = "https://example.com/long-page"
FETCH_BODY = "长文正文。" + ("X" * 30_000)
SOURCE_ID_TOKEN = re.compile(r"web-[0-9a-f]{16}")
FABRICATED_SOURCE_ID = "web-ffffffffffffffff"
Handler = Callable[[httpx.Request], httpx.Response]

PROPOSAL = ToolProposal(
    proposal_id="p4-search",
    capability_id=WEB_RETRIEVAL_CAPABILITY_ID,
    capability_version=WEB_RETRIEVAL_CAPABILITY_VERSION,
    action_id="search",
    arguments={"query": "web p4 citation"},
)
FETCH_PROPOSAL = ToolProposal(
    proposal_id="p4-fetch",
    capability_id=WEB_RETRIEVAL_CAPABILITY_ID,
    capability_version=WEB_RETRIEVAL_CAPABILITY_VERSION,
    action_id="fetch",
    arguments={"url": FETCH_TARGET},
)


class _KeyResolver:
    def __call__(self) -> str:
        return SECRET_KEY


def _final_turn(text: str) -> ScriptedTurn:
    return ScriptedTurn(
        decision=ModelDecision(
            kind=DecisionKind.FINAL,
            final=FinalAnswer(disposition=Disposition.ANSWERED, content=text),
        ),
        finish_reason=FinishReason.STOP,
    )


class _CitationModel(ScriptedModel):
    """Propose one web call, then answer while citing the observed source ids."""

    def __init__(self, proposal: ToolProposal) -> None:
        super().__init__(
            provider_id="web-p4-scripted",
            model_id="web-p4-scripted",
            turns=(_final_turn("placeholder"),),
            capabilities=fake_model_capabilities(),
        )
        self._proposal = proposal

    async def infer(self, request: Any) -> ModelResponse:
        self._requests.append(request)
        has_tool_result = any(
            message.source.kind is SourceKind.TOOL_RESULT for message in request.messages
        )
        if not has_tool_result:
            turn = ScriptedTurn(
                decision=ModelDecision(kind=DecisionKind.INVOKE, proposals=(self._proposal,)),
                finish_reason=FinishReason.TOOL_PROPOSALS,
            )
        else:
            transcript = "\n".join(message.content for message in request.messages)
            observed = tuple(dict.fromkeys(SOURCE_ID_TOKEN.findall(transcript)))
            assert observed, "the observation must carry committed source ids"
            answer = (
                f"依据 {observed[0]}"
                + (f" 与 {observed[1]}" if len(observed) > 1 else "")
                + f" 得出结论；另见 {FABRICATED_SOURCE_ID}。"
            )
            turn = _final_turn(answer)
        return ModelResponse(
            model_call_id=request.model_call_id,
            provider_id=self._provider_id,
            model_id=self._model_id,
            decision=turn.decision,
            finish_reason=turn.finish_reason,
            usage=turn.usage,
            latency_ms=turn.latency_ms,
            safe_error=turn.safe_error,
            provider_continuation=turn.provider_continuation,
        )


def _handler(requests: list[httpx.Request]) -> Handler:
    def respond(request: httpx.Request) -> httpx.Response:
        requests.append(request)
        if request.url.path == SEARCH_PATH:
            return httpx.Response(200, json=SEARCH_PROVIDER_PAYLOAD)
        if request.url.path == FETCH_PATH:
            return httpx.Response(200, json={"title": "长文", "content": FETCH_BODY})
        return httpx.Response(404, json={"error": "unexpected path"})

    return respond


def _executor(
    requests: list[httpx.Request],
) -> tuple[WebRetrievalToolExecutor, httpx.AsyncClient]:
    settings = WebRetrievalSettings(api_key_resolver=_KeyResolver())
    http_client = httpx.AsyncClient(transport=httpx.MockTransport(_handler(requests)))
    client = WebRetrievalClient(settings, client=http_client)
    return WebRetrievalToolExecutor(client, now=lambda: FIXED_NOW), http_client


def _host(
    tmp_path: Path,
    model: ScriptedModel,
    executor: WebRetrievalToolExecutor,
) -> Any:
    return build_host(
        HostConfig(
            data_dir=tmp_path,
            control_token="w" * 40,
            port=0,
            scopes=frozenset({WEB_EXECUTE_SCOPE}),
            capability_allowlist=frozenset({WEB_RETRIEVAL_CAPABILITY_ID}),
        ),
        model=model,
        tool_bundles=(
            ToolBundle(
                provider_id="web-retrieval",
                definitions=WEB_RETRIEVAL_DEFINITIONS,
                executor=executor,
            ),
        ),
    )


def _run_request(session_id: str, client_request_id: str) -> RunRequest:
    return RunRequest(
        session_id=session_id,
        input=UserInput(text="检索并引用来源"),
        agent_profile_ref="default",
        client_request_id=client_request_id,
        permission_mode=PermissionMode.FULL_ACCESS,
    )


def _web_result(events: tuple[Any, ...]) -> Mapping[str, Any]:
    for envelope in events:
        if envelope.event_type != EventType.TOOL_COMPLETED.value:
            continue
        return envelope.payload
    raise AssertionError("the Run must contain one committed web tool result")


def _tool_invocation_id(events: tuple[Any, ...]) -> str:
    for envelope in events:
        if envelope.event_type == EventType.TOOL_INTENT.value:
            invocation_id = envelope.payload.get("invocation_id")
            assert isinstance(invocation_id, str)
            return invocation_id
    raise AssertionError("the Run must contain one tool intent")


def test_host_run_projects_only_verified_citations(tmp_path: Path) -> None:
    requests: list[httpx.Request] = []
    executor, http_client = _executor(requests)
    model = _CitationModel(PROPOSAL)
    host = _host(tmp_path, model, executor)

    async def scenario() -> None:
        session = host.sessions.create_session(host.identity)
        outcome = await host.sessions.run(
            host.identity, _run_request(session.session_id, "p4-citations")
        )
        assert outcome.state.status.value == "succeeded"
        assert [str(request.url) for request in requests] == [
            f"{WEB_RETRIEVAL_API_BASE_URL}{SEARCH_PATH}"
        ]
        run_id = outcome.state.run_id
        final_answer = outcome.final_answer
        assert final_answer is not None
        # The model cited a fabricated source id; the committed text is untouched.
        assert FABRICATED_SOURCE_ID in final_answer.content

        projection = await project_run_web_citations(host.journal, run_id=run_id)
        assert [item.url for item in projection.citations] == [
            "https://example.com/news/one",
            "https://example.org/news/two",
        ]
        assert [item.title for item in projection.citations] == ["示例标题一", "示例标题二"]
        assert projection.unresolved == (FABRICATED_SOURCE_ID,)
        assert all(item.read is False for item in projection.citations)
        await http_client.aclose()

    try:
        asyncio.run(scenario())
    finally:
        host.close()


def test_citation_projection_is_empty_without_web_calls(tmp_path: Path) -> None:
    model = ScriptedModel(
        provider_id="web-p4-no-web",
        model_id="web-p4-no-web",
        turns=(_final_turn("直接回答，没有网页引用。"),),
        capabilities=fake_model_capabilities(),
    )
    executor, http_client = _executor([])
    host = _host(tmp_path, model, executor)

    async def scenario() -> None:
        session = host.sessions.create_session(host.identity)
        outcome = await host.sessions.run(
            host.identity, _run_request(session.session_id, "p4-no-web")
        )
        assert outcome.state.status.value == "succeeded"
        projection = await project_run_web_citations(host.journal, run_id=outcome.state.run_id)
        assert projection.citations == ()
        assert projection.unresolved == ()
        await http_client.aclose()

    try:
        asyncio.run(scenario())
    finally:
        host.close()


def test_truncated_fetch_captures_artifact_read_back_and_bounded_facts(
    tmp_path: Path,
) -> None:
    requests: list[httpx.Request] = []
    executor, http_client = _executor(requests)
    model = _CitationModel(FETCH_PROPOSAL)
    host = _host(tmp_path, model, executor)
    executor.bind_artifact_store(host.journal)

    async def scenario() -> None:
        session = host.sessions.create_session(host.identity)
        outcome = await host.sessions.run(
            host.identity, _run_request(session.session_id, "p4-artifact")
        )
        assert outcome.state.status.value == "succeeded"
        payload = _web_result(outcome.events)
        facts = payload["web_facts"]
        assert facts["truncated"] is True
        assert facts["read_back"] is True
        assert isinstance(facts["artifact_ref"], str)

        invocation_id = _tool_invocation_id(outcome.events)
        result = await host.journal.load_result(invocation_id)
        assert isinstance(result, ToolResult)
        assert result.artifact_ref == facts["artifact_ref"]
        read_back = result.output["read_back"]
        assert read_back["capability_id"] == "tool_result.read"
        assert read_back["total_chars"] > len(result.output["content_text"])
        stored = await host.journal.load(
            result.artifact_ref,
            tenant_id=host.identity.tenant_id,
            principal_id=host.identity.principal_id,
            run_id=outcome.state.run_id,
        )
        assert stored is not None
        assert stored.content == FETCH_BODY
        assert stored.capture_reason == "adapter_truncated"

        projection = await project_run_web_citations(host.journal, run_id=outcome.state.run_id)
        assert [item.url for item in projection.citations] == [FETCH_TARGET]
        assert projection.citations[0].read is True
        await http_client.aclose()

    try:
        asyncio.run(scenario())
    finally:
        host.close()


def test_truncated_fetch_without_saved_original_is_not_marked_read(tmp_path: Path) -> None:
    executor, http_client = _executor([])
    host = _host(tmp_path, _CitationModel(FETCH_PROPOSAL), executor)
    executor.bind_artifact_store(None)

    async def scenario() -> None:
        session = host.sessions.create_session(host.identity)
        outcome = await host.sessions.run(
            host.identity, _run_request(session.session_id, "p4-missing-original")
        )
        projection = await project_run_web_citations(host.journal, run_id=outcome.state.run_id)
        assert projection.citations[0].read is False
        await http_client.aclose()

    try:
        asyncio.run(scenario())
    finally:
        host.close()


def test_safe_event_projection_drops_web_payload_text(tmp_path: Path) -> None:
    requests: list[httpx.Request] = []
    executor, http_client = _executor(requests)
    model = _CitationModel(PROPOSAL)
    host = _host(tmp_path, model, executor)

    async def scenario() -> None:
        session = host.sessions.create_session(host.identity)
        outcome = await host.sessions.run(
            host.identity, _run_request(session.session_id, "p4-inspector")
        )
        web_payload = _web_result(outcome.events)
        assert web_payload["web_facts"]["source_count"] == 2
        assert list(web_payload["web_facts"]["domains"]) == ["example.com", "example.org"]
        envelope = next(
            item for item in outcome.events if item.event_type == EventType.TOOL_COMPLETED.value
        )
        data = safe_event_data(envelope)
        assert data["web_facts"]["source_count"] == 2
        assert set(data) == {
            "status",
            "output_digest",
            "latency_ms",
            "capability_id",
            "action_id",
            "invocation_id",
            "web_facts",
        }
        assert "query" not in repr(data)
        assert "snippet" not in repr(data)
        assert "example.com/news" not in repr(data)
        await http_client.aclose()

    try:
        asyncio.run(scenario())
    finally:
        host.close()


def test_web_result_facts_rederives_from_the_committed_result(tmp_path: Path) -> None:
    """The Inspector facts are derivable from the Journal result alone."""

    requests: list[httpx.Request] = []
    executor, http_client = _executor(requests)
    model = _CitationModel(PROPOSAL)
    host = _host(tmp_path, model, executor)

    async def scenario() -> None:
        session = host.sessions.create_session(host.identity)
        outcome = await host.sessions.run(
            host.identity, _run_request(session.session_id, "p4-refacts")
        )
        invocation_id = _tool_invocation_id(outcome.events)
        result = await host.journal.load_result(invocation_id)
        assert result is not None
        facts = web_result_facts(result)
        assert facts["source_count"] == 2
        assert list(facts["domains"]) == ["example.com", "example.org"]
        await http_client.aclose()

    try:
        asyncio.run(scenario())
    finally:
        host.close()
