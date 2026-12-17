"""Subprocess worker used to kill/restart Batch07 effect windows."""

from __future__ import annotations

import argparse
import asyncio
import json
import threading
from pathlib import Path
from typing import Any

from tests.harness.batch02_support import make_run_request, make_runtime
from tests.harness.integration.test_batch07_effect_windows import (
    _actor,
    _capability,
    _context,
    _model,
)

from harness_adapters.fakes.side_effects import SQLiteSideEffectTool
from harness_adapters.state.sqlite import SQLiteRunJournal
from harness_core.contracts.approval import ApprovalDecision, SubmitApprovalCommand
from harness_core.contracts.events import EventType
from harness_core.contracts.execution import RunStatus
from harness_core.contracts.tools import ReconciliationMode, ToolStatus
from harness_core.state.checkpoint import RunCheckpoint


class BlockingJournal:
    def __init__(self, journal: SQLiteRunJournal, *, window: str | None, marker: Path) -> None:
        self._journal = journal
        self._window = window
        self._marker = marker

    def __getattr__(self, name: str) -> Any:
        return getattr(self._journal, name)

    async def load_checkpoint(self, run_id: str) -> RunCheckpoint | None:
        return await self._journal.load_checkpoint(run_id)

    def _pause(self) -> None:
        self._marker.write_text(self._window or "", encoding="utf-8")
        threading.Event().wait(60)

    async def commit(self, commit):
        successful_result = any(
            item.status is ToolStatus.SUCCEEDED for item in commit.invocation_results
        )
        if self._window == "before_intent" and any(
            event.event_type == EventType.TOOL_INTENT for event in commit.events
        ):
            self._pause()
        if self._window == "after_intent" and any(
            event.event_type == EventType.TOOL_INTENT for event in commit.events
        ):
            result = await self._journal.commit(commit)
            self._pause()
            return result
        if self._window == "before_result_commit" and successful_result:
            self._pause()
        result = await self._journal.commit(commit)
        if self._window == "after_result_commit" and successful_result:
            self._pause()
        return result


def _run(args: argparse.Namespace) -> None:
    journal = SQLiteRunJournal(args.journal)
    marker = Path(args.marker)
    if args.window in {"before_effect", "after_effect"} and args.mode == "start":
        marker.parent.mkdir(parents=True, exist_ok=True)
    wrapped = BlockingJournal(
        journal,
        window=args.window if args.mode == "start" else None,
        marker=marker,
    )
    tool = SQLiteSideEffectTool(
        args.effects,
        block_at=(args.window if args.window in {"before_effect", "after_effect"} else None)
        if args.mode == "start"
        else None,
        marker=marker,
    )
    request = make_run_request(client_request_id=f"client-{args.run_id}")
    context = _context(args.run_id)
    harness = make_runtime(
        model=_model(include_tool_turn=args.mode == "start"),
        definitions=(_capability(ReconciliationMode.QUERY),),
        tool=tool,
        reconciliation_port=tool,
        journal=wrapped,
    )

    async def scenario() -> None:
        if args.mode == "start":
            waiting = await harness.runtime.run(request, context)
            approval_id = waiting.state.pending_approval_ref
            assert waiting.state.status is RunStatus.WAITING_APPROVAL
            assert approval_id is not None
            await harness.runtime.submit_approval(
                SubmitApprovalCommand(
                    command_id=f"approve-{args.run_id}",
                    expected_state_version=waiting.state.state_version,
                    actor=_actor(),
                    run_id=args.run_id,
                    approval_id=approval_id,
                    decision=ApprovalDecision.APPROVE,
                )
            )
            await harness.runtime.resume(request, context)
        else:
            outcome = await harness.runtime.resume(request, context)
            print(json.dumps({"status": outcome.state.status.value}))

    try:
        asyncio.run(scenario())
    finally:
        journal.close()


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("mode", choices=("start", "resume"))
    parser.add_argument("--window", default=None)
    parser.add_argument("--journal", required=True)
    parser.add_argument("--effects", required=True)
    parser.add_argument("--marker", required=True)
    parser.add_argument("--run-id", required=True)
    _run(parser.parse_args())


if __name__ == "__main__":
    main()
