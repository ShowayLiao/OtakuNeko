# OtakuNeko Catalog / Provider / Personal Library 数据架构审计

- 审计日期：2026-11-22
- 仓库/分支：`OtakuNeko-Rebuild`，`refactor/unified-tool-registration`（HEAD `186104570cc75b243caaae22bb7be3b7d24dc728`）
- 审计方式：**只读静态审计**，阅读源码、数据库迁移、测试源码与文档；**未运行** pytest / 脚本 / 数据库 / 网络，**未修改**任何业务代码、迁移或设计文件，**未执行**任何数据写入或外部调用。
- 证据约定：`path:line` 相对仓库根；本文所有判断以**当前实现代码**为准，`docs/adr`、`docs/contracts`、`docs/reports` 只作为设计意图补充，不作为已实现证据。
- 结论状态标签：
  - ✅ **已实现**：有当前源码/迁移证据且存在可达调用路径（或明确的产品级路径）。
  - 🟡 **部分实现**：类型、表结构、服务方法或测试存在，但产品链路缺失、语义不完整或行为与目标不一致。
  - ❌ **未实现**：无实现代码，或仅有接口/文档/空表。
  - ❓ **无法确认**：需要真实运行、真实账号、数据库样本或外部 API 才能判定（见 §10）。
- 支撑材料：5 份域级证据笔记（`docs/reports/_audit/a-b-provider-catalog.md`、`c-g-materialization-freshness.md`、`d-collection-sync.md`、`e-f-personal-library-agent.md`、`h-database-migrations.md`），本报告是对它们的交叉核对与综合；结论冲突时以本报告引用的源码为准。

> 重要前提：用户给出的 8 条业务目标是**目标架构**，不是现状。本报告识别的是"现有实现—现存缺陷—可复用能力—目标架构"之间的差距。

---

## 1. 执行摘要

1. **Provider 与"数据源"未分离。** 当前只有 Provider（身份+能力+访问方式打包在 `ProviderRegistration` 中），**不存在独立 Source 概念**：`ProviderConfig` 把在线参数（`base_url/api_key/access_token`）与离线数据路径（`archive_paths`）混在同一配置对象，`ProviderDescriptor`/`media_external_refs`/`media_source_values` 的键都只到 `provider` 粒度（`provider_registry.py:17-26`；`provider_contracts.py:53-71`；`0002_catalog.sql:21-45`）。Bangumi 在线 API 与 Archive 因此共享同一个 `provider="bangumi"` 命名空间，**无法区分来源、无法并存、无法分别设置新鲜度/优先级**。
2. **Provider 注册是硬编码静态表。** `build_registry` 只识别 `bangumi/tmdb/openlibrary` 三种 Provider，新增 Provider 必须改中央字典与组合根；TMDB/OpenLibrary 虽有注册实现，但生产配置无启用入口；豆瓣或任意离线数据集没有扩展位（`provider_registry.py:116-144`；`composition.py:108-115`）。
3. **搜索是明确的"本地优先 = 剩余配额填充"，而不是召回策略或一致性策略。** `CatalogService.search` 先无条件查本地 SQL（用满 `limit/offset`），仅当 `slots = limit - 本地条数 > 0` 才并发查询远程；**本地结果填满 `limit` 时完全不会调用远程，且响应 `partial=False`、`providers=()`，没有任何"远程未查询"提示**（`catalog.py:362-579`，关键分支 `522-551`）。没有 `auto/local_preferred/online_preferred/offline_only` 策略参数，没有 `local_only/force_online/fresh/source` 参数，也没有 TTL/缓存层（`StoragePolicy.cache_ttl_seconds` 无消费者）。
4. **搜索全程只读、绝不物化；但"候选 → 物化 → 收藏"没有产品通路。** `search` 只读取本地表并构造 `MediaCandidate`，无任何写库；HTTP/MCP 均无 materialize/link/refresh/import 路由；`library.add` 要求 `media_id` 已存在（不存在直接 `not_found`）（`catalog.py:522-551,568-579`；`http_api.py:838-861`；`library.py:253-255`）。**当前唯一产品可达的 Media 创建路径是"私有 local Media + 收藏"（`library.py:146-216`），它没有外部身份，后续无法与在线/Archive 身份对齐。**
5. **生产身份拿不到 `catalog.maintain`。** `USER_SCOPES` 不含 `catalog.maintain`；用户会话与委托授权的有效 scope 都只能取自 `USER_SCOPES`（`contracts.py:202-236`；`identity.py:206,218,393`）。而所有 public Media 创建/刷新/链接入口（`import_entities`/`ensure_external_entity`/`refresh_media`/`link_external_ref`）全部 `require catalog.maintain`（`catalog.py:648-681,683-707,709-736,738-818`）。结论：**标准生产身份无法调用任何物化/导入入口**；现有调用者只有测试与 `backend/scripts/catalog_smoke.py`（伪造 scope）。
6. **Archive 功能整体不可达（不是"没做完"，而是"没有接线"）。** 导入实现（staging → 单事务 persist → supersede/active）是存在的，但唯一调用方是 smoke 脚本；生产组合根从不注入 `archive_paths`（`composition.py:108-115`；`providers/bangumi/registration.py:50-70`）；无 HTTP/MCP/Worker 导入路由。同时 `BANGUMI_DESCRIPTOR.media_types` 只声明 `anime/manga/book/tv`，而 Archive 映射会产生 `music/game/other`（`archive.py:30-36,206-210`），`normalize_provider_entity` 在事务前硬校验（`provider_contracts.py:257-293`）→ **真实完整 Archive 导入可能在 normalize 阶段整批失败**（❓需真实数据验证，见 §10）。
7. **Bangumi 收藏全量同步：快照/预览/确认/提交框架已实现，但"首次导入"端到端断裂。** 真实链路是 `create_remote_snapshot → MediaMergeService.create_preview → save_selection → issue_confirmation(TTL 5 分钟/一次性) → commit`（per-item 独立事务、可 partial、幂等与 stale 校验较完整）；旧的 `import_collection/plan_sync/apply_remote_changes/resolve_conflict/push_fields/query_operation` 全部是 `retired` 桩（`account_sync.py:433-616,618-633,655-673`；`media_merge.py:249-1092`）。**但快照从不创建/补齐 Media**：`resolved_media_id` 只通过 `find_by_external_ref` 命中已有映射填充，未命中留空（`account_sync.py:585-606`）；preview 对无映射条目只允许 `skip`（`media_merge.py:249-485` 的 `mapping_missing`）。因此**全新账号（本地无 Catalog）首次同步时所有条目都是 `mapping_missing`，提交 0 条，端到端不可用**（测试中的成功用例依赖 test-only `import_public` 先物化 Media）。这是本审计最重要的 P0 之一。
8. **收藏字段覆盖不完整（按现有代码，部分字段"不可用"）。** 持久化到本地的主要是：Bangumi Subject ID（`remote_snapshot_items.external_id` + `media_external_refs`）、收藏状态、个人评分、个人评论、观看进度（episode/volume）、远端更新时间（`remote_version`/`remote_updated_at`）、本轮快照时间（`observed_at`）、来源账户身份（`account_bindings.external_account_id`）与绑定关系。**个人标签（tags）、收藏创建时间、private 标记、作品元数据未读取**（connector 只消费 `status/rating/notes/episode_progress/volume_progress/updated_at`，其余字段在 `_normalized_remote_fields` 被丢弃；`account_sync.py:145-168`；`providers/bangumi/account_connector.py`）；merge 的 `LIBRARY_FIELDS` 也只有 `status/rating/notes`（`media_merge.py:1-40`）。字段级"来源更新时间"列普遍为 NULL（所有 Provider/Importer 不赋 `source_updated_at`）。
9. **本地与远程差异处理：不存在静默覆盖，方向由用户选择——这一点设计已落地。** `merge_previews/merge_preview_fields` 保存字段级 `local/remote/baseline/override` 与 11 种 `classification`（`equal/remote_changed/local_changed/both_changed/no_baseline/unsupported/local_only/remote_only/mapping_missing/remote_missing/partial_unknown`）及 `permitted_choices`；用户选择 `keep_local/use_remote/skip`，确认后提交；`merge_decisions` 逐字段记录决策与 before/after revision；确认是一次性的、过期是 5 分钟、请求幂等（`0004_media_merge.sql:97-231`；`media_merge.py:249-1092`）。**但**：远程"取消收藏"只能 `skip`，不能删除/取消本地收藏；`mapping_missing` 只能 skip；`failed` receipt 不会在同一 operation 内重试；`merge_decisions` 没有任何读取 API。
10. **Personal Library 的"当前状态"模型完整且干净。** `library_items` 一媒体一行（`UNIQUE(tenant,owner,media)`）+ `revision` 乐观锁 + `status/rating/notes/source/custom_title`；标签多对多；`progress_records`（payload+revision+last_source）与 `progress_unit_states`（逐 episode/volume/chapter）；`media_plans`/`calendar_entries`/`consumption_activities` 均已实现并接入 HTTP（`0001_business_core.sql:127-238`；`library.py`、`progress.py`、`calendar.py`；`http_api.py:825-966,1119-1138`）。删除收藏只删 library 行（标签级联、Media 保留、进度/活动残留）；Catalog 写路径不触碰个人表，`custom_title` 有测试证明不被刷新覆盖。
11. **没有任何业务历史。** 全库没有 `collection_events/rating_history/watch_status_history/personal_activity_events/audit_log/业务 outbox`；收藏/评分/状态更新是**原地覆盖**（`repositories.py:407-435`），评分 8→10 只能查到当前 10，查不到旧值与两次时间。唯一字段级审计 `merge_decisions` 只覆盖 merge 提交路径、字段集有限且**无查询接口**；`consumption_activities` 是无 old/new 的通用行为流水，不等于收藏/评分状态史；Personal 域 `*_versions/evidence` 是会话记忆历史，不是业务历史（`0004_media_merge.sql:211-231`；`ingestion.py:50,80`）。
12. **Interest Engine 不存在；Personal Memory 基础设施存在但与 Personal Library 完全未连接。** 源码无 Interest Engine 模块（只有 `interest_hypothesis` 记忆类型与其校验，`types.py:113-125`；`memory.py:82-110`）；Personal 证据的唯一数据源是**会话 transcript outbox**（`source_clients.py` 只有 `TranscriptSourceClient`/`TranscriptOutboxClient`，业务事件被显式拒绝：`ingestion.py:80`）；browser Agent 默认装配 `memory_reader=None`、能力集无 personal/业务工具，业务只读 MCP 工具仅在配置 `mcp_internal_url`+secret 时追加（`browser_agent.py:81-90,146-148,338-342,362-375`）。
13. **场景 E（Agent 分析最近两年收藏）今天只能做"当前快照"级分析。** 数据层可用 SQL 拼出 `library_items + library_tags + media_items/media_titles` 的当前快照，但受支持接口：`library_list` 无时间/tag/评分过滤、`limit≤20`、不含 `notes`；`progress_get` 只能单媒体；无 `since/until`、无批量进度、无历史。`created_at` 语义不一致（legacy import 沿用旧 `updated_at`），"最近两年"只能近似（`importer.py:1009,1033`；`definitions.py:153-189`；`mcp/catalog.py:285-350`）。
14. **新鲜度/版本治理几乎空白。** `catalog_imports` 有 per-provider 的 `snapshot_version/checksum/status`（一 active），但版本信息不绑定到 media/字段，无安装/激活/回滚 API；无 TTL、无字段过期、无按需刷新（`refresh_media` 不可达且只刷新 `refs[0]`）、无 stale-while-revalidate、API 失败无 Archive/本地旧数据回退；`media_source_values`/`media_titles`/`media_ratings` 全部**无条件 upsert**，旧 Archive 重导可回退较新 API 值且 `fetched_at` 被重写为导入时间（`catalog_repository.py:177-298`；`provider_contracts.py:44-45`）。
15. **双库结构基本同构，但有 14 处已知差异与迁移风险。** SQLite 12 个迁移 / PostgreSQL 11 个（personal 域编号偏移 1；SQLite 独有 `0007_catalog_recent_search` 提供 FTS5 `media_title_search`，PostgreSQL 无对应对象，靠 `pg_trgm`）；SQLite 用整表重建扩枚举，PG 用 `DROP/ADD CONSTRAINT`；`database.py` 仅单连接单事务、无 savepoint/重试；`idempotency_records` 无 `expires_at/lease`（崩溃留 `in_progress` 会永久阻塞同 key 重试）。全库 61 张业务表，**0 张 provider/source 注册表**，Provider 只是裸 TEXT（`h-database-migrations.md` §2/§5/§6）。

---

## 2. 现有架构图

### 2.1 组件与真实调用关系

图例：实线 = 当前代码中真实存在的调用；虚线 = 仅类型/方法/表存在但**无产品调用路径**（测试/脚本/未接线）。

```mermaid
flowchart TD
  subgraph ENTRY["入口层（backend/src/otakuneko_backend）"]
    HTTP["HTTP API<br/>http_api.py<br/>catalog/library/progress/bindings/snapshots/merge"]
    MCP["MCP 只读工具<br/>mcp/tools.py（6 个）<br/>mcp/personal_memory.py（2 个）"]
    AGENT["Browser Agent 工具集<br/>bangumi_agent_tools.py<br/>(bangumi.api / bangumi.reviews，只读外部)"]
    BROWSER["browser_agent.py<br/>默认 memory_reader=None<br/>默认无业务/记忆工具"]
  end

  subgraph SVC["业务服务层（backend/src/otakuneko_services）"]
    CAT["CatalogService<br/>search / get_media / import_entities<br/>ensure_external_entity / refresh_media / link_external_ref"]
    LIB["LibraryService<br/>create_local_media / add / update / remove"]
    PROG["ProgressService"]
    CAL["Calendar/Activity Service"]
    SYNC["AccountSyncService<br/>bindings + create_remote_snapshot<br/>（7 个同步方法已 retired）"]
    MERGE["MediaMergeService<br/>create_preview / save_selection<br/>issue_confirmation / commit"]
    IDENT["IdentityService / 授权"]
  end

  subgraph INFRA["Infrastructure / Provider"]
    REG["ProviderRegistry<br/>静态 build_registry：bangumi/tmdb/openlibrary"]
    LOOK["BangumiLookup（在线 API）"]
    ARCH["BangumiArchiveImporter（离线文件）"]
    CONN["BangumiAccountConnector（收藏分页）"]
    PREPO["CatalogRepository"]
    SREPO["AccountSyncRepository"]
    MREPO["MediaMergeRepository"]
    LREPO["Library/Progress/... Repository"]
    DBL[("SQLite / PostgreSQL<br/>单连接单事务")]
  end

  subgraph PERSONAL["Personal / Harness 域"]
    PMEM["PersonalMemoryService<br/>L1 记忆/证据/版本/回执"]
    PRET["PersonalRetrievalService<br/>search / expand"]
    PING["EvidenceIngestionService<br/>仅消费会话事件"]
    PROJ["L0 内存投影"]
    OUTBOX[("session transcript outbox")]
  end

  HTTP --> CAT
  HTTP --> LIB
  HTTP --> PROG
  HTTP --> CAL
  HTTP --> SYNC
  HTTP --> MERGE
  HTTP --> IDENT
  MCP --> CAT
  MCP --> LIB
  MCP --> PROG
  MCP --> PRET
  AGENT -.->|外部 HTTP 只读| LOOK
  BROWSER --> AGENT
  BROWSER -.->|配置 mcp_internal_url 时| MCP

  CAT --> REG
  REG --> LOOK
  REG --> ARCH
  REG --> CONN
  CAT --> PREPO
  CAT --> LOOK
  CAT -.-> ARCH
  SYNC --> CONN
  SYNC --> SREPO
  SYNC -.->|retired 方法| MERGE
  MERGE --> MREPO
  MERGE --> LREPO
  LIB --> LREPO
  PROG --> LREPO
  CAL --> LREPO

  PREPO --> DBL
  SREPO --> DBL
  MREPO --> DBL
  LREPO --> DBL

  PING --> OUTBOX
  PING --> PMEM
  PMEM --> PROJ
  PRET --> PROJ
  PERSONAL -.->|不存在业务 SourceRef 桥接| DBL

  CAT -.->|无产品调用者：import/ensure/refresh/link| CAT
  ARCH -.->|仅 scripts/catalog_smoke.py 调用 import_entities| CAT
  DBL -.->|无 Interest Engine / 无业务 outbox / 无独立 Archive 索引| PERSONAL
```

关键事实：
- **HTTP API 是唯一的产品写入入口**（library/progress/bindings/snapshots/merge）；`CatalogService` 在产品中只被**只读**调用（`search/get_media/resolve_external_ref/list_source_airings`），其所有写方法无 HTTP/MCP 路由（`http_api.py:1327-1395`；`mcp/tools.py` 仅 6 个只读工具）。
- **`AccountSyncService` 与 `MediaMergeService` 是两段解耦流程**：前者只负责"绑定 + 拉取远端快照"，后者只负责"快照字段 → 预览 → 选择 → 确认 → 提交到本地 Library"；两者通过 `snapshot_id`/`merge_previews` 表连接，**没有自动同步服务**。
- **Personal 域与本仓库业务库没有代码级连接**：`otakuneko_personal`/`otakuneko_personal_infrastructure` 源码没有任何 library/media/collection/rating 引用；唯一证据源是 session transcript（`source_clients.py`；`ingestion.py:50,80`）。
- `BROWSER` 的 `memory_reader` 与业务工具是**条件装配**：默认关闭（`browser_agent.py:81-90,146-148,338-342,362-375`）。

### 2.2 真实实现 / 仅设计存在对照

| 模块/概念 | 状态 | 证据 |
|---|---|---|
| HTTP API（catalog/library/progress/calendar/bindings/snapshots/merge） | ✅ 真实 | `http_api.py:1327-1395` |
| MCP 只读工具（6 业务 + 2 记忆） | ✅ 真实（注册） | `mcp/tools.py`；`mcp/personal_memory.py` |
| Browser Agent 默认能力（bangumi 只读 + session 检索 + host 工具） | ✅ 真实 | `browser_agent.py:81-90` |
| Browser Agent 记忆读取 / 业务工具 | 🟡 条件装配，默认关闭 | `browser_agent.py:146-148,338-342,362-375` |
| CatalogService 查询链（search/get_media） | ✅ 真实 | `catalog.py:362-622` |
| CatalogService 物化/导入/刷新/外部链接 | 🟡 代码存在但无产品调用者（需 `catalog.maintain`） | `catalog.py:648-818`；`contracts.py:202-236` |
| ProviderRegistry 静态注册（3 provider） | ✅ 真实 | `provider_registry.py:116-144` |
| 独立 Source 概念（SourceDescriptor/SourceRegistry/source_id） | ❌ 不存在 | 全仓 grep 无命中；`0002_catalog.sql` 键只到 provider |
| Bangumi 在线 API Lookup | ✅ 真实 | `providers/bangumi/lookup.py` |
| Bangumi Archive Importer | 🟡 实现存在，产品不可达 | `providers/bangumi/archive.py`；`composition.py:108-115`；`scripts/catalog_smoke.py:93-100` |
| Bangumi 收藏分页 Connector | ✅ 真实 | `providers/bangumi/account_connector.py` |
| 收藏绑定 + 远端快照 | ✅ 真实 | `account_sync.py:433-633`；`http_api.py:1164-1226` |
| 远程→本地收藏"同步应用"（旧 plan/apply/push/reconcile） | ❌ retired 桩 | `account_sync.py:655-673` |
| 快照差异 → 预览 → 用户选择 → 确认 → 提交（merge） | ✅ 真实（本仓库唯一"远程数据落本地"的产品路径） | `media_merge.py:249-1092`；`http_api.py:1227-1330` |
| Media 目录实体合并（lifecycle='merged'） | ❌ 无写入者/无 API | 仅 `catalog.py:581-598` 读取；全仓无写入 |
| Archive 独立只读索引 / 数据集安装回滚 | ❌ 不存在 | 导入直接写 `media_items/media_titles/...`（`catalog.py:781-793,913-1113`） |
| 数据新鲜度/TTL/字段过期/SWR | ❌ 不存在（`StoragePolicy.cache_ttl_seconds` 无消费者） | `provider_contracts.py:44-45` |
| 业务历史（rating/status/进度变化事件） | ❌ 不存在 | `0001-0012` 无相关表；`repositories.py:407-435` 原地覆盖 |
| 业务事件 outbox / 后台画像触发 | ❌ 不存在 | 业务服务只写业务表+幂等回执 |
| Personal Memory（L1 记忆/证据/版本/投影/检索） | ✅ 真实（仅会话证据源） | `0008_personal_memory.sql`；`otakuneko_personal/*` |
| Interest Engine / 用户兴趣分析服务 | ❌ 不存在（只有 `interest_hypothesis` 记忆类型） | `types.py:113-125`；`memory.py:82-110` |
| Personal Library → Interest Evidence 桥接 | ❌ 不存在 | `otakuneko_personal` 无业务库引用；`ingestion.py:80` 拒绝业务事件 |

---

## 3. 当前数据流

### 3.1 搜索数据流（HTTP / MCP → CatalogService → 本地 SQL + 在线 Provider）

```mermaid
sequenceDiagram
  autonumber
  participant C as Client / Agent
  participant H as HTTP catalog_search<br/>http_api.py:779-797
  participant M as MCP media_search<br/>mcp/tools.py / mcp/catalog.py
  participant S as CatalogService.search<br/>catalog.py:362-579
  participant R as ProviderRegistry
  participant DB as SQLite/PG（只读事务）
  participant P as BangumiLookup（在线 API）

  C->>H: GET /api/v2/catalog/search?...（providers/languages/limit≤50/cursor）
  C->>M: media_search（仅 query/media_types/limit≤20/cursor）
  H->>S: search(context, CatalogSearchRequest)
  M->>S: search(...)
  S->>S: 校验 query/limit/providers；解码 cursor(offset+每 provider cursor+turn)
  S->>DB: search_local(limit=request.limit, offset=offset)<br/>（lifecycle='active' + 可见性 + 类型/语言过滤，按 updated_at DESC）
  DB-->>S: 本地 MediaSummary 行（可能 0..limit）
  alt slots = limit - len(local) > 0
    S->>R: select(media_types/entity_kinds/language/provider_ids)
    R-->>S: enabled provider 列表（最多 MAX_PROVIDERS）
    S->>P: 并发 lookup.search(page size=配额, cursor=上页 cursor)<br/>asyncio.wait_for(总 deadline 3s)
    P-->>S: ProviderSearchPage(items,next_cursor,partial,fetched_at)
    S->>DB: 逐 item find_by_external_ref（新只读事务）
    DB-->>S: 命中 → confirmed（按 media_id 去重）；未命中 → MediaCandidate
  else slots == 0
    Note over S: 不调用任何远程 Provider；providers=()；partial=False
  end
  S->>S: confirmed 按标题 casefold；candidates 按 -score,provider,id；items=confirmed+candidates
  S-->>H: CatalogSearchResult(items, providers 状态, partial, fetched_at=now, next_cursor)
```

要点（对应任务 B）：
- **本地优先 = slot-filling**：本地查询无条件先跑并直接占用 `limit/offset`；远程只在剩余配额内被调用（`catalog.py:391-407,522-551`）。这是**成本/性能取向**，不是"结果召回"策略，也不是"一致性"策略。
- **本地满页会静默抑制远程**：`slots=0` 时 `partial=False`、`providers=()`，调用方无法得知"远程未被查询"（`catalog.py:451-475,551-579`）。
- **无策略/无新鲜度参数**：请求与 API 层没有 `local_only/force_online/fresh/provider/source` 策略字段；`providers` 只能限定 Provider，不能限定 Source；`cache_ttl_seconds` 无消费者，没有缓存/条件请求（`provider_contracts.py:44-45`）。
- **降级方式**：Provider 异常被转成 `ProviderStatus(kind)` 并置 `partial=True`，不抛错（超时/限流/不可用分别处理）；但**没有重试、没有预算、没有回退到本地旧数据或 Archive**。
- **结果类型**：本地命中是 `MediaSummary`（有稳定 `media_id`）；未命中是 `MediaCandidate`（只有 `provider/entity_type/external_id/title/...`，无 `fetched_at`、无来源获取时间、无 `media_id`）；两者混排但确认项在前、候选在后（`catalog.py:522-551`）。
- **去重与跨 Provider**：只按 `find_by_external_ref` 精确命中本地映射去重（`all(existing.media_id != summary.media_id)`）；**不识别跨 Provider 同一作品**，也不对候选去重；混合分页用"本地 offset + 每 provider cursor + turn"推进，本地写入会在页间造成漂移，跨页可能重复/遗漏（❓运行验证，见 §10）。

### 3.2 收藏同步数据流（绑定 → 快照 → 预览 → 选择 → 确认 → 提交）

```mermaid
sequenceDiagram
  autonumber
  participant U as 用户（HTTP）
  participant API as http_api.py
  participant SY as AccountSyncService
  participant CO as BangumiAccountConnector
  participant MM as MediaMergeService
  participant DB as SQLite/PG

  U->>API: POST /account-bindings（x-provider-credential）
  API->>SY: register_binding（凭据校验在事务外）
  SY->>CO: verify_credential(GET /v0/me)
  SY->>DB: account_bindings(status=active)

  U->>API: POST /account-bindings/{id}/snapshots（x-provider-credential）
  API->>SY: create_remote_snapshot(request_key)
  SY->>CO: read_collection_page(limit=50, offset=cursor)（每页先 GET /v0/me，N+1）
  CO-->>SY: entries(status/rating/notes/episode_progress/volume_progress/updated_at)
  SY->>DB: remote_snapshots + remote_snapshot_items<br/>（resolved_media_id 仅 find_by_external_ref 命中填充，否则 NULL）
  Note over SY,DB: 100 页/5000 条上限 → completeness=partial + remote_cursor；<br/>中途失败整次回滚、无部分快照、无 cursor 续传 API

  U->>API: POST /merge-previews {snapshot_id}
  API->>MM: create_preview
  MM->>DB: 读 snapshot/items、binding；逐条分类：<br/>mapping_missing(只能 skip) / remote_only(可创建) / 字段级 equal/remote_changed/...<br/>remote_missing/partial_unknown(远程删除/不完整，只能 skip)
  MM->>DB: merge_previews + merge_preview_fields（TTL 30min）

  U->>API: PUT /merge-previews/{id}/selections（keep_local/use_remote/skip）
  U->>API: POST /merge-previews/{id}/confirmations
  API->>MM: issue_confirmation（selection_digest + operation_key）
  MM->>DB: merge_confirmations（TTL 5min，一次性消费）
  Note over MM: 返回 confirmation_ref（Cache-Control: no-store）

  U->>API: POST /merge-previews/{id}/commit（x-merge-confirmation 头）
  API->>MM: commit
  MM->>DB: 阶段1：merge_operations + merge_item_receipts(pending)
  loop 每个 receipt（独立事务）
    MM->>DB: consume confirmation（首次原子更新）→ 校验 local_revision → _apply_item
    MM->>DB: library_items(source='merge') / progress_records(last_source='merge')<br/>/ merge_decisions（逐字段）
  end
  MM->>DB: 阶段3：汇总 status=completed/partial（允许部分成功）
```

要点（对应任务 D）：
- **D1（拉取完整性）**：offset/limit 分页，每页 50 条；最多 100 页/5000 条；超限即 `completeness=partial` 并保存 `remote_cursor`，但**没有任何 API 从 `remote_cursor` 续传**；`total` 只在单页边界做一致性校验，无全量对账；`deleted` 条目直接跳过且无 tombstone；**任一分页失败整次请求抛错，不落部分快照**（`account_sync.py:433-616`；`account_connector.py`）。
- **D2（字段覆盖）**：见下表。
- **D3（差异/冲突）**：**已实现"不静默覆盖、用户选择方向"**：preview 给出分类与允许选择，selection 由用户填写，confirmation 绑定 selection_digest 且一次性消费，commit 只应用 `use_remote`（否则 `keep_local`/`skip`）；`merge_decisions` 留下逐字段 before/after。**缺口**：远程删除无法取消本地收藏（只能 skip）；无 `sync_conflicts`（0003 表为死表，Service 未用）；baseline 来自"上一条 `merge_decisions`"而非 `sync_baselines` 表，首次 merge 无基线（`no_baseline`）；`failed` receipt 不重试；所有决策无查询 API。
- **D4（收藏 ↔ Media 契约）**：**当前被违反**。`external_collection_items`/`remote_snapshot_items` 与 `library_items` 之间没有"收藏必须对应本地 Media"的约束或补齐逻辑；快照只解析已有映射，未命中即 `mapping_missing`；`library_items.media_id` 有 FK 但插入前必须由产品其他路径先创建 Media，而该路径对人群不可达（§1-5）。

#### D2 字段覆盖表（当前实现，按代码真实行为）

| 字段 | 是否持久化 | 来源字段 / 归一化 | 数据表 |
|---|---|---|---|
| Bangumi Subject ID | ✅ | `subject_id`（或 `subject.id`）→ `ProviderEntityRef("bangumi","subject",id)` | `remote_snapshot_items.external_id`；命中映射后 `media_external_refs(external_id)` |
| 收藏状态 | ✅ | `type` 1..5 → `planned/completed/in_progress/on_hold/dropped`（`account_sync.py:27-34`） | `remote_snapshot_items.remote_fields_json`；提交后 `library_items.status` |
| 个人评分 | ✅ | `rate` 0..10（越界 → provider_invalid_response） | 同上；提交后 `library_items.rating` |
| 个人标签 | ❌ | connector 未读取（`readable_fields` 无 tags）；merge `LIBRARY_FIELDS` 也不含 tags | 无 |
| 个人评论 | ✅（作为 notes 文本） | `comment`（str ≤16384） | `remote_fields_json`；提交后 `library_items.notes` |
| 观看进度 | ✅ | `ep_status` → `episode_progress`；`vol_status` → `volume_progress`（非负 int） | `remote_fields_json`；提交后 `progress_records.payload_json`（per-item 事务） |
| 收藏创建时间 | ❌ | connector 未读取（API 即使返回也未消费） | 无 |
| 收藏更新时间 | ✅（不透明字符串） | `updated_at` → `remote_updated_at` + `remote_version` | `remote_snapshot_items.remote_version`、`remote_updated_at` |
| 远程快照时间 | ✅ | 本地生成 `observed_at`/`snapshot.observed_at` | `remote_snapshots.observed_at`、`remote_snapshot_items.observed_at` |
| 来源账户身份 | ✅ | `external_account_id` + binding | `account_bindings.external_account_id`、`remote_snapshots.external_account_id` |
| 作品元数据（标题/封面/简介/类型） | ❌ | 收藏 connector 不读取；快照不含 subject payload | 无（需另行走 Catalog 查询/物化） |

> 说明：表中"是否持久化"指**产品实际数据路径**；`remote_fields_json` 是原始远端字段快照（未落成个人状态前），commit 后落到 `library_items`/`progress_records` 才是"已提交"。

### 3.3 Candidate 物化数据流（"搜索 → 收藏"目标链路 vs 现状）

```mermaid
flowchart LR
  A["用户搜索<br/>CatalogService.search"] --> B{"本地已物化?"}
  B -->|是| C["MediaSummary(media_id)<br/>可直接 library.add"]
  B -->|否| D["MediaCandidate<br/>(provider,entity_type,external_id)"]
  D -.->|目标：materialize/ensure<br/>（无 HTTP/MCP 路由）| E["CatalogService.ensure_external_entity<br/>需 catalog.maintain（用户拿不到）"]
  E -.->|若可达| F["_persist_entity → media_items/media_titles/<br/>media_external_refs/media_source_values"]
  D -->|现状唯一可选| G["POST /library/media 创建私有 local Media<br/>（无 external ref）"]
  G --> H["library.add(library_items)"]
  D -.->|现状没有路径| I["library.add 要求 media_id 已存在<br/>→ not_found"]
  F -.->|脚本路径| J["import_entities（仅 catalog_smoke.py / tests）"]
```

- 搜索**不会**触发任何物化（只读事务 + 在线调用；`observed_at` 不更新）（`catalog.py:391-407,522-551,568-579`）。
- 目前用户若想收藏搜索结果，只能先创建"私有 local Media"（`POST /api/v2/library/media`）再收藏，**丢失外部身份与在线元数据**（`http_api.py:813-823`；`library.py:146-216`）。
- 不存在贯穿"候选 → 物化 → 收藏"的幂等键/操作 ID；`library.add` 自身有 `duplicate_library_item` 与 revision 检查，但未与物化组成一个原子操作（`library.py:253-264`）。

### 3.4 个人数据分析数据流（现状）

```mermaid
flowchart TD
  DB[("业务库 SQLite/PG")] --> L["library_items + library_tags + library_item_tags"]
  DB --> P["progress_records + progress_unit_states"]
  DB --> M["media_items + media_titles + media_external_refs"]
  L -.->|MCP library_list：仅配置 internal MCP 时装配<br/>limit≤20、无时间/tag 过滤、不含 notes| AG["Browser Agent"]
  P -.->|MCP progress_get：单媒体| AG
  M -.->|MCP media_get_detail/media_search| AG
  DB -.->|直连 SQL（无受支持 API）| ANY["外部分析"]
  OUT[("session transcript outbox")] --> ING["EvidenceIngestionService"]
  ING --> MEM["personal_evidence/personal_memories"]
  MEM --> RET["PersonalRetrievalService<br/>MCP personal_memory_search/expand"]
  RET -.->|默认未接入 browser Agent| AG
  L -.->|不存在桥接| MEM
  X["Interest Engine"] -.->|源码不存在| MEM
```

结论：**数据基础足以做"当前收藏快照 + 公共元数据"的本地分析**（Media ID 关联是当前最完整的一环，`mcp/catalog.py:285-305`；`definitions.py:86-152`），但**不足以支撑"长期画像/兴趣演化"**：没有历史、没有业务事件、没有业务证据 SourceRef、没有 Interest Engine 的消费方。

---

## 4. 数据库结构矩阵

### 4.1 表结构、约束与相关 Service

> SQLite 为准（PostgreSQL 同构，差异见 4.3）。仅列与本次目标相关的主表/关键表。

| 表 | 职责 | 主键 / 关键约束 | 相关 Service / 入口 | 缺失能力 |
|---|---|---|---|---|
| `media_items` | 公共/私有媒体实体 | PK `media_id`；`visibility public/private` CHECK；`lifecycle active/merged`；`merged_into_media_id` 自引用；`revision` | `_persist_entity`（脚本/测试）；`create_local_media`（产品可达） | 无实体合并写入者；无 dataset/source 维度 |
| `media_titles` | 标题 provenance | PK `media_title_id`；`UNIQUE(media_id,source,title_type,language,title)`；部分唯一 `one_primary WHERE is_primary=1`；SQLite FTS 同步 | `_persist_entity`；`preferred_title` | `source` 存的是 **provider id**，无 dataset/source 区分；tie-break 按 `updated_at DESC` |
| `media_external_refs` | 外部身份映射 | PK `(provider,entity_type,external_id)`；`media_id` FK；`observed_at`；`source_updated_at` | `find_by_external_ref`/`attach_external_ref`（catalog） | 外部身份唯一性只到 provider；`observed_at` 只在创建时写（非最近观测）；`source_updated_at` 恒 NULL |
| `media_source_values` | 字段级来源值 | PK `(media_id,provider,field_name)`；`value_json` json_valid；`fetched_at` NOT NULL；`source_updated_at` NULL；`completeness` | `upsert_source_value`（无条件覆盖） | 同 provider 只有一行 → Archive/API 不能并存；无版本比较；`fetched_at` 会被重写 |
| `media_ratings` | Provider 社区评分聚合 | PK `(media_id,provider)`；score/scale/vote_count；`fetched_at` | `upsert_rating` | 非个人评分；无来源/版本比较 |
| `media_images` | 图片 | PK `(media_id,provider,image_kind)` | `upsert_image` | 同上 |
| `broadcast_slots` | 播出信息 | 外部唯一 `(provider,external_slot_id)` | `_persist_airings` | 只增不删 |
| `media_relations` | 作品关系 | 外键 + 类型规则 | `_persist_relations` | 只增不删；跨 Provider 关系目标被 normalize 限制为同 provider |
| `catalog_imports` | Archive/导入批次 | PK `import_id`；`provider`；`snapshot_version/checksum/status`；**部分唯一 one_active per provider** | `import_entities`（脚本/测试） | 无安装/激活/回滚 API；版本不绑定 media/字段；无记录级结果表 |
| `catalog_import_staging` | 导入暂存 | PK `(import_id,record_kind,external_id)`；FK CASCADE | `import_entities` | 无清理；版本不落 staging |
| `library_items` | Personal Library 当前状态 | PK `library_item_id`；`UNIQUE(tenant_id,owner_id,media_id)`；`status` 枚举；`rating 0-10`；`notes ≤16384`；`source local/import/agent/merge`；`revision`；`custom_title` | `LibraryService.add/update/remove`；`MediaMergeService._apply_item` | 无历史；删除不清理进度/活动 |
| `library_tags` / `library_item_tags` | 个人标签（多对多） | `library_tags UNIQUE(tenant,owner,normalized_name)`；关联 PK + 双 FK CASCADE | `library.py` | 标签只本地；Bangumi tags 不导入 |
| `progress_records` | 进度当前值 | PK `progress_id`；`UNIQUE(tenant,owner,media,kind,unit_kind)`；`payload_json`；`last_source`（含 `sync` 死值） | `ProgressService`；merge `_apply_item` | 无历史；`sync` 从未被写入 |
| `progress_unit_states` | 逐单元状态 | PK `(tenant,owner,media,unit_kind,unit_media_id)`；状态枚举 | `ProgressService` | 同上 |
| `media_plans` / `calendar_entries` | 计划与日历 | 各自 revision/软删除语义 | `calendar.py` | 非观看历史 |
| `consumption_activities` | 通用消费流水 | PK `activity_id`；`UNIQUE(tenant,owner,request_key)`；`occurred_at/quantity/unit/source` | `calendar.py:1066-1142` | 无 old/new；不等于收藏/评分状态史 |
| `idempotency_records` | 写请求幂等回执 | 六元组 UNIQUE + `request_digest` | `begin/finish_idempotent_write` | 无 `expires_at/lease`；崩溃后 `in_progress` 永久阻塞 |
| `account_bindings` | 来源账户绑定 | PK `binding_id`；部分唯一 active per (tenant,owner,provider,account)；`status/revision` | `AccountSyncService.register_binding` | 无 Source 级配置/健康；凭据校验在事务外 |
| `remote_snapshots` | 远端收藏快照 | PK `snapshot_id`；`UNIQUE(binding_id,request_key)`；`content_digest`；`completeness`；`entry_count 0-5000`；`remote_cursor` | `create_remote_snapshot` | 无 cursor 续传 API；无列举/按时间查询 |
| `remote_snapshot_items` | 快照条目 | PK `snapshot_item_id`；`UNIQUE(snapshot,provider,entity_type,external_id)`；`resolved_media_id` 可空 | `create_remote_snapshot` | 不创建 Media；无作品元数据 |
| `merge_previews` | 差异预览 | PK `preview_id`；`snapshot_digest/preview_digest`；`status active/expired`；`expires_at`（30min） | `create_preview` | 无"远程删除→本地删除"选项 |
| `merge_preview_fields` | 字段级差异 | PK `preview_field_id`；`UNIQUE(preview,snapshot_item,field)`；11 值 `classification`；`permitted_choices_json`；local/remote/baseline/override | `create_preview`/`_field_for_remote` | baseline 来自上一条 `merge_decisions`，首次无基线 |
| `merge_selections` | 用户选择 | PK `selection_id`；`UNIQUE(preview,snapshot_item,field,request_key)`；`choice keep_local/use_remote/skip` | `save_selection` | 无批量撤销/默认策略 |
| `merge_confirmations` | 一次性确认 | PK `confirmation_id`；`confirmation_digest UNIQUE`；`expires_at`（5min）；`consumed_at/consumed_by_operation_id` | `issue_confirmation`/`commit` | 无签名/来源证明（依赖会话授权） |
| `merge_operations` | 提交操作 | PK `operation_id`；`UNIQUE(tenant,actor,subject,delegation,request_key)`；`status pending/completed/partial` | `commit` | 无取消/回滚；无自动重试 |
| `merge_item_receipts` | 逐条回执 | PK `item_receipt_id`；`UNIQUE(operation,snapshot_item)`；`status/error_code/result_revisions` | `commit` | `failed` 不回同一 operation 重试 |
| `merge_decisions` | 逐字段决策审计 | PK `decision_id`；`UNIQUE(operation,snapshot_item,field)`；old/new/baseline/revision/`occurred_at` | `_apply_item` | **无 HTTP/MCP 查询接口**；只覆盖 merge 路径 |
| `external_collection_items` | 远端收藏镜像 | PK `mirror_id`；`UNIQUE(binding,provider,entity,external)`；`mirror_status` | 仅 repository 定义 | **死表**：Service 层已退役、无调用 |
| `sync_baselines` | 同步基线 | PK；`UNIQUE(binding,media,field)` | 仅 repository 定义 | **死表**（baseline 实际来自 `merge_decisions`） |
| `sync_conflicts` | 冲突记录 | PK；部分唯一 one_open per (binding,media,field) | 仅 repository 定义 | **死表** |
| `sync_operations` | 同步操作队列 | PK；`UNIQUE(binding,op_key)` | 仅 repository 定义 | **死表** |
| `personal_*`（0008/0009/0011） | 个人记忆/证据/版本/游标/学习任务 | 见 `h-database-migrations.md` §7；`personal_evidence` 只接会话事件 | `PersonalMemoryService`/`EvidenceIngestionService`/`PersonalRetrievalService` | 无业务 SourceRef；0011 学习表无代码引用；0012 goals 空迁移 |
| `users`/`external_identities`/`auth_sessions`/`delegation_grants`/`user_profiles`/`provider_profile_snapshots`/`user_settings` | 身份与资料 | 见 `0001` | `IdentityService`/`UsersService` | `provider_profile_snapshots` 与收藏历史无关 |
| 字典表（media_types/entity_kinds/relation_types/progress_kinds） | 类型字典 | 种子数据 | migrate | 无 Source/Dataset 字典 |

**结论（H1）**：共 **61 张业务表**（SQLite 另含 3 张迁移期临时表与 1 张 FTS5 虚表）；Provider 只是裸 TEXT，**没有 Provider/Source 注册表**；source/priority/freshness/query policy 全在代码配置而非数据库。

### 4.2 事务边界与幂等

- `database.py` 只支持**单连接单事务**，无嵌套/savepoint/重试（`database.py:67-103`）。
- 三处多事务编排：
  1. `import_entities`：staging 事务 → persist 事务（全量）→ 失败标记事务；persist 全有或全无（`catalog.py:738-818`）。
  2. `register_binding`：网络校验在事务外，随后单事务写绑定（`account_sync.py:297-386`）。
  3. `merge.commit`：阶段1 建 operation/receipts；逐 item 独立事务；阶段3 汇总 partial/completed（`media_merge.py:812-1092`）。**允许部分成功**，靠 operation 幂等键 + receipt 状态重放。
- 幂等键：`idempotency_records`（六元组+digest）覆盖 library/progress/activity/merge preview create；`catalog_imports` 无导入幂等键；snapshot 用 `(binding_id,request_key)`；merge 用 `(tenant,actor,subject,delegation,request_key)`。
- **缺口**：`idempotency_records` 无 lease/expiry；`merge` 失败 receipt 不自动重试；snapshot 分页失败不幂等续传。

### 4.3 SQLite 与 PostgreSQL 差异（H3 摘要）

| 差异 | SQLite | PostgreSQL | 影响 |
|---|---|---|---|
| 迁移数量/编号 | 0001–0012（12 个，personal 域 0008–0012） | 0001–0011（11 个，personal 域 0007–0011） | 新迁移需双份维护且编号错位 |
| 全文检索 | `0007_catalog_recent_search`：FTS5 `media_title_search`（双写） | 无对应迁移；`pg_trgm` GIN 索引 | PG 搜索行为/性能不同；FTS 双写有漂移风险 |
| 枚举扩展 | `0004`/`0005` 整表重建（含数据迁移） | `DROP/ADD CONSTRAINT` | 重建顺序/失败恢复风险不同 |
| 类型系统 | TEXT/INTEGER/STRICT/`json_valid` | UUID/TIMESTAMPTZ/JSONB/BOOLEAN | 仓储层同构代码下的隐式转换风险 |
| 索引 | `media_items_recent_active` 等 | 缺少对应 recent 索引 | 本地搜索/分页性能差异 |
| 扩展依赖 | 无 | `CREATE EXTENSION … WITH SCHEMA public`（0006） | 需实例权限 |
| 迁移执行 | runner `split(";")` 逐条执行，**无整文件事务** | 同 | 中途失败会留下临时表/部分 DDL |

**迁移风险评估**：`media_id` 稳定、无实体合并写入者、迁移不重建 `media_items`/`library_items` 主键 → **现有收藏未被破坏的路径**；但重建式迁移 + 逐条执行 + 双库编号错位是后续改造的主要风险点（`h-database-migrations.md` §5/§6）。

---

## 5. 目标能力差距矩阵

| 能力 | 当前状态 | 代码证据 | 缺失部分 | 风险 |
|---|---|---|---|---|
| **多 Source** | ❌ 无 Source 概念（Provider+Adapter 二元） | `provider_registry.py:17-26,116-144`；`provider_contracts.py:53-71`；`0002_catalog.sql` 键只到 provider | Source 描述/注册/配置/启停/健康/健康检查；source_id 贯穿身份、标题、字段、导入批次、API | 新增离线数据集/第二在线源必须改 provider 中央字典并与其命名空间冲突 |
| **查询策略** | 🟡 仅"本地优先 slot-filling" | `catalog.py:362-579`（`slots=limit-len(local)`，本地满页不查远程；无策略字段） | `auto/local_preferred/online_preferred/offline_only`；`local_only/force_online/fresh`；策略进入请求、digest、cursor 与响应元数据 | 本地数据越多，远程召回越少且不可见；无法表达"必须最新" |
| **本地离线搜索** | 🟡 本地 SQL 搜索存在，但非独立离线索引 | `catalog_repository.py:380-460`（`lifecycle='active'` + 可见性 + LIKE/FTS，无相关性排序）；`0007_catalog_recent_search` | Archive 独立只读索引；相关性排序；`updated_at DESC` 之外的稳定排序 | Archive 物化进 `media_items` 后无法卸载/替换；离线可用性受 Provider 配置影响 |
| **新鲜度治理** | ❌ 声明有、行为无 | `provider_contracts.py:44-45`（`cache_ttl_seconds/max_retention_days` 无消费者）；`catalog_imports` 仅批次元数据 | TTL/过期判定、字段级 stale、按需刷新接线、SWR、失败回退（本地/Archive） | 旧数据/旧 Archive 可覆盖新数据且不可检测；`fetched_at` 被重写误导新鲜度 |
| **Media 按需物化** | ❌ 无产品通路 | `catalog.py:648-818` 全部需 `catalog.maintain`；`contracts.py:202-236`（USER_SCOPES 无该 scope）；HTTP/MCP 无 materialize 路由 | 可达的物化入口（候选→Media）、幂等/并发控制、最低物化标准、批量补齐 | 搜索→收藏链路断裂；全新账号无法导入收藏（P0） |
| **收藏全量同步** | 🟡 快照框架好，端到端断裂 | `account_sync.py:433-633`（分页/上限/partial/cursor）；`media_merge.py:249-1092`（预览/选择/确认/提交） | cursor 续传、total 对账、删除 tombstone、失败重试、首次导入的 Media 补齐 | 首次全量导入提交 0 条；>5000 条/partial 无法续传；远程删除不可操作 |
| **收藏状态持久化** | 🟡 当前状态完整，字段/历史不足 | `0001_business_core.sql:127-141`；`account_sync.py:145-168`；`media_merge.py:1-40` | tags/收藏 created_at/private/作品元数据；字段级来源时间；历史 | 分析维度缺失；评分/状态变化不可追溯 |
| **历史事件** | ❌ 无业务历史/无 outbox | `repositories.py:407-435`（原地覆盖）；`0004:211-231`（仅 merge_decisions）；`0001:223-238`（consumption_activities 非状态史） | 业务变更事件表/outbox、稳定事件 ID、occurred/recorded/source、增量游标、查询 API | Interest Engine 无法获得"变化事实"；merge 覆盖本地评分的旧值不可查 |
| **Personal Agent 数据接入** | 🟡 只读工具可装配，默认关闭；Personal 域未接业务库 | `browser_agent.py:81-90,146-148,362-375`；`definitions.py:153-189`；`mcp/catalog.py:285-350`；`ingestion.py:50,80` | 默认装配、批量/时间/标签查询、notes 外露、历史接口、业务证据 SourceRef、Interest Engine 消费方 | 场景 E 只能做当前快照近似分析；画像数据来源与业务库脱节 |

---

## 6. 问题优先级

> 只列与目标架构直接相关的问题。**不因"未实现"自动判 P0**：P0 仅限数据正确性、个人收藏完整性、身份稳定性。

### P0（影响数据正确性 / 收藏完整性 / 身份稳定）

1. **P0-1 首次全量收藏导入端到端不可用（D4 契约被违反）。**
   证据：`create_remote_snapshot` 只解析 `resolved_media_id`（`account_sync.py:585-606`），从不创建 Media；`create_preview` 对无映射条目只给 `mapping_missing`/`skip`（`media_merge.py:249-485`）；生产无 Catalog 导入/物化入口（§6 P0-2）；测试成功用例依赖 test-only `import_public` 先物化。
   影响：全新账号（本地 Catalog 为空）首次同步时**全部条目无法提交，提交 0 条**；用户目标"全部可访问收藏完整持久化"无法达成。这是当前最严重的业务正确性问题。
2. **P0-2 没有产品可达的 Media 物化入口，且权限模型阻止了它。**
   证据：所有创建/刷新/链接入口 require `catalog.maintain`（`catalog.py:648-736,738-818`）；`USER_SCOPES` 不含该 scope 且会话/委托只能取 `USER_SCOPES`（`contracts.py:202-236`；`identity.py:206,218,393`）；HTTP/MCP 无 import/ensure/refresh/link 路由（`http_api.py:1327-1395`；`mcp/tools.py`）；唯一调用者是 `scripts/catalog_smoke.py:93-100` 与测试。
   影响：场景 A（首次导入）与场景 C（收藏搜索结果）均断裂；Archive 功能整体不可达。
3. **P0-3 Bangumi API 与 Archive 共享同一身份/字段命名空间，旧来源可覆盖新来源且不可检测。**
   证据：同 `provider="bangumi"`、同 `entity_type/subject/id`（`archive.py:162-165`；`lookup.py:124-126,183-186`）；`media_source_values` PK 只有 `(media_id,provider,field)`（`0002:34-45`）；`upsert_source_value` 无条件覆盖（`catalog_repository.py:267-298`）；Provider 从不赋 `source_updated_at`（`provider_contracts.py:93-106`）。
   影响：一旦 Archive 启用，**旧 Archive 重导会把较新的 API 简介/标题/评分回退**，而 `fetched_at` 被改写为导入时间，看起来反而"更新"；未来多在线源（TMDB/豆瓣）同样无法并存与仲裁。*当前因 Archive 不可达而处于潜伏状态，一旦接线即升为现实数据正确性缺陷。*
4. **P0-4（候选，需运行验证）完整 Archive 导入在 normalize 阶段整批失败。**
   证据：`BANGUMI_DESCRIPTOR.media_types={anime,manga,book,tv}`（`registration.py:26-40`）不含 `music/game`，而 Archive 把 type 3/4 映射为 `music/game`、未知为 `other`（`archive.py:30-36,206-210`）；`normalize_provider_entity` 在事务前逐条硬校验（`provider_contracts.py:257-293`；`catalog.py:756-760`）。测试 fixture 只覆盖 type=2，真实 Archive 含 music/game 时**预期整批导入失败**。需真实 Archive 样本验证（§10）。

### P1（影响来源管理、查询策略、新鲜度与目标能力）

1. **P1-1 搜索策略单一且不可见**：本地满页静默抑制远程（`partial=False`、`providers=()`）；无 `auto/local_preferred/online_preferred/offline_only`、无 `local_only/force_online/fresh`；无策略进入 cursor/digest（`catalog.py:362-579`）。影响召回与"必须最新"语义。
2. **P1-2 新鲜度/TTL/SWR/回退全缺**：`StoragePolicy.cache_ttl_seconds/max_retention_days` 无消费者；无字段级过期；`refresh_media` 不可达且只刷新 `refs[0]`；Provider 失败不回退本地/Archive；无缓存与条件请求（`provider_contracts.py:44-45`；`catalog.py:709-736`）。
3. **P1-3 字段级 provenance 名义存在、实际不可用**：`fetched_at` 每次 upsert 被重写；`source_updated_at` 恒 NULL；`completeness` 恒 `complete`；`observed_at` 是"首次观测"而非"最近观测"；对 `media_source_values` 无读取侧优先级（`catalog.py:1001-1038`；`catalog_repository.py:163-169,267-298`）。
4. **P1-4 收藏历史缺失导致 Interest Engine 无法获得变化事实**：无业务历史表/outbox；评分/状态/进度更新原地覆盖；`merge_decisions` 只覆盖 merge 路径且无读取 API（§1-11；`e-f-personal-library-agent.md` §3）。
5. **P1-5 收藏拉取完整性缺口**：无 total/entry_count 对账；`remote_cursor` 无续传 API；deleted 无 tombstone；任一分页失败整次回滚（`account_sync.py:433-616`）。
6. **P1-6 跨 Provider 同作品不合并/无人工目录合并**：`media_items.lifecycle='merged'` 无写入者；`link_external_ref` 只是手工挂 ref（不改标题/字段/收藏）；`media_merge` 只处理账号 Library/Progress（`catalog.py:581-598,648-681`；`test_media_identity.py:117-160`）。
7. **P1-7 merge 可覆盖本地评分/状态（经用户确认）但旧值只有 `merge_decisions` 局部记录、无查询接口**；`mapping_missing` 只能 skip；`failed` receipt 不重试；远程删除只能 skip（`media_merge.py:1178-1240,1298-1345`；`0004:211-231`）。

### P2（影响扩展性、可观测性、性能或分析便利）

1. **P2-1** Provider 注册硬编码 3 项、新增需改中央字典与组合根；TMDB/OpenLibrary 生产不可达；豆瓣/离线数据集无扩展位（`provider_registry.py:116-144`）。
2. **P2-2** Archive 导入无范围控制（全量 staging 物化）、无清理、staging 永不删除、`get_import` 无调用者；会随导入无界膨胀并漂移（`catalog.py:738-818`；`0002:101-107`）。
3. **P2-3** 死 schema/死字段：`sync_baselines/sync_conflicts/sync_operations/external_collection_items`、`mirror_status`、`lifecycle='merged'`、`last_source='sync'`、`completeness`（§4.1）。
4. **P2-4** 入口不对称：HTTP 支持 `providers/languages/entity_kinds/include_private/limit≤50`，MCP 仅 `query/media_types/limit≤20/cursor`；`grep source_values` 不对外暴露（`mcp/catalog.py:190-221`；`definitions.py:86-152`）。
5. **P2-5** 迁移/双库风险：SQLite 12 vs PG 11、重建式迁移、PG 缺 `media_items_recent_active`、`media_title_search` 双写漂移（§4.3）。
6. **P2-6** `idempotency_records` 无 lease/expiry（崩溃永久阻塞重试）；`0011` 学习表/`0012` 空迁移无实现（`0001:239-256`；`0011:3-18`）。

---

## 7. 可复用能力（不要重写 CatalogService / CollectionSync）

1. **外部身份映射 + 稳定 ID（当前最成熟的底座）**：`media_external_refs` PK `(provider,entity_type,external_id)` + `find_by_external_ref` 复用 `media_id`，重导不重建 Media（`catalog_repository.py:36-51,75-98`；`catalog.py:927-956`）。未来"物化入口"可在此之上加幂等/并发控制，无需改表。
2. **标题 provenance**：每来源独立标题行 + `canonical_title_source` + `preferred_title` 确定性排序 + 行为测试（`0005:1-44`；`catalog_repository.py:163-169`；`test_stage04_provider_provenance.py:295-394`）。扩展为 Source 级只需给 `source` 列加 dataset/source 维度。
3. **字段 provenance 底座**：`media_source_values` + `StoragePolicy.allows_field` + `fetched_at/source_updated_at/completeness/storage_policy_ref` 已存在（`provider_contracts.py:37-50`；`catalog.py:1001-1015`；`catalog_repository.py:254-298`）；只缺写入侧时间戳与读取侧优先级/版本比较。
4. **导入事务与快照元数据**：staging → 单事务 persist → supersede/active 标记、失败回滚且旧 active 保留（`catalog.py:738-818`；`0002:87-107`；`database.py:67-79`）——可直接作为"可安装数据集"的骨架。
5. **Provider Registry 能力路由**：descriptor/capability/storage policy 分层，`select(media_types/entity_kinds/language/provider_ids)` 可按能力路由（`provider_registry.py:29-113`）。将其扩展为"Provider × Source"二元不会破坏现有查询侧。
6. **merge 差异/确认/回执状态机**：11 值分类、permitted choices、一次性 confirmation、单调 local_revision 校验、operation 幂等键、逐 item receipt（`0004:97-231`；`media_merge.py:249-1092`）。这是"远程数据落本地必须用户确认"的完整范式，可复用于"目录合并/新 Source 导入确认"，不必重写。
7. **快照/分页/partial 处理**：offset 分页、页大小校验、total 边界校验、`completeness=partial`、`remote_cursor` 字段（`account_sync.py:433-616`；`account_connector.py`）——补续传与对账即可。
8. **Personal 当前状态模型**：`library_items` 单行 + `revision` 乐观锁 + `UNIQUE(tenant,owner,media)`，可作为"个人状态权威源"；历史可从 `revision/updated_at` 派生（`0001:127-141`）。
9. **写请求幂等**：`idempotency_records` + `begin/finish_idempotent_write` 已覆盖 library/progress/activity/merge preview（`library.py:256-260,468-472`；`progress.py:178-182`；`calendar.py:1096-1100`），可复用于业务事件 `event_id`（事件投递需另加）。
10. **Personal 记忆/证据/检索基础设施**：source/evidence/memory/version/receipt/ingestion cursor/L0 投影/有界检索/权限复核（`0008/0009`；`otakuneko_personal/*`）——可作为"业务事件 → 证据 → 记忆"的现成接入端，只要补业务 SourceRef 适配器。
11. **MCP 只读工具 + 能力/权限装配框架**：`definitions.py` + `mcp/tools.py` 可低风险扩展 library 查询（时间范围、批量、聚合），无需改业务写路径。
12. **测试基线**：`test_catalog_routing`/`test_media_identity`/`test_archive`/`test_stage04_provider_provenance`/`test_media_merge`/`test_library_progress`/`test_personal_*` 等覆盖现有行为，可直接作为改造前的回归网。

---

## 8. 架构冲突及待决策问题

> 以下问题必须由产品/设计先定，不能由实现自行假定。每项给 2–3 个候选与工程影响，**本报告不选定最终方案**。

### D1. Source 是否需要独立 Registry？

- **方案 A：Provider 内嵌 Source（扩展 `ProviderRegistration`）**——`ProviderDescriptor` 增加 `sources: tuple[SourceDescriptor,...]`，`ProviderConfig` 改为 `sources` 子配置，`source_id` 进入 identity/values/titles/imports。
  - 影响：改动集中、可复用 `select()`；但 Provider 与 Source 生命周期仍耦合，"同一 Provider 多 Source 独立启停"需再引入 source state。
- **方案 B：顶层 SourceRegistry + 独立 `source_id` 贯穿存储与 API**——Provider 只做能力/身份，Source 独立注册、配置、启停、健康、优先级。
  - 影响：最贴合目标架构；但需要 DB 迁移（新增 source 维度键）、API 契约变更、Provider 注册重构；工作量最大。
- **方案 C：不引入 Source 实体，用 `(provider, dataset_id)` 轻量标签**——存储键扩展为 `(provider,dataset_id,entity_type,external_id)`，配置仍归 Provider。
  - 影响：最小迁移成本，能解决 API/Archive 冲突与优先级；但无法表达"同 Provider 多 Source 独立健康/启停/优先级"，未来多在线源仍受限。

### D2. Media Source Values 是否需要字段级版本管理？

- **方案 A：现有行 + 单调版本比较**——保留 `PK(media_id,provider,field)`，加 `source_updated_at` 真实赋值 + `if incoming.source_updated_at > stored` 才覆盖；不保留历史。
  - 影响：迁移最小、解决"旧覆盖新"；但无法回滚/追溯"曾经的值"。
- **方案 B：追加 value 版本表**（`media_source_value_versions`：PK(media_id,source,field,version)）——保留每次观测，投影当前值。
  - 影响：支持回滚/审计/字段级 provenance；写入放大、需清理策略、读路径需投影。
- **方案 C：只保留"最后观测 + 来源"**（现状 + `source_id`/`fetched_at` 语义修正），不保留历史。
  - 影响：改动最小；无法满足"多源并存仲裁/回退"之外的历史需求；Interest Engine 仍需业务历史（见 D4）。

### D3. 首次收藏导入的原子性边界如何确定？

- **方案 A（现状延伸）：快照 → 预览 → 确认 → 提交**——先补齐 Media 映射（调用 Catalog 物化），用户确认后逐条提交；允许 partial + receipt 重放。
  - 影响：符合现有 merge 框架，改动集中在"映射补齐 + 入口可达 + 断点续跑"；首次导入可能分多批完成，用户可见 partial。
- **方案 B：单事务全量导入**——一次事务写全部 Media + 收藏。
  - 影响：语义最"原子"，但 5000 条 + 网络分页不可能放在单事务；SQLite/PG 长事务与崩溃恢复风险高；不现实。
- **方案 C：本地先建占位 Media（最小资料）+ 后台补齐**——先保证收藏 ↔ 稳定 media_id，再异步 enrich。
  - 影响：首次导入成功率高、用户即时可用；但需要"占位/部分资料"状态、补齐任务队列、失败重试与一致性校验（新增状态机）。

### D4. 业务历史采用事件表还是其他方式？

- **方案 A：通用业务变更事件表**（`personal_activity_events`/`business_events`：entity、field、old/new、occurred_at、recorded_at、source、event_id、request_key）——写路径统一发事件，Interest Engine 增量消费。
  - 影响：最通用、可追溯、可增量；需要定义事件模式、幂等、保留策略、写入点改造（library/progress/merge）。
- **方案 B：每域历史表**（`rating_history`/`status_history`/`progress_history`…）。
  - 影响：查询直接、模型清晰；表多、跨域事件难统一、新增字段要加表。
- **方案 C：append-only outbox + 投影重建**（业务写事务内写 outbox，投影到分析视图）。
  - 影响：可靠投递、可重放；需要 outbox 表/消费者/幂等/回压，工程量最大但最稳。

### D5. 个人媒体资料的最低物化标准是什么？

- **方案 A：最小物化**（标题 + external ref + media_type/entity_kind）——只保证身份与可搜索。
  - 影响：成本最低、导入快；兴趣分析缺元数据（简介/标签/评分/年份），需按需补。
- **方案 B：基础物化**（标题/简介/日期/标签/年份 + Provider 评分 + 图片）——覆盖分析常用维度。
  - 影响：需 StoragePolicy 字段授权与来源时间戳；导入体积/耗时上升。
- **方案 C：按需分级（最小入库 + 收藏时 enrich + 定期刷新）**——与新鲜度治理绑定。
  - 影响：最贴合"只物化长期作品"；需要 Source/Freshness 策略与刷新任务，前期设计成本最高。

---

## 9. 最小改造路径（仅阶段顺序与模块边界，不含实施指令）

- **P0（收藏数据完整性与身份稳定）**：先让"收藏 ↔ 稳定 Media ID"成立——补齐/接通 Media 物化入口（候选→Media、收藏前 ensure）、解决 `catalog.maintain` 可达性（新增内部系统主体或专用授权路径）、把首次导入改成"映射补齐 → 预览 → 提交（可 partial/可续跑）"。**模块边界**：`CatalogService`（物化/身份）+ `AccountSyncService`/`MediaMergeService`（映射与提交）+ HTTP 路由；尽量不改表（现有 `media_external_refs`/`merge_*` 足够）。
- **P1（查询策略与 Source 管理）**：在 `CatalogService.search` 决策点（`catalog.py:383-391` 之间）引入策略对象；请求/响应增加策略与"已查询/未查询来源"元数据；给 Provider 配置加 Source 维度（先代码配置，后表），修正 `source_updated_at` 写入与"旧不覆盖新"比较；接通 TTL/刷新/失败回退。
- **P2（Archive 独立索引）**：把 Archive 从"直接写 media_items"改为"独立数据集 + 只读检索后端"，仅对收藏/长期管理作品按需物化；复用 `catalog_imports/staging` 的导入事务骨架，新增独立索引表与按 Source 的查询路径。
- **P3（个人历史与兴趣接入）**：业务事件/outbox + 历史/投影表；Interest Evidence 适配器（业务 SourceRef → `personal_evidence`）；Personal Agent 默认装配与查询能力（时间范围/标签/批量/历史增量）；Interest Engine 消费方另行立项。

---

## 10. 未验证事项（需运行/真实账号/样本才能确认）

1. 生产环境是否会配置 `archive_paths`（静态看组合根无入口，`composition.py:108-115`）——需配置检查/运行确认。
2. 真实完整 Bangumi Archive（含 type=3/4 music/game）导入是否在 normalize 阶段整批失败（P0-4）。
3. Bangumi `/v0/users/{u}/collections` 真实响应是否含 tags/private/创建时间（connector 未读取；需联网/文档核实）。
4. 真实账号收藏 >5000 条时 `completeness=partial` 的行为与可恢复性（无 cursor 续传 API）。
5. 并发 `ensure_external_entity/import_entities` 同一 external ref 的竞态（纯 INSERT `attach_external_ref`，`IntegrityError` 无业务级捕获）。
6. `media_items.lifecycle='merged'` 与 `library_items.media_id` 的重指向是否存在迁移作业（代码无写入者）。
7. PostgreSQL 迁移 0005/0006 真实执行（pg_trgm、重建 media_titles、回填）与 SQLite FTS 双写漂移。
8. `media_merge` 在真实账号数据下的 mapping/completeness 覆盖度与 partial 行为。
9. 部署是否配置 `mcp_internal_url`+secret（决定 browser Agent 是否有 6 个业务只读工具）。
10. `catalog.maintain` 是否被设计为内部系统 scope（无管理端/无授予 API；需设计文档确认）。
11. 前端是否存在绕过 HTTP API 直接展示在线数据/本地缓存的路径（本审计未扫 frontend）。
12. 是否有其他直接 SQL 消费者（运维脚本/外部服务）绕过 API。
13. `merge_decisions` 数据在生产库中的实际保留量与查询需求。
14. 双库迁移在已有数据上的实际耗时/中断恢复。
15. 真实 merge 提交的端到端 UI 行为（前端 `DataSettings` 已有差异预览/选择/确认/回执界面，但本次未审计前端源码）。

---

## 附录 A：任务 A–H 逐问回答（紧凑索引）

### A. Provider 与 Source 现有模型

- **A1 注册与发现**：显式静态注册。`build_registry` 硬编码 `bangumi/tmdb/openlibrary` 三个 `register()` 函数，`ProviderConfig.enabled` 决定启用集合；无入口点扫描、无热加载、无隐式启用、无 Source 级注册（`provider_registry.py:116-144`；`composition.py:108-115`）。
- **A2 Provider 是否混合数据源身份与访问方式**：是。`ProviderRegistration` 把 `descriptor`（身份/能力/timeout/分页/认证/StoragePolicy）与 `lookup`/`importer`/`account_connector`（访问方式）绑定为一个对象，每 Provider 仅一个 lookup、一个 importer（`provider_contracts.py:180-238`；`registration.py:43-71`）。
- **A3 是否存在独立 Source**：❌ 不存在（全仓无 SourceDescriptor/source_id/dataset_id；存储键只到 provider）。
- **A4 同一 Provider 能否注册多个 Source**：❌ 不能。`ProviderConfig` 的 `archive_paths` 只是同 Provider 的一个 importer 路径集合，API 与 Archive 共用一个 provider id / 一个 enabled 开关。
- **A5 Bangumi API 与 Archive 能否同时启用**：🟡 技术上可以（`registration.py:50-70`：`archive_paths` 非空才注册 importer），但**产品不可达**（组合根从不注入 `archive_paths`；无导入路由）。
- **A6 是否复用统一外部身份**：✅ 是，二者共用 `ProviderEntityRef("bangumi","subject"|"episode")` 与 `media_external_refs` 命名空间（`archive.py:162-165`；`lookup.py:124-126,183-186`）；这也正是冲突来源（P0-3）。
- **A7 Provider 的媒体类型/实体类型/能力声明是否限制 Archive**：✅ 限制，且可能造成整批失败：descriptor `media_types` 不含 music/game，Archive 却产出（`registration.py:26-40`；`archive.py:30-36,206-210`；`provider_contracts.py:257-293`）。
- **A8 不同 Source 是否有独立配置/健康/启停**：❌ 无。只有 Provider 级 `enabled`；健康仅是搜索响应里的瞬时 `ProviderStatus`，不落库；`/readyz` 只报 bangumi enabled/disabled。
- **A9 能否扩展 TMDB API、豆瓣 API、其他离线数据集**：🟡 有 `register()` 扩展点和能力路由，但新增需改中央字典 + 组合根；TMDB/OpenLibrary 注册存在但生产不可达；豆瓣无实现；离线数据集只能作为"某 Provider 的一个 importer 路径集合"存在，无独立数据集概念。

### B. CatalogService 查询流程

- **B1 完整调用链**：见 §3.1（HTTP `catalog_search` 779-797 / MCP `media_search` → `CatalogService.search` 362-579 → `search_local` 380-460 → `registry.select` → 并发 `lookup.search`（`asyncio.wait_for`）→ `find_by_external_ref` → `MediaSummary` 或 `MediaCandidate` → confirmed 按标题、candidates 按 `-score` 排序 → `CatalogSearchResult`）。
- **B2 十二问**：
  1. 本地 vs 远程如何决定：先本地，再用剩余 slot 调远程（`catalog.py:522-551`）。
  2. 是否有明确策略：❌ 只有 slot-filling 实现，无策略类型/参数（`CatalogSearchRequest` 无策略字段）。
  3. 本地满 limit 是否阻止远程：✅ 是（`slots=0`，完全跳过，且 `partial=False`、`providers=()` 无提示）。
  4. 是否支持只查本地：❌ 无参数；只能在部署层禁用所有 provider。
  5. 是否支持强制在线：❌。
  6. 是否支持要求最新：❌（无 TTL/缓存/`fresh` 参数）。
  7. 是否支持指定 Provider：🟡 HTTP 支持 `providers` 逗号列表（779-797），MCP 不支持；仅限 enabled Provider。
  8. 是否支持指定 Source：❌（无 Source 概念）。
  9. 是否支持多 Source 并行：🟡 多 Provider 并行（`asyncio.gather`），但同一 Provider 的 API/Archive 是一个来源。
  10. 超时/预算/回退：总 deadline 3s + 单 provider `default_timeout_ms`（bangumi 3000ms），`asyncio.wait_for`；无重试/限流器/回退（`catalog.py:437-520`）。
  11. 不可用降级：转 `ProviderStatus` + `partial=True`，不抛异常；不回退本地旧数据/Archive。
  12. 本地充足是否漏在线结果：✅ 会（本地满页则零远程调用，且无提示）。
  - **"本地优先"定性**：**按剩余 limit 回退的限额填充（成本优化）**，不是召回策略、不是一致性策略。
- **B3 结果类型**：`MediaSummary` 有 `media_id`（已物化）；`MediaCandidate` 只有 `provider/entity_type/external_id/media_type/entity_kind/title/language/release_year/score`（无 `fetched_at`、无来源时间）；搜索**不自动物化**；响应 `fetched_at` 是搜索时刻而非数据观测时间；`ProviderSearchPage.fetched_at/source_updated_at` 被丢弃；本地-远程仅按 external ref 精确去重、无跨 Provider 识别；混合分页 = 本地 `offset` + per-provider cursor + turn，本地写入会页间漂移、候选无去重、分页顺序可能不稳定（❓运行验证）。
- **B4 查询策略扩展难度**：`auto` 低（在 `catalog.py:383-391` 之间注入策略对象）；`local_preferred` 低-中（改 slots 语义 + 返回"已查询/未查询来源"）；`online_preferred` 中-高（需统一排序/双游标/预算分配）；`offline_only` 低（禁用远程分支即可）。可复用：`registry.select`、`fetch_provider` 的 deadline+`wait_for`+`ProviderStatus`、per-provider cursor+turn、`ProviderSearchPage.partial`、`normalize_catalog_title`、`PagedLookup` 测试设施。

### C. Media Catalog 物化与来源字段

- **C1-1 哪些操作创建 Media**：仅 2 处写 `media_items`：`catalog_repository.create_public_media`（被 `_persist_entity` 调用，入口 import/ensure/refresh，均无产品调用者）与 `repositories.create_local_media`（唯一产品可达，私有 Media）（`catalog.py:913-1042`；`library.py:146-216`；`repositories.py:330-356`）。
- **C1-2 搜索是否触发自动物化**：❌ 不会（§3.1）。
- **C1-3 收藏是否保证创建本地 Media**：❌ 不保证；`library.add` 要求 Media 已存在，否则 `not_found`（`library.py:253-255`）。
- **C1-4 Online Lookup 与 Archive Import 是否共享身份映射**：✅ 是（同 provider/entity_type/external_id；`archive.py:162-165`；`lookup.py:124-126`）。
- **C1-5 已存在 Media 如何更新**：标题 `clear_primary_titles(provider)` + `upsert_title`（首条或声明 primary 者成为 primary）；canonical 由 `preferred_title` 取最近写入 primary；`revision+1`；字段/评分/图片按 policy 无条件 upsert；缺失字段不删除；external ref 不更新（`catalog.py:913-1042`；`catalog_repository.py:163-252,267-378`）。
- **C1-6 是否允许部分资料**：🟡 结构上允许（只要求 ≥1 标题），但 `completeness` 恒 `complete`、无完整性判定/补全触发（`provider_contracts.py:134-146`）。
- **C1-7 稳定 ID 是否会被重建**：❌ 不会（uuid4 + external ref 复用；迁移不触碰 `media_items`）；风险：Provider 换 ID → 新 Media；跨 Provider 天然多 Media；并发同 ref 竞态需验证。
- **C1-8 删除/替换 Archive 是否影响收藏**：替换只改 `catalog_imports` 状态，不删 Media/ref/字段/标题；卸载 Archive 只影响启动时能力注册；已写入数据仍可搜；收藏不受影响（但旧实体成为不可识别孤儿）（`catalog.py:738-818`；`registration.py:43-71`）。
- **C1-9 孤儿/重复清理**：❌ 无（无 `merged` 写入者、无 dedup/cleanup、无维护 API）。
- **C2 逐问**：同字段多 Source ❌（PK 到 provider，同 provider 一行）；原始来源保留 `value_json/value_type/storage_policy_ref`，但视图不暴露 `storage_policy_ref`、MCP 不返回 source_values；来源更新时间恒 NULL；本地获取时间 `fetched_at` 每次重写；字段优先级 ❌；用户覆盖仅 `custom_title`；Archive 重导会覆盖新 API（场景 2）；API 缺失字段不会清空（只 upsert）；来源更新不误覆盖个人状态（catalog 不写 library）。
- **场景 1（Archive 名 A vs API 名 B）**：同 provider 同 subject → 同一 Media、同一标题命名空间；**最后一次写入的 primary 获胜**；两份标题行都保留（唯一键含 title 文本），canonical 与 FTS 会随写入顺序翻转（`catalog.py:957-985`；`catalog_repository.py:163-169`）。
- **场景 2（API 新简介后重导旧 Archive）**：**会回退**。`upsert_source_value` 无条件覆盖 value 与 `fetched_at`；`source_updated_at` 双方 NULL，无法判断新旧（`catalog_repository.py:267-298`）。
- **场景 3（Archive 重建）**：Media ID 稳定；个人评分/点评/状态在 `library_items`，catalog 不触碰；`custom_title` 有测试保护；canonical 可能变化；新版本缺失作品不删除；external id 改变会生成新 Media（`catalog.py:927-956`；`test_stage04_provider_provenance.py:295-394`）。
- **场景 4（跨 Provider 同作品）**：**两个独立 Media/两条收藏，不自动合并**；`link_external_ref` 只是手工挂 ref（需 maintain，不改标题/字段/收藏）；无目录级人工合并流程；`media_merge` 只处理账号 Library/Progress（`catalog.py:648-681`；`test_media_identity.py:117-160`）。

### D. Bangumi 收藏全量同步

- **D1 十问**：① connector `GET /v0/users/{username}/collections`（先 `GET /v0/me` 解析 username）；② 支持 offset/limit=50 分页；③ 全部 5 种状态；④ 单次 100 页/5000 条上限；⑤ 分页失败整次回滚（无部分落盘）；⑥ 无重试/无恢复；⑦ 持久化快照与 `remote_cursor`，但无续传 API；⑧ 仅以 `completeness=complete` 判断完整，无总量对账；⑨ 部分失败不会误报成功（抛错），但 `partial` 快照会被保存且无法续传；⑩ 首次同步**不物化任何 Media**（P0-1）。
- **D2 字段覆盖**：见 §3.2 表。
- **D3 十二问**：① 真正保存远程快照 ✅（`remote_snapshots/items`）；② 基线：来自上一条 `merge_decisions`（非 `sync_baselines` 表）；③ 新增收藏：preview 中 `remote_only`；④ 远程修改：`remote_changed`；⑤ 本地修改：`local_changed`；⑥ 双方冲突：`both_changed`/`no_baseline`；⑦ 是否可能未经确认覆盖：不会（commit 只应用用户 `use_remote`）；⑧ 是否支持用户选方向：✅ `keep_local/use_remote/skip`；⑨ 冲突记录：`merge_decisions`（逐字段）但无查询 API；⑩ 重试幂等：operation `request_key` + confirmation 一次性 + `stale_preview` 校验；⑪ 远程删除：`__remote_presence__` + `remote_missing`，但只能 `skip`（不能取消本地）；⑫ 不完整快照误判删除：不会删除，只标 `partial_unknown`。
- **D4 契约**：**未满足**（见 P0-1）。具体失败路径：新账号全部 `mapping_missing`；Archive 未安装/未导入时无法获得 Media；同步过程不创建 Media（因此无重复创建，但也无补齐）；作品资料更新不影响收藏关联（Media ID 稳定），但 `merged` 目录合并无重指向代码。

### E. Personal Library

- **E1 八问**：① 真实模型见 §4.1；② 关联 Media ID 的表：library_items/library_item_tags/progress_records/progress_unit_states/media_plans/calendar_entries/consumption_activities；③ 评分与收藏状态**不独立**（同一行，`rating` 是 library_items 字段；`media_ratings` 是社区聚合非个人）；④ 自定义点评 = `notes` 自由文本，无 review 实体；⑤ 进度 = `progress_records.payload_json` + `progress_unit_states`（episode/volume/chapter）；⑥ 本地编辑与同步数据：`source local/import/agent/merge` 分离，同步服务已退役（`sync` 枚举为死值）；⑦ 删除收藏不删 Media（只删 library 行 + 标签级联，进度/活动残留）；⑧ 个人状态不受 Provider 更新影响；唯一覆盖路径是 merge `use_remote`（需用户确认）。
- **E2 六问**：① 不能查询完整历史；② 无业务事件 ID；③ 业务变更无"发生时间/记录时间/来源"三元组；④ 当前无业务事件，也就无重复生成；但无未来事件的去重键设计；⑤ 不支持增量读取（library 只有 `created_at DESC` 分页游标）；⑥ 不能作为可追溯兴趣证据（`merge_decisions` 仅 merge 路径且无查询 API；`personal_evidence` 只接会话）。

### F. Personal Agent / Interest Engine 数据接入

- **F1 画像数据来源**：Personal 域 `personal_memories/sources/evidence`（会话证据）；**不读 Personal Library**（`otakuneko_personal` 无业务引用）。
- **F2 能否直读 Personal Library**：数据层能；受支持接口只有条件装配的 MCP `library_list`（≤20/页、无 tag 过滤、不含 notes）与 HTTP（非 Agent 工具）。
- **F3 是否必须调 Bangumi API**：分析本地当前收藏不需要（若工具装配）；分析远端最新/未导入收藏需要；历史 API 也不提供且不落库。
- **F4 批量查询评分/状态/标签**：🟡 `library_list` 可拿 `rating/status/tags`（最多 20 标签），但每页 20、无 tag 过滤；无批量进度/评分接口。
- **F5 时间范围查询**：❌ 无 `since/until`；活动查询要求 `media_id`。
- **F6 评分/状态历史**：❌ 不能（§E2）。
- **F7 结构化兴趣查询接口**：❌ 无 Interest Engine 模块；`interest_hypothesis` 只是记忆类型。
- **F8 增量分析**：❌ 业务侧无变更流/游标；Personal 游标只覆盖会话事件。
- **F9 通过 Media ID 关联公共元数据**：✅ 可以（`library_list` 返回 media_id/title/type，`media_get_detail/media_search`；SQL JOIN 可行）。
- **F10 可信业务事件触发后台画像更新**：❌ 无业务事件/outbox；merge 完成也不入队；`EvidenceIngestionService` 无生产调用方；`personal_memory_proposal_bundle` 仅测试使用。
- **目标流程四段**：Personal Library→查询接口 🟡（条件装配、无历史/时间）；查询→Interest Evidence ❌（无业务 SourceRef）；Evidence→Agent/Engine ❌（无 Engine、Agent 无 personal 工具/memory_reader）；→Memory/Profile 🟡（记忆服务可写，但无业务证据输入/无后台触发）。

### G. Archive 与 API 新鲜度（G1–G12）

1. Archive 独立版本：🟡 仅 `catalog_imports` 批次元数据（`snapshot_version/checksum/status`，一 active），未绑定 media/字段，无安装/回滚 API。
2. API 结果是否保存获取时间：搜索不持久化（响应 `fetched_at=now`）；物化时字段/评分/图片写 `fetched_at=now`；external ref `observed_at` 只在创建时写。
3. Archive 是否保存 `snapshot_version`：✅ manifest 由 sha256 生成（`snapshot_version=checksum[:16]`），写入 import 行；staging 不存。
4. 同作品能否同时保留 Archive 与 API 来源：❌ 同 provider 不能（PK 到 provider）；不同 provider 可以（但无合并流程）。
5. 数据 TTL：❌ 声明有（`StoragePolicy.cache_ttl_seconds/max_retention_days`），无消费者。
6. 字段级过期：❌ 无（`fetched_at` 仅展示）。
7. 按需刷新：🟡 `refresh_media` 存在但不可达（需 maintain、无路由），只刷新 `refs[0]`，不刷关系/播出，episode 不支持。
8. stale-while-revalidate：❌ 无缓存/条件请求；失败只返回 ProviderStatus+partial。
9. API 失败回退 Archive：❌ 不能。
10. Archive 重导覆盖新 API：✅ 会（无条件 upsert；场景 2）。
11. Archive 作为独立只读索引：❌ 不能（导入直接写 `media_items` 等 7 张表）。
12. Schema 是否允许未来独立 Source Index：🟡 可扩展但需新迁移：`media_source_values/media_external_refs/media_titles` 的键需扩展 `dataset/source_id`；`catalog_imports` 只到 provider；新增 `source_index/source_entries/...` 表可不动 `media_items` 主键。

### H. 数据库与迁移边界

- **H1**：61 张业务表；逐表矩阵见 §4.1（完整版见 `h-database-migrations.md` §7 的 34 行结构矩阵）。
- **H2**：**0 个"必须新建"的业务表**。候选概念优先复用：Source Registry/Source Query Policy 保持代码配置（暂不建表）；Dataset Version 复用 `catalog_imports`（建议补 `UNIQUE(provider,snapshot_version)`、记录级结果表、`media_source_values` 可空 `import_id`）；Freshness/Provenance 复用现有列（需修正写入）；Collection History 复用 `merge_decisions` 模板（通用事件表延后）；Personal Activity 扩展 `consumption_activities`。
- **H3**：SQLite/PG 14 条差异（§4.3）；事务封装限制（单连接单事务、无 savepoint/重试）；不可安全回填：`source_updated_at`（迁移 0005 已把旧标题置 NULL）、外部身份唯一性（PK 到 provider，无法无损加 source 维度）、`created_at` 语义（import 沿用 legacy `updated_at`）；破坏收藏的风险：迁移不重建 `media_items`/`library_items` 主键、`media_id` 稳定、无合并写入者 → 当前未见破坏路径，但重建式迁移 + 逐条执行 + 双库编号错位是后续风险。

---

## 附录 B：五个端到端场景追踪

### 场景 A：首次导入完整 Bangumi 收藏

`register_binding`（`account_sync.py:297-386`）→ 用户显式触发 `create_remote_snapshot`（`http_api.py:1195`；`account_sync.py:433-616`）→ 分页拉取 50 条/页、最多 100 页/5000 条 → 保存快照与条目（`resolved_media_id` 仅按已有映射填充）→ `create_preview`（`media_merge.py:249-485`）→ 用户选择 → `issue_confirmation` → `commit`（`media_merge.py:812-1092`）→ `library_items(source='merge')`/`progress_records`。
**判定**：快照/预览/选择/确认/提交/回执链路完整且幂等设计良好；**但本地 Catalog 为空时全部 `mapping_missing`，提交 0 条 → 端到端不可用（P0-1）**。重复执行：同一 `request_key` 幂等重放；新 `request_key` 生成新快照；无 cursor 续传。失败恢复：分页失败整次回滚（不会写半份快照），但用户只能重来。

### 场景 B：搜索未收藏的动画

`HTTP catalog_search`/MCP `media_search` → 本地 `search_local` → 剩余 slot → 远程 `lookup.search` → 未命中映射 → `MediaCandidate` → 用户不收藏。**判定**：全程只读事务 + 在线调用；**不产生任何 Catalog 业务写入**，`observed_at` 不更新（✅ 符合"检索与持久化分离"的一半目标）。

### 场景 C：用户收藏搜索结果

目标：Candidate → 身份解析 → Media 物化 → `library.add`。
**判定**：断链。没有把 Candidate 变成 Media 的产品入口（`ensure_external_entity` 需 `catalog.maintain` 且无路由；`import_entities` 仅脚本）。用户只能先建"私有 local Media"再收藏，丢失外部身份；或预先用脚本导入 Archive 后按 `media_id` 收藏。无跨步骤幂等键（P0-2）。

### 场景 D：在线 API 数据比 Archive 新

假设 API 更新可执行（当前不可达）：`refresh_media/ensure` 会 `upsert_source_value` 覆盖同 provider 字段、`clear_primary_titles` + `upsert_title` 翻转 canonical、`fetched_at=now`、`source_updated_at=NULL`；随后旧 Archive 重导再次无条件覆盖标题/字段。**判定**：无冲突检测、无来源优先级、无回退；最终值取决于最后一次写入顺序，可观测的只有 `fetched_at`（且会被重导刷新）；`catalog_imports` 版本不参与仲裁（P0-3 潜伏 / P1-3）。

### 场景 E：Personal Agent 分析最近两年收藏

现有可能路径：受支持 MCP `library_list`（≤20/页、无时间/tag 过滤、不含 notes）逐页取当前收藏 → `media_get_detail` 取元数据 → 可选 `progress_get` 逐媒体；或直连 SQL 拼 `library_items + library_tags + media_items/media_titles` 当前快照。
**判定**：只能做"当前快照 + 公共元数据"的近似分析；"最近两年"只能用 `created_at` 近似（语义还不一致）；**无历史/无评分变化/无批量进度/无业务事件**；仅当部署配置了 internal MCP 才可用，否则完全不存在。无法满足"Interest Engine 长期画像"的数据基础（P1-4）。

---

## 附录 C：证据与后续验证建议

- 域级证据笔记：`docs/reports/_audit/a-b-provider-catalog.md`（219 行）、`c-g-materialization-freshness.md`（213 行）、`d-collection-sync.md`（217 行）、`e-f-personal-library-agent.md`（318 行）、`h-database-migrations.md`（355 行）。
- 本审计未运行任何测试/脚本/数据库/网络；§10 列出需运行验证的事项。建议的**非破坏性**验证顺序：① 只读配置检查（`composition`/`config` 是否可能注入 archive_paths、MCP internal URL）；② 单测/契约测试在 `backend/` uv 环境回归；③ 隔离临时库执行迁移 0001–0012（SQLite）与 0001–0011（PG）验证双库结构；④ 用真实 Archive 样本在临时库跑 `import_entities` 验证 P0-4；⑤ 用测试账号跑一次快照→预览（不提交）验证 partial/字段覆盖；⑥ 前端 `DataSettings` 流程人工验证（本次未审计前端）。
- 任何"修复"建议都不在本报告范围内：本报告只描述差距与决策点，实施需另立计划。
