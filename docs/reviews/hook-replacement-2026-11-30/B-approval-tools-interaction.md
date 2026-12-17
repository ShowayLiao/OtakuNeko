# B 范围：Approval / Tools / Interaction 层 —— hook 化收益分析

- 日期：2026-11-30；作者：approval-tools-analyst（Agent Teams 只读分析员，任务 task-2）。
- 范围：`backend/src/harness_core` 的审批、工具、交互层，及 Host 侧装配（`harness_host/composition.py`、`tool_composition.py`、`browser_agent.py`、adapters）。
- 方法：只读阅读源码/契约/报告；未运行 pytest/uv/pnpm，未修改源码。行号对应当前含未提交改动的 Worktree。
- 背景已由 ADR-0030（Accepted，六触发点 `approval.policy`/`approval.review`/`context.contribute`/`run.pause`/`run.before_complete`/`event.committed`）与 Lifecycle Extension Contract v1 给定；本报告不重复论证 hook 系统本身，只判断"还剩什么应交给 hook、能净减复杂度"。
- 路径纠正：任务书写的 `engine.py` 实为 `backend/src/harness_core/runtime/engine.py`（下称 engine.py）；`contracts/message_input.py` 实际是消息引用（quote/media reference）契约，与 ask_user 无关（见 B3）。

## 0. 结论速览

| ID | 功能 | 结论 | 净简化估算 | 等级 | 置信度 |
|---|---|---|---|---|---|
| B1 | ApprovalPreviewProvider + engine 预览调用 | **不可**并入 approval.review/approval.policy 结果；该 Port 在生产是死代码，可删；不应改造成新 hook | 删 ≈170 行 core（契约 ~100、engine ~34、port 31、其余 4）+ 0 新增 boundary；前端可选再删 ~20 行 | 条件推荐（删除；需 Contract 修订 + 产品确认） | 高（"无消费者"高） |
| B2 | 内建审批模式（manual/auto/full_access）与 `_approval_policy_decision` | 已收敛：core 无内置 ApprovalPolicy 实例，模式路由是 Run 级授权权威，hook 只能约束、不能免除；生产 0 个 policy 注册 | 不新增 hook；仅流式/非流式/replay 三处 DENY/forced/requires 路由重复可提炼 helper（非 hook），净 ≈-10~-20 行（重复 -30~-45，helper +25） | hook 化：**不建议**；路由去重：条件推荐（非 hook，安全路径） | 高 |
| B3 | ask_user / 结构化输入等待 | 不是"内嵌策略"，是类型化等待状态 + durable 事务 + 恢复权威；通知/桥接已可用既有 event.committed；自动回答不可行；无新点可加 | 不新增：0；新增点：净增 boundary、0 删除 | **不建议**（新增 hook）；通知类需求复用 event.committed | 高 |
| B4 | 工具授权链（ToolPolicy 组合/effect/profile/validation） | 确定性授权链含 host waiver 与执行前三次复验，hook 只能约束且只跑在提案路由前，无法覆盖；属安全边界 | 迁移不删代码（executor 仍须 authorize/复验），净负收益 | **不建议** | 高 |
| B5 | ToolScheduler 并发/租约 | 进程内执行调度权威，阈值已由构造注入；hook 无净删除且引入锁顺序/公平性契约风险 | 0 / 负 | **不建议** | 高 |
| B6 | reconciliation / idempotency / 恢复重放 | Run 持久化权威与 unknown-effect 安全；ADR-0030 明确 core 保留、扩展无 Journal 权限 | 0 / 负 | **不建议** | 高 |
| B7 | 工具路径 debug capture 内联调用点 | 不能改 `tool.*`/event.committed 观察点（事件只有安全投影，原始参数不在其中，P8 隔离边界）；建议内部 helper 去重并补齐非流式 dispatch capture | helper 化 ≈-10~-20 行重复；不涉及 hook | **不建议** hook 化；helper：条件推荐（低风险） | 中高 |
| B8 | 审批理由投影/预览脱敏 | 已收敛为 core 内单一安全投影（public_event 白名单 + review 投影无 reason + detail 保留）；hook 化会把脱敏责任外移 | 0 / 负 | **不建议** | 高 |

一句话：B 范围在 P3/P8 之后已基本收敛；**没有"应迁未迁的审批策略"**。唯一真正的死代码是 B1 的预览 Port；唯一真正的重复是 B2 的三处路由（非 hook 问题）；B3–B8 属安全/状态/调度/观测边界，不应 hook 化。

## 1. 逐项分析

### B1 ApprovalPreviewProvider（`ports/approval_preview.py`、engine.py `_approval_change_preview`）

**现状证据**
- Port：`backend/src/harness_core/ports/approval_preview.py:1-5` 明确"harness 从不推断 before/after，由业务 adapter 注册 provider"；`:17-28` 仅一个 `async preview(...)`。
- 契约：`contracts/approval.py:157-243` 两个类（item 校验含 `assert_safe_public_payload` 与敏感键拒绝 :173-181；1..20 items :219-225）；`ApprovalRequest.change_preview` 字段 :285；非空时强制 schema 1.2 :384-389；序列化/投影 :437-438、:498-504、:689-690。
- 调用：`runtime/engine.py:8447` 在 `_request_approval` 里、`start_approval` 预算之后、`create_approval_request` :8449 之前调用；`_approval_change_preview` :8970-8998，`provider is None` 立即返回 None（:8981-8983），否则 `asyncio.wait_for(..., timeout=5)`（:8986-8995），任何异常吞掉返回 None（:8996-8997）。
- 注入：engine 构造参数 `:589`、属性 `:621`；`harness_host/composition.py` `build_host` 参数表（:336 起）**没有** `approval_preview_provider`，`build_approval_lifecycle`（:233-333）也没有；`browser_agent.py:979-994` 构造 `AgentRuntime` 时不传。
- 消费者：`grep` 全 backend 只有 engine/ports/`ports/__init__.py:11,26`；adapters 无实现，tests 零引用；`create_approval_request(` 仅定义 `runtime/approval.py:78` 与调用 `engine.py:8449`，没有第二个写入者。
- 前端已接好展示：`frontend/src/services/agent/client.ts:181`、`components/chat/ApprovalPanel.tsx:76,136-152`（有 preview 渲染，无则回退 `display_arguments`）。
- 文档：`docs/reports/human-interaction-protocol-completion-report.md:179` 自述"尚未实现具体 provider"；`CONTRACTS.md` 无 preview/change_preview 提及，`docs/contracts/*` 也无，故删除不触及已冻结 lifecycle 契约。

**交付问题的直接回答**：不能作为 approval.review/approval.policy 结果的一部分。
1. 时机不同：preview 在人工审批创建前（`8447`），manual 与 auto 升级路径都需要；`approval.review` 只在 `PermissionMode.AUTO and not force_human` 时运行（`8383-8386`），`approval.policy` 在审批路由前返回三值枚举（`contracts/approval_policy.py:21-26`）。
2. 语义/信任面不同：review 决策由模型 reviewer 产生（`_review_prepared_tool:8727-8968`），policy 决策"只能约束"（contract v1 §2、`CONTRACTS.md:217`）；把用户可见的 before/after 载荷塞进二者，等于让模型输出经持久化进入展示面，扩大不可信输出边界。
3. 调用时机影响：provider 未接时零开销；一旦实现，只给人工/升级审批路径增加最多 5s 延迟且失败静默降级，不影响模型热路径与 review 事务。

**复杂度来源**：不是一个嵌在 engine 里的策略分支，而是一个"没有消费者的可选数据面 Port + 构造参数 + 契约字段"；它没有与现有 hook 重复的第二套机制。

**净简化估算（删除路径）**：port 31 + `ports/__init__` 2 + `runtime/approval.py` 3 + `contracts/approval.py` ≈100 + `engine.py` ≈34 + `projector.py:66-67` 2 ≈ **170 行 core**；新增 boundary 0。可选前端 ≈20 行。测试零改动；存量持久化写入为零（provider 恒 None、无第二写入者），因此严格说只是"死字段删除"，不需 schema 迁移，但按仓库惯例应有一次 Contract 修订说明 + 更正 human-interaction 报告。

**安全/失败语义**：删除后人工审批仍展示脱敏 `display_arguments`，失败语义不变；若保留 Port，则它仍是纯数据面、不授予权限，安全上无害，只是 CI/审查负担。

**建议等级**：条件推荐（删除）。前置：产品确认近期不需要 Bangumi/媒体 before-after 预览；若需要，则保留 Port（31 行，成本极低）并补一个 adapter，不要改造成新 hook。**置信度**：高（无生产消费者、无测试引用），中（是否放弃该已声明的产品能力）。

### B2 内建审批模式与 `_approval_policy_decision`

**现状证据**
- 模式只有三值：`contracts/execution.py:103-108`（manual/auto/full_access），语义在 `CONTRACTS.md:207-219`（§1.8，proposed，P3 修订）与 `docs/adr/ADR-0022-run-permission-modes.md:22`（决策 8）。
- 确定性策略：`policy/approval.py:14-24`（requires_human_approval 三条件）、`policy/authorization.py:42-62`（scope allowlist/permission_requirements/approval 条件）。
- hook：`ports/approval_policy.py:21`、`contracts/approval_policy.py:21-76`；聚合语义 `lifecycle/kernel.py:420-514`（Deny 短路、REQUIRE_HUMAN 压 ABSTAIN、超时/异常/坏结果=DENY、重入=DENY）。
- engine 接线三处：流式提案 `7364-7408`；非流式 `8189-8206`；恢复 replay `2983-3003`（含"已提交的真人要求不得被后续策略降级"注释 :2986-2989）。AUTO reviewer 门控 `8383-8386`。
- 生产装配：`browser_agent.py:982` 只传 `ModelGatewayApprovalReviewer`，**不传任何 policy**；core 内无 `class *ApprovalPolicy` 实现（grep 仅 contracts/ports）；fake policy 仅测试用（`tests/harness/lifecycle/test_policy_engine.py:62,76,94,120`、`tests/harness/integration/test_p9_extensions_host.py:180`）。

**交付问题的直接回答**：否，"全部可由 approval.policy 表达"不成立且不应成立。
1. 模式路由是"是否/由谁批准该 Invocation"的授权决策，不是策略配置；hook 的三值语义**只能约束**：Deny（终止）、RequireHumanApproval（强制真人）、Abstain（沿用模式），没有"免除审批/跳过 review/允许派发"的表达力（`CONTRACTS.md:217`、ADR-0022 决策 8）。manual/auto/full_access 的差别正是"免除/转交"，不可能由约束型 hook 复刻。
2. 任务前提"P3 迁移后应只剩默认策略实例"与事实不符：core 里没有任何 ApprovalPolicy 实例；P3 的契约是"Host 可注册约束策略，Host 不注册则保持原模式路由 byte-for-byte"（`CONTRACTS.md:217`）。所以不存在残留的第二套策略引擎。
3. engine 里剩下的模式分支（`:8129` FULL_ACCESS 传 `approval_bypassed`、`:8383` AUTO 才跑 reviewer、`:9967` resume 默认 MANUAL）是 P3 **有意保留**的既有路由，不是未迁移代码。

**真正的复杂度**：`_invoke_tool`/流式提案/replay 三处重复同一段 "DENY→拒绝提交；REQUIRE_HUMAN→force_human；requires_approval→走人工"（`7364-7408`、`8189-8206`、`2983-3003`）。这是非 hook 的重复，可提炼 `_apply_approval_policy_decision()` helper（约 -30~-45 行重复，+25 行 helper，净 -10~-20 行），但处于审批安全路径，需 P3 回归与 review 覆盖。**不建议**为它新增 hook 点。

**安全/失败语义影响**：任何把模式路由交给 Host hook 的方案都会破坏"策略失败=拒绝、审批不可授予权限、full_access 仍受确定性 Policy"这些不变量；C4 直接不满足。**等级**：hook 化不建议；路由去重条件推荐（非 hook）。**置信度**：高。

### B3 ask_user / 结构化输入等待

**现状证据**
- 契约：`contracts/interaction.py:49-55`（QuestionKind/Status）、`AskUserQuestion:294`、`SubmitUserInputCommand:574`、`UserInputCommandReceipt:657`、`question_projection:807`。
- 状态权威：`runtime/interaction.py:25`（QUESTION_TTL=10min）、`create_question:56-116`（session 绑定、expiry=min(now+TTL,deadline)、选项规范化）、`validate_question_actor:119-156`、`validate_question_binding:159-200`（question/invocation/run/context 三元绑定）。
- engine：`_request_user_input:8279-8358`（cancellation/deadline；`parse_ask_user_intent:8300`；`create_question:8311`；USER_INPUT step :8319；`user_input_requested` :8321；`_advance(WAITING_INPUT, pending_question_ref, question=...)` :8332-8343；流式另有 :8345-8357）。
- 答案路径：`harness_application/sessions/service.py:1302-1344`（admission owner/session/委托校验 → `SubmitUserInputCommand` → `submit_user_input` → `_commit_answer_turn` → `resume_agent_run`）；契约 `CONTRACTS.md:194-205`（durable question/答案回执/回执不含答案正文、SSE 只投影安全引用、恢复不得伪造）。
- 事件：`contracts/events.py:139-140`；`events/projector.py:235-268`（requested 仅 question_id/invocation_id/expires_at/questions 投影）。

**是否存在可 hook 的宿主决策点**：有三类，但都不是"新 hook 点"的理由。
1. 通知/桥接（推送到 IM、UI 提醒、外部任务系统）：**已有** `event.committed`（P8 TraceObserver 只读已提交事件，`docs/reports/Harness-Lifecycle-Extension-P8.md`），`user_input.requested` 已提交且载荷安全；Host 观察到即发通知，无需新契约。
2. 自动回答/代答：不可行。答案必须经认证命令并绑定 actor/委托/`expected_state_version`、写 durable receipt、再 resume；由 hook 代答等于绕过 `CommandActor` 与回执幂等（`CONTRACTS.md:202-204`），且会破坏恢复不变量。
3. "呈现前"决策点（改变问题文案/选项/是否挂起）：属于产品层，Host 可直接在事件投影上做展示变换；若允许 hook 改变持久问题内容，会让 question 事实与 UI 不一致，违背 typed wait。

**复杂度来源**：不是内嵌策略，而是"类型化等待状态 + 单事务 durable 事实 + 恢复校验"。C1 不满足（Run 状态与持久化权威），C2 也不满足（没有与 hook 重复的第二套机制；通知已有 event.committed）。**净简化**：不新增 0；新增则净增（契约 + boundary + 失败语义 + 测试），无删除。**安全/失败语义**：新增自动回答/宿主决策会削弱身份绑定与恢复幂等，C4 不满足。**等级**：不建议。**置信度**：高。
附：`contracts/message_input.py` 是消息引用契约（`ReferenceType/MediaTargetKind:45-59`、`ReferenceItem:164-174`），与 AskUser 无关，任务书文件列表此处混淆。

### B4 工具授权链（ToolPolicy 组合 / policy / validation）

**现状证据**
- 确定性授权：`policy/authorization.py:42-62`（capability allowlist、permission_requirements⊆scopes、approval_policy_missing/approval_not_applicable）。
- 执行前复验：`tools/executor.py` 在 `prepare:104-182`、`prepare_existing:184-258`、`execute:260-345` 三次 `policy.authorize`；`execute` 还复验 identity/delegation/schema/idempotency。
- Host 生产组合：`browser_agent.py:941-967` 以装饰器链组装 `PersonalLearningConsentPolicy`（`otakuneko_backend/personal_memory_tools.py:38-77`）→ `AvailabilityGatedToolPolicy`（`harness_host/mcp_composition.py:104-135`）→ `FirstPartyMCPAvailabilityPolicy`（`browser_agent.py:284`）。三者都是 `ToolPolicy` 子类、委托 inner。
- 关键事实：`PersonalLearningConsentPolicy` 在满足 lane consent 时返回 `PolicyDecision.allow()`（`personal_memory_tools.py:69-77`），即**豁免**审批；`approval.policy` 按契约只能约束、不能授予/免除（`CONTRACTS.md:217`、contract v1 §2）。`AvailabilityGatedToolPolicy` 是 deny-only，但必须在实际派发前拒绝不可用 MCP 工具（TOCTOU），故放在 ToolPolicy 而非一次性的审批前 hook。
- 契约要求：`CONTRACTS.md:158,432,656`（授权校验每次执行必需、Executor 实际投递前复验、审批不增加权限）；`CONTRACTS.md:536`（Core Policy 管调用权限，领域 Service 每次检查资源 ACL）。

**复杂度来源**：不是"重复策略分支"，而是"确定性授权 + 每次执行复验 + 业务 consent 豁免"；Host 子类组合是现有扩展 seam。`tools/validation.py`（180 行）是纯 JSON Schema 校验，`harness_host/tool_composition.py:3-10,327-411` 是原子装配 bundle→registry/router/catalog，均非策略分支。

**hook 化方案（不成立）**：迁到 `approval.policy` 只能表达 deny/force-human，无法表达 consent 豁免；且 hook 只在提案路由前跑一次（`engine.py:8189`、`:7364`、`:2990`），执行前的第三次 authorize 与 review evidence 复验（`_execute_scheduled_tool:7578-7585`）仍必须保留 → 不删代码，反增注册/失败/boundary 成本；把链外移还会削弱撤销/委托/scope 复验（C4）。
**净简化**：负。**等级**：不建议（安全边界）。**置信度**：高。
可选非 hook（低优先级）：`ToolExecutor.policy` 标注为具体 `ToolPolicy`，Host 靠子类化扩展；改成 Protocol 仅改善类型表达，不减少运行复杂度，不建议本期做。

### B5 ToolScheduler 并发/租约

**现状证据**：`tools/scheduler.py:18`（`_MAX_ACTIVE_TOOLS=4`）、`:35-40` docstring 明确"只控进程内执行顺序，不拥有 invocation 持久化/授权/Run 状态/事件"；`:52-70` lease（scope 内 shared 仅 READ+PARALLEL_SAFE，其余排他；公平 FIFO）；`:72-76` scope=(tenant_id, scheduler_scope_key)。engine `_execute_scheduled_tool:7560-7591`（持租约后 `dispatch_state.started`、超时时钟从获租约起算、每查询前复验 review evidence `:7593-7617`）。装配 `composition.py:472-478` 以 `ToolScheduler(max_active_tools=config...)` 注入；契约 `CONTRACTS.md:424`（排队不消耗 capability 超时、获得租约后立即复验）、`:509`（不把 ToolScheduler 误称跨 Run 队列）。

**复杂度来源**：并发/租约是执行调度权威（C1 反例），不是策略/观测；唯一"阈值"来源 `_MAX_ACTIVE_TOOLS` 已可构造注入，无需 hook。
**hook 化方案**：新增 concurrency policy 点需要新契约（锁获取/释放、公平性、deadline 交互、超时归属），Host 无法安全决定锁顺序；C3 净删除 ≈0，C4 可能引入死锁/饥饿。**净简化**：0/负。**等级**：不建议。**置信度**：高。

### B6 reconciliation / idempotency / 恢复重放

**现状证据**：`tools/idempotency.py:43`（scoped key 绑定 identity/capability/version/action，刻意排除参数）；`tools/reconciliation.py:46`（只接受匹配 invocation 的 observation，CONFIRMED_SUCCEEDED 校验 output schema/bounds，其余 UNKNOWN）；`runtime/recovery.py:28-34`（RecoveryPolicy 默认不重试未知模型调用）、`:64-141`（restore observations 严格校验）、`:170-244`（replay 新 tool facts 的 fail-closed 规则）；engine `9187-9252`（非 READ 已开始→UNKNOWN_OUTCOME）、`9320-9332`（转 WAITING_RECONCILIATION）；契约 `CONTRACTS.md:661-666`。
**复杂度来源**：恢复/重放/幂等是 Run 持久化权威与 unknown-effect 安全（C1 反例；ADR-0030 明确 core 保留，扩展无 Journal/预算变更权）。
**hook 化方案**：无可行语义——hook 无权写 Journal/改状态，也无从参与"结果未知不重试"的判定；新增只会把安全规则复制到 Host。**净简化**：0/负；C4 冲突。**等级**：不建议。**置信度**：高。

### B7 工具路径 debug capture 内联调用点

**现状证据**：engine 有 7 处内联 `_capture_debug`（`:6208` MODEL_REQUEST、`:6378` MODEL_RESPONSE、`:6558` CONTEXT_CONTRIBUTION、`:7647` TOOL_DISPATCH、`:7717` TOOL_SETTLEMENT、`:7849` MODEL_RESPONSE、`:9255` TOOL_SETTLEMENT；实现 `:9923`），由显式 `run_options={'debug_capture': True}` 控制、失败吞掉；P8 定义五类边界、脱敏（reasoning/token/secret/authorization、`sk-` 正则、64KB 截断、租户/主体绑定），并明确 debug 载荷不进事件/SSE/默认 Trace（P8 报告 :34）；观测面另有 `event.committed` + `TraceObserver`（只读、安全投影）。
**观察（需 P8 owner 确认）**：`TOOL_DISPATCH` 只在流式路径 `:7647-7657` 采集；非流式工具只有 `TOOL_SETTLEMENT` `:9255-9269`，即非流式工具的参数/派发事实不进入 debug capture，与 P8"五类边界"描述不完全对称（置信度中，可能是有意限制）。
**为什么不改 event.committed/`tool.*` 观察点**：Observer 只能看到已提交事件的 public payload（`contracts/events.py:292-315` 白名单），原始 arguments/ToolResult 不在其中；且 P8 有意隔离 debug 载荷与事件/SSE。把采集搬到 observer 等于把敏感原文重新耦合进 Run 事件管线，扩大暴露面（C4）。
**净简化**：仅内部去重（7 个调用点的参数构造收敛为 2 个小 helper，约 -10~-20 行重复，+helper）；若要补非流式 dispatch capture，则是 +少量行、修正观测完整性，不属 hook 化。**等级**：不建议 hook 化；helper/对称性修正条件推荐（低风险、需 P8 归属确认）。**置信度**：中高（流程证据高，P8 意图中）。

### B8 审批理由投影 / 预览脱敏

**现状证据**：`contracts/events.py:248-315`——`_PUBLIC_REVIEW_EVENT_FIELDS`（started/resolved/applied 各自白名单 :251-284）、`_PUBLIC_APPROVAL_REVIEW_FIELDS`（仅 outcome/reviewer_id/reviewer_version/reviewed_at :286-289）、`public_event()` 剥掉 review.reason 并白名单化（:292-315）；`contracts/approval.py:667-695`（详情投影保留 display_arguments/change_preview/review；`approval_review_projection:698-712` 不含 reason）；`events/projector.py:46-82`（approval_requested 只用安全投影）、`:120-233`（review 事件内部 durable facts 含 evidence/record，public 投影剥离）；`sessions/service.py:1374-1399`（授权+session 绑定后才返回完整 ApprovalRequest）；`policy/digests.py:41-75`（canonical/approval 摘要与规范化，非策略）；P3 报告确认前端 ApprovalPanel 删除事件正文理由回退、理由仅在详情。
**是否已收敛**：是。安全投影/脱敏是 core 的单一不变量，hook 化会把白名单/脱敏责任移给 Host、产生多个投影来源，违反 P8/契约"默认安全输出"（C4），且无任何分支可删。**等级**：不建议。**置信度**：高。

## 2. 本范围明确不应 hook 化（安全/状态边界）

1. 审批与回答命令的绑定、状态机、回执（`contracts/approval.py:246-262`、`runtime/approval.py:126-148`、`runtime/interaction.py:119-200`、`CONTRACTS.md:202-204,653-657`）：权威状态与授权绑定，hook 无写权。
2. 人工审批路由与 fail-closed（`engine.py:8189-8206`、`7364-7408`、`2983-3003`）：安全边界；`approval.policy` 只能在其前约束。
3. 工具授权链与执行前复验（`policy/authorization.py:42-62`、`tools/executor.py:104-345`）：含 host 豁免语义（`personal_memory_tools.py:69-77`）与 TOCTOU 复验要求。
4. Run 模式/等待状态（`PermissionMode`、`WAITING_APPROVAL/WAITING_INPUT`、`contracts/execution.py:103-124`）：Run 状态机，非策略。
5. 并发/租约（`tools/scheduler.py`）：执行调度权威 + deadline/超时语义。
6. 对账/幂等/恢复重放（`tools/reconciliation.py`、`tools/idempotency.py`、`runtime/recovery.py`）：持久化与未知效果安全。
7. debug 载荷采集与事件安全投影（engine 7 个 capture 点、`contracts/events.py:248-315`）：敏感 payload 边界，P8 已定。
8. 具体数据面 Port（`ToolExecutionPort`/`CapabilityRegistry`/`ToolReconciliationPort`/Artifact/Preview）：数据访问 Port；preview 的问题是"无消费者"，不是"需要 hook"。
9. 审批展示/预览/理由的脱敏与投影：core 不变量，不外包。

## 3. 交叉发现（供 Lead 复核）

1. **approval.policy 生产注册=0**：`browser_agent.py:982` 只注册 reviewer；core 无内置 policy 类；仅测试 fake（`test_policy_engine.py:62,76,94,120`、`test_p9_extensions_host.py:180`）。P3 hook 已就绪但无生产消费者——说明"减复杂度"在这里没有第二套策略可删，反过来说 Host 想加约束已有正规入口。
2. **审批路由三处重复**（B2）：streaming `7364-7408` / non-streaming `8189-8206` / replay `2983-3003`；这是 B 范围最实在的非 hook 简化项（净 ≈-10~-20 行），但位于安全路径，需 P3 回归，建议 Lead 只登记不立即做。
3. **P8 debug 对称性缺口**（B7）：`TOOL_DISPATCH` 仅流式；非流式工具参数不进 debug capture。可能是 P8 有意限制，需 P8 owner 一句确认。
4. **路径/文件纠正**：`engine.py` 在 `runtime/` 下；`contracts/message_input.py` 与 AskUser 无关（消息引用契约）。
5. **`_review_prepared_tool:8727-8968`（~240 行）不是"第二套机制"**：它是 review 事务/预算/证据/事件编排，reviewer 本身已是 `approval.review` hook；事务与预算必须留 core，不建议迁移。

## 4. 证据索引

- B1：`ports/approval_preview.py:1-28`；`ports/__init__.py:11,26`；`runtime/engine.py:234,589,621,8447,8456,8970-8998`；`runtime/approval.py:86,121`；`contracts/approval.py:83,157-243,285,378-389,437-438,498-504,655,689-690,739-740`；`events/projector.py:66-67`；`harness_host/composition.py:336-376`；`otakuneko_backend/browser_agent.py:979-994`；`docs/reports/human-interaction-protocol-completion-report.md:179`；前端 `client.ts:181`、`ApprovalPanel.tsx:76,136-152`。
- B2：`contracts/execution.py:103-124`；`CONTRACTS.md:207-219`；`docs/adr/ADR-0022-run-permission-modes.md:22`；`policy/approval.py:14-24`；`policy/authorization.py:42-62`；`ports/approval_policy.py:21`；`contracts/approval_policy.py:21-76`；`lifecycle/kernel.py:420-514`；`runtime/engine.py:2983-3003,7364-7408,8129,8189-8206,8383-8386,9967`；`harness_host/composition.py:271-282`；`browser_agent.py:982`；`tests/harness/lifecycle/test_policy_engine.py:62,76,94,120`；`tests/harness/integration/test_p9_extensions_host.py:180`；`docs/reports/Harness-Lifecycle-Extension-P3.md:25`。
- B3：`contracts/interaction.py:49-55,294,574,657,807`；`runtime/interaction.py:25,56-116,119-156,159-200`；`runtime/engine.py:8279-8358`；`contracts/events.py:139-140`；`events/projector.py:235-268`；`CONTRACTS.md:194-205`；`harness_application/sessions/service.py:1302-1344`；`contracts/message_input.py:45-59,164-174`。
- B4：`policy/authorization.py:42-62`；`tools/executor.py:104-345`；`browser_agent.py:284,941-967`；`harness_host/mcp_composition.py:104-135`；`otakuneko_backend/personal_memory_tools.py:38-77`；`harness_host/tool_composition.py:3-10,327-411`；`tools/validation.py`；`CONTRACTS.md:158,313,432,536,656`。
- B5：`tools/scheduler.py:18,35-40,42-70,72-76`；`runtime/engine.py:7560-7591,7593-7617`；`harness_host/composition.py:472-478`；`CONTRACTS.md:424,509`。
- B6：`tools/idempotency.py:43`；`tools/reconciliation.py:46`；`runtime/recovery.py:28-34,64-141,170-244`；`runtime/engine.py:9187-9252,9320-9332`；`CONTRACTS.md:661-666`。
- B7：`runtime/engine.py:6208,6378,6558,7647,7717,7849,9255,9923`；`contracts/debug_capture.py`；`ports/debug_capture.py`；`harness_host/debug_capture.py`；`docs/reports/Harness-Lifecycle-Extension-P8.md:34`；`contracts/events.py:292-315`。
- B8：`contracts/events.py:248-315`；`contracts/approval.py:60-130,667-712`；`events/projector.py:46-82,120-233`；`harness_application/sessions/service.py:1374-1399`；`policy/digests.py:41-75`；`docs/reports/Harness-Lifecycle-Extension-P3.md`（理由仅详情/前端回退删除）。
