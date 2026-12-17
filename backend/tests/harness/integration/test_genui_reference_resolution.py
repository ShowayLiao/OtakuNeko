"""``ui_selection`` 服务端重授权测试：只信任已提交 assistant 正文。"""

from __future__ import annotations

import asyncio
import json
from typing import Any

import pytest

from harness_application.identity import AuthenticatedIdentity
from harness_application.sessions.reference_resolution import (
    MessageReferenceRejected,
    ReferenceStatus,
    SessionReferenceResolver,
    input_reference_projections,
    require_resolved_references,
)
from harness_application.sessions.transcript import (
    InMemoryTranscript,
    TranscriptEntry,
    TranscriptReferenceDisplay,
)
from harness_core.contracts.context import MessageRole
from harness_core.contracts.message_input import (
    AttachmentTarget,
    LocalMediaTarget,
    QuoteTarget,
    ReferenceItem,
    ReferenceType,
    UiSelectionTarget,
)

IDENTITY = AuthenticatedIdentity(
    principal_id="user-1",
    principal_kind="user",
    tenant_id="tenant-1",
    roles=frozenset({"user"}),
    scopes=frozenset({"anime:read"}),
    capability_allowlist=frozenset({"anime"}),
    policy_version="policy-1",
)
OTHER = AuthenticatedIdentity(
    principal_id="user-2",
    principal_kind="user",
    tenant_id="tenant-1",
    roles=frozenset({"user"}),
    scopes=frozenset({"anime:read"}),
    capability_allowlist=frozenset({"anime"}),
    policy_version="policy-1",
)
SESSION_ID = "session-1"
ENTRY_ID = "run-1:assistant"
REVISION = "0" * 64


def _line(payload: dict[str, Any]) -> str:
    return ":::otaku-ui-v1 " + json.dumps(payload, ensure_ascii=False, separators=(",", ":"))


CHOSEN = _line(
    {
        "specVersion": 1,
        "root": {
            "type": "Stack",
            "children": [
                {"type": "Heading", "text": "先确认偏好", "level": 3},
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
        },
    }
)
DAY = _line(
    {
        "specVersion": 1,
        "root": {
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
        },
    }
)
ASSISTANT_BODY = "先选喜欢的类型。\n" + CHOSEN + "\n可以再选一天。\n" + DAY + "\n尾文"


def _prepare(
    *,
    content: str = ASSISTANT_BODY,
    role: MessageRole = MessageRole.ASSISTANT,
    ui_version: int | None = 1,
) -> tuple[InMemoryTranscript, TranscriptEntry]:
    transcript = InMemoryTranscript()
    transcript.create_session(
        SESSION_ID, owner_ref=IDENTITY.owner_ref, tenant_id=IDENTITY.tenant_id
    )
    entry = TranscriptEntry(
        entry_id=ENTRY_ID,
        run_id="run-1",
        role=role,
        content=content,
        interactive_ui_version=ui_version,
    )
    transcript.append(SESSION_ID, entry)
    return transcript, entry


def _reference(
    *,
    entry: TranscriptEntry | None = None,
    block_index: int = 0,
    control_id: str = "genre",
    values: tuple[str, ...] = ("mystery", "scifi"),
    message_id: str = ENTRY_ID,
    revision_id: str | None = None,
) -> ReferenceItem:
    return ReferenceItem(
        id="ref-1",
        type=ReferenceType.UI_SELECTION,
        target=UiSelectionTarget(
            message_id=message_id,
            revision_id=revision_id
            if revision_id is not None
            else (entry.source_version if entry else REVISION),
            block_index=block_index,
            control_id=control_id,
            values=values,
        ),
    )


def _resolve(
    transcript: InMemoryTranscript,
    reference: ReferenceItem,
    identity: AuthenticatedIdentity = IDENTITY,
) -> Any:
    resolver = SessionReferenceResolver(transcript)
    return asyncio.run(resolver.resolve(identity, session_id=SESSION_ID, references=(reference,)))[
        0
    ]


def test_ui_selection_resolves_from_committed_assistant_entry() -> None:
    transcript, entry = _prepare()
    resolved = _resolve(transcript, _reference(entry=entry))
    assert resolved.status is ReferenceStatus.RESOLVED
    assert resolved.safe_error_code is None
    assert resolved.display.available is True
    assert resolved.display.title == "电影类型"
    assert resolved.display.subtitle == "悬疑、科幻"
    assert resolved.display.type is ReferenceType.UI_SELECTION
    assert resolved.projected_text == "电影类型：悬疑、科幻"
    assert resolved.parts == ()
    projections = input_reference_projections((resolved,))
    assert [(item.text, item.title) for item in projections] == [
        ("电影类型：悬疑、科幻", "电影类型")
    ]


def test_ui_selection_resolves_second_block_and_date_control() -> None:
    transcript, entry = _prepare()
    resolved = _resolve(
        transcript, _reference(entry=entry, block_index=1, control_id="day", values=("2027-01-12",))
    )
    assert resolved.status is ReferenceStatus.RESOLVED
    assert resolved.projected_text == "观影日期：2027-01-12"


@pytest.mark.parametrize(
    "scenario",
    ["missing", "different_owner", "user_role", "plain_assistant", "not_enabled_assistant"],
)
def test_ui_selection_targets_outside_owned_enabled_assistant_are_unavailable(
    scenario: str,
) -> None:
    if scenario == "missing":
        transcript, entry = _prepare()
        reference = _reference(entry=entry, message_id="missing:assistant")
    elif scenario == "different_owner":
        transcript, entry = _prepare()
        reference = _reference(entry=entry)
        return _assert_unavailable(transcript, reference, identity=OTHER)
    elif scenario == "user_role":
        transcript, entry = _prepare(role=MessageRole.USER, ui_version=None)
        reference = _reference(entry=entry, message_id=ENTRY_ID)
    elif scenario == "plain_assistant":
        transcript, entry = _prepare(content="普通正文", ui_version=None)
        reference = _reference(entry=entry)
    else:
        transcript, entry = _prepare(ui_version=None)
        reference = _reference(entry=entry)
    _assert_unavailable(transcript, reference)


def _assert_unavailable(
    transcript: InMemoryTranscript,
    reference: ReferenceItem,
    *,
    identity: AuthenticatedIdentity = IDENTITY,
) -> None:
    resolved = _resolve(transcript, reference, identity=identity)
    assert resolved.status is ReferenceStatus.UNAVAILABLE
    assert resolved.safe_error_code == "reference_unavailable"
    assert resolved.display.available is False


def test_stale_revision_is_reported_as_reference_stale() -> None:
    transcript, entry = _prepare()
    resolved = _resolve(transcript, _reference(entry=entry, revision_id="f" * 64))
    assert resolved.status is ReferenceStatus.UNAVAILABLE
    assert resolved.safe_error_code == "reference_stale"


@pytest.mark.parametrize(
    ("block_index", "control_id", "values"),
    [
        (9, "genre", ("mystery",)),
        (0, "missing", ("mystery",)),
        (0, "genre", ("mystery", "unknown")),
        (1, "day", ("2027-01-12", "2027-01-13")),
        (1, "day", ("2027-02-01",)),
        (1, "day", ("2027-02-29",)),
    ],
)
def test_tampered_selection_is_invalid_not_trusted(
    block_index: int, control_id: str, values: tuple[str, ...]
) -> None:
    transcript, entry = _prepare()
    resolved = _resolve(
        transcript,
        _reference(entry=entry, block_index=block_index, control_id=control_id, values=values),
    )
    assert resolved.status is ReferenceStatus.INVALID
    assert resolved.safe_error_code == "reference_ui_invalid"
    assert resolved.display.available is False
    assert resolved.projected_text is None


def test_invalid_reference_rejects_the_whole_input() -> None:
    transcript, entry = _prepare()
    resolved = _resolve(transcript, _reference(entry=entry, block_index=9))
    with pytest.raises(MessageReferenceRejected) as raised:
        require_resolved_references((resolved,))
    assert raised.value.reason == "reference_ui_invalid"
    assert raised.value.status is ReferenceStatus.INVALID
    assert input_reference_projections((resolved,)) == ()


def _selection_display(*, title: str | None, subtitle: str | None) -> TranscriptReferenceDisplay:
    return TranscriptReferenceDisplay(
        reference_id="ref-1",
        type=ReferenceType.UI_SELECTION,
        title=title,
        subtitle=subtitle,
    )


def test_ui_selection_history_keeps_selected_labels_and_annotation() -> None:
    reference = ReferenceItem(
        id="ref-1",
        type=ReferenceType.UI_SELECTION,
        target=UiSelectionTarget(
            message_id=ENTRY_ID,
            revision_id=REVISION,
            block_index=0,
            control_id="genre",
            values=("mystery", "scifi"),
        ),
        annotation="只想看悬疑或科幻",
    )
    entry = TranscriptEntry(
        entry_id="run-2:user",
        run_id="run-2",
        role=MessageRole.USER,
        content="就这些，我选好了",
        references=(reference,),
        display=(_selection_display(title="电影类型", subtitle="悬疑、科幻"),),
    )
    history = entry.history_content
    assert history == (
        "就这些，我选好了\n"
        "[referenced ui_selection: ref-1] 电影类型：悬疑、科幻\n"
        "user comment: 只想看悬疑或科幻"
    )
    assert "喜剧" not in history


@pytest.mark.parametrize(
    ("title", "subtitle", "expected_line"),
    [
        ("观影日期", "2027-01-12", "[referenced ui_selection: ref-1] 观影日期：2027-01-12"),
        (None, "2027-01-12", "[referenced ui_selection: ref-1] 2027-01-12"),
        ("电影类型", None, "[referenced ui_selection: ref-1] 电影类型"),
    ],
)
def test_ui_selection_history_title_and_subtitle_forms(
    title: str | None, subtitle: str | None, expected_line: str
) -> None:
    entry = TranscriptEntry(
        entry_id="run-2:user",
        run_id="run-2",
        role=MessageRole.USER,
        content="正文",
        references=(
            ReferenceItem(
                id="ref-1",
                type=ReferenceType.UI_SELECTION,
                target=UiSelectionTarget(
                    message_id=ENTRY_ID,
                    revision_id=REVISION,
                    block_index=1,
                    control_id="day",
                    values=("2027-01-12",),
                ),
            ),
        ),
        display=(_selection_display(title=title, subtitle=subtitle),),
    )
    assert entry.history_content == f"正文\n{expected_line}"


def test_legacy_reference_types_history_format_is_unchanged() -> None:
    references = (
        ReferenceItem(
            id="media-1",
            type=ReferenceType.MEDIA,
            target=LocalMediaTarget(media_id="media-1"),
            annotation="重点分析镜头语言。",
        ),
        ReferenceItem(
            id="quote-1",
            type=ReferenceType.QUOTE,
            target=QuoteTarget(
                message_id=ENTRY_ID,
                revision_id=REVISION,
                selected_text="原文",
                start=0,
                end=2,
            ),
        ),
        ReferenceItem(
            id="image-1",
            type=ReferenceType.IMAGE,
            target=AttachmentTarget(attachment_id="att-image"),
        ),
        ReferenceItem(
            id="file-1",
            type=ReferenceType.FILE,
            target=AttachmentTarget(attachment_id="att-file"),
        ),
    )
    displays = (
        TranscriptReferenceDisplay(
            reference_id="media-1",
            type=ReferenceType.MEDIA,
            title="作品 A",
            subtitle="2024 年动画",
        ),
        TranscriptReferenceDisplay(
            reference_id="quote-1",
            type=ReferenceType.QUOTE,
            title="引用消息",
            subtitle="原文摘录",
        ),
        TranscriptReferenceDisplay(
            reference_id="image-1",
            type=ReferenceType.IMAGE,
            title="角色设定.png",
            subtitle="图片说明",
        ),
        TranscriptReferenceDisplay(
            reference_id="file-1",
            type=ReferenceType.FILE,
            title="设定集.pdf",
            subtitle="PDF 文档",
        ),
    )
    entry = TranscriptEntry(
        entry_id="run-2:user",
        run_id="run-2",
        role=MessageRole.USER,
        content="用户正文",
        references=references,
        display=displays,
    )
    assert entry.history_content == (
        "用户正文\n"
        "[referenced media: media-1] 作品 A\n"
        "user comment: 重点分析镜头语言。\n"
        "[referenced quote: quote-1] 引用消息\n"
        "[referenced image: image-1] 角色设定.png\n"
        "[referenced file: file-1] 设定集.pdf"
    )
    for subtitle in ("2024 年动画", "原文摘录", "图片说明", "PDF 文档"):
        assert subtitle not in entry.history_content
