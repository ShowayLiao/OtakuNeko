# 全局事件、运行状态与通知基础设施架构审计

状态：**只读架构审计完成**。本轮未修改业务代码、未新增依赖、未实施重构；报告中的修改建议均为设计提案。
审计对象：`.` 当前工作区（含未提交改动），基线提交 `6493055`。
证据约定：**事实**＝本次直接读到的代码；**推断**＝由代码推导但未实测；**未确认**＝本轮无法证实。性能数字凡引自 `docs/reports/` 的均标注「非本次实测」。
NOT RUN：`pytest`、`vitest`、Playwright E2E、真实浏览器多标签联调、任何性能实测。本报告的所有"通过/失败"判断均来自代码与既有报告，而非本轮执行结果。

---

## 0. 结论摘要（TL;DR）

1. **用户主诉（会话 A 后台完成、侧栏 Spinner 不消失）不是单点 bug，而是"后端缺跨 Session 完成通道 + 前端唯一兜底只增不删"的结构性结果。** 后端全仓只有 **1 个 SSE 端点**，且是 **per-Run**（`backend/src/otakuneko_backend/agent_http_api.py:689-727`、路由 `:920-969`）；前端全局只有 **1 个 watcher 槽位**（`frontend/src/components/chat/index.tsx:597`），切换 Session 会 `abort()` 它（`:1121-1125`）。
2. **三个直接根因互相独立、缺一不可**：R1 切换即中止唯一 watcher（`index.tsx:1121-1125`）+ 事件回调二次守卫 `isCurrentOperation`（`:745-752`、`:822-823`、`:846-849`）；R2 唯一全局兜底 10 s 轮询只 `upsert` 不做事后对账（`:693-728`），而后端 `/runs/active` 只返回未终态 Run（`backend/src/harness_application/sessions/service.py:1550-1587`）；R3 侧栏唯一数据源是 store 投影（`index.tsx:615-633`），切出时被写死为切换瞬间的 `running`（`:1096-1105`），此后无任何路径改写它。
3. **权威链清晰且健壮**：`RunStatus` 12 态、4 终态（`backend/src/harness_core/contracts/execution.py:95-112`）；状态迁移只在 `AgentRuntime._advance` 一处守卫并提交（`backend/src/harness_core/runtime/engine.py:8116-8190`）；终态状态、终态事件、`RunResult`、checkpoint 在**同一个 `BEGIN IMMEDIATE` 事务**内落库（`backend/src/harness_adapters/state/sqlite.py:589-609`、`:743-828`），并由 Journal 契约强制校验一致（`backend/src/harness_core/contracts/journal.py:288-299`）。**DB 层不存在"状态已写、事件未写"的窗口**。
4. **真正的窗口在"投递"侧**：commit 之后没有任何发布钩子（`RunJournalPort` 无 subscribe；`engine.py:8189-8190` 只更新内存），SSE 只能每 0.25 s 轮询 Journal 才发现新事件（`agent_http_api.py:328-392`）；前端断流后 250 ms 退避重连（`frontend/src/services/agent/client.ts:502`）。因此"持久化成功但事件未发布"在本系统里的准确表述是：**DB 一致，进程内无人知，投递 ≤250 ms+退避，窗口外则永久丢失（因为没有人再订阅该 Run）**。
5. **后端不存在可复用的全局事件总线/分发器/订阅表**。唯一跨 Run 的进程内回调是 `run_exit_notifier`（`backend/src/harness_host/composition.py:347-349` → `supervision.py:291-295`），它只 `set()` 一个 `asyncio.Event`、参数只有 `run_id`、无载荷、不持久化，**且生产 business host 根本没有装配它**（`backend/src/otakuneko_backend/browser_agent.py:556-564` 构造 `SessionService` 时未传 `run_exit_notifier`，其默认值 `None` 见 `service.py:183`、`:2602`）。
6. **事件模型不适合直接做全局通道**：`EventEnvelope` 不含 `session_id`/`owner`/全局序号（`events.py:142-184`）；`runtime_events` 主键 `(run_id, sequence)`（`backend/src/harness_adapters/state/schema.py:12-19`）且 `sequence` 由 Runtime 内存计数器生成（`engine.py:8192-8201`），**作用域是 Run 内，跨 Run 无全序**。任何"按用户增量订阅"都必须新增投影，不能复用该序号。
7. **可复用基础设施比预想的多**：per-Run SSE 骨架（断连判定/心跳/游标/终态补发）、`/runs/active` 的 owner 过滤、`personal_business_events` 的"全局 `AUTOINCREMENT` 游标 + `event_key` 幂等 + owner 增量读"范式（`backend/src/otakuneko_services/business_events.py:59-76,165-219`、`backend/src/otakuneko_infrastructure/repositories.py:1401-1469`）、Toast 宿主（`@lobehub/ui` 的 `ToastHost`，默认 5 s、悬停暂停、`limit=5`、`aria-live=polite`、6 个方位、Portal 到 body）、`ChatNavigationProvider` 的"注册回调"解耦模式（`frontend/src/features/ChatNavigation/index.tsx:41-47`）、sessionStorage 会话恢复（`frontend/src/components/chat/sessionResume.ts:6,16-33`）。
8. **推荐路线（不预设必须新增 SSE）**：第一阶段用**方案 D（对账/批量状态查询）**修好"后台终态不可见"这一当前缺陷——前端对账为必修、后端小改；第二阶段若需要"完成即通知"，再用**方案 B（Journal 同库同事务 outbox + 用户级轻量通知 SSE）**；**方案 A 不成立**（没有可复用的总线，"复用"等于从零实现）；**方案 C 不作为主方案**（连接与 DB 轮询成本随活跃 Run 线性增长，且前端订阅架构需大改）。
9. **`docs/reports/multi-run-P5-frontend-concurrency.md` 的部分结论与当前代码不符，应定性为"设计意图未落地 + 注释漂移"，不是本轮回归**：HEAD 提交 `6493055` 的 `index.tsx` 已存在单 watcher `abort()`（HEAD 版 `:840-841`），HEAD 的 `SessionPanel.tsx`（155 行）根本没有任何 `runStatuses`——侧栏运行状态是**当前未提交 WIP 新增的能力**。工作区注释 `index.tsx:610-611`"切换 Session 既不丢状态也不中止 Run"与同文件 `:1121-1125` 的实际行为直接矛盾。
10. **未读能力为零，且不能靠"定时隐藏 Spinner"绕过**：全 `frontend/src` 无 `unread|lastViewed|lastSeen|last_read` 等实现（唯一命中是无关文案）；后端也无 `last_viewed_at`。建议未读由**应用层维护**（后端投影 + 前端展示），客户端只做本标签页兜底；同时修复侧栏布局：固定右侧 24 px 状态轨道、状态不随 hover 消失、失败/取消要可见、长标题用 `min-width:0 + ellipsis`。

---

## 1. 当前架构与真实调用链

### 1.1 分层与组件职责（事实）

```
┌──────────────────────────── 前端（Next.js / React） ────────────────────────────┐
│ components/chat/index.tsx  ChatPage：单一 activeSession / activeRun / messages    │
│   ├── restoreSession()      切换会话：写回 store → 清空视图 → abort watcher        │
│   ├── watchRun()            每 Run 一条 fetch 流（全局单槽 watchControllerRef）     │
│   └── 10s 轮询 getActiveRuns()  → saveRunSnapshot()（只 upsert，不对账）           │
│ stores/useRunExecutionStore.ts  zustand，内存投影（sessions / runs 两个 Map）      │
│ components/chat/SessionPanel.tsx 侧栏：唯一读 runStatuses 的地方                   │
│ services/agent/client.ts     listSessions / getRunStatus / getActiveRuns / watchRun│
│ app/APPLayout.tsx            <LobeProvider> + <ToastHost />（@lobehub/ui）         │
└──────────────────────────────────────────────────────────────────────────────────┘
                     │ HTTPS + Cookie 会话（同源校验，拒绝 Bearer）
┌──────────────────────────── 后端（FastAPI，单进程） ────────────────────────────┐
│ otakuneko_backend/agent_http_api.py  /api/v2/agent/**（含唯一 SSE 端点）           │
│ harness_application/sessions/service.py  SessionService：准入/授权/查询/取消/恢复  │
│ harness_core/runtime/engine.py        AgentRuntime：唯一 Run 状态机（_advance）     │
│ harness_core/runtime/supervision.py   RunSupervisor（仅 harness_host 装配）        │
│ harness_adapters/state/sqlite.py      SQLiteRunJournal：单写线程 + WAL + FULL       │
│ otakuneko_backend/browser_agent.py    生产 Host 组装（无 Supervisor / 无 run_exit）  │
└──────────────────────────────────────────────────────────────────────────────────┘
                     │
        ┌────────────┴────────────┬─────────────────────┐
   run-journal.sqlite3    session-transcript.sqlite3   config/业务库（可 PostgreSQL）
   （Run 权威）            （会话消息事实）              （身份/业务事实）
```

三层存储**互不共享事务**（`browser_agent.py:409-414`）。Run 状态与 Run 事件在 journal 库内原子；assistant 文本在 transcript 库，于终态提交**之后**写入（`service.py:2294-2309`）。

### 1.2 状态权威：Runtime + Journal

- **状态机**：`RunStatus` 12 值（`contracts/execution.py:95-107`），终态集合 `{succeeded, failed, cancelled, timed_out}`（`:110-112`）；允许迁移表 `_RUN_TRANSITIONS`（`:126-174`），守卫函数 `validate_run_transition` 只在 `AgentRuntime._advance` 内被调用（`engine.py:8116-8190`）。
- **唯一提交漏斗**：`_advance` → `journal.commit(...)` → `SQLiteRunJournal._sync_commit`：`BEGIN IMMEDIATE` → `runs` UPSERT（带 `expected_state_version` CAS）→ `runtime_events` INSERT（`sequence` 递增）→ steps / invocation intents / results → 终态时 `run_results` + `final_answer` → `checkpoints` UPSERT → `COMMIT`（`sqlite.py:589-609`、`:743-828`）。
- **契约强约束**：终态 `new_state` 必须携带匹配的 `RunResult`，且 `run_result` 必须与终态 `new_state` 在同一 commit、状态一致（`contracts/journal.py:288-299`）。
- **内存严格滞后于 durable**：`commit` 返回 `CommitResult(last_durable_sequence)` 之后 Runtime 才更新内存 `session.state`（`engine.py:8189-8190`），没有乐观写。
- **Journal 物理约束**：单写线程 `SyncStoreExecutor("journal", retry_on_busy=True)`（`sqlite.py:168`），`foreign_keys=ON, journal_mode=WAL, synchronous=FULL`（`:180-190`）。

**权威 vs 投影（事实）**

| 层 | 位置 | 权威性 |
|---|---|---|
| `runs` / `runtime_events` / `run_results` / `checkpoints` | journal 库 | **唯一 durable 权威** |
| `_tasks` / `_run_slots` / `_run_locks` / `_progress` | `SessionService` 进程内存（`service.py:170-226`） | 投影，重启即失 |
| `session_slots(tenant, principal, session) -> active_run_id` | journal 库（`schema.py:62-68`） | 准入级"会话活跃 Run 单指针"，Run 终态即删除（`sqlite.py:2063`、`:2070`、`:2130-2136`） |
| transcript（`application_sessions` / `transcript_entries`） | transcript 库 | 会话消息事实，**不是 Run 状态权威** |
| `journal_leases` | journal 库 | 跨进程执行权（仅 harness_host 使用） |
| `/runs/active`、`/runs/{id}`、SSE 帧 | 读路径 | 每次重读 Journal 的投影 |
| 前端 zustand store | 浏览器内存（无 persist） | 客户端投影，与后端无 `state_version` 仲裁 |

### 1.3 事件发布与消费链路

**写**（事实）：事件对象只由 `EventProjector` 构造（`harness_core/events/projector.py`），敏感字段在构造期被拒（`contracts/events.py:42-102`）；`_stamp()` 赋予 Run 内自增序号（`engine.py:8192-8201`）；除 `_advance` 外没有第二条 durable 事件写路径。

**读**（事实）：全仓读者只有四处——

| 读者 | 代码 | 游标 |
|---|---|---|
| SSE 流 | `agent_http_api.py:345-351` | `after` = 已见最大 `sequence`；SSE `id:` 即 sequence；单页 200 条 |
| Control API JSON 分页 | `harness_host/control_api.py:192-216,455-477` | `after` + `limit ≤ 64` |
| Task Run 恢复 | `service.py:847-914` | **无游标，倒序全量扫**（读放大点） |
| `get_run_status` / `get_run_view` | `service.py:1618-1636` | 不读事件，只 `load_run` + admission |

**ephemeral 走另一条路**：`_progress_sink` 只把文本增量塞进内存有界 `deque`（`service.py:2436-2462`），`_SafeProgressPublisher` 有界队列满即丢最旧（`engine.py:296-341`），SSE 以无 `id:` 帧发出（`agent_http_api.py:372-381`）——可丢、不落库、重启即失。

### 1.4 SSE 唯一端点与连接语义（事实）

`GET /api/v2/agent/sessions/{session_id}/runs/{run_id}/events`（`agent_http_api.py:689-727`、路由 `:942-945`）。

- **连接作用域＝Run**：URL 同时携带 `session_id` + `run_id`；没有按用户/按实例/按 Session 的长连接，也没有连接注册表。
- **服务端实现是轮询**：每 0.25 s 一轮，检查 `request.is_disconnected()`（`:340`）→ 每轮重新解析身份（`:343`）→ `list_events(after=last_sequence, limit=200)`（`:345-351`，满页继续、不 sleep）→ `list_progress`（`:372-381`）→ `get_run_view`（`:382`）→ 终态且 `last_sequence < state.last_durable_sequence` 时继续补发（`:385-389`）→ 否则 `: keep-alive` + `asyncio.sleep(0.25)`（`:391-392`）。
- **游标**：`Last-Event-ID` 与 `?after=` 二选一且必须一致，非十进制或冲突 → 400 `invalid_cursor`（`:697-704`）；终态补发有专门测试（`tests/backend/integration/test_http_agent_api.py:582-659`）。
- **断连不影响执行**：生成器退出不触碰 Runtime；测试 `test_sse_stream_disconnect_is_safe_and_does_not_cancel_accepted_run`（同文件 `:689-738`）证明。取消是另一个 `POST .../cancel` 命令（`service.py:1374-1416`）。
- **身份每轮重校验**：cookie 吊销后 ≤250 ms 内流终止（测试 `:741-789`，断言 `identity_calls == 2`）。
- **响应头**：`Cache-Control: no-store`、`X-Accel-Buffering: no`（`:715-726`）。

### 1.5 前端运行状态链路（事实）

**全局单槽 watcher**：`watchControllerRef`（`index.tsx:597`）只保存一条流的 controller；`watchGenerationRef` 用于让旧流回调失效。

**`watchRun` 的准入**：入口 `const operation={identity,sessionId,runId}; if(!isCurrentOperation(operation)) return;`（`index.tsx:822-823`），而 `isCurrentOperation` 要求 `activeSessionRef.current === sessionId`（`:745-752`）——**即使不 abort，非当前会话的 Run 也建立不了订阅**。

**切换会话 `restoreSession`**（`:1082-1238`）：

1. 把 outgoing 会话的消息与 Run 快照写回 store（`:1091-1106`），其中 Run 状态用的是**切换瞬间**的 `outgoingRun.status`；
2. `activeSessionRef` 切换到新会话（`:1112-1113`），清空 `activeRun`/`messages`/活动时间线（`:1114-1117`）；
3. **`watchControllerRef.current?.abort()` + 置空 + `watchGenerationRef += 1` + 中止所有 replay controller**（`:1121-1125`）；
4. `loadTranscript` 拉 transcript（`:1142`），再对**最后一条 transcript 对应的 Run** `getRunStatus`（`:1153`），拿到后 `updateActiveRun`（`:1166`）；
5. 该 Run 终态 → `replayRunActivities`；非终态 → `watchRun(..., afterSequence=0)`（`:1199-1205`）。

**侧栏状态来源**：`sessionRunStatuses`（`:615-633`）遍历 `cachedSessions`（store 的 session 视图），每个 session 取 `view.activeRunId` → `cachedRuns.get(activeRunId)` → 非终态才放入 Map；再把"当前 activeRun"也并入。该 Map 经 `index.tsx:2219`/`:2348` 传给两处 `SessionPanel`。

**唯一全局兜底**：10 s 轮询（`:693-728`），只对返回的 active runs 调 `saveRunSnapshot`（`:709-716`），**没有"本轮缺失即终态"的分支、没有 `getRunStatus` 补查、没有 `finishRun` 清理**。

**store 投影**（`frontend/src/stores/useRunExecutionStore.ts`，426 行，zustand，无 persist）：`sessions: Map<sessionId, SessionViewState>`、`runs: Map<runId, RunExecutionState>`；`activeRunFor` 读 `session.activeRunId`；`saveRunSnapshot`（`:236-274`）是唯一 upsert 入口，收到终态就把 `activeRunId` 置 `null`（`:270`）；带 `activeRunId===runId` 校验的 `finishRun`（`:329-346`）**在 ChatPage 中零调用**；`applyDurableEvent` 丢弃终态后事件与过期 sequence（`:276-291`）；`registerSubscription` 保证同 Run 单订阅（`:356-367`）；`clearIdentityScope` 清空三 Map（`:388`）。

### 1.6 端到端时序

**正常前台路径（事实）**

```
POST /runs → SessionService._run（准入）→ asyncio.create_task(_execute)
  → _commands.create → AgentRuntime.run → Loop
      → _advance → journal.commit（状态+durable 事件同事务）
  → 前端 watchRun 的 fetch 流每 0.25s 读到新事件 → updateActiveRun → saveRunSnapshot
终态：_finish(CANCELLED/SUCCEEDED/...）→ journal.commit(终态事件+RunResult)
  → SSE 补发至 last_durable_sequence 后 return
  → 前端 onStatus → updateActiveRun(终态) → saveRunSnapshot → activeRunId=null
  → sessionRunStatuses 不再包含该 session → 侧栏图标消失
  → transcript 随后写入（另库）→ loadTranscript 拉到最终文本
```

**后台会话 Bug 路径（事实，逐步对应代码）**

```
t0 用户在 A 有运行中的 Run；切到 B
t1 handleSwitchSession → restoreSession(B)（index.tsx:1426-1453 → :1082）
t2 :1096-1105 把 A 的 run 以 running 写回 store（activeRunId=A.run）
t3 :1112-1113 activeSessionRef=B
t4 :1121-1125 abort A 的 SSE；A 从此再无订阅者
t5 A 在后台完成 → journal 提交终态 → 无人读
t6 10s 轮询 getActiveRuns()：后端只返回未终态 Run（service.py:1550-1587），A 已消失
t7 轮询循环体不执行 → store 中 A 的记录仍是 running
t8 sessionRunStatuses（index.tsx:615-633）仍返回 A→running
t9 SessionPanel（:111 → :133-143）渲染 <Loader2 class="animate-spin"> —— 永久转圈
t10 用户重新进入 A → restoreSession(A) → :1153 getRunStatus → :1166 updateActiveRun
t11 → saveRunSnapshot 收到终态 → store:270 activeRunId=null → :620 过滤掉 → 图标消失
```

> 结论：**Spinner 不是"没停下来"，而是"没有任何代码在 A 终态时改写 A 的投影"。** 重新进入会话是当前唯一的收敛路径。

---

## 2. 根因分析：后台会话完成后侧栏仍转圈

### 2.1 R1：会话切换主动中止唯一 watcher，且事件回调二次阻断

```ts
// frontend/src/components/chat/index.tsx:1121-1125（restoreSession 内）
watchControllerRef.current?.abort();
watchControllerRef.current = null;
watchGenerationRef.current += 1;
for (const controller of replayControllersRef.current) controller.abort();
replayControllersRef.current.clear();
```

```ts
// index.tsx:745-752
const isCurrentOperation = useCallback(
  (operation: SessionOperation) =>
    isCurrentIdentity(operation.identity) &&
    activeSessionRef.current === operation.sessionId &&
    (operation.runId === undefined || activeRunRef.current?.run_id === operation.runId),
  [isCurrentIdentity],
);
```

```ts
// index.tsx:822-823（watchRun 入口）
const operation = { identity, sessionId, runId };
if (!isCurrentOperation(operation)) return;
```

`watchControllerRef` 是**单例**（`:597`），因此"同一时刻只允许一个后台 Run 有订阅"；`isCurrentOperation` 把订阅资格与"当前选中会话"绑定，即使不 abort，后台 Run 的事件也会在 `:863` 的首行守卫被丢弃。

### 2.2 R2：唯一全局兜底只增不删，后端又只返回未终态集合

```ts
// index.tsx:703-716
const activeRuns = await agentClient.getActiveRuns({ signal: identity.controller.signal });
if (disposed || !isCurrentIdentity(identity)) return;
const store = useRunExecutionStore.getState();
for (const run of activeRuns) {
  store.saveRunSnapshot({
    runId: run.run_id, sessionId: run.session_id,
    status: toRunExecutionStatus(run.status),
    durableSequence: run.last_durable_sequence ?? 0,
  });
}
```

后端语义（事实）：`list_active_runs` 遍历 `journal.list_unfinished_runs()`（`sqlite.py:2233-2246`，SQL 条件 `status NOT IN (终态)`），逐 Run `owner_for_run` + `get_admission`，再按 `owner_ref`/`tenant_id` 过滤（`service.py:1550-1587`），`/api/v2/agent/runs/active` 直接返回该集合（`agent_http_api.py:730-753`）。

→ **终态 Run 的"消失"没有被当作"完成"处理**。这是"只增不删"与"只给活跃"两个正确设计叠加出的错误：对"实时活跃集合"没问题，对"状态投影对账"缺了一次反向推断。

### 2.3 R3：侧栏唯一数据源是冻结的 store 投影

```ts
// index.jsx 615-633
for (const [sessionId, view] of cachedSessions) {
  if (!view.activeRunId) continue;
  const run = cachedRuns.get(view.activeRunId);
  if (!run || RUN_EXECUTION_TERMINAL_STATUSES.has(run.status)) continue;
  statuses.set(sessionId, run.status);
}
```

侧栏不读后端、不读 transcript、不读 `activeRuns` 响应——只读 store。而 store 里 A 的记录在 `:1096-1105` 被写死为 `running`，之后 R1 切断了唯一能改写它的通道，R2 的兜底又对"已消失"无动作。

### 2.4 完整调用链（可直接引用）

| 阶段 | 代码位置 | 行为 |
|---|---|---|
| 触发 | `frontend/src/components/chat/index.tsx:1426-1453` `handleSwitchSession` | 用户点击侧栏另一切换 |
| 切换 | `index.tsx:1082` `restoreSession` | 进入恢复流程 |
| 写回 | `index.tsx:1096-1105` → `useRunExecutionStore.ts:236-274` `saveRunSnapshot` | A 的投影被固化为 `running` |
| 改指针 | `index.tsx:1112-1113` | `activeSessionRef` = B |
| 断订阅 | `index.tsx:1121-1125` + `useRunExecutionStore.ts:356-367` | A 的 watcher abort，subscription 清理 |
| 后台完成 | `engine.py:7897-8036` `_finish` → `sqlite.py:589-609` | 终态 durable，无人通知 |
| 轮询 | `index.tsx:693-728` → `agent_http_api.py:730-753` → `service.py:1550-1587` | 只返回未终态 → A 不在结果中 |
| 渲染 | `index.tsx:615-633` → `SessionPanel.tsx:111`、`:133-143`、`:37-46` | `runStatus=running` → `<Loader2 size=16 className="animate-spin">` |
| 收敛 | `index.tsx:1153` `getRunStatus` → `:1166` `updateActiveRun` → `store:266-271` | 终态写入 → `activeRunId=null` → 图标消失 |

### 2.5 次生缺陷（同一条链上的其他真实问题）

| # | 缺陷 | 证据 | 影响 |
|---|---|---|---|
| D1 | `saveRunSnapshot` 收到任意终态就清 `session.activeRunId`，**不校验 runId 是否当前活跃** | `useRunExecutionStore.ts:266-271` | 同会话重试/Run 交错时，旧 Run 的终态会清掉新 Run 的指针 |
| D2 | 带正确校验的 `finishRun` 是**死代码**（ChatPage 零调用） | `useRunExecutionStore.ts:329-346`；`index.tsx` 无调用点 | "正确的聚合函数写着不用，错的在执行" |
| D3 | 轮询不携带 `state_version` 参与仲裁；store 无版本比较 | `index.tsx:709-716` | 乱序响应可能回退状态 |
| D4 | `toRunExecutionStatus` 把 `timed_out → failed`，但 `durableRunStatus` 不映射 `run.timed_out` | `index.tsx:55-68` | 超时 Run 的终态时间线可能不收敛 |
| D5 | 侧栏只渲染非终态（`runStatus` 为空即不渲染），`RUN_STATUS_LABELS` 中 succeeded/failed/cancelled 是死分支 | `SessionPanel.tsx:25-33,133-143` | 失败/取消无任何视觉状态 |
| D6 | hover 时 `.runStatus{opacity:0}`，同一 24 px 轨道换成删除按钮 | `SessionPanel.module.css:229-240` | 鼠标移上去 Spinner 消失（"Spinner 位置/颜色问题"的直接来源之一） |
| D7 | 7 种状态同色 `var(--ant-color-text-tertiary)` | `SessionPanel.module.css:200-206` | 无法区分运行中/等待审批 |
| D8 | 侧栏时间用 `created_at` 而非最后活动时间 | `index.tsx:100` | 长期会话排序/时间失真 |
| D9 | 身份切换与重连不触发 Run 对账 | `useConnectionStore.ts:51-54,126-127,180-211`；`APPLayout.tsx:62-79` 只刷特性快照 | `backend_restarted` 后侧栏状态可能长期错误 |
| D10 | 多标签页无同步（无 BroadcastChannel；store 无 persist） | `useRunExecutionStore.ts:145` 无 persist；全仓 grep 无 BroadcastChannel | 标签 A 的完成不会更新标签 B |

### 2.6 与既有报告的偏差（git 证据）

- `git show HEAD:frontend/src/components/chat/index.tsx` = **1862 行**，已含 `watchControllerRef`（HEAD `:448`）、`isCurrentOperation`（HEAD `:516`）、`if(!isCurrentOperation(operation)) return;`（HEAD `:609`）、`watchControllerRef.current?.abort()`（HEAD `:610`）、restoreSession 内 abort（HEAD `:840-841`）。
- `git show HEAD:frontend/src/components/chat/SessionPanel.tsx` = **155 行**，grep `runStatuses|RunStatusSpinner|Loader2` **零命中**。
- 工作区 `index.tsx` = 2368 行（`git diff --stat`：595 insertions / 127 deletions），`SessionPanel.tsx` = 202 行。

→ 因此：**侧栏运行状态是当前未提交 WIP**；"切换 Session 不中止后台 watcher"是 P5 的设计意图，但**从未在代码中落地**（HEAD 就 abort，工作区仍 abort）。P5 文档 §2.2/§2.3 的描述（"不再中止""12px 图标含 Clock/AlertCircle"）与两个版本都不符，应视为**文档漂移**，不是本轮引入的回归。工作区 `index.tsx:610-611` 的注释（"a Session switch neither loses the other Sessions' state nor aborts their Runs"）同样是**与实现矛盾的残留注释**，应删除或改写。

---

## 3. 现有可复用基础设施

审计结论：**可复用能力远比"从零建设"预期的多**。真正缺的不是传输技巧，而是"用户级 Run 事件投影"这一层数据。下表按"是否可直接复用"分类，均为本轮直接读到的代码。

### 3.1 后端

| # | 能力 | 位置 | 可用性 | 复用方式与限制 |
|---|---|---|---|---|
| B1 | per-Run SSE 生成器骨架（断连检测、0.25 s 心跳、游标解析、终态补发） | `backend/src/otakuneko_backend/agent_http_api.py:328-392` | **可直接复用骨架** | 用户级流可照抄循环结构；但查询必须换成"按 owner 的全局游标" |
| B2 | 每批重新解析身份的鉴权探针 | `agent_http_api.py:343`、`:707-713`；`backend/src/otakuneko_services/identity.py:187-228` | **可直接复用** | 身份在流生命周期内变化即中断；新流必须保持同一语义 |
| B3 | `Last-Event-ID` / `?after=` 游标校验与 `invalid_cursor` 语义 | `agent_http_api.py:697-704` | **可直接复用** | 冲突或非十进制 → 400，避免静默从头补发 |
| B4 | owner 级"未终态 Run"查询 | `backend/src/harness_application/sessions/service.py:1550-1587` | **可用但需改造** | 已是跨 Session 的 owner 过滤，但只返回未终态、且每 Run 一次 `owner_for_run`（N+1）；需扩展为含终态 + `state_version`/`updated_at` |
| B5 | append-only 事件日志 + 全局游标 + 幂等键范式 | `backend/src/otakuneko_services/business_events.py:38-76,165-219`；`backend/src/otakuneko_infrastructure/repositories.py:1401-1469` | **可直接照抄设计** | `sequence INTEGER PRIMARY KEY AUTOINCREMENT` 全库单调、`event_key` UNIQUE 去重、`(tenant,owner,sequence>` 增量读、`next_sequence` 分页 |
| B6 | HTTP 增量查询惯例（`after_sequence`/`limit` → `{events,next_sequence}`） | `backend/src/otakuneko_backend/http_api.py:2408-2425`、路由 `:2538` | **可直接照抄契约** | 前端 `client.ts` 已有同风格分页 |
| B7 | 状态与事件同事务原子提交 | `backend/src/harness_adapters/state/sqlite.py:589-609`、`:743-828`；契约校验 `backend/src/harness_core/contracts/journal.py:288-299` | **可直接扩展** | outbox INSERT 可放进同一 `BEGIN IMMEDIATE`，实现"状态可见即通知可见" |
| B8 | 事件构造与敏感字段拒绝 | `backend/src/harness_core/events/projector.py`；`events.py:42-102,142-184` | **可用，但序号不可复用** | `EventEnvelope` 无 `session_id`/owner/全局序号，`sequence` 作用域是 Run 内（`schema.py:12-19`、`engine.py:8192-8201`） |
| B9 | `RunSupervisor` + lease/owner fencing + 重启恢复 | `backend/src/harness_core/runtime/supervision.py:133,235-295`；`composition.py:111-126,384-399` | **仅 `harness_host` 装配** | 生产 business host 只有 `_suspend_unrecoverable_runs`（`browser_agent.py:268-295`） |
| B10 | `RunAdmissionController`（并发上限、owner 归属） | `backend/src/harness_application/sessions/run_admission.py` | **可直接复用** | `owner_for_run` 也是 owner 过滤的现成来源 |
| B11 | 实例标识与健康检查 | `http_api.py:1175,2510-2519` | **可用（当前只用于提示）** | `instance_id` 变化可驱动前端"重建订阅 + 全量对账" |
| B12 | 单写线程 + WAL + `synchronous=FULL` | `sqlite.py:168,180-190` | 事实基线 | 任何新增写入都会排队在同一写线程，写放大必须评估 |

### 3.2 前端

| # | 能力 | 位置 | 可用性 | 复用方式与限制 |
|---|---|---|---|---|
| F1 | Toast 宿主（Portal、5 s 默认、悬停/失焦暂停、`aria-live=polite`、不抢焦点） | `frontend/src/app/APPLayout.tsx:13,194`；`frontend/node_modules/@lobehub/ui/es/Toast/imperative.mjs:22-35,166`；`frontend/node_modules/@base-ui/react/toast/**` | **底层可直接用** | 逐条用 `placement:"top-right"`（覆盖宿主默认 `position`，`type.d.mts:78-81`）；6 个方位各有独立 manager（`imperative.mjs:28-35`）；超 `limit` 的项是 `inert` 收起而非排队；无整条 `onClick`，跳转要用 `actions` |
| F2 | 主题与颜色 token（深/浅色跟随、antd `cssVar`） | `frontend/src/components/providers/LobeProvider.tsx:143,155-184` | **可直接复用** | 通知图标色建议改用 antd 语义 token，避免与弹窗/侧栏不一致 |
| F3 | "注册回调"式全局 UI 解耦 | `frontend/src/features/ChatNavigation/index.tsx:41-47` | **可直接照抄** | 新增 `registerSessionOpenAction`，通知点击无需暴露 ChatPage 闭包 |
| F4 | zustand 投影 store（去重、版本、订阅槽、身份清空） | `frontend/src/stores/useRunExecutionStore.ts:276-291,296-327,356-367,388` | **应直接扩展，不新建第二份** | 新增 `viewedSessionId`/`onRunTerminal`/`markTerminal` 即可成为 Global Run Store |
| F5 | SSE 客户端（游标、gap 补洞、重连、ephemeral 去重） | `frontend/src/services/agent/client.ts:496-589`、`frontend/src/services/agent/sse.ts` | **可复用解析器** | 全局流复用 `sse.ts` 的 frame 解析，不重复造 |
| F6 | 会话恢复兜底（sessionStorage） | `frontend/src/components/chat/sessionResume.ts:6,16-33,43-45` | **可用（仅兜底）** | 通知跳转会话时写 intent，刷新即失效，不能当权威 |
| F7 | 身份切换事件与重置点 | `frontend/src/services/agent/identity.ts:3,10-11`；`chat/index.tsx:1317`；`useRunExecutionStore.ts:388` | **可直接复用** | 通知层订阅同一事件做清空 |
| F8 | 连接状态事件族 | `frontend/src/stores/useConnectionStore.ts:21-26,51-54,121-129,180-211` | **可用（需接线）** | `reconnected` 触发增量对账、`backend_restarted` 触发全量重建 |
| F9 | 测试基建（vitest + Playwright + fake agent server） | `frontend/playwright.config.ts`；`frontend/e2e/support/agent_fake_server.py` | **可直接扩展** | fake agent 已能驱动 Run 生命周期，缺的只是断言 |

**关键判断**：B5+B7 合起来已经给出"同库 outbox + 全局游标"的成熟范式；F1 已经解决了"5 s/悬停/不抢焦点/无障碍"，因此推荐方案的成本主要在**数据投影与策略层**，而不是 UI 或传输。

---

## 4. 当前架构与目标架构的差距

### 4.1 目标约束逐条对照

| # | 目标约束 | 现状（事实） | 判定 | 差距来源 |
|---|---|---|---|---|
| C1 | Core 业务无关，不感知 Toast / 页面 / 选中会话 / 通知策略 | `harness_core` 无任何 UI/通知概念，Run 状态机与事件契约纯净（`contracts/execution.py`、`contracts/events.py`） | **已满足** | — |
| C2 | Journal 与 Run 生命周期是运行状态权威 | 单状态机 + 单提交漏斗 + 同事务终态校验（§1.2） | **已满足** | — |
| C3 | 全局状态同步不依赖当前选中 Session | 唯一 SSE 由 `activeSessionRef` 守卫（`index.tsx:745-752,822-823`），切换即 abort（`:1121-1125`） | **不满足（根因）** | 缺用户级事件源 |
| C4 | 全局状态事件与详细会话内容流分离 | 只有一个 per-Run 流，状态与内容共享同一通道 | **不满足** | 缺轻量状态通道 |
| C5 | 通知策略与运行状态管理分离 | 无状态管理之外的策略层；`message.*` 由各业务直接调用 | **不满足** | 缺 policy/service |
| C6 | 复用现有基础设施，禁止重复通道 | 现有 SSE/outbox/Toast 均可复用（§3） | **具备条件** | 需要显式选型以避免再造一条 |
| C7 | 并发运行、身份隔离、断线恢复、事件去重 | 后端并发/隔离/恢复有实现（P4/准入/lease）；前端去重有实现（F4/F5） | **部分满足** | 前端全局观察缺失；身份切换不清通知 |
| C8 | 通知基础设施可被 Chat/Task/DataSource/MCP 复用 | 4 个业务面各自 `import { toast }` 或自建轮询（D 草稿 §1.1、§2.3） | **不满足** | 缺唯一入口与策略分组 |
| C9 | 未读/已读与侧栏状态模型 | 未读能力为零；侧栏只显示非终态转圈 | **不满足** | 缺投影字段与读取游标 |
| C10 | 侧栏状态呈现（固定宽度右侧区、长标题、颜色、失败态） | 有 24 px 轨道与 ellipsis，但 hover 隐藏、单色、终态不渲染 | **部分满足** | 纯前端修正，见 §9.4 |
| C11 | 禁止用定时隐藏 Spinner 掩盖同步问题 | 当前无定时隐藏；但轮询"只增不删"事实上等价于依赖时间兜底 | **不满足** | 必须做对账/终态投影，不能加 `setTimeout` 隐藏 |

### 4.2 差距归并（实施单元的边界）

| 差距 | 内容 | 涉及层 | 能否只靠前端修 |
|---|---|---|---|
| **G-A 事件源** | 浏览器端不存在"用户所有 Run 的终态观察" | 前端 +（可选）后端 | 短期可以（对账），长期不行（时延与查询放大） |
| **G-B 全局投影** | 无"会话 → 最近 Run → 展现状态"的权威投影 | 前端 store（+ 后端列表投影） | 可以，但刷新/多标签需要后端 |
| **G-C 通知业务层** | 无 policy/service/queue/去重/水位/跳转 | 纯前端新增 | 可以 |
| **G-D 未读模型** | 无 `last_viewed_at`/`last_terminal_*` | 后端字段 + 前端展示 | 客户端可临时实现，跨端持久化需要后端 |
| **G-E 侧栏呈现** | hover 隐藏、单色、终态不可见、时间字段错误 | 纯前端 | 可以 |
| **G-F 可订阅性** | Core/应用层没有面向"应用事件"的订阅面；`run_exit_notifier` 无载荷且生产未装配 | 后端 | 不可以 |

---

## 5. 事件传输方案比较与推荐

任务给出的四个候选方案，本轮先明确它们在本仓库中的**真实含义**（避免把"复用已有机制"当成既有事实）：

- **方案 A（复用已有全局事件机制）**：仓库内**不存在**用户级/应用级事件通道（全后端仅 1 个 per-Run SSE，见 §1.4），"复用"实际等于"新造总线并把 outbox 塞进 journal"，因此 A 与 B 的实现成本几乎相同，A 没有成本优势。
- **方案 B（新增轻量应用事件 SSE）**：Journal 同库同事务 outbox + 1 条 owner 作用域 SSE/长轮询，只传 `run_id/session_id/status/state_version/last_durable_sequence`，不含内容 payload。
- **方案 C（维持所有运行中会话的独立订阅）**：前端为每个活跃 Run 各开一条 per-Run SSE。
- **方案 D（运行状态批量查询作为辅助/降级）**：以现有 `/runs/active` 为底座，补齐"终态对账"（差集 + `getRunStatus`），并增强列表投影。

### 5.1 九维比较

| 维度 | A 复用"已有全局机制" | B 新增轻量应用事件流 | C 每 Run 独立订阅 | D 批量查询对账 |
|---|---|---|---|---|
| 连接数/标签页 | 不存在，需新建（≈B） | **1** | 1 + N（N=后台 Run 数） | **0（复用 10 s 轮询）** |
| 后端 DB 读/s | ≈B | 1–2 次增量读（按 owner 游标） | ≈12×(1+N)（每流 3 读/250 ms） | ≈0.1 + k/10 s |
| 后台完成时延 | ≈B | **<1 s**（取决于推送周期） | <1 s | **0–10 s** |
| 后端改动 | 从零造总线（大） | outbox 表 + 查询/端点（中） | 无 | 小（`/runs/active` 增强 + 索引/字段） |
| 前端改动 | 大 | 中（一条流 + 分发） | 中（订阅池 + 生命周期） | **小（对账 + store 修复）** |
| 并发扩展性 | 好 | **好（O(1) 连接）** | 线性劣化，且撞浏览器连接上限 | 好（与 Run 数弱相关） |
| 身份隔离 | 需自建 | 复用 owner 过滤 + 每批重校验 | 天然按 Run 授权 | 天然按 owner 过滤 |
| 断线恢复 | 需游标 | **`after=sequence` 增量补发** | 每流各自 `after` 补发 | 天然（每次全量快照） |
| 去重可行 | 需 `event_key` | 需 `event_key`/`sequence` | 需前端 `notifyKey` | 需前端 `notifyKey` + 差集基线 |
| 主要风险 | 白造一套且仍要解决原子性 | 双通道并存语义、写放大 | 浏览器 6 连接上限、读放大、订阅泄漏 | 时延 0–10 s、刷新首轮无基线 |

**浏览器连接上限是方案 C 的硬约束（推断，未实测）**：前端自建 server 是 HTTP/1.1（`frontend/server.mjs:2-3,31-35` 用 `node:http`/`node:https`），SSE 还要经 Next 路由二次转发（`frontend/src/app/api/[...path]/route.ts:72-82`）→ 1 条 SSE 约占 2 条 TCP；常驻 3–5 条后台 SSE 会挤压导航/RSC 请求。

### 5.2 推荐：D 先修缺陷，B 再补实时性；A 不成立，C 只保留为"内容流"

**第一阶段（必修，且不新增任何通道）——方案 D：**

1. 前端把"轮询"升级为"对账"：记录上一轮活跃 Run 集合，本轮缺席者逐个 `getRunStatus` 取终态并写入 store（`index.tsx:693-728` → 新增 `markRunTerminal`）。
2. 修 `saveRunSnapshot` 的终态聚合（改用带 `runId` 校验的 `finishRun`，`useRunExecutionStore.ts:266-271,329-346`）。
3. 后端小改：`/runs/active` 增强可对账（`runs.updated_at` 或 `state_version` 排序 + 索引），避免"最近变更"全表扫（`schema.py:6-11` 无 `updated_at`）。
4. 收益：**用户主诉立即消失**（时延 ≤10 s），零新增连接、零新增写放大。

**第二阶段（目标架构）——方案 B：**

以 B5/B7 为蓝本新增 `run_notifications` outbox（同事务写）+ `GET /api/v2/agent/events?after=&limit=`，前端用**一条** owner 流替换 10 s 轮询，D 保留为断线降级与刷新首帧快照。理由：

- 与状态同事务提交 ⇒ 不存在"持久化成功但事件未发布"的 DB 窗口（§1.3、B7）；
- `event_key` 幂等 + 全局 `sequence` 游标 ⇒ 天然支持跨 Run 去重、断线补发、多标签一致的增量语义（B5/B6）；
- 连接从"每活跃 Run 1 条"降为"每标签页 1 条"，且可对内容流做节流/裁剪。

**不建议**：

- 把 A 当作"复用"：没有可复用的总线，等于从零实现且仍要解决与 Journal 的原子性。
- 把 C 当作状态同步主方案：成本随活跃 Run 线性增长，且与前端订阅生命周期强耦合（这正是当前 bug 的结构性来源）。
- 把全局序号塞进 `runtime_events`：会破坏 `(run_id, sequence)` 主键与 durable 事件"`sequence>=1`"契约（`events.py:168-171`），必须新建投影表。

### 5.3 决策不预设"必须新增 SSE"

方案 D 本身就能满足任务 §8 的全部可验收行为（后台完成 10 s 内停止转圈、显示未读、通知可延后），且不改网络拓扑。因此**是否引入 B 应作为一个显式架构决策**，触发条件建议写成：

1. 需要"完成即通知"（时延 <1 s）成为产品要求；或
2. 活跃 Run 数经常 >3，10 s 轮询的查询/响应量不可忽略（当前 `limit=100`、响应 ≈20 KB/10 s，仍很小）；或
3. 需要跨标签页一致与跨端未读同步。

若以上均不成立，可长期停留在 D + 客户端未读，不引入新通道。

---

## 6. 推荐的后端与前端职责边界

### 6.1 分层职责表

| 层 | 拥有 | 明确不做 | 依据 |
|---|---|---|---|
| **Harness Core**（`backend/src/harness_core/`） | Run 12 态状态机、终态 + `RunResult` 原子提交、事件 envelope 校验、敏感字段拒收 | 不认识 Session/用户/前端/通知/Toast；不广播（可保留"提交后回调"这类 Port 扩展点） | 现有依赖方向（§1.2），`AGENTS.md` 硬约束 |
| **Application**（`harness_application/sessions/`） | 准入与并发上限、身份→owner→session 授权、Run 查询/取消/恢复、owner 作用域投影 | 不生成 UI 文案；不判断"用户是否正在看"；不持有长连接 | §1.2、`service.py:1550-1636` |
| **Journal Adapter**（`harness_adapters/state/`） | 事务边界、outbox 同事务写入、索引与增量查询、`state_version` CAS | 不做策略决策；不裁剪业务语义 | `sqlite.py:589-609`；B5 范式 |
| **Host / API**（`otakuneko_backend/`） | 用户级事件端点与传输（SSE/JSON）、身份与 origin 校验、实例标识 | 不感知前端路由/选中会话；不决定"是否 toast" | `agent_http_api.py:689-727`、`http_api.py:1241-1251,2768-2788` |
| **前端基础设施**（新增，建议命名 `frontend/src/notifications/`） | Global Event Client（连接/游标/重连/身份重建）、Global Run Store（复用 F4）、Notification Policy（纯函数）、Notification Service（有界队列/去重/身份清空）、ToastBridge（唯一 UI 出口） | 不 import `components/chat/*`；不写业务状态；不决定会话切换 | D 草稿 §2.1–2.2；F1/F3/F4 |
| **业务面**（Chat / Task / Data Source / MCP） | 只调用 `notify()`、订阅自己的 selector、提供 `viewedSessionId` 写入点 | 不互相 import；不各自建通道/轮询 | 现有 4 处独立实现（D 草稿 §1.1） |

### 6.2 依赖方向（箭头=依赖）

```
features/chat | features/timetable | features/Integrations | features/mcp
        │ 只依赖 notify() 与 useNotificationView()
        ▼
Notification Service ──► Notification Policy（纯函数）
        │                        ▲
        │ 订阅 onRunTerminal      │ 输入：run 终态 + viewedSessionId + 水位
        ▼                        │
Global Run Store（复用 useRunExecutionStore）
        ▲ apply(events) / setViewedSession / floor
        │
Global Event Client（方案 B 的流；方案 D 为对账器） ──► services/agent/client.ts
        │
ToastBridge ──► @lobehub/ui toast（唯一 UI 依赖）

per-Run SSE（watchRun）保留：只服务"当前可见 Run"的打字机效果，不承担全局状态
```

### 6.3 四条硬约束（建议写入实施验收）

1. **唯一全局通道**：除 per-Run 内容流外，只允许 1 条用户级状态通道（B）或 1 个对账器（D）；禁止每个业务再建一条。
2. **唯一 Run 投影**：不得新建第二个 `Map<runId, state>`；在 `useRunExecutionStore` 上扩展，避免 C 草稿记录的"≥5 份状态副本"继续增加。
3. **策略与传输解耦**：Policy 只依赖 `onRunTerminal(run)` 回调与 `viewedSessionId`，**不关心事件来自 SSE 还是轮询**——这正是"先 D 后 B"能够平滑演进的前提。
4. **身份隔离优先于功能**：任何通知/投影写入前先做 `identityEpoch` 比较；身份切换清 store + 清队列 + `toast.dismiss()`。

---

## 7. 建议的事件契约与状态投影模型

> 本节是**设计提案**（非现状）。事实依据均已标注；字段命名可调整，但语义约束应当保留。

### 7.1 用户级 Run 状态事件契约（方案 B 的载荷）

核心原则：**状态事件只带"哪条 Run 变成了什么状态"，不带内容**。内容仍走 per-Run SSE（`message.delta`/`final_answer`），避免把 6 000 字符答案塞进通知通道（`backend/src/harness_core/events/projector.py:36,623`）。

建议新表（schema v16，与现状 `SCHEMA_VERSION=15` 相邻，`backend/src/harness_adapters/state/schema.py:3`）：

```sql
CREATE TABLE run_notifications (
    sequence            INTEGER PRIMARY KEY AUTOINCREMENT,  -- 全库单调，跨 Run 全序
    event_key           TEXT NOT NULL UNIQUE,               -- 幂等：f"{run_id}:{status}:{state_version}"
    tenant_id           TEXT NOT NULL,
    owner_ref           TEXT NOT NULL,                      -- 与 run_owners 对齐（schema.py:47-52）
    session_id          TEXT NOT NULL,                      -- EventEnvelope 缺失，必须在此补齐
    run_id              TEXT NOT NULL,
    status              TEXT NOT NULL,                      -- succeeded/failed/cancelled/timed_out
    state_version       INTEGER NOT NULL,
    last_durable_sequence INTEGER NOT NULL,
    safe_error_code     TEXT,                               -- 白名单错误码（agent_http_api.py:63-72,245-246）
    occurred_at         TEXT NOT NULL,                       -- UTC ISO8601
    schema_version      INTEGER NOT NULL
);
CREATE INDEX ix_run_notifications_owner ON run_notifications(tenant_id, owner_ref, sequence);
```

写入点：`SQLiteRunJournal._commit_in_transaction` 内的终态分支（`backend/src/harness_adapters/state/sqlite.py:589-609`、`:743-828`），与 `runs` UPSERT、`runtime_events` INSERT、`run_results` 同事务 —— **这是"不存在持久化-发布窗口"的结构性保证**（B7）。非终态状态变化（`running→waiting_approval`）是否入 outbox 建议**不入**：侧栏只需要"活跃/终态"两态，避免写放大；等待审批态可由 per-Run 流获取。

事件对象（HTTP JSON 与 SSE `data:` 同一形状）：

| 字段 | 类型 | 约束 | 理由 |
|---|---|---|---|
| `sequence` | int | 全局单调、唯一 | 游标；不依赖 Run 内 `sequence`（后者作用域是 Run 内，`schema.py:12-19`、`engine.py:8192-8201`） |
| `event_key` | string | `run_id:status:state_version` | 幂等键，服务端 UNIQUE；客户端可二次去重 |
| `session_id` | string | 必填 | 通知点击跳转必需；现有 `EventEnvelope` 无此字段（`events.py:142-184`） |
| `run_id` | string | 必填 | 关联 per-Run 内容流 |
| `status` | enum | 4 终态之一 | 状态机契约（`contracts/execution.py:110-112`） |
| `state_version` | int | 单调 | 乱序/重复仲裁；轮询响应也应携带（当前缺失，见 D3） |
| `last_durable_sequence` | int | ≥1 | 让前端知道"内容流至少要补到哪" |
| `safe_error_code` | string? | 白名单 | 失败文案；不透出 provider payload |
| `occurred_at` | string | UTC | 仅用于展示/诊断，**不用于抑制判定**（浏览器时钟可能偏斜） |

端点契约：

```
GET /api/v2/agent/events?after=<sequence>&limit=<1..200>
Accept: application/json          → { events: [...], next_sequence, has_more, instance_id }
Accept: text/event-stream         → 每帧 id:<sequence> / event: run.status / data:<JSON>，终态后不断流（长连）
错误：400 invalid_cursor（沿用 agent_http_api.py:697-704 语义）、401 未登录、403 owner 不匹配
```

不变量（建议写进测试）：① 同一 `event_key` 至多出现一次；② `after` 之后返回的事件按 `sequence` 严格递增、无空洞（除非被保留策略清理）；③ 响应只含当前身份 owner 的事件（`require_session_id` 之外还要按 `run_owners.owner_ref/tenant_id` 过滤，参照 `service.py:1568-1575`）；④ 不返回 `final_answer`/模型输入/密钥。

兼容策略：只做**加字段**，不做语义变更；前端忽略未知字段；`instance_id` 变化 = 服务重启，客户端应丢弃缓存游标并全量对账（B11）。

### 7.2 状态投影模型（后端 → 前端）

**后端投影**（当前缺失的部分）：

| 投影 | 现状 | 建议 |
|---|---|---|
| 会话 → 活跃 Run | `session_slots(tenant,principal,session,active_run_id)` 存在，但 Run 终态时**删除该行**（`sqlite.py:2063,2070,2130-2136`；`schema.py:62-68`） | 保留 `session_slots` 作为准入锁；另建/扩展会话投影：`last_terminal_run_id/status/updated_at`，或给 `runs` 加 `updated_at` 后按 `(tenant,owner,session)` 索引查最近一条 |
| 会话 → 未读 | 无 `last_viewed_at` | 业务库新增 `session_last_viewed_at(tenant,owner,session,viewed_at)`；`viewed_at` 只在 transcript 成功加载后写（`index.tsx:1142-1147`） |
| 会话列表携带状态 | `AgentSessionSummary` 只有 id/created_at/title（`client.ts:5-10`） | 加 `last_run?: {run_id,status,updated_at}` 与 `unread: boolean`，让侧栏一次拿到，避免每行再查 |
| "最近变更"排序 | `runs` 无 `updated_at`（`schema.py:6-11`） | 加列 + 索引，供对账与侧栏时间使用（同时修 D8"时间用 created_at"） |

**同一 Session 多 Run 的聚合规则**：后端用 `session_slots` 保证同一会话**至多一个未终态 Run**（主键 `(tenant,principal,session)`，`schema.py:62-68`；第二个并发提交预期被准入拒绝，端到端 409 用例尚缺，见 A 草稿 §7 缺口）。因此"多 Run"实际只有两种形态：**串行历史 Run** 与 **重试链**（`retryOfRunId`）。聚合规则建议：

1. 有未终态 Run → 该 Run 的状态优先（`waiting_approval`/`waiting_input` 也应显示，而不是只显示 running）；
2. 否则取"最近一条终态 Run"：`failed`/`cancelled` 显示失败/取消标记（与未读圆点可共存于同一 24 px 轨道时，状态图标优先，未读用右侧小圆点）；
3. `saveRunSnapshot`/`finishRun` 必须校验 `runId === session.activeRunId` 才允许清指针（修 D1/D2）。

**前端投影结构（在现有 store 上扩展，不新建第二份）**：

```ts
// useRunExecutionStore 扩展（现有字段保留）
viewedSessionId: string | null;            // 用户真正在看的会话（替代恒 null 的 activeSessionId）
lastNotificationSequence: number;          // 方案 B：已消费到的事件游标
onRunTerminal(run: RunExecutionState): void; // 订阅点：只有"非终态→终态"的首次迁移触发
markRunTerminal(runId, status, stateVersion?): void; // 方案 D 对账用，幂等
```

**侧栏单行状态渲染规则**（固定右侧 24 px 轨道，只出一态）：

| 条件 | 显示 | 说明 |
|---|---|---|
| `activeRun` 非终态 | Spinner（12–16 px，`aria-label` 用状态文案） | 覆盖 running/pending/waiting_* |
| 无活跃 Run 且有未读终态 | 未读圆点（failed 用 error 色，succeeded 用 info/primary 色） | 圆点建议 6–8 px，与 Spinner 同槽位 |
| 无活跃 Run 且无未读 | 不渲染（保留 24 px 占位） | 避免 hover 时布局跳动 |
| 终态为失败且未读 | 失败图标（`AlertCircle`）+ 未读点 | 失败必须可见（修 D5） |

### 7.3 未读状态：客户端持久化 vs 应用层维护

| 方案 | 刷新后 | 多标签 | 多端 | 清除时机正确性 | 结论 |
|---|---|---|---|---|---|
| 纯客户端 `localStorage` | 可保留 | 需 BroadcastChannel 同步 | 不一致 | 易在"点击进入但未加载成功"时误清 | 只可作为兜底缓存 |
| 纯 `sessionStorage` | **丢失** | 各标签独立 | 不一致 | 同上 | 不满足目标 |
| **应用层**（后端 `last_viewed_at` + `last_terminal_at`） | 正确 | 各标签从服务端读，天然一致 | 一致 | 由"加载成功"服务端确认 | **推荐** |

判定：`unread = last_terminal_at > last_viewed_at`（且该终态 Run 不是用户当前已看到的内容）。清除点必须在 **transcript 成功加载之后**（`index.tsx:1142-1147` 之后写 `viewed_at`），而不是点击瞬间——否则加载失败会永久丢未读。客户端只缓存 `viewedSessionId` 与"本轮已读"的乐观值，失败回滚。

---

## 8. 通知去重、快照恢复与身份隔离方案

### 8.1 去重键

```
notifyKey = `${identityEpoch}:${sessionId}:${runId}:${terminalStatus}`   // 是否已通知
dedupeKey = `${identityEpoch}:${runId}`                                   // 同 Run 多终态合并（防御）
groupKey  = `${identityEpoch}:${sessionId}`                               // 可选：同会话完成聚合降噪
```

- **必须含 `identityEpoch`**：否则身份切换后残留键会误抑制新身份的通知。
- **必须含 `sessionId`**：事件 envelope 没有 `session_id`（`client.ts:86-95`、`events.py:142-184`），订阅方必须自行补齐，否则通知无法跳转。
- **不要用 `event_id`**：重连补发与"切回重放"（`index.tsx:998-1018`、`:1179-1206`）会重复投递同一批事件，按 `event_id` 去重无法区分"补发"与"重放"。
- **不要把 `state_version` 放进键**：终态后版本仍可能变化；`terminalStatus` 已足够。

### 8.2 快照水位：初始化/刷新/切回不触发历史通知

事实基础：刷新后 `initialize()` → `restoreSession`，对已终态 Run 走 `replayRunActivities`（`index.tsx:998-1018`、`:1179-1186`），对非终态 Run 从 `sequence=0` 重放（`:1199-1205`）。任何"看到 `run.completed` 就通知"的实现**必然把历史完成重播一遍**。

建议用"逐 Run 观察水位"：

```
首次观察到 run（订阅建立 / 首轮快照 / 刷新恢复）：
  floor[runId] = run.durableSequence
  if run 已是终态 → suppress[runId] = true      // 初始化快照里的历史终态，永不通知

收到终态观察：
  if identityEpoch 不匹配                        → drop
  if suppress[runId]                             → drop
  if 观察来源 sequence <= floor[runId]           → drop（重放/补发的历史事件）
  if notifyKey 已通知                             → drop
  if viewedSessionId === run.sessionId 且文档可见 → 抑制 Toast（但仍更新侧栏/未读）
  else → 通知 + 记录 notifyKey
```

关键区分：**"断线期间真实发生的新事件"应通知**（用户在别处），**"订阅建立前就已存在的终态"不应通知**。前者用 `notifyKey` 防重，后者用 `suppress/floor` 抑制，两者不要混用一个时间戳（`occurred_at` 仅作诊断）。

### 8.3 断线恢复

- 现有 `watchRun` 重连语义是 `after=lastSequence` 增量补发（`frontend/src/services/agent/client.ts:503,509,564-571,586`），断线期间完成会收到终态事件 → **可正常通知一次**。
- 重连成功后应先 `getRunStatus` 对齐水位，再消费补发事件；`sequence <= floor` 的事件静默应用（更新 store）但不通知。
- `backend_restarted`（`useConnectionStore.ts:126-127`）→ 清空队列/水位 + 全量对账；`reconnected` → 增量对账（`useConnectionStore.ts:180-211` 已有事件，当前只被 `APPLayout.tsx:62-79` 用于刷新能力快照）。

### 8.4 身份隔离与竞态

| 场景 | 现状事实 | 要求 |
|---|---|---|
| 身份切换 | `IDENTITY_CHANGED_EVENT` → `initialize()`（`chat/index.tsx:1342-1359`）→ epoch++、abort watcher、`clearIdentityScope()`（`:1317`） | 通知层订阅同一事件：清队列 + 清 `notified`/`suppress`/`floor` + `toast.dismiss()` |
| 终态与切换同时到达 | 现有代码有 epoch 守卫（`index.tsx:745-752,846-849`） | 捕获事件时记 epoch，投递前再比一次；不一致丢弃 |
| 旧身份 toast 被点击 | `toast` 无身份概念，无防护 | `action` 回调校验 epoch + 会话存在，否则 dismiss 并忽略 |
| 会话在通知后被删除 | `handleDeleteSession` 会切走（`:1455-1519`） | action 前校验会话存在 |
| 多 worker / 多实例 | 生产单进程（推断，`http_api.py:1169-1175` 注释指向 runbook，未读） | 若未来多进程，outbox 表天然跨进程一致（比内存总线更安全） |

### 8.5 通知生命周期与队列

- **必须自建 FIFO 队列**：lobehub/base-ui 在超过 `limit` 时把最旧项置 `inert` 收起（`ToastRoot.js:478,503`），既不排队也不可点击——直接用会把通知入口丢掉。
- 建议 `CAP = 3`（可见），其余排队；前一条关闭/超时后 flush。
- 单条：`placement:'top-right'`（逐条覆盖，**不要**改 `ToastHost` 默认 `position`，否则会顺带搬走现有业务 toast）、`duration:5000`、`type` 映射（succeeded→success / failed→error / cancelled→warning）、`actions=[{label:'打开会话', onClick}]`；**不用整条点击**（`ToastOptions` 无 `onClick`，`type.d.mts:29-95`）。
- **方位隔离（事实带来的设计便利）**：6 个方位各自一个独立 `toastManager`（`imperative.mjs:28-35`）→ 运行完成通知固定放 `top-right`，现有业务提示仍在默认 `bottom-right`，二者**不共享 `limit`、不会互相挤占**（这比让两者混在同一队列更简单可靠）。
- "悬停暂停"已由 base-ui 实现（`ToastProvider.js:79-105,147-148`、`ToastViewport.js:77-103`），**不自研计时器**；但"约 5 s"需接受"交互时暂停"的语义（见 §11 待确认）。
- 点击 → `dispatchOpenSession(sessionId)`：若不在首页则 `router.push('/')` + 写入 intent（`sessionResume.ts` 或 `ChatNavigationProvider` 注册回调，F3）；**不自动切换会话、不抢焦点**（base-ui 的 `add()` 不调 focus）。

### 8.6 多标签页

现状无 `BroadcastChannel`、store 无 persist（`useRunExecutionStore.ts:145`）→ 每个标签独立轮询/订阅，**同一 Run 会被多个标签重复通知**（推断，未实测）。方案 B 引入服务端游标后可做到"每标签各自游标 + 一致快照"；若仍用方案 D，建议加最小 `BroadcastChannel` 广播"哪个标签已通知过该 runId"，或只在 `document.visibilityState === 'visible'` 的标签弹通知（其余只更新未读）。目标语义需产品确认"每个标签各弹一次"还是"全局只弹一次"。

---

## 9. 涉及文件、接口、测试与性能

### 9.1 后端（提案）

| 类型 | 路径 | 变更 |
|---|---|---|
| 新增表 | `backend/src/harness_adapters/state/schema.py` | `run_notifications` + 索引；`runs.updated_at`；`session_last_viewed_at`；`SCHEMA_VERSION=16` |
| 写路径 | `backend/src/harness_adapters/state/sqlite.py:589-609,743-828` | 终态分支同事务 INSERT outbox |
| 读路径 | 新增 `list_run_notifications(tenant, owner, after, limit)`；`list_unfinished_runs` 复用 | 走 `(tenant,owner,sequence)` 索引 |
| 端口 | `backend/src/harness_core/ports/journal.py`（或应用层 Port） | 新增增量读方法（Core 不新增业务语义） |
| 服务 | `backend/src/harness_application/sessions/service.py` | `list_run_notifications` 授权 + 投影；`list_active_runs` 降 N+1、含 `state_version`；`/sessions` 列表带 `last_run`/`unread` |
| 端点 | `backend/src/otakuneko_backend/agent_http_api.py` | `GET /api/v2/agent/events`（JSON/SSE）；复用游标/鉴权/心跳骨架 |
| 观测 | `http_api.py:1175,2510-2519` | `instance_id` 进入事件响应；`/v1/health` capacity 不变 |
| 文档 | `docs/reports/`、`docs/runbooks/business-backend.md` | 修正 `service.py:1558-1559` "indexed by status" 漂移 |

### 9.2 前端（提案）

| 类型 | 路径 | 变更 |
|---|---|---|
| 扩展 | `frontend/src/stores/useRunExecutionStore.ts` | `viewedSessionId`、`onRunTerminal`、`markRunTerminal`、`lastNotificationSequence`；修 `saveRunSnapshot`（`:266-271`）改用 `finishRun` 校验；`setActiveSession` 真正被调用（现在零调用） |
| 新增 | `frontend/src/notifications/{client,policy,service,ToastBridge}.ts(x)` | Event Client / 纯函数策略 / 有界队列 / 唯一 Toast 出口 |
| 修改 | `frontend/src/components/chat/index.tsx` | 轮询 → 对账（`:693-728`）；切会话只写 `viewedSessionId`，不再把 Run 固化为 running（`:1096-1105`）；上报表 viewed（`loadTranscript` 成功后）；删除矛盾注释（`:610-611`） |
| 修改 | `frontend/src/components/chat/SessionPanel.tsx` + `SessionPanel.module.css` | 三态渲染（running/unread/failed）；hover 不隐藏状态（`:229-240`）；状态色 token（`:200-206`）；固定 24 px 轨道保持 |
| 修改 | `frontend/src/features/ChatNavigation/index.tsx` | 新增 `registerSessionOpenAction`（照 `:41-47` 范式） |
| 修改 | `frontend/src/app/APPLayout.tsx:194` | 保持 `<ToastHost />` 默认（不改 `position`/`limit`，避免影响现有业务 toast）；运行通知由 ToastBridge 逐条传 `placement:'top-right'` |
| 修改 | `frontend/src/services/agent/client.ts` | `AgentSessionSummary` 加 `last_run`/`unread`；`getActiveRuns` 带 `state_version` |

### 9.3 测试矩阵（任务 §9 的 10 个场景）

| # | 场景 | 现有覆盖 | 目标用例（断言点） |
|---|---|---|---|
| 1 | A/B 并发运行 | 部分（`index.test.tsx:916` 只证明新 watcher 建立） | 两侧 runStatuses 同时正确 |
| 2 | A 后台完成、B 继续 | **无**（`index.test.tsx:2470` 把 `getActiveRuns` mock 成 `[]`，轮询路径恒空） | 切到 B 后 A 的终态被对账 → 侧栏停转、未读点亮、通知 1 次；B 不受影响 |
| 3 | A 后台失败/取消 | **无**（仅当前 Run 失败用例） | 失败显示 error 状态 + 通知文案用 `safe_error_code`；取消恢复普通状态 |
| 4 | 切换与终态同时发生 | 部分（`index.test.tsx:1589,1370` 旧响应忽略） | 只通知 1 次、action epoch 有效（`vi.useFakeTimers` 推进 10 s） |
| 5 | 重复/乱序事件 | 部分（`useRunExecutionStore.test.ts:77`、`sse.test.ts:92`） | 同一终态两次到达只弹 1 次；重放路径不弹 |
| 6 | SSE 断开重连 | 部分（`test_http_agent_api.py:582,689,140`） | 断线期间完成 → 重连后通知恰好 1 次 |
| 7 | 刷新时有运行中会话 | 部分（`e2e/f1-ui.mock.spec.ts:433`） | 刷新不对历史终态弹通知；刷新后后台完成仍能通知 |
| 8 | 多后台任务同时结束 | **无** | 不超过 CAP、按 FIFO 顺序、无 inert 丢弃 |
| 9 | 切换用户/后端连接 | 部分（`useRunExecutionStore.test.ts:216`、`index.test.tsx:985-1122`） | 旧身份 toast 全清、点击无效；`backend_restarted` 后重建 |
| 10 | 长标题/深浅色/侧栏宽度 | **无** | 标题 ellipsis、状态图标不重叠、深色对比、240 px 侧栏、移动端 480 px |

新增测试应至少包含：`frontend/src/notifications/policy.test.ts`、`ToastBridge.test.tsx`、`frontend/e2e/notifications.fake.spec.ts`（fake agent 已具备驱动 Run 生命周期能力：`frontend/playwright.config.ts`、`frontend/e2e/support/agent_fake_server.py`）。

### 9.4 侧栏与主题的具体修正（纯前端，可独立交付）

1. **固定宽度右侧区**：保住 `.trailing{flex:0 0 24px; place-items:center}`（`SessionPanel.module.css:188-198`）与 `.switch{flex:1;min-width:0}`（`:148-159`）+ `.name` ellipsis（`:166-174`）——长标题当前**不会**与图标重叠，用户感知的"长标题问题"更可能是 240 px 侧栏下标题/时间拥挤 + hover 抖动（推断，未实机）。
2. **hover 不隐藏状态**：删除 `@media (hover:hover)` 下 `.item:has(.delete):hover .runStatus{opacity:0}`（`:229-240`）；删除按钮改为"状态消失时淡入"或独立槽位，不能覆盖状态。
3. **状态色**：`.runStatus{color:var(--ant-color-text-tertiary)}`（`:200-206`）→ 按状态映射（running=primary、waiting=warning、failed=error、succeeded=success），与 `--ant-color-*`（`LobeProvider.tsx:159-181`）一致。
4. **终态可见**：`SessionPanel.tsx:133-143` 只渲染非终态 → 增加未读/失败态（`RUN_STATUS_LABELS:25-33` 的 succeeded/failed/cancelled 目前已不可达）。
5. **时间字段**：用"最后活动时间"替代 `created_at`（`index.tsx:100`），需后端投影提供。
6. **reduced-motion**：`SessionPanel.module.css:293-300` 只关 transition，`Loader2` 的 `animate-spin` 仍需 `motion-reduce:animate-none`（`SessionPanel.tsx:37-46` 已有该 class，核对真实渲染即可）。

### 9.5 性能影响（既有基准，非本次实测）

| 通道 | 频率 | 单周期开销 | 影响评估 |
|---|---|---|---|
| per-Run SSE（现状） | 250 ms 循环 | 每轮 3 次读（`list_events` 200/页 + `list_progress` + `get_run_view`）+ 每轮重解析身份 | ≈12 次 DB 读/s/连接、≈4 事务/s（推断） |
| 10 s 轮询（现状） | 10 s | 1 次 `list_active_runs`（limit 100） | ≈0.1 请求/s，响应 ≈20 KB/10 s |
| **方案 D 对账** | 10 s | 0.1 + k 次 `getRunStatus`（k=本轮消失的 Run 数） | 可忽略；无新增连接 |
| **方案 B 用户级流** | 1 条/标签页 | 1–2 次增量读/周期（按 owner 游标） | 连接数从"每活跃 Run 1 条"降为 1 条；写放大 = 每次终态 +1 INSERT（相对每 commit 数十条事件 <5%） |
| 方案 C 订阅池 | 1+N 条 | ≈12×(1+N) 读/s | 线性劣化 + 浏览器 6 连接上限风险 |

既有基准（引自 `docs/reports/multi-run-benchmark-comparison.md` 与 `docs/reports/multi-run-P5-frontend-concurrency.md`，**非本次实测**）：B08 历史 Run 0/10/50/100 时旧实现 journal 写事务 1/11/51/101 → 现 0.38 恒定；loop lag p99 275.5→14.2 ms；B5 durable→delivered p50 240.99 ms（c1）/250.48 ms（c16）；per-Run SSE p50 19.99 ms（c1）/254.63 ms（c16）；前端 3 200 durable 事件投影 51.2 ms（≈16 µs/事件）。建议实施批次实测：N=1/3/5 常驻 SSE 下的导航 TTFB、通知时延、10 条同时到达的渲染抖动、深/浅色与 360 px 视口重叠。

---

## 10. 分阶段实施建议

> 原则：先用**不改拓扑**的方式修好用户可见缺陷，再决定是否引入新通道；每阶段都有独立验收与回滚点。

### 阶段 0：止血（纯前端 + 极小后端，1 个 PR 可完成）

- 前端对账：记录上轮活跃集合，缺席者 `getRunStatus` 落终态（`index.tsx:693-728`）；`saveRunSnapshot` 终态改用 `finishRun` 校验（`useRunExecutionStore.ts:266-271,329-346`）。
- 切会话不再把 Run 固化为 `running`：写回时保留 `runId` 与真实 `status`，或标记"状态未知待对账"（`index.tsx:1096-1105`）。
- 侧栏三态 + 状态色 + hover 不隐藏 + 失败可见（§9.4）。
- 验收：A 后台完成 ≤10 s 停转；失败/取消有态；长标题不重叠；现有测试全绿 + 新增对账单测。**回滚**：仅前端文件，可单独 revert。

### 阶段 1：投影补齐（后端小改）

- `runs.updated_at` + 索引；`/runs/active` 返回 `state_version`；会话列表带 `last_run`；`last_viewed_at` 写入端点。
- 未读由应用层维护（§7.3）；前端侧栏读投影，不再自己推断。
- 验收：刷新后未读/运行态正确；多标签各自刷新一致；查询次数与响应体积不劣化（对比 §9.5 基线）。

### 阶段 2：用户级事件通道（方案 B）

- Journal 同库 outbox（§7.1）+ `GET /api/v2/agent/events`（JSON + SSE）。
- 前端 `Global Event Client` + `Global Run Store` 扩展 + `Notification Policy/Service/ToastBridge`（§6.1、§8）。
- per-Run SSE 保留为内容流；10 s 对账降级为断线兜底。
- 验收：后台完成 <1 s 通知；同 Run 同终态只通知一次；刷新不重播历史；身份切换全清；多任务完成不超 CAP。

### 阶段 3：复用与收口

- Task / Data Source / MCP 统一走 `notify()`（替换 `TimetableHeader.tsx:91-94`、`DataSourceDetailPage.tsx:204-237` 等各页自建轮询+toast）。
- 多标签 `BroadcastChannel`；E2E 通知 spec；可观测性（通知量、去重命中、队列长度）。

---

## 11. 风险、未确认事项与证据边界

### 11.1 主要风险

| 风险 | 触发条件 | 缓解 |
|---|---|---|
| 双通道并存语义混乱（内容流 vs 状态流） | 阶段 2 引入 B 后仍保留 per-Run SSE | 明确职责：内容流只服务可见 Run；状态以 store 投影为唯一来源 |
| 写放大拖慢 Journal 单写线程 | 每次 commit 都写 outbox | 只在终态写；B12 单写线程下测 poll 写事务数（基线 0.38/poll） |
| `/runs/active` 遇未完成 Task Run 抛错 | Task Run 与 Chat Run 同 owner 且未终态 | 修 `list_active_runs` 对无 session 的 Run 跳过而非抛错（`service.py:1575`、`execution.py:454-457`，当前生产不可达但属 latent） |
| 浏览器连接上限挤压导航 | 方案 C 或大量后台订阅 | 选 B/D；实测 N=1/3/5 导航 TTFB |
| Toast 超限 `inert` 丢入口 | 批量完成 >5 条 | 自建 CAP=3 FIFO 队列，不依赖库的 `limit` |
| 多标签重复通知 | 当前无跨标签同步 | 阶段 3 BroadcastChannel 或"仅可见标签弹" |
| 文档漂移误导后续实施 | `service.py:1558-1559`、`index.tsx:610-611`、P5 报告 | 实施时同步修正注释与报告 |
| 未读误清 | 点击但加载失败 | 只在 `loadTranscript` 成功后写 `viewed_at` |

### 11.2 未确认事项（需实施前确认）

1. 生产是否多进程/多 worker（当前代码与注释指向单进程，`http_api.py:1169-1175` 指向 `docs/runbooks/business-backend.md`，本轮未读）——决定 outbox 是否必须跨进程一致。
2. 生产是否前置 HTTP/2 反代（`frontend/server.mjs` 为 HTTP/1.1，6 连接上限是推断）。
3. lobehub/base-ui 对 `inert` 溢出项的计时行为（是否仍会自动关闭）。
4. React 18 StrictMode 下 `toast()` effect 双跑是否重复（`imperative.mjs:67-82`）。
5. 读屏对 `role="dialog"` + `aria-live=polite` 组合的播报顺序。
6. "约 5 s"是否接受"悬停/失焦/聚焦时暂停"（base-ui 实际行为）。
7. 当前会话完成且标签页不可见时，是否例外弹通知。
8. 失败通知是否需要 assertive（lobehub 不暴露 priority）。
9. 同一会话连续完成是否聚合文案（groupKey）。
10. 通知文案映射（`safe_error_code` → 人类可读）与是否需要 i18n（仓库现状硬编码中文）。

### 11.3 证据边界

- **本轮 NOT RUN**：`pytest`、`vitest`、Playwright E2E、真实浏览器多标签、真实后端联调、任何性能基准。所有"通过/失败"结论均来自代码与既有报告。
- **已交叉验证**：根因链由 Lead 独立读代码复核（`index.tsx`/store/SessionPanel/client.ts/`agent_http_api.py`/`service.py`/`sqlite.py`/`schema.py`/契约文件），并用 `git show HEAD:...` 确认 HEAD 版本行为，排除了"本轮回归"。
- **推断项**（未实测）：浏览器连接上限、HTTP/2、多 worker、事件传输体积、时钟偏斜、多标签重复、Toast 视觉重叠、inert 计时。
- **与既有报告的关系**：本报告修正 `multi-run-P5-frontend-concurrency.md` 中"切换 Session 不中止后台 watcher"的描述（与 HEAD 及工作区代码均不符）；其余性能数字引用 P5/P6/benchmark 报告并标注"非本次实测"。

---

## 附录 A：审计方法与交叉验证

1. **三路并行只读审计**：后端（A 草稿 461 行）、前端状态（C 草稿 469 行）、通知/测试/性能（D 草稿 479 行），各自只写 `.tmp/global-event-audit/` 草稿，业务代码零修改。
2. **Lead 独立复核**：根因链、SSE 语义、Journal 事务、Toast 库行为均重新读源码确认；对"文档声称 vs 代码事实"的分歧用 `git show HEAD:<path>` 定性。
3. **证据分级**：事实（读到代码）／推断（代码推导未实测）／未确认（本轮无法证实）三分，报告中逐处标注。
4. **未运行任何测试或基准**；性能数字全部标注来源与"非本次实测"。

## 附录 B：术语

| 术语 | 含义 |
|---|---|
| Run | 一次 Agent 执行（Chat 或 Task），Runtime 状态机的实例 |
| 终态 | `succeeded/failed/cancelled/timed_out`（`contracts/execution.py:110-112`） |
| durable fact | 已提交、可重放的 Run 事件（`Durability.DURABLE_FACT`） |
| ephemeral delta | 流式增量，可丢（`Durability.EPHEMERAL_DELTA`） |
| per-Run SSE | `/api/v2/agent/sessions/{sid}/runs/{rid}/events`，唯一内容流 |
| outbox | 与业务状态同事务写入的事件投影表，供增量消费 |
| viewedSessionId | 用户真正在看的会话（通知抑制/未读判定的输入） |
| floor / suppress | 逐 Run 的通知水位：低于水位的历史事件不通知 |
| identityEpoch | 前端身份代次，用于丢弃旧身份的在飞响应/通知 |

## 附录 C：关键代码位置索引

| 主题 | 位置 |
|---|---|
| 状态机/终态 | `backend/src/harness_core/contracts/execution.py:95-112,126-174` |
| 唯一提交漏斗 | `backend/src/harness_core/runtime/engine.py:8116-8190`；`backend/src/harness_adapters/state/sqlite.py:589-609,743-828` |
| 终态一致性契约 | `backend/src/harness_core/contracts/journal.py:288-299` |
| 事件 envelope | `backend/src/harness_core/contracts/events.py:106-184` |
| 唯一 SSE 端点 | `backend/src/otakuneko_backend/agent_http_api.py:328-392,689-727,920-969` |
| owner 级活跃查询 | `backend/src/harness_application/sessions/service.py:1550-1587` |
| outbox 范式 | `backend/src/otakuneko_services/business_events.py:38-76,165-219`；`backend/src/otakuneko_infrastructure/repositories.py:1401-1469` |
| 生产 Host 装配 | `backend/src/otakuneko_backend/browser_agent.py:268-295,409-414,556-564` |
| 前端根因 | `frontend/src/components/chat/index.tsx:597,615-633,693-728,745-752,810-993,1082-1238,1121-1125` |
| 投影 store | `frontend/src/stores/useRunExecutionStore.ts:236-291,329-346,356-367,388` |
| 侧栏渲染 | `frontend/src/components/chat/SessionPanel.tsx:25-46,111,133-143`；`SessionPanel.module.css:148-174,188-206,229-240` |
| Toast 宿主 | `frontend/src/app/APPLayout.tsx:13,194`；`frontend/src/components/providers/LobeProvider.tsx:143,155-184` |
| 全局 UI 注册范式 | `frontend/src/features/ChatNavigation/index.tsx:41-47` |
| 连接/身份事件 | `frontend/src/stores/useConnectionStore.ts:21-26,51-54,121-129,180-211`；`frontend/src/services/agent/identity.ts:3,10-11` |

---

*本报告为只读审计产物：未修改业务代码、未新增依赖、未实施重构。所有"建议"均为提案，需经架构决策后按阶段 0→3 实施。*
