# 数据源管理改造契约（2026-11-23）

依据用户指令：后端注册表驱动数据源管理，前端只按后端返回渲染；Archive 默认注册，其他 Provider 严格由实际注册结果决定。

## 1. 文件所有权

Lead（后端）：

- `backend/src/otakuneko_services/provider_management.py`（新，ProviderManager / DTO / 动作）
- `backend/src/otakuneko_backend/provider_api.py`（新，HTTP 路由工厂）
- `backend/src/otakuneko_services/archive_datasets.py`（新增 check_update / activate_ready，保持既有行为）
- `backend/src/otakuneko_backend/provider_directory.py`（改为 manager 驱动，MCP 数据源资源使用同一视图）
- `backend/src/otakuneko_backend/composition.py`（构造 manager，BackendServices 增字段）
- `backend/src/otakuneko_backend/http_api.py`（挂路由、修 `_dataset_context`、MCP directory 数据）
- `backend/src/otakuneko_backend/mcp/server.py`（providers 资源改用 manager）
- `backend/tests/backend/integration/test_provider_management.py`、`test_provider_api.py`

Frontend（teammate）：

- `frontend/src/services/v2/providers.ts`（新）
- `frontend/src/features/Integrations/DataSourceListPage.tsx`、`DataSourceDetailPage.tsx`、`dataSourceData.ts`（新）
- `frontend/src/app/console/integrations/sources/page.tsx`、`sources/[id]/page.tsx`（新路由）
- `frontend/src/features/Integrations/IntegrationsListPage.tsx`（加入口链接，最小改动）
- `frontend/src/features/Integrations/*DataSource*.test.tsx`（新测试）

不改：既有 MCP 相关文件（services/v2/mcp.ts、AddMcpPage、ExternalMcpDetailPage 等）、migrations、harness 包、`features/Settings/DataSettings.tsx`（保持现状）。

## 2. ProviderView JSON（GET 列表项与详情）

```json
{
  "id": "bangumi.archive",
  "name": "Bangumi Archive",
  "kind": "local_archive",
  "builtin": true,
  "registered": true,
  "enabled": true,
  "configured": true,
  "availability": "available",
  "summary": "下载并导入后可用于本地作品检索。",
  "capabilities": ["local_search", "catalog_import", "dataset_manage"],
  "available_actions": ["configure", "check_update", "update"],
  "resource": {
    "installed": true,
    "imported": true,
    "version": "v1",
    "record_count": 2,
    "freshness_seconds": 120,
    "active_dataset": "uuid",
    "last_error_code": null,
    "update_available": false,
    "latest_version": null
  },
  "job": null,
  "detail_path": "/console/integrations/sources/bangumi.archive"
}
```

在线 Provider（如 `bangumi`）：`kind="online_api"`、`builtin=false`、`resource=null`、`availability` 取 `available|needs_configuration|unavailable|error`。

`availability` 枚举：`available`（可用）、`not_ready`（已注册但资源未就绪，如 Archive 未下载）、`needs_configuration`（需要配置）、`unavailable`（停用/不可用）、`error`（最近任务失败）。

`available_actions` 仅由后端计算，前端无授权效力。Archive 可含：`configure`、`download`、`import`、`update`、`retry`、`cancel`、`check_update`。在线 Provider 可含：`configure`、`test_connection`、`authorize`（需要用户 OAuth 授权且尚未绑定时）。

`job` 为当前未终态任务（若存在）：`{"job_id","status","phase","progress","error_code"}`。

## 3. 接口

前缀 `/api/v2/catalog/providers`，仅本地 owner（服务端可信 session；写操作要求 same-origin）。

- `GET /api/v2/catalog/providers` → `{"items": [ProviderView, ...]}`（内置 Archive 永远在首位；其他按注册表实现排序）
- `GET /api/v2/catalog/providers/{provider_id}` → `ProviderView`
- `GET /api/v2/catalog/providers/{provider_id}/configuration` → `{"provider_id": "...", "configuration": {...}}`
- `POST /api/v2/catalog/providers/{provider_id}/actions/{action}`

错误响应统一 `{"error": {"code": "...", "message": "..."}}`；HTTP 400/401/403/404/409/500/502。
错误码：`authentication_required`、`permission_denied`、`not_found`、`invalid_action`、`invalid_request`、`conflict`、`action_unavailable`、`provider_unavailable`、`check_failed`、`internal_error`。

### 3.1 configuration

```json
{
  "provider_id": "bangumi.archive",
  "configuration": {
    "type": "archive_resource",
    "summary": "本地离线数据集；下载并导入后用于本地检索。",
    "fields": [],
    "auth": null,
    "actions": ["check_update", "download", "update"]
  }
}
```

在线 Provider：`type="provider_settings"`，`fields` 可为空（当前仅 env 配置，不提供前端写入），`auth` 为
`{"kind":"api_key"|"oauth_user"|"none","configured":true|false,"authorized":true|false|null}`。
`kind="oauth_user"` 时 `configured` 由服务端按当前 owner/tenant 是否存在 active 账号绑定计算（未绑定即 `needs_configuration` 并给出 `authorize` 动作）。
前端不渲染可写密钥表单；仅展示配置状态与可用动作。

### 3.2 actions

请求体（全部可选）：`{"archive_url": "...", "version": "...", "job_id": "..."}`。

- `download` / `import` / `retry` / `update`：调用 ArchiveDatasetService 安装任务，202 `{"job_id","status","provider_id","action"}`（HTTP 202）。
- `cancel`：body `{"job_id": "..."}`，200 `{"job": {...}}`。
- `check_update`：200 `{"update_available": bool|null, "active_version": string|null, "latest_version": string|null, "checked_at": ISO8601, "error_code": string|null}`。
- `test_connection`（在线 Provider）：200 `{"ok": bool, "error_code": string|null}`。
- `authorize`（在线 Provider，`oauth_user` 且未绑定）：200 `{"provider_id": string, "action": "authorize", "authorization_url": string}`；前端跳转 `authorization_url`。`GET /api/v2/auth/bangumi/callback` 在服务端校验 state、交换 access token 并注册账号绑定，然后 302 回 `/console/integrations/sources/bangumi?provider_authorization=success`（失败带 `error_code`）；access token 不进入浏览器。

前端任务进度轮询复用既有 `datasetService.getJob(job_id)`（`GET /api/v2/catalog/jobs/{job_id}`），不新增轮询协议；终态后重新 `GET provider`。

## 4. Archive 状态映射（后端计算）

| 后端事实 | availability / resource |
|---|---|
| 无任何数据集行 | `not_ready`；installed=false imported=false；actions: configure, download |
| 存在 active 数据集 | `available`；installed=true imported=true；含 versions/record_count/freshness；actions: configure, check_update, update |
| 存在 ready 数据集但非 active | `not_ready`；installed=true imported=false；actions: configure, import, retry |
| 存在未终态 job | availability 保持资源口径；`job` 非空；actions 含 cancel |
| 最新数据集 failed | `error`；last_error_code 非空；actions: configure, retry |
| check_update 得到新 checksum/版本 | `update_available=true`（内存态，重启后可重新检查）；actions 含 update |

## 5. 前端要求（P4）

- 列表页 `/console/integrations/sources`：标题「数据源管理」、副标题「管理作品信息的数据来源」；`ConsoleScrollPage/ConsolePageHeader/ConsoleSectionHeader/ConsoleCard/ConsoleEmptyHint`；卡片显示名称、`内置/在线`标签、状态（中文）、简短 summary、主要操作按钮（配置）。
- 完全按 API 渲染；请求失败显示错误与「重试」；`items` 中不存在的 Provider 不展示；不虚构兜底；Archive 未下载也展示。
- 配置页 `/console/integrations/sources/[id]`：基本信息（名称/类型/来源）、注册/启用/配置状态、资源状态（已安装/已导入/版本/记录数/最近成功）、可用操作按钮、job 进度（phase/百分比若 progress 有 bytes 或 stage 文案）与错误、`刷新`。
- 中文状态文案映射（前端 dataSourceData.ts）：available=可用，not_ready=未就绪，needs_configuration=需要配置，unavailable=不可用，error=异常；resource: 未下载/待导入/可用/更新可用/下载失败/导入失败。
- 操作按钮只渲染 `available_actions` 中的项；动作执行后立即刷新 Provider 与 configuration；job 轮询 1.5s、上限 120 次、离开页面停止。
- 不改 MCP 页面；不新增依赖；沿用 antd + Console 组件；`pnpm typecheck/lint/vitest/build` 通过。

## 6. 测试（P5，后端集成）

必须覆盖：仅 Archive 注册（默认环境）时列表只含 Archive；Archive 未下载/已下载未导入/已导入/更新可用/失败各状态；Bangumi API 未注册不出现；注册但未启用/连接失败的状态（用 fake registry/provider）；多 Provider 顺序；`test_connection` 成功/失败；仅本地 owner 可写（非 owner 403）；请求失败不虚构。
