"""P8: the real Host registers a Standard Trace observer on committed facts."""

from __future__ import annotations

import asyncio
import json
from pathlib import Path

from tests.harness.batch02_support import make_run_request
from tests.harness.support import make_context

from harness_adapters.fakes.models import FakeModelA
from harness_core.contracts.events import EventDurability, EventEnvelope
from harness_core.contracts.execution import RunStatus
from harness_host.composition import HostConfig, build_host
from harness_host.standard_trace import StandardTraceObserver


class _ExplodingObserver:
    observer_id = "exploding"
    observer_version = "1.0"

    async def observe(self, event: EventEnvelope) -> None:
        raise RuntimeError("observer must never break a Run")


def test_host_trace_observer_records_committed_facts_in_order(tmp_path: Path) -> None:
    async def scenario() -> None:
        observer = StandardTraceObserver()
        model = FakeModelA()
        host = build_host(
            HostConfig(data_dir=tmp_path / "host", control_token="t" * 40),
            model=model,
            trace_observers=(observer,),
        )
        try:
            context = make_context(run_id="run-trace-1")
            outcome = await host.runtime.run(make_run_request(), context)

            assert outcome.state.status is RunStatus.SUCCEEDED, outcome.result
            entries = observer.entries
            assert entries
            assert {entry.run_id for entry in entries} == {"run-trace-1"}
            sequences = [entry.sequence for entry in entries]
            assert sequences == sorted(sequences)
            types = set(observer.event_types())
            assert "run.started" in types
            assert "model.started" in types
            assert "model.completed" in types
            assert "tool.completed" in types
            assert "run.completed" in types
            assert observer.duplicates == 0
            assert observer.causality_gaps() == ()
            # Only safe identifiers and payload key names are retained.
            serialized = json.dumps([entry.to_dict() for entry in entries])
            assert "sk-" not in serialized
            assert "帮我找一部科幻动画" not in serialized
        finally:
            host.close()

    asyncio.run(scenario())


def test_observer_replay_is_deduplicated(tmp_path: Path) -> None:
    async def scenario() -> None:
        observer = StandardTraceObserver()
        host = build_host(
            HostConfig(data_dir=tmp_path / "host", control_token="t" * 40),
            model=FakeModelA(),
            trace_observers=(observer,),
        )
        try:
            await host.runtime.run(make_run_request(), make_context(run_id="run-trace-2"))
            original = observer.entries[0]
            replay = EventEnvelope(
                event_id=original.event_id,
                run_id=original.run_id,
                occurred_at=original.occurred_at,
                event_type=original.event_type,
                payload_type="RunStarted",
                durability=EventDurability.DURABLE_FACT,
                payload={},
                sequence=original.sequence,
            )
            await observer.observe(replay)
            await observer.observe(replay)
            assert observer.duplicates == 2
            assert len(observer.entries) == len({entry.event_id for entry in observer.entries})
        finally:
            host.close()

    asyncio.run(scenario())


def test_observer_failure_never_blocks_the_run(tmp_path: Path) -> None:
    async def scenario() -> None:
        host = build_host(
            HostConfig(data_dir=tmp_path / "host", control_token="t" * 40),
            model=FakeModelA(),
            trace_observers=(_ExplodingObserver(),),
        )
        try:
            outcome = await host.runtime.run(make_run_request(), make_context(run_id="run-trace-3"))
            assert outcome.state.status is RunStatus.SUCCEEDED, outcome.result
        finally:
            host.close()

    asyncio.run(scenario())
