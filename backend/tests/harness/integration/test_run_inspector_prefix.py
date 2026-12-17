"""V2-2: frozen replay prefixes for snapshot, events and export.

A ``through`` read must recompute the whole projection from the authorized
prefix only: no future operations, relations, payload slots, Run summary fields
or health evidence may leak from later durable facts.  The same prefix must stay
frozen after the live Journal advances, pagination tokens must bind the effective
prefix, and a prefix before retained history is an explicit retention error
instead of a fabricated empty past.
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
from harness_host.run_inspector import (
    EXPORT_MAX_EVENTS,
    InspectorCursorError,
    InspectorSnapshotRequired,
    InspectorThroughOutOfRetention,
)

_TOOL_FAILED = EventType.TOOL_FAILED


async def _seed_running_tool_failure(harness: InspectorHarness) -> None:
    await harness.start_run()
    await harness.commit(
        "run-1",
        version=2,
        last_sequence=2,
        events=(
            _event(
                2,
                EventType.TOOL_INTENT,
                {"invocation_id": "inv-1", "capability_id": "anime", "action_id": "search"},
                run_id="run-1",
                model_call_id="mc-1",
            ),
        ),
    )
    await harness.commit(
        "run-1",
        version=3,
        last_sequence=3,
        events=(
            _event(
                3,
                _TOOL_FAILED,
                {
                    "invocation_id": "inv-1",
                    "status": "failed",
                    "error_category": "tool_error",
                    "latency_ms": 46100,
                },
                run_id="run-1",
            ),
        ),
    )


async def _finish_failed(harness: InspectorHarness) -> None:
    await harness.commit(
        "run-1",
        version=4,
        last_sequence=4,
        status=RunStatus.FAILED,
        events=(_event(4, EventType.RUN_FAILED, {"status": "failed"}, run_id="run-1"),),
    )


def test_snapshot_at_through_hides_later_facts(tmp_path: Path) -> None:
    async def scenario() -> None:
        harness = InspectorHarness(tmp_path)
        await _seed_running_tool_failure(harness)

        frozen = await harness.inspector.snapshot(
            harness.user,
            session_id=harness.session_id,
            run_id="run-1",
            through=2,
        )
        assert frozen.through_sequence == 2
        assert [int(event.sequence) for event in frozen.events] == [1, 2]
        assert frozen.run.state_version == 0
        assert frozen.run.last_durable_sequence == 2
        assert frozen.run.execution_state == "running"
        assert frozen.run.ended_at is None
        assert frozen.run.safe_error_code is None
        operations = {operation.operation_id: operation for operation in frozen.operations}
        assert operations["run:run-1:run-1"].execution_state == "started"
        tool = operations["tool:run-1:inv-1"]
        assert tool.execution_state == "intent_recorded"
        assert tool.payload_slots == ()
        assert all(
            operation.timing["basis"] != "measured_boundary" or operation.kind == "run"
            for operation in frozen.operations
        )
        assert all(int(event.sequence) <= 2 for event in frozen.events)
        assert frozen.health.checked_range["through_sequence"] == 2
        assert all(issue.code != "missing_terminal" for issue in frozen.health.issues)

        bundle = await harness.inspector.export(
            harness.user,
            session_id=harness.session_id,
            run_id="run-1",
            through=2,
        )
        assert bundle.through_sequence == 2
        assert [int(event.sequence) for event in bundle.events] == [1, 2]
        assert bundle.run.ended_at is None
        assert bundle.run.execution_state == "running"
        assert all(operation.payload_slots == () for operation in bundle.operations)

        # The frozen body is repeatable and unaffected by later commits.
        # Tokens carry an issue time and health carries a check time, so only
        # the projected facts are compared across requests.
        def stable(body: dict[str, object]) -> dict[str, object]:
            projected = dict(body)
            projected.pop("resume_cursor")
            projected.pop("next_page_token")
            health = dict(projected["health"])  # type: ignore[arg-type]
            health.pop("checked_at")
            projected["health"] = health
            return projected

        first_body = frozen.to_dict()
        await _finish_failed(harness)
        repeated = await harness.inspector.snapshot(
            harness.user,
            session_id=harness.session_id,
            run_id="run-1",
            through=2,
        )
        assert stable(repeated.to_dict()) == stable(first_body)
        live = await harness.inspector.snapshot(
            harness.user,
            session_id=harness.session_id,
            run_id="run-1",
        )
        assert live.through_sequence == 4
        assert live.run.execution_state == "failed"
        assert live.run.ended_at is not None
        live_operations = {operation.operation_id: operation for operation in live.operations}
        assert live_operations["tool:run-1:inv-1"].execution_state == "failed"

    asyncio.run(scenario())


def test_snapshot_page_token_binds_the_frozen_prefix(tmp_path: Path) -> None:
    async def scenario() -> None:
        harness = InspectorHarness(tmp_path)
        await _seed_running_tool_failure(harness)
        first = await harness.inspector.snapshot(
            harness.user,
            session_id=harness.session_id,
            run_id="run-1",
            page_size=1,
            through=2,
        )
        assert first.through_sequence == 2
        assert [int(event.sequence) for event in first.events] == [1]
        token = first.next_page_token
        assert isinstance(token, str) and token

        # A later durable commit must not move the pinned prefix.
        await _finish_failed(harness)
        page = await harness.inspector.events(
            harness.user,
            session_id=harness.session_id,
            run_id="run-1",
            page_token=token,
        )
        assert page.through_sequence == 2
        assert [int(event.sequence) for event in page.events] == [2]
        assert page.next_page_token is None
        assert page.generation == 0

        # Reusing the token with a different explicit through is rejected.
        try:
            await harness.inspector.events(
                harness.user,
                session_id=harness.session_id,
                run_id="run-1",
                page_token=token,
                through=3,
            )
        except InspectorCursorError:
            pass
        else:  # pragma: no cover - the mismatch must be rejected
            raise AssertionError("page token accepted a mismatched through")

        # Resuming from the frozen snapshot cursor continues from the prefix.
        resumed = await harness.inspector.events(
            harness.user,
            session_id=harness.session_id,
            run_id="run-1",
            after=first.resume_cursor.token,
        )
        assert resumed.through_sequence == 4
        assert [int(event.sequence) for event in resumed.events] == [3, 4]
        assert resumed.generation == 4

        # An over-range through clamps to the confirmed durable head.
        clamped = await harness.inspector.snapshot(
            harness.user,
            session_id=harness.session_id,
            run_id="run-1",
            through=99,
        )
        assert clamped.through_sequence == 4
        clamped_bundle = await harness.inspector.export(
            harness.user,
            session_id=harness.session_id,
            run_id="run-1",
            through=99,
        )
        assert clamped_bundle.through_sequence == 4
        assert [int(event.sequence) for event in clamped_bundle.events] == [1, 2, 3, 4]
        clamped_events = await harness.inspector.events(
            harness.user,
            session_id=harness.session_id,
            run_id="run-1",
            through=99,
        )
        assert clamped_events.through_sequence == 4
        assert [int(event.sequence) for event in clamped_events.events] == [1, 2, 3, 4]

    asyncio.run(scenario())


def test_through_before_retained_history_is_explicit(tmp_path: Path) -> None:
    async def scenario() -> None:
        harness = InspectorHarness(tmp_path)
        await _seed_running_tool_failure(harness)
        await _finish_failed(harness)
        # Simulate Host retention dropping the oldest durable events.
        harness.journal._connection.execute(
            "DELETE FROM runtime_events WHERE run_id = 'run-1' AND sequence < 3"
        )
        harness.journal._connection.commit()

        for read in (
            harness.inspector.snapshot(
                harness.user,
                session_id=harness.session_id,
                run_id="run-1",
                through=1,
            ),
            harness.inspector.export(
                harness.user,
                session_id=harness.session_id,
                run_id="run-1",
                through=2,
            ),
            harness.inspector.events(
                harness.user,
                session_id=harness.session_id,
                run_id="run-1",
                through=1,
            ),
        ):
            try:
                await read
            except InspectorThroughOutOfRetention:
                pass
            else:  # pragma: no cover - retention gap must be explicit
                raise AssertionError("retention gap was not reported")

        retained = await harness.inspector.snapshot(
            harness.user,
            session_id=harness.session_id,
            run_id="run-1",
            through=3,
        )
        assert retained.through_sequence == 3
        assert retained.earliest_sequence == 3
        assert [int(event.sequence) for event in retained.events] == [3]
        assert any(issue.code == "retained_history_partial" for issue in retained.health.issues)

        try:
            await harness.inspector.events(
                harness.user,
                session_id=harness.session_id,
                run_id="run-1",
            )
        except InspectorSnapshotRequired:
            pass
        else:  # pragma: no cover - a pre-retention head cursor cannot resume
            raise AssertionError("pre-retention cursor was accepted")

    asyncio.run(scenario())


def test_frozen_reads_have_no_journal_side_effects(tmp_path: Path) -> None:
    async def scenario() -> None:
        harness = InspectorHarness(tmp_path)
        await _seed_running_tool_failure(harness)
        await _finish_failed(harness)
        harness.clear_statements()
        await harness.inspector.snapshot(
            harness.user,
            session_id=harness.session_id,
            run_id="run-1",
            through=2,
        )
        await harness.inspector.events(
            harness.user,
            session_id=harness.session_id,
            run_id="run-1",
            through=2,
        )
        await harness.inspector.export(
            harness.user,
            session_id=harness.session_id,
            run_id="run-1",
            through=2,
        )
        assert harness.write_statements == []
        assert any(
            "BEGIN DEFERRED" in statement.upper() for statement in harness.journal_statements
        )

    asyncio.run(scenario())


def test_frozen_prefix_beyond_the_bounded_window_fails_closed(tmp_path: Path) -> None:
    """A prefix that cannot be proven from one bounded read must not be truncated."""

    async def scenario() -> None:
        harness = InspectorHarness(tmp_path)
        session_id = await harness.create_run("run-big")
        filler_end = EXPORT_MAX_EVENTS + 2
        await harness.commit(
            "run-big",
            version=1,
            last_sequence=1,
            events=(_event(1, EventType.RUN_STARTED, run_id="run-big"),),
        )
        await harness.commit(
            "run-big",
            version=2,
            last_sequence=filler_end,
            events=tuple(
                _event(
                    sequence,
                    EventType.TOOL_INTENT,
                    {"invocation_id": f"inv-{sequence}"},
                    run_id="run-big",
                    invocation_id=f"inv-{sequence}",
                )
                for sequence in range(2, filler_end + 1)
            ),
        )
        inspector = harness.inspector
        request = {
            "session_id": session_id,
            "run_id": "run-big",
        }
        errors = []
        try:
            await inspector.snapshot(harness.user, through=filler_end - 1, **request)
        except InspectorSnapshotRequired as error:
            errors.append(error)
        assert len(errors) == 1
        bounded = await inspector.snapshot(harness.user, through=filler_end - 2, **request)
        assert bounded.through_sequence == filler_end - 2
        # At the durable head the projection is still served from current state.
        frozen_head = await inspector.snapshot(harness.user, through=filler_end, **request)
        assert frozen_head.through_sequence == filler_end

    asyncio.run(scenario())
