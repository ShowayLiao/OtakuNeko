# 全局事件、运行状态同步与通知基础设施实施报告（P0–P6）

- 日期：2026-11-25
- 分支：`refactor/unified-tool-registration`（工作区含用户进行中的 MCP/前端改动，本报告只描述本次 P0–P6 相关改动）
- 依据：`docs/reports/global-event-notification-architecture-audit.md`（审计结论）
- 范围：P0 运行状态正确性 → P1 状态与结果投影 → P2 应用级事件基础设施 → P3 前端全局事件客户端 → P4 全局通知基础设施 → P5 聊天接入与 UI → P6 测试/复用/文档收口

> 本报告中的“实测”数字均来自本轮本地执行，命令与结果见第 8、9 节；“目标值”与历史报告中的数字单独标注，不作为本轮实测结果。

## 1. 各阶段完成情况

### P0 运行状态正确性：已完成

| 要求 | 实现 |
|---|---|
| 对账不依据活跃列表缺失推断成功 | `frontend/src/features/GlobalEvents/index.tsx` 的 `reconcileOnce`：先取快照，再对“已知非终态但不在活跃列表”的 Run 调 `POST /api/v2/agent/runs/statuses` 取权威状态；请求失败只重试，不写终态 |
| 单一终态应用入口 | `useRunExecutionStore.applyRunObservation`，`saveRunSnapshot`/`finishRun`/全局事件/per-Run SSE/对账全部经由它 |
| 旧 Run 终态不清除新 Run | `applyRunObservation` 仅在 `session.activeRunId === runId` 时清除活跃指针；非终态仅在指针为空或指向同一 Run 时接管 |
| 终态不可被旧响应复活 | 终态写入后，低 `stateVersion` 或不带版本的非终态观察被忽略 |
| 乱序/版本仲裁 | `RunExecutionState.stateVersion` 单调比较，状态与 activity 同源更新 |
| `timed_out` 映射 | `RunExecutionStatus` 增加 `timed_out`，侧栏与通知按独立语义处理 |
| 对账器生命周期 | 由应用级 `GlobalEventsProvider` 持有（挂载于 `APPLayout`），不依赖 ChatPage 或当前会话；同一标签页唯一实例 |

审计报告中的两处前端根因（单一 watcher slot 在切换会话时被 abort；仅靠 10s `getActiveRuns` 覆盖投影）已消除：ChatPage 的 10 秒轮询已删除，替换为 `useRunExecutionStore.getState().setActiveSession(activeSessionId)` 与全局事件/对账驱动。

### P1 状态与结果投影：已完成

- **P1.1 状态查询**：`SessionService.run_statuses`（批量，≤100，owner 校验，Session 缺失的 Task Run 直接跳过而不是抛错）、`list_session_summaries`（会话摘要 + 最近 Run + 未读投影）；Journal 迁移 v16 增加 `runs.updated_at` 与索引，`latest_runs_for_sessions` 使用 `ROW_NUMBER()` 窗口查询，避免 N+1。
- **P1.2 结果可读契约**：Run 终态与“结果可读”分离。`SessionService._commit_assistant_turn` 完成后调用 `_record_result_readable`，写入 `run.result_readable` 事件（`{run_id, session_id, position, state_version}`）；`_repair_assistant_entries` 在历史修复路径补写（覆盖“终态已提交、assistant 正文尚未写入”的崩溃窗口）。不复制会话正文。
- **P1.3 服务端未读**：Transcript 迁移 v12 增加 `transcript_entries.position` 与 `session_read_state(session_id PK, tenant_id, principal_id, read_position, updated_at)`；未读 = `role='assistant' AND position > read_position`；`POST /api/v2/agent/sessions/{id}/read` 单调推进并钳制到当前最大 position，多标签页以服务端返回值为准。

### P2 应用级事件基础设施：已完成

- **P2.1 事件契约**：`harness_core/contracts/application_events.py`：`ApplicationEvent`（event_id/event_type/source/subject_id/occurred_at/tenant_id/principal_id/sequence/payload/session_id/schema_version），Run payload 白名单 `{run_id,status,state_version,last_durable_sequence,updated_at,session_id,error_code}`；`FORBIDDEN_PAYLOAD_KEYS` 校验拒绝正文/推理/工具输出/凭据类字段。
- **P2.2 事务性 Outbox**：Journal schema v16 `run_state_outbox`，在 `_commit_in_transaction` 的 runs UPSERT 之后同一 `BEGIN IMMEDIATE` 事务内写入；只记录生命周期状态变化（同状态重复提交不写），无 owner 行的 Run 不发布；事务回滚则 Run 状态与事件一起回滚。
- **P2.3 事件源**：`ApplicationEventSource` / `RunProjectionReader` 端口由 `SQLiteRunJournal` 实现；本轮只接入 Run 事件与结果可读事件；Transcript 保留自己独立的 outbox，不与 Journal 序列混用；owner 过滤导致的序号空洞视为正常。
- **P2.4 全局事件 API**：`GET /api/v2/agent/events`（SSE / JSON）、`GET /api/v2/agent/events/snapshot`、`POST /api/v2/agent/runs/statuses`、`POST /api/v2/agent/sessions/{id}/read`。快照先读 head/earliest 再读状态，避免初始化窗口丢事件；`snapshot_required` 处理游标过期；`Last-Event-ID` 与 `after` 冲突返回 400 `invalid_cursor`；15s 心跳；每轮重新解析身份。

### P3 前端全局事件客户端：已完成

- `GlobalEventsProvider` 位于 `ChatNavigationProvider` 内、`MobileNavigationProvider` 外，生命周期与 ChatPage/当前会话无关。
- 单标签页一条全局 SSE（`watchApplicationEvents`），按事件类型分发：`run.state` → `applyRunObservation`；`run.result_readable` → `applyResultReadable`（并在用户正在查看该会话时派发 `otakuneko:chat:result-readable` 让 ChatPage 重新加载并确认已读）。
- 恢复路径：快照优先，断线/游标过期/后端重启（`useConnectionStore` 事件）触发 `reconcileOnce`；60s 低频校验兜底；不会与高频轮询长期并行。
- 保留 per-Run SSE（`agentClient.watchRun`）仅用于当前可见 Run 的正文流。

### P4 全局通知基础设施：已完成

- **P4.1** `notificationService`（`frontend/src/features/Notifications/notificationService.ts`）：通用输入 `{type,title,description,source,dedupeKey,groupKey,duration,action}`，与 Chat/Run 无关；业务模块只调用该入口。
- **P4.2** `chatNotificationPolicy.ts`：可见当前会话正常完成不弹通知；后台结果可读弹完成通知；失败/超时弹对应通知；用户取消默认不弹；历史快照与重放不弹；断线期间产生的结果在恢复后按策略通知；状态应用与是否通知解耦。
- **P4.3** 有界队列：最多 3 条可见、pending 上限 3 条（溢出淘汰最旧 pending），`identityEpoch` 参与去重键，身份切换清空队列与去重表；`sessionStorage` 记录已展示键；React StrictMode 下无重复（服务层单例去重）。
- **P4.4** Toast Bridge 复用现有 `@lobehub/ui` `ToastHost`（未新增 Host）：`placement:'top-right'`、`duration:5000`、hover 暂停（库默认）、可关闭、`actions:[{label:'查看对话'}]`；`style:{marginTop:56}` 避免遮挡页面 header；不抢焦点。
- **P4.5** 导航：`ChatNavigationProvider` 扩展 `registerOpenSession` / `openSession`；点击时校验 `identityEpoch` 与会话存在性，会话不存在则提示并刷新列表，不跨身份打开；非 Chat 页面通过 provider 的兜底路由进入会话。

### P5 聊天接入与 UI：已完成

- 侧栏状态优先级：等待审批/输入（静态图标）> 执行中（Spinner）> 失败/超时（语义图标）> 未读（6–8px 圆点）> 普通。
- Spinner：固定 24px 右侧状态轨道、15px、中性主题色、`motion-reduce:animate-none`；删除按钮不再覆盖状态；旧 CSS 中“hover 隐藏状态”规则已移除。
- 未读：结果可读后由全局事件产生；ChatPage 仅在 `getTranscript` 成功且仍处于该会话时调用已读接口，加载失败不清除。
- 完成通知文案：标题“回复已完成”、描述为会话标题、动作“查看对话”，右上角约 5 秒消失。

### P6 测试、复用与文档收口：进行中（本报告即为收口）

- P6.1 自动化测试：后端新增 3 个测试文件（14 个用例）+ 既有测试适配；前端新增 5 个测试文件（22 个用例）+ store 测试扩展；全量结果见第 8 节。
- P6.2 多标签页：`BroadcastChannel` 尽力去重 + `sessionStorage` 已展示键；明确不承诺并发下严格一次；隐藏标签页同步状态但不主动展示。
- P6.3 性能：已实测 outbox 写放大、提交/查询成本、事件轮询成本（第 9 节）。
- P6.4 复用：新增非 Chat 接入测试（Data Source / Task 来源通过同一通知服务）。
- P6.5 文档：`ARCHITECTURE.md`、`CONTRACTS.md` 新增第十三章；`docs/reports/multi-run-P5-frontend-concurrency.md` 修正“10s 轮询”过期描述；新增 `docs/runbooks/global-events.md`。

## 2. 最终架构图

```mermaid
flowchart LR
  subgraph Backend
    RT[AgentRuntime] -->|commit| J[(Journal SQLite<br/>runs + run_state_outbox)]
    RT -->|assistant entry| T[(Transcript SQLite<br/>entries.position + session_read_state)]
    T -->|result_readable| J
    J --> API1[GET /agent/events<br/>SSE / JSON]
    J --> API2[GET /agent/events/snapshot]
    J --> API3[POST /agent/runs/statuses]
    T --> API4[POST /agent/sessions/:id/read]
    API4 --> T
  end
  subgraph Frontend
    GEP[GlobalEventsProvider<br/>1 connection/tab] -->|run.state| ST[useRunExecutionStore<br/>single Run projection]
    GEP -->|run.result_readable| ST
    GEP -->|reconcile| API3
    ST --> SP[SessionPanel<br/>status + unread]
    GEP --> NP[Chat notification policy]
    NP --> NS[notificationService<br/>bounded queue + dedupe]
    NS --> TB[Toast bridge → existing ToastHost]
    TB -->|查看对话| NAV[ChatNavigationProvider.openSession]
    CHAT[ChatPage per-Run SSE] -->|status/durable events| ST
  end
```

职责边界：Journal 是 Run 状态权威，Transcript 是正文权威；全局事件、对账、per-Run SSE 都只是观察通道；前端只有 `useRunExecutionStore` 一份投影；通知策略不改变状态。

## 3. 关键设计决策与理由

1. **Outbox 放在 Journal 同库同事务，而不是提交后发布**：避免“状态已变但事件丢失”；代价是每次状态提交多一次 INSERT，实测提交均值约 1.15ms（见第 9 节）。
2. **事件序列是全局自增，不是 Run 内序列**：Run 内 `sequence` 无法跨 Run 排序；`run_state_outbox.sequence` 是 owner 作用域内的连续游标，owner 过滤造成的空洞不重连。
3. **结果可读单独建事件，而不是把 `succeeded` 当可读**：Journal 与 Transcript 分库分事务，终态提交后正文可能尚未写入；`run.result_readable` 只在 assistant entry 持久化后产生，未读与通知都挂在它上面。
4. **未读用服务端 `read_position` 而非客户端时间戳**：时间戳无法在多标签页下单调收敛；`MAX(read_position, …)` 且钳制到最大 position，刷新后仍一致。
5. **前端统一仲裁入口 `applyRunObservation`**：所有观察（快照、全局事件、对账、per-Run SSE）共用 `state_version` 规则，避免多写入口互相覆盖；终态只允许“同等或更高版本”的终态覆盖，非终态不能复活终态。
6. **去掉 ChatPage 的 10s 轮询，改为应用级 Provider + 对账器**：轮询既与 SSE 重复，又无法覆盖后台会话；对账器只在初始化/断线/过期/低频校验时工作。
7. **通知队列自建（≤3）而不依赖 Toast 库 limit**：base-ui 超限项会 inert 隐藏，无法表达“排队等待展示”；服务层持有队列与去重，Toast 只是渲染 sink。
8. **单实例语义明确**：SSE 由进程内轮询事件表驱动，未引入跨实例广播；多实例部署需要粘性路由或降级轮询（已在 runbook 记录风险）。

## 4. 新增与修改的 API 契约

| 方法/路径 | 说明 | 关键字段 |
|---|---|---|
| `GET /api/v2/agent/events` | SSE（`Accept: text/event-stream`）或 JSON 一页 | query: `after`/`limit(1..200,默认100)`/`session_id`；SSE `event: agent.event`，`id` = sequence；JSON `{schema_version,events,next_cursor,head,earliest,snapshot_required}`；游标非法 400 `invalid_cursor` |
| `GET /api/v2/agent/events/snapshot` | 初始快照 + 当前游标 | `{schema_version,cursor,earliest_cursor,sessions[],active_runs[]}` |
| `POST /api/v2/agent/runs/statuses` | 批量 Run 状态 | body `{schema_version,run_ids[1..100]}` → `{schema_version,runs[{session_id,...状态投影}]}` |
| `POST /api/v2/agent/sessions/{id}/read` | 推进已读水位 | body `{schema_version,position>=0}` → `{read_position,max_position,unread_count,unread_run_id}` |
| `GET /api/v2/agent/sessions` | 行内新增字段 | `active_run_id,read_position,max_position,unread_count,unread_run_id,last_run{run_id,status,state_version,last_durable_sequence,updated_at,safe_error_code}` |
| `GET /api/v2/agent/sessions/{id}/transcript` | 行内新增 `position` | `{entry_id,run_id,role,content,position,...}` |

全局事件 payload 只含白名单字段；`error_code` 为既有安全错误码集合，`failed` 时才出现。

## 5. 数据库迁移与兼容性

- **Journal schema v15 → v16**：`ALTER TABLE runs ADD COLUMN updated_at TEXT`；索引 `runs_updated_at`、`run_owners_owner_session`；新表 `run_state_outbox(sequence INTEGER PRIMARY KEY AUTOINCREMENT, event_id UNIQUE, event_type, source, subject_id, session_id, tenant_id, principal_id, occurred_at, payload_json)` + 3 个 owner 索引。迁移把 `state_json.updated_at` 回填到新列，旧库可原地升级。
- **Transcript schema v11 → v12**：`transcript_entries` 增加 `position`（回填按原顺序），索引 `transcript_entries_run`、`transcript_entries_session_role_position`；新表 `session_read_state`（FK → `application_sessions`，`ON DELETE CASCADE`）。
- 兼容性：旧客户端忽略新增字段；未读字段缺省为 0；`position` 在 InMemory/SQLite 两侧语义一致（1..n，单调）。
- 回滚：两份迁移均为 additive；回退代码前需保留新列/新表（SQLite 不支持 drop column 的旧版本），或从备份恢复。无破坏性变更。

## 6. 状态、事件、通知与未读的所有权

| 数据 | 所有者 | 路径 |
|---|---|---|
| Run 状态 | Core Runtime → Journal | `harness_core/runtime/engine.py` → `harness_adapters/state/sqlite.py` |
| 全局事件 | Journal Adapter（outbox） | `run_state_outbox` + `ApplicationEventSource` |
| 结果可读 | SessionService（正文持久化后） | `_commit_assistant_turn` / `_repair_assistant_entries` → `record_result_readable` |
| 未读水位 | Application 层 + Transcript | `session_read_state` / `SessionService.mark_session_read` |
| 前端 Run 投影 | `useRunExecutionStore`（唯一） | `applyRunObservation` |
| 通知队列/去重 | 前端应用级 `notificationService` | 与 Chat 解耦 |
| 通知策略 | `chatNotificationPolicy`（可替换） | 不改变状态 |
| 导航动作校验 | `ChatNavigationProvider` + 点击时身份校验 | `openSession` |

## 7. 涉及文件与主要代码路径

后端：
- `backend/src/harness_core/contracts/application_events.py`（新）
- `backend/src/harness_core/ports/application_events.py`（新）
- `backend/src/harness_core/contracts/__init__.py`、`ports/__init__.py`
- `backend/src/harness_adapters/state/schema.py`、`migrations.py`、`sqlite.py`
- `backend/src/harness_application/sessions/transcript.py`、`sqlite_transcript.py`、`service.py`
- `backend/src/otakuneko_backend/agent_http_api.py`

前端：
- `frontend/src/stores/useRunExecutionStore.ts`
- `frontend/src/services/agent/client.ts`
- `frontend/src/features/GlobalEvents/index.tsx`、`projection.ts`（新）
- `frontend/src/features/Notifications/notificationService.ts`、`chatNotificationPolicy.ts`、`NotificationToastBridge.tsx`（新）
- `frontend/src/features/ChatNavigation/index.tsx`
- `frontend/src/app/APPLayout.tsx`
- `frontend/src/components/chat/index.tsx`、`SessionPanel.tsx`、`SessionPanel.module.css`
- `frontend/vitest.config.ts`

测试：`backend/tests/harness/integration/test_application_events.py`、`test_application_events_service.py`、`backend/tests/backend/integration/test_http_agent_events.py`（新）；`frontend/src/features/Notifications/*.test.ts`、`frontend/src/features/GlobalEvents/index.test.ts`（新）；`frontend/src/stores/useRunExecutionStore.test.ts`（扩展）。

文档：`ARCHITECTURE.md`（十三）、`CONTRACTS.md`（十三）、`docs/reports/multi-run-P5-frontend-concurrency.md`、`docs/runbooks/global-events.md`（新）、本报告。

## 8. 测试命令、实际结果与未执行测试

环境：Windows + PowerShell；后端 `backend/` 下 uv 环境（`UV_CACHE_DIR=backend/.artifacts/uv-cache`）；前端 `frontend/` 下 pnpm。

已执行（本轮实际结果）：

| 命令 | 结果 |
|---|---|
| `uv run --locked python -m pytest tests/harness/integration/test_application_events.py tests/harness/integration/test_application_events_service.py tests/backend/integration/test_http_agent_events.py -q` | 14 passed（8 + 2 + 4） |
| `uv run --locked python -m ruff check src` | 0 error |
| `uv run --locked python -m mypy src` | 仅既有无关模块 22 个既有错误，本次涉及模块 0 错误 |
| `uv run --locked python -m pytest tests/harness tests/backend -q` | 2435 passed, 69 failed, 29 skipped（详见下方分类） |
| `pnpm typecheck` | 0 error |
| `pnpm exec vitest run` | 47 files / 426 tests passed（含 ChatPage 49、store 17、Notifications 16、GlobalEvents 6） |
| `pnpm lint` | 仅 `frontend/.tmp/*.cjs` 两个既有脚手架文件报 `require()` 风格错误（未跟踪，非本次改动） |

全量后端套件分类（2435 passed / 69 failed / 29 skipped）：
1. **首跑中由本次改动引入的 8 个失败已全部修复**：读路径额外写事务（2）、Transcript `position` 断言（5）、schema 版本断言（1），修复后相关文件与新增测试定向复跑均通过（25 passed / 14 passed）。
2. **与本改动无关、本轮首次出现于全量串行的顺序问题（约 37 个）**：`test_http_media`、`test_http_trusted_frontend`、`test_internal_business_api`、`test_mcp_directory_api`、`test_personal_forget_http`、`test_provider_management_http`、`test_session_title_end_to_end`、`test_task_run_approval_http` 等，错误为 `AttributeError: 'BackendConfig' object has no attribute 'mcp_bangumi_url'`。该字段与 `http_api._build_mcp_catalog` 的引用均来自用户未提交的 MCP 改动（`git diff` 可证），与 P0–P6 无关；这些文件单独运行（14 passed、29 passed 组合）或与新测试组合运行均通过，属全量串行下的模块/配置类身份问题。
3. **环境代理变量（16 个）**：模型故障注入/模型 host 类测试因本机 `HTTP_PROXY/NO_PROXY`（含 `[::1]`）触发 `httpx.InvalidURL: Invalid port: ':1]'`，与代码无关。
4. **用户进行中的 MCP 工具目录/流式校验改动（约 15 个）**：`test_batch12_mcp_read`、`test_batch09_streaming`、`test_mcp_dynamic_*`、`test_mcp_directory_api` 部分，断言为工具目录状态/错误码差异。
5. **仓库外依赖（1 个）**：`test_standalone` 需要仓库外已安装 business wheel。
6. 上述之外的 `test_media_search` 等仅在全量串行时失败的用例，单独运行通过（顺序/环境相关）。

**未执行测试（NOT RUN，不得宣称已通过）**：
- 浏览器端 E2E：实际尝试 `pnpm exec playwright test --project=fake-backend`，被环境阻塞：playwright `webServer` 启动 `frontend-tls-server.mjs` 时需要 `openssl` 生成临时证书，本机 PATH 无 openssl，进程以 `Error: Command failed: openssl req ...` 退出。另外 `frontend/e2e/support/agent_fake_server.py` 尚未实现本轮新增的 `/agent/events`、`/events/snapshot`、`/runs/statuses`、`/sessions/{id}/read`，即使启动也无法覆盖后台完成通知路径。因此双会话并发、切换会话、后台完成、通知 5s 消失、点击通知跳转、网络断开/恢复、多标签页重复通知、深色/浅色与无障碍均未在浏览器中自动化运行。
- 真实模型/真实 Postgres 路径（29 skipped 中的 DSN/live-model 类）。
- 长时稳定性与生产规模容量压测（仅本地 SQLite 小规模实测）。

## 9. 性能基线与实施后实测

本轮无改动前基线脚本，因此下表只是实施后本地实测，不构成前后对比；目标值来自任务要求，单独列出。测量脚本：`backend/scripts/measure_global_events_perf.py`（本地 SQLite，20 个会话 / 200 个 Run / 每个 Run 2 次状态提交）。同机并发运行整套测试时数值会明显升高（提交均值约 3.2ms），下表采用安静环境的一次测量，并注明波动。

| 指标 | 实测 |
|---|---|
| `reserve` 平均 / p95 | 1.12ms / 1.26ms |
| `commit` 平均 / p95 / max | 1.15ms / 1.34ms / 3.60ms（高负载时均值可达约 3.2ms） |
| `run_state_outbox` 行数 | 400 行（2 行/Run，即每个生命周期状态变化 1 行；token/工具增量/checkpoint 不写） |
| 事件轮询周期成本（position + 增量页） | 平均 0.01ms，max 0.04ms（有界索引查询，不随历史总量线性增长） |
| 会话摘要查询 `latest_runs_for_sessions` | 1 会话 0.07ms / 5 会话 0.25ms / 20 会话 0.94ms（均值，max 1.65ms） |

目标值与达成情况：
- 正常连接下状态事件可见、结果可读到通知 ≤1s：设计上由 SSE 250ms 轮询 + 事件处理链路保证，**未在浏览器端实测**，不宣称已达成。
- 降级轮询一个对账周期内收敛：对账周期 60s 兜底 + 断线事件即时触发，逻辑上满足，未做断网实测。
- 全局连接数不随后台 Run 数增长：单标签页 1 条全局连接（代码约束），未做运行时计数实测。
- 无明显数据库读写放大：outbox 每状态变化 1 行，读路径无额外写（修复后 `record_result_readable` 先读判重）；实测提交成本约 1.1ms，未与无 outbox 版本做 A/B 对比。

## 10. 已解决问题与剩余风险

已解决：
- 后台会话完成后 Spinner 不停（真实根因：单 watcher + 缺对账 + 投影冻结）。
- 旧 Run 终态清除新 Run 活跃指针、旧响应把终态改回 running。
- Run 终态被等同为结果可读导致通知/未读提前。
- 点击会话即清未读、加载失败也清未读。
- 通知跨身份残留、StrictMode 重复、无界队列。
- Toast 遮挡页面 header（下移 56px）。
- 文档中“10s 轮询是后台状态机制”的过期描述。
- 读路径因结果可读修复产生额外写事务（改为先读判重）。

剩余风险：
- `run_state_outbox` 无自动清理策略，长期增长；需按保留窗口清理并保证不早于快照可恢复范围。
- 事件唤醒仍是 250ms 索引轮询，不是提交后推送；高频提交场景需重估。
- 多实例部署未支持（无跨实例广播/粘性路由）。
- 多标签页严格只通知一次不保证（BroadcastChannel 尽力而为）。
- 浏览器 E2E、断网、深浅色/无障碍未自动化验证。
- 全量后端套件仍有与本改动无关的失败（环境代理变量、用户 WIP），交付前需在干净环境复跑确认。

## 11. Task / Data Source / MCP 未来接入指南

1. **状态事件**：业务若已有自己的权威状态库，按同一 `ApplicationEvent` 契约提供独立 durable source（不要复用 Journal 的 sequence），在自有事务内写 outbox，再通过统一 events API 暴露；若只是“聊天相关”状态，复用现有 Run 事件即可。
2. **结果可读**：先确认业务结果已持久化，再发布 `*.result_readable` 类事件；不要用“任务完成”直接推导“结果可读”。
3. **通知**：只调用 `notificationService.notify({type,title,description,source,dedupeKey,groupKey,action})`；不要自建 ToastHost、计时器或队列；`dedupeKey` 必须是稳定业务键（含 Run/Task 标识，不掺入临时 UI 状态）。
4. **导航**：若目标不是聊天会话，为 `openSession` 增加同类注册机制（如 `registerOpenTask`），点击时校验身份与目标存在性。
5. **策略**：业务自己的“是否通知”规则放在独立 policy 模块，保持“事件事实 → 策略 → 通知渲染”三层分离。
6. **迁移清单**：Task 轮询 → 事件驱动（待 Task 侧 outbox）；Data Source 同步完成提示 → 统一通知服务；MCP 连接/审批提示 → 统一通知服务；迁移前不要删除既有轮询，先并行观察再切换。
