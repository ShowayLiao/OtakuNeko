"""Offline cache-v3 trajectory controls."""

import json
from pathlib import Path

import pytest
from benchmark.reporting.call_records import CallRecord
from benchmark.trajectory import (
    Attempt,
    TrajectoryRecord,
    TrajectoryStore,
    WireCapture,
    WireView,
    build_trajectory,
    compare_attempts,
    compare_trajectories,
)


def test_wire_prefix_detects_insertion_and_tool_id_drift() -> None:
    user = {"role": "user", "content": "private synthetic input"}
    tool = {"role": "tool", "tool_call_id": "call-1", "content": "ok"}
    before = WireView.capture({"messages": [user, tool]})
    assert "private synthetic input" not in repr(before)
    assert before.first_change(WireView.capture({"messages": [user, tool, user]})) == 2
    assert before.first_change(WireView.capture({"messages": [user, user, tool]})) == 1
    changed = dict(tool, tool_call_id="call-2")
    assert before.first_change(WireView.capture({"messages": [user, changed]})) == 1
    assert before.first_change(before) is None


def test_missing_failure_cannot_shift_trajectory() -> None:
    first = Attempt("REC-01", 0, "measurement", 0, "main", 0, 0)
    retry = Attempt("REC-01", 0, "measurement", 0, "main", 0, 1)
    view = WireView.capture({"messages": []})
    assert compare_attempts([(first, view)], [(first, view)]) == [None]
    with pytest.raises(ValueError, match="divergence at 0"):
        compare_attempts([(first, view), (retry, view)], [(retry, view)])
    with pytest.raises(ValueError, match="divergence at 1"):
        compare_attempts([(first, view), (retry, view)], [(first, view)])


def test_compare_attempts_rejects_duplicate_coordinates() -> None:
    first = Attempt("REC-01", 0, "measurement", 0, "main", 0, 0)
    view = WireView.capture({"messages": []})
    with pytest.raises(ValueError, match="divergence at 1"):
        compare_attempts([(first, view), (first, view)], [(first, view), (first, view)])


def _call_record(
    model_call_id: str = "call-0",
    *,
    case_id: str = "REC-01",
    repeat_index: int = 0,
    turn_index: int = 0,
    call_kind: str = "conversation",
    call_index: int = 0,
    attempt: int = 1,
    request_sha256: str = "a" * 64,
) -> CallRecord:
    return CallRecord.from_dict(
        {
            "case_id": case_id,
            "suite_id": "offline",
            "execution_mode": "offline",
            "repeat_index": repeat_index,
            "turn_index": turn_index,
            "call_kind": call_kind,
            "call_index": call_index,
            "attempt": attempt,
            "model_call_id": model_call_id,
            "run_id": "run-001",
            "request_sha256": request_sha256,
            "messages_sha256": "1" * 64,
            "tools_sha256": "2" * 64,
            "system_sha256": "3" * 64,
        }
    )


def _payload(
    content: str = "private synthetic input",
    *,
    tool_name: str = "read_file",
    tool_call_id: str = "call-1",
) -> dict[str, object]:
    return {
        "tools": [{"type": "function", "function": {"name": tool_name}}],
        "messages": [
            {"role": "user", "content": content},
            {"role": "tool", "tool_call_id": tool_call_id, "content": "ok"},
        ],
    }


def _capture(
    model_call_id: str = "call-0",
    *,
    payload: dict[str, object] | None = None,
    request_sha256: str = "a" * 64,
    status: str = "captured",
    error: str | None = None,
) -> WireCapture:
    return WireCapture(
        model_call_id=model_call_id,
        payload=_payload() if payload is None and status == "captured" else payload,
        request_sha256=request_sha256,
        status=status,
        error=error,
    )


def _is_sha256_hex(value: str) -> bool:
    return len(value) == 64 and set(value) <= set("0123456789abcdef")


def test_wire_view_retains_only_digests() -> None:
    view = WireView.capture(_payload("private synthetic input"))
    assert _is_sha256_hex(view.tools)
    assert len(view.messages) == 2
    assert all(_is_sha256_hex(digest) for digest in view.messages)
    assert "private synthetic input" not in repr(view)


def test_trajectory_store_never_serializes_plaintext(tmp_path: Path) -> None:
    records = [_call_record()]
    captures = [_capture("call-0", payload=_payload("super secret marker"))]
    store = build_trajectory(records=records, captures=captures, stage="measurement")

    artifact = json.dumps(store.to_json())
    assert "super secret marker" not in artifact
    assert "super secret marker" not in repr(store.to_json())

    path = tmp_path / "trajectory.jsonl"
    store.write_jsonl(path)
    assert "super secret marker" not in path.read_text(encoding="utf-8")


def test_build_trajectory_stamps_observation_stage() -> None:
    records = [
        _call_record("call-0"),
        _call_record("call-1", call_kind="summarization", call_index=1),
        _call_record("call-2", turn_index=1),
    ]
    captures = [
        _capture("call-0"),
        _capture("call-1", payload=_payload("summary input")),
        _capture("call-2"),
    ]
    store = build_trajectory(records=records, captures=captures, stage="warmup#2")

    assert [record.attempt.key() for record in store.records] == [
        ("REC-01", 0, "warmup#2", 0, "conversation", 0, 1),
        ("REC-01", 0, "warmup#2", 0, "summarization", 1, 1),
        ("REC-01", 0, "warmup#2", 1, "conversation", 0, 1),
    ]
    assert store.segments()["stages"] == {"warmup#2": 3}


def test_same_inputs_rebuild_same_fingerprint() -> None:
    records = [_call_record("call-0"), _call_record("call-1", turn_index=1)]
    captures = [_capture("call-0"), _capture("call-1", payload=_payload("second turn"))]

    first = build_trajectory(records=records, captures=captures, stage="measurement")
    second = build_trajectory(
        records=[_call_record("call-0"), _call_record("call-1", turn_index=1)],
        captures=[_capture("call-0"), _capture("call-1", payload=_payload("second turn"))],
        stage="measurement",
    )

    assert first.fingerprint() == second.fingerprint()
    assert first.to_json() == second.to_json()
    comparison = compare_trajectories(first, second)
    assert comparison.equal
    assert comparison.aligned
    assert comparison.fingerprint_equal
    assert comparison.divergences == ()
    assert comparison.missing == ()
    assert comparison.extra == ()


def test_inserted_message_diverges_at_index() -> None:
    records = [_call_record()]
    baseline = build_trajectory(
        records=records,
        captures=[_capture("call-0", payload=_payload("private synthetic input"))],
        stage="measurement",
    )
    candidate = build_trajectory(
        records=[_call_record()],
        captures=[
            _capture(
                "call-0",
                payload={
                    "tools": _payload()["tools"],
                    "messages": [
                        {"role": "user", "content": "private synthetic input"},
                        {"role": "assistant", "content": "inserted"},
                        {"role": "tool", "tool_call_id": "call-1", "content": "ok"},
                    ],
                },
            )
        ],
        stage="measurement",
    )

    comparison = compare_trajectories(baseline, candidate)
    assert not comparison.equal
    assert comparison.aligned
    assert not comparison.fingerprint_equal
    assert comparison.first_divergence is not None
    assert comparison.first_divergence.field == "messages"
    assert comparison.first_divergence.message_index == 1
    assert [divergence.field for divergence in comparison.divergences] == ["messages"]


def test_request_tools_and_status_drift_are_reported() -> None:
    records = [_call_record()]
    baseline = build_trajectory(
        records=records,
        captures=[_capture("call-0", payload=_payload())],
        stage="measurement",
    )

    tools_drift = build_trajectory(
        records=[_call_record()],
        captures=[_capture("call-0", payload=_payload(tool_name="write_file"))],
        stage="measurement",
    )
    tools_comparison = compare_trajectories(baseline, tools_drift)
    assert [divergence.field for divergence in tools_comparison.divergences] == ["tools"]

    request_drift = build_trajectory(
        records=[_call_record()],
        captures=[_capture("call-0", payload=_payload(), request_sha256="e" * 64)],
        stage="measurement",
    )
    request_comparison = compare_trajectories(baseline, request_drift)
    assert [divergence.field for divergence in request_comparison.divergences] == ["request"]

    failed_probe = build_trajectory(
        records=[_call_record()],
        captures=[_capture("call-0", status="probe_failed", payload=None, error="probe exploded")],
        stage="measurement",
    )
    failed_comparison = compare_trajectories(baseline, failed_probe)
    assert failed_comparison.first_divergence is not None
    assert failed_comparison.first_divergence.field == "status"
    assert [divergence.field for divergence in failed_comparison.divergences] == [
        "status",
        "tools",
        "messages",
    ]


def test_missing_capture_keeps_coordinates() -> None:
    records = [
        _call_record("call-0"),
        _call_record("call-1", call_index=1),
        _call_record("call-2", turn_index=1),
    ]
    baseline = build_trajectory(
        records=records,
        captures=[_capture("call-0"), _capture("call-1"), _capture("call-2")],
        stage="measurement",
    )
    missing = build_trajectory(
        records=records,
        captures=[_capture("call-0"), _capture("call-2")],
        stage="measurement",
    )

    assert len(missing) == 3
    assert missing.records[1].attempt == baseline.records[1].attempt
    assert missing.records[1].status == "missing_capture"
    assert missing.records[1].view == WireView("", ())
    assert missing.records[1].request_sha256 == records[1].request_sha256
    assert [record.attempt.key() for record in missing.records] == [
        record.attempt.key() for record in baseline.records
    ]

    comparison = compare_trajectories(baseline, missing)
    assert comparison.aligned
    assert comparison.first_divergence is not None
    assert comparison.first_divergence.attempt == baseline.records[1].attempt
    assert comparison.first_divergence.field == "status"


def test_missing_retry_is_reported_without_shifting() -> None:
    records = [_call_record("call-0", attempt=1), _call_record("call-1", attempt=2)]
    baseline = build_trajectory(
        records=records,
        captures=[_capture("call-0"), _capture("call-1")],
        stage="measurement",
    )
    candidate = build_trajectory(
        records=[_call_record("call-0", attempt=1)],
        captures=[_capture("call-0")],
        stage="measurement",
    )

    comparison = compare_trajectories(baseline, candidate)
    assert not comparison.equal
    assert not comparison.aligned
    assert comparison.missing == (Attempt("REC-01", 0, "measurement", 0, "conversation", 0, 2),)
    assert comparison.extra == ()
    assert [divergence.field for divergence in comparison.divergences] == ["missing"]
    assert comparison.first_divergence is not None
    assert comparison.first_divergence.attempt.attempt == 2
    assert baseline.records[0].attempt.attempt == 1


def test_compare_trajectories_reports_first_divergence_in_order() -> None:
    records = [_call_record("call-0"), _call_record("call-1", turn_index=1)]
    baseline = build_trajectory(
        records=records,
        captures=[_capture("call-0"), _capture("call-1", payload=_payload("first turn"))],
        stage="measurement",
    )
    candidate = build_trajectory(
        records=[_call_record("call-0"), _call_record("call-1", turn_index=1)],
        captures=[
            _capture("call-0"),
            _capture("call-1", payload=_payload("second turn"), request_sha256="f" * 64),
        ],
        stage="measurement",
    )

    comparison = compare_trajectories(baseline, candidate)
    assert comparison.aligned
    assert comparison.first_divergence is not None
    assert comparison.first_divergence.attempt.turn == 1
    assert comparison.first_divergence.field == "messages"
    assert comparison.first_divergence.message_index == 0
    assert [divergence.field for divergence in comparison.divergences] == [
        "messages",
        "request",
    ]


def test_inserted_leading_turn_still_reports_prefix_drift() -> None:
    baseline = build_trajectory(
        records=[_call_record("call-0"), _call_record("call-1", turn_index=1)],
        captures=[
            _capture("call-0", payload=_payload("original first turn")),
            _capture("call-1", payload=_payload("second turn")),
        ],
        stage="measurement",
    )
    candidate = build_trajectory(
        records=[
            _call_record("call-0"),
            _call_record("call-1", turn_index=1),
            _call_record("call-2", turn_index=2),
        ],
        captures=[
            _capture("call-0", payload=_payload("inserted leading turn")),
            _capture("call-1", payload=_payload("second turn")),
            _capture("call-2", payload=_payload("third turn")),
        ],
        stage="measurement",
    )

    comparison = compare_trajectories(baseline, candidate)
    assert not comparison.aligned
    assert not comparison.equal
    assert not comparison.fingerprint_equal
    assert comparison.missing == ()
    assert comparison.extra == (Attempt("REC-01", 0, "measurement", 2, "conversation", 0, 1),)
    assert comparison.first_divergence is not None
    assert comparison.first_divergence.attempt.turn == 0
    assert comparison.first_divergence.field == "messages"
    assert comparison.first_divergence.message_index == 0
    assert [divergence.field for divergence in comparison.divergences] == ["messages", "extra"]


def test_jsonl_roundtrip(tmp_path: Path) -> None:
    records = [
        _call_record("call-0"),
        _call_record("call-1", attempt=2),
        _call_record("call-2", call_index=1),
    ]
    captures = [
        _capture("call-0"),
        _capture("call-1", status="probe_failed", payload=None, error="probe exploded"),
        _capture("call-2", payload=_payload("summary")),
    ]
    store = build_trajectory(records=records, captures=captures, stage="measurement")
    path = tmp_path / "trajectory.jsonl"
    store.write_jsonl(path)

    loaded = TrajectoryStore.from_jsonl(path)
    assert loaded.records == store.records
    assert loaded.fingerprint() == store.fingerprint()
    assert loaded.segments() == store.segments()
    assert loaded.to_json() == store.to_json()
    assert len(path.read_text(encoding="utf-8").splitlines()) == 3


def test_build_trajectory_validates_capture_matching() -> None:
    record = _call_record()
    with pytest.raises(ValueError, match="duplicate wire capture"):
        build_trajectory(
            records=[record],
            captures=[_capture("call-0"), _capture("call-0")],
            stage="measurement",
        )
    with pytest.raises(ValueError, match="duplicate call record"):
        build_trajectory(
            records=[record, _call_record()],
            captures=[_capture("call-0")],
            stage="measurement",
        )
    with pytest.raises(ValueError, match="without a call record"):
        build_trajectory(
            records=[record],
            captures=[_capture("call-0"), _capture("call-9")],
            stage="measurement",
        )
    with pytest.raises(ValueError, match="duplicate trajectory coordinate"):
        build_trajectory(
            records=[_call_record("call-a"), _call_record("call-b")],
            captures=[_capture("call-a"), _capture("call-b")],
            stage="measurement",
        )


def test_empty_trajectory_is_stable() -> None:
    store = build_trajectory(records=[], captures=[], stage="measurement")
    assert len(store) == 0
    assert store.records == ()
    assert store.to_json()["records"] == []
    assert store.segments()["records"] == 0
    assert store.fingerprint() == TrajectoryStore().fingerprint()


def test_multi_warmup_rounds_do_not_collide() -> None:
    records = [_call_record("call-0"), _call_record("call-1", call_index=1)]
    captures = [_capture("call-0"), _capture("call-1")]
    first = build_trajectory(records=records, captures=captures, stage="warmup")
    second = build_trajectory(records=records, captures=captures, stage="warmup#2")
    assert first.fingerprint() != second.fingerprint()

    combined = build_trajectory(records=records, captures=captures, stage="warmup")
    assert combined.append(second.records[0]) is None
    for record in second.records[1:]:
        combined.append(record)

    assert len(combined) == 4
    keys = {record.attempt.key() for record in combined.records}
    assert len(keys) == 4
    assert combined.segments()["stages"] == {"warmup": 2, "warmup#2": 2}
    with pytest.raises(ValueError, match="duplicate trajectory coordinate"):
        combined.append(first.records[0])


def test_segments_counts() -> None:
    records = [
        _call_record("call-0", attempt=1),
        _call_record("call-1", attempt=2),
        _call_record("call-2", call_kind="summarization", call_index=1),
        _call_record("call-3", turn_index=1),
    ]
    captures = [
        _capture("call-0"),
        _capture("call-1", status="probe_failed", payload=None, error="probe exploded"),
        _capture("call-2", payload=_payload("summary")),
    ]
    store = build_trajectory(records=records, captures=captures, stage="measurement")

    assert store.segments() == {
        "records": 4,
        "stages": {"measurement": 4},
        "kinds": {"conversation": 3, "summarization": 1},
        "status": {"captured": 2, "missing_capture": 1, "probe_failed": 1},
        "retries": 1,
        "failed": 2,
        "summaries": 1,
    }


def test_attempt_record_and_capture_roundtrip() -> None:
    attempt = Attempt("REC-01", 0, "warmup#2", 1, "conversation", 2, 3)
    assert Attempt.from_dict(attempt.to_dict()) == attempt

    record = TrajectoryRecord(
        attempt=attempt,
        view=WireView("a" * 64, ("b" * 64,)),
        status="captured",
        model_call_id="call-3",
        request_sha256="c" * 64,
        wire_error=None,
    )
    assert TrajectoryRecord.from_dict(record.to_dict()) == record

    capture = WireCapture(
        model_call_id="call-3",
        payload={"messages": [{"role": "user", "content": "private synthetic input"}]},
        request_sha256="c" * 64,
        status="captured",
        error=None,
    )
    assert WireCapture.from_dict(capture.to_dict()) == capture
