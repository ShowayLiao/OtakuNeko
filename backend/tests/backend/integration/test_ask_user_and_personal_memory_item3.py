"""Issue #125 Item 3: structured ask_user, explicit memory, and Cloud gating."""

from __future__ import annotations

import asyncio
import json
import threading
import time
from collections.abc import AsyncIterator
from datetime import UTC, datetime
from pathlib import Path
from types import SimpleNamespace
from typing import Any
from uuid import uuid4

import pytest
from tests.backend.integration.test_http_agent_api import (
    _TEST_MODEL_TARGET,
    _client,
    _create_agent_session,
    _secure_agent_config,
)
from tests.harness.batch02_support import make_run_request, make_runtime
from tests.harness.support import make_budget, make_context, make_invocation

from harness_adapters.fakes.models import ScriptedModel, ScriptedTurn, fake_model_capabilities
from harness_adapters.personal_memory import (
    PERSONAL_MEMORY_PROPOSE_CAPABILITY_ID,
    PersonalMemoryProposalAdapter,
    personal_memory_proposal_definition,
)
from harness_core.contracts.approval import ApprovalDecision, SubmitApprovalCommand
from harness_core.contracts.events import EventType
from harness_core.contracts.execution import ExecutionContext, RunStatus
from harness_core.contracts.models import (
    DecisionKind,
    Disposition,
    FinalAnswer,
    FinishReason,
    ModelCompleted,
    ModelDecision,
    ModelRequest,
    ModelResponse,
    ModelStreamFact,
    ModelStreamOpened,
    ModelToolCallBlockClosed,
    ToolProposal,
    ToolProposalReady,
)
from harness_core.contracts.session import CommandActor
from harness_core.contracts.tools import (
    CapabilityDefinition,
    ConcurrencyClass,
    EffectClass,
    IdempotencyRequirement,
    ReconciliationMode,
    RetryClass,
    RiskClass,
    ToolErrorCategory,
    ToolInvocation,
    ToolResult,
    ToolStatus,
)
from harness_core.tools.ask_user import ASK_USER_DEFINITION
from otakuneko_backend.http_api import create_app
from otakuneko_backend.personal_context import personal_context_from_execution
from otakuneko_backend.personal_memory_tools import (
    _EXPLICIT_MEMORY_INTENT,
    BrowserPersonalProposalAuthority,
)
from otakuneko_infrastructure.database import SqliteDatabase
from otakuneko_personal.contracts import SourceRef, TrustedPersonalContext
from otakuneko_personal.errors import PersonalAccessDenied
from otakuneko_personal.service import PersonalMemoryService
from otakuneko_personal.settings import LearningSettingsService
from otakuneko_personal.tool import (
    PersonalMemoryPermissionDenied,
    PersonalMemoryProposalToolService,
)
from otakuneko_personal_infrastructure.repository import PersonalRepository
from otakuneko_personal_infrastructure.task_repository import PersonalLearningRepository

FIXTURE_PATH = Path(__file__).parents[1] / "fixtures" / "personal_memory_p1_v1.json"

_WRITE_CAPABILITY = CapabilityDefinition(
    capability_id="library.update",
    capability_version="1.0.0",
    action_id="update",
    description="Update one selected library item.",
    input_schema={
        "type": "object",
        "properties": {"item_id": {"type": "string"}},
        "required": ["item_id"],
        "additionalProperties": False,
    },
    output_schema={
        "type": "object",
        "properties": {"updated": {"type": "string"}},
        "required": ["updated"],
        "additionalProperties": False,
    },
    effect_class=EffectClass.WRITE,
    risk_class=RiskClass.LOW,
    permission_requirements=("library:write",),
    timeout_seconds=10.0,
    retry_class=RetryClass.NO_RETRY,
    idempotency_requirement=IdempotencyRequirement.REQUIRED,
    reconciliation_mode=ReconciliationMode.MANUAL,
    concurrency_class=ConcurrencyClass.SERIAL,
    approval_policy_ref="library-write-v1",
)

_ACTOR = CommandActor(
    principal_id="user-1",
    tenant_id="tenant-1",
    session_id="session-1",
    authorization_subject_ref="user-1",
)


class _RecordingWriteTool:
    def __init__(self) -> None:
        self.calls: list[ToolInvocation] = []

    async def invoke(self, invocation: ToolInvocation, context: ExecutionContext) -> ToolResult:
        del context
        self.calls.append(invocation)
        return ToolResult(
            invocation_id=invocation.invocation_id,
            status=ToolStatus.SUCCEEDED,
            attempt=invocation.attempt,
            output={"updated": str(invocation.arguments["item_id"])},
            output_projection_version="observation-projection-v2",
        )


def test_ambiguous_same_name_candidates_ask_user_then_still_require_approval() -> None:
    """Clarifying with ask_user pauses the Run and never replaces write approval."""

    from harness_core.contracts.interaction import (
        QuestionKind,
        SubmitUserInputCommand,
        UserInputAnswer,
    )

    async def scenario() -> None:
        ask_proposal = ToolProposal(
            proposal_id="ask-same-name",
            capability_id="ask_user",
            capability_version="1.1.0",
            action_id="ask_user",
            arguments={
                "question": "发现两个名为「星海」的条目，请指定要修改哪一个？",
                "kind": "choice",
                "options": ["星海（2020 版）", "星海（2024 版）"],
            },
        )
        write_proposal = ToolProposal(
            proposal_id="write-selected",
            capability_id="library.update",
            capability_version="1.0.0",
            action_id="update",
            arguments={"item_id": "item-2024"},
        )
        model = ScriptedModel(
            provider_id="scripted-item3",
            model_id="scripted-v1",
            capabilities=fake_model_capabilities(),
            turns=(
                ScriptedTurn(
                    decision=ModelDecision(kind=DecisionKind.INVOKE, proposals=(ask_proposal,)),
                    finish_reason=FinishReason.TOOL_PROPOSALS,
                ),
                ScriptedTurn(
                    decision=ModelDecision(kind=DecisionKind.INVOKE, proposals=(write_proposal,)),
                    finish_reason=FinishReason.TOOL_PROPOSALS,
                ),
                ScriptedTurn(
                    decision=ModelDecision(
                        kind=DecisionKind.FINAL,
                        final=FinalAnswer(
                            disposition=Disposition.ANSWERED,
                            content="已修改「星海（2024 版）」。",
                        ),
                    ),
                    finish_reason=FinishReason.STOP,
                ),
            ),
        )
        writer = _RecordingWriteTool()
        harness = make_runtime(
            model=model,
            definitions=(ASK_USER_DEFINITION, _WRITE_CAPABILITY),
            tool=writer,
            budget=make_budget(max_input_tokens=16_384),
            context_limit=16_384,
        )
        request = make_run_request(client_request_id="same-name-edit")
        context = make_context(
            run_id="run-same-name-edit",
            trace_id="trace-same-name-edit",
            capability_allowlist=("ask_user", "library.update"),
            scopes=frozenset({"session:ask_user", "library:write"}),
        )

        waiting_input = await harness.runtime.run(request, context)
        assert waiting_input.state.status is RunStatus.WAITING_INPUT
        assert waiting_input.result is None
        assert writer.calls == []
        question_id = waiting_input.state.pending_question_ref
        assert question_id is not None

        await harness.runtime.submit_user_input(
            SubmitUserInputCommand(
                command_id="answer-same-name",
                expected_state_version=waiting_input.state.state_version,
                actor=_ACTOR,
                run_id=context.run_id,
                question_id=question_id,
                answers=(
                    UserInputAnswer(
                        question_id=question_id,
                        kind=QuestionKind.CHOICE,
                        option_id="option-2",
                    ),
                ),
            )
        )
        waiting_approval = await harness.runtime.resume(
            request,
            make_context(
                run_id="run-same-name-edit",
                trace_id="trace-same-name-edit-2",
                capability_allowlist=("ask_user", "library.update"),
                scopes=frozenset({"session:ask_user", "library:write"}),
            ),
        )
        # Answering ask_user MUST NOT bypass Runtime approval for the write tool.
        assert waiting_approval.state.status is RunStatus.WAITING_APPROVAL
        assert waiting_approval.state.pending_approval_ref is not None
        assert writer.calls == []

        await harness.runtime.submit_approval(
            SubmitApprovalCommand(
                command_id="approve-selected-edit",
                expected_state_version=waiting_approval.state.state_version,
                actor=_ACTOR,
                run_id=context.run_id,
                approval_id=waiting_approval.state.pending_approval_ref,
                decision=ApprovalDecision.APPROVE,
            )
        )
        finished = await harness.runtime.resume(
            request,
            make_context(
                run_id="run-same-name-edit",
                trace_id="trace-same-name-edit-3",
                capability_allowlist=("ask_user", "library.update"),
                scopes=frozenset({"session:ask_user", "library:write"}),
            ),
        )
        assert finished.state.status is RunStatus.SUCCEEDED
        assert len(writer.calls) == 1
        assert writer.calls[0].approval_ref is not None
        assert writer.calls[0].arguments["item_id"] == "item-2024"
        events = await harness.journal.list_events(context.run_id)
        assert sum(event.event_type == EventType.USER_INPUT_REQUESTED for event in events) == 1
        assert sum(event.event_type == EventType.USER_INPUT_ANSWERED for event in events) == 1
        assert sum(event.event_type == EventType.APPROVAL_REQUESTED for event in events) == 1

    asyncio.run(scenario())


def test_unambiguous_write_skips_ask_user_and_duplicate_labels_are_rejected() -> None:
    async def scenario() -> None:
        write_proposal = ToolProposal(
            proposal_id="write-direct",
            capability_id="library.update",
            capability_version="1.0.0",
            action_id="update",
            arguments={"item_id": "item-2024"},
        )
        model = ScriptedModel(
            provider_id="scripted-item3",
            model_id="scripted-v1",
            capabilities=fake_model_capabilities(),
            turns=(
                ScriptedTurn(
                    decision=ModelDecision(kind=DecisionKind.INVOKE, proposals=(write_proposal,)),
                    finish_reason=FinishReason.TOOL_PROPOSALS,
                ),
                ScriptedTurn(
                    decision=ModelDecision(
                        kind=DecisionKind.FINAL,
                        final=FinalAnswer(disposition=Disposition.ANSWERED, content="已完成修改。"),
                    ),
                    finish_reason=FinishReason.STOP,
                ),
            ),
        )
        writer = _RecordingWriteTool()
        harness = make_runtime(
            model=model,
            definitions=(ASK_USER_DEFINITION, _WRITE_CAPABILITY),
            tool=writer,
            budget=make_budget(max_input_tokens=16_384),
            context_limit=16_384,
        )
        request = make_run_request(client_request_id="direct-edit")
        context = make_context(
            run_id="run-direct-edit",
            trace_id="trace-direct-edit",
            capability_allowlist=("ask_user", "library.update"),
            scopes=frozenset({"session:ask_user", "library:write"}),
        )

        waiting_approval = await harness.runtime.run(request, context)
        assert waiting_approval.state.status is RunStatus.WAITING_APPROVAL
        assert waiting_approval.state.pending_approval_ref is not None
        assert writer.calls == []
        events = await harness.journal.list_events(context.run_id)
        assert not any(event.event_type == EventType.USER_INPUT_REQUESTED for event in events)

        await harness.runtime.submit_approval(
            SubmitApprovalCommand(
                command_id="approve-direct-edit",
                expected_state_version=waiting_approval.state.state_version,
                actor=_ACTOR,
                run_id=context.run_id,
                approval_id=waiting_approval.state.pending_approval_ref,
                decision=ApprovalDecision.APPROVE,
            )
        )
        finished = await harness.runtime.resume(
            request,
            make_context(
                run_id="run-direct-edit",
                trace_id="trace-direct-edit-2",
                capability_allowlist=("ask_user", "library.update"),
                scopes=frozenset({"session:ask_user", "library:write"}),
            ),
        )
        assert finished.state.status is RunStatus.SUCCEEDED
        assert [call.arguments["item_id"] for call in writer.calls] == ["item-2024"]

        # Bare duplicate same-name option labels cannot be presented ambiguously.
        dup_proposal = ToolProposal(
            proposal_id="ask-dup",
            capability_id="ask_user",
            capability_version="1.1.0",
            action_id="ask_user",
            arguments={
                "question": "要修改哪一个？",
                "kind": "choice",
                "options": ["星海", "星海"],
            },
        )
        dup_model = ScriptedModel(
            provider_id="scripted-item3",
            model_id="scripted-v1",
            capabilities=fake_model_capabilities(),
            turns=(
                ScriptedTurn(
                    decision=ModelDecision(kind=DecisionKind.INVOKE, proposals=(dup_proposal,)),
                    finish_reason=FinishReason.TOOL_PROPOSALS,
                ),
                ScriptedTurn(
                    decision=ModelDecision(
                        kind=DecisionKind.FINAL,
                        final=FinalAnswer(disposition=Disposition.ANSWERED, content="选项重复。"),
                    ),
                    finish_reason=FinishReason.STOP,
                ),
            ),
        )
        dup_harness = make_runtime(
            model=dup_model,
            definitions=(ASK_USER_DEFINITION,),
            budget=make_budget(max_input_tokens=16_384),
            context_limit=16_384,
        )
        dup_outcome = await dup_harness.runtime.run(
            make_run_request(client_request_id="dup-options"),
            make_context(
                run_id="run-dup-options",
                capability_allowlist=("ask_user",),
                scopes=frozenset({"session:ask_user"}),
            ),
        )
        assert dup_outcome.state.status is RunStatus.SUCCEEDED
        dup_events = await dup_harness.journal.list_events("run-dup-options")
        assert any(
            event.event_type == EventType.TOOL_FAILED
            and event.payload.get("error_code") == "invalid_arguments"
            for event in dup_events
        )

    asyncio.run(scenario())


@pytest.mark.parametrize(
    ("text", "expected"),
    [
        ("我喜欢短篇科幻，请记住", True),
        ("我喜欢短篇科幻，请记住。", True),
        ("我喜欢短篇科幻；请记住", True),
        ("我喜欢短篇科幻、请记住", True),
        ("我喜欢短篇科幻，请帮我记住", True),
        ("我喜欢短篇科幻，请你记住", True),
        ("我喜欢短篇科幻，麻烦你记住", True),
        ("我喜欢短篇科幻，麻烦帮我记住", True),
        ("帮我记一下：我喜欢短篇科幻", True),
        ("请记住，我喜欢短篇科幻", True),
        ("Please remember that I like short sci-fi.", True),
        ("好的", False),
        ("好", False),
        ("确认", False),
        ("可以", False),
        ("是的", False),
        ("没问题", False),
        ("ok", False),
        ("yes", False),
        ("我喜欢短篇科幻", False),
        ("不要记住我喜欢短篇科幻", False),
        ("算了，别记住", False),
        ("算了，请不要记住", False),
        ("记住了吗？", False),
        ("记住吗？", False),
    ],
)
def test_explicit_memory_intent_matches_directives_and_rejects_affirmatives(
    text: str, expected: bool
) -> None:
    assert bool(_EXPLICIT_MEMORY_INTENT.search(text)) is expected


def test_personal_memory_proposal_definition_documents_consent_and_denial_guidance() -> None:
    description = personal_memory_proposal_definition().description
    assert "without asking to confirm the category" in description
    assert "好的" in description
    assert "online_learning_disabled_explicit_intent_required" in description
    assert "memory_source_unavailable" in description
    assert "nothing was saved" in description


def test_background_off_online_toggle_and_denial_code_propagation(tmp_path: Path) -> None:
    """Test online_enabled off/on with background learning disabled and safe denial codes."""

    async def scenario() -> None:
        fixture: dict[str, Any] = json.loads(FIXTURE_PATH.read_text(encoding="utf-8"))
        context_data = dict(fixture["context"])
        context_data["actor_ref"] = context_data["subject_ref"]
        context_data["scopes"] = frozenset(context_data["scopes"]) | {
            "personal.learning.read",
            "personal.learning.write",
        }
        trusted = TrustedPersonalContext(**context_data)
        database = SqliteDatabase(tmp_path / "item3-cloud-gating.sqlite3")
        repository = PersonalRepository(database)
        repository.migrate()
        learning = LearningSettingsService(PersonalLearningRepository(database))
        settings = learning.get_or_initialize(trusted)
        learning.update(
            trusted,
            expected_version=settings.version,
            changes={
                "online_enabled": False,
                "incremental_enabled": False,
                "dreaming_enabled": False,
            },
            operation_key="disable-all-learning",
        )

        transcript_state = {
            "text": "好的",
            "entry_id": "run-item3:user",
            "source_version": "sha256:item3-v1",
            "available": True,
        }

        class Transcript:
            async def read_authorized_message(
                self, context: TrustedPersonalContext, session_id: str, entry_id: str
            ) -> Any:
                del context, session_id
                if not transcript_state["available"] or entry_id != transcript_state["entry_id"]:
                    return None
                return SimpleNamespace(
                    entry_id=transcript_state["entry_id"],
                    role="user",
                    text=transcript_state["text"],
                    source_version=transcript_state["source_version"],
                    occurred_at=datetime.now(UTC).isoformat().replace("+00:00", "Z"),
                )

            async def current_source_version(
                self, context: TrustedPersonalContext, source: SourceRef
            ) -> str | None:
                del context
                if (
                    not transcript_state["available"]
                    or source.source_id != transcript_state["entry_id"]
                ):
                    return None
                return str(transcript_state["source_version"])

        class SourceAuthority:
            def current_source_version(
                self, context: TrustedPersonalContext, source: SourceRef
            ) -> str | None:
                del context
                if (
                    not transcript_state["available"]
                    or source.source_id != transcript_state["entry_id"]
                ):
                    return None
                return str(transcript_state["source_version"])

        class Access:
            def ensure_current(self, context: TrustedPersonalContext, scope: str) -> None:
                assert context.subject_ref
                assert scope == "personal.memory.write"

        class ContextAuthority:
            def trusted_personal_context(self, execution_context: object) -> TrustedPersonalContext:
                assert isinstance(execution_context, ExecutionContext)
                return personal_context_from_execution(execution_context)

        memory = PersonalMemoryService(repository, source_authority=SourceAuthority())
        memory.register_builtin_types(trusted)
        tool_service = PersonalMemoryProposalToolService(
            memory,
            ContextAuthority(),
            proposal_authority=BrowserPersonalProposalAuthority(
                repository,
                learning,
                Transcript(),  # type: ignore[arg-type]
                Access(),  # type: ignore[arg-type]
            ),
        )
        adapter = PersonalMemoryProposalAdapter(tool_service)
        execution = ExecutionContext(
            principal_id=trusted.actor_ref,
            principal_kind="user",
            authorization_subject_ref=trusted.subject_ref,
            tenant_id=trusted.tenant_id,
            roles=frozenset({"user"}),
            scopes=trusted.scopes | {"personal.memory.write"},
            run_id="run-item3",
            trace_id="trace-item3",
            session_id="session-item3",
            capability_allowlist=frozenset({PERSONAL_MEMORY_PROPOSE_CAPABILITY_ID}),
            policy_version="item3-test-v1",
        )

        def make_proposal_invocation(memory_id: str, inv_id: str) -> ToolInvocation:
            return make_invocation(
                invocation_id=inv_id,
                run_id=execution.run_id,
                capability_id=PERSONAL_MEMORY_PROPOSE_CAPABILITY_ID,
                action_id="propose",
                principal_id=execution.principal_id,
                tenant_id=execution.tenant_id,
                arguments={
                    "operation": "create",
                    "memory_id": memory_id,
                    "type_id": "preference",
                    "type_version": 1,
                    "payload": {"topic": "阅读偏好", "preference": "短篇科幻"},
                    "source_refs": ["model-forged-source"],
                    "evidence_refs": ["model-forged-evidence"],
                    "applicability": {},
                    "expected_version": 0,
                },
                trusted_scopes=execution.scopes,
                approval_ref="approval-item3",
            )

        # 1. Plain affirmative "好的" with online_enabled=False MUST be denied clearly.
        denied_affirmative = await adapter.invoke(
            make_proposal_invocation(str(uuid4()), "inv-affirmative"), execution
        )
        assert denied_affirmative.status is ToolStatus.FAILED
        assert denied_affirmative.error_category is ToolErrorCategory.AUTHORIZATION
        assert denied_affirmative.error_code == "online_learning_disabled_explicit_intent_required"
        assert repository.list_memories(trusted.tenant_id, trusted.subject_ref) == ()

        # 2. Unavailable committed current message reports memory_source_unavailable.
        transcript_state["available"] = False
        denied_unavailable = await adapter.invoke(
            make_proposal_invocation(str(uuid4()), "inv-unavailable"), execution
        )
        assert denied_unavailable.status is ToolStatus.FAILED
        assert denied_unavailable.error_category is ToolErrorCategory.AUTHORIZATION
        assert denied_unavailable.error_code == "memory_source_unavailable"
        transcript_state["available"] = True

        # 3. Non-allowlisted denial codes MUST be scrubbed to generic permission_denied.
        class UnlistedDenialAuthority:
            async def authorize_proposal(self, execution_context, context, proposal):
                del execution_context, context, proposal
                raise PersonalAccessDenied("secret-internal-detail", code="internal_secret_code")

        scrubbed_adapter = PersonalMemoryProposalAdapter(
            PersonalMemoryProposalToolService(
                memory, ContextAuthority(), proposal_authority=UnlistedDenialAuthority()
            )
        )
        scrubbed = await scrubbed_adapter.invoke(
            make_proposal_invocation(str(uuid4()), "inv-scrubbed"), execution
        )
        assert scrubbed.status is ToolStatus.FAILED
        assert scrubbed.error_category is ToolErrorCategory.AUTHORIZATION
        assert scrubbed.error_code == "permission_denied"
        with pytest.raises(PersonalMemoryPermissionDenied) as exc_info:
            await PersonalMemoryProposalToolService(
                memory, ContextAuthority(), proposal_authority=UnlistedDenialAuthority()
            ).apply_agent_proposal(
                execution,
                {
                    "operation": "create",
                    "memory_id": str(uuid4()),
                    "type_id": "preference",
                    "type_version": 1,
                    "payload": {"topic": "阅读偏好", "preference": "短篇科幻"},
                    "source_refs": [],
                    "evidence_refs": [],
                    "applicability": {},
                    "expected_version": 0,
                    "operation_key": "op-scrubbed",
                },
            )
        assert exc_info.value.code is None

        # 4. With online_enabled=True and background learning still OFF, non-explicit writes work
        #    and are recorded as model_inference (not user_statement).
        current_settings = learning.get_or_initialize(trusted)
        learning.update(
            trusted,
            expected_version=current_settings.version,
            changes={"online_enabled": True},
            operation_key="enable-online-keep-bg-off",
        )
        transcript_state["text"] = "我喜欢短篇科幻"
        online_memory_id = str(uuid4())
        online_result = await adapter.invoke(
            make_proposal_invocation(online_memory_id, "inv-online-on"), execution
        )
        assert online_result.status is ToolStatus.SUCCEEDED
        saved = repository.get_memory(trusted.tenant_id, trusted.subject_ref, online_memory_id)
        assert saved is not None
        assert saved.assertion_origin == "model_inference"
        assert saved.source_refs and "model-forged-source" not in saved.source_refs

    asyncio.run(scenario())


def test_http_explicit_preference_write_readback_and_affirmative_denial_with_bg_off(
    tmp_path: Path,
) -> None:
    """End-to-end HTTP offline verification for explicit preference and plain '好的' reply."""

    class _Item3ScriptedModel:
        capabilities = fake_model_capabilities()

        def __init__(self, memory_id_direct: str, memory_id_after_ok: str) -> None:
            self.requests: list[ModelRequest] = []
            self._memory_id_direct = memory_id_direct
            self._memory_id_after_ok = memory_id_after_ok
            self.proposal_done = threading.Event()

        async def infer(self, request: ModelRequest) -> ModelResponse:
            raise AssertionError("the scripted model should stream")

        async def stream_control(self, request: ModelRequest) -> AsyncIterator[ModelStreamFact]:
            self.requests.append(request)
            call_index = len(self.requests)
            yield ModelStreamOpened(
                model_call_id=request.model_call_id,
                provider_id="item3-http-scripted",
                ordered_offset=0,
            )
            if call_index in (1, 4):
                target_id = self._memory_id_direct if call_index == 1 else self._memory_id_after_ok
                proposal = ToolProposal(
                    proposal_id=f"proposal-{call_index}",
                    capability_id="personal.memory.propose",
                    capability_version="1.0.0",
                    action_id="propose",
                    arguments={
                        "operation": "create",
                        "memory_id": target_id,
                        "type_id": "preference",
                        "type_version": 1,
                        "payload": {"topic": "阅读偏好", "preference": "短篇科幻"},
                        "source_refs": ["model-forged-source"],
                        "evidence_refs": ["model-forged-evidence"],
                        "applicability": {},
                        "expected_version": 0,
                    },
                )
                yield ModelToolCallBlockClosed(
                    model_call_id=request.model_call_id,
                    proposal_index=0,
                    provider_tool_id=proposal.proposal_id,
                    ordered_offset=1,
                )
                yield ToolProposalReady(
                    model_call_id=request.model_call_id,
                    proposal_index=0,
                    proposal=proposal,
                    provider_tool_id=proposal.proposal_id,
                    ordered_offset=2,
                )
                yield ModelCompleted(
                    model_call_id=request.model_call_id,
                    response=ModelResponse(
                        model_call_id=request.model_call_id,
                        provider_id="item3-http-scripted",
                        model_id="scripted-v1",
                        decision=ModelDecision(kind=DecisionKind.INVOKE, proposals=(proposal,)),
                        finish_reason=FinishReason.TOOL_PROPOSALS,
                    ),
                    ordered_offset=3,
                )
                self.proposal_done.set()
                return

            content = (
                "已记住你喜欢短篇科幻。"
                if call_index == 2
                else "未保存，请明确说请记住或开启即时学习。"
                if call_index == 5
                else "我记得你喜欢短篇科幻。"
            )
            yield ModelCompleted(
                model_call_id=request.model_call_id,
                response=ModelResponse(
                    model_call_id=request.model_call_id,
                    provider_id="item3-http-scripted",
                    model_id="scripted-v1",
                    decision=ModelDecision(
                        kind=DecisionKind.FINAL,
                        final=FinalAnswer(disposition=Disposition.ANSWERED, content=content),
                    ),
                    finish_reason=FinishReason.STOP,
                ),
                ordered_offset=1,
            )

    direct_id = "22222222-2222-4222-8222-222222222222"
    denied_id = "33333333-3333-4333-8333-333333333333"
    model = _Item3ScriptedModel(direct_id, denied_id)
    app = create_app(
        config=_secure_agent_config(tmp_path / "business.sqlite3"),
        agent_model=model,
    )

    def _poll_run(client, session_id: str, run_id: str, predicate) -> dict[str, Any]:
        deadline = time.monotonic() + 3
        latest: dict[str, Any] = {}
        while time.monotonic() < deadline:
            resp = client.get(f"/api/v2/agent/sessions/{session_id}/runs/{run_id}")
            assert resp.status_code == 200, resp.text
            latest = resp.json()
            if predicate(latest):
                return latest
            time.sleep(0.01)
        raise AssertionError(f"run did not reach expected state: {latest!r}")

    def _approve_and_resume(
        client, session_id: str, run_id: str, key_prefix: str
    ) -> dict[str, Any]:
        assert model.proposal_done.wait(timeout=3), "scripted model did not complete proposal"
        model.proposal_done.clear()
        pending = _poll_run(
            client,
            session_id,
            run_id,
            lambda state: (
                state.get("status") == "waiting_approval"
                and state.get("pending_approval_ref") is not None
            ),
        )
        approval_id = pending["pending_approval_ref"]
        approved = client.post(
            f"/api/v2/agent/sessions/{session_id}/runs/{run_id}/approvals/{approval_id}",
            headers={"Idempotency-Key": f"{key_prefix}-approve"},
            json={
                "schema_version": "1.0",
                "command_id": f"{key_prefix}-approve",
                "expected_state_version": pending["state_version"],
                "decision": "approve",
            },
        )
        if approved.status_code == 409:
            pending = _poll_run(
                client,
                session_id,
                run_id,
                lambda state: (
                    state.get("status") == "waiting_approval"
                    and state.get("state_version", 0) > pending["state_version"]
                ),
            )
            approved = client.post(
                f"/api/v2/agent/sessions/{session_id}/runs/{run_id}/approvals/{approval_id}",
                headers={"Idempotency-Key": f"{key_prefix}-approve-current"},
                json={
                    "schema_version": "1.0",
                    "command_id": f"{key_prefix}-approve-current",
                    "expected_state_version": pending["state_version"],
                    "decision": "approve",
                },
            )
        assert approved.status_code == 200, approved.text
        waiting = client.get(f"/api/v2/agent/sessions/{session_id}/runs/{run_id}").json()
        resumed = client.post(
            f"/api/v2/agent/sessions/{session_id}/runs/{run_id}/resume",
            headers={"Idempotency-Key": f"{key_prefix}-resume"},
            json={
                "schema_version": "1.0",
                "command_id": f"{key_prefix}-resume",
                "expected_state_version": waiting["state_version"],
                "model": _TEST_MODEL_TARGET,
            },
        )
        assert resumed.status_code == 200, resumed.text
        return _poll_run(
            client,
            session_id,
            run_id,
            lambda state: state.get("status") in {"succeeded", "failed", "cancelled"},
        )

    with _client(app) as client:
        setup = client.post(
            "/api/v2/auth/setup",
            headers={"X-Local-Setup-Secret": "test-only-setup-secret"},
            json={"display_name": "Synthetic Item3 Owner"},
        )
        assert setup.status_code == 201, setup.text
        user = setup.json()["user"]
        repository = PersonalRepository(app.state.backend_services.personal_learning.database)

        # Turn off online_enabled AND ensure background learning switches are off.
        settings_resp = client.get("/api/v2/personal/learning-settings")
        assert settings_resp.status_code == 200, settings_resp.text
        settings = settings_resp.json()["settings"]
        updated = client.patch(
            "/api/v2/personal/learning-settings",
            headers={"Idempotency-Key": "item3-disable-all"},
            json={
                "expected_version": settings["version"],
                "changes": {
                    "online_enabled": False,
                    "incremental_enabled": False,
                    "dreaming_enabled": False,
                },
                "informed": False,
            },
        )
        assert updated.status_code == 200, updated.text
        assert updated.json()["settings"]["online_enabled"] is False
        assert updated.json()["settings"]["incremental_enabled"] is False
        assert updated.json()["settings"]["dreaming_enabled"] is False

        # Path 1: Explicit preference "我喜欢短篇科幻，请记住" writes directly via approval.
        session_1 = _create_agent_session(client, "item3-direct-session")
        run_1_resp = client.post(
            f"/api/v2/agent/sessions/{session_1}/runs",
            headers={"Idempotency-Key": "item3-direct-run"},
            json={
                "schema_version": "1.0",
                "client_request_id": "item3-direct-run",
                "input": {"text": "我喜欢短篇科幻，请记住"},
                "model": _TEST_MODEL_TARGET,
            },
        )
        assert run_1_resp.status_code == 202, run_1_resp.text
        run_1_id = run_1_resp.json()["run_id"]
        done_1 = _approve_and_resume(client, session_1, run_1_id, "item3-direct")
        assert done_1["status"] == "succeeded", done_1
        direct_tool_feedback = "\n".join(message.content for message in model.requests[1].messages)
        assert "receipt_id" in direct_tool_feedback
        assert direct_id in direct_tool_feedback
        assert "memory_version" in direct_tool_feedback
        assert "evidence_refs" in direct_tool_feedback

        saved = repository.get_memory(user["tenant_id"], user["user_id"], direct_id)
        assert saved is not None
        assert saved.assertion_origin == "user_statement"
        assert saved.payload == {"topic": "阅读偏好", "preference": "短篇科幻"}
        assert saved.source_refs and "model-forged-source" not in saved.source_refs
        assert saved.evidence_refs and "model-forged-evidence" not in saved.evidence_refs

        # Memory management API readback: shows under preferences, not model-inferred learning.
        prefs_resp = client.get("/api/v2/personal/memories", params={"type_id": "preference"})
        assert prefs_resp.status_code == 200, prefs_resp.text
        pref_items = prefs_resp.json()["items"]
        assert any(
            item["memory_id"] == direct_id
            and item["assertion_origin"] == "user_statement"
            and item["payload"]["preference"] == "短篇科幻"
            for item in pref_items
        )
        learning_resp = client.get("/api/v2/personal/learning-memories")
        assert learning_resp.status_code == 200, learning_resp.text
        assert all(item["memory_id"] != direct_id for item in learning_resp.json()["items"])

        # New session readback: injected into model context even with online/background off.
        session_2 = _create_agent_session(client, "item3-readback-session")
        run_2_resp = client.post(
            f"/api/v2/agent/sessions/{session_2}/runs",
            headers={"Idempotency-Key": "item3-readback-run"},
            json={
                "schema_version": "1.0",
                "client_request_id": "item3-readback-run",
                "input": {"text": "推荐什么类型的故事？"},
                "model": _TEST_MODEL_TARGET,
            },
        )
        assert run_2_resp.status_code == 202, run_2_resp.text
        _poll_run(
            client,
            session_2,
            run_2_resp.json()["run_id"],
            lambda state: state.get("status") == "succeeded",
        )
        readback_input = "\n".join(message.content for message in model.requests[2].messages)
        assert "短篇科幻" in readback_input

        # Path 2: Follow-up containing only "好的" MUST NOT grant write authority.
        run_3_resp = client.post(
            f"/api/v2/agent/sessions/{session_1}/runs",
            headers={"Idempotency-Key": "item3-ok-only-run"},
            json={
                "schema_version": "1.0",
                "client_request_id": "item3-ok-only-run",
                "input": {"text": "好的"},
                "model": _TEST_MODEL_TARGET,
            },
        )
        assert run_3_resp.status_code == 202, run_3_resp.text
        done_3 = _approve_and_resume(
            client, session_1, run_3_resp.json()["run_id"], "item3-ok-only"
        )
        assert done_3["status"] == "succeeded", done_3
        assert repository.get_memory(user["tenant_id"], user["user_id"], denied_id) is None

        # The denial error_code MUST reach the model so it can inform the user it was not saved.
        assert len(model.requests) == 5
        tool_feedback = "\n".join(message.content for message in model.requests[4].messages)
        assert "online_learning_disabled_explicit_intent_required" in tool_feedback
