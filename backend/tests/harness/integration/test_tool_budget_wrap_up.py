"""回归：工具额度接近/耗尽时必须给模型留最后一次收尾调用。

覆盖契约 docs/contracts/tool-execution-continuation-proposal.md §3 的两种受控停止：

1. 工具准入把最后 1 个 Step 留给收尾模型调用：剩余 Step 为 1 时新提案按
   REJECTED/budget_exhausted 提交，模型收到 final_answer_reserved 的受信提示后
   直接给出最终答复，Run 正常 succeeded。
2. 结清后已不可能再发起模型调用时（remaining_steps<=0），Run 以
   failed/budget_exhausted 受控停止，不再让 Loop 提下一次模型调用。
"""

from __future__ import annotations

import asyncio
from collections.abc import AsyncIterator, Sequence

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

_CONTEXT_LIMIT = 65_536


def _proposal(model_index: int, proposal_index: int) -> ToolProposal:
    return ToolProposal(
        proposal_id=f"proposal-{model_index}-{proposal_index}",
        capability_id="anime",
        capability_version="1.0.0",
        action_id="search",
        arguments={"query": f"科幻-{model_index}-{proposal_index}"},
    )


class _ScriptedProposalModel:
    """按脚本每轮返回固定数量的工具提案；批次耗尽后返回最终答复。"""

    capabilities = fake_model_capabilities()

    def __init__(self, batches: Sequence[Sequence[int]]) -> None:
        self._batches = tuple(tuple(batch) for batch in batches)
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
        model_index = len(self.requests) - 1
        if model_index >= len(self._batches):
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

        proposals = tuple(
            _proposal(model_index, proposal_index) for proposal_index in self._batches[model_index]
        )
        offset = 1
        for proposal_index, proposal in enumerate(proposals):
            yield ModelToolCallBlockClosed(
                model_call_id=request.model_call_id,
                proposal_index=proposal_index,
                provider_tool_id=proposal.proposal_id,
                ordered_offset=offset,
            )
            offset += 1
            yield ToolProposalReady(
                model_call_id=request.model_call_id,
                proposal_index=proposal_index,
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


def _service(
    model: _ScriptedProposalModel,
    tool: FakeReadOnlySearchTool,
    *,
    max_model_calls: int,
    max_tool_calls: int,
    max_steps: int,
) -> SessionService:
    harness = make_runtime(
        model=model,
        tool=tool,
        budget=make_budget(
            max_model_calls=max_model_calls,
            max_tool_calls=max_tool_calls,
            max_steps=max_steps,
            max_input_tokens=100_000,
            max_output_tokens=10_000,
        ),
        context_limit=_CONTEXT_LIMIT,
    )
    ids = iter(range(1, 1000))
    return SessionService(
        runtime=harness.runtime,
        journal=harness.journal,
        id_factory=lambda prefix: f"{prefix}-{next(ids)}",
        clock=lambda: FIXED_NOW,
    )


def _message_text(request: ModelRequest) -> str:
    return "\n".join(message.content for message in request.messages)


def _rejections(outcome) -> list[dict]:  # type: ignore[no-untyped-def]
    return [
        event.payload
        for event in outcome.events
        if event.event_type == EventType.TOOL_FAILED.value
        and event.payload.get("status") == ToolStatus.REJECTED.value
    ]


def test_wrap_up_model_call_runs_after_tool_quota_blocked() -> None:
    async def scenario() -> None:
        # 第 1 轮 3 提案（Step 1+3=4），第 2 轮 3 提案全部被拒（只剩 1 Step），
        # 第 3 轮收尾答复。Step 上限 6。
        model = _ScriptedProposalModel(((0, 1, 2), (0, 1, 2)))
        tool = FakeReadOnlySearchTool()
        service = _service(model, tool, max_model_calls=4, max_tool_calls=10, max_steps=6)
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
        assert len(model.requests) == 3
        assert len(tool.invocations) == 3
        assert len(_rejections(outcome)) == 3
        assert all(
            payload["error_code"] == "budget_exhausted" and payload["error_category"] == "budget"
            for payload in _rejections(outcome)
        )
        assert (
            sum(1 for event in outcome.events if event.event_type == EventType.TOOL_INTENT.value)
            == 3
        )

        # 首轮预算充足，不注入收尾提示。
        assert "Runtime budget status" not in _message_text(model.requests[0])
        # 最后一次允许的模型调用收到 final_answer_reserved 受信提示。
        assert "final opportunity to answer" in _message_text(model.requests[-1])
        assert outcome.snapshots[-1].build_metadata["run_budget"] == {
            "remaining_model_calls": 2,
            "remaining_tool_calls": 7,
            "remaining_steps": 1,
            "final_answer_reserved": True,
        }

    asyncio.run(scenario())


def test_budget_blocked_without_model_headroom_stops_with_failed() -> None:
    async def scenario() -> None:
        # Step 上限 5：第 1 轮用掉 4（1 模型 + 3 工具），第 2 轮模型调用用掉最后
        # 1 Step 后提案被拒且无 Step 可再调用模型，直接 failed/budget_exhausted。
        model = _ScriptedProposalModel(((0, 1, 2), (0, 1, 2)))
        tool = FakeReadOnlySearchTool()
        service = _service(model, tool, max_model_calls=4, max_tool_calls=10, max_steps=5)
        identity = _identity()
        session = service.create_session(identity)

        outcome = await asyncio.wait_for(
            service.run(
                identity,
                make_run_request(session_id=session.session_id, text="查三部科幻动画"),
            ),
            timeout=5,
        )

        assert outcome.state.status is RunStatus.FAILED, [
            (event.event_type, event.payload) for event in outcome.events
        ]
        assert outcome.result is not None
        assert outcome.result.safe_error_code == "budget_exhausted"
        assert len(model.requests) == 2
        assert len(tool.invocations) == 3
        assert len(_rejections(outcome)) == 3
        assert "final opportunity to answer" in _message_text(model.requests[-1])
        assert outcome.snapshots[-1].build_metadata["run_budget"] == {
            "remaining_model_calls": 3,
            "remaining_tool_calls": 7,
            "remaining_steps": 1,
            "final_answer_reserved": True,
        }

    asyncio.run(scenario())
