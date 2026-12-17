"""Build deterministic scripted models from dataset specs.

Live models are intentionally absent here: fake-mode benchmark runs must never
touch a network. The class below is a thin subclass of the harness
``ScriptedModel`` so the Runtime sees the same ModelGateway contract as
production providers; it only adds benchmark concerns:

* a ``block`` behaviour used to drive the cancellation / restart flows;
* a ``started`` event so a case can wait until the model call is in flight.
"""

from __future__ import annotations

import asyncio
from collections.abc import Sequence

from benchmark.datasets import (
    DecisionSpec,
    ModelSpec,
    ModelTurnSpec,
    TokenUsageSpec,
)
from harness_adapters.fakes.models import (
    ScriptedModel,
    ScriptedTurn,
)
from harness_adapters.fakes.models import (
    fake_model_capabilities as fake_model_capabilities,
)
from harness_core.contracts.models import (
    DecisionKind,
    Disposition,
    FinalAnswer,
    FinishReason,
    ModelDecision,
    ModelRequest,
    ModelResponse,
    ModelUsage,
    ToolProposal,
)

BLOCK_BEHAVIOR = "block"
SCRIPTED_BEHAVIOR = "scripted"


def _usage(spec: TokenUsageSpec | None) -> ModelUsage | None:
    if spec is None:
        return None
    return ModelUsage(
        input_tokens=spec.input_tokens,
        output_tokens=spec.output_tokens,
        cache_read_tokens=spec.cache_read_tokens,
        cache_write_tokens=spec.cache_write_tokens,
        cache_miss_tokens=spec.cache_miss_tokens,
        reasoning_tokens=spec.reasoning_tokens,
        cost_usd_micros=spec.cost_usd_micros,
    )


def _decision(spec: DecisionSpec, *, turn_index: int) -> ModelDecision:
    if spec.kind == "final":
        disposition = Disposition(spec.disposition or Disposition.ANSWERED.value)
        return ModelDecision(
            kind=DecisionKind.FINAL,
            final=FinalAnswer(disposition=disposition, content=spec.content or ""),
        )
    proposals = tuple(
        ToolProposal(
            proposal_id=f"bench-proposal-{turn_index}-{index}",
            capability_id=proposal.capability_id,
            capability_version=proposal.capability_version or "1.0.0",
            action_id=proposal.action_id,
            arguments=dict(proposal.arguments),
        )
        for index, proposal in enumerate(spec.proposals)
    )
    return ModelDecision(kind=DecisionKind.INVOKE, proposals=proposals)


def turn_to_scripted(turn: ModelTurnSpec, *, turn_index: int) -> ScriptedTurn:
    return ScriptedTurn(
        decision=_decision(turn.decision, turn_index=turn_index),
        finish_reason=(
            FinishReason.STOP if turn.decision.kind == "final" else FinishReason.TOOL_PROPOSALS
        ),
        usage=_usage(turn.usage),
        latency_ms=turn.latency_ms,
        safe_error=turn.safe_error,
    )


def build_scripted_turns(spec: ModelSpec, *, skip: int = 0) -> tuple[ScriptedTurn, ...]:
    """Convert dataset turns to harness turns; ``skip`` supports restarts.

    A restarted host receives a fresh model instance, so the benchmark resumes
    the script at the first turn that was not already consumed. The adapter
    passes the number of observed model calls as ``skip`` rather than replaying
    earlier decisions.
    """

    return tuple(
        turn_to_scripted(turn, turn_index=index)
        for index, turn in enumerate(spec.turns[skip:], start=skip)
    )


class BenchmarkScriptedModel(ScriptedModel):
    """Scripted model with an in-flight signal and an optional blocking mode."""

    def __init__(
        self,
        *,
        provider_id: str,
        model_id: str,
        turns: Sequence[ScriptedTurn],
        behavior: str = SCRIPTED_BEHAVIOR,
    ) -> None:
        super().__init__(
            provider_id=provider_id,
            model_id=model_id,
            turns=turns,
            capabilities=fake_model_capabilities(),
            per_run=False,
        )
        self.behavior = behavior
        self.started = asyncio.Event()
        self.call_count = 0

    async def infer(self, request: ModelRequest) -> ModelResponse:
        self.call_count += 1
        self.started.set()
        if self.behavior == BLOCK_BEHAVIOR:
            await asyncio.Event().wait()
        return await super().infer(request)

    def remaining_turns(self) -> int:
        return max(0, len(self._turns) - self._position)  # noqa: SLF001 - harness-owned state


def build_scripted_model(
    spec: ModelSpec,
    *,
    skip: int = 0,
    behavior: str | None = None,
) -> BenchmarkScriptedModel:
    turns = build_scripted_turns(spec, skip=skip)
    if not turns:
        raise ValueError(
            f"model script exhausted after {skip} call(s); add a final turn to the case"
        )
    return BenchmarkScriptedModel(
        provider_id=spec.provider_id,
        model_id=spec.model_id,
        turns=turns,
        behavior=behavior or spec.behavior,
    )


__all__ = [
    "BLOCK_BEHAVIOR",
    "SCRIPTED_BEHAVIOR",
    "BenchmarkScriptedModel",
    "build_scripted_model",
    "build_scripted_turns",
    "turn_to_scripted",
]
