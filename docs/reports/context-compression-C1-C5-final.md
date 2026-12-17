# Context Compression & Retrieval C1–C5 — 最终验收报告

- 日期：2026-11-23
- 范围：ToolResult 原文保留与精确回读（C1）、Compaction 生命周期/事件/前端（C2）、上下文预算评估与主动压缩（C3）、LLM Summary 同 Run 生效与恢复（C4）、恢复一致性/Continuation/Prompt Cache/长程评估（C5）
- 结论：**C1 PASS、C2 PASS（组件级；真实浏览器 SSE 重连 NOT RUN）、C3 PASS、C4 PASS、C5 PASS（离线 Fake Provider 验收；真实 Provider/付费评估 NOT RUN）**
- 统一架构未改变：单一 Runtime、纯 Loop、Journal-first/CAS、Context 不调用模型、Context/Memory 分离；Personal Service 生产接线与长期记忆改造未进入本次范围。
- 阶段报告：`docs/reports/context-compression-C1.md` … `C5.md`（含本报告）；ADR-0025/0026/0027/0028；契约更新 `CONTRACTS.md` §1.6/§2.1/§7.11/§7.12/§8.6/§8.7/A.2/A.4/A.8 与 `ARCHITECTURE.md` AutoCompact/Context-Memory 边界。

## 0. 阶段状态总览

| 阶段 | 状态 | 核心证据 |
|---|---|---|
| C1 ToolResult 持久化与回读 | PASS（离线） | Artifact Port/SQLite schema v15；`session.conversation.expand`、`tool_result.read`；C1 定向 13 passed；删除/撤销/越权测试通过；真实 MCP 32KB 截断路径 NOT VERIFIED |
| C2 Compaction 生命周期/事件/前端 | PASS（组件级） | 4 个 `context.compaction.*` durable 事件与 projector；事件隐私 4 passed；事件契约 12 passed；前端 24 vitest passed；真实浏览器/进程级 SSE 重连 NOT RUN |
| C3 预算评估与主动压缩 | PASS（离线） | `ContextBudgetAssessment` 四态、builder/evaluate 共用 plan、Provider 窗口解析；新增 16 passed + 回归 89 passed；W8 Adapter 生产分类修复；真实 Provider 超限响应 NOT RUN |
| C4 LLM Summary 同 Run 生效 | PASS（离线） | 同 Run 内摘要→提交→重建 Snapshot→继续主线；结构化摘要、失败分级、防 thrash、崩溃窗口；Runtime/Recovery 测试 4 passed；completion 后旧正文不再注入且可按引用回读 |
| C5 恢复/Continuation/Cache/长程 | PASS（离线） | started 窗口 fail-closed、completed 窗口恢复续跑；continuation_degraded；cache/usage 观测 4 passed；长程 A–H 6 passed；全量后端 2214 passed / 6 failed（均为用户既有 WIP） |

## A. 最终架构图

### A1. ToolResult 持久化与回读

```mermaid
flowchart LR
  subgraph Tool
    T[Tool / MCP Adapter 返回值] --> V[ToolExecutor 校验<br/>schema / output_bounds / 大小]
  end
  V -->|完整成功且投影不丢失| J[(Journal invocation_results<br/>投影后 JSON)]
  V -->|超限 / 被裁剪 / 失败诊断 / 写回执 / 不可重放| A[(tool_result_artifacts<br/>原文 Artifact + 脱敏预览)]
  V -->|Artifact 写入失败| E[artifact_error<br/>显式不可完整保留]
  J --> R[ToolResult<br/>artifact_ref / artifact_preview]
  A --> R
  R --> CB[ContextBuilder Observation<br/>预览 + 稳定引用 + 回读提示]
  CB --> M[模型]
  M -->|需要精确原文| RT[tool_result.read<br/>invocation_id + offset/limit]
  RT --> J
  RT --> A
  M -->|需要历史原文| SE[session.conversation.expand<br/>entry_ref + offset/limit]
  SE --> TR[(Transcript 原文<br/>权威存储不修改)]
```

### A2. ContextBudget → Compaction → Snapshot

```mermaid
flowchart TD
  HS[Session 历史 / Observations / Tool 定义 / Memory] --> EV[EvaluateContextBudget<br/>确定性纯函数，与 build 共用 _plan]
  EV --> P{Pressure}
  P -->|ok| B[BuildContextSnapshot]
  P -->|deterministic_compaction_available| D[确定性压缩 extractive-v1<br/>tool body / 轮次 / memory / fragment]
  P -->|llm_summary_required| L[Loop: SummarizeContext 意图]
  P -->|uncontainable| F[ContextBudgetExceeded<br/>context_capacity_exceeded]
  D --> B
  L --> RT[Runtime 显式调度摘要模型调用<br/>计入 RunBudget]
  RT --> S[结构摘要 Schema 校验<br/>Size / 控制字符]
  S --> J[(Journal: ContextSummaryCompleted<br/>+ context.compaction.completed)]
  J --> RB[同 Run 重基线<br/>covered 旧正文移出投影]
  RB --> B
  B --> SN[不可变 ContextSnapshot<br/>source_refs / build_metadata.budget_assessment]
  SN --> MG[ModelGateway]
```

### A3. Runtime / Loop / Journal 状态流（压缩相关）

```mermaid
sequenceDiagram
  participant R as Runtime(engine)
  participant L as Loop
  participant J as Journal(SQLite)
  participant C as ContextBuilder
  participant M as Model
  R->>C: EvaluateContextBudget（build 前）
  C-->>R: ContextBudgetAssessment
  alt llm_summary_required 且 model_calls>0
    R->>J: accept ContextSummaryRequestedCommitted + ctx.compaction.started
    L->>R: SummarizeContext 意图
    R->>C: 摘要 Snapshot（仅待摘要历史）
    R->>M: 摘要模型调用（单次、无工具、计预算）
    M-->>R: 摘要文本
    R->>J: ContextSummaryStarted/Completed + progress/completed 事件（同一次 _advance）
    R->>R: history 重基线（covered 移出、旧正文保留于 Transcript）
    R->>C: 重新 BuildContextSnapshot
  end
  R->>M: 主模型调用（新 Snapshot）
  M-->>R: 工具提案
  R->>J: InvocationIntent / ToolResult / Observation（既有协议）
  R->>J: Checkpoint 2.6（含 summary request fact id）
  Note over R,J: 恢复只依据已提交事实；started 摘要崩溃 fail-closed（context_summary_unknown）
```

### A4. 压缩后的 History Retrieval

```mermaid
flowchart LR
  M[模型需要旧细节] --> Q[session.conversation.search<br/>有界片段 + entry_ref]
  M --> X[session.conversation.expand<br/>entry_ref + offset/limit]
  M --> T[tool_result.read<br/>invocation_id + offset/limit]
  Q --> AC[SessionService 授权复验<br/>actor/tenant/session/来源有效性]
  X --> AC
  T --> AC
  AC --> TR[(Transcript / Journal / Artifact)]
  AC -->|失效 / 删除 / 越权| DENY[source_not_found / SessionAccessDenied]
  TR --> U[返回 UNTRUSTED_DATA<br/>content_digest + source_version + next_offset]
```

### A5. Event → SSE → Frontend

```mermaid
flowchart LR
  E[Runtime 压缩生命周期] --> J[(runtime_events<br/>durable + sequence)]
  J --> P[EventProjector<br/>context.compaction.started/progress/completed/failed<br/>安全白名单 payload]
  P --> SSE[HTTP SSE /events<br/>durable event + cursor]
  SSE --> CL[前端 client.watchRun<br/>重连按 cursor 恢复]
  CL --> AT[activityTimeline reducer<br/>去重 / 未知事件容错 / loading 收敛]
  AT --> UI[ActivityTimeline / ActivityItem<br/>紧凑状态行 + 可展开详情]
  UI --> TXT[「正在生成上下文摘要…」<br/>「上下文压缩完成 · before → after」<br/>「上下文压缩失败」]
```

## B. 能力验收矩阵

| # | 能力（审计基线） | Before | After | Evidence | Test Result |
|---|---|---|---|---|---|
| 1 | Transcript 原文权威保存 | IMPLEMENTED，但模型无全文读取 | IMPLEMENTED + `session.conversation.expand` 精确回读 | `security/test_core_v2_session_expand.py`、长程 C | PASS |
| 2 | Assistant 回复与摘要保存耦合 | PARTIAL（摘要异常可能丢回复） | FinalAnswer 幂等落 Transcript，摘要 best-effort + `summary_persistence_failures` 诊断 | `security/test_core_v2_summary_persistence.py` | PASS |
| 3 | ToolResult 成功结果持久化 | PARTIAL（仅投影 JSON） | Journal 复用 + 必要时 Artifact 原文/预览/引用 | `contracts/test_core_v2_tool_result_artifacts.py` | PASS |
| 4 | ToolResult 精确回读 | MISSING | `tool_result.read`（授权、分页、digest、不重放） | `security/test_core_v2_tool_result_artifacts.py`、长程 B | PASS |
| 5 | 失败/超限结果原文保留 | MISSING | 校验失败前捕获原文；超限显式 `artifact_too_large` | C1 Artifact 测试 | PASS |
| 6 | Observation 投影与回读提示 | IMPLEMENTED | 保留 Schema + 安全预览/回读提示 | `events/observations.py` + batch08 回归 | PASS |
| 7 | ContextSnapshot 构建 | IMPLEMENTED | 保留；build_metadata 增预算评估/压缩动作 | `contracts/test_batch08_snapshot.py` | PASS |
| 8 | 预算评估 | 内嵌于 builder | `evaluate_context_budget` 纯函数 + 四态压力 | `test_context_budget_assessment.py`（9） | PASS |
| 9 | 预算配置进入 ContextBuilder | 硬编码窗口（4096 / 1 048 576） | `ProviderCapabilities`/显式配置/fallback 三来源，fail-closed | `test_context_length_adapter.py`、browser 回归 | PASS |
| 10 | Snapshot 决策可审计 | PARTIAL/MISSING | `budget_assessment`、source_versions、compaction 事件 | C3/C4/C5 测试 | PASS |
| 11 | Session 自动摘要 | IMPLEMENTED（跨 Run） | IMPLEMENTED + 同 Run 生效 | `test_core_v2_autocompact.py`（8） | PASS |
| 12 | 模型侧历史检索 | IMPLEMENTED（片段≤600） | + expand 精确原文、search 保留 | 长程 C | PASS |
| 13 | AutoCompact 主动触发 | MISSING | `llm_summary_required` → Runtime 请求摘要（有界、防 thrash） | `test_core_v3_compaction_runtime.py`（2） | PASS |
| 14 | CompactionOperation 生命周期 | MISSING | `CompactionOperation` / `operation_id`/`fact_id` 幂等 + 4 阶段事件 | `test_context_compaction_events.py`（12） | PASS |
| 15 | W8 上下文超限生产来源 | PARTIAL/CONTRACT_ONLY | Adapter `ProviderContextLengthExceededError` 分类（400 / SSE error frame） | `test_context_length_adapter.py`（7） | PASS（Fake Provider）；真实 Provider NOT RUN |
| 16 | Provider 窗口能力接线 | PARTIAL（硬编码） | `resolve_provider_context_window` + composition/browser 接线 | `test_context_budget_assessment.py`、browser 35 passed | PASS |
| 17 | 摘要模型独立调用 | MISSING | Runtime 单次无工具调用、计预算、不进 W8 recovery 计数 | runtime/recovery 测试 | PASS |
| 18 | 压缩后 Provider Continuation | IMPLEMENTED 但压缩后无重建 | 压缩边界丢弃私有 continuation + `continuation_degraded` warning | runtime 测试 warning 断言、continuation regression | PASS（安全降级）；跨边界映射 NOT IMPLEMENTED（ADR-0028 明确不要求） |
| 19 | Prompt Cache 稳定前缀/观测 | PARTIAL | 前缀稳定测试、usage/cache 真实值、缺失为 None | `test_core_v3_cache_and_usage.py`（4） | PASS（Fake Provider）；真实缓存 NOT RUN |
| 20 | 压缩事件与 SSE | MISSING | 4 durable 事件 + projector + 现有 SSE 通道 | 事件契约/隐私测试、前端 24 vitest | PASS（组件级）；真实浏览器重连 NOT RUN |
| 21 | 压缩成本统计 | PARTIAL | before/after 估算、duration、entry_count、summary usage | cache/usage + runtime 测试 | PARTIAL（Fake usage；真实 Provider 成本 NOT RUN） |
| 22 | 前端压缩执行轨迹 | MISSING | activityTimeline/ActivityItem 紧凑状态行、可展开、失败样式、防闪烁 | `activityTimeline.test.ts`、`ActivityTimeline.test.tsx` | PASS（vitest 24）；真实浏览器 NOT RUN |
| 23 | 工具协议配对/Journal 回放回归 | IMPLEMENTED | 不破坏；压缩只改投影 | batch08/continuation/autocompact 回归 | PASS |
| 24 | 隐私/安全（摘要禁用内容、撤销/删除） | PARTIAL | payload 白名单 + 撤销后不可读 + 越权拒绝 | `test_context_compaction_privacy.py`（4）、security 回归 | PASS |
| 25 | Personal Service 边界 | 既有约束 | 未引入 Core→Personal 依赖；Compaction 不生成 Personal Memory | 架构依赖检查（mypy/ruff + import 规则） | PASS |

## C. 长程任务测试结果

命令环境：Windows + pwsh；`$env:UV_CACHE_DIR=backend/.artifacts/uv-cache`；workspace 内 fresh `TEMP/TMP`；必要时清理 `NO_PROXY/ALL_PROXY/HTTP(S)_PROXY`（ambient `NO_PROXY` 含 `[::1]` 会使 httpx 抛 `InvalidURL: Invalid port: ':1]'`）。全部使用 Scripted/Fake Provider，无付费成本。

| 场景 | 输入规模 | 压缩次数 | 摘要调用 | 估算 token 前→后 | 回读 | 任务完成 | 失败/恢复 | 结果 |
|---|---|---|---|---|---|---|---|---|
| C4 同 Run 摘要 | 5 seeds + 1 工具结果；limit 4096 | 1 extractive + 1 llm-summary | 1 | llm-summary 前 2436 → 后 20（该测试摘要文本极短） | covered refs 移出后仍可从 Transcript 检索 | final answer 正常 | — | PASS |
| C3 proactive | 3 个长 seed（每个 >300 字符）；limit 3000 | 1 llm-summary | 1（proactive） | 未逐项记录（断言 before<after 且预算内） | 覆盖 refs 不再注 入 | 继续执行 | 防 thrash baseline | PASS |
| A 长对话 | 100 transcript entries；limit 32 768 | 1 llm-summary | 1 | 未记录精确值（阈值触发） | 压缩后历史含 SESSION_SUMMARY、不含被覆盖原文 | 3 次模型调用后完成 | — | PASS |
| B 大量工具结果 | 10 个 seed Run（20 条历史）+ 3 次工具调用；limit 6000 | 1 | 0（确定性）/1（由压力决定） | 未记录 | `tool_result.read` 3/3 成功（journal source、digest 匹配、分页还原、不重放） | 完成 | — | PASS |
| C 精确历史 | 压缩后 entry-7 原文 > 600 字符 | 0 | 0 | — | `session.conversation.expand` 按 entry_ref 精确找回 | 完成 | — | PASS |
| D 连续压缩 | 5 次工具调用；7 次模型请求 | started llm-summary ∈[1,3]，completed ≤3 | 1–3（有界） | 未记录 | 工具各执行一次 | 完成 | 无无限重试 | PASS |
| E 中断恢复 | started / completed 两个崩溃点 | — | 1 | — | completed 恢复后可读 SESSION_SUMMARY | completed 窗口续跑成功；started 窗口 fail-closed（`context_summary_unknown` + failed 事件） | PASS |
| F 撤销/删除 | invalidate_source / delete_session | — | — | — | expand 返回 None / FAILED `source_not_found` / `SessionAccessDenied` | 不注入失效内容 | PASS |
| G 多 Provider 窗口 | context_limit 2048 / 4096 / 8192 | 0 | 0 | — | — | Snapshot `build_metadata.model_context_limit` 与配置一致 | PASS |
| H 前端轨迹 | 事件重放/未知事件/加载收敛 + 压缩状态渲染 | — | — | 后端事件提供 before/after | — | 24 vitest passed；typecheck/lint exit 0 | PASS（组件级）；真实浏览器 NOT RUN |
| Cache/usage | Fake 模型真实 usage + 缺失字段 | 1 extractive | — | extractive 3916 → 2969（实测一次） | — | usage 贯通 payload/usage_summary/metrics；缺失为 None 不伪造 0 | PASS |

**全量测试证据**：

| 命令 | 结果 |
|---|---|
| `uv run --locked python -m pytest tests/harness tests/backend -q -p no:cacheprovider` | **2214 passed, 6 failed, 28 skipped**（312.56s，exit 1；6 个失败均为用户既有 WIP/环境，见 D） |
| `uv run --locked python -m pytest tests/harness/acceptance/test_core_v3_compaction_runtime.py tests/harness/acceptance/test_core_v3_compaction_recovery.py tests/harness/acceptance/test_core_v3_long_run_context.py -q` | **10 passed, exit 0** |
| 定向回归 22 文件（autocompact/core_v3 三件/continuation/long_context/budget_restart/continuation_restart/provider_continuation_journal/recovery_entry_points/budget_assessment/compaction_events/context_length_adapter/tool_result_artifacts/batch08_snapshot/compaction_privacy/session_expand/summary_persistence/context_revocation/forgotten_context） | **121 passed in 3.59s, exit 0** |
| `pytest ... -k "browser_agent or mcp_dynamic or session_title or standalone"` | **35 passed, 320 deselected, exit 0** |
| `uv run --locked python -m ruff check <Harness 4 包> tests/harness scripts --exclude tests/harness/benchmark` | **All checks passed!** |
| `ruff format --check`（本次改动 31 个源文件） | **31 files already formatted, exit 0** |
| `uv run --locked python -m mypy src/harness_core src/harness_adapters src/harness_application src/harness_host`（check.py） | **PASS** |
| `frontend`：`pnpm vitest run`（c2 交付，threads pool + realpath patch）；`pnpm typecheck`；`pnpm lint` | **24 tests passed；0；0** |
| `uv run --locked python scripts/check.py --batch G2-H` | required files PASS；**mypy PASS**；ruff check/format 与 pytest 的失败仅来自用户既有 WIP 文件（见 D），非本次改动 |

## D. 未完成事项与残余风险

1. **真实 Provider 长程评估 NOT RUN**：无 API key/网络/费用授权，未调用付费模型做 100+ 轮真实语义任务；所有长程场景为 Scripted/Fake Provider。可执行入口保留（同一 Runtime 入口 + `HARNESS_LIVE_MODEL_TESTS=1` live 测试基础设施）。
2. **真实浏览器 / 进程级 SSE 断线重连 NOT RUN**：沙盒不能启动 dev server；前端组件测试覆盖重放/去重/未知事件/loading 收敛，C2 报告保留 5 步人工复验步骤。
3. **W8 真实 Provider 超限错误码 NOT VERIFIED**：Adapter 已按 OpenAI 类 `context_length_exceeded`、Anthropic 类 prompt-too-long 等可证明来源分类，并有 Fake 测试；真实服务返回形态未验证。
4. **真实 MCP 32KB 截断后的 Artifact 回读 NOT VERIFIED**：C1 使用 Fake MCP/Executor 覆盖；真实 MCP streamable-http 通道由用户 WIP 集成测试覆盖（当前 5 个失败与其重构相关）。
5. **Provider Continuation 跨压缩边界映射 NOT IMPLEMENTED**（ADR-0028 有意不做）：只做安全降级；若未来需要优化，需 Provider 专用契约。
6. **Prompt Cache 真实命中率未测量**：只有 Fake usage 与稳定前缀断言；Core 已将 provider 缺失维度标记 unavailable。
7. **全量门禁 / 全量后端余下失败均归因用户既有 WIP，不属于本次改动**：
   - `tests/harness/integration/test_batch12_mcp_read.py` 5 个（用户 WIP `harness_adapters/business/*`、`harness_host/mcp_composition.py` 等未提交改动导致，例如期望 `server_schema_changed` 实得 `server_directory_changed`；另 1 个需本地 streamable-http 服务）；
   - `tests/backend/acceptance/test_standalone.py::test_installed_business_wheel_launches_outside_repository` 1 个（需安装/启动仓库外进程与网络，沙盒限制）；
   - `scripts/check.py` 的 ruff check 失败来自用户新增的 `tests/harness/benchmark/test_benchmark_datasets.py`、`test_scenario_scoring.py`（untracked WIP）；`ruff format --check` 失败来自 5 个用户 WIP 文件（`business/remote_*.py`、`transport.py`、`contracts/execution.py`、`mcp_composition.py`）；pytest 失败同上 5 个 batch12 用例。未擅自格式化/修改用户未提交文件。
8. **BYOK 浏览器窗口**：`ModelTarget` 无窗口字段，当前使用显式 `HARNESS_MODEL_MAX_CONTEXT_TOKENS` 或文档化 fallback 65 536（原先硬编码 1 048 576）；对 200K 上下文模型偏保守，后续可在 ModelTarget 传递窗口（C3 报告 §7.3 / ADR-0027 决策 7）。
9. **Artifact 保留期策略**：当前随 Run 级联删除 + 孤儿清理 + 来源撤销即失效；更细粒度（租户级保留期、审计保留）未实现，属后续非阻塞优化。
10. **Personal Service 长期记忆改造未进入本次范围**：Compaction 不自动生成 Personal Memory，未引入 Core→Personal 依赖（符合任务边界）。

## 最终完成标准核对

| 标准 | 状态 |
|---|---|
| ToolResult 安全持久化（必要时 Artifact）+ 精确回读 | 已实现并测试（C1） |
| Context Engine 发现预算压力 → 确定性压缩 → 必要时 LLM Summary | 已实现并测试（C3/C4） |
| Journal 记录压缩生命周期 + 前端显示「正在生成上下文摘要 / 完成 / 失败」 | 已实现并测试（C2 组件级） |
| 摘要完成并验证来源 → 当前 Run 构建新 Snapshot → 继续任务（不重建 Root Run） | 已实现并测试（C4） |
| 旧信息通过 `session.expand` / `tool_result.read` 精确回读 | 已实现并测试（C1/C5 长程） |
| 原始事实不因压缩被覆盖；工具副作用不因恢复重复执行 | 测试断言通过（transcript 原文保留、工具不重放） |
| 进程中断按已提交事实恢复（started/completed 窗口） | 已实现并测试（C5）；真实 Provider 未验证 |
| 未执行项明确标注 | 见 D；未把付费评估/真实浏览器标为 PASS |

**总体结论**：C1–C5 的离线/组件级实施与自动化验收完成；统一 Runtime/Loop/Journal-first/Context-Memory 边界保持不变。真实付费 Provider、真实浏览器 SSE 与部分用户 WIP 模块的失败已明确区分为外部约束/用户既有工作，不影响本次交付结论。
