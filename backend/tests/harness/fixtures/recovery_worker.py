from __future__ import annotations

import argparse
import asyncio
import json
import time
from dataclasses import replace
from datetime import UTC, datetime
from pathlib import Path

from tests.harness.batch02_support import make_runtime
from tests.harness.support import make_context

from harness_adapters.fakes.models import FakeModelA, FakeModelB
from harness_adapters.fakes.tools import FakeReadOnlySearchTool
from harness_adapters.state.sqlite import SQLiteRunJournal
from harness_core.contracts.events import EventType
from harness_core.contracts.execution import RunRequest, UserInput
from harness_core.contracts.tools import ToolInvocation, ToolResult
from harness_core.runtime.recovery import RecoveryPolicy


class CountingModel:
    def __init__(
        self,
        delegate,
        counter: Path,
        marker: Path | None = None,
        *,
        force_infer: bool = False,
    ) -> None:
        self._delegate = delegate
        self._counter = counter
        self._marker = marker
        self._force_infer = force_infer

    @property
    def capabilities(self):
        capabilities = self._delegate.capabilities
        return replace(capabilities, supports_stream=False) if self._force_infer else capabilities

    async def infer(self, request):
        _increment(self._counter)
        if self._marker is not None:
            _hold(self._marker)
        return await self._delegate.infer(request)

    async def stream_control(self, request):
        _increment(self._counter)
        if self._marker is not None:
            _hold(self._marker)
        async for fact in self._delegate.stream_control(request):
            yield fact

    async def stream(self, request):
        async for event in self._delegate.stream(request):
            yield event


class CountingTool:
    def __init__(self, counter: Path, marker: Path | None = None) -> None:
        self._delegate = FakeReadOnlySearchTool()
        self._counter = counter
        self._marker = marker

    async def invoke(self, invocation: ToolInvocation, context) -> ToolResult:
        _increment(self._counter)
        if self._marker is not None:
            _hold(self._marker)
        return await self._delegate.invoke(invocation, context)


class CrashBoundaryJournal:
    def __init__(self, journal: SQLiteRunJournal, event_type: str, marker: Path) -> None:
        self._journal = journal
        self._event_type = event_type
        self._marker = marker

    def __getattr__(self, name: str):
        return getattr(self._journal, name)

    async def commit(self, commit) -> None:
        await self._journal.commit(commit)
        if any(event.event_type == self._event_type for event in commit.events):
            _hold(self._marker)


def _increment(path: Path) -> None:
    current = int(path.read_text(encoding="utf-8")) if path.exists() else 0
    path.write_text(str(current + 1), encoding="utf-8")


def _hold(marker: Path) -> None:
    marker.write_text("ready", encoding="utf-8")
    while True:
        time.sleep(0.05)


def _request() -> RunRequest:
    return RunRequest(
        session_id="recovery-session",
        input=UserInput(text="offline recovery", input_ref="recovery-input"),
        agent_profile_ref="recovery-agent-v1",
        client_request_id="recovery-request",
    )


async def _run(args: argparse.Namespace) -> None:
    journal_path = Path(args.journal)
    marker_path = Path(args.marker)
    model_counter_path = Path(args.model_counter)
    tool_counter_path = Path(args.tool_counter)

    def fixed_now() -> datetime:
        return datetime(2026, 10, 28, tzinfo=UTC)

    with SQLiteRunJournal(journal_path) as journal:
        if args.phase == "start":
            if args.scenario in {"created", "model_completed", "tool_result", "terminal"}:
                target_event = {
                    "created": EventType.RUN_STARTED,
                    "model_completed": EventType.MODEL_COMPLETED,
                    "tool_result": EventType.TOOL_COMPLETED,
                    "terminal": EventType.RUN_COMPLETED,
                }[args.scenario]
                run_journal = CrashBoundaryJournal(journal, target_event, marker_path)
            else:
                run_journal = journal

            start_model = (
                FakeModelA() if args.scenario in {"tool_result", "tool_inflight"} else FakeModelB()
            )
            model_marker = marker_path if args.scenario == "model_inflight" else None
            tool_marker = marker_path if args.scenario == "tool_inflight" else None
            harness = make_runtime(
                model=CountingModel(
                    start_model,
                    model_counter_path,
                    model_marker,
                    force_infer=args.scenario == "tool_inflight",
                ),
                tool=CountingTool(tool_counter_path, tool_marker),
                journal=run_journal,
                clock=fixed_now,
            )
            await harness.runtime.run(
                _request(),
                make_context(
                    run_id=args.run_id,
                    session_id="recovery-session",
                    trace_id="recovery-start-trace",
                ),
            )
            return

        harness = make_runtime(
            model=CountingModel(FakeModelB(), model_counter_path),
            tool=CountingTool(tool_counter_path),
            journal=journal,
            clock=fixed_now,
        )
        outcome = await harness.runtime.resume(
            _request(),
            make_context(
                run_id=args.run_id,
                session_id="recovery-session",
                trace_id="recovery-fresh-trace",
            ),
            policy=RecoveryPolicy(retry_unknown_model_call=args.retry_model),
        )
        print(
            json.dumps(
                {
                    "status": outcome.state.status.value,
                    "used_model_calls": outcome.state.budget_snapshot.used_model_calls,
                    "used_tool_calls": outcome.state.budget_snapshot.used_tool_calls,
                    "answer": (
                        outcome.final_answer.content if outcome.final_answer is not None else None
                    ),
                }
            )
        )


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("phase", choices=("start", "resume"))
    parser.add_argument(
        "scenario",
        choices=(
            "created",
            "model_completed",
            "tool_result",
            "terminal",
            "model_inflight",
            "tool_inflight",
        ),
    )
    parser.add_argument("--journal", required=True)
    parser.add_argument("--marker", required=True)
    parser.add_argument("--model-counter", required=True)
    parser.add_argument("--tool-counter", required=True)
    parser.add_argument("--run-id", required=True)
    parser.add_argument("--retry-model", action="store_true")
    asyncio.run(_run(parser.parse_args()))


if __name__ == "__main__":
    main()
