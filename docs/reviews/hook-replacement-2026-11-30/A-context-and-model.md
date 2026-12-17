# A 范围报告：Context / Model 层的 hook 替代分析

- 范围：`backend/src/harness_core` 的 Context / Model 层（context、ports、contracts、runtime/engine.py 的上下文与模型调用段、host 装配与 BYOK 注入）。
- 问题（用户原文）：当前 core 中哪些功能可以用 hook 替代实现，替代后更简单、减少复杂度。
- 前提：ADR-0030 与 lifecycle kernel 已落地六个静态触发点（`approval.policy`、`approval.review`、`context.contribute`、`run.pause`、`run.before_complete`、`event.committed`），本报告不重复论证 hook 系统本身，只找"仍是内嵌策略 / 一次性注入 / 与现有 hook 重复的第二套机制"。
- 只读分析：未修改源码、未运行 uv/pytest/pnpm。行号基于当前未提交工作区；净简化行数为**估算**，已标注。
- 判定标准：C1 策略/观测 vs Run 状态权威；C2 内嵌阈值 / 一次性注入 / 与 hook 重复的第二套机制；C3 净删除并复用内核；C4 fail-closed 不削弱；C5 可用 fake 离线测试。

## 0. 结论摘要

| 项 | 功能 | 建议等级 | 置信度 | 净简化（估算） | 需 Contract/ADR 修订 |
|---|---|---|---|---|---|
| A1 | `ContextProvider` 与 `context.contribute` 双轨合并 | **条件推荐** | 高（可合并性）/ 中（净收益） | core 约 −60~−75 行，概念 −1 套；Host/adapter/测试约 +20~+50 | 是（契约 v1 §4、ADR-0030、kernel 补 `ContextSourceUnavailable`） |
| A2 | `context_builder_factory` → typed `ContextWindowOverride` | 条件推荐（低优先） | 中 | engine −5、Host −6、新 Port +20（约中性），边界收窄 | 是（Ports 文档） |
| A3 | proactive summary 触发策略 hook 化 | **不建议** | 高 | 若做：净增（+150 行边界，仅换 10~15 行谓词） | — |
| A3b | summary_instruction 内嵌 prompt → Profile typed 配置 | 条件推荐（非 hook） | 中 | core −12~−15，Profile +15 | 是（Profile 契约，ADR-0027/0032 复核） |
| A4 | compaction strategy 策略化/hook 化 | 不建议 | 高 | — | — |
| A5 | reasoning mode 判定 hook 化 | 不建议 | 高 | — | — |
| A6 | protocol continuation/渲染 hook 化 | 不建议 | 高 | — | — |
| A7 | profile/context policy hook 化 | 不建议 | 高 | — | — |
| A8 | over-limit context recovery hook 化 | 不建议 | 高 | — | — |

**一句话结论**：本层真正属于"与现有 hook 重复的第二套机制"的只有 A1（Provider 与 Contributor 是同一契约的两条执行路径）；其余候选要么是 Run 状态/预算/恢复权威（A3、A4、A8），要么已由 Port/Profile 正确承载策略（A5、A6、A7）。A2 是"Host 返回 core 对象"的边界瑕疵，但它不是 hook 化对象，正确修法是 typed Port。

## 1. 逐项分析

### A1 `ContextProvider` 与 `context.contribute` 双轨（条件推荐）

**现状证据**
- 契约完全相同：`ports/context_provider.py:38-44` `provide(request: ContextProviderRequest, context: ExecutionContext) -> ContextProviderResult` 与 `ports/context_contributor.py:18-27` `contribute(...)` 的请求/结果/方法语义一致；两者都产出 `ContextProviderResult`（`contracts/context.py:1386-1442`）。
- 两套执行路径：`runtime/engine.py:5940-6005`（Provider 单次调用：`_await_controlled`、`ContextSourceUnavailable→finish(safe_error_code)`、isinstance 校验、allowlist 二次校验、过期过滤、4 类 warning）与 `engine.py:6042-6050 + 6497-6577`（kernel fan-out + `_contribute_context` 再校验、去重、过期、warning、DebugCapture）。
- 重复校验：`engine.py:5971-5983` 与 `6526-6537` 是同一段 allowlist 校验；`5985-5993` 与 `6538-6553` 是同一段过期过滤。
- 同一对象被两个 Port 注入：`harness_adapters/memory/personal_client.py:51` `class PersonalMemoryClient(MemoryReader, ContextProvider)`；`otakuneko_backend/browser_agent.py:832-834` 建 `DeferredPersonalMemoryClient`，`browser_agent.py:979-994` 同时传 `memory_reader=` 与 `context_provider=`。因为 `engine.py:6007` 是 `elif`，Provider 存在时 MemoryReader 路径**永不执行**——同一产品里存在两条记忆注入路径。
- 双轨是刻意的：`docs/contracts/harness-lifecycle-extensions-v1.md` §4（第 50 行）"普通来源仍由 ContextProvider 读取，Memory 仍由现有服务和 Port 提供"；`docs/migration/harness-lifecycle-extensions-migration.md:11` P5"普通 Provider……仍按原合同读取"。
- 语义差异（合并前必须补齐）：① `ContextSourceUnavailable.safe_error_code` 在 Provider 路径原样透传（5955-5960），但 kernel `kernel.py:588` 用 `except Exception → FAILED`，固定码 `context_contribution_failed`（`kernel.py:171-176`），**合并会丢失具体失败码**；② `context_source_removed` 由基线 fragment 版本差集产生，仅 Provider 路径有（`engine.py:6001-6002`）；③ Provider 无 required/optional 概念（全有或全失败），kernel 有 `registration.required`（`registry.py:114-157`），合并后语义更细而非更粗；④ deadline：两条路径都由 `engine.py:9374-9450 _await_controlled` 包裹，合并不会回退超时语义，但 kernel 契约要求的"点级总时限"仍未实现（既有缺口 `docs/reviews/workspace-review-2026-11-30/B01.md` B01-N2）。

**复杂度来源**：同一请求/结果契约两套执行、两套失败分类、重复 allowlist+过期处理、两个 Host 注入口、`_context_source_scope` 的 `"context_provider"` 作用域只为 Provider 服务（`engine.py:452-463`）。

**hook 化方案**：保留 `context.contribute` 作为动态来源唯一入口，删除 `ContextProvider` Port 与其 engine 执行块；`PersonalMemoryClient` 改为实现 `ContextContributor`（`contributor_id/version` + `contribute()` 委托现有 `provide()`），Host 经 `build_approval_lifecycle`/`context_contributors` 注册；kernel 增加 `ContextSourceUnavailable` 特判以保留 required 失败的安全码；`context_source_removed` 基线差集移入合并后的统一后处理（对 Provider/Contributor 一视同仁）。MemoryReader 路径保留（AGENTS.md 要求 core 只经 `MemoryReader` 读取长期记忆；它是 Port 不是第二套 hook 机制）。

**净简化估算**：删除 engine 5940-6005（66 行）+ 参数/字段/校验约 5 行 + `ports/context_provider.py` 协议体（保留 `ContextSourceUnavailable` 迁至 contributor port，约 −20 行）；新增 kernel 特判约 8 行、engine 统一基线差集约 6 行；Host 装配约 +8 行、adapter 改造约 +10 行。core 净约 −60~−75 行，概念 −1（两套请求/结果/失败分类→一套），测试改写约 10 个文件（`contracts/test_context_provider.py`、`security/test_p5_context_contribution.py`、`test_context_revocation.py`、`test_forgotten_context.py`、`integration/test_context_baseline.py` 等，估算 +20~+50 行）。净收益以"概念与路径合一"为主，LOC 为中低。

**fail-closed / 安全 / 预算 / 恢复**：required 失败仍 fail-closed（`required_failure→_finish`，`engine.py:6522-6525`）；合并后必须补 `ContextSourceUnavailable` 透传，否则错误码粗化（可诊断性下降，安全等级不变）；allowlist/过期/信任标签校验收敛为一处，重复校验反而更容易漏改；deadline 由 `_await_controlled` 包裹整段 fan-out，不弱化；压缩后重建语义不变（契约 §4 已规定同一 model_call_id 只调一次）。

**建议等级**：条件推荐（需契约 v1 → v2、ADR-0030 补记、kernel 错误码补全）。若本批不接受契约修订，退而求其次可只抽公共函数 `_validate_fragments(fragments, allowlist) -> ...` 消除两段重复（净约 −20 行，零契约变更）。

### A2 `context_builder_factory` 一次性注入（条件推荐，低优先）

**现状证据**：`engine.py:587` 参数、`595-596` callable 校验、`622` 字段、`642-655` `_active_context_builder()` 每 call 调 factory 并 `isinstance(ContextBuilder)`；唯一消费者 `browser_agent.py:805-830`（每次 model call 读 `current_model_target()`，用 `replace()` 改 `model_context_limit/reserved_output_tokens/context_window_source`）；`harness_host/composition.py` 的 `build_host` 不暴露该参数（336-479），测试零引用。窗口事实另有 `context/window.py:41-90 resolve_provider_context_window` 与 `model_injection.py:158-166` per-target capabilities 覆盖，即同一"窗口"有三种表示。

**复杂度来源**：Host 反向构造 core 冻结对象（且类型上可改 `system_instruction`/`required_history_refs`/`compactor`，绕开静态注册与 kernel）；运行时 `isinstance` 校验；窗口来源三处表达。

**hook 化方案**：不作为 hook。最小变体：factory 返回类型改为冻结值对象 `ContextWindowOverride(model_context_limit, reserved_output_tokens, context_window_source)`（新 typed Port，含取值校验），engine 在 `_call_model` 内对该值做 `replace`，Host 侧只提供值不提供对象。仍保持"每 call、在 Run 的 model-call ContextVar 作用域内解析"的现有语义。

**净简化估算**：engine −14（删 `_active_context_builder`）−3（删 isinstance）+12（映射）= 约 −5；Host −6；新增 Port +20（约中性）。真实收益是边界：删除"Host 返回 core 对象"逆依赖、消除可被误用的字段覆盖面、把窗口权威收敛为一个 typed 值。

**fail-closed / 安全 / 预算 / 恢复**：不改预算/恢复语义；不改变 B YOK 窗口声明的信任决策（`browser_agent.py:776-780` 仍是"未显式配置则不信 provider capabilities"）。安全收益中低（Host 本来受信），属边界卫生。

**建议等级**：条件推荐（低优先，随 Ports 文档修订批处理）；若本批范围收紧可暂缓，但应记录为"已知边界瑕疵"。

### A3 proactive summary/compaction 触发策略（不建议 hook；A3b 配置化条件推荐）

**现状证据**：`engine.py:4944-4976 _proactive_summary_candidates`（`recent_budget = max(1, allowed_input_tokens // 4)`；older 仅 `SESSION_HISTORY/SESSION_SUMMARY`；`entry_refs` 仅 SESSION_HISTORY）；`4978-5072 _maybe_request_proactive_summary` 有 12 项硬编码守卫（`loop.model_calls<=0`、status 白名单、`_MAX_PROACTIVE_SUMMARIES = 3`（:498）、`baseline+2` 反抖动、`context_recovery_pending` 直接拒绝（:5015）、剩余 model_calls/steps `budget_at_most 1`、`evaluate` 异常吞掉、`pressure` 必须 `LLM_SUMMARY_REQUIRED`、`optional_input_tokens>0`、entry_refs 空拒绝）；`_summarize_context 5148-5465` 负责事实/事件/预算结算与安全摘要 prompt（硬编码 10 段 Markdown，`5196-5201` 用 `replace(...)` 注入 system_instruction）。

**复杂度来源**：策略阈值硬编码在 engine；但触发依据是 core 自己的 `ContextBudgetAssessment` 与 Run 摘要状态（`session.summary_request/attempts/baseline_model_calls`），摘要动作本身需要 Journal 事实、durable `context.compaction.*` 事件、模型预算与 W8 恢复语义（ADR-0026/0028/0032）。

**hook 化方案与为何不划算**：新增 `context.compact` 触发点，Host 只决定"要不要压缩/用哪种策略"。但 core 仍须强制预算、attempts 上限、anti-thrash、recovery 互斥与 fail-closed，hook 只替换一个布尔谓词；净删除约 10~15 行，新增边界（registry 枚举、kernel 方法、契约、Host 注册、测试）约 +150 行。且 Host 抑制压缩会导致上下文超限，Host 过度触发会抖动/重复计费——与 C1/C4 相反。

**非 hook 简化（A3b）**：将 `summary_instruction`（`engine.py:5196-5201` 附近的 10 段硬编码 prompt）移入 Profile 的 typed 配置（`contracts/profile.py:55-107 ProfileContextPolicy` 目前无 summary/compaction 字段；`244-339 Profile` 亦无），core 只保留"不可信数据、不得授权、只输出摘要"的安全框架。净：core −12~−15 行硬编码，Profile 契约 +1 字段（约 +15 行含校验）。收益是产品可调 prompt 而无需改 core；风险是 prompt 属产品策略，需 ADR-0027/0032 复核（当前摘要指令是 core 安全模板）。

**fail-closed**：hook 化会削弱（Host 可决定不压缩而 core 无法强制）；配置化不改变 core 强制语义。

**建议等级**：proactive 触发 hook 化 —— 不建议（高置信度）；summary_instruction 配置化 —— 条件推荐（中）。

### A4 compaction strategy 选择（不建议）

**现状证据**：`CompactionStrategy` 是值标签（`contracts/compaction.py:58-60` `extractive-v1`/`llm-summary-v1`；`87-120 CompactionOperation`；事件白名单 `292-309`）；engine 使用点 `5082`（LLM_SUMMARY operation）与 `6239`（EXTRACTIVE，`trigger_ref=model_call_id`，`snapshot.truncation_actions` 非空且非 recovery 时）。确定性压缩本体已是 `ContextBuilder` 的可替换字段 `compactor=DeterministicCompactor()`（`context/builder.py:185-202`、`context/compaction.py`）。

**结论**：EXTRACTIVE 已策略化且位置正确（纯函数、在 Snapshot 构建内）；LLM_SUMMARY 的价值不在"策略接口"，而在 Runtime 调度、模型调用、预算结算、事实/事件提交与崩溃恢复（ADR-0028），移出 Runtime 会直接破坏 Run 状态权威（反例类别）。**不建议**（高）。

### A5 reasoning mode 判定（不建议）

**现状证据**：`engine.py:5467-5483 _effective_reasoning_mode`（ENABLED 需 `capabilities.supported` 且含 ENABLED，否则 `ModelCapabilityError("reasoning_unsupported")`；AUTO→`capabilities.default_mode` 或 DISABLED）；`5485-5501 _resolve_admitted_reasoning`（准入期校验 `selection_supported`，冻结 Run 的 reasoning）；`contracts/reasoning.py:107-138` 纯函数；Profile **无** reasoning 字段（`contracts/profile.py` grep 无匹配）；Host 配置经 `model_injection.py:111/119/233/251/294/304/316` 变为 `ModelCapabilities`。

**结论**：这是 Port 能力协商 + 用户档位校验，属于契约而非策略；已由 ModelGateway capabilities 承载，Host 不需要 hook。hook 化会允许 Run 中途改变 reasoning（破坏 Run 不可变配置）且无收益。**不建议**（高）。可选非 hook 小重构：把两处 capability 判定统一走 `contracts/reasoning.selection_supported`（已存在），可减 engine 约 10 行分支。

### A6 protocol continuation/渲染（不建议）

**现状证据**：provider 私有 continuation 的**创建与渲染已在 adapter**：`harness_adapters/model/chat_completions.py:744-845 _provider_continuation`、`677-740 _render_assistant_message/_continuation_replay`、`688-694 _is_compatible_continuation`；持久化在 `harness_adapters/state/sqlite.py:857-885` 等。core 只做校验与安全降级：`engine.py:5517-5565 _degraded_history`（仅 ENABLED + 有工具 + `requires_continuation_with_tools`，协议/provider 不匹配→assistant 降级为不可信 USER 数据）、`5567-5599 _protocol_exchange`（调用数配对、warning）；能力标记 `harness_adapters/fakes/models.py:240-258`、`model_injection.py:294`。

**结论**：provider 差异已经由 `ModelGateway`/adapter 承担，core 侧是"历史合法化与 fail-closed 降级"，属 Run 安全权威；hook 化会把"历史是否可信"交给 Host，危险且无净收益。**不建议**（高）。

### A7 profile / context policy（不建议）

**现状证据**：`contracts/profile.py:55-107 ProfileContextPolicy`（source_allowlist / include_session_history / max_history_messages，history limit 需 include_session_history）；`244-339 Profile`；`engine.py:10008-10059 _apply_profile`（受信注册版本相等、ExecutionContext ref 匹配、capability_allowlist 交集、required ⊆ allowlist、仅 child run 才与 context source_allowlist 求交、deadline 取 `max_duration_seconds` 最小值）、`10061-10096 _effective_budget`（逐维度取最小）、`10098-10110 _profile_history`。

**结论**：Profile 本身就是"受信静态注册的策略注入面"，比 hook 更强的保证（无 timeout/cancel/optional-failure 语义，版本不可协商）。改成 hook 会把授权/预算/deadline 决策放进 kernel 的"可选失败继续"语义，削弱 fail-closed。**不建议**（高）；建议把"A1 合并后 PersonalMemory 来源"细化进 Profile context_policy（已有 source_allowlist 机制）而不是新建触发点。

### A8 over-limit context recovery（W8）（不建议）

**现状证据**：`loop/state.py:196-205`（`context_recovery_count ∈ {0,1}`；`pending=True` 要求 count==1、`model_stream_status=FAILED`、`error_code=="context_length_exceeded"`、无 streamed_proposals）；`loop/strategy.py:72-127`（pending→`RecoverContext`；超限且 count>0→`Fail(context_recovery_exhausted)`）；engine `5853-5867`（输入预算减半 `input_budget//2`，≤0→`context_capacity_exceeded`）、`5015`（摘要触发互斥）、`5171`（摘要预算守卫）、`6227`（recovery 时不再发 EXTRACTIVE completed 事件）。

**结论**：典型 Run 状态转换 + 预算权威 + 单次恢复语义，是 C1/反例的正面例子；hook 无法表达，且会破坏重复恢复防护。**不建议**（高）。

## 2. 本范围明确不应 hook 化的清单

1. **Run 状态转换与恢复**：W8 over-limit recovery（A8）、摘要请求/完成/失败的 Run 状态机、CompactionOperation 序号与持久化。
2. **预算与计费**：`_effective_budget`、`ContextBuilder` 的预算/裁剪/评估、摘要模型调用的预算结算。
3. **确定性压缩本体**：`DeterministicCompactor` 在 Snapshot 构建内的纯函数截断（已是可替换 compactor 字段，无需 hook）。
4. **LLM summary 编排**：模型调用、`context.compaction.*` 事件与 Journal 事实、崩溃窗口 fail-closed。
5. **Profile 授权面**：Profile 版本/来源/capability/deadline 强制 —— 应保持"受信静态注册 + core 强制"。
6. **reasoning 能力协商**：ModelCapabilities + `selection_supported`，不是策略。
7. **provider continuation 渲染/历史降级**：adapter 渲染、core 合法化；不得交给 Host 决定信任。
8. **MemoryReader 长期记忆读取 Port**：数据访问 Port，且 AGENTS.md 明确记忆必须经 MemoryReader（A1 合并后仍保留）。
9. **敏感 payload**：摘要 prompt 中的 transcript、continuation payload、DebugCapture 原文不得进入 hook 可见范围。

## 3. 需要 Lead 复核的分歧点

1. **A1 方向**：删 Provider 保 Contributor（我的建议）vs 保持双轨只抽公共校验。前者需契约 v1 §4/ADR-0030/P5 迁移文档修订，且 P5 刚落地，文档成本真实；若本批不接受修订，建议只抽 `_validate_context_fragments` 去重（零契约变更，净约 −20 行）。请 Lead 定方向。
2. **A1 隐藏成本**：kernel 目前把贡献者异常折叠为 `context_contribution_failed`（`kernel.py:588 + 171-176`），丢失 `ContextSourceUnavailable.safe_error_code`；合并前必须补特判（约 8 行），否则 Provider 路径的具体失败码退化。这是"合并后才暴露"的成本，需计入。
3. **A2 是否本批做**：typed `ContextWindowOverride` 约中性 LOC，收益在边界卫生；若本批聚焦 A1，可暂缓但应记录。
4. **A3b prompt 归属**：把 10 段摘要 prompt 挪进 Profile 是产品/安全边界问题（core 安全模板 vs 产品策略），需 ADR-0027/0032 判断，不建议本批顺手做。

## 4. 证据索引（关键 file:line）

- 双轨契约：`ports/context_provider.py:38-44`；`ports/context_contributor.py:18-27`；`contracts/context.py:1195-1272/1279-1382/1386-1442`。
- 双轨执行：`runtime/engine.py:5929-5938`（请求派生）、`5940-6005`（Provider）、`6007-6041`（MemoryReader）、`6042-6050`（Contributor）、`6492-6577`（kernel 调用与再校验）；`engine.py:452-463`（source scope）。
- kernel：`lifecycle/kernel.py:171-176`（固定失败码）、`521-639`（contribute_context）、`registry.py:28-36/43/114-157`。
- 契约/ADR：`docs/contracts/harness-lifecycle-extensions-v1.md` §4（双轨声明）；`docs/migration/harness-lifecycle-extensions-migration.md:11`（P5）；`docs/adr/ADR-0030*.md`。
- A2：`engine.py:580/587/595-596/611/619/622/642-655`；`otakuneko_backend/browser_agent.py:770-835`（窗口/闭包）；`context/window.py:41-90`；`harness_host/model_injection.py:142-166`；`harness_host/composition.py:336-479`。
- A3/A3b：`engine.py:4944-4976/4978-5072/5074-5108/5148-5465`、`498`、`502`；`contracts/compaction.py:58-60/87-120/292-309`；`contracts/profile.py:55-107/244-339`；`context/compaction.py`。
- A5：`engine.py:5467-5501/6052-6058`；`contracts/reasoning.py:45-138`；`model_injection.py:245-316`。
- A6：`engine.py:5503-5565/5567-5694`；`harness_adapters/model/chat_completions.py:677-845`；`harness_adapters/state/sqlite.py:857-885`。
- A7：`engine.py:9991-10110`；`contracts/profile.py`。
- A8：`loop/state.py:196-205`；`loop/strategy.py:72-127`；`engine.py:5853-5867/5015/5171/6227-6260`。
- 测试面对照：`tests/harness/contracts/test_context_provider.py`；`tests/harness/security/test_p5_context_contribution.py`；`tests/harness/security/test_context_revocation.py`；`tests/harness/security/test_forgotten_context.py`；`tests/harness/integration/test_context_baseline.py`；`tests/harness/acceptance/test_personal_runtime_e2e.py:675`；`tests/harness/integration/test_personal_boundary.py:317`。

## 5. 方法与限制

- 仅静态阅读与 grep；未运行任何测试，未验证合并后的行为等价性（净简化估算误差约 ±30%）。
- 当前工作区含大量未提交改动，行号以本次阅读时为准（2026-11-30 16:0x）。
- A1 的测试改写量按引用点估算（约 40 处 `context_provider` 引用、约 15 处 contributor 引用），未逐文件评估。
