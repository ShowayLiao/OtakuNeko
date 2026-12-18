"""富内容协议 v2 端到端：指令注入、历史投影摘要与 ``ui_selection`` 重授权。"""

from __future__ import annotations

import asyncio
import json
from typing import Any

from tests.harness.integration.test_core_v2_early_dispatch import (
    _GatedReadTool,
    _identity,
    _service,
)
from tests.harness.support import make_budget

from harness_adapters.fakes.models import (
    ScriptedModel,
    ScriptedTurn,
    fake_model_capabilities,
)
from harness_application.identity import AuthenticatedIdentity
from harness_application.sessions.reference_resolution import (
    ReferenceStatus,
    SessionReferenceResolver,
)
from harness_application.sessions.transcript import InMemoryTranscript, TranscriptEntry
from harness_core.contracts.context import MessageRole, TrustLabel
from harness_core.contracts.execution import RunRequest, RunStatus, UserInput
from harness_core.contracts.message_input import (
    ReferenceItem,
    ReferenceType,
    UiSelectionTarget,
)
from harness_core.contracts.models import (
    DecisionKind,
    Disposition,
    FinalAnswer,
    FinishReason,
    ModelDecision,
)
from harness_core.contracts.rich_output import (
    RICH_OUTPUT_PREFIX,
    encode_rich_document,
    parse_rich_lines,
)


def _final(content: str) -> ScriptedTurn:
    return ScriptedTurn(
        decision=ModelDecision(
            kind=DecisionKind.FINAL,
            final=FinalAnswer(disposition=Disposition.ANSWERED, content=content),
        ),
        finish_reason=FinishReason.STOP,
    )


def _model(*contents: str) -> ScriptedModel:
    return ScriptedModel(
        provider_id="rich-integration-test",
        model_id="scripted-v1",
        turns=tuple(_final(content) for content in contents),
        capabilities=fake_model_capabilities(),
    )


def _run_request(session_id: str, key: str, **kwargs: Any) -> RunRequest:
    return RunRequest(
        session_id=session_id,
        input=UserInput(text="你好"),
        client_request_id=key,
        agent_profile_ref="harness-browser-v1",
        **kwargs,
    )


def _service_for_v2(model: ScriptedModel) -> Any:
    # v2 指令约 2.5K 字符；harness 默认 4096 窗口/预算放不下，按生产 64K 窗口放大。
    return _service(
        model,
        _GatedReadTool(),
        context_limit=8192,
        budget=make_budget(max_input_tokens=16384),
    )


_CHOICE_ROOT = {
    "type": "Stack",
    "children": [
        {"type": "Text", "text": "先选喜欢的类型。"},
        {
            "type": "ChoiceGroup",
            "id": "genre",
            "label": "电影类型",
            "multiple": False,
            "options": [
                {"value": "scifi", "label": "科幻"},
                {"value": "drama", "label": "剧情"},
            ],
        },
        {
            "type": "Button",
            "label": "加入输入框",
            "action": "addSelectionToComposer",
            "sources": ["genre"],
        },
    ],
}
_RICH_LINE = encode_rich_document(_CHOICE_ROOT)


def test_v2_run_injects_rich_instruction_without_extra_model_call() -> None:
    model = _model("好的")
    service = _service_for_v2(model)
    identity = _identity()
    session = service.create_session(identity)

    outcome = asyncio.run(
        service.run(
            identity,
            _run_request(
                session.session_id,
                "rich-instruction-1",
                run_options={"genui": {"spec_version": 2}},
            ),
        )
    )

    assert outcome.state.status is RunStatus.SUCCEEDED, outcome.result
    # 只增加扩展协议指令，不增加模型调用。
    assert len(model.requests) == 1
    messages = model.requests[0].messages
    injected = [message for message in messages if RICH_OUTPUT_PREFIX in message.content]
    assert len(injected) == 1
    assert injected[0].trust is TrustLabel.TRUSTED_INSTRUCTION
    assert "tmdb_search" in injected[0].content
    assert "addSelectionToComposer" in injected[0].content
    assert '"specVersion":2' in injected[0].content
    # 基础系统指令仍然只有一条，扩展协议指令独立且可信。
    trusted = [message for message in messages if message.trust is TrustLabel.TRUSTED_INSTRUCTION]
    assert len(trusted) == 2


def test_plain_and_v1_runs_do_not_receive_rich_instruction() -> None:
    model = _model("好的", "收到")
    service = _service_for_v2(model)
    identity = _identity()
    session = service.create_session(identity)

    plain = asyncio.run(service.run(identity, _run_request(session.session_id, "rich-plain-1")))
    v1 = asyncio.run(
        service.run(
            identity,
            _run_request(
                session.session_id,
                "rich-v1-1",
                run_options={"genui": {"spec_version": 1}},
            ),
        )
    )

    assert plain.state.status is RunStatus.SUCCEEDED, plain.result
    assert v1.state.status is RunStatus.SUCCEEDED, v1.result
    for request in model.requests:
        assert not any(RICH_OUTPUT_PREFIX in message.content for message in request.messages)
    v1_instruction = [
        message for message in model.requests[1].messages if ":::otaku-ui-v1 " in message.content
    ]
    assert len(v1_instruction) == 1
    assert RICH_OUTPUT_PREFIX not in v1_instruction[0].content


def test_history_projection_replaces_v2_protocol_line_with_summary() -> None:
    body = f"先选喜欢的类型。\n{_RICH_LINE}\n可以再选一天。"
    model = _model(body, "收到")
    service = _service_for_v2(model)
    identity = _identity()
    session = service.create_session(identity)

    first = asyncio.run(
        service.run(
            identity,
            _run_request(
                session.session_id,
                "rich-history-1",
                run_options={"genui": {"spec_version": 2}},
            ),
        )
    )
    assert first.state.status is RunStatus.SUCCEEDED, first.result

    second = asyncio.run(service.run(identity, _run_request(session.session_id, "rich-history-2")))
    assert second.state.status is RunStatus.SUCCEEDED, second.result

    history = [
        message for message in model.requests[1].messages if message.role is MessageRole.ASSISTANT
    ]
    assert len(history) == 1
    projected = history[0].content
    assert "先选喜欢的类型。" in projected
    assert "可以再选一天。" in projected
    assert "[富内容：" in projected
    assert RICH_OUTPUT_PREFIX not in projected
    assert json.dumps({"specVersion": 2}, separators=(",", ":")) not in projected


def test_long_answer_keeps_rich_block_beyond_event_projection_cap() -> None:
    block = encode_rich_document({"type": "Text", "text": "尾部卡片"})
    body = f"{'填充。' * 2200}\n{block}\n结束"
    assert len(body) > 6_000

    model = _model(body)
    service = _service_for_v2(model)
    identity = _identity()
    session = service.create_session(identity)

    outcome = asyncio.run(
        service.run(
            identity,
            _run_request(
                session.session_id,
                "rich-long-answer-1",
                run_options={"genui": {"spec_version": 2}},
            ),
        )
    )

    assert outcome.state.status is RunStatus.SUCCEEDED, outcome.result
    assert outcome.final_answer is not None
    assert outcome.final_answer.content == body
    persisted = asyncio.run(service._journal.load_final_answer(outcome.state.run_id))
    assert persisted is not None
    assert persisted.content == body

    entries = service._transcript.snapshot(session.session_id)
    assistant = [entry for entry in entries if entry.role is MessageRole.ASSISTANT][-1]
    assert assistant.content == body
    parsed = parse_rich_lines(assistant.content)
    assert len(parsed.blocks) == 1
    assert parsed.blocks[0].root["text"] == "尾部卡片"


_IDENTITY = _identity()
_OTHER = AuthenticatedIdentity(
    principal_id="user-2",
    principal_kind="user",
    tenant_id="tenant-1",
    roles=frozenset({"user"}),
    scopes=frozenset({"anime:read"}),
    capability_allowlist=frozenset({"anime"}),
    policy_version="policy-1",
)


def _v2_reference_body() -> str:
    genre_line = encode_rich_document(
        {
            "type": "Stack",
            "children": [
                {
                    "type": "ChoiceGroup",
                    "id": "genre",
                    "label": "电影类型",
                    "multiple": True,
                    "options": [
                        {"value": "mystery", "label": "悬疑"},
                        {"value": "scifi", "label": "科幻"},
                        {"value": "comedy", "label": "喜剧"},
                    ],
                },
                {
                    "type": "Button",
                    "label": "加入输入框",
                    "action": "addSelectionToComposer",
                    "sources": ["genre"],
                },
            ],
        }
    )
    day_line = encode_rich_document(
        {
            "type": "Stack",
            "children": [
                {
                    "type": "DatePicker",
                    "id": "day",
                    "label": "观影日期",
                    "min": "2027-01-01",
                    "max": "2027-01-31",
                },
                {
                    "type": "Button",
                    "label": "加入输入框",
                    "action": "addSelectionToComposer",
                    "sources": ["day"],
                },
            ],
        }
    )
    return f"先选喜欢的类型。\n{genre_line}\n可以再选一天。\n{day_line}\n尾文"


def _prepare_v2_entry() -> tuple[InMemoryTranscript, TranscriptEntry]:
    transcript = InMemoryTranscript()
    transcript.create_session(
        "session-1", owner_ref=_IDENTITY.owner_ref, tenant_id=_IDENTITY.tenant_id
    )
    entry = TranscriptEntry(
        entry_id="run-1:assistant",
        run_id="run-1",
        role=MessageRole.ASSISTANT,
        content=_v2_reference_body(),
        interactive_ui_version=2,
    )
    transcript.append("session-1", entry)
    return transcript, entry


def _v2_reference(
    entry: TranscriptEntry,
    *,
    block_index: int,
    control_id: str,
    values: tuple[str, ...],
) -> ReferenceItem:
    return ReferenceItem(
        id="ref-1",
        type=ReferenceType.UI_SELECTION,
        target=UiSelectionTarget(
            message_id=entry.entry_id,
            revision_id=entry.source_version,
            block_index=block_index,
            control_id=control_id,
            values=values,
        ),
    )


def _resolve_v2(
    transcript: InMemoryTranscript,
    reference: ReferenceItem,
    identity: AuthenticatedIdentity = _IDENTITY,
) -> Any:
    resolver = SessionReferenceResolver(transcript)
    return asyncio.run(resolver.resolve(identity, session_id="session-1", references=(reference,)))[
        0
    ]


def test_v2_ui_selection_resolves_blocks_by_protocol_line_order() -> None:
    transcript, entry = _prepare_v2_entry()

    genre = _resolve_v2(
        transcript,
        _v2_reference(entry, block_index=0, control_id="genre", values=("mystery", "scifi")),
    )
    assert genre.status is ReferenceStatus.RESOLVED
    assert genre.safe_error_code is None
    assert genre.projected_text == "电影类型：悬疑、科幻"

    day = _resolve_v2(
        transcript,
        _v2_reference(entry, block_index=1, control_id="day", values=("2027-01-12",)),
    )
    assert day.status is ReferenceStatus.RESOLVED
    assert day.projected_text == "观影日期：2027-01-12"


def test_v2_ui_selection_tampering_is_invalid_not_trusted() -> None:
    transcript, entry = _prepare_v2_entry()

    unknown_value = _resolve_v2(
        transcript,
        _v2_reference(entry, block_index=0, control_id="genre", values=("unknown",)),
    )
    assert unknown_value.status is ReferenceStatus.INVALID
    assert unknown_value.safe_error_code == "reference_ui_invalid"

    out_of_bounds_date = _resolve_v2(
        transcript,
        _v2_reference(entry, block_index=1, control_id="day", values=("2027-02-01",)),
    )
    assert out_of_bounds_date.status is ReferenceStatus.INVALID
    assert out_of_bounds_date.safe_error_code == "reference_ui_invalid"

    other_owner = _resolve_v2(
        transcript,
        _v2_reference(entry, block_index=0, control_id="genre", values=("mystery",)),
        identity=_OTHER,
    )
    assert other_owner.status is ReferenceStatus.UNAVAILABLE
    assert other_owner.safe_error_code == "reference_unavailable"
