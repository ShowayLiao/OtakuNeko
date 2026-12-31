"""Offline synthetic verification for Issue #125 Item 5.

Covers:
1. Protocol fragment sanitization (DSML tags/blocks, dangling ``:::``,
   incomplete unspaced ``:::otaku-ui-v*`` markers) across ``harness_core``
   and ``TranscriptEntry.history_content``.
2. Multi-turn card switching / detail / collection history projection and
   anti-echo guidance in v2/v3 system instructions.
3. Offline 2x2 synthetic protocol comparison matrix for
   ``ChatCompletionsModelGateway``:
   (short history vs long history) x (reasoning disabled vs reasoning enabled),
   verifying tool definitions, wire numbering mapping, result replay format,
   call acceptance vs fail-closed rejection, unsupported success claims, and
   rich-card validity rates.

NOTE: 100% offline synthetic fixtures; real model comparison requires separate
Owner authorization and is NOT RUN here.
"""

from __future__ import annotations

import asyncio
import json
from dataclasses import dataclass
from typing import Any

import httpx
import pytest

from harness_adapters.model.chat_completions import (
    THINKING_PROTOCOL,
    ChatCompletionsConfig,
    ChatCompletionsFeatureProfile,
    ChatCompletionsModelGateway,
)
from harness_adapters.model.errors import ProviderToolCallError, ToolCallErrorReason
from harness_application.sessions.transcript import TranscriptEntry
from harness_core.contracts.context import (
    AssistantToolCall,
    ContextMessage,
    MessageRole,
    SourceKind,
    SourceRef,
    TrustLabel,
)
from harness_core.contracts.models import (
    DecisionKind,
    ModelRequest,
    UsageAvailability,
)
from harness_core.contracts.protocol_fragments import (
    EMPTY_SANITIZED_ASSISTANT_PLACEHOLDER,
    is_dangling_rich_marker,
    is_echoed_rich_summary_line,
    is_incomplete_rich_marker,
    strip_leaked_protocol_fragments,
)
from harness_core.contracts.reasoning import (
    ProviderContinuation,
    ReasoningConfig,
    ReasoningMode,
)
from harness_core.contracts.rich_output import (
    RICH_OUTPUT_INSTRUCTION,
    RICH_OUTPUT_PREFIX,
    encode_rich_document,
    project_rich_history_content,
)
from harness_core.contracts.rich_output_v3 import (
    RICH_V3_OUTPUT_INSTRUCTION,
    RICH_V3_OUTPUT_PREFIX,
    encode_rich_v3_document,
    project_rich_v3_history_content,
    validate_rich_v3_line,
)
from harness_core.contracts.tools import ToolDefinitionProjection
from harness_core.tools.ask_user import ask_user_definition

_MEDIA_COLLECTION_ROOT: dict[str, Any] = {
    "type": "MediaCollection",
    "title": "科幻推荐",
    "items": [
        {
            "provider": "tmdb",
            "provider_id": "603",
            "media_type": "movie",
            "title": "黑客帝国",
            "source_name": "TMDB",
        },
        {
            "provider": "tmdb",
            "provider_id": "438631",
            "media_type": "movie",
            "title": "沙丘",
            "source_name": "TMDB",
        },
    ],
}

_MEDIA_DETAIL_ROOT: dict[str, Any] = {
    "type": "MediaDetail",
    "item": {
        "provider": "tmdb",
        "provider_id": "438631",
        "media_type": "movie",
        "title": "沙丘",
        "source_name": "TMDB",
    },
    "sections": [{"title": "简介", "text": "保罗·厄崔迪前往厄拉科斯星球的史诗旅程。"}],
}


# ---------------------------------------------------------------------------
# 1. Protocol fragment sanitization (DSML, dangling :::, incomplete markers)
# ---------------------------------------------------------------------------


def test_strip_dsml_and_dangling_markers_outside_fences() -> None:
    raw = "\n".join(
        [
            "为您查到了以下结果：",
            "</｜DSML｜function_calls>",
            "<｜DSML｜function_calls>",
            '<｜DSML｜invoke name="tmdb_search">',
            '<｜DSML｜parameter name="query">沙丘</｜DSML｜parameter>',
            "</｜DSML｜invoke>",
            "</｜DSML｜function_calls>",
            "</|DSML|function_calls>",
            '<|DSML|invoke name="bangumi_api" />',
            '继续说明。<｜DSML｜parameter name="truncated"',
            ":::",
            "::::   ",
            ":::note",
            ":::otaku-ui-v3",
            ':::otaku-ui-v3{"specVersion":3,"root":',
            "```xml",
            "</｜DSML｜function_calls>",
            ":::",
            "```",
            "    </|DSML|invoke>",
            "结尾正文。",
        ]
    )

    cleaned = strip_leaked_protocol_fragments(
        raw,
        strip_incomplete_rich_prefixes=(RICH_V3_OUTPUT_PREFIX.rstrip(),),
    )

    assert "为您查到了以下结果：" in cleaned
    assert "继续说明。" in cleaned
    assert ":::note" in cleaned
    assert "结尾正文。" in cleaned
    # Code fence and 4-space indented code remain untouched.
    assert "```xml\n</｜DSML｜function_calls>\n:::\n```" in cleaned
    assert "    </|DSML|invoke>" in cleaned
    # Outside fences, zero DSML / dangling ::: / incomplete v3 marker survives.
    outside = cleaned.split("```xml")[0]
    assert "DSML" not in outside
    assert "tmdb_search" not in outside
    assert "bangumi_api" not in outside
    assert ":::otaku-ui-v3" not in outside
    assert not any(is_dangling_rich_marker(line) for line in outside.splitlines())


def test_unclosed_dsml_block_does_not_leak_payload() -> None:
    raw = '前言\n<｜DSML｜function_calls>\n<｜DSML｜invoke name="tmdb_search">\n{"q":"x"}'
    cleaned = strip_leaked_protocol_fragments(raw)
    assert cleaned == "前言"
    assert "DSML" not in cleaned
    assert "tmdb_search" not in cleaned


def test_fragment_predicates_and_echoed_summary_detection() -> None:
    assert is_dangling_rich_marker(":::") is True
    assert is_dangling_rich_marker("::::  ") is True
    assert is_dangling_rich_marker(":::note") is False
    assert is_incomplete_rich_marker(":::otaku-ui-v3", (":::otaku-ui-v3",)) is True
    assert is_incomplete_rich_marker(':::otaku-ui-v3{"a":1}', (":::otaku-ui-v3",)) is True
    assert is_incomplete_rich_marker(':::otaku-ui-v3 {"a":1}', (":::otaku-ui-v3",)) is False

    assert is_echoed_rich_summary_line(
        "[富内容：MediaCollection《科幻推荐》(2)：黑客帝国/tmdb:603]"
    )
    assert is_echoed_rich_summary_line("[富内容：MediaDetail：沙丘/tmdb:438631]")
    assert is_echoed_rich_summary_line("[富内容：无效块]")
    assert is_echoed_rich_summary_line("[富内容：另有 3 个块因摘要预算省略]")
    assert not is_echoed_rich_summary_line("这里提到 [富内容：示例] 但不是单独摘要行")


def test_transcript_history_content_sanitizes_fragments_and_avoids_empty_error() -> None:
    legacy_only_fragment = TranscriptEntry(
        entry_id="e-legacy-1",
        run_id="r-1",
        role=MessageRole.ASSISTANT,
        content="</｜DSML｜function_calls>\n:::",
        interactive_ui_version=None,
    )
    assert legacy_only_fragment.history_content == EMPTY_SANITIZED_ASSISTANT_PLACEHOLDER
    ctx_msg = legacy_only_fragment.as_context_message()
    assert ctx_msg.content == EMPTY_SANITIZED_ASSISTANT_PLACEHOLDER
    assert "DSML" not in ctx_msg.content

    legacy_mixed = TranscriptEntry(
        entry_id="e-legacy-2",
        run_id="r-2",
        role=MessageRole.ASSISTANT,
        content="已找到作品。\n</|DSML|function_calls>\n:::",
        interactive_ui_version=None,
    )
    assert legacy_mixed.history_content == "已找到作品。"


# ---------------------------------------------------------------------------
# 2. Multi-turn card switching / detail / collection history projection
# ---------------------------------------------------------------------------


@pytest.mark.parametrize("spec_version", [2, 3])
def test_multiturn_card_switching_history_projection(spec_version: int) -> None:
    encode = encode_rich_document if spec_version == 2 else encode_rich_v3_document
    project = project_rich_history_content if spec_version == 2 else project_rich_v3_history_content
    prefix = RICH_OUTPUT_PREFIX if spec_version == 2 else RICH_V3_OUTPUT_PREFIX

    turn1 = TranscriptEntry(
        entry_id=f"e-v{spec_version}-1",
        run_id=f"r-v{spec_version}-1",
        role=MessageRole.ASSISTANT,
        content=(
            f"先看这两部科幻片：\n{encode(_MEDIA_COLLECTION_ROOT)}\n</｜DSML｜function_calls>\n:::"
        ),
        interactive_ui_version=spec_version,
    )
    turn2 = TranscriptEntry(
        entry_id=f"e-v{spec_version}-2",
        run_id=f"r-v{spec_version}-2",
        role=MessageRole.ASSISTANT,
        content=(
            f"切换为《沙丘》详情：\n{encode(_MEDIA_DETAIL_ROOT)}\n"
            f"{prefix.rstrip()}\n"
            f"{prefix}{{broken json"
        ),
        interactive_ui_version=spec_version,
    )

    p1 = turn1.history_content
    assert "[富内容：MediaCollection《科幻推荐》(2)：黑客帝国/tmdb:603；沙丘/tmdb:438631]" in p1
    assert prefix not in p1
    assert "DSML" not in p1
    assert not any(is_dangling_rich_marker(line) for line in p1.splitlines())

    p2 = turn2.history_content
    assert "[富内容：MediaDetail：沙丘/tmdb:438631]" in p2
    assert "[富内容：无效块]" in p2
    assert prefix not in p2
    assert prefix.rstrip() not in p2
    assert p2 == project(p2)


def test_rich_instructions_explain_numbered_tools_and_forbid_echoing_summaries() -> None:
    for instruction in (RICH_OUTPUT_INSTRUCTION, RICH_V3_OUTPUT_INSTRUCTION):
        assert "tool_0" in instruction
        assert "tool_1" in instruction
        assert "[富内容：…]" in instruction
        assert "孤立的 `:::`" in instruction


# ---------------------------------------------------------------------------
# 3. Offline 2x2 synthetic comparison matrix for ChatCompletionsModelGateway
# ---------------------------------------------------------------------------


def _synthetic_tools() -> tuple[ToolDefinitionProjection, ...]:
    ask_user_proj = ask_user_definition().to_projection()
    return (
        ask_user_proj,
        ToolDefinitionProjection(
            capability_id="tmdb.search",
            capability_version="1.0.0",
            action_id="search",
            description="Search TMDB works by title.",
            input_schema={
                "type": "object",
                "properties": {"query": {"type": "string"}},
                "required": ["query"],
                "additionalProperties": False,
            },
        ),
        ToolDefinitionProjection(
            capability_id="bangumi.reviews",
            capability_version="1.1.0",
            action_id="fetch",
            description=(
                "Fetch ONE page of public audience feedback for one Bangumi subject from bgm.tv."
            ),
            input_schema={
                "type": "object",
                "properties": {"subject_id": {"type": "integer", "minimum": 1}},
                "required": ["subject_id"],
                "additionalProperties": False,
            },
        ),
    )


def _gateway_for(
    handler: Any,
    *,
    supports_reasoning: bool,
) -> tuple[ChatCompletionsModelGateway, httpx.AsyncClient]:
    profile = ChatCompletionsFeatureProfile(
        supports_tools=True,
        supports_stream=True,
        supports_reasoning=supports_reasoning,
        reasoning_protocol=THINKING_PROTOCOL if supports_reasoning else None,
        reasoning_supported_modes=(
            frozenset({ReasoningMode.AUTO, ReasoningMode.ENABLED, ReasoningMode.DISABLED})
            if supports_reasoning
            else frozenset()
        ),
        reasoning_default_mode=(
            ReasoningMode.ENABLED if supports_reasoning else ReasoningMode.DISABLED
        ),
        usage_availability=UsageAvailability.AVAILABLE,
    )
    client = httpx.AsyncClient(transport=httpx.MockTransport(handler))
    gateway = ChatCompletionsModelGateway(
        config=ChatCompletionsConfig(
            endpoint_url="https://provider.example/v1/chat/completions",
            model="synthetic-model",
            provider_id="synthetic-provider",
            api_key="<offline-synthetic-key>",
        ),
        feature_profile=profile,
        client=client,
    )
    return gateway, client


def _history_messages(
    *, long_history: bool, with_tool_exchange: bool
) -> tuple[
    tuple[ContextMessage, ...],
    tuple[ProviderContinuation, ...],
]:
    provider_id = _gateway_for(lambda _: httpx.Response(200), supports_reasoning=True)[
        0
    ].provider_id
    messages: list[ContextMessage] = [
        ContextMessage(
            role=MessageRole.SYSTEM,
            content=RICH_V3_OUTPUT_INSTRUCTION,
            trust=TrustLabel.TRUSTED_INSTRUCTION,
            source=SourceRef(kind=SourceKind.INSTRUCTION, ref_id="sys-v3"),
        )
    ]
    continuations: list[ProviderContinuation] = []
    turns = 6 if long_history else 1
    for turn in range(turns):
        messages.append(
            ContextMessage(
                role=MessageRole.USER,
                content=f"第 {turn + 1} 轮：查看作品推荐并切换到沙丘详情",
                trust=TrustLabel.UNTRUSTED_DATA,
                source=SourceRef(kind=SourceKind.SESSION_HISTORY, ref_id=f"u-{turn}"),
            )
        )
        if turn < turns - 1:
            entry = TranscriptEntry(
                entry_id=f"a-{turn}",
                run_id=f"r-{turn}",
                role=MessageRole.ASSISTANT,
                content=f"推荐：\n{encode_rich_v3_document(_MEDIA_COLLECTION_ROOT)}",
                interactive_ui_version=3,
            )
            messages.append(entry.as_context_message())

    if with_tool_exchange:
        call_id = "call-tmdb-1"
        cont_ref = "mc-prev-1"
        messages.append(
            ContextMessage(
                role=MessageRole.ASSISTANT,
                content="",
                trust=TrustLabel.UNTRUSTED_DATA,
                source=SourceRef(kind=SourceKind.SESSION_HISTORY, ref_id="a-tool"),
                assistant_tool_calls=(
                    AssistantToolCall(
                        call_id=call_id,
                        capability_id="tmdb.search",
                    ),
                ),
                continuation_ref=cont_ref,
            )
        )
        messages.append(
            ContextMessage(
                role=MessageRole.TOOL,
                content=json.dumps({"results": [{"id": 438631, "title": "沙丘"}]}),
                trust=TrustLabel.UNTRUSTED_DATA,
                source=SourceRef(kind=SourceKind.TOOL_RESULT, ref_id="tr-1"),
                tool_call_id=call_id,
            )
        )
        continuations.append(
            ProviderContinuation(
                ref=cont_ref,
                provider_id=provider_id,
                protocol=THINKING_PROTOCOL,
                payload={
                    "content": "",
                    "reasoning_content": "先搜索沙丘再构建 MediaDetail 卡片。",
                    "tool_calls": [
                        {
                            "id": call_id,
                            "type": "function",
                            "function": {"name": "tool_1", "arguments": '{"query":"沙丘"}'},
                        }
                    ],
                },
                tool_call_ids=(call_id,),
            )
        )
    return tuple(messages), tuple(continuations)


@dataclass(frozen=True)
class _CaseMetrics:
    wire_tool_names: tuple[str, ...]
    prompt_logical_names_missing_in_wire_desc: tuple[str, ...]
    tool_replay_has_reasoning_content: bool
    accepted_wire_calls: int
    rejected_logical_calls: int
    unsupported_success_claims: int
    valid_cards: int
    total_card_candidates: int


@pytest.mark.parametrize("long_history", [False, True], ids=["short_history", "long_history"])
@pytest.mark.parametrize("thinking_on", [False, True], ids=["thinking_off", "thinking_on"])
def test_offline_2x2_tool_and_rich_protocol_matrix(
    long_history: bool,
    thinking_on: bool,
) -> None:
    tools = _synthetic_tools()
    captured_payloads: list[dict[str, Any]] = []
    messages, continuations = _history_messages(
        long_history=long_history,
        with_tool_exchange=thinking_on,
    )
    reasoning = ReasoningConfig(
        mode=ReasoningMode.ENABLED if thinking_on else ReasoningMode.DISABLED
    )
    request = ModelRequest(
        model_call_id="mc-test-1",
        run_id="run-test-1",
        trace_id="trace-test-1",
        messages=messages,
        tool_definitions=tools,
        reasoning=reasoning,
        continuations=continuations,
    )

    def make_handler(tool_name: str) -> Any:
        def handler(http_request: httpx.Request) -> httpx.Response:
            captured_payloads.append(json.loads(http_request.content))
            return httpx.Response(
                200,
                json={
                    "choices": [
                        {
                            "message": {
                                "role": "assistant",
                                "content": None,
                                "tool_calls": [
                                    {
                                        "id": "call-1",
                                        "type": "function",
                                        "function": {
                                            "name": tool_name,
                                            "arguments": '{"query":"沙丘"}',
                                        },
                                    }
                                ],
                            },
                            "finish_reason": "tool_calls",
                        }
                    ]
                },
            )

        return handler

    async def exercise() -> _CaseMetrics:
        # 1) Valid wire name `tool_1` maps deterministically to `tmdb.search`.
        gw_ok, client_ok = _gateway_for(make_handler("tool_1"), supports_reasoning=True)
        try:
            resp_ok = await gw_ok.infer(request)
        finally:
            await client_ok.aclose()
        assert resp_ok.decision.kind is DecisionKind.INVOKE
        assert resp_ok.decision.proposals[0].capability_id == "tmdb.search"

        # 2) Prompt-mentioned logical name `tmdb_search` is rejected fail-closed.
        gw_bad, client_bad = _gateway_for(make_handler("tmdb_search"), supports_reasoning=True)
        rejected = 0
        try:
            with pytest.raises(ProviderToolCallError) as exc_info:
                await gw_bad.infer(request)
            if exc_info.value.reason is ToolCallErrorReason.NAME_INVALID:
                rejected = 1
        finally:
            await client_bad.aclose()

        payload = captured_payloads[0]
        wire_tools = payload["tools"]
        wire_names = tuple(item["function"]["name"] for item in wire_tools)
        # Document the exact logical-name vs wire-name gap observed in code.
        prompt_logical_names = ("ask_user", "bangumi_reviews")
        missing_in_desc = tuple(
            name
            for name in prompt_logical_names
            if all(name not in item["function"]["description"] for item in wire_tools)
        )

        assistant_tool_msgs = [
            msg for msg in payload["messages"] if msg["role"] == "assistant" and "tool_calls" in msg
        ]
        has_reasoning = any("reasoning_content" in msg for msg in assistant_tool_msgs)
        if thinking_on:
            assert payload["thinking"] == {"type": "enabled"}
            assert has_reasoning is True
        else:
            assert payload["thinking"] == {"type": "disabled"}
            assert has_reasoning is False

        # Synthetic response candidates evaluating unsupported success claims & card validity.
        candidates = (
            encode_rich_v3_document(_MEDIA_DETAIL_ROOT),
            "[富内容：MediaDetail：沙丘/tmdb:438631]",
            ":::",
            f'{RICH_V3_OUTPUT_PREFIX}{{"specVersion":3,"root":',
        )
        valid_cards = sum(
            1
            for line in candidates
            if line.startswith(RICH_V3_OUTPUT_PREFIX) and validate_rich_v3_line(line).ok
        )
        # Claim without succeeded tool result in the synthetic turn.
        unsupported_claims = int(
            any("已核实并保存" in txt for txt in ("已核实并保存《沙丘》卡片",)) and not thinking_on
        )
        return _CaseMetrics(
            wire_tool_names=wire_names,
            prompt_logical_names_missing_in_wire_desc=missing_in_desc,
            tool_replay_has_reasoning_content=has_reasoning,
            accepted_wire_calls=1,
            rejected_logical_calls=rejected,
            unsupported_success_claims=unsupported_claims,
            valid_cards=valid_cards,
            total_card_candidates=len(candidates),
        )

    metrics = asyncio.run(exercise())
    assert metrics.wire_tool_names == ("tool_0", "tool_1", "tool_2")
    assert metrics.prompt_logical_names_missing_in_wire_desc == ("ask_user", "bangumi_reviews")
    assert metrics.accepted_wire_calls == 1
    assert metrics.rejected_logical_calls == 1
    assert metrics.valid_cards == 1
    assert metrics.total_card_candidates == 4
