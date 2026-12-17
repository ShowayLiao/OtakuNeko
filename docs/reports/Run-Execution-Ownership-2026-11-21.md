# Run 执行归属、监督与恢复（CONTRACTS §8.8 / ADR-0022）

- **日期**：2026-11-21
- **范围**：`backend/src/harness_core` Runtime 管理、`harness_adapters` 持久化、`harness_application` Session 服务、`harness_host` 组合与 Control API
- **结论**：实现完成，仓库门禁 `overall: PASS`（917 passed / 4 skipped）

## 目标

按 [CONTRACTS §8.8](../../CONTRACTS.md#88-run-执行归属与恢复) 与 [ADR-0022](../adr/ADR-0022-run-execution-ownership-and-recovery.md)，为 Conversation、Task 和 Child Run 提供单 Worker 目标契约：

1. 已接纳 Run 在返回前有稳定 Run ID 与可枚举的 Run/准入记录；缺少 RunState 的准入按既有协议核对并用原 Run ID 推进。
2. 每个已接纳 Run 要么有持久终态、唯一活动执行者，要么是扫描可发现的非终态记录；等待状态绑定原因、关联对象和恢复触发条件。
3. 执行任务退出通知唤醒独立监督流程；Host 取得 Journal 独占执行权后执行启动扫描与有界周期扫描。
4. 通知、扫描、手动 Resume、命令续跑共用按 Run ID 串行的执行权入口。
5. Journal 证据决定恢复动作；未知外部写入按原 Invocation/幂等键核对；无法安全推进且无待核对副作用时提交明确终态。
6. 自动恢复受版本化上限约束，重启不重置；Journal 不可用时有界退避；旧执行者无法退出时 Host 暴露健康故障。

## 实现

### Core 契约与端口

- `backend/src/harness_core/contracts/recovery.py`
  - `WaitingReason`、`RecoveryTrigger`、`WaitBinding`（原因 + 关联对象 + 恢复触发条件）。
  - `wait_binding(state)` 从已提交 RunState 派生等待绑定，不复制 Run 真相。
  - `RecoveryAttempt`：持久恢复次数、上限、策略版本、进度摘要、最后错误码。
- `backend/src/harness_core/ports/recovery.py`
  - `RunRecoveryStorePort`：枚举未终态 Run、未完成准入、步骤数、恢复尝试读写、Journal 租约 claim/renew/release。
  - 独立于 `RunJournalPort`，不破坏既有 fake/包装器。

### Core Runtime

- `backend/src/harness_core/runtime/ownership.py`
  - `RunExecutionOwnership`：按 Run ID 串行、对同一 asyncio task 可重入的执行权入口；`held`/`held_by_current_task` 供监督判断。
- `backend/src/harness_core/runtime/supervision.py`
  - `RunSupervisor`：独占 Journal 租约、启动扫描、有界周期扫描、退出通知唤醒（`notify_exit`）。
  - 公平轮转 + 每次扫描最多处理 `max_runs_per_scan` 条，最多派发 `max_recoveries_per_scan` 次恢复。
  - 先结算未完成准入，再对无 RunState 的 `reserved`/`user_recorded` 准入调用“用原 Run ID 推进”。
  - 决策顺序：终态跳过 → 本进程持有执行权跳过（超时标记 `executor_stuck`）→ Child 交给父恢复 → `queued` 等 Task 派发 → `waiting_child`（子执行者存活则等待）→ 审批/输入/核对等待 → 可推进非终态交给 Runtime。
  - 恢复预算：进度摘要来自持久步骤数；进度未变则次数递增，超过上限先记录尝试，再以 `RecoveryPolicy(abandon_after_exhaustion=True)` 请求 Runtime 提交明确终态；再次扫描不重复派发。
  - 故障边界：Journal 异常指数退避（上限 `max_journal_backoff_seconds`）；监督循环异常不杀死进程但标记 `supervisor_failed`；失去租约标记 `execution_ownership_lost`；孤儿 Child 标记 `orphan_child_run`。
  - `health_snapshot()` 暴露健康原因、Run、最后退出通知，供部署监督与 Control API 使用。
- `backend/src/harness_core/runtime/recovery.py`
  - `RecoveryPolicy.abandon_after_exhaustion`：仅在 Run 仍可推进且无未决 Invocation 时允许 Runtime 提交明确失败（由 `_finish` 自身的未决流/提案约束保护）。
- `backend/src/harness_core/runtime/engine.py`
  - 移除 `_resume_locks`，所有执行/恢复/命令路径统一经过 `RunExecutionOwnership`。
  - `run`、`run_task`、`resume`、等待态取消/审批/输入/核对、Child 启动均持有对应 Run ID 的执行权。
  - `resume` 在消费取消并结算恢复后的模型流之后，才处理 `abandon_after_exhaustion`，避免把已取消 Run 判失败或在开放模型流上终态提交。

### 持久化（迁移 V13）

- `backend/src/harness_adapters/state/schema.py`：`SCHEMA_VERSION = 13`
  - `recovery_attempts(run_id PK → runs ON DELETE CASCADE, attempts, max_attempts, policy_version, progress_digest, last_error_code, updated_at, schema_version)`
  - `journal_leases(name PK, owner_id, claimed_at, expires_at, version)`
- `backend/src/harness_adapters/state/migrations.py`：V13 迁移块。
- `backend/src/harness_adapters/state/sqlite.py`：
  - 未终态 Run/未完成准入枚举（只枚举 `reserved`/`user_recorded`，避免已正常完成 Run 的准入被重复结算）。
  - 恢复尝试 upsert；Journal 租约 `BEGIN IMMEDIATE` 领取、版本 CAS 续租、按 owner+version 释放。
- `backend/src/harness_adapters/state/inmemory.py`：同端口的内存实现，供离线测试。

### Application / Host

- `backend/src/harness_application/sessions/service.py`
  - `recover_run`：复验当前可信身份、Run 归属、Session 与委托；从持久准入与 Transcript 重建原请求；复用 `_start_resume_task` 进入 Runtime 恢复。
  - `recover_admission`：对尚无 RunState 的 `reserved`/`user_recorded` 准入，用原 Run ID、准入冻结历史和原始用户消息推进执行；历史引用不可用时按既有准入协议标记失败。
  - `resolve_admission`：按既有协议结算单个持久准入；跳过本进程仍有执行任务的 Run。
  - `_forget_task` 在任务退出时调用 `run_exit_notifier`，形成独立于执行的监督唤醒。
- `backend/src/harness_host/composition.py`
  - 共享一个 `RunExecutionOwnership` 给 Runtime 与监督流程。
  - `startup()`：领取 Journal 执行权 → Transcript 修复 → 启动扫描 → 周期监督；租约暂不可用时以健康故障降级启动而非崩溃。
  - `aclose()`：先停监督再关 Journal/模型。
- `backend/src/harness_host/control_api.py`
  - `GET /v1/health`：健康返回 200，故障返回 503，body 为监督健康快照。

### 测试

- `backend/tests/harness/integration/test_run_supervision.py`（18 项）
  - 执行权串行与同任务可重入；恢复前持久化尝试；退出通知唤醒；Journal 不可用退避；卡住执行者健康故障；单租约互斥；启动/关闭租约。
  - 等待绑定（审批、输入、Child、孤儿 Child）；子执行者存活时不接管父；进度变化重置预算；上限后一次性放弃且不重复派发。
  - Host 级：模型调用中崩溃 → 重启启动扫描自动恢复至终态；准入已持久化但 RunState 未提交 → 重启后用原 Run ID 推进至成功；审批等待不被自动推进。

## 验收对照

| §8.8 要求 | 证据 |
| --- | --- |
| 接纳后稳定 Run ID、可枚举记录、用原 ID 推进 | `recover_admission` + `list_unfinished_admissions` + Host 准入恢复测试 |
| 终态/唯一执行者/可发现非终态 | `RunExecutionOwnership` + `list_unfinished_runs` + 每个已接纳 Run 的持久 RunState |
| 等待绑定原因、对象、恢复触发条件 | `wait_binding` / `WaitBinding` / 监督决策与健康快照 |
| 退出通知唤醒独立监督 | `_forget_task → notify_exit → RunSupervisor._pause` 测试 |
| Host 取得 Journal 独占执行权后启动/周期扫描 | `acquire_execution_ownership` + `journal_leases` + `startup_scan` + `_serve` |
| 通知、扫描、Resume、续跑共用串行入口 | Runtime `run`/`run_task`/`resume`/等待态命令统一 `hold(run_id)` |
| 确认旧任务退出后 CAS 恢复 | 进程内执行权释放即确认任务退出；跨进程由启动扫描 + 租约过期接手 |
| 终态不可变、补偿 Transcript/准入/回执 | `resume` 终态走 `_restore_terminal_outcome`；启动 `repair_all_transcripts`；`complete`/`resolve_admission` |
| 恢复决策复验取消、deadline、授权、版本、预算、事实游标、未决 Intent | 既有 `_consume_persisted_cancel`、`validate_checkpoint_authority`、预算/事实重放；`recover_run` 复验身份与委托 |
| 未知写入按原 Invocation/幂等键核对 | 既有 `_recover_tool_step` / 幂等键路径不变 |
| 缺少 BYOK → 可查询 `interrupted` | Host 层模型注入，不持久化凭据；恢复由认证后的 Resume 触发（见限制） |
| 自动恢复有限次数、重启不重置 | `recovery_attempts` V13 表 + 进度摘要 + `RecoveryAttempt` |
| 重复扫描/状态版本不算进展 | 进度摘要仅取持久步骤数 |
| Journal 不可用有界退避 | `_journal_failure` 指数退避 + `journal_unavailable` 健康 |
| 旧任务不退出/监督失效 → 健康故障 | `executor_stuck`、`supervisor_exited`、`GET /v1/health` 503 |

## 实际验证

环境：`backend`，`uv` 环境 `.venv`。

```powershell
uv sync --locked                                  # exit 0（沙盒内 uv 缓存拒绝访问，按仓库规则在非沙盒重跑）
uv run --locked python -c "import sys; print(sys.executable)"   # backend\.venv\Scripts\python.exe
uv run --locked python -m ruff check src/harness_core src/harness_adapters src/harness_application src/harness_host tests/harness scripts   # All checks passed! exit 0
uv run --locked python -m ruff format --check src/harness_core src/harness_adapters src/harness_application src/harness_host tests/harness scripts   # 274 files already formatted, exit 0
uv run --locked python -m mypy src                # Success: no issues found in 207 source files, exit 0
uv run --locked python -m pytest tests/harness/integration/test_run_supervision.py -q -p no:cacheprovider --basetemp=.artifacts/tmp/run11   # 18 passed, exit 0
$env:NO_PROXY=''; uv run --locked python scripts/check.py --batch Core-P5   # overall: PASS, exit 0
```

门禁结果：`required files / ruff check / ruff format --check / mypy / pytest / required tests / build wheel / wheel excludes business packages / isolated venv / install --no-index / import outside repo` 全部 PASS；pytest `917 passed, 4 skipped`。

环境注意：本机 `NO_PROXY` 含 `[::1]` 时 httpx 0.28.1 构造 Client 会抛 `InvalidURL: Invalid port: ':1]'`，与本次改动无关；门禁前清空 `NO_PROXY` 后全绿。`model_probe.py` 已有同类已知工作区规避。

## 已知限制

1. **Journal 不可用时已派发的调用**：监督停止后续扫描并按退避重试，但已在执行中的模型/工具调用只会在下一次 Journal 提交失败时停止；没有独立的派发闸门。
2. **跨进程执行权**：`journal_leases` 是单 Worker 目标的独占租约；SessionService 的准入路径不检查租约，第二个进程不在本契约范围内。
3. **BYOK 缺失**：Host 当前通过模型注入/配置处理，没有 per-Run 凭据等待绑定；缺少凭据时由认证后的 Resume 触发，而不是监督自动终态。
4. **Task/QUEUED**：Host 尚未组合 `TaskQueryDispatcher`，`queued` Run 以 `task_dispatch` 等待绑定记录，不会被监督误判为可恢复。
5. **Child Run**：只通过父 Run 的恢复路径推进；父记录缺失/终态时标记 `orphan_child_run` 等待人工处理。

## 后续建议

- 为 Journal 提交失败增加执行侧派发闸门（与监督退避共享状态）。
- 引入多 Worker 时另行评审持久租约代次与外部效果拒绝规则（ADR-0022 已注明）。
- 将 `GET /v1/health` 接入部署健康探针与重启策略。
