# Harness Run Inspector — RI3 只读 API 与实时续传

- 日期：2026-12-02（Asia/Shanghai）
- 基线：HEAD `ab2a197`，分支 `refactor/unified-tool-registration`；Python 环境 `backend/.venv`（`backend/` 下 `uv sync --locked`）。
- 计划：`docs/superpowers/plans/2026-12-01-harness-run-inspector.md`（RI3）
- 契约：`docs/contracts/harness-run-inspector-trace-v1.md`；ADR：`docs/adr/ADR-0035-harness-run-inspector.md`

## 目标

在真实 HTTP 认证入口上提供只读 Run Inspector：身份隔离的 Run 列表（keyset）、快照、JSON 事件分页、per-Run SSE（安全 Trace + watermark + 终态补齐），并明确 401/404/400/409 语义；不暴露正文、工具参数、审批理由或 provider 原始数据。

## 修改文件

| 文件 | 变更 | SHA256 前 16 |
| --- | --- | --- |
| `backend/src/harness_host/run_inspector.py` | 新增 `InspectorWatermark`、`RunInspectorService.watermark()`、`issue_replay_cursor()`；`InspectorEventPage` 内部携带 `generation`；列表分页改为多取 1 条判断 has_more（修复末尾页误发 next_cursor） | `C9F92F2D4F2D43BB` |
| `backend/src/otakuneko_backend/agent_inspector_api.py`（新增） | 四条只读路由 + SSE 帧生成 + JSON 错误外壳 | `D5927948BEB8AB48` |
| `backend/src/otakuneko_backend/http_api.py` | `create_app` 新增 `agent_inspector` 注入（实例或 provider）、路由装配、lifespan 默认构造与 `app.state` 暴露 | `FDA032AC5D738C75` |
| `backend/src/harness_adapters/state/inspector_reads.py` | `event_limit` 允许 0（watermark 用） | （沿用 RI2 文件） |
| `backend/tests/backend/integration/test_http_run_inspector.py`（新增） | 7 条 HTTP/SSE 合同测试 | `61907C4328690BC8` |

路由（全部 `Cache-Control: no-store`）：

- `GET /api/v2/agent/inspector/runs?limit=&cursor=`
- `GET /api/v2/agent/sessions/{session_id}/runs/{run_id}/inspector/snapshot?page_size=`
- `GET /api/v2/agent/sessions/{session_id}/runs/{run_id}/inspector/events?after=&through=&limit=&page_token=`
- `GET /api/v2/agent/sessions/{session_id}/runs/{run_id}/inspector/stream?after=`（`Accept: text/event-stream`）

## 关键行为

- 身份：复用 `create_app` 的浏览器 Agent 身份解析（本地 owner 认证入口）；列表走 `SessionService.authorize_inspector_list`，Run 级走 `authorize_inspector_run`（transcript owner + 委托 + Run owner 事务内复核）。
- 游标：HMAC 签名 opaque token，绑定 kind/tenant/owner；runs 游标绑定 `(created_at, run_id)`；replay 游标绑定 `run_id/after/generation`；page token 额外绑定 `through`。
- SSE：仅在该 Run 的读切面上轮询（0.25s）；每轮重验身份与授权；帧 `id` 为事件之后签发的 replay token；`trace.event` 携带安全事件与受影响 upserts，批末 `trace.watermark`，终态再补 `stream.end`；`snapshot_required` 作为 409/SSE control 结束；heartbeat/keep-alive 沿用既有模式。
- 错误：未认证 401 `unauthenticated`；不可见与不存在统一 404 `not_found`；非法/篡改/跨 Run 游标 400 `invalid_cursor`；需要重取快照 409 `snapshot_required`；非法参数 400 `invalid_request`。

## 验收命令与结果

| # | 命令（`backend/` 下） | 退出码 | 结果 |
| --- | --- | --- | --- |
| 1 | `uv sync --locked` | 0 | PASS |
| 2 | `uv run --locked python -m pytest tests/backend/integration/test_http_run_inspector.py tests/backend/integration/test_http_agent_events.py tests/harness/integration/test_run_inspector.py tests/harness/architecture -q --basetemp=.artifacts/pytest-ri3-accept2` | 0 | PASS — 33 passed |
| 3 | `uv run --locked python -m ruff check src/harness_host/run_inspector.py src/otakuneko_backend/agent_inspector_api.py src/otakuneko_backend/http_api.py tests/backend/integration/test_http_run_inspector.py` | 0 | PASS |
| 4 | `uv run --locked python -m ruff format --check`（同四文件） | 0 | PASS |
| 5 | `uv run --locked python -m mypy src/harness_host/run_inspector.py src/otakuneko_backend/agent_inspector_api.py src/otakuneko_backend/http_api.py` | 0 | PASS |
| 6 | 全量 `uv run --locked python -m mypy src` | 1 | FAIL（基线既有 22 errors/8 files，均在 `otakuneko_infrastructure/otakuneko_services`，非本批引入；RI2 报告已记录） |

测试覆盖：

- 未认证四路由 401 + `no-store`；
- 列表 owner 隔离、keyset 翻页不重不漏（本轮修复末尾页游标误发）；
- snapshot 安全投影（无 canary 正文、无 `final_answer`、durable_fact、健康与关系证据）、跨 session 与不存在统一 404；
- events page_token 续页、跨 Run/篡改游标 400、`after+through` 冲突 400；
- SSE 从 JSON 分页得到的 replay 游标回放后续事件、watermark、`stream.end`、无正文泄漏；
- SSE 守卫：无游标 409、缺 Accept 400 `invalid_request`、坏游标 400 `invalid_cursor`、缺失 Run 404；
- 会话删除后 snapshot 404。

## 限制与已知风险

- SSE 每连接每 0.25s 轮询一次读切面；未新增连接数限速/配额（沿用既有认证与连接生命周期），RI10 再评估背压与每连接成本。
- 未实现 `payloads/{slot_id}`、`export`、Health 详情与回放控制（RI8/RI9）。
- 轮询基于 `SessionService` 授权 + Journal 读连接；未验证真实浏览器事件源下的端到端延迟（RI10 性能门禁负责）。
- 前端尚未接入真实 API（RI4–RI7 为 fixture 驱动，接入需按 RI3 精确信封调整 `run-inspector/src/api`）。

## 下一步

RI8（授权详情与补充观测：Debug Capture 策略、chat_completions 传输边界、Hook/LifecycleCallRecord/Context Diff）→ RI9（回放/Health/导出/深链）→ RI10（故障 + 架构 + 性能门禁）。
