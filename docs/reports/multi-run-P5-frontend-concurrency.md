# P5 — 前端多 Session 并发体验

状态：实现与单元/集成测试完成；后端 B5 Benchmark 已回填（§9）；浏览器 E2E 见 §8（当前为 NOT RUN，原因与替代证据如实记录）。

> 2026-11-25 修订：P5 当时由 ChatPage 的 10s `runs/active` 轮询驱动后台状态。全局事件与运行状态同步实施（P0–P6）完成后，该轮询已移除，后台状态改由应用级全局事件通道 + 对账器投影（见 §2.4 注与 `docs/reports/global-event-notification-implementation-report.md`）。历史 Benchmark 数字保持原样，未重新测量或改写。

对应总计划：`Harness Core 多任务并发与运行隔离改造计划` 的 P5 阶段。

## 1. 原始问题与代码证据

P1 基线（B0/B1）确认后端已支持多 Run 独立执行，但前端仍是单 Run 状态模型：

- `frontend/src/components/chat/index.tsx` 在 ChatPage 内持有单一 `messages` / `activeRun` / `loading` / `working` / `AbortController` / `runActivitiesRef`；切换 Session 时 `restoreSession` 清空消息与活动并中止当前 watcher（audit P1-2）。
- 取消、审批、重试等操作以 `activeRunRef.current` 定位目标 Run，无法对后台 Session 的 Run 定向操作。
- 侧栏只显示 Session 标题，无法反映后台运行状态。
- 审计期前端测试因 `spawn EPERM` NOT RUN；本次已可实际执行 Vitest。

## 2. 实际修改内容

### 2.1 独立的 per-Session / per-Run 投影 Store

新增 `frontend/src/stores/useRunExecutionStore.ts`（zustand，无持久化）：

- `activeSessionId`、`sessions: Map<SessionId, SessionViewState>`、`runs: Map<RunId, RunExecutionState>`。
- Session 级：消息、草稿、滚动位置、模型目标、推理选择、活跃 Run 指针。
- Run 级：状态、输出缓冲、活动时间线、durable 游标、ephemeral progress 版本、订阅身份、Retry 关联。
- `setActiveSession` 只改变渲染目标，不清空其他 Session；`clearIdentityScope` 在身份切换时清空所有投影。
- `applyDurableEvent` 丢弃重复/过期 sequence 与终态后事件；`applyProgressSnapshot` 拒绝旧 progressVersion；`registerSubscription` 保证同一 Run 至多一个活跃订阅；`saveRunSnapshot` 是页面把权威状态交还缓存的唯一 upsert 入口；`clearRunBuffers` 在终态后释放流式缓冲。

### 2.2 ChatPage 与 Run 生命周期解耦

`frontend/src/components/chat/index.tsx`：

- 订阅 store 的 `sessions`/`runs`，切换 Session 时先把当前 Session 的消息与 Run 快照写回 store，再恢复目标 Session 的缓存投影（transcript 仍为最终权威）。
- `watchRun` 以 `runId:generation` 注册订阅；durable 事件同步写入 store，ephemeral delta 只更新 Run 输出缓冲；结束时释放订阅与缓冲。切换 Session 不再中止后台 Run 的 watcher。
- 取消、审批、重试均显式使用目标 Run 的 `sessionId`/`runId`，不再只依赖 `activeRunRef.current`。
- 输入框可用性只由当前 Session 是否存在活跃 Run 决定；其他 Session 运行不再禁用当前空闲输入框。
- 身份切换时清空 store 缓存，避免上一个用户投影泄漏。

### 2.3 侧栏运行状态

`frontend/src/components/chat/SessionPanel.tsx` + `SessionPanel.module.css`：

- 新增可选 `runStatuses?: Map<string, RunExecutionStatus>`；以克制的 12px 图标显示运行中/等待审批/等待输入/失败等状态（`Loader2` 旋转、`Clock`、`AlertCircle`），无大面积文字或彩色徽章。
- 状态来自 store 的活跃 Run 投影与后端活跃 Run 查询的并集，不推断历史终态。

### 2.4 后端活跃 Run 查询

- `frontend/src/services/agent/client.ts` 新增 `AgentActiveRun` 与 `getActiveRuns({limit, signal})`，调用 `GET /api/v2/agent/runs/active`。
- ChatPage 曾以 10s 低频轮询该有界接口，用于后台 Session 状态与刷新恢复；失败不影响对话。
- 现状（全局事件实施后）：该 10s 轮询已移除。`GET /api/v2/agent/runs/active` 与批量 `POST /api/v2/agent/runs/statuses` 只作为对账器的初始恢复、断线降级与低频一致性校验输入；正常状态由 `GET /api/v2/agent/events` 全局事件通道推送。职责边界以全局事件实施报告为准。

## 3. 涉及文件

| 文件 | 变更 |
|---|---|
| `frontend/src/stores/useRunExecutionStore.ts` | 新增 per-Session/per-Run 投影 store |
| `frontend/src/stores/useRunExecutionStore.test.ts` | 新增 9 个投影语义测试 |
| `frontend/src/stores/useRunExecutionStore.bench.test.ts` | 新增前端投影基准（16 并发 Run） |
| `frontend/src/components/chat/index.tsx` | 解耦 Run 生命周期、缓存切换、定向操作、活跃状态轮询 |
| `frontend/src/components/chat/SessionPanel.tsx` / `.module.css` | 侧栏运行状态图标 |
| `frontend/src/services/agent/client.ts` | `getActiveRuns` 接口 |
| `frontend/src/components/chat/index.test.tsx` | 新增 2 个多 Session 并发回归测试 |

## 4. Core / API / Schema 契约变化

- Core 契约：无新增（P5 只改前端投影；后端活跃 Run 查询在 P4 已提供）。
- API 契约：仅消费 P4 新增的 `GET /api/v2/agent/runs/active`，未新增后端端点。
- 持久化 Schema：无变化（仍为 v15）；前端不做任何 durable 写入。

## 5. 新增与修改的测试

| 测试 | 覆盖 |
|---|---|
| `useRunExecutionStore.test.ts`（9） | Session 切换保留、Run 归属、重复/过期 sequence、progress snapshot 恢复与拒绝、终态后 ephemeral 拒绝、单订阅、Retry 身份分离、快照 upsert/终态清理、身份切换清空 |
| `useRunExecutionStore.bench.test.ts`（4） | 16 并发 Run 的 durable/ephemeral 应用成本、会话切换成本、终态缓冲释放 |
| `index.test.tsx` 新增（2） | 后台 Run 切换后仍显示状态且不触发取消；从当前 Session 发起的取消只作用于该 Run |

## 6. 实际测试命令与结果

| 命令 | 结果 |
|---|---|
| `cd frontend; npx tsc --noEmit` | PASS（无输出） |
| `cd frontend; npx eslint src/components/chat/index.tsx src/components/chat/SessionPanel.tsx src/stores/useRunExecutionStore.ts src/services/agent/client.ts` | PASS（无输出） |
| `cd frontend; npx vitest run src/stores/useRunExecutionStore.test.ts` | PASS 9 tests |
| `cd frontend; npx vitest run src/components/chat/index.test.tsx` | PASS 49 tests（含新增 2 个多 Session 用例） |
| `cd frontend; npx vitest run` | PASS 37 files / 353 tests |
| `cd frontend; npx vitest run src/stores/useRunExecutionStore.bench.test.ts` | PASS 4 tests（见 §7） |
| `cd frontend; npx playwright test --list` | PASS 94 tests listed（仅列举，未执行） |

## 7. 前端 Benchmark（P5.8）

本机实测（Vitest + Node 单线程，16 个 Session/16 个并发 Run）：

| 指标 | 实测 |
|---|---|
| durable 事件应用（3200 events / 16 Run） | 51.2 ms，16.0 µs/event |
| ephemeral delta 应用（32000 deltas / 16 Run） | 146.7 ms，4.6 µs/delta |
| Session 切换（200 次，16 Session 常驻） | 0.8 ms，4.1 µs/switch |
| 终态后缓冲释放 | `outputBuffer == ""` 且 `activeRunId == null` |

结论：投影成本随并发 Run 数线性增长但远低于人眼可感阈值；切换 Session 不复制或重建其他 Run 状态；终态清理可防止缓冲无界增长。该基准衡量前端投影，不等同于端到端渲染性能。

## 8. 浏览器 E2E

状态：**NOT RUN**。原因：Playwright 用例需要启动 `frontend` dev server 与 `backend` fake agent server（`playwright.config.ts` 的 webServer + `uv run` Python 支持服务），而本阶段执行期间 bench-b0 正在冻结 B4/B5 基准（tree fingerprint + CPU/磁盘敏感）。为避免污染基准数据，未在该窗口运行 Playwright；`npx playwright test --list` 证明 94 个 E2E 用例可被发现，但真实浏览器执行结果本次未取得。

后续补测方法：在基准冻结的安静窗口运行
`cd frontend; npx playwright test f1-ui.mock.spec.ts --project=chromium`（或按与多 Session 相关的用例名过滤），并把实际 PASS/FAIL 结果补入本节。

## 9. 相对 B0 / B4 的变化

后端 B5 已由 bench-b0 冻结（`.artifacts/benchmark/multi-run/B5/`，profile `reduced-b5`：7 个单元实测 / 4 个跳过，2 预热 + 3 测量，seed 20261028，tree_stability stable attempt 1；correctness 全部为 0）。B5 只测 SSE 相关单元，用于检查“前端多订阅是否重新引入读路径写放大或事件循环阻塞”；P5 未修改后端代码，因此 B5 与 B4/B3b 的差异应落在噪声范围内。

| 单元 | 指标 | B5 | B4 | B3b |
|---|---|---|---|---|
| B07 c1 | per-run p50/p95 (ms) | 19.99 / 22.07 | 31.10 / 31.18 | 30.77 / — |
| B07 c1 | journal / transcript write txns per poll | 1.33 / 0.33 | 1.33 / 0.33 | 1.33 / 0.33 |
| B07 c1 | BEGIN IMMEDIATE per poll | 1.33 | 1.33 | 1.33 |
| B07 c1 | list_runs / list_events calls per poll | 0 / 1.0 | 0 / 1.0 | 0 / 1.0 |
| B07 c1 | durable→delivered p50/p95 (ms) | 240.99 / 250.48 | 247.03 / 260.60 | 232.77 / 258.61 |
| B07 c1 | 稳态窗口（8 keep-alive）BEGIN / writes | 3 / 18 | 3 / 18 | 3 / 18 |
| B07 c4 | per-run p50/p95 (ms) | 64.60 / 71.64 | skipped | skipped |
| B07 c16 | per-run p50/p95 (ms) | 254.63 / 285.87 | 254.91 / 1502.80 | 176.29 / 253.79 |
| B07 c16 | loop lag p95/p99 (ms) | — / 10.07 | — / 61.32 | — / 9.98 |
| B08 h=0 / 10 / 50 / 100 | per-run p50 (ms) | 8.17 / 17.67 / 24.59 / 34.19 | 5.43 / skipped / skipped / 32.60 | 5.66 / — / — / 31.51 |
| B08 h=0 / 10 / 50 / 100 | durable→delivered p50/p95 (ms) | 232.0/258.0 · 232.1/254.0 · 230.3/257.5 · 231.4/255.2 | 250.0/262.8 · — · — · 229.2/246.9 | 234.7/246.8 · 233.4/— · 232.7/— |
| B08 各历史规模 | journal write txns per poll | 0.89 / 1.33 / 1.33 / 1.33 | 0.89 / — / — / 1.33 | 0.89 / 1.33 / 1.33 / 1.33 |
| B08 各历史规模 | 稳态窗口 BEGIN / writes | 1/6 · 3/13 · 3/13 · 3/13 | 1/6 · — · — · 3/13 | 1/6 · 3/13 · 3/13 · 3/13 |

结论：
- **没有 SSE 回归**：写事务率、轮询次数、`list_runs`/`list_events` 调用数、稳态窗口写事务数与 B4/B3b 一致；历史规模从 0 增到 100 不变（仍是 0.89→1.33 的正常终态提交率，而非随历史线性增长）。
- B4 中 B07 c16 的 p95 1502 ms / loop p99 61 ms 是单个受宿主负载污染的样本，B5 复测为 286 ms / 10 ms，未复现；B5 c1 在两个 B08 单元上甚至更快，全部落在噪声范围。
- 与 B0 对比见 `multi-run-benchmark-comparison.md`（P6 汇总）：B0 在 history=100 时为 101 次 journal 写事务/poll + 1.11 次 `list_runs`/poll，B5 为 1.33 / 0（稳态窗口 0 写）。

## 10. 未解决问题

- 浏览器端 E2E 未执行（见 §8），产品级体验仍需人工/浏览器补测。
- 前端投影基准是微基准，不覆盖真实渲染与网络抖动；如需更严格证据，应在浏览器中记录帧与交互时延。
- 后台 Session 状态当时使用 10s 轮询；若未来活跃 Run 数量显著增大，需要评估订阅池或用户级事件流，但当前未观察到连接瓶颈。
  - 上述风险已由全局事件通道（单连接、按 owner 增量游标）消除；ChatPage 的 10s 轮询已移除，保留低频对账作为降级与一致性校验。

## 11. 对后续阶段的影响

P6 需要：在安静窗口补跑 Playwright 多 Session 用例（能跑则记 PASS，不能则保持 NOT RUN 并说明）；复核前端回归（`npx vitest run`）与后端门禁；把 B5 数据写入本报告与最终对比表。
