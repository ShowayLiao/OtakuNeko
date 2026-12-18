# MCP Compatibility Record

Updated: 2026-11-10

## Reference implementation

| Component | Version / mode | Result |
|---|---|---|
| Official Python MCP SDK | `mcp==2.3.0` | Locked optional dependency. |
| Transport | Authenticated Streamable HTTP, JSON response, `/mcp` | Loopback Client/Server integration passed. |
| Protocol handshake | SDK Client `mode="legacy"` | Loopback test negotiated MCP `2025-11-25`. |
| Business server | Four read-only tools, exact schemas | Tool listing/calls and strict unknown-field rejection passed. |
| Harness adapter | Pinned URL, exact tool set and input schemas | Loopback success, unknown server, extra tool, and schema drift tests passed. |

## Desktop clients

| Client | Version/configuration | Result |
|---|---|---|
| Claude Code | 2.1.319; VS Code extension native claude.exe, HTTP MCP | PASS: authenticated discovery and actual library_list(limit=5) call against synthetic fixture (user screenshot; interactive, no shell exit code). |
| Cursor | Not installed; optional client check | NOT RUN; no compatibility claim. Not required for Batch12 acceptance. |
| Codex | Not tested; optional client check | NOT RUN; no compatibility claim. Not required for Batch12 acceptance. |

Batch12 requires the SDK client contract suite and the Claude Code interaction above. Cursor and Codex are optional and unverified. Desktop interoperability checks use a synthetic local Business database; no real user database or provider credential was used.

## 2026-11-22 addendum: 媒体数据架构 v2 只读工具

Business MCP server 现暴露 10 个只读工具（见 `backend/src/harness_adapters/business/definitions.py` 与 `backend/src/otakuneko_backend/mcp/tools.py`）：

| Tool | Purpose | Key bounds |
|---|---|---|
| `media_search` | Catalog 搜索，新增 `policy` | limit ≤ 20；policy ∈ auto/local_preferred/online_preferred/offline_only |
| `media_get_detail` / `media_get_relations` / `media_get_broadcasts` | 媒体详情/关系/播出 | 现有约束不变 |
| `library_list` / `library_query` | Library 分页与过滤查询 | limit ≤ 20 / ≤ 100；status、tag、rating、media_type、时间范围 |
| `library_stats` | rating/status/tag 聚合 | 无参数 |
| `library_history` | 业务事件增量读取 | after_sequence、limit ≤ 100、event_types ≤ 16 |
| `media_batch_get` | 批量媒体元数据 | media_ids ≤ 50 |
| `progress_get` | 观看进度 | 现有约束不变 |

- 所有工具经既有 `MCPIdentityMapper` 从 access token 构造 `ServiceRequestContext`，owner 来自可信上下文，工具参数不能指定 `owner_id`；service 层继续执行 `check_context_access`。
- `media_search` 的结果投影新增 `policy`、`queried_sources`、`skipped_sources`、`freshness`，候选含 `source_id`。
- Business harness adapter 的 `_check_tool_directory` 要求工具目录与 `BUSINESS_READ_CAPABILITIES` 精确一致；新增工具必须同时更新 `definitions.py` 中的 capability、wire schema 与工具名映射，否则调用会以 `server_directory_changed` 失败。
- 写操作（收藏、Merge commit、Archive 数据集安装）仍不通过 MCP 暴露：`catalog.manage` 只由 HTTP 适配层为本地 owner 服务端追加。
- `GET /api/v2/mcp/servers` 提供后端 Registry 的实时发现目录：Core 是否可用、内置 Media MCP 是否配置，以及每个服务来自 MCP 自身的名称/描述/版本/图标、`status ∈ connected|connecting|disconnected|error`、真实工具列表（`null` 表示未知、空数组表示 0 个）与页面 Manifest；provider/source 状态仍来自业务 Registry。该接口要求登录，不返回内部 MCP URL、secret 或第三方 bearer token。
- Browser Agent 的系统提示词不含任何工具名、描述或参数说明，只保留跨工具行为规则；工具名/描述/参数只由本次请求的工具列表（`CapabilityDefinition.description` 与 `input_schema`）承载，说明文本维护在 `harness_adapters/business/definitions.py` 与原生工具定义中。因此未配置内部 Media MCP 时提示词完全不变，仅工具列表减少；目录缩减时同理。`notes`/`tags`/`comments` 等业务文本按不可信数据处理。
- 前端 `/console/integrations`、`/console/integrations/mcp/media`、`.../providers/bangumi` 已改为读取该目录与真实账号绑定；第三方 MCP 由后端 `OTAKUNEKO_MCP_SERVERS_FILE` 注册后出现在同一列表并复用 `/console/integrations/mcp/server/<id>` 通用详情页。前端“添加 MCP”已接入后端注册流程：测试连接调用 `POST /api/v2/mcp/servers/probe`，确认添加调用 `POST /api/v2/mcp/servers`（见 `docs/plans/2026-11-23-mcp-dynamic-registration-contract.md` §10）；凭据只随请求体提交，不写入浏览器本地存储。旧版本浏览器本地草稿仅保留为迁移入口（查看、重新提交、清理），新增配置不再保存本地草稿。
- 工具目录一致性、只读投影与 10 工具调用已在真实 PostgreSQL 测试库全量回归（602 passed / 7 skipped）中覆盖；skip 为需 psql/pg_dump 的备份恢复用例与性能 gate 用例。

## 2026-11-26 addendum: local-only media search and the first-party Bangumi MCP

Media MCP 仍是上表的 10 个只读工具，但职责收缩为**本地媒体业务**（ADR-0029）：

- `media_search` 的 capability 为 `otakuneko.media_search` **2.0.0**：输入移除跨来源 `policy`，schema 仍为 `additionalProperties: false`，因此旧的 `policy` 参数会被以 `unknown field` 拒绝，而不是被静默解释成本地查询。它只调用本地 `CatalogService.search_local`，不访问 Bangumi API/Archive、TMDB 或 OpenLibrary，也不做隐式物化或本地写入；可见性维持既有契约（目录搜索返回 public 本地条目，本人私有条目继续经 `library_list`/`library_history` 获取）。结果中的 `queried_sources`/`skipped_sources` 恒为空、`freshness` 为 `snapshot`。
- 新增第二个第一方 MCP server `otakuneko-bangumi`，同样经 `GET /api/v2/mcp/servers` 发现、独立启停：

| Tool | Capability | 说明 |
|---|---|---|
| `bangumi_api` | `bangumi.api` 1.0.0 | 只读 Bangumi REST，32-endpoint allowlist，按 endpoint 校验参数；经受管受限 transport。 |
| `bangumi_reviews` | `bangumi.reviews` 1.1.0 | 社区短评/长评 HTML，固定站点 origin、页数/长度有界；不携带账户凭据。 |

- 两个工具都只依赖 `bangumi.public`：`bangumi.public` 停用时返回结构化 `source_disabled`，即使 `bangumi.archive` 仍可用；Archive 离线查询由 Business API（`GET /api/v2/bangumi/search`、`/subjects/{external_id}`）返回 `source_id`/`freshness`/`dataset_version`，不经过这两个在线工具。MCP 目录的 `source_dependencies` 只读块按工具给出该真实可用性，前端详情页据此显示（Archive-only 时在线工具标为不可用）。

## 2026-12-02 addendum: first-party TMDB MCP (read-only, Batch15)

第 4 个第一方 MCP server `otakuneko-tmdb` 以独立侧车提供只读 TMDB 查询（`OTAKUNEKO_MCP_CATALOG=tmdb`，默认 `127.0.0.1:8003/mcp`），复用后端 `TmdbService`，不进入 Media MCP 目录：

| Tool | Capability | Scope | 说明 |
|---|---|---|---|
| `tmdb_search` | `tmdb.search` | `catalog.read` | 多类型搜索；query 1–200、page ≤ 500、语言；输出 ≤ 96 KiB |
| `tmdb_discover` | `tmdb.discover` | `catalog.read` | 按类型/国家/分类/分页发现；输出 ≤ 96 KiB |
| `tmdb_get_work` | `tmdb.work` | `catalog.read` | 作品/剧集详情；输出 ≤ 64 KiB |
| `tmdb_get_season` | `tmdb.season` | `catalog.read` | 季详情；season 0–1000；输出 ≤ 192 KiB |
| `tmdb_get_episode` | `tmdb.episode` | `catalog.read` | 单集详情；season 0–1000、episode 1–10000；输出 ≤ 192 KiB |

- 5 个能力统一 `READ`/`LOW`、`READ_ONLY_RETRY`、`PARALLEL_SAFE`、idempotency `NONE`、无 approval、`timeout_seconds=10.0`、input 4 KiB、`additionalProperties: false`；`include_adult=false` 服务端强制。
- 启用需多层同时打开：`OTAKUNEKO_TMDB_READ_ALLOWED=true` ∧ `OTAKUNEKO_TMDB_AGENT_ALLOWED=true` ∧ `tmdb.api` 已启用且凭据已配置 ∧ per-owner `agent_mcp_services["otakuneko-tmdb"]=true`（缺键 fail closed）。任一未开则不注册 descriptor、不启动侧车、不授予 capability、0 外部请求；`AGENT_ALLOWED` 依赖 `READ_ALLOWED`，半开配置启动失败。
- 侧车不持有 TMDB 凭据、不读业务数据库、不直连 TMDB；经内部只读 API `/internal/v1/tmdb/*`，服务身份 `otakuneko-tmdb-mcp`（audience = `OTAKUNEKO_MCP_TMDB_URL`）且路径受限，后端 `TmdbService` 再做参数、来源状态与 `catalog.read` 校验。
- 不物化、不缓存磁盘/数据库（`catalog_persistence_allowed=false`），响应 `Cache-Control: no-store`，图片仅返回上游 URL；撤销/关闭即时生效（per-owner 每次 dispatch 复查，已有 Run 不能用历史目录绕过），无残留数据需清理。
- TMDB 响应是不可信第三方数据；工具描述声明外部/只读/不得据此写本地状态。真实 TMDB smoke 需部署者确认许可后执行，默认 NOT RUN；离线 MockTransport 只证明错误映射与凭据隔离。
- 契约与验收：`docs/compatibility/mcp-contract.md` §12、`docs/adr/ADR-0036-tmdb-agent-access.md`、`backend/tests/harness/contracts/test_batch15_tmdb_agent.py`、`docs/reports/TMDB-Agent-Access.md`。
- 默认 Native 工具已不再包含 Bangumi 业务工具：Browser Agent 的 native bundle 是 6 个通用能力（`ask_user`、`host.clock`、`host.user_timezone`、`session.conversation.search`、`session.conversation.expand`、`tool_result.read`）。Bangumi 工具只从该 MCP 暴露，且每次 dispatch 重新检查启用状态（`tool_server_disabled` / `tool_server_availability_unknown`），已运行 Run 不能用历史工具目录绕过停用。

