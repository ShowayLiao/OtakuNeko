from __future__ import annotations

import asyncio
from types import SimpleNamespace
from typing import Any

from harness_application.assist import AssistMediaDetailGuard
from harness_core.contracts.tools import (
    ToolErrorCategory,
    ToolInvocation,
    ToolResult,
    ToolStatus,
)

_MEDIA_DETAIL_CAPABILITY_ID = "otakuneko.media_get_detail"


def _invocation(
    *,
    run_id: str = "run-chat-1",
    media_id: str = "media-1",
    tenant_id: str = "tenant-1",
) -> ToolInvocation:
    return ToolInvocation(
        invocation_id="invocation-1",
        run_id=run_id,
        step_id="step-1",
        model_call_id="model-call-1",
        capability_id=_MEDIA_DETAIL_CAPABILITY_ID,
        capability_version="1.0.0",
        action_id="read",
        arguments={"media_id": media_id},
        trusted_principal_id="owner-1",
        trusted_tenant_id=tenant_id,
        trusted_scopes=frozenset({"catalog.read"}),
        idempotency_key="idem-1",
        trusted_authorization_subject_ref="owner-1",
    )


class _RecordingPort:
    def __init__(self) -> None:
        self.invocations: list[ToolInvocation] = []

    async def invoke(self, invocation: Any, context: Any) -> ToolResult:
        self.invocations.append(invocation)
        return ToolResult(
            invocation_id=invocation.invocation_id,
            status=ToolStatus.SUCCEEDED,
            output={"media_id": invocation.arguments.get("media_id")},
        )


class _StubTaskStore:
    def __init__(self, task: Any | None) -> None:
        self._task = task
        self.calls: list[str] = []

    async def task_for_run(self, run_id: str) -> Any | None:
        self.calls.append(run_id)
        return self._task


def _guard(port: _RecordingPort, task: Any | None) -> AssistMediaDetailGuard:
    return AssistMediaDetailGuard(
        port,
        _StubTaskStore(task),
        capability_ids=frozenset({_MEDIA_DETAIL_CAPABILITY_ID}),
    )


def test_chat_run_without_an_assist_task_passes_media_detail_through() -> None:
    port = _RecordingPort()
    guard = _guard(port, None)

    result = asyncio.run(guard.invoke(_invocation(), object()))

    assert result.status is ToolStatus.SUCCEEDED
    assert len(port.invocations) == 1


def test_assist_task_run_with_the_frozen_media_id_passes_through() -> None:
    port = _RecordingPort()
    guard = _guard(port, SimpleNamespace(tenant_id="tenant-1", media_id="media-1"))

    result = asyncio.run(guard.invoke(_invocation(run_id="run-task-1"), object()))

    assert result.status is ToolStatus.SUCCEEDED
    assert len(port.invocations) == 1


def test_assist_task_run_with_a_swapped_media_id_is_rejected() -> None:
    port = _RecordingPort()
    guard = _guard(port, SimpleNamespace(tenant_id="tenant-1", media_id="media-2"))

    result = asyncio.run(guard.invoke(_invocation(run_id="run-task-1"), object()))

    assert result.status is ToolStatus.REJECTED
    assert result.error_category is ToolErrorCategory.AUTHORIZATION
    assert result.error_code == "media_scope_mismatch"
    assert port.invocations == []


def test_assist_task_run_from_another_tenant_is_rejected() -> None:
    port = _RecordingPort()
    guard = _guard(port, SimpleNamespace(tenant_id="tenant-2", media_id="media-1"))

    result = asyncio.run(guard.invoke(_invocation(run_id="run-task-1"), object()))

    assert result.status is ToolStatus.REJECTED
    assert result.error_code == "media_scope_mismatch"
    assert port.invocations == []


def test_other_capabilities_bypass_the_media_guard() -> None:
    port = _RecordingPort()
    guard = _guard(port, SimpleNamespace(tenant_id="tenant-2", media_id="media-2"))
    invocation = ToolInvocation(
        invocation_id="invocation-2",
        run_id="run-task-1",
        step_id="step-1",
        model_call_id="model-call-1",
        capability_id="otakuneko.media_search",
        capability_version="1.0.0",
        action_id="read",
        arguments={"query": "aria"},
        trusted_principal_id="owner-1",
        trusted_tenant_id="tenant-1",
        trusted_scopes=frozenset({"catalog.read"}),
        idempotency_key="idem-2",
    )

    result = asyncio.run(guard.invoke(invocation, object()))

    assert result.status is ToolStatus.SUCCEEDED
    assert len(port.invocations) == 1
