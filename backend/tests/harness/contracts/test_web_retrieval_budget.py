"""WEB-R1 合同测试：WebRetrievalBudgetExecutor 的持久事实额度。

额度只从 Journal 的 ``tool.intent`` 事实与对应结果推导：只有
``effect_started is not False`` 的尝试才消耗 provider 额度；发送前确定失败与
额度拒绝不计费。达到上限时拒绝必须发生在 wrapped executor 之前（零外呼），
恢复时同一 invocation 的重放不得重复计数。
"""

from __future__ import annotations

import asyncio
from types import SimpleNamespace
from typing import Any

import pytest
from tests.harness.support import make_context, make_invocation

from harness_adapters.web_retrieval_budget import (
    WEB_QUOTA_EXHAUSTED_CODE,
    WebRetrievalBudgetExecutor,
)
from harness_core.contracts.events import EventType
from harness_core.contracts.execution import ExecutionContext
from harness_core.contracts.tools import (
    ToolErrorCategory,
    ToolInvocation,
    ToolResult,
    ToolStatus,
)
from harness_core.contracts.web_retrieval import (
    WEB_RETRIEVAL_CAPABILITY_ID,
    WEB_RETRIEVAL_CAPABILITY_VERSION,
)
from harness_core.tools.web_retrieval import MAX_RUN_FETCH_URLS


class _FakeJournal:
    """Minimal RunJournalPort shim: only the durable reads this adapter uses."""

    def __init__(
        self,
        events: tuple[SimpleNamespace, ...] = (),
        invocations: dict[str, ToolInvocation] | None = None,
        results: dict[str, ToolResult] | None = None,
    ) -> None:
        self.events = events
        self.invocations = invocations or {}
        self.results = results or {}

    async def list_events(self, run_id: str) -> tuple[SimpleNamespace, ...]:
        assert run_id
        return self.events

    async def load_invocation(self, invocation_id: str) -> ToolInvocation | None:
        return self.invocations.get(invocation_id)

    async def load_result(self, invocation_id: str) -> ToolResult | None:
        return self.results.get(invocation_id)


class _RecordingExecutor:
    def __init__(self) -> None:
        self.calls: list[ToolInvocation] = []
        self.aclose_calls = 0

    async def invoke(self, invocation: ToolInvocation, context: ExecutionContext) -> ToolResult:
        assert context.run_id
        self.calls.append(invocation)
        return ToolResult(
            invocation_id=invocation.invocation_id,
            status=ToolStatus.SUCCEEDED,
            output={"ok": True},
        )

    async def aclose(self) -> None:
        self.aclose_calls += 1


def _intent(
    invocation_id: str,
    *,
    action_id: str = "search",
    capability_id: str = WEB_RETRIEVAL_CAPABILITY_ID,
) -> SimpleNamespace:
    return SimpleNamespace(
        event_type=EventType.TOOL_INTENT,
        payload={
            "invocation_id": invocation_id,
            "capability_id": capability_id,
            "action_id": action_id,
        },
    )


def _fetch_invocation(invocation_id: str, url: str) -> ToolInvocation:
    return make_invocation(
        invocation_id=invocation_id,
        capability_id=WEB_RETRIEVAL_CAPABILITY_ID,
        capability_version=WEB_RETRIEVAL_CAPABILITY_VERSION,
        action_id="fetch",
        arguments={"url": url},
    )


def _web_invocation(
    invocation_id: str,
    *,
    action_id: str = "search",
    arguments: dict[str, Any] | None = None,
) -> ToolInvocation:
    return make_invocation(
        invocation_id=invocation_id,
        capability_id=WEB_RETRIEVAL_CAPABILITY_ID,
        capability_version=WEB_RETRIEVAL_CAPABILITY_VERSION,
        action_id=action_id,
        arguments=arguments if arguments is not None else {"query": "科幻"},
    )


def _consumed_success(invocation: ToolInvocation) -> ToolResult:
    # A SUCCEEDED effect-class call consumed its provider quota. The ToolResult
    # contract forbids declaring effect_started on success (only failures carry the
    # pre-send proof), so the budget has to treat unknown/None as consumed.
    return ToolResult(
        invocation_id=invocation.invocation_id,
        status=ToolStatus.SUCCEEDED,
        output={"ok": True},
    )


def _pre_send_failure(invocation: ToolInvocation) -> ToolResult:
    # Definitive local failure before the provider was contacted: no quota consumed.
    return ToolResult(
        invocation_id=invocation.invocation_id,
        status=ToolStatus.FAILED,
        error_category=ToolErrorCategory.PROVIDER_ERROR,
        error_code="web_provider_unavailable",
        effect_started=False,
    )


def _attempts(
    count: int,
    *,
    action_id: str = "search",
    pre_send_failures: bool = False,
) -> tuple[tuple[SimpleNamespace, ...], dict[str, ToolInvocation], dict[str, ToolResult]]:
    events: list[SimpleNamespace] = []
    invocations: dict[str, ToolInvocation] = {}
    results: dict[str, ToolResult] = {}
    for index in range(1, count + 1):
        invocation_id = f"inv-{index}"
        invocation = _web_invocation(invocation_id, action_id=action_id)
        events.append(_intent(invocation_id, action_id=action_id))
        invocations[invocation_id] = invocation
        results[invocation_id] = (
            _pre_send_failure(invocation) if pre_send_failures else _consumed_success(invocation)
        )
    return tuple(events), invocations, results


def _quota_rejected(result: ToolResult) -> None:
    assert result.status is ToolStatus.FAILED
    assert result.error_category is ToolErrorCategory.BUDGET
    assert result.error_code == WEB_QUOTA_EXHAUSTED_CODE
    assert result.retryable is False
    assert result.latency_ms == 0
    # A rejected quota call was never sent: it must not enter reconciliation or
    # consume the persisted budget for the current attempt.
    assert result.effect_started is False


def test_provider_quota_response_consumes_the_slot() -> None:
    journal = _FakeJournal(*_attempts(1))
    journal.results["inv-1"] = ToolResult(
        invocation_id="inv-1",
        status=ToolStatus.FAILED,
        error_category=ToolErrorCategory.BUDGET,
        error_code=WEB_QUOTA_EXHAUSTED_CODE,
        effect_started=True,
    )
    inner = _RecordingExecutor()
    executor = WebRetrievalBudgetExecutor(inner, journal, max_calls=1)
    _quota_rejected(asyncio.run(executor.invoke(_web_invocation("inv-2"), make_context())))
    assert inner.calls == []


def test_sixth_web_call_is_rejected_without_dispatch() -> None:
    async def scenario() -> None:
        journal = _FakeJournal(*_attempts(5))
        inner = _RecordingExecutor()
        executor = WebRetrievalBudgetExecutor(inner, journal, max_calls=5)

        result = await executor.invoke(_web_invocation("inv-6"), make_context())

        _quota_rejected(result)
        assert inner.calls == []

    asyncio.run(scenario())


def test_budget_uses_only_prior_intents_and_allows_last_slot() -> None:
    async def scenario() -> None:
        journal = _FakeJournal(*_attempts(4))
        inner = _RecordingExecutor()
        executor = WebRetrievalBudgetExecutor(inner, journal, max_calls=5)

        result = await executor.invoke(_web_invocation("inv-5"), make_context())

        assert result.status is ToolStatus.SUCCEEDED
        assert [invocation.invocation_id for invocation in inner.calls] == ["inv-5"]

    asyncio.run(scenario())


def test_pre_send_failures_do_not_consume_provider_quota() -> None:
    async def scenario() -> None:
        journal = _FakeJournal(*_attempts(5, pre_send_failures=True))
        inner = _RecordingExecutor()
        executor = WebRetrievalBudgetExecutor(inner, journal, max_calls=2)

        result = await executor.invoke(_web_invocation("inv-6"), make_context())

        assert result.status is ToolStatus.SUCCEEDED
        assert len(inner.calls) == 1

    asyncio.run(scenario())


def test_unknown_outcome_attempts_consume_provider_quota() -> None:
    async def scenario() -> None:
        events, invocations, _ = _attempts(2)
        results = {
            invocation_id: ToolResult(
                invocation_id=invocation_id,
                status=ToolStatus.UNKNOWN_OUTCOME,
                error_category=ToolErrorCategory.UNKNOWN_OUTCOME,
                error_code="web_unknown_outcome",
            )
            for invocation_id in invocations
        }
        journal = _FakeJournal(events, invocations, results)
        inner = _RecordingExecutor()
        executor = WebRetrievalBudgetExecutor(inner, journal, max_calls=2)

        result = await executor.invoke(_web_invocation("inv-3"), make_context())

        _quota_rejected(result)
        assert inner.calls == []

    asyncio.run(scenario())


def test_non_web_capability_delegates_and_is_never_counted() -> None:
    async def scenario() -> None:
        journal = _FakeJournal(*_attempts(8))
        inner = _RecordingExecutor()
        executor = WebRetrievalBudgetExecutor(inner, journal, max_calls=1)

        invocation = make_invocation(capability_id="anime", arguments={"query": "x"})
        result = await executor.invoke(invocation, make_context())

        assert result.status is ToolStatus.SUCCEEDED
        assert inner.calls == [invocation]

    asyncio.run(scenario())


def test_current_invocation_is_excluded_from_the_count() -> None:
    async def scenario() -> None:
        # The recovery replay of inv-5 already has its own TOOL_INTENT fact; it must
        # not consume a second slot, so 4 prior consumed calls + this replay still
        # fit under max_calls=5.
        events, invocations, results = _attempts(4)
        events = events + (_intent("inv-5"),)
        journal = _FakeJournal(events, invocations, results)
        inner = _RecordingExecutor()
        executor = WebRetrievalBudgetExecutor(inner, journal, max_calls=5)

        result = await executor.invoke(_web_invocation("inv-5"), make_context())

        assert result.status is ToolStatus.SUCCEEDED
        assert len(inner.calls) == 1

    asyncio.run(scenario())


def test_fifth_distinct_fetch_url_is_rejected_without_dispatch() -> None:
    async def scenario() -> None:
        events, invocations, results = _attempts(4, action_id="fetch")
        urls = [f"https://example.com/page-{index}" for index in range(1, 5)]
        invocations = {
            invocation_id: _fetch_invocation(invocation_id, url)
            for invocation_id, url in zip(invocations, urls, strict=True)
        }
        results = {
            invocation_id: _consumed_success(invocation)
            for invocation_id, invocation in invocations.items()
        }
        journal = _FakeJournal(events, invocations, results)
        inner = _RecordingExecutor()
        executor = WebRetrievalBudgetExecutor(inner, journal, max_calls=8)

        result = await executor.invoke(
            _web_invocation(
                "fetch-5",
                action_id="fetch",
                arguments={"url": "https://example.com/page-5"},
            ),
            make_context(),
        )

        _quota_rejected(result)
        assert inner.calls == []

    asyncio.run(scenario())


def test_repeating_a_fetch_url_does_not_consume_another_slot() -> None:
    async def scenario() -> None:
        events, invocations, results = _attempts(4, action_id="fetch")
        urls = [f"https://example.com/page-{index}" for index in range(1, 5)]
        invocations = {
            invocation_id: _fetch_invocation(invocation_id, url)
            for invocation_id, url in zip(invocations, urls, strict=True)
        }
        results = {
            invocation_id: _consumed_success(invocation)
            for invocation_id, invocation in invocations.items()
        }
        journal = _FakeJournal(events, invocations, results)
        inner = _RecordingExecutor()
        executor = WebRetrievalBudgetExecutor(inner, journal, max_calls=8)

        result = await executor.invoke(
            _web_invocation(
                "fetch-5",
                action_id="fetch",
                arguments={"url": f" {urls[0]} "},
            ),
            make_context(),
        )

        assert result.status is ToolStatus.SUCCEEDED
        assert len(inner.calls) == 1

    asyncio.run(scenario())


def test_fetch_url_budget_is_independent_from_search_intents() -> None:
    async def scenario() -> None:
        events: tuple[SimpleNamespace, ...] = ()
        invocations: dict[str, ToolInvocation] = {}
        results: dict[str, ToolResult] = {}
        for index in range(1, 4):
            invocation_id = f"search-{index}"
            invocation = _web_invocation(invocation_id)
            events = events + (_intent(invocation_id),)
            invocations[invocation_id] = invocation
            results[invocation_id] = _consumed_success(invocation)
        for invocation_id, url in (
            ("fetch-1", "https://example.com/one"),
            ("fetch-2", "https://example.com/two"),
        ):
            invocation = _fetch_invocation(invocation_id, url)
            events = events + (_intent(invocation_id, action_id="fetch"),)
            invocations[invocation_id] = invocation
            results[invocation_id] = _consumed_success(invocation)
        journal = _FakeJournal(events, invocations, results)
        inner = _RecordingExecutor()
        executor = WebRetrievalBudgetExecutor(inner, journal, max_calls=8)

        result = await executor.invoke(
            _web_invocation(
                "fetch-3",
                action_id="fetch",
                arguments={"url": "https://example.com/three"},
            ),
            make_context(),
        )

        assert result.status is ToolStatus.SUCCEEDED
        assert len(inner.calls) == 1

    asyncio.run(scenario())


def test_custom_fetch_limit_is_enforced() -> None:
    async def scenario() -> None:
        invocation = _fetch_invocation("fetch-1", "https://example.com/one")
        journal = _FakeJournal(
            (_intent("fetch-1", action_id="fetch"),),
            {"fetch-1": invocation},
            {"fetch-1": _consumed_success(invocation)},
        )
        inner = _RecordingExecutor()
        executor = WebRetrievalBudgetExecutor(
            inner,
            journal,
            max_calls=8,
            max_fetch_urls=1,
        )

        result = await executor.invoke(
            _web_invocation(
                "fetch-2",
                action_id="fetch",
                arguments={"url": "https://example.com/two"},
            ),
            make_context(),
        )

        _quota_rejected(result)
        assert inner.calls == []

    asyncio.run(scenario())


def test_only_tool_intent_events_and_web_capability_count() -> None:
    async def scenario() -> None:
        invocation = _web_invocation("web-1")
        events: tuple[SimpleNamespace, ...] = (
            SimpleNamespace(event_type=EventType.TOOL_COMPLETED, payload={}),
            _intent("anime-1", capability_id="anime"),
            _intent("web-1"),
            SimpleNamespace(event_type=EventType.MODEL_STARTED, payload={}),
        )
        journal = _FakeJournal(
            events,
            {"web-1": invocation},
            {"web-1": _consumed_success(invocation)},
        )
        inner = _RecordingExecutor()
        executor = WebRetrievalBudgetExecutor(inner, journal, max_calls=2)

        result = await executor.invoke(_web_invocation("web-2"), make_context())

        assert result.status is ToolStatus.SUCCEEDED
        assert len(inner.calls) == 1

    asyncio.run(scenario())


def test_limits_resolver_overrides_the_constructor_defaults() -> None:
    async def scenario() -> None:
        journal = _FakeJournal(*_attempts(1))
        inner = _RecordingExecutor()
        executor = WebRetrievalBudgetExecutor(
            inner,
            journal,
            max_calls=5,
            limits_resolver=lambda _context: (1, 2),
        )

        result = await executor.invoke(_web_invocation("inv-2"), make_context())

        _quota_rejected(result)
        assert inner.calls == []

    asyncio.run(scenario())


def test_aclose_propagates_to_wrapped_executor() -> None:
    async def scenario() -> None:
        inner = _RecordingExecutor()
        executor = WebRetrievalBudgetExecutor(inner, _FakeJournal(), max_calls=8)

        await executor.aclose()

        assert inner.aclose_calls == 1

    asyncio.run(scenario())


def test_invalid_budget_limits_are_rejected() -> None:
    inner = _RecordingExecutor()
    with pytest.raises(ValueError):
        WebRetrievalBudgetExecutor(inner, _FakeJournal(), max_calls=0)
    with pytest.raises(ValueError):
        WebRetrievalBudgetExecutor(inner, _FakeJournal(), max_calls=1, max_fetch_urls=0)


def test_default_fetch_limit_matches_contract_constant() -> None:
    executor = WebRetrievalBudgetExecutor(_RecordingExecutor(), _FakeJournal(), max_calls=8)
    assert executor._default_max_fetch_urls == MAX_RUN_FETCH_URLS
