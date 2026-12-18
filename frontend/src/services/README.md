# Services 模块

前端 API 调用层。业务请求统一走同源 `/api/v2`（见 `v2/http.ts`）：相对路径请求，浏览器自动携带 HttpOnly `otakuneko_session` cookie；不读取 token，也不设置 `Authorization`。非安全方法必须带 `Idempotency-Key`，失败统一抛出 `ApiError`（`status` / `code` / `currentRevision`）。

## 目录

| 路径 | 职责 |
|------|------|
| `client.ts` | 兼容出口，re-export `v2/http` 的 `request` |
| `v2/http.ts` | `/api/v2` 传输层、查询参数、幂等键与 `ApiError` |
| `v2/auth.ts`、`v2/business.ts`、`v2/library.ts`、`v2/calendar.ts`、`v2/settings.ts`、`v2/catalog.ts`、`v2/plans.ts`、`v2/progress.ts`、`v2/merge.ts`、`v2/accountSync.ts` | v2 业务客户端与类型 |
| `agent/client.ts` | Agent 会话、Transcript、Run 状态、approve / cancel / answer |
| `agent/sse.ts` | Agent SSE 事件解析、durable sequence 恢复与重连 |
| `agent/identity.ts`、`agent/modelCheck.ts` | 身份与模型连接检查 |

`bangumiService.ts`、`scheduleService.ts`、`CalendarService.ts`、`dashboard.ts`、`rss.ts` 是仍被页面使用的旧领域服务；新代码优先使用 `v2/` 下客户端。

## 约定

- 不硬编码后端 origin：浏览器请求走同源代理 `frontend/src/app/api/[...path]/route.ts`，由 `server.mjs` 注入可信代理信息。
- 认证、权限与隐私按同源 cookie 会话处理，不在前端持久化凭据。
- 单测使用 Vitest（`pnpm test`）；Agent 流程的浏览器验收使用 Playwright mock/fake 后端（`pnpm test:e2e`）。
