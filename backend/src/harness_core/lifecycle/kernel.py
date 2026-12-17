"""Typed, bounded invocation of registered lifecycle extensions.

The kernel turns a frozen registry into one call path per trigger point. It
owns the shared execution contract of every extension: deterministic selection,
one bound operation identity, a per-registration timeout, cancellation
propagation, exception and invalid-result isolation, reentrancy rejection, and
bounded safe diagnostics. It never mutates Run state, budget or the Journal.

Contract: ``docs/contracts/harness-lifecycle-extensions-v1.md`` §1–§2.
"""

from __future__ import annotations

import asyncio
import time
from collections import deque
from collections.abc import Callable, Sequence
from dataclasses import dataclass, replace
from datetime import UTC, datetime
from enum import StrEnum
from typing import cast

from harness_core.contracts.approval_policy import (
    ApprovalPolicyDecision,
    ApprovalPolicyRequest,
)
from harness_core.contracts.approval_reviewer import (
    ApprovalReviewRequest,
    ApprovalReviewResult,
)
from harness_core.contracts.codec import digest_json, format_utc
from harness_core.contracts.completion import (
    CompletionDecision,
    CompletionRequest,
    CompletionSuggestion,
)
from harness_core.contracts.context import (
    ContextFragment,
    ContextProviderRequest,
    ContextProviderResult,
    ContextSourceRule,
    SourceRef,
    context_source_key,
)
from harness_core.contracts.context_trace import ContextObservation
from harness_core.contracts.events import EventEnvelope
from harness_core.contracts.execution import ExecutionContext
from harness_core.contracts.pause import (
    PauseHookRequest,
    PauseSuggestion,
    PauseSuggestionDecision,
)
from harness_core.ports.approval_policy import ApprovalPolicy
from harness_core.ports.approval_reviewer import ApprovalReviewer
from harness_core.ports.completion_hook import CompletionHook
from harness_core.ports.context_contributor import (
    ContextContributor,
    ContextSourceUnavailable,
)
from harness_core.ports.context_observer import ContextObservationObserver
from harness_core.ports.pause_hook import PauseHook
from harness_core.ports.trace_observer import TraceObserver

from .registry import (
    CONTEXT_OBSERVATION_EXTENSION_POINTS,
    ExtensionPoint,
    ExtensionRegistration,
    ExtensionRegistry,
    ExtensionScope,
    LifecycleRegistrationError,
)


class LifecycleCallOutcome(StrEnum):
    """Terminal classification of one extension invocation."""

    RETURNED = "returned"
    TIMED_OUT = "timed_out"
    CANCELLED = "cancelled"
    FAILED = "failed"
    INVALID_RESULT = "invalid_result"
    NOT_MATCHED = "not_matched"
    REENTRANT = "reentrant"


@dataclass(frozen=True, slots=True, kw_only=True)
class LifecycleCallRecord:
    """Safe diagnostic projection: identities, outcomes and timing only.

    Payloads, prompts, arguments and reviewer reasons are intentionally absent;
    they stay on their own approval/evidence records.
    """

    point: ExtensionPoint
    run_id: str
    operation: str
    outcome: LifecycleCallOutcome
    occurred_at: str
    elapsed_ms: int
    extension_id: str | None = None
    extension_version: str | None = None


@dataclass(frozen=True, slots=True, kw_only=True)
class LifecycleReviewOutcome:
    """Result of one ``approval.review`` invocation."""

    outcome: LifecycleCallOutcome
    extension_id: str | None = None
    extension_version: str | None = None
    result: ApprovalReviewResult | None = None
    elapsed_ms: int = 0

    def __post_init__(self) -> None:
        if self.outcome is not LifecycleCallOutcome.RETURNED:
            if self.result is not None:
                raise LifecycleRegistrationError("unreturned review cannot carry a result")
            return
        if not isinstance(self.result, ApprovalReviewResult):
            raise LifecycleRegistrationError("returned review must carry a review result")
        if self.extension_id is None or self.extension_version is None:
            raise LifecycleRegistrationError("returned review must name its extension")


def _elapsed_ms(started: float) -> int:
    return max(0, int((time.monotonic() - started) * 1000))


@dataclass(frozen=True, slots=True, kw_only=True)
class LifecyclePolicyOutcome:
    """Aggregated result of one ``approval.policy`` evaluation.

    ``extension_id``/``extension_version`` name the policy that produced the
    decisive verdict; they stay ``None`` when every policy abstained or no
    policy matched. A failed, timed-out or invalid policy resolves to ``DENY``.
    """

    decision: ApprovalPolicyDecision
    outcome: LifecycleCallOutcome
    extension_id: str | None = None
    extension_version: str | None = None
    elapsed_ms: int = 0

    def __post_init__(self) -> None:
        if not isinstance(self.decision, ApprovalPolicyDecision):
            raise LifecycleRegistrationError("policy decision must be a typed decision")
        if not isinstance(self.outcome, LifecycleCallOutcome):
            raise LifecycleRegistrationError("policy outcome must be a call outcome")
        if (self.extension_id is None) != (self.extension_version is None):
            raise LifecycleRegistrationError("policy identity must be complete or absent")


@dataclass(frozen=True, slots=True, kw_only=True)
class LifecycleContributionOutcome:
    """Aggregated candidates of one ``context.contribute`` build operation.

    Contributions stay candidates: the Runtime merges them with ordinary source
    fragments and the ContextBuilder still owns dedupe, budget, truncation and
    final assembly. ``required_failure`` carries a fixed safe code when a
    required source failed; optional failures only add a safe warning code.
    """

    outcome: LifecycleCallOutcome
    fragments: tuple[ContextFragment, ...] = ()
    excluded_sources: tuple[SourceRef, ...] = ()
    warnings: tuple[str, ...] = ()
    required_failure: str | None = None
    context_rules: tuple[tuple[str, ContextSourceRule], ...] = ()
    elapsed_ms: int = 0

    def __post_init__(self) -> None:
        if not isinstance(self.outcome, LifecycleCallOutcome):
            raise LifecycleRegistrationError("contribution outcome must be a call outcome")
        if not all(isinstance(fragment, ContextFragment) for fragment in self.fragments):
            raise LifecycleRegistrationError("contribution fragments must be ContextFragment")
        if not all(isinstance(source, SourceRef) for source in self.excluded_sources):
            raise LifecycleRegistrationError("excluded contributions must be SourceRef")
        keys: set[str] = set()
        for key, rule in self.context_rules:
            if not isinstance(rule, ContextSourceRule):
                raise LifecycleRegistrationError("context rules must be ContextSourceRule")
            if rule.source_id != key:
                raise LifecycleRegistrationError(
                    "a bound context rule must carry the identity of its source"
                )
            if key in keys:
                raise LifecycleRegistrationError("bound context rules must have unique sources")
            keys.add(key)


_CONTRIBUTION_FAILURE_CODES: dict[LifecycleCallOutcome, str] = {
    LifecycleCallOutcome.TIMED_OUT: "context_contribution_timeout",
    LifecycleCallOutcome.FAILED: "context_contribution_failed",
    LifecycleCallOutcome.INVALID_RESULT: "context_contribution_invalid",
    LifecycleCallOutcome.REENTRANT: "context_contribution_reentrant",
}


@dataclass(frozen=True, slots=True, kw_only=True)
class LifecyclePauseOutcome:
    """Aggregated advice of one ``run.pause`` evaluation.

    ``decision`` stays ``ABSTAIN`` unless one hook proposed a pause; the first
    ``pause`` in stable order wins and later hooks are not consulted. Hook
    failures, timeouts, invalid results and reentrancy never pause a Run and
    only surface their fixed safe code through diagnostics.
    """

    decision: PauseSuggestionDecision
    outcome: LifecycleCallOutcome
    extension_id: str | None = None
    extension_version: str | None = None
    reason_code: str | None = None
    elapsed_ms: int = 0

    def __post_init__(self) -> None:
        if not isinstance(self.decision, PauseSuggestionDecision):
            raise LifecycleRegistrationError("pause decision must be a typed decision")
        if not isinstance(self.outcome, LifecycleCallOutcome):
            raise LifecycleRegistrationError("pause outcome must be a call outcome")
        if (self.extension_id is None) != (self.extension_version is None):
            raise LifecycleRegistrationError("pause identity must be complete or absent")


@dataclass(frozen=True, slots=True, kw_only=True)
class LifecycleCompletionOutcome:
    """Aggregated advice of one ``run.before_complete`` evaluation.

    The first ``continue`` in stable order wins and stops the evaluation;
    ``accept`` counts as abstention. Failures, timeouts, invalid results and
    reentrancy never continue a Run: the candidate keeps its normal success
    outcome and only diagnostics record the fixed failure outcome.
    """

    decision: CompletionDecision
    outcome: LifecycleCallOutcome
    extension_id: str | None = None
    extension_version: str | None = None
    instruction: str | None = None
    reason_code: str | None = None
    elapsed_ms: int = 0

    def __post_init__(self) -> None:
        if not isinstance(self.decision, CompletionDecision):
            raise LifecycleRegistrationError("completion decision must be a typed decision")
        if not isinstance(self.outcome, LifecycleCallOutcome):
            raise LifecycleRegistrationError("completion outcome must be a call outcome")
        if (self.extension_id is None) != (self.extension_version is None):
            raise LifecycleRegistrationError("completion identity must be complete or absent")
        if self.decision is CompletionDecision.CONTINUE:
            if self.extension_id is None or self.instruction is None:
                raise LifecycleRegistrationError(
                    "a continued completion requires an advising hook and instruction"
                )
        elif self.instruction is not None:
            raise LifecycleRegistrationError("accepted completion must not carry an instruction")


class LifecycleKernel:
    """Immutable settlement of the Host registration plus per-call isolation."""

    def __init__(
        self,
        registry: ExtensionRegistry,
        *,
        clock: Callable[[], datetime] | None = None,
        diagnostics_limit: int = 256,
    ) -> None:
        if not isinstance(registry, ExtensionRegistry) or not registry.is_frozen:
            raise LifecycleRegistrationError("kernel requires a frozen extension registry")
        if (
            isinstance(diagnostics_limit, bool)
            or not isinstance(diagnostics_limit, int)
            or diagnostics_limit < 1
        ):
            raise LifecycleRegistrationError("diagnostics_limit must be a positive int")
        for registration in registry.registrations(ExtensionPoint.APPROVAL_REVIEW):
            if not isinstance(registration.handler, ApprovalReviewer):
                raise LifecycleRegistrationError(
                    "approval.review handler must implement ApprovalReviewer"
                )
        for registration in registry.registrations(ExtensionPoint.APPROVAL_POLICY):
            if not isinstance(registration.handler, ApprovalPolicy):
                raise LifecycleRegistrationError(
                    "approval.policy handler must implement ApprovalPolicy"
                )
        for registration in registry.registrations(ExtensionPoint.CONTEXT_CONTRIBUTE):
            if not isinstance(registration.handler, ContextContributor):
                raise LifecycleRegistrationError(
                    "context.contribute handler must implement ContextContributor"
                )
        for registration in registry.registrations(ExtensionPoint.RUN_PAUSE):
            if not isinstance(registration.handler, PauseHook):
                raise LifecycleRegistrationError("run.pause handler must implement PauseHook")
        for registration in registry.registrations(ExtensionPoint.RUN_BEFORE_COMPLETE):
            if not isinstance(registration.handler, CompletionHook):
                raise LifecycleRegistrationError(
                    "run.before_complete handler must implement CompletionHook"
                )
        for registration in registry.registrations(ExtensionPoint.EVENT_COMMITTED):
            if not isinstance(registration.handler, TraceObserver):
                raise LifecycleRegistrationError(
                    "event.committed handler must implement TraceObserver"
                )
        for point in CONTEXT_OBSERVATION_EXTENSION_POINTS:
            for registration in registry.registrations(point):
                if not isinstance(registration.handler, ContextObservationObserver):
                    raise LifecycleRegistrationError(
                        f"{point.value} handler must implement ContextObservationObserver"
                    )
        self._registry = registry
        self._clock = clock or (lambda: datetime.now(UTC))
        context_registrations = registry.registrations(ExtensionPoint.CONTEXT_CONTRIBUTE)
        self._context_registry_digest: str | None = (
            None
            if not context_registrations
            else digest_json(
                [
                    registration.context_extension_digest_input()
                    for registration in context_registrations
                ]
            )
        )
        self._active: set[tuple[str, ExtensionPoint]] = set()
        self._diagnostics: deque[LifecycleCallRecord] = deque(maxlen=diagnostics_limit)
        observed_limit = max(256, diagnostics_limit * 4)
        self._observed_keys: set[tuple[str, str]] = set()
        self._observed_order: deque[tuple[str, str]] = deque(maxlen=observed_limit)
        self._observed_context_keys: set[tuple[str, str]] = set()
        self._observed_context_order: deque[tuple[str, str]] = deque(maxlen=observed_limit)

    @property
    def registry(self) -> ExtensionRegistry:
        return self._registry

    @property
    def diagnostics(self) -> tuple[LifecycleCallRecord, ...]:
        """Bounded recent invocations, oldest first (safe metadata only)."""

        return tuple(self._diagnostics)

    @property
    def context_registry_digest(self) -> str | None:
        """Deterministic digest of the frozen ``context.contribute`` registrations.

        It covers registration identity, order, required-ness and the optional
        placement rule only; contributor payloads never enter the digest. ``None``
        means this Host registered no context contributor, so the default path
        stays byte-identical to a Run without contributions.
        """

        return self._context_registry_digest

    def reviewer_identity(
        self,
        *,
        run_kind: str,
        capability_id: str | None,
        action_id: str | None,
    ) -> tuple[str, str] | None:
        """Identity of the reviewer that would serve this scope, without calling it.

        The Runtime needs this to attribute a budget refusal to the real
        reviewer before it starts the model reservation.
        """

        registration = self._select_single(
            ExtensionPoint.APPROVAL_REVIEW,
            ExtensionScope(
                run_kind=run_kind,
                capability_id=capability_id,
                action_id=action_id,
            ),
        )
        if registration is None:
            return None
        return (registration.extension_id, registration.version)

    async def review(
        self,
        request: ApprovalReviewRequest,
        *,
        run_kind: str,
    ) -> LifecycleReviewOutcome:
        """Invoke the single matched reviewer with the shared execution contract."""

        if not isinstance(request, ApprovalReviewRequest):
            raise TypeError("request must be an ApprovalReviewRequest")
        registration = self._select_single(
            ExtensionPoint.APPROVAL_REVIEW,
            ExtensionScope(
                run_kind=run_kind,
                capability_id=request.capability_id,
                action_id=request.action_id,
            ),
        )
        if registration is None:
            return self._record(
                ExtensionPoint.APPROVAL_REVIEW,
                request.run_id,
                request.invocation_id,
                LifecycleCallOutcome.NOT_MATCHED,
                started=time.monotonic(),
            )
        key = (request.run_id, ExtensionPoint.APPROVAL_REVIEW)
        if key in self._active:
            return self._record(
                ExtensionPoint.APPROVAL_REVIEW,
                request.run_id,
                request.invocation_id,
                LifecycleCallOutcome.REENTRANT,
                started=time.monotonic(),
                registration=registration,
            )
        self._active.add(key)
        started = time.monotonic()
        outcome = LifecycleCallOutcome.FAILED
        value: ApprovalReviewResult | None = None
        reviewer = cast(ApprovalReviewer, registration.handler)
        try:
            try:
                candidate: object = await asyncio.wait_for(
                    reviewer.review(request),
                    timeout=registration.timeout_ms / 1000,
                )
            except TimeoutError:
                outcome = LifecycleCallOutcome.TIMED_OUT
            except asyncio.CancelledError:
                outcome = LifecycleCallOutcome.CANCELLED
                raise
            except Exception:
                outcome = LifecycleCallOutcome.FAILED
            else:
                if isinstance(candidate, ApprovalReviewResult):
                    outcome = LifecycleCallOutcome.RETURNED
                    value = candidate
                else:
                    outcome = LifecycleCallOutcome.INVALID_RESULT
        finally:
            self._active.discard(key)
            elapsed = _elapsed_ms(started)
            self._diagnostics.append(
                LifecycleCallRecord(
                    point=ExtensionPoint.APPROVAL_REVIEW,
                    run_id=request.run_id,
                    operation=request.invocation_id,
                    outcome=outcome,
                    occurred_at=format_utc(self._clock()),
                    elapsed_ms=elapsed,
                    extension_id=registration.extension_id,
                    extension_version=registration.version,
                )
            )
        return LifecycleReviewOutcome(
            outcome=outcome,
            extension_id=registration.extension_id,
            extension_version=registration.version,
            result=value,
            elapsed_ms=elapsed,
        )

    async def decide_policy(
        self,
        request: ApprovalPolicyRequest,
        *,
        run_kind: str,
    ) -> LifecyclePolicyOutcome:
        """Evaluate every matched policy in stable order and aggregate.

        ``Deny`` outranks human approval, which outranks abstention. A timeout,
        exception or invalid verdict is treated as ``Deny`` because a broken
        policy may never widen execution. Cancellation propagates.
        """

        if not isinstance(request, ApprovalPolicyRequest):
            raise TypeError("request must be an ApprovalPolicyRequest")
        scope = ExtensionScope(
            run_kind=run_kind,
            capability_id=request.capability_id,
            action_id=request.action_id,
        )
        candidates = self._registry.match(ExtensionPoint.APPROVAL_POLICY, scope)
        started = time.monotonic()
        if not candidates:
            return self._record_policy(
                request.run_id,
                request.invocation_id,
                LifecycleCallOutcome.NOT_MATCHED,
                ApprovalPolicyDecision.ABSTAIN,
                started=started,
            )
        key = (request.run_id, ExtensionPoint.APPROVAL_POLICY)
        if key in self._active:
            return self._record_policy(
                request.run_id,
                request.invocation_id,
                LifecycleCallOutcome.REENTRANT,
                ApprovalPolicyDecision.DENY,
                started=started,
            )
        self._active.add(key)
        decision = ApprovalPolicyDecision.ABSTAIN
        decisive: ExtensionRegistration | None = None
        aggregate = LifecycleCallOutcome.RETURNED
        try:
            for registration in candidates:
                call_started = time.monotonic()
                policy = cast(ApprovalPolicy, registration.handler)
                candidate: object = None
                call_outcome = LifecycleCallOutcome.FAILED
                try:
                    candidate = await asyncio.wait_for(
                        policy.decide(request),
                        timeout=registration.timeout_ms / 1000,
                    )
                except TimeoutError:
                    call_outcome = LifecycleCallOutcome.TIMED_OUT
                except asyncio.CancelledError:
                    call_outcome = LifecycleCallOutcome.CANCELLED
                    raise
                except Exception:
                    call_outcome = LifecycleCallOutcome.FAILED
                else:
                    if isinstance(candidate, ApprovalPolicyDecision):
                        call_outcome = LifecycleCallOutcome.RETURNED
                    else:
                        call_outcome = LifecycleCallOutcome.INVALID_RESULT
                finally:
                    self._diagnostics.append(
                        LifecycleCallRecord(
                            point=ExtensionPoint.APPROVAL_POLICY,
                            run_id=request.run_id,
                            operation=request.invocation_id,
                            outcome=call_outcome,
                            occurred_at=format_utc(self._clock()),
                            elapsed_ms=_elapsed_ms(call_started),
                            extension_id=registration.extension_id,
                            extension_version=registration.version,
                        )
                    )
                if call_outcome is not LifecycleCallOutcome.RETURNED:
                    # Broken policies can only narrow execution: deny.
                    aggregate = call_outcome
                    decision = ApprovalPolicyDecision.DENY
                    decisive = registration
                    break
                if candidate is ApprovalPolicyDecision.DENY:
                    decision = ApprovalPolicyDecision.DENY
                    decisive = registration
                    break
                if (
                    candidate is ApprovalPolicyDecision.REQUIRE_HUMAN_APPROVAL
                    and decision is ApprovalPolicyDecision.ABSTAIN
                ):
                    decision = ApprovalPolicyDecision.REQUIRE_HUMAN_APPROVAL
                    decisive = registration
        finally:
            self._active.discard(key)
        return LifecyclePolicyOutcome(
            decision=decision,
            outcome=aggregate,
            extension_id=None if decisive is None else decisive.extension_id,
            extension_version=None if decisive is None else decisive.version,
            elapsed_ms=_elapsed_ms(started),
        )

    def has_point(self, point: ExtensionPoint) -> bool:
        """Whether any Host registration exists for ``point``."""

        return self._registry.has_extensions(point)

    async def contribute_context(
        self,
        request: ContextProviderRequest,
        context: ExecutionContext,
        *,
        run_kind: str,
    ) -> LifecycleContributionOutcome:
        """Invoke every matched contributor in stable order and aggregate.

        Optional failures record a fixed reason code and continue with the
        remaining sources; a failed required source stops the build so the
        Runtime can fail closed with its safe code. Cancellation propagates.
        """

        if not isinstance(request, ContextProviderRequest):
            raise TypeError("request must be a ContextProviderRequest")
        scope = ExtensionScope(run_kind=run_kind)
        candidates = self._registry.match(ExtensionPoint.CONTEXT_CONTRIBUTE, scope)
        started = time.monotonic()
        if not candidates:
            return self._record_contribution(
                request.run_id,
                request.model_call_id,
                LifecycleCallOutcome.NOT_MATCHED,
                started=started,
            )
        key = (request.run_id, ExtensionPoint.CONTEXT_CONTRIBUTE)
        if key in self._active:
            code = _CONTRIBUTION_FAILURE_CODES[LifecycleCallOutcome.REENTRANT]
            if any(registration.required for registration in candidates):
                return self._record_contribution(
                    request.run_id,
                    request.model_call_id,
                    LifecycleCallOutcome.REENTRANT,
                    started=started,
                    required_failure=code,
                )
            return self._record_contribution(
                request.run_id,
                request.model_call_id,
                LifecycleCallOutcome.REENTRANT,
                started=started,
                warnings=(code,),
            )
        self._active.add(key)
        fragments: list[ContextFragment] = []
        excluded: list[SourceRef] = []
        warnings: list[str] = []
        known_refs: set[str] = set()
        bound_rules: dict[str, ContextSourceRule] = {}
        aggregate = LifecycleCallOutcome.RETURNED
        required_failure: str | None = None
        try:
            for registration in candidates:
                call_started = time.monotonic()
                contributor = cast(ContextContributor, registration.handler)
                candidate: object = None
                call_outcome = LifecycleCallOutcome.FAILED
                failure_code: str | None = None
                try:
                    candidate = await asyncio.wait_for(
                        contributor.contribute(request, context),
                        timeout=registration.timeout_ms / 1000,
                    )
                except TimeoutError:
                    call_outcome = LifecycleCallOutcome.TIMED_OUT
                except asyncio.CancelledError:
                    call_outcome = LifecycleCallOutcome.CANCELLED
                    raise
                except ContextSourceUnavailable as unavailable:
                    # The contributor's own validated safe code is the only
                    # substitute for the fixed failure code; it is still a
                    # bounded machine code, never free text.
                    call_outcome = LifecycleCallOutcome.FAILED
                    failure_code = unavailable.safe_error_code
                except Exception:
                    call_outcome = LifecycleCallOutcome.FAILED
                else:
                    if isinstance(candidate, ContextProviderResult):
                        call_outcome = LifecycleCallOutcome.RETURNED
                    else:
                        call_outcome = LifecycleCallOutcome.INVALID_RESULT
                finally:
                    self._diagnostics.append(
                        LifecycleCallRecord(
                            point=ExtensionPoint.CONTEXT_CONTRIBUTE,
                            run_id=request.run_id,
                            operation=request.model_call_id,
                            outcome=call_outcome,
                            occurred_at=format_utc(self._clock()),
                            elapsed_ms=_elapsed_ms(call_started),
                            extension_id=registration.extension_id,
                            extension_version=registration.version,
                        )
                    )
                if call_outcome is not LifecycleCallOutcome.RETURNED:
                    code = failure_code or _CONTRIBUTION_FAILURE_CODES[call_outcome]
                    if registration.required:
                        aggregate = call_outcome
                        required_failure = code
                        break
                    warnings.append(code)
                    continue
                result = cast(ContextProviderResult, candidate)
                accepted_sources: list[SourceRef] = []
                for fragment in result.fragments:
                    ref = fragment.source.ref_id
                    if ref in known_refs:
                        warnings.append("context_contribution_conflict")
                        continue
                    known_refs.add(ref)
                    fragments.append(fragment)
                    accepted_sources.append(fragment.source)
                for source in result.excluded_sources:
                    if source.ref_id in known_refs:
                        warnings.append("context_contribution_conflict")
                        continue
                    known_refs.add(source.ref_id)
                    excluded.append(source)
                if not self._bind_context_rule(
                    registration,
                    accepted_sources=accepted_sources,
                    returned_fragments=result.fragments,
                    bound=bound_rules,
                    warnings=warnings,
                ):
                    if registration.required:
                        aggregate = LifecycleCallOutcome.INVALID_RESULT
                        required_failure = "context_contribution_invalid"
                        break
                    warnings.append("context_contribution_invalid")
        finally:
            self._active.discard(key)
        return LifecycleContributionOutcome(
            outcome=aggregate,
            fragments=tuple(fragments),
            excluded_sources=tuple(excluded),
            warnings=tuple(dict.fromkeys(warnings)),
            required_failure=required_failure,
            context_rules=tuple(bound_rules.items()),
            elapsed_ms=_elapsed_ms(started),
        )

    async def review_completion(
        self,
        request: CompletionRequest,
        *,
        run_kind: str,
    ) -> LifecycleCompletionOutcome:
        """Collect ``run.before_complete`` advice for one successful candidate.

        Invoked only before the terminal transaction. A ``continue`` must be
        adopted by the Runtime under its own guards; the kernel never mutates
        Run state, budget or the final answer.
        """

        if not isinstance(request, CompletionRequest):
            raise TypeError("request must be a CompletionRequest")
        scope = ExtensionScope(run_kind=run_kind)
        candidates = self._registry.match(ExtensionPoint.RUN_BEFORE_COMPLETE, scope)
        started = time.monotonic()
        if not candidates:
            return self._record_completion(
                request,
                LifecycleCallOutcome.NOT_MATCHED,
                started=started,
            )
        key = (request.run_id, ExtensionPoint.RUN_BEFORE_COMPLETE)
        if key in self._active:
            return self._record_completion(
                request,
                LifecycleCallOutcome.REENTRANT,
                started=started,
            )
        self._active.add(key)
        aggregate = LifecycleCallOutcome.RETURNED
        decisive: ExtensionRegistration | None = None
        advice: CompletionSuggestion | None = None
        try:
            for registration in candidates:
                call_started = time.monotonic()
                hook = cast(CompletionHook, registration.handler)
                suggestion: object = None
                call_outcome = LifecycleCallOutcome.FAILED
                try:
                    suggestion = await asyncio.wait_for(
                        hook.review(request),
                        timeout=registration.timeout_ms / 1000,
                    )
                    if isinstance(suggestion, CompletionSuggestion):
                        call_outcome = LifecycleCallOutcome.RETURNED
                    else:
                        call_outcome = LifecycleCallOutcome.INVALID_RESULT
                        suggestion = None
                except TimeoutError:
                    call_outcome = LifecycleCallOutcome.TIMED_OUT
                except asyncio.CancelledError:
                    call_outcome = LifecycleCallOutcome.CANCELLED
                    raise
                except Exception:
                    call_outcome = LifecycleCallOutcome.FAILED
                finally:
                    self._diagnostics.append(
                        LifecycleCallRecord(
                            point=ExtensionPoint.RUN_BEFORE_COMPLETE,
                            run_id=request.run_id,
                            operation=request.final_digest,
                            outcome=call_outcome,
                            occurred_at=format_utc(self._clock()),
                            elapsed_ms=_elapsed_ms(call_started),
                            extension_id=registration.extension_id,
                            extension_version=registration.version,
                        )
                    )
                if call_outcome is LifecycleCallOutcome.RETURNED and isinstance(
                    suggestion, CompletionSuggestion
                ):
                    if suggestion.decision is CompletionDecision.CONTINUE:
                        advice = suggestion
                        decisive = registration
                        break
                    continue
                if aggregate is LifecycleCallOutcome.RETURNED:
                    aggregate = call_outcome
        finally:
            self._active.discard(key)
        return LifecycleCompletionOutcome(
            decision=(
                CompletionDecision.CONTINUE if advice is not None else CompletionDecision.ACCEPT
            ),
            outcome=aggregate,
            extension_id=None if decisive is None else decisive.extension_id,
            extension_version=None if decisive is None else decisive.version,
            instruction=None if advice is None else advice.instruction,
            reason_code=(
                None if advice is None else (advice.reason_code or "completion_continued")
            ),
            elapsed_ms=_elapsed_ms(started),
        )

    def _record_completion(
        self,
        request: CompletionRequest,
        outcome: LifecycleCallOutcome,
        *,
        started: float,
    ) -> LifecycleCompletionOutcome:
        elapsed = _elapsed_ms(started)
        self._diagnostics.append(
            LifecycleCallRecord(
                point=ExtensionPoint.RUN_BEFORE_COMPLETE,
                run_id=request.run_id,
                operation=request.final_digest,
                outcome=outcome,
                occurred_at=format_utc(self._clock()),
                elapsed_ms=elapsed,
            )
        )
        return LifecycleCompletionOutcome(
            decision=CompletionDecision.ACCEPT,
            outcome=outcome,
            elapsed_ms=elapsed,
        )

    async def suggest_pause(
        self,
        request: PauseHookRequest,
        *,
        run_kind: str,
    ) -> LifecyclePauseOutcome:
        """Collect ``run.pause`` advice from matched hooks in stable order.

        The first ``pause`` wins and stops the evaluation; abstentions, failed
        calls, timeouts and invalid results never pause a Run. Cancellation
        propagates. Only safe identities and codes reach diagnostics.
        """

        if not isinstance(request, PauseHookRequest):
            raise TypeError("request must be a PauseHookRequest")
        scope = ExtensionScope(run_kind=run_kind)
        candidates = self._registry.match(ExtensionPoint.RUN_PAUSE, scope)
        started = time.monotonic()
        if not candidates:
            return self._record_pause(
                request.run_id,
                LifecycleCallOutcome.NOT_MATCHED,
                started=started,
            )
        key = (request.run_id, ExtensionPoint.RUN_PAUSE)
        if key in self._active:
            return self._record_pause(
                request.run_id,
                LifecycleCallOutcome.REENTRANT,
                started=started,
            )
        self._active.add(key)
        aggregate = LifecycleCallOutcome.RETURNED
        decisive: ExtensionRegistration | None = None
        reason_code: str | None = None
        try:
            for registration in candidates:
                call_started = time.monotonic()
                hook = cast(PauseHook, registration.handler)
                suggestion: object = None
                call_outcome = LifecycleCallOutcome.FAILED
                try:
                    suggestion = await asyncio.wait_for(
                        hook.suggest(request),
                        timeout=registration.timeout_ms / 1000,
                    )
                except TimeoutError:
                    call_outcome = LifecycleCallOutcome.TIMED_OUT
                except asyncio.CancelledError:
                    call_outcome = LifecycleCallOutcome.CANCELLED
                    raise
                except Exception:
                    call_outcome = LifecycleCallOutcome.FAILED
                else:
                    if isinstance(suggestion, PauseSuggestion):
                        call_outcome = LifecycleCallOutcome.RETURNED
                    else:
                        call_outcome = LifecycleCallOutcome.INVALID_RESULT
                finally:
                    self._diagnostics.append(
                        LifecycleCallRecord(
                            point=ExtensionPoint.RUN_PAUSE,
                            run_id=request.run_id,
                            operation="run.pause",
                            outcome=call_outcome,
                            occurred_at=format_utc(self._clock()),
                            elapsed_ms=_elapsed_ms(call_started),
                            extension_id=registration.extension_id,
                            extension_version=registration.version,
                        )
                    )
                if call_outcome is not LifecycleCallOutcome.RETURNED:
                    if aggregate is LifecycleCallOutcome.RETURNED:
                        aggregate = call_outcome
                    continue
                advice = cast(PauseSuggestion, suggestion)
                if advice.decision is PauseSuggestionDecision.PAUSE:
                    decisive = registration
                    reason_code = advice.reason_code or "pause_requested"
                    break
        finally:
            self._active.discard(key)
        return LifecyclePauseOutcome(
            decision=(
                PauseSuggestionDecision.ABSTAIN
                if decisive is None
                else PauseSuggestionDecision.PAUSE
            ),
            outcome=aggregate,
            extension_id=None if decisive is None else decisive.extension_id,
            extension_version=None if decisive is None else decisive.version,
            reason_code=reason_code,
            elapsed_ms=_elapsed_ms(started),
        )

    async def observe_event(
        self,
        event: EventEnvelope,
        *,
        run_kind: str,
    ) -> LifecycleCallOutcome:
        """Deliver one committed event to matched observers in stable order.

        Delivery is best-effort and never blocks or fails a Run: failures,
        timeouts and invalid deliveries only reach bounded diagnostics.
        Replayed events are not delivered twice to the same observer.
        Cancellation still propagates so shutdown is prompt.
        """

        if not isinstance(event, EventEnvelope):
            raise TypeError("event must be an EventEnvelope")
        scope = ExtensionScope(run_kind=run_kind)
        candidates = self._registry.match(ExtensionPoint.EVENT_COMMITTED, scope)
        started = time.monotonic()
        if not candidates:
            return self._record_observation(
                event.run_id,
                event.event_id,
                LifecycleCallOutcome.NOT_MATCHED,
                started=started,
            )
        key = (event.run_id, ExtensionPoint.EVENT_COMMITTED)
        if key in self._active:
            return self._record_observation(
                event.run_id,
                event.event_id,
                LifecycleCallOutcome.REENTRANT,
                started=started,
            )
        self._active.add(key)
        aggregate = LifecycleCallOutcome.RETURNED
        try:
            for registration in candidates:
                dedupe_key = (registration.extension_id, event.event_id)
                if dedupe_key in self._observed_keys:
                    continue
                self._remember_observed(dedupe_key)
                call_started = time.monotonic()
                observer = cast(TraceObserver, registration.handler)
                call_outcome = LifecycleCallOutcome.FAILED
                try:
                    await asyncio.wait_for(
                        observer.observe(event),
                        timeout=registration.timeout_ms / 1000,
                    )
                except TimeoutError:
                    call_outcome = LifecycleCallOutcome.TIMED_OUT
                except asyncio.CancelledError:
                    call_outcome = LifecycleCallOutcome.CANCELLED
                    raise
                except Exception:
                    call_outcome = LifecycleCallOutcome.FAILED
                else:
                    call_outcome = LifecycleCallOutcome.RETURNED
                finally:
                    self._diagnostics.append(
                        LifecycleCallRecord(
                            point=ExtensionPoint.EVENT_COMMITTED,
                            run_id=event.run_id,
                            operation=event.event_id,
                            outcome=call_outcome,
                            occurred_at=format_utc(self._clock()),
                            elapsed_ms=_elapsed_ms(call_started),
                            extension_id=registration.extension_id,
                            extension_version=registration.version,
                        )
                    )
                if (
                    call_outcome is not LifecycleCallOutcome.RETURNED
                    and aggregate is LifecycleCallOutcome.RETURNED
                ):
                    aggregate = call_outcome
        finally:
            self._active.discard(key)
        return aggregate

    async def observe_context(
        self,
        point: ExtensionPoint | str,
        observation: ContextObservation,
        *,
        run_kind: str,
    ) -> LifecycleCallOutcome:
        """Deliver one context observation to matched read-only observers.

        Delivery is best-effort: observer failures, timeouts and invalid
        deliveries only reach bounded diagnostics and never fail the Run.
        Cancellation still propagates. Replayed observations are delivered at
        most once per observer.
        """

        if not isinstance(observation, ContextObservation):
            raise TypeError("observation must be a ContextObservation")
        if not isinstance(point, ExtensionPoint):
            try:
                point = ExtensionPoint(point)
            except ValueError:
                raise LifecycleRegistrationError(f"unknown extension point {point!r}") from None
        if point not in CONTEXT_OBSERVATION_EXTENSION_POINTS:
            raise LifecycleRegistrationError(f"{point.value} is not a context observation point")
        if observation.point != point.value:
            raise LifecycleRegistrationError(
                "observation point must match the triggered extension point"
            )
        scope = ExtensionScope(run_kind=run_kind)
        candidates = self._registry.match(point, scope)
        started = time.monotonic()
        if not candidates:
            return self._record_context_observation(
                point,
                observation,
                LifecycleCallOutcome.NOT_MATCHED,
                started=started,
            )
        key = (observation.run_id, point)
        if key in self._active:
            return self._record_context_observation(
                point,
                observation,
                LifecycleCallOutcome.REENTRANT,
                started=started,
            )
        self._active.add(key)
        aggregate = LifecycleCallOutcome.RETURNED
        try:
            for registration in candidates:
                dedupe_key = (registration.extension_id, observation.observation_id)
                if dedupe_key in self._observed_context_keys:
                    continue
                self._remember_context_observed(dedupe_key)
                call_started = time.monotonic()
                observer = cast(ContextObservationObserver, registration.handler)
                call_outcome = LifecycleCallOutcome.FAILED
                try:
                    await asyncio.wait_for(
                        observer.observe_context(observation),
                        timeout=registration.timeout_ms / 1000,
                    )
                except TimeoutError:
                    call_outcome = LifecycleCallOutcome.TIMED_OUT
                except asyncio.CancelledError:
                    call_outcome = LifecycleCallOutcome.CANCELLED
                    raise
                except Exception:
                    call_outcome = LifecycleCallOutcome.FAILED
                else:
                    call_outcome = LifecycleCallOutcome.RETURNED
                finally:
                    self._diagnostics.append(
                        LifecycleCallRecord(
                            point=point,
                            run_id=observation.run_id,
                            operation=observation.observation_id,
                            outcome=call_outcome,
                            occurred_at=format_utc(self._clock()),
                            elapsed_ms=_elapsed_ms(call_started),
                            extension_id=registration.extension_id,
                            extension_version=registration.version,
                        )
                    )
                if (
                    call_outcome is not LifecycleCallOutcome.RETURNED
                    and aggregate is LifecycleCallOutcome.RETURNED
                ):
                    aggregate = call_outcome
        finally:
            self._active.discard(key)
        return aggregate

    def _remember_context_observed(self, key: tuple[str, str]) -> None:
        if len(self._observed_context_order) == self._observed_context_order.maxlen:
            evicted = self._observed_context_order[0]
            self._observed_context_keys.discard(evicted)
        self._observed_context_order.append(key)
        self._observed_context_keys.add(key)

    def _record_context_observation(
        self,
        point: ExtensionPoint,
        observation: ContextObservation,
        outcome: LifecycleCallOutcome,
        *,
        started: float,
    ) -> LifecycleCallOutcome:
        self._diagnostics.append(
            LifecycleCallRecord(
                point=point,
                run_id=observation.run_id,
                operation=observation.observation_id,
                outcome=outcome,
                occurred_at=format_utc(self._clock()),
                elapsed_ms=_elapsed_ms(started),
            )
        )
        return outcome

    def _remember_observed(self, key: tuple[str, str]) -> None:
        if len(self._observed_order) == self._observed_order.maxlen:
            evicted = self._observed_order[0]
            self._observed_keys.discard(evicted)
        self._observed_order.append(key)
        self._observed_keys.add(key)

    def _record_observation(
        self,
        run_id: str,
        event_id: str,
        outcome: LifecycleCallOutcome,
        *,
        started: float,
    ) -> LifecycleCallOutcome:
        self._diagnostics.append(
            LifecycleCallRecord(
                point=ExtensionPoint.EVENT_COMMITTED,
                run_id=run_id,
                operation=event_id,
                outcome=outcome,
                occurred_at=format_utc(self._clock()),
                elapsed_ms=_elapsed_ms(started),
            )
        )
        return outcome

    def _record_pause(
        self,
        run_id: str,
        outcome: LifecycleCallOutcome,
        *,
        started: float,
    ) -> LifecyclePauseOutcome:
        elapsed = _elapsed_ms(started)
        self._diagnostics.append(
            LifecycleCallRecord(
                point=ExtensionPoint.RUN_PAUSE,
                run_id=run_id,
                operation="run.pause",
                outcome=outcome,
                occurred_at=format_utc(self._clock()),
                elapsed_ms=elapsed,
            )
        )
        return LifecyclePauseOutcome(
            decision=PauseSuggestionDecision.ABSTAIN,
            outcome=outcome,
            elapsed_ms=elapsed,
        )

    @staticmethod
    def _bind_context_rule(
        registration: ExtensionRegistration,
        *,
        accepted_sources: Sequence[SourceRef],
        returned_fragments: Sequence[ContextFragment],
        bound: dict[str, ContextSourceRule],
        warnings: list[str],
    ) -> bool:
        """Bind one registration's optional rule to the sources it really supplied.

        A concrete rule must match exactly one returned source; a wildcard claims
        every accepted source of this registration. Sources dropped by a ref
        conflict are never bound. ``False`` means the registration result is
        invalid; the caller applies the required/optional failure policy.
        """

        rule = registration.context_rule
        if rule is None:
            return True
        if rule.source_id == ContextSourceRule.WILDCARD_SOURCE_ID:
            targets = list(accepted_sources)
        else:
            matched = [
                fragment.source
                for fragment in returned_fragments
                if context_source_key(fragment.source) == rule.source_id
            ]
            if len(matched) != 1:
                return False
            source = matched[0]
            targets = [source] if source in accepted_sources else []
        for source in targets:
            key = context_source_key(source)
            if key in bound:
                # Two registrations may never silently overwrite one binding.
                warnings.append("context_contribution_conflict")
                continue
            bound[key] = replace(rule, source_id=key)
        return True

    def _record_contribution(
        self,
        run_id: str,
        operation: str,
        outcome: LifecycleCallOutcome,
        *,
        started: float,
        warnings: tuple[str, ...] = (),
        required_failure: str | None = None,
        context_rules: tuple[tuple[str, ContextSourceRule], ...] = (),
    ) -> LifecycleContributionOutcome:
        elapsed = _elapsed_ms(started)
        self._diagnostics.append(
            LifecycleCallRecord(
                point=ExtensionPoint.CONTEXT_CONTRIBUTE,
                run_id=run_id,
                operation=operation,
                outcome=outcome,
                occurred_at=format_utc(self._clock()),
                elapsed_ms=elapsed,
            )
        )
        return LifecycleContributionOutcome(
            outcome=outcome,
            warnings=warnings,
            required_failure=required_failure,
            context_rules=context_rules,
            elapsed_ms=elapsed,
        )

    def _select_single(
        self,
        point: ExtensionPoint,
        scope: ExtensionScope,
    ) -> ExtensionRegistration | None:
        candidates = self._registry.match(point, scope)
        if len(candidates) > 1:
            raise LifecycleRegistrationError(f"{point.value} must resolve to exactly one extension")
        return candidates[0] if candidates else None

    def _record_policy(
        self,
        run_id: str,
        operation: str,
        outcome: LifecycleCallOutcome,
        decision: ApprovalPolicyDecision,
        *,
        started: float,
    ) -> LifecyclePolicyOutcome:
        elapsed = _elapsed_ms(started)
        self._diagnostics.append(
            LifecycleCallRecord(
                point=ExtensionPoint.APPROVAL_POLICY,
                run_id=run_id,
                operation=operation,
                outcome=outcome,
                occurred_at=format_utc(self._clock()),
                elapsed_ms=elapsed,
            )
        )
        return LifecyclePolicyOutcome(
            decision=decision,
            outcome=outcome,
            elapsed_ms=elapsed,
        )

    def _record(
        self,
        point: ExtensionPoint,
        run_id: str,
        operation: str,
        outcome: LifecycleCallOutcome,
        *,
        started: float,
        registration: ExtensionRegistration | None = None,
    ) -> LifecycleReviewOutcome:
        elapsed = _elapsed_ms(started)
        self._diagnostics.append(
            LifecycleCallRecord(
                point=point,
                run_id=run_id,
                operation=operation,
                outcome=outcome,
                occurred_at=format_utc(self._clock()),
                elapsed_ms=elapsed,
                extension_id=None if registration is None else registration.extension_id,
                extension_version=None if registration is None else registration.version,
            )
        )
        return LifecycleReviewOutcome(
            outcome=outcome,
            extension_id=None if registration is None else registration.extension_id,
            extension_version=None if registration is None else registration.version,
            elapsed_ms=elapsed,
        )


__all__ = [
    "LifecycleCallOutcome",
    "LifecycleCallRecord",
    "LifecycleCompletionOutcome",
    "LifecycleContributionOutcome",
    "LifecycleKernel",
    "LifecyclePauseOutcome",
    "LifecyclePolicyOutcome",
    "LifecycleReviewOutcome",
]
