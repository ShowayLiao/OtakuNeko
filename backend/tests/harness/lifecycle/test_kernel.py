"""P2：生命周期内核的限时、隔离、重入与诊断契约测试。"""

from __future__ import annotations

import asyncio
from collections.abc import Awaitable, Callable

import pytest
from tests.harness.support import make_context

from harness_core.context.builder import ContextBuilder
from harness_core.contracts.approval_reviewer import (
    ApprovalReviewDecision,
    ApprovalReviewRequest,
    ApprovalReviewResult,
)
from harness_core.lifecycle.kernel import (
    LifecycleCallOutcome,
    LifecycleKernel,
    LifecycleReviewOutcome,
)
from harness_core.lifecycle.registry import (
    ExtensionMatch,
    ExtensionPoint,
    ExtensionRegistration,
    ExtensionRegistry,
    LifecycleRegistrationError,
)

_APPROVE = ApprovalReviewResult(decision=ApprovalReviewDecision.APPROVE)


class _HandlerReviewer:
    reviewer_id = "reviewer-1"
    reviewer_version = "1.0"

    def __init__(
        self,
        handler: Callable[[ApprovalReviewRequest], Awaitable[object]],
    ) -> None:
        self._handler = handler
        self.requests: list[ApprovalReviewRequest] = []

    async def review(self, request: ApprovalReviewRequest) -> object:
        self.requests.append(request)
        return await self._handler(request)


def _request(
    *,
    run_id: str = "run-1",
    invocation_id: str = "inv-1",
    capability_id: str = "anime.search",
    action_id: str = "search",
) -> ApprovalReviewRequest:
    snapshot = ContextBuilder(
        system_instruction="Review one exact proposed invocation.",
        model_context_limit=2048,
        reserved_output_tokens=128,
    ).build(
        execution_context=make_context(),
        model_call_id="review-model-1",
        user_text='{"task":"Update my list"}',
        user_ref=f"approval-review:{invocation_id}",
    )
    return ApprovalReviewRequest(
        context_snapshot=snapshot.to_dict(),
        run_id=run_id,
        trace_id="trace-1",
        invocation_id=invocation_id,
        task="Update my list",
        capability_id=capability_id,
        capability_version="1.0.0",
        action_id=action_id,
        arguments={"media_id": "m-1"},
        risk_class="medium",
        effect_class="write",
        policy_version="policy-1",
    )


def _kernel(
    reviewer: object,
    *,
    match: ExtensionMatch | None = None,
    timeout_ms: int = 10_000,
    diagnostics_limit: int = 256,
) -> LifecycleKernel:
    registry = ExtensionRegistry()
    registry.register(
        ExtensionRegistration(
            extension_id=getattr(reviewer, "reviewer_id", "reviewer-1"),
            version=getattr(reviewer, "reviewer_version", "1.0"),
            point=ExtensionPoint.APPROVAL_REVIEW,
            match=match or ExtensionMatch(),
            timeout_ms=timeout_ms,
            handler=reviewer,
        )
    )
    return LifecycleKernel(registry.freeze(), diagnostics_limit=diagnostics_limit)


def test_kernel_requires_a_frozen_registry() -> None:
    with pytest.raises(LifecycleRegistrationError):
        LifecycleKernel(ExtensionRegistry())


def test_kernel_rejects_non_reviewer_handler_at_approval_review() -> None:
    registry = ExtensionRegistry()
    registry.register(
        ExtensionRegistration(
            extension_id="not-a-reviewer",
            version="1.0",
            point=ExtensionPoint.APPROVAL_REVIEW,
            handler=object(),
        )
    )
    with pytest.raises(LifecycleRegistrationError):
        LifecycleKernel(registry.freeze())


def test_kernel_rejects_non_positive_diagnostics_limit() -> None:
    kernel = _kernel(_HandlerReviewer(lambda request: _resolved(_APPROVE)))
    with pytest.raises(LifecycleRegistrationError):
        LifecycleKernel(kernel.registry, diagnostics_limit=0)


async def _resolved(value: object) -> object:
    return value


def test_reviewer_identity_is_exposed_without_calling_the_reviewer() -> None:
    reviewer = _HandlerReviewer(lambda request: _resolved(_APPROVE))
    kernel = _kernel(reviewer)

    assert kernel.reviewer_identity(
        run_kind="chat", capability_id="anime.search", action_id="search"
    ) == ("reviewer-1", "1.0")
    assert reviewer.requests == []


def test_reviewer_identity_is_absent_when_scope_does_not_match() -> None:
    kernel = _kernel(
        _HandlerReviewer(lambda request: _resolved(_APPROVE)),
        match=ExtensionMatch(capability_ids=frozenset({"other.capability"})),
    )

    assert (
        kernel.reviewer_identity(run_kind="chat", capability_id="anime.search", action_id="search")
        is None
    )


def test_review_returns_result_with_extension_identity_and_diagnostic() -> None:
    async def scenario() -> LifecycleReviewOutcome:
        kernel = _kernel(_HandlerReviewer(lambda request: _resolved(_APPROVE)))
        return await kernel.review(_request(), run_kind="chat")

    outcome = asyncio.run(scenario())

    assert outcome.outcome is LifecycleCallOutcome.RETURNED
    assert outcome.result is _APPROVE
    assert (outcome.extension_id, outcome.extension_version) == ("reviewer-1", "1.0")
    assert outcome.elapsed_ms >= 0


def test_review_reports_not_matched_and_records_it() -> None:
    async def scenario() -> tuple[LifecycleReviewOutcome, LifecycleKernel]:
        kernel = _kernel(
            _HandlerReviewer(lambda request: _resolved(_APPROVE)),
            match=ExtensionMatch(run_kinds=frozenset({"task"})),
        )
        return await kernel.review(_request(), run_kind="chat"), kernel

    outcome, kernel = asyncio.run(scenario())

    assert outcome.outcome is LifecycleCallOutcome.NOT_MATCHED
    assert outcome.result is None
    assert kernel.diagnostics[-1].outcome is LifecycleCallOutcome.NOT_MATCHED
    assert kernel.diagnostics[-1].extension_id is None


def test_review_times_out_at_the_registration_budget() -> None:
    async def slow(request: ApprovalReviewRequest) -> object:
        await asyncio.sleep(0.5)
        return _APPROVE

    async def scenario() -> tuple[LifecycleReviewOutcome, LifecycleKernel]:
        kernel = _kernel(_HandlerReviewer(slow), timeout_ms=10)
        return await kernel.review(_request(), run_kind="chat"), kernel

    outcome, kernel = asyncio.run(scenario())

    assert outcome.outcome is LifecycleCallOutcome.TIMED_OUT
    assert outcome.result is None
    assert kernel.diagnostics[-1].outcome is LifecycleCallOutcome.TIMED_OUT


def test_review_maps_handler_timeout_error_to_timed_out() -> None:
    def raise_timeout(request: ApprovalReviewRequest) -> Awaitable[object]:
        raise TimeoutError("handler timed out")

    async def scenario() -> LifecycleReviewOutcome:
        kernel = _kernel(_HandlerReviewer(raise_timeout))
        return await kernel.review(_request(), run_kind="chat")

    assert asyncio.run(scenario()).outcome is LifecycleCallOutcome.TIMED_OUT


def test_review_isolates_handler_failure() -> None:
    def fail(request: ApprovalReviewRequest) -> Awaitable[object]:
        raise RuntimeError("reviewer exploded")

    async def scenario() -> tuple[LifecycleReviewOutcome, LifecycleKernel]:
        kernel = _kernel(_HandlerReviewer(fail))
        return await kernel.review(_request(), run_kind="chat"), kernel

    outcome, kernel = asyncio.run(scenario())

    assert outcome.outcome is LifecycleCallOutcome.FAILED
    assert outcome.result is None
    assert kernel.diagnostics[-1].outcome is LifecycleCallOutcome.FAILED


def test_review_rejects_invalid_result_shape() -> None:
    async def bad_result(request: ApprovalReviewRequest) -> object:
        return {"decision": "approve"}

    async def scenario() -> LifecycleReviewOutcome:
        kernel = _kernel(_HandlerReviewer(bad_result))
        return await kernel.review(_request(), run_kind="chat")

    assert asyncio.run(scenario()).outcome is LifecycleCallOutcome.INVALID_RESULT


def test_review_rejects_reentrancy_on_the_same_run() -> None:
    inner: list[LifecycleReviewOutcome] = []
    holder: list[LifecycleKernel] = []

    async def reentrant(request: ApprovalReviewRequest) -> object:
        inner.append(await holder[0].review(request, run_kind="chat"))
        return _APPROVE

    async def scenario() -> tuple[LifecycleReviewOutcome, LifecycleKernel]:
        kernel = _kernel(_HandlerReviewer(reentrant))
        holder.append(kernel)
        return await kernel.review(_request(), run_kind="chat"), kernel

    outcome, kernel = asyncio.run(scenario())

    assert outcome.outcome is LifecycleCallOutcome.RETURNED
    assert [record.outcome for record in inner] == [LifecycleCallOutcome.REENTRANT]
    assert LifecycleCallOutcome.REENTRANT in {record.outcome for record in kernel.diagnostics}


def test_review_propagates_cancellation_and_records_it() -> None:
    entered = asyncio.Event()

    async def block(request: ApprovalReviewRequest) -> object:
        entered.set()
        await asyncio.sleep(30)
        return _APPROVE

    async def scenario() -> tuple[LifecycleKernel, BaseException]:
        kernel = _kernel(_HandlerReviewer(block))
        task = asyncio.create_task(kernel.review(_request(), run_kind="chat"))
        await entered.wait()
        task.cancel()
        try:
            await task
        except asyncio.CancelledError as error:
            return kernel, error
        raise AssertionError("cancelled review did not raise")

    kernel, error = asyncio.run(scenario())

    assert isinstance(error, asyncio.CancelledError)
    assert kernel.diagnostics[-1].outcome is LifecycleCallOutcome.CANCELLED


def test_diagnostics_are_bounded_oldest_first() -> None:
    async def scenario() -> LifecycleKernel:
        kernel = _kernel(
            _HandlerReviewer(lambda request: _resolved(_APPROVE)),
            diagnostics_limit=2,
        )
        for index in range(3):
            await kernel.review(_request(invocation_id=f"inv-{index}"), run_kind="chat")
        return kernel

    kernel = asyncio.run(scenario())

    operations = [record.operation for record in kernel.diagnostics]
    assert operations == ["inv-1", "inv-2"]
