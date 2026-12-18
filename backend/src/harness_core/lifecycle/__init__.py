"""Trusted Host lifecycle-extension kernel (P2).

The package is the single shared path for:
- immutable Host-time registration and deterministic matching
  (:mod:`harness_core.lifecycle.registry`);
- typed, bounded invocation with isolated failure, timeout, cancellation and
  reentrancy handling plus safe diagnostics
  (:mod:`harness_core.lifecycle.kernel`).

Contract: ``docs/contracts/harness-lifecycle-extensions-v1.md``.
"""

from __future__ import annotations

from harness_core.lifecycle.kernel import (
    LifecycleCallOutcome,
    LifecycleCallRecord,
    LifecycleCompletionOutcome,
    LifecycleContributionOutcome,
    LifecycleKernel,
    LifecyclePauseOutcome,
    LifecyclePolicyOutcome,
    LifecycleReviewOutcome,
)
from harness_core.lifecycle.registry import (
    SINGLETON_POINTS,
    ExtensionMatch,
    ExtensionPoint,
    ExtensionRegistration,
    ExtensionRegistry,
    ExtensionScope,
    LifecycleRegistrationError,
)

__all__ = [
    "SINGLETON_POINTS",
    "ExtensionMatch",
    "ExtensionPoint",
    "ExtensionRegistration",
    "ExtensionRegistry",
    "ExtensionScope",
    "LifecycleCallOutcome",
    "LifecycleCallRecord",
    "LifecycleCompletionOutcome",
    "LifecycleContributionOutcome",
    "LifecycleKernel",
    "LifecyclePauseOutcome",
    "LifecyclePolicyOutcome",
    "LifecycleRegistrationError",
    "LifecycleReviewOutcome",
]
