"""RI10: evidence sources and sensitive-data boundaries for the run inspector.

These tests pin the *sources* the Inspector may expose (durable Journal facts,
safe descriptor metadata, debug-capture quality markers) and prove that raw
reasoning, credentials, provider payloads and controlled bodies never leak into
snapshot, events, export or health.
"""

from __future__ import annotations

import asyncio
import json
from dataclasses import replace
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

import pytest
from tests.harness.integration.test_run_inspector import (
    InspectorHarness as _RunInspectorHarness,
)
from tests.harness.integration.test_run_inspector import (
    _event,
)

from harness_core.contracts.debug_capture import (
    DebugCaptureKind,
    create_debug_capture_fact,
)
from harness_core.contracts.events import EventType
from harness_host.debug_capture import (
    DEBUG_CAPTURE_READ_SCOPE,
    DebugCapturePolicy,
    DebugCaptureStore,
)
from harness_host.run_inspector import (
    InspectorDebugForbidden,
    RunInspectorService,
)

CURSOR_KEY = b"ri10-evidence-cursor-key-000000001"
_CANARY = "RI10-PRIVATE-CANARY"
_NOW = "2026-12-02T00:00:00Z"


def _inspector(
    harness: _RunInspectorHarness,
    store: DebugCaptureStore | None = None,
    *,
    clock: Any = None,
) -> RunInspectorService:
    return RunInspectorService(
        authorizer=harness.service,
        reader=harness.journal,
        captures=store,
        cursor_key=CURSOR_KEY,
        clock=clock,
    )


def _snapshot_surface(snapshot: Any) -> dict[str, Any]:
    return {
        "run": snapshot.run.to_dict(),
        "events": [event.to_dict() for event in snapshot.events],
        "operations": [operation.to_dict() for operation in snapshot.operations],
        "relations": [relation.to_dict() for relation in snapshot.relations],
        "health": snapshot.health.to_dict(),
    }


def test_controlled_bodies_and_raw_text_stay_outside_observation_surfaces(
    tmp_path: Path,
) -> None:
    async def scenario() -> None:
        harness = _RunInspectorHarness(tmp_path)
        store = DebugCaptureStore(
            policy=DebugCapturePolicy(enabled=True),
            clock=lambda: datetime(2026, 12, 2, tzinfo=UTC),
        )
        inspector = _inspector(harness, store, clock=lambda: _NOW)
        await harness.seed_completed_model_tool_run()

        await store.capture(
            create_debug_capture_fact(
                capture_id="capture-1",
                run_id="run-1",
                tenant_id=harness.user.tenant_id,
                principal_id=harness.user.principal_id,
                kind=DebugCaptureKind.MODEL_REQUEST,
                occurred_at=_NOW,
                payload={
                    "reasoning": f"{_CANARY} chain-of-thought",
                    "api_key": f"{_CANARY} credential",
                    "messages": [{"role": "user", "content": f"{_CANARY} raw prompt"}],
                },
                model_call_id="mc-1",
            )
        )

        session_id = harness.session_id
        snapshot = await inspector.snapshot(harness.user, session_id=session_id, run_id="run-1")
        page = await inspector.events(
            harness.user, session_id=session_id, run_id="run-1", limit=100
        )
        bundle = await inspector.export(harness.user, session_id=session_id, run_id="run-1")
        health = await inspector.health(harness.user, session_id=session_id, run_id="run-1")
        descriptors = await inspector.payload_descriptors(
            harness.user, session_id=session_id, run_id="run-1"
        )
        surfaces = json.dumps(
            {
                "snapshot": _snapshot_surface(snapshot),
                "events": [event.to_dict() for event in page.events],
                "export": bundle.to_dict(),
                "health": health.health.to_dict(),
                "descriptors": [descriptor.to_dict() for descriptor in descriptors.descriptors],
            },
            ensure_ascii=False,
            sort_keys=True,
        )

        # The captured body itself is a separate controlled surface, never a fact.
        assert _CANARY not in surfaces
        assert "chain-of-thought" not in surfaces
        assert "raw prompt" not in surfaces
        assert [descriptor.slot_id for descriptor in descriptors.descriptors] == ["capture-1"]

        # Controlled bodies remain readable only through the debug-scope route.
        with pytest.raises(InspectorDebugForbidden):
            await inspector.payload(
                harness.user,
                session_id=session_id,
                run_id="run-1",
                slot_id="capture-1",
            )
        debug_user = replace(
            harness.user,
            scopes=frozenset({*harness.user.scopes, DEBUG_CAPTURE_READ_SCOPE}),
        )
        body = await inspector.payload(
            debug_user,
            session_id=session_id,
            run_id="run-1",
            slot_id="capture-1",
        )
        assert _CANARY in body.content

    asyncio.run(scenario())


def test_child_run_events_expose_only_safe_references(tmp_path: Path) -> None:
    async def scenario() -> None:
        harness = _RunInspectorHarness(tmp_path)
        await harness.start_run("run-1")
        await harness.commit(
            "run-1",
            version=2,
            last_sequence=3,
            events=(
                _event(
                    2,
                    EventType.CHILD_RUN_REQUESTED,
                    {
                        "child_run_id": "child-run-1",
                        "intent": "search",
                        "raw_prompt": f"{_CANARY} child request",
                    },
                    run_id="run-1",
                ),
                _event(
                    3,
                    EventType.CHILD_RUN_COMPLETED,
                    {
                        "child_run_id": "child-run-1",
                        "status": "succeeded",
                        "raw_output": f"{_CANARY} child output",
                    },
                    run_id="run-1",
                ),
            ),
        )

        snapshot = await harness.inspector.snapshot(
            harness.user, session_id=harness.session_id, run_id="run-1"
        )
        child_events = [event for event in snapshot.events if int(event.sequence or 0) > 1]
        assert len(child_events) == 2
        # Child lifecycle is not a projected operation yet: it must degrade to a
        # typed but empty fact carrying only the stable child reference.
        assert {event.event_type for event in child_events} == {"unmapped"}
        assert all(event.data == {} for event in child_events)
        assert child_events[0].ids["child_run_id"] == "child-run-1"
        surface = json.dumps(_snapshot_surface(snapshot), sort_keys=True)
        assert _CANARY not in surface
        assert "child-run-1" in surface

    asyncio.run(scenario())


def test_compaction_and_hook_durable_ids_project_without_private_text(
    tmp_path: Path,
) -> None:
    async def scenario() -> None:
        harness = _RunInspectorHarness(tmp_path)
        await harness.start_run("run-1")
        await harness.commit(
            "run-1",
            version=2,
            last_sequence=4,
            events=(
                _event(
                    2,
                    EventType.CONTEXT_COMPACTION_STARTED,
                    {
                        "operation_id": "cmp-1",
                        "strategy": "summary",
                        "phase": "start",
                        "summary_text": f"{_CANARY} compacted history",
                    },
                    run_id="run-1",
                ),
                _event(
                    3,
                    EventType.CONTEXT_COMPACTION_COMPLETED,
                    {
                        "operation_id": "cmp-1",
                        "duration_ms": 120,
                        "estimated_tokens_before": 900,
                        "estimated_tokens_after": 300,
                        "summary_text": f"{_CANARY} compacted history",
                    },
                    run_id="run-1",
                ),
                _event(
                    4,
                    EventType.APPROVAL_REVIEW_STARTED,
                    {
                        "review_id": "review-1",
                        "reviewer_id": "hook-1",
                        "reviewer_version": "1",
                        "evidence": f"{_CANARY} reviewer evidence",
                    },
                    run_id="run-1",
                ),
            ),
        )
        operations = {
            operation.operation_id: operation
            for operation in (
                await harness.inspector.snapshot(
                    harness.user, session_id=harness.session_id, run_id="run-1"
                )
            ).operations
        }
        compaction = operations["compaction:run-1:cmp-1"]
        assert compaction.kind == "compaction"
        assert compaction.ids["operation_id"] == "cmp-1"
        assert compaction.facts["estimated_tokens_before"] == 900
        hook = operations["hook:run-1:review-1"]
        assert hook.kind == "hook"
        assert hook.ids["review_id"] == "review-1"
        assert hook.extension["point"] == "approval.review"
        surface = json.dumps(
            {key: operation.to_dict() for key, operation in operations.items()},
            sort_keys=True,
        )
        assert _CANARY not in surface

    asyncio.run(scenario())
