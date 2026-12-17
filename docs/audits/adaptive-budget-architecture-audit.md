# Harness Adaptive Budget 架构可行性审计

## 0. 报告元信息

| 项 | 内容 |
|---|---|
| 审计对象 | `.`（Harness Core（Clean-slate Reconstruction）） |
| 分支 / 基线 | `refactor/unified-tool-registration`，HEAD `20dd568`，工作区 dirty（`git status --porcelain` 156 条修改），以**工作区实际代码**为准 |
| 审计日期 | 2026-11-22 |
| 审计方式 | 只读静态审计：源码 + Contracts + ADR + 设计文档 + 既有测试断言 + 既有报告；**未运行 pytest、未修改代码、未写数据库、未安装依赖**。仅执行只读 `git status/rev-parse` 与源码阅读 |
| 证据标记 | 【已证实】源码/契约直接支持（含队友静态核查且与 Lead 复核一致）；【待验证】有迹象但未逐行确认，或受并发修改/环境限制；【设计建议】本审计建议，**不代表现有实现** |
| 行号说明 | 审计期间工作区被并发修改（`runtime/engine.py` 7817 → 7846 行）。本报告行号以 2026-11-22 19:35 左右快照为准；关键引用同时给**函数名/类名**，若行号将来漂移请以符号为准。引用的既有报告/测试断言为静态阅读，未复跑 |
| 审计深度 | P0：预算数据模型与状态所有权、Runtime 计数与限制、同 Run 动态更新可行性、Journal 持久化与跨进程恢复、Loop 耗尽与 Finalization；P1：Model Gateway 独立调用、Policy/Approval 复用、扩容评估输入、预算测试；P2：Subagent、前端、计费兼容性检查 |

审计结论边界：预算耗尽在现有系统中是**受控失败**，不承诺一定有最终答复、不承诺 exactly-once（ADR-0023 明确）。本报告不评审性能、不评审费用估算精度、不做逐文件风格审查。

---

## 1. Executive Summary

**结论 1：当前预算既不是纯静态配置，也不是可自由调整的运行期额度，而是「启动时解析、运行期以不可变快照持久化、仅由 Runtime 计数推进」的 Run 级持久状态。** 预算上限在 admission 时由 `RunRequest`（无预算字段）/ `TaskRunStart.budget` / 子 Run 派生三者之一确定，经 `_effective_budget` 与 Profile、Runtime 默认模板做**逐字段最小值**合并，得到 `RunBudget` 冻结实例；运行期只允许通过 `RunBudgetTracker` 增加 used/reserved，**没有任何受控改变 `max_*` 的入口**（`contracts/execution.py:552`、`runtime/budget.py:21-144`、`runtime/engine.py:7637 _effective_budget`）。【已证实】

**结论 2：同 Run 安全追加预算在「数据模型 + Journal 事务」层面可行，在「授权语义 + 命令/审批执行路径」层面缺失。** `RunState.budget_snapshot` 随每次 `JournalCommit` 全量提交并与 checkpoint 双向校验（`contracts/execution.py:783`、`state/checkpoint.py:40-72,117-144`、`state/recovery.py:16-54`、`state/commit.py:41-334`）；`validate_journal_commit` **没有任何预算单调性/变更校验**，CAS（`expected_state_version`）足以串行化并发提交。但系统目前没有 budget 命令、预算审批、grant 收据、预算事件，也没有把「授权上限（cap）」与「当前分配（allocation）」分离的数据模型。【已证实】

**结论 3：最大架构阻碍是语义耦合而非存储能力。** 单一 `RunBudget` 同时承担「三方授权上限合并结果」与「当前运行额度」，而 `_effective_budget` 的 `min(...)` 规则会在每次 `run/resume` 重新计算——**如果只把当前额度调大而不引入独立的授权上限事实，下一次重算或 Profile 重读就会把它压回原值；如果直接把 `max_*` 改大，则等同于把「突破原始授权上限」伪装成普通预算追加，必须禁止**。【已证实（min 语义）+ 设计建议（拆分方案）】

**结论 4：Journal/恢复基础基本够用。** 预算快照与 used/reserved 在同一事务提交，恢复只信快照不重算，checkpoint 不一致会被拒绝，跨进程写者由 SQLite `BEGIN IMMEDIATE` 串行化；缺口是「预算变更事实」这一新持久化类型与对应的版本/幂等校验，而不是事务框架。【已证实】

**结论 5：Tool Approval 不能直接复用为预算审批。** 现有 `ApprovalRequest` 是 invocation-bound（`invocation_id`、`capability_id`、`arguments_digest`、`resource_digest`），`validate_approval_binding` 强制校验 `ToolInvocation` 与能力绑定，`validate_journal_commit` 禁止通过 JournalCommit 写 APPROVED（"approval decisions require a trusted approval command"）。**可复用的是命令幂等 + CAS + 收据 + 等待/恢复模式**，不是审批对象本身；需新增通用资源审批或 budget grant 审批类型。【已证实 + 设计建议】

**结论 6：Finalization 现状不足。** 无 FINALIZING 状态；ADR-0023 的 final-step 预留只保证「最后一次模型调用有一个 Step」，不保证「一次回答」，也不预留 model call；模型在最后一步仍可输出 INVOKE，随后 `_call_model` 因 `remaining_steps<=0` 直接 `FAILED/budget_exhausted`，且 `model_calls` 维度完全没有预留。推荐方案 A（Runtime 强制 wrap-up，不新增 Run 状态）+ 补齐 `tools_suppressed` 可信投影与「最终回答 model call + Step」双预留；不建议新增 `PARTIAL_SUCCESS` 状态，优先给 `RunResult` 增结构化完成原因。【已证实 + 设计建议】

**结论 7：独立评估器调用可复用 Model Gateway Port，但当前没有应用层入口。** `ModelGateway` 只在 Runtime 与 Host 装配层出现（`runtime/engine.py:186,451,4194,4932`、`runtime/model_calls.py:40-47`），`ModelRequest` 强制要求 `run_id/trace_id`（`contracts/models.py:377-449`）；会话标题生成是独立短调用的**先例但绕过了 Port**（`harness_host/session_title.py` 直接 httpx，不记 usage/Journal、无工具）。不建议为此造完整 Subagent Runtime；建议 Application/Host 层评估器服务 + ModelGateway Port 复用（或扩展调用上下文契约）+ 独立 invocation 审计。【已证实 + 设计建议】

**结论 8：Subagent 预算是「父剩余快照的 min 派生」，父不记账、并行必超配。** 子 Run 预算 = `min(父派生瞬间剩余, delegation.budget_limit, child_profile.budget_limit)`（`contracts/child_run.py:213-275`），父 Run 不因子消耗扣减，父 checkpoint 只有单值 `pending_child_intent_ref` 使子 Run 串行；顺序多子可逼近 k·R 放大。Adaptive Budget 必须先有「父池总预算 + 子额度预留/结算」。【已证实 + 设计建议】

**结论 9：推荐路线（详见 §6）**：采用 **S2 分层方案**（Authorization Cap / Current Allocation 拆分 + Runtime 内 Budget Governor + 通用资源审批 + Application 层旁路评估器 + 新 Journal 事实），P0 是授权语义与资源审批，不是存储；P1 是评估器与自动扩容；Subagent 总池、前端体验随后。

**结论 10：直接回答用户核心问题**：现行 Harness 的预算**在数据模型上是可持久化调整的运行期状态，但执行路径把「授权上限」冻结在启动阶段**。因此“同 Run 追加预算”在技术上可安全实现，但必须新增授权层、审批层与持久化 grant 事实，**不能只改 `RunBudget.max_*`**。

---

## 2. Current Architecture（真实数据流）

### 2.1 组件与职责（与预算相关部分）

| 组件 | 位置 | 预算相关职责 | 权威边界 |
|---|---|---|---|
| Contracts | `backend/src/harness_core/contracts/` | `RunBudget`（不可变快照）、`RunState.budget_snapshot`、`RunRequest`（无 budget 字段）、`Profile.budget_limit`、`ChildDelegationPolicy.budget_limit`、`JournalCommit` | 只定义数据契约，不做决策 |
| Runtime | `runtime/engine.py`、`runtime/budget.py`、`runtime/approval.py`、`runtime/recovery.py` | 预算解析（admission）、计数/预留/结算、耗尽准入、终态提交、恢复重建 | **Run 唯一状态转换者**（ARCHITECTURE.md:63,117,126） |
| Loop | `loop/strategy.py`、`loop/state.py`、`loop/facts.py` | 纯决策：根据 LoopState 选择 `CallModel/InvokeTool/Finish/...` | **完全无预算感知**；不写状态、不执行 I/O |
| Policy | `policy/approval.py`、`policy/authorization.py`、`policy/digests.py` | `requires_human_approval`、`ToolPolicy.authorize`、digest | 纯函数，无 Port、无状态 |
| Journal/State | `ports/journal.py`、`state/commit.py`、`adapters/state/sqlite.py` | 原子提交 state/events/steps/intents/results/checkpoint/receipts；CAS 校验 | 单事务聚合；`BEGIN IMMEDIATE` 串行写者 |
| Model Gateway | `ports/models.py`、`adapters/model/chat_completions.py`、`runtime/model_calls.py` | 模型调用与流式协议；usage 可用性能力 | 不做预算决策；预算在 Runtime |
| Application/Host | `harness_application/sessions/service.py`、`harness_host/` | 用户命令入口、审批/恢复编排、模型注入、事件 SSE | 用户授权可信入口；不能绕过 Runtime 改状态 |

### 2.2 预算解析与创建点（Request → Profile/Budget Resolution → Runtime）

1. **Request 级预算：不存在。** `RunRequest` 字段为 `session_id, input, agent_profile_ref, client_request_id, run_options, reasoning, schema_version`（`contracts/execution.py:272-331`），无 budget 字段；`run_options.assert_no_authority_fields` 禁止请求携带权限类字段。【已证实】
2. **会话 Run**：`AgentRuntime.run()`（`engine.py:501-521`）只取 `request.input.text` → `_run_admitted(..., requested_budget=None)`（`engine.py:753-785`）→ `_effective_budget(profile, None)`。
3. **Task Run**：`_run_task_start`（`engine.py:552`）使用 `TaskRunStart.budget`（`contracts/task_query.py`）→ `_effective_budget(profile, start.budget)`（`engine.py:606`）；QUEUED 阶段再校验 `state.budget_snapshot == start.budget`，不一致即拒绝（`engine.py:738`）。
4. **Child Run**：`derive_child_scope(parent_budget=父当前剩余)` → `_minimum_budget(delegation.budget_limit, child_profile.budget_limit, parent=parent_budget)`（`contracts/child_run.py:213-275`、`engine.py:3729-3737,3811`）。
5. **合并规则：逐字段 `min`。** `_effective_budget`（`engine.py:7637`）：
   - `limits = (requested_budget, profile.budget_limit)` 去掉 `None`；
   - 每个维度 `minimum(name, template_default) = min(所有非 None limit, engine 模板默认值)`；
   - 返回 `replace(self._budget_template, max_model_calls=..., max_tool_calls=..., max_steps=..., max_input_tokens=..., max_output_tokens=...)`。
   - 含义：**任何一方（Request/Profile/Runtime 模板）都是每个字段的上限，合并结果只能更小；运行期没有任何代码会提高它。** 【已证实】
6. **默认模板**：`_default_budget()` = `(8,16,16)`（`engine.py:415`）；Host 组合 `RunBudget(8,16,16)`（`harness_host/composition.py:274-298`）；浏览器 Profile `(12,20,24)`（`otakuneko_backend/browser_agent.py:345,362-373`）；Task 默认 `(8,8,16,16384,2048)`（`harness_adapters/personal_task_query.py:43-49`）。

### 2.3 运行期计数与限制（Runtime 确定性监控）

- `RunBudgetTracker` 持有不可变 `RunBudget`（`runtime/budget.py:21`），每个动作返回新快照（`dataclasses.replace`）：
  - `start_model`（`:29`）：检查 `remaining_model_calls/steps`；v2 还检查 `reserved_model_calls==0`、estimator 版本一致、input/output 剩余足够；`used_steps+1`、`reserved_model_calls+1`、`reserved_*_tokens += 估算`。
  - `finish_model`（`:78`）：要求恰好 1 个预留；`used_model_calls+1`、`used_*_tokens += usage`（缺失计 0），把预留差额转入 `estimated_unknown_*`，清空 token 预留。
  - `start_tool`（`:110`）/`start_approval`（`:121`）：**共享 `used_steps`**（工具与审批各消耗 1 Step）；tool 额外 `reserved_tool_calls+1`。
  - `finish_tool`（`:126`）/`release_tool`（`:135`）：reserved → used / 仅释放预留。
  - **没有任何方法提高 `max_*`，也没有回滚 `used_*` 的方法**；预留可以释放（未派发工具），已 used 不可回滚。【已证实】
- 所有预算变化随 `_advance`（`engine.py:7454`）→ `JournalCommit` 提交（state + events + steps + intents + results + checkpoint + run_result + final_answer），再由 `validate_journal_commit`（`state/commit.py:41-334`）校验；SQLite 适配器 `BEGIN IMMEDIATE`（`adapters/state/sqlite.py:458-473`）串行化写者。【已证实】
- **无预算事件、无预算表、无预算流水。** `EventType`（`contracts/events.py:110`）不含 budget.*；schema v14（`adapters/state/schema.py:3`）无 budget 表。用量可审计性依赖 state 快照差值；`RunResult.usage_summary` 只有 `{model_calls, tool_calls, steps}`（`engine.py:7331-7345`、`contracts/execution.py:1059-1068`）。【已证实】

### 2.4 耗尽行为（当前实现）

- **模型调用入口硬边界**：`_call_model`（`engine.py:4564`）第一步即检查 `remaining_model_calls<=0 or remaining_steps<=0` → `_finish(FAILED, "budget_exhausted")`（`:4566-4569`），不会提交注定被拒的调用。token 剩余不足 → 同样 FAILED（`:4618,4626`）。【已证实】
- **工具准入前预留**：流式 `_start_ready_streamed_tools` 批量预检 `remaining_tool_calls<=0 or remaining_steps<=1` → 提案 REJECTED/budget_exhausted/BUDGET，不派发、不建 Step（`engine.py:5845-5856`）；非流式 `_invoke_tool` 同规则（`:6538-6552`）；审批前 `_request_approval` 同规则（`:6736-6753`）；派发兜底 `_dispatch_prepared_tool`（`:6873-6900`，有审批时 revoke）。【已证实】
- **受控终止**：`mark_budget_stop`（`engine.py:5258-5260`，另见 `:5386,5440,5500`）在 `remaining_steps<=0 or remaining_model_calls<=0` 时结清后 FAILED/budget_exhausted，不再让 Loop 提交被拒模型调用。【已证实】
- **旧 bug 是否仍存在？** ADR-0023 背景描述的“工具额度耗尽 → 模型继续提工具 → Runtime 反复 budget_exhausted → 工具不执行但模型调用/Step 继续消耗”在当前工作区**已基本修复**：被拒工具提案作为 observation 反馈模型；拒绝不消耗 Step；达到硬边界即受控终止。**残余风险**：`model_calls` 维度无预留（见 §3-F14），最后一步模型仍可输出 INVOKE 并导致“无终答的 FAILED”。【已证实 + 设计建议】

### 2.5 Loop 与终态

- `DefaultLoopStrategy.next_intent`（`loop/strategy.py`）只接受 `LoopState`，产出 `CallModel/InvokeTool/StartChildRun/Finish/Fail/...`；**Loop 不读取预算，也没有预算/终止事实**。Runtime 在执行意图时做预算门，或直接 `_finish` 绕过 Loop。【已证实】
- `_drive`（`engine.py:3571-3619`）每次迭代先查 cancellation/deadline，再分派意图；`Finish` → `_finish(SUCCEEDED, final)`；`Fail` → `_finish(FAILED, error_code)`。
- `_finish`（`engine.py:7262-7371`）是唯一终态入口：终态 status 校验、空 final → `empty_final_answer`、输出契约校验、未解决流式提案守卫、`run_finished` 事件、`RunResult`、`_advance`。**无 FINALIZING 状态、无 PARTIAL_SUCCESS；`final_output_ref` 仅 SUCCEEDED 写入**。【已证实】
- 工具集每 Run 冻结：`_call_model`（`engine.py:4633-4654`）首次冻结 `session.tool_definitions` 与 digest 基线，变化即 `FAILED/context_baseline_changed`。**因此现有机制无法在运行中途合法地“禁用工具”**。【已证实】

### 2.6 Journal 与恢复

- `resume`（`engine.py:1596`）：`ownership.hold` → `load_run` → `_resolve_profile`（必须精确命中 `state.profile_id/profile_version` 的冻结版本，否则 `RecoveryError`，`engine.py:7567`）→ `_apply_profile`（`engine.py:7584`，只校验身份/能力/deadline，不重算预算）→ 必须有 checkpoint（`:1666-1668`）→ `validate_checkpoint_authority`（`state/recovery.py:16-54`：同版本预算不一致即拒绝）→ `LoopState.from_checkpoint_dict` → replay facts → `RunBudgetTracker(state.budget_snapshot)`（`engine.py:1730`）。**恢复只信快照，不重读 Profile 预算、不重算 `_effective_budget`**。【已证实】
- `_effective_budget` 只在两处调用：`engine.py:606`（Task 新建）与 `:785`（会话/Run 新建）；resume 路径没有第三次调用。【已证实】
- 未决预留的恢复结算：`settle_unknown_model_call`（`state/recovery.py:57-81`）与 `settle_unknown_tool_call`（`:84-91`）把 reserved 转入 used/estimated_unknown，**从不回滚 used**；调用点 `engine.py:1868,2810,3450`。【已证实】
- 会话 Run 的原始用户文本**不持久化**：`resume(input_text: str | None)`（`engine.py:1601`）在 `input_text is None` 时抛 `"trusted input_text is required to resume this Run"`（`:1618-1627`）。→ 评估器/恢复若需要“原始目标”，必须由调用方重新提供或新增持久化事实。【已证实】

### 2.7 状态所有权一览

| 事实 | 权威所有者 | 持久化位置 | 现有变更入口 |
|---|---|---|---|
| 预算上限 + used/reserved | Runtime | `runs.state_json` → `RunState.budget_snapshot`；`checkpoints.checkpoint_json` | admission 解析（一次）；运行期 tracker 只改计数 |
| 预算变更历史 | 无 | 无 | **不存在** |
| Profile 预算上限 | Harness Application/Profile Registry | `profiles`（进程内注册表；Profile 快照随 state 冻结） | 运行期改 Profile 不影响已存在 Run（版本冻结） |
| 用户授权（工具审批） | Runtime + trusted command | `approvals` + `approval_command_receipts` | `submit_approval`（`engine.py:984`）→ `commit_approval_resolution`（`sqlite.py:1099-1162`） |
| 用户输入（ask-user） | Runtime + trusted command | `questions` + `user_input_command_receipts` | `submit_user_input`（`engine.py:1060`） |
| 子 Run 预算 | 父 Runtime 派生 | 子 RunState 快照 | 创建时派生；父运行期不记账 |

---

## 3. Verified Findings（逐条：结论 / 代码位置 / 当前执行行为 / 对 Adaptive Budget 影响）

### F01 预算在数据模型上已是 Run 持久状态，不是启动配置
- 结论【已证实】：`RunBudget` 是 frozen dataclass，作为 `RunState.budget_snapshot` 持久化，并随 checkpoint 复制。
- 代码：`contracts/execution.py:552`（RunBudget）、`contracts/execution.py:777-803`（RunState，`budget_snapshot` :783）、`state/checkpoint.py:40-72,117-144`。
- 行为：每次 `JournalCommit` 全量写入新快照；恢复读快照重建 tracker。
- 影响：**支持**在同 Run 上做受控预算变更——无需改存储模型即可携带新 `max_*`；关键在变更的授权与幂等，而不是持久化能力。

### F02 上限解析是「三方逐字段最小值」，且模板本身也是上限
- 结论【已证实】：`effective_budget = min(request_budget, profile_budget, template)` 逐字段成立；`RunRequest` 本身无预算字段，会话 Run 的 `request_budget` 恒为 `None`。
- 代码：`engine.py:7637 _effective_budget`、`engine.py:415 _default_budget`、`engine.py:785`、`engine.py:606`、`contracts/execution.py:272-331`。
- 行为：只会收紧、不会放宽；运行期无重算入口。
- 影响：**阻碍**——若扩容只改“当前分配”，任何重算/新派生都会压回原值；若改 `max_*` 而不引入独立授权上限，等于绕过原始授权。→ 必须拆分 `AuthorizationCap` 与 `Allocation`（§5-Q1/Q2）。

### F03 运行期没有任何提高上限的方法，也没有预算更新命令
- 结论【已证实】：`runtime/budget.py` 只提供 start/finish/release（计数推进）；命令平面 `commands.py`、`contracts/approval.py:292`、`contracts/interaction.py:384` 均无 budget 命令；`harness_application/sessions/service.py` 无预算相关方法。
- 代码：`runtime/budget.py:29-144`；`contracts/session.py`（Create/Cancel/Resume 命令）；`runtime/commands.py:71`。
- 行为：唯一能“改预算”的方式是修改代码/新建 Run。
- 影响：**执行路径缺失**（非数据模型缺失）。

### F04 `validate_journal_commit` 不校验预算变更合法性
- 结论【已证实】：该函数校验 CAS、事件序列、Step 不可重写、Invocation/Result、Approval/Question 状态机、run_result/final_answer 不可变，但**完全没有 budget_snapshot 的单调性/差分/上限校验**。
- 代码：`state/commit.py:41-334`（无 budget 分支）。
- 行为：任何通过 `RunBudget.__post_init__` 校验的快照都能随 `state_version+1` 提交。
- 影响：**既提供机会也构成风险**——未来预算 grant 必须在此处补“变更只能来自合法 grant 事实、used 不得减少、不得超过授权上限”的不变量。

### F05 预算变更是“全量快照替换”，天然可表达同 Run 追加
- 结论【已证实】：`_advance` 每次提交 `budget_snapshot=session.budget.budget`（`engine.py:7434,7484,7551`）；终态提交也携带快照（`engine.py:1295-1336`）。
- 行为：追加只需构造新 `RunBudget`（保留 used/reserved、提高 max），其余流程不变。
- 影响：**降低实现难度**；但必须配合 F04 的不变量与 grant 收据。

### F06 计数生命周期完整但不可回滚
- 结论【已证实】：Step 由 model/tool/approval 共享消耗；model 预留 → 结算（或 unknown）；tool 预留 → finish/release；token 预留 → 实报/unknown。
- 代码：`runtime/budget.py:29-144`；`engine.py:5845-5856,6538-6552,6736-6753`；`state/recovery.py:57-91`。
- 行为：释放只针对未派发工具的 `reserved_tool_calls`；`used_*` 永不减少。
- 影响：**扩容不得重置计数**（实现上天然满足，因为只改 max）；评估器/审批不得消耗 Loop Step（否则污染配额语义）。

### F07 内存与 Journal 不一致由 CAS + checkpoint 校验兜底
- 结论【已证实】：加载/恢复时 `validate_checkpoint_authority` 在同版本下要求 `checkpoint.budget_snapshot == state.budget_snapshot`，否则 `RecoveryError`；提交时 CAS 拒绝旧版本。
- 代码：`state/recovery.py:32-36`；`state/commit.py:58-64`；`sqlite.py:458-473`。
- 影响：**支持**扩容恢复一致性；新 grant 也必须走同一 CAS/事务。

### F08 跨进程一致性靠数据库写锁，不靠内存状态
- 结论【已证实】：SQLite `BEGIN IMMEDIATE` + 行级校验串行化写者；`journal_leases`/`run_owners` 限制单 Run 单写者。
- 代码：`adapters/state/sqlite.py:458-473,1099-1162`；`ports/recovery.py:22-69`；`runtime/ownership.py`。
- 影响：预算 grant 的“只应用一次”可复用命令幂等 + receipt + CAS；无需新并发机制。

### F09 预算耗尽的第一道门在 Runtime，不在 Loop
- 结论【已证实】：Loop 无预算感知；Runtime 在模型调用入口、工具准入、审批准入、派发兜底四处检查。
- 代码：`engine.py:4566`、`:5845`、`:6538`、`:6736`、`:6873`；`loop/strategy.py`。
- 影响：**Budget Governor 应放 Runtime**（§D/§5-Q?），Loop 保持纯决策。

### F10 工具耗尽时提案被拒且反馈给模型，不消耗 Step
- 结论【已证实】：REJECTED ToolResult（`budget_exhausted`/BUDGET）计入 observation，下一轮模型可见；不派发 Adapter、不建 Step。
- 代码：`engine.py:5845-5856,5947-5971`；测试断言：`test_tool_budget_wrap_up.py`、`test_core_v2_tool_budget_rejection.py`（静态阅读）。
- 影响：**支持**方案 A 的“软性 wrap-up”已具备部分机制。

### F11 `model_calls` 维度没有预留，最后一步仍可能“无终答”
- 结论【已证实（机制）+ 设计建议（修复）】：工具准入不看 `remaining_model_calls`；最后 1 Step 的模型调用若返回 INVOKE，工具被拒后 Loop 再 CallModel → `_call_model` 因 `remaining_steps<=0` 直接 FAILED，模型没有机会作答；若剩余 Step 充足但 model_calls 耗尽，同理。
- 代码：`engine.py:4566-4569`、`:5845-5856`；ADR-0023 只预留 Step。
- 影响：**必须**为“最终回答”预留 model call + Step（§G）。

### F12 无最终回答专用状态/模式
- 结论【已证实】：`RunStatus` 无 FINALIZING；`RunState` 无 phase/mode；工具定义 Run 内冻结；`Finish` 只能由模型 decision FINAL 触发（Loop）。
- 代码：`contracts/execution.py:95-174`、`engine.py:4633-4654`、`loop/strategy.py`。
- 影响：方案 B（显式状态）需动 RunStatus/转移表/checkpoint 白名单/恢复重放/事件/HTTP/前端 + ADR；收益需慎重（§B2）。

### F13 不能通过 ModelRequest 禁用工具
- 结论【已证实】：`ModelRequest` 无 `tool_choice` 字段（全仓 grep 0 命中）；`model_policy` 仅采样参数白名单（`adapters/model/features.py:16-26`）；Adapter 只在 `tool_definitions` 非空时发送 tools（`chat_completions.py:472-475`）。
- 影响：**软禁**（不发送工具定义）在 Adapter 可行，但 Runtime 的工具基线冻结校验会判 `context_baseline_changed`（`engine.py:4633-4654`）→ 需要受信 `tools_suppressed` 投影 + baseline 豁免；若模型仍返回 tool_calls，`_parse_tool_calls` 抛 `ProviderToolCallError`（`chat_completions.py:728-734`）→ 协议错误 FAILED。

### F14 终态语义无法表达“部分完成”
- 结论【已证实】：`RunResult` 字段为 `run_id/status/finished_at/final_output_ref/safe_error_code/usage_summary`；`final_output_ref` 仅 SUCCEEDED；`RunFinished` 事件也不含结构化完成原因；HTTP 层用 `_SAFE_TERMINAL_ERRORS` 掩码 + `_budget_exhausted_dimension` 事后推导维度（`otakuneko_backend/agent_http_api.py:65,69-81`）。
- 影响：Adaptive Budget 的“预算终止/部分完成”若要在程序层消费，需新增结构化字段（并非必须新状态）。

### F15 Tool Approval 是 invocation-bound，无法承载预算资源审批
- 结论【已证实】：`ApprovalRequest` 必须携带 `invocation_id/capability_id/action_id/arguments_digest/resource_digest`；`create_approval_request` 签名要求 `ToolInvocation + CapabilityDefinition`；`validate_approval_binding` 强校验；`validate_journal_commit` 禁止直接写 APPROVED。
- 代码：`contracts/approval.py:79-300`、`runtime/approval.py:76-208`、`state/commit.py:211-255`。
- 影响：需抽象通用资源审批或新增 BudgetGrantApproval；可复用命令幂等/CAS/receipt/actor 校验/等待恢复。

### F16 审批命令的幂等/CAS 模式可直接复用
- 结论【已证实】：`submit_approval` 用 `command_id` + `digest` 幂等，`expected_state_version` CAS，写入 `ApprovalCommandReceipt`；SQLite `commit_approval_resolution` 先查 receipt 再校验状态与审批值，单事务。
- 代码：`engine.py:984-1043`、`sqlite.py:1099-1162`。
- 影响：预算 grant 命令可照此模式实现（新 receipt 表或复用通用 command receipt）。

### F17 审批本身消耗 Step，且预算耗尽会 revoke 未决审批
- 结论【已证实】：`_request_approval` 调 `start_approval()` 消耗 1 Step（`engine.py:6753`）；预算门触发时 `_fail_approval(REVOKED,"budget_exhausted")`（`engine.py:6873-6900`）。
- 影响：Adaptive Budget 的“预算审批”若走同一等待态，必须定义它是否消耗 Step（建议**不消耗**，或计入独立配额），否则审批越多越接近耗尽——逻辑自洽性风险。

### F18 前端已有“预算耗尽/未执行/维度”最小可见性，但没有步骤进度与扩容交互
- 结论【已证实】：`budget_dimension` 由 HTTP 从 `state.budget_snapshot` 推导（`agent_http_api.py:69-81,242-245`）；前端 rejected 显示“未执行”（`frontend/src/lib/activityTimeline.ts:113`、`runFailure.ts`）；`AgentRunStatus.budget_dimension` 类型（`client.ts:71`）；审批横幅/操作已有（`frontend/src/components/chat/index.tsx:1477-1588,1825-1830`）；`UsageIndicator` 只在非 agent 模式展示（`ChatInput.tsx:303`），agent chat 无 token/step 用量。
- 影响：可扩展，但需新事件/字段与 UI 组件；不要复用“审批”视觉混同高风险工具授权。

### F19 子 Run 预算派生是“父剩余快照”，父不记账
- 结论【已证实】：`derive_child_scope` 以父当前剩余做 min；`_start_child_run`/`_complete_child` 不调用父 tracker；父 checkpoint 单值 pending ref → 子 Run 串行。
- 代码：`contracts/child_run.py:213-275`、`engine.py:3623-3844`、`state/checkpoint.py`。
- 影响：Adaptive Budget 对 Subagent 必须先建“父池 + 子预留”；否则扩容/并行会超配。

### F20 无 Adaptive Budget/扩容实现或设计文档
- 结论【已证实】：全仓 grep `Adaptive Budget|扩容|top_up|budget grant` 无既有代码/设计；现有 `ADR-0023` 只处理 wrap-up/终止，不涵盖动态扩容。
- 影响：本审计为净新增设计，无既有实现可复用，需新 ADR。

### F21 独立模型调用先例存在但绕过 Port
- 结论【已证实】：会话标题生成由 `harness_application/sessions/titles.py` + `harness_host/session_title_runtime.py`（后台 worker、持久 job store、重试、进程内 target/credential）编排，实际 HTTP 调用在 `harness_host/session_title.py` 直接 `httpx`；不记 usage/Journal，无工具。
- 影响：评估器可借鉴其“旁路任务 + 持久 job + 有界重试”结构，但应走 ModelGateway Port 并补 invocation 审计（§C1）。

### F22 预算相关测试只覆盖“耗尽/收尾”，无“扩容/审批/恢复后扩容”
- 结论【已证实】：现有测试覆盖 wrap-up、reject、restart 累计账本、notice、budget_dimension；无 adaptive/expansion/grant/approval-for-budget 测试。
- 影响：任何扩容实现必须先补契约测试与故障注入测试（§J）。

---

## 4. Architecture Gap Matrix

| 目标能力 | 当前支持程度 | 主要阻碍（含证据） | 建议修改位置 | 风险 |
|---|---|---|---|---|
| 1. 初始复杂度评估（Run 前） | **未覆盖**（无评估器）；入站只有 `RunRequest` 文本/Profile | 无评估器契约；Run 前可读上下文边界未定义（会话历史/Memory 非默认可见）；`RunRequest` 无预算字段 | `harness_application` 新增 Evaluator Service + 新 Port（读 session 摘要/Profile）；Host 注入；仅影响初始 allocation，不写 Run 状态 | 评估延迟/成本；把敏感会话内容送给外部模型；评估失败阻塞启动 |
| 2. 初始预算分配 | **部分支持**：三方 min 已存在，但只是上限合并，不是“按复杂度分配” | `_effective_budget` 只会收紧；Request 无预算输入；没有 tier/policy 概念 | `policy/` 新增纯函数 `initial_allocation(profile×request×tier×absolute_cap)`；`engine.py:785/606` 调用；`RunBudget` 增 `authorization_cap` 语义 | 改变默认预算影响所有 Run；向后兼容（老请求无 tier） |
| 3. 运行时预算监控 | **已支持（计数/门限）**：tracker + 四处准入 + notice | 监控只服务“拒绝/收尾”，不产出“临界事件”；notice 只是提示文本，无 durable 触发事实 | `runtime/engine.py`：阈值处派生确定性触发（幂等条件由 `budget_snapshot` 推导）；新增 EventType/observation（建议不新增 Loop fact） | 触发抖动/重复触发；阈值与现有 notice 阈值一致性 |
| 4. 临界扩容评估 | **未覆盖** | 无评估器调用入口；无法从 Journal 构造可信输入（原始目标不持久化、无预算流水、无连续失败聚合） | `harness_application` Evaluator；输入只读 `RunJournalPort` + `RunState`/steps/events/facts；输出建议 JSON（strict schema） | 输入可信度/成本；评估器被当“第二决策者”；无限递归 |
| 5. 自动扩容（预授权内） | **未覆盖** | 无授权上限与当前分配拆分；无 policy cap 事实；无 grant 命令 | `contracts/` 新增 BudgetGrant/Receipt；`policy/` 新增 `preauthorized_growth_cap`；`runtime/` 新增 Governor 应用 grant（保留 used/reserved） | 自动扩容=绕过用户授权（必须在绝对上限内）；重复应用 |
| 6. 用户审批（超预授权） | **未覆盖**（审批仅工具） | `ApprovalRequest` invocation-bound；无资源审批 | 抽象 ResourceApproval 或新增 BudgetGrantApproval；复用命令幂等/CAS/receipt；`WAITING_APPROVAL` 语义扩展或新等待态 | 用户把“扩容审批”误当“高风险工具授权”；UI/审计混淆 |
| 7. 同 Run 预算更新 | **未覆盖（执行路径）**，数据模型可承载 | 无更新入口；`_effective_budget` min 规则；恢复只信快照但快照可被伪造（无 commit 校验） | `contracts/execution.py`（RunState 增 grant 链或 `budget_generation`）；`state/commit.py` 增 grant 不变量；`engine.py` 新命令 `submit_budget_grant` + `_advance` 原子提交 | 突破原始授权；used 计数被重置；并发重复应用 |
| 8. Journal 持久化（预算事实） | **部分支持**：快照随 state 持久化；无预算事实/事件/收据 | 无 budget grant 表/事件；无授权上限单调校验；无 evaluator invocation 记录 | 新 schema v15（grant + command receipt + evaluator invocation）；`JournalCommit` 扩展；`commit.py` 校验；`projector` 新事件 | schema 迁移/兼容旧 Run；Replay 一致性 |
| 9. Finalization | **部分支持**：软收尾（notice + 拒绝工具）；无强制模式 | 不能禁工具（无 tool_choice；基线冻结）；model_calls 无预留；无完成原因结构 | `engine.py` wrap-up：受信 `tools_suppressed` 投影 + 最终回答 model call/Step 双预留 + 一次重试（可选）；`RunResult` 增 completion_status/termination_reason；不必新 RunStatus | 依赖模型配合；Adapter 空 tools 的 Provider 兼容；恢复重放 |
| 10. Subagent 预算继承 | **部分支持（派生）**：min(父剩余, delegation, child profile)；串行 | 父不记账/不扣减；单值 pending ref；并行必超配；无预算扩容对象 | `contracts/child_run.py` 增父池预留语义；`runtime` 父池 ledger（total + reserved_for_children）；grant 审批对象=父池 | 多子聚合超配；父池与子快照恢复一致性 |

---

## 5. Critical Design Questions（8 问）

**Q1. 预算应被视为「不可变授权上限」还是「可动态调整的运行额度」？**
现状两者合一。**建议明确二分**：`AuthorizationCap`（用户/Profile/部署授予的绝对上限，运行期只能由可信用户命令提高，且不得超过部署绝对上限）与 `Allocation`（当前允许使用的额度，Runtime 可在 cap 内调整）。两者都必须持久化；`RunBudget` 拆分或增加 `authorized_*` 字段。【设计建议】

**Q2. 是否必须分离授权上限与当前分配？**
**必须。** 否则：`min` 规则重算会压回（F02）；直接改 `max_*` 无法区分“授权扩容”与“篡改”。最小实现：`RunState` 增 `budget_grant_chain_ref`/`authorized_budget`（或 `budget_generation` + 独立 grant 表），`RunBudget` 继续作为“当前分配+计数”。【设计建议】

**Q3. 是否需要新的 Loop 状态（FINALIZING）？**
**不需要。** Loop 保持纯决策；wrap-up 是 Runtime 的执行约束（拒绝工具、强制收尾提示、预留终答），条件可由持久化 `budget_snapshot` 幂等推导。若未来需要“可暂停/可重试的最终回答”，应把 phase 放 `RunState`/Runtime，而非 LoopState。【设计建议，方案 A 优于 B】

**Q4. Evaluator 是独立 Model Gateway 调用还是 Subagent Run？**
**独立调用**。避免引入第二套 Run 生命周期、状态机与工具/策略；Evaluator 只读事实、输出建议 JSON、有独立超时/模型/额度。需要新 Port/扩展 `ModelRequest` 的调用身份（现强制 `run_id/trace_id`，可用 `run_id` + 独立 `evaluator_invocation_id` 或放宽为 `invocation_id`），并记录 usage/失败审计。【设计建议】

**Q5. 审批复用 Tool Approval 还是抽象通用 Approval？**
**抽象通用资源审批**（`resource_kind: tool_invocation | budget_grant`），或新增 BudgetGrantApproval 但复用同一命令/收据/CAS/等待恢复机制。绝不能把预算审批塞进 tool invocation 语义（digest、display、binding 会失真，且用户误解为工具授权）。【设计建议】

**Q6. 如何保证扩容崩溃恢复后只应用一次？**
组合：①用户审批命令 `command_id` + digest + receipt（照 `submit_approval` 模式）；②应用 grant 时以 `expected_state_version` CAS + 单事务 `JournalCommit`（state+grant fact+receipt+event 同事务）；③grant 事实带 `grant_id`，`validate_journal_commit` 拒绝同一 grant 重复应用/used 减少/超 cap；④recovery 只按已提交 grant 集合重建 allocation。7 个故障场景见 §附录 E2。【设计建议（机制已具备）】

**Q7. 如何避免评估与审批无限递归？**
硬约束：①每次 Run 的评估次数上限（确定性计数，持久化）；②Evaluator 调用自身有独立额度/超时，且**不允许触发新的评估**；③触发条件单调（仅在跨过阈值且无未决申请时触发一次）；④申请必须绑定 `trigger_generation`，同代只能有一个未决申请。【设计建议】

**Q8. 如何避免扩容突破 Step/Model Call/Token/Deadline 等其他限制？**
扩容只提高被授权维度，且必须同时校验：①其他维度绝对值上限（部署/Profile 绝对上限）；②`deadline` 与预算解耦（扩容不延长 deadline）；③token 扩容需重新估算 input/output 预算与 context capacity；④扩容后的 `RunBudget.__post_init__` 不变式（used+reserved ≤ max）。建议在 grant 命令中一次性提交“维度→增量”集合，Runtime 逐维度校验。【设计建议】

---

## 6. Recommended Architecture（≤3 方案对比 + 推荐）

### 6.1 方案 S1：最小修改（只补 wrap-up + 手动追加命令，不做自动扩容）

- 修改模块：`runtime/engine.py`（wrap-up：`tools_suppressed` 投影、最终回答 model call/step 预留、completion 原因）、`contracts/execution.py`（RunResult 增字段）、`state/commit.py`（预算变更不变量）、`runtime/commands.py` + `contracts`（一条 `submit_budget_grant` 命令 + receipt）、`sqlite.py` 新 receipt 表/或复用 loop_facts、HTTP/前端。
- 新增持久化：grant receipt 表（schema v15）。
- 优点：改动集中、可增量交付；不引入新状态与评估器。
- 缺点：没有“复杂度评估/自动扩容”，需要用户或外部触发追加；不解决 Subagent 池。
- 适用：短中期生产安全底线。

### 6.2 方案 S2：推荐分层（Authorization/Allocation 拆分 + Runtime Governor + 旁路 Evaluator + 通用资源审批）

- 修改模块：
  - Contracts：`RunBudget`/`RunState` 增授权额度与 grant 代际；新增 `BudgetGrant`、`BudgetGrantRequest/Receipt`、`ResourceApproval`（或扩展 ApprovalRequest 的 resource_kind）；`RunResult` 增 `completion_status/termination_reason`；`EventType` 增 BUDGET_* 事件。
  - Journal：新 schema v15（budget_grants、budget_command_receipts、evaluator_invocations）；`JournalCommit` 扩展；`state/commit.py` 增 grant 链/单调/上限校验；`recovery` 按 grant 链重建。
  - Policy：`budget_policy`（绝对上限、预授权增长率/次数、初始 tier 建议）。
  - Runtime：`BudgetGovernor`（阈值触发、申请、应用、单调/幂等），执行控制仍由 engine 完成；`runtime/budget.py` 增 allocation 更新方法（永不改 used）。
  - Application/Host：`BudgetEvaluatorService`（独立 ModelGateway 调用、结构化建议、缓存、失败降级、独立额度/审计）。
  - Approval：通用资源审批；`WAITING_APPROVAL` 复用于预算审批（带 resource_kind），或新增等待态（不建议首版）。
  - 前端：进度/扩容申请/审批卡片 + 预算事件。
- 优点：与 ARCHITECTURE 的所有权/信任边界兼容（Runtime 执行、Policy 纯函数、Journal-first、审批可信命令）；可分期落地；为 Subagent 总池预留扩展点。
- 缺点：契约改动面大（RunBudget/RunState/schema/事件/前端），需要 ADR 与兼容策略。

### 6.3 方案 S3：完整 Adaptive Budget（S2 + 自动复杂度评估 + 自动审批 + 多 Agent 总池 + Finalization 状态机）

- 内容：每 Run 前 LLM 复杂度评估、自动配额、动态评估器、自动审批、并行子 Agent 总池、显式 FINALIZING/partial 状态。
- 优点：能力完整。
- 缺点：状态机/持久化/前端/测试面最大；模型调用非幂等，恢复重放与计费风险最高；与现行“预算耗尽即受控失败”的 ADR 语义冲突需要重写 ADR；评估器成为新的信任/成本中心。
- 结论：**不建议一期做全量**；S3 只作为演进方向。

### 6.4 对比表与推荐

| 维度 | S1 最小 | S2 推荐 | S3 完整 |
|---|---|---|---|
| 修改模块 | Runtime + 少量契约 + 1 命令 | Contracts/State/Journal/Runtime/Policy/Application/Host/前端 | 全部 + 新状态机 + 多 Agent |
| 新增接口/持久化 | 1 receipt 表 | grant/审批/评估器 3 类事实 + 事件 | 同上 + phase/partial + 总池 |
| 架构原则兼容 | 高 | 高（Runtime 执行、Policy 纯、Journal-first） | 中（新状态机/信任面扩大） |
| 实施复杂度 | 低 | 中高 | 高 |
| 测试难度 | 中 | 高（故障注入/幂等/恢复） | 很高 |
| Subagent 扩展性 | 低 | 中（预留父池接口） | 高 |
| 是否解决用户 8 条机制 | 部分（⑦ Finalization） | 大部分（①–⑧，除自动复杂度评估可后置） | 全部 |

**推荐 S2，理由**：①它把“授权上限 vs 当前分配”这一核心语义一次性修正，避免后续所有扩容/多 Agent 需求重复踩坑；②Runtime 执行 + Policy 纯函数 + 可信命令 + Journal 事实的组合与现有架构同构，复用已证实的 CAS/幂等/收据/恢复机制；③评估器作为旁路服务，不污染 Loop/Run 状态机；④Subagent 总池可作为 S2 的后续阶段自然接入。

---

## 7. Suggested Implementation Phases（依赖顺序；本次不执行）

| 阶段 | 目标 | 修改范围 | 必要契约 | 验收标准 | 前置依赖 |
|---|---|---|---|---|---|
| P0 契约与事实 | 明确 AuthorizationCap/Allocation，定义 BudgetGrant 与 receipt | `contracts/execution.py`、`contracts/budget.py`（新）、`contracts/journal.py`、`contracts/events.py`、`state/commit.py`、schema v15、`adapters/state/*` | RunBudget/RunState 新字段 + BudgetGrant/Receipt + 事件；commit 不变量（used 单调、grant 链、绝对上限） | 契约测试：grant 只能增加 max、used 不变；非法 grant 被 JournalCommit 拒绝；旧 Run 反序列化兼容 | — |
| P1 授权与审批 | 预算审批命令、通用资源审批（或 grant approval）、幂等/CAS/收据 | `contracts/approval.py`、`runtime/approval.py`、`runtime/commands.py`、`engine.py`、`harness_application/sessions/service.py`、`adapters/state/sqlite.py` | ApprovalResourceKind/budget approval + receipt；`submit_budget_grant`；等待/恢复语义 | 测试：重复命令幂等；并发 CAS 冲突；审批后同 Run 预算生效且 used 保持；页面重开/恢复一致 | P0 |
| P2 Governor 监控与自动扩容 | Runtime 内确定性阈值触发 + 预授权自动扩容（绝对上限内） | `runtime/engine.py`（或 `runtime/governor.py`）、`policy/budget.py`、`contracts/events.py`、HTTP 投影 | 触发条件/评估次数上限/绝对上限 policy；预算事件 | 测试：临界触发一次；预授权内自批；超绝对上限强制人工；不消耗 Loop Step；恢复后不重复触发 | P0/P1 |
| P3 评估器（独立调用） | Run 前评估 + 运行期建议；严格 JSON 输出；失败降级 | `harness_application/budget_evaluator.py`、新 Port/扩展 ModelGateway 调用上下文、`harness_host` 注入、`evaluator_invocations` 持久化 | Evaluator 请求/响应 schema；独立模型/超时/额度；usage/失败审计 | 测试：结构化输出校验；超时/失败降级默认预算；缓存命中；不写 Run 状态 | P0（+ P2 触发） |
| P4 Finalization 完善 | 强制 wrap-up（不新增 RunStatus）+ 最终回答双预留 + completion 原因 | `engine.py`（`tools_suppressed`、`final_answer_reserved`、`_call_model` 双预留）、`contracts/execution.py`（RunResult）、`context/builder.py`、HTTP/前端 | 受信 tool suppression 投影；completion_status/termination_reason；budget_dimension 已有 | 测试：最后模型仍提工具→被拒且仍有终答（或明确 partial）；model_calls 耗尽前预留一次调用；恢复重放不重复计费 | P0 |
| P5 Subagent 父池 | 父池 total/reserved_for_children，子额度预留/结算，并行安全 | `contracts/child_run.py`、`engine.py` 父子路径、`state/checkpoint`、`state/commit.py` | 父池 ledger 事实 + 子预留/释放；grant 审批对象=父池 | 测试：顺序多子不超配；并行预留；父取消/子失败结算；恢复一致 | P1–P4 |

---

## 8. Open Questions（仅无法从代码/文档确定、需架构决策者）

1. **授权上限来源与优先级**：Profile、用户显式授权、部署绝对上限三者的语义关系？是否允许 Profile 作为“默认预授权”而用户命令是“追加授权”？
   - 可选：A) Profile=上限，用户只能收紧；B) Profile=建议值，用户授权可提高到部署 cap；C) 双层（Profile 预授权 + 用户单次授权）。推荐 **C**。
2. **预授权自动扩容的额度与次数**：例如“单 Run 自动扩容 ≤ 初始 50% 且 ≤ 2 次”，需要产品/安全定值。
3. **评估器可读上下文的隐私边界**：是否允许读会话全文/长期记忆/工具结果？默认建议只允许 `RunState + 预算 + 步摘要 + 结构化 Completion 摘要`，敏感内容需显式开关。
4. **最终回答是否允许一次重试**：模型调用非幂等，重试会重复计费；是否用“同一 budget 内的第二次调用”或“独立 finalization 配额”？
5. **是否新增 WAITING_BUDGET_APPROVAL 等待态**：复用 `WAITING_APPROVAL` + resource_kind 更轻；但用户/前端语义可能混淆。
6. **PARTIAL_SUCCESS 与 completion_status 的取舍**：推荐“不新增 RunStatus、结构化 completion_status”；需产品确认前端/统计口径。
7. **Token 维度是否允许扩容**：token 扩容会影响 ContextSnapshot 预算与 Provider 输出上限（`output_reserve_tokens`），需确认是否与 Step/Tool 扩容同批。
8. **多 Agent 总池的层级模型**：父池 = 初始 + 扩容？子池借出是否归还？是否允许子扩容反作用于父池？
9. **评估器模型选择与费用归属**：是否计入 Run 的 model_calls/token 预算（建议**不计入**，独立额度与独立账本），否则评估本身会消耗被评估的资源。
10. **旧 Run 兼容**：schema v14 的 RunState 无 grant 链，升级后是否需要“一次性补授权上限事实”，或只允许新 Run 使用 Adaptive Budget？

---

## 附录 A：A–J 问题逐项回答

### A1 预算模型（定位/维度/所有权/合并/运行期可变性）

| 问题 | 回答 | 证据 |
|---|---|---|
| `RunBudget` 定位 | 不可变数据快照，含上限、used、reserved、token 估算账本 | `contracts/execution.py:552-773`、`runtime/budget.py:21` |
| `BudgetTracker` | Runtime 内唯一计数器：start/finish/release，返回新快照 | `runtime/budget.py:21-144` |
| Runtime 预算状态 | `_RunSession.budget`（运行时）+ `RunState.budget_snapshot`（持久） | `engine.py:338-374`（_RunSession）、`:777-803`（RunState） |
| Run Profile 预算 | `Profile.budget_limit: RunBudget|None`（另有 ChildDelegationPolicy.budget_limit） | `contracts/profile.py:115,255,285-286` |
| Request 级预算 | **不存在**；`RunRequest` 无 budget 字段，`run_options` 禁权限字段 | `contracts/execution.py:272-331` |
| Runtime 默认模板 | `(8,16,16)`；Host/浏览器/Task 各有默认 | `engine.py:415`、`composition.py:274-298`、`browser_agent.py:345,362-373`、`personal_task_query.py:43-49` |
| 维度 | model_calls / tool_calls / steps / max_input_tokens / max_output_tokens + used/reserved | `contracts/execution.py:555-573` |
| 限制对象 | 单个 Run（子 Run 独立快照） | 同上；`contracts/child_run.py:231-275` |
| 创建点 | 会话 Run `engine.py:785`；Task `engine.py:606`；Child `engine.py:3811` | 同左 |
| 最终决定权 | `_effective_budget` 逐字段 min（Request/Profile/Runtime 模板），任何一方只能收紧 | `engine.py:7637-7674` |
| 逐字段 min？ | **是** | 同上 |
| 运行期可否改变上限 | **不能**（无入口；tracker 只会增加 used/reserved） | `runtime/budget.py:29-144`、`runtime/commands.py` |
| 安全更新入口 | **无** | 同上；无 budget 命令/审批 |
| 若不允许：数据模型还是执行路径缺失？ | **执行路径（授权/审批/命令/事实）缺失**；数据模型可承载（F04/F05） | `state/commit.py:41-334`、`engine.py:7454 _advance` |
| `min(profile, request, runtime)` 下能否只改某一字段？ | **不能只改分配值**：重算会压回；必须引入独立授权上限并让“分配”可超过旧分配而 ≤ 授权上限 | F02/Q1-Q2 |
| 特别声明 | **不能把突破原始授权上限伪装成普通预算追加**：任何 `max_*` 变更必须来自可信 grant 事实（含授权上限校验），且不得重置/回退 used/reserved；否则等同越权 | 本审计设计建议 |

### A2 计数生命周期

| 问题 | 回答 | 证据 |
|---|---|---|
| Step 何时增加 | model 调用前（`start_model`）、工具派发前（`start_tool`）、审批创建前（`start_approval`） | `runtime/budget.py:29,110,121`；`engine.py:4892` 附近、`:6538` 后、`:6753` |
| Model Call 何时增加 | 预留 `reserved_model_calls+1`，完成后转 used | `budget.py:29,78` |
| Tool Call 何时增加 | 派发前 reserved+1；完成转 used；未派发可 release | `budget.py:110,126,135` |
| Token 何时增加 | 调用前预留估算；完成后 used += 实报；未知用量转 estimated_unknown | `budget.py:29-108`；`state/recovery.py:57-81` |
| Deadline | 不占预算；`ExecutionContext.deadline` + `_await_controlled` 取消/超时，`TIMED_OUT` 结算 | `contracts/execution.py:335-360`；`engine.py:7168-7254` |
| 已预留未执行工具额度 | 可释放（`release_tool`），在 `_complete_streamed_tool` 依 dispatch 状态选择 finish/release | `budget.py:135`；`engine.py:6143-6160` |
| 有无回滚 | **无 used 回滚**；只有预留释放与 unknown 结算 | `runtime/budget.py` 全文 |
| 恢复时如何重建 | `RunBudgetTracker(state.budget_snapshot)`；未决预留按 settle_unknown 结算 | `engine.py:1730,1868,2810,3450` |
| 内存与 Journal 不一致 | CAS 拒绝陈旧提交；checkpoint 与 state 预算不一致 → RecoveryError | `state/commit.py:58-64`；`state/recovery.py:32-36` |
| 并行工具计数竞争 | 单 Run 单事件循环内串行准入（先 start_tool 再派发）；批内先预检 | `engine.py:5747-5971`、`:6469-6552` |
| 跨进程一致性 | SQLite `BEGIN IMMEDIATE` + lease/ownership | `sqlite.py:458-473`；`ports/recovery.py:22-69` |
| 重复执行/重复扣费/重复释放风险 | 工具：invocation/attempt 规则 + idempotency 防重复结果；释放只对 reserved，重复释放会失败（需 reserved≥1）；模型调用：**恢复重放可能重复发起**（非幂等，ADR-0023 不承诺 exactly-once） | `state/commit.py:132-209`；`budget.py:135`；`contracts/recovery.py:71` |

### B1 耗尽行为矩阵

| 场景 | 当前行为 | 证据 |
|---|---|---|
| `max_tool_calls` 耗尽（仍有 Step/model_calls） | 工具提案 REJECTED/budget_exhausted（不派发/不耗 Step，作为 observation 反馈模型）；可继续模型调用并收尾（可能 SUCCEEDED） | `engine.py:5845-5856,6538-6552`；`test_tool_budget_wrap_up`、`test_batch02_vertical_slice`（静态） |
| `max_steps` 耗尽 | 工具/审批准入被拒（remaining_steps<=1 时）；`_call_model` 入口 steps<=0 → FAILED/budget_exhausted；`mark_budget_stop` 先结清再终止 | `engine.py:4566,5258,5845` |
| `max_model_calls` 耗尽 | 下一次 `_call_model` 直接 FAILED/budget_exhausted；但工具准入**不看** model_calls（最后模型可先执行工具） | `engine.py:4566`；§F11 |
| Deadline | `_await_controlled` 取消进行中模型/工具 → CANCELLED/TIMED_OUT 结算；Run `_finish(TIMED_OUT, "deadline_exceeded")` | `engine.py:7168-7254,6105-6141`；`_drive:3582-3587` |
| 多项同时耗尽 | 入口检查顺序决定首个错误：`_call_model` 报 budget_exhausted；deadline/cancel 在迭代顶部优先 | `engine.py:4564-4569`、`:3571-3619` |
| 首次工具调用即超预算（`max_tool_calls=0`） | 流式/非流式均先走预检：提案 REJECTED（不派发），若仍有 model/steps 可收尾；`_StreamToolBudgetExhausted` 只在“预检通过但 start_tool 失败且 used/reserved 均 0”时触发 | `engine.py:5845-5856,5885-5895,6538-6552`；`test_batch02_vertical_slice` |
| 是否直接 FAILED | 只有 steps/model_calls 硬边界、以及无可用终答空间的场景；工具额度耗尽本身不直接 FAILED | 同上 |
| 终止优先级 | 先结清已接纳工具结果/拒绝处置，再 `_finish`；审批未决时 revoke | `engine.py:6873-6900`、`mark_budget_stop` |
| 旧行为是否仍存在 | **基本不存在**：拒绝反馈、不耗 Step、受控终止已实现；残余风险=model_calls 无预留导致的“无终答 FAILED” | F10/F11/ADR-0023 |

### B2 Loop 与 Finalization

| 问题 | 回答 | 证据 |
|---|---|---|
| 最终回答专用状态 | **无**（FINAL 只是模型 Decision；Finish 是 LoopIntent） | `contracts/models.py`（ModelDecision）、`loop/intents.py`、`contracts/execution.py:95-112` |
| Runtime 能否要求下次调用禁用工具 | **不能硬性要求**；无 tool_choice，工具基线冻结；唯一手段是系统提示（notice） | F12/F13；`engine.py:4633-4654`；`context/builder.py:46-70` |
| 能否不结束 Run 切换模式 | 不能（无 phase/mode；RUNNING 只能到终态/WAITING_*） | `contracts/execution.py:126-174` |
| Loop 能否接收外部确定性事件 | 机制上可以（`LoopEngine.apply` 纯转换）；但策略签名只看 `LoopState`，无预算/终止事实 | `loop/facts.py`、`loop/strategy.py` |
| 是否隐含“模型自主结束” | **是**：正常结束只有 decision FINAL→Finish；预算终止由 Runtime 绕过 Loop | 同上 |
| 新增 Finalization 是否破坏纯决策机 | Loop 纯度可保持；但会牵动 RunStatus/转移表/Journal 恢复/HTTP/前端 | §F12；`state/checkpoint.py` |
| 现有状态能否区分正常/预算终止/部分完成 | 正常=SUCCEEDED；预算终止=FAILED+budget_exhausted；**partial 不可表达** | `contracts/execution.py:1059-1068`；F14 |
| 方案 A vs B | A（无新状态，Runtime 强制 wrap-up，条件可由快照幂等推导）**推荐**；B（FINALIZING）语义强但改动面/恢复/非幂等风险大 | 本审计 §5-Q3、§6 |
| 用现有 Step 预算执行终答是否已无可用 Step | **是**：ADR-0023 预留最后 1 Step 给模型调用，但“最后调用≠回答”；且 model_calls 无预留 → 仍可能无终答 | F11 |

### C1 Model Gateway 独立调用 8 问

| 问题 | 回答 |
|---|---|
| 是否必须隶属 Run | 契约上 `ModelRequest` 强制 `run_id/trace_id`（`contracts/models.py:377-449`），逻辑上 Port 本身不绑定 Run；独立调用需新调用身份或扩展契约 |
| 有无独立应用层入口 | **无**（grep 显示只有 Runtime + Host 装配消费；`harness_application` 无 ModelGateway 使用） |
| 标题生成等短调用可否复用 | 标题生成**绕过了 Port**（直接 httpx，无 usage/Journal）；可复用其“旁路 job + worker + 重试”模式，但评估器应走 Port |
| 结构化 JSON 输出 | 支持：`response_schema` + `ProviderCapabilities.supports_structured_output`；Adapter 生成 json_schema（strict）或 json_object（`chat_completions.py:476-483`） |
| 禁用工具 | 可不发工具定义（`tool_definitions=()`）；但 Runtime 基线校验需豁免（F13）；仍可能返回 tool_calls→协议错误 |
| 不同模型 | Adapter 构造期固定 model（`chat_completions.py` `_payload` 取 config.model）；需不同 Adapter 实例/配置 |
| 单独 token/超时/成本限制 | `output_reserve_tokens` + `deadline` 字段可用；独立 token/cost 限额需外层策略；成本无原生字段 |
| 独立调用如何记录用量/失败审计 | **当前无通用机制**（标题生成不记）；建议新增 evaluator_invocations 持久化（usage/status/model/latency） |
| 结论 | 可复用 Port 概念与 Adapter，但需：独立调用身份契约、应用层入口、独立额度/超时、usage 审计；不建议造 Subagent Runtime |

### C2 初始评估器

- **方案 A（每次 Run 前 LLM 评估）**：优点=覆盖面广；缺点=延迟（每次启动多一次模型调用）、成本、可靠性单点、缓存难（输入变化才命中）、失败降级复杂。
- **方案 B（确定性规则识别简单任务，仅复杂任务 LLM）**：优点=低延迟/低成本/可预测；缺点=规则误判；可作为默认。
- **推荐 B**：先用确定性 triage（输入长度/工具需求/Profile tier/历史同类 Run）决定是否调用 LLM 评估；LLM 评估结果仅作为 allocation 建议，有界超时（如 2-3s）与失败降级。
- **避免计入 Agent Loop Step**：评估发生在 Run admission 之前/之外，独立调用记录，不写 `RunState.budget_snapshot`（或只写初始 allocation 结果），不产生 Step。
- **评估器可见上下文**：默认仅 `RunRequest` 字段（input 文本、run_kind、profile ref）+ Profile 摘要 + 部署 tier；**不默认**读会话历史/长期记忆/工具结果（需显式授权开关，且需脱敏）。Run 前没有任何工具结果可读。

### C3 动态评估器输入（Journal/Loop 可信输入）

| 需要的输入 | 现有来源 | 结论 |
|---|---|---|
| 原始目标 | 会话 Run：**不持久化**（`resume` 需重新提供 input_text，`engine.py:1618-1627`）；Task：`input_ref/version`（task_query） | 部分缺失；需新事实或由调用方提供 |
| 可信完成摘要 | `RunState`、steps、events、facts、final_answer、run_result | 已有 |
| 已执行工具与结果 | invocation intents/results（`load_invocation/load_result`）、events | 已有 |
| 剩余待办 | **无 todo/plan 事实**；只能从 LoopState/最后模型 decision 推断 | 缺失（模型自述，可信度低） |
| 当前预算消耗 | `RunState.budget_snapshot` | 已有 |
| 连续失败/重复调用 | **无聚合**；需 evaluator 自行从 events/results 统计 | 可派生但成本高 |
| 执行阶段 | RunStatus + steps + pending refs | 已有 |
| 结论 | 可从 Journal 构建“去自述化”的输入（state/events/steps/facts/results），但目标文本、todo、失败聚合、预算流水需补；评估器只输出建议，不写状态/不执行工具 | 设计建议 |

### D Budget Governor 位置

| 决策/执行/授权/持久化 | 归属层 | 理由 |
|---|---|---|
| 预算决策（阈值判断、是否申请、自动审批判定） | Runtime 内 Governor（或 policy 纯函数 + Runtime 决策） | 执行控制是 Runtime 独占（ARCHITECTURE:63,117,126）；Loop 必须保持纯 |
| 预算执行（拒绝工具/终止/wrap-up/预留） | Runtime | 同上；已有准入机制可复用 |
| 用户授权（超预授权扩容） | Trusted command → Approval（Application/Host 入口） | 身份/审批必须服务端可信；LLM/Runtime 不得自动突破绝对上限 |
| 授权策略（绝对上限、预授权额度） | `policy/`（纯函数，无状态） | 符合现有 Policy 模式；便于测试与审计 |
| 持久化（grant/审批/评估器调用） | Journal（Runtime 提交） | Journal-first；单事务 + CAS |
| 评估器编排（独立模型调用） | Application 层服务（Host 注入模型/凭据），输出建议 | 不属于 Core 执行；避免 Core 依赖业务模型配置 |
| 事件/前端可见性 | Runtime → projector/事件 → HTTP/前端 | 现有 SSE 事件架构 |
| 结论 | **不建议新建“Budget Governor 子系统”模块**；在 Runtime 增内部 Governor 组件 + policy 纯函数 + Journal 事实 + Application 评估器服务，边界最小且符合架构原则 | 设计建议 |

### E1 Journal-first 8 问

| 问题 | 回答 | 证据 |
|---|---|---|
| 预算限制是否持久化 | 是：`RunState.budget_snapshot`（runs.state_json）+ checkpoint | `contracts/execution.py:783`、`state/checkpoint.py:47`、`sqlite.py:414-417,423-427` |
| 已消耗是否持久化 | 是：used/reserved 全量在快照中，随机提交 | `engine.py:7454`（_advance）、`sqlite.py:458-473` |
| 恢复依据什么重建 tracker | 仅快照；未决预留 settle_unknown | `engine.py:1730,1868,2810,3450` |
| 恢复后是否可能从 Profile 重读 | 不会：`_effective_budget` 只在 admission 调用；resume 只 `_resolve_profile/_apply_profile` 校验身份与 deadline | `engine.py:606,785,1596-1809,7567,7584` |
| Profile 运行期变化影响 | 已存在 Run 使用冻结版本；新版本不影响 | 同上；`_resolve_profile` 精确版本 |
| 通用状态版本校验/原子提交 | CAS + `validate_journal_commit` + 单事务；checkpoint 版本 ≤ state | `state/commit.py:41-334`、`sqlite.py:458-473`、`state/recovery.py:16-54` |
| Run 等待外部输入时能否暂停 | WAITING_APPROVAL/INPUT/CHILD 合法可回 RUNNING；等待事实 durable；恢复入口已实现 | `contracts/execution.py:95-174`、`engine.py:2112-2231,2233+,2897+` |
| 遗留缺口 | resume 需要 checkpoint（`engine.py:1666-1668`），而 `suspend` 不写 checkpoint（`engine.py:854-900`）→【待验证】suspend 后 resume 路径；预算变更无事实 |

### E2 同 Run 追加可行性 + 7 故障场景

**目标**：`max_steps 24→36`，`used_steps 20`，同 Run、不清计数、不重复工具、不重复审批。

**可行性**：数据模型/事务**可行**（F04/F05/F08）；需新增：`AuthorizationCap`（36 的授权来源）、`BudgetGrant` 事实、`submit_budget_grant` 命令 + receipt、`validate_journal_commit` 不变量、事件与恢复重建。**不能**只改 `RunState.budget_snapshot.max_steps`——那没有授权来源，等同越权。

| 故障场景 | 现有机制能否解决 | 需要的补充 |
|---|---|---|
| ① 申请已写 Journal，评估器未调用 | 不能（无申请事实） | grant 申请状态机（REQUESTED 仅在评估后创建，或申请含评估输入指纹） |
| ② 评估器已返回，审批未提交 | 不能（评估器调用未持久化） | `evaluator_invocations` 记录 + 幂等键 |
| ③ 审批通过，预算未应用 | 不能（审批与 grant 应用分离） | 应用阶段 CAS + 单事务；或审批命令直接产生 grant 事实（推荐：命令→grant→state 同事务） |
| ④ 预算已应用，立即崩溃 | **能**：已提交即持久；恢复读快照 | 需 grant 链事实以审计“为何 max 变了” |
| ⑤ 用户重复点击批准 | **能**：`command_id`+receipt 幂等、CAS | 继承现有 `submit_approval`/`commit_approval_resolution` 模式 |
| ⑥ 多进程同时处理同一申请 | **能**：`BEGIN IMMEDIATE` + CAS 串行化，后者失败重读 | 需要申请/审批的“唯一未决”约束 |
| ⑦ 恢复时原 Profile 预算已改 | **能**：resume 用冻结版本校验；不重算 budget | grant 事实不得依赖当前 Profile；授权上限以 grant 为准 |

### F Policy/Approval 9 问

| 问题 | 回答 | 证据 |
|---|---|---|
| 是否只能工具调用 | **是**：`ApprovalRequest` 携带 invocation/capability/digest；创建要求 ToolInvocation + Definition | `contracts/approval.py:79-290`、`runtime/approval.py:76-208` |
| 能否扩展通用 Resource Approval | 可行但需新契约/新 actor 绑定；不能直接塞进现有字段 | 设计建议；`state/commit.py:211-255` |
| 能否暂停 Run | 能：WAITING_APPROVAL + pending_approval_ref；恢复入口已实现 | `engine.py:6715-6799,2112-2231` |
| 审批结果是否持久化 | 是：approvals + approval_command_receipts（独立事务） | `sqlite.py:1099-1162` |
| 防重复消费 | command_id + digest + receipt 幂等；CAS；JournalCommit 不能写 APPROVED | `engine.py:984-1043`、`state/commit.py:228-229` |
| 自动+人工两路径 | 现有只有“策略要求审批/不要求审批”；**没有自动批准路径**（expire 是系统过期，不是自动批准） | `policy/authorization.py:39-61`、`runtime/approval.py:118-156` |
| 是否关联 Run/用户/资源额度 | 关联 Run/用户/能力/参数/resource_digest；**不关联资源额度** | `contracts/approval.py:79-290` |
| 关闭页面重开能否恢复 | 能：Run 状态 durable + pending refs + 审批记录；前端重新拉状态 | `agent_http_api.py:216-262`、`frontend/src/components/chat/index.tsx:1477-1588` |
| 预算审批是否可能误认为高风险工具授权 | **有风险**：若复用 ApprovalRequest，其 display/digest/语义都指向工具执行 | 建议独立 resource_kind + 文案/图标/审计区分 |

**分层建议**：①**自动扩容上限（预授权内自批）**：由 `policy/budget.py` 纯函数判定（绝对上限、次数、增长率），Runtime 自动应用并写 grant 事实，无需用户点击；②**绝对资源上限（须新用户授权）**：走通用资源审批，Runtime/LLM 不得自动突破；③两者都不得突破部署绝对上限与 Profile 硬上限（若 Profile 语义为硬上限）。

### G 预算耗尽后 Finalization

| 目标 | 现状 | 结论 |
|---|---|---|
| 停止新工具 | 已实现（阈值拒绝） | 部分：不检查 model_calls，最后一次合法工具仍可能执行 |
| 保留已提交结果 | 已实现（逐次 commit） | ✅ |
| 资源允许时一次无工具最终模型调用 | 部分（仅系统提示，仍发 tools） | 需 `tools_suppressed` + 预留 model call/Step + Adapter 降级 |
| 告知已完成/未完成 | HTTP budget_dimension + 前端文案 | 部分：无结构化完成原因 |
| 记录预算限制原因 | terminal_error + RunFailed payload | core 无结构化字段；HTTP 事后推导 |
| 正确结束/暂停 Run | 结束=FAILED；暂停/恢复终答不存在 | 需设计 |
| 不破坏 Journal 恢复 | durable facts 已有；恢复后再 _call_model 会立即 FAILED | 需 grant/finalization 事实 |
| `tool_choice="none"` 支持？ | **不支持**（无字段） | 需 Adapter/契约扩展或“不发 tools” |
| Provider 不支持时可否不发工具定义 | 可以（Adapter 条件发送） | 但 Runtime 基线校验需豁免 |
| 模型仍输出工具调用时能否拒绝 | 能（提案被拒/不派发）；无定义时会协议错误 | 需适配器容错/忽略并转终答 |
| 最终回答是否需预留 model call+Step | **需要**（当前只预留 Step，无 model_calls 预留） | F11 |
| 最终回答失败有重试？ | 无（模型错误直接 FAILED） | 设计建议：一次有界重试或明确不重试 |
| 能否区分正常/部分/预算终止/系统错误 | 正常/预算终止可；partial 不可；系统错误被 HTTP 掩码 | 建议 RunResult 增 completion_status/termination_reason，不必新 RunStatus |

### H Subagent/多 Agent 兼容性

- **已实现**：子预算派生（min 父剩余/delegation/子 Profile）、子 deadline ≤ 父、capability/source/depth 交集、ChildRunIntent 持久化 + WAITING_CHILD 恢复、子审批绑定父身份、父取消传播。
- **仅设计/未实现**：父池记账/扣减、并行子 Run、子 Run 独立扩容、Group 级预算、总池模型。
- **6 问**：①子 Run 目前不能独立申请扩容；②继承的是派生瞬间父剩余快照（非持续上限）；③子扩容后父剩余不变（父不记账）；④多子并行会超配（各得父剩余全额）；⑤当前只有子工具审批，预算审批对象应是父池；⑥需要“总池 + 子额度”双限，子启动原子预留、结束按实结算释放。
- **结论**：Adaptive Budget 与 Subagent 扩展存在**结构性冲突**，必须在 P5 前先建父池 ledger；否则不要开放并行子 Run 与子级扩容。

### I 前端可见性

- 现有：Run 状态（含 waiting_approval/interrupted/recovering）、活动时间线（工具/审批/未执行）、审批横幅与操作（`chat/index.tsx:1477-1588,1825-1830`）、budget_dimension/预算耗尽文案（`client.ts:71`、`runFailure.ts`）、非 agent 模式的 UsageIndicator（输入/输出/上下文 token）。agent chat **不显示** token/step 计数，无预算进度条，无扩容申请/审批 UI。
- 未来可实现性判断：能。需要新事件（预算申请/评估中/待审批/已扩容/拒绝）、RunStatus 投影增加 `budget` 摘要（used/limit per dimension）、审批卡片区分 resource_kind；「已使用 18/24 Step」「预计需要更多」「自动扩容评估中」「追加 +12 Step +8 Tool Calls」「[批准继续][使用已有结果回答]」均可用现有 SSE/状态 + 新事件表达。
- 用户需要看到：当前用量/上限、预算耗尽原因与维度、扩容申请与结果、审批交互、暂停/恢复状态、最终回答是否部分完成。
- 仅调试指标：reserved/estimated_unknown token、内部账本版本、grant generation、评估器 invocation 详情（可放调试面板）。

### J 测试与缺失契约（矩阵）

| 场景 | 现有测试路径与测试名（静态阅读） | 结论 | 缺失内容 |
|---|---|---|---|
| 单工具预算耗尽 | `tests/harness/integration/test_core_v2_tool_budget_rejection.py::test_streamed_proposal_over_budget_is_rejected_and_run_finishes`；`test_batch02_vertical_slice.py::test_tool_budget_exhausted_before_dispatch` | 已覆盖 | 非流式/审批前/恢复分支缺专门单测（既有报告自述） |
| 多工具批量超提案 | `test_tool_budget_wrap_up.py::test_wrap_up_model_call_runs_after_tool_quota_blocked` | 已覆盖（流式） | 非流式批量；同批部分成功/部分拒绝 |
| 模型重复提被拒工具 | 同上（REJECTED 反馈 + 收尾） | 部分 | 多次重复提案后的预算/终止断言 |
| Step 耗尽 | `test_batch08_long_context.py`（max_steps 2→1）；`test_core_v2_budget.py` | 部分 | 与工具/审批交互的边界 |
| Model Call 耗尽 | `test_tool_budget_wrap_up.py::test_budget_blocked_without_model_headroom_stops_with_failed`（budget(4,10,5)） | 部分 | “最后调用返回 INVOKE 导致无终答”回归缺失 |
| Deadline 耗尽 | `test_core_v2_budget.py`（若有 deadline 用例）/其他 integration | 【待验证】 | 模型/工具执行中被 deadline 取消的断言；budget+deadline 同时耗尽 |
| 工具预留与释放 | `test_tool_budget_wrap_up.py`（REJECTED 不耗 Step）；`test_core_v2_budget.py` | 部分 | 显式 release_tool 断言；批内 start_tool 失败路径 |
| 崩溃恢复后预算一致 | `test_core_v2_budget_restart.py`（checkpoint 2.5 累计账本）；`test_batch05_restart.py`；`test_core_v2_continuation_restart.py` | 已覆盖（计数） | 恢复后**扩容**一致；grant 幂等；checkpoint/state 预算不一致拒绝 |
| 审批暂停恢复 | `test_task_run_approval.py`、`test_ask_user.py`、`test_batch06_approval.py`、`test_child_run_recovery.py` | 已覆盖（工具审批） | 预算审批暂停/恢复；审批与预算耗尽竞态 |
| Provider 禁止工具调用 | 无（全仓无 tool_choice；Adapter 无 tools 行为有单元测试） | 未覆盖 | 空工具定义 + 模型返回 tool_calls 的容错；`tools_suppressed` 投影 |
| Journal Replay | `test_batch04_journal.py`、`test_core_v2_journal_facts.py`、`test_batch04_atomicity.py` | 已覆盖（通用） | 预算 grant Replay；事件投影一致性 |
| 并发预算竞争 | `test_batch04_atomicity.py`（CAS/事务）、`test_run_supervision.py` | 部分 | 并发 grant/审批；多进程同 Run 申请 |
| 预算扩容/审批（新增） | **无** | 未覆盖 | 全链路：触发→评估→审批→应用→恢复→重复点击 |
| 子预算 | `tests/harness/security/test_child_run_scope.py:86-88`（派生 min） | 部分 | 父剩余为瓶颈、顺序多子、并行、父池扣减、子扩容 |
| Adaptive Budget 文档/契约 | 无 | 未覆盖 | ADR + Contract 修订 |

**缺失契约（汇总）**：BudgetGrant/Receipt 契约、通用资源审批或 budget approval 契约、Evaluator 请求/响应与 invocation 审计契约、预算事件类型、RunResult completion_status/termination_reason、`tools_suppressed` 可信投影契约、父池 ledger 契约。

---

## 附录 B：证据索引（按文件）

- `backend/src/harness_core/contracts/execution.py`：RunStatus 95、_RUN_TRANSITIONS 126-174、RunRequest 272-331、ExecutionContext 335-360、RunBudget 552-773、RunState 777-981、StepRecord 985、RunResult 1059-1068
- `backend/src/harness_core/contracts/profile.py`：ChildDelegationPolicy 110-159、Profile 244-334（budget_limit 255）
- `backend/src/harness_core/contracts/child_run.py`：ChildRunRequest 34、ChildRunScope 206、_minimum_budget 213、derive_child_scope 231
- `backend/src/harness_core/contracts/journal.py`：LoopFactRecord 71、JournalCommit 178、CommitResult 531
- `backend/src/harness_core/contracts/approval.py`：ApprovalRequest 79、SubmitApprovalCommand 292、ApprovalCommandReceipt 353、validate_approval_transition 395/402
- `backend/src/harness_core/contracts/models.py`：ProviderCapabilities 292、ModelRequest 377
- `backend/src/harness_core/contracts/events.py`：EventType 110
- `backend/src/harness_core/runtime/budget.py`：BudgetExhausted 15、RunBudgetTracker 21、start_model 29、finish_model 78、start_tool 110、start_approval 121、finish_tool 126、release_tool 135
- `backend/src/harness_core/runtime/engine.py`：_StreamToolBudgetExhausted 270、_RunSession 338、_default_budget 415、run 501、_run_task_start 552、_run_admitted 753、suspend 854、submit_approval 984、submit_user_input 1060、_commit_waiting_input_terminal 1264、resume 1596、_recover_waiting_approval 2112、_recover_waiting_input 2233、_recover_waiting_child 2897、_drive 3571、_start_child_run 3623、_run_or_resume_child 3699、_complete_child 3822、_run_budget_notice 4548、_call_model 4564、_coordinate_streaming_model_call 5207、mark_budget_stop 5258、_start_ready_streamed_tools 5747、_reject_ready_streamed_proposals_for_budget 5947、_commit_streamed_proposal_rejection 5971、_invoke_tool 6469、_request_approval 6715、_dispatch_prepared_tool 6826、_await_controlled 7168、_finish 7262、_advance 7454、_resolve_profile 7567、_apply_profile 7584、_effective_budget 7637、_make_checkpoint 7729、_start_step 7766
- `backend/src/harness_core/state/commit.py`：validate_journal_commit 41
- `backend/src/harness_core/state/checkpoint.py`：RunCheckpoint 40、budget_snapshot 47、create 117
- `backend/src/harness_core/state/recovery.py`：validate_checkpoint_authority 16、settle_unknown_model_call 57、settle_unknown_tool_call 84
- `backend/src/harness_core/policy/approval.py`：requires_human_approval 14
- `backend/src/harness_core/policy/authorization.py`：ToolPolicy.authorize 39-61
- `backend/src/harness_core/runtime/approval.py`：APPROVAL_TTL 21、validate_approval_actor 36、create_approval_request 76、resolve_approval 118、validate_approval_binding 159
- `backend/src/harness_core/ports/models.py`：ModelGateway 26
- `backend/src/harness_adapters/model/chat_completions.py`：ChatCompletionsConfig 113、ChatCompletionsModelGateway 162、_payload 456-488、_parse_tool_calls 728-734
- `backend/src/harness_adapters/state/sqlite.py`：commit 458-473、_commit_in_transaction 475-566、commit_approval_resolution 1099-1162
- `backend/src/harness_adapters/state/schema.py`：SCHEMA_VERSION 14
- `backend/src/harness_application/sessions/service.py`：run 346、resume_run 591、approve_run 1321-1355、approve_task_run 1357-1413、list_progress 1472
- `backend/src/harness_host/session_title.py`（独立 httpx 调用）、`harness_host/session_title_runtime.py`（worker 127-170、RememberedModelAccess 85-105、build_title_service 173-190）
- `backend/src/otakuneko_backend/agent_http_api.py`：_SAFE_TERMINAL_ERRORS 65、_budget_exhausted_dimension 69-81、_view_status 216-262、approval 路由 858-883
- `frontend/src/components/chat/index.tsx`：handleApproval 1477-1588、审批横幅 1825-1830
- `frontend/src/lib/activityTimeline.ts`：rejected 113；`frontend/src/lib/runFailure.ts`；`frontend/src/services/agent/client.ts`：budget_dimension 71、approveRun 386-396；`frontend/src/components/chat/UsageIndicator.tsx` 8-13；`ChatInput.tsx` 303
- 既有规范/报告：`ARCHITECTURE.md`、`CONTRACTS.md`（§7.4/§7.11）、`docs/adr/ADR-0001.md`、`docs/adr/ADR-0023-budget-wrap-up-reservation-and-termination.md`、`docs/reports/Run-Budget-Wrap-Up-2026-11-22.md`、`docs/reports/Tool-Budget-Limit-Alignment-2026-11-21.md`（注意后者称终止语义未实现，与 ADR-0023/测试冲突，以代码为准，见 §附录 C）

---

## 附录 C：不一致与待验证事项

1. **工作区并发修改**：审计期间 `engine.py` 7817→7846 行，行号可能继续漂移；本报告引用以 2026-11-22 19:35 快照为准，关键引用附函数名。
2. **文档冲突**：`docs/reports/Tool-Budget-Limit-Alignment-2026-11-21.md` 称“§3 终止语义尚未实现”，而 ADR-0023（11-22）与代码/测试断言显示已实现；以代码为准。【已证实冲突，代码优先】
3. **`suspend` 与 resume**：`resume` 要求 checkpoint（`engine.py:1666-1668`），`suspend`（`engine.py:854-900`）是否写 checkpoint 未逐行确认 →【待验证】；若 suspend 不写，suspend 后 resume 路径需复核。
4. **评价器输入缺口**：会话 Run 原始文本不持久化（`engine.py:1618-1627`），动态评估器若需“原始目标”必须由调用方补或新增事实。
5. **`_StreamToolBudgetExhausted` 精确可达条件**：预检通过后批内 start_tool 失败路径未逐行复现 →【待验证】；现有测试覆盖 REJECTED 路径为主。
6. **FakeModelA 是否支持流式**、子 Run resume 的预算来源、三处 `budget_exhausted`（`engine.py:2839,4084,4139`）上下文：来自队友静态核查的未决项，本报告未逐行复核 →【待验证】。
7. **计费/成本**：系统无 cost 字段，`ProviderCapabilities.usage_availability` 只表达 usage 可用性；本审计未评估计费精度。
8. **测试未复跑**：所有测试断言来自静态阅读源码与既有报告，未执行 pytest（避免持久化副作用）；矩阵中“已覆盖/部分”以代码断言为准，实际执行结果需在实施阶段验证。
