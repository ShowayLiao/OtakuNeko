"""记录一次真实 Scripted Run，导出 Harness Runtime Profile trace。

只包装组合层（Journal / Projector / Policy / Executor / Ports / ContextBuilder），
不修改 ``harness_core``。每条记录同时保留：

* 实测调用点（``inspect`` 帧，代码位置来自真实执行栈，不按事件类型推断）；
* 持久化证据（只有 ``commit.accepted`` 覆盖的事件才算 durable）；
* 安全投影后的 payload（敏感键剔除、长文本截断）。
"""

from __future__ import annotations

import argparse
import asyncio
import inspect
import json
import sqlite3
import time
from datetime import UTC, datetime
from pathlib import Path
from typing import Any
from uuid import uuid4

from harness_adapters.fakes.models import (
    ScriptedModel,
    ScriptedTurn,
    fake_model_capabilities,
)
from harness_adapters.fakes.tools import FAKE_SEARCH_CAPABILITY, FakeReadOnlySearchTool
from harness_adapters.state.inmemory import InMemoryRunJournal
from harness_core.context.builder import ContextBuilder
from harness_core.contracts.execution import (
    ExecutionContext,
    RunBudget,
    RunRequest,
    UserInput,
)
from harness_core.contracts.models import (
    DecisionKind,
    Disposition,
    FinalAnswer,
    FinishReason,
    ModelDecision,
    ToolProposal,
)
from harness_core.events.projector import EventProjector
from harness_core.loop.strategy import DefaultLoopStrategy
from harness_core.policy.authorization import PolicyDecision, ToolPolicy
from harness_core.runtime.engine import AgentRuntime
from harness_core.tools.executor import ToolExecutor
from harness_core.tools.registry import StaticCapabilityRegistry

REPO_ROOT = Path(__file__).resolve().parents[2]
PLAYER_TEMPLATE = Path(__file__).with_name("harness_profile_player.html")
SENSITIVE_KEY_FRAGMENTS = ("secret", "password", "authorization", "api_key", "raw_reasoning")
MAX_STRING = 420
MAX_ITEMS = 8


def _val(value: Any) -> str:
    """契约字段可能是 StrEnum，也可能是裸 str；统一取字符串值。"""
    if value is None:
        return "unknown"
    return str(getattr(value, "value", value))


def _now_ms(start: int) -> float:
    return round((time.perf_counter_ns() - start) / 1_000_000, 3)


def _lane_for(module: str) -> str:
    if module.startswith("harness_core.runtime"):
        return "1a"
    if module.startswith("harness_core.loop"):
        return "1b"
    if module.startswith("harness_core.context"):
        return "2"
    if module.startswith("harness_core.tools"):
        return "3"
    if module.startswith("harness_core.policy"):
        return "4"
    if module.startswith(("harness_core.state", "harness_adapters.state")):
        return "5"
    if module.startswith(("harness_adapters", "harness_core.ports")):
        return "6"
    return "7"


def _module_of(filename: str) -> str:
    path = Path(filename)
    try:
        relative = path.resolve().relative_to(REPO_ROOT)
    except ValueError:
        return path.stem
    parts = list(relative.parts)
    if "src" in parts:
        parts = parts[parts.index("src") + 1 :]
    if parts and parts[-1].endswith(".py"):
        parts[-1] = parts[-1][:-3]
    if parts and parts[-1] == "__init__":
        parts = parts[:-1]
    return ".".join(parts)


def _relative(filename: str) -> str:
    path = Path(filename)
    try:
        return path.resolve().relative_to(REPO_ROOT).as_posix()
    except (ValueError, OSError):
        return filename


def _location(frame: Any) -> dict[str, Any] | None:
    display = _relative(frame.f_code.co_filename)
    if not Path(display).is_absolute():
        return {
            "module": _module_of(frame.f_code.co_filename),
            "file": display,
            "line": frame.f_lineno,
            "func": frame.f_code.co_qualname,
        }
    return None


def _caller(skip: int = 0) -> dict[str, Any] | None:
    """取调用帧；帧一旦落到项目外（例如 asyncio 的 Task 边界）就如实返回 None。"""
    frame = inspect.currentframe()
    for _ in range(2 + skip):
        frame = frame.f_back if frame is not None else None
    if frame is None:
        return None
    return _location(frame)


def _frame_of(function: Any) -> dict[str, Any]:
    """用真实函数对象定位调用方：组合结构决定它，不猜行号。"""
    code = function.__code__
    return {
        "module": _module_of(code.co_filename),
        "file": _relative(code.co_filename),
        "line": code.co_firstlineno,
        "func": function.__qualname__,
    }


def scrub(value: Any, depth: int = 0) -> Any:
    if depth > 6:
        return "…"
    if isinstance(value, dict):
        result: dict[str, Any] = {}
        for key, item in value.items():
            lowered = str(key).lower()
            if any(fragment in lowered for fragment in SENSITIVE_KEY_FRAGMENTS):
                result[str(key)] = "«redacted»"
                continue
            result[str(key)] = scrub(item, depth + 1)
        return result
    if isinstance(value, (list, tuple)):
        return [scrub(item, depth + 1) for item in list(value)[:MAX_ITEMS]]
    if isinstance(value, str):
        return value if len(value) <= MAX_STRING else value[:MAX_STRING] + "…"
    if isinstance(value, (bool, int, float)) or value is None:
        return value
    if hasattr(value, "to_dict"):
        return scrub(value.to_dict(), depth + 1)
    return repr(value)[:MAX_STRING]


class Recorder:
    def __init__(self) -> None:
        self.start = time.perf_counter_ns()
        self.records: list[dict[str, Any]] = []
        self.durable_event_ids: set[str] = set()

    def add(
        self,
        kind: str,
        lane: str,
        target: str,
        summary: str,
        *,
        caller: dict[str, Any] | None = None,
        data: Any = None,
        durability: str = "none",
        evidence: str = "measured",
    ) -> dict[str, Any]:
        record = {
            "i": len(self.records),
            "t": _now_ms(self.start),
            "kind": kind,
            "lane": lane,
            "target": target,
            "summary": summary,
            "actor": caller or _caller() or _frame_of(Recorder.add),
            "data": scrub(data) if data is not None else None,
            "durability": durability,
            "evidence": evidence,
        }
        self.records.append(record)
        return record


def _async_caller(function: Any) -> tuple[dict[str, Any], str]:
    """协程被 ``ensure_future`` 包成 Task 后栈会断在 asyncio，退回组合结构定位。"""
    caller = _caller(skip=1)
    if caller is not None:
        return caller, "measured"
    return _frame_of(function), "structural"


class RecordingJournal(InMemoryRunJournal):
    def __init__(self, recorder: Recorder) -> None:
        super().__init__()
        self._recorder = recorder

    async def commit(self, commit: Any) -> Any:  # type: ignore[override]
        recorder = self._recorder
        event_ids = [event.event_id for event in commit.events]
        begin = recorder.add(
            "commit.begin",
            "5",
            "RunJournalPort.commit",
            "⑤ 收到提交：state v"
            f"{commit.expected_state_version}→v{commit.new_state.state_version}"
            f"（{_val(commit.new_state.status)}）",
            caller=_caller(),
            data={
                "expected_state_version": commit.expected_state_version,
                "new_state": commit.new_state.to_dict(),
                "events": [event.to_dict() for event in commit.events],
                "steps": [step.to_dict() for step in commit.steps],
                "invocation_intents": [item.to_dict() for item in commit.invocation_intents],
                "invocation_results": [item.to_dict() for item in commit.invocation_results],
                "has_checkpoint": commit.checkpoint is not None,
                "has_result": commit.run_result is not None,
                "has_final_answer": commit.final_answer is not None,
                "has_approval": commit.approval_request is not None,
            },
            durability="requested",
        )
        try:
            result = await super().commit(commit)
        except Exception as error:
            recorder.add(
                "commit.rejected",
                "5",
                "RunJournalPort.commit",
                f"⑤ 拒绝提交：{type(error).__name__}",
                caller=_caller(),
                data={"error": type(error).__name__, "message": str(error)},
            )
            raise
        recorder.durable_event_ids.update(event_ids)
        begin["data"]["commit_confirmed"] = True
        begin["data"]["committed_event_ids"] = event_ids
        recorder.add(
            "commit.accepted",
            "5",
            "RunJournalPort.commit",
            f"⑤ 落盘确认：{result.events_accepted} 个 durable 事件，"
            f"last_durable_sequence={result.last_durable_sequence}",
            caller=_caller(),
            data=result.to_dict(),
            durability="confirmed",
        )
        return result


class RecordingProjector:
    """事件工厂代理：记录真实调用栈，不解析事件语义。"""

    def __init__(self, inner: EventProjector, recorder: Recorder) -> None:
        self._inner = inner
        self._recorder = recorder

    def __getattr__(self, name: str) -> Any:
        attribute = getattr(self._inner, name)
        if not callable(attribute):
            return attribute
        recorder = self._recorder

        def wrapper(*args: Any, **kwargs: Any) -> Any:
            caller = _caller()
            envelope = attribute(*args, **kwargs)
            lane = _lane_for(str(caller["module"]))
            durability = _val(getattr(envelope, "durability", None))
            recorder.add(
                "event.build",
                lane,
                f"EventProjector.{name}",
                f"构造事件 {_val(getattr(envelope, 'event_type', None))}（{durability}）",
                caller=caller,
                data={"factory": name, "envelope": envelope.to_dict()},
                durability="pending" if durability == "durable_fact" else "ephemeral",
            )
            return envelope

        return wrapper


class RecordingPolicy(ToolPolicy):
    def __init__(self, recorder: Recorder) -> None:
        super().__init__()
        self._recorder = recorder

    def authorize(
        self,
        definition: Any,
        context: ExecutionContext,
        *,
        approved: bool = False,
    ) -> PolicyDecision:
        decision = super().authorize(definition, context, approved=approved)
        verdict = (
            "allow"
            if decision.allowed
            else ("require_approval" if decision.approval_required else "deny")
        )
        suffix = "" if decision.allowed else f"（{decision.reason_code}）"
        self._recorder.add(
            "policy.decide",
            "4",
            f"{definition.capability_id}/{definition.action_id}",
            f"④ 放行决策：{verdict}{suffix}",
            caller=_caller(),
            data={
                "decision": {
                    "allowed": decision.allowed,
                    "reason_code": decision.reason_code,
                    "approval_required": decision.approval_required,
                },
                "capability": {
                    "capability_id": definition.capability_id,
                    "capability_version": definition.capability_version,
                    "action_id": definition.action_id,
                    "effect_class": _val(definition.effect_class),
                    "risk_class": _val(definition.risk_class),
                    "approval_policy_ref": definition.approval_policy_ref,
                    "concurrency_class": _val(definition.concurrency_class),
                },
                "trusted_context": {
                    "principal_id": context.principal_id,
                    "tenant_id": context.tenant_id,
                    "scopes": sorted(context.scopes),
                    "capability_allowlist": sorted(context.capability_allowlist),
                },
            },
        )
        return decision


class RecordingStrategy(DefaultLoopStrategy):
    """Loop 只产出 LoopIntent；不写状态、不执行副作用。"""

    def __init__(self, recorder: Recorder) -> None:
        super().__init__()
        self._recorder = recorder

    def next_intent(self, state: Any) -> Any:
        intent = super().next_intent(state)
        name = type(intent).__name__
        if name == "InvokeTool":
            detail = f"调用工具 {intent.proposal.capability_id}/{intent.proposal.action_id}"
        elif name == "CallModel":
            detail = "请求下一次模型调用"
        elif name == "Finish":
            detail = "判定可以收尾"
        else:
            detail = getattr(intent, "error_code", "未知意图")
        self._recorder.add(
            "loop.intent",
            "1b",
            f"LoopStrategy.next_intent → {name}",
            f"①b 生成意图：{detail}",
            caller=_caller(),
            data={
                "intent_type": name,
                "intent": intent.to_dict() if hasattr(intent, "to_dict") else repr(intent),
                "loop_state": {
                    "model_calls": state.model_calls,
                    "tool_calls": state.tool_calls,
                    "pending_proposals": len(state.pending_proposals),
                    "observations": len(state.observations),
                },
            },
        )
        return intent


class RecordingToolExecutor(ToolExecutor):
    def __init__(self, recorder: Recorder, **kwargs: Any) -> None:
        super().__init__(**kwargs)
        self._recorder = recorder

    def prepare(self, *args: Any, **kwargs: Any) -> Any:
        result = super().prepare(*args, **kwargs)
        invocation = getattr(result, "invocation", None)
        definition = getattr(result, "definition", None)
        if invocation is None:
            summary = f"③ 拒绝调用：{getattr(result, 'reason_code', 'unknown')}"
        elif getattr(result, "requires_approval", False):
            summary = "③ 校验通过：需要审批"
        else:
            summary = "③ 校验通过：直接执行"
        if definition is not None:
            summary += f"（{_val(definition.concurrency_class)} · {_val(definition.risk_class)}）"
        self._recorder.add(
            "tool.prepare",
            "3",
            "ToolExecutor.prepare",
            summary,
            caller=_caller(),
            data={
                "proposal": kwargs.get("proposal"),
                "outcome": type(result).__name__,
                "requires_approval": getattr(result, "requires_approval", None),
                "reason_code": getattr(result, "reason_code", None),
                "capability": None
                if definition is None
                else {
                    "capability_id": definition.capability_id,
                    "capability_version": definition.capability_version,
                    "action_id": definition.action_id,
                    "effect_class": _val(definition.effect_class),
                    "risk_class": _val(definition.risk_class),
                    "concurrency_class": _val(definition.concurrency_class),
                    "idempotency_requirement": _val(definition.idempotency_requirement),
                },
                "invocation": invocation.to_dict() if invocation is not None else None,
            },
        )
        return result

    async def execute(self, *args: Any, **kwargs: Any) -> Any:
        result = await super().execute(*args, **kwargs)
        caller, evidence = _async_caller(AgentRuntime._dispatch_prepared_tool)
        self._recorder.add(
            "tool.execute",
            "3",
            "ToolExecutor.execute",
            f"③ 执行完成：{_val(result.status)}",
            caller=caller,
            evidence=evidence,
            data={"result": result.to_dict()},
            durability="pending",
        )
        return result


def _make_builder(recorder: Recorder, **kwargs: Any) -> ContextBuilder:
    """ContextBuilder 是 frozen dataclass，用闭包注入 recorder，不新增字段。"""

    class _Builder(ContextBuilder):
        def build(self, *args: Any, **kwargs: Any) -> Any:
            snapshot = super().build(*args, **kwargs)
            recorder.add(
                "context.build",
                "2",
                "ContextBuilder.build",
                "② 投影 ContextSnapshot",
                caller=_caller(),
                data={"snapshot": snapshot.to_dict()},
            )
            return snapshot

    return _Builder(**kwargs)


class WrappedModel:
    def __init__(self, inner: Any, recorder: Recorder) -> None:
        self._inner = inner
        self._recorder = recorder

    @property
    def capabilities(self) -> Any:
        return self._inner.capabilities

    async def infer(self, request: Any) -> Any:
        provider = getattr(self._inner, "_provider_id", "model")
        caller, evidence = _async_caller(AgentRuntime._call_model)
        self._recorder.add(
            "outbound.model",
            "6",
            f"{provider}.infer",
            "⑥ 出站模型调用",
            caller=caller,
            evidence=evidence,
            data={"request": request.to_dict() if hasattr(request, "to_dict") else request},
            durability="pending",
        )
        response = await self._inner.infer(request)
        self._recorder.add(
            "outbound.model.result",
            "6",
            f"{provider}.infer",
            "⑥ 模型返回决策",
            caller=caller,
            evidence=evidence,
            data={"response": response.to_dict() if hasattr(response, "to_dict") else response},
            durability="pending",
        )
        return response

    def stream(self, request: Any) -> Any:
        return self._inner.stream(request)

    def __getattr__(self, name: str) -> Any:
        return getattr(self._inner, name)


class WrappedToolPort:
    def __init__(self, inner: Any, recorder: Recorder) -> None:
        self._inner = inner
        self._recorder = recorder

    async def invoke(self, invocation: Any, context: ExecutionContext) -> Any:
        caller, evidence = _async_caller(ToolExecutor.execute)
        self._recorder.add(
            "outbound.tool",
            "6",
            "ToolExecutionPort.invoke",
            "⑥ 出站工具调用（副作用边界）",
            caller=caller,
            evidence=evidence,
            data={
                "invocation": invocation.to_dict(),
                "trusted_identity": {
                    "principal_id": context.principal_id,
                    "tenant_id": context.tenant_id,
                },
            },
            durability="pending",
        )
        result = await self._inner.invoke(invocation, context)
        self._recorder.add(
            "outbound.tool.result",
            "6",
            "ToolExecutionPort.invoke",
            f"⑥ 工具返回：{_val(result.status)}",
            caller=caller,
            evidence=evidence,
            data={"result": result.to_dict()},
            durability="pending",
        )
        return result

    def __getattr__(self, name: str) -> Any:
        return getattr(self._inner, name)


def _scripted_model() -> ScriptedModel:
    search = ScriptedTurn(
        decision=ModelDecision(
            kind=DecisionKind.INVOKE,
            proposals=(
                ToolProposal(
                    proposal_id="proposal-search-1",
                    capability_id="anime",
                    capability_version="1.0.0",
                    action_id="search",
                    arguments={"query": "科幻"},
                ),
            ),
        ),
        finish_reason=FinishReason.TOOL_PROPOSALS,
    )
    final = ScriptedTurn(
        decision=ModelDecision(
            kind=DecisionKind.FINAL,
            final=FinalAnswer(
                disposition=Disposition.ANSWERED,
                content="推荐《星际牛仔》和《攻壳机动队》。",
            ),
        ),
        finish_reason=FinishReason.STOP,
    )
    return ScriptedModel(
        provider_id="offline-scripted",
        model_id="harness-profile-scripted",
        turns=(search, final),
        capabilities=fake_model_capabilities(),
    )


async def record_scenario(*, profile: str) -> dict[str, Any]:
    recorder = Recorder()
    run_id = f"profile-{uuid4().hex[:12]}"
    session_id = f"session-{run_id}"
    journal = RecordingJournal(recorder)
    registry = StaticCapabilityRegistry((FAKE_SEARCH_CAPABILITY,))
    tool = FakeReadOnlySearchTool()
    executor = RecordingToolExecutor(
        recorder,
        registry=registry,
        policy=RecordingPolicy(recorder),
        port=WrappedToolPort(tool, recorder),
    )
    runtime = AgentRuntime(
        journal=journal,
        model=WrappedModel(_scripted_model(), recorder),
        registry=registry,
        tool_executor=executor,
        context_builder=_make_builder(
            recorder,
            system_instruction="回答简洁；需要时调用只读工具。",
            model_context_limit=8192,
            reserved_output_tokens=512,
        ),
        projector=RecordingProjector(EventProjector(), recorder),
        strategy=RecordingStrategy(recorder),
        budget=RunBudget(
            max_model_calls=4,
            max_tool_calls=2,
            max_steps=6,
            max_output_tokens=1024,
        ),
    )
    context = ExecutionContext(
        principal_id="profile-user",
        tenant_id="profile-tenant",
        roles=frozenset({"user"}),
        scopes=frozenset({"anime:read"}),
        run_id=run_id,
        trace_id=f"trace:{run_id}",
        session_id=session_id,
        capability_allowlist=frozenset({"anime"}),
        policy_version="harness-profile-v1",
    )
    request = RunRequest(
        session_id=session_id,
        input=UserInput(text="推荐一部科幻动画。"),
        agent_profile_ref="harness-profile-v1",
        client_request_id=f"request-{run_id}",
    )
    recorder.add(
        "command.run",
        "7",
        "AgentRuntime.run",
        "⑦ 入口命令：RunRequest 进入 Runtime",
        caller=_frame_of(record_scenario),
        evidence="structural",
        data={"request": request.to_dict(), "trusted_context": context.to_dict()},
    )
    outcome = await runtime.run(request, context)
    recorder.add(
        "outcome",
        "7",
        "AgentRuntime.run",
        f"⑦ 公开投影：{len(outcome.events)} 个事件、{len(outcome.steps)} 个 Step",
        caller=_frame_of(record_scenario),
        evidence="structural",
        data={
            "state": outcome.state.to_dict(),
            "result": None if outcome.result is None else outcome.result.to_dict(),
            "final_answer": None
            if outcome.final_answer is None
            else outcome.final_answer.to_dict(),
            "events": [event.to_dict() for event in outcome.events],
            "steps": [step.to_dict() for step in outcome.steps],
            "observations": [
                item.to_dict() if hasattr(item, "to_dict") else item
                for item in outcome.observations
            ],
        },
    )
    return _assemble(recorder, outcome, run_id=run_id, session_id=session_id, profile=profile)


def _assemble(
    recorder: Recorder,
    outcome: Any,
    *,
    run_id: str,
    session_id: str,
    profile: str,
) -> dict[str, Any]:
    records = recorder.records
    for record in records:
        if record["kind"] != "event.build":
            continue
        envelope = (record["data"] or {}).get("envelope") or {}
        event_id = envelope.get("event_id")
        durable = event_id in recorder.durable_event_ids
        record["durable"] = durable
        record["durability"] = "confirmed" if durable else "uncommitted"
    return {
        "schemaVersion": 1,
        "profile": profile,
        "source": "instrumented",
        "generatedAt": datetime.now(UTC).isoformat(),
        "generator": "backend/scripts/harness_profile.py",
        "run": {
            "runId": run_id,
            "sessionId": session_id,
            "status": _val(outcome.state.status),
            "stateVersion": outcome.state.state_version,
            "lastDurableSequence": outcome.state.last_durable_sequence,
            "budget": outcome.state.budget_snapshot.to_dict(),
            "eventCount": len(outcome.events),
            "stepCount": len(outcome.steps),
        },
        "records": records,
        "evidence": {
            "runtimeFacts": [
                "Journal commit 调用与 CommitResult（⑤ durable 归属）",
                "EventProjector 工厂调用栈（事件的实际产生模块）",
                "ToolPolicy.authorize 返回的 PolicyDecision（④ 放行）",
                "ToolExecutor.prepare/execute 的 PreparedTool / ToolRejection / ToolResult",
                "ModelGateway 与 ToolExecutionPort 的出站调用与返回（⑥）",
                "ContextBuilder.build 返回的 ContextSnapshot（②）",
            ],
            "staticInference": [
                "泳道分类来自模块路径（_lane_for），不来自事件类型",
                "源码定位来自真实调用帧，未解析 AST",
            ],
            "notInstrumented": [
                "LoopStrategy 的内部决策细节",
                "Approval 交互分支（本场景为只读工具，不触发审批）",
            ],
        },
    }


# ─────────────────────────── Journal 读取（Layer 1） ───────────────────────────

EVENT_LANE_PREFIXES: tuple[tuple[str, str], ...] = (
    ("run.", "1a"),
    ("model.", "6"),
    ("tool.", "3"),
    ("approval.", "4"),
    ("message.", "7"),
    ("progress.", "7"),
)

EVENT_LABELS = {
    "run.started": "运行开始",
    "run.completed": "运行成功结束",
    "run.failed": "运行失败",
    "run.cancelled": "运行取消",
    "run.timed_out": "运行超时",
    "run.interrupted": "运行中断",
    "run.recovering": "进入恢复",
    "run.resumed": "恢复后续跑",
    "model.started": "模型调用开始",
    "model.completed": "模型返回",
    "model.failed": "模型调用失败",
    "tool.intent": "记录工具意图",
    "tool.completed": "工具执行完成",
    "tool.failed": "工具执行失败",
    "tool.unknown_outcome": "工具结果未知",
    "tool.reconciled": "工具对账完成",
    "approval.requested": "请求审批",
    "approval.resolved": "审批已决",
    "message.delta": "消息增量",
    "progress.delta": "进度增量",
}


def _event_lane(event_type: str) -> str:
    for prefix, lane in EVENT_LANE_PREFIXES:
        if event_type.startswith(prefix):
            return lane
    return "7"


def _iso_ms(value: str | None, origin: datetime) -> float | None:
    if not value:
        return None
    try:
        moment = datetime.fromisoformat(value.replace("Z", "+00:00"))
    except ValueError:
        return None
    return round((moment - origin).total_seconds() * 1000, 3)


class JournalReader:
    """只读打开 Harness 自有 SQLite Journal；不写、不迁移、不改状态。"""

    def __init__(self, path: Path) -> None:
        self.path = path
        self._con = sqlite3.connect(f"file:{path.as_posix()}?mode=ro", uri=True)
        self._con.row_factory = sqlite3.Row

    def close(self) -> None:
        self._con.close()

    def runs(self) -> list[dict[str, Any]]:
        rows = self._con.execute(
            "select run_id, status, state_version from runs order by rowid"
        ).fetchall()
        return [dict(row) for row in rows]

    def _one(self, sql: str, *params: Any) -> Any:
        row = self._con.execute(sql, params).fetchone()
        if row is None or row[0] is None:
            return None
        return json.loads(row[0])

    def _many(self, sql: str, *params: Any) -> list[Any]:
        return [
            json.loads(row[0])
            for row in self._con.execute(sql, params).fetchall()
            if row[0] is not None
        ]

    def load(self, run_id: str) -> dict[str, Any]:
        state = self._con.execute(
            "select state_json from runs where run_id=?", (run_id,)
        ).fetchone()
        if state is None:
            raise SystemExit(f"run not found in journal: {run_id}")
        owner = self._con.execute(
            "select session_id, tenant_id, principal_id from run_owners where run_id=?", (run_id,)
        ).fetchone()
        return {
            "state": json.loads(state[0]),
            "owner": None if owner is None else dict(owner),
            "events": self._many(
                "select event_json from runtime_events where run_id=? order by sequence", run_id
            ),
            "steps": self._many("select step_json from steps where run_id=?", run_id),
            "intents": self._many(
                "select intent_json from invocation_intents where run_id=?", run_id
            ),
            "results": self._many(
                "select r.result_json from invocation_results r "
                "join invocation_intents i on i.invocation_id = r.invocation_id "
                "where i.run_id=?",
                run_id,
            ),
            "run_result": self._one("select result_json from run_results where run_id=?", run_id),
            "final_answer": self._one(
                "select final_answer_json from run_results where run_id=?", run_id
            ),
            "checkpoint": self._one(
                "select checkpoint_json from checkpoints where run_id=?", run_id
            ),
            "approvals": self._many("select approval_json from approvals where run_id=?", run_id),
            "schema_version": self._con.execute("pragma user_version").fetchone()[0],
        }


def _span(
    span_type: str,
    entity: str,
    started: dict[str, Any],
    ended: dict[str, Any] | None,
) -> dict[str, Any]:
    start_at = started.get("occurred_at")
    end_at = None if ended is None else ended.get("occurred_at")
    duration = None
    try:
        if start_at and end_at:
            begin = datetime.fromisoformat(start_at.replace("Z", "+00:00"))
            finish = datetime.fromisoformat(end_at.replace("Z", "+00:00"))
            duration = round((finish - begin).total_seconds() * 1000, 3)
    except ValueError:
        duration = None
    return {
        "span_type": span_type,
        "entity_id": entity,
        "started_at": start_at,
        "ended_at": end_at,
        "duration_ms": duration,
        "start_sequence": started.get("sequence"),
        "end_sequence": None if ended is None else ended.get("sequence"),
        "open": ended is None,
    }


def build_journal_trace(reader: JournalReader, run_id: str, *, profile: str) -> dict[str, Any]:
    loaded = reader.load(run_id)
    state = loaded["state"]
    owner = loaded["owner"] or {}
    events = sorted(loaded["events"], key=lambda item: item["sequence"])
    if not events:
        raise SystemExit(f"run {run_id} has no durable events")
    origin = datetime.fromisoformat(events[0]["occurred_at"].replace("Z", "+00:00"))

    by_invocation = {item["invocation_id"]: item for item in loaded["intents"]}
    result_by_invocation = {item["invocation_id"]: item for item in loaded["results"]}

    records: list[dict[str, Any]] = []
    for index, event in enumerate(events):
        event_type = event["event_type"]
        payload = event.get("payload") or {}
        label = EVENT_LABELS.get(event_type, event_type)
        detail = ""
        if event_type == "tool.intent":
            detail = f" · {payload.get('capability_id', '?')}/{payload.get('action_id', '?')}"
        elif event_type in {"model.started", "model.completed"}:
            call_id = event.get("model_call_id")
            detail = f" · {str(call_id)[:18]}" if call_id else ""
        elif event_type == "approval.requested":
            detail = f" · {payload.get('capability_id', '?')}/{payload.get('action_id', '?')}"
        data: dict[str, Any] = {"envelope": event}
        invocation_id = event.get("invocation_id")
        if invocation_id and invocation_id in by_invocation:
            data["invocation"] = by_invocation[invocation_id]
        if invocation_id and invocation_id in result_by_invocation:
            data["result"] = result_by_invocation[invocation_id]
        records.append(
            {
                "i": index,
                "t": _iso_ms(event["occurred_at"], origin) or 0.0,
                "kind": "journal.event",
                "lane": _event_lane(event_type),
                "target": event_type,
                "summary": f"{label}{detail} · seq {event['sequence']}",
                "actor": None,
                "data": scrub(data),
                "durability": "confirmed",
                "durable": True,
                "evidence": "journal",
                "sequence": event["sequence"],
                "event_type": event_type,
            }
        )

    spans: list[dict[str, Any]] = []
    open_models: dict[str, dict[str, Any]] = {}
    open_tools: dict[str, dict[str, Any]] = {}
    first_run: dict[str, Any] | None = None
    for event in events:
        event_type = event["event_type"]
        if event_type == "run.started":
            first_run = event
        elif event_type == "model.started":
            open_models[event.get("model_call_id") or event["event_id"]] = event
        elif event_type.startswith("model."):
            key = event.get("model_call_id") or ""
            started = open_models.pop(key, None)
            if started is not None:
                spans.append(_span("model", key, started, event))
        elif event_type == "tool.intent":
            open_tools[event.get("invocation_id") or event["event_id"]] = event
        elif event_type.startswith("tool.") and event_type != "tool.intent":
            key = event.get("invocation_id") or ""
            started = open_tools.pop(key, None)
            if started is not None:
                spans.append(_span("tool", key, started, event))
    if first_run is not None:
        terminal = next(
            (
                event
                for event in reversed(events)
                if event["event_type"]
                in {"run.completed", "run.failed", "run.cancelled", "run.timed_out"}
            ),
            None,
        )
        spans.append(_span("run", run_id, first_run, terminal))

    return {
        "schemaVersion": 1,
        "profile": profile,
        "source": "journal",
        "generatedAt": datetime.now(UTC).isoformat(),
        "generator": "backend/scripts/harness_profile.py --journal",
        "journal": {
            "path": str(reader.path),
            "schemaVersion": loaded["schema_version"],
            "eventCount": len(events),
            "stepCount": len(loaded["steps"]),
            "hasCheckpoint": loaded["checkpoint"] is not None,
            "approvalCount": len(loaded["approvals"]),
            "principalId": owner.get("principal_id"),
            "tenantId": owner.get("tenant_id"),
        },
        "run": {
            "runId": run_id,
            "sessionId": owner.get("session_id"),
            "status": _val(state.get("status")),
            "stateVersion": state.get("state_version"),
            "lastDurableSequence": state.get("last_durable_sequence"),
            "budget": state.get("budget_snapshot") or {},
            "eventCount": len(events),
            "stepCount": len(loaded["steps"]),
        },
        "records": records,
        "spans": spans,
        "steps": loaded["steps"],
        "evidence": {
            "runtimeFacts": [
                "runtime_events 表：持久事件（sequence、occurred_at、payload、durability）",
                "runs 表：RunState（状态、版本、预算快照）",
                "steps / invocation_intents / invocation_results / checkpoints / approvals 表",
                "Run 归属（principal / tenant / session）来自 run_owners",
            ],
            "staticInference": [
                "泳道按事件语义归类：run.*→①a，model.*→⑥，tool.*→③，approval.*→④",
                "Journal 不记录“事件由哪个模块发出”，因此 actor 为空，图上用自环表示",
            ],
            "notInstrumented": [
                "Context 构建、Policy 决策、Journal 提交本身的耗时（无对应事件）",
                "UserInput 原文与 RunRequest（未写入 Journal）",
                "调用栈位置：只有 recorder 模式才有",
            ],
        },
    }


def render(trace: dict[str, Any], out_dir: Path) -> tuple[Path, Path]:
    out_dir.mkdir(parents=True, exist_ok=True)
    trace_path = out_dir / "harness-profile-trace.json"
    html_path = out_dir / "harness-profile.html"
    trace_path.write_text(json.dumps(trace, ensure_ascii=False, indent=2), encoding="utf-8")
    template = PLAYER_TEMPLATE.read_text(encoding="utf-8")
    payload = json.dumps(trace, ensure_ascii=False).replace("</", "<\\/")
    html_path.write_text(template.replace("/*__TRACE__*/null", payload), encoding="utf-8")
    return trace_path, html_path


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--out", type=Path, default=Path(".artifacts/harness-profile"))
    parser.add_argument("--profile", default="harness-runtime-v1")
    parser.add_argument("--journal", type=Path, help="SQLite run-journal.sqlite3 路径（只读打开）")
    parser.add_argument("--run-id", help="配合 --journal：读取指定 Run")
    parser.add_argument("--list", action="store_true", help="配合 --journal：列出可读 Run")
    args = parser.parse_args()

    if args.journal:
        reader = JournalReader(args.journal)
        try:
            if args.list or not args.run_id:
                print(json.dumps(reader.runs(), ensure_ascii=False, indent=2))
                return 0
            trace = build_journal_trace(reader, args.run_id, profile=args.profile)
        finally:
            reader.close()
    else:
        trace = asyncio.run(record_scenario(profile=args.profile))

    trace_path, html_path = render(trace, args.out)
    kinds: dict[str, int] = {}
    lanes: dict[str, int] = {}
    for record in trace["records"]:
        kinds[record["kind"]] = kinds.get(record["kind"], 0) + 1
        lanes[record["lane"]] = lanes.get(record["lane"], 0) + 1
    print(
        json.dumps(
            {
                "source": trace.get("source", "instrumented"),
                "status": trace["run"]["status"],
                "records": len(trace["records"]),
                "lanes": lanes,
                "kinds": kinds,
                "durable_events": sum(1 for record in trace["records"] if record.get("durable")),
                "spans": len(trace.get("spans", [])),
                "trace": str(trace_path),
                "html": str(html_path),
            },
            ensure_ascii=False,
            indent=2,
        )
    )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
