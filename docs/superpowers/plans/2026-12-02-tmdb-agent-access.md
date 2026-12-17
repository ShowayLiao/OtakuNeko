# TMDB Agent 接入工作包（Batch15）

> 状态：计划，未实施。本工作包只做 **Agent 只读接入**，不改变现有 Business HTTP 的 TMDB 行为。
>
> 上游：[TMDB 源服务计划](./2026-12-01-tmdb-source-service.md)（任务 1–4 已完成）。其 §89 要求：先确认许可覆盖 Agent 使用，再由专门工作包实现独立 MCP 接入、撤销处理与访问控制。本文件即该专门工作包。
>
> 阅读基线：`ARCHITECTURE.md`、`CONTRACTS.md`、`docs/adr/ADR-0001.md`、`docs/migration/MIGRATION.md`、`docs/adr/ADR-0029-source-provider-and-media-business-boundaries.md`、`docs/migration/backend-work-package-rules.md`。MCP 契约与能力见 `docs/compatibility/mcp-contract.md`、`docs/compatibility/mcp-capabilities.md`、`docs/runbooks/mcp.md`。

## 1. 背景与现状

- TMDB 已作为受管 Source（`tmdb.api`）接入 Business HTTP：`backend/src/otakuneko_services/tmdb.py` 的 `TmdbService` 提供 search/discover/work/season/episode，`backend/src/otakuneko_backend/http_api.py` 暴露 5 条 `/api/v2/tmdb/*`。
- Agent 现有首方 MCP 目录只有 `otakuneko-media`、`otakuneko-bangumi`、`otakuneko-personal`。Media MCP 的工具契约明确 `media_search` **never queries external providers**，不得把 TMDB 塞进 Media MCP。
- 因此 Agent 目前完全不能访问 TMDB；本工作包新增第 4 个首方 MCP 服务 `otakuneko-tmdb`（独立侧车），复用 `TmdbService`。
- 参考实现：Bangumi 侧车 `backend/src/otakuneko_backend/mcp/server.py`、`mcp/business_client.py`、`mcp/bangumi_tools.py`、`internal_api.py` 的 `/internal/v1/bangumi/*`、`browser_agent.py` 的 `_bangumi_mcp_wiring`、`http_api.py` 的 `_bangumi_mcp_source_dependencies`。

## 2. 目标与非目标

### 目标

1. 新增独立 MCP 侧车 `otakuneko-tmdb`（catalog 模式 `tmdb`，默认端口 8003），只读消费 TMDB。
2. 侧车不接触 TMDB 凭据、不访问数据库；一切业务判断与凭据使用留在后端进程的 `TmdbService`/Source Registry。
3. 5 个只读能力：`tmdb.search`、`tmdb.discover`、`tmdb.work`、`tmdb.season`、`tmdb.episode`。
4. 双层部署许可 + per-owner 开关，缺省全部关闭；任何一层关闭都不得产生外部请求。
5. 数据源管理页与 MCP 目录页展示 TMDB 的部署许可、来源状态、Agent 开关和署名。
6. 全程离线可重复验证（MockTransport/Fake），真实 smoke 默认 NOT RUN。

### 非目标

- 不做收藏/入库/写入/同步/日历写；不物化 TMDB 条目到本地目录（`catalog_persistence_allowed=False`）。
- 不做按来源到期清理、撤销后数据处理（TMDB 不落库，无需清理；若未来落库另立工作包）。
- 不做 TMDB 图片代理、下载、缓存服务；图片仅返回上游 URL 给前端预览。
- 不做侧车 Docker 化；`compose.local.yml` 维持不启动 MCP 侧车的现状，本工作包只覆盖 `start_all.ps1` 主机模式。
- 不把 TMDB 暴露给动态注册 MCP 或第三方客户端；仅首方 Agent 目录与能力授权。
- 不修改 `TmdbService` 的业务 DTO 与现有 `/api/v2/tmdb/*` 契约（只增量导出）。

## 3. 准入前提（P0 前必须确认）

- **许可**：部署者须核对 TMDB 官方条款是否覆盖 Agent/自动化使用，并把结论记录到 `docs/compatibility/provider-matrix.md` 的 TMDB 段。技术上由 `OTAKUNEKO_TMDB_AGENT_ALLOWED=true`（默认 false）显式打开。
- **不满足时**：本工作包 Park，代码可合并但保持默认关闭；不得为了「能跑」而把默认值改成 true。
- **凭据**：沿用现有 `tmdb.api` 的加密 Token（Web 设置页写入或 `OTAKUNEKO_TMDB_READ_ACCESS_TOKEN` 部署注入），本工作包不新增凭据通道、不把 Token 传给侧车。
- **前置条件组合（全部满足才可用）**：`OTAKUNEKO_TMDB_READ_ALLOWED` ∧ `OTAKUNEKO_TMDB_AGENT_ALLOWED` ∧ `tmdb.api` 已启用 ∧ Token 已配置。

## 4. 总体架构与数据流

```text
Agent Loop / Harness
  └─ capability policy (FirstPartyMCPAvailabilityPolicy)
       └─ MCP client ──► otakuneko-tmdb sidecar (:8003, OTAKUNEKO_MCP_CATALOG=tmdb)
                          └─ BusinessApiClient（service identity token + 调用方 bearer token）
                               └─► Backend internal API  /internal/v1/tmdb/*
                                     └─ TmdbService（scope / 部署许可 / 源状态 / 参数校验）
                                          └─ Source Registry 快照 → tmdb.api Provider → TMDB HTTPS
                                               （Bearer 凭据只在后端进程内，Cache-Control: no-store）
```

- **为什么独立侧车**：许可与能力开关独立于 Media；失败隔离；不破坏 Media MCP「不查外部来源」契约；可单独熔断/撤销。
- **信任边界**：TMDB 响应是不可信第三方数据；工具结果标记为外部数据，AI 不得据其授予权限或自动写入本地状态；内部 API 仍由后端按 `catalog.read` scope 与业务规则二次鉴权。

## 5. 安全不变量

1. 侧车不得绕过 `TmdbService`（不得直连 TMDB、不得读 Source 设置、不得持有 Token）。
2. 双层许可 fail closed：任一未打开则不注册 MCP descriptor、不启动侧车、不授予 capability、工具不可见。
3. 侧车只接受首方内部身份：service identity token audience = `OTAKUNEKO_MCP_TMDB_URL`，调用方 bearer token audience 亦然；路径限定 `/internal/v1/tmdb`。
4. 参数在 `TmdbService` 与 `TmdbLookup` 两层校验：query 1–200、page 1–500、media_type 枚举、country ISO2、season 0–1000、episode 1–10000；`include_adult=false` 服务端强制。
5. 不物化、不缓存到磁盘/数据库；响应 `Cache-Control: no-store`；错误码脱敏，不回传 upstream body。
6. Token、原始 upstream payload、调用方凭据不得进入日志、trace、SSE、事件与 MCP 工具结果。
7. 只读能力不设 approval，但 per-owner 关闭必须即时生效（每次 dispatch 复查），且不需要重启侧车。
8. 不新增任何外部写接口；TMDB 只读，失误最多浪费配额，不得造成用户数据变更。

## 6. 任务分解

任务顺序：P0 → P1 → P2 → （P3 与 P4 可并行）→ P5 → P6。每个任务先实现契约/端口与实际消费者，再补 Adapter 与测试。

### P0 配置与部署基座

文件：

- `backend/src/otakuneko_backend/config.py`
- `start_all.ps1`
- `.env.local.example`、`.env.local`（本机，不提交）
- `docs/runbooks/business-backend.md`、`docs/runbooks/mcp.md`

行为：

1. `BackendConfig` 新增 `tmdb_agent_allowed: bool = False`、`mcp_tmdb_url: str | None = None`；`from_env()` 读 `OTAKUNEKO_TMDB_AGENT_ALLOWED`（默认 `false`）、`OTAKUNEKO_MCP_TMDB_URL`（默认空）。
2. 启动校验：`tmdb_agent_allowed=True` 但 `tmdb_read_allowed=False` → 启动失败并给明确错误（Agent 访问是只读访问的子集，避免半开状态）；`mcp_tmdb_url` 非空时必须同时有 `mcp_internal_secret`，URL 必须 `https` 或 loopback `http`、无 userinfo（复用现有 MCP URL 校验 helper）。
3. `start_all.ps1`：`Get-BasePortPlan` 增加 Tmdb MCP `http://127.0.0.1:8003/mcp`；`Resolve-LocalPortPlan` 的 Reserved/Attempts 纳入 tmdb 端口；启动段仿 Bangumi：设置 `OTAKUNEKO_MCP_TMDB_URL`、`OTAKUNEKO_MCP_TMDB_PORT=8003`、`OTAKUNEKO_MCP_CATALOG=tmdb`，新增窗口标题 `OtakuNeko TMDB MCP`，运行 `uv run --locked python -m otakuneko_backend.mcp.server`，等待端口；`Get-LocalConfigHash` 与复用判断加入 `tmdbMcp` 状态；`tmdbAgentEnabled` 透传 `OTAKUNEKO_TMDB_AGENT_ALLOWED`。
4. 环境样例补 `OTAKUNEKO_TMDB_AGENT_ALLOWED=false`、`OTAKUNEKO_MCP_TMDB_URL=`（标注仅宿主机模式）。

测试/验收：

- 单测 config：默认值、配对校验、URL 校验。
- `start_all.bat check` 能识别 tmdb 端口占用顺延；不启动侧车时后端不受影响。

### P1 内部只读 API

文件：

- `backend/src/otakuneko_backend/internal_api.py`
- `backend/src/otakuneko_backend/http_api.py`（`resolve` 的服务身份/路径/audience 分支）
- `backend/src/otakuneko_backend/config.py`（`mcp_tmdb_url` 已由 P0 提供）
- 新增 `backend/src/otakuneko_backend/mcp/tmdb_serialization.py`（DTO→payload，可选并入 `tmdb_tools.py`）

行为：

1. `create_internal_routes` 新增 5 条 GET：
   - `/internal/v1/tmdb/search?query=&media_type=&page=&language=`
   - `/internal/v1/tmdb/discover?media_type=&country=&category=&page=&language=`
   - `/internal/v1/tmdb/works/{media_type}/{external_id}`
   - `/internal/v1/tmdb/tv/{external_id}/seasons/{season_number}`
   - `/internal/v1/tmdb/tv/{external_id}/seasons/{season_number}/episodes/{episode_number}`
2. handler 仅做 HTTP 解析（`_query_int`/`_required_string` 模式复用）→ 调用 `services.tmdb` 对应方法 → 统一 `{"ok": true, "data": ...}`；异常走现有 `_error`/`safe_error_code` 映射；所有响应 `Cache-Control: no-store`。
3. DTO 序列化显式处理 `tuple` → `list`、`frozen slots dataclass` → dict；不得透传上游原始 payload。
4. `http_api.resolve`：`service_caller_audiences` 增加 `TMDB_MCP_SERVICE_ID → config.mcp_tmdb_url`；`caller_verifiers` 为该 audience 配置验证器；路径分支：`principal_id == TMDB_MCP_SERVICE_ID` 时路径必须 `startswith("/internal/v1/tmdb")`，否则 `permission_denied`；其余 sidecar 规则不变。
5. 内部 API 只注册在内部应用（不做公网暴露），并验证同步/写路由的 scope widening 不适用于 TMDB。

测试：

- 新增 `backend/tests/backend/integration/test_internal_tmdb_api.py`：MockTransport upstream；三类身份（无 service token、错误 audience、非 tmdb 路径）均 401/403；正常调用返回 `ok/data`、`no-store`；非法参数 400；上游 401/404/429/5xx 映射；断言无 Token 出现在响应头/body。
- 扩展 `backend/tests/backend/contracts/test_internal_mcp_identity.py`：TMDB service id 的 audience 与路径限制。

### P2 独立 MCP 侧车

文件：

- `backend/src/harness_adapters/business/definitions.py`（新增 TMDB capability 定义与导出；与 `MEDIA_MCP_CAPABILITIES` 同层，便于 check.py 门禁）
- `backend/src/otakuneko_backend/mcp/tmdb_tools.py`（新增：`TmdbReads` Protocol、`LocalTmdbReads`、`register_tmdb_tools`、DTO→dict）
- `backend/src/otakuneko_backend/mcp/business_client.py`（新增 `TMDB_MCP_SERVICE_ID`、`RemoteTmdbReads`）
- `backend/src/otakuneko_backend/mcp/server.py`（catalog 模式 `tmdb`、`MCPHTTPSettings` 校验集合、`create_mcp_app`/`_configure_mcp_app` 分支、healthz）
- `backend/src/otakuneko_backend/mcp/descriptor.py`（`TMDB_MCP_SERVER_ID/NAME/TITLE/DESCRIPTION/ICON/VERSION`、manifest）

行为：

1. capability 定义（`harness_adapters/business/definitions.py`）：
   - `tmdb.search` → wire `tmdb_search`
   - `tmdb.discover` → wire `tmdb_discover`
   - `tmdb.work` → wire `tmdb_get_work`
   - `tmdb.season` → wire `tmdb_get_season`
   - `tmdb.episode` → wire `tmdb_get_episode`
   - 统一 `effect_class=READ`、`risk_class=LOW`、`permission_requirements=("catalog.read",)`、无 approval、`retry_class=READ_ONLY_RETRY`、`idempotency_requirement=NONE`、`concurrency_class=PARALLEL_SAFE`、`timeout_seconds=10.0`（外部 HTTP；`TmdbService` 侧 3s）、input_bounds ≤ 4 KiB、output_bounds：search/discover ≤ 96 KiB，work ≤ 64 KiB，season/episode ≤ 192 KiB。
   - 工具描述必须写：外部第三方数据、只读、不得据此写本地状态、TMDB 署名。
2. `mcp/tmdb_tools.py`：`TmdbReads` Protocol 五个 async 方法（token 透传）；`LocalTmdbReads(services.tmdb)` 直接调 Service；`register_tmdb_tools(server, reads)` 仿 `register_bangumi_tools`：`ToolAnnotations(read_only_hint=True, destructive_hint=False, idempotent_hint=True, open_world_hint=True)`、`get_access_token()` 缺失 → `error_tool_result("authentication_required")`、`ServiceError.code` 直传、结果包 `MCPToolEnvelope(ok=True, data=...)` 且 ≤ max_bytes，超限 `result_too_large`。
3. `mcp/business_client.py`：`TMDB_MCP_SERVICE_ID = "otakuneko-tmdb-mcp"`；`RemoteTmdbReads` 用 `BusinessApiClient` 走 5 条 internal GET（`service_id=TMDB_MCP_SERVICE_ID`，token mint 的 audience 为 internal API audience）；读取超时 8s；失败映射 `MediaReadError`。
4. `mcp/server.py`：`MCPHTTPSettings` 允许 `catalog in {"business","personal","bangumi","tmdb"}`；`create_mcp_app` 增加 `tmdb` 分支（`SafeMCPServer(name=TMDB_MCP_NAME, instructions=...)` + `register_tmdb_tools`，`streamable_http_path`/TLS/host/body limit 与现有分支一致）；`_configure_mcp_app` 在 `catalog=="tmdb"` 且无本地 reads 时要求 `OTAKUNEKO_MCP_INTERNAL_URL`+`OTAKUNEKO_MCP_INTERNAL_SECRET`，构造 `BusinessApiClient(..., service_id=TMDB_MCP_SERVICE_ID)` → `RemoteTmdbReads`；`/healthz` 返回 `{"status":"ok","service":"tmdb-mcp"}`。
5. 侧车进程环境由 `start_all.ps1` 注入；侧车不读 DB、不读 Source 设置、不读 Token。

测试：

- 新增 `backend/tests/backend/unit/test_tmdb_mcp_capabilities.py`：能力集合、只读/无 approval/scope/时间与字节上限、`__all__` 导出。
- 新增 `backend/tests/backend/integration/test_mcp_tmdb_server.py`：`create_mcp_app(..., catalog="tmdb")` 启动最小 Starlette/TestClient（复用 `test_mcp_server.py` 的认证夹具），工具列表 5 个、`tools/list` 名称正确、未认证 401、调用走 mock reads 返回 envelope、healthz。
- 新增 `backend/tests/backend/integration/test_mcp_tmdb_production_wiring.py`：`BusinessApiClient` + MockTransport 的 remote 路径（断言请求路径 `/internal/v1/tmdb/...`、双层头、`service_id` 对应 token audience）。

### P3 Agent 目录与授权编排

文件：

- `backend/src/otakuneko_backend/descriptor.py`（或 `mcp/descriptor.py` 内）已有常量；新增 TMDB descriptor 构造
- `backend/src/otakuneko_backend/browser_agent.py`
- `backend/src/otakuneko_backend/http_api.py`（`_build_mcp_catalog` 的 descriptor 与 token_factory、`mcp_servers` core flags）
- `backend/src/harness_adapters/business/bundles.py`（复用 `declared_mcp_bundles`，无需改逻辑）

行为：

1. descriptor：`TMDB_MCP_SERVER_ID = "otakuneko-tmdb"`、NAME/TITLE/DESCRIPTION/VERSION 常量；`tmdb_mcp_manifest()`（tools + connection_settings）；`_build_mcp_catalog` 在 `config.tmdb_agent_allowed && config.mcp_tmdb_url` 时加入 `McpServerDescriptor(server_id=TMDB_MCP_SERVER_ID, url=config.mcp_tmdb_url, origin="builtin")`，token_factory 为该 audience mint `MCP_ACCESS_SCOPE` token（principal `otakuneko-catalog`，与 Media/Bangumi 相同）。
2. `browser_agent.py`：`TMDB_MCP_SERVER_ID` 常量、`_TMDB_CAPABILITY_IDS`、`tmdb_mcp_descriptor(config)`、`_tmdb_mcp_wiring(config)`（`BusinessMCPServer(server_id=..., url=config.mcp_tmdb_url, capabilities=TMDB_MCP_CAPABILITIES, wire_tool_names={...}, wire_input_schemas={...}, unwrap_result_data=True)` + `InternalHarnessTokenProvider(secret=config.mcp_internal_secret, audience=url)`）；`browser_agent_tool_grants` 在 `tmdb_agent_allowed` 时追加 capability ids 与 `catalog.read` scope；`build_browser_agent` 把 TMDB bundle 通过 `declared_mcp_bundles` 加入（仅当 backend 配置了 `mcp_tmdb_url` 且 agent allowed）。
3. `FirstPartyMCPAvailabilityPolicy` 的 capability→server 映射加入 5 个 TMDB capability id；`is_enabled` 实现读 per-owner 设置（见 P4）；默认 False。
4. `mcp_servers` core 增加 `tmdb_mcp_configured` 与 `tmdb_server_id`；`servers[*].agent_enabled` 对 `origin=="builtin"` 的 tmdb 同样输出。

测试：

- 扩展 `backend/tests/backend/integration/test_mcp_directory_api.py`：tmdb descriptor 仅在许可+URL 就绪时出现；含 `agent_enabled=false`；无 URL 时不可见。
- 新增 `backend/tests/backend/integration/test_browser_agent_tmdb_tools.py`：未许可时目录无 tmdb、无 capability、0 外部请求；许可+开关开启时 5 个工具可调用；per-owner 关闭后 dispatch 返回 `tool_server_disabled`；断言 Media MCP 目录/工具不受影响。
- 新增 `backend/tests/backend/contracts/test_tmdb_mcp_wiring_contract.py`（可选并入 harness contract）：wire 名与 capability id 一一对应、只读属性。

### P4 per-owner 开关与目录状态

文件：

- `backend/src/otakuneko_services/settings.py`
- `backend/src/otakuneko_backend/http_api.py`（`_FIRST_PARTY_MCP_IDS`、`_agent_mcp_service_settings`、`resolved_agent_capabilities`、`_tmdb_mcp_source_dependencies`）
- `docs/compatibility/mcp-capabilities.md`

行为：

1. `SETTING_DEFAULTS["agent_mcp_services"]` 增加 `"otakuneko-tmdb": False`；`SETTING_VERSIONS` 不变（结构兼容）。
2. `_validate` 与 `set_agent_mcp_service_enabled` 的 allowed ids 增加 `"otakuneko-tmdb"`；setter 的 merge 逻辑沿用。
3. **关键修复**：`_agent_mcp_service_settings` 目前 `value.get(id, True)` —— 新增 tmdb 后，旧存储缺键会默认 True。改为 `value.get(server_id, SETTING_DEFAULTS["agent_mcp_services"].get(server_id, False))`，使缺键 fail closed，同时不改变既有三服务的默认 True 行为。
4. `_FIRST_PARTY_MCP_IDS` 增加 `"otakuneko-tmdb"`；`resolved_agent_capabilities` 在 tmdb 关闭时移除 `TMDB_MCP_CAPABILITIES` 全部 id。
5. 新增 `_tmdb_mcp_source_dependencies(services)`：返回单项 `source_id="tmdb.api"`、`name="TMDB API"`、`registered`、`enabled`、`available`、`status`、`reason`（来自 provider view 的 `availability`/`credential_configured`）、`capabilities=["lookup_search","lookup_detail"]`、`detail_path`、`version`、`freshness_seconds`、`attribution_text`（TMDB 署名）；在 `mcp_servers` handler 中对 `otakuneko-tmdb` 附加 `source_dependencies`。
6. 开关关闭即时生效：`FirstPartyMCPAvailabilityPolicy` 每次 dispatch 调 `first_party_mcp_enabled(context, "otakuneko-tmdb")`；不重启侧车。

测试：

- 扩展 `backend/tests/backend/integration/test_user_settings.py` 或新增 `test_http_tmdb_agent_access.py`：默认关闭、缺键关闭、开启后 `resolved_agent_capabilities` 含 5 个 id、关闭后不含；`mcp_servers` 返回 core flags 与 `source_dependencies`（未启用/缺 Token/可用三态）；写入 `agent_mcp_services` 不覆盖其他服务键。
- `backend/tests/backend/unit/test_tmdb_mcp_source_dependencies.py`：三态映射与 attribution。

### P5 前端（MCP 设置页）

文件：

- `frontend/src/services/v2/mcp.ts` 与类型
- `frontend/src/features/Integrations/IntegrationsListPage.tsx`
- `frontend/src/features/Integrations/McpDetailPage.tsx`
- 复用 `FirstPartyMcpToggle.tsx`（已通用，不改逻辑）
- 测试：`frontend/src/features/Integrations/IntegrationsListPage.test.tsx`、`McpDetailPage.test.tsx`

行为：

1. `mcp.ts` 类型增加 `tmdb_mcp_configured?`、`tmdb_server_id?`，`source_dependencies` 支持 `tmdb.api`；`setAgentEnabled` 无需改。
2. `IntegrationsListPage.tsx:770/811`、`McpDetailPage.tsx:784/812` 把硬编码 `server_id === "otakuneko-bangumi"`（及 media）改为首方集合判断 helper `isFirstPartyMcp(server_id)`；TMDB 与其他首方服务一样显示 Agent 开关。
3. TMDB 详情：展示部署许可（`tmdb_agent_allowed`）、来源状态（未注册/未启用/缺 Token/可用）、语言、path「数据源 → TMDB → 高级配置」填写 Token 的提示、TMDB 署名文本（不展示官方 Logo 资产，纯文字 `powered by TMDB` 类署名按条款文本）。
4. 关闭/开启后只刷新目录状态，不触发 TMDB 外部请求。

测试：

- 列表页：tmdb 出现在首方 MCP 列表、开关可切换、关闭时提示；详情页：tmdb source dependency 三态、attribution 可见、无 Token 明文。
- `pnpm typecheck`、`pnpm test src/features/Integrations/IntegrationsListPage.test.tsx src/features/Integrations/McpDetailPage.test.tsx`。

### P6 批门禁、文档与验收

文件：

- `backend/scripts/batches.json`（新增 `Batch15`）
- `docs/adr/ADR-0036-tmdb-agent-access.md`（新增：默认拒绝、双层许可、独立侧车边界、撤销语义）
- `docs/compatibility/mcp-contract.md`、`mcp-capabilities.md`、`service-ownership.md`（新增 tmdb sidecar 行与 5 能力）
- `docs/runbooks/mcp.md`、`docs/runbooks/business-backend.md`（TMDB Agent 部署开关、侧车启动、故障排查、许可记录）
- `docs/reports/TMDB-Agent-Access.md`（验收报告：命令、退出码、PASS/FAIL/NOT RUN、既有失败归因）
- `backend/tests/harness/contracts/test_batch15_tmdb_agent.py`（capability 定义契约，check.py 可执行）

`Batch15` 建议内容（路径按 `check.py` 规则：`docs/` 与 `CONTRACTS.md` 相对仓库根，其他相对 `backend/`）：

```json
{
  "id": "Batch15",
  "required_files": [
    "scripts/batches.json",
    "src/harness_adapters/business/definitions.py",
    "src/otakuneko_backend/config.py",
    "src/otakuneko_backend/internal_api.py",
    "src/otakuneko_backend/http_api.py",
    "src/otakuneko_backend/browser_agent.py",
    "src/otakuneko_backend/mcp/server.py",
    "src/otakuneko_backend/mcp/business_client.py",
    "src/otakuneko_backend/mcp/tmdb_tools.py",
    "src/otakuneko_services/settings.py",
    "tests/harness/contracts/test_batch15_tmdb_agent.py",
    "tests/backend/unit/test_tmdb_mcp_capabilities.py",
    "tests/backend/unit/test_tmdb_mcp_source_dependencies.py",
    "tests/backend/integration/test_internal_tmdb_api.py",
    "tests/backend/integration/test_mcp_tmdb_server.py",
    "tests/backend/integration/test_browser_agent_tmdb_tools.py",
    "tests/backend/integration/test_http_tmdb_agent_access.py",
    "docs/adr/ADR-0036-tmdb-agent-access.md",
    "docs/superpowers/plans/2026-12-02-tmdb-agent-access.md",
    "docs/reports/TMDB-Agent-Access.md"
  ],
  "required_tests": ["tests/harness/contracts/test_batch15_tmdb_agent.py"]
}
```

## 7. 测试矩阵

| 层面 | 测试 | 关键断言 |
| --- | --- | --- |
| 配置 | P0 config 单测 | 默认 false；agent 允许但只读未允许时启动失败；URL/secret 配对 |
| 内部 API | `test_internal_tmdb_api.py` | 身份/audience/路径限制；参数与错误映射；no-store；无 Token 泄漏 |
| 侧车 | `test_mcp_tmdb_server.py`、`test_mcp_tmdb_production_wiring.py` | 5 工具；认证；remote 路径与双层头；healthz |
| 能力契约 | `tests/harness/contracts/test_batch15_tmdb_agent.py` | 只读/无 approval/scope/上限/导出 |
| 目录与编排 | `test_mcp_directory_api.py`、`test_browser_agent_tmdb_tools.py` | 许可未开不出现；开关即时生效；不触达 Media MCP |
| 设置/开关 | `test_http_tmdb_agent_access.py` | 缺键 fail closed；三态 source_dependencies；不覆盖其他键 |
| 安全 | 同上（并入断言） | 日志/响应/事件无 Token 与 upstream 原文；错误码脱敏 |
| 前端 | 两个指定测试文件 + `pnpm typecheck` | 开关、状态、attribution、无明文 |
| 回归 | 既有 `tests/backend` 全量 + `tests/harness` | 除既有已知失败外无新增失败 |

## 8. 验收命令

后端（`backend/` 目录，解释器须在 `backend/.venv`；本机 `backend/pytest-of-<USER>` ACL 损坏，须显式 basetemp）：

```powershell
uv sync --locked
uv run --locked python -c "import sys; print(sys.executable)"
uv run --locked python -m pytest `
  tests/backend/unit/test_tmdb_mcp_capabilities.py `
  tests/backend/unit/test_tmdb_mcp_source_dependencies.py `
  tests/backend/integration/test_internal_tmdb_api.py `
  tests/backend/integration/test_mcp_tmdb_server.py `
  tests/backend/integration/test_browser_agent_tmdb_tools.py `
  tests/backend/integration/test_http_tmdb_agent_access.py `
  -q --basetemp=.artifacts\pytest-batch15 -p no:cacheprovider
uv run --locked python -m ruff check src/harness_adapters/business/definitions.py src/otakuneko_backend src/otakuneko_services/settings.py tests/backend
uv run --locked python -m mypy src/harness_adapters/business/definitions.py src/otakuneko_backend/config.py src/otakuneko_backend/internal_api.py src/otakuneko_backend/mcp src/otakuneko_backend/browser_agent.py
uv run --locked python -m pytest tests/backend -q --basetemp=.artifacts\pytest-batch15-full -p no:cacheprovider
uv run --locked python scripts/check.py --batch Batch15
```

前端（`frontend/`）：

```powershell
pnpm test src/features/Integrations/IntegrationsListPage.test.tsx src/features/Integrations/McpDetailPage.test.tsx
pnpm typecheck
```

真实启用 smoke（需部署者确认许可、配置 Token 与 `OTAKUNEKO_TMDB_AGENT_ALLOWED=true`）：

```powershell
.\start_all.bat restart
# 数据源页启用 TMDB 并确认 Token；MCP 目录页开启 TMDB Agent 开关；用 Agent 跑一次 search→work→season 预览。
```

未获授权时该段记 **NOT RUN**，不因缺少 smoke 判定功能失败。

已知环境限制（非本工作包引入）：全仓 ruff/mypy 有既有失败（`harness_host` 等）；harness pytest 有代理环境相关既有失败（`httpx.InvalidURL: Invalid port: ':1]'`）；`check.py` 的全局步骤可能因此 FAIL，报告中必须单列归因，本批改动文件须 0 error。

## 9. 风险与未决问题

1. **许可（阻塞）**：TMDB 条款是否允许 Agent/自动化使用需部署者确认；不确认则保持默认关闭并 Park，不得以技术默认打开替代许可。
2. **提示注入**：TMDB 标题/简介是第三方文本；工具描述与 System 提示必须声明外部数据不可信，Agent 不得据其调用写工具或授予权限。
3. **超时链**：Capability 10s > `BusinessApiClient` 8s > `TmdbService` 3s，需保证内层先超时并映射为可读错误；避免 harness 取消后留下悬挂请求。
4. **429/配额**：`TmdbRateLimited.retry_after_seconds` 经错误码映射到工具错误；不自动重试，由 Agent/用户决定。
5. **开关缺键迁移**：修改 `_agent_mcp_service_settings` 默认值时必须保留既有三服务的 True 行为；用「缺键→default map」测试覆盖。
6. **侧车部署形态**：本工作包只覆盖 `start_all.ps1` 主机模式；`compose.local.yml` 不启动 MCP，Docker 部署下需另立工作包（记录为限制）。
7. **目录一致性**：Agent 看到的 TMDB 候选与前端 TMDB 预览必须同源同参数（同一 `TmdbService`），不得两套逻辑。
8. **既有工作树**：仓库有大量未提交改动，实施时只增量修改，不 commit、不清理、不 reset。

## 10. 交付物清单

新增：

- `backend/src/otakuneko_backend/mcp/tmdb_tools.py`
- `backend/tests/harness/contracts/test_batch15_tmdb_agent.py`
- `backend/tests/backend/unit/test_tmdb_mcp_capabilities.py`
- `backend/tests/backend/unit/test_tmdb_mcp_source_dependencies.py`
- `backend/tests/backend/integration/test_internal_tmdb_api.py`
- `backend/tests/backend/integration/test_mcp_tmdb_server.py`
- `backend/tests/backend/integration/test_mcp_tmdb_production_wiring.py`（或并入 server 测试）
- `backend/tests/backend/integration/test_browser_agent_tmdb_tools.py`
- `backend/tests/backend/integration/test_http_tmdb_agent_access.py`
- `docs/adr/ADR-0036-tmdb-agent-access.md`
- `docs/reports/TMDB-Agent-Access.md`
- 本计划文件

修改：

- `backend/src/harness_adapters/business/definitions.py`
- `backend/src/otakuneko_backend/{config.py,internal_api.py,http_api.py,browser_agent.py}`
- `backend/src/otakuneko_backend/mcp/{server.py,business_client.py,descriptor.py}`
- `backend/src/otakuneko_services/settings.py`
- `backend/scripts/batches.json`
- `start_all.ps1`
- `docs/compatibility/{mcp-contract.md,mcp-capabilities.md,service-ownership.md}`
- `docs/runbooks/{mcp.md,business-backend.md}`
- `frontend/src/services/v2/mcp.ts`
- `frontend/src/features/Integrations/{IntegrationsListPage.tsx,McpDetailPage.tsx}` + 两个测试文件
- `.env.local.example`（本机 `.env.local` 不提交）

验收记录：全部命令、退出码、PASS/FAIL/NOT RUN 写入 `docs/reports/TMDB-Agent-Access.md`。
