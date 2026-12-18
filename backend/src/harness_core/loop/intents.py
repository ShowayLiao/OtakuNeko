"""Loop 的纯执行意图。"""

from __future__ import annotations

from dataclasses import dataclass

from harness_core.contracts.child_run import CHILD_RUN_ACTION_ID, CHILD_RUN_CAPABILITY_ID
from harness_core.contracts.models import FinalAnswer, ToolProposal


@dataclass(frozen=True, slots=True)
class RecoverContext:
    """Request one bounded model continuation with a smaller context budget."""


@dataclass(frozen=True, slots=True, kw_only=True)
class SummarizeContext:
    """Request a bounded, Runtime-budgeted derived Session summary call."""

    summary_version: int
    source_version: str
    entry_refs: tuple[str, ...]


@dataclass(frozen=True, slots=True)
class CallModel:
    """请求 Runtime 构造下一次模型输入。"""


@dataclass(frozen=True, slots=True, kw_only=True)
class InvokeTool:
    """请求 Runtime 执行一个已由模型提出的只读工具。"""

    proposal: ToolProposal
    model_call_id: str | None = None
    proposal_index: int | None = None


@dataclass(frozen=True, slots=True, kw_only=True)
class StartChildRun:
    """Request a Runtime-controlled child Run from a trusted-profile allowlist."""

    proposal: ToolProposal
    model_call_id: str | None = None
    proposal_index: int | None = None

    def __post_init__(self) -> None:
        if (
            self.proposal.capability_id != CHILD_RUN_CAPABILITY_ID
            or self.proposal.action_id != CHILD_RUN_ACTION_ID
        ):
            raise ValueError("StartChildRun requires the reserved delegation proposal")


@dataclass(frozen=True, slots=True)
class WaitForInFlight:
    """当前模型流、工具结果或审批尚未结算；Runtime 应等待下一个事实。"""


@dataclass(frozen=True, slots=True, kw_only=True)
class Finish:
    """模型给出了最终答复。"""

    final: FinalAnswer


@dataclass(frozen=True, slots=True, kw_only=True)
class Fail:
    """Loop 发现了无法继续的状态；Runtime 负责记录失败。"""

    error_code: str


LoopIntent = (
    CallModel
    | RecoverContext
    | SummarizeContext
    | InvokeTool
    | StartChildRun
    | WaitForInFlight
    | Finish
    | Fail
)


__all__ = [
    "CallModel",
    "Fail",
    "Finish",
    "InvokeTool",
    "LoopIntent",
    "RecoverContext",
    "SummarizeContext",
    "StartChildRun",
    "WaitForInFlight",
]
