"""Opt-in live acceptance against a real DeepSeek Chat Completions endpoint.

The suite is skipped unless ``HARNESS_LIVE_MODEL_TESTS=1`` so ordinary offline
test runs never spend API tokens and never read credentials.  It loads
``backend/.env`` (gitignored) only in the opted-in path and exercises the full
Harness loop: thinking -> tool call -> tool result -> continued thinking ->
final answer, followed by a cross-run history replay of the private
continuation.
"""

from __future__ import annotations

import asyncio
import os
import socket
from dataclasses import replace
from pathlib import Path

import pytest
from tests.harness.batch02_support import make_run_request, make_runtime
from tests.harness.support import make_context

from harness_core.contracts.context import (
    ContextMessage,
    MessageRole,
    SourceKind,
    SourceRef,
    TrustLabel,
)
from harness_core.contracts.execution import RunStatus
from harness_core.contracts.reasoning import ReasoningConfig, ReasoningMode
from harness_host.env_file import load_env_file
from harness_host.model_injection import build_external_model, load_external_model_settings

LIVE = os.environ.get("HARNESS_LIVE_MODEL_TESTS") == "1"
BACKEND_ROOT = Path(__file__).resolve().parents[3]
_REAL_CONNECT = socket.socket.connect
_REAL_CONNECT_EX = socket.socket.connect_ex

pytestmark = pytest.mark.skipif(
    not LIVE,
    reason="set HARNESS_LIVE_MODEL_TESTS=1 to call the real DeepSeek API",
)


@pytest.fixture(autouse=True)
def _live_network_and_env(monkeypatch: pytest.MonkeyPatch) -> None:
    if not LIVE:
        return
    load_env_file(BACKEND_ROOT / ".env")
    # The session-wide fixture blocks every outbound socket; restore it for
    # this explicitly opted-in module only.
    monkeypatch.setattr(socket.socket, "connect", _REAL_CONNECT)
    monkeypatch.setattr(socket.socket, "connect_ex", _REAL_CONNECT_EX)


def _history_message(
    role: MessageRole,
    content: str,
    *,
    ref: str,
    continuation_ref: str | None = None,
) -> ContextMessage:
    return ContextMessage(
        role=role,
        content=content,
        trust=TrustLabel.UNTRUSTED_DATA,
        source=SourceRef(kind=SourceKind.SESSION_HISTORY, ref_id=ref),
        continuation_ref=continuation_ref,
    )


def test_deepseek_thinking_tool_loop_and_cross_run_replay() -> None:
    settings = load_external_model_settings()
    gateway = build_external_model(settings)

    async def scenario() -> None:
        try:
            harness = make_runtime(
                model=gateway,
                instruction=(
                    "You are a test assistant. You must call the only available "
                    "tool before answering and never answer from memory."
                ),
                reasoning=settings.reasoning,
            )
            context = make_context(run_id="live-thinking-run-1")
            outcome = await harness.runtime.run(
                make_run_request(
                    text="请调用工具搜索关键词“科幻”，然后用一句话告诉我第一部结果。",
                    client_request_id="live-request-1",
                ),
                context,
            )
            assert outcome.state.status is RunStatus.SUCCEEDED, outcome.state.terminal_error
            assert harness.tool.invocations, "the live model did not call the tool"
            assert outcome.final_answer is not None
            assert outcome.final_answer.content.strip()

            latest = await harness.journal.load_latest_provider_continuation(context.run_id)
            assert latest is not None
            payload = latest.continuation.payload
            assert isinstance(payload.get("content"), str)
            assert isinstance(payload.get("reasoning_content"), str)
            assert isinstance(payload.get("tool_calls"), (list, tuple))

            # The second request inside the same run must replay the native
            # assistant tool call plus its tool observation.
            second_request = outcome.model_requests[1]
            assert any(message.assistant_tool_calls for message in second_request.messages)
            assert any(message.role is MessageRole.TOOL for message in second_request.messages)
            assert any(continuation.tool_call_ids for continuation in second_request.continuations)

            # No private chain of thought may leak into durable/public events.
            private_reasoning = str(payload["reasoning_content"])
            for event in outcome.events:
                dumped = repr(event.to_dict())
                assert "reasoning_content" not in dumped
                if private_reasoning:
                    assert private_reasoning[:32] not in dumped

            # Cross-run replay: pass the prior final assistant turn and its
            # continuation back to a fresh run; the API must accept the
            # replayed reasoning_content while tools are advertised.
            history = (
                _history_message(
                    MessageRole.USER,
                    "请调用工具搜索关键词“科幻”，然后用一句话告诉我第一部结果。",
                    ref="entry-live-user",
                ),
                _history_message(
                    MessageRole.ASSISTANT,
                    outcome.final_answer.content,
                    ref="entry-live-assistant",
                    continuation_ref="entry-live-assistant",
                ),
            )
            rebound = replace(
                latest.continuation,
                ref="entry-live-assistant",
                payload_digest=None,
            )
            replay_outcome = await harness.runtime.run(
                make_run_request(
                    text="继续：请再补充一句，说明这是第几次回答。",
                    client_request_id="live-request-2",
                ),
                make_context(run_id="live-thinking-run-2"),
                history=history,
                continuations={"entry-live-assistant": rebound},
            )
            assert replay_outcome.state.status is RunStatus.SUCCEEDED, (
                replay_outcome.state.terminal_error
            )
            assert replay_outcome.final_answer is not None
            assert replay_outcome.model_requests[0].continuations
        finally:
            await gateway.aclose()

    asyncio.run(scenario())


def test_deepseek_thinking_disabled_regression() -> None:
    settings = load_external_model_settings()

    async def scenario() -> None:
        gateway = build_external_model(settings)
        try:
            harness = make_runtime(
                model=gateway,
                reasoning=ReasoningConfig(mode=ReasoningMode.DISABLED),
            )
            context = make_context(run_id="live-non-thinking-run")
            outcome = await harness.runtime.run(
                make_run_request(
                    text="用一句话回答：1+1 等于几？",
                    client_request_id="live-request-3",
                ),
                context,
            )
            assert outcome.state.status is RunStatus.SUCCEEDED, outcome.state.terminal_error
            assert outcome.final_answer is not None
            latest = await harness.journal.load_latest_provider_continuation(context.run_id)
            assert latest is None
        finally:
            await gateway.aclose()

    asyncio.run(scenario())
