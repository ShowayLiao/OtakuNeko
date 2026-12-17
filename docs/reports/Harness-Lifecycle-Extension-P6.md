# Harness Lifecycle Extensions — P6 报告（安全暂停 / 恢复与 `run.pause`）

- 日期：2026-11-29
- 阶段：P6（路线文件 `docs/superpowers/plans/2026-11-28-harness-lifecycle-extensions.md` 第 50 行）
- 设计依据：ADR-0030、`docs/contracts/harness-lifecycle-extensions-v1.md`（P1 冻结）、本阶段新增专项契约 `docs/contracts/harness-pause-resume-v1.md`
- 状态：**已实现并验证**；定向门禁 132 passed；全量 `tests/harness` 1505 passed / 4 skipped（2026-11-29）

## 1. 范围

按路线要求，本阶段先提交安全暂停/恢复专项契约，再把真实控制命令（`POST /v1/runs/{run_id}/pause`）与已装配的 `run.pause` Hook 接入 Runtime：

- 主动暂停是**已鉴权外部控制命令**；Hook 只返回建议，Runtime 在安全点判断并事务提交。
- 暂停是独立类型化等待 `waiting_pause`，关联命令/原因码/Checkpoint，恢复走既有 Resume 路径。
- 暂停命令具备幂等身份（`command_id`）、版本前置条件（`expected_state_version`）与归属校验（Run admission owner + 主体校验）。
- 覆盖在途工具、取消竞争、重复恢复与旧 Checkpoint；未装配 Hook 的 Host 行为不变。

## 2. 契约与状态变更

| 文件 | 变更 |
|---|---|
| `docs/contracts/harness-pause-resume-v1.md` | 新增专项契约（§1 命令/Hook 分工；§2 命令语义与幂等；§3 安全点定义；§4 `run.pause` Hook 建议语义；§5 持久等待边界；§6 取消优先；§7 旧 Checkpoint 兼容；§8 Conformance 六项） |
| `backend/src/harness_core/contracts/execution.py` | `RunStatus.WAITING_PAUSE='waiting_pause'`；`RUNNING→WAITING_PAUSE`、`RECOVERING→WAITING_PAUSE`、`WAITING_PAUSE→{RECOVERING,RUNNING,CANCELLED,FAILED}`；`RunState.pending_pause_ref`（与 `waiting_pause` 状态同存同缺；`schema_version` 升至 `1.5`） |
| `backend/src/harness_core/contracts/pause.py` | 新增 `PauseSuggestionDecision`、`PauseHookRequest`、`PauseSuggestion`、`require_pause_reason_code`、`pause_ref`（`hook:<extension_id>`，≤128 字符） |
| `backend/src/harness_core/ports/pause_hook.py` | 新增 `PauseHook` 端口（`hook_id`、`hook_version`、`async suggest(request)`） |
| `backend/src/harness_core/contracts/session.py` | 新增 `PauseRunCommand`（`command_id`/`expected_state_version`/`actor`/`run_id`）与 `PauseCommandReceipt` |
| `backend/src/harness_core/contracts/recovery.py` | `WaitingReason.PAUSE`、`RecoveryTrigger.RESUME_COMMAND`，`WAITING_PAUSE` 绑定 `pending_pause_ref` |
| `backend/src/harness_core/contracts/events.py` | `EventType.RUN_PAUSED='run.paused'` |
| `backend/src/harness_core/state/checkpoint.py` | `RunCheckpoint.pending_pause_ref`（旧 Checkpoint 无该字段按 None 读取） |

## 3. 实现

| 层 | 文件 | 内容 |
|---|---|---|
| 内核 | `backend/src/harness_core/lifecycle/kernel.py` | `suggest_pause(request, *, run_kind)`：按 `(order, extension_id)` 顺序调用 `run.pause` Hook；首个 `pause` 胜出并停止；超时/异常/坏结果/重入按安全码记录且**一律不暂停**；返回 `LifecyclePauseOutcome`（decision/outcome/decisive 身份/reason_code/elapsed_ms）。内核构造时校验 `run.pause` handler 实现 `PauseHook` |
| 注册 | `backend/src/harness_core/lifecycle/registry.py` | `ExtensionRegistration.required`、`ExtensionRegistry.has_extensions`；`run.pause` 为多实例触发点，Host 显式 `singleton=False` 注册 |
| Runtime | `backend/src/harness_core/runtime/engine.py` | `request_pause()`（活动 Run 记录待处理请求，由执行循环在安全点提交；非活动 Run 在 ownership 持有时校验安全点并直接提交）；`_pause_safe_state()`；`_commit_stored_pause()`；`_drive` 循环顶部 `_maybe_pause_at_safe_point()`；`_recover_session` 的 `WAITING_PAUSE→RECOVERING` 分支；`cancel()` 的 `_cancel_waiting_pause()`；`_advance`/checkpoint 传递 `pending_pause_ref` |
| 命令 | `backend/src/harness_core/runtime/commands.py` | `RuntimeCommandService.pause(PauseRunCommand)`：digest 重放校验 → 归属/主体校验 → 版本校验 → 保存 receipt → `runtime.request_pause`；`can_pause_run` |
| 应用 | `backend/src/harness_application/sessions/service.py` | `SessionService.pause_run()`（owner、session、委托与 Run 绑定校验，构造命令并调用命令服务） |
| Host | `backend/src/harness_host/composition.py` | `build_approval_lifecycle(..., pause_hooks=())` 注册 `run.pause`、`build_host(..., pause_hooks=())` |
| HTTP | `backend/src/harness_host/control_api.py` | `POST /v1/runs/{run_id}/pause`（`session_id`/`command_id`/`expected_state_version`），返回当前 Run 状态 |
| 持久化 | `backend/src/harness_core/ports/journal.py`、`backend/src/harness_adapters/state/{schema,migrations,sqlite,inmemory}.py` | `load_pause_receipt`/`save_pause_receipt`；SQLite schema 18 的 `pause_command_receipts` 表；InMemory 同语义实现 |
| 事件 | `backend/src/harness_core/events/projector.py` | `run.paused` 安全事件（`status=waiting_pause`、`pause_ref`、`reason_code`、可选扩展身份） |

## 4. 行为验证

新增测试：

- `backend/tests/harness/lifecycle/test_pause_hook.py`（8 项）：内核按序调用、首个 pause 胜出、失败/超时/坏结果不暂停、重入、未匹配、非法 handler、隐式多实例拒绝。
- `backend/tests/harness/security/test_p6_pause_run.py`（5 项）：
  - 命令在途工具期间请求 → 请求本身返回**未变更的 RUNNING**；工具结算后 Run 在安全点进入 `waiting_pause`（`pending_pause_ref='command:pause-1'`），`run.paused` 恰好 1 条且 `reason_code='user_requested'`；resume 成功后 SUCCEEDED、无重复工具调用。
  - 命令幂等：同 id 同内容重放返回首次 receipt state；同 id 不同内容 → `CommandReplayConflict`；错误版本 → `CommandVersionConflict`；其他 principal → `CommandRunNotFound`。
  - 已装配 `run.pause` Hook 的 Run → `waiting_pause`（`pause_ref='hook:hook-1'`，`reason_code='operator_requested'`，事件含 `extension_id`/`extension_version`），resume 正常收尾。
  - Control API canary：创建 Run → `waiting_pause` → `POST .../pause` 200 → `POST .../resume` 200 succeeded（resume 请求体与创建请求一致，满足 admission 校验）。
  - SQLite 重启：Run 停在 `waiting_pause`，关闭并重开 Journal 后新 Runtime resume 成功。

## 5. 门禁

在 `backend/` 执行（先移除本机 `HTTP_PROXY` 等 9 个代理变量，避免 acceptance 测试误报；`--basetemp .artifacts/... -p no:cacheprovider` 规避 Windows 临时目录 ACL 问题）：

| 检查 | 命令（摘要） | 结果 |
|---|---|---|
| 定向 pytest | lifecycle + batch02_dispatch + p4_auto_streaming + p5_context_contribution + p6_pause_run + batch05_restart + core_v2_inflight_restart + architecture + batch10_standalone | **132 passed**（7.25s） |
| Ruff lint | `ruff check` P6 改动文件与 `harness_core`/`harness_host`/`harness_application` | PASS |
| Ruff format | `ruff format --check`（core/host/application/新测试） | PASS（另见 §6 格式噪声说明） |
| mypy | `mypy src/harness_core src/harness_host src/harness_application` | 仅 1 项**既有**错误 `src/harness_host/tool_composition.py:119 no-any-return` |
| 全量 | `pytest tests/harness -q` | **1505 passed、4 skipped**（skip 原因：2 项契约无 `schema_version`、2 项需 `HARNESS_LIVE_MODEL_TESTS=1`） |

## 6. 已知限制与风险

- **暂停不是硬中断**：命令只保证在下一个安全点提交 `waiting_pause`；模型传输、工具执行与效果核对期间不抢占。有在途工作时命令返回当前状态，由客户端轮询。
- **命令路径 reason_code 固定**为 `command_requested`（暂不暴露任意命令原因码）；Hook 路径使用 Hook 的 `reason_code`（缺省 `pause_requested`）。
- **恢复必须复用原 Run 创建请求**（既有 admission 校验），当前 Control API 不额外放宽。
- **诊断未进 Trace**：`run.pause`/`approval.*`/`context.contribute` 的内核诊断目前只保留在 `LifecycleKernel.diagnostics`，Standard Trace 消费归 P8。
- **前端未加暂停 UI**：本阶段范围是控制命令与 Runtime 语义；审批面板等既有前端行为不变。
- **格式噪声**：执行 `ruff format` 时顺带格式化了 10 个本阶段之前就未格式化的 core/host/application 文件（纯格式，无语义变更）；工作树含大量他人在途改动，未做定向回滚以避免破坏这些改动。`backend/src/harness_adapters/personal_memory.py` 与 `backend/src/harness_adapters/state/schema.py` 仍有既有格式漂移，未触碰。
- **SQLite 迁移**：新增 `pause_command_receipts`（schema 18）。迁移按版本号顺序执行，旧库升级后可用；已有 receipt 语义与 cancel/resume 一致。

## 7. 下一步

P7：先提交 ADR-0014 专项修订，再由真实 Host 装配完成策略（`run.before_complete`），用一次受控续跑与一次正常终态证明触发发生在终态前，覆盖预算、取消、重复检测、限次与故障恢复。
