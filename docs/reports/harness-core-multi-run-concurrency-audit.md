# Harness Core 多任务并发与运行隔离架构审计

- **审计对象**：OtakuNeko Rebuild — Harness Core + Harness Host / Application / Adapters / 业务服务 / 前端
- **审计类型**：只读审计（未修改任何业务代码、未改 Schema、未调预算、未引入依赖、未调用真实收费模型）
- **审计日期**：2026-11-24
- **审计基线**：`ARCHITECTURE.md`（432 行）、`CONTRACTS.md`（505 行）、`docs/adr/ADR-0001.md`、`docs/migration/MIGRATION.md`、`docs/superpowers/plans/2026-10-28-harness-rebuild-batch01-16.md`
- **一手证据**：`.artifacts/multirun-audit/lead-verification.md`（Lead 自证，§1–§12）、`.artifacts/multirun-audit/C1-C2-runtime.md`、`C4-C6-persistence.md`、`C3-C5-budget-tools.md`、`C7-api-frontend.md`、`backend/.artifacts/multirun-audit/C8-tests.md`、`backend/.artifacts/multirun-audit/test_c8_concurrency.py`

## 证据分级约定

本报告每条结论都标注来源等级。**未标注等级的推断不进入结论**。

| 标记 | 含义 |
|---|---|
| 【P】 | 生产调用路径已由代码追通确认（静态但完整追链） |
| 【T】 | 测试实测通过（本机执行，有退出码与输出） |
| 【C】 | 代码级证据（单点静态读，未追完整链路） |
| 【D】 | 契约 / ADR / 架构文档明文规定（**不等于已实现**） |
| 【X】 | 静态推断，未运行验证 |
| 【U】 | 未验证 / 当前条件不可验证 |

环境：Windows，cwd=`.`，Python 3.13.5（`backend\.venv\Scripts\python.exe`），pytest 9.2.0，uv 0.10.10，单进程单 `uvicorn` 事件循环。

---

## A. Executive Summary

### A.0 五档定位结论

**档 2：Core 基本支持并发，但部分执行状态或基础设施存在共享污染。**

叠加 **档 3 的前端/性能层限制**（Core 支持、Host 未串行化 Run，但前端状态模型与 SSE 读路径实际上限制了产品的多会话并行体验）。

**明确排除**：

- 排除 **档 4**（Core 只支持单 Run）——`AgentRuntime` 是进程级单例且**已被同一进程内的多个 Run 并发调用**，实测 16 个 Run 同时处于未完成状态（T18）。
- 排除 **档 5**（不具备可靠并发）——两个 Session 的 Run 在模型调用、工具、审批、取消、故障、预算、Journal 维度均相互独立（T01–T12、T14–T15、T17–T18、T20）。
- 排除 **档 1**（Core 原生支持、Host 仅调度）——存在两处跨 Run 的共享可变执行资源（进程级工具租约 4 槽 + workspace scope；父子共享 CancellationToken），且 Host/Application 层用同步 SQLite 阻塞唯一事件循环。

### A.1 九项必答

| # | 问题 | 结论 | 核心证据 |
|---|---|---|---|
| 1 | 当前 Core 是否原生支持多 Run 并发？ | **支持**（执行语义层） | Runtime 进程级单例但可重入；每 Run 独立 `_RunSession`；无全局 Run 锁【P】；T01/T18 实测 2/4/8/16 Run 同时 in-flight【T】 |
| 2 | 当前产品是否真正支持多 Session 并发？ | **部分支持** | 后端完全支持（可后台继续、可按 run_id 取消、可重连补齐）【P】【T】；前端结构性单实例，不能并行视图、不能在 B 界面取消 A、切回 A 丢失中途流式文本【C】 |
| 3 | 多 Run 的执行额度是否独立？ | **支持** | `RunBudget` frozen 值对象 → 每维取 min → 每 Run 新建 `RunBudgetTracker` → 唯一账本 `RunState.budget_snapshot`；15 条契约测试 + T03【T】 |
| 4 | 多 Run 的上下文是否独立？ | **支持** | `ContextBuilder` frozen 无状态，每次 `build()` 返回新 `ContextSnapshot`；A 的压缩不改 B；T07【T】；无常驻共享可变 Snapshot【P】 |
| 5 | 多 Run 的 Journal 是否独立？ | **支持** | `runtime_events PRIMARY KEY (run_id, sequence)`，无全局 `last_sequence`；Checkpoint 三重绑定 run_id；T09 四 Run 并发写无丢失/重复/串线【T】 |
| 6 | 是否存在全局共享可变执行状态？ | **存在，但范围有限** | ①`ToolScheduler` 进程级 4 租约 + workspace scope；②父子共享 `CancellationToken`；③锁字典/进度缓存只增不删。**不存在**全局 `active_run`、全局 Run 队列、全局 Run 锁【P】 |
| 7 | 是否存在非预期的全局串行化？ | **存在两处** | ①工具租约进程级上限 4 且作用域为 workspace（跨 Session 耦合）；②同步 SQLite + `synchronous=FULL` 在唯一事件循环内 fsync，每次 commit 阻塞所有 Run【P】【T】。模型调用与编排层**无**串行化 |
| 8 | 当前最严重的并发风险是什么？ | **P1-1 SSE 读路径写放大** | 每个 SSE 连接每 0.25s 触发 `_repair_session_state` → 每个已终态 Run 约 2 个 fsync 写事务，全部同步阻塞唯一事件循环【P】【C】 |
| 9 | 是否需要重构 Core？ | **不需要** | Core 隔离语义成立；修复集中在 Host/Application（读路径去写、DB 移出事件循环）、Frontend（状态模型 Map 化）、Core 两处小改（调度 scope 收窄、child 取消派生） |

### A.2 一句话结论

> 这套 Harness 的**执行语义层已经具备并行能力**：Runtime 是进程级共享的**无状态**服务，Run 的全部可变状态在 per-Run `_RunSession` 中，预算/上下文/Journal/取消均已按 run_id 严格分区，并已由 20 条确定性并发用例（Event/Barrier 门控，非耗时对比）验证 16 个 Run 同时推进。**真正的并发瓶颈不在 Core，而在外围**：Host/Application 用同步 SQLite 在唯一事件循环内做 `synchronous=FULL` 提交、并让 SSE 热路径反复触发修复性写事务；前端则是单 `ChatPage` 实例的单 `activeRun`/单 `AbortController` 状态模型。因此"多 Session 后台并行执行"今天已经成立，"多 Session 并行使用体验"还差前端状态模型与读路径性能两件事。

---

## B. 当前实际架构图

### B.1 生产 composition（单进程）

生产入口是 `BrowserAgentComposition`，不是 `harness_host/composition.py`（后者是离线/CLI Host 的同构组装）。

```mermaid
flowchart TB
    subgraph FE["Frontend (单 ChatPage 实例)"]
        UI["index.tsx ChatPage<br/>single messages / activeRun / watchController"]
    end

    subgraph API["otakuneko_backend (FastAPI, 单事件循环)"]
        H1["POST /sessions/{id}/runs (accept_run)"]
        H2["GET  .../runs/{run_id}/events (SSE)"]
        H3["POST .../runs/{run_id}/cancel"]
        H4["POST .../approve | /resume | /answer"]
    end

    subgraph APP["harness_application (SessionService 单例)"]
        S1["_tasks: dict[run_id, Task]"]
        S2["_run_locks: dict[run_id, Lock]"]
        S3["_progress: OrderedDict[run_id, deque] LRU 64"]
        S4["_repair_session_state() ⚠ 读路径触发写事务"]
    end

    subgraph CORE["harness_core (Runtime 进程级单例, 可重入)"]
        RT["AgentRuntime<br/>_tokens: dict[run_id, CancellationToken]<br/>_budget_template (frozen)<br/>_tool_scheduler (进程级)"]
        RUN1["_RunSession A<br/>state/loop/budget/history/snapshots"]
        RUN2["_RunSession B<br/>state/loop/budget/history/snapshots"]
        CB["ContextBuilder (frozen, 无状态)"]
        EXE["ToolExecutor → ToolScheduler"]
    end

    subgraph INFRA["harness_adapters"]
        SQL["SQLiteRunJournal<br/>同步 sqlite3, 单连接<br/>WAL + synchronous=FULL"]
        MDL["ChatCompletionsModelGateway<br/>每调用新建, 共享 httpx.AsyncClient"]
        MCP["MCP per-call 短连接"]
    end

    UI -->|accept_run| H1 --> S1
    S1 --> RUN1
    S1 --> RUN2
    H2 -->|每 0.25s 轮询| S4
    H3 --> RT
    H4 --> RT
    RUN1 --> CB
    RUN2 --> CB
    RUN1 --> EXE
    RUN2 --> EXE
    EXE -->|"全局 4 租约 / workspace scope ⚠"| MCP
    RUN1 --> MDL
    RUN2 --> MDL
    RT --> SQL
    S4 --> SQL
    S1 --> SQL
```

**图注（关键事实）**

- `AgentRuntime` 每进程**一个**：`otakuneko_backend/browser_agent.py:531-541`；`SessionService` 每进程**一个**：`browser_agent.py:548-556`；`SQLiteRunJournal` 每进程**一个连接**：`browser_agent.py:403`。
- 两个 Run 共享**无状态**对象：`AgentRuntime` 的调度/预算计算/模型网关派生逻辑、`ContextBuilder`、`LoopEngine`、`EventProjector`。
- 两个 Run **不共享**：`RunState`、`LoopState`、`RunBudgetTracker`、`CancellationToken`、`ContextSnapshot`、消息历史、tool 调用台账。
- ⚠ 两处真正共享的可变执行资源：**工具调度器**（进程级 4 租约，scope = workspace）与**父子 Run 的取消令牌**。

### B.2 生产 composition 与离线 Host 的差异

| 维度 | 生产（`BrowserAgentComposition`） | 离线/CLI Host（`harness_host/composition.py`） |
|---|---|---|
| Runtime | 1 个 | 1 个【C】 |
| 重启恢复 | **不自动 resume**，仅 `suspend(reason=model_credential_unavailable)`（`browser_agent.py:267-294`） | 有 `RunSupervisor` + lease 扫描（`harness_host/composition.py:113`）【C】 |
| 预算默认值 | `unbounded`（三项上限 None，`browser_agent.py:118-134`） | 有界（`harness_host/composition.py:66-78`） |
| ContextBuilder | `context_builder_factory`，按 ContextVar 中的 per-Run model target 派生（`browser_agent.py:462-489`） | 单例注入【C】 |

> 生产不自动恢复是**产品决策**（per-Run BYOK 凭证不落盘），不是并发缺陷；本文在 F 节记为 P3。

### B.3 C1 十问速答

| # | 问题 | 结论 | 证据 |
|---|---|---|---|
| 1 | `AgentRuntime` 在哪里创建 | 生产在 `BrowserAgentComposition` 构造期一次性创建；离线 Host 在 `harness_host/composition.py` 同构创建 | `browser_agent.py:531-541`、`harness_host/composition.py:300-325` |
| 2 | Runtime 是进程级/用户级/Session 级/Run 级 | **进程级单例**（每进程一个，非每用户/会话/Run） | `browser_agent.py:531-541`【P】 |
| 3 | Engine 是否可重入 | **可重入**：`:560` 之后无 `self.X =`；且父 Run 已在生产路径嵌套调用 `_run_admitted` | `engine.py:560+`、`:3876-3888`【P】 |
| 4 | Runtime 能否被多 Run 同时调用 | **能**，实测 16 Run 同时 in-flight | T18【T】 |
| 5 | 每次 Run 是否有独立 ExecutionContext/RunContext | **有**：`_RunSession` 承载全部 per-Run 可变状态 | `engine.py:357-401`【P】 |
| 6 | 是否存在全局 `active_run` | **不存在** | 全仓 grep 无全局 active run 变量【P】 |
| 7 | 是否存在全局任务队列或单一 Worker | **交互 Run 不存在**（每个 Run 一个 `asyncio.Task`）；task-run 有独立的 reservation 调度器 | `service.py:551-558`、`dispatch.py`【P】 |
| 8 | 是否存在全局 Lock/Semaphore/Mutex 造成串行化 | **无全局 Run 锁**。存在两类有界耦合：①工具租约进程级上限 4；②同步 SQLite 提交阻塞事件循环 | `ownership.py:47`、`service.py:213,451`、`scheduler.py:18`、`sqlite.py:141`【P】 |
| 9 | HTTP 请求结束后 Run 是否能继续 | **能**：Run 是脱离请求的后台 Task；SSE 断连只结束 generator | `service.py:551-558`、`agent_http_api.py:322-323`；`test_http_agent_api.py:690`【T】 |
| 10 | 前端切换 Session 是否影响原 Run 执行 | **不影响执行**（不调 cancel），但会 abort 该 Run 的 SSE 订阅并丢弃其后续事件 | `index.tsx:962-971`、`agent_http_api.py:322-323`【C】 |

---

## C. 生命周期及并发时序图

### C.1 两个 Session 并行执行（当前**已支持**）

```mermaid
sequenceDiagram
    autonumber
    participant U as User
    participant API as agent_http_api
    participant SS as SessionService
    participant RT as AgentRuntime
    participant J as SQLiteRunJournal
    participant M as ModelGateway

    U->>API: POST /sessions/A/runs
    API->>SS: accept_run(actor, req_A)
    SS->>SS: 占位 admission(tenant,owner,session_A)
    SS->>SS: asyncio.create_task(_execute(run_A))
    SS-->>API: 首个已提交 state（不等完成）
    API-->>U: 202 + run_id_A

    U->>API: POST /sessions/B/runs
    API->>SS: accept_run(actor, req_B)
    Note over SS: slot_scope 含 session_id<br/>A 的占位不阻塞 B
    SS->>SS: create_task(_execute(run_B))
    API-->>U: 202 + run_id_B

    par Run A 推进
        SS->>RT: run(command_A)
        RT->>RT: _RunSession A (budget/token/state)
        RT->>M: model call (A 的 target/credential)
        M-->>RT: stream A
        RT->>J: commit(run_A, seq=n) [BEGIN IMMEDIATE]
    and Run B 推进
        SS->>RT: run(command_B)
        RT->>RT: _RunSession B
        RT->>M: model call (B 的 target/credential)
        M-->>RT: stream B
        RT->>J: commit(run_B, seq=m) [BEGIN IMMEDIATE]
    end

    RT-->>SS: RunOutcome A
    RT-->>SS: RunOutcome B
    SS->>SS: _forget_task / admission.complete
```

证据：`service.py:551-558`、`:593-597`、`sqlite.py:1420-1563`、`engine.py:357-401`、`engine.py:8275-8310`。测试：T01、T02、T18【T】。

### C.2 一个 Run 等待审批，另一个 Run 正常推进（当前**已支持**）

```mermaid
sequenceDiagram
    autonumber
    participant A as Run A
    participant B as Run B
    participant RT as AgentRuntime
    participant J as Journal
    participant API as API

    A->>RT: tool proposal 需审批
    RT->>J: commit WAITING_APPROVAL（durable）
    RT-->>A: 让出（Run 暂停在 WAITING_APPROVAL）
    Note over A: 不占用任何全局锁

    B->>RT: 正常 step
    RT->>J: commit(run_B)
    B-->>API: 事件流继续（A 的 SSE 只是空闲 keep-alive）

    API->>RT: POST approve(run_A, invocation_id, digest)
    RT->>RT: CAS 校验 run_id+invocation+arguments_digest+policy_version
    RT->>J: commit(run_A) → 继续执行
```

证据：`engine.py:7315,7329`（WAITING_APPROVAL 提交后返回）、`harness_core/policy/approval.py:76-158`（四重绑定）、`engine.py:1044-1102`（CAS）。测试：T06【T】。

### C.3 一个 Run 取消，另一个 Run 继续（当前**已支持**）

```mermaid
sequenceDiagram
    autonumber
    participant A as Run A
    participant B as Run B
    participant RT as AgentRuntime
    participant CMD as commands.cancel

    CMD->>RT: cancel(run_A)
    RT->>RT: token = self._tokens.get("run_A")；token.cancel()
    Note over RT: 只影响 run_A 的 CancellationToken<br/>B 的 token 未被触碰
    A->>RT: 观察 cancelled → commit CANCELLED
    B->>RT: 正常推进（无感知）
    B-->>CMD: 最终 SUCCEEDED
```

证据：`engine.py:897-900`、`harness_core/runtime/cancellation.py`、`harness_core/runtime/commands.py:105-145`。测试：T04【T】。

> **例外**：若 A 与 B 是父子 Run（Subagent），则取消子 Run 会取消父 Run（见 F 节 P1-3）——因为它们共享同一 `CancellationToken` 对象。

### C.4 Session 切换与事件订阅恢复（前端**部分不支持**）

```mermaid
sequenceDiagram
    autonumber
    participant U as User
    participant FE as ChatPage（单实例）
    participant API as SSEServer
    participant RT as Run A

    Note over FE: Session A 有活跃 Run A，SSE 正在流
    U->>FE: 切到 Session B
    FE->>API: abort watchController（A 的 SSE 断开）
    FE->>FE: setMessages([]) / setActiveRun(null) / runActivities.clear()
    Note over API: is_disconnected → return generator<br/>**不调用 cancel**
    RT->>RT: A 继续在后台执行 ✅

    U->>FE: 回到 Session A
    FE->>API: getRunStatus(run_A)
    FE->>API: watchRun(run_A, after=0)  ← 全量重放
    API-->>FE: durable 事件（步骤/工具/最终答案）
    Note over FE: 断连期间的 ephemeral 文本增量已永久丢失 ❌
```

证据：`frontend/src/components/chat/index.tsx:962-965,969-971,977,1034-1040`、`client.ts:485`、`agent_http_api.py:322-323,326-363`、`service.py:2306-2334`（ephemeral delta 只进有界 deque）。测试：断连不取消已 PASS（`test_http_agent_api.py:690`）；前端复现 **未验证**（vitest 无法在沙盒启动）【U】。

### C.5 同一 Session 第二个 Run（当前**明确拒绝**）

```mermaid
sequenceDiagram
    participant U as User
    participant API as API
    participant AD as admission
    U->>API: POST /sessions/A/runs （A 已有活跃 Run）
    API->>AD: reserve(scope=(tenant,owner,session_A))
    AD-->>API: SessionBusy("session already has an active run")
    API-->>U: 409 conflict（不排队、不合并、不取消旧 Run）
```

证据：`admission.py:98-99`（InMemory）、`sqlite.py:1474-1520`（SQLite 单槽 `session_slots`）、`agent_http_api.py:280-291`（409）、`CONTRACTS.md:61`、`ARCHITECTURE.md:100`。测试：T14 PASS【T】。

> 这是**契约规定的语义**，不是缺陷。任务书 B 类要求确认的正是该策略：**拒绝新 Run**（不是排队、不是取消旧 Run、不是独立分支）。

---

## D. 状态所有权与隔离矩阵

### D.1 实例层级

| 对象 | 实例数 | 创建点 | 可变性 | 判定 |
|---|---|---|---|---|
| `AgentRuntime` | 每进程 1 | `browser_agent.py:531-541` | 内部仅 `self._tokens` / `_budget_template` / `_tool_scheduler` 等以 run_id 或不可变值组织的成员；`:560` 之后无 `self.X =`【P】 | **可重入、安全共享** |
| `SessionService` | 每进程 1 | `browser_agent.py:548-556` | `_tasks`/`_run_locks`/`_progress` 全按 run_id 为键（`service.py:212-215`） | 安全共享（有泄漏问题，见 F） |
| `ContextBuilder` | 每进程 1 | `browser_agent.py:462-489` | `@dataclass(frozen=True)`，全文件 `self.X =` 0 命中【P】 | **无状态，安全共享** |
| `LoopEngine` | 每进程 1 | `engine.py:536` | 仅持有 `_strategy`；“next_transition(state)” 纯函数式【P】 | 无状态，安全共享 |
| `EventProjector` | 每进程 1 | `browser_agent.py:531-541` | 无 `__init__`、无实例属性【P】 | 无状态，安全共享 |
| `SQLiteRunJournal` | 每进程 1 | `browser_agent.py:403` | 单 `sqlite3.Connection`，`isolation_level=None`【P】 | 共享可变，但事务逻辑按 run_id；**同步 I/O 是瓶颈** |
| `ToolScheduler` | 每进程 1 | `engine.py:527` | `_active_tools` 全局计数 + 租约表【P】 | **跨 Run 共享可变，存在耦合** |
| `_RunSession` | 每 Run 1 | `engine.py:856`（会话）/`:659`（task） | 40+ 字段全部 per-Run【P】 | **正确隔离** |
| `RunState` | 每 Run 1 | 由 Runtime 唯一写入 | frozen 快照 + CAS【P】 | 正确隔离 |

### D.2 关键状态所有权矩阵

| 状态 | 所有者 | 生命周期 | 可变性 | 并发访问方式 | 隔离机制 | 风险 | 代码证据 |
|---|---|---|---|---|---|---|---|
| 当前 Session ID | `ExecutionContext` | 每 Run | 不可变 | 值传递 | 每 Run 独立构造 | 无 | `harness_core/contracts/execution.py:358` 附近；`engine.py:357-401` |
| 当前 Run ID | `_RunSession.context.run_id` | 每 Run | 不可变 | 函数参数/关键字 | 字典键 | 无 | `engine.py:357-401` |
| 模型配置 | ContextVar `_CURRENT`（per-target） | 每次模型调用 | 值 | `set/reset` 配对 | ContextVar 任务局部 | 低 | `harness_adapters/model/targets.py:175,187,194,198` |
| 凭证 | ContextVar `_CURRENT` | 每次模型调用 | 值 | `set/reset` | ContextVar 任务局部 | 低 | `harness_adapters/model/credentials.py:14,32,36` |
| Reasoning 配置 | `_RunSession.reasoning / effective_reasoning` | 每 Run | 每 Run 内演进 | 单 Run 串行 | 独立字段 | 低（T08 实测不串） | `engine.py:357-401`、T08【T】 |
| 当前 Step | `RunState.step_index` + `_RunSession.steps` | 每 Run | 每 Run 内 | ownership 锁串行 | per-run | 无 | `harness_core/loop/state.py`、`engine.py:579,603` |
| 执行状态 | `RunState`（frozen）+ Runtime 唯一写 | 每 Run | CAS 版本化 | ownership 锁 + `state_version` CAS | `JournalConflict` | 无 | `harness_core/state/commit.py:86-92` |
| 消息历史 | `_RunSession.history` | 每 Run | 单 Run 内追加 | 单 Run 串行 | per-run 列表 | 无（T07 消息不串） | `engine.py:357-401`、T07【T】 |
| Pending Tool Calls | `RunState.pending_invocation_ref`（单指针） | 每 Run | 单 Run 内 | 单 Run 串行 | per-run | 无（也意味着单 Run 内工具串行） | `engine.py`、`harness_core/tools/executor.py` |
| 工具执行结果 | `_RunSession.invocation_tool_calls` | 每 Run | 单 Run 内 | 单 Run 串行 | per-run dict | 无 | `engine.py:357-401` |
| `ContextSnapshot` | `_RunSession.snapshots` | 每次模型调用 | 不可变快照 | 每 Run 独立创建 | `build()` 每次返回新对象 | 无 | `harness_core/context/builder.py:232-282`、T07【T】 |
| Compaction 状态 | `_RunSession.context_summary / active_compaction / compaction_ordinal` | 每 Run | 单 Run 内 | 单 Run 串行 | per-run | **中**：摘要供给层按 `(session_id, summary_version)` 共享，当前被"会话内单 Run"挡住 | `service.py:2263-2304`、`sqlite.py:1624-1661` |
| Recovery 状态 | `RunState` + checkpoint | 每 Run | 版本化 | CAS | run_id 三重绑定 | 无 | `harness_core/state/checkpoint.py:162-191` |
| Cancellation Token | `AgentRuntime._tokens[run_id]` | 每 Run | 一次性 cancel | 字典取值 + `.cancel()` | per-run key | **中**：父子共享同一对象 | `engine.py:537,839-840,897-900,3872,3884` |
| Deadline | `ExecutionContext.deadline` + `_RunSession.deadline_monotonic` | 每 Run | 不可变 | 值传递 | per-run | **中**：生产 unbounded 路径不传 deadline | `engine.py:8461-8470`、`identity.py:76-101` |
| Retry Counter | 无独立计数器（每次 retry 新建 Run） | 新 Run | — | — | run_id 隔离 | 无 | `service.py:1930-1972` |
| Approval State | Journal 中的 durable approval 记录 | 跨 Run 生命周期 | append-only | CAS + 四重绑定 | run_id/invocation_id 绑定 | 无（A 的批准不能授权 B） | `harness_core/policy/approval.py:76-158`、T06【T】 |
| 预算计数器 | `RunBudgetTracker`（`_RunSession.budget`） | 每 Run | 单 Run 内 | 单 Run 串行 | per-run 对象 + frozen 快照 | 无（T03 实测 A 耗尽不影响 B） | `engine.py:666,845,3887`、`budget.py:21` |
| 预算模板 | `AgentRuntime._budget_template` | 进程 | **不可变**（frozen，仅 1 处赋值） | 只读 | 每次 `replace()` 出新实例 | 无 | `engine.py:531,8275-8310` |
| Admission 槽位 | `SessionService._admission` 的 `(tenant,owner,session)` → run_id | Session 生命周期 | 单槽 | `BEGIN IMMEDIATE` 内 check-then-set | 键含 session_id | 无 | `sqlite.py:1420-1563`、`admission.py:58-111` |
| 工具租约 | `ToolScheduler._active_tools` 全局计数 | 进程 | 可变 | 进程内计数 | **scope = `(tenant, workspace:owner)`** | **高（P2）**：跨 Session 共享 | `harness_core/tools/scheduler.py:18,57-61,143-155` |
| 进度缓存 | `SessionService._progress` | 进程（LRU 64 run） | deque | 单 loop | run_id 键 + LRU 淘汰 | 低 | `service.py:214,2306-2334` |
| 同 Run 执行锁 | `RunExecutionOwnership._locks` | 进程 | dict of Lock | `asyncio.Lock` per run_id | per-run | 低（只增不删 → P3） | `ownership.py:43-82` |
| 同 Run 应用锁 | `SessionService._run_locks` | 进程 | dict of Lock | `asyncio.Lock` per run_id | per-run | 低（只增不删 → P3） | `service.py:213,451` |
| Tool Registry | 组合期构建 | 进程 | **运行期不可变** | 只读 | 无（无需） | 无 | `harness_core/tools/registry.py:23-41` |
| MCP 目录快照 | per-Run 快照（缓存上限 128） | 每 Run | 不可变快照 | 只读 + 调用前复核 | run 级快照 + fail-closed | 无 | `otakuneko_backend/mcp/catalog_service.py:402-428,229-253` |
| SSE 游标 | 每 SSE 请求局部变量 | 每连接 | 请求内 | 单请求 | 请求作用域 | 低（但无服务端 cursor 参数 → 全量扫描 P2） | `agent_http_api.py:326-339`、`service.py:1519-1535` |

### D.3 "共享无状态"与"共享可变"的区分（任务书要求的关键辨析）

| 类别 | 对象 | 是否风险 |
|---|---|---|
| 共享**无状态**服务 | `ContextBuilder`（frozen）、`LoopEngine`、`EventProjector`、`ToolRegistry`、`_budget_template` | **无风险**——已用 `frozen`/纯函数/启动期不可变性保证 |
| 共享**可变**、但按 run_id 分区 | `_tokens`、`_tasks`、`_run_locks`、`_locks`、`_progress`、Journal 行 | **低风险**——正确分区，仅有内存增长问题 |
| 共享**可变**、跨 Run 耦合 | `ToolScheduler._active_tools` + workspace scope | **中风险**——真实跨 Session 耦合 |
| 共享**可变**、跨父子 Run 耦合 | 父子共享 `CancellationToken` | **中风险**——语义错位 |
| 共享**可变**、跨请求放大 | `_repair_session_state` 触发的写事务 | **高风险**（P1）——读路径写放大 |

---

## E. 预算作用域矩阵

### E.1 逐项作用域

| 资源 | 作用域 | 传播路径 | 并发安全机制 | 证据 |
|---|---|---|---|---|
| `max_model_calls` | **Run** | 请求值 / profile.budget_limit / 模板 三者取 min → `RunBudget` → tracker | frozen 快照 + per-run tracker | `engine.py:8275-8310`、`:845` |
| `max_tool_calls` | **Run** | 同上 | 同上 | 同上 |
| `max_steps` | **Run** | 同上 | 同上 | 同上 |
| `max_input_tokens` | **Run** | 同上 | 同上 | 同上 |
| `max_output_tokens` | **Run** | 同上 | 同上 | 同上 |
| `used_model_calls` / `used_tool_calls` / `used_steps` | **Run** | `RunBudgetTracker` → `RunState.budget_snapshot` | per-run，CAS 提交 | `harness_core/runtime/budget.py:29-140`、`:817` |
| 实际输入/输出 token | **Run** | `ModelUsage` → budget snapshot | per-run | `engine.py:7778-7857` |
| Cache read / write tokens | **Run（仅统计，不参与预算）** | `ModelUsage` | per-run | `harness_core/contracts/models.py` |
| Reasoning tokens | **Run（仅统计）** | `ModelUsage` | per-run | 同上 |
| Deadline | **Run** | `ExecutionContext.deadline` | 值传递 | `execution.py:358`、`engine.py:8461-8470` |
| Retry Budget | **无独立计数器** | 每次 retry 新建 Run（新 run_id） | run_id 隔离 | `service.py:1930-1972` |
| Subagent Budget | **Subagent 级（取交集）** | `min(委托预算, child profile, 父 remaining)` | 派生 frozen 快照 | `child_run.py:208,213-236,279-283` |
| 预算模板 | **进程级（不可变）** | 只读，`replace()` 出新实例 | frozen，全仓仅 1 处赋值 | `engine.py:531,8294-8309` |
| Provider RPM / TPM / 余额 | **Core 中不存在** | 仅 429 → `provider_rate_limited` 错误映射 | 无退避/无节流 | `harness_adapters/model/errors.py:38-43`、`harness_adapters/providers/http.py:61-66` |
| 进程级工具租约 | **进程级（4）** | `ToolScheduler` | 全局计数 | `scheduler.py:18,143-155` |
| 全局活跃 Run 数 | **不存在**（聊天 Run 无上限；task-run 有 4） | — | — | `dispatch.py:60,134-135` |

### E.2 任务书十问逐项

| # | 问题 | 回答 |
|---|---|---|
| 1 | 每个 Run 是否有独立有效预算快照？ | **是**——`RunBudgetTracker(self._effective_budget(...))`，账本进 `RunState.budget_snapshot`【P】 |
| 2 | 模板与可变计数器是否分离？ | **是**——`_budget_template` 为 frozen 值对象，全仓仅 `engine.py:531` 一处赋值，计数器在 per-run tracker【P】 |
| 3 | 同一模板创建多 Run 是否共享计数器？ | **否**【P】【T】 |
| 4 | A 消耗工具次数是否影响 B？ | **否**（T03：A used_tool_calls=1 / remaining=0，B=0）【T】 |
| 5 | A 耗尽预算是否导致 B 停止？ | **否**（T03：A 以 `tool.failed{rejected,budget_exhausted}` 交回模型收尾，B 正常 succeeded）【T】 |
| 6 | A 的预算扩容/配置调整是否影响其他 Run？ | **否**——在途 Run 使用不可变快照；提交侧 `validate_budget_continuity` 禁止放宽【P】 |
| 7 | 取消固定次数限制后并发安全约束是否仍在？ | **是**——unbounded 只把三项上限设为 None；逐次记账、token 上限、CAS、checkpoint、ownership 全部保留【P】【T】 |
| 8 | Journal 是否能独立记录每 Run 实际消耗？ | **是**——`RunState.budget_snapshot` per-run 持久化 + `usage_summary` 按 run_id 派生【P】 |
| 9 | 供应商额度/RPM/TPM 是否与 Core 执行预算分离？ | **是，但上层也没有显式资源管理**——Core 完全不含 RPM/TPM/余额；429 只做错误映射，无退避、无全局节流。这属于 Infrastructure 缺口（P3-5）【P】 |
| 10 | 多 Run 同时消耗是否漏计/重复计数/竞争？ | **单进程内未发现**——计量在单 Run 内串行 + CAS 提交；跨进程未验证（架构明确不承诺）【P】【U】 |

**结论**：任务书期望的语义（"Run A 与 Run B 拥有独立执行预算；供应商额度作为显式上层约束而非共享 Run 计数器"）**在 Core 层已成立**；缺口在于上层从未实现显式的供应商额度/RPM 约束。

---

## F. 风险清单

> **本轮未发现 P0 级问题**：没有跨 Run 数据污染、没有权限串线、没有不可接受的执行状态破坏。以下为 P1–P3。
>
> 说明：P0/P1 定义沿用任务书；每条给出触发条件、影响范围、根因、证据、修改层级与验证方法。

### F.1 P1（多 Session 无法真正并发、核心生命周期错误）

#### P1-1 SSE 热路径的只读接口实际执行 O(已终态 Run 数) 次 fsync 写事务

- **触发条件**：任一 Session 打开 SSE（前端进入会话即自动打开）；该 Session 历史上存在已终态 Run。
- **影响范围**：**所有并发 Run**——因为写事务是同步 sqlite3 + `synchronous=FULL`，fsync 在唯一事件循环里执行，会阻塞同进程内所有其他 Run 的推进与所有其他 SSE 连接。
- **根因**：
  1. `agent_http_api.py:310-363 _event_stream` 每 0.25s 调用 `service.list_runs`（:350）；
  2. `service.py:1487 list_runs` 首行 `await self._repair_session_state(session_id)`；
  3. `service.py:1892-1928 _repair_session_state` 对**每个**有 state 的 run_id 调 `self._admission.complete(...)`，末尾无条件调 `_repair_assistant_entries`；
  4. `sqlite.py:1719-1748 complete()` 是 `BEGIN IMMEDIATE` + UPDATE + DELETE + commit 的**写事务**，即使槽位早已释放；
  5. `service.py:2056-2074 _repair_assistant_entries` 对每个终态 Run 调 `_commit_assistant_turn` → `SQLiteTranscript.append_committed` → 又一次 `BEGIN IMMEDIATE`（含 `title_jobs.ensure`，`titles.py:184-195` 为 `INSERT OR IGNORE`）。
- **量化**：每 SSE 连接 × 4 次/秒 × 每个已终态 Run ≈ 2 个 fsync 写事务；实测单次提交 p50 **2.03ms**、p95 **3.65ms**、max **9.47ms**。10 条历史 Run 的会话 ≈ **80 写事务/秒**；3 个会话并行 ≈ **240/秒**，仅 fsync 就占 25%–70% 事件循环时间。
- **代码证据**：`agent_http_api.py:326,340,350,363`；`service.py:1487,1892-1928,2056-2099`；`sqlite.py:141,156-165,496-511,1719-1748`；`sqlite_transcript.py`（`append_committed`）；`titles.py:184-195`。
- **修改层级**：**Host/Application**（不是 Core）。三个互不耦合的小改：①`_repair_session_state` 只在启动/显式修复入口或进程内首次访问时执行，之后加已修复标记；②SSE 内不做全量 `list_runs`，只取本 run 的 view；③`admission.complete` 对"槽位已不存在且无状态变化"短路返回。
- **验证方法**：临时库 + FakeProvider，用 `time.perf_counter` 统计一次 SSE 轮询触发的 `BEGIN IMMEDIATE` 次数（可在测试中包一层 connection wrapper 计数），期望从 O(终态 Run 数) 降到 O(1)；再跑 T01/T18 观察并发吞吐变化。

#### P1-2 前端单实例状态模型导致产品层做不到"多会话并行使用"

- **触发条件**：用户在 Session A 发起长程 Run，切到 Session B，再切回 A。
- **影响范围**：**产品体验**，不影响后端执行。
- **根因**：`frontend/src/components/chat/index.tsx:541` 只有一个 `ChatPage` 实例，状态为单 `messages`（:544）、单 `activeRun`（:545）、单 `loading`（:546）、单 `working`（:548）、单 `watchControllerRef`（:564）。切会话时 abort SSE（:969-971）并清空 `messages`/`activeRun`/`runActivities`（:962-965、:974）。`frontend/src/stores/useChatStore.ts` 内部有 per-session Map，但**不在生产路径**（全仓仅类型导入）。
- **具体后果**（对任务书 C7 的 7 步场景）：
  1. A 发起 → 可达；2. 切 B → 可达；3. B 发请求 → 可达；4. A 后台继续 → 可达（但侧栏无运行态标记，`SessionPanel.tsx:9-24`）；5. 切回 A 看进度 → **部分可达**（工具/步骤时间线与最终答案可恢复，**断连期间流式中途文本永久丢失**，因为 ephemeral delta 只进 ≤32 条有界 deque 且不入 Journal）；6. B 完成 A 仍继续 → 可达（测试 PASS）；7. **单独取消任一 Run → 前端不可达**（`handleCancel:1697` 只取 `activeRunRef.current`，必须切回 A；API 层已支持按 run_id）。
- **代码证据**：`index.tsx:541,544-549,564,573,962-971,977,1034-1040,1697`；`client.ts:485,531,546-553`；`SessionPanel.tsx:9-24`；`agent_http_api.py:322-323`。
- **修改层级**：**Frontend**（主）；API 侧补一个"会话内 run 清单"端点可减少前端拼接成本。
- **验证方法**：前端状态 Map 化后，用现有 `index.test.tsx` 的 session-switch 用例断言：切 A→B→A 后 messages 与 runActivities 按 run_id 恢复；`handleCancel(runId)` 在 B 视图可取消 A。当前该测试在本机沙盒 **NOT RUN**（vite 配置加载期 `spawn EPERM`）。

#### P1-3 父 Run 与子 Run 共享同一 CancellationToken（语义错位）

- **触发条件**：存在 Subagent / child run（`RunStatus.WAITING_CHILD` 已存在，`service.py:1382`）。
- **影响范围**：取消子 Run 会连带取消父 Run。
- **根因**：`engine.py:839-840` `token = cancellation or CancellationToken()` 并写入 `self._tokens[run_id]`；父派生 child 时 `engine.py:3872`/`:3884` 传 `cancellation=parent_session.cancellation`；`engine.py:897-900` 的 `cancel(run_id)` 直接 `self._tokens.get(run_id).cancel()`。于是 `_tokens[parent]` 与 `_tokens[child]` 指向同一对象。
- **可达性**：反向传播（取消父 → 取消子）是期望语义；**正向（取消子 → 取消父）不是**。但常规 UI 不暴露 child run_id（`ChildRunObservation.child_run_id` 仅内部可见），故实际可达性低 → 语义定级 P1，可达性 P2。
- **代码证据**：`engine.py:537,839-840,897-900,3872,3884`；`harness_core/contracts/child_run.py:68-112,140-150`。
- **修改层级**：**Core**（小改：child 使用派生令牌，父取消时向子传播，子取消不回传）。这是唯一需要动 Core 生命周期的修复。
- **验证方法**：在 T04 基础上加一条"cancel(child) 后断言 parent 仍为 RUNNING"用例。

#### P1-4 同步 SQLite + `synchronous=FULL` 在唯一事件循环内执行，提交即全局停顿

- **触发条件**：任意 Run 提交（每步至少一次）。
- **影响范围**：所有并发 Run 与所有 SSE 连接。这是 P1-1 的根基础设施。
- **根因**：`sqlite.py:141` `sqlite3.connect(..., timeout=5.0, isolation_level=None)`（同步、单连接、无连接池、无 aiosqlite）；`sqlite.py:156-165` 强制 `journal_mode=WAL` + `synchronous=FULL`；`sqlite.py:496-511` 的 `BEGIN IMMEDIATE` + commit 全部在协程内直接调用，**事务体内无 await**（这保证了不串写，但也意味着 fsync 期间整个事件循环停摆）。
- **量化**：单次 commit p50 2.03ms / p95 3.65ms / max 9.47ms（24KiB state + 3KiB event + 30KiB checkpoint），见 `C4-C6-persistence.md` 实测。
- **说明**：`BEGIN IMMEDIATE` + 事务内无 await 的设计在**单进程内是正确且必要的**（它避免了两 Run 交错写同一事务）。问题不是隔离，而是**阻塞模型**：并发 Run 数越多，事件循环被 fsync 切碎得越厉害。
- **代码证据**：`sqlite.py:141,156-165,496-511,513-590`。
- **修改层级**：**Infrastructure**（三选一，按成本递增）：①`_repair_session_state` 去写（P1-1，零成本，先做）；②`commit` 移到专用线程（`asyncio.to_thread`）+ 串行化信号量（单写者线程），把 fsync 移出事件循环；③引入 `synchronous=NORMAL`（牺牲掉电持久性，需契约批准）。
- **验证方法**：用 FakeProvider + 临时库，8 Run 并发，统计其他 Run 的 step 间隔 p99；改造前后对比。当前 24/30KiB 与 2000 事件的规模属估计，非生产实测。

### F.2 P2（并发可靠性不足、持久化竞争、事件流错误、资源管理不足）

| ID | 问题 | 触发条件 | 影响 | 根因 / 证据 | 层级 |
|---|---|---|---|---|---|
| P2-1 | 进程级工具租约上限 4，且 scope = workspace | 同一 owner 的两个 Session 同时执行写/非并行安全工具 | A 的慢工具推迟 B 的写工具（读+`PARALLEL_SAFE` 不受影响；模型调用与编排不受影响） | `scheduler.py:18 _MAX_ACTIVE_TOOLS = 4`、`:143-155`；`harness_application/identity.py:100 scheduler_scope_key=f"workspace:{owner_ref}"` | Core 参数 / Host 策略 |
| P2-2 | 无全局活跃 Run 上限 | 会话数 × 用户并发增长 | 无准入背压，资源无界 | 交互 Run 只有 per-session 单槽（`sqlite.py:1474-1520`、`admission.py:98-99`）；`dispatch.py:60,134-135` 的 `max_active_runs=4` 只覆盖 task-run | Host |
| P2-3 | `busy_timeout` 未显式设置；CAS 冲突无重试 | 多进程或长事务 | 持锁 7s 时写者等 5.55s 后 `database is locked`；`JournalConflict` 全仓无重试 | `sqlite.py:141`（仅 `timeout=5.0`）；`harness_core/state/commit.py:86-92` | Infrastructure |
| P2-4 | SSE 无服务端 cursor；commit 全量重读事件 | 长 Run（事件数上千） | 每次 commit O(n) 重读 → O(n²) 累计；每次 SSE 轮询全量扫描 | `sqlite.py:536-542`；`service.py:1519-1535 list_events` **无 cursor 参数**，游标在 HTTP 层 Python 过滤 | Application |
| P2-5 | 生产 unbounded Run 无 deadline | 默认 `agent_budget_mode=="unbounded"` | `_deadline_exceeded` 永不触发，长程 Run 只能靠 ownership/人工取消 | `browser_agent.py:118-134`；`identity.py:76-101` 不传 deadline；`engine.py:8461-8470` | Host |
| P2-6 | 父子预算不合并 | Subagent 消耗 | 父子合计可超父原始上限（child 消耗不回写父账本） | `child_run.py:279-283`；`engine.py:3898-3909 _complete_child` 无扣减 | Core（小改） |
| P2-7 | 断连期间 ephemeral 文本增量永久丢失 | SSE 断开后重连 | 重连只能拿 durable 事实 + 最近 ≤32 条 delta，流式中途文本不可恢复 | `service.py:2306-2334`（deque `maxlen=32`，EPHEMERAL 不入 Journal）；`agent_http_api.py:322-323` | Application / Frontend |
| P2-8 | Compaction 摘要按 `(session_id, summary_version)` 共享 | 若未来放开会话内多 Run | A 的压缩摘要可能被 B 复用 | `service.py:2263-2304`；当前被 `sqlite.py:1624-1661 freeze_history` 与会话单 Run 双重挡住 | Core/Application（前置条件） |
| P2-9 | 后端无"会话内 run 清单"端点 | 前端要实现并行视图 | 前端无法低成本列出某 Session 所有活跃 Run | 浏览器面只有 `run_status(run_id)`；`list_runs` 仅内部使用 | API |
| P2-10 | Journal 写失败仅记日志，Run 滞留 RUNNING | 磁盘/锁故障 | 该 Run 状态不可自愈，靠 supervisor 扫描 | `engine.py:813-886` → `service.py:2426-2440` 仅日志；`supervision.py:688-699` 指数退避 | Application |

### F.3 P3（性能、调度、公平性、可观测性、体验）

| ID | 问题 | 证据 |
|---|---|---|
| P3-1 | `RunExecutionOwnership._locks` 与 `SessionService._run_locks` 只增不删 | `ownership.py:71`（仅删 `_holders`）、`service.py:213,451`（`_forget_task` 不删锁）→ 随累计 Run 数线性增长 |
| P3-2 | 进度缓存与每 run delta 上限 | `service.py:160 _PROGRESS_RUNS=64`、`:214`、`:2306-2334`（32 条/run） |
| P3-3 | `runtime_events` 无界增长 | `sqlite.py:1022 purge_run` 无调用方 |
| P3-4 | supervisor 对 stuck executor 只告警不取消 | `supervision.py:433-437` |
| P3-5 | 429 无退避、无全局节流 | `harness_adapters/model/errors.py:38-43`、`chat_completions.py:1039`（T20 已验证隔离正确，未测退避） |
| P3-6 | 通用 `MCPProvider` 每 server 长驻共享 session + `invocations` 无界 append | `harness_adapters/mcp/provider.py:334,345,466,516`——**生产未引用**（生产走 per-call 短连接） |
| P3-7 | 生产重启不自动恢复，仅挂起 | `browser_agent.py:267-294`（BYOK 凭证不落盘）——产品决策 |
| P3-8 | `MAX_SERVER_WORKERS=16` 是 HTTP 线程槽，不是 Run 并发上限（澄清项，避免误判） | `harness_host/control_api.py:42,460,538-540` |
| P3-9 | 前端测试在本机沙盒不可运行 | vite 配置加载期 `spawn EPERM` → 前端结论仅代码级证据 |

### F.4 明确**不构成**风险的设计（避免误判）

| 现象 | 为什么不是风险 |
|---|---|
| `ContextBuilder` 被所有 Run 共享 | `@dataclass(frozen=True)`，全文件无实例属性赋值；`build()` 每次返回新 `ContextSnapshot`【P】 |
| `EventProjector` 共享 | 无 `__init__`、无实例属性，纯投影【P】 |
| `LoopEngine` 共享 | 只持有 `_strategy`，`next_transition(state)` 纯函数式【P】 |
| 同 Session 第二个 Run 被 409 拒绝 | `CONTRACTS.md:61`、`ARCHITECTURE.md:100` 明文规定的准入语义 |
| Run 是 `asyncio.create_task` 的后台任务 | 正是"HTTP 断开不取消 Run"的实现基础；`asyncio.shield` 仅阻塞模式使用 |
| 单进程单 Worker | `ARCHITECTURE.md:84,88`、ADR-0001 D03 明确的首版约束；跨进程并发**从未承诺** |
| `BEGIN IMMEDIATE` + 事务内无 await | 单进程内的正确隔离手段，不是缺陷 |

---

## G. 测试证据

### G.1 本轮实跑（Lead 独立复跑，非仅采信 teammate）

| # | 命令 | 环境 | 结果 |
|---|---|---|---|
| 1 | `cd backend && .\.venv\Scripts\python.exe -m pytest .artifacts/multirun-audit/test_c8_concurrency.py -q -p no:cacheprovider` | Python 3.13.5 / pytest 9.2.0 / 清空 `HTTP(S)_PROXY`、`NO_PROXY` | **20 passed in 0.58s，EXIT=0**（Lead 亲跑复核） |
| 2 | 同上，`uv run --locked python -m pytest ... -v` | `UV_CACHE_DIR=backend\.artifacts\uv-cache` | 20 passed，EXITCODE=0（teammate 首跑 0.62s / 复跑 0.95s） |
| 3 | `pytest test_http_agent_api.py::test_sse_stream_disconnect_is_safe_and_does_not_cancel_accepted_run test_batch03_sessions.py::test_different_sessions_can_run_concurrently_without_history_leakage -q` | 同上 | **2 passed in 1.14s，EXIT=0** |
| 4 | 引用现有并发/审批/调度/重试测试 6 文件复跑 | 同上（清代理 env 后） | **48 passed，EXIT=0** |
| 5 | budget 契约测试 | 既有 `backend/.venv` | **15 passed** |
| 6 | scheduler / unbounded / restart 集成测试 | 既有 `backend/.venv` | **17 passed** |
| 7 | `npx vitest run src/components/chat/index.test.tsx -t "switching sessions"` | 沙盒 | **NOT RUN / exit 1**（vite 配置加载期 `spawn EPERM`） |

> 环境坑（已记录，非代码缺陷）：①`uv sync --locked` 在受限沙盒因 uv 缓存 ACL 失败（`拒绝访问 os error 5`），用 `UV_CACHE_DIR=backend\.artifacts\uv-cache` 修复；②`host` 层测试首跑 3 FAILED 实为代理 env 污染（`NO_PROXY` 含 `[::1]` → `httpx.InvalidURL: Invalid port: ':1]'`），清空代理变量后 48 passed；③`.pytest_cache` WinError 5 用 `-p no:cacheprovider` 规避。

### G.2 T01–T20 覆盖表

全部并发判定用 `asyncio.Event` / `asyncio.Barrier` 取证"多个 Run 在同一时间段未完成且能独立推进"，**未使用耗时对比**。

| ID | 场景 | 结果 | 证据要点 |
|---|---|---|---|
| T01 | 两个 Session 同时调用模型 | **PASS** | Event 门控两 Run 同时 in-flight 且 `not done()` |
| T02 | A 等慢工具，B 正常问答 | **PASS** | A 阻塞时 B 已 SUCCEEDED |
| T03 | A 耗尽工具额度，B 额度不变 | **PASS** | A `used_tool_calls=1 / remaining=0`，第二提案 `tool.failed{rejected,budget_exhausted}`；B `0 / succeeded`。**语义订正**：超预算提案交回模型收尾（`engine.py:7046-7064`），A 仍 succeeded，额度未突破 |
| T04 | A 被取消，B 继续 | **PASS** | A→CANCELLED，B→SUCCEEDED |
| T05 | A 模型调用失败，B 不被连坐 | **PASS** | A `FAILED/model_error`，B 正常 |
| T06 | A 等审批，B 不受阻塞 | **PASS** | A `WAITING_APPROVAL` 时 B SUCCEEDED；A 后经 approve+resume 成功 |
| T07 | A 压缩上下文，B 上下文独立 | **PASS** | A `context_summary≠None`、`used_model_calls=2`；B `summary=None`；消息文本不串 |
| T08 | A/B 使用不同模型及思考强度 | **PARTIAL** | per-Run reasoning **不串**（HIGH→high / OFF→DISABLED）；**per-Run 模型不可测**——Runtime 单 `ModelGateway` |
| T09 | 多 Run 同时写 Journal | **PASS** | 临时 SQLite 4 Run 并发：per-run sequence 1..N、event_id 全局唯一、重开 durable |
| T10 | A 重试建新 Run，B 不受影响 | **PASS** | 新 run_id，旧 run 仍 FAILED |
| T11 | 断开会话事件流 | **PASS** | `accept_run` 返回后 Run 仍 RUNNING → Journal 最终 SUCCEEDED；`service.py:551,593,595-597` |
| T12 | 恢复 A 的 Checkpoint 不读 B 状态 | **PASS** | checkpoint 按 run_id 绑定 |
| T13 | 多 Run 同时调 MCP，请求响应正确关联 | **NOT RUN** | 无 fake JSON-RPC transport（`provider.py:534-536` 依赖未安装的 httpx2/mcp SDK）；契约 `_FakeSession` 绕过编解码层 |
| T14 | 同 Session 两 Run | **PASS** | `SessionBusy` / 409 `run_busy`（另见 `test_batch03_sessions.py:120`、`test_model_host_p1.py:120`） |
| T15 | 多 Run 并发结束无泄漏 | **PASS** | 8 Run 结束后 task 数回基线、`_tokens`/`_holders` 空 |
| T16 | 交互式 Run 与后台 Task 并发 | **NOT RUN** | `run_task` 需 `TaskQueryDispatcher` 预留 + `TaskInputReader` + 精确 Profile（`engine.py:623-655`），Core 层无轻量装配；`test_unified_runtime.py:124` 仅顺序覆盖 |
| T17 | 两用户同时执行 Run | **PASS** | 两 principal/tenant 并发，invocation 身份四元组不交叉、私有文本不串 |
| T18 | 2/4/8/16 Run 并发 | **PASS** | `asyncio.Barrier(parties)`，断言 `model.max_in_flight == parties`；journal 连续、无泄漏 |
| T19 | 达到并发上限 | **UNSUPPORTED** | 交互层无全局上限（`sqlite.py:1474-1520` 仅 per-session 单槽）；仅 task-run dispatch 有 `max_active_runs=4`（`dispatch.py:60,134-135`） |
| T20 | 共享 Provider 限流错误 | **PASS** | A `FAILED/provider_rate_limited`，B 继续 SUCCEEDED（provider 自身退避未测） |

**统计（P1 订正）**：PASS 16（T01–T07、T09–T12、T14、T15、T17、T18、T20）、PARTIAL 1（T08）、NOT RUN 2（T13、T16）、UNSUPPORTED 1（T19）。原统计把 T08 误并入“T01–T12”的 PASS 区间并写成 PASS 17，且混用“部分/未验证/缺失”非标准标签；现统一为 PASS / PARTIAL / NOT RUN / UNSUPPORTED。T13、T16 是当前测试设施缺失导致的 NOT RUN（具备实现能力，缺 fake JSON-RPC transport 与 Core 层 task-run 装配）；T19 是能力确实不存在（交互层无全局并发上限），因此记为 UNSUPPORTED 而非“未测”。

### G.3 现有测试覆盖（已存在于仓库，本轮复跑）

- `tests/harness/acceptance/test_batch03_sessions.py`：不同 Session 并发无历史泄漏、同 Session busy。
- `tests/backend/integration/test_http_agent_api.py`：SSE 断连不取消已接纳 Run。
- `tests/harness/core/test_model_concurrency_p0.py`、`test_model_host_p1.py`：模型层并发/错误路径。
- `tests/harness/core/test_batch06_approval.py`：审批等待不阻塞。
- `tests/harness/host/test_task_query_dispatch.py`：task-run `max_active_runs=4` 准入。
- `tests/harness/core/test_core_v2_scheduler_scope.py`：调度 scope 语义。
- `tests/harness/core/test_unified_runtime.py`：统一 Runtime 装配（仅顺序）。

### G.4 未验证场景与局限（必须如实记录）

1. **前端未运行**：所有前端结论为代码级证据【C】，无浏览器实测。沙盒无法启动 vite（`spawn EPERM`）。
2. **T13 / T16 未验证**：缺少 fake JSON-RPC transport 与 Core 层轻量 task-run 装配，未伪造通过。
3. **T19 缺失**：交互层确实没有全局并发上限，这不是"测试没写"，而是能力不存在。
4. **T08 部分**：per-Run 模型不可测——Runtime 只持有单个 `ModelGateway`，模型差异通过 ContextVar target 在调用期注入（`model_injection.py:164-177`），单测难以在 Core 层直接断言"两个不同 endpoint 并发"。
5. **跨进程并发未测**：架构明确不承诺（`ARCHITECTURE.md:84,88`、ADR-0001 D03/未裁决表）。本轮所有结论仅覆盖单进程单事件循环。
6. **性能量化基于静态推断 + 微基准**：`2.03ms/commit`、`O(终态 Run 数)` 次写事务/轮询是实测提交耗时 × 静态调用次数的推算，**未做端到端写事务计数**。真实 Run 的 state/event/checkpoint 体积（24/30KiB）与 2000 事件规模属估计。
7. **补测脚本位置**：`backend/.artifacts/multirun-audit/test_c8_concurrency.py`，位于 `.artifacts` 下，**不进 CI**，作为审计证据而非常驻回归；若要常驻，建议迁入 `backend/tests/harness/core/`（本轮按"不提交业务代码修改"约束未迁）。
8. **未跑完整门禁**：`scripts/check.py`、Ruff、mypy 未运行（与并发审计无直接关系，且沙盒 uv 受限）。

---

## H. 最小改造路径

### H.1 分层责任判定（现状 vs 目标）

| 层 | 目标责任 | 现状 | 差距 |
|---|---|---|---|
| **Harness Core** | 独立 Run 执行语义：ExecutionContext、Run State、Context Construction、Model/Tool Loop、Run Budget、Journal、Checkpoint、Cancellation、Recovery | **已基本达成**：per-Run 状态完全隔离、预算独立、Journal per-run、取消 per-run、恢复三重绑定 | 2 处小改：child 取消令牌派生、tool scheduler scope 收窄 |
| **Host / Application** | Run 注册与生命周期、Session 关联、并发准入、活跃数限制、后台执行、全局资源协调 | Run 注册/关联/后台执行**已达成**；并发准入只有 per-session；全局上限缺失 | P1-1（读路径去写）、P2-2（全局上限）、P2-4（cursor） |
| **Infrastructure** | Provider 连接池、Rate Limit、MCP Transport、Storage、共享资源并发安全 | 共享 `httpx.AsyncClient` 已具备；MCP per-call 短连接安全；存储隔离正确但**同步 fsync 阻塞事件循环**；**无 Rate Limit** | P1-4（DB 移出事件循环）、P2-3（busy_timeout/重试）、P3-5（429 退避） |
| **Business / Personal Service** | 业务数据一致性、共享记忆访问策略、写冲突处理、后台 Personal Task 触发 | 乐观版本 + 幂等键 + 写事务，冲突得 `VersionConflict` 而非静默覆盖【C】 | 无阻塞差距 |
| **Frontend** | 多 Session 执行状态展示、独立事件订阅、Run 状态投影、指定 Run 的取消/重试/恢复交互 | 单实例单 `activeRun` 状态模型 | **P1-2 的主要工作量在此** |

### H.2 分阶段建议（按"投入产出比"排序）

#### 阶段 0 —— 立即可做，零架构风险（1–2 天）

| 项 | 动作 | 层 | 为什么先做 |
|---|---|---|---|
| 0-1 | `_repair_session_state` 从 `list_runs` 热路径摘除，改为启动/显式修复入口调用或加进程内"已修复"标记 | Application | 直接消除 P1-1 的写放大，收益最大、改动最小、不动 Core |
| 0-2 | SSE 循环内不再调全量 `list_runs`，只取本 run 的 view | API/Application | 同上，减少每轮询的 O(Run 数) 查询 |
| 0-3 | `admission.complete` 对"槽位已释放且状态未变"短路 | Application | 同一批写事务的最后一块 |
| 0-4 | 契约行号订正：断连承诺在 `CONTRACTS.md:382`（原则 `:53`），不是 `:309` | 文档 | 避免后续审计/实现引用错误 |

#### 阶段 1 —— 并发可靠性必要修复（3–5 天）

| 项 | 动作 | 层 |
|---|---|---|
| 1-1 | child run 使用派生 `CancellationToken`：父取消向子传播，子取消不回传 | **Core**（唯一必要的 Core 生命周期修复） |
| 1-2 | `scheduler_scope_key` 从 `workspace:{owner}` 收窄为 `session:{session_id}`（或按 Capability 声明的资源域），并让 `_MAX_ACTIVE_TOOLS` 成为可配置 | Core 参数 + Host 策略 |
| 1-3 | `commit` 移入专用单写者线程（`asyncio.to_thread` + 串行信号量），fsync 不再阻塞事件循环 | Infrastructure |
| 1-4 | 显式设置 `PRAGMA busy_timeout`；`JournalConflict` 增加有界重试（仅限 CAS 冲突，不重试未知副作用） | Infrastructure |
| 1-5 | 增加全局活跃 Run 上限 + 明确超限策略（拒绝 429/503 或排队），并在 API 返回明确错误码 | Host |

#### 阶段 2 —— 产品并行体验（前端为主，1–2 周）

| 项 | 动作 | 层 |
|---|---|---|
| 2-1 | `ChatPage` 状态 Map 化：`messages`/`activeRun`/`activities` 按 `sessionId` 分区（可复用现成但未启用的 `useChatStore.ts` per-session Map） | Frontend |
| 2-2 | 每 Session 独立 `AbortController`；切会话只切"当前视图"，不 abort 其他会话的订阅 | Frontend |
| 2-3 | 侧栏显示每 Session 运行态（running/waiting/approval 徽标） | Frontend + API（需 P2-9 端点） |
| 2-4 | 取消/审批/回答/恢复按 `(sessionId, runId)` 而非 `activeRunRef.current` | Frontend |
| 2-5 | 前端按 run_id 缓存已接收 delta，切回时 `after=last_sequence` 增量补拉（而非 `after=0` 全量重放） | Frontend |

#### 阶段 3 —— 规模化才需要（暂不做）

- 跨进程 Worker / lease / fencing：**当前架构明确不承诺**，引入前须先有 fencing、取消传播、抢占恢复测试（ADR-0001「未裁决」表）。
- 会话内多 Run 并发：需先完成 P2-8（compaction 摘要 per-run 视图）与 `freeze_history` 语义重审。
- 供应商 RPM/TPM 全局配额与退避：属 Infrastructure，与 Core 预算严格分离。
- 事件表生命周期（`purge_run` 接线）、审计级可观测性。

### H.3 明确**不需要**修改的部分

- `ContextBuilder` / `EventProjector` / `LoopEngine` / `ToolRegistry` 的共享方式——已由 `frozen`/纯函数/启动期不可变性保证。
- per-Run 索引与 Journal schema（`(run_id, sequence)`、checkpoint 三重绑定）——已正确。
- 预算模型的形状（frozen 模板 + per-run tracker + snapshot 持久化 + continuity 校验）——已正确。
- 审批四重绑定与 CAS——已正确，无需加强。
- 准入的 per-session 单槽语义——**契约既定**，不是缺陷。
- 模型的 ContextVar target/credential 机制——per-call 作用域正确。
- MCP per-call 短连接——无共享 id 空间，正确。
- 断连不取消 Run 的语义——实现与契约一致，保留。

### H.4 "哪些必须解决" vs "哪些属于未来"

| 必须解决（当前就影响可用性/可靠性） | 可延后（规模化才成问题） |
|---|---|
| P1-1 SSE 读路径写放大 | 跨进程 Worker / fencing |
| P1-2 前端单实例状态模型（决定产品能否叫"多会话并发"） | 会话内多 Run 并发 |
| P1-3 父子取消令牌共享（语义正确性） | 全局供应商配额与智能调度 |
| P1-4 同步 fsync 阻塞事件循环 | 事件表 TTL / 归档 |
| P2-2 全局活跃 Run 上限 | 公平性/优先级调度 |
| P2-3 `busy_timeout` + CAS 重试 | 分布式 Journal |
| P2-5 unbounded Run 无 deadline | 多租户限额体系 |

### H.5 结论性判断

> **不需要重写 Core。** 现有单进程异步架构在**执行语义层已经满足多 Session 并发的全部必要条件**：状态隔离、预算独立、Journal 分区、取消分区、故障不连坐，均已由代码与 20 条确定性用例证明。距离成熟 Agent 产品的多任务并发体验，实际差距集中在三处、且都不在 Core 的执行模型里：
>
> 1. **读路径在做写**（Application，P1-1）——收益最大、改动最小；
> 2. **单事件循环被同步 fsync 切碎**（Infrastructure，P1-4）——需要把提交移出事件循环；
> 3. **前端只有一份会话状态**（Frontend，P1-2）——需要 Map 化 + 会话级运行态 + 按 run_id 的取消。
>
> 引入 Redis / Celery / Kafka / 分布式 Worker / 多进程架构**在本轮全部证据下没有被需要的理由**：单进程内的瓶颈是事件循环阻塞与前端状态模型，两者都不是分布式系统能解决的问题。

---

## 附录 A：关键文件索引

| 关注点 | 文件 | 关键行 |
|---|---|---|
| Runtime 单例构造 | `backend/src/otakuneko_backend/browser_agent.py` | 403、462-489、531-541、548-556 |
| Runtime per-Run 状态 | `backend/src/harness_core/runtime/engine.py` | 357-401、531、536-537、579/603、652-653、666、813-886、836-845、856、897-900、8275-8310、3872-3884、3898-3909、7046-7064 |
| 同 Run 执行锁 | `backend/src/harness_core/runtime/ownership.py` | 43-82 |
| 准入 | `backend/src/harness_core/runtime/admission.py` / `backend/src/harness_adapters/state/sqlite.py` | 58-111、160-177 / 1420-1563 |
| 工具调度器 | `backend/src/harness_core/tools/scheduler.py` | 18、57-61、143-155 |
| 工具幂等 | `backend/src/harness_core/tools/idempotency.py` | 8 |
| ContextBuilder | `backend/src/harness_core/context/builder.py` | 169-186、188、232-282、283 |
| 预算契约与跟踪 | `backend/src/harness_core/contracts/execution.py` / `runtime/budget.py` | 562-590、817 / 21-140 |
| 提交与 CAS | `backend/src/harness_core/state/commit.py` | 41、86-92、94、99-108 |
| Checkpoint | `backend/src/harness_core/state/checkpoint.py` / `harness_adapters/state/schema.py` | 69-74、153、162-191 / 62-79、218-224 |
| Journal SQLite | `backend/src/harness_adapters/state/sqlite.py` | 141、156-165、496-511、513-590、824-829、894-910、1022、1719-1748 |
| 审批策略 | `backend/src/harness_core/policy/approval.py` | 76-158 |
| 投影器 | `backend/src/harness_core/events/projector.py` | 39 |
| SessionService | `backend/src/harness_application/sessions/service.py` | 160、163-215、229-241、376-396、451-457、551-558、593-597、1480-1517、1519-1535、1892-1928、1930-1972、2056-2099、2172-2213、2263-2304、2306-2334 |
| 身份与调度域 | `backend/src/harness_application/identity.py` | 76-101 |
| HTTP agent API | `backend/src/otakuneko_backend/agent_http_api.py` | 280-291、310-363、576-619、663-699、703-734、882 |
| 模型注入 | `backend/src/harness_host/model_injection.py` | 112-192 |
| 模型 target/credential | `backend/src/harness_adapters/model/targets.py` / `credentials.py` | 175-198 / 14-36 |
| 前端 ChatPage | `frontend/src/components/chat/index.tsx` | 541、544-549、564、573、962-977、1034-1040、1697、1712-1727 |
| 前端 SSE 客户端 | `frontend/src/services/agent/client.ts` | 485、531、546-553 |
| supervisor | `backend/src/harness_core/runtime/supervision.py` | 230-276、326-335、423-483、688-699 |

## 附录 B：审计产物

- `.artifacts/multirun-audit/lead-verification.md` — Lead 自证（§1–§12）
- `.artifacts/multirun-audit/C1-C2-runtime.md` — C1/C2/D 轨
- `.artifacts/multirun-audit/C4-C6-persistence.md` + `C4-C6-sqlite-probe.py/.log` — C4/C6 轨（含 SQLite 实测）
- `.artifacts/multirun-audit/C3-C5-budget-tools.md` — C3/C5 轨（含预算矩阵）
- `.artifacts/multirun-audit/C7-api-frontend.md` — C7 轨
- `backend/.artifacts/multirun-audit/C8-tests.md` + `test_c8_concurrency.py` — C8 轨（T01–T20 补测）

**本轮未修改任何业务代码、Schema、预算配置或依赖。**
