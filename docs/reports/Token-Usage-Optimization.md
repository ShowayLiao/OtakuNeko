# Token Usage 统计与展示优化实施报告

> 状态：P0–P4 完成，P5 验收完成（2 项 NOT RUN，见 §7.2/§11）。
> 计划来源：用户 2026-12-05 提供的 P0–P5 实施计划；本报告记录实际实现、验证证据与偏差。

## 1. 目标与约束

- 缓存命中率作为一级展示指标；统一各 Provider 的 Usage 语义；正确累计多次模型调用的 Token。
- 简化聊天输入框底部状态栏；重构 Token Usage Popover；逐次调用详情归入 Inspector。
- 硬约束：不伪造 Usage、未知（`null`）与真实 `0` 严格区分、缓存命中率必须按输入加权（`Σ cache_read / Σ input`，禁止算术平均）、不新增独立 Usage Service/统计库/事件总线、不删除 Journal 事实、不修改 Loop/ContextBuilder/压缩/审批/工具/模型选择逻辑。
- 统计作用域：当前 Run（与现有产品语义一致：Chat UI 展示当前选中 Run 的累计用量；重试产生新 Run，旧 Run 历史保留）。

## 2. P0：现有实现审计与边界

### 2.1 数据链路（真实代码）

| 层级 | 位置 | 说明 |
| --- | --- | --- |
| Provider Adapter | `backend/src/harness_adapters/model/chat_completions.py` `_decode_usage`（约 L1310-1400） | 统一解析 stream/non-stream Usage，DeepSeek 顶层缓存字段与 OpenAI 嵌套字段等义映射，`total_tokens` 缺失时仅在 input+output 均实报时推导并标记 `derived_fields`；原始数值保留在内部 `provider_usage` 白名单中 |
| 契约 | `backend/src/harness_core/contracts/models.py` `ModelUsage` | input/output/total/cache read/write/miss/reasoning/cost，可空；`to_public_dict()` 只输出六个公开计数 |
| Runtime/投影 | `backend/src/harness_core/events/projector.py` `model.started/completed/failed` | `model.completed` 携带 usage、latency_ms、first_token_latency_ms、usage_source、usage_complete、call_kind、attempt、request_evidence（内部） |
| Journal | SQLite `runtime_events` | durable fact 持久化；SSE 重连/刷新以 sequence replay |
| 公共投影 | `backend/src/harness_core/contracts/events.py` `public_event`（L294-370） | model.* 白名单：`model_call_id`/`call_kind`/`attempt`/decision/finish_reason/latency_ms/first_token_latency_ms/usage_source/usage_complete/usage；usage 只保留六个 token 计数（未知键省略而非置 0），剥离 cost/reasoning/provider_usage/request_evidence |
| API/SSE | `backend/src/otakuneko_backend/agent_http_api.py` `_event_stream` | 经 `public_event` 投影后以 `run.event` 推送 |
| Frontend 投影 | `frontend/src/lib/agentRunUsage.ts` | 按 `run_id` 隔离、按 `model_call_id` 幂等合并；durable 实时分支与 refresh replay 共用同一投影 |
| Chat UI | `frontend/src/components/chat/index.tsx` → `ChatInput.tsx` / `RunUsageSummary.tsx` | 统计当前选中 Run；原状态栏为卡片下方长行 + 逐次调用 Popover |
| Inspector | `backend/src/harness_host/run_inspector_contract.py` → `run_inspector.py` → `run-inspector/src` | 同一 Journal 事实的只读安全投影；P4 承接单次调用 Usage 详情 |

结论：**P1–P3 无需新增后端接口或统计服务**；后端已提供归一化 Usage 与缓存语义，缺口集中在前端契约（命中率/未缓存输入/加权聚合/格式化）与展示结构。P4 仅需补齐 Inspector 安全投影字段与详情 UI。

### 2.2 审计发现的缺口（修改前）

1. `agentRunUsage.ts` 无 `cacheHitRate`/`uncachedInputTokens`，也无加权命中率与覆盖范围；无法区分「无缓存统计」与「未命中」。
2. 状态栏为 `输入 X · 输出 Y · 缓存读取 Z · 模型耗时 T` 长行，位于 composer 卡片之外，信息平铺、无主次。
3. Popover 同时展示全量分项 + 首字延迟 + 模型耗时 + 逐次调用列表，滚动冗长；与非 Agent 模式的 UsageIndicator 语义重叠。
4. 逐次调用详情（单次命中率、原始 Provider Usage、TTFT）未在 Inspector 结构化承接。
5. 格式化分散：状态栏需要紧凑格式（`89K tok`），Popover 需要完整格式（`88,800 tok`），此前只有 `formatTokenCount` 一种。

### 2.3 修改边界

- 修改：`frontend/src/lib/agentRunUsage.ts`（契约与聚合）、chat 组件（状态栏/Popover）、`run-inspector`（详情承接）+ Inspector 后端安全投影白名单。
- 不修改：`backend/src/harness_core/**` 的 Usage 契约与事件结构、Provider Adapter、Runtime/Loop/ContextBuilder/审批/工具；不新增 API、轮询或前端独立统计存储。

## 3. P1：统一 Token Usage 契约（已实现）

文件：`frontend/src/lib/agentRunUsage.ts`（纯前端投影层，消费既有公开事件）。

### 3.1 契约变化

| 类型/字段 | 变化 | 语义 |
| --- | --- | --- |
| `PublicModelUsage` | 保持 | input/output/total/cacheRead/cacheWrite/cacheMiss，全部 `number \| null` |
| `ModelCallUsage.cacheHitRate` | 新增 | 单次调用 `cache_read / input`；input 未知、input≤0、read 越界时为 `null` |
| `ModelCallUsage.uncachedInputTokens` | 新增 | 优先 provider 上报的 `cache_miss`；否则 `input - cache_read - cache_write`（write 未知按 0）且非负 |
| `RunUsageSummary.cacheHitRate` | 新增 | 加权：只统计 input 与 cache_read 均已知的调用，`Σ read / Σ input`；无可用调用或分母 0 时 `null` |
| `RunUsageSummary.uncachedInputTokens` | 新增 | 各调用已知未缓存输入之和 |
| `RunUsageSummary.cacheHitCoverage` | 新增 | `{coveredCalls, settledCalls}`，用于标记「部分统计」覆盖范围 |
| `RunUsageCompleteness` | 变更 | `complete \| partial \| unavailable`（原 `unknown` 改为 `unavailable`；无任何结算时不可用） |
| `formatTokenCountCompact` | 新增 | `89K tok`（状态栏） |
| `formatTokenCountFull` | 新增 | `88,800 tok`（Popover） |
| `formatCacheHitRate` | 新增 | 紧凑 `86%` / 完整 `85.7%`；接近 100% 但未达到时绝不显示 100% |
| `formatModelTime` | 新增 | `22.6s` / `800ms` |
| `deriveCacheHitRate` / `deriveUncachedInputTokens` / `aggregateCacheHitRate` | 新增导出 | 便于单测与 Inspector 对齐口径 |

### 3.2 Provider 归一化口径（后端 Adapter 已实现，前端不做 provider 分支）

| Provider 字段 | 归一化字段 | 说明 |
| --- | --- | --- |
| `prompt_tokens` | `input_tokens` | 全部输入（含缓存命中部分），不得再叠加 cache read/write |
| `completion_tokens` | `output_tokens` | — |
| `total_tokens` | `total_tokens` | 缺失时仅 input+output 均实报才推导，并标记 `derived_fields` |
| `prompt_cache_hit_tokens`（DeepSeek 顶层）或 `prompt_tokens_details.cached_tokens`（OpenAI 嵌套） | `cache_read_tokens` | 等义映射，只计一次；嵌套字段优先 |
| `prompt_cache_miss_tokens`（DeepSeek 顶层）或 `prompt_tokens_details.cache_miss_tokens` | `cache_miss_tokens` | 未缓存输入；与 cache read 互斥 |
| `prompt_tokens_details.cache_write_tokens` | `cache_write_tokens` | 仅 Provider 真实上报时存在（DeepSeek/OpenAI 常见为未知） |
| `completion_tokens_details.reasoning_tokens` | 内部 `reasoning_tokens` | 不进入公开 SSE，Inspector 可选展示 |

### 3.3 语义与正确性规则

1. `null` 表示未知或不适用，`0` 表示已确认的零值；聚合用「已知值求和」，全未知时为 `null`。
2. 缓存命中率加权：`Σ cache_read / Σ input`，仅在两者均已知的调用上求和；部分调用缺缓存字段时仍给出已知加权值，并用 `cacheHitCoverage` 标注覆盖范围 → UI 显示「部分统计」。
3. 同一 `model_call_id` 重复事件按序号幂等合并、不重复累加；`run_id` 隔离，其他 Run 事件不进入当前摘要。
4. 重试/失败：旧 Run 消耗不被覆盖；失败调用保留已知真实消耗（含失败事件携带的 usage），完整性降级为 partial。
5. 格式化统一由本模块提供，组件不得各自实现；命中率不做 99.x%→100% 的四舍五入。
6. 前端不根据 `provider` 判断缓存语义；Provider 差异只存在于后端 Adapter。

### 3.4 验证

- `pnpm --dir frontend test src/lib/agentRunUsage.test.ts` → **31 passed**（含加权命中率 75.9%、部分覆盖、0/未知区分、99.6% 不显示 100%、失败保留消耗、格式化）。
- `pnpm --dir frontend typecheck` → EXIT 0。

## 4. P2：输入框底部状态栏（已实现）

文件：`frontend/src/components/chat/RunUsageStatus.tsx` + `RunUsageStatus.module.css` + `RunUsageStatus.test.tsx`；接线 `ChatInput.tsx`（**对话框卡片之后、Composer 根节点内的独立一行，水平居中**）、`chat/index.tsx`（传入当前 Run 的 summary 与 running/terminal 状态，复用现有事件状态，无新增请求/轮询）；移除卡片下方旧长行（`usageSummary` prop 与 `Composer.module.css` 对应类已删除）。

调整记录：初版放在工具栏控件行内；按用户 2026-12-05 反馈（参考图中置于对话框下方），已改为卡片下方独立一行，工具行恢复原布局，窄屏不再因此挤压发送按钮。

结构：
- 模型耗时区：运行中显示「运行中」，结束后显示紧凑耗时（`formatModelTime`，如 `22.6s` / `800ms`）；无任何模型调用时整栏不渲染。
- Token Usage 触发区：`formatTokenCountCompact` 总用量（如 `120 tok`）；有可计算命中率时追加 `· 缓存命中 64%`；已结算但统计不完整时追加 `· 部分统计`；无法计算时只显示总用量。
- 整栏条件：`calls == 0 && pendingStarts == 0` 时 `return null`（新对话不出现一排零值）。
- 样式：12px 次级文字、13px 图标、透明背景、无边框、hover 轻微 `fill-quaternary`、`tabular-nums`、8px/12px 间距；`@container chat-composer (max-width: 480px)` 下隐藏耗时区与「缓存命中 xx%」，保留总用量与详情入口。
- 状态规则与计划一致：运行中实时用量为最近已结算值，pending-only 显示 `—`；无缓存统计不回退为 0%。

修改后截图：`docs/reports/assets/token-usage/after-composer.png`（桌面）、`after-narrow.png`（390 宽）。

## 5. P3：Token Usage Popover（已实现）

文件：`frontend/src/components/chat/RunUsageSummary.tsx` + `RunUsageSummary.module.css`（由 `RunUsageStatus` 受控渲染，antd Popover）。

结构：
- 标题：左侧 Coins 小图标 + 「模型用量」，右侧精确总量（`formatTokenCountFull`，如 `88,800 tok`）。
- 正文行：缓存命中率（完整格式 `85.7%`/`64.0%`）、未缓存输入、缓存读取（确认 0 时显示 `0 tok`）、输出、缓存写入（仅数据已知且非空时显示）、输入（仅当分项不足以解释总量的回退）、统计完整性说明（仅 `partial` 时显示，含未结算/失败/缺用量与命中率覆盖 `coveredCalls/settledCalls`）。
- 已移除：逐次调用列表、首字延迟（TTFT）、模型耗时（保留在状态栏）。
- 交互：桌面 hover 展开、点击固定、点击外部/Escape 关闭（受控 `open = hovered || pinned`）、移动端点击、向上弹出；宽度 320px，无内部滚动。
- 格式规则：接近 100% 时紧凑格式 99%、完整格式 99.6%，绝不显示 100%；未知不渲染为 0。

修改后截图：`docs/reports/assets/token-usage/after-popover.png`。

## 6. P4：Inspector 详情承接（已实现）

职责边界：Chat UI 展示当前 Run 的累计概览（累计 Token、加权命中率、缓存读取/未缓存输入、模型耗时、输出）；Inspector 展示单次 Model Call 的完整统计（单次命中率、原始 Provider Usage、首字延迟、调用耗时、错误）。二者共享同一数据源：Runtime 提交到 Journal 的 `model.started/completed/failed` durable 事件；Inspector 只做只读安全投影，不新建统计系统。

### 6.1 后端安全投影

文件：`backend/src/harness_host/run_inspector_contract.py`、`backend/src/harness_host/run_inspector.py`（未改 `harness_core/**` 与 `harness_adapters/**`）。

| 位置 | 变化 |
| --- | --- |
| `USAGE_KEYS` | 增加 `total_tokens` |
| `MODEL_STARTED` 白名单 | 增加 `call_kind`、`attempt` |
| `MODEL_COMPLETED` 白名单 | 增加 `call_kind`、`attempt`、`provider_usage`；承接 `first_token_latency_ms`/`usage`（含 total）/`decision_kind` |
| `MODEL_FAILED` 白名单 | 增加 `call_kind`、`attempt`、`usage`、`provider_usage`、`usage_source`、`usage_complete`、`context_snapshot_ref` |
| `provider_usage` 投影 | 新增 token-only 白名单（9 个 dotted 键：prompt/completion/total token、prompt_tokens_details 的 cached/cache_write/cache_miss、DeepSeek 顶层 prompt_cache_hit/miss、completion_tokens_details.reasoning）；嵌套映射按白名单路径展平（≤2 层）；只保留非负整数（排除 bool）；自由文本、header、error body、cost 一律丢弃 |
| 校验 | `call_kind` 复用 projector 枚举 `MODEL_CALL_KINDS`；`attempt` 限 1..1000 整数；修复既有 `decision_kind` 丢失隐患（projector 的 `decision` 是字符串，旧代码只在 Mapping 时取值） |

契约文档已更新：`docs/contracts/harness-run-inspector-trace-v1.md`（model facts 固定键清单、provider_usage token-only 白名单、不得伪造 100% 命中）。

### 6.2 run-inspector 前端 Usage 区域

文件：`run-inspector/src/trace/traceModel.ts`、`src/lib/format.ts`、`src/components/EvidencePanel.tsx`、`src/api/contract.ts`、`src/components/detailV2.test.tsx`。

- `OperationTokenUsage` 扩展为 7 个 token 字段，并派生 `cacheHitRate`（`cache_read/input`，仅 input>0 且两者已知）、`uncachedInputTokens`（优先 `cache_miss`，否则 `input-cache_read-cache_write` 且非负）。
- `EvidencePanel` 对 `kind === "model"` 且存在 usage/provider_usage 的操作渲染结构化「Usage」区（Token 总量、缓存命中率、输入、未缓存输入、缓存读取、缓存写入、输出、推理 Token、首字延迟、Raw Provider Usage 键值表），通用 facts 列表排除 `usage`/`provider_usage` 防重复。
- 格式化：未知显示 `—`、确认 0 显示 `0`、命中率最多 1 位小数且 99.96% 截断为 99.9%（绝不显示 100%）。
- 非 model 操作行为不变；未扩大 Graph/Sequence/ContextBuilder 模块。

### 6.3 P4 验证

| 命令 | 结果 |
| --- | --- |
| `pytest tests/harness/integration/test_run_inspector_usage.py -q` | 9 passed，EXIT 0 |
| `pytest test_run_inspector_usage.py test_run_inspector.py -q` | 23 passed，EXIT 0 |
| 全 inspector 相关 13 文件 | 87 passed（56.57s），EXIT 0 |
| `ruff check` 三文件 / `mypy` 两文件 | All checks passed / Success，EXIT 0 |
| run-inspector `vitest run` | 253 tests / 24 files passed，EXIT 0 |
| run-inspector `tsc --noEmit` / `vite build` | EXIT 0 / EXIT 0（dist 已更新，仅既有 chunk>500kB 警告） |
| Playwright inspector e2e | **NOT RUN**（需 live inspector HTTP 服务 + 浏览器，超出本阶段实跑条件） |

## 7. P5：测试与回归验收

### 7.1 数据、并发与显示语义测试矩阵

| 要求 | 结果 | 证据 |
| --- | --- | --- |
| 单次归一化一致 | PASS | `backend/tests/harness/contracts/test_model_cache_usage.py`（8 个 decoder 用例：DeepSeek 顶层/OpenAI 嵌套等义、不双计、total 推导标记） |
| 多次模型调用正确累加 | PASS | `frontend/src/lib/agentRunUsage.test.ts`（merge/sum 用例）；`frontend/e2e/context-usage.fake.spec.ts`（工具前后两次调用累计 108 tok） |
| 缓存命中率加权（非算术平均） | PASS | `agentRunUsage.test.ts`：33400/44000 → `75.9%`，显式断言不是算术平均 73.8% |
| 全部命中 → 100% | PASS | `agentRunUsage.test.ts`、`RunUsageStatus.test.tsx` |
| 命中为 0 → 0%（不误判未知） | PASS | `agentRunUsage.test.ts`（cached=0 保留 0）、`RunUsageStatus.test.tsx` |
| 无缓存数据 → 未知，不伪造命中率 | PASS | `RunUsageStatus.test.tsx`（不显示 0%、只显示 total tok） |
| 部分调用缺 Usage → 部分统计 + 覆盖范围 | PASS | `RunUsageStatus.test.tsx`（「部分统计」+ note）、e2e 审批 pending 场景 |
| input=0 → 不除零，命中率 null | PASS | `agentRunUsage.test.ts`（deriveCacheHitRate 边界） |
| cache write 不重复计入输入 | PASS | 后端契约测试（cache 分量之和 ≤ input）、`agentRunUsage.test.ts`（未缓存推导） |
| 流式快照不重复累计 | PASS | `agentRunUsage.test.ts`（同 model_call_id 重复事件幂等）、`backend/tests/harness/integration/test_batch09_streaming.py`（公开 usage 仅终态帧 7/2/9） |
| 失败调用保留已知真实消耗 | PASS | `test_model_call_telemetry.py::test_failed_model_call_records_safe_fields_and_projects_safely`、`agentRunUsage.test.ts`（failed 保留 usage 且 partial） |
| 取消保留取消前消耗 | PASS | `test_model_call_telemetry.py::test_cancelled_model_call_is_not_journaled_as_success` |
| 子 Agent 作用域不重复统计 | PASS | `test_model_call_telemetry.py`（call_kind/作用域相关用例）+ Chat UI 按 run_id 隔离 |
| Session A/B 并发互不影响 | PASS | `agentRunUsage.test.ts`（跨 run 事件忽略）、e2e 切会话隔离用例 |
| 切换 Session 恢复 | PASS | e2e「switch session」用例 |
| 刷新后重建一致 | PASS | e2e「reload replay」用例（从 sequence 0 重放后摘要一致） |
| SSE 重连/重复投递不重复计数 | PASS | `agentRunUsage.test.ts`（幂等合并）、后端 replay/事件测试 |
| 重试新旧 Attempt 隔离 | PASS | `test_model_call_telemetry.py::test_retry_records_attempt_and_original_model_call_reference`；重试产生新 Run，旧 Run 摘要不被覆盖 |
| 历史 Run 不被新执行覆盖 | PASS | 按 run_id 隔离的聚合 + Run 存储只在选中 Run 更新 |

### 7.2 视觉验收

| 验收项 | 结果 | 说明 |
| --- | --- | --- |
| 紧凑小号文字、常驻透明无边框 | PASS | `after-composer.png`；12px 字号/透明底/hover 中性色 |
| 总用量与缓存命中率清晰可读 | PASS | `120 tok · 缓存命中 64%` |
| Popover 标题 + 右侧完整总量 | PASS | `after-popover.png`：`模型用量` / `120 tok` |
| 无内部滚动、无逐调用列表、无 TTFT/耗时行 | PASS | 5 行聚合指标，320px |
| 未知不显示为 0 | PASS | 单测 + e2e（missing usage 场景全「—」） |
| cache write 未知不渲染占位横线 | PASS | 仅已知且非 0 时显示 |
| 运行中实时更新不抖动 | PASS | e2e 审批 pending 场景（「运行中」+ 结算后原位更新） |
| 窄屏（390）无横向溢出 | PASS | `after-narrow.png`；e2e 390x844 用例 |
| Inspector 保留完整单次统计 | PASS（组件级） | `detailV2.test.tsx` 6 个 Usage 区用例；浏览器级 inspector e2e NOT RUN |
| 浅色主题 | PASS | 截图基线 |
| 深色/自定义主题 | **NOT RUN** | 截图 harness 仅浅色；主题 token 复用现有组件，未做深色截图 |
| 真实 Provider 数据链路 | **NOT RUN（需付费/凭据）** | 全部验收使用 fake-backend 确定性事件；Live/真实 Provider 调用未授权 |

### 7.3 门禁与回归（本阶段最终实跑）

| 检查 | 命令 | 结果 |
| --- | --- | --- |
| 后端 Usage/Inspector/SSE 回归 | `pytest test_run_inspector_usage.py test_run_inspector.py test_model_call_telemetry.py test_http_agent_events.py test_batch09_streaming.py` | **39 passed**，EXIT 0 |
| 前端单测（用法 lib + 状态栏 + 时间线） | `pnpm --dir frontend test RunUsageStatus.test.tsx agentRunUsage.test.ts activityTimeline.test.ts` | **61 passed**（12+31+18），EXIT 0 |
| 前端类型检查 | `pnpm --dir frontend typecheck` | EXIT 0 |
| 浏览器验收（fake-backend） | `playwright test e2e/context-usage.fake.spec.ts --project=fake-backend` | **7 passed (43.0s)**，EXIT 0 |
| run-inspector 单测/类型/构建 | `vitest run` / `tsc --noEmit` / `vite build` | 253 passed / EXIT 0 / EXIT 0 |
| 后端全量 Batch10 门禁 | `uv run --locked python scripts/check.py --batch Batch10` | required files PASS、mypy PASS；pytest **1765 passed / 4 failed / 4 skipped**（4 个失败均为既有 `test_inspector_browser_support_app.py` 的 `owner setup failed with HTTP 502`，本任务开始前即存在）；ruff check 4 个 E501 全在他人未跟踪的 `backend/scripts/ri10_inspector_benchmark.py`；ruff format 18 个文件均为本任务未接管文件/既有文件；**overall FAIL（范围外，本任务新增文件自身 ruff check/format 通过；`run_inspector.py` 的 format 差异位于既有 L523/1823/1923/2077/2379 区域，非本次新增代码）** |

## 8. 截图（修改前 → 修改后）

目录：`docs/reports/assets/token-usage/`。

| 场景 | 修改前 | 修改后 |
| --- | --- | --- |
| 输入框底部状态栏（桌面） | `before-composer.png`：卡片下方长行 `输入 100 · 输出 20 · 缓存读取 64 · 模型耗时 800ms` | `after-composer.png`：对话框下方独立一行 `800ms` + `120 tok · 缓存命中 64%`（水平居中、小号次级文字） |
| 用量 Popover | `before-popover.png`：8 行分项 + 逐次调用列表 + 底部说明 | `after-popover.png`：`模型用量 / 120 tok` + 命中率/未缓存输入/缓存读取/输出 5 行 |
| 窄屏 390 | `before-narrow.png`：长行换行风险 | `after-narrow.png`：仅 `120 tok` + 入口，无溢出 |
| 聊天页全貌 | `before-page.png` | 结构未变（仅 builder 区域），未单独重拍 |

## 9. 架构复核与约束核对

- 数据源唯一：Chat UI 与 Inspector 均消费 Journal 中同一条 `model.*` 事实；Chat 走 `public_event` 白名单投影，Inspector 走 `run_inspector_contract` 白名单投影；不存在第二个统计服务/事件总线/轮询。
- 本轮未修改 `backend/src/harness_core/**`、`backend/src/harness_adapters/**`、Agent Loop/ContextBuilder/压缩/审批/工具/模型选择；公共 SSE 契约未变。
- 未伪造：所有展示来自真实事件字段；未知保持 null 并显示「—」/「部分统计」；命中率按 token 加权；格式化集中在前端 lib，组件不各自实现。
- 前端状态栏/Popover 仅消费既有 `runUsage` 投影结果，无静态 fixture 作为产品逻辑；fake 数据只存在于 e2e 测试。

## 10. 改动文件与职责

| 文件 | 职责 |
| --- | --- |
| `frontend/src/lib/agentRunUsage.ts`（+ 测试） | 统一前端 Usage 契约：派生命中率/未缓存输入、加权聚合、完整性/覆盖、格式化函数、幂等与 run 作用域 |
| `frontend/src/components/chat/RunUsageStatus.tsx` + `.module.css` + 测试 | 底部状态栏（耗时区 + Token 区 + Popover 触发、运行/部分/隐藏规则、窄屏降级） |
| `frontend/src/components/chat/RunUsageSummary.tsx` + `.module.css` | Popover 聚合内容（标题/精确总量/5 行指标/完整性说明） |
| `frontend/src/components/chat/ChatInput.tsx`、`chat/index.tsx`、`Composer.module.css` | 接线状态栏、移除旧长行、传入当前 Run 摘要与运行状态 |
| `frontend/e2e/context-usage.fake.spec.ts`、`usage-screenshots.fake.spec.ts`、`e2e/support/agent_fake_server.py` | 新 UI 的浏览器验收与截图；受控 Usage 释放场景 |
| `backend/src/harness_host/run_inspector_contract.py`、`run_inspector.py` | Inspector 后端安全投影：total/provider_usage/call_kind/attempt/失败安全字段 |
| `backend/tests/harness/integration/test_run_inspector_usage.py` | 投影白名单与集成测试（9 例） |
| `docs/contracts/harness-run-inspector-trace-v1.md` | model facts 字段与 provider_usage token-only 白名单文档 |
| `run-inspector/src/{trace/traceModel.ts,lib/format.ts,components/EvidencePanel.tsx,api/contract.ts,components/detailV2.test.tsx}` | Inspector 单次调用 Usage 结构化区域与测试 |
| `docs/reports/Token-Usage-Optimization.md`、`docs/reports/assets/token-usage/*.png` | 本报告与修改前后截图 |

## 11. 已知问题、未覆盖项与技术债

1. **Inspector 浏览器级 e2e / 深色主题截图 NOT RUN**：需要 live inspector HTTP 服务与浏览器；组件级测试与构建已通过，dist 已更新备用。
2. **真实 Provider 调用未验证（NOT RUN）**：本阶段全部使用 fake-backend 的确定性事件；真实 DeepSeek/OpenAI 的 Usage 形状由既有后端契约测试覆盖（`test_model_cache_usage.py`），但端到端 Live 观测未执行（无授权/凭据）。
3. `RunSummary.usage` 仍恒为 `null`：Inspector 未在 Run 级重新聚合，Run 级展示沿用 operations 回退聚合（Chat UI 不依赖它）；如未来需要后端 Run 级聚合可补，但不属于本次范围。
4. `provider_usage` 同时在 `TraceEvent.data` 与 `TraceOperation.facts` 投影（两用途）；UI 只读 facts，无重复渲染。
5. `MODEL_FAILED` 也放行 `provider_usage`（与 completed 对齐），仍在 token-only 白名单内。
6. `USAGE_KEYS` 保留既有 `cost_usd_micros`（非本次新增；Chat UI/Inspector Usage 区未展示 cost）。
7. 窄屏按规格隐藏耗时区与缓存命中文字（仅保留总用量与入口）；运行中「实时 tok」是最近已结算快照，pending-only 显示「—」。
8. 工作区存在大量他人未提交改动；本次未 reset/clean，也未修改范围外文件的格式/告警（ruff check 4 个 E501、ruff format 18 个文件、4 个既有 pytest 失败均与本任务无关）。
9. 既有 dev 页面右下角「1 Issue」徽标在 before-* 基线中同样存在，非本次引入。
10. `frontend/src/components/chat/ChatInput.test.tsx` 有 1 个既有失败（`composer topSlot` 与 card 相邻断言，源于工作区他人未提交的 ComposerTopSlot 动画 wrapper），与本任务无关；本次改动后 15/16 通过、失败项未增加。
11. 用量摘要位置按用户反馈从工具栏内改为对话框下方独立一行（2026-12-05 调整）；`RunUsageStatus` 保留 hover/click Popover 与窄屏降级，工具行恢复原布局。
