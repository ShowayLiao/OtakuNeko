# Backend Service / Infrastructure 所有权与文件归属（Batch11-A2 修订）

日期：2026-10-30。状态：**设计修订，尚未实现**。本文固定业务 Service、Infrastructure、入口的 owner、数据生命周期、共享文件归属与并行工作包规则；当前已知旧 worktree/数据库仍是测试数据，不读取、不导入、不修改、不删除。Batch11-F 仅针对另行指定/核实的真实快照运行一次性 importer。参考提交 `bc1cb8546873e1b59bc9cec118cd04b85e6de92d` 仍为只读。

## 1. 分层与依赖方向

```text
otakuneko_backend（HTTP / MCP handler、组合根、配置）
        │ 只调用 Service；构造 ServiceRequestContext
        ▼
otakuneko_services（业务规则、DTO、错误、ACL、事务边界、Port 定义）
        │ 只依赖业务 Port；不导入 ORM、HTTP/MCP 框架、Core
        ▼
otakuneko_infrastructure（SQLite/PostgreSQL Repository、Provider Adapter、认证适配器、
                         账户 Connector、同步执行、迁移、时钟）
        │ 实现 Port；不反向依赖 handler；不导入 Core
        ▼
业务数据库 / 外部 Provider（TMDB、Open Library、Bangumi）
```

**硬性规则（架构测试在 11-B 建立，11-C/D 复用）：**

- `otakuneko_services` 不导入 `fastapi`、`starlette`、`mcp`、`sqlite3`/ORM、`httpx`、`harness_core`、`harness_adapters`、`harness_host`、`harness_application`、`otakuneko_infrastructure`、`otakuneko_backend`。
- `otakuneko_infrastructure` 不导入 `harness_core`/`harness_adapters`/`harness_host`/`otakuneko_backend`；可以有 `sqlite3`、`httpx`、`zoneinfo` 等实现依赖。
- `otakuneko_backend` 不把 business Repository/DB 行直接暴露给 HTTP/MCP；入口只映射 DTO。
- 业务代码不依赖 Core 的 `ExecutionContext`、Run、Approval、Journal；身份由业务认证适配器构造 `ServiceRequestContext`。
- 新增 Provider/媒体类型不修改 `harness_core`、Library/Progress 主流程或通用 MCP 工具契约。

## 2. 数据与规则 Owner

| Owner | 拥有的数据/规则 | 不拥有 |
|---|---|---|
| **MediaCatalogService** | 内部 media_id、外部引用、标题/别名、实体粒度与关系、类型详情、来源字段/评分、Provider 搜索/详情投影、本地私有媒体创建、身份确认/合并规则 | 用户收藏状态、个人进度、账户绑定、远端镜像、Harness 执行事实 |
| **MediaLibraryService** | `(tenant, owner, media_id)` 收藏状态、个人评分/标签/笔记、来源标签 | 公共媒体身份、类型化进度、Provider 数据 |
| **ProgressService** | 类型化进度（episodic/completion/reading）、单元状态、单位/未知总量、revision | 收藏状态（只读校验存在）、媒体单元定义（Catalog 拥有） |
| **CalendarService** | SourceAiring/Release 以外的用户 MediaPlan、CalendarEvent、ConsumptionActivity 与进度分离；计划/事件/活动分别拥有生命周期 | 来源播出/发行事实（Catalog/Provider 拥有）、Harness Run |
| **Identity/User Service** | 唯一本地 UUID User、ExternalIdentity、服务端 Session、UserProfile | Provider Connection、OAuth 明文凭据、Harness 单独账号 |
| **Users/SettingsService** | 当前用户资料视图与用户偏好设置 | 认证协议、Session token、Provider 连接权限 |
| **AccountSyncService / MediaMergeService** | 不含凭据的账户绑定元数据、只读 Snapshot、Preview/Selection/Decision/Receipt 编排 | 本地 Library/Progress（通过既有事务 Repository 更新）、Provider Token、远端业务写入与 Harness Journal |
| **ProviderRegistry / Provider Adapter** | 静态注册、能力/语言/类型路由、来源存储/限流/错误策略、Archive staging/激活 | 用户数据、Library/Progress 分支、Core Registry |
| **Business Infrastructure** | SQLite/PostgreSQL 方言 Schema/迁移/备份、Repository 实现、认证/Session 适配器、一次性 OAuth state、固定目的地 HTTP 客户端、时钟/ID 生成 | 用户 OAuth Token 持久化、业务规则决策、HTTP 路由语义、两个后端双写 |
| **Backend Entry（HTTP/MCP）** | 认证边界、请求/响应映射、错误 → 协议状态、分页/头、组合根 | 复写业务规则、直接查询 DB/Provider、授予权限 |
| **Harness（Core）** | Run/Invocation/Approval/Checkpoint、工具 Registry/Policy/Executor | 业务库、媒体身份、Provider Registry、用户收藏 |

## 3. 模块与文件归属（避免并行覆盖）

| 路径 | Owner | 说明 |
|---|---|---|
| `backend/src/otakuneko_services/__init__.py` | 11-B | 只导出公共服务 |
| `backend/src/otakuneko_services/context.py` | 11-B | `ServiceRequestContext`、scope/owner ACL 纯函数 |
| `backend/src/otakuneko_services/contracts.py` | 11-B | 公共 DTO/枚举/错误/分页/**Catalog 读取 DTO**（C 只消费，不编辑；新增字段须先改本文并经 A 复核） |
| `backend/src/otakuneko_services/ports.py` | 11-B | **所有**业务 Repository/Identity/Idempotency Port（含 CatalogRepository 接口、CatalogIdentityResolver）；C/D 实现，不编辑 |
| `backend/src/otakuneko_services/library.py` | 11-B | Library Service |
| `backend/src/otakuneko_services/progress.py` | 11-B | Progress Service 与 payload Schema |
| `backend/src/otakuneko_services/calendar.py` | 11-B | Calendar Service、重复规则展开 |
| `backend/src/otakuneko_services/users.py` | 11-B | User 查询/身份映射 |
| `backend/src/otakuneko_services/settings.py` | 11-B | 设置注册表与校验 |
| `backend/src/otakuneko_services/catalog.py` | 11-C | MediaCatalogService、搜索编排、本地媒体/确认/合并 |
| `backend/src/otakuneko_services/provider_contracts.py` | 11-C | Provider DTO/Protocol/错误/StoragePolicy/Registry Port 语义 |
| `backend/src/otakuneko_services/account_sync.py` | Pre-E | 只读绑定与 Snapshot Service（只依赖 ports/contracts） |
| `backend/src/otakuneko_services/media_merge.py` | Pre-E | Preview/Selection/Confirmation/Commit/Receipt 编排，复用 Repository UoW |
| `backend/src/otakuneko_infrastructure/database.py` | 11-B | 连接、pragmas、事务、迁移执行器 |
| `backend/src/otakuneko_infrastructure/migrations/sqlite/`、`migrations/postgresql/` | 11-B/E | 各自独立的有序业务 Schema migration set；逻辑版本对齐，DDL 方言分开 |
| `backend/src/otakuneko_infrastructure/repository_sets/{sqlite,postgresql}.py` | 11-B/E | 同一 Port 的双方言 Repository 组合 |
| `backend/src/otakuneko_services/identity.py`、`backend/src/otakuneko_infrastructure/identity.py` | 11-B | ExternalIdentity、User、Session lifecycle 与 Authentication Port 实现 |
| `backend/src/otakuneko_infrastructure/repositories.py` | 11-B | Users/Settings/Library/Progress/Calendar/Idempotency Repo 实现 |
| `backend/src/otakuneko_infrastructure/auth.py` | 11-B | 已验证凭据映射至 AuthenticatedPrincipal/ServiceRequestContext；会话与委托复验；具体协议在 Application/Auth Adapter |
| `backend/src/otakuneko_infrastructure/catalog_repository.py` | 11-C | CatalogRepository/SQL 映射 |
| `backend/src/otakuneko_infrastructure/provider_registry.py` | 11-C | 静态注册、配置校验、能力路由 |
| `backend/src/otakuneko_infrastructure/catalog_search.py` | 11-C | 本地索引、跨来源编排、游标 |
| `backend/src/otakuneko_infrastructure/providers/**` | 11-C（Bangumi/TMDB/OpenLibrary）；11-D 仅 `providers/bangumi/account_connector.py` | 每 Provider 一个包；注册函数与 conformance |
| `backend/migrations/{sqlite,postgresql}/0002_catalog.sql` | 11-C | Catalog/来源表双方言迁移 |
| `backend/src/otakuneko_infrastructure/account_bindings.py`、`collection_mirrors.py`、`sync_operations.py` | 11-D (historical) | 既有绑定/镜像/操作事实的只读历史存储；不执行 Provider 写入 |
| `backend/migrations/{sqlite,postgresql}/0003_account_sync.sql` | 11-D (historical) | 已应用的账户/镜像/基线/冲突/操作表迁移保持不可变；Pre-E 新 Merge schema 使用 0004 |
| `backend/migrations/{sqlite,postgresql}/0004_media_merge.sql` | Pre-E | 只读 Snapshot、本地 Merge/Confirmation/Decision/Receipt 与来源标签约束 |
| `backend/src/otakuneko_migration/legacy_import/**`、`backend/scripts/import_legacy.py` | 11-F | 只读快照、dry-run、staging、quarantine、可审计批次提交；不被运行时包导入 |
| `backend/src/otakuneko_backend/config.py` | 11-B | 配置模型；新增 Provider/同步字段由对应包追加并评审 |
| `backend/src/otakuneko_backend/composition.py` | 11-B 初建，11-E 最终 | **B 只装配 B 服务；E 统一装配 C/D 的 factory**；C/D 提供固定签名 factory，不直接编辑 composition |
| `backend/src/otakuneko_backend/http_api.py` | 11-E | HTTP handler，只映射 Service |
| `backend/src/otakuneko_backend/mcp/**` | Batch12 | 不在本批创建 |
| `backend/scripts/check_backend.py` | 11-B | 工作包门禁；测试路径/报告清单在脚本内按工作包声明，B 建立后 C/D/E 通过参数复用 |
| `backend/tests/backend/**` | 各包自己的测试文件，见 §6 | 不导入 Core；独立于 `tests/harness` |

**共享文件变更协议**：`contracts.py`、`ports.py`、`config.py`、`composition.py` 只由列明 owner 修改。C/D 发现契约缺字段时，先在本文/契约文档提出最小修订，由 A 复核后再改；不得在实现中临时加入 provider 专用 DTO 到公共契约，也不得修改别人的迁移文件。迁移编号不可复用；发现冲突时新增更高编号，禁止改历史迁移。

## 4. 事务与组合根

- `database.py` 提供连接与 `transaction()` 上下文；Service 在公开方法内开启事务，Repository 不提交。
- 本地写：Library/Progress/MediaPlan/ConsumptionActivity/Calendar/Settings/本地媒体/身份合并/同步账本状态 + `idempotency_records` 在当前选定的一个 DB 事务内提交。
- 外部网络（Provider search/detail、用户主动只读 Connector Snapshot）在事务外；完成有界请求后再保存不可变观察记录，不直接写 Library/Progress。
- Bangumi 用户 OAuth Access Token 由可信 Application 换取后一次交付客户端易失内存持有，并按请求通过受保护、脱敏凭据通道传入；Server 立即丢弃 Refresh Token。OAuth Client Secret 与获准的公开查询 API key 属可信部署配置，不是用户身份。任何凭据均不写 DB、Journal、日志、审计、事件或 Trace（[ADR-0011](../adr/ADR-0011-frontend-held-credentials-byok.md)、[ADR-0012](../adr/ADR-0012-external-media-readonly-and-local-merge.md)）。
- 组合根：`build_container(config)` 构造 DB、认证、Service、Registry。B 的版本装配 Users/Settings/Library/Progress/Calendar/CatalogReader Fake；C 提供 `build_catalog_services(config, db, registry)`，Pre-E 扩展同一 Registry 并装配只读 AccountSync/MediaMerge Service；E 负责正式 HTTP composition。Provider 启用只来自可信配置，默认关闭。

## 5. 权限与 ACL 矩阵

| 资源 | 读取 | 写入 | 资源检查 |
|---|---|---|---|
| 公共媒体/搜索/详情/关系 | `catalog.read` | `catalog.maintain`（刷新/附加引用/候选/公共合并） | 公共可见；私有实体仅 owner |
| 私有本地媒体 | `catalog.read` | `catalog.local.write`（创建）/ `catalog.local.write`（自有确认/合并） | `visibility='private'` 且 tenant/owner 匹配 |
| Library item | `library.read` | `library.write` | tenant/owner 匹配；跨用户返回 `not_found` |
| Progress | `progress.read` | `progress.write` | tenant/owner；要求 Library item 存在 |
| Calendar entry | `calendar.read` | `calendar.write`（用户事件/确认）/ `calendar.propose`（提议） | tenant/owner；proposal 只有用户确认可转 confirmed |
| Broadcast slot | `calendar.read` 或 `catalog.read` | 仅 Provider 维护任务（无公共写 API） | 公共只读 |
| Settings | `settings.read` | `settings.write` | tenant/owner |
| Account binding/snapshot/preview/receipt | `sync.read` | 建立/撤销 `sync.authorize`；被确认的本地修改另校验 `library.write` | tenant/owner；联合 scope 与绑定状态 |
| Idempotency record | 内部 | 内部 | 按 `(tenant, actor, authorization_subject, delegation, action, key)` 隔离；可空 subject/delegation 使用明确非空归一键避免 NULL 唯一性差异 |
| Audit event | 维护查询（无普通 API） | 内部追加 | 不返回给普通 Agent 工具 |

`ServiceRequestContext` 由入口构造，字段不可变；DTO 中的 `user_id`/`owner_id`/`tenant_id` 仅作资源 ID 或过滤，不能改变上下文。失效凭据、撤销绑定、跨租户/跨用户一律拒绝。`calendar.propose` 等 scope 的授予由认证/管理配置决定，模型或 MCP 参数不能授予。

## 6. 测试与证据归属

| 工作包 | 功能/合同/安全/架构测试 | 独立门禁 |
|---|---|---|
| 11-A | 文档链接/一致性审查、契约示例推演、`git diff --check`；运行测试 NOT RUN | 无代码门禁 |
| 11-A2 | 身份/认证与委托流程、双数据库契约、Schedule 语义边界、依赖/文档链接一致性；运行测试 NOT RUN | 无代码门禁；独立 A2 报告 |
| 11-B | `tests/backend/contracts/test_library_progress.py`、`security/test_resources.py`、`architecture/test_dependencies.py`、`integration/test_repositories.py`；新增 Identity/Session/委托、设置/日历、双方言 Repository 与身份/幂等用例 | `check_backend.py --work-package Batch11-B`（Fake Catalog + SQLite 临时文件与真实 PostgreSQL 服务；两者跑共享 Repository Contract Suite） |
| 11-C | `contracts/test_providers.py`、`contracts/test_media_identity.py`、`unit/test_media_search.py`、`integration/test_archive.py`、`integration/test_catalog_routing.py`、`security/test_catalog_scope.py` | 直接 pytest/ruff/mypy/架构检查；三来源 smoke 缺凭据记 NOT RUN |
| 11-D (historical) | `Batch11-D.md` 所列范围与既有测试 | 报告保留原结论；Pre-E 需覆盖 ADR-0012 的行为与方言差异，不能用旧 PASS 替代 |
| Pre-E | 按五份 `Pre11E-*.md` 报告记录只读安全、本地 Merge、第二 Provider、真实 SQLite/PostgreSQL 与薄 Adapter 契约测试 | 每阶段在 backend uv 环境执行必要离线/隔离 DB 门禁；真实 PG 为 Gate 04 必需 |
| 11-E | `integration/test_http_media.py`、`integration/test_schema_lifecycle.py`、`integration/test_postgres_migrations.py`、`acceptance/test_standalone.py` | `check_backend.py --work-package Batch11-E` + 仓库外启动/空库/SQLite 与 PostgreSQL 备份恢复 |

业务测试不导入 Core；不得以 Fake 代替实际隔离 SQLite 与 PostgreSQL（B/Pre-E/E）、实际来源 smoke（C）的证据。PASS 需要命令、退出码、统计与必要测试执行证据；缺条件为 NOT RUN，且 Pre-E PostgreSQL Merge 验收缺失时不得启动 E。

## 7. 生命周期与所有权不变量

1. **Catalog 生命周期**：来源快照/在线数据只更新公共 Catalog；下架/刷新失败/禁用 Provider 不删除用户 Library/Progress/Calendar；来源策略收紧时只移除该来源值，保留内部 ID 与用户数据。
2. **Library/Progress 生命周期**：用户数据独立于 Provider 账户；解绑账户不删除本地状态；删除 Library item 不删除进度/日程；进度删除需显式操作。
3. **外部只读生命周期**：绑定（pending/active/revoked/expired）、只读快照（complete/partial/failed）、Preview/Selection/Confirmation、Local Decision/Receipt 分离；私有读取逐次核验账号，未确认 Merge 不改变本地字段，远端变化绝不写回。
4. **合并生命周期**：私有→公共合并是单事务审计操作；公共→公共合并本轮无消费者，不实现。
5. **执行事实**：Harness Run/Invocation/Approval 不进入业务库；业务不保存 Core 对象；两者通过 MCP Adapter 的稳定业务 ID/请求 key 映射，不共享事务。
6. **配置**：Provider 默认禁用、凭据不明文、未知配置拒绝启动；HTTP/MCP 入口不得读取 Provider 原始 payload 或 DB。

## 8. 未决/延后

- 新 HTTP 路由在 11-E 冻结；Batch14 修改前端直接消费新契约，不保持旧 API DTO 双向投影。
- MCP handler、工具目录、OAuth 互操作在 Batch12；Memory 生命周期在 Batch13。
- 公共→公共媒体合并、自动跨源合并、向量检索、插件热加载、多 Worker 同步均不在本轮范围。

## 9. Batch11-A2 增补：身份、双数据库与导入边界

本节取代 A 版中 SQLite-only、只使用认证适配器映射外部身份、以及 Batch14 旧 API 投影等冲突约定。

- `AuthenticatedPrincipal` 区分 `principal_id`/kind（actor）、`authorization_subject_ref`（被授权数据主体）与 `delegation_ref`；Auth/Application 负责认证，Business Service 负责每次 owner/tenant/委托 ACL 复验，Harness Application 注入 `ExecutionContext`。`otakuneko_services` 不导入 Core，也不实现 OAuth/浏览器登录协议。
- Local Single User Owner 首启只允许本机 setup；Remote 部署使用可信 IdP/OAuth。MCP、HTTP、Harness Tool 与后台任务都使用同一个 Identity/User Service，不接受参数指定 owner/actor。无用户委托的 system principal 不访问用户私有数据。
- 运行时同一实例选择 SQLite 或 PostgreSQL 其一。两套 migration/repository 实现共享 contract tests；SQLite 真实文件覆盖并发与容量，PostgreSQL 真实服务覆盖 Repository/迁移。连接配置切换不迁移数据也不双写。
- 一次性 importer 是独立迁移工具。当前旧测试数据禁止打开；必须由 Owner 指定真实快照并证明授权后才 dry-run。临时 ID crosswalk/quarantine 受限、版本化、最终归档/清理，不形成运行时永久映射。
- `SourceAiring/Release`、`UserMediaPlan`、`CalendarEvent`、`ConsumptionActivity`、`ProgressRecord` 生命周期分离。旧星期制、字段含义和行归属不明时隔离；不得将 Progress 快照伪造为 Activity。

## 10. Batch v2 增补：Source、业务历史、Archive 数据集（2026-11-22）

见 [ADR-0024](../adr/ADR-0024-media-source-separation-and-personal-history.md) 与 [实施报告](../reports/media-data-architecture-implementation.md)。

| 路径 | Owner | 说明 |
|---|---|---|
| `otakuneko_services/field_resolution.py` | Catalog | Source 级展示值确定性仲裁（纯函数，无 IO） |
| `otakuneko_services/media_collection.py` | Library/Catalog | 候选收藏事务编排：受信物化 → Library 写入 |
| `otakuneko_services/business_events.py` | Personal Library | append-only 业务事件写入/查询；owner 隔离 |
| `otakuneko_services/library_query.py` | Personal Library | 有界过滤/游标/统计/媒体批量读取 |
| `otakuneko_services/interest_foundation.py` | Personal Agent（数据基础） | 结构化兴趣分析输入，不调用 LLM |
| `otakuneko_services/business_jobs.py` | Business Infra | 持久 job lease/attempt/recover；不用于 Harness Run |
| `otakuneko_services/archive_datasets.py` | Archive Source | 数据集安装/激活/恢复；独立于用户授权 API |
| `otakuneko_infrastructure/archive_index.py` | Archive Source | 独立 SQLite 索引构建/读取（实现 CatalogLookup） |
| `otakuneko_infrastructure/{business_job,archive_dataset}_repository.py` | Business Infra | job/dataset CRUD |
| `otakuneko_backend/dataset_api.py` | Backend Entry | 数据集管理路由，`catalog.manage` 仅本地 owner |
| `otakuneko_personal/business_evidence.py` | Personal Memory | 业务事件 → Evidence（幂等 key，增量游标） |

约束补充：`source_id` 只进入来源元数据，不进入 `media_external_refs` 唯一性；`otakuneko_services` 仍不得导入 `harness_*`、HTTP/MCP 框架或 DB 驱动；`catalog.manage` 不进入 `USER_SCOPES`，只由 HTTP 适配层为本地 owner 服务端追加。

## 11. Batch15 增补：TMDB 只读 MCP 侧车归属（2026-12-02）

Addendum to [ADR-0036](../adr/ADR-0036-tmdb-agent-access.md)：第 4 个首方 MCP 服务 `otakuneko-tmdb` 是**独立侧车进程**，只读复用后端 `TmdbService`；它不拥有任何数据、不持有 TMDB 凭据、不访问业务数据库。业务判断与凭据仍归 Business Backend。

| 路径 | Owner | 说明 |
|---|---|---|
| `backend/src/otakuneko_backend/mcp/tmdb_tools.py` | TMDB Agent Access | `TmdbReads` Protocol、`LocalTmdbReads`、`register_tmdb_tools`、DTO→payload；只读、无 approval |
| `backend/src/otakuneko_backend/mcp/business_client.py` | TMDB Agent Access | `TMDB_MCP_SERVICE_ID="otakuneko-tmdb-mcp"`、`RemoteTmdbReads`（内部 GET，读取超时 8s，failure→`MediaReadError`） |
| `backend/src/otakuneko_backend/mcp/server.py` | TMDB Agent Access | `OTAKUNEKO_MCP_CATALOG=tmdb` 分支、`MCPHTTPSettings` 校验集合、`healthz`=`{"status":"ok","service":"tmdb-mcp"}` |
| `backend/src/otakuneko_backend/mcp/descriptor.py` | TMDB Agent Access | `TMDB_MCP_SERVER_ID/NAME/TITLE/DESCRIPTION/ICON/VERSION` 与 manifest |
| `backend/src/otakuneko_backend/internal_api.py`、`http_api.py` | Backend Entry | `/internal/v1/tmdb/*` 5 条只读 GET 与 service identity/路径/audience 分支；不公网暴露、不改 `/api/v2/tmdb/*` DTO |
| `backend/src/otakuneko_backend/config.py` | Backend Entry | `tmdb_agent_allowed`（默认 false）、`mcp_tmdb_url`；配对/许可启动校验 |
| `backend/src/otakuneko_backend/browser_agent.py`、`descriptor.py` | Agent Application | TMDB descriptor、`BusinessMCPServer` wiring、capability grant（`catalog.read`）、`FirstPartyMCPAvailabilityPolicy` 映射 |
| `backend/src/otakuneko_services/settings.py` | Settings | `agent_mcp_services["otakuneko-tmdb"]` 默认 false，缺键按默认 map fail closed（保留既有三服务默认 True） |
| `backend/src/harness_adapters/business/definitions.py` | Harness Adapter | `TMDB_MCP_CAPABILITIES`/wire schema/TOOL_NAME 映射与 `__all__` 导出；与 `MEDIA_MCP_CAPABILITIES` 同层，供 `scripts/check.py` 门禁 |
| `start_all.ps1` | Deployment | 端口计划 8003、`OtakuNeko TMDB MCP` 窗口、`OTAKUNEKO_MCP_TMDB_URL/PORT`、`OTAKUNEKO_MCP_CATALOG=tmdb`、`tmdbAgentEnabled` 透传 |

归属约束：

- 侧车进程不读 `OTAKUNEKO_DB_*`、不读 Source 设置、不持有 `OTAKUNEKO_TMDB_READ_ACCESS_TOKEN`；所有 TMDB 调用经后端内部 API 与 `TmdbService`。
- 内部 API 的服务身份只允许 `/internal/v1/tmdb` 前缀；TMDB service token 不能访问本地媒体、Library、Progress 等其他内部路由。
- 不新增远端写接口、不物化（`catalog_persistence_allowed=false`）、不写数据库 migration；TMDB 响应只作只读投影。
- 撤销/关闭即时生效：per-owner 开关每次 dispatch 复查；部署许可关闭后 descriptor/工具消失；侧车停止不影响 Media/Bangumi/Personal MCP 与本地媒体业务。
- 验收证据：`backend/tests/harness/contracts/test_batch15_tmdb_agent.py`、`docs/reports/TMDB-Agent-Access.md`；真实 TMDB smoke 默认 NOT RUN，需部署者许可确认。
