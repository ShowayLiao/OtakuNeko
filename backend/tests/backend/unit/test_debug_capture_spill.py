"""Durable spilling of opt-in Debug Capture payloads across backend restarts."""

from __future__ import annotations

import asyncio
from datetime import UTC, datetime, timedelta

from harness_core.contracts.debug_capture import (
    DebugCaptureKind,
    create_debug_capture_fact,
)
from harness_host.debug_capture import DebugCapturePolicy, DebugCaptureStore, SafeDebugCapturePort
from otakuneko_backend.debug_capture_spill import (
    DebugCaptureSpill,
    SpillingDebugCapturePort,
    restore_spilled_captures,
)

_RUN_ID = "run-spill-1"
_CAPTURE_ID = "capture-spill-1"


def _now() -> datetime:
    return datetime.now(UTC)


def _fact(
    *,
    capture_id: str = _CAPTURE_ID,
    run_id: str = _RUN_ID,
    payload: dict[str, object] | None = None,
):
    return create_debug_capture_fact(
        capture_id=capture_id,
        run_id=run_id,
        tenant_id="tenant-1",
        principal_id="owner-1",
        kind=DebugCaptureKind.TOOL_DISPATCH,
        occurred_at=_now().isoformat().replace("+00:00", "Z"),
        payload=payload
        or {
            "capability_id": "media.search",
            "action_id": "search",
            "arguments": {"query": "anime"},
        },
        model_call_id="model-1",
        invocation_id="inv-1",
    )


def _store() -> DebugCaptureStore:
    return DebugCaptureStore(policy=DebugCapturePolicy(enabled=True))


def _capture(port: SafeDebugCapturePort, fact) -> None:
    asyncio.run(port.capture(fact))


def test_spilled_capture_survives_store_restart(tmp_path) -> None:
    spill = DebugCaptureSpill(tmp_path / "captures")
    _capture(SpillingDebugCapturePort(_store(), spill), _fact())

    restarted = _store()
    assert restore_spilled_captures(restarted, spill) == 1

    descriptors = {item.slot_id: item for item in restarted.descriptors_for(_RUN_ID)}
    assert descriptors[_CAPTURE_ID].capture_state == "available"
    fact = restarted.read(
        tenant_id="tenant-1",
        principal_id="owner-1",
        run_id=_RUN_ID,
        capture_id=_CAPTURE_ID,
    )
    assert fact.payload["capability_id"] == "media.search"
    assert fact.model_call_id == "model-1"


def test_spill_load_skips_expired_records(tmp_path) -> None:
    spill = DebugCaptureSpill(tmp_path / "captures")
    spill.save(_fact(), expires_at=_now() - timedelta(seconds=1))

    assert spill.load() == []


def test_spill_load_ignores_malformed_lines(tmp_path) -> None:
    spill = DebugCaptureSpill(tmp_path / "captures")
    fact = _fact()
    spill.save(fact, expires_at=_now() + timedelta(hours=1))
    path = next((tmp_path / "captures").glob("*.jsonl"))
    with path.open("a", encoding="utf-8") as handle:
        handle.write("not-json\n")

    restored = spill.load()

    assert [item.capture_id for item in restored] == [fact.capture_id]


def test_spill_enforces_byte_budget_by_dropping_oldest_files(tmp_path) -> None:
    directory = tmp_path / "captures"
    spill = DebugCaptureSpill(directory, max_total_bytes=1)
    expires_at = _now() + timedelta(hours=1)
    spill.save(_fact(capture_id="cap-a", run_id="run-a"), expires_at=expires_at)
    spill.save(_fact(capture_id="cap-b", run_id="run-b"), expires_at=expires_at)

    assert len(list(directory.glob("*.jsonl"))) == 1


def test_build_debug_capture_disabled_returns_none(tmp_path) -> None:
    from otakuneko_backend.browser_agent import _build_debug_capture

    assert _build_debug_capture(debug_capture_enabled=False, data_dir=None) == (None, None)
    assert _build_debug_capture(debug_capture_enabled=False, data_dir=tmp_path) == (None, None)


def test_build_debug_capture_in_memory_without_data_dir_redacts_and_reads() -> None:
    from otakuneko_backend.browser_agent import _build_debug_capture

    store, port = _build_debug_capture(debug_capture_enabled=True, data_dir=None)

    assert store is not None
    assert isinstance(port, SafeDebugCapturePort)
    assert not isinstance(port, SpillingDebugCapturePort)

    _capture(
        port,
        _fact(
            payload={
                "capability_id": "media.search",
                "action_id": "search",
                "arguments": {"query": "frieren", "api_key": "sk-secret-value-123456"},
            }
        ),
    )

    fact = store.read(
        tenant_id="tenant-1",
        principal_id="owner-1",
        run_id=_RUN_ID,
        capture_id=_CAPTURE_ID,
    )
    assert fact.payload["arguments"]["query"] == "frieren"
    assert fact.payload["arguments"]["api_key"] == "[redacted]"


def test_build_debug_capture_with_data_dir_uses_spill(tmp_path) -> None:
    from otakuneko_backend.browser_agent import _build_debug_capture
    from otakuneko_backend.debug_capture_spill import SPILL_DIR_NAME

    store, port = _build_debug_capture(debug_capture_enabled=True, data_dir=tmp_path)

    assert store is not None
    assert isinstance(port, SpillingDebugCapturePort)
    _capture(port, _fact())
    assert len(list((tmp_path / SPILL_DIR_NAME).glob("*.jsonl"))) == 1
