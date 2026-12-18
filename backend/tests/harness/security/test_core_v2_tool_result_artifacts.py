"""C1 安全/验收：大结果原文保留、按引用授权回读、不重放、删除后不可读。"""

from __future__ import annotations

import asyncio
import json
from collections.abc import Mapping
from typing import Any

import pytest
from tests.harness.batch02_support import make_runtime
from tests.harness.support import make_budget

from harness_adapters.fakes.models import (
    ScriptedModel,
    ScriptedTurn,
    fake_model_capabilities,
)
from harness_adapters.state.inmemory import InMemoryToolResultArtifacts
from harness_application.identity import AuthenticatedIdentity
from harness_application.sessions import service as sessions_service
from harness_application.sessions.service import SessionAccessDenied, SessionService
from harness_application.sessions.transcript import InMemoryTranscript
from harness_core.contracts.artifacts import (
    ARTIFACT_MEDIA_TYPE_JSON,
    TOOL_RESULT_READ_CAPABILITY_ID,
)
from harness_core.contracts.codec import digest_json
from harness_core.contracts.execution import ExecutionContext
from harness_core.contracts.models import (
    DecisionKind,
    Disposition,
    FinalAnswer,
    FinishReason,
    ModelDecision,
    ToolProposal,
)
from harness_core.contracts.tools import (
    CapabilityDefinition,
    ConcurrencyClass,
    EffectClass,
    IdempotencyRequirement,
    RetryClass,
    RiskClass,
    ToolErrorCategory,
    ToolInvocation,
    ToolResult,
    ToolStatus,
)
from harness_core.events.observations import Observation

BIG_TEXT = "x" * 100_000

BIG_OUTPUT_CAPABILITY = CapabilityDefinition(
    capability_id="anime.big-search",
    capability_version="1.0.0",
    action_id="search",
    description="Read-only fake that returns an oversized payload.",
    input_schema={
        "type": "object",
        "properties": {"query": {"type": "string", "minLength": 1}},
        "required": ["query"],
        "additionalProperties": False,
    },
    output_schema={"type": "object"},
    effect_class=EffectClass.READ,
    risk_class=RiskClass.LOW,
    permission_requirements=("anime:read",),
    timeout_seconds=5.0,
    retry_class=RetryClass.READ_ONLY_RETRY,
    idempotency_requirement=IdempotencyRequirement.NONE,
    concurrency_class=ConcurrencyClass.PARALLEL_SAFE,
    output_bounds=1024,
)


class _BigOutputTool:
    def __init__(self) -> None:
        self.invocations: list[ToolInvocation] = []

    async def invoke(
        self,
        invocation: ToolInvocation,
        context: ExecutionContext,
    ) -> ToolResult:
        self.invocations.append(invocation)
        return ToolResult(
            invocation_id=invocation.invocation_id,
            status=ToolStatus.SUCCEEDED,
            attempt=invocation.attempt,
            output={"text": BIG_TEXT},
            latency_ms=1,
        )


class _ChangingReadTool:
    """每次调用都返回不同内容：用于证明回读不会再次调用工具。"""

    def __init__(self) -> None:
        self.invocations: list[ToolInvocation] = []

    async def invoke(
        self,
        invocation: ToolInvocation,
        context: ExecutionContext,
    ) -> ToolResult:
        self.invocations.append(invocation)
        return ToolResult(
            invocation_id=invocation.invocation_id,
            status=ToolStatus.SUCCEEDED,
            attempt=invocation.attempt,
            output={"call": len(self.invocations)},
            latency_ms=1,
        )


def _identity(
    *,
    principal_id: str = "user-1",
    tenant_id: str = "tenant-1",
    capability_allowlist: frozenset[str] = frozenset({BIG_OUTPUT_CAPABILITY.capability_id}),
) -> AuthenticatedIdentity:
    return AuthenticatedIdentity(
        principal_id=principal_id,
        principal_kind="user",
        tenant_id=tenant_id,
        roles=frozenset({"user"}),
        scopes=frozenset({"session:read", "anime:read"}),
        capability_allowlist=capability_allowlist,
        policy_version="policy-1",
    )


def _context(
    identity: AuthenticatedIdentity,
    *,
    session_id: str,
    run_id: str = "read-run",
) -> ExecutionContext:
    return identity.execution_context(
        run_id=run_id,
        trace_id="read-trace",
        session_id=session_id,
    )


def _turn(content: str) -> ScriptedTurn:
    return ScriptedTurn(
        decision=ModelDecision(
            kind=DecisionKind.FINAL,
            final=FinalAnswer(disposition=Disposition.ANSWERED, content=content),
        ),
        finish_reason=FinishReason.STOP,
    )


def _invoke_turn(
    *,
    capability_id: str,
    action_id: str,
    arguments: Mapping[str, Any],
) -> ScriptedTurn:
    return ScriptedTurn(
        decision=ModelDecision(
            kind=DecisionKind.INVOKE,
            proposals=(
                ToolProposal(
                    proposal_id="artifact-proposal",
                    capability_id=capability_id,
                    capability_version="1.0.0",
                    action_id=action_id,
                    arguments=dict(arguments),
                ),
            ),
        ),
        finish_reason=FinishReason.TOOL_PROPOSALS,
    )


def test_oversized_result_is_retained_as_artifact_and_paged_back_authorized() -> None:
    async def scenario() -> None:
        tool = _BigOutputTool()
        store = InMemoryToolResultArtifacts()
        model = ScriptedModel(
            provider_id="c1-fake",
            model_id="oversized-script",
            turns=(
                _invoke_turn(
                    capability_id=BIG_OUTPUT_CAPABILITY.capability_id,
                    action_id="search",
                    arguments={"query": "anything"},
                ),
                _turn("I referenced the stored result."),
            ),
            capabilities=fake_model_capabilities(),
        )
        runtime = make_runtime(
            model=model,
            definitions=(BIG_OUTPUT_CAPABILITY,),
            tool=tool,
            budget=make_budget(max_model_calls=3, max_input_tokens=20_000),
            artifact_store=store,
        )
        transcript = InMemoryTranscript()
        service = SessionService(
            runtime=runtime.runtime,
            journal=runtime.journal,
            transcript=transcript,
            artifacts=store,
        )
        identity = _identity()
        session = service.create_session(identity)
        outcome = await service.run(
            identity,
            _request(session.session_id, "return the oversized payload"),
        )
        assert outcome.state.status.value == "succeeded"
        assert len(tool.invocations) == 1
        invocation = tool.invocations[0]

        stored_result = await runtime.journal.load_result(invocation.invocation_id)
        assert stored_result is not None
        assert stored_result.status is ToolStatus.FAILED
        assert stored_result.error_code == "output_too_large"
        assert stored_result.artifact_ref is not None
        assert stored_result.artifact_bytes is not None
        assert stored_result.artifact_preview is not None

        observed = [
            block
            for block in outcome.snapshots[1].blocks
            if block.source.kind.value == "tool_result"
        ]
        assert len(observed) == 1
        content = observed[0].content
        assert stored_result.artifact_ref in content
        assert TOOL_RESULT_READ_CAPABILITY_ID in content
        assert BIG_TEXT not in content
        # 模型可见的 Observation 携带稳定引用与受限预览，而不是完整原文。
        observation = Observation.from_journal_result(
            capability_id=invocation.capability_id,
            action_id=invocation.action_id,
            result=stored_result,
        )
        observation_payload = json.loads(observation.content)
        assert observation_payload["artifact"]["ref"] == stored_result.artifact_ref
        assert observation_payload["artifact"]["bytes"] == stored_result.artifact_bytes
        assert observation_payload["artifact"]["preview"] == stored_result.artifact_preview
        assert observation_payload["artifact"]["read_with"] == TOOL_RESULT_READ_CAPABILITY_ID
        assert BIG_TEXT not in observation.content

        stored = await store.load(
            stored_result.artifact_ref,
            tenant_id=identity.tenant_id,
            principal_id=identity.owner_ref,
        )
        assert stored is not None
        assert stored.media_type == ARTIFACT_MEDIA_TYPE_JSON
        assert stored.capture_reason == "output_too_large"
        assert stored.byte_size > 100_000
        assert stored.run_id == invocation.run_id

        context = _context(identity, session_id=session.session_id)
        first = await service.read_tool_result(
            context,
            invocation_id=invocation.invocation_id,
            offset=0,
            limit=4000,
        )
        assert first is not None
        assert first["source"] == "artifact"
        assert first["artifact_ref"] == stored_result.artifact_ref
        assert first["total_bytes"] == stored.byte_size
        assert first["total_chars"] == len(stored.content)
        assert first["offset"] == 0
        assert first["next_offset"] == 4000
        assert len(first["text"]) == 4000
        assert first["content_digest"] == digest_json(stored.content)

        chunks: list[str] = []
        offset = 0
        while offset < first["total_chars"]:
            page = await service.read_tool_result(
                context,
                invocation_id=invocation.invocation_id,
                offset=offset,
                limit=4000,
            )
            assert page is not None
            chunks.append(page["text"])
            offset = page["next_offset"] if page["next_offset"] is not None else page["total_chars"]
        assert "".join(chunks) == stored.content
        assert json.loads("".join(chunks))["text"] == BIG_TEXT
        # 回读只读存储，不重跑工具。
        assert len(tool.invocations) == 1

        tail = await service.read_tool_result(
            context,
            invocation_id=invocation.invocation_id,
            offset=first["total_chars"] - 8,
            limit=4000,
        )
        assert tail is not None
        assert tail["next_offset"] is None
        assert tail["text"].endswith('"}')

        unknown = await service.read_tool_result(
            context,
            invocation_id="missing-invocation",
            offset=0,
            limit=100,
        )
        assert unknown is None

        with pytest.raises(SessionAccessDenied):
            await service.read_tool_result(
                _context(_identity(tenant_id="tenant-2"), session_id=session.session_id),
                invocation_id=invocation.invocation_id,
                offset=0,
                limit=100,
            )
        with pytest.raises(SessionAccessDenied):
            await service.read_tool_result(
                _context(_identity(principal_id="user-2"), session_id=session.session_id),
                invocation_id=invocation.invocation_id,
                offset=0,
                limit=100,
            )
        other_session = service.create_session(identity)
        with pytest.raises(SessionAccessDenied):
            await service.read_tool_result(
                _context(identity, session_id=other_session.session_id),
                invocation_id=invocation.invocation_id,
                offset=0,
                limit=100,
            )

        store.bind_run(invocation.run_id, session_id=session.session_id)
        await service.delete_session(identity, session.session_id)
        assert (
            await store.load(
                stored_result.artifact_ref,
                tenant_id=identity.tenant_id,
                principal_id=identity.owner_ref,
            )
        ) is None
        with pytest.raises(SessionAccessDenied):
            await service.read_tool_result(
                context,
                invocation_id=invocation.invocation_id,
                offset=0,
                limit=100,
            )

    asyncio.run(scenario())


def test_journal_result_read_returns_payload_without_rerunning_tool() -> None:
    async def scenario() -> None:
        tool = _ChangingReadTool()
        capability = _read_capability()
        model = ScriptedModel(
            provider_id="c1-fake",
            model_id="journal-read-script",
            turns=(
                _invoke_turn(
                    capability_id=capability.capability_id,
                    action_id="search",
                    arguments={"query": "anything"},
                ),
                _turn("read it back"),
            ),
            capabilities=fake_model_capabilities(),
        )
        runtime = make_runtime(model=model, definitions=(capability,), tool=tool)
        service = SessionService(
            runtime=runtime.runtime,
            journal=runtime.journal,
            transcript=InMemoryTranscript(),
        )
        identity = _identity(capability_allowlist=frozenset({capability.capability_id}))
        session = service.create_session(identity)
        outcome = await service.run(identity, _request(session.session_id, "read it back"))
        assert outcome.state.status.value == "succeeded"
        assert len(tool.invocations) == 1
        invocation = tool.invocations[0]

        context = _context(identity, session_id=session.session_id)
        page = await service.read_tool_result(
            context,
            invocation_id=invocation.invocation_id,
            offset=0,
            limit=4000,
        )
        assert page is not None
        assert page["source"] == "journal"
        assert page["artifact_ref"] is None
        payload = json.loads(page["text"])
        assert payload == {"status": "succeeded", "output": {"call": 1}}
        assert page["content_digest"] == digest_json(page["text"])
        assert len(tool.invocations) == 1

    asyncio.run(scenario())


def test_write_receipt_text_can_be_reconstructed_without_side_effects() -> None:
    result = ToolResult(
        invocation_id="write-invocation",
        status=ToolStatus.SUCCEEDED,
        output={"effect_id": "effect-1", "applied": True},
        latency_ms=1,
    )
    text = sessions_service._journal_result_text(result)
    assert json.loads(text) == {
        "status": "succeeded",
        "output": {"effect_id": "effect-1", "applied": True},
    }
    failed = ToolResult(
        invocation_id="write-invocation",
        status=ToolStatus.UNKNOWN_OUTCOME,
        error_category=ToolErrorCategory.UNKNOWN_OUTCOME,
        error_code="effect_outcome_uncertain",
    )
    assert json.loads(sessions_service._journal_result_text(failed))["status"] == "unknown_outcome"


def _request(session_id: str, text: str):
    from harness_core.contracts.execution import RunRequest, UserInput

    return RunRequest(
        session_id=session_id,
        input=UserInput(text=text, input_ref="c1-input"),
        agent_profile_ref="c1-test",
        client_request_id=f"c1-request-{session_id}",
    )


def _read_capability() -> CapabilityDefinition:
    return CapabilityDefinition(
        capability_id="anime.journal-read",
        capability_version="1.0.0",
        action_id="search",
        description="Read-only fake with a changing payload.",
        input_schema={
            "type": "object",
            "properties": {"query": {"type": "string", "minLength": 1}},
            "required": ["query"],
            "additionalProperties": False,
        },
        output_schema={"type": "object"},
        effect_class=EffectClass.READ,
        risk_class=RiskClass.LOW,
        permission_requirements=("anime:read",),
        timeout_seconds=5.0,
        retry_class=RetryClass.READ_ONLY_RETRY,
        idempotency_requirement=IdempotencyRequirement.NONE,
        concurrency_class=ConcurrencyClass.PARALLEL_SAFE,
    )


__all__ = [
    "BIG_OUTPUT_CAPABILITY",
    "BIG_TEXT",
]
