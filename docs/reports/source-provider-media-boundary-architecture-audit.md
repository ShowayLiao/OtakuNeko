# OtakuNeko Source Provider 统一接入与媒体业务边界架构审计

- 审计日期：2026-11-25
- 工作树：.
- HEAD：6493055930f458d5946a716bac5d628a8286df1b
- 分支：refactor/unified-tool-registration
- 产物：本报告
- 范围：只读静态审计；未修改生产代码、Schema 或既有测试，未执行测试、迁移、外部写请求或账号授权。

## 1. Executive Summary

当前系统已经有一套可复用的 Source/Provider 基础设施：代码注册 Provider 和 Source、按能力筛选实现、区分公共/账户/离线 Source、用 SourceSettings 启停和保存非敏感配置，并用账户绑定及加密凭据支持 Bangumi 个人收藏拉取。Media 本地实体、收藏、进度、历史和冲突操作也已有独立所有权与持久化模型。它们构成目标架构的主体基础，**没有理由重建 Provider Registry、个人账户同步或媒体身份模型**。

主要差距集中在接入边界，而不是缺少基础设施：

1. CatalogService.search 仍把本地目录、启用的 Archive 与所有在线 Provider 合并查询；Media MCP 的 media_search 因而同时承担本地检索和平台检索。Collections 页面也通过此单一入口进行跨源搜索。
2. 两个面向 Agent 的 Bangumi 工具（bangumi.api、bangumi.reviews）在 Backend Host 中直接创建 HTTP Client、访问固定公网地址。它们有 endpoint allowlist、大小/超时限制和 public Source gate，属于受控只读访问；但不经过 BangumiLookup / BangumiAccountConnector 的受管 Provider Client。评论工具是 HTML 抓取能力，适合保留为平台专属能力，不应塞进通用 Provider 搜索契约。
3. SourceSettingsService 接受并校验配置、持久化并发布 Registry，但 composition 的快照构建只把 enabled 状态映射进 Registry。bangumi.public 的 base_url 被接受并返回给前端，却未映射到构造 BangumiLookup 的 ProviderConfig；language 契约本身注明适配器可忽略。配置 UI 对 base_url 的可操作性因此与运行时行为不一致。
4. 不同 Source 的并发更新各自按 source_id 做 CAS，但构建/发布 Registry 没有覆盖整个读、写、发布阶段的全局串行化。两个不同 Source 的并发更新都可能持久化成功，最终运行时 Registry 只包含最后发布的候选快照，短期与持久化配置不一致。
5. Bangumi public/account 的拆分已有契约和测试；明确测试了禁用 public 后 account 仍可用。当前 AccountSyncService 只按 Provider 获取 connector，不检查 bangumi.account 的启用状态。对于“禁用 account 是否必须停止账户读取”，契约没有给出与 public 对称的验收定义。若开关承诺停止该 Source 的所有外部访问，当前执行路径不满足该承诺；应在扩大 UI 或接入更多账户源前明确语义并补测试。

未发现要求修改 Agent Core 或新增数据库 Schema 的依据。最小迁移路径是修正 SourceSettings 生效与并发语义、明确账户源开关的执行语义，然后把平台查询从 Media MCP / Catalog 联合查询分离到平台 Service/MCP，并保留本地 Catalog、显式媒体物化、账号快照和用户确认写本地的流程。

## 2. 审计范围、规范与证据边界

### 2.1 规范基线

本轮按仓库要求读取并对照以下规范：

- ARCHITECTURE.md：模块所有权、依赖方向、信任边界与安全不变量。
- CONTRACTS.md：Harness Execution、Context、Memory 与 Tool 契约。
- docs/adr/ADR-0001.md：Harness Core 通用化、业务能力由外部 Host/Adapter 装配。
- docs/migration/MIGRATION.md：批次迁移入口及旧工作树只读边界。
- docs/superpowers/plans/2026-10-28-harness-rebuild-batch01-16.md：当前 Batch01–16 计划基线。
- docs/migration/backend-work-package-rules.md：后端业务边界、ADR、数据和门禁补充。
- docs/adr/ADR-0024-media-source-separation-and-personal-history.md：已实现的 Provider/Source 分离、媒体来源值、搜索策略、物化入口、个人事件和 Archive Dataset。
- docs/plans/data-source-independence-implementation-contract.md 与 docs/plans/2026-11-25-bangumi-public-account-source-split-contract.md：数据源设置及 Bangumi 公共/账户 Source 契约。

目标架构采用用户提供的本任务约束。用户目标要求平台专属检索从 Media 业务查询中分离；ADR-0024 保留当前 Catalog 的 Source 搜索路由作为既有实现。两者可通过分阶段迁移兼容，不需要推翻 ADR-0024 已完成的身份、来源值和物化决策。account Source 被关闭时的预期行为需在实施前补充契约。

### 2.2 仓库状态与审计边界

审计起始时工作树已有大量未提交内容。普通 git status --short 记录到 487 个状态条目；展开全部未跟踪文件的 porcelain 记录为 667 条，未发现 staged 条目。由于其中包含用户的现存文件和数据导出目录，本轮只读取与审计相关的代码、规范、迁移和测试文件，没有读取 .env.local、数据库、导出数据内容或旧 worktree 源码，也没有清理任何文件。本报告是唯一新增文件。

以下标签区分证据性质：

- **静态代码事实**：本轮读取当前工作树中的实现、测试和迁移定义。
- **用户提供的运行时快照**：用户给出的 ToolCatalogSnapshot 与运行观察，本轮未运行脚本、未读 .env.local 或数据库独立复现。
- **历史报告记载**：历史实施报告记录的结果；不代表本轮重跑或当前工作树验证。
- **推断 / 建议**：基于已列代码路径作出的风险或迁移判断。

本轮未运行 uv sync、pytest、Ruff、mypy、前端测试或浏览器 QA；未将已有测试文件的存在表述为本轮 PASS。

### 2.3 用户提供的工具目录快照

用户给出的离线 ToolCatalogSnapshot 为 sha256:a83d5acd…6436ee4，entries=18：8 个 native 工具和 10 个内部 Media MCP 工具；第三方动态 MCP 为 0。用户同时说明该快照使用了当前配置的内部 Media MCP 地址，近期 Run 的动态工具快照为 tools=[]。这些是**用户提供的运行时证据**，并非本轮读取数据库或重跑构建脚本的结果。

代码侧可以独立确认 Host 有条件地装配 10 个静态业务工具，动态第三方 MCP 则由另一个运行时 Registry/权限机制管理。模型函数名 tool_0…tool_17 是同一次模型调用的序号投影；用户提供的快照未包含序号与每个 capability 的配对，本报告不把旧的 tool_N 顺序当成当前事实。

## 3. 当前代码结构和系统架构

### 3.1 模块职责

| 模块 | 当前职责 | 当前关系 |
|---|---|---|
| harness_core | Run、工具权限/审批、事件、Journal、调度与执行；包含通用 ask_user/INTERACTION 定义 | 不拥有媒体 Provider 或业务工具 |
| harness_host / harness_adapters | 工具组合、模型适配、运行时端口实现、业务 MCP 工具的通用 Harness 定义 | 外向依赖 Core 的通用契约 |
| otakuneko_backend | HTTP API、Business MCP / OAuth、composition root、Native Bangumi 工具装配 | 组合 services、infrastructure 与 Host |
| otakuneko_services | Catalog、Library、Progress、Calendar、Provider/Source 契约、Source Settings、AccountSync、Merge 等应用业务 | 依赖业务 Port，不依赖 ORM、HTTP 或 MCP SDK |
| otakuneko_infrastructure | Repository、ProviderRegistry、Bangumi/TMDB/OpenLibrary 实现、Archive index、加密凭据存储 | 实现 services 定义的端口 |
| otakuneko_backend.mcp | Media MCP Handler、trusted internal Business API client、动态第三方 MCP 注册与执行 | 生产 Media MCP 通过内部 API 访问 Business Services |
| frontend | v2 Business API 客户端、Collections、数据源设置、账户同步和 MCP 管理界面 | 本轮静态检索未发现前端直接请求平台 API |

### 3.2 当前系统图

~~~mermaid
flowchart LR
    FE[Frontend] --> API[Business HTTP API]
    API --> SVC[Media / Catalog / Library / Progress / Sync Services]
    SVC --> DB[(Business repositories)]
    SVC --> REG[ProviderRegistry Holder]
    REG --> BG[BangumiLookup]
    REG --> BA[BangumiAccountConnector]
    REG --> AR[bangumi.archive ArchiveIndexLookup]
    REG --> TM[TMDB / OpenLibrary lookups]
    BG --> HTTP[BangumiReadonlyHttpClient]
    BA --> HTTP
    AR --> IDX[(Installed Archive dataset)]

    HOST[Agent Host / compose_tools] --> CORE[Harness Core]
    HOST --> NAT[Native tools]
    NAT -->|Bangumi API| DIRECT[BangumiApiAdapter / direct HTTP]
    NAT -->|Reviews| SCRAPE[BangumiReviewsAdapter / direct HTML]
    HOST -->|when configured| MMCP[Media MCP]
    MMCP --> REMOTE[Trusted internal Business API]
    REMOTE --> SVC

    HOST --> DYN[Dynamic third-party MCP catalog]
    DYN --> THIRD[User-registered MCP server]
~~~

业务 HTTP API、Provider Registry 和 MCP Registry 是不同的装配面。账号同步直连 AccountSyncService / Provider connector，不依赖 MCP。Media MCP 与第三方动态 MCP 同样不是 Provider 的注册方式。

### 3.3 目标图

~~~mermaid
flowchart LR
    FE[Frontend] --> BAPI[Business API]
    BAPI --> MEDIA[Media Services]
    MEDIA --> LOCAL[Local Catalog / Library / Progress / Schedule]
    MEDIA --> IMPORT[Import Service]
    MEDIA --> SYNC[Sync Service]
    IMPORT --> PROVIDER[Source Provider Infrastructure]
    SYNC --> PROVIDER

    CORE[业务无关 Agent Core] --> RUNTIME[MCP / Tool Runtime]
    RUNTIME --> MMCP[Media MCP: local business]
    RUNTIME --> BMCP[Bangumi MCP: native Bangumi queries]
    RUNTIME --> TMCP[TMDB MCP: native TMDB queries]
    MMCP --> MEDIA
    BMCP --> BGSVC[Bangumi Service]
    TMCP --> TMSVC[TMDB Service]
    BGSVC --> PROVIDER
    TMSVC --> PROVIDER
    PROVIDER --> BG[Bangumi API / Account / Archive]
    PROVIDER --> TMDB[TMDB API]
~~~

此图是逻辑模块边界，不要求拆进程。可沿用现在的业务 composition root、Service Port 和 MCP Host 机制。

## 4. Source Provider 基础设施现状（A1）

### 4.1 注册、身份与运行对象

ProviderDescriptor 描述 provider_id、媒体类型、实体类型、能力、授权、存储策略和请求预算；SourceDescriptor 描述稳定 source_id、provider_id、在线/离线类型、具体能力、媒体/实体适用范围、优先级、TTL、默认启用状态、标签及账户认证能力。SourceRegistration 将 SourceDescriptor 与 lookup/importer 等实现绑定；ProviderRegistration 绑定 ProviderDescriptor、Provider 级 lookup/importer/account_connector 及 Source registrations。见 provider_contracts.py 的 SourceDescriptor、ProviderDescriptor、SourceRegistration、ProviderRegistration 和 ProviderRegistryPort。

Infrastructure 的 ProviderRegistry 不只是 descriptor 清单：它保留 ProviderRegistration 和 SourceRegistration 的对象映射，并通过 lookup_source、importer、account_connector 返回已注册实现。build_registry 当前以代码字典注册 bangumi、tmdb、openlibrary；未知 provider config 会拒绝。它是**当前进程内第一方 Provider 的可信注册入口**，但不是运行时插件发现器。SourceSettings 不允许用户任意创建 Source/Provider 身份；未知持久化 Source settings 被忽略。见 provider_registry.py:36-261、354-418。

Bangumi 注册单元把一个 Provider 划为 bangumi.public（无账户认证、作品搜索/详情）、bangumi.account（账户 connector，描述 collection/progress 等账户能力）和 composition 注入的 bangumi.archive（离线检索）。provider_id 保持 bangumi，Source 反映渠道身份。见 providers/bangumi/registration.py:15-110 与 backend/composition.py:285-304。

### 4.2 设置与生命周期

- SourceSettings 按 source_id 保存 enabled、revision、非敏感 configuration；SQLite/PostgreSQL source_settings 表的主键是 source_id，没有 tenant_id/owner_id，因此是**应用级**设置。schema 明确排除凭据；账户授权是另一个 account binding/credential 路径。见 migrations/sqlite/0015_source_settings.sql:14-22 与 PostgreSQL 对应 migration。
- SourceSettingsService 负责读默认值/持久化行、schema 校验、CAS、重建候选快照及发布。配置 schema 拒绝未知键，secret 类型不返回当前值。见 provider_settings.py:82-194、268-317、323-478。
- 用户连接测试记录按 tenant、owner、source_id 隔离，而 Source 是否启用仍是应用级设置。见 migrations/sqlite/0017_bangumi_source_split.sql:20-29。
- Provider/Source 注册不是 MCP 安装的前置条件。Catalog/Sync 可以直接调用 Registry；Media MCP 只是业务读工具入口；第三方 MCP 由 McpCatalogService 管理。
- 前端 Source 列表从 providerService.list() 获取后端 ProviderManager 生成的列表，不是完整静态 Source 列表；Bangumi 公共/账户/Archive 的详情表单仍有专用组件。见 DataSourceListPage.tsx:103、BangumiPublicSourceDetail.tsx、BangumiAccountSourceDetail.tsx 和 DataSourceDetailPage.tsx。
- Registry 能力筛选按照媒体类型、实体类型、Provider、kind 和 capability 执行；它不依据每个 Agent/请求的用户 scope 构造不同的 Provider 定义。业务访问授权由 Services 检查 scope；MCP 动态工具则使用 owner、Run allowlist 与 dispatch 前 availability gate。

### 4.3 生命周期

~~~mermaid
sequenceDiagram
    participant API as Provider Management API
    participant SS as SourceSettingsService
    participant DB as source_settings
    participant BUILD as composition/build_registry
    participant HOLDER as ProviderRegistryHolder
    participant CALL as Catalog / Sync Service

    API->>SS: update(source_id, enabled/config, expected_revision)
    SS->>BUILD: build candidate snapshot
    BUILD-->>SS: immutable ProviderRegistry
    SS->>DB: upsert with per-source revision CAS
    DB-->>SS: persisted SourceSettings
    SS->>HOLDER: publish(candidate)
    CALL->>HOLDER: delegated registry methods
    HOLDER-->>CALL: current snapshot data
~~~

**推断发现 R2：** Holder 的 lock 仅保护 snapshot 指针读取/替换，不覆盖 SourceSettingsService.update 的整个读、构建、CAS、publish 流程。因此不同 source_id 的更新可以并发构造各自的全量快照；它们的 per-source CAS 不互相冲突。第二个 publish 可能暂时覆盖第一个更新所发布的开关状态。数据库仍保留两项更新，后续重启或再次更新会重建，所以是运行时/持久化不一致，不是已证明的数据丢失。

## 5. 外部数据访问路径矩阵（A2）

| 调用入口 | 中间 Service / Handler | Provider / Client 或数据源 | 凭据与权限 | 受管程度 / 结论 |
|---|---|---|---|---|
| Business API catalog search | HTTP handler → CatalogService.search → Registry enabled_sources / lookup_source | BangumiLookup → BangumiReadonlyHttpClient；也可调用已启用的 Archive/TMDB/OpenLibrary lookup | catalog.read；公共检索不使用用户账户 Token | 经过 Source Registry；当前把本地与在线/离线候选联合在一个 Catalog API |
| 作品详情 GET | CatalogService.get_media | Business DB / repositories | catalog.read 与 owner 可见性检查 | 本地读取，无网络 |
| 详情 GET refresh=true | CatalogService.refresh_media_if_stale | 已注册 lookup_source / lookup | catalog.read；source TTL；网络失败保留本地值 | 经过 Provider；按需只读刷新 |
| 候选加入收藏 / 导入 | MediaCollectionService.collect → CatalogService.materialize_external_ref | registry lookup_detail；按 ProviderEntityRef 查询后物化 | library.write；先查已存在映射，网络调用在本地写事务外 | 经过受管 Provider；候选身份来自外部 ref，标题不能任意由客户端覆盖 |
| Bangumi 账户授权、绑定验证 | OAuth API → BangumiOAuthFlow；AccountSyncService bind/authenticate | BangumiReadonlyHttpClient 的受限 OAuth token exchange、Account connector | 一次性 session-bound OAuth state；账户凭据加密存储；manage/sync scope | OAuth 是必要的 auth bootstrap；不是普通公共搜索 |
| 远程收藏和账户身份读取 | AccountSyncService.create_remote_snapshot → AccountConnectorPort | BangumiAccountConnector → BangumiReadonlyHttpClient | owner-scoped binding、已验证账户身份、每次请求提供 credential | 经过 Provider connector；按页读取并持久化快照；没有远端写入实现 |
| Native bangumi.api 工具 | Browser Agent ToolBundle → BangumiApiAdapter | 独立按调用创建的 httpx.AsyncClient；固定 api.bgm.tv；精确 endpoint schema | catalog.read；执行时 public Source gate；不发送用户账户 Token | 有界公共只读访问，但绕过 BangumiLookup/Provider HTTP client |
| Native bangumi.reviews 工具 | ToolBundle → BangumiReviewsAdapter | 独立 httpx.AsyncClient → bgm.tv 单页评论/长评 HTML | catalog.read；执行时 public Source gate；固定 origin、页面和输出上限 | 平台专属抓取；不应强行合并进跨平台通用 Provider |
| Archive Dataset 下载 / 查询 | ArchiveDatasetService 下载/校验/安装；ArchiveIndexLookup 查询 | 受信 host 下载文件；本地安装的独立索引 | catalog.manage / 管理入口；大小、超时、重定向、校验和门禁 | 数据集生命周期有界；查询阶段不依赖公网 |
| 前端页面 | frontend v2 Service → Business API | 不直接访问平台 Client | 登录态和 Business API scope | 静态源码检索未发现 app 代码直接 fetch api.bgm.tv / tmdb.org / openlibrary.org；发现的 Bangumi 链接是帮助/授权导航 |
| 用户注册的第三方 MCP | McpCatalogService → RemoteMcpToolExecutor | 用户配置的独立 MCP Server | owner 检查、Run capability namespace、可用性 gate；高风险/需审批/NO_RETRY | 与第一方 Source Provider 隔离。用户提供快照记录本次 0 个第三方工具；没有读取数据库验证 |

Provider 公共/account 查找共享 BangumiReadonlyHttpClient 的 URL/method allowlist；BangumiLookup 与 BangumiAccountConnector 是不同类型化适配器。OAuth flow 是认证授权 bootstrap。Native API 和评论工具各有独立 direct HTTP execution。Archive 下载是 dataset 管理而不是 Archive 查询时的公网访问。

Archive Dataset 下载是单独的控制面网络路径：ArchiveDatasetService._client 默认建立 httpx.AsyncClient，也允许注入 client factory；下载仍受 trusted host、禁重定向、timeout、大小、checksum 限制（archive_datasets.py:190-249、381-414、1012-1139）。它不经 ProviderRegistry，但属于目标 Source Provider 职责里的 Dataset Management，不是未受限的媒体查询旁路。保留 Dataset Service 的业务编排；如需统一连接生命周期/指标，可通过下载 Port 注入 transport。

按“实际提供媒体数据的调用适配器”计数：BangumiLookup、BangumiAccountConnector、BangumiApiAdapter、BangumiReviewsAdapter 这四条实现路径；前两者共用受限 Provider transport，后两者各自有独立的工具侧 HTTP 生命周期。OAuth flow 是第 5 种授权流程，但不计作作品/收藏检索 Client。bangumi.archive 是本地查询适配器，下载服务是 Archive 数据集基础设施，不是一个在线 Bangumi API Client。

## 6. 当前 Agent 工具目录（A3）

用户的 18 项快照对应 **8 native + 10 internal Media MCP**。静态位置：browser_agent.py:347-397 装配 8 个 Host/Runtime/native bundle；当内部 Media MCP 配置可用时，再由 business_read_bundles 添加 10 个业务只读定义（business/bundles.py:26 及 business/definitions.py:49-378）。第三方 MCP 动态工具走独立 McpCatalogService。

### 6.1 八个 native 工具

| Stable capability_id | 归属 / Handler | Service 或访问对象 | 权限 / 副作用 | 目标处理 |
|---|---|---|---|---|
| ask_user | Runtime INTERACTION 定义；Host 装配，不是外部业务 API | 暂停 Run 并等待用户输入 | interaction；不修改媒体数据 | 保留 Core 通用交互 |
| bangumi.api | Native BangumiApiAdapter | 公开 Bangumi REST 只读端点；可用 POST 形式的语义搜索，但端点 allowlist 不含业务写入路由 | catalog.read，READ/LOW；不带账户 token | 搬到 Bangumi Service / Bangumi MCP，保留原生 endpoint/query 语义 |
| bangumi.reviews | Native BangumiReviewsAdapter | bgm.tv 一页评论/长评 HTML 解析 | catalog.read，READ/LOW；不改数据 | 移到平台专属 Community/Reviews 能力，保留单页/字节上限 |
| host.clock | Host clock bundle | UTC、epoch 与用户本地时间投影 | READ；无外部媒体副作用 | 保留 Host |
| host.user_timezone | Host clock bundle | 用户时区 | READ；无外部媒体副作用 | 保留 Host |
| session.conversation.search | DeferredToolExecutor，随后绑定 SessionService | 当前会话片段检索 | 会话 scope；只读；绑定前 fail closed | 保留 Host/Session |
| session.conversation.expand | DeferredToolExecutor，随后绑定 SessionService | 按受信引用展开会话片段 | 会话 scope；只读；绑定前 fail closed | 保留 Host/Session |
| tool_result.read | DeferredToolExecutor，随后绑定 Session/Journal 读取 | 读取历史 ToolResult 片段 | 会话 scope；只读；绑定前 fail closed | 保留 Host/Session |

以上 tool id/名称取用户提供快照中的稳定 capability 身份；model tool_N 是模型侧匿名序号投影，不是稳定业务 ID。Chat completions 适配器在 chat_completions.py:699-706 生成 tool_{index}，在解码阶段依据当次 definitions 顺序把响应还原到原始定义，并用 definition.capability_id 构造后续 proposal（约 714-840 行）。Core 执行、Journal、approval 和回放看到的是稳定 capability/action/version，不是 tool_N，因此现有映射本身不是架构缺陷。

### 6.2 十个内部 Media MCP 工具

| Stable capability_id / wire name | Handler → Service | 访问性质 | 目标处理 |
|---|---|---|---|
| otakuneko.media_search | RemoteMediaReads → MediaReadService.search → CatalogService.search | catalog.read；只读；本地 + 当前启用 Sources 的外部联合检索 | 从 Media MCP 收缩为本地检索；外部搜索迁平台 MCP/API |
| otakuneko.media_get_detail | MediaReadService.get_detail → CatalogService.get_media | catalog.read；本地已物化媒体读取，无外部请求 | 原样保留 |
| otakuneko.media_get_relations | MediaReadService.get_relations | catalog.read；本地持久化关联读取 | 原样保留；数据来源留 provenance |
| otakuneko.media_get_broadcasts | MediaReadService.get_broadcasts | catalog.read；本地 airings 读取 | 原样保留 |
| otakuneko.media_batch_get | MediaReadService / Catalog local reads | library.read；最多 50 个媒体的可见性过滤批量读取 | 原样保留 |
| otakuneko.library_list | MediaReadService → Library query | library.read；本地 owner library | 原样保留 |
| otakuneko.library_query | MediaReadService → LibraryQueryService | library.read；本地筛选与有界分页 | 原样保留 |
| otakuneko.library_stats | MediaReadService → LibraryQueryService | library.read；本地统计 | 原样保留 |
| otakuneko.library_history | MediaReadService → BusinessEventService | library.read；本地 append-only 业务事件 | 原样保留 |
| otakuneko.progress_get | MediaReadService → ProgressService | progress.read；本地观看进度 | 原样保留 |

十个业务定义均为 EffectClass.READ、RiskClass.LOW、输入/输出有界；Media MCP ToolAnnotations 标注只读、非破坏、幂等。见 harness_adapters/business/definitions.py:49-78、otakuneko_backend/mcp/tools.py:26-45。生产 Media MCP 使用 RemoteMediaReads → trusted internal Business API，而不是直接连 Provider/Database；见 mcp/server.py:270-345、mcp/business_client.py:174-216、internal_api.py:249-约 390。MCP 工具 schemas 不授予用户身份；内部 API 会由服务端验证 caller token 并构造业务 Service context。

### 6.3 输入/输出 schema 摘要与运行边界

下表按当前 CapabilityDefinition 的 JSON Schema 汇总模型可见参数；`additionalProperties: false` 的定义拒绝未声明字段。Media MCP 十项统一要求 `action_id=read`、`EffectClass.READ`、`RiskClass.LOW`、`timeout=8s`、输入上限 4 KiB、输出上限 32 KiB，并使用 `READ_ONLY_RETRY` / `PARALLEL_SAFE`。其成功输出 envelope 为 `{ok:boolean, data:object, error:null}`；各 `data` 由对应业务读取 handler 产生，定义 schema 未细化内部字段。Bangumi 工具也只读、`catalog.read`，最大响应分别为 API 256 KiB、评论 64 KiB；其 endpoint 参数由独立 allowlist 二次校验。

| capability | 输入 schema 的主要字段与边界 | 输出 schema / 业务投影 | Permission / 效果 |
|---|---|---|---|
| `ask_user` | 必填 `question`（1..QUESTION_MAX_CHARS）、`kind`（choice/text）；可选 `options` 字符串数组，choice/text 语义由 Runtime 校验 | `kind`，以及 choice 的 `option_id` 或 text 的 `text` | `session:ask_user`；INTERACTION，暂停当前 Run，NO_RETRY、SERIAL |
| `bangumi.api` | 必填 `endpoint`（32 个固定名称之一）和 `params`；每个 endpoint 只接受其 path/query/body 参数 allowlist，未知端点/参数拒绝。allowlist：`search_subjects`、`search_characters`、`search_persons`、`get_subject`、`get_subject_persons`、`get_subject_characters`、`get_subject_relations`、`browse_subjects`、`list_episodes`、`get_episode`、`get_character`、`get_character_subjects`、`get_character_persons`、`get_person`、`get_person_subjects`、`get_person_characters`、`get_calendar`、`get_user`、`get_user_collections`、`get_user_collection`、`get_user_character_collections`、`get_user_character_collection`、`get_user_person_collections`、`get_user_person_collection`、`list_subject_revisions`、`get_subject_revision`、`list_character_revisions`、`get_character_revision`、`list_person_revisions`、`get_person_revision`、`list_episode_revisions`、`get_episode_revision` | `{endpoint, data}`；subject 列表裁剪为适合检索的字段，响应硬上限 256 KiB | `catalog.read`；READ/LOW，固定公开 origin，不含账户 token |
| `bangumi.reviews` | 必填正整数 `subject_id`；`section` comments/reviews、`page` 1..10,000、`limit` 1..50、`interest_type` 固定枚举；interest filter 仅适用于 comments | subject/section/page、total_pages/has_more；comments（author/status/posted/content）或 reviews（title/summary/author/posted）；抽取内容是不可信用户文本 | `catalog.read`；READ/LOW，单页抓取 |
| `host.clock` | 无参数 | UTC ISO-8601、epoch 秒、本地 ISO-8601、当前 UTC offset 秒 | 无额外 scope；READ |
| `host.user_timezone` | 无参数 | 时区名、当前 offset 秒、来源为配置 IANA zone 或 Host local offset | 无额外 scope；READ |
| `session.conversation.search` | 必填 `query`（1..MAX_QUERY_CHARS）与 `limit`（1..MAX_SEARCH_RESULTS） | `results[]`: `entry_ref`、role（user/assistant）、最多 600 字 snippet | `session:read`；READ，只查当前授权 Session |
| `session.conversation.expand` | 必填 `entry_ref`、非负 `offset`、`limit`（1..MAX_EXPAND_CHARS） | 有界 text slice、role、offset/next_offset/total_chars、source_version、content_digest | `session:read`；READ，只按授权引用展开 |
| `tool_result.read` | 必填 `invocation_id`、非负 `offset`、`limit`（1..MAX_ARTIFACT_READ_CHARS） | invocation/capability/action/status/source、总字符/字节、offset/next_offset、text、content_digest；只读取既有结果，不重跑工具 | `session:read`；READ，只查当前授权 Session |
| `otakuneko.media_search` | 必填 `query`（1..200）；可选 `media_types`（最多 5 个、每项最多 32 字符）、`limit`（1..20）、`cursor`（最多 512 字符）、`policy`（最多 32 字符并经业务校验） | 候选媒体及 queried/skipped source、partial coverage、freshness 信息 | `catalog.read`；READ/LOW |
| `otakuneko.media_get_detail` / `media_get_relations` / `media_get_broadcasts` | 必填 `media_id`（1..128） | 媒体详情 / 入出关系 / 放送记录 | `catalog.read`；READ/LOW |
| `otakuneko.media_batch_get` | 必填 `media_ids`，1..50 个 ID、每个 1..64 字符 | 调用者可见的媒体记录集合 | `library.read`；READ/LOW |
| `otakuneko.library_list` | 可选 `status`（最多 32）、`query`（最多 200）、`limit`（1..20）、`after`（最多 512） | 当前用户收藏项与分页结果 | `library.read`；READ/LOW |
| `otakuneko.library_query` | 可选 `statuses`（最多 5）、`tags`（最多 32，每项最多 64）、`min_rating/max_rating`（0..10）、`media_types`（最多 8）、created/updated 时间边界（每项最多 64）、`limit`（1..100）、`after`（最多 512） | 过滤后的当前用户收藏项与分页结果 | `library.read`；READ/LOW |
| `otakuneko.library_stats` | 无参数 | 当前用户收藏总量、状态计数、评分分布/均值、热门标签 | `library.read`；READ/LOW |
| `otakuneko.library_history` | 可选 `media_id`（最多 128）、`after_sequence`（≥0）、`limit`（1..100）、`event_types`（最多 16，每项最多 64） | 本地 append-only 收藏/进度变更事件及游标 | `library.read`；READ/LOW |
| `otakuneko.progress_get` | 必填 `media_id`（1..128） | 当前用户该媒体的消费进度记录 | `progress.read`；READ/LOW |

证据：Native schemas 位于 harness_core/tools/ask_user.py:37-69、harness_adapters/host_time.py:111-196、harness_adapters/conversation_search.py:50-222、harness_adapters/tool_result_read.py:42-101、otakuneko_backend/bangumi_agent_tools.py:262-505、528-659；Media schemas 位于 harness_adapters/business/definitions.py:19-378。带有源码常量名的长度上限在定义或共享 Contract 中设置；上表保留其符号名以避免将实现常量复制成第二份规范。

## 7. Media Service 边界与 CatalogService（A4）

| 职责类别 | 当前实现 | 当前判断 |
|---|---|---|
| 本地媒体业务 | media_items、external_refs、source values、Library、Progress、Schedule、personal events | 归 Media 业务所有；禁用 Provider 不应阻止现存本地数据读取 |
| 外部平台检索 | CatalogService.search 遍历启用 lookup_search Sources；bangumi.api/reviews 则另由 Native tool 直连 | Catalog Service 仍是跨平台搜索网关；这是与本任务目标最显著的职责冲突 |
| 外部媒体导入/物化 | MediaCollectionService.collect → CatalogService.materialize_external_ref；从可信 ProviderEntityRef 查询/验证并关联到本地 Media | 业务入口适合保留；建议收敛为 Import/Materialization use case，避免和用户搜索结果投影耦合 |
| 远程账户同步 | AccountSyncService 读账户页形成快照；MediaMergeService 生成 preview/selection/confirmation，最终写本地 Library/Progress | 边界基本清楚；不依赖 MCP，不存在远端收藏写入 |
| 通用数据源基础设施 | ProviderRegistry、SourceSettings、credential store、Archive Dataset service、HTTP transport | 主要在 Infrastructure 与组合根；Native Bangumi tools 为受控但平行的直连实现 |

CatalogService 建议分成以下可迁移职责：

- **保留在 Media/本地 Catalog**：本地实体搜索与详情、稳定 ID/external_ref 关联、来源字段仲裁与 freshness、已物化关系/放送读取、访问控制和媒体生命周期。
- **保留在 Import/Materialization use case**：校验平台 external identity、重复导入识别、外部实体到本地模型的最小转换、owner-scoped 本地写入。候选收藏走 MediaCollectionService。
- **迁移到平台 Service**：Bangumi 原生搜索参数、Bangumi 专属查询/社区数据，以及 TMDB 未来原生搜索。不要在 Media 层建立平台通用的“大一统搜索 DTO”。
- **仅保留明确的内部 Source 解析**：如果本地元数据需要刷新，按 Provider Source 对本地已关联数据执行受控 refresh；不将它作为面向用户的跨平台搜索入口。

search 的本地结果、候选去重、partial/queried_sources/freshness 等行为具有价值，可以在拆分时分别保留本地列表和平台候选元数据；不可简单删除后让 Collections 页面失去外部结果加入收藏能力。

## 8. Bangumi Provider 与平台服务（A5）

### 8.1 当前调用图

~~~mermaid
sequenceDiagram
    participant UI as Frontend / Agent
    participant CAT as CatalogService 或 Native Tool
    participant REG as ProviderRegistry
    participant LOOK as BangumiLookup
    participant ACC as BangumiAccountConnector
    participant HTTP as BangumiReadonlyHttpClient
    participant BGM as Bangumi API / bgm.tv

    UI->>CAT: Catalog search / refresh
    CAT->>REG: enabled Source + lookup_source
    REG-->>CAT: BangumiLookup
    CAT->>LOOK: search / detail
    LOOK->>HTTP: fixed-origin public request
    HTTP->>BGM: API request

    UI->>CAT: account snapshot
    CAT->>REG: account_connector(provider)
    REG-->>CAT: BangumiAccountConnector
    CAT->>ACC: verify + read page(token in request)
    ACC->>HTTP: scoped account request
    HTTP->>BGM: account API request

    UI->>CAT: bangumi.api / bangumi.reviews
    CAT->>BGM: Native adapter direct httpx call
~~~

- Public lookup 与账户读取在同一 Bangumi Provider 下分为不同 typed adapter；共享固定 origin / route allowlist 的 BangumiReadonlyHttpClient。公共查询不附用户授权；账号 connector 按请求构造 Authorization 数据，不在共享 AsyncClient 上改写用户 token。
- Account connector identity cache 以 token 的 SHA-256 key 定位；不会把 token 放进 repr。账号 profile/account binding 按 owner 隔离，凭据密文由 AccountCredentialStore/AES-GCM 管理，密钥不在数据库。见 providers/bangumi/account_connector.py:117-217、otakuneko_infrastructure/account_credential_store.py:6-123、credential_cipher.py:221-260。
- OAuth flow 是授权码换取凭据的 bootstrap；它使用 session-bound、one-use state，不应被算成额外一套公共搜索客户端。见 bangumi_oauth.py:41-175 与现有安全测试。
- bangumi.archive 是本地索引；ArchiveDatasetService 管理受限下载、安装和版本生命周期。它与 Bangumi 公共 API 共用 Bangumi provider 外部作品身份，不需要创建第二个 media item。
- bangumi.api/reviews 各自直接建客户端；访问目标固定、单次输出有界、执行受 public Source gate。建议将 api 的已允许公共查询映射到 Bangumi Service 的 typed operations，将 reviews 作为独立 platform/community port。不要让 Bangumi Service 依赖 Media MCP，也不要让账户同步通过 Bangumi MCP 读写。
- 本轮代码检索没有发现 Browser Agent 有 Bangumi 登录 token；Native 工具是公开查询。评论抓取不是通用 Provider Lookup，Provider descriptor 不应增加任意评论、人物、排行榜万能方法。

## 9. 本地媒体身份、Schema 与所有权（A6）

~~~mermaid
erDiagram
    MEDIA_ITEMS ||--o{ MEDIA_EXTERNAL_REFS : maps
    MEDIA_ITEMS ||--o{ MEDIA_SOURCE_VALUES : has
    MEDIA_ITEMS ||--o{ MEDIA_RATINGS : has
    MEDIA_ITEMS ||--o{ LIBRARY_ITEMS : collected_by
    MEDIA_ITEMS ||--o{ PROGRESS_RECORDS : tracked_by
    USERS ||--o{ LIBRARY_ITEMS : owns
    USERS ||--o{ PROGRESS_RECORDS : owns
    USERS ||--o{ ACCOUNT_BINDINGS : binds
    ACCOUNT_BINDINGS ||--o{ REMOTE_SNAPSHOTS : downloads
    ACCOUNT_BINDINGS ||--o{ SYNC_RUNS : executes
    REMOTE_SNAPSHOTS ||--o{ MERGE_PREVIEWS : previews
    MERGE_PREVIEWS ||--o{ MERGE_SELECTIONS : choices
    MERGE_PREVIEWS ||--o{ MERGE_CONFIRMATIONS : authorizes
    MERGE_OPERATIONS ||--o{ MERGE_ITEM_RECEIPTS : records
    MEDIA_ITEMS {
      uuid media_id PK
      string visibility
      string tenant_id
      string owner_id
      string lifecycle
    }
    MEDIA_EXTERNAL_REFS {
      string provider PK
      string entity_type PK
      string external_id PK
      uuid media_id FK
    }
    MEDIA_SOURCE_VALUES {
      uuid media_id PK, FK
      string source_id PK
      string provider
      string field_name PK
      timestamp fetched_at
    }
    LIBRARY_ITEMS {
      uuid library_item_id PK
      string tenant_id
      string owner_id
      uuid media_id FK
      string status
      int revision
    }
    PROGRESS_RECORDS {
      uuid progress_id PK
      string tenant_id
      string owner_id
      uuid media_id FK
      string kind
      string unit_kind
      int revision
    }
    ACCOUNT_BINDINGS {
      uuid binding_id PK
      string tenant_id
      string owner_id
      string provider
      string external_account_id
      string credential_ref
    }
    ACCOUNT_CREDENTIALS {
      string credential_id PK
      string ciphertext
    }
    REMOTE_SNAPSHOTS {
      uuid snapshot_id PK
      string tenant_id
      string owner_id
      string binding_id FK
      string content_digest
    }
    SYNC_RUNS {
      uuid run_id PK
      string tenant_id
      string owner_id
      string binding_id FK
      string request_key
      string cursor
    }
~~~

**静态 Schema 事实：**

- media_items.media_id 是稳定的本地 identity，可为公开或 owner-private；不要求必须存在外部 ID。见 migrations/sqlite/0001_business_core.sql:97-125。
- media_external_refs 的唯一主键为 (provider, entity_type, external_id)，外键指向 media_items.media_id。Bangumi Public 与 Bangumi Archive 的 Source 不同但 Provider 和外部 subject identity 相同，因此可回到同一媒体实体；TMDB 等不同 Provider 即使数值相同也会成为不同身份键。见 migrations/sqlite/0002_catalog.sql:21-31。
- media_source_values、media_ratings、media_images 已纳入 source_id 主键维度，字段值按来源并存；该 Source dimension 不会把外部 identity 重复成两个本地媒体。见 migrations/sqlite/0013_sources_events_jobs.sql:13-69 与 ADR-0024。
- Library 对 (tenant_id, owner_id, media_id) 唯一，Progress 对 owner/media/kind/unit 唯一；二者引用 media_id，因此收藏或进度不跟着某个 Provider 开关改变。见 migrations/sqlite/0001_business_core.sql:127-173。
- Account binding 身份含 tenant、owner、provider、external account，活动账户有唯一索引；凭据表存 ciphertext/key_version，密钥在数据库之外。见 migrations/sqlite/0003_account_sync.sql:1-19、0016_account_credentials.sql:1-12、account_credential_store.py。
- SyncRun、RemoteSnapshot、MergePreview/Selection/Confirmation/Operation、PersonalBusinessEvent 分开持久化，不把同步状态写入 Agent Journal；现有 SQLite/PostgreSQL migrations 均有对应表。

身份去重具有明确的外部键唯一约束和本地映射；跨平台模糊匹配、同名自动合并并未因此自动实现，也不应在本轮增加。Source disable 或 Archive 删除不要求删除本地媒体/收藏。

## 10. 外部导入、远程收藏同步与冲突（A7）

### 10.1 导入/候选收藏

~~~mermaid
sequenceDiagram
    participant UI as Collections UI
    participant API as Business API
    participant C as MediaCollectionService
    participant CAT as CatalogService
    participant REG as ProviderRegistry
    participant P as typed Provider lookup
    participant DB as Business DB

    UI->>API: catalog search
    API->>CAT: search()
    CAT->>REG: enabled sources
    REG-->>CAT: source lookup implementations
    CAT-->>UI: local hits + external candidates + source/freshness
    UI->>API: collectCandidate(external ref, idempotency key)
    API->>C: collect()
    C->>CAT: materialize_external_ref(library.write)
    CAT->>REG: lookup_source(detail)
    REG-->>CAT: registered lookup
    CAT->>P: fetch detail outside DB write transaction
    P-->>CAT: normalized entity
    CAT->>DB: persist media + external ref
    C->>DB: owner library write
~~~

已有实体以 external_ref 唯一键去重；新物化经过 library.write、调用者可见性检查，在线 Provider 失效时，只允许使用可信搜索候选快照标题建立 minimal media；若没有可信标题则失败。见 catalog.py:975-1060、media_collection.py:41-78。

### 10.2 远程账户快照与本地合并

~~~mermaid
sequenceDiagram
    participant UI as BangumiCollectionSync
    participant API as Business API
    participant SYNC as AccountSyncService
    participant P as BangumiAccountConnector
    participant DB as Sync repositories
    participant MERGE as MediaMergeService

    UI->>API: create snapshot(binding, request_key)
    API->>SYNC: owner-scoped snapshot
    SYNC->>DB: create/reuse SyncRun and staging snapshot
    loop bounded pages, resumable cursor
        SYNC->>P: verify identity / read collection page
        P-->>SYNC: typed page, cursor, completeness
        SYNC->>DB: persist page and progress
    end
    SYNC-->>UI: snapshot with completeness
    UI->>API: create preview and explicit field selections
    API->>MERGE: validate owner, revision and user choices
    MERGE-->>UI: confirmation challenge
    UI->>API: commit selected local changes
    API->>MERGE: one-use confirmation + request_key
    MERGE->>DB: revalidate snapshot/digest/revisions, write local items
    MERGE-->>UI: per-item receipt
~~~

AccountSyncService 使用 binding、owner-scoped encrypted credential、远端账号 ID 再验证和分页游标；PAGE_LIMIT=50、MAX_PAGES=500，运行中断可以从数据库 cursor 继续。见 account_sync.py:963-1220，测试文件 test_collection_sync_resume.py 记录了分页恢复、部分快照和 page budget 场景。

MediaMergeService 的 commit 验证 confirmation 绑定 owner/actor/delegation、preview、request key、selection digest、snapshot digest/mapping version，并在事务内锁用户；本地 revision 或 snapshot 过期则拒绝，具备幂等 operation key 与逐项 receipt。见 media_merge.py:890-990 及其后续 stale_preview 检查、test_sync_conflicts.py、test_sync_recovery.py。

现状不是双向同步：

- Bangumi Source descriptor 可列 collection.write，但 ProviderManager 将它显示为 not_implemented；account_sync.py:1368-1377 的 plan_sync/apply_remote_changes/push_fields 也拒绝实现。
- test_bangumi_source_split.py:634 对 collection.write 未实现及拒绝有静态测试覆盖。
- Collection CRUD 修改的是本地 Library，不是 Bangumi 远端收藏。
- 本地与远程冲突由用户选择覆盖方向；不是静默同步。
- 远程不存在与请求失败通过 snapshot completeness/error 分开，不能把 partial snapshot 当完整删除集。

因此“本地收藏同步是否可脱离 Bangumi MCP”答案为肯定：当前它本来就直接用 Source Provider connector。也不应把本地冲突确认和远端写入工具混为一层。

## 11. 模块依赖、所有权与循环（A8）

~~~mermaid
flowchart TD
    FE[Frontend] --> HTTP[otakuneko_backend HTTP]
    MHOST[Agent / MCP Host] --> CORE[harness_core generic ports]
    MHOST --> ADAPTERS[harness_adapters]
    ADAPTERS --> CORE
    BACKEND[otakuneko_backend composition] --> SERVICES[otakuneko_services]
    BACKEND --> INFRA[otakuneko_infrastructure]
    SERVICES --> PORTS[service contracts / ports]
    INFRA --> PORTS
    MCP[Media MCP server] --> RCLIENT[internal Business API client]
    RCLIENT --> HTTP
    HTTP --> SERVICES
~~~

从本轮检查的 import 和调用点看，Media MCP 没有导入 Bangumi MCP；业务 Services 没有导入 MCP Runtime；Provider 实现不调用 Media Service；Repository 不发平台业务请求。前端不直接调用平台 API；Bangumi Account detail 有临时 Access Token 输入模式，通过 providerService.authenticate 的 x-provider-credential 请求头交给 Backend，成功后清空输入；客户端 Service 注释说明不写入前端存储（BangumiAccountSourceDetail.tsx:236-255、services/v2/providers.ts:290-309）。业务 API composition root 是 Service 与 Infrastructure 的对象装配点。Business adapters/Host 只从 Core 导入通用 capability/runtime contracts。

静态架构门禁已存在：tests/backend/architecture/test_dependencies.py 检查 otakuneko_services 不依赖 Core、Infrastructure、MCP、Web/ORM；tests/harness/architecture/test_core_dependencies.py 扫描 harness_core 的 forbidden imports 并验证 gate 可发现非法导入。本轮没有运行门禁；不能宣称当前工作树在测试下 PASS。也未执行全仓 Python 模块图的循环依赖分析，故“无任何循环依赖”不作为结论。

没有发现 **harness_core → OtakuNeko business** 的业务反向依赖；用户目标不要求改 Core。Native Bangumi adapters 在 otakuneko_backend 而不是 Core，未来可搬到平台 Service/MCP，不会迫使 Core 引入平台概念。

## 12. 动态能力发现与生命周期（A9）

| 能力 | 当前方式 | 当前判断 |
|---|---|---|
| 第一方 Provider 注册 | build_registry 代码字典；部署/Source settings 决定 enabled Source | 注册静态，不是运行时安装插件 |
| Source settings 更新 | 按 source_id 保存、revision CAS、构建新的 Holder snapshot | 可以热切换；存在不同 Source 并发发布竞争 |
| Agent native/Media 工具 | Host bundle 静态 compose；内部 Media MCP 未配置时不附加 10 个工具 | 与 Provider Registry 分离 |
| 第三方 MCP discovery | McpCatalogService 从 owner 注册目录读工具、形成 Run snapshot，执行前校验当前 server/tool/credential 状态 | 动态且带生命周期 gate；不授予第一方凭据 |
| Run capability allowlist | dynamic MCP 使用 namespace grant，例如 mcp_*；具体 owner/tool 在派发前再验证 | 工具目录不是权限快照 |
| Account binding | tenant/owner/provider/external account；授权状态、credential 与 snapshot 独立持久化 | 未授权时公开检索独立可用 |
| Provider disabled | 不会删除已持久化的 media/library/progress | 本地业务可继续使用 |

用户给出的 runtime snapshot 记录目前第三方 MCP 为空。代码支持不等于当前环境有动态 MCP 工具，也不等于已验证部署配置。操作员展示用 mcp_servers_file 不应作为 Agent 授权来源；工具执行来源是独立注册/Run grant。没有 MCP 安装时，Business API 和本地媒体工具仍可运行。

生命周期仍需明确两个边界：account Source 的 disabled 状态是否必须停止私有账号网络读取；以及 Source settings 并发变更的当前生效点。动态目录的稳定性不取代执行阶段的授权检查。

## 13. 安全、并发、资源与可观测性（A10）

### 已存在的安全控制

- Core 工具统一经 Registry/schema/policy/approval/executor；Business MCP 工具为有界 read-only 定义；动态第三方 MCP 为 EXTERNAL_SIDE_EFFECT/HIGH、required idempotency、NO_RETRY、SERIAL、approval policy。
- Business API 对 catalog/library/progress/sync 等业务 scope 和 owner 隔离做服务端检查；外部用户输入不能自行构造可信业务身份。
- Bangumi 公共/账户请求被固定 HTTPS origin、路由/method allowlist、禁 redirect、timeout、响应体上限约束。API 工具中的 POST 是固定的语义搜索端点，不是收藏写入；readonly transport 拒绝写入路由。测试定义见 test_bangumi_readonly.py:32-107。
- Account credential 使用 AES-256-GCM 密文存储，密钥不在 DB；凭据只由业务层按 binding ref 解析。owner scoped binding 和账户 ID 二次核验降低账号混用风险。安全测试覆盖跨账号响应拒绝、token repr 脱敏及授权隔离。
- Archive 下载有受信 host、字节、timeout、redirect、checksum 与独立数据集 lifecycle 门禁。
- 本地 merge 写入使用 owner lock、用户确认、幂等 request key、revision/digest 检查及 per-item receipts。
- Media MCP 是 production 内部 API 读入口，不暴露 Library/Progress 写操作。

### 主要差距与资源边界

1. Native Bangumi API/Review 没有走 Source Provider 的共同连接生命周期、集中限流/指标和统一缓存。它们的每调用 AsyncClient 是有界且安全的，但会产生重复设置和连接开销。
2. CatalogService.search 每次查询多次经 RegistryHolder 委派读取 enabled descriptors、enabled sources、descriptor、lookup；没有保存一个固定 Registry snapshot 给该次查询。Holder 的每个方法调用单独原子，但一整个搜索不是固定 snapshot。并发切换 Source 时该请求可能跨两个版本观察目录；本轮未证明数据污染，属于一致性/可观测性风险。
3. SourceSettingsService 对同一个 Source 的 stale revision 可检测；不同 Source 并发更新没有跨 Source 序列化或全量 revision 机制，见第 4 节。
4. Account snapshot 每页异步请求、非事务网络调用、数据库保存游标，支持恢复；每次最多 500 页，但一次 API 调用仍可能持续多个网络页，需依赖 ASGI 并发、超时和客户端取消。没有本轮实测吞吐/remote rate limit 的证据；建议先观察，而非引入未证明的重试层。
5. source settings 配置值 schema 是非敏感应用级配置，不承载 API key/token。用户账户密文与动态 MCP credential 使用分离的存储域。
6. Log/trace 使用安全错误码和业务事件；本轮未检查生产运行日志配置或拿到 trace 样本，因此不能确认线上日志的实际脱敏效果。

## 14. 前端与 API 兼容性（A11）

| 页面/功能 | 当前 API / Service | 当前后端责任 | 目标架构影响 |
|---|---|---|---|
| Collections 搜索 | catalogService.search → GET /api/v2/catalog/search，page.tsx:179 policy=auto | CatalogService 返回本地实体与启用外部 Source 候选 | 最大兼容点：保留本地查询 API；外部候选需由平台查询 API/MCP 提供 |
| 收藏已有媒体 | libraryService.list/add/update/remove → /api/v2/library | LibraryService 本地 owner CRUD | 保留原 API |
| 候选加入收藏 | libraryService.collectCandidate → /api/v2/library/collect | MediaCollectionService 物化并写本地 Library | 保留；平台搜索结果需携带稳定 provider/entity_type/external_id |
| 已有作品详情 | catalogService.getMedia → /api/v2/catalog/media/{id} | CatalogService.get_media 本地查库；显式 refresh=true 才尝试在线 refresh | 保留本地详情；refresh 要继续依赖受管 Provider |
| 进度与日程 | progress/calendar v2 clients | ProgressService / CalendarService 本地数据 | 保留，不应依赖 Provider/MCP |
| Source 列表与详情 | providerService.list/get/actions → /api/v2/catalog/providers | ProviderManager 生成来源、可用性、配置、连接测试、授权状态 | list 是后端注册驱动；Bangumi public/account/Archive 详情 UI 是专用组件 |
| Bangumi 授权/解绑/收藏同步 | providerService/accountSyncService → source action、account-bindings、snapshots、merge preview/commit API；Access Token 模式临时经 x-provider-credential 发送给 Backend | OAuth/AccountSync/Merge services | 与平台 MCP 分离；可能需把现有账户同步页/页面整合到 account Source UI |
| 第三方 MCP 管理 | mcpService → /api/v2/mcp/servers 及 refresh/authorize/tools 等 | 动态 MCP registration/catalog | 保留独立，不把 Source provider 状态混进 MCP 管理 |

本轮前端扫描没有发现直接向外部平台发请求；外部平台访问均经 Business API、Source 服务或 Agent Host 工具。迁移时不应让普通收藏、进度和日程页面调用 MCP；外部搜索 UI 可以调用 Bangumi 专属 Business API，Agent 使用 Bangumi MCP，两者复用 Bangumi Service/Provider 实现。

兼容方式：先保持旧 catalog/search 返回结构或明确版本化平台搜索 endpoint；逐步让 Collections 本地搜索与平台搜索结果各有状态和来源标签。用户选平台候选后，继续调用 collectCandidate/external ref 的受信物化入口。不要直接将原 search API 改为只返回本地结果而不更新页面。

## 15. TMDB 扩展影响推演（A12）

当前代码已经包含 TMDB Provider registration/lookup 实现，并在 build_registry 的静态 provider 列表中；默认 build_services 只启用 Bangumi。TMDB 并不因此已有 Source Settings 配置、TMDB Service、TMDB MCP 或产品 UI。当前内建 Source schemas 为 bangumi.public/account/archive，见 provider_settings.py:210-260；ProviderConfig 也可承载 api_key，但 source_settings 明确不存 secret。

| 能力层级 | 需新增/调整 | 可复用部分 | 不需要 |
|---|---|---|---|
| Level 1：仅外部检索 | 明确 TMDB Source/能力和安全凭据来源；source schema/connection test；TMDB Service 的原生参数/返回类型；TMDB MCP tool definitions/server；composition 注册；Agent grant/profile；若前端需要检索则新增 API/UI。不要把 TMDB 专属查询塞进 CatalogService | 当前 TMDB lookup/Provider registration、ProviderDescriptor/Source 契约、Registry、HttpClient 注入方式、Host ToolBundle、通用 MCP Remote Business API patterns | 无需修改 Core、Bangumi Service/MCP、媒体 identity Schema 或建立跨平台通用搜索胶水 |
| Level 2：检索 + 导入 | 增加 TMDB DTO→本地 Media 映射、归属/许可 storage policy、Media import/materialize 流程和假数据合同测试；若现有 TMDB descriptor 不足则扩展平台 adapter | media_id、media_external_refs 的 provider/entity_type/external_id 唯一键、source_id provenance、Catalog/Collection materialization 入口、Library owner checks | 初始不需要数据库迁移；不需修改 Bangumi Service/MCP；不需更改 Core |
| Level 3：账户同步（仅平台确实支持且业务决定支持时） | 增加 TMDB account Source / 授权方式、credential adapter、identity verifier、只读或读写能力类型、字段映射、SyncAdapter 和冲突 UI/策略；若同步模型无法表达平台的资源/状态，再提出最小 schema ADR | AccountCredentialStore、binding/snapshot/sync_run、cursor recovery、MediaMerge preview/confirmation、owner isolation 的既有骨架 | 不要求所有 Provider 实现同步；不应假设 TMDB 支持当前 Bangumi collection API 语义；无理由修改 Bangumi 专属代码或 Core |

当前不是自动 Provider 插件架构；增加第一方注册需要代码装配/SourceSettings schema 工作。数据源列表可来自后端注册结果，但新的凭据表单和平台专属 UI 仍需按支持能力添加。这里不估算行数或时间，也不在本轮接入 TMDB。

## 16. 架构成熟度评分

分值按用户给出的 0–5 标准。评分只反映本轮代码证据；测试未重跑，实际部署/多实例行为未验证，因此没有仅凭设计文档给 5 分。

| 维度 | 分数 | 证据与限制 |
|---|---:|---|
| Source Provider 独立性 | 3 | Source/Provider contracts、静态 Registry、独立 Source settings 已有；配置生效与账户开关语义待修 |
| 外部数据访问收敛程度 | 2 | 主 Catalog/Account 路径经过 Provider；两个 Native Bangumi tools 仍直连 |
| 数据源身份管理 | 4 | provider/source 分离，固定身份与能力，Archive/Public 区分；第一方动态注册未实现 |
| 凭据统一管理 | 4 | owner binding + AES-GCM credentials；OAuth bootstrap 单独存在但合理 |
| 平台原生检索语义保留 | 3 | Bangumi typed lookup + endpoint/reviews 工具保留原语义；尚无独立 Bangumi Service/MCP |
| Media 业务自治性 | 3 | 本地业务模型独立；CatalogService.search 仍承担跨 Source 外查 |
| MCP 模块独立性 | 3 | Media MCP 生产路径独立且只读；它仍有跨 Source media_search，尚无 Bangumi MCP |
| 本地媒体身份稳定性 | 4 | stable media_id、多 provider external refs、source provenance、owner FK/unique constraints |
| 导入与同步边界 | 4 | 受管 lookup/materialization、快照/恢复/用户确认写本地；无远端写同步 |
| 动态能力发现 | 2 | Third-party MCP 有动态目录/快照/gate；第一方 Provider 是静态代码注册 |
| 用户与账号隔离 | 4 | tenant/owner binding、凭据密文、请求身份复核；未做本轮并发/生产验证 |
| 并发与资源安全 | 3 | 有 timeout/bounds/cursor/CAS；不同 Source 更新 publish race、search snapshot consistency |
| Core 业务无关性 | 4 | Core 只持通用 Harness 契约，架构测试存在；本轮未执行 gate |
| 前端兼容性 | 3 | Business API client 与本地页面完整存在；搜索职责拆分将影响 Collections |
| 新数据源扩展性 | 3 | Provider contracts/Registry/identity 可复用；新平台仍需接线、settings、typed Service/MCP |
| 回归测试覆盖程度 | 4 | Provider/Source、安全/同步/MCP/前端 API 有广泛定向测试；本轮未运行，不能给满分 |

## 17. 风险与缺陷清单

严重性按影响等级；实施优先级按做事顺序，两者分开列出。

| ID | 严重性 | 实施优先级 | 发现与触发条件 | 影响 | 建议 |
|---|---|---|---|---|---|
| R1 Source configuration 未进入运行快照 | Medium | P1 | 保存 bangumi.public 的 base_url 后，SourceSettings.configuration 会持久化；composition._build_snapshot 只计算 enabled_source_ids，没有将配置映射到 ProviderConfig。Provider registration 仍取 provider_configs 的 base_url。配置页显示已保存，实际调用可能继续用部署默认值 | 连接设置的行为不符合用户预期，测试连接与真实请求可用不同配置；不是当前已证明的任意 URL SSRF，因为 schema 仍限制 host | 在构造候选 Registry 时按 Source schema 映射配置到 typed ProviderConfig；添加用 fake transport 验证请求目标/语言的测试。配置与部署锁定项继续通过同一 schema 校验 |
| R2 不同 Source 并发更新可发布旧快照 | Medium | P1 | 两个 Source 的 update 并发读取完整 settings；每个先构建全量候选快照，然后只对自身 source_id CAS。不同 key 的 CAS 均可成功；Holder 只原子替换引用，不串行化整个更新 | 最后发布者可能使运行时某个 Source 开关回滚到旧值，和数据库状态短暂不一致 | 给 SourceSettingsService 的全量更新/发布路径增加单一事务锁，或以全量 settings revision 做 CAS 后重建/发布；添加两 Source 并发屏障测试 |
| R3 平台工具旁路受管 Provider Client | Medium | P1 | 调用 bangumi.api 或 bangumi.reviews 时，Native Adapter 自建 httpx client 发公网请求，不经 BangumiLookup / BangumiReadonlyHttpClient 实例 | 监控、跨入口限流/连接池/平台 cache 难统一；维护两份安全与错误映射。当前有固定 endpoint、source gate、timeout 与大小限制，未发现账户 token 泄漏或可任意 URL | 抽取 Bangumi typed service ports；API read routes 复用受管 client；reviews 保留平台专属 adapter 但用统一 transport/metrics/budget |
| R4 Media MCP 搜索暴露跨 Source 联合检索 | Medium | P1 | 调用 media_search 或 Collections 搜索时，CatalogService.search 同查本地和启用 online/offline Sources | Media MCP 超出“本地媒体业务入口”；迁移时可能打断 Collections 外部候选收录 | 保留本地 Catalog API；逐步迁移平台搜索至各平台 Service/MCP；更新 UI 与 collectCandidate flow |
| R5 account Source 的禁用语义未闭合 | Medium（条件性） | P1 | ProviderManager 允许对 Source 设置 enabled；ProviderRegistry.account_connector 不检查 enabled_source_ids；AccountSyncService._connector 仅检查 Provider 的 account_connector 能力，因此即使 bangumi.account 被关闭，私有 collection snapshot 仍可走 connector。现有契约只明确 bangumi.public disabled 时 account 仍应运行 | 如果开关承诺停用账户 Source 的所有访问，用户关闭后仍会读取其已授权账户数据；如果 account Source 的开关不负责此事，当前 UI/契约需明确 | 明确 account.enabled=false 的产品语义。若须停访问，在 AccountSync connector lookup 处检查具体 account Source；若必须支持“public disabled 但 account enabled”，独立检查 bangumi.account 而不是 Provider enabled。分别测试两个方向 |
| R6 Catalog search 没固定每请求 Registry snapshot | Low | P2 | 一次 search 分别调用 enabled_descriptors、enabled_sources、descriptor 和 lookup_source；Holder 对每次委派读一个完整 snapshot，但本次查询没有捕获同一 snapshot | 并发 Source 切换时一次查询的部分和 queried_sources 可能来自不同目录版本；未证明媒体数据损坏 | 将 registry snapshot 作为本次 query 的只读对象，来源/实现均从该对象获取；覆盖更新交错测试 |
| R7 第一方 Provider 动态发现尚未实现 | Low（当前设计限制） | P3 | build_registry 的 provider 表是代码字典，内建 source schemas 也是静态 tuple | 新第一方平台需要改注册接线与配置声明；不是用户动态安装插件 | 继续采用显式代码注册；仅当产品明确需要运行期 provider 插件时另行定义信任/签名/卸载契约，当前无需建动态插件平台 |

本轮没有发现 Critical 级跨用户数据污染、远端写入或 Core 业务反向依赖证据。R5 是否成为实际功能缺陷取决于 account Source 的停用语义，需要在实现前补齐规范，不能仅凭 public/account 独立运行测试推导 account.disabled 的预期。

## 18. 可直接保留的既有实现

- ProviderDescriptor / SourceDescriptor / SourceRegistration / ProviderRegistration 与 ProviderRegistryPort。
- Application-level SourceSettings、schema validator、revision CAS、RegistryHolder 快照发布。
- Bangumi 公共、账户、Archive 三个 Source 身份，以及 Public / Account 不共享认证状态的契约。
- BangumiReadonlyHttpClient origin/route/method allowlist。
- BangumiAccountConnector 的按请求 credential、身份验证、分页与字段映射。
- AccountCredentialStore、AES-GCM cipher、外部密钥来源、binding owner 隔离。
- Archive Dataset 的下载、校验、job、独立索引与 offline lookup。
- Catalog 中稳定 media_id、media_external_refs 唯一约束、source-level field/rating/image provenance 与 freshness。
- MediaCollectionService 的安全物化入口和 idempotency。
- AccountSync 的持久化 snapshot、cursor、partial/completeness、resume。
- MediaMerge 的 preview / selection / confirmation / stale revision guard / per-item receipt。
- 本地 Library/Progress/Calendar/BusinessEvent；它们不依赖 Bangumi MCP 或线上 API。
- 生产 Media MCP 的 RemoteMediaReads → trusted internal Business API 架构与 owner context 重验证。
- Harness Core 的通用 Runtime、tool policy/approval/Journal、MCP 动态工具适配，不因媒体拆分而改写。

## 19. 需要迁移或收缩的实现

1. 将面向 Agent 的 Bangumi REST 查询从 Native Backend adapter 移到 Bangumi Service typed API；对应 Bangumi MCP 复用该 Service。
2. 将评论/长评 HTML 抓取改为 Bangumi Service 内的平台专属 Community/Reviews port；它不实现通用 Search Provider capability。
3. 将 otakuneko.media_search 从跨源网关拆成 Media local search；在独立 Bangumi/TMDB Service API/MCP 建立平台查询入口。
4. 把 Source Settings configuration 注入所注册的 Provider 客户端；保持非敏感配置与授权密钥分存。
5. 明确 bangumi.account disable 的服务端检查及界面状态；Public 与 Account enable 不互相联动。
6. 对 SourceSettings 更新做全量快照的一致发布；对 Catalog search 固定本次 Registry snapshot。
7. 调整 Collections 页面状态和 API 兼容：区分本地媒体结果与外部候选；保留候选的 stable external identity 与来源信息。
8. 不需要迁移或删除 media_external_refs、media_id、Library、Progress、Archive Dataset、AccountSync、MediaMerge 等既有机制。

可收缩但无需现在删除的抽象：统一 CatalogSearchRequest 若仅用于平台结果并集，待各平台 Service API 稳定后逐步减少它面向外部搜索的职责；SourceDescriptor 的基础 capability contract 仍有助于导入、Source Settings 和本地 refresh，不应因平台专属 Service 而一并删掉。

## 20. 分阶段最小实施顺序

这是审计建议，不是已执行计划：

### 阶段 0：先收紧已有配置与生命周期契约

- 决定 account Source disabled 的确切行为，更新 contract / test cases。
- 让 SourceSettings configuration 真正影响对应 adapter，或移除无效可编辑字段。
- 序列化不同 Source 的全量快照构建和发布。
- 每次 Catalog 查询使用单一 Registry snapshot。
- 使用 Fake Provider/transport 覆盖配置作用、两个 Source 开关组合、并发更新交错和本地路径可用性。

### 阶段 1：抽出平台 Service

- 新建/整理 Bangumi Service 的 typed public lookup、community read 和 account adapter 组合。
- 让现存 BangumiLookup / AccountConnector 成为它复用的 Provider client，不重写协议处理。
- 不把账户授权/收藏同步挂到 MCP 上；Business API 继续用 AccountSyncService。
- 不创建跨平台万能 Search / Review 接口。

### 阶段 2：分离 Agent 工具面

- Bangumi MCP 暴露平台原生查询/评论能力，走 Bangumi Service 与 Provider transport。
- Media MCP 保留本地 Catalog、Library、Progress、relations、broadcast、history reads。
- media_search 改成 local-only；Host composition 独立装配平台 MCP tools。
- 在 execution 时仍校验 Source 当前开关，不能依赖 Run 初始工具列表作权限判断。

### 阶段 3：迁移 UI 兼容入口

- 保持 Collections 本地搜索、详情和本地业务 API。
- 给平台候选另建 Business API 或 web query client，不由前端直连 Bangumi。
- 保留外部候选 → collectCandidate → 受权 materialization → local Library 流程。
- DataSource 页面仍使用后端注册结果；为新增平台使用通用 schema 表单或能力专属页面，MCP 管理继续独立。

### 阶段 4：按需求接 TMDB

- 先完成 Level 1 搜索和独立 TMDB MCP；不改 Core、不建设 global federated search。
- 只有在批准导入产品行为时才做 Level 2。
- 只有验证平台账户能力和授权政策后才做 Level 3；复用账户/merge骨架但使用专属转换契约。

## 21. 验收建议与本轮验证状态

本轮不执行测试。以下是与静态发现直接关联的既有测试和建议验收方向：

- Provider 注册和来源路由：tests/backend/contracts/test_provider_registry_sources.py、tests/backend/integration/test_catalog_routing.py。
- Source 设置、schema、CAS 和 restart：tests/backend/integration/test_source_settings_management.py、test_source_settings_migrations.py、test_provider_api_source_settings.py。
- Public/Account 分离、credential、OAuth、Source gate：tests/backend/integration/test_bangumi_source_split.py、tests/backend/security/test_bangumi_readonly.py、tests/backend/integration/test_account_credentials.py。
- 候选物化、身份去重与本地业务：tests/backend/integration/test_media_data_architecture_e2e.py、test_media_collection.py。
- 收藏分页恢复和 merge 冲突：tests/backend/integration/test_collection_sync_resume.py、test_sync_recovery.py、test_sync_conflicts.py、test_media_merge.py。
- Media MCP 与 dynamic MCP：tests/backend/integration/test_mcp_production_path.py、test_mcp_catalog_service.py、test_mcp_dynamic_agent_flow.py、tests/backend/contracts/test_internal_mcp_identity.py。
- 依赖边界：tests/backend/architecture/test_dependencies.py、tests/harness/architecture/test_core_dependencies.py。
- 前端接口契约：frontend/src/services/v2/business.test.ts、frontend/src/features/Integrations/* tests、frontend/src/app/collections/page.test.tsx。

推荐新增/扩充的关键验收场景：Source setting base_url/config 驱动 fake transport；不同 Source 同时更新的交错调度；public 与 account 两种开关组合分别验证请求；同一次 Catalog search 在 Source publish 中途仍使用单一版本；禁用所有外部 Source 后本地 catalog/library/progress/relations/broadcast 仍可用；迁移 media_search 后 UI 可继续把 Bangumi candidate 加入本地收藏；Native/新 MCP 输出中不出现 token 或私人 provider payload。测试结果必须按实际 backend/.venv 的 uv locked 环境门禁记录，本轮没有 PASS/FAIL。

## 22. 未验证事项和不确定性

- ToolCatalogSnapshot 哈希、18 entries、内部 Media MCP 配置与第三方动态工具为 0 来自用户提供内容；本轮没有访问 .env.local、数据库、Run Journal 或脚本执行结果。
- 历史报告 docs/reports/data-source-independence-architecture-audit.md、docs/reports/catalog-provider-library-architecture-audit.md 和 docs/reports/2026-11-25-bangumi-public-account-source-split-report.md 是时间点材料。报告中记载的历史测试数量、容器情况和运行结果均未在本轮复验。
- 没有对实际部署网络、PostgreSQL 实例、OAuth 应用、外部 API rate limit、浏览器视觉布局或生产日志脱敏做验证。
- 没有读取旧 worktree 源码；审计以当前 Reconstruction Worktree 的代码与规范为准。
- 全仓 import-cycle 算法和前端浏览器回归未运行。未证明不存在所有可能的循环或 UI 运行时问题。
- account Source 禁用是否意味着阻止当前账户 API 读需要产品/Contract 明确；当前代码事实和 public/account 测试覆盖方向已列明。
- 不据此认定未来 TMDB 账户同步能力存在；Level 3 仅条件性推演。

## 23. 最终问题逐项回答（A1–A12）

1. **距离统一 Source Provider 访问架构还有多远？** 主业务查询、账户读取、Archive 生命周期已受管；仍有两个 Native Bangumi 公共访问直连，以及一个面向用户/Agent 的跨 Source Catalog 查询面。属于已有基础上的边界迁移与一致性修复，不是从零重建。
2. **是否已有可复用的数据源基础设施？** 有：Provider/Source contracts、对象型 Registry、应用级 Source Settings、账户 credential store、统一 Bangumi transport、Archive Dataset lifecycle、Sync/merge 骨架。
3. **哪些第一方路径绕过受管 Source client？** Native bangumi.api 与 bangumi.reviews 各自自建 HTTP Client；二者仍有固定目标、Source gate、只读 allowlist/解析界限。本地前端没有直接平台 HTTP。
4. **当前多少套重复 Bangumi 数据访问实现？** 按媒体数据 adapter 计四条：BangumiLookup、BangumiAccountConnector、BangumiApiAdapter、BangumiReviewsAdapter。前两条共享受管 HTTP transport；后两条是工具侧独立请求。OAuth 是单独授权流，Archive 是本地索引，不算重复公网搜索 Client。
5. **Media MCP 能安全收缩为本地媒体业务入口吗？** 能。9 个工具是本地媒体/个人数据读取，media_search 是唯一联合外查能力；拆分后保持其余工具和 Business API。
6. **Bangumi 查询能否成为独立 Bangumi MCP？** 能。Bangumi native tools 和 Provider 已提供迁移基础；增加 Bangumi Service/独立 MCP 组合，不要求 Core 认识 Bangumi。账号同步仍留 Business API/Source 层。
7. **CatalogService 哪些保留、哪些迁移？** 保留本地搜索/详情、身份映射、来源字段决议、物化入口及本地 refresh 业务校验；迁移面向用户/Agent 的平台原生联合检索和社区查询。
8. **本地收藏同步能否完全脱离 Bangumi MCP？** 能，而且当前已独立：AccountSyncService 直接使用 AccountConnector；不依赖 MCP。远程写入未实现。
9. **禁用所有外部 Source 后本地业务能否继续？** 本地 media、library、progress、calendar 等查询/写入不需要在线 Provider。catalog search 应确保 local path 不把 Provider disabled 当整体错误；已有 test_catalog_routing.py 覆盖 disabled Provider 不阻塞本地 library。该行为本轮未执行复验。
10. **本地媒体身份能否支持多个数据源？** 能。local media_id 与 provider/entity_type/external_id 分开；external identity 唯一映射到 media_id；不同 source 的值另按 source_id 保留。
11. **TMDB 是否需修改大量既有模块？** 不需 Core/Bangumi 或 identity Schema 重写。当前已存在 TMDB lookup/register；仍需显式启用接线、Source configuration/credential、TMDB Service/MCP、测试和需要时的前端界面。导入和账户层按能力逐级添加。
12. **是否有必须优先解决的安全、并发或数据一致性问题？** P1 是 Source config no-op、不同 Source publish race、account disabled 语义；另需在拆分搜索前保障 Media MCP 与 UI 的结果兼容。未发现 Critical 数据泄露/跨用户污染证据。
13. **是否需要数据库迁移？** 当前目标拆分和 TMDB search/import 初期不需要：Source settings、source provenance、external refs、account binding/snapshot/sync/merge 已有结构。只有未来平台特有账户字段/同步模型无法由现有 typed payload 表达时，再提最小 migration ADR。
14. **是否需要修改 Agent Core？** 不需要。Core 已提供通用 Tool/Capability/Policy/MCP host contracts；平台工具由 Host/MCP adapter 组合。
15. **哪些工作应完整保留？** Provider/Source 契约与 Registry、AccountCredentialStore、Bangumi typed clients、Archive Dataset、stable media ID/external refs/provenance、物化、个人事件、Sync cursor/merge confirmation、生产 Media MCP remote business boundary、Core 通用执行机制。
16. **实现目标架构的最小改造路径是什么？** 先修 Source configuration、并发发布与账户关闭语义，再将 Bangumi native queries 收到平台 Service/MCP，将 media_search 收缩为本地搜索，最后按兼容路径迁移 Collections 候选查询。TMDB 等新平台随后只实现自身 typed Service/Provider/MCP；不改 Core、不重建媒体数据库或 MCP Registry。

---

**审计结论：** 当前实现已经具备目标架构所需的大部分 Provider、数据身份、凭据、导入和同步基础。应完整复用这些代码；主要改造是把平台专属 Agent 查询和跨平台查询面从 Media MCP / CatalogService 拆开，并先保证 Source settings 的操作确实控制到运行时 Provider。
