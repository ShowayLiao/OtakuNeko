"""P8 Debug Payload Capture: redaction, store controls and Host boundaries."""

from __future__ import annotations

import asyncio
import json
from collections.abc import Mapping
from dataclasses import replace
from datetime import UTC, datetime, timedelta

import pytest
from tests.harness.batch02_support import make_run_request
from tests.harness.support import make_context

from harness_adapters.fakes.models import FakeModelA
from harness_core.contracts.debug_capture import (
    DebugCaptureKind,
    DebugCaptureStatus,
    create_debug_capture_fact,
)
from harness_host.composition import HostConfig, build_host
from harness_host.debug_capture import (
    DebugCaptureDenied,
    DebugCapturePolicy,
    DebugCaptureRevoked,
    DebugCaptureStore,
    DebugCaptureUnavailable,
)


def _fact(
    payload: dict[str, object],
    *,
    capture_id: str = "capture-1",
    run_id: str = "run-1",
    tenant_id: str = "tenant-1",
    principal_id: str = "user-1",
    occurred_at: str | None = None,
    max_bytes: int = 64_000,
):
    return create_debug_capture_fact(
        capture_id=capture_id,
        run_id=run_id,
        tenant_id=tenant_id,
        principal_id=principal_id,
        kind=DebugCaptureKind.MODEL_REQUEST,
        occurred_at=occurred_at or "2026-11-29T10:00:00Z",
        payload=payload,
        max_bytes=max_bytes,
    )


def test_capture_contract_redacts_reasoning_and_credentials() -> None:
    fact = _fact(
        {
            "reasoning": "internal chain of thought",
            "authorization": "Bearer abcdefghijklmnop",
            "api_key": "sk-1234567890abcdef",
            "nested": {"token": "plain-token", "text": "visible"},
            "prompt": "sk-abcdefghijklmnop",
        }
    )

    assert fact.status is DebugCaptureStatus.REDACTED
    payload = dict(fact.payload)
    assert payload["reasoning"] == "[redacted]"
    assert payload["authorization"] == "[redacted]"
    assert payload["api_key"] == "[redacted]"
    assert payload["nested"]["token"] == "[redacted]"
    assert payload["nested"]["text"] == "visible"
    assert payload["prompt"] == "[redacted]"
    serialized = str(fact.to_dict())
    assert "chain of thought" not in serialized
    assert "sk-abcdefghijklmnop" not in serialized
    assert "plain-token" not in serialized


def test_capture_contract_truncates_oversized_payload() -> None:
    fact = _fact({"blob": "x" * 4_000}, max_bytes=128)

    assert fact.status is DebugCaptureStatus.TRUNCATED
    payload = dict(fact.payload)
    assert payload["truncated"] is True
    assert "blob" in payload["keys"]


def test_capture_contract_keeps_structural_prefix_when_oversized() -> None:
    fact = _fact(
        {
            "messages": [
                {"role": "system", "content": "policy " * 2_000},
                {"role": "user", "content": "how are you"},
                {"role": "assistant", "content": "fine"},
            ],
            "tool_names": [f"tool_{index}" for index in range(300)],
            "authorization": "Bearer abcdefghijklmnop",
        },
        max_bytes=8_000,
    )

    assert fact.status is DebugCaptureStatus.TRUNCATED
    payload = dict(fact.payload)
    assert payload["_capture_truncated"] is True
    # Redaction still runs before trimming.
    assert payload["authorization"] == "[redacted]"
    encoded = json.dumps(fact.to_dict()["payload"], ensure_ascii=False, separators=(",", ":"))
    assert len(encoded.encode("utf-8")) <= 8_000
    messages = payload["messages"]
    assert messages
    assert messages[0]["role"] == "system"
    assert messages[0]["content"].endswith("…")
    assert len(messages[0]["content"]) < 8_000
    tool_names = payload["tool_names"]
    assert any(isinstance(item, Mapping) and item.get("_omitted_items") for item in tool_names)


def test_debug_capture_policy_keeps_useful_per_run_window() -> None:
    policy = DebugCapturePolicy()
    store = DebugCaptureStore()

    # The local Inspector must be able to show every capture of a long Run, so
    # the per-Run count window no longer discards older tool/model payloads.
    assert policy.per_run_capacity >= 10_000
    assert store.policy.per_run_capacity == policy.per_run_capacity
    snapshot = store.to_dict()
    assert snapshot["ttl_seconds"] >= 24 * 3600
    assert snapshot["max_total_bytes"] >= 256 * 1024 * 1024


def test_capture_store_keeps_every_capture_of_a_long_run() -> None:
    async def scenario() -> None:
        store = DebugCaptureStore()
        for index in range(300):
            await store.capture(_fact({"index": index}, capture_id=f"capture-{index}"))
        assert store.size == 300
        assert store.per_run_dropped == 0
        assert len(store.descriptors_for("run-1")) == 300

    asyncio.run(scenario())


def test_capture_store_evicts_oldest_only_when_byte_budget_is_exhausted() -> None:
    async def scenario() -> None:
        store = DebugCaptureStore(max_total_bytes=250, capacity=10, max_payload_bytes=10_000)
        for capture_id in ("a", "b", "c"):
            await store.capture(_fact({"text": capture_id * 90}, capture_id=capture_id))
        assert store.size == 2
        assert store.dropped == 1
        assert store.to_dict()["total_bytes"] <= 250

    asyncio.run(scenario())


def test_capture_store_enforces_owner_revocation_and_expiry() -> None:
    async def scenario() -> None:
        store = DebugCaptureStore(ttl=timedelta(minutes=15))
        fact = _fact(
            {"text": "hello"},
            occurred_at=datetime.now(UTC).isoformat().replace("+00:00", "Z"),
        )
        await store.capture(fact)

        stored = store.read(
            tenant_id="tenant-1",
            principal_id="user-1",
            run_id="run-1",
            capture_id="capture-1",
        )
        assert stored.capture_id == "capture-1"
        with pytest.raises(DebugCaptureDenied):
            store.read(
                tenant_id="tenant-2",
                principal_id="user-1",
                run_id="run-1",
                capture_id="capture-1",
            )
        with pytest.raises(DebugCaptureDenied):
            store.read(
                tenant_id="tenant-1",
                principal_id="user-2",
                run_id="run-1",
                capture_id="capture-1",
            )

        store.revoke("run-1")
        with pytest.raises(DebugCaptureRevoked):
            store.read(
                tenant_id="tenant-1",
                principal_id="user-1",
                run_id="run-1",
                capture_id="capture-1",
            )

        expired = _fact(
            {"text": "old"},
            capture_id="capture-2",
            run_id="run-2",
            occurred_at="2020-01-01T00:00:00Z",
        )
        await store.capture(expired)
        with pytest.raises(DebugCaptureUnavailable):
            store.read(
                tenant_id="tenant-1",
                principal_id="user-1",
                run_id="run-2",
                capture_id="capture-2",
            )

    asyncio.run(scenario())


def test_capture_store_bounds_capacity() -> None:
    async def scenario() -> None:
        store = DebugCaptureStore(capacity=1)
        await store.capture(_fact({"text": "one"}, capture_id="a"))
        await store.capture(_fact({"text": "two"}, capture_id="b"))
        assert store.size == 1
        assert store.dropped == 1

    asyncio.run(scenario())


def test_host_captures_boundaries_only_when_enabled(tmp_path) -> None:
    async def scenario() -> None:
        store = DebugCaptureStore()
        host = build_host(
            HostConfig(data_dir=tmp_path / "host", control_token="c" * 40),
            model=FakeModelA(),
            debug_capture=store,
        )
        context = make_context(run_id="run-capture-1", tenant_id="tenant-1", principal_id="user-1")
        request = replace(
            make_run_request(session_id=context.session_id),
            run_options={"debug_capture": True},
        )

        outcome = await host.runtime.run(request, context)

        assert outcome.state.status.value == "succeeded"
        facts = store.entries_for("run-capture-1")
        assert facts
        kinds = {fact.kind for fact in facts}
        assert DebugCaptureKind.MODEL_REQUEST in kinds
        assert DebugCaptureKind.MODEL_RESPONSE in kinds
        request_fact = next(fact for fact in facts if fact.kind is DebugCaptureKind.MODEL_REQUEST)
        assert request_fact.model_call_id is not None
        assert request_fact.tenant_id == "tenant-1"
        assert request_fact.principal_id == "user-1"

    asyncio.run(scenario())


def test_capture_is_off_by_default(tmp_path) -> None:
    async def scenario() -> None:
        store = DebugCaptureStore()
        host = build_host(
            HostConfig(data_dir=tmp_path / "host-off", control_token="d" * 40),
            model=FakeModelA(),
            debug_capture=store,
        )
        context = make_context(run_id="run-capture-off")

        outcome = await host.runtime.run(make_run_request(session_id=context.session_id), context)

        assert outcome.state.status.value == "succeeded"
        assert store.entries_for("run-capture-off") == ()

    asyncio.run(scenario())


def test_capture_store_failure_never_fails_the_run(tmp_path) -> None:
    class BrokenCapture:
        async def capture(self, fact) -> None:
            raise RuntimeError("capture backend is down")

    async def scenario() -> None:
        host = build_host(
            HostConfig(data_dir=tmp_path / "host-broken", control_token="e" * 40),
            model=FakeModelA(),
            debug_capture=BrokenCapture(),
        )
        context = make_context(run_id="run-capture-broken")
        request = replace(
            make_run_request(session_id=context.session_id),
            run_options={"debug_capture": True},
        )

        outcome = await host.runtime.run(request, context)

        assert outcome.state.status.value == "succeeded"

    asyncio.run(scenario())
