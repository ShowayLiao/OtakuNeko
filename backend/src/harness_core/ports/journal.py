"""Run Journal Port。

原子提交 RunState CAS + durable events + invocation facts。P1 的 InMemory
实现只在当前进程有效，不得被声称为崩溃恢复；P2 的事务实现必须保持相同
conformance 语义。
"""

from __future__ import annotations

from typing import Protocol, runtime_checkable

from harness_core.contracts.approval import (
    ApprovalCommandReceipt,
    ApprovalRequest,
)
from harness_core.contracts.events import EventEnvelope
from harness_core.contracts.execution import RunResult, RunState, StepRecord
from harness_core.contracts.interaction import AskUserQuestion, UserInputCommandReceipt
from harness_core.contracts.journal import (
    CommitResult,
    JournalCommit,
    LoopFactRecord,
    ProviderContinuationRecord,
)
from harness_core.contracts.models import FinalAnswer
from harness_core.contracts.session import (
    CancelCommandReceipt,
    PauseCommandReceipt,
    ResumeCommandReceipt,
)
from harness_core.contracts.tools import ToolInvocation, ToolResult
from harness_core.state.checkpoint import RunCheckpoint


@runtime_checkable
class RunJournalPort(Protocol):
    async def commit(self, commit: JournalCommit) -> CommitResult: ...

    async def accept_fact(self, fact: LoopFactRecord) -> LoopFactRecord: ...

    async def list_facts(
        self,
        run_id: str,
        *,
        after_sequence: int = 0,
    ) -> tuple[LoopFactRecord, ...]: ...

    async def load_run(self, run_id: str) -> RunState | None: ...

    async def load_checkpoint(self, run_id: str) -> RunCheckpoint | None: ...

    async def list_unfinished_runs(self) -> tuple[RunState, ...]:
        """Every Run that has not reached a terminal status (active-run queries)."""
        ...

    async def list_events(
        self,
        run_id: str,
        *,
        after_sequence: int = 0,
        limit: int | None = None,
    ) -> tuple[EventEnvelope, ...]: ...

    async def list_steps(self, run_id: str) -> tuple[StepRecord, ...]: ...

    async def load_invocation(self, invocation_id: str) -> ToolInvocation | None: ...

    async def load_result(self, invocation_id: str) -> ToolResult | None: ...

    async def load_run_result(self, run_id: str) -> RunResult | None: ...

    async def load_final_answer(self, run_id: str) -> FinalAnswer | None: ...

    async def load_latest_provider_continuation(
        self, run_id: str
    ) -> ProviderContinuationRecord | None: ...

    async def load_cancel_receipt(self, command_id: str) -> CancelCommandReceipt | None: ...

    async def has_cancel_receipt(self, run_id: str) -> bool: ...

    async def save_cancel_receipt(self, receipt: CancelCommandReceipt) -> CancelCommandReceipt: ...

    async def load_resume_receipt(self, command_id: str) -> ResumeCommandReceipt | None: ...

    async def claim_resume_receipt(
        self, receipt: ResumeCommandReceipt
    ) -> tuple[ResumeCommandReceipt, bool]: ...

    async def complete_resume_receipt(
        self, receipt: ResumeCommandReceipt
    ) -> ResumeCommandReceipt: ...

    async def load_pause_receipt(self, command_id: str) -> PauseCommandReceipt | None: ...

    async def save_pause_receipt(self, receipt: PauseCommandReceipt) -> PauseCommandReceipt: ...

    async def load_approval(self, approval_id: str) -> ApprovalRequest | None: ...

    async def load_approval_receipt(self, command_id: str) -> ApprovalCommandReceipt | None: ...

    async def commit_approval_resolution(
        self,
        *,
        expected_state_version: int,
        expected: ApprovalRequest,
        updated: ApprovalRequest,
        receipt: ApprovalCommandReceipt,
    ) -> ApprovalCommandReceipt: ...

    async def load_question(self, question_id: str) -> AskUserQuestion | None: ...

    async def load_user_input_receipt(self, command_id: str) -> UserInputCommandReceipt | None: ...

    async def commit_user_input(
        self,
        *,
        commit: JournalCommit,
        fact: LoopFactRecord,
    ) -> tuple[CommitResult, LoopFactRecord]:
        """Atomically commit the accepted answer and its ToolResult loop fact.

        The commit must contain the answered question, its command receipt, the
        succeeded invocation result, the clearing of ``pending_question_ref`` and
        the ``RECOVERING`` RunState; the fact is accepted in the same
        transaction so a crash cannot expose an answer that the Loop cannot see.
        """
        ...


__all__ = ["RunJournalPort"]
