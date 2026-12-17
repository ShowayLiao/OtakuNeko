"""Suite-level budget control for the benchmark.

The benchmark budget is **independent** from the Harness run budget: the agent
under test cannot raise, reset or inspect it.  The controller is checked before
each case and, for live model suites, before each model call, using committed
provider usage plus a conservative reservation for the next call.

Hard cost caps are only as strong as the provider's per-call predictability.
When a provider cannot bound the next call, the controller records the risk in
the report instead of claiming an absolute hard limit.
"""

from __future__ import annotations

import time
from collections.abc import Callable, Mapping
from dataclasses import dataclass
from typing import Any, cast

from benchmark.contracts import BudgetLimits, CaseMetrics

TOKEN_ESTIMATE_CHARS_PER_TOKEN = 4


class BudgetExhaustedError(RuntimeError):
    """Raised by adapters when the suite budget forbids another model call."""


@dataclass(frozen=True, slots=True)
class BudgetDecision:
    allowed: bool
    limit: str | None = None
    reason: str | None = None

    @property
    def denied(self) -> bool:
        return not self.allowed


@dataclass(frozen=True, slots=True)
class BudgetSnapshot:
    limits: BudgetLimits
    committed_input_tokens: int | None
    committed_output_tokens: int | None
    committed_cost_usd: float | None
    committed_duration_seconds: float
    cases_started: int
    cases_recorded: int
    model_calls: int
    unknown_usage_calls: int
    unknown_cost_calls: int
    exhausted_reason: str | None
    reservation_note: str


def estimate_tokens(text: str | None) -> int:
    """Heuristic admission estimate only; never recorded as measured usage."""

    if not text:
        return 1
    return max(1, len(text) // TOKEN_ESTIMATE_CHARS_PER_TOKEN)


def merge_profile_budget(
    limits: BudgetLimits, profile_budget: Mapping[str, int | float | None]
) -> BudgetLimits:
    """Layer a dataset profile budget under explicit limits.

    Explicit limits always win; the profile only fills in unset limits. Keys
    that ``BudgetLimits`` cannot express (``max_output_tokens``) are ignored
    here and handled by their own gates.
    """

    def pick(field: str, key: str) -> int | float | None:
        explicit: int | float | None = getattr(limits, field)
        if explicit is not None:
            return explicit
        return profile_budget.get(key)

    return BudgetLimits(
        max_cases=cast(int | None, pick("max_cases", "max_cases")),
        max_total_tokens=cast(int | None, pick("max_total_tokens", "max_total_tokens")),
        max_cost_usd=cast(float | None, pick("max_cost_usd", "max_cost_usd")),
        max_total_duration_seconds=limits.max_total_duration_seconds,
        per_case_max_steps=limits.per_case_max_steps,
    )


class SuiteBudgetController:
    """Tracks committed benchmark usage and enforces suite-level limits."""

    def __init__(
        self,
        limits: BudgetLimits | None = None,
        *,
        clock: Callable[[], float] = time.monotonic,
        max_output_tokens_per_call: int | None = None,
    ) -> None:
        self._limits = limits or BudgetLimits()
        self._clock = clock
        self._started = clock()
        self._cases_started = 0
        self._cases_recorded = 0
        self._model_calls = 0
        self._unknown_usage_calls = 0
        self._unknown_cost_calls = 0
        self._input_tokens = 0
        self._output_tokens = 0
        self._cost_usd = 0.0
        self._token_usage_known = True
        self._cost_usage_known = True
        self._max_output_tokens_per_call = max_output_tokens_per_call
        self._exhausted_reason: str | None = None

    # -- limits -----------------------------------------------------------

    @property
    def limits(self) -> BudgetLimits:
        return self._limits

    @property
    def exhausted_reason(self) -> str | None:
        return self._exhausted_reason

    def elapsed_seconds(self) -> float:
        return max(0.0, self._clock() - self._started)

    # -- admission --------------------------------------------------------

    def note_case_started(self) -> BudgetDecision:
        decision = self.can_start_case()
        if decision.denied:
            return decision
        self._cases_started += 1
        return BudgetDecision(allowed=True)

    def can_start_case(self) -> BudgetDecision:
        limits = self._limits
        if limits.max_cases is not None and self._cases_started >= limits.max_cases:
            return self._deny("max_cases", f"case limit {limits.max_cases} reached")
        if limits.max_total_tokens is not None:
            committed = self.committed_tokens()
            if committed is not None and committed >= limits.max_total_tokens:
                return self._deny(
                    "max_total_tokens",
                    f"committed tokens {committed} reached limit {limits.max_total_tokens}",
                )
        if limits.max_cost_usd is not None:
            committed_cost = self.committed_cost_usd()
            if committed_cost is not None and committed_cost >= limits.max_cost_usd:
                return self._deny(
                    "max_cost_usd",
                    f"committed cost {committed_cost:.4f} USD reached limit "
                    f"{limits.max_cost_usd:.4f} USD",
                )
        if (
            limits.max_total_duration_seconds is not None
            and self.elapsed_seconds() >= limits.max_total_duration_seconds
        ):
            return self._deny(
                "max_total_duration_seconds",
                f"elapsed {self.elapsed_seconds():.1f}s reached limit "
                f"{limits.max_total_duration_seconds:.1f}s",
            )
        return BudgetDecision(allowed=True)

    def reserve_tokens_for_call(self, estimated_prompt_tokens: int | None) -> BudgetDecision:
        """Check budget before a model call and reserve its estimated cost.

        The reservation is the estimated prompt plus the provider output cap when
        known.  It is intentionally conservative; actual usage is committed after
        the call and unused reservation is released implicitly.
        """

        limits = self._limits
        if limits.max_total_tokens is None and limits.max_cost_usd is None:
            return BudgetDecision(allowed=True)
        committed = self.committed_tokens()
        if limits.max_total_tokens is not None and committed is not None:
            prompt = estimated_prompt_tokens or 0
            output = self._max_output_tokens_per_call or 0
            if committed + prompt + output > limits.max_total_tokens:
                return self._deny(
                    "max_total_tokens",
                    "reservation would exceed suite token budget "
                    f"({committed} committed + {prompt} prompt + {output} output)",
                )
        # Cost reservation happens only when provider pricing is configured;
        # otherwise the controller reports the gap instead of pretending.
        if (
            limits.max_cost_usd is not None
            and self.committed_cost_usd() is not None
            and self._exhausted_reason == "cost_reservation_unsupported"
        ):
            return self._deny(
                "max_cost_usd",
                "provider produces no pre-call cost bound; only post-call "
                "cumulative cost can be enforced",
            )
        return BudgetDecision(allowed=True)

    def _deny(self, limit: str, reason: str) -> BudgetDecision:
        if self._exhausted_reason is None:
            self._exhausted_reason = reason
        return BudgetDecision(allowed=False, limit=limit, reason=reason)

    # -- accounting -------------------------------------------------------

    def record_model_call(
        self,
        *,
        input_tokens: int | None,
        output_tokens: int | None,
        cost_usd: float | None,
    ) -> None:
        self._model_calls += 1
        for value, attr in (
            (input_tokens, "_input_tokens"),
            (output_tokens, "_output_tokens"),
        ):
            if isinstance(value, int) and value >= 0:
                setattr(self, attr, getattr(self, attr) + value)
            else:
                self._token_usage_known = False
                self._unknown_usage_calls += 1
        if isinstance(cost_usd, (int, float)) and cost_usd >= 0:
            self._cost_usd += float(cost_usd)
        else:
            self._cost_usage_known = False
            self._unknown_cost_calls += 1

    def record_case(self, metrics: CaseMetrics) -> None:
        self._cases_recorded += 1
        if metrics.input_tokens is None and metrics.output_tokens is None:
            self._token_usage_known = False
        # Per-call accounting already committed usage where available; metrics
        # fallback fills only cases without call-level data (e.g. pytest suites).
        if self._model_calls == 0:
            if metrics.input_tokens is not None:
                self._input_tokens += metrics.input_tokens
            if metrics.output_tokens is not None:
                self._output_tokens += metrics.output_tokens
            if metrics.cost_usd is not None:
                self._cost_usd += metrics.cost_usd
        if metrics.cost_usd is None and metrics.cost_source != "unavailable":
            self._cost_usage_known = False

    def committed_tokens(self) -> int | None:
        if not self._token_usage_known:
            return None
        return self._input_tokens + self._output_tokens

    def committed_cost_usd(self) -> float | None:
        if not self._cost_usage_known:
            return None
        return self._cost_usd

    def remaining_tokens(self) -> int | None:
        if self._limits.max_total_tokens is None:
            return None
        committed = self.committed_tokens()
        if committed is None:
            return None
        return max(0, self._limits.max_total_tokens - committed)

    def note_cost_reservation_gap(self) -> None:
        """Record that the provider cannot bound the next call's cost."""

        if self._limits.max_cost_usd is not None and not self._cost_usage_known:
            self._exhausted_reason = "cost_reservation_unsupported"

    def snapshot(self) -> BudgetSnapshot:
        return BudgetSnapshot(
            limits=self._limits,
            committed_input_tokens=self._input_tokens if self._token_usage_known else None,
            committed_output_tokens=self._output_tokens if self._token_usage_known else None,
            committed_cost_usd=self.committed_cost_usd(),
            committed_duration_seconds=self.elapsed_seconds(),
            cases_started=self._cases_started,
            cases_recorded=self._cases_recorded,
            model_calls=self._model_calls,
            unknown_usage_calls=self._unknown_usage_calls,
            unknown_cost_calls=self._unknown_cost_calls,
            exhausted_reason=self._exhausted_reason,
            reservation_note=(
                "Token admission uses committed provider usage plus a conservative "
                "prompt+output reservation. Cost caps are enforced cumulatively; they "
                "are not a guaranteed pre-call hard bound unless the provider exposes "
                "a per-call maximum."
            ),
        )

    def snapshot_dict(self) -> dict[str, Any]:
        snapshot = self.snapshot()
        return {
            "limits": {
                "max_cases": snapshot.limits.max_cases,
                "max_total_tokens": snapshot.limits.max_total_tokens,
                "max_cost_usd": snapshot.limits.max_cost_usd,
                "max_total_duration_seconds": snapshot.limits.max_total_duration_seconds,
                "per_case_max_steps": snapshot.limits.per_case_max_steps,
            },
            "committed_input_tokens": snapshot.committed_input_tokens,
            "committed_output_tokens": snapshot.committed_output_tokens,
            "committed_cost_usd": snapshot.committed_cost_usd,
            "committed_duration_seconds": round(snapshot.committed_duration_seconds, 3),
            "cases_started": snapshot.cases_started,
            "cases_recorded": snapshot.cases_recorded,
            "model_calls": snapshot.model_calls,
            "unknown_usage_calls": snapshot.unknown_usage_calls,
            "unknown_cost_calls": snapshot.unknown_cost_calls,
            "exhausted_reason": snapshot.exhausted_reason,
            "reservation_note": snapshot.reservation_note,
        }


__all__ = [
    "TOKEN_ESTIMATE_CHARS_PER_TOKEN",
    "BudgetDecision",
    "BudgetExhaustedError",
    "BudgetSnapshot",
    "SuiteBudgetController",
    "estimate_tokens",
]
