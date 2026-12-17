"""离线可重复的脚本模型。

两个脚本模型走同一 ``ModelGateway`` 合同：同一 Runtime/Loop 必须能替换它们
而不改内核（Batch02 验证）。Fake 不访问网络、不读取环境、不伪造 usage。
"""

from __future__ import annotations

import json
from collections.abc import AsyncIterator, Sequence
from dataclasses import dataclass

from harness_core.contracts.codec import to_jsonable
from harness_core.contracts.context import SourceKind
from harness_core.contracts.models import (
    DecisionKind,
    Disposition,
    FinalAnswer,
    FinishReason,
    ModelCompleted,
    ModelDecision,
    ModelRequest,
    ModelResponse,
    ModelStreamEvent,
    ModelStreamFact,
    ModelStreamFailed,
    ModelStreamOpened,
    ModelTextDelta,
    ModelToolCallBlockClosed,
    ModelToolCallChunk,
    ModelUsage,
    ProviderCapabilities,
    ToolProposal,
    ToolProposalReady,
    UsageAvailability,
)
from harness_core.contracts.reasoning import (
    ProviderContinuation,
    ReasoningCapabilities,
    ReasoningMode,
)
from harness_core.ports.models import ModelCapabilityError


class ScriptedScriptExhausted(RuntimeError):
    """脚本耗尽：测试场景与调用次数不匹配。"""


@dataclass(frozen=True, slots=True, kw_only=True)
class ScriptedTurn:
    decision: ModelDecision
    finish_reason: FinishReason
    usage: ModelUsage | None = None
    latency_ms: int | None = None
    first_token_latency_ms: int | None = None
    safe_error: str | None = None
    provider_continuation: ProviderContinuation | None = None


def scripted_response(
    *,
    request: ModelRequest,
    turn: ScriptedTurn,
    provider_id: str,
    model_id: str,
) -> ModelResponse:
    """把一条 ScriptedTurn 映射为 ModelResponse。

    供 ``ScriptedModel`` 与需要外部释放结算时机的 Fake-only 适配器复用，保证
    usage / latency / TTFT 等字段只有一处映射。
    """

    return ModelResponse(
        model_call_id=request.model_call_id,
        provider_id=provider_id,
        model_id=model_id,
        decision=turn.decision,
        finish_reason=turn.finish_reason,
        usage=turn.usage,
        latency_ms=turn.latency_ms,
        first_token_latency_ms=turn.first_token_latency_ms,
        safe_error=turn.safe_error,
        provider_continuation=turn.provider_continuation,
    )


class ScriptedModel:
    """按顺序返回预置 Decision，并记录每次实际请求。"""

    def __init__(
        self,
        *,
        provider_id: str,
        model_id: str,
        turns: Sequence[ScriptedTurn],
        capabilities: ProviderCapabilities,
        per_run: bool = False,
    ) -> None:
        if not turns:
            raise ValueError("scripted model requires at least one turn")
        self._provider_id = provider_id
        self._model_id = model_id
        self._turns = tuple(turns)
        self._capabilities = capabilities
        self._per_run = per_run
        self._position = 0
        self._positions: dict[str, int] = {}
        self._requests: list[ModelRequest] = []

    @property
    def provider_id(self) -> str:
        return self._provider_id

    @property
    def capabilities(self) -> ProviderCapabilities:
        return self._capabilities

    @property
    def requests(self) -> tuple[ModelRequest, ...]:
        return tuple(self._requests)

    def _next_turn(self, request: ModelRequest) -> ScriptedTurn:
        self._requests.append(request)
        missing = request.required_provider_features - self._capabilities.supported_features
        if missing:
            raise ModelCapabilityError(
                f"{self._provider_id} does not support required features: "
                f"{', '.join(sorted(missing))}"
            )
        position = self._positions.get(request.run_id, 0) if self._per_run else self._position
        if position >= len(self._turns):
            raise ScriptedScriptExhausted(
                f"scripted model {self._provider_id} exhausted after {position} turns"
            )
        turn = self._turns[position]
        if self._per_run:
            self._positions[request.run_id] = position + 1
        else:
            self._position += 1
        return turn

    async def infer(self, request: ModelRequest) -> ModelResponse:
        turn = self._next_turn(request)
        return scripted_response(
            request=request,
            turn=turn,
            provider_id=self._provider_id,
            model_id=self._model_id,
        )

    async def stream_control(self, request: ModelRequest) -> AsyncIterator[ModelStreamFact]:
        if not self._capabilities.supports_stream:
            raise ModelCapabilityError(f"{self._provider_id} does not support streaming")
        response = await self.infer(request)
        offset = 0
        yield ModelStreamOpened(
            model_call_id=request.model_call_id,
            provider_id=self._provider_id,
            ordered_offset=offset,
        )
        offset += 1
        if response.finish_reason is FinishReason.ERROR:
            yield ModelStreamFailed(
                model_call_id=request.model_call_id,
                error_code="model_error",
                ordered_offset=offset,
            )
            return
        if response.safe_error is not None:
            yield ModelStreamFailed(
                model_call_id=request.model_call_id,
                error_code=response.safe_error,
                ordered_offset=offset,
            )
            return
        if response.decision.kind is DecisionKind.FINAL:
            assert response.decision.final is not None
            content = response.decision.final.content
            for start in range(0, len(content), 8):
                yield ModelTextDelta(
                    model_call_id=request.model_call_id,
                    text=content[start : start + 8],
                    ordered_offset=offset,
                )
                offset += 1
        else:
            for proposal_index, proposal in enumerate(response.decision.proposals):
                arguments = json.dumps(
                    to_jsonable(proposal.arguments),
                    ensure_ascii=False,
                    separators=(",", ":"),
                    sort_keys=True,
                )
                midpoint = len(proposal.action_id) // 2
                yield ModelToolCallChunk(
                    model_call_id=request.model_call_id,
                    proposal_index=proposal_index,
                    provider_tool_id=proposal.proposal_id,
                    tool_name_delta=proposal.action_id[:midpoint],
                    ordered_offset=offset,
                )
                offset += 1
                split = max(1, len(arguments) // 2)
                yield ModelToolCallChunk(
                    model_call_id=request.model_call_id,
                    proposal_index=proposal_index,
                    provider_tool_id=proposal.proposal_id,
                    tool_name_delta=proposal.action_id[midpoint:],
                    arguments_delta=arguments[:split],
                    ordered_offset=offset,
                )
                offset += 1
                yield ModelToolCallChunk(
                    model_call_id=request.model_call_id,
                    proposal_index=proposal_index,
                    provider_tool_id=proposal.proposal_id,
                    arguments_delta=arguments[split:],
                    ordered_offset=offset,
                )
                offset += 1
                yield ModelToolCallBlockClosed(
                    model_call_id=request.model_call_id,
                    proposal_index=proposal_index,
                    provider_tool_id=proposal.proposal_id,
                    ordered_offset=offset,
                )
                offset += 1
                yield ToolProposalReady(
                    model_call_id=request.model_call_id,
                    proposal_index=proposal_index,
                    proposal=proposal,
                    provider_tool_id=proposal.proposal_id,
                    ordered_offset=offset,
                )
                offset += 1
        yield ModelCompleted(
            model_call_id=request.model_call_id,
            response=response,
            ordered_offset=offset,
        )

    async def stream(self, request: ModelRequest) -> AsyncIterator[ModelStreamEvent]:
        public_offset = 0
        async for fact in self.stream_control(request):
            event = ModelStreamEvent.project(fact, ordered_offset=public_offset)
            if event is not None:
                yield event
                public_offset += 1


def fake_model_capabilities() -> ProviderCapabilities:
    return ProviderCapabilities(
        supports_tools=True,
        supports_stream=True,
        supports_structured_output=True,
        supports_parallel_tool_calls=False,
        max_context_tokens=8192,
        usage_availability=UsageAvailability.AVAILABLE,
    )


def fake_reasoning_capabilities(protocol: str = "test.thinking.v1") -> ProviderCapabilities:
    """Capabilities for a thinking model that requires native continuation replay."""

    return ProviderCapabilities(
        supports_tools=True,
        supports_stream=True,
        supports_structured_output=True,
        supports_parallel_tool_calls=False,
        max_context_tokens=8192,
        usage_availability=UsageAvailability.AVAILABLE,
        reasoning=ReasoningCapabilities(
            supported=True,
            supported_modes=frozenset(
                {ReasoningMode.AUTO, ReasoningMode.ENABLED, ReasoningMode.DISABLED}
            ),
            default_mode=ReasoningMode.ENABLED,
            supports_effort=True,
            supported_efforts=("low", "high"),
            continuation_protocol=protocol,
            requires_continuation_with_tools=True,
        ),
    )


def scripted_continuation(
    *,
    ref: str,
    protocol: str = "test.thinking.v1",
    provider_id: str = "fake-reasoning",
    reasoning: str = "private reasoning",
) -> ProviderContinuation:
    """Build a provider-private continuation suitable for offline replay tests."""

    return ProviderContinuation(
        ref=ref,
        provider_id=provider_id,
        protocol=protocol,
        payload={"reasoning_content": reasoning},
        tool_call_ids=(),
    )


class FakeModelA(ScriptedModel):
    """先提出一个只读搜索，再给出最终答复。"""

    def __init__(self) -> None:
        proposal = ToolProposal(
            proposal_id="proposal-1",
            capability_id="anime",
            capability_version="1.0.0",
            action_id="search",
            arguments={"query": "科幻"},
        )
        turns = (
            ScriptedTurn(
                decision=ModelDecision(
                    kind=DecisionKind.INVOKE,
                    proposals=(proposal,),
                ),
                finish_reason=FinishReason.TOOL_PROPOSALS,
            ),
            ScriptedTurn(
                decision=ModelDecision(
                    kind=DecisionKind.FINAL,
                    final=FinalAnswer(
                        disposition=Disposition.ANSWERED,
                        content="推荐《星际牛仔》：科幻与西部气质的经典组合。",
                    ),
                ),
                finish_reason=FinishReason.STOP,
                usage=ModelUsage(input_tokens=120, output_tokens=24),
                latency_ms=12,
            ),
        )
        super().__init__(
            provider_id="fake-a",
            model_id="scripted-a",
            turns=turns,
            capabilities=fake_model_capabilities(),
            per_run=True,
        )


class FakeModelB(ScriptedModel):
    """不调用工具，直接给出最终答复；用于证明模型可替换。"""

    def __init__(self) -> None:
        turns = (
            ScriptedTurn(
                decision=ModelDecision(
                    kind=DecisionKind.FINAL,
                    final=FinalAnswer(
                        disposition=Disposition.ANSWERED,
                        content="建议先看看《攻壳机动队》。",
                    ),
                ),
                finish_reason=FinishReason.STOP,
                usage=ModelUsage(input_tokens=80, output_tokens=18),
                latency_ms=8,
            ),
        )
        super().__init__(
            provider_id="fake-b",
            model_id="scripted-b",
            turns=turns,
            capabilities=fake_model_capabilities(),
            per_run=True,
        )


class FakeModelWrite(ScriptedModel):
    """Propose one synthetic write so approval and recovery can be demonstrated offline."""

    def __init__(self) -> None:
        turns = (
            ScriptedTurn(
                decision=ModelDecision(
                    kind=DecisionKind.INVOKE,
                    proposals=(
                        ToolProposal(
                            proposal_id="proposal-synthetic-write",
                            capability_id="synthetic",
                            capability_version="1.0.0",
                            action_id="write",
                            arguments={"resource_id": "offline-demo"},
                        ),
                    ),
                ),
                finish_reason=FinishReason.TOOL_PROPOSALS,
            ),
            ScriptedTurn(
                decision=ModelDecision(
                    kind=DecisionKind.FINAL,
                    final=FinalAnswer(
                        disposition=Disposition.ANSWERED,
                        content="Synthetic write completed after approval.",
                    ),
                ),
                finish_reason=FinishReason.STOP,
                usage=ModelUsage(input_tokens=96, output_tokens=12),
                latency_ms=8,
            ),
        )
        super().__init__(
            provider_id="fake-write",
            model_id="scripted-write",
            turns=turns,
            capabilities=fake_model_capabilities(),
        )

    async def infer(self, request: ModelRequest) -> ModelResponse:
        """Repeat the proposal until a tool result is present in the rebuilt context."""
        self._requests.append(request)
        missing = request.required_provider_features - self._capabilities.supported_features
        if missing:
            raise ModelCapabilityError(
                f"{self._provider_id} does not support required features: "
                f"{', '.join(sorted(missing))}"
            )
        has_tool_result = any(
            message.source.kind is SourceKind.TOOL_RESULT for message in request.messages
        )
        turn = self._turns[1 if has_tool_result else 0]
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


__all__ = [
    "FakeModelA",
    "FakeModelB",
    "FakeModelWrite",
    "ScriptedModel",
    "ScriptedScriptExhausted",
    "ScriptedTurn",
    "fake_model_capabilities",
    "fake_reasoning_capabilities",
    "scripted_continuation",
    "scripted_response",
]
