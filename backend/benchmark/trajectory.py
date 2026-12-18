"""Digest-only fixed-trajectory observations of synthetic cache-v3 requests.

P1 evidence is keyed by an :class:`Attempt` coordinate — case, repeat, stage,
turn, call kind, call ordinal and attempt number — and archived as a
:class:`WireView` that retains only SHA-256 digests of the rendered tools and
messages.  No clear-text provider message is stored, so synthetic baselines can
be committed and diffed without leaking prompt content.

``compare_attempts`` is the strict cache-v2 replay gate: it raises on any
misalignment.  ``compare_trajectories`` is the reportable cache-v3 gate: it
never raises for trajectory drift and pins the first divergence instead.
"""

from __future__ import annotations

import hashlib
import json
from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from itertools import zip_longest
from pathlib import Path
from typing import Any

from benchmark.reporting.call_records import CallRecord

__all__ = [
    "TRAJECTORY_SCHEMA_VERSION",
    "Attempt",
    "TrajectoryComparison",
    "TrajectoryDivergence",
    "TrajectoryRecord",
    "TrajectoryStore",
    "WireCapture",
    "WireView",
    "build_trajectory",
    "compare_attempts",
    "compare_trajectories",
]

TRAJECTORY_SCHEMA_VERSION = "cache-v3-trajectory/1.0"

_CAPTURED = "captured"
_MISSING_CAPTURE = "missing_capture"


def _json(value: object) -> str:
    return json.dumps(value, ensure_ascii=False, sort_keys=True, separators=(",", ":"))


def _digest(value: object) -> str:
    """SHA-256 of the canonical JSON encoding; the value itself is never kept."""
    return hashlib.sha256(_json(value).encode("utf-8")).hexdigest()


def _require_mapping(value: object, label: str) -> Mapping[str, Any]:
    if not isinstance(value, Mapping):
        raise ValueError(f"{label} must be a JSON object")
    return value


def _optional_str(value: object) -> str | None:
    return None if value is None else str(value)


@dataclass(frozen=True, slots=True)
class Attempt:
    """Stable coordinate of one dispatched model call inside a benchmark run."""

    case: str
    repeat: int
    stage: str
    turn: int
    kind: str
    ordinal: int
    attempt: int

    def key(self) -> tuple[str, int, str, int, str, int, int]:
        """Hashable coordinate used to align baseline and candidate trajectories."""
        return (
            self.case,
            self.repeat,
            self.stage,
            self.turn,
            self.kind,
            self.ordinal,
            self.attempt,
        )

    def to_dict(self) -> dict[str, Any]:
        return {
            "case": self.case,
            "repeat": self.repeat,
            "stage": self.stage,
            "turn": self.turn,
            "kind": self.kind,
            "ordinal": self.ordinal,
            "attempt": self.attempt,
        }

    @classmethod
    def from_dict(cls, data: Any) -> Attempt:
        payload = _require_mapping(data, "attempt")
        try:
            return cls(
                case=str(payload["case"]),
                repeat=int(payload["repeat"]),
                stage=str(payload["stage"]),
                turn=int(payload["turn"]),
                kind=str(payload["kind"]),
                ordinal=int(payload["ordinal"]),
                attempt=int(payload["attempt"]),
            )
        except KeyError as error:
            raise ValueError(f"attempt is missing {error.args[0]!r}") from error


def _first_message_change(left: WireView, right: WireView) -> int | None:
    for index, (before, after) in enumerate(zip_longest(left.messages, right.messages)):
        if before != after:
            return index
    return None


@dataclass(frozen=True, slots=True)
class WireView:
    """Digest-only identity of the rendered request wire for one model call."""

    tools: str
    messages: tuple[str, ...]

    @classmethod
    def capture(cls, payload: Mapping[str, Any]) -> WireView:
        messages = payload.get("messages")
        if not isinstance(messages, list):
            raise ValueError("expected rendered messages")
        return cls(
            tools=_digest(payload.get("tools")),
            messages=tuple(_digest(message) for message in messages),
        )

    def first_change(self, other: WireView) -> int | None:
        """Index of the first rendered difference; ``0`` means the tools changed."""
        if self.tools != other.tools:
            return 0
        return _first_message_change(self, other)


@dataclass(frozen=True, slots=True)
class WireCapture:
    """One host-side wire probe for a dispatched model call.

    The rendered ``payload`` is kept only long enough to build a digest-only
    :class:`WireView`; trajectory artifacts never persist it.
    """

    model_call_id: str
    payload: Mapping[str, Any] | None = None
    request_sha256: str | None = None
    status: str = "captured"
    error: str | None = None

    def to_dict(self) -> dict[str, Any]:
        return {
            "model_call_id": self.model_call_id,
            "payload": dict(self.payload) if self.payload is not None else None,
            "request_sha256": self.request_sha256,
            "status": self.status,
            "error": self.error,
        }

    @classmethod
    def from_dict(cls, data: Any) -> WireCapture:
        payload = _require_mapping(data, "wire capture")
        raw_payload = payload.get("payload")
        if raw_payload is not None:
            raw_payload = dict(_require_mapping(raw_payload, "wire capture payload"))
        try:
            model_call_id = str(payload["model_call_id"])
            status = str(payload["status"])
        except KeyError as error:
            raise ValueError(f"wire capture is missing {error.args[0]!r}") from error
        return cls(
            model_call_id=model_call_id,
            payload=raw_payload,
            request_sha256=_optional_str(payload.get("request_sha256")),
            status=status,
            error=_optional_str(payload.get("error")),
        )


@dataclass(frozen=True, slots=True)
class TrajectoryRecord:
    """One digest-only trajectory step (call coordinate plus wire evidence)."""

    attempt: Attempt
    view: WireView
    status: str
    model_call_id: str
    request_sha256: str | None
    wire_error: str | None = None

    def to_dict(self) -> dict[str, Any]:
        return {
            "attempt": self.attempt.to_dict(),
            "view": {"tools": self.view.tools, "messages": list(self.view.messages)},
            "status": self.status,
            "model_call_id": self.model_call_id,
            "request_sha256": self.request_sha256,
            "wire_error": self.wire_error,
        }

    @classmethod
    def from_dict(cls, data: Any) -> TrajectoryRecord:
        payload = _require_mapping(data, "trajectory record")
        attempt = Attempt.from_dict(payload.get("attempt"))
        view = _require_mapping(payload.get("view"), "trajectory record view")
        tools = view.get("tools")
        messages = view.get("messages")
        if not isinstance(tools, str):
            raise ValueError("trajectory record view.tools must be a string")
        if not isinstance(messages, list) or not all(isinstance(item, str) for item in messages):
            raise ValueError("trajectory record view.messages must be a list of strings")
        try:
            model_call_id = str(payload["model_call_id"])
            status = str(payload["status"])
        except KeyError as error:
            raise ValueError(f"trajectory record is missing {error.args[0]!r}") from error
        return cls(
            attempt=attempt,
            view=WireView(tools, tuple(messages)),
            status=status,
            model_call_id=model_call_id,
            request_sha256=_optional_str(payload.get("request_sha256")),
            wire_error=_optional_str(payload.get("wire_error")),
        )


def _fingerprint(records: Sequence[TrajectoryRecord]) -> str:
    """Digest of the ordered digest-only trajectory (volatile ids excluded)."""
    return _digest(
        [
            [
                list(record.attempt.key()),
                record.status,
                record.view.tools,
                list(record.view.messages),
                record.request_sha256,
            ]
            for record in records
        ]
    )


class TrajectoryStore:
    """Ordered, digest-only trajectory of one benchmark observation."""

    def __init__(self, records: Sequence[TrajectoryRecord] = ()) -> None:
        self._records: list[TrajectoryRecord] = []
        self._keys: set[tuple[str, int, str, int, str, int, int]] = set()
        for record in records:
            self.append(record)

    @property
    def records(self) -> tuple[TrajectoryRecord, ...]:
        return tuple(self._records)

    def __len__(self) -> int:
        return len(self._records)

    def append(self, record: TrajectoryRecord) -> None:
        key = record.attempt.key()
        if key in self._keys:
            raise ValueError(
                f"duplicate trajectory coordinate {key!r}; "
                "stamp a distinct stage per observation round"
            )
        self._keys.add(key)
        self._records.append(record)

    def fingerprint(self) -> str:
        """Stable digest of the whole trajectory including order and failures."""
        return _fingerprint(self._records)

    def segments(self) -> dict[str, Any]:
        """Segmented call counts used by the P1 acceptance report."""
        stages: dict[str, int] = {}
        kinds: dict[str, int] = {}
        statuses: dict[str, int] = {}
        retries = 0
        failed = 0
        summaries = 0
        for record in self._records:
            attempt = record.attempt
            stages[attempt.stage] = stages.get(attempt.stage, 0) + 1
            kinds[attempt.kind] = kinds.get(attempt.kind, 0) + 1
            statuses[record.status] = statuses.get(record.status, 0) + 1
            if attempt.attempt > 1:
                retries += 1
            if record.status != _CAPTURED:
                failed += 1
            if attempt.kind == "summarization":
                summaries += 1
        return {
            "records": len(self._records),
            "stages": dict(sorted(stages.items())),
            "kinds": dict(sorted(kinds.items())),
            "status": dict(sorted(statuses.items())),
            "retries": retries,
            "failed": failed,
            "summaries": summaries,
        }

    def write_jsonl(self, path: Path) -> None:
        """Write one canonical JSON line per record; digests only, no plaintext."""
        with path.open("w", encoding="utf-8", newline="\n") as handle:
            for record in self._records:
                handle.write(_json(record.to_dict()))
                handle.write("\n")

    @classmethod
    def from_jsonl(cls, path: Path) -> TrajectoryStore:
        records: list[TrajectoryRecord] = []
        for line in path.read_text(encoding="utf-8").splitlines():
            if line.strip():
                records.append(TrajectoryRecord.from_dict(json.loads(line)))
        return cls(records)

    def to_json(self) -> dict[str, Any]:
        """JSON-serializable report payload for baseline archives and reports."""
        return {
            "schema_version": TRAJECTORY_SCHEMA_VERSION,
            "fingerprint": self.fingerprint(),
            "segments": self.segments(),
            "records": [record.to_dict() for record in self._records],
        }


def _trajectory_record(
    *,
    attempt: Attempt,
    record: CallRecord,
    capture: WireCapture | None,
) -> TrajectoryRecord:
    if capture is None:
        return TrajectoryRecord(
            attempt=attempt,
            view=WireView("", ()),
            status=_MISSING_CAPTURE,
            model_call_id=record.model_call_id,
            request_sha256=record.request_sha256,
        )
    view = WireView("", ())
    if capture.status == _CAPTURED and capture.payload is not None:
        view = WireView.capture(capture.payload)
    return TrajectoryRecord(
        attempt=attempt,
        view=view,
        status=capture.status,
        model_call_id=record.model_call_id,
        request_sha256=capture.request_sha256 or record.request_sha256,
        wire_error=capture.error,
    )


def build_trajectory(
    *,
    records: Sequence[CallRecord],
    captures: Sequence[WireCapture],
    stage: str,
) -> TrajectoryStore:
    """Build a digest-only trajectory, stamping every attempt with ``stage``.

    ``stage`` labels the observation round (for example ``warmup``,
    ``warmup#2`` or ``measurement``) so repeated warmup runs of one case keep
    unique coordinates.  Captures must match call records by ``model_call_id``;
    a dispatched call without a probe capture is recorded as
    ``missing_capture`` with an empty :class:`WireView`.
    """
    capture_by_call: dict[str, WireCapture] = {}
    for capture in captures:
        if capture.model_call_id in capture_by_call:
            raise ValueError(f"duplicate wire capture for model_call_id {capture.model_call_id!r}")
        capture_by_call[capture.model_call_id] = capture

    record_ids: set[str] = set()
    for record in records:
        if record.model_call_id in record_ids:
            raise ValueError(f"duplicate call record model_call_id {record.model_call_id!r}")
        record_ids.add(record.model_call_id)

    unmatched = sorted(set(capture_by_call) - record_ids)
    if unmatched:
        raise ValueError(f"wire capture(s) without a call record: {', '.join(unmatched)}")

    trajectory = TrajectoryStore()
    for record in records:
        attempt = Attempt(
            case=record.case_id,
            repeat=record.repeat_index,
            stage=stage,
            turn=record.turn_index,
            kind=record.call_kind,
            ordinal=record.call_index,
            attempt=record.attempt,
        )
        trajectory.append(
            _trajectory_record(
                attempt=attempt,
                record=record,
                capture=capture_by_call.get(record.model_call_id),
            )
        )
    return trajectory


@dataclass(frozen=True, slots=True)
class TrajectoryDivergence:
    """One reportable difference between a baseline and a candidate trajectory."""

    attempt: Attempt
    message_index: int | None
    field: str
    detail: str

    def to_dict(self) -> dict[str, Any]:
        return {
            "attempt": self.attempt.to_dict(),
            "message_index": self.message_index,
            "field": self.field,
            "detail": self.detail,
        }


@dataclass(frozen=True, slots=True)
class TrajectoryComparison:
    """Reportable cache-v3 trajectory comparison for reports and gates."""

    equal: bool
    aligned: bool
    fingerprint_equal: bool
    baseline_fingerprint: str
    candidate_fingerprint: str
    divergences: tuple[TrajectoryDivergence, ...]
    first_divergence: TrajectoryDivergence | None
    missing: tuple[Attempt, ...]
    extra: tuple[Attempt, ...]

    def to_dict(self) -> dict[str, Any]:
        return {
            "equal": self.equal,
            "aligned": self.aligned,
            "fingerprint_equal": self.fingerprint_equal,
            "baseline_fingerprint": self.baseline_fingerprint,
            "candidate_fingerprint": self.candidate_fingerprint,
            "divergences": [divergence.to_dict() for divergence in self.divergences],
            "first_divergence": (
                self.first_divergence.to_dict() if self.first_divergence is not None else None
            ),
            "missing": [attempt.to_dict() for attempt in self.missing],
            "extra": [attempt.to_dict() for attempt in self.extra],
        }


def _as_records(
    source: Sequence[TrajectoryRecord] | TrajectoryStore,
) -> tuple[TrajectoryRecord, ...]:
    if isinstance(source, TrajectoryStore):
        return source.records
    return tuple(source)


def _record_divergences(
    baseline: TrajectoryRecord,
    candidate: TrajectoryRecord,
) -> list[TrajectoryDivergence]:
    attempt = baseline.attempt
    divergences: list[TrajectoryDivergence] = []
    if baseline.status != candidate.status:
        divergences.append(
            TrajectoryDivergence(
                attempt=attempt,
                message_index=None,
                field="status",
                detail=f"wire status {baseline.status!r} != {candidate.status!r}",
            )
        )
    if baseline.view.tools != candidate.view.tools:
        divergences.append(
            TrajectoryDivergence(
                attempt=attempt,
                message_index=None,
                field="tools",
                detail="rendered tool schema digests differ",
            )
        )
    message_index = _first_message_change(baseline.view, candidate.view)
    if message_index is not None:
        divergences.append(
            TrajectoryDivergence(
                attempt=attempt,
                message_index=message_index,
                field="messages",
                detail=f"rendered message digests differ at index {message_index}",
            )
        )
    if baseline.request_sha256 != candidate.request_sha256:
        divergences.append(
            TrajectoryDivergence(
                attempt=attempt,
                message_index=None,
                field="request",
                detail=f"request sha256 {baseline.request_sha256} != {candidate.request_sha256}",
            )
        )
    return divergences


def compare_trajectories(
    baseline: Sequence[TrajectoryRecord] | TrajectoryStore,
    candidate: Sequence[TrajectoryRecord] | TrajectoryStore,
) -> TrajectoryComparison:
    """Compare two trajectories and report the first divergence (never raises).

    Misaligned trajectories still compare the common positional prefix, so a
    digest drift before an inserted or dropped call is not hidden by it.
    """
    baseline_records = _as_records(baseline)
    candidate_records = _as_records(candidate)
    baseline_fingerprint = _fingerprint(baseline_records)
    candidate_fingerprint = _fingerprint(candidate_records)
    fingerprint_equal = baseline_fingerprint == candidate_fingerprint

    baseline_keys = tuple(record.attempt.key() for record in baseline_records)
    candidate_keys = tuple(record.attempt.key() for record in candidate_records)
    aligned = baseline_keys == candidate_keys

    missing: tuple[Attempt, ...] = ()
    extra: tuple[Attempt, ...] = ()
    divergences: list[TrajectoryDivergence] = []

    if aligned:
        for baseline_record, candidate_record in zip(
            baseline_records, candidate_records, strict=True
        ):
            divergences.extend(_record_divergences(baseline_record, candidate_record))
    else:
        candidate_key_set = set(candidate_keys)
        baseline_key_set = set(baseline_keys)
        missing = tuple(
            record.attempt
            for record in baseline_records
            if record.attempt.key() not in candidate_key_set
        )
        extra = tuple(
            record.attempt
            for record in candidate_records
            if record.attempt.key() not in baseline_key_set
        )
        baseline_positions = {
            record.attempt.key(): index for index, record in enumerate(baseline_records)
        }
        candidate_positions = {
            record.attempt.key(): index for index, record in enumerate(candidate_records)
        }
        # Misalignment must not hide drift in the common positional prefix: an
        # inserted call at the front shifts later coordinates but the calls
        # before the insertion still line up and their digests must be compared.
        ordered: list[tuple[int, TrajectoryDivergence]] = []
        for index in range(min(len(baseline_records), len(candidate_records))):
            if baseline_keys[index] != candidate_keys[index]:
                break
            ordered.extend(
                (index, divergence)
                for divergence in _record_divergences(
                    baseline_records[index], candidate_records[index]
                )
            )
        ordered.extend(
            (
                baseline_positions[attempt.key()],
                TrajectoryDivergence(
                    attempt=attempt,
                    message_index=None,
                    field="missing",
                    detail="attempt present in baseline only",
                ),
            )
            for attempt in missing
        )
        ordered.extend(
            (
                candidate_positions[attempt.key()],
                TrajectoryDivergence(
                    attempt=attempt,
                    message_index=None,
                    field="extra",
                    detail="attempt present in candidate only",
                ),
            )
            for attempt in extra
        )
        ordered.sort(key=lambda item: item[0])
        divergences.extend(divergence for _, divergence in ordered)
        if not divergences and len(baseline_keys) == len(candidate_keys):
            for index, baseline_key in enumerate(baseline_keys):
                candidate_key = candidate_keys[index]
                if baseline_key != candidate_key:
                    divergences.append(
                        TrajectoryDivergence(
                            attempt=candidate_records[index].attempt,
                            message_index=None,
                            field="extra",
                            detail=(
                                f"attempt order changed at index {index}: "
                                f"expected {baseline_key!r}, found {candidate_key!r}"
                            ),
                        )
                    )
                    break

    first_divergence = divergences[0] if divergences else None
    equal = aligned and not divergences and fingerprint_equal
    return TrajectoryComparison(
        equal=equal,
        aligned=aligned,
        fingerprint_equal=fingerprint_equal,
        baseline_fingerprint=baseline_fingerprint,
        candidate_fingerprint=candidate_fingerprint,
        divergences=tuple(divergences),
        first_divergence=first_divergence,
        missing=missing,
        extra=extra,
    )


def compare_attempts(
    baseline: Sequence[tuple[Attempt, WireView]],
    candidate: Sequence[tuple[Attempt, WireView]],
) -> list[int | None]:
    """Strict cache-v2 replay gate: require aligned attempts even after failures."""
    changes: list[int | None] = []
    seen: set[Attempt] = set()
    for index, (left, right) in enumerate(zip_longest(baseline, candidate)):
        if left is None or right is None or left[0] != right[0] or left[0] in seen:
            raise ValueError(f"trajectory divergence at {index}")
        seen.add(left[0])
        changes.append(left[1].first_change(right[1]))
    return changes
