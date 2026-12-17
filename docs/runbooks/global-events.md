# 全局事件、运行状态同步与通知

本手册描述 P0–P6 引入的应用级全局事件通道、前端状态对账与通知基础设施的运行边界、排障步骤和已知限制。设计与契约以 `ARCHITECTURE.md` 第十三章、`CONTRACTS.md` 第十三章为准；本手册只覆盖运行与排障。

## 组件与职责

| 组件 | 权威性 | 说明 |
|---|---|---|
| SQLite Journal | Run 状态唯一权威 | `runs` 表与 `run_state_outbox` 在同一事务提交 |
| SQLite Transcript | 会话正文唯一权威 | `position` 与 `session_read_state.read_position` 支撑未读 |
| `GET /api/v2/agent/events` | 派生观察通道 | SSE 增量订阅；JSON 一次页查询；owner 作用域 |
| `GET /api/v2/agent/events/snapshot` | 初始快照 | 会话摘要 + 活跃 Run + 当前 cursor |
| `POST /api/v2/agent/runs/statuses` | 批量权威状态查询 | 对账器用于补齐活跃列表缺失的 Run |
| `POST /api/v2/agent/sessions/{id}/read` | 已读水位 | 单调推进，服务端返回权威结果 |
| `GlobalEventsProvider`（前端） | 前端唯一 Run 状态投影入口 | 单标签页最多一条全局连接，统一走 `applyRunObservation` |
| 通知服务 + Toast Bridge | 通知策略 | 通用输入、有界队列、去重与身份隔离 |

前端不再使用固定 10 秒的全量轮询驱动侧栏。`/runs/active` 与 `/runs/statuses` 只作为对账输入：初始恢复、SSE 断线降级、游标过期恢复与低频一致性校验。

## 状态语义（不要混淆）

1. **Run 已进入终态**：Journal 中 `status` 为 `succeeded/failed/cancelled/timed_out`。
2. **结果可读**：assistant Transcript entry 已持久化，并产生 `run.result_readable` 事件；只有此时才会出现未读标记与完成通知。
3. **结果已读**：前端成功加载对应会话版本并调用已读接口；仅点击会话不算已读。

不要在排障时把 1 当作 2，也不要因为“看起来完成了”手动改未读或伪造终态。

## 排障

### 后台会话完成后 Spinner 不消失

1. 查权威状态：`POST /api/v2/agent/runs/statuses` 带该 `run_id`。若返回终态而侧栏仍旋转，问题在前端投影，不在 Run 状态。
2. 查对账：浏览器 Network 中应看到 `/api/v2/agent/events/snapshot` 或 `/events`；断线后应看到 `/runs/active` + `/runs/statuses` 的对账请求。
3. 查连接：同一标签页只应有一条 `/api/v2/agent/events` 长连接；多条说明 Provider 重复挂载。
4. 确认没有代码用定时器隐藏 Spinner，也没有依据 `/runs/active` 缺失推断成功。

### 没有出现完成通知

1. 确认事件已产生：`run_state_outbox` 中该 Run 的终态事件，以及 `run.result_readable` 事件。
2. 确认策略：当前可见会话且文档可见时，按设计不弹完成 Toast；`cancelled` 默认不通知。
3. 确认去重作用域：去重键包含 `identityEpoch`，切换身份后旧键不可复用。
4. 通知服务可见上限 3 条、pending 上限 3 条，超出的同批通知会被淘汰，这是有界策略而非丢失事件。

### 未读圆点不消失

1. 确认 `POST /api/v2/agent/sessions/{id}/read` 成功且返回的 `read_position` 已推进。
2. 未读只在该会话成功加载后才确认；加载失败不应清除未读。
3. `read_position` 单调推进；多标签页并发下以服务端返回值为准。

### 断线恢复后状态不一致

1. 客户端应先取 `/events/snapshot` 重建投影，再从快照 `cursor` 继续订阅。
2. 若订阅返回 `event: snapshot_required`，说明游标早于可恢复范围：重新取快照即可，不要反复重连。
3. 重复事件按 `sequence` 幂等处理；owner 过滤导致的序号空洞是正常现象，不代表丢事件。

## 已知限制与风险

- 事件流当前的唤醒机制是 250ms 有界索引轮询（复用既有 SSE 惯例），不是数据库提交后推送；高频提交场景需重估为“提交后唤醒”机制。
- `run_state_outbox` 目前没有自动清理策略，表随 Run 生命周期事件线性增长；上线前需要按保留窗口清理，并保证清理不早于快照可恢复范围。
- 多标签页去重是 `BroadcastChannel` + `sessionStorage` 的尽力而为方案，不保证并发下严格只弹一次；隐藏标签页继续同步状态但不主动展示通知。
- 浏览器端 E2E 与真实网络断开场景未在本轮自动化中验证，见实施报告“未执行测试”。
- 跨后端实例部署时，SSE 由单实例内存状态驱动，多实例需要粘性路由或轮询降级；当前部署模型为单实例。

## 验证入口

- 后端单测：`tests/harness/integration/test_application_events*.py`、`tests/backend/integration/test_http_agent_events.py`。
- 前端单测：`src/stores/useRunExecutionStore.test.ts`、`src/features/Notifications/*.test.ts`、`src/features/GlobalEvents/index.test.ts`。
- 性能脚本参考实施报告 P6.3 一节；报告中的实测数字来自本轮本地 SQLite 环境，不代表生产容量规划。
