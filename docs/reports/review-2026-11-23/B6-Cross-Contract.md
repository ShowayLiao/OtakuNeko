# B6 跨层契约审查报告（前端调用 ↔ 后端路由/响应 ↔ 文档契约）

- 批次：2026-11-23 跨层契约 review（B6）
- 仓库：`.`
- 分支：`refactor/unified-tool-registration`，HEAD `6493055`（`6493055930f458d5946a716bac5d628a8286df1b`）
- 审查对象：全部未提交工作区改动（tracked 用 `git diff`；新增文件直接读；删除文件用 `git show HEAD:<path>`）
- 审查方式：只读静态审查（read/grep/glob/git 只读），未运行构建与测试，未修改任何源码
- 审查边界：只查“前端调用 ↔ 后端路由/响应 ↔ 文档契约”的接缝，不重复其他批次对内部逻辑的正确性判断

---

## 一、审查范围

### 前端
- `frontend/src/services/v2/http.ts`（既有传输层，作为契约基准）
- 新增：`services/v2/{mcp,datasets,providers,personal,personal.fixtures}.ts`
- 改动：`services/v2/{catalog,library,types}.ts`
- Agent 侧：`services/agent/client.ts`（SSE + 命令接口）、`services/agent/modelCheck.ts`
- 渲染/消费侧：`lib/activityTimeline.ts`、`lib/runFailure.ts`、`components/chat/*`、`features/Integrations/*`、`features/Models/*`、`features/Personal/*`、`features/Settings/DataSettings.tsx`、`app/collections/page.tsx`、`app/console/**`

### 后端
- `backend/src/otakuneko_backend/http_api.py`（路由表与 catalog/library/mcp/personal/settings 处理器）
- `backend/src/otakuneko_backend/{provider_api,dataset_api,agent_http_api}.py`
- `backend/src/otakuneko_backend/mcp/api.py`（运行时 MCP 注册写接口）
- 契约侧支撑：`harness_core/contracts/{events,compaction,interaction,execution}.py`、`harness_core/events/projector.py`、`harness_application/sessions/service.py`、`otakuneko_services/{provider_management,archive_datasets,business_events,catalog,media_merge}.py`

### 文档
- 未提交 diff：`docs/compatibility/{frontend-protocol,service-contracts,service-ownership,mcp-contract,mcp-capabilities}.md`、`docs/runbooks/{catalog,mcp}.md`
- 未跟踪计划文档（本批契约的事实来源之一）：`docs/plans/2026-11-23-data-source-management-contract.md`、`docs/plans/2026-11-23-mcp-dynamic-registration-contract.md`

### 删除残留
`app/Personal/page.tsx`、`components/header/PersonaHeader.tsx`、`components/sidebar/RoleSidebar.tsx`、`features/Settings/ApiSettings.tsx(+test)`、`components/Modal/RoleImportModal.tsx`、`store/useHasHydrated.ts`

---

## 二、总体结论

**路由级完整对齐，未发现 P0 断链。** 前端所有经 `services/v2/http.ts` `request()` 与 `services/agent/client.ts` SSE `fetch` 发出的调用，都能在 `http_api.py` / `agent_http_api.py` / `provider_api.py` / `dataset_api.py` / `mcp/api.py` 找到**方法 + 路径**匹配的 Route；未发现的 frontend 直连（除 Next 图片代理与 SSE 外）均走统一传输层。请求体键集、响应主形状、鉴权入口（登录上下文 / 非 GET 同源校验 / MCP owner+CSRF / dataset+provider 的 `catalog.manage`）在代码层一致；SSE 事件信封、`durability`/`sequence`/`event.id` 语义与 `activityTimeline` 消费的事件名、payload 字段全部吻合。

**主要风险集中在文档契约与错误信封，不在路由本身。** 共发现 **P0 = 0，P1 = 2，P2 = 11**：

1. **文档与实现矛盾/滞后（P1×1、P2×6）**：MCP “添加服务不调用后端”的表述与新增页面直接调用后端写接口相反；工具数量 6/10 在 3 份文档 + 启动脚本 + 代码间不一致；`§16.7` 漏记 `registered_servers`/`dynamic_registration`；`/catalog/providers*` 四条路由没有任何 `docs/compatibility` 或 runbook 契约；两份计划文档的枚举/错误码/字段与实现漂移。
2. **错误信封不统一（P1×1）**：`GET /mcp/servers/{id}/resources` 用字符串错误体，前端只识别对象错误体，导致文档承诺的稳定错误码在 UI 分支不可达。
3. **前端类型/调用语义潜伏漂移（P2×4）**：`CollectCandidate.expected_revision` 会被后端拒绝、`McpProbeServerView.auth_status` 类型过窄、provider action 未使用客户端 Idempotency-Key、删除 ApiSettings 后的“API 设置”文案残留。

**结论：可合入，但建议合并前修复 2 条 P1**（文档更正 + 错误信封统一）；P2 可按“文档一处/类型一行/文案批量替换”的低成本方式集中处理，不构成阻塞。

---

## 三、问题清单

### P0（阻塞）—— 无

已排除的疑点（记录以避免重复排查）：

- **MCP 写接口 CSRF**：`http_api.py:764-773` `_context` 对非 GET/HEAD/OPTIONS 统一调用 `_require_same_origin`；MCP 路由另加 `deps.require_write` 与 `mcp_owner_context`（`http_api.py:2218-2255`、`mcp/api.py:459-608`），不缺失。
- **provider/dataset 路由鉴权**：`dataset_context` 在 `_context` 基础上为本地 owner 追加 `catalog.manage`（`http_api.py:776-796`），`provider_api.py`/`dataset_api.py` 内再 `require_scope`。
- **`deleteItem`/`DELETE` 带 body**：`http_api.py:1225-1244`（`library_remove` 读取 body 的 `expected_revision`）与 `frontend/src/services/v2/library.ts:92-102` 一致，返回 204。

### P1（应修复）

#### P1-1 文档称“前端添加 MCP 只保存本地草稿（不调用后端）”，实际新增页面直接提交凭据到后端写接口

- **位置**：`docs/compatibility/mcp-capabilities.md:45`（本批新增 addendum）↔ `frontend/src/features/Integrations/AddMcpPage.tsx:187-238`；接口实现 `frontend/src/services/v2/mcp.ts` 的 `probe` / `createServer`；后端路由 `backend/src/otakuneko_backend/mcp/api.py:567-568`
- **证据**：
  - 文档原文（第 45 行）：“…前端“添加 MCP”仍只保存本地草稿（不调用后端）。”
  - `AddMcpPage.tsx:196-208` `handleProbe` 调用 `mcpService.probe(buildMcpServerCandidate(form))`；`:219-231` `handleConfirm` 调用 `mcpService.createServer(buildMcpServerCandidate(form))`；oauth 分支创建成功后 `router.push('/console/integrations/mcp/{server_id}')`。
  - `buildMcpServerCandidate` 会把 `credential: {kind:"bearer",token}` 或 `headers` 放进请求体（`frontend/src/features/Integrations/mcpServerForm.ts:157-184`）。
  - 后端 `mcp/api.py:567` 注册 `POST /api/v2/mcp/servers/probe`，`:568` 注册 `POST /api/v2/mcp/servers`（带 `require_write` + `owner_context`，凭据不回显、不返回 bearer token）。
- **触发路径**：本地登录 → `/console/integrations/add` → 填 endpoint + bearer token → 点“探测”或“添加” → 浏览器发送 `POST /api/v2/mcp/servers/probe` 与 `POST /api/v2/mcp/servers`，凭据离开浏览器并由后端持久化；而按文档描述，第三方 MCP 只应通过 `OTAKUNEKO_MCP_SERVERS_FILE` 在后端注册，前端只编辑本地草稿。
- **影响**：安全相关的文档承诺失效，读者会误判“凭据不会离开浏览器”；同时这批 MCP 运行时写接口（probe/create/get/update/delete/refresh/tools/authorize/revoke）**只存在于未跟踪计划文档** `docs/plans/2026-11-23-mcp-dynamic-registration-contract.md:380-394,516-547`，`docs/compatibility` 未覆盖，后续契约变更缺审查依据。
- **建议**：更正 `mcp-capabilities.md:45`；在 `docs/compatibility/service-contracts.md §16.7` 或 `mcp-contract.md` 增补 MCP 注册接口契约（鉴权/同源、凭据处理与不回显、错误码表），并把计划文档转正或合并。

#### P1-2 `GET /mcp/servers/{id}/resources` 失败体错误码形态不一致，前端稳定错误码分支不可达

- **位置**：`backend/src/otakuneko_backend/http_api.py:2200-2216`；`frontend/src/services/v2/http.ts:95-121`（`parseError`）；`frontend/src/features/Integrations/McpDetailPage.tsx:168-187`（`resourceErrorCopy`）；文档承诺 `docs/compatibility/service-contracts.md:649`
- **证据**：
  - 后端失败体：`{"error": "catalog_unavailable"}`（`:2205`，503）、`{"error": "invalid_request"}`（`:2209`，400）、`{"error": code}`（`:2215`，`unknown_server`/`resource_not_declared` 为 404，其余 502）——`error` 是**字符串**。
  - 前端 `parseError` 只在 `data.error` 为对象且 `code` 为 string 时取 `code`，否则统一 `code = "http_error"`。
  - `McpDetailPage.tsx:170-181` 的 `switch (error.code)` 分支：`resource_not_declared`（“该服务未声明这个数据源”）、`unknown_server`、`catalog_unavailable`、`upstream_unavailable`/`discovery_timeout`。
  - 文档 `service-contracts.md:649` 明确承诺“未声明返回 404 `resource_not_declared`，目录不可用返回 503 `catalog_unavailable`”。
- **触发路径**：打开 `/console/integrations/mcp/server/{server_id}`，读取一个 manifest 未声明 resource 的服务 → 后端返回 404 + 字符串错误体 → 前端 `ApiError.code === "http_error"` → 落入 `default` 通用文案“无法读取该数据源，请稍后重试”，上述 5 个分支成为死代码。
- **影响**：文档承诺的稳定错误语义在 UI 侧丢失，用户无法区分“未声明 / 服务不在目录 / 目录不可用 / 上游超时”；同批其余 v2 端点均使用对象错误体（`http_api.py:410-416`），此处属不一致。
- **建议**：该端点改用 `{"error":{"code":...}}`（与 `_service_error` 统一），或让 `http.ts:parseError` 兼容字符串错误体；二选一后同步文档。推荐前者。

### P2（建议修复/记录）

| 编号 | 问题 | 位置（证据） | 触发路径 / 影响 | 建议 |
|---|---|---|---|---|
| P2-1 | 只读媒体工具数量口径 6 vs 10 不一致 | `docs/compatibility/mcp-contract.md:74-77`（“six…仅列 6 个”）↔ `docs/compatibility/mcp-capabilities.md:27`（10 个）↔ `docs/runbooks/mcp.md:3-6`（10 个）↔ `start_all.ps1:351`（“六只读媒体工具”）↔ 代码 `backend/src/otakuneko_backend/mcp/tools.py:41/67/79/91/103/124/171/184/201/228`（10 个注册） | 验收/运维按 mcp-contract 认为 6 个，与实际 `tools/list`（10 个）及控制台显示不符 | 以代码为准统一为 10，或在 mcp-contract §9 说明“Batch12 冻结 4 + 本批扩展至 10” |
| P2-2 | `§16.7` 未记录 `GET /mcp/servers` 实际返回的 `registered_servers[]` 与 `dynamic_registration{available}` | 文档 `docs/compatibility/service-contracts.md:642-651`、`mcp-capabilities.md:43`（只写 core/servers/providers）↔ 实现 `backend/src/otakuneko_backend/http_api.py:2165-2198` ↔ 前端 `frontend/src/services/v2/mcp.ts:150-152`（`McpServersView` 依赖两字段） | 新字段无 compatibility 契约，只能参考未跟踪计划文档 `docs/plans/2026-11-23-mcp-dynamic-registration-contract.md:380-394` | 把两个字段补进 §16.7（字段级说明即可） |
| P2-3 | 计划文档要求 `GET /servers` 增加 `builtin_servers` 字段，实现未提供，且计划文档内部矛盾 | `docs/plans/2026-11-23-mcp-dynamic-registration-contract.md:380,387`（要求新增）↔ 同文档 `:537 §10`（最终契约未列）↔ 实现 `http_api.py:2165-2198`（无该字段） | 按计划文档实现的消费方读 `builtin_servers` 得到 `undefined`；当前前端未消费，无运行时破坏 | 删除 `:387` 的 `builtin_servers` 描述或补齐实现，并同步 §10 |
| P2-4 | `/catalog/providers*` 四条路由无 `docs/compatibility` 或 runbook 契约 | 实现 `backend/src/otakuneko_backend/provider_api.py:146-161`（GET providers、`/{id}`、`/{id}/configuration`、`POST /{id}/actions/{action}`）；仅计划文档 `docs/plans/2026-11-23-data-source-management-contract.md:69-77,100-107` 有描述；`docs/runbooks/catalog.md:133-145` 只列 datasets/sources/jobs | 后续按 compatibility 文档判断兼容性时无对照；前端 `features/Integrations/dataSourceData.ts` 的实现依据是未跟踪文件 | 把 provider 契约并入 `service-contracts §16` 或 `runbooks/catalog.md` |
| P2-5 | 数据源计划文档枚举/错误码/字段与实现漂移，前端存在死映射 | 文档 `docs/plans/2026-11-23-data-source-management-contract.md:41`（capabilities 含 `catalog_import`）、`:42,63,89,113-118`（actions 含 `configure`）、`:59,61`（availability 含 `unavailable`）、`:77`（错误码 `invalid_action`）、`:76`（错误体含 `message`）↔ 实现 `backend/src/otakuneko_services/provider_management.py:32`（`ARCHIVE_CAPABILITIES=("dataset_manage","local_search")`）、`:36-39`（`_ACCESS` 仅 4 值）、`:116-132`（只抛 `action_unavailable`）、`:242-262`（archive actions 6 个）、`:292-315`（online actions=`test_connection`/空）、`backend/src/otakuneko_backend/provider_api.py:52-55`（错误体仅 code）↔ 前端死映射 `frontend/src/features/Integrations/dataSourceData.ts:23-29`（unavailable 文案）、`:80-92`（configure 标签）、`:229,236`（invalid_action 文案） | 验收按计划文档会判“缺 configure/unavailable 动作”；前端死分支永远走不到 | 以实现为准收敛计划文档与前端映射（或实现补齐），避免验收口径分裂 |
| P2-6 | provider action 未使用客户端 `Idempotency-Key`，重试幂等弱于同批 dataset install | `frontend/src/services/v2/http.ts:59,154`（非 GET 自动生成并发送）↔ `backend/src/otakuneko_backend/provider_api.py:121-129`（action 路由不读取该头）↔ `backend/src/otakuneko_services/provider_management.py:365-367`（`_request_key()` 每次 `uuid4()` 新 key） | `POST /catalog/providers/{id}/actions/download` 网络超时后客户端重试，可能生成新 request key 重复触发；仅靠 `job_already_running`→409 兜底 | action 路由读取 `Idempotency-Key` 并透传稳定 request key，或文档明确该动作不承诺跨请求幂等 |
| P2-7 | `CollectCandidate.expected_revision` 被后端 collect 拒绝（潜伏 400） | 前端 `frontend/src/services/v2/library.ts:37-45`（`:45 expected_revision?: number`）、`:105-107`（`body: input`）↔ 后端 `backend/src/otakuneko_backend/http_api.py:2120-2129`（`_only_keys` 7 键，无 `expected_revision`） | 任何调用方传入 `expected_revision` → 400 `invalid_arguments`；当前唯一调用点 `frontend/src/app/collections/page.tsx:201-209` 未设置，未触发 | 删除前端字段，或后端白名单接受并校验；加一条前端单测固定请求体 |
| P2-8 | `McpProbeServerView.auth_status` 类型只允许 `"configured"`，后端 probe 可返回 `"reauth_required"` | 前端 `frontend/src/services/v2/mcp.ts:186-198`（`:192 auth_status: "configured"`）↔ 后端 `backend/src/otakuneko_backend/mcp/api.py:206-234`（`_probe_payload`，oauth 未授权时 `auth_status="reauth_required"`） | 当前 `AddMcpPage` 对 oauth 跳过 probe（`AddMcpPage.tsx:210-238`）才未触发；一旦开放 oauth probe 或复用到详情页即类型/契约漂移 | 类型放宽为 `"configured" \| "reauth_required"`，同步计划文档 `:540`（写死 configured） |
| P2-9 | MCP 动态注册计划文档称 revoke 后 `auth_status=none`，实现为 `not_configured` | `docs/plans/2026-11-23-mcp-dynamic-registration-contract.md:518` ↔ `backend/src/otakuneko_backend/mcp/registration_service.py:601-623`（置 `auth_status="not_configured"`、`status="reauth_required"`）；`backend/src/otakuneko_backend/mcp/registration_store.py:36-50`（`AUTH_STATUSES` 无 `"none"`） | 前端 `ExternalMcpDetailPage` 只分支 authorized/reauth_required，不影响 UI；错误枚举会误导后续实现 | 文档改为 `not_configured`（或实现按文档，但注册表需先支持 `none`） |
| P2-10 | 删除 `ApiSettings` 后仍有多处“API 设置”文案指路 | 残留文案：`frontend/src/lib/runFailure.ts:28-30`、`frontend/src/components/chat/index.tsx:44,48,176`、`frontend/src/components/chat/ModelSelector.tsx:68`、`frontend/src/components/chat/MessageList.test.tsx:348-350`、`frontend/src/components/chat/index.test.tsx:470`；根 `start_all.ps1:455`（“API管理”）。现状入口：`frontend/src/features/Models/ModelManagementPage.tsx:134` 标题“模型管理”，`frontend/src/components/chat/index.tsx:1916` `onOpenSettings` → `/console/models` | 模型未配置时聊天提示“请到 API 设置配置 Key”，用户找不到该页面 | 文案统一改为“模型管理（/console/models）”，脚本提示同步 |
| P2-11 | `POST /api/v2/agent/models/capabilities` 缺少 compatibility 契约 | 后端 `backend/src/otakuneko_backend/agent_http_api.py:891`（注册）、`:417-444`（响应 `{schema_version,reasoning:{supported,selections,default}}`）；调用方 `frontend/src/services/agent/modelCheck.ts:104`（解析 `:100-128`）；文档 `docs/compatibility/frontend-protocol.md:53` 只记录 `models/check` | 前端按运行中后端能力探测 reasoning 支持；该端点契约变更无审查依据（grep `docs/compatibility` 无匹配） | 在 frontend-protocol.md 补一行（请求/响应/错误码） |

---

## 四、前端调用 → 后端路由 → 文档 对照表

说明：前端路径均相对 `/api/v2`，经 `services/v2/http.ts` 的 `request()`；文档列只列本批相关的已核位置，“既有”表示该路由非本批新增/改动、本次仅核对存在与形状。

### 4.1 本批新增/改动的接缝（逐条）

| # | 前端调用（文件:方法） | 方法 路径 | 后端注册（文件:行/处理器） | 响应/请求契约核对 | 文档依据 | 结论 |
|---|---|---|---|---|---|---|
| 1 | `datasets.ts:listSources` | GET `/catalog/sources` | `dataset_api.py:175` | `{sources: CatalogSourceView[]}`；`archive_datasets.list_sources` = `as_summary()+active_dataset+freshness_seconds`，字段一致 | 计划文档 data-source §3；compatibility/runbook 未记录 | ✅ |
| 2 | `datasets.ts:listDatasets` | GET `/catalog/datasets?source_id=` | `dataset_api.py:176` | `{datasets}`；`_dataset_summary`（`archive_datasets.py:974-991`）与前端 `CatalogDatasetView` 逐字段一致 | 同上 | ✅（文档缺口 P2-4 类） |
| 3 | `datasets.ts:install` | POST `/catalog/datasets/install` | `dataset_api.py:177-181` | 请求体键 `{source_id,version,archive_url}`=`_INSTALL_FIELDS`（`:29`）；`Idempotency-Key`→`request_key`；202 `{job_id,status,source_id,version}` 与 `InstallDatasetAccepted` 一致 | 计划文档 §3.2 | ✅ |
| 4 | `datasets.ts:getJob` | GET `/catalog/jobs/{id}` | `dataset_api.py:182` | `{job: CatalogJobView}`，progress 形状与 `formatJobProgress` 兼容（`{"bytes","total"}`、`record_count`） | 计划文档 | ✅ |
| 5 | `datasets.ts:cancelJob` | POST `/catalog/jobs/{id}/cancel` | `dataset_api.py:183-187` | `{job}` | 计划文档 | ✅ |
| 6 | `providers.ts:list` | GET `/catalog/providers` | `provider_api.py:146` | `{items: ProviderView[]}`，与 `provider_management.py` 视图一致 | 仅计划文档 §2 | ✅（文档缺口 P2-4/P2-5） |
| 7 | `providers.ts:get` | GET `/catalog/providers/{id}` | `provider_api.py:147-151` | 视图未包装（与前端一致）；未知 id → 404 | 同上 | ✅ |
| 8 | `providers.ts:configuration` | GET `/catalog/providers/{id}/configuration` | `provider_api.py:152-156` | `{provider_id, configuration}` | 同上 | ✅ |
| 9 | `providers.ts:runAction` | POST `/catalog/providers/{id}/actions/{action}` | `provider_api.py:157-161` | 请求体仅 `{version,archive_url,job_id}`（`:30`）；返回 `(status,payload)` 原样，动作形状与 `ProviderActionResult` 兼容 | 计划文档 §3.2 | ✅（幂等/枚举漂移 P2-5/P2-6） |
| 10 | `mcp.ts:directory` | GET `/mcp/servers` | `http_api.py:2279`（处理器 `:2165-2198`） | `{core,servers[],registered_servers[],dynamic_registration{available},providers[]}`；`McpServersView` 一致 | `service-contracts §16.7`（缺两字段，P2-2）、计划文档 | ⚠ P2-2 |
| 11 | `mcp.ts:readResource` | GET `/mcp/servers/{id}/resources?uri=` | `http_api.py:2280-2284`（处理器 `:2200-2216`） | 成功 `{server_id,uri,resource}` 与 `McpResourceView` 一致；**失败体为字符串错误码** | `service-contracts.md:649` | ⚠ P1-2 |
| 12 | `mcp.ts:probe` | POST `/mcp/servers/probe` | `mcp/api.py:567` | Candidate 键集=`_CANDIDATE_KEYS`；返回 `{server,tools,tool_count}`，字段与 `McpProbeResultView` 一致（auth_status 类型漂移 P2-8） | 计划文档 `:540` | ✅ |
| 13 | `mcp.ts:createServer` | POST `/mcp/servers` | `mcp/api.py:568` | 201 + `server_view_payload`，与 `McpRegisteredServerView` 一致 | 计划文档 `:541` | ✅ |
| 14 | `mcp.ts:getServer` | GET `/mcp/servers/{id}` | `mcp/api.py:569` | `server_view_payload` | 计划文档 | ✅ |
| 15 | `mcp.ts:updateServer` | PATCH `/mcp/servers/{id}` | `mcp/api.py:570` | `_PATCH_KEYS` 与 `McpServerPatch` 一致；409 `stale_config_revision` 前端有处理（`ExternalMcpDetailPage.tsx:410-430`） | 计划文档 `:543` | ✅ |
| 16 | `mcp.ts:deleteServer` | DELETE `/mcp/servers/{id}` | `mcp/api.py:571` | 204 no-store | 计划文档 `:544` | ✅ |
| 17 | `mcp.ts:probeServer` | POST `/mcp/servers/{id}/probe` | `mcp/api.py:572` | 200 ServerView（probe 语义等同 refresh） | 计划文档 `:545` | ✅ |
| 18 | `mcp.ts:refreshServer` | POST `/mcp/servers/{id}/refresh` | `mcp/api.py:573` | 200 ServerView | 计划文档 | ✅ |
| 19 | `mcp.ts:serverTools` | GET `/mcp/servers/{id}/tools` | `mcp/api.py:574` | `{server_id,tool_count,tools}`；plan `:394` 漏 `tool_count`（小漂移） | 计划文档 `:546` | ✅ |
| 20 | `mcp.ts:authorizeServer` | POST `/mcp/servers/{id}/authorize` | `mcp/api.py:649-653` | `{server_id,authorization_url,state,expires_at}` | 计划文档 `:547` | ✅ |
| 21 | `mcp.ts:revokeServer` | POST `/mcp/servers/{id}/revoke` | `mcp/api.py:654-658` | 200 ServerView；auth_status 文档值漂移 P2-9 | 计划文档 `:518` | ⚠ P2-9 |
| 22 | OAuth 回跳 | GET `/mcp/oauth/callback` | `mcp/api.py:659` | 302 → `/console/integrations/mcp[/{id}]?mcp_authorization=…`，`ExternalMcpDetailPage.tsx:331` 读取一致 | 计划文档 §P5 | ✅ |
| 23 | `personal.ts:getLearningSettings` | GET `/personal/learning-settings` | `http_api.py:2334-2338`（处理器 `:1705+`） | `{subject_ref,settings}`，`_personal_settings_json` 与 `LearningSettings` 一致 | `docs/reports/Personal-P5.md`（无 compatibility 记录） | ✅（文档缺口） |
| 24 | `personal.ts:updateLearningSettings` | PATCH `/personal/learning-settings` | `http_api.py:2339-2343` | 体 `{changes,expected_version,informed}`；409 `revision_mismatch`/`request_key_reused` 映射正确（`:195-329`） | 同上 | ✅ |
| 25 | `personal.ts:listAnalysisTasks` | GET `/personal/analysis-tasks` | `http_api.py:2344-2348` | `{items,next_cursor}` | 同上 | ✅ |
| 26 | `personal.ts:getAnalysisTask` | GET `/personal/analysis-tasks/{id}` | `http_api.py:2349-2353` | `{task}`，`_personal_task_detail` 与 `AnalysisTaskDetail` 一致 | 同上 | ✅ |
| 27 | `catalog.ts:search` | GET `/catalog/search`（+`policy`） | `http_api.py:2267` | `CatalogSearchResult` 新增 `policy/queried_sources/skipped_sources/freshness` 与文档 §16 一致 | `service-contracts §16` | ✅ |
| 28 | `catalog.ts:getMedia` | GET `/catalog/media/{id}`（+`refresh,policy`） | `http_api.py:2268` | 一致 | `service-contracts §16` | ✅ |
| 29 | `catalog.ts:getBroadcasts` | GET `/catalog/media/{id}/broadcasts` | `http_api.py:2269-2271` | 未包装数组；`catalog.py:872-878` 返回 `tuple[BroadcastSlotView,...]` | `service-contracts §16` | ✅ |
| 30 | `library.ts:listItems` | GET `/library/items`（status/tag/media_type/query/limit/after） | `http_api.py:2273`（处理器 `:1188+`） | 参数名/默认值与 `LibraryPage` 一致 | 既有 | ✅ |
| 31 | `library.ts:add/update/removeItem` | POST/PATCH/DELETE `/library/items[/{id}]` | `http_api.py:2274-2276` | 键集与前端完全一致；DELETE 读 body `expected_revision`、返回 204 | 既有 | ✅ |
| 32 | `library.ts:createLocalMedia` | POST `/library/media` | `http_api.py:2272` | 201 `LocalMedia` | 既有 | ✅ |
| 33 | `library.ts:collectCandidate` | POST `/library/collect` | `http_api.py:2277`（处理器 `:2120-2144`） | 201 `CollectedMedia`；键集 7 个，不含 `expected_revision` | `service-contracts §16.5` | ⚠ P2-7 |
| 34 | `library.ts:history` | GET `/library/history` | `http_api.py:2278`（处理器 `:2146-2163`） | `{events,next_sequence}`；`business_events.py:79-95` 字段与 `LibraryHistoryEvent` 一致 | `service-contracts §16.5` | ✅ |
| 35 | `modelCheck.ts:checkModelConnection` | POST `/agent/models/check` | `agent_http_api.py:890`（处理器 `:398-415`） | 体键集恰 `{schema_version,model}`；200 `{schema_version:"1.0",status:"ok"}`；凭据头 `X-Model-Credential` 经 Next 代理转发（`apiProxy.ts:169-192`、`next.config.ts:34`） | `frontend-protocol.md:53` | ✅ |
| 36 | `modelCheck.ts`（capabilities） | POST `/agent/models/capabilities` | `agent_http_api.py:891`（处理器 `:417-444`） | `{schema_version,reasoning:{supported,selections,default}}` 与解析一致 | **无** | ⚠ P2-11 |
| 37 | Agent SSE | GET `/agent/sessions/{sid}/runs/{rid}/events?after=` | `agent_http_api.py:859-863`（处理器 `:300-353,:639-649`） | 见第五节 | `frontend-protocol.md` | ✅ |

### 4.2 既有服务路由（本批仅回归核对，未改动）

以下调用全部经 `services/v2/http.ts`，逐条与 `http_api.py:2260-2333` 路由表比对，**方法/路径全部匹配、未发现断链**：

| 服务 | 调用 | 后端注册 |
|---|---|---|
| `auth.ts` | POST `/auth/setup`、POST `/auth/sessions/local`、GET `/me`、DELETE `/auth/session` | `http_api.py:2260-2266` |
| `progress.ts` | GET/PUT `/progress/{id}`、POST `/progress/{id}/units/{kind}`、DELETE `/progress/{id}/records/{pid}` | `http_api.py:2285-2296` |
| `plans.ts` | GET/POST `/plans`、GET/PATCH/DELETE `/plans/{id}` | `http_api.py:2297-2301` |
| `calendar.ts` | GET/POST `/calendar/entries`、PATCH `/calendar/entries/{id}`、POST `/calendar/entries/{id}/{action}`、POST `/activities`、GET `/media/{id}/activities` | `http_api.py:2302-2311`（cancel/confirm 共用 `{action}` 路由） |
| `settings.ts` | GET/PATCH `/settings` | `http_api.py:2312-2313` |
| `accountSync.ts` | GET/POST `/account-bindings`、POST `/account-bindings/{id}/revoke`、POST `/account-bindings/{id}/snapshots`、GET `/snapshots/{id}` | `http_api.py:2314-2320` |
| `merge.ts` | POST `/merge-previews`、GET `/{id}`、PUT `/{id}/selections`、POST `/{id}/confirmations`、POST `/{id}/commit`、GET `/operations/{id}`、GET `/operations/by-key/{key}` | `http_api.py:2321-2333`；`remove_local` 选项后端已支持（`media_merge.py:492,699`） |
| `agent/client.ts` 命令接口 | sessions 增删查、title、transcript、runs 创建/查询/cancel、approvals、resume、questions/answer | `agent_http_api.py:845-890`；请求体键集/响应形状已逐条核对（见 `docs/compatibility/frontend-protocol.md`） |

> 另外：`frontend/src` 内除 `services/v2/http.ts:157`（统一 JSON 传输）、`services/agent/client.ts:479-482`（SSE）与 `app/api/proxy-image/route.ts:13`（图片代理，非 API 契约）外，**不存在其他直连后端 API 的 fetch/EventSource**；新增页面全部复用服务层。

---

## 五、SSE 事件对照

### 5.1 传输与信封

| 契约点 | 后端 | 前端 | 结论 |
|---|---|---|---|
| 端点/参数 | `agent_http_api.py:639-649`：仅允许 `after`；`Accept` 必须含 `text/event-stream`，否则 400 `invalid_request`；`Last-Event-ID` 与 `after` 同存必须相等 | `services/agent/client.ts:466-559`：`fetch(.../events?after=lastSequence)`，`Accept: text/event-stream` | ✅ |
| 帧格式 | `_event_stream`（`:300-353`）：`event: run.event`；durable 带 `id: <sequence>`，ephemeral 无 id；每 0.25s `: keep-alive`；终态追平后关闭 | 只处理 `frame.event === "run.event"`；durable 要求 `frame.id === String(sequence)` 且递增，跳号→重连；ephemeral 要求 `frame.id === null` 并按 `event_id` 去重（上限 4096） | ✅ |
| 信封字段 | `EventEnvelope.to_dict`（`harness_core/contracts/events.py:186-202`）：`schema_version,event_id,run_id,sequence,occurred_at,event_type,payload_type,durability,step_id,model_call_id,invocation_id,causation_id,correlation_id,payload` | `AgentEventEnvelope`（`client.ts:74-83`）+ `parseEnvelope` 校验 `schema_version==="1.0"`、`durability∈{durable_fact,ephemeral_delta}`、`payload` 对象、`sequence: number\|null` | ✅ |
| durability 约束 | durable 必须 `sequence>=1`，ephemeral `sequence=None`（`events.py:168-171`） | 同上解析 | ✅ |

### 5.2 事件类型与 payload（`activityTimeline` 消费）

| event_type | 后端 payload（键） | 前端消费 | 结论 |
|---|---|---|---|
| `model.started` | `projector.py:213-254`：`model_call_id,context_snapshot_ref,context_snapshot_hash,compaction_count,[context_source_versions],[provider_id],[model_id]` | `lib/activityTimeline.ts:218` | ✅ |
| `model.completed` | `projector.py:256-303`：`model_call_id,decision,finish_reason,usage,latency_ms,first_token_latency_ms,…` | `activityTimeline.ts:231` | ✅ |
| `model.failed` | `projector.py:305-341`：`model_call_id,error_code` | `activityTimeline.ts:245` | ✅ |
| `tool.intent` | `projector.py:480-510`：`invocation_id,capability_id,action_id` | `activityTimeline.ts:259` | ✅ |
| `tool.completed` / `tool.failed` / `tool.unknown_outcome` | `projector.py:512-559`：`invocation_id,status,latency_ms,output_digest,[capability_id],[action_id],[error_category],[error_code]`；预算拒绝路径 `runtime/engine.py:6356-6374` 使用 `ToolStatus.REJECTED="rejected"` + `error_code="budget_exhausted"`（`tools.py:88-91`） | `activityTimeline.ts:275-277`；前端按 `status==="rejected" && (error_code??error_category)==="budget_exhausted"` 归为预算拒绝 | ✅ |
| `approval.requested` | `projector.py:40-69`：`approval_id,invocation_id,capability_id,action_id,expires_at` | `activityTimeline.ts:296` | ✅ |
| `approval.resolved` | `projector.py:71-99`：`approval_id,invocation_id,status`（无 capability_id；前端 `mergeActivity` 保留 requested 行的 capability/action） | `activityTimeline.ts:312`；状态集合 `pending/approved/rejected/expired/revoked/consumed`（`contracts/approval.py:44-50`）与前端 map 一致 | ✅ |
| `context.compaction.started` / `.progress` | `contracts/compaction.py:160-310` 白名单：`operation_id,strategy,ordinal,phase,estimated_tokens_before,estimated_tokens_after,duration_ms,entry_count,summary_version,model_call_id,error_code` | `activityTimeline.ts:330-331`（`extractive-v1` 策略只显示完成行） | ✅ |
| `context.compaction.completed` / `.failed` | 同上 | `activityTimeline.ts:350` / `:374` | ✅ |
| `run.*`（reserved/started/completed/failed/cancelled/timed_out/interrupted/recovering/resumed） | `contracts/events.py:110-135` | 不进 activityTimeline；聊天页用 `GET run_status`（`agent_http_api.py:218-248`）投影，`timed_out→"timeout"`、`succeeded→completed`（`components/chat/index.tsx:87-119`） | ✅ |
| `user_input.requested` / `.answered` | `contracts/interaction.py:602-613` | 前端通过 `run_status.pending_question` 消费；答案提交后端写入 transcript `entry_id=f"{run_id}:answer:{question_id}"`（`harness_application/sessions/service.py:2047`） | ✅ |
| 脱敏 | `SENSITIVE_PAYLOAD_KEYS` 白名单（`events.py:42-65`）；MCP 目录/资源不返回内部 URL/secret/bearer token | 前端无读取敏感字段 | ✅ |

**SSE 结论**：事件名、payload 键、durability/sequence/id 语义、重连与去重规则全部一致，未发现前端消费了后端不存在的事件或字段。

---

## 六、删除残留与死入口

### 6.1 本批删除文件（已核对无残留）

| 删除对象 | 检查结果 |
|---|---|
| `app/Personal/page.tsx`、`components/header/PersonaHeader.tsx`、`components/sidebar/RoleSidebar.tsx`、`components/Modal/RoleImportModal.tsx`、`store/useHasHydrated.ts`、`features/Settings/ApiSettings.tsx(+test)`、`AiSettings` | 全前端 grep 无引用；导航/`APPLayout` 无 `/personal` 死链；`useApiStore` 保留且被 Models/chat 使用 ✅ |
| `/api/v2/personal/*` 与删除的 Personal 页面 | 新 `services/v2/personal.ts` 的路径与页面无关（P5 后端既有路由），无冲突 ✅ |
| 新导航路由 | `consoleNavItems`（`features/AIConsole/nav.ts:17-39`）= personalization/models/integrations，对应 `app/console/**` 页面均存在；后端 `detail_path="/console/integrations/sources/{quote(id)}"` 与 `app/console/integrations/sources/[id]` 对齐 ✅ |

### 6.2 既有死入口（非本批 diff，记录备查）

1. **`/Timetable` 页面仍可进入但依赖已废弃 API**：`frontend/src/app/Timetable/page.tsx` 由 `frontend/src/features/Sidebar/index.tsx:44-50` 进入，页面内 `components/timetable/*` 调用 `services/scheduleService`（内建抛 `"Legacy schedule API was removed"`）与 `services/bangumiService`、`services/CalendarService`，后端无新 API 对应。→ 点击侧栏“课程表”会进入不可用页面。
2. **RSS 弹窗为组件死代码**：`components/collection/CollectionContent.tsx` 引用 `components/Modal/SmartSubscriptionModal.tsx:7` → `services/rss.ts` 调用 `/rss/rules|list|add|upsert|set-rule`（后端 grep 无 `/rss` 路由）；`CollectionContent` 本身无任何页面引用（仅定义）→ 当前不可达，但属于“前端调用无后端路由”的技术债。

---

## 七、配置键两侧对应

| 配置键 | 后端读取/校验 | 启动脚本/文档 | 结论 |
|---|---|---|---|
| `OTAKUNEKO_MCP_INTERNAL_URL` + `OTAKUNEKO_MCP_INTERNAL_SECRET` | `config.py:164-170` 必须成对；URL 须 http(s)、无 userinfo/query/fragment、path 以 `/mcp` 结尾、非 loopback 必须 https（`:172-186`）；secret 无首尾空白且 ≥32 字节（`:188-192`） | `start_all.ps1` 启用条件取决于 SECRET，并注入 `OTAKUNEKO_MCP_ISSUER_URL/RESOURCE_URL/HOST/CATALOG/INTERNAL_URL`；`docs/runbooks/mcp.md:29,55,152` 已文档化 | ✅ |
| `OTAKUNEKO_MCP_SERVERS_FILE` | `config.py:193-195` 必须存在文件 | `docs/runbooks/mcp.md` §Registering（JSON `{id,url,auth,token_env}`、≤20 台/64KiB、URL 须 `/mcp`） | ✅ |
| `OTAKUNEKO_AGENT_ENV` / `OTAKUNEKO_AGENT_BUDGET_MODE` | `config.py:196-201` 枚举校验 | `docs/reports/unbounded-budget-and-journal-metering.md:132,194-200` | ✅ |
| `OTAKUNEKO_CATALOG_ARCHIVE_URL` / `_DATA_ROOT` / `_TRUSTED_HOSTS` | `config.py:221-238`（URL 必须 https；hosts 逗号分隔小写；sqlite 默认 `Path(sqlite).parent/"catalog-archive"`） | `docs/runbooks/catalog.md:145` | ✅ |
| `catalog_archive_max_download_bytes` / `download_timeout_seconds` / `max_redirects` / `checksum_required` | 仅 dataclass 默认值（`config.py` BackendConfig），**无 env 读取** | `docs/runbooks/catalog.md:145` 以“见 BackendConfig”表述 | ⚠ 建议文档明确“不可经环境变量覆盖”，避免运维误配 |
| 前端 | 无新增 env；`/api/v2` 相对路径经 Next 代理（`frontend/next.config.ts:34`） | — | ✅ |

---

## 八、未覆盖区域

1. **未运行构建/测试**（由 Lead 统一执行）：本报告不包含 pytest/vitest/ruff/mypy/构建结论；`frontend/e2e/f1-ui.mock.spec.ts`、`console.mock.spec.ts` 的 mock 是否与真实契约漂移未验证。
2. **后端新增单测内部逻辑**未审（属其他批次职责）。
3. **MCP 注册/OAuth 状态机**（`registration_service.py` 1000+ 行、`oauth_flow.py`）仅核对外投影与关键分支，未审内部迁移一致性。
4. **`docs/adr/ADR-0023~0028`** 未逐条核对（仅作为背景参考）。
5. **既有路由（auth/plans/calendar/progress/settings/accountSync/merge）的 `docs/compatibility` 覆盖**未重新审计，本次仅核对路由存在与形状未变。
6. **`WeeklyPlan`/`DataSettings` 组件内部逻辑与交互**未深挖（非本批契约接缝）。
7. **响应体积/性能**：仅确认 `MAX_RESPONSE_BYTES`→413 机制存在（`http_api.py:91-99`），未压测。

---

## 九、自检（随机 5 条 `file:line` 复核）

报告写完后随机抽取引用做 `read` 复核，均与原文一致：

1. `docs/compatibility/mcp-capabilities.md:45` — 原文确认“…前端“添加 MCP”仍只保存本地草稿（不调用后端）”。
2. `frontend/src/features/Integrations/AddMcpPage.tsx:196-208,219-231` — 确认 `mcpService.probe(...)` 与 `mcpService.createServer(...)` 调用。
3. `frontend/src/features/Integrations/McpDetailPage.tsx:168-187` — 确认 `resourceErrorCopy` 按 `ApiError.code` 分支。
4. `backend/src/otakuneko_backend/http_api.py:2200-2216` — 确认字符串错误体 `{"error": "..."}`。
5. `backend/src/otakuneko_backend/http_api.py:2122-2125` — 确认 collect 的 `_only_keys` 不含 `expected_revision`。
6. `frontend/src/services/v2/library.ts:105-107` — 确认 `body: input` 整体提交。
7. `docs/compatibility/mcp-contract.md:74-77` — 确认“six read-only media tools”。
8. `backend/src/otakuneko_backend/http_api.py:2260-2333` — 逐行确认路由表（本报告 4.2 表引用）。

---

## 十、给合并流程的建议（按优先级）

1. **P1-1**：更正 `docs/compatibility/mcp-capabilities.md:45`，并把 MCP 注册写接口契约补进 `docs/compatibility`。
2. **P1-2**：统一 `GET /mcp/servers/{id}/resources` 的错误信封（推荐后端改对象错误体）。
3. **P2 一次清理**：文档（工具数量、§16.7 字段、provider 路由、计划文档枚举）+ 类型（`auth_status`、`CollectCandidate`）+ 文案（“API 设置”）+ 幂等（provider action 读取 Idempotency-Key）。
4. **既有死入口**（`/Timetable`、RSS 弹窗）建议单开一项技术债处理，不混入本批。
