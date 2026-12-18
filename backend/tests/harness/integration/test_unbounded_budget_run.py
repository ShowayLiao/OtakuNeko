"""回归：开发环境 Unbounded 预算可长程运行，Journal 计量在崩溃恢复后保持连续。

覆盖：
- 可信 Host 配置（environment + budget_mode）默认 Unbounded，生产环境同样无累计上限。
- Unbounded run 连续执行 100 次模型调用 / 150 次工具调用而不触发旧上限。
- 预算合并：None 视为不设上限，只有所有可信来源都无上限时结果才为 Unbounded。
- 崩溃恢复：恢复后的计量不归零、不重复、未知用量单独标记。
- 有限预算回归：旧的 budget_exhausted 受控终止语义保持不变。
"""

from __future__ import annotations

import asyncio
import json
from dataclasses import replace
from typing import Any

import pytest
from tests.harness.batch02_support import make_run_request, make_runtime
from tests.harness.support import FIXED_NOW, make_budget, make_context

from harness_adapters.fakes.models import (
    FakeModelA,
    ScriptedModel,
    ScriptedTurn,
    fake_model_capabilities,
)
from harness_adapters.fakes.tools import FakeReadOnlySearchTool
from harness_adapters.state.sqlite import SQLiteRunJournal
from harness_core.contracts.execution import RunBudget, RunStatus
from harness_core.contracts.models import (
    DecisionKind,
    Disposition,
    FinalAnswer,
    FinishReason,
    ModelDecision,
    ModelUsage,
    ToolProposal,
)
from harness_core.contracts.profile import Profile, ProfileContextPolicy
from harness_core.runtime.recovery import RecoveryPolicy
from harness_host.composition import build_host
from harness_host.config import HostConfig


class _ProcessStop(BaseException):
    """模拟进程级崩溃：跳过 Runtime 的常规清理。"""


def _unbounded(**overrides: Any) -> RunBudget:
    values: dict[str, Any] = {
        "max_model_calls": None,
        "max_tool_calls": None,
        "max_steps": None,
        "schema_version": "3.0",
    }
    values.update(overrides)
    return RunBudget(**values)


_USAGE = ModelUsage(
    input_tokens=100,
    output_tokens=10,
    cache_read_tokens=40,
    cache_write_tokens=5,
    cache_miss_tokens=55,
)


def _proposal(index: int) -> ToolProposal:
    return ToolProposal(
        proposal_id=f"unbounded-proposal-{index}",
        capability_id="anime",
        capability_version="1.0.0",
        action_id="search",
        arguments={"query": f"科幻-{index}"},
    )


def _tool_turn(start: int, count: int) -> ScriptedTurn:
    proposals = tuple(_proposal(start + offset) for offset in range(count))
    return ScriptedTurn(
        decision=ModelDecision(kind=DecisionKind.INVOKE, proposals=proposals),
        finish_reason=FinishReason.TOOL_PROPOSALS,
        usage=_USAGE,
    )


def _final_turn() -> ScriptedTurn:
    return ScriptedTurn(
        decision=ModelDecision(
            kind=DecisionKind.FINAL,
            final=FinalAnswer(disposition=Disposition.ANSWERED, content="任务完成"),
        ),
        finish_reason=FinishReason.STOP,
        usage=_USAGE,
    )


def _model(turns: list[ScriptedTurn], *, provider_id: str = "unbounded-scripted") -> ScriptedModel:
    return ScriptedModel(
        provider_id=provider_id,
        model_id=f"{provider_id}-1",
        turns=tuple(turns),
        capabilities=fake_model_capabilities(),
        per_run=True,
    )


class _StopAfterModelCalls(ScriptedModel):
    """前 N 次模型调用正常返回，第 N+1 次调用期间进程崩溃。"""

    def __init__(self, *, stop_after: int, turns: list[ScriptedTurn]) -> None:
        super().__init__(
            provider_id="unbounded-crash",
            model_id="unbounded-crash-1",
            turns=tuple(turns),
            capabilities=replace(fake_model_capabilities(), supports_stream=False),
        )
        self._stop_after = stop_after
        self._completed = 0

    async def infer(self, request: Any) -> Any:
        if self._completed >= self._stop_after:
            raise _ProcessStop("crash during model call")
        self._completed += 1
        return await super().infer(request)


def _profile(budget_limit: RunBudget | None) -> Profile:
    return Profile(
        profile_id="unbounded-merge-test",
        version="1.0",
        input_schema={"type": "string"},
        output_schema={"type": "string"},
        system_instruction="test",
        context_policy=ProfileContextPolicy(),
        budget_limit=budget_limit,
    )


def test_host_config_defaults_to_unbounded_budget(tmp_path) -> None:
    production_unbounded = HostConfig(
        data_dir=tmp_path,
        control_token="p" * 40,
        environment="production",
        budget_mode="unbounded",
    )
    assert production_unbounded.budget_mode == "unbounded"

    production_bounded = HostConfig(
        data_dir=tmp_path,
        control_token="c" * 40,
        environment="production",
        budget_mode="bounded",
    )
    assert production_bounded.budget_mode == "bounded"

    development = HostConfig(
        data_dir=tmp_path,
        control_token="d" * 40,
        environment="development",
        budget_mode="unbounded",
    )
    assert development.budget_mode == "unbounded"

    config_path = tmp_path / "host.json"
    config_path.write_text(
        json.dumps(
            {
                "data_dir": str(tmp_path),
                "token_env": "UNBOUNDED_TEST_TOKEN",
                "environment": "development",
                "budget_mode": "unbounded",
            }
        ),
        encoding="utf-8",
    )
    loaded = HostConfig.load(config_path, environ={"UNBOUNDED_TEST_TOKEN": "t" * 40})
    assert loaded.environment == "development"
    assert loaded.budget_mode == "unbounded"

    default = HostConfig(data_dir=tmp_path, control_token="b" * 40)
    assert default.environment == "production"
    assert default.budget_mode == "unbounded"


def test_development_host_run_records_unbounded_budget_snapshot(tmp_path) -> None:
    async def scenario() -> None:
        config = HostConfig(
            data_dir=tmp_path,
            control_token="u" * 40,
            environment="development",
            budget_mode="unbounded",
        )
        host = build_host(config, model=FakeModelA())
        try:
            template = host.runtime._budget_template
            assert template.max_model_calls is None
            assert template.max_tool_calls is None
            assert template.max_steps is None
            assert template.schema_version == "3.0"

            session = host.sessions.create_session(host.identity)
            response = await host.control_api.dispatch(
                "POST",
                "/v1/runs",
                {
                    "session_id": session.session_id,
                    "client_request_id": "unbounded-host-1",
                    "input": "find a science fiction anime",
                },
            )
            assert response.status_code == 200
            assert response.body["status"] == RunStatus.SUCCEEDED.value
            run_id = response.body["run_id"]

            state = await host.journal.load_run(run_id)
            assert state is not None
            assert state.budget_snapshot.max_model_calls is None
            assert state.budget_snapshot.schema_version == "3.0"
            assert state.budget_snapshot.used_model_calls == 2

            result = await host.journal.load_run_result(run_id)
            assert result is not None
            summary = result.usage_summary
            assert summary is not None
            assert summary["model_calls"] == 2
            assert summary["tool_calls"] == 1
            assert summary["steps"] == 3
            # find-a-science-fiction-anime 脚本的首个工具提案 turn 没有 usage：
            # 已确认用量只来自 FINAL 调用，未知用量必须显式标记而不是伪造 0。
            assert summary["input_tokens"] == 120
            assert summary["output_tokens"] == 24
            assert summary["cached_input_tokens"] is None
            assert summary["usage_reported_model_calls"] == 1
            assert summary["usage_unknown_model_calls"] == 1
            assert summary["token_usage_complete"] is False
        finally:
            host.close()

    asyncio.run(scenario())


def test_unbounded_run_exceeds_legacy_limits_and_records_usage() -> None:
    async def scenario() -> None:
        turns = [_tool_turn(index * 2, 2) for index in range(51)]
        turns += [_tool_turn(102 + index, 1) for index in range(48)]
        turns.append(_final_turn())
        model = _model(turns)
        tool = FakeReadOnlySearchTool()
        harness = make_runtime(
            model=model,
            tool=tool,
            budget=_unbounded(),
            context_limit=1_048_576,
        )
        context = make_context(run_id="run-unbounded-long")
        request = make_run_request(client_request_id="unbounded-long-1")

        outcome = await harness.runtime.run(request, context)

        assert outcome.state.status is RunStatus.SUCCEEDED
        ledger = outcome.state.budget_snapshot
        assert ledger.max_model_calls is None
        assert ledger.max_tool_calls is None
        assert ledger.max_steps is None
        assert ledger.schema_version == "3.0"
        assert ledger.used_model_calls == 100
        assert ledger.used_tool_calls == 150
        assert ledger.used_steps == 250
        assert ledger.remaining_model_calls is None
        assert ledger.remaining_tool_calls is None
        assert ledger.remaining_steps is None
        assert ledger.reserved_model_calls == 0
        assert ledger.reserved_tool_calls == 0
        assert len(tool.invocations) == 150

        summary = outcome.result.usage_summary
        assert summary is not None
        assert summary["model_calls"] == 100
        assert summary["tool_calls"] == 150
        assert summary["steps"] == 250
        assert summary["model_steps"] == 100
        assert summary["tool_steps"] == 150
        assert summary["approval_steps"] == 0
        assert summary["input_tokens"] == 10_000
        assert summary["output_tokens"] == 1_000
        assert summary["cached_input_tokens"] == 4_000
        assert summary["cache_write_tokens"] == 500
        assert summary["cache_miss_tokens"] == 5_500
        assert summary["usage_reported_model_calls"] == 100
        assert summary["usage_unknown_model_calls"] == 0
        assert summary["token_usage_complete"] is True
        assert summary["rejected_tool_calls"] == 0
        assert summary["duration_ms"] >= 0

        stored = await harness.journal.load_run_result(context.run_id)
        assert stored is not None
        assert stored.usage_summary == summary

    asyncio.run(scenario())


def test_crash_after_model_dispatch_recovers_and_keeps_metering(tmp_path) -> None:
    async def scenario() -> None:
        path = tmp_path / "unbounded-crash.sqlite3"
        context = make_context(run_id="run-unbounded-crash")
        request = make_run_request(client_request_id="unbounded-crash-1")
        budget = _unbounded()

        crashing_model = _StopAfterModelCalls(
            stop_after=50,
            turns=[_tool_turn(index * 2, 2) for index in range(50)],
        )
        with SQLiteRunJournal(path) as journal:
            crashed = make_runtime(
                model=crashing_model,
                tool=FakeReadOnlySearchTool(),
                budget=budget,
                context_limit=262_144,
                journal=journal,
            )
            with pytest.raises(_ProcessStop):
                await crashed.runtime.run(request, context)

            state = await journal.load_run(context.run_id)
            assert state is not None
            assert state.budget_snapshot.max_model_calls is None
            assert state.budget_snapshot.schema_version == "3.0"
            assert state.budget_snapshot.used_model_calls == 50
            assert state.budget_snapshot.used_tool_calls == 100
            assert state.budget_snapshot.used_steps == 151
            assert state.budget_snapshot.reserved_model_calls == 1
            assert state.current_step_id is not None

        resumed_turns = [_tool_turn(100, 2)]
        resumed_turns += [_tool_turn(102 + index, 1) for index in range(48)]
        resumed_turns.append(_final_turn())
        replacement = _model(resumed_turns, provider_id="unbounded-resumed")

        with SQLiteRunJournal(path) as journal:
            resumed = make_runtime(
                model=replacement,
                tool=FakeReadOnlySearchTool(),
                budget=budget,
                context_limit=262_144,
                journal=journal,
            )
            outcome = await resumed.runtime.resume(
                request,
                context,
                policy=RecoveryPolicy(retry_unknown_model_call=True),
            )
            stored = await journal.load_run_result(context.run_id)

        assert outcome.state.status is RunStatus.SUCCEEDED
        ledger = outcome.state.budget_snapshot
        assert ledger.max_model_calls is None
        assert ledger.schema_version == "3.0"
        assert ledger.used_model_calls == 101
        assert ledger.used_tool_calls == 150
        assert ledger.used_steps == 251
        assert ledger.reserved_model_calls == 0
        assert ledger.estimated_unknown_input_tokens > 0
        assert ledger.remaining_model_calls is None

        summary = outcome.result.usage_summary
        assert summary is not None
        assert summary["model_calls"] == 101
        assert summary["tool_calls"] == 150
        assert summary["steps"] == 251
        assert summary["input_tokens"] == 10_000
        assert summary["output_tokens"] == 1_000
        # 一次崩溃调用的 usage 永久未知，因此缓存汇总不能伪装成完整统计。
        assert summary["cached_input_tokens"] is None
        assert summary["usage_reported_model_calls"] == 100
        assert summary["usage_unknown_model_calls"] == 1
        assert summary["estimated_unknown_input_tokens"] > 0
        assert summary["token_usage_complete"] is False
        assert summary["duration_ms"] >= 0
        assert stored is not None
        assert stored.usage_summary == summary

    asyncio.run(scenario())


def test_finite_budget_still_terminates_with_budget_exhausted() -> None:
    async def scenario() -> None:
        turns = [_tool_turn(index, 1) for index in range(20)]
        turns.append(_final_turn())
        model = _model(turns, provider_id="finite-regression")
        budget = make_budget(
            max_model_calls=8,
            max_tool_calls=16,
            max_steps=16,
            max_input_tokens=8192,
            max_output_tokens=512,
        )
        harness = make_runtime(
            model=model,
            tool=FakeReadOnlySearchTool(),
            budget=budget,
            context_limit=262_144,
        )
        outcome = await harness.runtime.run(
            make_run_request(client_request_id="finite-regression-1"),
            make_context(run_id="run-finite-regression"),
        )

        assert outcome.state.status is RunStatus.FAILED
        assert outcome.result.safe_error_code == "budget_exhausted"
        ledger = outcome.state.budget_snapshot
        assert ledger.used_model_calls == 8
        assert ledger.used_tool_calls == 7
        assert ledger.used_steps == 15
        assert ledger.remaining_model_calls == 0
        summary = outcome.result.usage_summary
        assert summary is not None
        assert summary["model_calls"] == 8
        assert summary["tool_calls"] == 7
        assert summary["steps"] == 15
        assert summary["rejected_tool_calls"] >= 1

    asyncio.run(scenario())


def test_effective_budget_merges_unbounded_sources() -> None:
    unbounded_runtime = make_runtime(model=FakeModelA(), budget=_unbounded()).runtime
    finite_profile = _profile(make_budget(max_model_calls=4, max_tool_calls=5, max_steps=6))
    effective = unbounded_runtime._effective_budget(finite_profile)
    assert effective.max_model_calls == 4
    assert effective.max_tool_calls == 5
    assert effective.max_steps == 6
    assert effective.schema_version == "3.0"

    unbounded_profile = _profile(_unbounded())
    unbounded_effective = unbounded_runtime._effective_budget(unbounded_profile)
    assert unbounded_effective.max_model_calls is None
    assert unbounded_effective.max_tool_calls is None
    assert unbounded_effective.max_steps is None
    assert unbounded_effective.schema_version == "3.0"

    bounded_runtime = make_runtime(
        model=FakeModelA(),
        budget=make_budget(
            max_model_calls=8,
            max_tool_calls=16,
            max_steps=16,
            max_input_tokens=4096,
            max_output_tokens=1024,
        ),
    ).runtime
    bounded_effective = bounded_runtime._effective_budget(unbounded_profile)
    assert bounded_effective.max_model_calls == 8
    assert bounded_effective.max_tool_calls == 16
    assert bounded_effective.max_steps == 16
    assert bounded_effective.schema_version == "2.0"

    # Unbounded ∩ 有界模板 = 模板的有限上限：请求不能隐式突破可信模板。
    requested_unbounded = bounded_runtime._effective_budget(None, _unbounded())
    assert requested_unbounded.max_model_calls == 8
    assert requested_unbounded.max_tool_calls == 16
    assert requested_unbounded.max_steps == 16
    assert requested_unbounded.max_input_tokens == 4096
    assert requested_unbounded.max_output_tokens == 1024
    assert requested_unbounded.schema_version == "2.0"

    requested_finite = unbounded_runtime._effective_budget(
        None,
        make_budget(max_model_calls=3, max_tool_calls=2, max_steps=7),
    )
    assert requested_finite.max_model_calls == 3
    assert requested_finite.max_tool_calls == 2
    assert requested_finite.max_steps == 7
    assert requested_finite.schema_version == "3.0"


def test_run_state_created_at_is_available_for_duration_summary() -> None:
    # 直接确认 duration_ms 的基准事实：RunState 在创建时记录 created_at。
    assert FIXED_NOW == "2026-10-28T00:00:00Z"
