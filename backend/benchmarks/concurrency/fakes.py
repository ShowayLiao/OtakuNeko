"""Deterministic fakes used by the multi-run concurrency benchmark.

The fakes are intentionally tiny clones of the patterns already proven in
``backend/.artifacts/multirun-audit/test_c8_concurrency.py`` (audit evidence C8)
so the benchmark never introduces a second, incompatible fake-provider protocol.

Concurrency proof rule: overlap is only ever established with ``asyncio.Event`` /
``asyncio.Barrier`` gates and recorded ``in_flight``/``max_in_flight`` counters.
Wall-clock time is a *measurement*, never the proof of concurrency.
"""

from __future__ import annotations

import asyncio
from collections.abc import AsyncIterator, Mapping, Sequence
from dataclasses import replace

from tests.harness.batch02_support import make_run_request
from tests.harness.support import make_context

from harness_adapters.fakes.models import (
    ScriptedModel,
    ScriptedTurn,
    fake_model_capabilities,
)
from harness_adapters.fakes.tools import (
    FAKE_SEARCH_CAPABILITY,
    FAKE_SYNTHETIC_WRITE_CAPABILITY,
    FakeReadOnlySearchTool,
)
from harness_application.identity import AuthenticatedIdentity
from harness_core.contracts.context import (
    ContextMessage,
    ContextSummaryRequest,
    MessageRole,
    SourceKind,
    SourceRef,
    TrustLabel,
)
from harness_core.contracts.execution import ExecutionContext, RunRequest
from harness_core.contracts.models import (
    DecisionKind,
    Disposition,
    FinalAnswer,
    FinishReason,
    ModelDecision,
    ModelRequest,
    ModelResponse,
    ModelStreamEvent,
    ModelStreamFact,
    ModelUsage,
    ToolProposal,
)
from harness_core.contracts.tools import ToolInvocation, ToolResult, ToolStatus
from harness_core.ports.models import ModelCapabilityError

__all__ = [
    "BarrierModel",
    "FakeHttpRequest",
    "GatedSearchTool",
    "KeyedModel",
    "SyntheticWriteTool",
    "TargetRouterModel",
    "final_turn",
    "identity",
    "non_stream_capabilities",
    "pair",
    "search_turn",
    "summary_request",
    "wait_until",
    "write_turn",
]

_PROPOSAL_COUNTER = iter(range(1, 1_000_000))


# --------------------------------------------------------------------------- scripted turns


def final_turn(content: str) -> ScriptedTurn:
    return ScriptedTurn(
        decision=ModelDecision(
            kind=DecisionKind.FINAL,
            final=FinalAnswer(disposition=Disposition.ANSWERED, content=content),
        ),
        finish_reason=FinishReason.STOP,
        usage=ModelUsage(input_tokens=10, output_tokens=5),
    )


def search_turn(query: str = "科幻") -> ScriptedTurn:
    proposal = ToolProposal(
        proposal_id=f"bench-proposal-{next(_PROPOSAL_COUNTER)}",
        capability_id="anime",
        capability_version="1.0.0",
        action_id="search",
        arguments={"query": query},
    )
    return ScriptedTurn(
        decision=ModelDecision(kind=DecisionKind.INVOKE, proposals=(proposal,)),
        finish_reason=FinishReason.TOOL_PROPOSALS,
    )


def write_turn(resource_id: str = "resource-bench") -> ScriptedTurn:
    proposal = ToolProposal(
        proposal_id=f"bench-write-{next(_PROPOSAL_COUNTER)}",
        capability_id="synthetic",
        capability_version="1.0.0",
        action_id="write",
        arguments={"resource_id": resource_id},
    )
    return ScriptedTurn(
        decision=ModelDecision(kind=DecisionKind.INVOKE, proposals=(proposal,)),
        finish_reason=FinishReason.TOOL_PROPOSALS,
    )


def non_stream_capabilities():
    return replace(fake_model_capabilities(), supports_stream=False)


def pair(
    run_id: str,
    *,
    session_id: str | None = None,
    text: str = "请帮我找一部科幻动画",
    principal_id: str = "user-1",
    tenant_id: str = "tenant-1",
    scopes: frozenset[str] | None = None,
    allowlist: tuple[str, ...] = ("anime",),
    client_request_id: str | None = None,
) -> tuple[RunRequest, ExecutionContext]:
    session = session_id or f"session-{run_id}"
    request = make_run_request(
        session_id=session,
        client_request_id=client_request_id or f"request-{run_id}",
        text=text,
    )
    context = make_context(
        run_id=run_id,
        session_id=session,
        principal_id=principal_id,
        tenant_id=tenant_id,
        capability_allowlist=allowlist,
        scopes=scopes if scopes is not None else frozenset({"anime:read"}),
    )
    return request, context


def identity(
    principal_id: str = "user-1",
    tenant_id: str = "tenant-1",
) -> AuthenticatedIdentity:
    return AuthenticatedIdentity(
        principal_id=principal_id,
        principal_kind="user",
        tenant_id=tenant_id,
        roles=frozenset({"user"}),
        scopes=frozenset({"anime:read", "synthetic:write"}),
        capability_allowlist=frozenset({"anime", "synthetic"}),
        policy_version="policy-1",
    )


def summary_request() -> ContextSummaryRequest:
    messages = (
        ContextMessage(
            role=MessageRole.USER,
            content="historical user turn",
            trust=TrustLabel.UNTRUSTED_DATA,
            source=SourceRef(kind=SourceKind.SESSION_HISTORY, ref_id="entry-1"),
        ),
        ContextMessage(
            role=MessageRole.ASSISTANT,
            content="historical assistant turn",
            trust=TrustLabel.UNTRUSTED_DATA,
            source=SourceRef(kind=SourceKind.SESSION_HISTORY, ref_id="entry-2"),
        ),
    )
    return ContextSummaryRequest(
        summary_version=1,
        source_version="transcript-v1",
        entry_refs=("entry-1", "entry-2"),
        source_messages=messages,
    )


async def wait_until(predicate, *, timeout: float = 15.0, interval: float = 0.002) -> None:
    """Poll ``predicate`` inside the event loop; raises TimeoutError with a clear message."""

    loop = asyncio.get_running_loop()
    deadline = loop.time() + timeout
    while not predicate():
        if loop.time() > deadline:
            raise TimeoutError("concurrency gate never reached its expected precondition")
        await asyncio.sleep(interval)


# --------------------------------------------------------------------------- fake gateways


class KeyedModel:
    """Per-run scripted gateway; optional first-call gate proves real overlap."""

    def __init__(
        self,
        scripts: Mapping[str, Sequence[ScriptedTurn]],
        *,
        default: Sequence[ScriptedTurn] | None = None,
        capabilities=None,
        gates: Mapping[str, asyncio.Event] | None = None,
        gate_all: asyncio.Event | None = None,
        fail_runs: frozenset[str] = frozenset(),
        latency_ms: float | None = None,
    ) -> None:
        self._scripts = {run_id: tuple(turns) for run_id, turns in scripts.items()}
        self._default = tuple(default) if default is not None else None
        self._capabilities = capabilities or non_stream_capabilities()
        self._gates = dict(gates or {})
        self._gate_all = gate_all
        self._fail_runs = frozenset(fail_runs)
        self._latency_ms = latency_ms
        self._positions: dict[str, int] = {}
        self.entered: dict[str, asyncio.Event] = {
            run_id: asyncio.Event() for run_id in self._scripts
        }
        self.entered_any = asyncio.Event()
        self.requests: list[ModelRequest] = []
        self.in_flight = 0
        self.max_in_flight = 0

    @property
    def provider_id(self) -> str:
        return "fake-keyed"

    @property
    def capabilities(self):
        return self._capabilities

    def call_count(self, run_id: str) -> int:
        return sum(1 for request in self.requests if request.run_id == run_id)

    def _script(self, run_id: str) -> tuple[ScriptedTurn, ...]:
        if run_id in self._scripts:
            return self._scripts[run_id]
        if self._default is not None:
            return self._default
        raise AssertionError(f"no scripted turns registered for run {run_id!r}")

    async def infer(self, request: ModelRequest) -> ModelResponse:
        run_id = request.run_id
        position = self._positions.get(run_id, 0)
        self.requests.append(request)
        self.entered.setdefault(run_id, asyncio.Event()).set()
        self.entered_any.set()
        self.in_flight += 1
        self.max_in_flight = max(self.max_in_flight, self.in_flight)
        try:
            gate = self._gates.get(run_id) or self._gate_all
            if gate is not None and position == 0:
                await gate.wait()
            if run_id in self._fail_runs:
                raise RuntimeError("synthetic provider explosion")
            script = self._script(run_id)
            if position >= len(script):
                raise AssertionError(f"script exhausted for run {run_id!r}")
            self._positions[run_id] = position + 1
            turn = script[position]
            return ModelResponse(
                model_call_id=request.model_call_id,
                provider_id=self.provider_id,
                model_id="scripted-keyed",
                decision=turn.decision,
                finish_reason=turn.finish_reason,
                usage=turn.usage,
                latency_ms=self._latency_ms if self._latency_ms is not None else turn.latency_ms,
                safe_error=turn.safe_error,
                provider_continuation=turn.provider_continuation,
            )
        finally:
            self.in_flight -= 1

    async def stream_control(self, request: ModelRequest) -> AsyncIterator[ModelStreamFact]:
        raise ModelCapabilityError("benchmark keyed model is non-streaming")
        yield  # pragma: no cover - keeps the function an async generator

    async def stream(self, request: ModelRequest) -> AsyncIterator[ModelStreamEvent]:
        raise ModelCapabilityError("benchmark keyed model is non-streaming")
        yield  # pragma: no cover


class BarrierModel:
    """All ``parties`` runs must reach the model call before any of them proceeds."""

    def __init__(self, parties: int) -> None:
        self._barrier = asyncio.Barrier(parties)
        self._capabilities = non_stream_capabilities()
        self.requests: list[ModelRequest] = []
        self.in_flight = 0
        self.max_in_flight = 0

    @property
    def provider_id(self) -> str:
        return "fake-barrier"

    @property
    def capabilities(self):
        return self._capabilities

    async def infer(self, request: ModelRequest) -> ModelResponse:
        self.requests.append(request)
        self.in_flight += 1
        self.max_in_flight = max(self.max_in_flight, self.in_flight)
        try:
            await asyncio.wait_for(self._barrier.wait(), timeout=30)
        finally:
            self.in_flight -= 1
        turn = final_turn(f"barrier answer for {request.run_id}")
        return ModelResponse(
            model_call_id=request.model_call_id,
            provider_id=self.provider_id,
            model_id="scripted-barrier",
            decision=turn.decision,
            finish_reason=turn.finish_reason,
            usage=turn.usage,
        )

    async def stream_control(self, request: ModelRequest) -> AsyncIterator[ModelStreamFact]:
        raise ModelCapabilityError("barrier model is non-streaming")
        yield  # pragma: no cover

    async def stream(self, request: ModelRequest) -> AsyncIterator[ModelStreamEvent]:
        raise ModelCapabilityError("barrier model is non-streaming")
        yield  # pragma: no cover


class TargetRouterModel:
    """Routes each run to a distinct model target; records the provider actually used."""

    def __init__(
        self,
        routes: Mapping[str, ScriptedModel],
        *,
        gate: asyncio.Event | None = None,
    ) -> None:
        self._routes = dict(routes)
        self._capabilities = non_stream_capabilities()
        self._gate = gate
        self._positions: dict[str, int] = {}
        self.entered: set[str] = set()
        self.provider_by_run: dict[str, str] = {}
        self.requests: list[ModelRequest] = []
        self.in_flight = 0
        self.max_in_flight = 0

    @property
    def provider_id(self) -> str:
        return "fake-router"

    @property
    def capabilities(self):
        return self._capabilities

    async def infer(self, request: ModelRequest) -> ModelResponse:
        route = self._routes.get(request.run_id)
        if route is None:
            raise AssertionError(f"no target routed for run {request.run_id!r}")
        self.requests.append(request)
        position = self._positions.get(request.run_id, 0)
        self._positions[request.run_id] = position + 1
        self.entered.add(request.run_id)
        self.in_flight += 1
        self.max_in_flight = max(self.max_in_flight, self.in_flight)
        try:
            if self._gate is not None and position == 0:
                await self._gate.wait()
            response = await route.infer(request)
        finally:
            self.in_flight -= 1
        self.provider_by_run[request.run_id] = response.provider_id
        return response

    async def stream_control(self, request: ModelRequest) -> AsyncIterator[ModelStreamFact]:
        raise ModelCapabilityError("router model is non-streaming")
        yield  # pragma: no cover

    async def stream(self, request: ModelRequest) -> AsyncIterator[ModelStreamEvent]:
        raise ModelCapabilityError("router model is non-streaming")
        yield  # pragma: no cover


# --------------------------------------------------------------------------- fake tools


class GatedSearchTool:
    """Deterministic read-only search whose invocations block on a shared Event."""

    def __init__(self, *, gate: asyncio.Event | None = None) -> None:
        self._delegate = FakeReadOnlySearchTool()
        self.gate = gate if gate is not None else asyncio.Event()
        self.entered = asyncio.Event()
        self.calls: list[ToolInvocation] = []
        self.in_flight = 0
        self.max_in_flight = 0

    @property
    def invocations(self) -> tuple[ToolInvocation, ...]:
        return tuple(self.calls)

    async def invoke(self, invocation: ToolInvocation, context: ExecutionContext) -> ToolResult:
        self.calls.append(invocation)
        self.entered.set()
        self.in_flight += 1
        self.max_in_flight = max(self.max_in_flight, self.in_flight)
        try:
            await self.gate.wait()
        finally:
            self.in_flight -= 1
        return await self._delegate.invoke(invocation, context)


class SyntheticWriteTool:
    """Side-effect-free stand-in for a write tool that requires approval."""

    def __init__(self) -> None:
        self.invocations: list[ToolInvocation] = []
        self.in_flight = 0
        self.max_in_flight = 0

    async def invoke(self, invocation: ToolInvocation, context: ExecutionContext) -> ToolResult:
        self.invocations.append(invocation)
        self.in_flight += 1
        self.max_in_flight = max(self.max_in_flight, self.in_flight)
        try:
            await asyncio.sleep(0)
        finally:
            self.in_flight -= 1
        return ToolResult(
            invocation_id=invocation.invocation_id,
            status=ToolStatus.SUCCEEDED,
            output={"effect_id": f"effect-{invocation.invocation_id}", "applied": True},
        )


# --------------------------------------------------------------------------- HTTP stand-in


class FakeHttpRequest:
    """Minimal Starlette ``Request`` stand-in: ``_event_stream`` only calls is_disconnected."""

    def __init__(self) -> None:
        self.disconnected = False

    async def is_disconnected(self) -> bool:
        return self.disconnected


__all__ += ["FAKE_SEARCH_CAPABILITY", "FAKE_SYNTHETIC_WRITE_CAPABILITY"]
