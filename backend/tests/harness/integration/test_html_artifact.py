import asyncio

import pytest
from tests.harness.integration.test_core_v2_early_dispatch import _GatedReadTool, _service
from tests.harness.integration.test_rich_output_integration import (
    _IDENTITY,
    _RICH_LINE,
    _identity,
    _model,
    _resolve_v2,
    _run_request,
    _v2_reference,
    _v2_reference_body,
)
from tests.harness.support import make_budget, make_context

from harness_adapters.fakes.models import ScriptedModel
from harness_application.sessions.service import SessionService
from harness_application.sessions.transcript import InMemoryTranscript, TranscriptEntry
from harness_core.contracts.context import MessageRole, TrustLabel
from harness_core.contracts.execution import ExecutionContext, RunStatus
from harness_core.contracts.html_artifact import (
    COMBINED_PROFILE,
    artifact_instruction_component,
    kit_topics,
    parse_artifact,
    project_artifact_history,
)

FENCE = "\x60" * 4
OPEN = FENCE + "otaku-artifact-v1 kit 作品"
ANSWER = f"{OPEN}\n<button>1</button>\n<script>let n=0</script>\n{FENCE}"
OPTIONS = {"genui": {"spec_version": 2}, "html_artifact": {"spec_version": 1, "kit_version": "1.0"}}


def artifact_service(model: ScriptedModel) -> SessionService:
    return _service(
        model, _GatedReadTool(), context_limit=16384, budget=make_budget(max_input_tokens=32768)
    )


@pytest.mark.parametrize("suffix", ["", "\n" + ANSWER])
def test_combined_profile_only_allows_pure_card_references(suffix: str) -> None:
    transcript = InMemoryTranscript()
    transcript.create_session(
        "session-1", owner_ref=_IDENTITY.owner_ref, tenant_id=_IDENTITY.tenant_id
    )
    entry = TranscriptEntry(
        entry_id="run-1:assistant",
        run_id="run-1",
        role=MessageRole.ASSISTANT,
        content=_v2_reference_body() + suffix,
        interactive_ui_version=COMBINED_PROFILE,
    )
    transcript.append("session-1", entry)
    reference = _v2_reference(entry, block_index=0, control_id="genre", values=("mystery",))
    result = _resolve_v2(transcript, reference)
    if suffix:
        assert result.safe_error_code == "reference_ui_invalid"
    else:
        assert result.projected_text == "电影类型：悬疑"


def test_capability_is_optional_and_roundtrips() -> None:
    assert "html_artifact_version" not in make_context().to_dict()
    value = make_context(genui_spec_version=2, html_artifact_version=1)
    assert ExecutionContext.from_dict(value.to_dict()) == value
    with pytest.raises(ValueError):
        make_context(genui_spec_version=1, html_artifact_version=1)


def test_instruction_does_not_interpolate_user_text() -> None:
    question = "图表 搜索 海报 图标 USER_MARKER"
    assert kit_topics(question) == ("collection", "chart")
    prompt = artifact_instruction_component(question).content
    assert "USER_MARKER" not in prompt and "data-list" in prompt and "data-chart" in prompt
    assert "data-list" not in artifact_instruction_component("普通").content


@pytest.mark.parametrize(
    "content",
    [
        ANSWER[:-1],
        ANSWER + "\n" + ANSWER,
        ANSWER + "\n" + _RICH_LINE,
        _RICH_LINE + "\n" + ANSWER,
        ANSWER.replace("v1", "v2"),
        ANSWER.replace("kit", "bad"),
        ANSWER.replace("1</button>", "\0</button>"),
        ANSWER.replace("作品", "<title>"),
        ANSWER.replace("作品", "a" * 81),
        OPEN + "\n\n" + FENCE,
        OPEN + "\n纯文本\n" + FENCE,
        OPEN + "\n<p>" + "😀" * 65535 + "\n" + FENCE,
        ANSWER + " ",
    ],
)
def test_invalid_is_inert_and_history_omits_code(content: str) -> None:
    artifact = parse_artifact(content)
    assert artifact.status == "invalid" and "first_line" not in artifact.to_dict()
    assert project_artifact_history(content) == "[HTML 作品格式无效，已省略]"


@pytest.mark.parametrize(
    "content",
    [
        "普通",
        FENCE + "html\n<button>1</button>\n" + FENCE,
        "> " + ANSWER,
        "    " + ANSWER,
        "~~~~~\n" + ANSWER + "\n~~~~~",
        _RICH_LINE,
    ],
)
def test_protocol_examples_are_not_artifacts(content: str) -> None:
    assert parse_artifact(content).status == "none"


def test_line_numbers_and_history() -> None:
    body = "说明\n" + ANSWER.replace("kit", "free") + "\n结束"
    result = parse_artifact(body.replace("\n", "\r\n"))
    assert (result.status, result.mode, result.title, result.first_line, result.last_line) == (
        "ready",
        "free",
        "作品",
        3,
        4,
    )
    assert project_artifact_history(body) == "说明\n[HTML 作品：作品]\n结束"
    assert "[富内容：" in project_artifact_history(_RICH_LINE)


def test_one_call_trusted_instruction_and_next_turn_history() -> None:
    model = _model(ANSWER, "收到")
    service = artifact_service(model)
    identity = _identity()
    session = service.create_session(identity)
    for key, options in [("artifact-first", OPTIONS), ("artifact-next", {})]:
        outcome = asyncio.run(
            service.run(identity, _run_request(session.session_id, key, run_options=options))
        )
        assert outcome.state.status is RunStatus.SUCCEEDED, outcome.result
    assert len(model.requests) == 2
    prompts = [msg for msg in model.requests[0].messages if "otaku-artifact-v1" in msg.content]
    assert len(prompts) == 1 and prompts[0].trust is TrustLabel.TRUSTED_INSTRUCTION
    assert "Neko UI 1.0" in prompts[0].content and ":::otaku-ui-v2" in prompts[0].content
    history = [
        msg.content for msg in model.requests[1].messages if msg.role is MessageRole.ASSISTANT
    ]
    assert history == ["[HTML 作品：作品]"]
    assert all("otaku-artifact-v1" not in msg.content for msg in model.requests[1].messages)
