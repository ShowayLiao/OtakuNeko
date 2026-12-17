"""Host-owned Standard Trace observer (P8).

The observer is registered on the ``event.committed`` trigger point and consumes
already-committed Journal facts through the lifecycle kernel. It is strictly
read-only and bounded: it stores only the public projection of each event
(identities, ordering and payload key names, never payload values), de-duplicates
replayed events by ``event_id``, and never raises into the Run.
"""

from __future__ import annotations

from collections import OrderedDict
from collections.abc import Mapping
from dataclasses import dataclass

from harness_core.contracts.events import EventEnvelope, public_event


@dataclass(frozen=True, slots=True)
class TraceEntry:
    """One observed committed fact, reduced to safe identifiers."""

    event_id: str
    run_id: str
    sequence: int
    event_type: str
    occurred_at: str
    causation_id: str | None
    correlation_id: str | None
    step_id: str | None
    model_call_id: str | None
    invocation_id: str | None
    payload_keys: tuple[str, ...]

    def to_dict(self) -> dict[str, object]:
        return {
            "event_id": self.event_id,
            "run_id": self.run_id,
            "sequence": self.sequence,
            "event_type": self.event_type,
            "occurred_at": self.occurred_at,
            "causation_id": self.causation_id,
            "correlation_id": self.correlation_id,
            "step_id": self.step_id,
            "model_call_id": self.model_call_id,
            "invocation_id": self.invocation_id,
            "payload_keys": list(self.payload_keys),
        }


class StandardTraceObserver:
    """Bounded diagnostic consumer of committed events for one Host."""

    observer_id = "host.standard-trace"
    observer_version = "1.0"

    def __init__(self, *, capacity: int = 2048) -> None:
        if isinstance(capacity, bool) or not isinstance(capacity, int) or capacity < 1:
            raise ValueError("capacity must be a positive int")
        self._capacity = capacity
        self._entries: OrderedDict[str, TraceEntry] = OrderedDict()
        self._duplicates = 0
        self._evicted = 0

    async def observe(self, event: EventEnvelope) -> None:
        projected = public_event(event)
        if projected.event_id in self._entries:
            self._duplicates += 1
            return
        payload = projected.payload
        entry = TraceEntry(
            event_id=projected.event_id,
            run_id=projected.run_id,
            sequence=projected.sequence if projected.sequence is not None else 0,
            event_type=projected.event_type,
            occurred_at=projected.occurred_at,
            causation_id=projected.causation_id,
            correlation_id=projected.correlation_id,
            step_id=projected.step_id,
            model_call_id=projected.model_call_id,
            invocation_id=projected.invocation_id,
            payload_keys=tuple(sorted(payload.keys())) if isinstance(payload, Mapping) else (),
        )
        self._entries[entry.event_id] = entry
        while len(self._entries) > self._capacity:
            self._entries.popitem(last=False)
            self._evicted += 1

    @property
    def entries(self) -> tuple[TraceEntry, ...]:
        return tuple(self._entries.values())

    @property
    def duplicates(self) -> int:
        return self._duplicates

    @property
    def evicted(self) -> int:
        return self._evicted

    def event_types(self) -> tuple[str, ...]:
        return tuple(entry.event_type for entry in self._entries.values())

    def causality_gaps(self) -> tuple[str, ...]:
        """Causation ids that reference facts outside the bounded window."""

        known = set(self._entries)
        missing: list[str] = []
        for entry in self._entries.values():
            if entry.causation_id is not None and entry.causation_id not in known:
                missing.append(entry.causation_id)
        return tuple(dict.fromkeys(missing))

    def to_dict(self) -> dict[str, object]:
        return {
            "observer_id": self.observer_id,
            "observer_version": self.observer_version,
            "entry_count": len(self._entries),
            "capacity": self._capacity,
            "duplicates": self._duplicates,
            "evicted": self._evicted,
            "event_types": list(self.event_types()),
        }


__all__ = ["StandardTraceObserver", "TraceEntry"]
