# OtakuNeko 数据源独立化架构审计报告

> 审计类型：**只读架构审计**（不修改业务代码、测试、数据库结构与配置，不重构，不安装依赖，不下载/导入数据集，不触碰用户数据、凭据或远程收藏）
>
> 审计基准：工作区 `.`，分支 `refactor/unified-tool-registration`，HEAD `6493055`（`test(harness): add G2-H runtime acceptance and close plan docs`），工作区有约 335 个未提交改动。**本报告以工作区实际代码为事实基准**（含未提交的 `provider_api.py`、`dataset_api.py`、`provider_management.py`、`provider_directory.py`、`mcp/*` 等）。
>
> 审计日期：2026-11-24
>
> 审计方法：静态代码阅读 + `grep`/`glob` 定向检索 + Schema/迁移文件阅读 + 既有测试用例位置核对。**未运行** pytest/npm/服务，未执行任何写操作；唯一新增文件为本报告。
>
> 证据规则：每条结论给出 `path:line` 或类/函数名。实现状态严格区分四态：
>
> | 状态 | 含义 |
> |---|---|
> | ① 已实现且生产路径可达 | 有真实生产调用方，前端/Agent 实际能触发 |
> | ② 已实现但未接入生产路径 | 代码存在，但无生产调用者、或被开关永久关闭、或只在测试中装配 |
> | ③ 仅接口/测试/前端占位/设计文档 | 只有 Protocol/类型、测试替身、前端静态占位或设计文档，不能视为当前能力 |
> | ④ 尚未实现 | 代码库中不存在对应能力 |

---

## 0. 结论摘要

### 0.1 总体判断

**数据源管理在代码结构上已经基本独立于 Media MCP，而不是"是否要独立"的问题。**

- 数据源/Provider 的业务归属是 `otakuneko_services.provider_management.ProviderManager` + `otakuneko_infrastructure.provider_registry.ProviderRegistry` + `otakuneko_services.archive_datasets.ArchiveDatasetService`，由 `otakuneko_backend.composition.build_services` 在**业务进程启动时**构造，注入 `BackendServices`（`backend/src/otakuneko_backend/composition.py:232-367`，字段 `providers`/`provider_manager`/`archive_datasets` 位于 `BackendServices`）。
- HTTP 侧有独立于 MCP 的完整数据源接口：`provider_api.py`（4 条）与 `dataset_api.py`（5 条），在 `create_app` 中无条件挂载（`backend/src/otakuneko_backend/http_api.py:2464-2478`）；认证/权限不经过 MCP（`_context:792`、`_dataset_context:804`）。
- 前端已有独立数据源页面 `/console/integrations/sources` 与 `/console/integrations/sources/[id]`，数据全部来自 `GET /api/v2/catalog/providers`，**不需要进入 Media MCP 详情页**（`frontend/src/features/Integrations/DataSourceListPage.tsx`、`DataSourceDetailPage.tsx`、`frontend/src/services/v2/providers.ts`）。
- Media MCP 是**独立进程**的 streamable-HTTP 只读 sidecar（`python -m otakuneko_backend.mcp.server`，`127.0.0.1:8001/mcp`，`scripts/start_all.ps1:423-426`），生产只注册 **10 个只读 Tools + 2 个 Resources + 0 Prompts**（`backend/src/otakuneko_backend/mcp/tools.py:22-237`、`mcp/server.py:182-208`），全部工具只调用 `BackendServices`，不直接持有 Provider、不读写数据源配置、不管理数据集、不直接访问数据库。
- Media MCP 被禁用/未配置时，`/api/v2/catalog/*`、`/api/v2/catalog/providers`、前端数据源页面与收藏接口照常工作；唯一受影响的是 Agent 的媒体 MCP 工具与动态第三方 MCP 注册路由（`http_api.py:2284-2318`、`browser_agent.py:380-389`）。

**因此，"把数据源管理从 Media MCP 独立出来"这一目标在主体上已经实现。** 剩余问题不是"层级错误"，而是三类**接线残留与状态契约缺口**：

1. **数据源"启停/配置"语义只存在于启动期环境变量**：没有 provider 配置/启用状态的持久化表，没有运行时 enable/disable/configure API，`ProviderConfiguration.fields` 恒为空（`provider_management.py:89-126`、`composition.py:265-275`）。前端"配置"页因此是空壳。
2. **Archive 的注册/启停与 Bangumi 数据源启停耦合，而且两处判断不一致**：检索源只在 Bangumi enabled 时注册（`composition.py:206-229`），但数据集管理服务无条件自建 `bangumi.archive` 源且 `enabled=True`（`archive_datasets.py:155-163`、`provider_management.py:289-304`）。结果是"归档未注册也能安装/显示已启用"，"禁用 Bangumi 后归档仍在管理页显示 enabled"。
3. **同一个 `CatalogService` 在 Web 进程与 Media MCP 进程各自实例化一份，但只有 Web 进程在 lifespan 里 `load_active()` 归档索引**（`http_api.py:2502-2543` vs `mcp/server.py:261-332`）。因此 Agent 经 Media MCP 的 `media_search` 实际上拿不到 Bangumi Archive 的离线检索结果，而前端能拿到——两套消费者行为不一致。
4. **Archive 的"安装/更新"缺少配置闭环（开箱不可用）**：`install` 需要 `archive_url`，缺省时直接 `invalid_request`；默认 `catalog_archive_url=None`，而前端对 download/update/retry 固定发空 body。未配置 env 的部署点按钮必然 400（`archive_datasets.py:263-266`、`DataSourceDetailPage.tsx:266-276`）。
5. **Bangumi OAuth 授权是"半闭环"**：token 只在 `register_binding` 中核验后丢弃（`credential_ref` 写 NULL），但 `create_remote_snapshot` 每次都要 credential（`account_sync.py:499-500`）。`authorize` 动作成功后收藏同步仍不可用，只能手动粘贴 token（`DataSettings.tsx`）。

此外还有若干"看起来有、实际没有"的能力需要显式标注（数据集卸载、Provider 连接测试的配置链路、Provider 状态机、jobs owner 校验等），见 §13 四态总表。

### 0.2 目标架构原则的逐条核验

| 目标原则 | 当前事实 | 判定 |
|---|---|---|
| 前端业务 API 与 Media MCP 是共享业务服务的不同消费者 | Web 进程与 MCP 进程各自 `build_services`，同一套 Service 类、同一 DB；不是同一实例，但同一业务实现与同一持久化 | ✅ 基本成立（进程级双实例，见 A9 风险） |
| Media MCP 不拥有数据源的生命周期 | MCP 只读暴露 `otakuneko://media/providers` 资源；注册/安装/激活/更新全部由 `ArchiveDatasetService` + `dataset_api` 承担 | ✅ 成立 |
| 数据源管理不依赖 Agent Runtime 或 MCP 注册状态 | `provider_api`/`dataset_api` 只依赖 `BackendServices`；MCP 关闭不影响；无 `harness_*` 导入 | ✅ 成立 |
| Catalog Service 负责实际作品检索与数据源选择 | `CatalogService.search` 内完成 source 选择、并发查询、本地优先配额、去重、排序、新鲜度（`catalog.py:460-747`） | ✅ 成立 |
| Personal Library Service 负责个人收藏及同步业务 | `LibraryService`/`LibraryQueryService` 仅依赖 repositories；`AccountSyncService` 负责账户绑定与远端快照；`MediaMergeService` 负责合并提交 | ⚠️ 收藏"同步"目前是**拉取快照 + 本地合并**，不是双向同步（A6） |
| Harness Core 不感知媒体业务/数据源 | `harness_core`/`harness_host` 无 `otakuneko_*` 导入；媒体细节只在 `harness_adapters.business` 与 `otakuneko_backend` 外层适配器 | ✅ 成立 |
| 逻辑模块独立不代表必须拆进程 | 目前业务+HTTP 一个进程，Media MCP 一个进程；两者通过 MCP 协议与 DB 交互 | ✅ 合理 |

### 0.3 关键缺口（按优先级）

| 优先级 | 缺口 | 证据 | 影响 |
|---|---|---|---|
| P0 | Archive 检索源注册与 Bangumi enabled 耦死；Archive 管理源自建且恒 `enabled=True` | `composition.py:206-229`；`archive_datasets.py:155-163`；`provider_management.py:289-304` | "禁用 Bangumi"会静默关掉离线检索；而管理页仍显示 Archive 可用/可下载，状态不可解释 |
| P0 | Media MCP 进程不执行 `archive_datasets.load_active()`，Agent 检索永远拿不到 Archive | `http_api.py:2511` vs `mcp/server.py:261-331`；`archive_index.py` 的 `ArchiveIndexLookup._require_reader` 在无 active path 时抛 `ProviderError("unavailable")` | 同一业务问题，Agent 与前端结果不一致 |
| P0 | Archive 安装开箱必失败：`install` 在 `archive_url` 为空时抛 `invalid_request`，默认 `catalog_archive_url=None`，而前端 download/update/retry **固定发空 body**（只有 cancel 填 job_id） | `archive_datasets.py:263-266`；`config.py`（`catalog_archive_url` 默认 None）；`DataSourceDetailPage.tsx:266-276` | 未配置 `OTAKUNEKO_CATALOG_ARCHIVE_URL` 的部署，数据源页"下载/更新/重试"必然 400，与"管理页可独立操作"目标冲突 |
| P0 | Bangumi OAuth 授权后无法用于同步：`create_active_binding` 固定写 `credential_ref=NULL`，回调把 token 交给 `register_binding` 核验后丢弃；而 `create_remote_snapshot` 强制要求每次传 credential | `account_sync_repository.py:225`；`http_api.py:1173-1184`；`account_sync.py:499-500` | `authorize` 动作"成功"后收藏同步仍不可用，只能回到手动粘贴 token；授权流程是"半闭环" |
| P1 | Provider 配置/启用无持久化、无写接口、无运行时启停；`configuration.fields` 恒空 | `provider_management.py:89-126`；`composition.py:265-275`；无 `provider_settings` 表（迁移 0001-0013/0001-0014） | 数据源页面只能"看和装数据集"，不能"配置数据源"；改了要重启 |
| P1 | 能力词汇表分裂：`ProviderCapability` 无 dataset 相关能力；管理视图另用 `dataset_manage/local_search` 字符串 | `provider_contracts.py:14-19`；`provider_management.py:30-31` | 前端无法用同一份能力描述渲染"数据集管理" |
| P1 | 数据集无卸载/删除；`uninstall` 无服务方法与 HTTP 路由 | `archive_datasets.py` 方法清单（install/cancel/recover/load_active/activate_ready/check_update 等）；`dataset_api.py:175-190` | 目标架构中的"卸载"能力缺失 |
| P1 | `GET /api/v2/catalog/jobs/{job_id}` 无 owner 校验 | `business_jobs.py`（`get` 仅按 job_id）；`dataset_api.py:150-160` | 本地 owner 之外的 principal 若拿到 job_id 可读任务（低风险，但契约不对称） |
| P2 | `provider_directory.providers_resource_payload` 无生产调用者；`PROVIDER_HOME_PATHS` 指向孤儿页 `/console/integrations/mcp/media/providers/bangumi` | `provider_directory.py:13-15,57-…`；`BangumiProviderPage.tsx` 全仓库无链接 | 死代码 + 旧入口残留，易误判"数据源在 MCP 里" |
| P2 | Agent 原生 `bangumi.api`/`bangumi.reviews` 工具直连 bgm.tv，绕过 ProviderRegistry 与数据源启停 | `browser_agent.py:344-377`；`bangumi_agent_tools.py:43-44` | "禁用 Bangumi 数据源"对 Agent 不完全生效（开关泄漏） |
| P2 | 设置中心无"数据源"分类；数据源入口在"插件与 MCP"页 header | `SettingsCenter.tsx` 三分类；`IntegrationsListPage.tsx:646-659` | 产品信息架构上，数据源仍"看起来像 MCP 的附属" |

### 0.4 改造规模结论

这不是一次"从 MCP 中拆出数据源"的迁移（那一步已经完成），而是一次**小到中等规模的状态契约与接线收敛**：

- 不需要新进程、不需要新服务层、不需要搬 Catalog/Provider 实现。
- 需要新增/调整的核心文件约 6-8 个：`provider_registry.py`（或新增 `provider_settings` 持久化与构造入口）、`composition.py`（Archive 源注册条件）、`archive_datasets.py`（uninstall、source enabled 来源）、`provider_management.py`（状态派生、configure 动作）、`provider_api.py`/`dataset_api.py`（配置写/卸载/任务权限）、`mcp/server.py`（Archive 激活或改为调用业务 API）、前端 `providers.ts`/两页 + 入口迁移。
- 预计 1 个迭代内可完成 P0+P1；P2 可作为独立清理项。

---

## 1. 审计范围、方法与限制

- **扫描范围**：`backend/src/{otakuneko_backend,otakuneko_services,otakuneko_infrastructure,otakuneko_personal,otakuneko_personal_infrastructure,harness_core,harness_application,harness_adapters,harness_host}`、`backend/migrations/{sqlite,postgresql}`、`backend/tests/**`、`frontend/src/**`、`scripts/start_all.ps1`、`docs/plans/2026-11-23-data-source-management-contract.md`。
- **不做的事**：不修改任何文件（本报告除外）、不运行测试/服务、不连接真实数据库、不读取用户凭据、不下载数据集。
- **限制**：
  - 未运行任何测试，"测试覆盖"结论均来自**用例位置与断言的静态阅读**，不代表执行结果；
  - 工作区有 335 个未提交改动，本报告结论对应该工作区快照，不对应 HEAD 提交；
  - 前端未在浏览器中实际点击验证；"真实数据/无 mock"依据为组件导入与 `services/v2` 调用链；
  - 个别结论标注"证据不足"，见 §15。

---

## 2. A1：现有模块与依赖关系

### 2.1 真实进程与实例拓扑（基于代码，不是目标架构）

```mermaid
flowchart TB
  subgraph FE["Frontend (Next.js)"]
    UI1["/console/integrations/sources[/id]"]
    UI2["/console/integrations (MCP 列表)"]
    UI3["/collections + SearchBar + ImportModal"]
    UI4["设置 → 数据与同步 (DataSettings)"]
  end

  subgraph BACK["HTTP 业务进程: python -m otakuneko_backend.http_api"]
    APP["create_app (http_api.py:969)"]
    SVC["runtime_services: BackendServices<br/>(composition.py:232)"]
    REG["ProviderRegistry (静态快照)"]
    CAT["CatalogService"]
    PM["ProviderManager"]
    ADS["ArchiveDatasetService"]
    LIB["LibraryService / LibraryQueryService"]
    SYNC["AccountSyncService"]
    JOBS["BusinessJobService"]
    RT["McpRuntime (第三方 MCP 注册, mcp/runtime.py)"]
    CATALOG["CachedMcpCatalog (内置 Media MCP + 第三方描述符)"]
    AGENT["Browser Agent (harness_* 组合)"]
  end

  subgraph MCPPROC["Media MCP 进程: python -m otakuneko_backend.mcp.server"]
    MCPAPP["create_mcp_app (mcp/server.py:210)"]
    MSVC["BackendServices (再次 build_services)"]
    MTOOLS["10 只读 Tools + 2 Resources"]
  end

  subgraph DB[("SQLite / PostgreSQL")]
    T1[("catalog_datasets / business_jobs")]
    T2[("media_items / media_external_refs / library_items")]
    T3[("account_bindings / remote snapshots")]
    T4[("mcp_servers / mcp_credentials / mcp_catalog_state")]
  end

  UI1 -->|"/api/v2/catalog/providers*"| APP
  UI2 -->|"/api/v2/mcp/servers*"| APP
  UI3 -->|"/api/v2/catalog/* /library/*"| APP
  UI4 -->|"/api/v2/catalog/datasets* /account-bindings*"| APP
  APP --> SVC
  SVC --> REG & CAT & PM & ADS & LIB & SYNC & JOBS
  APP --> RT
  APP --> CATALOG
  APP --> AGENT
  CATALOG -->|"streamable HTTP + internal token"| MCPAPP
  AGENT -->|"business_read_bundles (MCP 客户端)"| MCPAPP
  MCPAPP --> MSVC
  MSVC --> MTOOLS
  REG & ADS & JOBS --> T1
  CAT & LIB --> T2
  SYNC --> T3
  RT --> T4
  MCPPROC -.->|"同一 DB 文件/实例"| DB
  BACK -.-> DB
  AGENT -->|"原生 bangumi.api 工具直连 bgm.tv"| BG["bgm.tv"]
```

要点（均有代码证据，详见 §2.3）：
- **唯一组合根**是 `http_api.create_app`；Media MCP 是第二个组合根（`mcp/server.py:261-332` 自己 `build_services`）。
- HTTP 与 Media MCP 之间只有两条边：HTTP 作为 **MCP 客户端** 消费 Media MCP（`mcp_catalog` + internal token，`http_api.py:856-928`），以及 Agent 的 business 读工具 bundle（`browser_agent.py:380-389`）。
- **Media MCP 从不访问数据源配置/凭据/数据集文件**；它只经过 `BackendServices`（catalog/library/progress）读业务数据。

### 2.2 模块表

| 模块 | 实际路径 | 主要职责 | 上游调用者 | 下游依赖 | 生命周期所有者 | 实现状态 |
|---|---|---|---|---|---|---|
| HTTP 组合根 | `otakuneko_backend/http_api.py` | 构造 `BackendServices`、路由、lifespan、Agent 装配 | `__main__` / uvicorn | composition、provider_api、dataset_api、mcp/*、harness_* | 进程（uvicorn） | ① 生产可达 |
| 业务服务组合 | `otakuneko_backend/composition.py` | 构造 DB/Repository/Registry/Catalog/ProviderManager/ArchiveDatasetService 等 | `http_api.create_app`、`mcp/server._serve` | 全部 Service/Infrastructure | 每个进程一次 | ① 生产可达（双实例） |
| Provider 静态 Registry | `otakuneko_infrastructure/provider_registry.py` | 内置 provider 注册、enabled 快照、source/lookup 查找 | `build_registry`（composition） | bangumi/tmdb/openlibrary registration | 进程启动 | ① 生产可达；无持久化/热加载 |
| Bangumi Provider 注册 | `otakuneko_infrastructure/providers/bangumi/registration.py` | `ProviderDescriptor` + lookup/importer/account_connector | `build_registry` | `lookup.py`、`archive.py`、`account_connector.py` | 进程启动 | ①（importer 分支② 未接线） |
| Bangumi 在线 lookup | `providers/bangumi/lookup.py` | `POST {base}/v0/search/subjects`、详情 | CatalogService（经 registry） | httpx | 进程 | ① 生产可达 |
| Bangumi Archive 索引 | `otakuneko_infrastructure/archive_index.py` | `ArchiveIndexBuilder/Reader/Lookup`（SQLite FTS） | `ArchiveDatasetService`、registry source | 文件系统 | 数据源服务 | ① 生产可达（Web 进程） |
| Archive 数据集服务 | `otakuneko_services/archive_datasets.py` | 下载/校验/建索引/激活/取消/恢复/检查更新 | `dataset_api`、`provider_management`、lifespan | 文件系统、BusinessJobService、repo、lookup | HTTP 进程 lifespan | ① 生产可达；无 uninstall |
| Provider 管理 | `otakuneko_services/provider_management.py` | 把 registry + dataset + job 投影成 `ProviderView`；执行白名单动作 | `provider_api`、`provider_directory` | registry、archive_datasets | 请求时 | ① 生产可达 |
| Provider HTTP API | `otakuneko_backend/provider_api.py` | 列表/详情/配置/动作 | `create_app:2471-2478` | ProviderManager | 进程 | ① 生产可达 |
| Dataset HTTP API | `otakuneko_backend/dataset_api.py` | sources/datasets/install/job/cancel | `create_app:2464-2470` | ArchiveDatasetService、BusinessJobService | 进程 | ① 生产可达 |
| Provider 目录投影 | `otakuneko_backend/provider_directory.py` | 给 MCP/HTTP 的只读 provider 目录 | `mcp/server.py:182-208`、`http_api.py:2247` | registry、ProviderManager | 请求时 | 部分①；`providers_resource_payload` ② 死代码；旧路径③ 残留 |
| Media MCP server | `otakuneko_backend/mcp/server.py` | MCP 协议端点、认证、安全 server、2 resources | `python -m …mcp.server` | BackendServices | Media MCP 进程 | ① 生产可达 |
| Media MCP tools | `otakuneko_backend/mcp/tools.py` + `mcp/catalog.py` | 10 个只读工具 + 投影/截断/错误码 | server | BackendServices | Media MCP 进程 | ① 生产可达 |
| Media MCP 描述 | `otakuneko_backend/mcp/descriptor.py` | server 身份 + UI manifest（sources/tools/settings） | `mcp/server.py`、`http_api` | 无 | 双方共享常量 | ① |
| 第三方 MCP 运行时 | `otakuneko_backend/mcp/{api,runtime,registration_*,credentials,oauth_*,notifications}.py` | 用户注册 MCP 服务的 DB/凭据/OAuth/发现/通知 | `http_api._build_mcp_runtime` | harness_adapters | HTTP 进程 lifespan | ①（与 Media MCP 无关） |
| Catalog 服务 | `otakuneko_services/catalog.py` | 检索、详情、关系、播出、外部引用物化、持久化 | HTTP 路由、MCP tools、media_collection、interest_foundation、media_merge | Registry、Repository | 进程（每进程一份） | ① 生产可达 |
| Personal Library | `otakuneko_services/{library,library_query,business_events,progress}.py` | 收藏 CRUD/查询/历史/进度 | HTTP、MCP tools | repositories | 进程 | ① |
| 账户同步 | `otakuneko_services/account_sync.py` | 绑定校验、远端快照、绑定撤销 | HTTP account-bindings、merge | connector registry、repositories | 进程 | ① 生产可达 |
| 合并 | `otakuneko_services/media_merge.py`、`media_collection.py` | 快照差异/合并提交/收集候选物化 | HTTP merge/collect | Catalog、Library | 进程 | ① |
| 前端数据源页 | `frontend/src/features/Integrations/DataSourceListPage.tsx`、`DataSourceDetailPage.tsx` | 列表/详情/动作/轮询 | Next 路由 `/console/integrations/sources*` | `services/v2/providers.ts`、`datasets.ts` | 浏览器 | ① 真实 API |
| 前端 MCP 页 | `frontend/src/features/Integrations/{IntegrationsListPage,McpDetailPage}.tsx` | MCP 列表/详情/资源 | `/console/integrations*` | `services/v2/mcp.ts` | 浏览器 | ①（与数据源页解耦） |
| 前端设置中心 | `frontend/src/features/Settings/{SettingsCenter,DataSettings}.tsx` | 设置浮层；数据与同步（绑定/快照/合并/Archive 数据集） | `/?settings=1` | accountSync/datasets/merge | 浏览器 | 部分①；无"数据源"分类 |
| 数据库迁移 | `backend/migrations/{sqlite,postgresql}/` | 领域表 | 启动 `repositories.migrate()` | — | 启动 | ① |

### 2.3 重点问题逐项回答

**Q1：Provider Registry 由谁创建和持有？**
`composition.build_services` 在启动时调用 `build_registry(provider_configs, http_client=…, additional_sources=_archive_source_registrations(…))`（`composition.py:271-275`），结果存入不可变 `BackendServices.providers`（`composition.py` 的 dataclass 字段），`CatalogService(repositories, providers)`（`:293`）与 `ProviderManager(registry=providers, …)`（`:317-321`）共享同一实例。Registry 不读取 DB，不接受运行时注册（`provider_registry.py:184-235`）。

**Q2：Catalog Service 由谁初始化？**
同上，`build_services` 单点构造（`composition.py:293`），**不经过 MCP 模块**。HTTP 与 Media MCP 各构造一次。

**Q3：Media MCP 是否直接实例化 Provider？**
否。Media MCP 的 `services` 若未注入就自己 `build_services(backend_config)`（`mcp/server.py:310-311`），但那是复用同一组合根，不是 MCP 自建 Provider；MCP 工具层无 `ProviderRegistry`/`register_*` 引用（`mcp/tools.py` 仅 import `MCPReadTools`/`MCPIdentityMapper`）。

**Q4：数据源是否在 MCP 注册时才被加载？**
否。数据源在业务进程启动时随 `build_services` 加载；Media MCP 注册（`mcp_catalog`/`mcp_runtime`）只影响 Agent 工具发现（`http_api.py:989-990`）。反向也不成立：MCP 不加载数据源配置。

**Q5：数据源配置是否保存在 MCP 专属配置结构中？**
否。Provider 配置只来自 `BackendConfig`/`ProviderConfig`（`config.py:37,87`；`provider_registry.py:19-29`）；`mcp_credentials`/`mcp_servers` 只服务第三方 MCP（迁移 0013/0014），与数据源无关。**但要注意**：数据源配置目前也只有 env，没有自己的持久化结构（A10）。

**Q6：MCP 禁用是否会导致 Provider 或 Catalog Service 不可用？**
否。Provider/Catalog 在 `build_services` 中无条件构造；`provider_api`/`dataset_api`/`catalog` 路由不依赖 `mcp_runtime`（`http_api.py:2464-2478` 在 `mcp_runtime` 分支之外）。唯一依赖 MCP 的是 Agent 的 business 读工具与 `/api/v2/mcp/servers*` 动态注册路由（`http_api.py:2284-2318`）。既有测试 `backend/tests/backend/integration/test_provider_management_http.py`（无 MCP 配置的 `create_app`）可佐证。

**Q7：HTTP API 与 Media MCP 是否共享同一个业务服务实例？**
**不共享实例，共享实现与持久化**：Web 进程 `runtime_services`（`http_api.py:986-988`）与 Media MCP 进程 `build_services`（`mcp/server.py:310-311`）是两份对象；两者指向同一 DB。这带来 A5/A9 已确认的 Archive 索引加载不一致问题。目标架构不要求同进程，但要求"同一业务语义"，此处存在语义差。

**Q8：是否存在循环依赖或重复实例化？**
- 循环依赖：未发现。依赖方向 `otakuneko_backend → otakuneko_services → otakuneko_infrastructure`；`composition` 是唯一装配点；`provider_management` 依赖 registry + archive_datasets，`archive_datasets` 不反向依赖 manager；`provider_directory` 依赖 manager/registry，不被它们依赖。
- 重复实例化：**是**，两类：(a) 两个进程各一份全部业务服务与 Registry；(b) Agent 的 `BangumiApiAdapter` 是第三条 Bangumi 访问路径，绕过 Registry（`browser_agent.py:344-377`、`bangumi_agent_tools.py:43-44`）。

**Q9：是否存在由 MCP 模块导入业务服务以外模块的反向依赖？**
`mcp/` 只导入 `otakuneko_backend.composition`（类型）、`otakuneko_services.contracts`、`provider_directory`、identity/ids 等；`mcp/runtime.py` 懒加载 `harness_adapters`（第三方 MCP 必需）。未发现 `otakuneko_services` 导入 `otakuneko_backend.mcp` 的反向依赖；`provider_management` 只被 backend 层引用。

---

## 3. A2：数据源注册与发现机制

### 3.1 注册位置与时机

| 数据源 | 注册位置 | 时机 | 是否持久化 | 证据 |
|---|---|---|---|---|
| Bangumi API Provider | `build_registry` 硬编码 `registers={"bangumi":register_bangumi,…}`，对三个内置 provider 总是构造 registration | 进程启动（`build_services`） | 否 | `provider_registry.py:184-235`；`composition.py:271-275` |
| Bangumi Archive（检索源） | `composition._archive_source_registrations`：仅当存在 `ProviderConfig(provider_id="bangumi", enabled=True)` 时追加 `SourceDescriptor(source_id="bangumi.archive", kind="offline_archive", priority=200, ttl=0)` | 进程启动 | 否 | `composition.py:206-229` |
| Bangumi Archive（管理/数据集源） | `ArchiveDatasetService.__init__` 在 `sources is None` 时无条件构造 `ArchiveSource(source_id="bangumi.archive", provider="bangumi", label="Bangumi Archive", enabled=True)` | 进程启动 | 否（配置），数据集状态持久化 | `archive_datasets.py:110-163`；`ArchiveSource.enabled: bool = True`（`:59`） |
| 其他（TMDB/OpenLibrary） | `build_registry` 同样构造，但默认 `ProviderConfig(enabled=False)`，未配置时永远不 enabled | 进程启动 | 否 | `provider_registry.py:184-235` |
| 数据集实例（版本） | `catalog_datasets` 表 | 用户动作（install） | 是 | `migrations/sqlite/0013_*.sql:277-295` |

### 3.2 十个问题的回答

1. **Bangumi API 与 Archive 分别在哪里注册？** API 在 `providers/bangumi/registration.py:register()`（由 `build_registry` 调用）；Archive 检索源在 `composition.py:206-229`，Archive 数据源实例在 `ArchiveDatasetService.__init__`（`archive_datasets.py:155-163`）。两处 Archive 判断不同步。
2. **注册在什么时机？** 全部在**应用启动**（`build_services`），不是 MCP 启动，也不是用户配置时。用户配置只能触发数据集安装（`dataset_api` → `ArchiveDatasetService`），不能注册 provider。
3. **是否有统一 Registry？** 有 `ProviderRegistry`，但它是**静态快照**，无注册/注销 API（`provider_registry.py:32-78` 注释 "Explicit static registry; no discovery, hot loading or implicit enabling"）。`mcp/registry.py` 是第三方 MCP server 注册表，概念不同。
4. **Provider 是否有稳定唯一 ID？** 有：`provider_id ∈ {"bangumi","tmdb","openlibrary"}`（`build_registry` 的 `registers` 键）；source id 由 `SourceDescriptor` 校验必须 `f"{provider_id}."` 前缀（`provider_contracts.py:74-87`）；数据集 source id 固定 `"bangumi.archive"`（`archive_datasets.py:32`）。Archive 管理视图 id 也是 `"bangumi.archive"`（`provider_management.py:25`），与 registry 的 provider_id `"bangumi"` 不同——这是**合成视图 id**，不是 registry provider。
5. **后端能否独立提供列表？** 能：`GET /api/v2/catalog/providers` → `ProviderManager.list_providers`（`provider_api.py:123-128`、`provider_management.py:74-79`），无 MCP 依赖。
6. **能否区分 Provider 类型与具体配置实例？** **不能**。`ProviderConfig` 是进程级单例参数（`provider_registry.py:19-29`），没有 `provider_instance_id`、没有 per-user/per-tenant 配置实例；`provider_id` 既是类型也是实例键。列表是全局的。
7. **是否支持动态注册、注销和启停？** 不支持运行时操作。启停仅由启动时 `ProviderConfig.enabled` 决定（`composition.py:265-275`，默认仅取决于 `config.bangumi_enabled`）；`ProviderConfig.disabled_source_ids` 字段存在但**无任何构造者**（全仓库 grep 仅定义处），属未接线预留。
8. **数据源是否具有 owner、用户或全局作用域？** 全局（进程级）。只有数据集安装任务带 `tenant_id/owner_id`（`business_jobs` 列，`migrations/sqlite/0013:249-273`；`archive_datasets.install` 传 `context.tenant_id/principal_id`）。
9. **是否存在前端写死的 Provider 列表？** 数据源页面没有：完全由 `GET /catalog/providers` 渲染（`providers.ts:…`、`DataSourceListPage.tsx`）。但 `DataSettings.tsx` 的 Archive 区块硬编码 `"bangumi.archive"` 调 `datasetService`（旧路径，与新的数据源页并存），`dataSourceData.ts` 只放文案/路径常量。
10. **目录请求失败后是否使用静态数据兜底？** 前端：无兜底，失败显示错误并可重试（`DataSourceListPage.test.tsx` 用例）；后端：`ProviderManager` 只投影真实 registry/dataset 状态，没有静态 mock。但存在**反向问题**：Archive 视图在无数据集、甚至 provider 未启用时也恒存在且 `enabled=True`（见 3.3）。

### 3.3 契约核验（目标契约 vs 现状）

| 契约 | 现状 | 判定 |
|---|---|---|
| 已注册的数据源可以出现在管理页面 | 仅 **enabled** descriptor 出现（`provider_management.py:74-79`）；被禁用/未启用的 provider 完全不出现，无法通过 UI 看到并启用 | ⚠️ 部分成立（"注册但未启用"不可见） |
| 尚未配置的数据源仍然可以显示 | Bangumi 因为 `config.bangumi_enabled` 默认 true 才出现在列表；**tmdb/openlibrary 没有任何 env 入口，默认 `disabled`，永远不会出现在管理页**（若要显示"已注册未配置"需先实现持久化配置/启用状态） | ⚠️ 部分成立（仅 Bangumi；未配置的 tmdb/openlibrary 不可见） |
| 已注册但尚未安装的 Archive 可以显示安装入口 | `_archive_view` 无数据集时 `installed=false/imported=false`，actions 含 `download`（`provider_management.py:263-277`）；前端渲染按钮 | ✅ 成立（有测试） |
| 未注册的数据源不应由前端伪造 | 前端无静态 provider；但后端 Archive 是"无条件内置"（`ARCHIVE_PROVIDER_ID` 常量 + 合成视图），不属于 registry 注册项 | ✅（设计如此，但需在文档中明确"内置"语义） |
| 后端明确返回空列表时前端如实显示为空 | 实际不可能为空：Archive 视图恒在（`provider_management.py:74-79` 先 append archive） | ⚠️ 无法验证/无需验证 |
| 数据源列表请求失败不伪装成内置列表 | 前端失败路径显示错误（测试覆盖）；后端失败抛 `ServiceError` | ✅ 成立 |
| 特别项：Archive 是否已内置注册且无数据集也可由后端描述 | **管理视图：是**（无条件构造）；**检索源：不是**（仅 Bangumi enabled 时注册 `bangumi.archive` source；且需 `load_active()` 后 lookup 才可用） | ⚠️ 两个层面需分开描述 |

### 3.4 注册/数据集生命周期图

```mermaid
sequenceDiagram
  autonumber
  participant P as 进程启动
  participant C as composition.build_services
  participant R as ProviderRegistry
  participant A as ArchiveDatasetService
  participant L as ArchiveIndexLookup
  participant H as HTTP 路由
  participant U as 用户
  participant J as BusinessJobService
  participant F as 文件系统

  P->>C: build_services(config)
  C->>C: build_registry(configs)  # bangumi/tmdb/openlibrary
  C->>C: _archive_source_registrations(configs)  # 仅 bangumi enabled
  C->>R: 构造静态快照（enabled 冻结）
  C->>A: ArchiveDatasetService(sources 默认自建)
  C->>H: provider_api/dataset_api 挂载
  Note over A,L: 此时 lookup 无 active 索引
  P->>A: lifespan: load_active()
  A->>L: set_active(index_path 或 None)
  P->>A: lifespan: recover()  # 重调度 queued jobs
  U->>H: POST /catalog/datasets/install
  H->>A: install(request_key, version, url)
  A->>J: create job(queued) + 后台 task
  A->>F: 下载 → 校验 → 解压 → 建索引(.build-*) → os.replace
  A->>A: _mark_dataset_ready(index_path)
  U->>H: action import → activate_ready
  A->>A: repo.activate(dataset)  # 事务内 superseded
  A->>L: set_active(new_index)
  U->>H: GET /catalog/providers → 状态投影
```

---

## 4. A3：数据源能力与状态契约

### 4.1 能力矩阵（依据实际代码）

| 能力 | Bangumi API Provider | Bangumi Archive | 代码证据 |
|---|---|---|---|
| 作品搜索 | ✅ `BangumiLookup.search`（`POST /v0/search/subjects`） | ✅ 数据存在时 `ArchiveIndexLookup.search`（SQLite FTS） | `providers/bangumi/lookup.py:57-93`；`archive_index.py` `ArchiveIndexLookup.search` |
| 作品详情 | ✅ `BangumiLookup.get_entity` | ✅ 索引 `lookup_subject/lookup_episode` | `lookup.py:94-…`；`archive_index.py` `ArchiveIndexReader.lookup_subject` |
| 剧集查询 | ✅ 详情含 episode 结构（`entity_kinds` 含 episode） | ✅ `list_episodes`/`lookup_episode`；导入器写 episodes | `lookup.py`；`archive_index.py:663-678` |
| 公共数据访问 | ✅ 无需 Bangumi 账户（只需 OtakuNeko 会话/token） | ✅ 本地文件 | `catalog.py:486-515`（仅 `catalog.read`）；`lookup.py:54-55`（仅 UA/Accept） |
| 用户账户授权 | ✅ OAuth（`BangumiOAuthFlow` + `account_connector`） | ❌ 不适用 | `bangumi_oauth.py`；`http_api.py:1156-1191` |
| 收藏读取 | ✅ `BangumiAccountConnector.read_collection_page`（Bearer） | ❌ | `account_connector.py:161-…` |
| 收藏写入 | ❌ 无远端写接口（只有 `verify_credential` + `read_collection_page`） | ❌ | `account_connector.py:115-161`（方法清单） |
| 收藏同步 | ⚠️ 仅"拉取远端快照 + 本地合并提交"，非双向同步 | ❌ | `account_sync.py:491-836`；`media_merge.py:1077-1111` |
| 连接测试 | ✅ 仅 `auth_kind=="none"` 的在线 provider 可 `test_connection`；Bangumi（`oauth_user`）恒返回 `not_configured` | ❌ 无 | `provider_management.py:209-231` |
| 数据集下载 | ❌ | ✅ `ArchiveDatasetService.install`（任务化） | `archive_datasets.py:244-330`；`dataset_api.py:121-149` |
| 数据集安装 | ❌ | ✅ `activate_ready`（import 动作） | `archive_datasets.py:429-458` |
| 数据集更新 | ❌ | ✅ `check_update`（内存态）+ `update` 动作→install | `archive_datasets.py:459-…`；`provider_management.py:186-206` |
| 数据集卸载 | ❌ | ❌ 无 uninstall 方法/路由（`_cleanup_superseded` 只在激活时删旧版本） | `archive_datasets.py` 方法清单；`dataset_api.py:175-190` |

> 结论：目标矩阵中的"剧集查询/公共数据/账户授权/收藏读取"在代码里存在且可用；"收藏写入/收藏同步（双向）/卸载"不存在或不完整。**不要**把"RemoteSnapshot + merge"视为收藏同步实现的等价物。

**能力实现细节与契约不一致（重要）**：

| 细节 | 事实 | 证据 |
|---|---|---|
| 在线搜索无分页 | `BangumiLookup.search` 返回 `next_cursor=None`，一次最多 `limit` 条；`ProviderSearchPage.next_cursor` 未被利用 | `providers/bangumi/lookup.py:57-93` |
| 在线详情只支持 subject | `get_entity` 仅 `entity_type=="subject"`，其他 entity 抛 `unsupported`；但 `ProviderDescriptor.entity_kinds` 声明含 `episode` | `lookup.py:94-108`；`registration.py` descriptor |
| 剧集查询 | 在线 API 不支持独立剧集查询；Archive 支持 `lookup_episode/list_episodes` | `archive_index.py:663-747`；`lookup.py:94-108` |
| 在线搜索/详情失败不会抛给上层 | 在 `catalog.fetch_source` 内映射为 `ProviderStatus`（timeout/unavailable/kind），不阻塞其他源 | `catalog.py:574-610` |
| 收藏写入/远端推送 | **退役**：`update_preferences`/`import_collection`/`plan_sync`/`apply_remote_changes`/`resolve_conflict`/`push_fields` 全部抛 `unsupported/retired_operation` | `account_sync.py:887-906` |
| 收藏读取 | `BangumiAccountConnector.read_collection_page`（Bearer，分页/续跑）；`verify_credential` 只读当前身份 | `account_connector.py:115-300`；`account_sync.py:491-679` |
| 连接测试 | manager 只为 `auth_kind=="none"` 生成 `test_connection`；Bangumi 是 `oauth_user` → 永远没有该动作 | `provider_management.py:209-231,316-323` |
| 数据集下载/更新 | 完整（见 §5.2）；但 `checksum_required` 默认 **False**，缺失 `.sha256` 时静默跳过校验 | `archive_datasets.py` `_verify_sidecar`；`config.py` 默认值 |
| 数据集版本号 | `version = version_hint or checksum[:16]`（sha256 前缀，不是语义版本）；`check_update.latest_version` 同源 | `archive_datasets.py:681,497-500` |
| 数据集卸载 | `CatalogDatasetRepository.remove_dataset` 存在但**无调用者**；无服务方法/路由 | `archive_dataset_repository.py:206-216` |

### 4.2 数据结构存在性

| 目标结构 | 现状 | 证据 |
|---|---|---|
| `ProviderDescriptor` | ✅ 数据类，含 media/entity types、capabilities、auth_kind、storage_policy、timeouts | `provider_contracts.py:…` `@dataclass ProviderDescriptor` |
| `ProviderCapabilities` | ⚠️ 无独立类型；用 `frozenset[ProviderCapability]`（4 个枚举）+ 管理视图另用 `ARCHIVE_CAPABILITIES=("dataset_manage","local_search")` | `provider_contracts.py:14-19`；`provider_management.py:30-31` |
| `ProviderConfiguration` | ⚠️ 只有 HTTP 视图 dict（`type/summary/fields/auth/actions`），**无配置模型、无存储、无可写字段** | `provider_management.py:89-126`；前端 `providers.ts` `ProviderConfiguration` |
| `ProviderStatus` | ⚠️ 只有检索期 `ProviderStatus(provider,status,error_code,retry_after)`（`catalog.py:90-95`）；管理视图用 `availability` 字符串（5 值）+ 分散的 `registered/enabled/configured/job/resource` | `catalog.py:90-95`；`provider_management.py:36-39` |
| `DatasetMetadata` | ⚠️ 无类型；`catalog_datasets` 行经 `_dataset_summary` 变 dict（version/status/record_count/checksum/index_path/manifest/error_code） | `migrations/sqlite/0013:277-295`；`archive_datasets.py` `_dataset_summary` |
| `AuthenticationStatus` | ⚠️ 无类型；视图里 `auth={kind,configured,authorized}` | `provider_management.py:89-126`；`providers.ts` |

### 4.3 状态是否被混为一谈

**是，但程度可接受，不需要引入复杂状态机。** 具体混用：

1. **registered / enabled 混用**：`_archive_view` 的 `registered=True` 常量、`enabled` 来自 `ArchiveSource.enabled`（恒 True）；`_online_view` 的 `enabled=True` 也是常量（因为只列 enabled descriptor）。因此前端看到的 `enabled` 字段**没有真实语义**——它永远为真（`provider_management.py:289-345`）。
2. **enabled / installed / imported 分离**：Archive 内部是分开的：`installed = active or ready`，`imported = active`（`provider_management.py:244-245`），`availability` 由 imported/failed 派生（`:256-261`）。
3. **authorized / configured 分离**：`configured` 对 `auth_kind=="none"` 恒真，对 OAuth 用 "provider 是否在 active binding 集合中"（`provider_management.py:306-309`）；`available` 只对在线 provider 用 `configured` 派生（`:338`），对 Archive 用 `imported` 派生。**"可用"的含义因 kind 不同而不同，前端需要按 kind 分支理解**，但字段名相同。
4. **downloading/updating/error**：不为独立状态，而由 `job.status/phase` + `resource.last_error_code` 表达（`provider_management.py:263-287,374-383`）。`update_available/latest_version` 只在 `imported` 时输出，且来自**内存** `_archive_update`（`:252-254,286-287`），重启后丢失（需重新 check_update）。
5. **Archive 未安装 ≠ 未注册**：代码层面确实分开了（视图恒在 + `not_ready` + `download` 动作），这点符合目标。
6. **Bangumi 未授权 ≠ 公开查询不可用**：正确分离——`catalog.search` 不查 binding（`catalog.py:486-575`），授权只影响 `_authorized_providers` 与管理视图（`http_api.py:1193-1197`）。

**能否支撑前端独立渲染？** 可以，但存在两个歧义字段：
- `enabled` 恒真 → 应删除或改为真实启停状态；
- `availability` 的语义随 kind 变化 → 建议在 API 文档中固定语义，或拆成 `installed/configured/authorized/available` 四个布尔 + 一个 `lifecycle` 枚举。

**不建议**为此引入通用状态机；最小修复是"删掉假字段、补真实字段"。

---

## 5. A4：数据源配置与生命周期

### 5.1 在线数据源链路（目标 vs 现状）

```
目标: 前端配置 → HTTP API → 配置校验 → 凭据存储 → Provider 初始化 → 连接测试 → Provider 可用
现状:      ❌         ✅(读)      ❌         ❌          ✅(启动时)     ⚠️(仅无鉴权)   ✅(检索可用)
```

| 环节 | 现状 | 证据 |
|---|---|---|
| 前端配置 | 无配置表单；`configuration.fields` 恒 `[]`，无写入 | `provider_management.py:89-126`；`DataSourceDetailPage.tsx` 渲染 fields（空） |
| HTTP API | 只有 GET configuration，无 PUT/PATCH | `provider_api.py:182-198`（4 路由） |
| 配置校验 | 无（`ProviderConfig` 由 env 构造，无请求级校验） | `composition.py:265-275`；`config.py:164-196` 只校验 MCP 地址 |
| 凭据存储 | **不存储**。OAuth access token 只在 `register_binding` 调用中一次性传给 connector，`account_bindings.credential_ref` 显式写 `NULL` | `http_api.py:1164-1191`；`account_sync_repository.py:211-236`；迁移 0003 列未使用 |
| Provider 初始化 | 启动时 `build_registry` 一次性构造 | `composition.py:271-275` |
| 连接测试 | 只有 auth_kind=none 的在线 provider 可测；Bangumi（oauth_user）恒 `not_configured` | `provider_management.py:209-231` |
| Provider 可用 | Registry enabled 即可被 Catalog 检索；与"是否配置/授权"无关 | `catalog.py:498-505` |

**结论**：在线数据源的"配置→凭据→初始化"链路**只完成了一半**：读取和启用判断有，写入/持久化没有。`config.bangumi_enabled` 是唯一开关（env），`OTAKUNEKO_MCP_*` 是唯一的"配置校验"样板（`config.py:164-196`），但数据源配置没有类似机制。

**OAuth 授权是"半闭环"（重要）**：`authorize` 动作会真的走完 OAuth（`flow.start`/`flow.complete`，`http_api.py:1156-1191`），但回调只把 `grant.access_token` 交给 `account_sync.register_binding` 做一次核验，`create_active_binding` 的 SQL 显式把 `credential_ref`/`authorization_state_ref` 写成 `NULL`（`account_sync_repository.py:211-236`）。而收藏快照读取强制要求调用方每次传 credential（`account_sync.py:491-520`，`create_remote_snapshot` 签名要求 `credential` 参数）。结果是：用户在数据源页点"授权"能成功、绑定状态变 `active`，但随后前端仍只能回到 `DataSettings` 手动粘贴 token（`DataSettings.tsx:99,216,237`；`accountSync.ts` 用 `x-provider-credential` 头逐请求传明文）。**授权流程没有可用的持久化凭据出口，属于 P0 级产品缺陷**，也是"Data Source / External Account"边界没有闭合的直接证据。

### 5.2 离线数据源链路（实现完整，但开箱依赖 `catalog_archive_url`）

```
download → version → fetch archive → checksum → unzip → build index → verify → mark ready → activate → lookup.set_active → 可用
```

| 环节 | 实现 | 证据 |
|---|---|---|
| 用户发起 | `POST /api/v2/catalog/datasets/install`（body：source_id/version/archive_url，`idempotency-key`） | `dataset_api.py:121-149` |
| 版本获取 | `version` 校验正则；缺省版本由 URL/check_update 推导 | `archive_datasets.py:244-330`；`_validate_version` |
| 下载 | `httpx` 流式、`max_download_bytes`、`download_timeout`、`max_redirects`、trusted_hosts、https-only | `archive_datasets.py:244-330`；`_validate_archive_url` |
| 完整性校验 | `.sha256`（64 hex）；`checksum_required` 可配；`latest_version=token[:16]` | `archive_datasets.py:459-…`；`check_update` |
| 解压 | `import_archive_zip(batch_size, progress_cb)`，仅允许安全成员 | `archive_datasets.py` `_build_index`；`archive_index.py:344-380` |
| 索引构建 | 临时 `.build-*` 目录 → `ArchiveIndexBuilder` → 临时 index 校验 → `os.replace` | `archive_datasets.py` `_build_index` |
| 激活 | `activate_ready`：仅 `status=="ready"` → `repo.activate` → `lookup.set_active` → 清理 superseded | `archive_datasets.py:429-458` |
| 失败 | `_mark_dataset_failed(dataset_id, error_code)`；旧 active 不受影响；`finally` 清 work_dir | `archive_datasets.py` `_mark_dataset_failed` |
| 取消 | `cancel(job_id)`：jobs.cancel + `_cancel_requested` + task.cancel | `archive_datasets.py:331-342` |
| 重试 | 失败态视图给 `retry` 动作 → 重新 install；同版本 fresh 行可复用重置 | `provider_management.py:263-277`；`_stage_dataset` |
| 更新 | `check_update` 比较 checksum → `update_available=true` → `update` 动作建新版本，构建完成后原子切换；**旧版本继续服务直到切换** | `archive_datasets.py:459-…`；`_activate_dataset` |
| 重复下载/索引 | `_stage_dataset` 对同版本 active/ready/building/staged 抛 `conflict`；`business_jobs` 部分唯一索引限制每 job_kind+provider 一个活动任务 | `archive_datasets.py`；`migrations/sqlite/0013:249-273` |
| 卸载 | ❌ 无 | 方法清单/路由清单 |
| 禁用是否删数据 | 无禁用入口，故无删除路径；数据集卸载也不存在 | — |
| 跨重启 | 数据集行 + 文件持久化；`load_active()` 在 lifespan 恢复指针；`recover()` 重调度 queued jobs | `http_api.py:2511-2512`；`archive_datasets.py:343-365` |

**离线链的关键限定（决定"开箱是否可用"）**：

| 事实 | 说明 | 证据 |
|---|---|---|
| `archive_url` 必填 | `install` 在 `archive_url` 与 `source.archive_url` 都为空时抛 `ServiceError("invalid_request")`；默认 `catalog_archive_url=None`（无 env 入口则无默认） | `archive_datasets.py:244-284`；`config.py`；`archive_datasets.py:110-167`（`ArchiveSource.archive_url`） |
| 前端不传 URL | `DataSourceDetailPage` 对 download/update/retry 固定发空 body，只有 cancel 填 `job_id` | `DataSourceDetailPage.tsx:266-276` |
| → 开箱行为 | 未配置 `OTAKUNEKO_CATALOG_ARCHIVE_URL` 的部署：点"下载/更新/重试"必然 400 `invalid_request`；配了 env 则可用（install 回退到 source.archive_url） | 组合上述两行 |
| 完整性校验默认宽松 | `checksum_required=False` 默认；缺失 `.sha256` 时静默跳过校验（只有显式开启才强制） | `archive_datasets.py` `_verify_sidecar` |
| "版本"是 checksum 前缀 | `version = version_hint or checksum[:16]`；`check_update.latest_version` 同样取 `token[:16]`，不是语义版本号 | `archive_datasets.py:681,497-500` |
| 下载任务句柄是内存态 | `self._tasks` / `_cancel_requested` / `_lease_owners` 只在进程内；重启后 running 作业只能等租约过期标 `lease_expired`，`recover` 只重排 queued | `archive_datasets.py:164-166,343-365`；`business_jobs.py:230-248` |
| 无自动重试循环 | `retry` = 再发一次 install（新 job）；`max_attempts=3` 只用于租约/claim，不是自动重试策略 | `provider_management.py:263-277`；`business_jobs.py:110-143` |
| 更新/删除旧目录 | 激活原子切换；in-flight reader 持旧句柄可继续读；旧目录删除失败被 suppress（Windows 句柄占用时可能残留目录，不中断查询） | `archive_datasets.py` `_activate_dataset`/`_cleanup_superseded` |
| MCP 进程不恢复索引 | `load_active()` 只在 HTTP 进程 lifespan 调用；MCP 进程 `_serve` 自行 `build_services` 但从不调用 `load_active()` → MCP 侧 `ArchiveIndexLookup` 永远 `unavailable`（见 §10.2） | `http_api.py:2511-2512`；`mcp/server.py:261-332`；`archive_index.py` `_require_reader` |

### 5.3 数据集管理是否必须经过 Media MCP Tool

**否。** 全部经独立 HTTP API（`dataset_api.py` + `provider_api.py` 的 actions），Media MCP 没有数据集工具；`mcp/tools.py` 只注册 10 个只读业务工具。Media MCP 只读 `otakuneko://media/providers` 资源（`provider_directory.data_sources_resource_payload`），不含写能力。

### 5.4 配置/状态存储位置

| 状态 | 存储位置 | 跨重启 | 证据 |
|---|---|---|---|
| Provider 启用 | 进程内 `ProviderConfig.enabled`（来自 env `OTAKUNEKO_BANGUMI_ENABLED`） | 需重启才生效 | `config.py:37,87`；`composition.py:265-275` |
| Provider 凭据 | 不存储（一次性传递） | N/A | `account_sync_repository.py:211-236` |
| 数据集版本/激活 | `catalog_datasets` 表 + 文件系统 | 是 | 迁移 sqlite/0013:277-295 |
| 安装任务/进度 | `business_jobs` 表 | 是（`recover`） | 迁移 0013:249-273 |
| 更新检查结果 | 内存 `ProviderManager._archive_update` | **否** | `provider_management.py:201-205,252-254` |
| 账户绑定 | `account_bindings`/snapshot 表 | 是 | 迁移 0003/0004 |
| 第三方 MCP 注册/凭据 | `mcp_*` 表 + `CredentialCipher` | 是 | 迁移 0013/0014；`mcp/runtime.py` |

---

## 6. A5：Catalog Service 检索链路

### 6.1 调用链与数据流

```mermaid
flowchart LR
  subgraph Entry["入口"]
    H1["GET /api/v2/catalog/search"]
    H2["GET /api/v2/catalog/media/{id}"]
    M1["MCP media_search"]
    M2["MCP media_get_detail"]
    C1["POST /library/collect (物化)"]
    C2["merge commit (物化)"]
  end
  H1 -->|"CatalogSearchRequest"| S["CatalogService.search"]
  M1 -->|"MCPReadTools.media_search"| S
  H2 --> D["CatalogService.get_media"]
  M2 --> D
  C1 --> MAT["CatalogService.materialize_external_ref"]
  C2 --> MAT
  S --> LOCAL["tx.search_local（本地已持久化 media）→ confirmed"]
  S --> SEL["_searchable_sources：registry.enabled_sources(lookup_search)"]
  SEL --> API["bangumi.api → BangumiLookup（bgm.tv）"]
  SEL --> ARC["bangumi.archive → ArchiveIndexLookup（本地 FTS）"]
  API --> PAGE["ProviderSearchPage"]
  ARC --> PAGE
  PAGE --> ABS["absorb_page：find_by_external_ref → 已持久化→confirmed；否则 candidate；去重"]
  ABS --> MERGE["confirmed 按标题排序 + candidates 按 score 排序；freshness/partial"]
  MERGE --> OUT["CatalogSearchResult(items, providers, queried/skipped sources)"]
  MAT --> REG["registry.lookup(provider) + get_entity"]
  REG --> PERSIST["_persist_entity/_persist_relations/_persist_airings → media_* 表"]
```

### 6.2 逐场景

| 场景 | 入口 | Service | Provider 选择 | 本地 DB | 顺序/回退 | 结果处理 |
|---|---|---|---|---|---|---|
| Agent 经 Media MCP 搜索 | `media_search` tool（`mcp/tools.py:47-64`） | `MCPReadTools.media_search` → `services.catalog.search`（`mcp/catalog.py:451-473`） | Catalog 内部 `_searchable_sources`；MCP 不自选 | 同一套 `tx.search_local` | 同 HTTP：本地 confirmed + 远程并发 | 投影裁剪（≤20 条/32KB） |
| 前端直接搜索 | `GET /catalog/search`（`http_api.py:1212-1231`） | `CatalogService.search` | 同上 | 同上 | 同上 | 原样 JSON |
| 根据作品 ID 获取详情 | `GET /catalog/media/{id}` / `media_get_detail` | `get_media` | 不涉及 provider（只读本地） | `catalog.read` 事务内读 | 无回退；merged 追 8 层 | `MediaDetails` 投影 |
| 查询剧集 | 详情内 `airings`/`broadcast_slots`；Archive `list_episodes` | `list_source_airings`/`lookup` | 由 media 的 external refs | 读 `broadcast_slots` | 无 | 投影 |
| 本地媒体目录检索 | 同 search 的 `search_local` | repository | 无 | 是 | **先于远程**执行 | `MediaSummary`（confirmed） |
| Archive 检索 | `bangumi.archive` source | `ArchiveIndexLookup` | registry source priority=200 | 间接（absorb 时查 external ref） | 与 API 并发（除非 policy 限制） | 同 search |
| 在线 API 检索 | `bangumi.api` source | `BangumiLookup` | registry source priority=100 | 间接 | 并发 | 同 search |
| 外部资料持久化 | collect / merge commit | `materialize_external_ref` | 由 `provider` 参数指定 | 写 `media_*` | 无（直接 lookup_detail） | 返回 media_id |
| 收藏同步取元数据 | snapshot 创建时不取；merge commit 时 `MediaMergeService` materializer | `catalog.materialize_external_ref` | 由 entry provider 指定 | 写 `media_*` | 未命中→minimal entity（fallback title） | 合并后写 library |

### 6.3 七个判断

1. **Media MCP 是否只调用 Catalog？** 是。`MCPReadTools` 只调 `services.catalog/library/library_query/business_events/progress`（`mcp/catalog.py:446-…`）；`media_search` 不接触 registry。
2. **Media MCP 是否自行选择 Provider？** 否。`policy` 原样透传给 `CatalogSearchRequest`（`tools.py:55-64`），选择在 `catalog.py:498-505`。
3. **前端搜索与 MCP 搜索是否使用不同实现？** 同一 `CatalogService.search` 实现，不同进程实例（A9），不同结果投影。
4. **是否存在两套独立媒体检索逻辑？** 不存在。唯一"另一套"是 Agent 原生 `bangumi.api` 工具（`BrowserApiAdapter` 直连 `/v0`），它不写 Catalog、不做归一化，是第三条 Bangumi 访问路径，不算检索实现分叉但目前是策略漏洞。
5. **Catalog 是否可在完全不初始化 Media MCP 的情况下工作？** 是。`build_services` 不依赖 MCP；`http_api` 的 catalog 路由在 `mcp_runtime`/`mcp_catalog` 为 None 时照常挂载（`http_api.py:2320-2478`）。
6. **本地优先/在线回退是否可复用？** 已实现且可复用：`SEARCH_POLICIES={"auto","local_preferred","online_preferred","offline_only"}`（`catalog.py:44`），本地先用剩余 slot 轮转分配远程配额（`:552-572`），失败以 `ProviderStatus` 表达、不吞异常（`:574-610`）。**注意**：`offline_only` 指"只查本地 DB"，不查 Archive（`:546-549` 跳过所有 source）——命名易误导，建议在文档/前端说明。
7. **是否需要新增检索策略模块？** 不需要。策略已在 `CatalogService` 内聚；只有当"按数据源优先级/用户偏好动态排序"成为需求时才需要抽 `SearchPolicy`，目前 YAGNI。

### 6.4 三类数据的区分

| 数据类别 | 载体 | 是否 Provider | 检索路径 | 证据 |
|---|---|---|---|---|
| 本地业务库已持久化作品 | `media_items`/`media_titles`/… | **不是** Provider | `search_local` → confirmed | `catalog.py:514-530` |
| Archive 离线公共数据 | 本地 SQLite 索引文件 | 是（source `bangumi.archive`，kind=offline_archive） | `ArchiveIndexLookup` | `composition.py:206-229` |
| 在线 API 数据 | bgm.tv | 是（source `bangumi.api`） | `BangumiLookup` | `lookup.py:57-108` |

`absorb_page` 每次都会查 `find_by_external_ref`，把"远程结果中已持久化"的那些升级为 confirmed（`catalog.py:650-663`），实现本地/远程去重。**ID 映射**：外部 `(provider, entity_type, external_id)` ↔ 内部 `media_id` 存于 `media_external_refs`（迁移 0002）；`MediaCandidate` 携带 `provider/external_id/source_id` 供前端收藏时物化。**来源版本**：`media_source_values.fetched_at/source_updated_at/completeness`（迁移 0002）。**新鲜度**：`CatalogSearchResult.freshness` 由 queried/partial/failed/skipped 派生（`catalog.py:707-713`）；provider 级 TTL 在 `StoragePolicy.cache_ttl_seconds`/`SourceDescriptor.default_ttl_seconds`。

**关键差异（两个消费者）**：Web 进程在 lifespan 中执行 `archive_datasets.load_active()`（`http_api.py:2511`），因此 Archive source 的 `ArchiveIndexLookup` 有 active 索引；Media MCP 进程的 `_serve` **没有**调用 `load_active()`（`mcp/server.py:261-332`），其 `ArchiveIndexLookup._require_reader()` 在 `_active_path is None` 时抛 `ProviderError("unavailable")`（`backend/src/otakuneko_infrastructure/archive_index.py` `ArchiveIndexLookup`），被 `catalog.search` 吸收为 provider 状态（`catalog.py:598-610`）。**结论：Agent 经 Media MCP 的 `media_search` 目前检索不到 Bangumi Archive 数据，而前端可以。** 这不是"两个实现"，而是"同一实现、两份进程状态、只有一份被初始化"。

---

## 7. A6：数据源、账户授权与 Personal Library 的边界

### 7.1 逐问回答

| # | 问题 | 结论 | 证据 |
|---|---|---|---|
| 1 | 公共 API 与个人账户 API 是否共享 Provider | **同一条目、不同通道**：同一 `ProviderRegistration`（provider_id="bangumi"）挂 lookup + account_connector，但 `BangumiLookup`（匿名 UA）与 `BangumiAccountConnector`（per-request Bearer）是两个类；`account_connector` 是 provider 级能力，SourceDescriptor 禁止声明 | `providers/bangumi/registration.py:43-71`；`lookup.py:37-108`；`account_connector.py:80-300`；`provider_contracts.py` SourceDescriptor 校验 |
| 2 | 公开作品查询是否必须登录 | 需要 **OtakuNeko 自身会话**（或 MCP 内部 token），**不需要 Bangumi 账户** | `http_api.py:792-801`；`catalog.py` 仅校验 `catalog.read`；`lookup.py:54-55` 只带 UA/Accept |
| 3 | 个人账户凭据由谁管理 | `BangumiOAuthFlow`（进程内 state，token 不缓存）+ `AccountSyncService.register_binding`（只落 external_account_id/scopes）；`account_bindings.credential_ref` 显式写 NULL；`mcp_credentials` 只服务第三方 MCP | `bangumi_oauth.py:40-43,108-167`；`http_api.py:1164-1191`；`account_sync_repository.py:211-236`；`mcp/credentials.py` |
| 4 | Personal Library 是否直接访问 Bangumi API | 否。`LibraryService`/`LibraryQueryService` 只依赖 repositories；外部身份只在 collect/merge 经 Catalog 物化 | `library.py` imports；`library_query.py:80-83`；`media_collection.py:66` |
| 5 | 收藏同步是否经 Catalog 取元数据 | 同步本身**不取**元数据，只查 `find_by_external_ref` 得 resolved media_id；元数据获取延后到合并提交 `MediaMergeService` → materializer → `catalog.materialize_external_ref` | `account_sync.py:779-788`；`media_merge.py:1077-1111`；`composition.py:342-344`；`catalog.py:960-1049` |
| 6 | 公共资料与个人收藏是否混存 | 否。`media_items/library_items` 无 provider/凭据字段；provider 快照在 `media_external_refs/media_source_values/...`；远端收藏在 `external_collection_items/remote_snapshot_items` | 迁移 0001（`media_items`/`library_items`）、0002、0003、0004 |
| 7 | 禁用 Bangumi 数据源是否同时禁收藏同步 | **是**。同一 `ProviderConfig.enabled`：connector 要求 `providers.is_enabled`；同一 flag 还决定 Archive 检索源注册、OAuth start/callback、authorize 动作 | `account_sync.py:278-290`；`composition.py:206-229,265-275`；`http_api.py:1159-1167,1203` |
| 8 | 禁用 Media MCP 是否影响收藏同步 | 否。account-bindings/snapshots/merge 路由与 `account_sync` 不依赖 MCP runtime；MCP 只影响 Agent 工具注入 | `http_api.py:1606-1658,2377-2394`；`browser_agent.py:380-389`；`test_mcp_directory_api.py:124` |
| 9 | 解除 Bangumi 授权是否影响公共检索 | 否。revoke 只改 binding status；search 不查 binding | `account_sync.py:452-489`；`catalog.py:486-575` |
| 10 | 删除/卸载 Archive 是否影响个人收藏 | **卸载不存在**。收藏与 archive 文件/active 指针解耦；`get_media` 是纯 DB 读 | `archive_datasets.py` 方法清单；`dataset_api.py:175-190`；`catalog.py:749-767` |

### 7.2 三层概念的真实边界

```mermaid
flowchart LR
  subgraph DS["Data Source（公共媒体接入）"]
    PR["ProviderRegistry 快照<br/>provider_registry.py:184-235"]
    PM["ProviderManager 视图/动作"]
    AD["ArchiveDatasetService + 索引文件"]
  end
  subgraph EXT["External Account（用户身份与远程账户）"]
    OA["BangumiOAuthFlow（进程内）"]
    AS["AccountSyncService（瞬时凭据）"]
    BD[("account_bindings / remote snapshots")]
    CN["BangumiAccountConnector"]
  end
  subgraph LIB["Personal Library（收藏/评分/评价/进度）"]
    LS["LibraryService / LibraryQueryService"]
    LI[("library_items / progress_records")]
  end
  subgraph CAT["Media Catalog（公共资料）"]
    CS["CatalogService"]
    MD[("media_items / media_external_refs")]
  end
  PR --> CS
  AD -->|"import → 持久化"| CS
  PM --> AD
  OA -->|"access_token 一次性"| AS
  AS --> CN --> Bangumi[(bgm.tv)]
  PR -->|"匿名 lookup"| Bangumi
  BD --> MERGE["MediaMergeService"] --> CS
  MERGE --> LS
  LS --> LI
  CS --> MD
  AG["Agent 原生 bangumi.api bundle"] -->|"绕过 Registry"| Bangumi
```

**边界判定**：

| 关系 | 状态 | 证据 |
|---|---|---|
| Data Source ↔ Catalog | 合理单向依赖（Catalog 通过 registry 选源） | `catalog.py:498-505` |
| Catalog ↔ Personal Library | 完全独立（库只存 media_id + 用户字段） | 迁移 0001；`library.py` imports |
| Data Source ↔ External Account | 单读耦合（connector 要求 provider enabled；不共享凭据） | `account_sync.py:278-290` |
| External Account ↔ Personal Library | 单读耦合（快照→合并→写库；同步不直接写库） | `account_sync.py:779-788`；`media_merge.py:1077-1111` |
| 数据源启停 ↔ 运行期状态 | **未实现**（无 API、无持久化、需重启） | `provider_api.py:182-198`；`composition.py:265-275` |
| 数据源 ↔ Agent 原生工具 | **未分离**（原生 bundle 不受 enabled/授权约束） | `browser_agent.py:344-377`；`bangumi_agent_tools.py:43-44` |

**是否需要拆分职责？** 三层实体**不需要**再拆。需要收敛的是四个横切点：
1. "Archive 是否可用"不应挂在 bangumi provider enabled 上（独立 provider_id 或独立注册条件）；
2. Agent 原生 `bangumi.api`/`bangumi.reviews` 应纳入统一数据源策略，或明确声明"公共只读、与数据源开关无关"并在 UI 说明；
3. Provider 配置与启停需要持久化 + API，否则数据源页的"启停"永远只是改 env + 重启；
4. `account_bindings.credential_ref/authorization_state_ref` 是死列，应删除或落地，避免被误认为存在凭据存储。

---

## 8. A7：Media MCP 的职责与耦合程度

### 8.1 生产注册的 Tools / Resources / Prompts

| 类型 | 数量 | 清单 | 证据 |
|---|---|---|---|
| Tools | 10 | `media_search`、`media_get_detail`、`media_get_relations`、`media_get_broadcasts`、`library_list`、`library_query`、`library_stats`、`media_batch_get`、`library_history`、`progress_get` | `mcp/tools.py:22-237`；`mcp/server.py:216-224` |
| Resources | 2 | `otakuneko://ui/manifest`（`media_mcp_manifest()`）、`otakuneko://media/providers`（`provider_directory.data_sources_resource_payload`） | `mcp/server.py:182-208` |
| Prompts | 0 | — | `mcp/` 下无 prompt 注册 |

工具共同点：`ToolAnnotations(read_only_hint=True, destructive_hint=False, idempotent_hint=True, open_world_hint=True)`、`structured_output=False`（`mcp/tools.py`）；每次调用要求 `get_access_token()`，`ServiceError` → `MCPBusinessToolFailure(code)`；统一 `MCPToolEnvelope{ok,data,error}`，超过 `MAX_RESULT_BYTES=32KB` 返回 `result_too_large`（`mcp/catalog.py:20-21,102`）。

### 8.2 每个工具的职责

| 工具 | 业务用途 | 调用 Service | 直接访问 Provider | 管理数据源 | 副作用 |
|---|---|---|---|---|---|
| `media_search` | 目录检索（policy 透传） | `services.catalog.search` | 否（Catalog 内选源） | 否 | 无 |
| `media_get_detail` | 媒体详情 | `services.catalog.get_media` | 否 | 否 | 无 |
| `media_get_relations` | 关联作品 | `services.catalog.get_relations` | 否 | 否 | 无 |
| `media_get_broadcasts` | 播出时间表 | `services.catalog.list_source_airings` | 否 | 否 | 无 |
| `library_list` | 收藏列表 | `services.library.list_items` | 否 | 否 | 无 |
| `library_query` | 收藏复杂查询 | `services.library_query.query` | 否 | 否 | 无 |
| `library_stats` | 收藏统计 | `services.library_query.stats` | 否 | 否 | 无 |
| `media_batch_get` | 批量媒体 | `services.library_query.media_batch` | 否 | 否 | 无 |
| `library_history` | 收藏变更历史 | `services.business_events.list_events` | 否 | 否 | 无 |
| `progress_get` | 观看进度 | `services.progress.get_progress` | 否 | 否 | 无 |

### 8.3 十二项职责判定

| 职责 | 是否承担 | 证据/说明 |
|---|---|---|
| Provider 注册 | 否 | 注册在 `build_registry`（启动配置）；MCP 只读投影 `enabled_descriptors()` |
| Provider 实例化 | 否 | 实例由 `build_services`/Host 注入；MCP 不构造 registry |
| 数据源配置读写 | 否（读写都没有） | 无工具；resource 只读 `list_providers()` 视图 |
| 凭据存储 | 否 | MCP 自身认证用 OAuth introspection/internal harness token，与数据源凭据无关 |
| 数据集下载/安装/版本管理 | 否 | 全部在 `ArchiveDatasetService` + `dataset_api` |
| 查询策略决策 | 否 | `policy` 原样透传（`tools.py`），决策在 `catalog.py` |
| 媒体数据归一化 | 否（仅展示层投影） | `mcp/catalog.py` `project_*` 只做字段映射/裁剪；归一化在 catalog/provider adapter |
| 收藏同步 | 否 | 无同步/写工具；`library_*` 全只读 |
| 数据库直接读写 | 否 | `mcp/{server,tools,catalog,descriptor,identity,ids,notifications}.py` 无 database/sqlite/repository import |
| 参数解析与结果转换 | **是（适配层核心职责）** | schema + `additionalProperties=False`、token→ExecutionContext、projection、envelope、错误码映射 |
| 数据源发现 | 仅只读资源 | `otakuneko://media/providers` 读 `ProviderManager` 视图；同一 registry 也由 HTTP 使用，属共享业务的只读投影 |
| 数据源生命周期 | 否 | 不安装、不激活、不启停 |

### 8.4 结论

**Media MCP 已经是真正的薄只读适配层，不需要迁移任何职责。** 它的越界只有一处且可接受：`otakuneko://media/providers` resource 读 `ProviderManager` 视图（`mcp/server.py:203`、`provider_directory.py:113-119`）。这是共享业务的只读投影，符合"Media MCP 可把数据源能力暴露给 Agent，但不是生命周期所有者"的原则。它带来的唯一问题是**入口重复**：Media MCP 详情页因此出现"数据源"tab（manifest `sections.sources`，`mcp/descriptor.py`），而前端已有独立数据源页——建议保留 resource 作为 Agent 发现能力，但不在 MCP 页面渲染为管理入口。

补充：Media MCP 是**独立 uvicorn sidecar**（`127.0.0.1:8001/mcp`，`streamable_http_app`，body ≤64KB，`mcp/server.py:210-258,319-329`），不是 stdio、不是动态注册。`mcp/api.py` + `registration_store` + `credentials` + `oauth_*` 是**用户注册第三方 MCP 服务**的管理面（`mcp/runtime.py:89`、迁移 0013/0014），与 Media MCP 是两个不同子系统，审计时不可混淆。

---

## 9. A8：HTTP API 与前端独立管理能力

### 9.1 数据源/Provider API（均 `catalog.manage`，context 由 `_dataset_context` 构造）

| 路由 | Method | 处理函数 | 依赖服务 | 权限 | 前端接入 | MCP 依赖 |
|---|---|---|---|---|---|---|
| `/api/v2/catalog/providers` | GET | `_list_route`（`provider_api.py:123`） | `ProviderManager.list_providers(authorized=_authorized_providers)` | catalog.manage + 本地 owner | ✅ DataSourceListPage | 无 |
| `/api/v2/catalog/providers/{id}` | GET | `_detail_route`（`:129`） | `manager.get_provider` | 同上 | ✅ DataSourceDetailPage | 无 |
| `/api/v2/catalog/providers/{id}/configuration` | GET | `_configuration_route`（`:137`） | `manager.configuration` | 同上 | ⚠️ 调用但 fields 恒空、无表单 | 无 |
| `/api/v2/catalog/providers/{id}/actions/{action}` | POST | `_action_route`（`:147`） | `manager.perform_action`；`authorize` → `_authorize_provider`（仅 bangumi） | 同上 + `Idempotency-Key` + same-origin | ✅ DataSourceDetailPage 按钮 | 无 |

动作面（`provider_management.py:127-231`）：archive `download/retry/update → archive.install`（202）、`import → activate_ready`、`cancel → archive.cancel`、`check_update`；online 仅 `test_connection`（`auth_kind=="none"`）或 `authorize`。**无 enable/disable、无配置写入、无凭据读写。**

### 9.2 数据集/任务 API（均 `catalog.manage`）

| 路由 | Method | 处理函数 | 依赖服务 | 前端接入 | 备注 |
|---|---|---|---|---|---|
| `/api/v2/catalog/sources` | GET | `_sources`（`dataset_api.py:110`） | `ArchiveDatasetService.list_sources` | ✅ DataSettings | 内置 source 列表 |
| `/api/v2/catalog/datasets?source_id=` | GET | `_datasets`（`:114`） | `list_datasets` | ✅ DataSettings | 版本列表来自 repo |
| `/api/v2/catalog/datasets/install` | POST | `_install`（`:121`） | `install(...)` → 202 job | ✅ DataSettings | idempotency-key；版本正则校验 |
| `/api/v2/catalog/jobs/{job_id}` | GET | `_job`（`:150`） | `BusinessJobService.get(job_id)`（`business_jobs.py:89`，**无 owner 过滤**） | ✅ 轮询 | `require_scope(catalog.manage)` 但 job 未按 owner 校验 |
| `/api/v2/catalog/jobs/{job_id}/cancel` | POST | `_cancel`（`:155`） | `datasets.cancel` | ✅ DataSettings | 同样未校验 job owner |

**缺口**：无 uninstall/delete 数据集路由；无独立"检查更新"HTTP 路由（只有 provider action `check_update`）。

### 9.3 授权/收藏同步/媒体/Catalog 路由（`http_api.py:2320-2463`）

| 路由 | Method | 处理函数 | 依赖服务 | 前端接入 | MCP 依赖 |
|---|---|---|---|---|---|
| `/api/v2/auth/bangumi/start` | POST | `oauth_start`（`http_api.py:1156`） | `BangumiOAuthFlow.start`；未启用→`provider_capability_unavailable` | ⚠️ 主要经 provider action `authorize` | 无 |
| `/api/v2/auth/bangumi/callback` | GET | `oauth_callback`（`:1164`） | `flow.complete` → `account_sync.register_binding`；302 回数据源页 | ✅ 浏览器回跳 | 无 |
| `/api/v2/account-bindings`、`/{id}/revoke` | GET/POST | `bindings_*`（`:2377-2379`） | `account_sync` | ✅ DataSettings | 无 |
| `/api/v2/account-bindings/{id}/snapshots`、`/snapshots/{id}` | POST/GET | `snapshot_*`（`:2380-2383`） | `account_sync` | ✅ DataSettings | 无 |
| `/api/v2/merge-previews` 系列 | POST/GET | merge 系列（`:2384-2394`） | `media_merge` | ✅ DataSettings | 无 |
| `/api/v2/catalog/search`、`/media/{id}`、`/broadcasts` | GET | `catalog_*`（`:1212-1250`） | `runtime_services.catalog` | ✅ collections/SearchBar/ImportModal | 无 |
| `/api/v2/library/*` | GET/POST/PATCH/DELETE | library 系列 | library/library_query/business_events | ✅ `/collections` | 无 |
| `/api/v2/mcp/servers`、`/{id}/resources` | GET | `mcp_servers`/`mcp_server_resource`（`:2228-2263`） | `mcp_catalog` + `mcp_runtime.registration` + `provider_directory(registry)` | ✅ IntegrationsListPage/McpDetailPage | **是** |

认证链：`_context:792`（session cookie → `identity.context_from_session`，拒绝 Authorization header，写操作 same-origin）→ `_dataset_context:804`（只有本地 owner 由服务端追加 `catalog.manage`；明确不给 MCP/agent/delegated）。

### 9.4 前端现状与迁移分类

**入口位置**：主入口在"插件与 MCP"页 header 的「数据源管理」按钮 → `/console/integrations/sources`（`IntegrationsListPage.tsx:646-659`，testid `data-sources-link`；常量 `dataSourceData.ts:17`）。**不必须进入 Media MCP 详情页**；MCP 详情页里的"数据源"只是 manifest 声明的 resource_list，从 `otakuneko://media/providers` 读取并给跳转链接。

| 分类 | 项目 | 证据 |
|---|---|---|
| **可直接复用页面/组件** | `DataSourceListPage.tsx`、`DataSourceDetailPage.tsx`、`services/v2/providers.ts`、`types.ts` 的 Provider 类型 | 无 MCP import，纯 `/catalog/*`；数据来自真实后端 |
| **只需移动入口** | 「数据源管理」按钮 + 路径常量 + 面包屑 | `IntegrationsListPage.tsx:646-659`；`dataSourceData.ts:17`；`DataSourceDetailPage.tsx` 返回链接 |
| **需修改依赖** | `BangumiProviderPage.tsx`（`mcpService.directory()` → `providerService.get("bangumi")`，删除 `MEDIA_MCP_BACK_PATH`）；`McpDetailPage` 的 sources tab（若保留则保持只读） | `BangumiProviderPage.tsx`；`McpDetailPage.tsx:32-42,163-165` |
| **需补后端接口** | Provider 配置读写/校验、enable/disable、dataset uninstall/delete、`/catalog/jobs/{id}` owner 校验、独立 check_update HTTP | 见 §9.1/9.2；`provider_management.py:89-126` |
| **尚未实现** | 设置中心"数据源"分类页与通用数据源卡片；provider 配置表单；SSE 进度（仅轮询）；旧路径页面清理/重定向 | `SettingsCenter.tsx` 三分类；`DataSourceDetailPage.tsx` 1.5s 轮询 |

**其他核验**：
- API Client 是否与 MCP Client 混合：`providers.ts`/`datasets.ts`/`accountSync.ts` 全部走 `services/v2/http.ts`（`/api/v2`、cookie、`Idempotency-Key`），与 `services/v2/mcp.ts`（`/mcp/*`）分层清晰；唯一混用点是旧 `BangumiProviderPage.tsx:85`（`mcpService.directory()` + `accountSyncService`），而该页是孤儿页。
- Query Key/Store/Context：无 react-query/SWR；数据源页本地 `useState/useEffect`，不读 MCP 状态；`useApiStore` 的 provider 是 LLM 模型 provider（命名撞车）。
- 静态/Mock/localStorage：数据源页无；`Integrations/storage.ts` 的 localStorage 只存第三方 MCP 草稿（schemaVersion 1）。
- 进度/错误：真实 job 字段（status/phase/progress/error_code），1.5s 轮询，无 SSE。
- MCP 禁用后入口：不消失（按钮无条件渲染；页面只调 `/catalog/providers`）。
- 自定义设置承载：`SettingsCenter` 目前三分类（记忆与个性化/外观/数据与同步），无"数据源"；`DataSettings` 已有 Archive 数据集区块（约 `:500`）与账户/合并区块，可作为承载位，但需从"Bangumi 专用"泛化为"数据源通用"。

---

## 10. A9：启动装配与独立运行验证

### 10.1 真实初始化顺序（静态追踪）

1. 进程入口 `python -m otakuneko_backend.http_api` → `main()` 读 `BackendConfig.from_env()` → `create_app(config)` → uvicorn（`http_api.py:2673-2685`）。**app 构造早于 server 启动。**
2. `create_app` 校验 `http_cursor_secret` 等（`http_api.py:982-985`）。
3. `build_services`（`composition.py:232-367`）：DB + `repositories.migrate()` → IdentityService → BusinessJobService → `ArchiveIndexLookup()`（无 active）→ `build_registry` → `_archive_source_registrations` → `ArchiveDatasetService` → Library/Progress → `CatalogService` → `BangumiOAuthFlow`（可选）→ `ProviderManager` → LibraryQuery → AccountSync → MediaMerge → MediaCollection → InterestFoundation。
4. `apply_personal_dependencies`（`http_api.py:986-988`）。
5. `_build_mcp_catalog`（`:989`，实现 `:856-928`）：内置 Media MCP descriptor + 第三方 MCP 描述符 + internal token factory；都无→None。
6. `_build_mcp_runtime`（`:990`，实现 `:931-948`）：第三方 MCP 的 DB/加密凭据/OAuth/通知运行时；无 database 或缺 harness→None。
7. harness 可用性探测与 agent 路由导入（`:991-1010`）、`browser_agent_default`/`browser_agent_tool_grants`/`mcp_namespace_grant`（`:1025-1041`）。
8. 路由构造：catalog/library/account/merge/operations/personal → `create_dataset_routes`（`:2464-2470`）→ `create_provider_routes`（`:2471-2478`）→ `mcp_routes` → agent routes → task-run approval（`:2494-2500`）。
9. `app.state.*` 注入（`:2566-2570`）。
10. **lifespan**（`:2502-2543`）：`archive_datasets.load_active()` → `recover()` → 默认 `build_browser_agent(...)` + `composition.startup()` → `mcp_runtime.sync_watchers()` → 后台 `_mcp_refresh_loop`。
11. Media MCP 独立进程（若启动）：`mcp/server._serve` → `build_services(backend_config)`（`mcp/server.py:310-311`）→ `create_mcp_app` → uvicorn。**不执行 `load_active()`/`recover()`。**

顺序与目标参考的差异：数据源服务（Registry/Catalog/ArchiveDatasetService）在 **HTTP 路由与 MCP 之前** 构造；Agent Runtime 在 **lifespan 内** 构造；MCP 注册只影响 Agent 工具发现，不影响数据源。

### 10.2 隐性耦合判定

| 判断项 | 结论 | 证据 |
|---|---|---|
| 关闭 MCP 时数据源服务是否未初始化 | **否**，无条件初始化 | `http_api.py:986-990`；`test_provider_management_http.py:25` |
| HTTP 是否经 MCP 对象间接访问 Catalog | **否**，直接持 `runtime_services` | `http_api.py:1212-1231,2464-2478` |
| Provider 生命周期是否绑定 MCP Server | **否**，但双进程双 registry | `mcp/server.py:310-311` |
| MCP Catalog 是否数据源发现唯一入口 | **否**，HTTP 与 MCP resource 两个只读入口 | `http_api.py:2247`；`mcp/server.py:182-208` |
| Harness Core 是否持有媒体业务对象 | **否** | `harness_host/mcp_composition.py:1-27`；`harness_core` 无 otakuneko 导入 |
| Provider 是否被重复创建 | **是**（两进程各一次 + Agent 原生 Bangumi 第三条路径） | `composition.py:271`；`mcp/server.py:311`；`browser_agent.py:344-377` |
| 数据源禁用后缓存是否失效 | 无运行期禁用入口，故无失效逻辑；TTL 缓存落 `media_source_values` | `provider_registry.py:69-78` |
| MCP 重启是否丢失数据源状态 | **否**（数据源态来自 env + DB；MCP 态在 `mcp_*` 表） | 迁移 0013/0014 |

### 10.3 场景矩阵

状态：正常 / 部分可用 / 不可用 / 未实现 / 证据不足。依据列：**测**=既有测试用例位置（静态阅读，未执行）、**静**=静态代码推断、**缺**=证据不足。

**表 A：启动与 MCP 状态**

| 能力 | 正常启动 | Media MCP 禁用 | Media MCP 未注册 | MCP 初始化失败 | Harness Core 不可用 |
|---|---|---|---|---|---|
| 数据源管理 | 正常（测 `test_provider_management_http.py:25/56/82`） | 正常（静） | 正常（静） | 不可用（静；`http_api.py:990` 无 try/except，推断 create_app 失败） | 正常（测 `test_personal_standalone.py:511-590`） |
| 作品检索 | 正常（测 `test_http_media.py:94/331`、`test_catalog_routing.py:33`） | 正常（静） | 正常（静） | 不可用（静） | 正常（测同上 + business wheel 入口探测） |
| 收藏管理 | 正常（测 `test_http_media.py:517`、`test_library_query.py:51-146`） | 正常（静） | 正常（静） | 不可用（静） | 正常（测 `test_personal_standalone.py:511-590`） |
| 收藏同步 | 正常（需粘贴 token；测 `test_collection_sync_resume.py:92-281`、`test_http_media.py:517/617`） | 正常（静） | 正常（静） | 不可用（静） | 正常（静；account_sync 无 harness 依赖） |
| Agent 媒体工具 | 正常（测 `test_mcp_directory_api.py:386`、`test_browser_agent_media_tools.py:165`） | 部分可用（仅 native bundle；business 读工具不注入，`browser_agent.py:380-389`；测 `test_mcp_directory_api.py:124`） | 部分可用（工具发现失败但 Agent 不崩；测 `test_mcp_directory_api.py:143`、`test_mcp_catalog.py:163`） | 不可用（静） | 不可用（静；`http_api.py:998-1010`） |

**表 B：数据源可用性场景**

| 能力 | 无外部 Provider | 仅 Archive 可用 | 仅 Bangumi API 可用 | 无账户授权 | Archive 未安装 |
|---|---|---|---|---|---|
| 数据源管理 | 部分可用（仅 archive 视图；测 `test_provider_management_http.py:25`、`test_provider_management.py:313`） | 部分可用（archive 安装/导入可用；在线 provider 不在列表） | 部分可用（archive 可下载；Bangumi `test_connection` 返回 `not_configured`，测 `test_provider_management.py:343/382`） | 部分可用（authorize 动作可见；测 `test_provider_api.py:217`、`test_provider_management.py:410`） | 正常（未安装+download；测 `test_provider_management.py:130`、`test_provider_api.py:176`） |
| 作品检索 | 部分可用（仅本地搜索；`catalog.py:514-530`；provider 过滤→`provider_disabled`，测 `test_catalog_routing.py:44`） | 部分可用（**Archive 源未注册**→FTS 不进入链路；仅已导入本地行可搜；`composition.py:206-229` + 静） | 正常（api 在线；archive 源 unavailable 不阻塞，`catalog.py:552-610`） | 正常（检索不查 binding；测 `test_bangumi_readonly.py:394`） | 部分可用（api 可用，archive 源 unavailable；静） |
| 收藏管理 | 正常（本地入库；候选人 collect 需物化→无 lookup 时 `media_materialization_unavailable`，`media_merge.py:223-238`） | 正常（测 `test_library_query.py:51-146`） | 正常 | 正常 | 正常 |
| 收藏同步 | 不可用（connector 需 provider enabled，`account_sync.py:278-290`；静） | 不可用（静） | 正常（需粘贴 token；静 + 服务测试） | 不可用（无 active binding；`account_sync.py:491-836`） | 正常（静） |
| Agent 媒体工具 | 部分可用（本地 search；**native bangumi 工具仍可用=开关泄漏**，`browser_agent.py:344-377`） | 部分可用（同上 + 无归档 FTS 结果） | 正常（native + MCP 读工具） | 正常（公共 API 读无需账户；测 `test_bangumi_readonly.py:394`） | 正常 |

**关于 Media MCP 进程的额外事实（静态确认）**：`_serve` 只 `build_services` + `create_mcp_app`，不调用 `load_active()`/`recover()`（`mcp/server.py:261-332`）。因此即便部署中 Archive 已安装且 Web 端可检索，Media MCP 进程的 Archive source 也会因 `ArchiveIndexLookup` 无 active path 而 `ProviderError("unavailable")`（`archive_index.py` `_require_reader`），被 `catalog.search` 记录为 provider status 而不返回条目。**这属于"部分可用/语义不一致"，不是"未实现"。**

---

## 11. A10：持久化、权限及一致性

### 11.1 实际存储映射

| 数据 | 存储 | 关键列/约束 | 证据 |
|---|---|---|---|
| Provider 配置 | **无表**；仅 env `OTAKUNEKO_BANGUMI_ENABLED` → `ProviderConfig` | 无持久化、无历史 | `config.py:37,87`；`composition.py:265-275` |
| Provider 启用状态 | 进程内快照（`enabled_provider_ids`） | 变化需重启 | `provider_registry.py:32-78` |
| 数据集版本/路径/激活 | `catalog_datasets` | `status` 7 态；`UNIQUE(source_id,version)`；部分唯一 `one_active` | 迁移 sqlite/0013:277-295 |
| 数据集安装路径 | `catalog_datasets.index_path` + 数据根目录 | 默认 `sqlite_path.parent/"catalog-archive"` | `composition.py:196-203` |
| 后台任务 | `business_jobs` | 状态机 5 态；部分唯一 `one_active(job_kind,provider)`；`payload/result/progress` JSON | 迁移 0013:249-273 |
| 外部账户凭据 | **不存储**；`account_bindings.credential_ref` 写 NULL | 死列 | `account_sync_repository.py:211-236`；迁移 0003 |
| 账户绑定 | `account_bindings` | 唯一 active account 索引 | 迁移 0003 |
| 公共媒体记录 | `media_items/media_titles/media_external_refs/media_source_values/media_ratings/media_images` | 无 provider 字段 | 迁移 0001/0002 |
| 外部作品标识 | `media_external_refs(provider, entity_type, external_id)` | 唯一映射 | 迁移 0002 |
| 个人收藏 | `library_items`（status/rating/notes/source/revision） | 无 provider/凭据 | 迁移 0001:127-141 |
| 同步状态 | `external_collection_items/sync_baselines/sync_conflicts/sync_operations/remote_snapshot_*` | 与 library 分表 | 迁移 0003/0004 |
| 第三方 MCP 注册/凭据 | `mcp_*` + `CredentialCipher` | 与数据源无关 | 迁移 0013/0014；`mcp/credentials.py` |

### 11.2 八项检查

1. **数据源状态与 MCP 状态共用存储？** 否。数据源状态来自 env + `catalog_datasets`/`business_jobs`；MCP 状态在 `mcp_servers/mcp_credentials/mcp_catalog_state` 等表。唯一交集是 `business_jobs`（也用于非数据源任务）与 `provider_directory` 的只读投影。
2. **配置数据冗余？** 是（轻度）：Archive 的 source 信息同时存在于 `ArchiveDatasetService._sources`（自建）与 `ProviderRegistry` 的 `SourceDescriptor`（`composition.py:206-229`），两者判断不同步（见 §3、§5）。没有其他重复。
3. **多个模块分别维护同一状态？** `ProviderManager` 每次请求从 registry+datasets+jobs 派生视图（不缓存），状态源唯一；但 `ProviderManager._archive_update` 是内存第二来源（更新检查结果），重启丢失。
4. **凭据明文暴露给前端？** 否。Bangumi token 不落库，前端只持有用户粘贴的输入值；`ProviderConfiguration` 不返回凭据。`CredentialCipher` 加密存储只用于第三方 MCP。
5. **用户之间数据源配置/凭据隔离不足？** 数据源是全局的（无 per-user 配置），因此不存在跨用户泄漏"别人配置"的问题；数据集/任务是全局的（`tenant_id/owner_id` 可空但 install 写入当前 context），`jobs/{id}` 未按 owner 过滤（本地 owner-only 部署下风险低，但与"每用户数据隔离"目标不符）。
6. **数据集更新导致正在执行的查询失败？** 更新是构建新版本后 `repo.activate` + `lookup.set_active` 指针切换（`archive_datasets.py:429-458`）；`ArchiveIndexLookup.set_active` 在锁内替换 reader 并关闭旧 reader，正在执行的查询持有旧 reader 句柄，理论上存在关闭竞态——**未运行验证**，标"证据不足"。旧的 superseded 目录只在激活后清理。
7. **数据源禁用/删除导致个人数据级联删除？** 无禁用 API；无卸载；`library_items`/`media_items` 与归档文件解耦，故当前无级联删除路径。若未来实现卸载，必须只删数据集行/索引文件，不得触碰 `media_*`/`library_*`。
8. **Provider 配置更新无法传播至实际使用者？** 是：配置来自 env，`build_registry` 在构造时冻结；`CatalogService`/`AccountSyncService`/`ProviderManager` 共享同一快照，只能重启生效。**这是当前"配置"能力缺失的直接后果。**

**补充发现（不改变八项结论，但影响"独立数据源"的完整性）**：

- **数据集是全局的**：`catalog_datasets` 无 `tenant_id/owner_id`（迁移 sqlite/0013:277-295），而 `account_bindings`/`library_items` 是 tenant+owner 隔离。安装结果被所有用户共享，与"个人库按 owner 隔离"的模型不一致；`business_jobs` 有 tenant/owner 列但 `jobs/{id}` 不按其过滤（见 §9.2）。
- **双迁移集不同步**：sqlite 到 0014、postgresql 到 0013，sqlite 独有 `0007_catalog_recent_search.sql`；迁移器要求版本连续且 checksum 固定（`repository_sets.py`），后续任何 schema 改动必须双写，否则其中一端启动失败。
- **`archive_url` 有三个事实源**：env `catalog_archive_url` → `ArchiveSource.archive_url` → job payload；无单一事实源，管理页不展示当前生效值，`check_update` 读的是 `ArchiveSource`，`install` 优先用请求体。
- **下载任务句柄只在内存**：`_tasks`/`_cancel_requested`/`_lease_owners` 重启即失，running 作业只能等租约过期；`max_attempts=3` 用于租约/claim，不存在自动重试。
- **`user_settings.provider_preferences` 已实现未接线**：schema、读写校验都有（`settings.py:14-32,58-66`），后端无消费者，前端仅类型出现（`types.ts:472`）。
- **`CatalogDatasetRepository.remove_dataset` 已实现未接线**（`archive_dataset_repository.py:206-216`）：卸载能力只差服务方法 + 路由。

---

## 12. A11：测试覆盖与回归风险

### 12.1 覆盖矩阵（按用例位置静态映射）

| 覆盖项 | 关键用例（文件:行） | 生产接线 |
|---|---|---|
| Provider 注册与发现 | `contracts/test_providers.py:45/54/68/80/103/123/163/179/230`；`integration/test_catalog_routing.py:33/44` | 是（真实 ProviderRegistry/build_registry）；部分未走 create_app |
| Provider 配置持久化 | **无**（实现也不存在） | 未实现/未覆盖 |
| Provider 启停 | 无运行时 API；仅 registry 选择测试 `test_catalog_routing.py:33/44`、`test_provider_management.py:313` | 启停未实现 |
| Archive 安装/版本切换 | `test_archive_datasets.py:158/202/252/302/336/353/370/393/433/466/490/532`；`test_archive.py:63/109`；`unit/test_archive_index.py:115/148/176/210/268/340/366` | 是（真实 service+repos；HTTP dataset 路由仅 fake，`test_archive_datasets.py:655+`） |
| 数据集下载失败/重试/取消 | `test_archive_datasets.py:370/393/433/466/490/532` | 是；**retry/update action 的 HTTP 映射无用例** |
| 检索链路（本地/Archive/API/回退） | `test_catalog_routing.py:33-219`；`test_http_media.py:94/331`；`unit/test_media_search.py`（13 例）；`test_library_query.py:51-146` | 是（`test_http_media` 用 create_app） |
| 收藏同步 | `test_collection_sync_resume.py:92/122/184/232/262/281`；`test_account_connectors.py:26/85/118/148`；`test_http_media.py:517/617`；`test_sync_conflicts.py:15`、`test_sync_recovery.py:15`（仅 retired 路径） | 是（服务级真实；HTTP 快照流程部分注入） |
| 凭据安全 | `test_bangumi_readonly.py:341/347/352/361/376/394/409`；`test_http_media.py:266/309`；`unit/test_mcp_credentials.py`（20 例）；`security/test_mcp_oauth_security.py` | 是 |
| MCP 禁用/未注册 | `test_mcp_directory_api.py:124/143/386`；`test_mcp_catalog.py:163/306`；`test_browser_agent_media_tools.py:285` | 是（create_app 路径） |
| 前端数据源页面 | `DataSourceListPage.test.tsx:91/116/136`；`DataSourceDetailPage.test.tsx:181-428`；`DataSettings.test.tsx`（仅 1 例） | 页面→service 层接线；mock fetch |
| MCP 工具契约 | `tests/harness/contracts/test_mcp_provider.py:171-407`；`contracts/test_batch12_mcp.py:19/30/93/105/112`；`contracts/test_native_tool_bundles.py:54/73/84/91`；`integration/test_batch12_mcp_read.py:275/395/412/484/508/536/570` | 是（harness 通用层）；**business 10 工具 ∩ Media MCP 实际 schema 无端到端一致性用例** |

### 12.2 有实现无测试 / 有测试无接线

- **有实现无测试**：`_mcp_refresh_loop`（`http_api.py:951-966`）；`_authorize_provider` 生产实现（测试注入 fake，`test_provider_api.py:217`）；`ProviderConfig.disabled_source_ids`（无构造者）；在线 provider 的 HTTP `test_connection` 动作路由；archive `retry`/`update` action 的 HTTP 映射；`dataset_api.create_dataset_routes` 的 HTTP 层（仅 fake 测试）；Agent 原生 bangumi bundle 与数据源开关的交互；`BangumiProviderPage.tsx`（无测试）。
- **有测试无生产接线**：`tests/backend/support/fake_account_sync.py`/`fake_provider.py`；`test_mcp_dynamic_*_flow`（依赖未跟踪 fixture `backend/scripts/mcp_dynamic_fixture.py`）；前端 e2e 4 个 spec 全为 fake/mock，无数据源/账户绑定真实 e2e。

### 12.3 关键回归风险

1. **默认 `pytest` 不跑业务测试**：`backend/pyproject.toml [tool.pytest.ini_options] testpaths=["tests/harness"]`；backend 套件需 `scripts/check_backend.py`。任何"pytest 全绿"都不能证明业务链路。
2. **统一工具注册重构面大、契约验证薄**：`harness_adapters/business/definitions.py`、`client/executor`、`discovery/manifest/remote_*`、`otakuneko_backend/mcp/{catalog,tools}.py` 变动集中，但"business 工具名 ↔ Media MCP 工具名 ↔ capability"只在 fake/局部 fixture 验证。
3. **Provider 注册快照语义**：enabled 冻结、无运行期变更测试（因为未实现）；一旦实现持久化/启停，必须补"变更传播到 Catalog/AccountSync/ProviderManager"的测试。
4. **双进程 registry**：无测试覆盖"Web 与 MCP 进程 env 不一致"的部署错配（如 Web 启用 Bangumi、MCP 未启用），也没有 Archive 索引在 MCP 进程的加载测试。
5. **迁移升级路径**：测试均从空库 `migrate()` 起，旧库（0003 时代）升级到 0013/0014 无用例；`credential_ref` 死列与新表并存有清理风险。
6. **前端**：数据源两页有测试（mock fetch），但 `DataSettings` 绑定/快照/合并仅 1 个断言用例；旧 Bangumi 页零测试。
7. **"开箱安装"无用例**：现有 Archive 测试都显式传 `archive_url` 或走 `install_from_path`，没有"URL 为空 → 前端按钮 → 400"的行为用例；也没有"未配置 env 时管理页应提示配置"的前端用例。这是断点①未被测试发现的原因。
8. **OAuth→同步闭环无用例**：测试覆盖 `register_binding` 与 `create_remote_snapshot(credential=...)` 各自行为，但没有"OAuth 回调后不带 credential 调 snapshot 应成功/应提示"的集成用例，因此断点②长期存在。
9. **双迁移集无交叉校验**：测试从空库单端起迁移，没有"sqlite 与 postgresql 版本号/表集合一致"的门禁；新增迁移时容易只改一端。

---

## 13. 四态总表

| 能力 | 状态 | 证据/说明 |
|---|---|---|
| Provider 静态注册（bangumi/tmdb/openlibrary） | ① | `provider_registry.py:184-235` |
| 数据源列表/详情 API 与前端页面 | ① | `provider_api.py:123-198`；DataSourceListPage/DetailPage |
| Archive 内置视图（无数据集也显示） | ① | `provider_management.py:236-304` |
| 数据集安装/进度/取消/重试/更新检查/激活 | ① | `dataset_api.py`；`archive_datasets.py:244-458` |
| Archive 离线检索（Web 进程） | ① | `http_api.py:2511` load_active |
| 本地 Catalog 检索/详情/物化 | ① | `catalog.py:486-1049` |
| 在线 Bangumi 检索 | ① | `lookup.py:57-108` |
| Bangumi OAuth + 账户绑定 + 远端快照 | ① | `http_api.py:1156-1191`；`account_sync.py` |
| 合并提交/收藏管理 | ① | `media_merge.py`；`library.py` |
| Media MCP 10 只读工具 + 2 resources | ① | `mcp/tools.py:22-237`；`mcp/server.py:182-224` |
| Provider 配置读取 API（`/configuration`） | ①（空壳） | `provider_api.py:137-146`；`provider_management.py:89-126`（fields=[]） |
| 在线 provider `test_connection` | ①（仅 auth none） | `provider_management.py:209-231` |
| `authorize` 动作（Bangumi） | ① | `http_api.py:1199-1210` |
| Agent business 媒体读工具（MCP 客户端） | ① | `browser_agent.py:380-389` |
| Archive 在 Media MCP 进程的检索 | ② 部分可用（索引未加载） | `mcp/server.py:261-332` 无 `load_active()` |
| `providers_resource_payload`（旧 MCP 目录投影） | ② 未接线 | `provider_directory.py:57` 无调用者 |
| `ProviderConfig.disabled_source_ids` | ② 未接线 | 无构造者 |
| 旧路径 `/console/integrations/mcp/media/providers/bangumi` | ② 孤儿页 | `BangumiProviderPage.tsx` 无链接 |
| Provider 配置写入/校验、enable/disable | ④ | 无路由、无表、无服务方法 |
| 数据集卸载/删除 | ④ | 无 `uninstall`；无 HTTP 路由 |
| Provider 状态机（downloading/updating 等独立态） | ④ | 由 job/resource 拼装近似表达 |
| 设置中心"数据源"分类 | ④ | `SettingsCenter.tsx` 三分类无此入口 |
| 双向收藏同步/远端写 | ④ | connector 只有 `verify_credential` + `read_collection_page` |
| Agent 原生 Bangumi 工具受数据源开关控制 | ④ | `browser_agent.py:344-377` 无条件挂载 |
| 数据源页"下载/更新/重试"在无 env URL 时可用 | ② 部分（依赖 `catalog_archive_url`） | 前端不传 URL（`DataSourceDetailPage.tsx:266-276`），服务端无默认 URL 时抛 `invalid_request`（`archive_datasets.py:263-266`） |
| Bangumi OAuth 授权→服务端持有可用凭据 | ② 半闭环（token 不落库） | `account_sync_repository.py:225`；`account_sync.py:499-500` |
| 收藏写入/远端推送 | ④（退役） | `account_sync.py:887-906` 全部 `retired_operation` |
| 在线搜索分页 | ④ | `lookup.py:57-93` `next_cursor=None` |
| `user_settings.provider_preferences` 消费 | ② 未接线 | `settings.py` 有 schema/校验，无消费者 |
| 数据集卸载服务方法/路由 | ④ | `remove_dataset` 无调用者 |
| `GET /catalog/jobs/{id}` owner 过滤 | ② 缺过滤 | `business_jobs.py:89-91`；`dataset_api.py:150-158` |

---

## 14. 改造规模评估与建议

> 用户消息在 A11 处截断，未给出 A12+ 的具体条目；以下按目标架构原则与前三节事实给出"最小必要改造"建议，不引入新服务/新进程/新抽象层。

### 14.1 明确不建议做的事

1. **不要把数据源管理搬进新服务/新进程**。现有 `ProviderManager`/`ArchiveDatasetService` 已内聚，HTTP 已独立；再拆只会增加部署复杂度。
2. **不要为 Media MCP 做迁移重构**。它已是薄只读层，且业务 API 不依赖它。需要改的只是它读取数据源目录的方式（见 14.2-P2）。
3. **不要引入通用状态机框架**。状态字段已经够用；缺的是"真实字段"而不是"更多状态"。
4. **不要为"未来多 provider 实例/多用户数据源"预建抽象**。当前 `ProviderConfig` 单例足够；等出现 per-user 实例需求再加。

### 14.2 最小必要改造（按优先级）

**P0-1：解耦"Archive 是否可用"与 Bangumi provider enabled**
- 改 `composition._archive_source_registrations`：Archive source 的注册条件改为独立配置（如 `config.catalog_archive_enabled`，默认 true），不再要求 `provider_id=="bangumi"` 且 enabled；
- 或引入独立 provider_id `bangumi.archive`（注册一个 `ProviderDescriptor` + lookup），与在线 API provider 分开启停；
- 同步修 `ArchiveDatasetService._sources` 的 `enabled` 来源（应从配置/registry 读取，而不是常量 `True`）。

**P0-2：让 Media MCP 进程看到 Archive 索引**
- 最小改法：`mcp/server.py:_serve` 在 `build_services` 后执行 `services.archive_datasets.load_active()`（不要 `recover()`，避免与 Web 进程争抢任务）；
- 更彻底：Media MCP 的 `services` 由 Host 注入（已有 `_serve(services=...)` 参数），由 Host 传入已加载索引的服务；但跨进程不共享对象，仍需各自 `load_active`。
- 验收：Agent `media_search` 与前端 `/catalog/search` 对同一 query 返回相同的 Archive 条目集合。

**P0-3：让"下载/更新"在真实配置下可用（断点①）**
- 短期二选一：① 给 `config.catalog_archive_url` 提供可用的默认/示例并在 `GET /providers/{id}/configuration` 真实返回 `archive_url`（`fields` 不应恒空）；② 前端在 `archive_url` 缺失时展示输入框并随 action body 发送；
- `install` 的错误码应区分 `archive_url_missing` 与 `invalid_request`，让前端能提示"需要先配置数据集地址"；
- 验收：全新部署（未设任何 archive env）打开 `/console/integrations/sources`，能完成"填 URL → 下载 → 导入 → 检索"闭环，或明确提示配置项，而不是 400。

**P0-4：闭合 Bangumi 授权→收藏同步（断点②）**
- 最小方案：复用第三方 MCP 已有的 `CredentialCipher`/`CredentialStore` 思路，为 `account_bindings.credential_ref` 写入加密引用（`create_active_binding` 不再写 NULL）；`create_remote_snapshot` 在未显式传 credential 时从安全存储解析；
- 若不希望存储 token：`authorize` 的成功回调必须在前端明确要求"粘贴 token 并保存到本机"或直接声明"授权仅用于身份核验，快照需手动提供 token"，不能假装闭环；
- 验收：OAuth 回调后 `create_remote_snapshot` 无需用户再次输入 token；或前端明确显示"需粘贴 token"且文档化。

**P1-1：Provider 配置/启停持久化**
- 新增表（如 `provider_settings(provider_id PK, enabled, base_url, auth_kind, updated_at, revision)`），不存明文凭据（凭据仍走一次性/外部安全存储）；
- `build_services` 从 DB 读取覆盖 `ProviderConfig` 默认值；`ProviderManager` 增加 `configure` 动作或 `PATCH /providers/{id}`；
- 变更需传播：Registry 需可重建（`replace(registry)`）或改为"每次请求用当前配置快照"（更简单：`ProviderRegistry` 从可变配置源读取，不冻结 enabled）。**这是唯一需要小心设计的点**：当前 `_enabled_sources` 是构造时冻结，改成动态需评估并发（读多写少，可用不可变快照 + 原子替换）。

**P1-2：数据集卸载 + 任务 owner 校验**
- `ArchiveDatasetService.uninstall(dataset_id, force=False)`：仅允许非 active 或先解除 active；删除 `catalog_datasets` 行 + 索引目录；**禁止**触碰 `media_*`/`library_*`；
- `DELETE /api/v2/catalog/datasets/{id}` 或在 provider action 加 `uninstall`；
- `dataset_api._job/_cancel` 与 `business_jobs.get` 增加 owner/tenant 过滤（或显式文档化"job_id 不可猜测 + 本地 owner-only"）。

**P1-3：能力词汇表统一**
- 把 `dataset_manage/local_search` 纳入 `ProviderCapability`（或新增 `DatasetCapability` 枚举并在 `ProviderView.capabilities` 中带命名空间），避免前端按字符串猜；
- `ProviderView.enabled` 改为真实启停状态（或删除该字段，用 `registered/configured/available`）。

**P2-1：入口迁移与前端补齐**
- 设置中心新增"数据源"分类，把 `/console/integrations/sources` 移入（或双入口）；删除/重定向孤儿 `BangumiProviderPage.tsx`；`provider_directory.PROVIDER_HOME_PATHS` 改指新路径或删除；
- 前端展示 `updated_at/revision`（配置变更后提示重启，或实现 P1-1 后实时生效）。

**P2-2：Agent 原生 Bangumi 工具的策略对齐**
- 要么让 `bangumi.api`/`bangumi.reviews` 受 `config.bangumi_enabled`/数据源策略约束（在 `browser_agent_tool_grants` 中按 enabled 过滤）；
- 要么在文档/UI 明确"Agent 的公共 Bangumi 只读工具始终可用，与数据源开关无关"，并接受该语义。

### 14.3 目标架构映射

| 目标模块 | 现有实现 | 是否需新建 | 备注 |
|---|---|---|---|
| Data Source Management | `ProviderManager` + `ProviderRegistry` + `ArchiveDatasetService` | 否 | 缺配置持久化/启停/卸载 |
| Media Catalog Service | `CatalogService` | 否 | 检索/选择/去重/持久化已具备 |
| Personal Library Service | `LibraryService`/`LibraryQueryService` | 否 | 收藏 CRUD/查询/历史已具备 |
| Provider Registry | `ProviderRegistry` | 否（可改动态快照） | 静态注册是当前限制 |
| Bangumi API Provider | `providers/bangumi/{registration,lookup}.py` | 否 | 公共查询无需账户 |
| Bangumi Archive Provider | `archive_index.py` + `ArchiveDatasetService` + source 注册 | 否 | 注册条件需解耦 |
| Dataset Lifecycle | `ArchiveDatasetService` + `business_jobs` | 否 | 缺 uninstall；更新检查内存态 |
| Credential Storage | OAuth 一次性传递（不存储）；第三方 MCP 有 `CredentialCipher` | 视需求 | 若要做"保存 Bangumi 授权"，需新建安全存储；当前设计是"不存储" |
| Local Persistence | migrations + repositories | 否 | 无 provider 配置表 |
| Frontend Data Source Mgmt UI | `DataSourceListPage/DetailPage` + `providers.ts` | 否（补表单） | 入口/设置分类需迁移 |

### 14.4 建议路线（3 个可独立验收的迭代）

1. **迭代 1（P0，2-4 天）**：Archive 注册解耦 + MCP 进程 `load_active` + 状态字段修正（`enabled` 真实化）+ 安装 URL 提示/默认值 + OAuth 凭据闭环。验收：A9 矩阵"仅 Archive""禁用 Bangumi""Agent 媒体工具"三列一致；全新部署能完成 archive 安装闭环；OAuth 后快照无需手动 token（或明确提示）；新增测试覆盖"Web/MCP 同 query 同结果"。
2. **迭代 2（P1，3-5 天）**：provider_settings 表 + 配置/启停 API + 动态 Registry 快照 + 数据集 uninstall + job owner 校验。验收：`PATCH /providers/{id}` 后不重启生效；uninstall 不影响 `library_items`/`media_*`。
3. **迭代 3（P2，2-3 天）**：设置中心数据源分类 + 孤儿页清理 + `provider_directory` 死代码清理 + Agent 原生工具策略对齐/文档化。

### 14.5 回归门禁建议

- 在 `scripts/check_backend.py` 中显式运行 `backend/tests/backend/{unit,integration,contracts,security}`（当前默认 pytest 只跑 `tests/harness`）；
- 新增契约测试：`ProviderView` JSON 字段快照、`/catalog/providers` 在"无 MCP/无 harness"下的可服务性、Archive install→activate→search 端到端、uninstall 不删个人数据；
- 前端：`DataSourceDetailPage` 配置表单渲染（有字段/无字段两态）、MCP 禁用时数据源页仍可用。

---

## 15. 证据不足与限制

1. "MCP 初始化失败阻断 create_app"为**静态推断**（`http_api.py:990` 无 try/except），未运行验证异常类型与启动失败表现。
2. "禁用 Media MCP 后收藏快照仍成功"为静态推断，无该组合用例。
3. "撤销 Bangumi 授权后公共检索仍可用"为静态推断，无正向用例。
4. `ArchiveIndexLookup.set_active` 与并发查询的竞态（关闭旧 reader）未运行验证。
5. 在线 provider 的 HTTP `test_connection`/`retry`/`update` 动作的请求体与错误映射无 HTTP 层用例（仅 manager 级测试）。
6. 旧库（0003 时代）到 0013/0014 的迁移升级路径无测试。
7. 前端未在浏览器验证；`BangumiProviderPage.tsx` 无测试。
8. A9 矩阵中"部分可用"的运行时表现（如 MCP 未注册时 Agent 首次调用的错误码）只有 fixture 级证据。
9. 工作区存在 Permission denied 目录（`backend/otakuneko-agent-e2e-*`、`tmp*`、`.probe*`）未扫描，可能遗漏隐藏测试文件。
10. 审计为静态阅读，未启动任何服务、未执行任何写入；生产部署的 env 组合可能与工作区默认值不同。
11. **无法确认生产是否配置了 `OTAKUNEKO_CATALOG_ARCHIVE_URL` 与 `OTAKUNEKO_BANGUMI_ENABLED`**：这决定断点①（安装 400）与"仅 Archive/仅在线"两种部署形态是否真实存在；本报告只能给出"未配置默认值时的代码行为"。
12. **无法确认 Media MCP 生产启动时是否由 Host 注入 `services`**：`mcp/server._serve(services=...)` 支持注入，但仓库内启动脚本为裸 `python -m otakuneko_backend.mcp.server`；若宿主注入"已 load_active 的 services"，断点③在生产可能被掩盖。需结合部署编排确认（不在本仓库）。
13. 前端 `DataSourceDetailPage` 的 action body 只按静态代码确认（download/update/retry 发空 body），未在浏览器观察实际请求载荷。

---

## 附录 A：关键证据索引

| 主题 | 文件 | 关键行/类 |
|---|---|---|
| 组合根 | `backend/src/otakuneko_backend/composition.py` | `BackendServices`、`build_services:232`、`_archive_source_registrations:206-229` |
| Provider 注册 | `backend/src/otakuneko_infrastructure/provider_registry.py` | `ProviderConfig:19-29`、`ProviderRegistry:32-78`、`build_registry:184-235` |
| Provider 契约 | `backend/src/otakuneko_services/provider_contracts.py` | `ProviderCapability`、`SourceDescriptor`、`ProviderDescriptor`、`normalize_provider_entity` |
| 数据源管理 | `backend/src/otakuneko_services/provider_management.py` | `ProviderManager:51`、`list_providers:74`、`configuration:89`、`perform_action:127`、`_archive_view:236`、`_online_view:325` |
| 数据集生命周期 | `backend/src/otakuneko_services/archive_datasets.py` | `install:244`、`cancel:331`、`recover:343`、`load_active:366`、`activate_ready:429`、`check_update:459` |
| Archive 索引 | `backend/src/otakuneko_infrastructure/archive_index.py` | `ArchiveIndexLookup.set_active/_require_reader`、`ArchiveIndexBuilder/Reader` |
| Provider HTTP | `backend/src/otakuneko_backend/provider_api.py` | `create_provider_routes:109-198` |
| Dataset HTTP | `backend/src/otakuneko_backend/dataset_api.py` | `create_dataset_routes:102-190` |
| HTTP 装配 | `backend/src/otakuneko_backend/http_api.py` | `_context:792`、`_dataset_context:804`、`create_app:969`、路由 `2464-2478`、lifespan `2502-2543` |
| Catalog | `backend/src/otakuneko_services/catalog.py` | `SEARCH_POLICIES:44`、`_searchable_sources:460-484`、`search:486-747`、`get_media:749-767`、`materialize_external_ref:960` |
| Media MCP | `backend/src/otakuneko_backend/mcp/{server,tools,catalog,descriptor}.py` | server `182-332`、tools `22-237`、catalog `20/102/446+` |
| Agent | `backend/src/otakuneko_backend/browser_agent.py` | `193-246`、`313-397` |
| Bangumi provider | `backend/src/otakuneko_infrastructure/providers/bangumi/{registration,lookup,account_connector}.py` | registration `43-71`、lookup `37-108`、connector `80-300` |
| 账户同步 | `backend/src/otakuneko_services/account_sync.py` | `_connector:278`、`register_binding:355`、`revoke_binding:452`、`create_remote_snapshot:491` |
| 前端数据源 | `frontend/src/features/Integrations/{DataSourceListPage,DataSourceDetailPage}.tsx`、`frontend/src/services/v2/{providers,datasets}.ts` | 真实 `/catalog/providers` |
| 前端入口 | `frontend/src/features/Integrations/IntegrationsListPage.tsx` | `646-659` |
| 迁移 | `backend/migrations/{sqlite,postgresql}/` | 0001/0002/0003/0004/0012/0013/0014 |
| 设计契约 | `docs/plans/2026-11-23-data-source-management-contract.md` | 仅意图（非事实） |

## 附录 B：审计声明

- 本报告为**只读审计产物**，未修改任何业务代码、测试、数据库结构、配置或用户数据；唯一新增文件为本报告。
- 未运行 pytest/npm/服务/迁移；所有"测试覆盖"结论来自用例位置与断言的静态阅读，不代表执行结果。
- 报告中"①/②/③/④"严格按生产接线判定；测试、fixture、Mock、设计文档均不作为能力证据。
- 与旧报告（`docs/reports/catalog-provider-library-architecture-audit.md` 等）不一致之处，以本报告引用的当前工作区代码为准。
