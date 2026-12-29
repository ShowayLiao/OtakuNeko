# ADR-0027：Context Budget 评估、Proactive AutoCompact 判定与 Provider 窗口来源

- **日期**：2026-11-23
- **状态**：Accepted（契约、Context 纯函数与 Provider 错误分类已实现；Runtime/Loop 主动压缩接线与 Provider 窗口调用点替换由 Lead 按本 ADR 与 [C3 报告](../reports/context-compression-C3.md) 的清单补齐）
- **规范**：[Contract §2.1 Context Engine](../../CONTRACTS.md#21-context-engine)、[Contract §7.11 W8 Context Recovery](../../CONTRACTS.md#711-w8-context-recovery)、[Contract §7.12 W9 Snapshot 来源、AutoCompact 与原始对话检索](../../CONTRACTS.md#712-w9-snapshot-来源autocompact-与原始对话检索)、[Contract 附录 A.8](../../CONTRACTS.md#a8-context-投影规则)、[架构基线](../../ARCHITECTURE.md)
- **依据**：[Context Compression 架构审计](../reports/context-compression-architecture-audit.md)（C3、D2 触发策略、D8 窗口来源）、[ADR-0014 Runtime/Loop 流式控制](ADR-0014-runtime-loop-streaming-control.md)、[ADR-0019 统一 Runtime Task/Query 与 Context](ADR-0019-unified-runtime-task-query-and-context.md)、[ADR-0026 Compaction Operation 生命周期与公开事件](ADR-0026-compaction-operation-lifecycle-and-events.md)

## 背景

1. **预算评估内嵌在构建里。** `ContextBuilder.build()` 在同一个方法中完成校验、成本估算、确定性裁剪和超限拒绝。Runtime 只有在 `ContextBudgetExceeded` 之后才知道上下文无法容纳，无法在真正构建/调用模型之前判断「应先做 LLM 摘要」。
2. **没有独立的压力信号。** 现有代码无法区分「小上下文」「接近阈值」「确定性裁剪可容纳」「必需内容本身超限」；也无法把该判断提供给 Loop 作为提出 `SummarizeContext` 的依据。审计 C3 要求评估与构建分离，D2 推荐：Context 纯函数评估 → Loop 决定 → Runtime 显式调度。
3. **Provider 窗口硬编码。** `otakuneko_backend/browser_agent.py` 写死 `model_context_limit=1_048_576`，`harness_host/composition.py` 写死 `4096`；`ProviderCapabilities.max_context_tokens` 已存在、并可由 `HARNESS_MODEL_MAX_CONTEXT_TOKENS` 注入，但没有任何生产代码消费它。审计 D8 要求从可信配置解析窗口，未声明时保守回退或失败关闭。
4. **W8 没有生产触发点。** Provider Adapter 从不产生 `context_length_exceeded`（`chat_completions.py` 的 400 分类只识别 reasoning-continuation 与 invalid-request），因此 Run 的 Context recovery 分支在生产中不可达；同时必须确保网络/认证/限流与其他错误不被误判成上下文超限。
5. **非流式与流式语义未定义。** 目前 400 响应只在非流式路径被分类，SSE `error` frame 一律映射为 `provider_response_incomplete`；上下限错误在两种路径上的可恢复性与终态语义需要明确边界。

## 决策

1. **评估与构建分离，但共享唯一 Plan。**
   - `ContextBuilder` 增加内部 `_plan()`：纯函数（无 I/O、无模型调用、不读取 Loop/Run 状态），`build()` 与 `evaluate()` 共用同一份校验、计量、裁剪逻辑。
   - `ContextBuilder.evaluate(**build 输入) -> ContextBudgetAssessment`；模块级 `evaluate_context_budget(*, builder, ...)` 只是薄封装，便于 Runtime 直接调用。
   - 计量唯一来源：同一 `TokenEstimator`（method/margin/wrappers）、同一 `DeterministicCompactor`、同一 continuation token、tool-definition token 与 request wrapper 规则；不得出现第二套 estimator 或第二套裁剪顺序。
   - `build()` 的 `ContextBudgetExceeded` 改为由 plan 的 uncontainable 结果抛出，异常类型与消息保持不变（兼容 `test_batch08_snapshot` 的既有断言）。
2. **评估结果是契约 DTO，压力状态固定四态。**
   - `ContextBudgetAssessment`（`contracts/context.py`，frozen、`to_dict()`/`from_dict()`、`policy_version="budget-eval-v1"`）字段：`model_context_limit`、`reserved_output_tokens`、`allowed_input_tokens = model_context_limit - reserved_output_tokens`、`estimated_input_tokens`（当前投影的 build 成本）、`required_input_tokens`（不可约必需内容成本）、`untrimmed_input_tokens`（未裁剪内容成本）、`optional_input_tokens = untrimmed - required`、`estimated_savings_tokens = untrimmed - estimated`、`trigger_threshold_tokens`、`pressure`、`can_compact_deterministically`、`needs_llm_summary`、`required_uncontainable`、`deterministic_actions`、`source_versions`、`policy_version`。
   - `required_input_tokens` 的含义：system instruction + 当前用户输入 + `required_history_refs` 以及派生必需摘要 + 工具调用关联（工具体已按确定性策略压缩到最小）+ tool definitions + wrappers + continuation tokens。它们是「无论怎么裁剪都必须保留」的内容。
   - 四态判定（`evaluate_budget_pressure` 纯函数，`SUMMARY_TRIGGER_PERCENT=80`）：
     - `ok`：`untrimmed_input_tokens <= trigger_threshold_tokens`；
     - `deterministic_compaction_available`：`untrimmed > trigger`，但构建只需确定性压缩即可容纳（含接近阈值但当前无需裁剪，以及仅压缩工具/长文本体就足够的情况）；
     - `llm_summary_required`：`untrimmed > allowed` 且构建必须整体排除可选来源（历史轮次 / Memory / Fragment），即确定性压缩已经损失对话内容，LLM 摘要才是保语义的补救；
     - `uncontainable`：`required_input_tokens > allowed`，任何投影都无法容纳，必须安全失败 `context_capacity_exceeded`。
   - 三个布尔与压力状态一一对应：`required_uncontainable = pressure == uncontainable`；`needs_llm_summary = pressure == llm_summary_required`；`can_compact_deterministically = estimated_input_tokens <= allowed`（确定性构建可成功）。
   - 评估纯函数不产生副作用：不修改输入序列、不写 Journal/Event、不调用模型、不发起 Memory 查询；评估结果由调用方（Runtime）写入 `snapshot.build_metadata["budget_assessment"]` 作为审计，不进入 hash 输入。
3. **Loop/Runtime 决策边界（D2）。** Context 只产出 assessment；Loop 依据 `needs_llm_summary` 提出 `SummarizeContext`，Runtime 显式调度一次无工具摘要模型调用并在同一 RunBudget 内计量；`uncontainable` 不得调度摘要（必然浪费预算），直接按既有 `context_capacity_exceeded` 失败；`ok` 不触发任何压缩；`deterministic_compaction_available` 只是提示「确定性裁剪可用」，不得据此自动改写用户输入、system 约束或 Run 预算。评估必须发生在 build 之前，且不改变 build 的输入集合。
4. **Provider 窗口来源与安全回退（D8）。**
   - 新 API：`resolve_provider_context_window(provider_capabilities, *, configured_limit=None, configured_output_tokens=None, fallback_limit=None, safety_margin_tokens=0) -> ProviderContextLimit`；`ProviderContextLimit` 字段 `max_context_tokens`、`max_output_tokens`、`source`（`capabilities` / `configured` / `fallback`）、`safety_margin_tokens`。
   - 优先级：显式配置 > `ProviderCapabilities.max_context_tokens` > 调用方显式 fallback（仅限离线 Fake/演示与测试）；全部缺失 → `ProviderContextWindowUnavailableError`（fail-closed），绝不默认 1M 或任何隐含大窗口。
   - 窗口数值只来自服务端可信配置（env/HostConfig/Fake 声明）；用户输入、模型输出、Memory 中的数值一律不采纳。现有硬编码值只报位置、由 Lead 在调用点替换为解析结果；离线 Host 用显式 `4096` 配置保持行为不变。
   - 输出 token 预留继续由 `reserved_output_tokens` 独立表达；窗口解析的 `safety_margin_tokens` 仅用于显式缩小可用窗口，不与输出预留混用。
5. **W8 错误码唯一生产点在 Provider Adapter。**
   - `harness_adapters/model/errors.py` 新增 `ProviderContextLengthExceededError`（`safe_code="context_length_exceeded"`，默认 status 400），沿用既有 `_safe_error_code` 归一化与 `ModelStreamFailed` 安全错误码白名单。
   - 只有 Adapter 确实收到 Provider 上下文超限响应时才分类：(a) 非流式 HTTP 400，且响应体含机器可读标记（`error.code`/`error.type` 为 `context_length_exceeded`，或明确的上下文长度消息片段）；(b) 已打开的 SSE 流收到 error frame 且尚未产生文本、拒绝文本或工具块；(c) 流式请求打开前收到同类 HTTP 400（Adapter 产出有序 `ModelStreamFailed` 事实，而非裸异常）。
   - 网络、认证、限流、其他 4xx/5xx、协议错误一律不得分类为该码；error frame 在已产生文本/工具块之后到达时保持既有 `provider_response_incomplete`。
   - 流未打开时 `context_length_exceeded` 是安全终态失败，不进入 Context recovery；只有「已打开流 + 未产生文本/工具块/提案 + Runtime 未接纳任何提案」才按既有 W8 语义恢复一次。Adapter 不执行恢复，Core 不新增 Provider 专属协议。
   - 非流式 `infer()` 的上下限错误保持终态 `model_error`（Core 不 import Adapter 异常、不新增分支）；该语义写入 §7.11 契约增量。
6. **兼容与不变量。** Snapshot hash 策略版本、裁剪顺序、异常类型/消息、事件错误码白名单保持不变；既有 batch08 snapshot / long-context / autocompact / reasoning 测试必须无回归。
7. **浏览器 BYOK 入口的窗口权威来源。** 浏览器 Run 的 per-Run `ModelTarget` 不含窗口字段，注入 gateway 的 `ProviderCapabilities` 是宿主默认值而非按 Run 的声明；因此 `browser_agent.py` 只信任显式部署配置 `HARNESS_MODEL_MAX_CONTEXT_TOKENS`，未配置时使用文档化独立常量 `_FALLBACK_MODEL_CONTEXT_TOKENS = 65_536`（不读取注入 capabilities 的窗口值），输出预留取 `min(16_384, limit // 4)`。任何隐式 1M 默认都被移除。
   - **2026-11-23 更新（前端窗口/输出设置落地）：** per-Run `ModelTarget` 现可选携带 `max_context_tokens`（校验 1 024–2 000 000 的整数）与 `max_output_tokens`（校验 1–2 000 000 的整数，且两者同时声明时必须小于窗口），由已认证的 BYOK 客户端从其服务商设置声明；`browser_agent.py` 的窗口解析顺序为 per-Run 声明 > `HARNESS_MODEL_MAX_CONTEXT_TOKENS` > `_FALLBACK_MODEL_CONTEXT_TOKENS`，输出预留取声明值（未声明时仍为 `min(16_384, limit // 4)`），`InjectedModelGateway.capabilities` 按 target 声明覆盖窗口，Runtime 通过 `context_builder_factory` 在每次模型调用时取用；声明的输出预留同时作为该次模型请求的 `max_tokens` 上限。这是对决策 4「窗口数值只来自服务端可信配置」的受控例外：该值只影响本地预算、压缩时机与单次请求输出上限，不授予身份、权限或资源访问，且服务端限制取值区间；未声明时行为与既有部署配置完全一致。
   - **2026-12-29 更新（默认窗口与输出上限调整）：** 经 Owner 确认调整各入口默认值：浏览器 BYOK 兜底 `_FALLBACK_MODEL_CONTEXT_TOKENS` 由 `65_536` 调整为 `1_048_576`（1M = 1024×1024）；默认输出预留上限 `_DEFAULT_MAX_OUTPUT_TOKENS` 由 `16_384` 调整为 `65_536`（未声明输出上限时取 `min(65_536, limit // 4)`）；托管体验模型默认上下文窗口 `TRIAL_MODEL_MAX_CONTEXT_TOKENS` 由 `128_000` 调整为 `262_144`（256K，覆盖 `trial_profile_feature_profile`、`probe_managed_trial`、`trial_target` 与 `_managed_context`，输出上限仍受 `profile.max_output_tokens` 约束以保持账本预扣一致）；本地离线演示 Host（`harness_host/composition.py`）保持 `4_096`（输出预留 `256`）不变；`ASSIST_TASK_RUN_BUDGET` 与 `DEFAULT_TASK_RUN_BUDGET` 的 `max_output_tokens` 同步由 `32_768` 调整为 `131_072`（`2 × 65_536`），以匹配两轮保守输出预留。前端服务商设置仍保持留空走后端默认值。

## 契约增量（供 CONTRACTS.md 合并）

- `contracts/context.py`：新增 `ContextBudgetPressure`（`ok` / `deterministic_compaction_available` / `llm_summary_required` / `uncontainable`）、`ContextBudgetAssessment` 及常量 `BUDGET_EVALUATION_POLICY_VERSION="budget-eval-v1"`。
- §2.1：Context Engine 每次模型调用在 build 前可用同一 Plan 产出 `ContextBudgetAssessment`（评估 ≠ 构建，不触发模型调用、不修改输入）；评估结果写入 `snapshot.build_metadata["budget_assessment"]`，不参与 snapshot hash。
- §7.12：AutoCompact 触发判定改为基于 pressure：`llm_summary_required` 时 Loop 可提出 `SummarizeContext`；`uncontainable` 不调度摘要并安全失败 `context_capacity_exceeded`；`ok` 不触发；摘要调用不可递归触发 AutoCompact（既有约束不变）。
- §7.11：澄清 `context_length_exceeded` 的生产条件（未打开流时的 400 / 已打开流首个 error frame 且无文本、无工具块、无提案）；流未打开时该码为终态失败、不进入 recovery；非流式 typed error 不改变 Runtime 的 generic `model_error` 语义。
- §7.11/§6 Provider 能力：模型窗口来自 `ProviderCapabilities.max_context_tokens` 或显式配置；均缺失时 fail-closed，禁止隐式默认大窗口。

## 非目标

- Runtime/Loop/engine 接线（Lead 独占实施，本 ADR 只给 API 与调用点清单）。
- 新增压缩事件类型或前端展示（由 ADR-0026/C2 负责）。
- 供应商专属错误协议解析（Anthropic/Google 等）、真实网络验证、按供应商动态学习窗口。
- 改变 Snapshot 投影/hash 语义、摘要持久化、跨 Run 聚合、Provider 定价或输出 token 预测。
- 非流式路径的 W8 recovery（契约限定为已打开流；若需扩展另立契约决策）。

## 验收

- 契约：`ContextBudgetAssessment` 四态枚举、字段校验、`to_dict`/`from_dict` 往返；`evaluate_budget_pressure` 对 ok / 接近阈值 / 仅确定性压缩可容纳 / 必须整体排除 / 必需内容超限给出正确状态与布尔组合。
- 一致性：同一输入下 `builder.evaluate(...)` 与 `build_metadata["budget_assessment"]` 一致；评估与 build 使用同一 estimator/裁剪顺序；评估不产生副作用（输入序列不变、无模型调用）。
- 兼容：既有 `test_batch08_snapshot`、`test_batch08_long_context`、autocompact、reasoning 测试无回归；超限异常类型/消息与 hash 策略不变。
- Provider 窗口：三来源优先级、`safety_margin_tokens`、全缺失 fail-closed；离线 Host 用显式 4096 保持行为。
- W8 分类：非流式 400 超限、流式打开前 400、已打开流首个 error frame 三种路径产出 `context_length_exceeded`；401/403/429/500、其他 4xx、非 JSON 响应、已产生文本后的 error frame 不得误判。
- 实际测试命令、退出码与未通过项见 [Context Compression C3 报告](../reports/context-compression-C3.md)。

## 影响

- `backend/src/harness_core/contracts/context.py`：新增压力枚举与评估 DTO。
- `backend/src/harness_core/context/builder.py`：抽出 Plan，build 复用；新增 `evaluate()`；`build_metadata` 增加 `budget_assessment`。
- `backend/src/harness_core/context/budget.py`：新增 `evaluate_budget_pressure` 纯函数与 `evaluate_context_budget` 薄封装。
- `backend/src/harness_core/context/window.py`（新）：Provider 窗口解析 API。
- `backend/src/harness_adapters/model/errors.py`、`chat_completions.py`：`ProviderContextLengthExceededError` 与 400/SSE error frame 分类。
- 调用点替换（Lead）：`harness_host/composition.py`、`otakuneko_backend/browser_agent.py`、`runtime/engine.py`（主动摘要判定）。
- 测试：`backend/tests/harness/contracts/test_context_budget_assessment.py`、`test_context_length_adapter.py`。
