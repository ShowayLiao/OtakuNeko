"""P1.2 后端模型调用事实链端到端测试。

覆盖：
- 真实 Runtime + SQLite Journal：model.completed 可由 model_call_id 追到
  ContextSnapshot，usage 与内部 request_evidence 落在 Journal。
- 公开投影（``public_event``）只保留 P1.3 白名单字段，剥离 request_evidence、
  snapshot 引用/哈希、context budget、source versions、provider 原始 usage、
  cost 与 reasoning 计数；canary 断言密钥/原始 prompt 不外泄。
- 失败/取消路径不会被记成成功：model.failed 带安全 usage 语义，且取消不产生
  model.completed。
- 恢复重试通过 attempt 与 retried_from_model_call_id 指回原调用。
- 审批 review 的 usage 只在内部 Journal，公开投影剥离；Assist 结果暴露由
  invocation id 派生的 model_call_id。

全部离线 Fake，不访问网络。
"""

from __future__ import annotations

import asyncio
import json
from dataclasses import replace
from types import SimpleNamespace
from typing import Any

import pytest
from tests.harness.batch02_support import make_run_request, make_runtime
from tests.harness.support import make_budget, make_context

from harness_adapters.fakes.models import (
    ScriptedModel,
    ScriptedTurn,
    fake_model_capabilities,
)
from harness_adapters.model.errors import ProviderError
from harness_adapters.state.sqlite import SQLiteRunJournal
from harness_application.assist import (
    AssistInvocationRecord,
    assist_model_call_id,
    invocation_outcome,
)
from harness_core.contracts.events import EventEnvelope, EventType, public_event
from harness_core.contracts.execution import RunStatus
from harness_core.contracts.models import (
    DecisionKind,
    Disposition,
    FinalAnswer,
    FinishReason,
    ModelDecision,
    ModelRequest,
    ModelRequestEvidence,
    ModelResponse,
    ModelUsage,
)
from harness_core.events.projector import EventProjector
from harness_core.observability.metrics import project_model_call_metrics
from harness_core.runtime.recovery import RecoveryPolicy

CANARY_PROMPT = "CANARY-P12-PROMPT-7c1f"
CANARY_SECRET = "CANARY-P12-SECRET-a94d"
CANARY_REASONING = "CANARY-P12-REASONING-2b8e"

_SHA_A = "a" * 64
_SHA_B = "b" * 64

#: Adapter 在真实传输边界产生的内部请求证据（公开投影必须整体剥离）。
_REVIEW_EVIDENCE = ModelRequestEvidence(
    request_hash=_SHA_A,
    messages_hash=_SHA_B,
    provider_id="p12-fake",
    model_id="p12-scripted",
    streaming=False,
    output_token_limit=256,
    prompt_cache_key_scope="run",
    prompt_cache_key_digest="c" * 64,
    response_format="json_object",
    request_parameters={"temperature": 0.2},
)

_USAGE = ModelUsage(
    input_tokens=12,
    output_tokens=7,
    cache_read_tokens=2,
    reasoning_tokens=5,
    cost_usd_micros=111,
    total_tokens=19,
    derived_fields=("total_tokens",),
    provider_usage={"prompt_tokens": 12},
)

_PUBLIC_MODEL_STARTED = {"model_call_id", "call_kind", "attempt"}
_PUBLIC_MODEL_COMPLETED = {
    "model_call_id",
    "call_kind",
    "attempt",
    "decision",
    "finish_reason",
    "latency_ms",
    "first_token_latency_ms",
    "usage_source",
    "usage_complete",
    "usage",
}
_PUBLIC_MODEL_FAILED = {
    "model_call_id",
    "call_kind",
    "attempt",
    "error_code",
    "usage_source",
    "usage_complete",
    "usage",
}
_PUBLIC_USAGE = {
    "input_tokens",
    "output_tokens",
    "total_tokens",
    "cache_read_tokens",
    "cache_write_tokens",
    "cache_miss_tokens",
}


def _final_turn(*, usage: ModelUsage | None = _USAGE, latency_ms: int | None = 9) -> ScriptedTurn:
    return ScriptedTurn(
        decision=ModelDecision(
            kind=DecisionKind.FINAL,
            final=FinalAnswer(disposition=Disposition.ANSWERED, content="离线最终答复"),
        ),
        finish_reason=FinishReason.STOP,
        usage=usage,
        latency_ms=latency_ms,
    )


def _non_streaming_capabilities():  # noqa: ANN202 - test helper
    return replace(fake_model_capabilities(), supports_stream=False)


def _scripted_model(*turns: ScriptedTurn) -> ScriptedModel:
    return ScriptedModel(
        provider_id="p12-fake",
        model_id="p12-scripted",
        turns=turns or (_final_turn(),),
        capabilities=_non_streaming_capabilities(),
        per_run=True,
    )


class _EvidenceModel:
    """在 ScriptedModel 之上模拟 Adapter：成功响应携带 request_evidence。"""

    def __init__(self, inner: ScriptedModel) -> None:
        self._inner = inner

    @property
    def provider_id(self) -> str:
        return self._inner.provider_id

    @property
    def capabilities(self):  # noqa: ANN201 - test helper
        return self._inner.capabilities

    async def infer(self, request: ModelRequest) -> ModelResponse:
        response = await self._inner.infer(request)
        return replace(response, request_evidence=_REVIEW_EVIDENCE)


class _FailingEvidenceModel:
    """模拟 Adapter 失败：ProviderError 携带 request_evidence。"""

    provider_id = "p12-fake"

    @property
    def capabilities(self):  # noqa: ANN201 - test helper
        return _non_streaming_capabilities()

    async def infer(self, request: ModelRequest) -> ModelResponse:
        raise ProviderError().with_request_evidence(_REVIEW_EVIDENCE)


class _BlockingModel:
    provider_id = "p12-fake"

    def __init__(self) -> None:
        self.started = asyncio.Event()

    @property
    def capabilities(self):  # noqa: ANN201 - test helper
        return _non_streaming_capabilities()

    async def infer(self, request: ModelRequest) -> ModelResponse:
        self.started.set()
        await asyncio.Future()
        raise AssertionError("unreachable")


class _ProcessStop(BaseException):
    """模拟进程级崩溃：跳过 Runtime 的常规清理（不产生 model.failed）。"""


class _CrashBeforeResponseModel:
    provider_id = "p12-crash"

    def __init__(self) -> None:
        self.requests: list[ModelRequest] = []

    @property
    def capabilities(self):  # noqa: ANN201 - test helper
        return _non_streaming_capabilities()

    async def infer(self, request: ModelRequest) -> ModelResponse:
        self.requests.append(request)
        raise _ProcessStop("crash during model call")


def _jsonable(value: Any) -> Any:
    """把 payload 归一化为 JSON 往返后的形状（tuple→list、frozen mapping→dict）。"""

    return json.loads(json.dumps(value, ensure_ascii=False, default=lambda item: dict(item)))


def _type(event: EventEnvelope) -> str:
    value: Any = event.event_type
    return value.value if isinstance(value, EventType) else str(value)


def _of(events: tuple[EventEnvelope, ...], event_type: EventType) -> list[EventEnvelope]:
    return [event for event in events if _type(event) == event_type.value]


def _route(events: tuple[EventEnvelope, ...], event_type: EventType) -> dict[str, Any]:
    route: dict[str, Any] = {}
    for event in _of(events, event_type):
        model_call_id = event.payload.get("model_call_id")
        assert isinstance(model_call_id, str)
        assert model_call_id not in route, "duplicate model event for one call"
        route[model_call_id] = event
    return route


def _assert_public_safe(envelope: EventEnvelope) -> dict[str, Any]:
    """public_event 白名单投影：只留安全字段，且序列化后不含 canary。"""

    projected = public_event(envelope)
    payload = dict(projected.payload)

    event_type = _type(projected)
    if event_type == EventType.MODEL_STARTED.value:
        assert set(payload) <= _PUBLIC_MODEL_STARTED
    elif event_type == EventType.MODEL_COMPLETED.value:
        assert set(payload) <= _PUBLIC_MODEL_COMPLETED
        assert set(payload["usage"]) <= _PUBLIC_USAGE
        assert "cost_usd_micros" not in payload["usage"]
        assert "reasoning_tokens" not in payload["usage"]
        assert "provider_usage" not in payload["usage"]
    elif event_type == EventType.MODEL_FAILED.value:
        assert set(payload) <= _PUBLIC_MODEL_FAILED
        if "usage" in payload:
            assert set(payload["usage"]) <= _PUBLIC_USAGE
    else:  # pragma: no cover - defensive
        raise AssertionError(f"unexpected event type {event_type}")

    for forbidden in (
        "request_evidence",
        "context_snapshot_ref",
        "context_snapshot_hash",
        "context_budget",
        "context_source_versions",
        "provider_id",
        "model_id",
        "retried_from_model_call_id",
        "limit",
        "frames",
        "content_bytes",
    ):
        assert forbidden not in payload

    encoded = json.dumps(projected.to_dict(), ensure_ascii=False)
    for canary in (CANARY_PROMPT, CANARY_SECRET, CANARY_REASONING, _SHA_A, _SHA_B):
        assert canary not in encoded
    return payload


def test_success_model_call_is_journaled_and_publicly_projected(tmp_path) -> None:
    async def scenario() -> None:
        path = tmp_path / "p12-success.sqlite3"
        context = make_context(run_id="run-p12-success")
        request = make_run_request(
            client_request_id="p12-success-1",
            text=f"{CANARY_PROMPT} 帮我找一个科幻动画 {CANARY_SECRET}",
        )
        model = _EvidenceModel(_scripted_model())
        with SQLiteRunJournal(path) as journal:
            harness = make_runtime(
                model=model,
                journal=journal,
                budget=make_budget(max_model_calls=2),
            )
            outcome = await harness.runtime.run(request, context)
            events = tuple(await journal.list_events(context.run_id))
            stored_state = await journal.load_run(context.run_id)
            assert stored_state is not None
            assert stored_state.status is RunStatus.SUCCEEDED

        assert outcome.state.status is RunStatus.SUCCEEDED
        assert len(outcome.model_requests) == 1
        assert len(outcome.snapshots) == 1
        model_request = outcome.model_requests[0]
        snapshot = outcome.snapshots[0]
        model_call_id = model_request.model_call_id
        assert snapshot.model_call_id == model_call_id
        snapshot_ref = snapshot.snapshot_id

        started = _route(events, EventType.MODEL_STARTED)[model_call_id]
        completed = _route(events, EventType.MODEL_COMPLETED)[model_call_id]

        # 主对话调用：身份、attempt、snapshot 引用都在内部 payload。
        assert started.payload["call_kind"] == "conversation"
        assert started.payload["attempt"] == 1
        assert started.payload["context_snapshot_ref"] == snapshot_ref
        assert "retried_from_model_call_id" not in started.payload

        # usage 内部保留完整 7 键形状 + 派生 total + provider 原始字段。
        usage = completed.payload["usage"]
        assert usage["input_tokens"] == 12
        assert usage["output_tokens"] == 7
        assert usage["total_tokens"] == 19
        assert tuple(usage["derived_fields"]) == ("total_tokens",)
        assert usage["reasoning_tokens"] == 5
        assert usage["cost_usd_micros"] == 111
        assert usage["provider_usage"] == {"prompt_tokens": 12}
        assert completed.payload["usage_source"] == "provider"
        assert completed.payload["usage_complete"] is True
        assert completed.payload["attempt"] == 1
        assert completed.payload["latency_ms"] == 9

        # request_evidence 只落 Journal，属于 Runtime 注入的内部证据。
        evidence = completed.payload["request_evidence"]
        assert evidence["request_hash"] == _SHA_A
        assert evidence["messages_hash"] == _SHA_B
        assert evidence["request_parameters"] == {"temperature": 0.2}

        # Journal 里的 model.* 事件不含原始 prompt / 密钥 / reasoning 文本。
        internal_model_events = [event for event in events if _type(event).startswith("model.")]
        internal_json = json.dumps(
            [event.to_dict() for event in internal_model_events], ensure_ascii=False
        )
        for canary in (CANARY_PROMPT, CANARY_SECRET, CANARY_REASONING):
            assert canary not in internal_json

        # 公开投影：白名单 + canary 不外泄。
        public_started = _assert_public_safe(started)
        public_completed = _assert_public_safe(completed)
        assert public_started["attempt"] == 1
        assert public_completed["usage"] == {
            "input_tokens": 12,
            "output_tokens": 7,
            "total_tokens": 19,
            "cache_read_tokens": 2,
        }
        assert public_completed["usage_source"] == "provider"
        assert public_completed["decision"] == "final"

        # 关闭后重新打开 Journal：模型事实链仍可回读。
        with SQLiteRunJournal(path) as reopened:
            replayed = tuple(await reopened.list_events(context.run_id))
            replayed_state = await reopened.load_run(context.run_id)
        assert replayed_state is not None and replayed_state.status is RunStatus.SUCCEEDED
        replayed_completed = _route(replayed, EventType.MODEL_COMPLETED)[model_call_id]
        assert _jsonable(replayed_completed.payload["usage"]) == _jsonable(usage)
        assert _jsonable(replayed_completed.payload["request_evidence"]) == _jsonable(evidence)

    asyncio.run(scenario())


def test_failed_model_call_records_safe_fields_and_projects_safely(tmp_path) -> None:
    async def scenario() -> None:
        path = tmp_path / "p12-failure.sqlite3"
        context = make_context(run_id="run-p12-failure")
        request = make_run_request(
            client_request_id="p12-failure-1",
            text=f"{CANARY_PROMPT} 触发一次 provider 失败",
        )
        with SQLiteRunJournal(path) as journal:
            harness = make_runtime(
                model=_FailingEvidenceModel(),
                journal=journal,
                budget=make_budget(max_model_calls=2),
            )
            outcome = await harness.runtime.run(request, context)
            events = tuple(await journal.list_events(context.run_id))

        assert outcome.state.status is RunStatus.FAILED
        assert outcome.state.terminal_error == "model_error"
        started = _of(events, EventType.MODEL_STARTED)
        completed = _of(events, EventType.MODEL_COMPLETED)
        failed = _of(events, EventType.MODEL_FAILED)
        assert len(started) == 1 and not completed
        assert len(failed) == 1

        failed_event = failed[0]
        payload = failed_event.payload
        assert payload["model_call_id"] == started[0].payload["model_call_id"]
        assert payload["call_kind"] == "conversation"
        assert payload["attempt"] == 1
        assert payload["error_code"] == "model_error"
        assert payload["usage_source"] == "unknown"
        assert payload["usage_complete"] is False
        assert "usage" not in payload
        assert payload["context_snapshot_ref"]
        assert payload["request_evidence"]["request_hash"] == _SHA_A

        public_payload = _assert_public_safe(failed_event)
        assert public_payload["error_code"] == "model_error"
        # 失败时未获得任何可公布 usage，公开投影不得凭空生成。
        assert "usage" not in public_payload

    asyncio.run(scenario())


def test_cancelled_model_call_is_not_journaled_as_success(tmp_path) -> None:
    async def scenario() -> None:
        path = tmp_path / "p12-cancel.sqlite3"
        context = make_context(run_id="run-p12-cancel")
        request = make_run_request(
            client_request_id="p12-cancel-1",
            text=f"{CANARY_PROMPT} 被取消的模型调用",
        )
        model = _BlockingModel()
        with SQLiteRunJournal(path) as journal:
            harness = make_runtime(
                model=model,
                journal=journal,
                budget=make_budget(max_model_calls=2),
            )
            running = asyncio.create_task(harness.runtime.run(request, context))
            await asyncio.wait_for(model.started.wait(), timeout=1)
            await harness.runtime.cancel(context.run_id)
            outcome = await asyncio.wait_for(running, timeout=1)
            events = tuple(await journal.list_events(context.run_id))

        assert outcome.state.status is RunStatus.CANCELLED
        assert not _of(events, EventType.MODEL_COMPLETED)
        failed = _of(events, EventType.MODEL_FAILED)
        assert len(failed) == 1
        assert failed[0].payload["error_code"] == "cancelled"
        assert failed[0].payload["context_snapshot_ref"]
        public_payload = _assert_public_safe(failed[0])
        assert "usage" not in public_payload

        with SQLiteRunJournal(path) as reopened:
            replayed_state = await reopened.load_run(context.run_id)
        assert replayed_state is not None and replayed_state.status is RunStatus.CANCELLED

    asyncio.run(scenario())


def test_retry_records_attempt_and_original_model_call_reference(tmp_path) -> None:
    async def scenario() -> None:
        path = tmp_path / "p12-retry.sqlite3"
        context = make_context(run_id="run-p12-retry")
        request = make_run_request(
            client_request_id="p12-retry-1",
            text=f"{CANARY_PROMPT} 恢复后重试",
        )
        crash_model = _CrashBeforeResponseModel()
        with SQLiteRunJournal(path) as journal:
            crashed = make_runtime(
                model=crash_model,
                journal=journal,
                budget=make_budget(max_model_calls=4, max_steps=8),
            )
            with pytest.raises(_ProcessStop):
                await crashed.runtime.run(request, context)
            first_events = tuple(await journal.list_events(context.run_id))

        first_started = _of(first_events, EventType.MODEL_STARTED)
        assert len(first_started) == 1
        first_call_id = first_started[0].payload["model_call_id"]
        assert first_started[0].payload["attempt"] == 1

        with SQLiteRunJournal(path) as journal:
            resumed = make_runtime(
                model=_scripted_model(),
                journal=journal,
                budget=make_budget(max_model_calls=4, max_steps=8),
            )
            outcome = await resumed.runtime.resume(
                request,
                context,
                policy=RecoveryPolicy(retry_unknown_model_call=True),
            )
            events = tuple(await journal.list_events(context.run_id))

        assert outcome.state.status is RunStatus.SUCCEEDED
        unknown = _of(events, EventType.MODEL_FAILED)
        assert len(unknown) == 1
        assert unknown[0].payload["error_code"] == "model_outcome_unknown"
        assert unknown[0].payload["context_snapshot_ref"]

        started = _of(events, EventType.MODEL_STARTED)
        assert len(started) == 2
        retried = started[1].payload
        assert retried["attempt"] == 2
        assert retried["retried_from_model_call_id"] == first_call_id
        assert retried["model_call_id"] != first_call_id
        # 公开投影保留 attempt，但剥离内部调用引用。
        public_retried = _assert_public_safe(started[1])
        assert public_retried["attempt"] == 2
        assert "retried_from_model_call_id" not in public_retried

    asyncio.run(scenario())


def test_approval_review_usage_stays_internal_and_assist_linking() -> None:
    projector = EventProjector()
    resolved = projector.approval_review_resolved(
        event_id="review-resolved-1",
        run_id="run-p12-review",
        sequence=7,
        occurred_at="2026-12-05T00:00:00Z",
        review_id="review-1",
        invocation_id="invocation-1",
        reviewer_id="p12-fake:approval-review",
        reviewer_version="approval-review-v1",
        elapsed_ms=12,
        evidence=None,
        review_record=None,
        model_call_id="review-model-call-1",
        usage={"input_tokens": 3, "output_tokens": 1, "cost_usd_micros": 9},
        review_context_snapshot_ref="snapshot-review-1",
    )
    assert resolved.payload["usage"]["input_tokens"] == 3
    assert resolved.payload["review_context_snapshot_ref"] == "snapshot-review-1"

    projected = public_event(resolved)
    assert projected.payload["review_id"] == "review-1"
    assert "usage" not in projected.payload
    assert "review_context_snapshot_ref" not in projected.payload
    assert "evidence" not in projected.payload
    assert "review_record" not in projected.payload

    # Assist 没有 Run：outcome 用 invocation id 派生 model_call_id 供事实链使用。
    record = AssistInvocationRecord(
        invocation_id="assist-invocation-9",
        scope_key="scope-9",
        purpose_id="media.related",
        purpose_version="1.0",
        request_digest="sha256:" + "d" * 64,
        model_name="p12-scripted",
        model_endpoint="offline",
        status="succeeded",
        output={"text": "ok"},
        usage={"input_tokens": 4},
        latency_ms=5,
        created_at="2026-12-05T00:00:00Z",
        updated_at="2026-12-05T00:00:01Z",
    )
    outcome = invocation_outcome(record)
    assert outcome.model_call_id == assist_model_call_id(record.invocation_id)
    assert outcome.model_call_id == "assist-call:assist-invocation-9"
    assert outcome.context_snapshot_ref is None


def test_model_telemetry_payload_keys_are_optional_for_old_events() -> None:
    """旧事件（无 call_kind/attempt/request_evidence）仍可投影与回放。"""

    projector = EventProjector()
    legacy_completed = projector.model_completed(
        event_id="legacy-completed",
        run_id="run-legacy",
        sequence=3,
        occurred_at="2026-12-05T00:00:00Z",
        model_call_id="legacy-call",
        decision_kind="final",
        finish_reason="stop",
        usage=_USAGE,
        latency_ms=5,
        step_id="step-1",
    )
    assert "request_evidence" not in legacy_completed.payload
    assert "call_kind" not in legacy_completed.payload
    assert "attempt" not in legacy_completed.payload

    public_payload = _assert_public_safe(legacy_completed)
    assert public_payload["model_call_id"] == "legacy-call"

    replayed = EventEnvelope.from_dict(legacy_completed.to_dict())
    assert replayed.payload == legacy_completed.payload
    replayed_public = public_event(replayed)
    assert set(replayed_public.payload) <= _PUBLIC_MODEL_COMPLETED


def test_metrics_count_failed_and_unknown_model_calls() -> None:
    """失败/未知调用计数可见，且未完整调用不会伪造 token 数值。"""

    def event(kind: EventType, payload: dict[str, Any]) -> SimpleNamespace:
        return SimpleNamespace(
            event_type=kind.value,
            payload=payload,
            occurred_at="2026-12-05T00:00:00Z",
        )

    events = [
        event(EventType.MODEL_STARTED, {"model_call_id": "call-ok"}),
        event(
            EventType.MODEL_COMPLETED,
            {"model_call_id": "call-ok", "usage": _USAGE.to_dict(), "latency_ms": 5},
        ),
        event(EventType.MODEL_STARTED, {"model_call_id": "call-failed"}),
        event(
            EventType.MODEL_FAILED,
            {"model_call_id": "call-failed", "error_code": "cancelled"},
        ),
        event(EventType.MODEL_STARTED, {"model_call_id": "call-unknown"}),
    ]
    metrics = project_model_call_metrics(events)
    assert metrics.model_calls == 3
    assert metrics.model_completed_calls == 1
    assert metrics.model_failed_calls == 1
    assert metrics.model_outcome_unknown_calls == 1
    assert metrics.usage_reported_model_calls == 1
    # 既有完整性判据不变：started 与 completed 数量不齐时 token 聚合保持 None。
    assert metrics.input_tokens is None
    assert metrics.output_tokens is None
    payload = metrics.to_dict()
    assert payload["model_calls"] == 3
    assert payload["model_failed_calls"] == 1
    assert payload["model_outcome_unknown_calls"] == 1
