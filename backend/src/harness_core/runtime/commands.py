"""受信 Runtime 命令入口；命令只请求 Runtime 转换状态。"""

from __future__ import annotations

from collections.abc import Awaitable, Callable, Mapping, Sequence

from harness_core.contracts.approval import (
    ApprovalCommandReceipt,
    SubmitApprovalCommand,
)
from harness_core.contracts.codec import digest_json
from harness_core.contracts.context import (
    ContextMessage,
    ContextSummaryBinding,
    ContextSummaryRequest,
    SessionHistoryProjection,
)
from harness_core.contracts.execution import TERMINAL_RUN_STATUSES, ExecutionContext, RunState
from harness_core.contracts.interaction import (
    SubmitUserInputCommand,
    UserInputCommandReceipt,
)
from harness_core.contracts.message_input import InputReferenceProjection
from harness_core.contracts.profile import Profile
from harness_core.contracts.reasoning import ProviderContinuation
from harness_core.contracts.session import (
    CancelCommandReceipt,
    CancelRunCommand,
    CommandActor,
    CreateRunCommand,
    PauseCommandReceipt,
    PauseRunCommand,
)
from harness_core.ports.admission import RunAdmissionPort
from harness_core.ports.journal import RunJournalPort
from harness_core.ports.session_history import SessionHistoryAccess
from harness_core.runtime.approval import ApprovalCommandError, validate_approval_actor
from harness_core.runtime.engine import AgentRuntime, ModelProgressSink, RunOutcome
from harness_core.runtime.interaction import UserInputCommandError, validate_question_actor


class RuntimeCommandError(RuntimeError):
    """Runtime command could not be applied."""


class CommandVersionConflict(RuntimeCommandError):
    def __init__(self, *, run_id: str, expected: int, actual: int) -> None:
        self.run_id = run_id
        self.expected = expected
        self.actual = actual
        super().__init__(
            f"run {run_id!r} state_version conflict: expected {expected}, actual {actual}"
        )


class CommandReplayConflict(RuntimeCommandError):
    """A command id was reused with a different canonical command."""


class CommandRunNotFound(RuntimeCommandError):
    """The command actor cannot access the referenced Run."""


def can_cancel_run(owner: CommandActor, actor: CommandActor) -> bool:
    """The execution actor or its direct user subject may stop a Run."""

    return owner.same_execution_identity(actor) or (
        actor.principal_kind == "user"
        and actor.delegation_ref is None
        and actor.authorization_subject_ref == actor.principal_id
        and owner.authorization_subject_ref == actor.principal_id
        and owner.tenant_id == actor.tenant_id
        and owner.run_kind == actor.run_kind
        and owner.session_id == actor.session_id
        and owner.task_query_id == actor.task_query_id
    )


def can_pause_run(owner: CommandActor, actor: CommandActor) -> bool:
    """The execution actor or its direct user subject may pause a Run."""

    return can_cancel_run(owner, actor)


class RuntimeCommandService:
    def __init__(
        self,
        *,
        runtime: AgentRuntime,
        journal: RunJournalPort,
        admission: RunAdmissionPort,
    ) -> None:
        self._runtime = runtime
        self._journal = journal
        self._admission = admission

    async def create(
        self,
        command: CreateRunCommand,
        *,
        profile: Profile | None = None,
        history: Sequence[ContextMessage] = (),
        summary_request: ContextSummaryRequest | None = None,
        summary_coverage: Sequence[ContextMessage] = (),
        summary_sink: Callable[[ContextSummaryRequest, str, str], Awaitable[None]] | None = None,
        persisted_summary: ContextSummaryBinding | None = None,
        history_projection: SessionHistoryProjection | None = None,
        session_history_access: SessionHistoryAccess | None = None,
        progress_sink: ModelProgressSink | None = None,
        continuations: Mapping[str, ProviderContinuation] | None = None,
        input_references: Sequence[InputReferenceProjection] = (),
    ) -> RunOutcome:
        return await self._runtime.run(
            command.request,
            command.execution_context,
            profile=profile,
            history=history,
            summary_request=summary_request,
            summary_coverage=summary_coverage,
            summary_sink=summary_sink,
            persisted_summary=persisted_summary,
            history_projection=history_projection,
            session_history_access=session_history_access,
            progress_sink=progress_sink,
            continuations=continuations,
            input_references=input_references,
        )

    async def cancel(
        self,
        command: CancelRunCommand,
        *,
        context: ExecutionContext | None = None,
        profile: Profile | None = None,
    ) -> RunState:
        fingerprint = digest_json(command.to_dict())
        previous = await self._journal.load_cancel_receipt(command.command_id)
        if previous is not None:
            if previous.command_digest != fingerprint or previous.run_id != command.run_id:
                raise CommandReplayConflict(
                    f"command_id {command.command_id!r} was reused with different content"
                )
            await self._cancel_runtime(command, context=context, profile=profile)
            return previous.state

        owner = await self._admission.owner_for_run(command.run_id)
        if owner is None or not can_cancel_run(owner, command.actor):
            raise CommandRunNotFound("run does not exist in the actor's session scope")

        current = await self._journal.load_run(command.run_id)
        if current is None:
            raise CommandRunNotFound("run does not exist in the actor's session scope")
        if current.state_version != command.expected_state_version:
            raise CommandVersionConflict(
                run_id=command.run_id,
                expected=command.expected_state_version,
                actual=current.state_version,
            )

        receipt = await self._journal.save_cancel_receipt(
            CancelCommandReceipt(
                command_id=command.command_id,
                command_digest=fingerprint,
                run_id=command.run_id,
                state=current,
            )
        )
        await self._cancel_runtime(command, context=context, profile=profile)
        return receipt.state

    async def _cancel_runtime(
        self,
        command: CancelRunCommand,
        *,
        context: ExecutionContext | None,
        profile: Profile | None,
    ) -> None:
        if context is None and profile is None:
            await self._runtime.cancel(command.run_id)
        else:
            await self._runtime.cancel(command.run_id, context=context, profile=profile)
        state = await self._journal.load_run(command.run_id)
        await self._admission.complete(
            command.actor,
            run_id=command.run_id,
            terminal=state is not None and state.status in TERMINAL_RUN_STATUSES,
            run_missing=state is None,
        )

    async def pause(self, command: PauseRunCommand) -> RunState:
        fingerprint = digest_json(command.to_dict())
        previous = await self._journal.load_pause_receipt(command.command_id)
        if previous is not None:
            if previous.command_digest != fingerprint or previous.run_id != command.run_id:
                raise CommandReplayConflict(
                    f"command_id {command.command_id!r} was reused with different content"
                )
            return previous.state

        owner = await self._admission.owner_for_run(command.run_id)
        if owner is None or not can_pause_run(owner, command.actor):
            raise CommandRunNotFound("run does not exist in the actor's session scope")

        current = await self._journal.load_run(command.run_id)
        if current is None:
            raise CommandRunNotFound("run does not exist in the actor's session scope")
        if current.state_version != command.expected_state_version:
            raise CommandVersionConflict(
                run_id=command.run_id,
                expected=command.expected_state_version,
                actual=current.state_version,
            )
        receipt = await self._journal.save_pause_receipt(
            PauseCommandReceipt(
                command_id=command.command_id,
                command_digest=fingerprint,
                run_id=command.run_id,
                state=current,
            )
        )
        await self._runtime.request_pause(
            command.run_id,
            reason_code="command_requested",
            command_id=command.command_id,
        )
        return receipt.state

    async def submit_approval(
        self,
        command: SubmitApprovalCommand,
    ) -> ApprovalCommandReceipt:
        approval = await self._journal.load_approval(command.approval_id)
        if approval is None or approval.run_id != command.run_id:
            raise CommandRunNotFound("run does not exist in the actor's session scope")
        if approval.run_kind != "task":
            # Task approvals bind to a durable Task Query; the Runtime resolves and
            # validates that record with the same TaskQueryPort used for admission.
            try:
                validate_approval_actor(approval, command.actor)
            except ApprovalCommandError as exc:
                raise CommandRunNotFound("run does not exist in the actor's session scope") from exc
        return await self._runtime.submit_approval(command)

    async def submit_user_input(
        self,
        command: SubmitUserInputCommand,
    ) -> UserInputCommandReceipt:
        question = await self._journal.load_question(command.question_id)
        if question is None or question.run_id != command.run_id:
            raise CommandRunNotFound("run does not exist in the actor's session scope")
        try:
            validate_question_actor(question, command.actor)
        except UserInputCommandError as exc:
            raise CommandRunNotFound("run does not exist in the actor's session scope") from exc
        return await self._runtime.submit_user_input(command)


__all__ = [
    "can_cancel_run",
    "can_pause_run",
    "CommandRunNotFound",
    "CommandReplayConflict",
    "CommandVersionConflict",
    "RuntimeCommandError",
    "RuntimeCommandService",
]
