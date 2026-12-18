# Harness Run Inspector — RI9 批次报告（回放、Health、导出与深链）

- 日期：2026-12-02（Asia/Shanghai）
- 基线：`ab2a197`（branch `refactor/unified-tool-registration`；工作区含用户既有未提交改动）
- 计划：`docs/superpowers/plans/2026-12-01-harness-run-inspector.md`（RI9，行 112–116）
- 契约：`docs/contracts/harness-run-inspector-trace-v1.md`
- 前置批次：RI2（Journal 读侧）、RI3（HTTP/SSE）、RI4–RI7（`run-inspector/` 前端）、RI8（Debug Capture / 传输边界 / Hook 诊断）

## 目标

1. 以 RI2/RI3 的完整性结果和归约规则实现回放相关后端语义：前缀冻结、Health 覆盖区间、受保留范围提示与「最后确认」标记（前端 Store 已具备，后端提供稳定 wire）。
2. 在 `agent_inspector_api.py` 添加安全 `GET export` 与 `GET health`，固定安全 DTO、范围与大小，只使用同一 projection。
3. 在聊天 Run 展示（`ActivityTimeline`）添加普通跨应用深链 `/run-inspector/?session_id=…&run_id=…`；Inspector 打开后由后端按访问时身份重新校验。

## 修改文件

| 文件 | 说明 | SHA256 前 16 |
| --- | --- | --- |
| `backend/src/harness_host/run_inspector.py` | 新增 `health()`/`export()`；`ExportBundle`/`HealthReport`；`EXPORT_MAX_EVENTS=10000`；修复截断快照页 health 误报（`complete_prefix`） | `9E7976FAB24AD7B2` |
| `backend/src/otakuneko_backend/agent_inspector_api.py` | 新增两条 GET 路由与 handler | `D33505190FEF111D` |
| `backend/tests/harness/integration/test_run_inspector_health_export.py` | 服务级测试（新增，431 行） | `B920247AFD45DC2A` |
| `backend/tests/backend/integration/test_http_run_inspector_export.py` | HTTP 级测试（新增，182 行） | `D19AC20C0A371C50` |
| `frontend/src/components/chat/ActivityTimeline.tsx` | 新增可选 `sessionId`/`runId`，展开区渲染深链 `<a>` | `D67AD9642FC96D6D` |
| `frontend/src/components/chat/AgentMessageRenderer.tsx` | 传递 `sessionId`、`runId` | `CDEA7C6E94B6EC64` |
| `frontend/src/components/chat/MessageList.tsx` | 新增并传递 `sessionId`，按消息 Run 传递 `runId` | `AEE75C587751C890` |
| `frontend/src/components/chat/index.tsx` | 传入 `activeSessionId` | `CBC38FD9B76524F0` |

## 新增 API 行为

- `GET /api/v2/agent/sessions/{session_id}/runs/{run_id}/inspector/health`
  - 返回 `{schema_version, health}`；`health` 与 `snapshot.health` 同一结构。
  - `authorize_inspector_run`（SessionService：Session owner + delegation + Run owner 事务内复核）；不可见/不存在 404。
- `GET /api/v2/agent/sessions/{session_id}/runs/{run_id}/inspector/export`
  - 返回 `{schema_version, generated_at, run, through_sequence, earliest_sequence, truncated_events, health, events, operations, relations}`。
  - 与 snapshot/events 使用同一 `_project` 与字段白名单；不含自由文本/参数/工具输出/正文。
  - 后端有界：最多 `EXPORT_MAX_EVENTS=10000` 条事件；超过时返回前缀并置 `truncated_events=true`，Health 只检查该有界前缀。
- 所有响应 `Cache-Control: no-store`；未认证 401、其它人/跨 session 404、无效游标 400（本批无游标参数）。

## 关键修复

- 截断快照页（`has_more=true`）不再误报 `missing_terminal` / `incomplete_operation` / `unknown_effect`：只有完整前缀才检查终态完整性（`complete_prefix = not has_more`）。修复前 RI10 基准中 200 条事件快照会误报 health。
- 导出只读取与 snapshot 相同的 Journal 投影；`ExportBundle` 与 `HealthReport` 均不携带可执行信息。

## 聊天深链

- `ActivityTimeline` 展开区域底部新增：`<a href="/run-inspector/?session_id=…&run_id=…" target="_blank" rel="noreferrer">在 Run Inspector 中查看</a>`；`sessionId`、`runId` 任一缺失不渲染。
- 深链是普通应用内链接（同源），不携带 token/凭据；打开后 Inspector 通过 API 重新认证并校验 Run owner。
- 页面/构建/客户端状态仍分别属于 `frontend/` 与 `run-inspector/`。

## 验收命令与结果（backend/ 与 frontend/）

| 命令 | 退出码 | 结果 |
| --- | --- | --- |
| `cd backend && uv run --locked python -c "import sys; print(sys.executable)"` | 0 | `backend/.venv/Scripts/python.exe` |
| `cd backend && uv run --locked python -m pytest tests/harness/integration/test_run_inspector_health_export.py -q` | 0 | 6 passed |
| `cd backend && uv run --locked python -m pytest`（RI2/RI8/RI9 服务级 + RI3/RI8a HTTP + `test_http_agent_events.py` + `tests/harness/architecture`） | 0 | 64 passed（13.29s） |
| `cd backend && uv run --locked python -m ruff check src/harness_host/run_inspector.py src/otakuneko_backend/agent_inspector_api.py tests/harness/integration/test_run_inspector_health_export.py tests/backend/integration/test_http_run_inspector_export.py` | 0 | All checks passed |
| `cd backend && uv run --locked python -m ruff format --check …`（同上 4 文件） | 0 | 通过（2 文件已格式化） |
| `cd backend && uv run --locked python -m mypy src/harness_host/run_inspector.py src/otakuneko_backend/agent_inspector_api.py` | 0 | Success: 2 files |
| `cd backend && uv run --locked python -m mypy src` | 1 | 既有基线 22 errors / 8 files（`otakuneko_infrastructure`、`otakuneko_services`，非本批引入） |
| `cd frontend && pnpm typecheck` | 0 | 通过 |
| `cd frontend && pnpm exec vitest run src/components/chat/ActivityTimeline.test.tsx src/components/chat/MessageList.test.tsx` | 0 | 2 files / 43 tests passed |

## 未运行 / 限制

- 浏览器端视觉/E2E 未运行（本批为逻辑与接口验收）。
- 导出未追加独立限速/连接配额（沿用既有认证与路由层），RI10 性能门禁记录基准。
- Health 每次请求重算（有界前缀），未做缓存。

## 补充（2026-12-02）：`run-inspector/` 真实 API 接入与 RI9 UI 已完成

由队友 `inspector-ri9` 完成、Lead 独立复跑验收（均在仓库根目录）：

| 命令 | 退出码 | 结果 |
| --- | --- | --- |
| `pnpm --dir run-inspector typecheck` | 0 | `tsc --noEmit` 通过 |
| `pnpm --dir run-inspector test` | 0 | 13 files / 114 tests passed（2026-12-07 复核：24 files / 257 tests passed） |
| `pnpm --dir run-inspector build` | 0 | vite 8.1.5 构建成功 |

- 真实 API 模式：`createHttpInspectorApi`（fetch + ReadableStream SSE、`Last-Event-ID`、指数退避、409→`snapshot_required`→重取快照、身份切换中止旧连接；默认 fixture，`VITE_INSPECTOR_API=http` 切换）。
- RI9 UI：ReplayBar（冻结前缀、首尾/±1/滑块、最后确认水位、保留范围提示、退出回放先刷新 health）、HealthPanel（issue 跳转 operation/relation/event）、导出（Blob 下载，无持久 URL）、深链参数白名单。
- 已知限制：后端无独立 HTTP `/watermark` 路由，客户端以 `GET …/health` 的 `through_sequence` 作为最后确认水位；真实模式仅经 fetch mock 验证，未对运行中的 secure origin 实测。

## 结论

RI9 后端 health/export、截断页 Health 修复、聊天深链均完成并通过测试与静态检查；满足计划中「安全 GET export、固定 DTO/范围、同一 projection、聊天深链」要求，可进入 RI10 最终门禁。
