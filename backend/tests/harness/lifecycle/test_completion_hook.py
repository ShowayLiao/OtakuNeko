"""P7：run.before_complete Hook 内核的顺序、限制与故障契约测试。"""

from __future__ import annotations

import asyncio

import pytest
from tests.harness.support import make_budget

from harness_core.contracts.completion import (
    CompletionDecision,
    CompletionRequest,
    CompletionSuggestion,
    completion_digest,
)
from harness_core.contracts.execution import PermissionMode
from harness_core.lifecycle.kernel import (
    LifecycleCallOutcome,
    LifecycleCompletionOutcome,
    LifecycleKernel,
)
from harness_core.lifecycle.registry import (
    ExtensionMatch,
    ExtensionPoint,
    ExtensionRegistration,
    ExtensionRegistry,
    LifecycleRegistrationError,
)

_FINAL = "The task is complete."
_ACCEPT = CompletionSuggestion(decision=CompletionDecision.ACCEPT)


class _Hook:
    """Records requests and returns a fixed suggestion, delay or failure."""

    def __init__(
        self,
        suggestion: CompletionSuggestion | object = _ACCEPT,
        *,
        hook_id: str = "hook-1",
        version: str = "1.0",
        delay: float = 0.0,
        error: BaseException | None = None,
    ) -> None:
        self.hook_id = hook_id
        self.hook_version = version
        self._suggestion = suggestion
        self._delay = delay
        self._error = error
        self.requests: list[CompletionRequest] = []

    async def review(self, request: CompletionRequest) -> object:
        self.requests.append(request)
        if self._delay:
            await asyncio.sleep(self._delay)
        if self._error is not None:
            raise self._error
        return self._suggestion


def _request(*, run_id: str = "run-1") -> CompletionRequest:
    return CompletionRequest(
        run_id=run_id,
        run_kind="task",
        state_version=4,
        final_content=_FINAL,
        final_digest=completion_digest(_FINAL),
        permission_mode=PermissionMode.AUTO,
        budget=make_budget(),
        model_calls=1,
        tool_calls=0,
        continuation_count=0,
        max_continuations=3,
    )


def _registration(
    hook: object,
    *,
    order: int = 0,
    timeout_ms: int = 5_000,
    match: ExtensionMatch | None = None,
    singleton: bool = False,
) -> ExtensionRegistration:
    return ExtensionRegistration(
        extension_id=hook.hook_id,  # type: ignore[attr-defined]
        version=hook.hook_version,  # type: ignore[attr-defined]
        point=ExtensionPoint.RUN_BEFORE_COMPLETE,
        order=order,
        match=match or ExtensionMatch(),
        timeout_ms=timeout_ms,
        singleton=singleton,
        handler=hook,
    )


def _kernel(*registrations: ExtensionRegistration) -> LifecycleKernel:
    registry = ExtensionRegistry()
    for registration in registrations:
        registry.register(registration)
    return LifecycleKernel(registry.freeze())


def _review(kernel: LifecycleKernel, request: CompletionRequest) -> LifecycleCompletionOutcome:
    return asyncio.run(kernel.review_completion(request, run_kind="task"))


def test_kernel_rejects_a_handler_without_the_completion_hook_protocol() -> None:
    class _NotAHook:
        hook_id = "not-a-hook"
        hook_version = "1.0"

    with pytest.raises(LifecycleRegistrationError):
        _kernel(_registration(_NotAHook()))


def test_accept_is_an_abstention_and_the_first_continue_wins() -> None:
    accepting = _Hook(_ACCEPT, hook_id="first")
    continuing = _Hook(
        CompletionSuggestion(
            decision=CompletionDecision.CONTINUE,
            instruction="Check the remaining items.",
            reason_code="items_remaining",
        ),
        hook_id="second",
    )
    later = _Hook(
        CompletionSuggestion(
            decision=CompletionDecision.CONTINUE,
            instruction="Keep going.",
        ),
        hook_id="later",
    )

    outcome = _review(
        _kernel(
            _registration(accepting, order=0),
            _registration(continuing, order=1),
            _registration(later, order=2),
        ),
        _request(),
    )

    assert outcome.decision is CompletionDecision.CONTINUE
    assert outcome.extension_id == "second"
    assert outcome.extension_version == "1.0"
    assert outcome.instruction == "Check the remaining items."
    assert outcome.reason_code == "items_remaining"
    assert [len(hook.requests) for hook in (accepting, continuing, later)] == [1, 1, 0]


def test_continue_without_reason_uses_a_safe_default_code() -> None:
    outcome = _review(
        _kernel(
            _registration(
                _Hook(
                    CompletionSuggestion(
                        decision=CompletionDecision.CONTINUE,
                        instruction="Keep going.",
                    )
                )
            )
        ),
        _request(),
    )

    assert outcome.decision is CompletionDecision.CONTINUE
    assert outcome.reason_code == "completion_continued"


def test_failed_hook_records_diagnostics_and_never_continues() -> None:
    failing = _Hook(
        CompletionSuggestion(
            decision=CompletionDecision.CONTINUE,
            instruction="Keep going.",
        ),
        hook_id="failing",
        error=RuntimeError("boom"),
    )
    kernel = _kernel(_registration(failing))

    outcome = _review(kernel, _request())

    assert outcome.decision is CompletionDecision.ACCEPT
    assert outcome.outcome is LifecycleCallOutcome.FAILED
    assert outcome.extension_id is None
    records = [
        record
        for record in kernel.diagnostics
        if record.point is ExtensionPoint.RUN_BEFORE_COMPLETE
    ]
    assert [(record.operation, record.outcome) for record in records] == [
        (completion_digest(_FINAL), LifecycleCallOutcome.FAILED)
    ]
    assert records[0].extension_id == "failing"
    assert not hasattr(records[0], "request")


def test_timeout_and_invalid_result_never_continue() -> None:
    slow = _Hook(
        CompletionSuggestion(
            decision=CompletionDecision.CONTINUE,
            instruction="Keep going.",
        ),
        hook_id="slow",
        delay=0.05,
    )
    invalid = _Hook(object(), hook_id="invalid")

    timeout = _review(_kernel(_registration(slow, timeout_ms=1)), _request())
    malformed = _review(_kernel(_registration(invalid)), _request())

    assert timeout.decision is CompletionDecision.ACCEPT
    assert timeout.outcome is LifecycleCallOutcome.TIMED_OUT
    assert malformed.decision is CompletionDecision.ACCEPT
    assert malformed.outcome is LifecycleCallOutcome.INVALID_RESULT


def test_reentrant_hook_accepts_without_recursing() -> None:
    class _ReentrantHook:
        hook_id = "reentrant"
        hook_version = "1.0"

        def __init__(self) -> None:
            self.kernel: LifecycleKernel | None = None
            self.inner: LifecycleCompletionOutcome | None = None

        async def review(self, request: CompletionRequest) -> CompletionSuggestion:
            assert self.kernel is not None
            self.inner = await self.kernel.review_completion(request, run_kind="task")
            return _ACCEPT

    hook = _ReentrantHook()
    kernel = _kernel(_registration(hook))
    hook.kernel = kernel

    outcome = _review(kernel, _request())

    assert outcome.decision is CompletionDecision.ACCEPT
    assert hook.inner is not None
    assert hook.inner.outcome is LifecycleCallOutcome.REENTRANT


def test_unmatched_hook_reports_not_matched() -> None:
    hook = _Hook()

    outcome = _review(
        _kernel(_registration(hook, match=ExtensionMatch(run_kinds=frozenset({"conversation"})))),
        _request(),
    )

    assert outcome.decision is CompletionDecision.ACCEPT
    assert outcome.outcome is LifecycleCallOutcome.NOT_MATCHED
    assert outcome.extension_id is None
    assert hook.requests == []


def test_multiple_hooks_require_explicit_multi_instance_registration() -> None:
    registry = ExtensionRegistry()
    registry.register(_registration(_Hook(hook_id="one"), singleton=True))
    with pytest.raises(LifecycleRegistrationError):
        registry.register(_registration(_Hook(hook_id="two"), order=1, singleton=True))
