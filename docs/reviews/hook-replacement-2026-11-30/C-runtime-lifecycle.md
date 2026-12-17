# C 范围：Runtime / Lifecycle / Observability — Hook 替代可行性分析

- 日期：2026-11-30（只读分析，基于当前**未提交工作区**；行号可能随后续提交漂移）
- 范围：`backend/src/harness_core/{runtime,lifecycle,events,state,ports,contracts}` 相关层 + 对应 `harness_host` 侧
- 前置：ADR-0030 已引入 lifecycle extension kernel（六静态点），P2–P9 已落地。本报告不再讨论"要不要有 hook 系统"，只判断 **core 中剩余内嵌策略/一次性注入/第二套机制** 中，哪些交给 hook 后能净减少复杂度
- 判定标准：C1 策略/观测/宿主配置 vs Run 状态与持久化权威；C2 现状有内嵌阈值分支/一次注入参数/与 hook 重复的第二套机制；C3 净删分支/参数/重复路径且复用既有内核（新增 boundary 与测试计入）；C4 fail-closed 仍由 core；C5 可 fake 离线测试

## 0. 结论速览

| 项 | 候选 | 结论等级 | 净简化估算 | 置信度 |
|---|---|---|---|---|
| C1a | 暂停的"命令路径 vs hook 路径 vs suspend" | 不建议 hook 化；但发现 **内部提交器重复**，推荐内部收敛 | -15~-30 行 + 单点维护 | 高（重复）/ 中（收益） |
| C1b | `_pause_requests` 内存表无终态清理 | 推荐 1 行健壮性修复（附带发现） | ~0（防泄漏） | 高 |
| C2 | completion/continuation + `max_continuations` | 维持现状（已完全 hook 化） | 0 | 高 |
| C3 | child run 机制 / `LoopStrategy` 注入口 | 均不建议 hook 化；也不建议删除 `LoopStrategy` | 0（删除仅 -3 行且破坏扩展轴） | 高 |
| C4 | admission / 预约 / `_run_admitted` | 维持现状（已是 Port + Host 策略） | 0 | 高 |
| C5 | `_recover_*` 改为 handler 表/状态机 | 不建议（分派只有 ~6 行；真实复杂度在重放） | 0（表化反而 +10~15 行） | 高 |
| C6 | `event.committed` observer vs projector/metrics/standard_trace | 无重复机制，维持现状 | 0 | 高 |
| C7 | engine 内联 debug capture（7 处） | 不建议外移到 boundary（净转移，且需改契约） | 负收益 | 中 |
| C8 | ownership/lease、`run_kind` 匹配、task query/input 边界 | 保持 core | 0 | 高 |
| C9 | session title / task dispatch | 已全在 host/application，无需改动 | 0 | 高 |

**C 范围总评**：Runtime 层已处于"权威在 core、策略在 hook/Port、装配在 host"的正确形状。继续在 Runtime 加 hook 点，收益基本为负：被候选的功能绝大多数属于 Run 状态权威（C3/C4/C5/C8）或提交后观测（C6），而在 Runtime 内 hook 化只会把 fail-closed 语义移出 core。**本范围唯一净收益来自两个"与 hook 无关"的内部收敛**（C1a/C1b）。

## 1. 关键基线（复述，不重新论证）

- 六静态点：`approval.policy`、`approval.review`、`context.contribute`、`run.pause`、`run.before_complete`、`event.committed`（`backend/src/harness_core/lifecycle/registry.py:245`，`ExtensionPoint` 六值 + `SINGLETON_POINTS={APPROVAL_REVIEW}`）。
- kernel 已提供注册/匹配/排序/限时/取消/执行身份/诊断：`backend/src/harness_core/lifecycle/kernel.py:1093`（`review:328`、`review_completion:641`、`suggest_pause:762`、`observe_event:857`、诊断 `diagnostics_limit=256`、重入保护、`CancelledError` 传播、`TimedOut→不阻断`）。
- 装配在 host：`backend/src/harness_host/composition.py:568`，`build_approval_lifecycle:233-333`（全空→`None`，每点 `timeout_ms=10_000`）。
- 契约：`docs/contracts/harness-lifecycle-extensions-v1.md`；迁移：`docs/migration/harness-lifecycle-extensions-migration.md`。

## 2. 逐项分析

### C1 暂停的三条"路径"：不是重复机制，但离线提交器重复

**现状证据**

1. **命令路径**：`RuntimeCommandService.pause`（`runtime/commands.py:188-208`）先做 `can_pause_run` 授权（`owner=None` 拒绝）→ `load_pause_receipt` 幂等 → `state_version` 冲突检查 → `save_pause_receipt(PauseCommandReceipt)` **先持久化收据** → `runtime.request_pause(reason_code="command_requested", command_id)`。HTTP 入口 `harness_host/control_api.py:249` → `harness_application/sessions/service.py:1564`。
2. **runtime 内分流**：`request_pause`（`runtime/engine.py:1927-1964`）若 `run_id in self._tokens`（本进程活 Run）→ 只写内存 `self._pause_requests[run_id]=(reason_code, pause_ref)` 并返回 `load_run`；否则（无活 Run）在 `ownership.hold` 内校验状态，`_pause_safe_state` 通过则 `_commit_stored_pause`（`engine.py:1983-2050`）立即提交 `WAITING_PAUSE`。
3. **hook 路径**：`_maybe_pause_at_safe_point`（`engine.py:4352-4420`）在 `_drive` 每轮顶部被调用一次（`engine.py:4202`），同一聚合器同时检查内存命令请求（4356）与 `lifecycle.has_point(RUN_PAUSE)` 的 hook 建议（4370 起），产出同一个 `pause_ref`（`command:{id}` / `hook:{extension_id}`）并在安全点 `_advance(WAITING_PAUSE, pending_pause_ref=...)`。
4. **suspend 不是第三条暂停**：`engine.py:1081-1127` 只把崩溃遗留的 `RUNNING/RECOVERING` 转为 `INTERRUPTED`（docstring 明示给"无法自动恢复的 Host，如无 provider 凭据的浏览器 Host"），不产生 `WAITING_PAUSE`。唯一调用者是旧产品适配器 `backend/src/otakuneko_backend/browser_agent.py:551`；新 `harness_host` 无调用。
5. **安全点判定是共享的**：`_pause_safe_state`（`engine.py:1966-1981`）在离线路径与 hook 路径复用同一谓词（pending 五字段 + reserved_model_calls/reserved_tool_calls + 任何 STARTED step）。

**结论**：三条路径不是"三套暂停机制"，而是**一个状态转换 + 两个建议来源（命令/hook）汇聚到同一个安全点聚合器**。命令路径保留收据/幂等/授权语义（P6 契约），hook 路径只读不写，suspend 是恢复动作——删除任何一条都会破坏已验收的 P6 语义，因此**不建议 hook 化或删除**。

**真正的重复在"无活 session 的 durable 提交器"**：`_commit_stored_cancellation`（`engine.py:1847-1925`）与 `_commit_stored_pause`（`engine.py:1983-2050`）各自手工 `replace(RunState)` 清空 5 个 pending 字段 + `RunCheckpoint.create(...14~19 个 kwargs)` + `_journal.commit(JournalCommit(...))` + `_publish_committed_events`；`_commit_waiting_input_terminal`（`engine.py:1570`）是同一"离线提交"形状的第三种（terminal + steps 处理）。这是同一不变量的三份拷贝，容易漂移（例如新增 pending 字段需改三处）。

**建议（内部收敛，非 hook）**：抽 `_commit_offline(state, *, checkpoint, steps, status, pending, events, run_result)`（约 40-50 行）统一 pending 清空/checkpoint 重建/提交/提交后分发；三处调用各自只剩业务参数。预估**净 -15~-30 行**，并把"哪些字段必须清空""checkpoint 哪 14 个 kwargs 必须复制"收敛为单点。**风险中**：触碰 Journal/Checkpoint 权威路径，需以恢复相关测试（`_recover_*`、`resume`、`_consume_persisted_cancel`）回归；语义零变化。

**附带发现（C1b，建议复核）**：`self._pause_requests`（`engine.py:633`）只有 4 处引用——写入 1941、读取 4356、消费 pop 4364、声明 633；**无终态清理**。若 Run 在暂停请求写入后先因 cancellation（`_drive:4192` 先于 4202）或 deadline（4196 先于 4202）结束，条目会永久留在长生命周期 `AgentRuntime` 的 dict 中（按 run_id 泄漏）。建议在 `request_pause` 的消费/结束路径或 `run()/resume()` 的 `finally` 增加一次 `pop`。这是健壮性修复，与 hook 无关；是否已有外部清理请 Lead 用动态路径复核（本报告只有静态证据）。

### C2 completion / continuation：已是最简形态，不应再 hook

**现状证据**：`_maybe_continue_on_completion`（`engine.py:4246-4339`）在 `_drive:4215`（仅 `Finish` 意图时）调用：`lifecycle is None` 或无 `RUN_BEFORE_COMPLETE`→`None`；空内容→`None`；`completion_digest` 重复→`None`；`continuation_count >= self._max_continuations`→`None`；`_continuation_budget_available`（`engine.py:4342-4350`，检查 max_model_calls/max_steps 剩余）→`None`；构造 `CompletionRequest(..., continuation_count, max_continuations=self._max_continuations)` → `_await_controlled(lifecycle.review_completion(...))`；非 `CONTINUE`→`None`；**hook 返回后再查 cancellation/deadline/budget**；instruction/extension_id/version 缺失→`None`；`ContinuationCommitted` + `run.continued` 经 `_accept_stream_loop_fact` 提交。持久化/恢复由 P7 的 fact 序号重放保证。

**结论**：Runtime 侧只剩"校验 + 提交"的 fail-closed 逻辑，hook 返回不可直接改状态；`max_continuations` 作为构造参数进入 `CompletionRequest` 让 hook 决策、由 Runtime 强制限次，符合契约。**净简化 0；不建议改动**。可争议点：`_max_continuations` 是构造参数而非 profile 数据（`engine.py:590`）；若要 per-profile 化，应走 trusted Profile 字段（Context/Profile 域），不是新 hook 点。

**旁证**：kernel `review_completion`（`kernel.py:641-736`）**不按 final_digest 去重**，engine 的 `completion_digest` 去重（4246 段内）是防重入必要守卫，**不是**与 kernel 重复的第二套机制。

### C3 child run / LoopStrategy：属 Run 权威，不 hook 化；注入口保留

**child run 现状**（`engine.py:4422-4833` + `contracts/child_run.py`）：`_start_child_run:4422-4496` 做 Profile 解析、`allowed_profiles` 授权、`intent.model_call_id` 与 durable parent Model Step 对齐、确定性 `intent_id/run_id/event_id`，经 `_accept_stream_loop_fact` 提交 `WAITING_CHILD + pending_child_intent_ref + CHILD_RUN_REQUESTED`；`_run_or_resume_child:4498-4631` 校验 child profile 与 intent 一致、仍被父允许、deadline 取 `min(parent.child_delegation.max_duration_seconds, child_profile.max_duration_seconds)`、`derive_child_scope` 失败时按已终态/未终态分别 `RecoveryError`/`child_scope_revoked`、child 状态六元组全等校验、父取消传播、复用 `resume`/`_run_admitted`；`_complete_child:4633-4676` 用 `session.budget.settle_child` 作为 `before_advance` 结算子预算并提交 `CHILD_RUN_COMPLETED`；`_child_observation:4678` 校验终态与 output，缺失→`child_result_unavailable`。

**判定**：整条链路绑定 Run 状态机（`WAITING_CHILD↔RUNNING`）、Journal facts、预算结算、Profile 授权、恢复重放与 Observation 回填，全部命中反例（Run 状态转换/预算记账/恢复重放）。"是否允许委派"已由 trusted Profile 数据（`child_delegation.allowed_profiles/max_duration_seconds`）驱动，policy 部分已数据化，无需 hook。**不建议 hook 化，净简化 0**。

**LoopStrategy 注入口**（`loop/strategy.py:130`；`engine.py:578` 构造参数、`engine.py:630` `strategy or DefaultLoopStrategy()`）：全仓无生产实现（`src` 只有 `DefaultLoopStrategy`；唯一子类是基准脚本 `backend/scripts/harness_profile.py:352` 的 `RecordingStrategy`；测试直接用默认实现）。`strategy_identity` 进入 checkpoint 校验（`runtime/recovery.py:36-43`；`engine.py:1200/2137/10163`），删除会改变 checkpoint 兼容语义。它属于"Loop 意图生成"这一**独立扩展轴**，不是需要被六点 hook 覆盖的策略层。**不建议删除注入口，也不建议为 child 路由新增 hook**（`strategy.py:64-70/93-108` 的 capability/action 硬编码是协议常量，不是可配置阈值；P9 已明确收敛扩展点数量）。

### C4 admission / 预约：已是 Port + Host 策略，不 hook 化

**现状**：`ports/admission.py:89`（`RunAdmissionPort`，含 `reserve/get_admission/mark_user_recorded/complete/owner_for_run/verify_request` 等 13 个方法；`AdmissionPhase` 四态）；`runtime/admission.py:227`（`InMemoryRunAdmission`：Session 单活、`client_request_id` 幂等指纹、`owner_for_run` 供命令授权）；Host 并发配额在 `harness_application/sessions/run_admission.py:153`（`RunAdmissionController(max_active_root_runs/interactive/background)`，纯 check 不改状态）；task 预留是权威写：`runtime/dispatch.py:338` 的 `_reserve:231-311` 事务性创建 `QUEUED RunState + RunCheckpoint + RUN_RESERVED`；`_run_admitted:917-997` 做 `RunAlreadyExists` 检查、注册 `_tokens`、建 `RunBudgetTracker`、`_start`。

**判定**：hook 输入需要 `run_kind/capability/action` 的 `ExtensionScope`，而准入发生在 **Run 权威建立之前**（无 run_id/无 run_kind），生命周期语义不成立；删除 Port 或把容量策略上移都会破坏持久预留/幂等。**不建议 hook 化，净简化 0**。

### C5 `_recover_*` 改 handler 表：收益 ~6 行，不建议

**现状**：`_recover_session`（`engine.py:3328-3504`）的 waiting 分派只有 4 个 `elif`（WAITING_APPROVAL/INPUT/CHILD/PAUSE，约 6 行）。被任务描述估算为"约 700 行"的主体是真实恢复逻辑：`_replay_pending_loop_facts:2766-3224`（≈458 行）、`_recover_tool_step:3568-4032`（≈465 行）、`_recover_waiting_approval:2597`、`_fail_approval:2442-2595`、`_settle_orphaned_review_reservation:3298`、`_resume_streamed_ready_tools:3254`；这些处理 Model/Tool 未知结果的 fail-closed 结算与事实重放。

**判定**：handler 表只能替换那 6 行 `elif`，新增间接层（dict/协议/闭包 + 测试），且分派目标本身**必须**能访问 Runtime 私有状态与 Journal（正是 hook 被禁止的）。恢复是反例。**不建议，净简化约 -6 +10~15 = 正收益为负**。若目标是降低恢复复杂度，正确手段是提取纯函数 + 状态序列化测试，而不是 hook 或表驱动。

### C6 观测：无重复机制，不建议改动

- `events/projector.py:907`：**提交前**构造 canonical 事件（唯一事件工厂）。
- `observability/metrics.py:206` + `observability/projection.py:86`：纯函数投影（`project_model_call_metrics(events)`/`project_run_metrics(outcome)`/`project_run_trace(outcome)→SafeRunTrace` 仅白名单 ID），无订阅、无 IO。
- `runtime/engine.py:_publish_committed_events:9882-9907`：**唯一的 event.committed 分发点**（`lifecycle is None`/无事件/`run_kind is None` 直接 return；逐事件 `await lifecycle.observe_event`；`CancelledError` 传播、其它异常 continue 隔离），被 `_start:9744`、`_start_reserved_task:9791`、`_advance:9876`、`_commit_stored_pause:2045` 调用。
- `harness_host/standard_trace.py:126`：唯一的 `StandardTraceObserver`（`public_event` 投影、event_id 去重、有界 OrderedDict、`causality_gaps`）。
- `harness_host/trace_integrity.py:175`：纯只读诊断 `check_trace_integrity(events, captures, ...)`，零写回。

**结论**：工程上只有一条提交后观测链（events→public_event→observer）。`ports/application_events.py:89` 的 durable outbox（`ApplicationEventSource`/`RunProjectionReader`，供应用层全局事件 API/SSE）是**可恢复的持久读取**，与 in-process observer 职责不同，不应合并。**净简化 0；不建议改动**。观察项（非简化）：P10 记录提交延迟升高、写语句数不变；若未来要把 observer 移出 Run 关键路径，应作为**性能决策**单独评估（会牺牲"提交后立即可见/失败隔离可见性"当前语义），不要伪装成简化。

### C7 内联 debug capture（7 处）：不建议外移

**现状**：grep `_capture_debug` 共 7 个调用点——`engine.py:6208` MODEL_REQUEST、`6378` MODEL_RESPONSE、`6558` CONTEXT_CONTRIBUTION、`7647` TOOL_DISPATCH、`7717` TOOL_SETTLEMENT、`7849` MODEL_RESPONSE（另一路径）、`9255` TOOL_SETTLEMENT（另一路径）；`_debug_capture_requested:9917` 读 `request.run_options["debug_capture"] is True`；`_capture_debug:9923` 在 engine 内有界隔离（异常/CancelledError 处理），payload 在**提交前**、模型网关/工具执行器边界采样。Host 侧 `harness_host/debug_capture.py:141` 的 `DebugCaptureStore` 明确"never participates in Run state or the Journal"。

**如果外移**：Host 可用 `ModelGateway`/工具执行器装饰器捕获 request/response/dispatch/settlement（P8 边界相同），core 可删 7 处调用 + `_capture_debug` + Port + 构造参数（约 -100~-120 行）；但需要把 run 级启用开关穿进 Port（context 契约改动）、Host 新增 2 个装饰器与敏感 payload 处理（约 +120~+180 行），且 payload 截断/撤销语义目前在 store 内。**净复杂度持平或上升，并把敏感数据处理从 core 隔离点转移到 adapter**。按 C3（新增 boundary 计入）与反例（敏感 payload），**不建议**；保留 Port 形态。置信度中（依赖 Host 装饰器可行性的进一步验证）。

### C8 ownership/lease、run_kind、task query/input：保持 core

- `runtime/ownership.py:106`：`RunExecutionOwnership.hold(run_id)` 是 per-Run `asyncio.Lock`（re-entrant for current task），被 `run/child/cancel/resume` 等所有执行入口使用；**不是暂停机制**，而是执行互斥。跨进程/租约由 `runtime/supervision.py:718` 的 `RunSupervisor`（`SupervisionLimits(policy_version="supervision-v1", lease_ttl_seconds=30.0, max_recovery_attempts=3, ...)`，docstring "Host-level control loop, not a second Run state machine"）+ `RunRecoveryStorePort(JournalLease)` 承担，policy 已参数化。**保持 core**。
- `run_kind`：RunState 字段，参与 `ExtensionScope` 匹配、child 校验、dispatch 预留校验（`dispatch.py:_validate_context:313-335` 校验 run_kind/session/task_query/run_id/principal/deadline 全等）。**保持 core**。
- task query/input：core 只有 `TaskQueryDispatcher`（durable 预留）与 `task_input_reader`/`task_queries` Port（数据访问），授权/执行在 application/host。**保持 Port 边界，无 hook 空间**。

### C9 session title / task dispatch：已在 host，无需改动

- `harness_host/session_title_runtime.py:199`（`TitleRuntimeSettings` + `RememberedModelAccess` BYOK 凭据 + `SessionTitleWorker`）；`grep session_title backend/src/harness_core` **零命中** → 已完全在 host/application。
- `harness_host/task_dispatch.py:114`（`TaskDispatchCoordinator` 轮询 `dispatch_once→sessions.start_reserved_task_run`）；core 侧只有权威预留 `runtime/dispatch.py`。**两者都不应引入 hook；现状即目标形态**。

## 3. 本范围明确不应 hook 化（含理由）

| 功能 | 证据 | 理由 |
|---|---|---|
| Run 状态转换 | `_advance:9798`、`_finish:9563`、`_start:9716` | 反例：状态权威；hook 只能观测 |
| Journal/Checkpoint 提交 | `state/commit.py`、`_make_checkpoint:10156`、`_commit_stored_*` | 反例：持久化/事务 |
| 预算记账 | `runtime/budget.py`、`_effective_budget:10061`、`_continuation_budget_available:4342` | 反例：预算记账；hook 输入只读快照 |
| 恢复与重放 | `runtime/recovery.py`、`_replay_pending_loop_facts:2766`、`_recover_tool_step:3568` | 反例：恢复/重放 fail-closed |
| 工具派发/授权/审批落点 | `_dispatch_prepared_tool:9000`、`_execute_streamed_tool:7640`、`_recover_waiting_approval:2597` | 反例：工具派发与授权 |
| 准入/预约 | `ports/admission.py`、`_reserve:231`、`_run_admitted:917` | 发生在 Run 权威建立前，durable 幂等 |
| child run 状态机 | `_start_child_run:4422`、`_complete_child:4633` | Run 权威 + 预算结算 + 恢复重放 |
| 流式模型热点路径 | `_coordinate_streaming_model_call:6702`、`progress_publisher`（`engine.py:432`） | 反例：逐 token/热点路径 |
| 敏感 payload（提交前） | `_capture_debug:9923`（8 类 payload） | 反例：敏感 payload 不进 hook 输入 |
| `PermissionMode` 路由 | `engine.py:8383`（AUTO 走 reviewer）、`7300/8129/9850`（FULL_ACCESS） | trusted Run 执行模式/授权，非策略阈值 |
| ownership/lease | `runtime/ownership.py`、`supervision.py` | 执行互斥与宿主租约 |

## 4. 给 Lead 的复核点（分歧/待证）

1. **C1a 的内部收敛是否纳入本议题**：它是"抽公共提交器"，不是 hook 替代。若本次交付只接受 hook 化结论，请把它降级为独立小重构建议（我认为值得做，收益小但风险低）。
2. **C1b `_pause_requests` 泄漏**：静态证据显示 4 处引用且无终态清理；请用动态路径（暂停请求写入后立即 cancel/deadline）确认是否可达。若不可达则忽略。
3. **C7 外移**：若 Host 已有/计划有模型/工具装饰器，core 侧 -100 行的判断可再收紧；但契约（run 级 opt-in 穿入 Port）成本可能被低估，我保持"不建议"。
4. **P10 延迟**：`event.committed` 在提交后同步 await 观察者（`_publish_committed_events:9882`）是 P10 延迟升高的可能因素之一；我不建议异步化（会削弱"提交后立即可观测"语义），但请与 P10 报告结论对齐，避免两处判断冲突。
5. **LoopStrategy**：我建议保留注入口；若 Lead 掌握"有意删除扩展轴"的决策，请裁决，勿视为 hook 议题。

## 5. 证据索引

- 暂停：`runtime/engine.py:1081`（suspend）、`1129`（settle_unstarted_task）、`1927-1964`（request_pause）、`1966-1981`（_pause_safe_state）、`1983-2050`（_commit_stored_pause）、`4352-4420`（_maybe_pause_at_safe_point）、`633/1941/4356/4364`（_pause_requests）、`_drive:4202`；`runtime/commands.py:188-208`；`contracts/pause.py:144`；`ports/pause_hook.py:20`；`harness_host/control_api.py:249`；`harness_application/sessions/service.py:1564`；`otakuneko_backend/browser_agent.py:551`。
- completion：`engine.py:4246-4339`、`4342-4350`、`590`、`4215`；`ports/completion_hook.py:20`；`kernel.py:641-736`。
- child run / LoopStrategy：`engine.py:4422-4496`、`4498-4631`、`4633-4676`、`4678`、`10132`；`contracts/child_run.py`；`loop/strategy.py:23-29/64-70/93-108`；`engine.py:578/630`；`runtime/recovery.py:36-43`；`scripts/harness_profile.py:352`。
- 恢复：`engine.py:2052-2292`（resume）、`2766-3224`（_replay_pending_loop_facts）、`3328-3504`（_recover_session）、`3506-3521`（_recover_waiting_child）、`3568-4032`（_recover_tool_step）；`runtime/recovery.py:253`。
- 观测：`engine.py:9882-9907`；`events/projector.py`；`observability/metrics.py:206`；`observability/projection.py:86`；`harness_host/standard_trace.py:126`；`harness_host/trace_integrity.py:175`；`ports/application_events.py:89`。
- debug capture：`engine.py:6208/6378/6558/7647/7717/7849/9255/9917/9923/591`；`harness_host/debug_capture.py:141`。
- 准入/预留：`ports/admission.py:89`；`runtime/admission.py:227`；`harness_application/sessions/run_admission.py:153`；`runtime/dispatch.py:231-311/313-335`；`engine.py:917-997`。
- 生命周期/host：`lifecycle/registry.py:245`；`lifecycle/kernel.py:328/641/762/857`；`harness_host/composition.py:233-333/568`；`harness_host/session_title_runtime.py:199`；`harness_host/task_dispatch.py:114`；`runtime/supervision.py:718`；`runtime/ownership.py:106`。
- 文档：`docs/adr/ADR-0030-harness-lifecycle-extensions.md`；`docs/contracts/harness-lifecycle-extensions-v1.md`；`docs/migration/harness-lifecycle-extensions-migration.md`；`docs/reports/Harness-Lifecycle-Extension-P2..P10.md`。
