# Context Compression & Retrieval 架构专项审计

- 审计日期：2026-11-23
- 审计对象：Harness Core / Harness Application / OtakuNeko 生产 Web Chat 入口（工作区 HEAD `6493055`，含未提交工作区内容；**审计以当前工作区实际代码为准**）
- 审计性质：只读专项审计。未修改任何生产/测试/ADR/Contract 文件，未执行数据库迁移，未调用付费模型，未运行会产生副作用的工具；本轮**未运行任何测试**（报告中的测试状态均为“测试代码存在”，不是 PASS）。
- 报告唯一产出：本文件。

状态口径：

| 标记 | 含义 |
|---|---|
| `IMPLEMENTED` | 实际代码存在，且能追到生产或 Core 运行时调用链 |
| `PARTIAL` | 链路存在但不完整、未闭环、或仅在 Fake/测试中可达 |
| `CONTRACT_ONLY` | 契约已接受，但无可达实现（或实现默认 fail-closed） |
| `PROPOSED` | 仅有目标描述/ADR 目标设计，无实现 |
| `MISSING` | 未发现实现或明确设计 |
| `UNKNOWN` | 证据不足（报告中显式标注 `NOT VERIFIED`） |

---

## 1. Executive Summary

**成熟度**：确定性压缩、摘要、索引、片段检索已实现；压缩生命周期、精确回读、生产超限恢复不完整（C1 前半段 + C4 原型）。

**三个缺口**：① ToolResult 仅存投影后 JSON，无回读/expand，超限原文即丢；② 无 CompactionOperation、阈值、重试、原子提交与压缩事件，摘要本 Run 不生效且失败后继续；③ model_context_limit 硬编码（1,048,576/4096），context_length_exceeded 无生产来源，W8 不可达。

**可复用**：ContextBuilder、摘要 facts/DTO、SessionContextProjection、Transcript 全文、conversation.search、EventProjector+SSE、Journal.load_result、RunBudget、Checkpoint。

**Core 职责无需改**；最小增量 = 预算评估阶段 + 回读 Port + Runtime 摘要调用 + 审计 fact + 事件扩展。

---

## 2. Current Architecture

### 2.1 上下文构建链（实线 = 已实现，虚线 = 缺失）

```mermaid
flowchart TD
    A[SessionService._project_history<br/>service.py:2045-2069] --> B[SessionContextProjection.project<br/>context_projection.py:76-151]
    B --> C[SessionProjection<br/>messages + summary_request + continuations]
    C --> D[RuntimeCommandService.create/resume]
    D --> E[AgentRuntime._accept_summary_request<br/>engine.py:4033-4051]
    E --> F[LoopStrategy: SummarizeContext<br/>strategy.py:34-47]
    F --> G[AgentRuntime._summarize_context<br/>engine.py:4075-4341<br/>无工具/stream=False 单次 LLM]
    G --> H{成功?}
    H -- 是 --> I[ContextSummaryCompletedCommitted<br/>facts.py:207-243 + RunOutcome.context_summary]
    I --> J[应用层 save_summary<br/>service.py:1938-1945/1989-1996<br/>SQLite 幂等]
    H -- 否 --> K[ContextSummaryFailed<br/>Run 继续 Loop]
    J --> L[下一次 Run 投影: summary + recent8 + index]
    L --> M[ContextBuilder.build<br/>context/builder.py:158-472]
    M --> N[ContextSnapshot（内存）]
    N --> O[ModelGateway.infer]
    M -.-> P[缺失: EvaluateContextBudget 独立阶段]
    P -.-> G
    M -.-> Q[缺失: 压缩触发阈值/token 压力信号]
    N -.-> R[缺失: Snapshot 体/build_metadata 持久化]
```

要点：
- 摘要请求的提出者是**应用层投影**（backlog 非空），不是 Loop 或 Context Engine；没有 token/比例阈值（`context_projection.py:30-34,74-151`）。
- 摘要调用是 Runtime 显式调度的无工具模型调用（`engine.py:4075-4341`），计入 RunBudget 与 Step，不递归。
- 确定性压缩只发生在 `ContextBuilder.build()` 内部，且**只改变请求投影**；原始 Transcript/Journal 不变。
- 每 Run 摘要后主模型请求仍包含全部旧历史（`engine.py:4321-4340` 只替换旧 SESSION_SUMMARY 消息）；真正“变短”要等下一次 Run 的应用层投影。

### 2.2 原始信息持久化链

```mermaid
flowchart LR
    U[User Input] --> T1[transcript_entries<br/>sqlite_transcript.py:84-95]
    M[ModelDecision/提案] --> F1[loop_facts.ModelCompletedCommitted<br/>facts.py:157-167; sqlite.py:766-804]
    F1 --> R1[run_results.final_answer_json<br/>sqlite.py:625-634]
    TR[ToolResult 投影后] --> IR[invocation_results.result_json<br/>sqlite.py:612-624]
    OBS[Observation 投影] --> EV[runtime_events event_json<br/>projector.py:205-416]
    T1 --> S1[transcript_summaries<br/>sqlite_transcript.py:99-110]
    T1 --> IDX[transcript_indexes/terms<br/>sqlite_transcript.py:112-127]
    PC[ProviderContinuation] --> PCT[provider_continuations<br/>schema.py:170-182, 每 Run 仅最新一条]
    SS[ContextSnapshot] -.-> MS[MODEL_STARTED 仅 ref/hash/compaction_count/source digests<br/>projector.py:205-246]
    RAW[工具原始 payload] -.-> X[未持久化：Adapter/Executor 超限或失败即丢]
```

### 2.3 Context Recovery（W8）链：实现存在但生产不可达

```mermaid
sequenceDiagram
    participant L as Loop
    participant E as AgentRuntime
    participant A as Model Adapter
    participant J as Journal
    L->>E: CallModel
    E->>A: stream infer
    A-->>E: ModelStreamFailed(code)
    Note over A: chat_completions.py:988-1051<br/>不会产生 context_length_exceeded
    E->>E: 5358-5364 守卫: 若已产生输出/提案→降级 provider_error
    E->>J: ModelStreamFailedCommitted + model.failed
    E->>E: loop/state.py:512-535<br/>count=1, pending=eligible
    L->>E: RecoverContext
    E->>E: 4624-4638 输入额度减半<br/>limit=reserved+(limit-reserved)//2
    E->>E: 新 model_call_id, build new Snapshot
    E-->>L: 下一次 CallModel
    Note over E,J: 无 recovery 专用 Journal fact<br/>recovery 意图不持久化<br/>仅 LoopState 经 Checkpoint 2.5 序列化
```

### 2.4 SSE / Frontend 状态链

```mermaid
flowchart LR
    RT[Runtime facts/events] --> J[(runtime_events)]
    J --> P[EventProjector<br/>model.* / tool.* / run.*]
    P --> S[agent_http_api._event_stream<br/>300-353 轮询 list_events/list_progress]
    S --> SSE[SSE: event: run.event<br/>durable id=sequence]
    SSE --> C[frontend client.watchRun<br/>client.ts:470-559]
    C --> R[activityTimeline reducer<br/>activityTimeline.ts]
    R --> UI[ActivityTimeline/ActivityItem<br/>执行轨迹]
    R -.-> MISS[缺失: context.compaction.* 事件<br/>压缩阶段只能显示为普通模型调用]
```

---

## 3. Capability Matrix

| Capability | Current Status | Code Evidence | Contract Evidence | Gap | Recommendation |
|---|---|---|---|---|---|
| 原始用户/助手消息全文持久化 | `IMPLEMENTED`（应用层） | `harness_application/sessions/sqlite_transcript.py:32,84-95`；`service.py:481-490,1828-1850` | CONTRACTS §7.5（原文归应用层） | content 无 DB 上限；HTTP 256KB；模型无全文读取 | 保持；补 `session.expand` 受控读取 |
| Assistant 回复写入与摘要保存耦合 | `PARTIAL` | `service.py:1938-1953`（save_summary 无 try/except） | — | 摘要保存异常会导致本轮 assistant 回复不落 Transcript | 先写 assistant 回复，再 best-effort 保存摘要并标记待重试 |
| 模型 Decision/工具提案落盘 | `IMPLEMENTED` | `loop/facts.py:157-167,313-320`；`state/sqlite.py:766-804` | §7.2 已接纳事实 | 无模型侧读取接口（不需要） | 保持 |
| ToolResult 成功结果落盘 | `PARTIAL` | `state/sqlite.py:612-624`；`contracts/tools.py:516-540` | 附录 A.2/A.4 | 仅投影后 JSON；原始 provider/MCP 报文不保存 | 引入 Artifact/原文保留策略（C1） |
| ToolResult 精确回读 | `MISSING`（对外） | `ports/journal.py:57-59`；调用点全部在 `runtime/engine.py:1116…6411`、`runtime/recovery.py:94-95,202-203` | 无对外契约 | 无 `tool_result.read` 工具/端点/分页 | C1：新增只读 Port + 受控工具 |
| ToolResult 失败/超限保留 | `MISSING` | `tools/executor.py:262-291`；`harness_adapters/mcp/provider.py:308-309`；`harness_adapters/business/remote_executor.py:229-239` | — | 原文在 Adapter/Executor 处丢弃 | C1：先保留原文（有界）+ 错误码 |
| Observation 投影（脱敏） | `IMPLEMENTED` | `events/observations.py:21-35`；`contracts/events.py:42-65` | 附录 A.4 observation-projection-v2 | 只脱敏、不按大小裁剪；投影前原文未存 | 维持；与 C1 解耦 |
| ContextSnapshot 构建/预算/extractive 压缩 | `IMPLEMENTED` | `context/builder.py:158-472` | 附录 A.8、§2.1 | 预算评估内嵌，无独立阶段/压力信号 | C3：拆 EvaluateContextBudget |
| ContextSnapshot 体与压缩决策持久化 | `PARTIAL`（元数据）/`MISSING`（决策） | `events/projector.py:205-246`；`engine.py:4924-4937` | §7.12 来源清单 | `included_refs/excluded_refs/truncation_actions/build_metadata` 不落盘 | C2：压缩决策审计记录 |
| Session 自动摘要（LLM） | `IMPLEMENTED`（跨 Run 生效） | `engine.py:4075-4341`；`service.py:1938-1945`；`sqlite_transcript.py:804-855` | §7.12 | 触发无阈值；本 Run 内不生效；失败不停止 | C3/C4 |
| Session 派生索引 | `IMPLEMENTED`（自有倒排，非 FTS/BM25） | `context_projection.py:288-296`；`sqlite_transcript.py:886-929` | §7.12 词项索引 | 无相关性排序；CJK 2-gram 仅近似 | 可复用；按需评估 FTS |
| 模型侧 Session 搜索 | `IMPLEMENTED`（仅当前会话、片段） | `harness_adapters/conversation_search.py:38-144`；`browser_agent.py:298-324,435-443` | §7.12 | snippet ≤600；无 expand；不能取回精确原文 | C1：`session.expand` |
| 跨 Session 检索/展开 | `CONTRACT_ONLY`/fail-closed | `otakuneko_backend/mcp/personal_memory.py:30-86`；`composition.py:120-167`；`harness_adapters/memory/personal_client.py:127-135` 无构造点 | Personal 契约 | 默认 `personal_dependencies=None`，不接线 | 本轮不动；保持 fail-closed |
| AutoCompact（主动阈值压缩） | `MISSING`（机制原型见摘要调度） | `context_projection.py:115-151`（仅 backlog） | ARCHITECTURE §AutoCompact 目标 | 无 token 阈值/水位、无 CompactionOperation | C3/C4 |
| CompactionOperation 生命周期 | `MISSING` | 全仓 `CompactionOperation` 0 命中 | 无 | 无稳定 op ID/重试/取消/对账/原子提交 | C2/C4 最小新增 |
| W8 上下文超限恢复 | `PARTIAL`/生产 `CONTRACT_ONLY` | `engine.py:5351-5375,6361-6439`；`loop/state.py:512-535`；`chat_completions.py:988-1051`（无该码） | §7.11、ARCHITECTURE 227-256 | 生产 Adapter 不产生码；非流式路径不恢复；契约/实现错位 | C3：修生产触发与结算 |
| Provider 窗口能力接线 | `PARTIAL` | `contracts/models.py:297-305,342`；`harness_host/model_injection.py:48,101,215,256` | §7.12 | `model_context_limit` 硬编码，能力未消费 | C3 |
| 摘要独立模型/Provider | `MISSING` | `engine.py:457-486,4211`；`contracts/models.py:381-455` | — | 只能同 gateway 同模型 | 推迟（C5 可选） |
| Provider Continuation | `IMPLEMENTED`（含降级） | `schema.py:170-182`；`sqlite.py:654-684`；`engine.py:4408-4475` | §7.13 | 压缩后无重建/映射 | C5 |
| Prompt Cache 稳定前缀 | `PARTIAL` | `tools/registry.py:33-38`；`engine.py:4658-4679`；`chat_completions.py:492-494`；`features.py:38` | §8.6 | `prompt_cache_key` 永不发送；cache 仅观测 | C5 |
| provider-specific Context Management | `MISSING` | 全仓无 cache_control/内容块分支 | 明确不作为通用 Core | 不实现；仅可选 Adapter | 推迟 |
| 压缩阶段公开事件 | `MISSING` | `contracts/events.py:110-135`（25 类，无压缩） | — | 前端无法区分压缩失败/普通模型失败 | C2 |
| SSE durable 事件/断线重连 | `IMPLEMENTED` | `agent_http_api.py:300-353,639-677`；`client.ts:470-559` | 附录 A.4 | 无压缩状态可恢复 | C2 |
| 压缩操作成本/缓存统计 | `PARTIAL` | `engine.py:4279-4313`；`observability/metrics.py:25-26,100-104` | §8.6 | 摘要成本可观测，但无操作级成本/cache 命中率 | C2/C5 |
| 前端压缩执行轨迹 | `MISSING`（仅普通模型行） | `frontend/src/lib/activityTimeline.ts:86-90,195-235` | — | 无阶段/token 前后/耗时 | C2 |
| 测试覆盖（压缩专项） | `PARTIAL` | 见 §10.3 | — | 中文估算、崩溃在 started、压缩后 ToolResult 回读、SSE 压缩状态等无测试 | C1–C5 各阶段补测 |

---

## 4. Data Ownership & Retrieval Matrix

| Source | Owner | Storage | Raw Preserved? | Stable Ref? | Retrievable? | Retention / ACL | Risk |
|---|---|---|---|---|---|---|---|
| Session 用户/助手原文 | Application（SessionService） | `transcript_entries.content`（SQLite，全文） | 是 | `entry_id={run_id}:{user|assistant}`、`source_version`、`content_digest` | UI：HTTP `GET /transcript`；模型：仅 search 片段（≤600） | 会话删除级联删；owner ACL；HTTP 256KB/条 | 模型无法精确定位第 N 轮原文 |
| Model Decision / 工具提案 | Core Runtime | `loop_facts.fact_json`、`run_results.final_answer_json` | 是（决策全文/arguments） | `model_call_id`、`fact_id` | 仅 Core 内部（Journal Port） | Journal 随 Run 保留；无 HTTP 出口 | 无；不需要模型回读 |
| ToolInvocation Intent | Core Runtime | `invocation_intents.intent_json` | 是（arguments ≤64KB） | `invocation_id` | 仅 Core 内部 | 随 Run | 同上 |
| ToolResult（成功） | Core Runtime | `invocation_results.result_json` | **投影后全文**（去敏感键，≤256KB）；原始 MCP/provider 报文不保留 | `invocation_id` | 仅 Core `load_result`；**无模型/HTTP 回读** | 随 Run；无 artifact/归档 | **压缩/跨 Run/压缩后不可精确回读；超限即丢** |
| ToolResult（失败/超限/未知） | Core Runtime | 无 output（契约禁止非成功携带 output） | **否**（原文丢失） | `invocation_id`+错误码 | 否 | 随 Run 仅错误码 | 写副作用回执/不可重复查询无法复核 |
| Observation 投影 | Core Runtime | `runtime_events.event_json`（tool.*） | 投影内容（脱敏、完整字段） | `invocation_id` | SSE/Journal 事件可读（模型下一 Snapshot 注入） | 事件 32KB；随 Run | 只能看投影，不能回原文 |
| ContextSnapshot（请求投影） | Core Context Engine | **不落盘**（仅 MODEL_STARTED 元数据事件） | 否 | `snapshot_id`、`snapshot_hash` | 否 | — | **压缩决策（included/excluded/truncation）不可审计** |
| Session Summary | Application 存储，Runtime 生成 | `transcript_summaries`（LLM 文本+版本+覆盖 refs） | LLM 派生文本 | `(session_id, version)` + `source_version` | 应用层投影注入；UI 无直接展示 | 版本单调；删除会话级联删 | 摘要失败→老历史不可见；旧摘要不可撤回 |
| Session Index | Application | `transcript_indexes`/`transcript_index_terms` | 词项（非原文） | `(session_id, version)`+`source_version` | `session.conversation.search` | 可由 Transcript 重建 | 词项检索近似 |
| Provider Continuation | Core Runtime | `provider_continuations.payload_json` | 是（≤128KB，每 Run 最新一条） | `ref`+`payload_digest` | 仅 Core（重放）；不进事件/摘要 | 随 Run 级联删；同 provider/protocol 才用 | 压缩后旧条目 continuation 失效无映射 |
| Transcript 删除传播 | Application | `transcript_outbox(source.invalidated)` + `session_deletions` | — | `(entry_id, source_version)` | Personal 消费者；快照/搜索过滤 | Journal 不清理（见风险） | 会话删除后 Journal 残留 assistant 全文与工具输出 |

**关键结论**：数据所有权基本正确（Transcript 归应用层、Run Facts/ToolResult 归 Journal、长期记忆归 Personal），但**“存了”不等于“能取回”**：成功工具结果仅有 Journal 内部回读；压缩后精确回读、跨 Run 回读、失败原文回读均无闭环。

---

## 5. Compression Lifecycle Gaps

### 5.1 现有 Runtime / Loop / Journal 可复用的能力

| 能力 | 位置 | 复用方式 |
|---|---|---|
| 摘要请求 DTO/候选 | `contracts/context.py` `ContextSummaryRequest/Candidate` | 扩展字段即可承载结构化摘要与来源引用 |
| 摘要生命周期事实 | `loop/facts.py:181-243`（Requested/Started/Completed/Failed）+ 状态机 `loop/state.py:158-163,228-238` | 作为 CompactionOperation 的权威事实来源 |
| 模型调用 + 预算结算 | `engine.py:4148-4300`（start_model/finish_model、Step、model.started/completed） | 压缩/摘要复用同一条“无工具模型调用”路径 |
| 预算门禁 | `runtime/budget.py`、`RunBudget`（`execution.py:563-590`）、`RunBudgetTracker` | 压缩操作计入 Run 预算，不另立账本 |
| 原子提交 | `engine.py:5583-5656`（fact accept + advance + Journal commit 同事务） | 压缩意图/结果作为 loop fact 原子提交 |
| Checkpoint 控制状态 | `state/checkpoint.py:39-61`（serialized_control_state） | 保留发生次数/待执行标记/版本 |
| Snapshot 来源与 hash | `context/builder.py:429-472`；`contracts/context.py` `ContextSourceManifest` | 压缩后新 Snapshot 的版本绑定 |
| 应用层幂等摘要落盘 | `sqlite_transcript.py:804-855` | 摘要文本提交幂等 |
| 回读底层 | `ports/journal.py:57-59` `load_result/load_invocation` | `tool_result.read` 的唯一现有底座 |
| 事件管线 | `event projector` + durable SSE + 前端 reducer | 压缩阶段事件复用同一条通知通道 |

### 5.2 缺失的最小契约

1. **`EvaluateContextBudget` 独立阶段**：`ContextBuildRequest -> ContextBudgetAssessment{required_tokens, available_tokens, pressure, mandatory_refs_unfittable}`，与 `BuildContextSnapshot` 分离；当前 `ContextBudgetExceeded` 是终态失败（`context/builder.py:285-326`），无法驱动“先压缩再调用”。
2. **`CompactionOperation` 标识与阶段**：稳定 `operation_id`（建议 `run_id + source_version + policy_version` 派生，禁止随机 ID）、`strategy`、`phase`、`estimated_tokens_before/after`、`source_refs`、`covered_refs`、`error_code`、`deadline`；复用 loop fact 存四态，不新开表即可满足最小实现；若需跨 Run 审计再评估独立表。
3. **紧凑回读契约**：`ToolResultReadRequest{run_id, invocation_id, offset, limit}` → 有界片段 + `output_digest` + `truncated`；`SessionExpandRequest{entry_ref, max_chars}` → 原始 entry 文本片段 + `source_version`；均须经可信 ExecutionContext 授权并记录读取事件（不泄露到前端）。
4. **压缩边界对 Provider Continuation 的处置规则**：压缩覆盖范围与 continuation 的 `model_call_id` 对齐；被覆盖段落的 continuation 必须丢弃并产生 `continuation_degraded` 类 warning（禁止跨 Snapshot 边界复用）。
5. **摘要提交原子性/补偿**：Journal fact 与摘要文本落盘的顺序规则、失败补偿、`context_summary_persistence_missing` 之外的“摘要文本已提交但 Snapshot 尚未重建”状态。
6. **压缩决策审计载荷**：Snapshot `build_metadata` 中的 `selection_policy_version/compaction_policy_version/included_refs/excluded_refs/truncation_actions/source digests` 需要 durable 记录（可扩展 MODEL_STARTED 事件或新增 compaction 事件字段），否则无法复盘“丢了什么”。

### 5.3 生命周期缺口一览

| 阶段 | 现状 | 缺口 | 影响 |
|---|---|---|---|
| 触发 | 应用层 backlog 非空即请求摘要 | 无 token 阈值、无水位、无预算压力信号 | 小会话也调用 LLM；大会话不保证先压缩 |
| 意图持久化 | `ContextSummaryRequestedCommitted`（loop fact） | 无稳定 operation ID；意图不跨 Checkpoint 独立恢复 | 无法对账/重试幂等 |
| 执行 | 单次 `infer`（无工具、stream=False） | 无 per-op 取消/deadline/重试；失败即终态 | 脆弱；失败后 Run 继续未压缩上下文 |
| 结果提交 | Journal Completed fact + 应用层 save_summary 两事务 | 非原子；无补偿 | 崩溃窗口依赖恢复期 fail-closed |
| Snapshot 重建 | 下一次主模型 build 自然包含摘要 | 无显式重建阶段；本 Run 不压缩 | 本 Run 长上下文仍可能超限 |
| 观测 | 仅 `model.*` 事件（decision=context_summary） | 无阶段事件、无 tokens before/after、无耗时 | 前端不可见；无法做压缩成本/质量评估 |
| 回读 | 摘要覆盖的原始 entry 只能 search 片段 | 无 expand/精确回读 | 模型无法从摘要定位第 N 轮原文 |

---

## 6. Frontend Integration Assessment

### 6.1 需要修改的位置（本轮不实现）

| 层 | 文件 | 改动 |
|---|---|---|
| 契约 | `backend/src/harness_core/contracts/events.py:110-135` | 新增 `context.compaction.*`（或 `context.summary.*`）EventType；不扩展 `model.*` payload |
| 投影 | `backend/src/harness_core/events/projector.py` | 新增 `compaction_started/phase_changed/completed/failed` 投影方法（安全字段白名单） |
| Runtime | `backend/src/harness_core/runtime/engine.py:3612-3613,4075-4341` | 在既有 fact + model.* 提交点追加阶段事件；不改存储事务结构 |
| 存储/SSE | `agent_http_api.py`、`services/agent/sse.ts`、`client.ts` | **不需要改**（`EventEnvelope.from_dict` 不校验 EventType；SSE 通用转发） |
| 前端 reducer | `frontend/src/lib/activityTimeline.ts:86-90,195-235,307-309,344` | 新增 compaction 活动类型/阶段文案/状态；未知事件当前返回 null，不会崩溃 |
| 前端组件 | `frontend/src/components/chat/ActivityTimeline.tsx`、`ActivityItem.tsx:107-121` | 在既有可展开“N 项活动”轨迹中增加压缩行，不新增大型卡片 |
| 前端测试 | 新增 `activityTimeline.test.ts`；扩展 `index.test.tsx` | 压缩事件→轨迹映射、失败/恢复展示 |

### 6.2 事件载荷建议（安全字段）

可安全携带（已确认键名黑名单 + 32KB 上限 + `model.completed` 已有 usage 先例）：`operation_id`、`strategy`（如 `extractive-v1`/`llm-summary-v1`）、`phase`、`estimated_tokens_before`、`estimated_tokens_after`、`duration_ms`、`error_code`、`model_call_id`、`summary_version`、`entry_count`、`usage`（input/output/cache，若产品确认可公开成本）。

禁止携带：摘要正文、逐条 `entry_refs` 明文、原始 prompt、Memory/Transcript 原文、Provider 私有 reasoning、Secret。`SENSITIVE_PAYLOAD_KEYS` 只是最后防线，不是脱敏算法，载荷设计必须默认安全。

### 6.3 展示语义（建议）

| 阶段 | 前端状态 |
|---|---|
| deterministic compaction（Builder 内部） | 正在整理上下文（可在 MODEL_STARTED.compaction_count 基础上加阶段事件） |
| LLM summary | 正在生成上下文摘要 |
| completed | 上下文压缩完成（可附带 token 前后） |
| failed | 上下文压缩失败（附 error_code） |
| recovery | 正在恢复执行上下文（复用 `RUN_RECOVERING`） |

---

## 7. ADR / Contract Impact

### 7.1 需要修订的契约

| 契约 | 修订点 |
|---|---|
| CONTRACTS §2.1（Context Protocol） | 增加预算评估结果、压缩操作标识/来源范围、Snapshot 决策审计字段、ToolResult/SessionExpand 只读回读请求 |
| CONTRACTS §7.11（W8） | 明确 Adapter 的唯一生产点与 Runtime 守卫职责；统一 Checkpoint 版本号（当前契约 fixture 2.3/2.4 vs 代码 2.5）；补充非流式路径的 context-length 语义（当前不恢复） |
| CONTRACTS §7.12（W9 AutoCompact） | 增加：触发阈值、本 Run 生效规则、失败 bounded stop、操作 ID/阶段事件、摘要与 continuation 的边界、压缩决策审计记录 |
| CONTRACTS 附录 A.2/A.4 | ToolResult 原文保留策略（artifact/预览+引用）、失败/超限原文的去向；事件载荷新增安全字段 |
| CONTRACTS §8.6（Provider cache） | 压缩后前缀稳定性要求，cache 观测/预算结算口径 |

### 7.2 建议新增 ADR

- **ADR-0025：ToolResult 原文保留与按需回读**（Artifact 存储边界、失败/超限原文、`tool_result.read` 授权模型、不重放副作用写操作）。
- **ADR-0026：Compaction Operation 生命周期与事件**（operation ID、四态、预算结算、取消/重试/崩溃恢复、事件载荷隐私边界、本 Run vs 跨 Run 生效）。

不修改 ADR-0019/0020/0022/0023 现有结论；ADR-0023 预算收尾规则对压缩调用同样适用（摘要调用不得挤占最终答复预留）。

### 7.3 需要新增的测试（按 C 阶段）

C1：ToolResult 成功/失败/超限原文保留与读取；读取授权与跨 Run 隔离；不重放写操作；`session.expand` 片段+来源版本。
C2：压缩四态事件投影；SSE 重连后压缩状态；失败/恢复展示；事件不含正文/secret。
C3：预算评估阶段（可压缩 vs 不可压缩）；extractive 压缩顺序与 required 保留；W8 生产触发（Fake Adapter 产生固定码）；非流式路径语义。
C4：摘要结构化来源/版本；摘要失败 bounded stop；摘要跨 Run 生效；崩溃窗口（started/completed/persistence_missing）。
C5：压缩后 continuation 丢弃/降级；prompt cache 前缀稳定；长会话 token/成本/质量评估。

---

## 8. C1–C5 Implementation Readiness

### C1：完整原文持久化与按需回读

- **已有基础**：Transcript 全文（`sqlite_transcript.py:84-95`）；Journal `invocation_results` + `load_result`（`ports/journal.py:57-59`）；`entry_id`/`invocation_id`/`output_digest` 稳定键；`source.invalidated` 失效过滤。
- **缺失能力**：失败/超限原文保留；Artifact/预览+引用模型；`tool_result.read`（分页/分段）；`session.expand`（精确原文片段）；压缩后回读的授权与审计。
- **依赖**：无（可独立施工）；需先定 Artifact 存储边界（7.1/A.2）。
- **主要风险**：原始 payload 含敏感内容（需持久化白名单/加密/保留期）；Journal 体积增长；跨 Run/跨 Session 越权读取；写副作用结果被误当作可重放数据。
- **建议模块**：`harness_core/ports/journal.py`（只读扩展）、`harness_core/contracts/tools.py`（原文/片段 DTO）、`harness_core/tools/`（新只读 capability）、`harness_adapters/state/sqlite.py`（artifact 表/迁移）、`harness_adapters/conversation_search.py` + `harness_application/sessions/context_projection.py`（expand）、`agent_http_api.py`（可选只读端点）。
- **是否先改 Contract**：是（§2.1、附录 A.2/A.4）。
- **难度**：中高（数据模型+安全+迁移）。

### C2：Compaction 生命周期事件与前端展示

- **已有基础**：摘要四项 loop fact；`model.started/completed/failed`；durable SSE + 前端 activityTimeline；`EventEnvelope.from_dict` 对未知 EventType 向后兼容。
- **缺失能力**：`context.compaction.*` 事件与投影；operation ID/phase/tokens/duration/error_code 安全载荷；前端 reducer 映射；SSE 重连后压缩状态。
- **依赖**：可与 C1 并行；阶段事件依赖 C3/C4 的 operation 状态。
- **主要风险**：事件泄露摘要正文/entry refs；事件风暴（每 token 阶段）；与 RunMetrics 聚合口径冲突。
- **建议模块**：`contracts/events.py`、`events/projector.py`、`engine.py`（提交点）、`frontend/src/lib/activityTimeline.ts`、`components/chat/{ActivityTimeline,ActivityItem}.tsx`。
- **是否先改 Contract**：是（事件类型/载荷安全字段）。
- **难度**：低（事件+UI，不改存储）。

### C3：确定性压缩与预算优化

- **已有基础**：`ContextBuilder` 预算/extractive-v1/来源 manifest/hash；`ContextBudgetExceeded`；Loop 预算/Step 门禁；RunBudget。
- **缺失能力**：`EvaluateContextBudget` 独立阶段与压力信号；压缩触发阈值；先裁可选历史再失败的顺序优化；Provider 窗口能力接线（`model_context_limit` 来源）；W8 生产触发与结算修正。
- **依赖**：C1（回读保障）+ 契约 §2.1/§7.11。
- **主要风险**：required 内容/关键约束被裁；压缩后协议配对破坏；预算估算误差；本 Run 内行为变化影响既有测试/恢复。
- **建议模块**：`context/builder.py`、`context/budget.py`、`contracts/context.py`、`runtime/engine.py:4587-4890,4624-4638`、`harness_adapters/model/chat_completions.py:988-1051`、`harness_host/composition.py:296-303`、`otakuneko_backend/browser_agent.py:420-428`。
- **是否先改 Contract**：是（预算评估结果/触发语义/W8 生产点）。
- **难度**：中高（Runtime 关键路径，高风险）。

### C4：LLM Summary 与结构化来源引用

- **已有基础**：`ContextSummaryRequest/Candidate`、四项 loop fact、`_summarize_context` 单次调用、幂等 `save_summary`、`context_summary_persistence_missing` 恢复校验。
- **缺失能力**：结构化摘要（任务目标/已完成步骤/当前状态/下一步/外部资源引用/错误与修复）；来源范围与策略版本；失败 bounded stop；本 Run 生效；补偿提交。
- **依赖**：C1（引用回读）、C2（事件）、C3（触发）。
- **主要风险**：摘要不可信/漂移；崩溃窗口；成本；prompt 注入（摘要内容不得当指令）；continuation 失效。
- **建议模块**：`contracts/context.py`、`engine.py:4075-4341`、`loop/{facts,state,strategy}.py`、`context_projection.py`、`sqlite_transcript.py`。
- **是否先改 Contract**：是（摘要字段/失败语义/生效范围）。
- **难度**：高（模型质量+恢复一致性）。

### C5：压缩恢复、缓存优化与长程评估

- **已有基础**：Snapshot 来源版本/manifest；Checkpoint 2.5 控制状态；continuation 私有表与降级；usage/cache 字段解析；metrics 聚合。
- **缺失能力**：压缩后 Snapshot 显式重建；压缩边界 continuation 丢弃/重建；prompt cache 前缀稳定性与 cache 命中观测；长会话评测基线；操作级成本/质量指标。
- **依赖**：C1–C4 全部。
- **主要风险**：缓存命中下降；恢复语义回归；跨 Provider 差异；评测成本。
- **建议模块**：`runtime/engine.py`（重建阶段）、`state/checkpoint.py`、`harness_adapters/model/*`、`observability/metrics.py`、`frontend`（可选 token 前后展示）。
- **是否先改 Contract**：是（§8.6、恢复语义补充）。
- **难度**：高（长程一致性+评测）。

**建议实施顺序**：C1 → C2（可并行启动）→ C3 → C4 → C5。理由：没有可回读的原文与可审计的决策，任何压缩都会扩大信息损失；C2 是低风险的可观测前置；C3 决定“何时压”，C4 决定“压成什么”，C5 决定“压完是否稳定”。

---

## 9. Open Decisions

### D1. ToolResult 原文保留策略

- 选项 A：仅保留“投影后全文 + 独立 Artifact 表存原文（仅超限/失败时）”，`tool_result.read` 读 Artifact。
- 选项 B：全部原文存 Artifact，Journal 只存预览+引用。
- 选项 C：维持现状（Journal 投影），不保留失败/超限原文。
- 影响：A 兼顾体积与可回读，需新的存储/保留期/删除传播；B 最完整但 Journal/Artifact 双写一致性成本高；C 违反“不重放写操作”前提下的可审计性。
- **推荐 A**：原文只在“投影会丢失信息”的场景保留（失败、超限、被截断、写副作用回执），成功且未截断结果继续用 Journal；实现最小、风险可控。

### D2. 压缩触发策略

- 选项 A：ContextEngine 内阈值（token 水位）驱动。
- 选项 B：Runtime 显式 `CompactionOperation` 调度，应用层 projection 只声明 backlog。
- 选项 C：维持应用层 backlog（现状）。
- 影响：A 简单但会把模型调用藏进 Context Engine（违反“Context 不调用模型”）；B 符合 ARCHITECTURE §AutoCompact 分工；C 无法解决长 Run 内超限。
- **推荐 B**：拆 `EvaluateContextBudget`（Context 纯函数）→ Loop 决定 → Runtime 调度（显式预算/Step/事件）。应用层保留“何时请求摘要”的策略入口但增加阈值配置。

### D3. CompactionOperation 持久化形态

- 选项 A：复用 loop facts + `model_call_id`，新增稳定 `operation_id` 与阶段事件。
- 选项 B：新增独立 journal 表/状态机。
- **推荐 A**：现有 fact 四态、原子 commit、恢复语义已足够；独立表只会在需要跨 Run 审计/重试队列时才引入（推迟）。

### D4. 摘要生效范围

- 选项 A：仅下一次 Run（现状，安全但本 Run 不获益）。
- 选项 B：本 Run 内以摘要替换被覆盖历史，并对主模型请求生效。
- **推荐 B**（C4）：以 `source_version` 校验 + 必需 refs 保留为条件；若校验失败则回退 A，不静默替换。

### D5. 模型侧原文访问方式

- 选项 A：仅 `session.conversation.search` 片段（现状）。
- 选项 B：新增 `session.expand(entry_ref, max_chars)` + `tool_result.read(invocation_id, offset, limit)`。
- **推荐 B**：与 C1 一起做；必须绑定可信 ExecutionContext/授权范围，结果保持 untrusted_data，并在事件/日志中只记录引用与长度。

### D6. 压缩与 Provider Continuation 边界

- 选项 A：压缩后丢弃所有被覆盖段落的 continuation，重新开始续接段。
- 选项 B：为被覆盖段落保留 continuation 映射（复杂度高、Provider 私有语义难保证）。
- **推荐 A**：与 W10 “不匹配必须丢弃并降级”一致；C5 落地时增加 `continuation_degraded` warning 与测试。

### D7. 摘要提交一致性

- 选项 A：保持现状（Journal fact 先提交，应用层后保存摘要，恢复期 fail-closed）。
- 选项 B：先写 assistant 回复，再 best-effort 保存摘要，摘要任务进入待重试队列/下次 Run 前置检查。
- **推荐 B + 现状保留**：用户可见回复优先；摘要保存失败只影响下一 Run 的上下文质量，不丢聊天记录；`context_summary_persistence_missing` 仍保留为最后防线。

### D8. 模型窗口配置来源

- 选项 A：继续硬编码（现状）。
- 选项 B：组合期从 `ProviderCapabilities.max_context_tokens` 解析，缺省回退。
- **推荐 B**：C3 一并修；硬编码只作为 Fake/测试显式值。

---

## 10. Evidence Appendix

### 10.1 核心证据表

| # | 结论 | 证据路径:行号 | 状态 |
|---|---|---|---|
| 1 | Transcript 全文落 SQLite，entry 不可变、稳定 ID、内容 digest | `backend/src/harness_application/sessions/sqlite_transcript.py:32,84-95,97-127`；`harness_application/sessions/transcript.py:30-58,172-173` | IMPLEMENTED |
| 2 | 用户/助手消息写入时机 | `harness_application/sessions/service.py:481-490,1828-1850,1938-1953` | IMPLEMENTED（含风险） |
| 3 | 会话历史快照/冻结引用/逐次复验 | `harness_application/sessions/history_reader.py`（全文）；`service.py:464-479` | IMPLEMENTED |
| 4 | Model Decision 全文落 loop_facts（512KB 上限） | `harness_core/loop/facts.py:157-167,313-320`；`harness_adapters/state/sqlite.py:766-804`；`contracts/journal.py:88-91` | IMPLEMENTED |
| 5 | ToolResult 契约：成功必须带 output、≤262144B、非成功不得带 output | `harness_core/contracts/tools.py:516-540`；`contracts/codec.py:33` | IMPLEMENTED |
| 6 | ToolResult 投影：只剥敏感键，不按大小裁剪 | `harness_core/events/observations.py:21-35`；`contracts/events.py:42-65` | IMPLEMENTED |
| 7 | 执行器：output_bounds/schema 失败或超限 → 错误码，原文丢弃 | `harness_core/tools/executor.py:262-291` | IMPLEMENTED |
| 8 | MCP Adapter 32KB 上限、只取首个 text 块、无原文持久化 | `harness_adapters/mcp/provider.py:38,268-310,327-366` | IMPLEMENTED |
| 9 | 动态业务 MCP：canonical JSON >256KB 即 FAILED，原文丢弃 | `harness_adapters/business/remote_executor.py:134-137,229-247` | IMPLEMENTED |
| 10 | `load_result/load_invocation` 仅 Runtime/恢复内部调用 | `harness_core/ports/journal.py:57-59`；`runtime/engine.py:1116,1519-1520,1898-1905,1997,2185,2262,2426,2693,2993,3016,6316,6411`；`runtime/recovery.py:94-95,202-203` | IMPLEMENTED（无对外出口） |
| 11 | HTTP 无 tool-result/invocation 端点 | `otakuneko_backend/agent_http_api.py:398-788`（16 个端点清单） | IMPLEMENTED |
| 12 | ContextBuilder 顺序/预算/压缩/永不压缩项 | `harness_core/context/builder.py:158-472` | IMPLEMENTED |
| 13 | extractive-v1 首尾摘录 | `harness_core/context/compaction.py` 全文；`context/builder.py:423` | IMPLEMENTED |
| 14 | token 估算 utf8-bytes + 10% margin | `harness_core/context/tokens.py:11-17` | IMPLEMENTED |
| 15 | 预算评估内嵌 build，无独立阶段 | `context/builder.py:285-326`；全仓 `EvaluateContextBudget`/`BuildContextSnapshot` 0 命中 | MISSING |
| 16 | Snapshot 仅内存，MODEL_STARTED 只有元数据 | `runtime/engine.py:4886-4922,4924-4937`；`events/projector.py:205-246`；`service.py:1896-1916` | PARTIAL/MISSING |
| 17 | 摘要请求由应用层 projection 生成（仅 backlog） | `harness_application/sessions/context_projection.py:30-34,74-151` | IMPLEMENTED |
| 18 | 摘要为 Runtime 单次无工具 LLM 调用，计预算 | `runtime/engine.py:4075-4341,4148-4169` | IMPLEMENTED |
| 19 | 摘要成功跨 Run 生效；本 Run 内不压缩 | `engine.py:4321-4340`；`context_projection.py:76-113` | PARTIAL |
| 20 | 摘要失败不停止 Run、不重试 | `loop/strategy.py:31-61`；`context_projection.py` 无失败分支 | PARTIAL |
| 21 | 摘要应用层幂等落盘/版本递增 | `sqlite_transcript.py:804-855`；`context_projection.py:153-166` | IMPLEMENTED |
| 22 | 摘要 Journal 提交与应用层保存非原子；恢复期受控失败 | `engine.py:1783-1799`；`service.py:1938-1945,1989-1996` | PARTIAL |
| 23 | 摘要四态 loop facts/状态机 | `loop/facts.py:181-243`；`loop/state.py:158-163,228-238` | IMPLEMENTED |
| 24 | W8 计数/待执行标记在 LoopState，经 Checkpoint 2.5 持久化 | `loop/state.py:156-163,241-266,512-535`；`state/checkpoint.py:27,39-61` | IMPLEMENTED |
| 25 | 恢复减半输入额度、reserved 不变、count 不重置 | `engine.py:4624-4638` | IMPLEMENTED |
| 26 | 生产 Adapter 不产生 `context_length_exceeded` | `harness_adapters/model/chat_completions.py:988-1051`；全仓仅 `contracts/models.py:766`、`loop/state.py:198/524`、`loop/strategy.py:88`、`engine.py:5358` | PARTIAL/CONTRACT_ONLY |
| 27 | 非流式模型失败直接终态，不进入恢复 | `engine.py:4956-5019` | PARTIAL |
| 28 | Recovery 无专用 Journal fact，RunState 无该字段 | `loop/facts.py:230-237`；`execution.py:814-837` | PARTIAL |
| 29 | 契约 W8 要求 Adapter 侧判定；Checkpoint 契约 2.3/2.4 vs 代码 2.5 | `CONTRACTS.md:408-409`；`contracts/runtime_loop_v2.json:294-335`；`state/checkpoint.py:27` | 文档偏差 |
| 30 | 会话搜索：自有倒排 + 600 字符片段，无 expand | `context_projection.py:183-226,288-296`；`harness_adapters/conversation_search.py:38-144` | IMPLEMENTED（部分） |
| 31 | 会话搜索工具生产已绑定 | `otakuneko_backend/browser_agent.py:298-324,435-443` | IMPLEMENTED |
| 32 | 跨会话检索 fail-closed / CONTRACT_ONLY | `otakuneko_backend/composition.py:120-167`；`http_api.py:2590-2594`；`harness_adapters/memory/personal_client.py:127-135` | CONTRACT_ONLY |
| 33 | 事件类型 25 种、无压缩事件；EventEnvelope 不校验 EventType | `contracts/events.py:110-135,155-180,200-236` | IMPLEMENTED（缺口） |
| 34 | SSE durable id/重连/去重/敏感载荷拒绝 | `agent_http_api.py:300-353,639-677`；`frontend/src/services/agent/client.ts:470-559` | IMPLEMENTED |
| 35 | 前端执行轨迹与摘要显示为普通模型行 | `frontend/src/lib/activityTimeline.ts:86-90,195-235`；`components/chat/index.tsx:560-775` | IMPLEMENTED（缺压缩阶段） |
| 36 | W9 已知限制（离线 Fake、非真实 Provider 质量） | `docs/reports/CoreV2-W9-Batch211.md:64-69,75-77` | 报告证据 |
| 37 | Provider 能力窗口存在但 builder 未消费；Web/Host 硬编码 | `contracts/models.py:297-305,342`；`harness_host/composition.py:296-303`；`browser_agent.py:420-428` | PARTIAL |
| 38 | 摘要只能同 gateway 同模型；无 provider/model 选择字段 | `engine.py:457-486,4211`；`contracts/models.py:381-455` | MISSING |
| 39 | 工具定义排序稳定、Run 内冻结+digest 校验 | `tools/registry.py:33-38`；`engine.py:4658-4679` | IMPLEMENTED |
| 40 | prompt_cache_key 永不发送（feature 默认 False、host 不传） | `harness_adapters/model/features.py:38`；`harness_host/model_injection.py:247-270`；`chat_completions.py:492-494` | PARTIAL |
| 41 | continuation 仅同 provider/protocol 重放，否则降级 | `chat_completions.py:565-584`；`engine.py:4408-4475` | IMPLEMENTED |
| 42 | continuation 每 Run 仅最新一条、同事务写 | `schema.py:170-182`；`sqlite.py:654-684` | IMPLEMENTED |
| 43 | 压缩后无 continuation 重建/映射 | 全仓无相关逻辑；`engine.py:1736-1764` resume 时 `protocol_exchange_valid=False` | PARTIAL |
| 44 | 删除会话只删 Transcript，Journal 保留 assistant 全文/工具输出 | `sqlite_transcript.py:340-388,626-667`；Journal 无 purge API | PARTIAL（风险） |
| 45 | 会话删除墓碑阻塞 admission | `schema.py:198-205`；`sqlite.py:1250-1285,1392-1430` | IMPLEMENTED |
| 46 | Memory provenance 渲染保留 source/source_ref/trust | `context/builder.py:534-545,547-573` | IMPLEMENTED（无专项测试） |
| 47 | 摘要不写 Personal 长期记忆；唯一写入经 `personal.memory.propose` | `engine.py:4105-4126`；`harness_adapters/personal_memory.py:53-186`；`otakuneko_personal/tool.py:41-72` | IMPLEMENTED |
| 48 | Core 无 otakuneko 导入 | `backend/tests/harness/architecture/test_core_dependencies.py:24-43` | IMPLEMENTED |
| 49 | ADR 清单与关键决策 | `docs/adr/ADR-0001.md`…`ADR-0024`；`ADR-0023-budget-wrap-up-reservation-and-termination.md` | 已接受 |
| 50 | W8/W9 计划与验收 | `docs/reports/CoreV2-W8-Batch210.md`；`docs/reports/CoreV2-W9-Batch211.md`；`docs/reports/Batch08.md` | 报告存在，未重跑 |

### 10.2 生产入口区分

| 入口 | 事实 |
|---|---|
| Harness Core 通用能力 | ContextBuilder/Journal/Event/Runtime 均在 `backend/src/harness_core/`，不依赖 Web/ORM/厂商 SDK |
| OtakuNeko 生产 Web 聊天入口 | `otakuneko_backend/browser_agent.py` 装配 `AgentRuntime`/`SessionService`/`SQLiteRunJournal`/`SQLiteTranscript`/ConversationSearchAdapter；`agent_http_api.py` 暴露会话/Run/SSE/transcript 端点 |
| 通用 Host / CLI 入口 | `harness_host/composition.py:296-303` 使用 4096 窗口的独立预算配置；无 SSE |
| Personal Task Query 入口 | `runtime/task_query.py`、`contracts/task_query.py`、`harness_application` Task 路径：Run 不接收 history/summary/continuation（`engine.py:1613-1666`、`service.py:2052-2059`），因此压缩/摘要在 Task Run 中不适用 |

### 10.3 测试证据（未运行，仅代码存在）

- 超大工具结果/长对话/required refs/超限恢复/取消/持久化缺失/压缩后原始历史/SSE 重连/成本：见 `backend/tests/harness/{acceptance,contracts,integration,security}` 对应文件（关键断言点：`test_batch08_snapshot.py:71`、`test_batch08_long_context.py:14,32,125`、`test_core_v2_autocompact.py:120,282,366,418`、`test_core_v2_continuation.py:46/77/106/137`、`test_forgotten_context.py:66/132/189`、`test_context_revocation.py:80/109/131/166/291/388`、`test_model_cache_usage.py:113-207`、`test_http_agent_api.py:140/582/663/690/742`）。
- 断言缺口：中文 token 估算无测试；崩溃在 `ContextSummaryStarted` 无测试（仅 fail-closed 代码）；压缩后 ToolResult 精确回读无产品级测试；SSE 压缩状态恢复无专项测试。
- 本轮**未执行任何测试命令**；W9 报告中的 `648 passed, 2 skipped` 属历史批次记录，不能作为本轮 PASS 证据。

### 10.4 NOT VERIFIED

- 生产部署是否由仓库外启动器向 `create_app` 注入 `personal_dependencies`（若注入，Personal 跨会话 search/expand 才可用；仓库内默认 `None`/fail-closed）。
- 动态业务 MCP 定义处 `output_bounds` 是否全部沿用默认 `MAX_TOOL_OUTPUT_BYTES`（已核实执行侧 canonical JSON ≤256KB；定义侧仅见 `catalog_service.py:141-167` 默认值路径，未逐工具枚举）。
- 快照 `build_metadata` 在既有 SQLite Journal 中的完整持久化路径（当前证据是只进事件，不进表）。
- 生产 Provider（DeepSeek/OpenAI 兼容）在真实超长上下文下的实际返回错误码形态（本轮无付费调用，无法验证 `context_length_exceeded` 会被何种 HTTP/流错误表达）。

---

## 附录 A：审计约束与边界

1. 本轮只读：未修改生产代码、测试代码、ADR、Contract；未执行数据库迁移；未调用付费模型；未执行写副作用工具；未改变 Personal Service/MCP 接线。
2. 唯一创建文件为本报告。
3. 设计优先级：已接受 ADR/有效 Contracts → Architecture Baseline → Migration Plan → 实际代码与验收证据；审计行为以实际代码为准，不因文档声称而认定实现。
4. 未提前实施 C1–C5；未修复发现的缺口。
