"""回归：流式提案中途耗尽工具预算时，run 必须以「未执行结果」收尾而不是永久卡住。

历史缺陷：预算耗尽时 `_StreamToolBudgetExhausted` 在主循环里被吞掉（不写任何事件），
随后在收尾 drain 中再次抛出并逃出 `_run_stream_loop`，run 永久停留在 running。
"""

from __future__ import annotations

import asyncio
from collections.abc import AsyncIterator

from tests.harness.batch02_support import make_run_request, make_runtime
from tests.harness.support import FIXED_NOW, make_budget

from harness_adapters.fakes.models import fake_model_capabilities
from harness_adapters.fakes.tools import FakeReadOnlySearchTool
from harness_application.identity import AuthenticatedIdentity
from harness_application.sessions.service import SessionService
from harness_core.contracts.events import EventType
from harness_core.contracts.execution import RunStatus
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
from harness_core.contracts.tools import ToolStatus


def _proposal(index: int) -> ToolProposal:
    return ToolProposal(
        proposal_id=f"proposal-{index}",
        capability_id="anime",
        capability_version="1.0.0",
        action_id="search",
        arguments={"query": f"科幻-{index}"},
    )


class _ThreeProposalModel:
    """首次调用一次性给出 3 条完整提案，第二次调用直接给最终答复。"""

    capabilities = fake_model_capabilities()

    def __init__(self) -> None:
        self.requests: list[ModelRequest] = []

    async def infer(self, request: ModelRequest) -> ModelResponse:
        raise AssertionError("stream-capable test model must use stream_control")

    async def stream_control(self, request: ModelRequest) -> AsyncIterator[ModelStreamFact]:
        self.requests.append(request)
        yield ModelStreamOpened(
            model_call_id=request.model_call_id,
            provider_id="scripted",
            ordered_offset=0,
        )
        if len(self.requests) > 1:
            final = ModelResponse(
                model_call_id=request.model_call_id,
                provider_id="scripted",
                model_id="scripted-v1",
                decision=ModelDecision(
                    kind=DecisionKind.FINAL,
                    final=FinalAnswer(disposition=Disposition.ANSWERED, content="整理完成"),
                ),
                finish_reason=FinishReason.STOP,
            )
            yield ModelCompleted(
                model_call_id=request.model_call_id,
                response=final,
                ordered_offset=1,
            )
            return

        proposals = tuple(_proposal(index) for index in range(3))
        offset = 1
        for index, proposal in enumerate(proposals):
            yield ModelToolCallBlockClosed(
                model_call_id=request.model_call_id,
                proposal_index=index,
                provider_tool_id=proposal.proposal_id,
                ordered_offset=offset,
            )
            offset += 1
            yield ToolProposalReady(
                model_call_id=request.model_call_id,
                proposal_index=index,
                proposal=proposal,
                provider_tool_id=proposal.proposal_id,
                ordered_offset=offset,
            )
            offset += 1
        response = ModelResponse(
            model_call_id=request.model_call_id,
            provider_id="scripted",
            model_id="scripted-v1",
            decision=ModelDecision(kind=DecisionKind.INVOKE, proposals=proposals),
            finish_reason=FinishReason.TOOL_PROPOSALS,
        )
        yield ModelCompleted(
            model_call_id=request.model_call_id,
            response=response,
            ordered_offset=offset,
        )


def _identity() -> AuthenticatedIdentity:
    return AuthenticatedIdentity(
        principal_id="user-1",
        principal_kind="user",
        tenant_id="tenant-1",
        roles=frozenset({"user"}),
        scopes=frozenset({"anime:read"}),
        capability_allowlist=frozenset({"anime"}),
        policy_version="policy-1",
    )


def _service(model: _ThreeProposalModel, tool: FakeReadOnlySearchTool) -> SessionService:
    harness = make_runtime(
        model=model,
        tool=tool,
        # 收尾提示会进入系统指令；默认 4096 上下文/输入上限下第二轮快照会被
        # 提示本身顶到容量边缘，故放宽到可信提示可容纳的预算。
        budget=make_budget(max_tool_calls=2, max_input_tokens=8192, max_output_tokens=2048),
        context_limit=8192,
    )
    ids = iter(range(1, 1000))
    return SessionService(
        runtime=harness.runtime,
        journal=harness.journal,
        id_factory=lambda prefix: f"{prefix}-{next(ids)}",
        clock=lambda: FIXED_NOW,
    )


def test_streamed_proposal_over_budget_is_rejected_and_run_finishes() -> None:
    async def scenario() -> None:
        model = _ThreeProposalModel()
        tool = FakeReadOnlySearchTool()
        service = _service(model, tool)
        identity = _identity()
        session = service.create_session(identity)

        outcome = await asyncio.wait_for(
            service.run(
                identity,
                make_run_request(session_id=session.session_id, text="查三部科幻动画"),
            ),
            timeout=5,
        )

        assert outcome.state.status is RunStatus.SUCCEEDED, [
            (event.event_type, event.payload) for event in outcome.events
        ]
        assert len(tool.invocations) == 2
        assert len(model.requests) == 2
        rejection_payloads = [
            event.payload
            for event in outcome.events
            if event.event_type == EventType.TOOL_FAILED.value
            and event.payload.get("status") == ToolStatus.REJECTED.value
        ]
        assert len(rejection_payloads) == 1
        assert rejection_payloads[0]["error_code"] == "budget_exhausted"
        assert rejection_payloads[0]["error_category"] == "budget"

        # 收尾模型调用收到受信预算状态：工具额度已满，需基于已有结果收尾。
        notice_text = "\n".join(message.content for message in model.requests[1].messages)
        assert "Runtime budget status (trusted, authoritative" in notice_text
        assert "remaining tool calls: 0" in notice_text
        run_budget = outcome.snapshots[-1].build_metadata["run_budget"]
        assert run_budget == {
            "remaining_model_calls": 3,
            "remaining_tool_calls": 0,
            "remaining_steps": 5,
            "final_answer_reserved": False,
        }

    asyncio.run(scenario())
