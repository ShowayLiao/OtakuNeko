"""Per-model-call budget for outbound web retrieval invocations.

Every dispatched tool invocation is journaled as a durable ``ToolIntent`` fact
before the executor reaches an adapter. This wrapper derives the per-model-call
external-call budget and the distinct-fetch-URL budget from exactly those
facts, so the limits survive a restart without a second mutable store. It
performs no I/O of its own: an exhausted budget is reported as a failed
``BUDGET`` tool result and the wrapped executor is never called, which keeps
the "rejected locally => zero outbound requests" guarantee measurable.

WEB-R1 refined the accounting from *intents* to *provider attempts*: a
definite pre-send failure (``ToolResult.effect_started is False``) and a
locally rejected quota result consume no provider quota, so a Run can still
use its full allowance after a network failure instead of exhausting the
budget on requests the provider never saw.
"""

from __future__ import annotations

import logging
from collections.abc import Callable, Mapping
from dataclasses import dataclass
from typing import Any

from harness_adapters.web_retrieval import (
    WebRetrievalRuntimeOptions,
    web_retrieval_runtime_options_scope,
)
from harness_core.contracts.events import EventType
from harness_core.contracts.execution import ExecutionContext
from harness_core.contracts.tools import (
    ToolErrorCategory,
    ToolInvocation,
    ToolResult,
    ToolStatus,
)
from harness_core.contracts.web_retrieval import WEB_RETRIEVAL_CAPABILITY_ID
from harness_core.ports.journal import RunJournalPort
from harness_core.ports.tools import ToolExecutionPort
from harness_core.tools.web_retrieval import MAX_RUN_FETCH_URLS

logger = logging.getLogger(__name__)

WEB_QUOTA_EXHAUSTED_CODE = "web_quota_exhausted"
_FETCH_ACTION_ID = "fetch"

BudgetLimits = tuple[int, int]
"""``(max_calls, max_fetch_urls)`` resolved from the trusted Run context."""

LimitsResolver = Callable[[ExecutionContext], "BudgetLimits | None"]
RuntimeOptionsForRun = Callable[[ExecutionContext], "WebRetrievalRuntimeOptions | None"]


@dataclass(frozen=True, slots=True)
class _Attempt:
    """One previously journaled dispatch plus the facts it produced."""

    invocation: ToolInvocation
    result: ToolResult | None

    @property
    def consumed_provider_quota(self) -> bool:
        """A call definitely not sent, or rejected locally, costs nothing."""

        result = self.result
        if result is None:
            # No result yet: crash recovery must stay conservative.
            return True
        return result.effect_started is not False


class WebRetrievalBudgetExecutor:
    """Bound the number of external web retrieval calls a single Run may make.

    Counting reads the journaled ``ToolIntent`` facts only, so the budget is
    durable and idempotent across recovery: re-dispatching the current
    invocation is excluded from the count instead of consuming a second slot.
    The effective limits can be resolved at dispatch from the deployment snapshot,
    which makes a saved parameter change take effect without restarting.
    """

    def __init__(
        self,
        inner: ToolExecutionPort,
        journal: RunJournalPort,
        *,
        max_calls: int,
        max_fetch_urls: int = MAX_RUN_FETCH_URLS,
        limits_resolver: LimitsResolver | None = None,
        runtime_options: RuntimeOptionsForRun | None = None,
    ) -> None:
        if max_calls < 1:
            raise ValueError("max_calls must be at least 1")
        if max_fetch_urls < 1:
            raise ValueError("max_fetch_urls must be at least 1")
        self._inner = inner
        self._journal = journal
        self._default_max_calls = max_calls
        self._default_max_fetch_urls = max_fetch_urls
        self._limits_resolver = limits_resolver
        self._runtime_options = runtime_options

    async def invoke(
        self,
        invocation: ToolInvocation,
        context: ExecutionContext,
    ) -> ToolResult:
        if invocation.capability_id != WEB_RETRIEVAL_CAPABILITY_ID:
            return await self._inner.invoke(invocation, context)

        attempts = await self._attempts(
            context.run_id,
            exclude_invocation_id=invocation.invocation_id,
            model_call_id=invocation.model_call_id,
        )
        options = self._options(context)
        result = await self._invoke_web(invocation, context, options, attempts)
        if options is not None and options.record_outcome is not None:
            status = "failed"
            if result.status is ToolStatus.SUCCEEDED:
                status = "succeeded"
            elif result.status is ToolStatus.UNKNOWN_OUTCOME:
                status = "unknown"
            elif result.error_code == WEB_QUOTA_EXHAUSTED_CODE:
                status = "quota_exhausted"
            try:
                options.record_outcome({"status": status, "error_code": result.error_code})
            except Exception:
                logger.warning("web retrieval outcome could not be saved")
        return result

    async def _invoke_web(
        self,
        invocation: ToolInvocation,
        context: ExecutionContext,
        options: WebRetrievalRuntimeOptions | None,
        attempts: tuple[_Attempt, ...],
    ) -> ToolResult:
        max_calls, max_fetch_urls = self._limits(context)
        consumed = sum(1 for attempt in attempts if attempt.consumed_provider_quota)
        if consumed >= max_calls:
            logger.info(
                "web retrieval call budget exhausted: run_id=%s used=%d max=%d",
                context.run_id,
                consumed,
                max_calls,
            )
            return _quota_result(invocation)

        if invocation.action_id == _FETCH_ACTION_ID:
            current_url = _fetch_url(invocation.arguments)
            if current_url is not None:
                previous_urls = _distinct_fetch_urls(attempts)
                if current_url not in previous_urls and len(previous_urls) >= max_fetch_urls:
                    logger.info(
                        "web retrieval fetch-URL budget exhausted: run_id=%s urls=%d max=%d",
                        context.run_id,
                        len(previous_urls),
                        max_fetch_urls,
                    )
                    return _quota_result(invocation)

        with web_retrieval_runtime_options_scope(options):
            return await self._inner.invoke(invocation, context)

    async def aclose(self) -> None:
        closer = getattr(self._inner, "aclose", None)
        if closer is not None:
            await closer()

    def _limits(self, context: ExecutionContext) -> tuple[int, int]:
        resolver = self._limits_resolver
        if resolver is None:
            return self._default_max_calls, self._default_max_fetch_urls
        try:
            resolved = resolver(context)
        except Exception:  # pragma: no cover - defensive resolution boundary
            logger.warning("web retrieval budget limits failed to resolve")
            return self._default_max_calls, self._default_max_fetch_urls
        if resolved is None:
            return self._default_max_calls, self._default_max_fetch_urls
        max_calls, max_fetch_urls = resolved
        return max(1, max_calls), max(1, max_fetch_urls)

    def _options(self, context: ExecutionContext) -> WebRetrievalRuntimeOptions | None:
        resolver = self._runtime_options
        if resolver is None:
            return None
        try:
            return resolver(context)
        except Exception:  # pragma: no cover - defensive resolution boundary
            logger.warning("web retrieval runtime options failed to resolve")
            return None

    async def _attempts(
        self,
        run_id: str,
        *,
        exclude_invocation_id: str,
        model_call_id: str,
    ) -> tuple[_Attempt, ...]:
        events = await self._journal.list_events(run_id)
        attempts: list[_Attempt] = []
        for event in events:
            if event.event_type != EventType.TOOL_INTENT:
                continue
            payload = event.payload
            if payload.get("capability_id") != WEB_RETRIEVAL_CAPABILITY_ID:
                continue
            invocation_id = payload.get("invocation_id")
            if not isinstance(invocation_id, str) or not invocation_id:
                continue
            if invocation_id == exclude_invocation_id:
                continue
            invocation = await self._journal.load_invocation(invocation_id)
            if invocation is None or invocation.model_call_id != model_call_id:
                continue
            result = await self._journal.load_result(invocation_id)
            attempts.append(_Attempt(invocation=invocation, result=result))
        return tuple(attempts)


def _distinct_fetch_urls(attempts: tuple[_Attempt, ...]) -> tuple[str, ...]:
    urls: list[str] = []
    for attempt in attempts:
        if attempt.invocation.action_id != _FETCH_ACTION_ID:
            continue
        if not attempt.consumed_provider_quota:
            continue
        url = _fetch_url(attempt.invocation.arguments)
        if url is not None and url not in urls:
            urls.append(url)
    return tuple(urls)


def _fetch_url(arguments: Mapping[str, Any]) -> str | None:
    url = arguments.get("url")
    if not isinstance(url, str):
        return None
    normalized = url.strip()
    return normalized or None


def _quota_result(invocation: ToolInvocation) -> ToolResult:
    return ToolResult(
        invocation_id=invocation.invocation_id,
        status=ToolStatus.FAILED,
        error_category=ToolErrorCategory.BUDGET,
        error_code=WEB_QUOTA_EXHAUSTED_CODE,
        retryable=False,
        latency_ms=0,
        # The provider was never called: keep the run out of reconciliation and do
        # not consume the persisted external-call budget for this attempt.
        effect_started=False,
    )


__all__ = [
    "BudgetLimits",
    "LimitsResolver",
    "RuntimeOptionsForRun",
    "WEB_QUOTA_EXHAUSTED_CODE",
    "WebRetrievalBudgetExecutor",
]
