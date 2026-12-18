# ADR-0026：Compaction Operation 生命周期与公开事件

- **日期**：2026-11-23
- **状态**：Accepted（契约与前端消费已实现；Runtime 埋点由 Lead 按本 ADR 的调用点清单补齐，验收结果见 [Context Compression C2 报告](../reports/context-compression-C2.md)）
- **规范**：[Contract §1.6 Run Journal / Checkpoint / Event](../../CONTRACTS.md#16-run-journal--checkpoint--event)、[Contract §7.12 W9 Snapshot 来源、AutoCompact 与原始对话检索](../../CONTRACTS.md#712-w9-snapshot-来源autocompact-与原始对话检索)、[Contract §8.6 Provider 缓存适配、测量与验收](../../CONTRACTS.md#86-provider-缓存适配测量与验收)、[Contract 附录 A.2/A.3/A.4](../../CONTRACTS.md#a2-负载上限)、[架构基线](../../ARCHITECTURE.md)
- **依据**：[Context Compression 架构审计](../reports/context-compression-architecture-audit.md)（C2、§6.2 安全字段、§6.3 展示语义、D2/D3 决策）、[ADR-0014 Runtime/Loop 流式控制](ADR-0014-runtime-loop-streaming-control.md)、[ADR-0019 统一 Runtime Task/Query 与 Context](ADR-0019-unified-runtime-task-query-and-context.md)、[ADR-0022 Run 执行归属与恢复](ADR-0022-run-execution-ownership-and-recovery.md)、[ADR-0023 Budget Wrap-up](ADR-0023-budget-wrap-up-reservation-and-termination.md)

## 背景

Context 压缩目前已经实现两条路径，但对外缺少生命周期事件：

1. **确定性投影压缩（extractive / deterministic）**：`ContextBuilder` 在 Snapshot 组装时就地截断 Turn、Memory、Fragment 与 Tool 输出，结果只体现在 `model.started.payload.compaction_count` 与 `ContextSnapshot.truncation_actions`，事件层没有「做过压缩」的语义。
2. **LLM 摘要（summary）**：Runtime 在 `SummarizeContext` intent 上调度一次无工具模型调用，由 Journal 事实 `ContextSummaryRequested/Started/Completed/FailedCommitted` 驱动；成功后摘要只在**下一次 Run** 生效。

前端 `ActivityTimeline` 只能把摘要调用显示成普通 `model.started/model.completed` 行，用户看不到压缩开始/完成/失败，刷新页面后也没有可恢复的压缩状态；审计 C2 指出现有 25 个 EventType 中没有 `context.compaction.*`。

约束：Journal 已提供 durable 事件排序、`event_id` 去重与 checkpoint 一致性，SSE 已能重放 durable 事件；前端 reducer 对未知事件类型返回 `null` 不崩溃。C2 只做「生命周期事件 + 安全载荷 + 前端展示」，不新增通知通道、事件总线或数据库表。

## 决策

1. **Operation 是事件级的稳定标识，不是新的 Journal 实体。** 一次压缩操作由 `operation_id` 标识，其身份定义为 `cmp:{run_id}:{strategy}:{trigger_ref}`：
   - `strategy`：`extractive-v1`（确定性投影压缩，每次模型调用前由 Builder 触发）或 `llm-summary-v1`（Runtime 摘要调用）。
   - `trigger_ref`：该次操作已提交过的稳定触发事实。确定性压缩用本次 `model_call_id`；LLM 摘要用摘要事实的 `fact_id`（`_accept_summary_request` 实际提交的 `ContextSummaryRequestedCommitted.fact_id`）。
   - `ordinal` 仅用于同 Run 内展示排序，不参与身份；重放或重复投影同一触发不再产生新 operation。
   - 因此 `operation_id` 在 Run 内稳定、可重算、可在事件重放后与新事件比对；不需要持久化映射表。
2. **四类 durable 事件，构成唯一状态机。** 新增 `EventType`：
   - `context.compaction.started`（phase=`preparing`）
   - `context.compaction.progress`（phase=`summarizing`）
   - `context.compaction.completed`
   - `context.compaction.failed`
   
   允许的转移：`started → completed`、`started → failed`、`started → progress → completed`、`started → progress → failed`；同一 operation 允许重复 `progress`。禁止 `completed/failed` 之后出现非终态、禁止无 `started` 的终态、禁止同一 Run 同时存在两个非终态 operation。终态不可逆；重复终态事件视为重复投递（`event_id` 相同由 Journal/消费者去重，内容不同则属于缺陷）。
3. **全部为 durable 事件，进入事件日志但只表示投影状态。** `progress` 不设为 ephemeral：LLM 摘要的 `started` 事实先于模型调用提交，`progress` 与 `ContextSummaryStartedCommitted` 同一 commit 提交，页面刷新后重放即可恢复「正在生成摘要」。事件不等于压缩结果事实：摘要是否持久化仍由应用层 `save_summary` 与 Journal 事实负责，事件只是安全投影。
4. **安全载荷白名单，禁止把内容放进事件。** 允许字段固定为 `operation_id`、`strategy`、`phase`、`ordinal`、`summary_version`、`estimated_tokens_before`、`estimated_tokens_after`、`entry_count`、`duration_ms`、`error_code`、`model_call_id`。分别禁止：摘要正文、Prompt、transcript 原文、`entry_refs` 明文（只允许 `entry_count`）、完整 `SourceRef`、Tool 原文、provider reasoning、usage 明细、凭据与任何 secret。数值字段只在后端已有事实时填写（Token 估算来自 `ContextSnapshot.estimated_input_tokens`/`ContextBuilder` 的 token estimator，时延来自实测或模型响应 `latency_ms`），缺失即省略，禁止用 0 或伪造百分比冒充未知。
5. **复用现有 Journal/SSE/前端管线。** 事件照常经 `EventProjector`（durable）+ `JournalCommit`（严格递增 sequence）+ SSE `run.event` 投递；前端仍由 `activityTimeline` 的 durable reducer 消费。不新增表、通道、命令或轮询。
6. **前端展示语义。** 压缩活动归为 `kind="compaction"`、`family="compaction"`，行标识 `activity-compaction-{operation_id}`，可稳定跨重连合并：
   - `started/progress`（LLM）→「正在生成上下文摘要」，running；
   - `started/progress`（extractive）→ 不单独成行，只保留 durable 的 `completed/failed` 结果行（确定性压缩与模型调用同一提交周期完成，成行只会闪烁）；
   - `completed` →「上下文压缩完成」，有 token 事实时追加 `· 128K → 47K`；
   - `failed` →「上下文压缩失败」，错误码进入详情行；
   - 终态行展示耗时、压缩前后估算、条目数；未知策略/phase 按 generic 展示，不崩溃。
7. **状态恢复与阻塞语义。** SSE 断线重连或页面刷新重放 durable 事件后，非终态压缩行恢复为 running；Run 进入终态（completed/failed/cancelled/timeout/interrupted）时 `settleActivities` 将残留 running 行收尾，不会永久 Loading。`started` 后没有终态（进程崩溃、Journal 中断）时由 Run 恢复流程的 `run.recovering/run.interrupted` 投影收尾，压缩事件本身不引入新终态。
8. **本轮非目标（C4 处理）**：extractive compaction 的 operation 持久化与跨 Run 精确聚合、摘要正文的版本化迁移、压缩事件的独立查询 API、取消/重试压缩命令、真正的百分比进度条、Journal 表结构变更。engine 埋点由 Lead 独占实施，C2 只交付契约、Projector API、调用点清单与前端消费。

## 契约增量（供 CONTRACTS.md 合并）

- `contracts/compaction.py`：`CompactionStrategy`（`extractive-v1` / `llm-summary-v1`）、`CompactionPhase`（`preparing` / `summarizing`）、`CompactionOperation`（`operation_id/run_id/strategy/ordinal/trigger_ref/summary_version?`）、`compaction_operation_id()`、`validate_compaction_payload()` 与四个 payload builder；载荷字段白名单即第 4 条。
- `contracts/events.py`：`EventType` 增加 4 个 `context.compaction.*` 值（durable）；`EventEnvelope` 结构不变。
- `events/projector.py`：新增 `context_compaction_started/progress/completed/failed`，payload_type 分别为 `ContextCompactionStarted/Progress/Completed/Failed`。
- 前端 `frontend/src/lib/activityTimeline.ts`：`ActivityKind`/`ActivityFamily` 增加 `"compaction"`，`ChatActivity` 增加可选 `tokensBefore/tokensAfter/entryCount`。

## 验收

- 契约：四个 payload builder 只产生白名单字段；`validate_compaction_payload` 拒绝缺字段、非法 phase/strategy、负数值与任何额外字段；`EventEnvelope` 拒绝含敏感键的载荷；隐私 canary（摘要正文、prompt、entry_refs 明文）不出现在事件 `to_dict()` 与 SSE 序列化文本中。
- Journal：四个事件可提交为 durable；sequence 严格递增；重复 `event_id` 在同一 commit 被拒绝；同一 operation 的重复 durable 事件在消费者侧按 `event_id` 去重、重放结果幂等。
- 投影：Projector 四个方法产生正确的 event_type/payload_type/payload/sequence；extractive 与 llm 两种 strategy 载荷可区分。
- 前端：`activityTimeline` 单测覆盖四种事件映射、合并、settle、token 格式化、未知事件返回 `null`；组件测试覆盖 running/completed/failed 行的中文标签与详情；重放同一事件流两次不产生重复行、不把终态行翻回 running；既有 `model.*`/`tool.*` 活动快照无回归。
- 前端页面：真实浏览器流式压缩展示本轮标记 NOT RUN（需 engine 埋点联调），提供可执行步骤。

实施与测试命令、真实结果、engine 调用点清单见 [Context Compression C2 报告](../reports/context-compression-C2.md)。
