"""P8 Trace Integrity: read-only diagnostics over committed facts."""

from __future__ import annotations

import asyncio
from dataclasses import replace

from tests.harness.batch02_support import make_run_request
from tests.harness.support import make_context

from harness_adapters.fakes.models import FakeModelA
from harness_core.contracts.debug_capture import (
    DebugCaptureKind,
    create_debug_capture_fact,
)
from harness_core.contracts.events import EventType
from harness_host.composition import HostConfig, build_host
from harness_host.trace_integrity import check_trace_integrity

_TERMINAL = {
    EventType.RUN_COMPLETED.value,
    EventType.RUN_FAILED.value,
    EventType.RUN_CANCELLED.value,
    EventType.RUN_TIMED_OUT.value,
}


def _committed_run(tmp_path, run_id: str = "run-integrity-1"):
    async def scenario():
        host = build_host(
            HostConfig(data_dir=tmp_path / "host", control_token="f" * 40),
            model=FakeModelA(),
        )
        context = make_context(run_id=run_id)
        outcome = await host.runtime.run(make_run_request(session_id=context.session_id), context)
        events = await host.journal.list_events(run_id)
        return host, outcome, events

    return asyncio.run(scenario())


def test_intact_trace_reports_no_issues(tmp_path) -> None:
    host, outcome, events = _committed_run(tmp_path)

    assert outcome.state.status.value == "succeeded"
    report = check_trace_integrity(events)

    assert report.ok
    assert report.issues == ()
    assert report.checked_events == len(events)
    assert report.to_dict()["ok"] is True


def test_sequence_gap_is_reported(tmp_path) -> None:
    _, _, events = _committed_run(tmp_path)
    middle = next(
        event
        for event in events
        if event.event_type not in _TERMINAL and event.event_type != EventType.RUN_STARTED.value
    )
    damaged = tuple(event for event in events if event.event_id != middle.event_id)

    report = check_trace_integrity(damaged)

    assert not report.ok
    rules = {issue.rule for issue in report.issues}
    assert "sequence_gap" in rules


def test_duplicate_event_is_reported(tmp_path) -> None:
    _, _, events = _committed_run(tmp_path)
    duplicated = (*events, replace(events[1]))

    report = check_trace_integrity(duplicated)

    rules = {issue.rule for issue in report.issues}
    assert "duplicate_event" in rules


def test_missing_terminal_fact_is_reported(tmp_path) -> None:
    _, _, events = _committed_run(tmp_path)
    without_terminal = tuple(event for event in events if event.event_type not in _TERMINAL)

    report = check_trace_integrity(without_terminal)

    assert not report.ok
    assert {issue.rule for issue in report.issues} == {"missing_terminal_fact"}


def test_unknown_causation_is_a_warning(tmp_path) -> None:
    _, _, events = _committed_run(tmp_path)
    target = next(event for event in events if event.event_type != EventType.RUN_STARTED.value)
    corrupted = tuple(
        replace(event, causation_id="evt-does-not-exist")
        if event.event_id == target.event_id
        else event
        for event in events
    )

    report = check_trace_integrity(corrupted)

    assert report.ok
    rules = {issue.rule for issue in report.issues}
    assert "unknown_causation" in rules


def test_capture_inconsistencies_are_reported(tmp_path) -> None:
    _, _, events = _committed_run(tmp_path)
    capture = create_debug_capture_fact(
        capture_id="capture-x",
        run_id="run-integrity-1",
        tenant_id="tenant-1",
        principal_id="user-1",
        kind=DebugCaptureKind.MODEL_REQUEST,
        occurred_at="2026-11-29T10:00:00Z",
        payload={"text": "hi"},
        model_call_id="model-call-missing",
    )
    unknown_run_capture = create_debug_capture_fact(
        capture_id="capture-y",
        run_id="run-unknown",
        tenant_id="tenant-1",
        principal_id="user-1",
        kind=DebugCaptureKind.MODEL_RESPONSE,
        occurred_at="2026-11-29T10:00:00Z",
        payload={"text": "hi"},
    )

    report = check_trace_integrity(events, captures=(capture, unknown_run_capture))

    rules = {issue.rule for issue in report.issues}
    assert "capture_without_fact" in rules
    assert "capture_unknown_run" in rules


def test_integrity_check_never_writes_back(tmp_path) -> None:
    host, outcome, events = _committed_run(tmp_path)

    before_state = outcome.state
    before_events = events
    check_trace_integrity(events, captures=())

    async def read_back():
        state = await host.journal.load_run(before_state.run_id)
        events_after = await host.journal.list_events(before_state.run_id)
        return state, events_after

    state_after, events_after = asyncio.run(read_back())
    assert state_after == before_state
    assert events_after == before_events
