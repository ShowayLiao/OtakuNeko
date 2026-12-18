# Context Compression C3：预算评估、Provider 窗口与 W8 生产错误分类

- **日期**：2026-11-23
- **状态**：C3a（评估/窗口/错误分类）代码、契约与定向测试已完成并通过（16 个新增测试、89 个回归测试、Ruff/mypy 均通过）。C3 的 engine 主动触发接线由 Lead 完成；本文第 8 节给出接口清单与当前工作区接线核对结果，engine 部分由 Lead 在本文件继续补写。
- **负责人**：c3-budget（shared task-3，C3a 负责人）
- **依据**：[Context Compression 架构审计](./context-compression-architecture-audit.md)（C3、D2、D8、§7.1 契约影响、§7.3 验收）、[ARCHITECTURE.md](../../ARCHITECTURE.md)（AutoCompact 边界 368–374、427–443）、[CONTRACTS.md](../../CONTRACTS.md) §2.1 / §7.11 / §7.12 / 附录 A.8、[ADR-0027](../adr/ADR-0027-context-budget-evaluation-and-proactive-autocompact.md)
- **边界**：未修改 `backend/src/harness_core/runtime/engine.py`、`backend/src/otakuneko_backend/browser_agent.py`、`backend/src/harness_host/composition.py`、`CONTRACTS.md`、`ARCHITECTURE.md`（Lead 独占）；契约增量以本文第 3 节精确文本提交。

## 1. 目标与审计缺口

审计 C3 记录了三个缺口：

1. 预算评估内嵌在 `ContextBuilder.build` 中（`context/builder.py`），没有独立、确定性的评估结果，也没有可供 Loop/Runtime 消费的压力信号；
2. 模型上下文窗口在生产路径上是硬编码的（`browser_agent.py:1_048_576`、`harness_host/composition.py:4096`），`ProviderCapabilities.max_context_tokens` 没有进入 `ContextBuilder`；
3. `context_length_exceeded` 没有生产来源（生产 Adapter 不产生该错误码），W8 Context recovery 在真实 Provider 上不可达。

C3a 交付：**评估与 build 共用同一 plan 的预算评估纯函数**、**Provider 窗口可信解析 API**、**W8 错误码的唯一生产点（Provider Adapter）**，并给出 engine 需要的调用点与契约增量。非目标（与 ADR-0027 一致）：不由 Context 触发压缩或调用模型、不新增事件/Journal 表、不改变 Snapshot 投影与 hash 语义、不新增厂商专用协议、不做非流式 W8 恢复、不改 engine/前端。

## 2. 修改文件

| 文件 | 类型 | 说明 |
| --- | --- | --- |
| `docs/adr/ADR-0027-context-budget-evaluation-and-proactive-autocompact.md` | 新增 | 评估/build 分离、压力状态、确定性压缩 vs LLM 摘要、窗口来源与安全回退、W8 唯一生产点、non-goals、契约增量 |
| `backend/src/harness_core/contracts/context.py` | 修改 | 新增 `BUDGET_EVALUATION_POLICY_VERSION`、`ContextBudgetPressure`、`ContextBudgetAssessment`（冻结、`to_dict`/`from_dict`） |
| `backend/src/harness_core/context/budget.py` | 修改 | 保留既有 `ContextBudgetExceeded`/估算函数；新增 `SUMMARY_TRIGGER_PERCENT`、`evaluate_budget_pressure()`、`evaluate_context_budget()` |
| `backend/src/harness_core/context/window.py` | 新增 | `ProviderContextSource` / `ProviderContextLimit` / `ProviderContextWindowUnavailableError` / `resolve_provider_context_window()` |
| `backend/src/harness_core/context/builder.py` | 修改 | 抽出共享 `_ContextPlan`/`_plan()`；`build()` 复用 plan 并只从 plan 结果抛 `ContextBudgetExceeded`；新增 `ContextBuilder.evaluate()`；`build_metadata` 增加 `budget_assessment`（不参与 hash） |
| `backend/src/harness_adapters/model/errors.py` | 修改 | 新增 `ProviderContextLengthExceededError`（safe code `context_length_exceeded`） |
| `backend/src/harness_adapters/model/chat_completions.py` | 修改 | 新增 `_is_context_length_error()`；HTTP 400 分类与已打开流的无内容 error frame 归一化；限流/认证/网络/其它 4xx/5xx 不变 |
| `backend/tests/harness/contracts/test_context_budget_assessment.py` | 新增 | 预算评估 DTO/压力四态/混合内容估算/Provider 窗口三来源 |
| `backend/tests/harness/contracts/test_context_length_adapter.py` | 新增 | 超限分类正/负样例（流式 + 非流式） |

## 3. 契约增量（精确文本，供 Lead 合并 CONTRACTS.md）

### 3.1 §2.1 增补：预算评估结果

```markdown
### 2.1 补充（C3a）：ContextBudgetAssessment

- Context Engine 必须在构造 `ContextSnapshot` 前能给出确定性的预算评估结果
  `ContextBudgetAssessment`，字段至少包括：`model_context_limit`、
  `reserved_output_tokens`、`allowed_input_tokens`（= `model_context_limit -
  reserved_output_tokens`）、`estimated_input_tokens`（本次 build 将产生的输入估算）、
  `required_input_tokens`（必需内容下限）、`untrimmed_input_tokens`（未做任何
  压缩/裁剪时的估算）、`optional_input_tokens`、`estimated_savings_tokens`、
  `trigger_threshold_tokens`、`pressure`、`can_compact_deterministically`、
  `needs_llm_summary`、`required_uncontainable`、`deterministic_actions`、
  `source_versions`、`policy_version`（当前 `budget-eval-v1`）。
- `pressure` 为四态枚举：`ok`、`deterministic_compaction_available`、
  `llm_summary_required`、`uncontainable`。评估与 `build()` 共用同一 plan、同一
  `TokenEstimator`/`DeterministicCompactor` 与同一来源版本/权限/计量规则；评估是纯函数：
  确定性、不调用模型、不修改输入、不产生副作用。
- 评估规则固定为：`allowed = model_context_limit - reserved_output_tokens`；
  `trigger_threshold_tokens = allowed * 80 // 100`；
  `required > allowed` → `uncontainable`；`untrimmed > allowed` 且必须排除可选来源
  （整轮历史、Memory、fragments）→ `llm_summary_required`；`untrimmed > allowed`
  或 `untrimmed > trigger_threshold_tokens` → `deterministic_compaction_available`；
  否则 `ok`。`uncontainable` 时 `build()` 仍以既有 `ContextBudgetExceeded` 拒绝调用，
  消息与异常类型不变。
- 评估结果作为审计字段写入 `ContextSnapshot.build_metadata["budget_assessment"]`
  （冻结 JSON），不参与 `snapshot_hash`；Journal/事件可投影该字段，但不得包含消息正文、
  refs 明文或 provider payload。
```

### 3.2 Provider 上下文窗口来源（新增小节，建议并入 §2.1 或 §7.11 附近）

```markdown
### Provider 上下文窗口来源（C3a）

- `ContextBuilder.model_context_limit` 必须来自可信来源，解析优先级固定为：
  显式运维配置 > `ProviderCapabilities.max_context_tokens` > 调用方显式
  `fallback_limit`。
- 三个来源都缺失时必须 fail-closed（`ProviderContextWindowUnavailableError`），
  禁止默认 1M 或其它隐式大窗口；`fallback_limit` 只允许离线 Fake/演示/测试调用方
  显式传入并说明理由。硬编码值不得静默替换，必须作为显式配置或显式 fallback 出现。
- 窗口解析是纯函数（`resolve_provider_context_window`），可附带
  `safety_margin_tokens`（从窗口扣减）与显式 `max_output_tokens`（必须给输入留容量）；
  不做模型调用、不改变 Provider 协议。
```

### 3.3 §7.11 增补：W8 错误码的唯一生产点

```markdown
### 7.11 补充（C3a）：context_length_exceeded 的生产点

- `context_length_exceeded` 的唯一生产点是 Provider Adapter：仅当 HTTP 400 的
  机器可读错误体（`error.code`/`error.type` 等于 `context_length_exceeded`，或
  message 命中固定标记：context_length_exceeded / context length / context window /
  maximum context / prompt is too long / input is too long / too many tokens）
  确认是上下文超限时归一化该码。
- 流式请求在打开模型流后、尚未产生任何文本、tool 块、reasoning 片段与完整提案之前收到
  同类 error frame 时，可归一化该码；已产生内容/工具块/提案或错误类别不明确时不得发出该码，
  保持既有 `provider_error` / `provider_response_incomplete` 降级。
- 流尚未打开（例如 HTTP 400 在 SSE 之前返回）时，Adapter 产出的该码作为**终态安全失败**
  处理，不进入 W8 Context recovery；W8 recovery 只消费已打开流随后给出的
  `ModelStreamFailed(error_code=context_length_exceeded)` 事实。Runtime 既有守卫
  （已有文本/工具块/已接纳提案时降级 `provider_error`）保持不变。
- 非流式 `infer()` 抛 Adapter 层 `ProviderContextLengthExceededError`
  （safe code `context_length_exceeded`）；Core 不按厂商异常分支，仍按既有 generic
  `model_error` 终态处理。网络、认证（401/403）、限流（429）、超时、5xx 与其它 4xx
  不得归一化为此码。
```

### 3.4 §7.12 增补：主动摘要触发规则

```markdown
### 7.12 补充（C3a）：主动摘要触发

- 当 `ContextBudgetAssessment.pressure == llm_summary_required` 时，Loop 可提出
  `SummarizeContext`；`uncontainable` 不得调度摘要，必须 safe fail
  `context_capacity_exceeded`；`deterministic_compaction_available`（含近阈值提示）
  不触发摘要模型调用，仅由 Snapshot 内的确定性压缩/裁剪处理。
- 摘要调用不可递归触发 AutoCompact；摘要请求须幂等绑定 source/entry refs，同一来源
  范围重复评估不得产生第二次摘要调用。
- 评估本身不改变 Loop 状态、不写 Journal；触发摘要的事实与预算结算走既有
  `ContextSummaryRequestedCommitted` / RunBudget 路径。
```

## 4. 关键决策与理由

1. **评估与 build 共用单一 plan**：`ContextBuilder._plan()` 只计算一次 block 选择、压缩与计量，`build()` 从 plan 物化 Snapshot，`evaluate()` 返回 plan 的 `ContextBudgetAssessment`。避免第二套估算逻辑（审计 C3 明确禁止第二套 ContextBuilder/estimator），也保证评估与真实投影使用同一来源版本、权限过滤与计量规则。
2. **保留既有压缩顺序与异常语义**：工具体先压缩、再整轮历史、再 Memory、再 fragments；必需内容（系统指令、当前输入、`required_history_refs`）永不被有损压缩。`build()` 仍在无法容纳时抛既有 `ContextBudgetExceeded`（类型/消息不变），由 engine 映射 `context_capacity_exceeded`。
3. **四态压力 + 80% 触发阈值**：`trigger_threshold_tokens` 用于“接近阈值”提示；只有“必须排除可选来源才能装下”才建议 LLM 摘要，避免为小上下文支付一次摘要模型调用（`deterministic_compaction_available` 明确区分“确定性压缩够用”与“需要 LLM 摘要”）。
4. **评估不调度、Loop/Runtime 决策**：符合 CONTRACTS §7.11/§7.12 与 ARCHITECTURE 的边界——Context 不调用模型、不自行触发恢复；评估结果只作为 Loop/Runtime 可消费的事实/审计字段。
5. **Provider 窗口 fail-closed**：优先显式配置（`configured_limit`），其次 `ProviderCapabilities.max_context_tokens`，再次显式 `fallback_limit`；全缺失抛 `ProviderContextWindowUnavailableError`，绝不默认 1M。理由：D8 要求窗口来自可信配置；隐式大窗口会让预算评估与 Snapshot 全部失真。离线 Host 用显式 4096、浏览器 BYOK 用显式保守 fallback（见第 7/8 节），都是“显式值”而非静默默认。
6. **W8 唯一生产点在 Adapter**：Core 不引入厂商异常类型；Adapter 通过既有 `_safe_error_code` 归一化到既有安全错误码集合（`contracts/models.py` 已包含 `context_length_exceeded`）。流式沿用既有 `ModelStreamFailed` 事实通道，因此 engine settlement/守卫不需要为 W8 改造；非流式语义显式记录为“typed adapter error → 既有 generic model_error 终态”（见 3.3）。
7. **评定结果作为审计字段而非 hash 输入**：`build_metadata["budget_assessment"]` 不参与 `snapshot_hash`，不改变既有 hash policy 版本与投影；仅用于审计/事件（Lead 已用于 `context.compaction.completed` 的 before/after token 数值）。
8. **保留惰性工具体压缩的调用次数语义**：重构中曾用“全量压缩工具体”计算必需下限，导致 recording compactor 多调用一次并触发 `test_core_v2_reasoning_context.py` 回归；最终改为在惰性压缩循环之后取 `cost()` 作为必需基线，与重构前行为完全一致（见 6.3）。

## 5. 新增 API 摘要

- `contracts.context.ContextBudgetAssessment`（frozen kw_only dataclass，`to_dict`/`from_dict`）与 `ContextBudgetPressure`（`ok` / `deterministic_compaction_available` / `llm_summary_required` / `uncontainable`）；常量 `BUDGET_EVALUATION_POLICY_VERSION = "budget-eval-v1"`。
- `harness_core.context.budget.evaluate_budget_pressure(*, model_context_limit, reserved_output_tokens, required_input_tokens, untrimmed_input_tokens, projected_input_tokens, deterministic_actions=(), excluded_optional=False, source_versions=None) -> ContextBudgetAssessment`。
- `harness_core.context.budget.evaluate_context_budget(*, builder, execution_context, model_call_id, user_text, user_ref, history=(), observations=(), tool_definitions=(), memory_candidates=(), fragments=(), protocol_exchange=(), continuation_tokens=None, run_budget_notice=None, source_versions=None) -> ContextBudgetAssessment`（委托 `builder.evaluate()`）。
- `ContextBuilder.evaluate(*, <与 build 相同的参数，除 warnings>) -> ContextBudgetAssessment`。
- `harness_core.context.window.resolve_provider_context_window(provider_capabilities, *, configured_limit=None, configured_output_tokens=None, fallback_limit=None, safety_margin_tokens=0) -> ProviderContextLimit`；`ProviderContextLimit{max_context_tokens, max_output_tokens, source, safety_margin_tokens}`，`source ∈ {capabilities, configured, fallback}`。
- `harness_adapters.model.errors.ProviderContextLengthExceededError(status_code=400)`，`safe_code == "context_length_exceeded"`。

## 6. 测试与真实结果

环境：Windows + PowerShell；每次新进程先设置 `UV_CACHE_DIR`，并用唯一临时目录作为 `TEMP`/`TMP`（pytest 临时目录在沙箱下的既有规避方式），再在 `backend/` 内执行 `uv run --locked python ...`。

| # | 命令（在 `backend/` 内） | 结果 |
| --- | --- | --- |
| 6.1 | `uv run --locked python -m pytest tests/harness/contracts/test_context_budget_assessment.py tests/harness/contracts/test_context_length_adapter.py -q` | **16 passed**，exit 0 |
| 6.2 | `uv run --locked python -m pytest tests/harness/contracts/test_batch08_snapshot.py tests/harness/acceptance/test_batch08_long_context.py tests/harness/acceptance/test_core_v2_autocompact.py tests/harness/contracts/test_core_v2_budget.py tests/harness/contracts/test_core_v2_continuation.py tests/harness/contracts/test_core_v2_context_provenance.py tests/harness/contracts/test_core_v2_run_budget_notice.py tests/harness/integration/test_context_baseline.py tests/harness/integration/test_core_v2_budget_restart.py tests/harness/contracts/test_batch09_reasoning_adapter.py tests/harness/acceptance/test_core_v2_reasoning_context.py -q` | **89 passed**，exit 0 |
| 6.3 | `uv run --locked python -m ruff check src/harness_core/context/builder.py src/harness_core/context/budget.py src/harness_core/context/window.py src/harness_core/contracts/context.py src/harness_adapters/model/errors.py src/harness_adapters/model/chat_completions.py tests/harness/contracts/test_context_budget_assessment.py tests/harness/contracts/test_context_length_adapter.py` | **All checks passed**，exit 0 |
| 6.4 | `uv run --locked python -m mypy src/harness_core/context/builder.py src/harness_core/context/budget.py src/harness_core/context/window.py src/harness_core/contracts/context.py src/harness_adapters/model/errors.py src/harness_adapters/model/chat_completions.py` | **Success: no issues found**，exit 0 |
| 6.5 | `uv run --locked python -m pytest tests/harness -q --ignore=tests/harness/acceptance/test_core_v3_compaction_runtime.py` | **1118 passed, 4 skipped, 16 failed**，exit 1（16 个失败均为环境/既有问题，见 6.5.1；与本轮改动无关） |

6.3 期间修正的问题（仅影响测试/风格，不改变语义）：新增测试首次运行 2 failed（测试侧：重复 `user_text` 关键字、把 `ProviderUnavailableError` 误当 `ProviderRequestError` 子类），已修正后 16 passed；Ruff 报告 4 个 E501 与 mypy 1 个 Optional 比较，已按最小改动修正后全绿。

### 6.5.1 全量测试的 16 个失败（环境/既有，非本轮改动）

失败分布：`tests/harness/acceptance/test_model_faults_p1.py`（8）、`test_model_host_p1.py`（3）、`tests/harness/integration/test_batch12_mcp_read.py`（5）。

已定位的证据（与仓库代码无关）：

- 当前 shell 环境带有代理变量，`NO_PROXY`/`no_proxy` 的值为 `localhost,127.0.0.1,::1,[::1]`。本机 httpx 版本在 `httpx.AsyncClient()`（默认 `trust_env=True`）解析代理白名单时，对带方括号的 IPv6 项抛 `httpx.InvalidURL: Invalid port: ':1]'`；最小复现不 import 仓库任何模块：

  ```text
  uv run --locked python -c "import httpx; httpx.AsyncClient()"
  → httpx.InvalidURL: Invalid port: ':1]'  (from httpx/_utils.py URLPattern)
  ```

  受影响测试均直接创建 ambient `httpx.AsyncClient()` 并连接本地 HTTP server；因此属于运行环境限制，不是本轮修改引入。
- `test_batch12_mcp_read.py` 的失败表现为本地 streamable-http MCP 业务服务返回 `ToolStatus.FAILED` / `server_directory_changed`，同样依赖本地服务与网络沙箱，与本轮 context/budget 改动无交集。

### 6.5.2 一个外部新增文件导致的全量 collection 错误（非本轮改动）

全量粗跑（未加 `--ignore`）时会遇到：

```text
ERROR tests/harness/acceptance/test_core_v3_compaction_runtime.py
E  SyntaxError: unterminated triple-quoted string literal (detected at line 304)
```

该文件不是 C3a 交付（其 docstring 为乱码字节，疑似并发写入/编码问题），未被我修改；6.5 的统计使用 `--ignore` 排除它。该文件疑似为 C3/C4 engine 侧测试，建议 Lead 检查其编码与内容后再纳入全量门禁。

### 6.5.3 回归定位与修正记录

`tests/harness/acceptance/test_core_v2_reasoning_context.py::test_tool_body_compaction_preserves_identity_pairing_and_never_compacts_assistant` 在重构第一版失败：recording summarizer 被多调用一次（`calls` 多出一条 LONG_RESULT）。根因是我最初用“全量压缩工具体”的方式计算必需下限，导致每次 build 额外调用 compactor；已改为在惰性工具体压缩循环之后取 `cost()` 作为必需基线，调用次数与重构前完全一致，回归恢复 89 passed。

## 7. 未通过项与已知风险

1. **全量测试 16 个失败**（6.5.1）：环境代理变量与本地 MCP 服务导致，非本轮改动；已在报告中给出最小复现证据。未将环境修改变成仓库代码改动（避免过度防御）。
2. **非流式超限的可观测性有限**：`infer()` 抛 `ProviderContextLengthExceededError`，但 engine 现有非流式分支对厂商异常统一按 `model_error` 处理（Core 不引入厂商异常分支）。这是有意的契约语义：W8 recovery 只允许“已打开流”的事实；代价是日志/事件里看不到 `context_length_exceeded` 精确码。若后续需要非流式可观测性，建议在 Core 定义与厂商无关的归一化异常接口（新 Contract 决策，不在 C3a 范围）。
3. **浏览器 BYOK 窗口来源（最终实现，Lead 接线条目）**：`ModelTarget`（per-Run BYOK）目前只有 endpoint/model，没有窗口字段，注入 gateway 的 `ProviderCapabilities.max_context_tokens` 对浏览器 Run 只是宿主默认值而非按 Run 权威声明。因此 `browser_agent.py` 只信任显式部署配置：`HARNESS_MODEL_MAX_CONTEXT_TOKENS`（经 `harness_host.model_injection.CONTEXT_ENV` 读取）存在时用其值，否则使用文档化保守 fallback（`_FALLBACK_MODEL_CONTEXT_TOKENS = 65_536`），不采用注入 capabilities 的窗口值；输出预留为 `min(16_384, limit // 4)`，避免小窗口下预留超过输入容量。对真实长上下文模型（如 200K）偏保守（更早触发确定性裁剪），但对“未声明窗口”的 Provider 属于安全方向；后续若要按 Provider 真实窗口提升利用率，需要在浏览器模型选择/`ModelTarget` 中传递 `max_context_tokens`（建议单独立项）。验证：`test_browser_agent_*`/`mcp_dynamic*`/`session_title`/`standalone` 定向回归 35 passed（exit 0），且 `test_browser_agent_bangumi_tools.py` 断言 `builder.model_context_limit == 65_536`、`reserved_output_tokens == 16_384`。
4. **估算误差**：预算评估复用 `utf8-bytes-v1` + 10% margin 的保守估算；与 Provider 真实 token 计数可能不同。极端情况下 `uncontainable` 可能是误报（估算偏大）或漏报（Provider 侧更严格）。当前策略与既有 Context 契约一致（估算 + 显式压缩/拒绝），不新增第二套估算器。
5. **主动摘要收益依赖 engine 的候选切分**：C3a 只提供压力信号；engine 侧 `_proactive_summary_candidates` 使用 `estimate_text_tokens`（len//2）而非 `TokenEstimator`，且“保留最近历史尾巴”的预算与 builder 的实际计量可能略有偏差；摘要后若仍不满足预算，确定性裁剪仍会兜底（不会破坏正确性）。建议 Lead 评估是否统一到 `context_builder.token_estimator.count`（非阻塞）。
6. **Run 首次模型调用不主动摘要**：engine 当前以 `loop.model_calls > 0` 为前置条件；长历史续跑 Run 的第一次调用若压力为 `llm_summary_required`，会先走确定性裁剪。属 Lead 决策的现状，不是 C3a 缺陷；记录为已知限制。
7. **未运行**：未执行 `backend/scripts/check.py --batch <Batch>` 全量门禁、前端测试与真实 Provider 调用（按任务约束禁止付费模型/真实网络）。上述门禁应由 Lead 在统一验收时执行。

## 8. Lead 接线核对（当前工作区状态）

以下为 C3a 对 engine/host 的接口要求与当前工作区实际接线的核对结果（以最终提交代码为准；engine 部分最终解释权归 Lead）：

| 调用点 | 当前状态（已核对） | 说明/建议 |
| --- | --- | --- |
| `harness_host/composition.py` 窗口解析与 ContextBuilder 接线 | ✅ 已接：`:24` 导入、`:273-278` `resolve_provider_context_window(selected_model.capabilities, configured_limit=4096)`、`:310` `model_context_limit=context_window.max_context_tokens` | 离线 Host 明确配置 4096，优先级 configured > capabilities，保留既有行为 |
| `otakuneko_backend/browser_agent.py` 窗口解析 | ✅ 已接（最终）：`:42` 导入、`:412-415` 显式 `configured_limit = _configured_model_context_tokens()`（`HARNESS_MODEL_MAX_CONTEXT_TOKENS`）否则忽略注入 capabilities 并用 `fallback_limit=_FALLBACK_MODEL_CONTEXT_TOKENS`（65536）、`:419-420` `reserved_output_tokens = min(16_384, limit // 4)`、`:462-468` 作为模型窗口/输出预留 | 见 7.3：BYOK per-Run 无窗口字段，只信任显式配置或文档化 fallback |
| `runtime/engine.py` 主动摘要评估 | ✅ 已接：`:5089-5105` 在 `build()` 前调用 `_maybe_request_proactive_summary(...)`，返回 `True` 时跳过本次模型调用并由 Loop 走 SummarizeContext；`:4165-4182` 调 `context_builder.evaluate(...)` 并仅在 `pressure is LLM_SUMMARY_REQUIRED` 时触发；`:4197-4200` 同 refs 去重、`:443/:392` 尝试次数上限 | 与 C3a 压力语义一致；候选切分建议见 7.5 |
| `runtime/engine.py` 预算超限安全失败 | ✅ 既有：`build()` 抛 `ContextBudgetExceeded` → `:5123-5128` `context_capacity_exceeded` | 无需改动；`uncontainable` 不调度摘要 |
| `runtime/engine.py` 审计字段消费 | ✅ 已接：`:5205-5236` 读取 `snapshot.build_metadata["budget_assessment"]["untrimmed_input_tokens"]` 作为 `context.compaction.completed` 的 `estimated_tokens_before` | `budget_assessment` 不参与 hash，符合设计 |
| W8 生产错误分类 | ✅ Adapter 已产出事实：`chat_completions.py` 400 分类与 SSE error frame 归一化；`ModelStreamFailed(error_code=context_length_exceeded)` 走既有 settlement：未打开流 → 终态失败，已打开流且无内容 → `record_model_stream_failed` → `RecoverContext`；既有 `handle_failure` 在已有文本/工具块/提案时降级 `provider_error` 的守卫未改动 | engine 侧无需为 W8 新增分支；建议验收时用 Fake/真实 Provider 样例覆盖“400 pre-open”和“200 + 首帧 error”两种形态 |

engine 部分尚可能由 Lead 继续补充的事项（非 C3a 阻塞项）：摘要候选切分统一到 `TokenEstimator`（7.5）；首次调用是否允许主动摘要（7.6）；非流式超限精确码的可观测性（7.2，需 Contract 决策）。

### 8.1 Lead 补充：engine 主动压缩触发与审计接线（已完成）

- **触发点**：`_call_model` 在计算 `source_versions`、`continuation_tokens`、`run_budget_notice` 之后、`builder.evaluate()`/`build()` 之前调用 `_maybe_request_proactive_summary(...)`；返回 `True` 时直接 `return None`，由 Loop 下一次 `plan()` 依据已提交 `ContextSummaryRequestedCommitted` 产生 `SummarizeContext`。
- **压力判定**：`evaluate()` 的 `ContextBudgetAssessment.pressure is ContextBudgetPressure.LLM_SUMMARY_REQUIRED` 才请求摘要；`deterministic_compaction_available`/`ok`/`uncontainable` 均不请求（`uncontainable` 仍由既有 `build()` 抛 `ContextBudgetExceeded` → `context_capacity_exceeded`）。前置条件：`loop.model_calls > 0`（Loop 只在有模型调用后产生 SummarizeContext）、无 active summary、`proactive_summary_attempts < _MAX_PROACTIVE_SUMMARIES(=3)`、候选 `entry_refs` 与上次请求不同、距上次摘要完成至少 2 次模型调用（`proactive_summary_baseline_model_calls`）。
- **请求内容**：`_proactive_summary_candidates(history, allowed_input_tokens)` 从最近历史向前累计估算，保留预算约 1/4 的近期原文尾巴；其余 `SESSION_HISTORY`/`SESSION_SUMMARY` 窗口作为 `entry_refs` 与 `source_messages`。`source_version=digest_json([message.to_dict() ...])`（满足 `TranscriptSummary` 的 digest 校验），`summary_version=max(1, loop.context_summary_version + 1)`。
- **审计与同 Run 生效**：请求提交附 `context.compaction.started`；Started 事实附 `progress`；Completed 事实附 `completed`；失败附 `failed`；确定性 `extractive-v1` 压缩在主 Snapshot 构建时附 `completed`（before 取 `budget_assessment.untrimmed_input_tokens`）；全部与对应 Loop fact 在同一次 `_advance` 提交并按 sequence 排序。摘要完成后当前 Run 立即按 entry refs 重基线；详见 [C4 报告](./context-compression-C4.md)。
- **验收**：`tests/harness/acceptance/test_core_v3_compaction_runtime.py` 2 passed（同 Run 重基线 + 主动压缩）；`tests/harness/acceptance/test_core_v3_compaction_recovery.py` 2 passed（崩溃窗口）；`tests/harness/acceptance/test_core_v2_autocompact.py` 8 passed；定向 8 文件回归 43 passed。命令见 [C4 报告 §测试](./context-compression-C4.md)。

### 8.2 对 6.5.2 的更正

6.5.2 中 `test_core_v3_compaction_runtime.py` 的 `SyntaxError` 是 c3 全量统计时刻的**过期观察**：该文件当时确实被一次失败的 PowerShell 文本替换破坏编码，随后已由 Lead 用 write 工具整文件重写为 UTF-8，最终该文件与 `test_core_v3_compaction_recovery.py` 均通过。当前全量 collection 不再受该文件阻塞；c3 的 1118 passed 统计因 `--ignore` 少计了这两个文件（4 个测试）。

## 9. 复现命令

```powershell
$env:UV_CACHE_DIR = 'backend/.artifacts/uv-cache'
$t = Join-Path (Get-Location) ('.artifacts\t-' + [guid]::NewGuid().ToString('N').Substring(0,8))
New-Item -ItemType Directory -Force $t | Out-Null
$env:TEMP = $t; $env:TMP = $t
cd backend

uv run --locked python -m pytest tests/harness/contracts/test_context_budget_assessment.py tests/harness/contracts/test_context_length_adapter.py -q
uv run --locked python -m ruff check src/harness_core/context src/harness_adapters/model/errors.py src/harness_adapters/model/chat_completions.py
uv run --locked python -m mypy src/harness_core/context src/harness_adapters/model/errors.py src/harness_adapters/model/chat_completions.py
```

## 10. 关联决策

[ADR-0027：Context 预算评估、Provider 窗口与 W8 主动压缩](../adr/ADR-0027-context-budget-evaluation-and-proactive-autocompact.md)。
