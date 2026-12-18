"""V2-8 list filters for the read-only Run Inspector.

Filters are normalized and owner-scoped before the keyset cursor is applied, are
bound into the opaque cursor, and can never widen the visible owner scope.  Run
IDs and session IDs are the only searchable text (never bodies or raw input).
"""

from __future__ import annotations

import asyncio
from pathlib import Path

from tests.harness.integration.test_run_inspector import (
    InspectorHarness,
    _event,
)

from harness_core.contracts.events import EventType
from harness_core.contracts.execution import RunStatus
from harness_host.run_inspector import InspectorCursorError

_FIXED_BOUNDARY = "2026-10-28T00:00:00Z"


async def _finished_run(harness: InspectorHarness, run_id: str) -> None:
    await harness.start_run(run_id)
    await harness.finish_running_run(run_id)


async def _failed_run(harness: InspectorHarness, run_id: str) -> None:
    await harness.start_run(run_id)
    await harness.commit(
        run_id,
        version=2,
        last_sequence=2,
        status=RunStatus.FAILED,
        events=(_event(2, EventType.RUN_FAILED, {"status": "failed"}, run_id=run_id),),
    )


def _ids(page) -> set[str]:
    return {item.run_id for item in page.items}


def test_list_filters_state_query_and_boundaries(tmp_path: Path) -> None:
    async def scenario() -> None:
        harness = InspectorHarness(tmp_path)
        await _finished_run(harness, "run-a")
        await _failed_run(harness, "run-b")
        await harness.start_run("run-other", identity=harness.other)
        await harness.finish_running_run("run-other")

        page = await harness.inspector.list_runs(harness.user, limit=10)
        assert _ids(page) == {"run-a", "run-b"}
        assert page.next_cursor is None

        completed = await harness.inspector.list_runs(harness.user, limit=10, state="succeeded")
        assert _ids(completed) == {"run-a"}
        failed = await harness.inspector.list_runs(harness.user, limit=10, state="failed")
        assert _ids(failed) == {"run-b"}
        waiting = await harness.inspector.list_runs(harness.user, limit=10, state="waiting_input")
        assert _ids(waiting) == set()

        by_run = await harness.inspector.list_runs(harness.user, limit=10, query="run-a")
        assert _ids(by_run) == {"run-a"}
        by_session = await harness.inspector.list_runs(
            harness.user, limit=10, query=harness.run_sessions["run-b"]
        )
        assert _ids(by_session) == {"run-b"}

        all_since = await harness.inspector.list_runs(harness.user, limit=10, since=_FIXED_BOUNDARY)
        assert _ids(all_since) == {"run-a", "run-b"}
        none_since = await harness.inspector.list_runs(
            harness.user, limit=10, since="2026-10-28T00:00:01Z"
        )
        assert _ids(none_since) == set()
        all_until = await harness.inspector.list_runs(harness.user, limit=10, until=_FIXED_BOUNDARY)
        assert _ids(all_until) == {"run-a", "run-b"}
        none_until = await harness.inspector.list_runs(
            harness.user, limit=10, until="2026-10-27T00:00:00Z"
        )
        assert _ids(none_until) == set()

        for bad in (
            {"state": "active"},
            {"state": "started"},
            {"state": "intent_recorded"},
            {"state": "completed"},
            {"state": "waiting"},
            {"query": "x" * 201},
            {"query": "\x01"},
            {"since": "not-a-date"},
            {"until": "2026-13-01T00:00:00Z"},
            {"since": "2026-10-29T00:00:00Z", "until": _FIXED_BOUNDARY},
        ):
            try:
                await harness.inspector.list_runs(harness.user, limit=10, **bad)
            except ValueError:
                continue
            raise AssertionError(f"invalid list filter accepted: {bad}")

        other_page = await harness.inspector.list_runs(harness.other, limit=10)
        assert _ids(other_page) == {"run-other"}

    asyncio.run(scenario())


def test_list_filter_is_bound_into_the_cursor(tmp_path: Path) -> None:
    async def scenario() -> None:
        harness = InspectorHarness(tmp_path)
        for run_id in ("run-1", "run-2", "run-3"):
            await _finished_run(harness, run_id)

        seen: list[str] = []
        cursor: str | None = None
        for _ in range(5):
            page = await harness.inspector.list_runs(
                harness.user, limit=1, state="succeeded", cursor=cursor
            )
            seen.extend(item.run_id for item in page.items)
            cursor = page.next_cursor
            if cursor is None:
                break
        assert sorted(seen) == ["run-1", "run-2", "run-3"]
        assert len(seen) == len(set(seen))

        first = await harness.inspector.list_runs(harness.user, limit=1, state="succeeded")
        assert isinstance(first.next_cursor, str)
        mismatched_calls = (
            dict(limit=1, state="failed", cursor=first.next_cursor),
            dict(limit=1, state="succeeded", query="run-2", cursor=first.next_cursor),
            dict(
                limit=1,
                state="succeeded",
                since="2026-10-29T00:00:00Z",
                cursor=first.next_cursor,
            ),
        )
        for kwargs in mismatched_calls:
            try:
                await harness.inspector.list_runs(harness.user, **kwargs)
            except InspectorCursorError:
                continue
            raise AssertionError(f"cursor accepted mismatched filters: {kwargs}")

        # The cursor still works with the filters it was bound to.
        second = await harness.inspector.list_runs(
            harness.user, limit=1, state="succeeded", cursor=first.next_cursor
        )
        assert len(second.items) == 1

    asyncio.run(scenario())


def test_deleted_session_runs_never_leak_into_the_list(tmp_path: Path) -> None:
    async def scenario() -> None:
        harness = InspectorHarness(tmp_path)
        await _finished_run(harness, "run-1")
        await _finished_run(harness, "run-2")
        removed_session = harness.run_sessions["run-1"]
        await harness.service.delete_session(harness.user, removed_session)

        page = await harness.inspector.list_runs(harness.user, limit=10)
        assert _ids(page) == {"run-2"}
        assert page.next_cursor is None

    asyncio.run(scenario())
