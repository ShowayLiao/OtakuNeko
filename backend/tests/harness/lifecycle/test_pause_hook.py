"""P6：run.pause Hook 内核的顺序、故障与隔离契约测试。"""

from __future__ import annotations

import asyncio

import pytest
from tests.harness.support import make_budget

from harness_core.contracts.execution import PermissionMode, RunStatus
from harness_core.contracts.pause import (
    PauseHookRequest,
    PauseSuggestion,
    PauseSuggestionDecision,
)
from harness_core.lifecycle.kernel import (
    LifecycleCallOutcome,
    LifecycleKernel,
    LifecyclePauseOutcome,
)
from harness_core.lifecycle.registry import (
    ExtensionMatch,
    ExtensionPoint,
    ExtensionRegistration,
    ExtensionRegistry,
    LifecycleRegistrationError,
)

_ABSTAIN = PauseSuggestion(decision=PauseSuggestionDecision.ABSTAIN)


class _Hook:
    """Records requests and returns a fixed suggestion, delay or failure."""

    def __init__(
        self,
        suggestion: PauseSuggestion | object = _ABSTAIN,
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
        self.requests: list[PauseHookRequest] = []

    async def suggest(self, request: PauseHookRequest) -> object:
        self.requests.append(request)
        if self._delay:
            await asyncio.sleep(self._delay)
        if self._error is not None:
            raise self._error
        return self._suggestion


def _request(*, run_id: str = "run-1") -> PauseHookRequest:
    return PauseHookRequest(
        run_id=run_id,
        run_kind="task",
        state_version=3,
        status=RunStatus.RUNNING,
        permission_mode=PermissionMode.AUTO,
        budget=make_budget(),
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
        point=ExtensionPoint.RUN_PAUSE,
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


def _suggest(kernel: LifecycleKernel, request: PauseHookRequest) -> LifecyclePauseOutcome:
    return asyncio.run(kernel.suggest_pause(request, run_kind="task"))


def test_kernel_rejects_a_handler_without_the_pause_hook_protocol() -> None:
    class _NotAHook:
        hook_id = "not-a-hook"
        hook_version = "1.0"

    with pytest.raises(LifecycleRegistrationError):
        _kernel(_registration(_NotAHook()))


def test_first_pause_wins_and_abstain_keeps_evaluating() -> None:
    first = _Hook(_ABSTAIN, hook_id="first")
    second = _Hook(
        PauseSuggestion(
            decision=PauseSuggestionDecision.PAUSE,
            reason_code="operator_requested",
        ),
        hook_id="second",
    )
    later = _Hook(PauseSuggestion(decision=PauseSuggestionDecision.PAUSE), hook_id="later")

    outcome = _suggest(
        _kernel(
            _registration(first, order=0),
            _registration(second, order=1),
            _registration(later, order=2),
        ),
        _request(),
    )

    assert outcome.decision is PauseSuggestionDecision.PAUSE
    assert outcome.extension_id == "second"
    assert outcome.reason_code == "operator_requested"
    assert [len(hook.requests) for hook in (first, second, later)] == [1, 1, 0]


def test_pause_without_reason_uses_a_safe_default_code() -> None:
    outcome = _suggest(
        _kernel(_registration(_Hook(PauseSuggestion(decision=PauseSuggestionDecision.PAUSE)))),
        _request(),
    )

    assert outcome.decision is PauseSuggestionDecision.PAUSE
    assert outcome.reason_code == "pause_requested"


def test_failed_hook_records_diagnostics_and_never_pauses() -> None:
    failing = _Hook(
        PauseSuggestion(decision=PauseSuggestionDecision.PAUSE),
        hook_id="failing",
        error=RuntimeError("boom"),
    )
    kernel = _kernel(_registration(failing))

    outcome = _suggest(kernel, _request())

    assert outcome.decision is PauseSuggestionDecision.ABSTAIN
    assert outcome.outcome is LifecycleCallOutcome.FAILED
    # A failed evaluation never pauses, so the aggregate decision stays anonymous;
    # the safe extension identity is recorded on diagnostics instead.
    assert outcome.extension_id is None
    records = [record for record in kernel.diagnostics if record.point is ExtensionPoint.RUN_PAUSE]
    assert [(record.operation, record.outcome) for record in records] == [
        ("run.pause", LifecycleCallOutcome.FAILED)
    ]
    assert records[0].extension_id == "failing"
    # Diagnostics stay safe: no Hook payload or Run content leaks into them.
    assert not hasattr(records[0], "request")


def test_timeout_and_invalid_result_never_pause() -> None:
    slow = _Hook(
        PauseSuggestion(decision=PauseSuggestionDecision.PAUSE),
        hook_id="slow",
        delay=0.05,
    )
    invalid = _Hook(object(), hook_id="invalid")

    timeout = _suggest(_kernel(_registration(slow, timeout_ms=1)), _request())
    malformed = _suggest(_kernel(_registration(invalid)), _request())

    assert timeout.decision is PauseSuggestionDecision.ABSTAIN
    assert timeout.outcome is LifecycleCallOutcome.TIMED_OUT
    assert malformed.decision is PauseSuggestionDecision.ABSTAIN
    assert malformed.outcome is LifecycleCallOutcome.INVALID_RESULT


def test_reentrant_hook_abstains_without_recursing() -> None:
    class _ReentrantHook:
        hook_id = "reentrant"
        hook_version = "1.0"

        def __init__(self) -> None:
            self.kernel: LifecycleKernel | None = None
            self.inner: LifecyclePauseOutcome | None = None

        async def suggest(self, request: PauseHookRequest) -> PauseSuggestion:
            assert self.kernel is not None
            self.inner = await self.kernel.suggest_pause(request, run_kind="task")
            return PauseSuggestion(decision=PauseSuggestionDecision.ABSTAIN)

    hook = _ReentrantHook()
    kernel = _kernel(_registration(hook))
    hook.kernel = kernel

    outcome = _suggest(kernel, _request())

    assert outcome.decision is PauseSuggestionDecision.ABSTAIN
    assert hook.inner is not None
    assert hook.inner.outcome is LifecycleCallOutcome.REENTRANT


@pytest.mark.parametrize("match", [ExtensionMatch(run_kinds=frozenset({"conversation"}))])
def test_unmatched_hook_reports_not_matched(match: ExtensionMatch) -> None:
    hook = _Hook()

    outcome = _suggest(_kernel(_registration(hook, match=match)), _request())

    assert outcome.decision is PauseSuggestionDecision.ABSTAIN
    assert outcome.outcome is LifecycleCallOutcome.NOT_MATCHED
    assert outcome.extension_id is None
    assert hook.requests == []


def test_multiple_hooks_require_explicit_multi_instance_registration() -> None:
    registry = ExtensionRegistry()
    registry.register(_registration(_Hook(hook_id="one"), singleton=True))
    with pytest.raises(LifecycleRegistrationError):
        registry.register(_registration(_Hook(hook_id="two"), order=1, singleton=True))
