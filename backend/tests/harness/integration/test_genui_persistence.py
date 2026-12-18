"""GenUI 持久化：transcript 15 列往返与 run_admissions.request_json 重建。"""

from __future__ import annotations

import asyncio
import json
import sqlite3
from pathlib import Path

from tests.harness.batch02_support import make_runtime
from tests.harness.integration.test_core_v2_early_dispatch import _GatedReadTool, _identity
from tests.harness.support import make_budget

from harness_adapters.fakes.models import (
    ScriptedModel,
    ScriptedTurn,
    fake_model_capabilities,
)
from harness_adapters.state.sqlite import SQLiteRunJournal
from harness_application.sessions.reference_resolution import SessionReferenceResolver
from harness_application.sessions.service import SessionService
from harness_application.sessions.sqlite_transcript import (
    _SCHEMA_VERSION,
    SQLiteTranscript,
)
from harness_application.sessions.transcript import InMemoryTranscript, TranscriptEntry
from harness_core.context.builder import ContextBuilder
from harness_core.context.tokens import TokenEstimator
from harness_core.contracts.context import MessageRole
from harness_core.contracts.execution import RunRequest, RunStatus, UserInput
from harness_core.contracts.genui_output import GENUI_OUTPUT_PREFIX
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
from harness_core.contracts.rich_output import RICH_OUTPUT_INSTRUCTION, encode_rich_document


def _model() -> ScriptedModel:
    return ScriptedModel(
        provider_id="genui-test",
        model_id="scripted-v1",
        turns=(
            ScriptedTurn(
                decision=ModelDecision(
                    kind=DecisionKind.FINAL,
                    final=FinalAnswer(disposition=Disposition.ANSWERED, content="好的"),
                ),
                finish_reason=FinishReason.STOP,
            ),
        ),
        capabilities=fake_model_capabilities(),
    )


def _request(session_id: str, key: str) -> RunRequest:
    return RunRequest(
        session_id=session_id,
        input=UserInput(text="你好"),
        client_request_id=key,
        agent_profile_ref="harness-browser-v1",
        run_options={"genui": {"spec_version": 1}},
    )


def test_transcript_persists_interactive_ui_version(tmp_path: Path) -> None:
    path = tmp_path / "transcript.db"
    transcript = SQLiteTranscript(path)
    assert _SCHEMA_VERSION == 15
    transcript.create_session("session-1", owner_ref="subject-1", tenant_id="tenant-1")
    transcript.append(
        "session-1",
        TranscriptEntry(
            entry_id="run-1:assistant",
            run_id="run-1",
            role=MessageRole.ASSISTANT,
            content="好的\n:::otaku-ui-v1 {}\n",
            interactive_ui_version=1,
        ),
    )
    transcript.append(
        "session-1",
        TranscriptEntry(
            entry_id="run-0:user",
            run_id="run-0",
            role=MessageRole.USER,
            content="旧问题",
        ),
    )
    transcript.close()

    reopened = SQLiteTranscript(path)
    entries = {entry.entry_id: entry for entry in reopened.snapshot("session-1")}
    assert entries["run-1:assistant"].interactive_ui_version == 1
    assert entries["run-0:user"].interactive_ui_version is None
    reopened.close()

    connection = sqlite3.connect(path)
    try:
        version = connection.execute("PRAGMA user_version").fetchone()[0]
        columns = {row[1] for row in connection.execute("PRAGMA table_info(transcript_entries)")}
        legacy = connection.execute(
            "SELECT interactive_ui_version FROM transcript_entries WHERE entry_id = 'run-0:user'"
        ).fetchone()
    finally:
        connection.close()
    assert version == 15
    assert "interactive_ui_version" in columns
    assert legacy[0] is None


def test_run_admissions_request_json_preserves_genui_run_options(tmp_path: Path) -> None:
    path = tmp_path / "run-journal.sqlite3"
    journal = SQLiteRunJournal(path)
    harness = make_runtime(model=_model(), journal=journal)
    service = SessionService(
        runtime=harness.runtime,
        journal=journal,
        transcript=InMemoryTranscript(),
    )
    identity = _identity()

    async def scenario() -> tuple[str, RunStatus]:
        session = service.create_session(identity)
        request = _request(session.session_id, "genui-persist-1")
        outcome = await service.run(identity, request)
        return outcome.state.run_id, outcome.state.status

    run_id, status = asyncio.run(scenario())
    assert status is RunStatus.SUCCEEDED

    persisted = asyncio.run(journal.request_for_run(run_id))
    assert persisted is not None
    assert persisted.run_options["genui"] == {"spec_version": 1}
    journal.close()

    # 重新打开数据库（模拟进程重启）后，启用事实仍可重建。
    reopened = SQLiteRunJournal(path)
    restored = asyncio.run(reopened.request_for_run(run_id))
    assert restored is not None
    assert restored.run_options["genui"] == {"spec_version": 1}
    assert restored.to_dict() == persisted.to_dict()
    reopened.close()


def test_run_admissions_roundtrip_keeps_old_requests_byte_stable(tmp_path: Path) -> None:
    legacy = RunRequest(
        session_id="session-1",
        input=UserInput(text="旧客户端"),
        client_request_id="old-client-1",
        agent_profile_ref="harness-browser-v1",
    )
    assert "genui" not in legacy.to_dict()["run_options"]
    assert RunRequest.from_dict(legacy.to_dict()) == legacy


def _selection_card_answer(spec_version: int) -> str:
    root = {
        "type": "Stack",
        "children": [
            {"type": "Heading", "text": "先确认偏好"},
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
    if spec_version == 1:
        line = GENUI_OUTPUT_PREFIX + json.dumps(
            {"specVersion": 1, "root": root}, ensure_ascii=False, separators=(",", ":")
        )
    else:
        line = encode_rich_document(root)
    return "先选喜欢的类型。\n" + line + "\n选好后加入输入框。"


def _final_turn(content: str) -> ScriptedTurn:
    return ScriptedTurn(
        decision=ModelDecision(
            kind=DecisionKind.FINAL,
            final=FinalAnswer(disposition=Disposition.ANSWERED, content=content),
        ),
        finish_reason=FinishReason.STOP,
    )


def test_cross_turn_history_projects_selected_values_for_v1_and_v2() -> None:
    for spec_version in (1, 2):
        model = ScriptedModel(
            provider_id="genui-history-test",
            model_id="scripted-v1",
            turns=(
                _final_turn(_selection_card_answer(spec_version)),
                _final_turn("收到。"),
                _final_turn("第三轮回答。"),
            ),
            capabilities=fake_model_capabilities(),
        )
        harness = make_runtime(
            model=model,
            tool=_GatedReadTool(),
            context_limit=16384,
            budget=make_budget(max_input_tokens=65536),
        )
        transcript = InMemoryTranscript()
        service = SessionService(
            runtime=harness.runtime,
            journal=harness.journal,
            transcript=transcript,
            reference_resolver=SessionReferenceResolver(transcript),
        )
        identity = _identity()
        session = service.create_session(identity)
        session_id = session.session_id

        async def scenario(
            service=service,
            identity=identity,
            session_id=session_id,
            transcript=transcript,
            spec_version=spec_version,
        ) -> tuple[RunStatus, RunStatus, RunStatus, str]:
            first = await service.run(
                identity,
                RunRequest(
                    session_id=session_id,
                    input=UserInput(text="先让我选喜欢的电影类型"),
                    client_request_id=f"history-v{spec_version}-1",
                    agent_profile_ref="harness-browser-v1",
                    run_options={"genui": {"spec_version": spec_version}},
                ),
            )
            entries = transcript.snapshot(session_id)
            assistant = [entry for entry in entries if entry.role is MessageRole.ASSISTANT][-1]
            assert assistant.interactive_ui_version == spec_version
            reference = ReferenceItem(
                id="ref-1",
                type=ReferenceType.UI_SELECTION,
                target=UiSelectionTarget(
                    message_id=assistant.entry_id,
                    revision_id=assistant.source_version,
                    block_index=0,
                    control_id="genre",
                    values=("mystery", "scifi"),
                ),
                annotation="只想看悬疑或科幻",
            )
            second = await service.run(
                identity,
                RunRequest(
                    session_id=session_id,
                    input=UserInput(text="就这些，我选好了", references=(reference,)),
                    client_request_id=f"history-v{spec_version}-2",
                    agent_profile_ref="harness-browser-v1",
                    run_options={"genui": {"spec_version": spec_version}},
                ),
            )
            third = await service.run(
                identity,
                RunRequest(
                    session_id=session_id,
                    input=UserInput(text="那第三轮呢"),
                    client_request_id=f"history-v{spec_version}-3",
                    agent_profile_ref="harness-browser-v1",
                ),
            )
            return first.state.status, second.state.status, third.state.status, session_id

        first_status, second_status, third_status, _ = asyncio.run(scenario())
        assert (first_status, second_status, third_status) == (
            RunStatus.SUCCEEDED,
            RunStatus.SUCCEEDED,
            RunStatus.SUCCEEDED,
        )
        # Run 2's current input has the full server-generated selection projection.
        run2_references = [
            message
            for message in model.requests[1].messages
            if message.role is MessageRole.USER
            and "[referenced ui_selection: ref-1]" in message.content
        ]
        assert len(run2_references) == 1
        assert "电影类型：悬疑、科幻" in run2_references[0].content
        assert "只想看悬疑或科幻" in run2_references[0].content
        assert "喜剧" not in run2_references[0].content

        # Run 3's model-visible history keeps the selected labels and annotation;
        # the assistant card summary still lists every option, unselected included.
        run3_messages = model.requests[2].messages
        assistant_history = [
            message.content
            for message in run3_messages
            if message.role is MessageRole.ASSISTANT and "先选喜欢的类型。" in message.content
        ]
        assert len(assistant_history) == 1
        assert "喜剧" in assistant_history[0]
        assert ":::otaku-ui" not in assistant_history[0]
        user_history = [
            message.content
            for message in run3_messages
            if message.role is MessageRole.USER and "就这些，我选好了" in message.content
        ]
        assert len(user_history) == 1
        assert user_history[0] == (
            "就这些，我选好了\n"
            "[referenced ui_selection: ref-1] 电影类型：悬疑、科幻\n"
            "user comment: 只想看悬疑或科幻"
        )
        assert "喜剧" not in user_history[0]


def test_calibrated_estimator_keeps_history_in_4096_window_with_v5_instruction() -> None:
    model = ScriptedModel(
        provider_id="genui-small-window-test",
        model_id="scripted-v1",
        turns=(_final_turn("第一轮回答"), _final_turn("第二轮回答")),
        capabilities=fake_model_capabilities(),
    )
    builder = ContextBuilder(
        system_instruction="You are a test assistant.",
        model_context_limit=4096,
        reserved_output_tokens=1024,
        token_estimator=TokenEstimator.calibrated(),
    )
    harness = make_runtime(
        model=model,
        tool=_GatedReadTool(),
        context_builder=builder,
        budget=make_budget(max_input_tokens=65536),
    )
    transcript = InMemoryTranscript()
    service = SessionService(
        runtime=harness.runtime,
        journal=harness.journal,
        transcript=transcript,
    )
    identity = _identity()
    session = service.create_session(identity)
    session_id = session.session_id

    async def scenario() -> tuple[RunStatus, RunStatus, object]:
        first = await service.run(
            identity,
            RunRequest(
                session_id=session_id,
                input=UserInput(text="第一问"),
                client_request_id="small-window-v2-1",
                agent_profile_ref="harness-browser-v1",
                run_options={"genui": {"spec_version": 2}},
            ),
        )
        second = await service.run(
            identity,
            RunRequest(
                session_id=session_id,
                input=UserInput(text="第二问"),
                client_request_id="small-window-v2-2",
                agent_profile_ref="harness-browser-v1",
                run_options={"genui": {"spec_version": 2}},
            ),
        )
        return first.state.status, second.state.status, second.snapshots[0]

    first_status, second_status, snapshot = asyncio.run(scenario())
    assert first_status is RunStatus.SUCCEEDED
    assert second_status is RunStatus.SUCCEEDED
    assert len(model.requests) == 2
    second_messages = model.requests[1].messages
    assert RICH_OUTPUT_INSTRUCTION in [message.content for message in second_messages]
    assert any(
        message.role is MessageRole.USER and message.content == "第一问"
        for message in second_messages
    )
    assert any(
        message.role is MessageRole.ASSISTANT and message.content == "第一轮回答"
        for message in second_messages
    )
    # The v5 instruction and the previous turn fit the production calibrated
    # estimator in a 4096-token window with the browser's 25% output reserve.
    assert snapshot.estimated_input_tokens <= 4096 - 1024
    assert snapshot.excluded_refs == ()
