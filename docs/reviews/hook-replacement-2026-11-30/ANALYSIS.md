# Harness Core："哪些功能可用 hook 替代且更简单"分析汇总

- 日期：2026-11-30；作者：Lead（汇总 `A-context-and-model.md`、`B-approval-tools-interaction.md`、`C-runtime-lifecycle.md` 三份只读分析）。
- 范围：`backend/src/harness_core`（含 `engine.py` 与六类 lifecycle 扩展点）、`harness_host` 装配、相关 adapters；以当前含未提交改动的工作区为准。
- 方法：只读源码/契约/ADR/阶段报告；未运行测试、未修改源码。所有行号为当前工作区行号，净简化行数为静态估算（±30%）。
- 判定标准：C1 功能是策略/观测/宿主配置而非常态权威；C2 现状是 engine 内嵌分支、一次性注入参数或与 hook 语义重复的第二套机制；C3 hook 化净删除 core 分支/参数/重复路径且复用既有内核（新增 boundary 成本计入）；C4 fail-closed 仍由 core 决定，不削弱安全/授权/预算/恢复；C5 可离线用 fake 扩展测试。反例：Run 状态转换、Journal/Checkpoint、预算记账、工具派发授权、恢复、数据访问 Port、敏感 payload、流式热点路径。

## 一、结论速览

| 编号 | 功能 | 是否"hook 替代且更简单" | 结论 | 净简化 |
|---|---|---|---|---|
| A1 | `ContextProvider` 与 `context.contribute` 双轨 | **是（唯一）** | 条件推荐：删除 Provider Port 与 engine Provider 分支，统一走 `context.contribute` | core 约 −60~−75 行、概念 −1 套；Host/adapter/测试 +20~+50；需契约修订 |
| B1 | `ApprovalPreviewProvider` + `ApprovalRequest.change_preview` | 否（死代码，不应改造成 hook） | 条件推荐删除（需产品确认仍要 before/after 预览） | core 约 −170 行、新增 boundary 0 |
| A2 | `context_builder_factory`（Host 返回 core `ContextBuilder`） | 否（边界卫生，非 hook） | 条件推荐（低优先）：改用 typed `ContextWindowOverride` 值对象 | 约中性（engine −5/Host −6/新 Port +20） |
| A3b | `summary_instruction` 10 段硬编码 prompt | 否（配置化，非 hook） | 条件推荐：移入 Profile typed 配置 | core −12~−15，Profile +15；需 ADR-0027/0032 复核 |
| C1a | 三处离线 durable 提交器重复 | 否（内部收敛） | 条件推荐：抽 `_commit_offline` helper | core −15~−30，风险中（Journal 权威） |
| C1b | `_pause_requests` 无终态清理 | 否（缺陷修复） | 建议修复 | +1 行 |
| B2 | 审批决策三处重复（streaming/non-streaming/replay） | 否（内部收敛） | 条件推荐：提炼 `_apply_approval_policy_decision()`（只登记，不立即做） | 净 −10~−20，安全路径 |
| B7 | 工具路径 debug capture 内联调用点 | 否 | 保留 Port；仅内部 helper 去重，另需 P8 owner 确认非流式 `TOOL_DISPATCH` 缺口 | 约 −10~−20 重复 |
| 其余 | A3/A4/A5/A6/A7/A8；B3/B4/B5/B6/B8；C2–C9 | **否（不应 hook 化）** | 见第四节 | 0 或负 |

一句话结论：**P2–P9 之后，hook 化的"净简化"空间已基本用尽；真正符合"用 hook 替代现有机制反而更简单"的只有 A1（上下文来源双轨）。**剩余复杂度主要在死代码（B1）、内部重复（C1a/B2/B7）、死扩展缝与文档口径，而不是"应该 hook 化却还没 hook"。

## 二、唯一真正的 hook 替代：A1 上下文来源双轨 → `context.contribute`

### 现状

- 两套 Port 的请求/结果契约完全相同：`ports/context_provider.py:38-44`（`async provide(request, context) -> ContextProviderResult`）与 `ports/context_contributor.py:18-27`（`async contribute(request, context) -> ContextProviderResult`）；结果类型同为 `ContextProviderResult`（`contracts/context.py:1386-1442`）。
- 两条执行路径：Provider 专用块 `engine.py:5940-6005`；Contributor fan-out `engine.py:6042-6050` + `_contribute_context:6497-6577`。二者重复做：allowlist 二次校验（`5971-5983` vs `6526-6537`）、过期过滤（`5985-5993` vs `6543-6553`）、warning 累积、debug capture；仅 warn 码前缀不同。
- `engine.py:6007` 的 `elif` 使 Provider 存在时 `MemoryReader` 路径永不执行（BYOK 生产装配正是如此）；而 `MemoryReader` 是 AGENTS.md 要求的 Port，必须保留，说明"两条来源路"的重复是纯额外复杂度。
- 生产装配把同一个对象同时注入两个 Port：`PersonalMemoryClient(MemoryReader, ContextProvider)`（`harness_adapters/memory/personal_client.py:51`）、`DeferredPersonalMemoryClient`（`otakuneko_backend/browser_agent.py:832-834`），`browser_agent.py:979-994` 同时传 `memory_reader` 与 `context_provider`；`build_host`（`harness_host/composition.py:336-479`）也保留了两个参数。
- 契约允许"普通来源由 ContextProvider、动态背景由 Contributor"（`docs/contracts/harness-lifecycle-extensions-v1.md:50`），但这是 P5 引入 Contributor 时为兼容保留的双轨，不是必须并存的能力差异：Contributor 支持多实例、required/optional、固定失败码，表达能力更强。

### 方案与净简化

1. 删除 `ports/context_provider.py` 与 engine Provider 分支（`5940-6005`，约 66 行），`PersonalMemoryClient` 改实现 `ContextContributor`，Host 经 `context_contributors` 注册（`build_approval_lifecycle` 已就绪）。
2. `ContextSourceUnavailable.safe_error_code` 需要 kernel 特判透传：`lifecycle/kernel.py:588-589` 当前 `except Exception: → FAILED`，把贡献者异常折叠为固定码 `context_contribution_failed`（`kernel.py:171-176`）；Provider 路径原本原样透传（`engine.py:5955-5960`）。补特判约 8 行，否则失败码退化，属合并的隐藏成本。
3. `context_source_removed` 基线差集（`engine.py:6001-6002`）只存在于 Provider 路径，需移入统一后处理，否则遗忘来源检测丢失——这是**行为回归风险点**（有安全测试覆盖：`tests/harness/security/test_forgotten_context.py`）。
4. `_context_source_scope` 中 `"context_provider"` 作用域只被 Provider 使用（`engine.py:452-463`）；合并后来源 scope 走 contributor 的来源 kind，Profile 的 `source_allowlist` 兼容策略需随契约修订。
5. 净简化：core 约 −60~−75 行、概念 −1；Host/adapter/测试 +20~+50（`FakeContextProvider` 改为 FakeContextContributor、`make_runtime` 需要 lifecycle kernel——**没有其他扩展的 Host 现在必须注册一个 Contributor 才能拿到动态上下文，这是可用性/装配成本而非只是行数**）。综合净收益中等偏正，属"条件推荐"。
6. 前置：修订 `docs/contracts/harness-lifecycle-extensions-v1.md` §4（Context）与 ADR-0030 相关条款，删除/改写 Provider 存续表述；P5 报告需补一次迁移记录。ADR-0030 明确"重要语义变更先提出 Contract/ADR 修订"，不能默默改。

### 若本批不接受契约修订

退而求其次：抽 `_validate_context_fragments` / `_merge_context_fragments` 公共函数，消除 `5971-5983↔6526-6537`、`5985-5993↔6543-6553` 的重复（净约 −20 行，零契约变更）。这是低风险、可独立提交的第一步；A1 完整合并可在契约修订获批后再做。

## 三、不是 hook、但值得处理的死代码与内部重复

这些不属于"用 hook 替代"，但同样减少复杂度，建议与 A1 一起排优先级。

1. **B1 删除 `ApprovalPreviewProvider` 死链**（条件推荐、置信高）。全 backend 只有 `ports/approval_preview.py:1-28`、`ports/__init__.py:11,26`、`contracts/approval.py:157-243/285/378-389`、`engine.py:234/589/621/8447/8456/8970-8998`、`events/projector.py:66-67`；`build_host`/`build_approval_lifecycle`/`browser_agent.py:979-994` 均不传该参数，adapters 无实现，测试零引用（已复核）；`docs/reports/human-interaction-protocol-completion-report.md:179` 自述"尚未实现具体 provider"。删除 ≈ −170 行、零新增 boundary、无存量持久化写入。**不能**并入 `approval.review`/`approval.policy`：preview 发生在人工审批创建前（`engine.py:8447`），review 仅在 `AUTO and not force_human` 时运行（`8383-8386`），policy 只能约束；把 before/after 塞进 reviewer 结果等于让模型输出经持久化进入用户展示面。前置：产品确认近期不做预览；否则保留 Port（31 行，成本极低）并补 adapter。
2. **C1a 抽离线 durable 提交 helper**（条件推荐、风险中）。`engine.py:1847 _commit_stored_cancellation`、`:1983 _commit_stored_pause`、`:1570 _commit_waiting_input_terminal` 三处各自手工 `replace(RunState)` 清 5 个 pending 字段 + `RunCheckpoint.create(14~19 kwargs)` + `journal.commit` + `_publish_committed_events`；抽公共 helper 后净 −15~−30 行且不变量单点。位于 Journal/Checkpoint 权威路径，需恢复类测试回归。
3. **C1b `_pause_requests` 清理**（建议修复、置信高）。`engine.py:633` 声明、`:1941` 写入、`:4356` 读取、`:4364` pop；若 cancellation（`_drive:4192`）或 deadline（`:4196`）先于 pause 检查（`:4202`）结束 Run，条目永久留在长生命周期 runtime 字典（按 run_id，泄漏有界、无行为错误）。在 Run 结束/取消/deadline 路径补 `pop` 约 1 行即可。
4. **B2 审批决策路由去重**（条件推荐、只登记）。streaming `engine.py:7364-7408`、non-streaming `8189-8206`、replay `2983-3003` 重复同一段 "DENY→拒绝；REQUIRE_HUMAN→force_human；requires_approval→走人工"；提炼 `_apply_approval_policy_decision()` 净 −10~−20 行。安全路径，需 P3 回归，建议先登记不立即做。
5. **A3b 摘要 prompt 配置化**（条件推荐、需 ADR）。`engine.py:5148-5465` 中 10 段硬编码 Markdown 摘要指令（注入点 `5196-5201`）移入 Profile typed 配置：core −12~−15、Profile +15；需 ADR-0027/0032 复核 prompt 归属（产品语义，不宜 Lead 单方面定）。
6. **A2 `context_builder_factory` → typed `ContextWindowOverride`**（条件推荐、低优先）。`engine.py:587/595-596/622/642-655` 每次模型调用让 Host 返回一个 **core 对象**（`ContextBuilder`），唯一消费者 `browser_agent.py:805-830`；`build_host` 不暴露此参数、测试零引用；窗口已有 `context/window.py:41-90` 与 `model_injection.py:158-166` 两套表示。改为返回冻结值对象（window/limit/output tokens + source）由 engine 内部 `replace`，LOC 约中性，收益是消除 Host→core 的逆依赖。**真正的 hook 化（新增扩展点）不划算**：kernel 每点约 +250~400 行，远超收益。
7. **B7 debug capture helper**（条件推荐、低）。7 处内联 `_capture_debug`（`engine.py:6208/6378/6558/7647/7717/7849/9255`）；将参数构造收敛为 helper，净约 −10~−20 行重复。另发现 `TOOL_DISPATCH` 只在流式路径采集（`:7647`），非流式工具只有 `TOOL_SETTLEMENT`（`:9255`），与 P8"五类边界"不完全对称，需 P8 owner 定性（有意限制 or 缺口）。

## 四、明确不应 hook 化（反例清单）

| 类别 | 典型证据 | 原因 |
|---|---|---|
| Run 状态转换 / Journal / Checkpoint / 提交 | `runtime/engine.py` 全量；`events/projector.py:907` 唯一事件工厂；`_publish_committed_events:9882-9907` 唯一分发点 | 权威与事务边界；hook 无写权、失败即 fail-closed，外移会复制安全规则 |
| 预算记账 | `runtime/budget.py`（RunBudgetTracker 纯记账，无 wrap-up 策略） | 计费/上限权威；ADR-0023 收尾策略属 Host/application |
| 工具授权链与执行前复验 | `policy/authorization.py:42-62`；`tools/executor.py:104-345` 三次 authorize；Host consent 豁免 `personal_memory_tools.py:69-77` | hook 只能 deny/force-human，不能表达 consent 豁免；TOCTOU 复验必须留在 core |
| 审批/回答命令绑定与等待状态 | `runtime/interaction.py:56-200`；`engine.py:1255/1366/8279-8358`；`contracts/approval.py:246-262` | 身份/回执/恢复幂等权威；自动回答会绕过 CommandActor 与 durable receipt |
| 审批模式路由（manual/auto/full_access） | `engine.py:7364-7408/8189-8206/2983-3003/8383-8386/8129/9967` | `approval.policy` 只能约束，不能免除模式；AUTO→Reviewer Port 已是 hook |
| 恢复/重放/对账/幂等 | `runtime/recovery.py:28-244`；`tools/reconciliation.py:46`；`engine.py:9000-9332` | unknown-effect 安全，hook 无权读 Journal/改状态 |
| 并发/租约调度 | `tools/scheduler.py:18-76`；`engine.py:7560-7617` | 执行调度权威；阈值已构造注入 |
| 准入（admission） | `ports/admission.py:89`；`runtime/admission.py:227`；`harness_application/sessions/run_admission.py:153` | 已是 Port + Host 策略，且发生在 Run 权威建立之前 |
| 流式热点路径 / 模型协议 | `_coordinate_streaming_model_call:6702`、`_accept_streamed_proposal:7163`、`_complete_streamed_model:7838`；adapter 已负责 continuation 渲染（`chat_completions.py:677-845`） | 每 token/每 chunk 路径；hook 化只增加延迟与失败面 |
| 确定性压缩本体 / reasoning / Profile / 记忆读取 | `context/builder.py:185-202`（compactor 已可替换）；`contracts/reasoning.py:107-138`；`contracts/profile.py:55-339`；`ports/memory.py:16` | 已是可配置/可替换的数据面或纯函数；Profile 是受信静态策略 |
| Context 触发启发式（proactive summary） | `engine.py:4944-5109`（约 165 行守卫） | 预算/attempts/anti-thrash/recovery 互斥必须 core 强制；hook 只换 10~15 行谓词却新增约 150 行边界，净负 |
| 敏感 payload / 事件安全投影 | `contracts/events.py:248-315`；`_capture_debug:9923`；`harness_host/standard_trace.py` | P8 已隔离 debug 原文与事件；外移扩大暴露面 |

## 五、可选死扩展缝（本次不建议动，仅登记）

1. **`approval.policy` 当前生产注册为 0**：core 无内置 `ApprovalPolicy` 类，`browser_agent.py:982` 只注册 reviewer；仅测试 fake（`test_policy_engine.py:62/76/94/120`、`test_p9_extensions_host.py:180`）。它是 P3 已接受的"约束型入口"，删它会撤销已接受契约并恢复旧硬编码分支，故不建议；但需要知道"hook 已就绪但无生产消费者"，若要证明其价值需一个真实 Host 策略（或明确长期无需求则记录为可回收）。
2. **`LoopStrategy` 注入缝无生产实现**：唯一子类在脚本 `scripts/harness_profile.py:352`（RecordingStrategy）；但 `strategy_identity` 参与 checkpoint 兼容校验（`state/checkpoint.py:48-49`、`runtime/recovery.py:36-43`），删除需迁移与恢复回归，不建议为"减行数"动它；也不建议为 child run 路由新增 hook（child run 全程是 Run 权威）。
3. 附带登记（既有 review 项，与本议题弱相关）：`ports/__init__.py` 只导出 2/8 个新生命周期 Port（B01-N3）；`contracts/__init__`/`CONTRACT_TYPES` 未覆盖新契约（B01-N4）；`debug_capture.py max_payload_bytes` 未使用（B03-N3）。
4. P10 口径：`event.committed` 在提交后同步 `await` 观察者，可能贡献提交延迟；**不建议异步化**（会削弱"提交后立即可见/失败隔离"语义），如需优化应另立事件投递模型（outbox/队列），不是 hook 问题。

## 六、建议落地顺序

1. **零契约、低风险**：C1b（1 行）→ C1a helper（Journal 回归测试）→ B7 helper（+P8 对称性确认）→ B2 helper（P3 回归）。
2. **产品/ADR 裁决后**：B1 死 Port 删除（产品确认）；A3b prompt 配置化（ADR-0027/0032）；A2 typed 值对象（边界卫生，可与 A1 合并设计）。
3. **需 Contract/ADR 修订**：A1 完整合并——先冻结合同修订（契约 v1 §4 + ADR-0030 + P5 迁移记录），实现顺序：kernel 补 `ContextSourceUnavailable` 透传 → engine 统一 `_validate/_merge_fragments` 并迁移基线差集/警告码 → Host 改注册 Contributor → 测试迁移（fake/security/forgotten-context 全过）→ 删除 Provider Port 与参数 → 再跑全量门禁（`backend/` 内 `uv run --locked python -m pytest` 定向 + Ruff/mypy）。
4. **不建议**：为 proactive summary、compaction、approval 路由、debug capture、scheduler、admission、child run、streaming 新增任何生命周期扩展点。

## 七、证据索引

- A 范围（Context/Model）：`docs/reviews/hook-replacement-2026-11-30/A-context-and-model.md`（A1–A8 逐项、不推荐清单）。
- B 范围（Approval/Tools/Interaction）：`docs/reviews/hook-replacement-2026-11-30/B-approval-tools-interaction.md`（B1–B8 逐项、交叉发现）。
- C 范围（Runtime/Lifecycle/Observability）：`docs/reviews/hook-replacement-2026-11-30/C-runtime-lifecycle.md`（C1–C9 逐项、复核点）。
- 规则基线：`ARCHITECTURE.md`、`CONTRACTS.md`、`docs/adr/ADR-0030-harness-lifecycle-extensions.md`、`docs/contracts/harness-lifecycle-extensions-v1.md`、`docs/contracts/harness-pause-resume-v1.md`、`docs/migration/harness-lifecycle-extensions-migration.md`、`docs/reports/Harness-Lifecycle-Extension-P2..P10.md`。

## 八、实施状态（2026-11-30，用户授权后落地）

- **A1 已完成**：删除独立只读 `ContextProvider` Port 与 engine Provider 专用分支；动态上下文统一经 `context.contribute`，`ContextSourceUnavailable` 移入 `ports/context_contributor.py` 并由 LifecycleKernel 透传安全码；`build_approval_lifecycle` 增 `required_contributors`，`browser_agent` 以个人记忆客户端作为必需 Contributor 注册，`build_host`/`AgentRuntime` 删除 `context_provider` 参数；新增 [ADR-0033](../../adr/ADR-0033-unified-context-contribution.md) 并修订 ARCHITECTURE/CONTRACTS/lifecycle 契约与 personal-memory v2 文档注释。
- **B1 已完成**：删除 `ports/approval_preview.py`、`ApprovalRequest.change_preview`/`ApprovalChangePreview` 及相关 engine/runtime/projector 链路；修订说明见 `docs/reports/human-interaction-protocol-completion-report.md` §6。产品确认以用户 2026-11-30 "按照你说的做" 授权为准。
- **A2 已完成**：`context_builder_factory` 改为 host 返回冻结值对象 `ContextWindowOverride`，engine 内部 `replace` 窗口/预留/来源；`browser_agent` 改为 `_run_context_window_override`。
- **C1a/C1b 已完成**：新增 `_commit_offline` helper 统一三处离线 durable 提交；`_finish` 终态清理 `_pause_requests`。
- **未实施（有意保留）**：A3b（prompt 归属需 ADR-0027/0032 裁决）、B2（安全路径 helper，只登记）、B7（P8 对称性待 owner 定性），以及第四节全部"不应 hook 化"项。
- 实际命令、退出码与测试数见 `docs/reports/hook-replacement-implementation-2026-11-30.md`。
