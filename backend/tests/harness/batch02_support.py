"""Batch02 测试装配辅助：同一 Runtime 可替换 Fake 模型与工具。"""

from __future__ import annotations

from collections.abc import Callable, Sequence
from dataclasses import dataclass
from datetime import datetime

from tests.harness.support import approval_lifecycle, make_budget

from harness_adapters.fakes.tools import FAKE_SEARCH_CAPABILITY, FakeReadOnlySearchTool
from harness_adapters.state.inmemory import InMemoryRunJournal
from harness_core.context.builder import ContextBuilder
from harness_core.contracts.execution import RunBudget, RunRequest, UserInput
from harness_core.contracts.reasoning import ReasoningConfig
from harness_core.contracts.tools import CapabilityDefinition
from harness_core.events.projector import EventProjector
from harness_core.lifecycle.kernel import LifecycleKernel
from harness_core.policy.authorization import ToolPolicy
from harness_core.ports.approval_policy import ApprovalPolicy
from harness_core.ports.approval_reviewer import ApprovalReviewer
from harness_core.ports.artifacts import ToolResultArtifactPort
from harness_core.ports.completion_hook import CompletionHook
from harness_core.ports.context_contributor import ContextContributor
from harness_core.ports.context_observer import ContextObservationObserver
from harness_core.ports.identity import DelegationVerifier
from harness_core.ports.journal import RunJournalPort
from harness_core.ports.memory import MemoryReader
from harness_core.ports.models import ModelGateway
from harness_core.ports.pause_hook import PauseHook
from harness_core.ports.profiles import ProfileReader
from harness_core.ports.tools import ToolExecutionPort, ToolReconciliationPort
from harness_core.ports.trace_observer import TraceObserver
from harness_core.runtime.engine import AgentRuntime
from harness_core.tools.executor import ToolExecutor
from harness_core.tools.registry import StaticCapabilityRegistry
from harness_core.tools.scheduler import ToolScheduler


@dataclass(frozen=True, slots=True)
class RuntimeHarness:
    runtime: AgentRuntime
    journal: RunJournalPort
    registry: StaticCapabilityRegistry
    tool: ToolExecutionPort
    builder: ContextBuilder


def make_runtime(
    *,
    model: ModelGateway,
    definitions: Sequence[CapabilityDefinition] = (FAKE_SEARCH_CAPABILITY,),
    tool: ToolExecutionPort | None = None,
    budget: RunBudget | None = None,
    context_limit: int = 4096,
    instruction: str = "You are a test assistant.",
    clock: Callable[[], datetime] | None = None,
    monotonic_clock: Callable[[], float] | None = None,
    journal: RunJournalPort | None = None,
    reconciliation_port: ToolReconciliationPort | None = None,
    memory_reader: MemoryReader | None = None,
    context_provider: ContextContributor | None = None,
    profile_registry: ProfileReader | None = None,
    context_builder: ContextBuilder | None = None,
    delegation_verifier: DelegationVerifier | None = None,
    tool_scheduler: ToolScheduler | None = None,
    reasoning: ReasoningConfig | None = None,
    artifact_store: ToolResultArtifactPort | None = None,
    approval_reviewer: ApprovalReviewer | None = None,
    approval_policies: Sequence[ApprovalPolicy] = (),
    context_contributors: Sequence[ContextContributor] = (),
    pause_hooks: Sequence[PauseHook] = (),
    completion_hooks: Sequence[CompletionHook] = (),
    trace_observers: Sequence[TraceObserver] = (),
    context_observers: Sequence[ContextObservationObserver] = (),
    lifecycle: LifecycleKernel | None = None,
    max_continuations: int = 3,
) -> RuntimeHarness:
    registry = StaticCapabilityRegistry(definitions)
    execution_port: ToolExecutionPort = tool or FakeReadOnlySearchTool()
    executor = ToolExecutor(
        registry=registry,
        policy=ToolPolicy(),
        port=execution_port,
        reconciliation_port=reconciliation_port,
        delegation_verifier=delegation_verifier,
        artifact_store=artifact_store,
    )
    builder = context_builder or ContextBuilder(
        system_instruction=instruction,
        model_context_limit=context_limit,
        reserved_output_tokens=256,
    )
    journal = journal or InMemoryRunJournal()
    if lifecycle is None:
        lifecycle = approval_lifecycle(
            approval_reviewer,
            approval_policies,
            context_contributors,
            pause_hooks,
            completion_hooks,
            trace_observers,
            context_observers=context_observers,
            required_contributors=((context_provider,) if context_provider is not None else ()),
        )
    runtime = AgentRuntime(
        journal=journal,
        model=model,
        registry=registry,
        tool_executor=executor,
        context_builder=builder,
        projector=EventProjector(),
        budget=budget or make_budget(),
        clock=clock,
        monotonic_clock=monotonic_clock,
        memory_reader=memory_reader,
        profile_registry=profile_registry,
        tool_scheduler=tool_scheduler,
        reasoning=reasoning,
        lifecycle=lifecycle,
        max_continuations=max_continuations,
    )
    return RuntimeHarness(
        runtime=runtime,
        journal=journal,
        registry=registry,
        tool=execution_port,
        builder=builder,
    )


def make_run_request(
    *,
    text: str = "帮我找一部科幻动画",
    session_id: str = "session-1",
    client_request_id: str = "client-request-1",
) -> RunRequest:
    return RunRequest(
        session_id=session_id,
        input=UserInput(text=text, input_ref="input-1"),
        agent_profile_ref="anime-assistant-v1",
        client_request_id=client_request_id,
    )


__all__ = ["RuntimeHarness", "make_run_request", "make_runtime"]
