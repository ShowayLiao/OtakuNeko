# Core v2 W1 — Batch203 验收报告

- **日期：** 2026-11-06
- **工作包：** W1｜Runtime / Loop 关系改造（先保持现行行为）
- **实施 Batch：** Batch203（按用户确认，接续 Batch202 映射）
- **状态：** PASS
- **依据：** [Core v2 计划](../superpowers/plans/2026-11-05-harness-core-v2-runtime-loop.md)、[ADR-0014](../adr/ADR-0014-runtime-loop-streaming-control.md)、[Runtime/Loop Contract v2](../contracts/runtime-loop-streaming-v2-proposal.md)

## 适用基线

开始 Batch203 前已重新读取并核对以下四份仓库基线：

- [ARCHITECTURE.md](../../ARCHITECTURE.md)：Runtime 独占 Run 状态提交；Loop 只依据已接纳事实作纯控制判断，不读时钟、不生成权威 ID、不做 I/O；SessionService 拥有会话历史与准入。
- [CONTRACTS.md](../../CONTRACTS.md)：§7.1–7.3 的 `LoopFact`/`LoopTransition`、事实游标、CAS 提交与终态事务语义；v1 行为继续服务未迁移 Run。
- [ADR-0001](../adr/ADR-0001.md)：D04 Runtime 是 Run 状态唯一写者；D12 仅按已提交事实恢复；D16 Run owner 稳定。
- [MIGRATION.md](../migration/MIGRATION.md)：Batch01–16 与 W0/W0A 历史结论不改写；W1 单独映射 Batch203。

同时遵循 [ADR-0014](../adr/ADR-0014-runtime-loop-streaming-control.md) 与 [Runtime/Loop Contract v2](../contracts/runtime-loop-streaming-v2-proposal.md)。未读取旧 OtakuNeko 源码。

## 实现

- 新增 `loop/facts.py`：`RunStarted`、`ModelResponseCommitted`、`ToolResultCommitted`、`ProposalRejectedCommitted` 四种已接纳事实，不可变 `LoopTransition(next_state, intents)`，以及纯 `LoopEngine.plan/apply()`。Loop 只消费事实与 `LoopState`，不访问 Journal、模型、工具、时钟或 ID 生成器。
- `ToolResultCommitted`/`ProposalRejectedCommitted` 只携带模型调用、Invocation/能力/动作关联、状态与已提交事实引用；LoopState 和 Checkpoint 只保存这些元数据及 Invocation 引用，不保存模型可见 Observation 内容。Loop 复验 pending proposal 后推进；执行前拒绝不计入 `tool_calls`，已派发的 `REJECTED` 结果仍计为一次工具调用。
- `LoopState` 保留向后兼容的 `consumed_fact_sequence`（旧 Checkpoint 缺省为 0），并将它与控制状态一并持久化。`tool_result_refs` 保存事实 ID、模型调用、Invocation/能力/动作关联和已解析状态；完整 Observation 仍只由 Runtime 从 Journal 恢复。Runtime 在结果核对后将转换与最新事实序号放进同一 CAS 提交；重放时只有无 Invocation Intent 的执行前拒绝不计入 `tool_calls`，有 Intent 的 `REJECTED` 仍计为工具调用。
- `runtime/engine.py` 收敛为唯一 `_drive()`：按 `LoopTransition.intents` 分派 `CallModel`/`InvokeTool`/`Finish`/`Fail`；取消、deadline、预算、授权、未知副作用核对和终态提交仍由 Runtime 强制。模型响应、工具结果与执行前拒绝在提交成功后生成事实并计算候选 `LoopState`，只有 Journal CAS 成功后才替换运行中 `session.loop`；恢复时由 `LoopEngine` 重放游标之后的已提交工具有关事实。
- 行为等价修复：`record_model_response`/`record_observation` 不再在提交前修改运行状态；`_start` 也以 `RunStarted` 事实规划首个 `CallModel`。

## 修改文件

- 实现：`backend/src/harness_core/loop/facts.py`、`loop/state.py`、`runtime/engine.py`、`runtime/recovery.py`。
- 测试：`tests/harness/architecture/test_core_v2_loop_dependencies.py`、`tests/harness/contracts/test_core_v2_loop_transition.py`、`tests/harness/contracts/test_batch02_ports.py`、`tests/harness/integration/test_core_v2_runtime_loop_boundary.py`、`tests/harness/integration/test_core_v2_session_runtime_boundary.py`、`tests/harness/integration/test_batch07_effect_windows.py`。
- 报告：`docs/reports/CoreV2-W1-Batch203.md`。

## 验收证据

| 检查 | 实际命令/结果 |
|---|---|
| 依赖同步 | `uv sync --locked`：exit 0，Resolved 34 / Checked 32。 |
| Python 解释器 | `uv run --locked python -c "import sys; print(sys.executable)"`：`backend/.venv/Scripts/python.exe`。 |
| 定向回归 | `uv run --locked python -m pytest tests/harness/contracts/test_core_v2_loop_transition.py tests/harness/contracts/test_batch02_ports.py tests/harness/integration/test_core_v2_runtime_loop_boundary.py tests/harness/integration/test_batch07_effect_windows.py::test_reconciliation_result_advances_the_loop_fact_cursor_before_next_model_call tests/harness/integration/test_batch07_effect_windows.py::test_lost_response_is_reconciled_from_independent_ledger -q -p no:cacheprovider --basetemp=.artifacts/w1-review-green-03`：exit 0，31 passed。 |
| 完整 Batch203 门禁 | `uv run --locked python scripts/check.py --batch Batch203`：overall PASS。Ruff check/format、mypy、pytest、构建、隔离 venv、离线安装与仓库外导入均 PASS。pytest 507 passed、2 skipped。 |
| 静态类型 | 同一门禁中的 mypy：99 个源文件无错误。 |
## 风险与后续

- v1 的原始执行事实与 Loop 转换在**同一次 Journal CAS 事务**提交，已有 ACID 原子性但尚无 Contract §7.2 所述独立 `AcceptFact` 持久事实表；因此“事实已提交、转换未提交”窗口不存在，本包以提交失败/提交后崩溃/终态事务失败的等价故障注入验收。W2/W5 出现第二个事实写入者时再冻结并实现两段提交与事实表。
- 模型响应若出现在 Checkpoint 之后仍不能自动重放（v1 无持久事实载荷）；同事务提交使该组合不会由本实现产生，旧 Journal 继续走既有受控恢复/拒绝路径。
- 流式早期派发、`WaitForInFlight`、并发工具、预算账本与 Observation 统一投影不在本包，分别由 W4/W5/W6/W3/W2 承担；本包不宣称这些能力已实现。
- W1 完成后停止于本包；下一步 W2，实施前需另行映射实施 Batch 并重读四份基线。
