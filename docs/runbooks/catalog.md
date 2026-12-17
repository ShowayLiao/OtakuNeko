# Media Catalog 运维手册（Batch11-C）

日期：2026-11-03。适用对象：本地/隔离环境中的 Media Catalog、Provider Registry、Bangumi Archive 导入。本文只描述当前实现；真实 Provider smoke 与账户写入仍未运行。设计边界见 [provider-matrix](../compatibility/provider-matrix.md)、[ADR-0006](../adr/ADR-0006-provider-capabilities-and-storage.md) 与 [service-contracts](../compatibility/service-contracts.md)。

## 1. 组件与数据边界

| 组件 | 位置 | 职责 |
|---|---|---|
| Catalog Service | `backend/src/otakuneko_services/catalog.py` | 搜索、详情/关系、公共媒体外部引用、来源刷新、导入编排、广播 slot 读取 |
| Provider 契约 | `backend/src/otakuneko_services/provider_contracts.py` | Descriptor、StoragePolicy、Lookup/Import DTO、错误、输出校验 |
| Provider Registry | `backend/src/otakuneko_infrastructure/provider_registry.py` | 显式注册、默认关闭、类型/粒度/语言路由 |
| Catalog Repository | `backend/src/otakuneko_infrastructure/catalog_repository.py` | Catalog SQL、导入 staging、SQLite/PostgreSQL 双方言映射 |
| Bangumi/TMDB/Open Library | `backend/src/otakuneko_infrastructure/providers/` | 来源 Adapter；默认不启用 |
| 迁移 | `backend/migrations/{sqlite,postgresql}/0002_catalog.sql` | 标题/引用/来源字段/评分/图片/广播 slot/导入账本 |

Catalog 是公共目录；用户 Library/Progress/Calendar 仍归 Batch11-B 的 Service。私有本地媒体只由 Library 拥有，不能直接持有公共外部引用。

## 2. 前置条件

- 使用 `backend/` 的 uv 项目环境；先 `uv sync --locked`。
- 数据库显式选择 SQLite 或 PostgreSQL；不双写、不静默切换。
- 迁移由 RepositorySet 在启动/门禁时执行；不要手工跳过版本。
- 真实来源需要独立凭据与使用条件；没有授权就不启用。

## 3. 本地离线烟雾

```powershell
Set-Location -LiteralPath 'backend'
$env:UV_CACHE_DIR='.uv-cache'
uv sync --locked
uv run --locked python -c "import sys; print(sys.executable)"
uv run --locked python scripts/catalog_smoke.py `
  --sqlite .artifacts/catalog-smoke.sqlite3 `
  --setup-secret '<one-time-local-secret>' `
  --query '化物语'
```

脚本会创建/复用本地 Owner（仅本机）、执行迁移、进行本地目录搜索；默认不启用任何 Provider，不访问网络。成功输出 `{query, items, providers, partial, next_cursor}`。

## 4. 启用 Provider

Provider 只通过可信代码/配置启用，默认 `enabled=false`。当前组合根接受 `ProviderConfig`（`provider_id/enabled/base_url/api_key/access_token/user_agent/language/archive_paths`），由部署代码传入；测试/烟雾脚本使用命令行显式开关。

- **Bangumi**：`--enable bangumi`；真实 API 需要识别 UA；账户操作需要 OAuth token（Batch11-D），不得使用共享账号。
- **TMDB**：`--enable tmdb`，并配置 `OTAKUNEKO_TMDB_API_KEY` 或 `OTAKUNEKO_TMDB_ACCESS_TOKEN`；**在 owner 确认条款/产品性质前保持关闭**。缓存 ≤30 天、保留上限 180 天、附 logo/ToS 通知；不得做衍生数据集或 ML/AI 关联使用。
- **Open Library**：`--enable openlibrary` 仅用于探测；官方页面未核实（NOT VERIFIED），默认关闭，不持久化来源字段，不做批量抓取。

未启用/未知来源不会出现在搜索中；显式请求未知/禁用来源会返回安全的 `provider_disabled`，不会回退到其他来源或伪造结果。

## 5. Bangumi Archive 导入

前提：已由人工下载官方 Archive JSON Lines 文件到**本地只读目录**；不在线抓取、不调用受保护 API。支持 `subject.jsonlines`、`episode.jsonlines`、`subject-relations.jsonlines`（按文件名识别）。

```powershell
uv run --locked python scripts/catalog_smoke.py `
  --sqlite .artifacts/catalog-smoke.sqlite3 `
  --setup-secret '<secret>' `
  --enable bangumi `
  --archive-dir '<local-archive-dir>' `
  --import-archive `
  --query '化物语'
```

行为：

1. 读取文件计算 SHA-256/记录数，形成 snapshot version。
2. 在 `catalog_imports` + `catalog_import_staging` 写入 staging（尚未改公共目录）。
3. 校验/激活时 upsert 媒体、标题、外部引用、允许的来源字段/评分；关系只在目标已解析时建立；无法映射的 numeric relation_type 跳过。
4. 激活成功将旧 active import 置 `superseded`；激活失败保留旧 active 目录，新 import 置 `failed`，用户 Library/Progress 不受影响。
5. 重复导入同一外部引用不会创建重复媒体。

限制：Archive 不含图片；tags 可能截断；banned/redirected 已过滤；真实字段/关系映射未做实际 smoke；不把 Archive 当完整 API；公开部署前确认 Archive/API 许可。

## 6. 搜索与故障

- 总 deadline 3 秒、最多 5 个来源、单源超时；某个来源 429/超时/失败只把该源标为 `rate_limited`/`timeout`/`unavailable`，本地结果仍返回，`partial=true`。
- `providers` 显式筛选未知/禁用来源 → `provider_disabled`；Provider 原始 payload/凭据不入 DTO。
- 候选（`MediaCandidate`）不是持久媒体；确认前不能收藏。外部引用只允许挂公共媒体。
- 本地搜索按标题/别名归一化（NFKC + casefold + 空白压缩）；provider 搜索保留原查询。

## 7. 恢复/回滚

- **目录导入失败**：不删除旧 active import；新 import 保持 `failed`/staging，供审计；用户 Library/Progress/Calendar 不变。
- **来源刷新失败**：保留已有来源值；不删除媒体/引用/用户数据。
- **数据库恢复**：SQLite 用受支持的 backup API（WAL 活动库不可只复制主文件）；PostgreSQL 用受支持备份；恢复后重新执行迁移校验；恢复本地备份不等于回滚远端 Provider 效果。
- **禁用来源**：从配置移除/关闭即可；已导入的公共身份与用户数据继续存在；不会级联删除 Library/Progress。
- 不提供公共→公共媒体合并；不做旧库读取或旧数据迁移。Batch11-F 是唯一独立 importer，需 Owner 单独授权。

## 8. 验证

```powershell
uv run --locked python scripts/check_backend.py --work-package Batch11-C
```

可配合 `OTAKUNEKO_TEST_POSTGRES_DSN` 运行真实 PostgreSQL 迁移/目录往返测试（当前开发测试库）。真实 Bangumi/TMDB/Open Library smoke、真实 Archive 与账户授权为 **NOT RUN**，不得由本地 fixture 代替。报告见 [Batch11-C](../reports/Batch11-C.md)。

## 9. 数据架构 v2 增量（2026-11-22）

本节取代 §5–§7 中与 Source / 搜索 / 物化相关的描述，实现依据见 [ADR-0024](../adr/ADR-0024-media-source-separation-and-personal-history.md)。

### 9.1 Provider 与 Source

- `ProviderConfig(provider_id, enabled, ...)` 仍定义 Provider；`disabled_source_ids` 可禁用单个 Source。
- 代码级注册：`SourceDescriptor(source_id, provider_id, kind, capabilities, media_types, entity_kinds, priority, default_ttl_seconds, enabled_by_default, label)`；`SourceRegistration(source, lookup, importer)`。旧的单 lookup Provider 自动派生出 `<provider>.api`（lookup）与 `<provider>.archive`（catalog_import）两个 Source。
- Bangumi Archive 在组合根以 `bangumi.archive`（`offline_archive`，priority 200）注入 `ArchiveIndexLookup`，不依赖用户 OAuth token。
- 外部身份仍是 `(provider, entity_type, external_id)`；Source 只影响标题/来源值/评分/图片的存储维度，不进入 Media 身份。

### 9.2 搜索策略

`GET /api/v2/catalog/search?policy=...`（MCP `media_search` 同名参数）：

| policy | 行为 |
|---|---|
| `auto`（默认） | 预算内查询全部符合条件的启用 Source；身份去重后统一排序 |
| `local_preferred` | 本地结果优先，仅用剩余名额补齐远程 Source |
| `online_preferred` | 远程优先；失败时使用已缓存来源值（标记 `freshness`） |
| `offline_only` | 严格禁止在线网络请求（含详情 refresh），只读本地 Catalog 与离线 Source（`bangumi.archive`）；在线 Source 进入 `skipped_sources`，但在线 Source 被禁用时不影响 Archive。 |

响应新增 `policy`、`queried_sources`、`skipped_sources`、`partial`、`freshness`；cursor 绑定策略，跨策略复用返回 `invalid_cursor`。候选条目携带 `source_id`。单个 Source 失败不会使整个查询失败：其余 Source 的结果仍返回，`partial=true` 并把该 Provider 的 `status`/`error_code` 如实列出。

> 2026-11-26（ADR-0029）：跨来源联合 `catalog/search` 不再是前端/Agent 的核心入口，仅保留为有界兼容调用；Media MCP `media_search` 已升为 `otakuneko.media_search` 2.0.0 并收敛为本地查询。新前端与 Agent 使用 §9.6 的独立入口。

### 9.3 按需物化与收藏

- 搜索不写库。用户收藏候选时调用 `POST /api/v2/library/collect`（body 仅 `provider/entity_type/external_id` 与 Library 字段），服务端以 `library.write` 校验所有权后在事务外查询 Provider 并物化 Media，再写 Library；需要 `Idempotency-Key`。
- 在线元数据不可用时，若持有可信快照标题，可建立 `minimal` 媒体；无任何可信标题则该次导入产生可解释失败项，不静默丢弃收藏事实。
- 普通用户不会获得 `catalog.maintain`；维护型物化入口仅内部受信逻辑（Merge commit、Archive 数据集安装）使用。

### 9.4 来源仲裁与新鲜度

- 展示字段由 `field_resolution` 确定性选择：Source priority → 上游 `source_updated_at` 是否存在 → 上游时间倒序 → 本地 `fetched_at` 倒序 → `source_id` 升序。
- 旧 Archive 重导不会无条件覆盖在线 API 值；`archive.legacy`/`provider.legacy` 表示迁移前无法区分来源的历史值。
- `GET /api/v2/catalog/media/{id}?refresh=true&policy=auto` 在来源过期时按 TTL 触发在线刷新，失败保留旧数据；`offline_only` 下不刷新。

### 9.5 Archive 数据集管理

管理接口（要求本地 owner 的服务端 `catalog.manage`，MCP/Agent 不获得；job 查询与取消同样做 owner/tenant 校验）：

```powershell
GET  /api/v2/catalog/sources
GET  /api/v2/catalog/datasets?source_id=bangumi.archive
POST /api/v2/catalog/datasets/install     # body {source_id?, version?, archive_url?}，需 Idempotency-Key
POST /api/v2/catalog/datasets/uninstall   # body {source_id?, mode: deactivate|delete_version|delete_all, dataset_id?}
GET  /api/v2/catalog/jobs/{job_id}
POST /api/v2/catalog/jobs/{job_id}/cancel
```

数据源配置与启停走统一管理接口（`/api/v2/catalog/providers/{id}/actions/{action}`：`enable`/`disable`/`apply`/`download`/`update`/`import`/`cancel`/`check_update`/`test_connection`），持久化在 `source_settings`，无需重启即生效；`bangumi.api` 与 `bangumi.archive` 独立启停，共享 `bangumi` Provider 身份。

默认数据来源：内置 Archive 通过官方发布清单 `https://raw.githubusercontent.com/bangumi/Archive/master/aux/latest.json` 发现版本与 sha256（`OTAKUNEKO_CATALOG_ARCHIVE_URL` 仅作高级覆盖，必须 HTTPS 且 host 可信）。可信主机默认 `bangumi.github.io,github.com,objects.githubusercontent.com,raw.githubusercontent.com,release-assets.githubusercontent.com`（最后一个为 GitHub release 资产的 302 重定向目标；`OTAKUNEKO_CATALOG_ARCHIVE_TRUSTED_HOSTS` 设置后整体覆盖默认列表）；大小/超时/重定向上限见 `BackendConfig`。安装为后台 `business_jobs` 任务：下载 → 校验 → 构建独立 SQLite 索引 → 等待激活 → 激活后原子切换 active；构建失败保留旧 active。更新采用旁路构建，卸载只清理受管数据目录，不删除 Media Catalog 或 Personal Library。Archive 许可仍待人工确认，不随镜像分发，不提供公共再分发。

### 9.6 独立平台查询与本地查询分工（2026-11-26）

- 本地目录：`GET /api/v2/catalog/local-search`（`CatalogService.search_local`）只读本地 Media Catalog，不访问任何外部 Source，不物化、不写库；HTTP owner 请求含本人私有条目，Media MCP `media_search` 保持 public-only（私有经 `library_list`/`library_history`）。结果条目附带可选投影 `cover_url`/`display_title`/`community_rating`/`bangumi_id`（批次查询，无 N+1），前端可直接渲染结果卡片。
- Bangumi 平台查询：`GET /api/v2/bangumi/search?source_id=bangumi.public|bangumi.archive` 与 `GET /api/v2/bangumi/subjects/{external_id}` 由 `BangumiService` 经受管 Source Provider 执行，显式返回 `source_id`、`status/reason`、`freshness`、`dataset_version`；Archive 与在线不会互相静默回退。`GET /api/v2/bangumi/sources` 返回各 Source 的可用性与数据集状态，供前端选择来源。
- Agent 侧由独立 Bangumi MCP（`bangumi.api`/`bangumi.reviews`）负责在线 REST 与社区抓取；两者仅依赖 `bangumi.public`，Archive 离线能力不通过该 MCP 伪装提供。
- 候选加入收藏仍走 `POST /api/v2/library/collect`，经受管 Provider 物化后才产生本地 `media_id`；重复提交幂等。
- 仅需把平台候选变成可引用的本地媒体（不建收藏项）时走 `POST /api/v2/catalog/external-refs/materialize`：body `{provider, entity_type, external_id, language?}`，按外部身份幂等，返回 `{media, source_id, created, minimal, completeness}`；需要 `library.write`，展示元数据只来自受管 Provider 或既有快照，不接受客户端标题。前端聊天「搜索动画」的本地结果 <3 条时追加一次在线检索作兜底（两个独立入口，不做服务端联合搜索），在线候选被选为引用时调用该端点（C2-light）。
- 在线检索来源目录：`GET /api/v2/catalog/lookup-sources`（`CatalogService.lookup_sources`）动态投影已启用且具备 `lookup_search` 的在线源（`source_id`/`provider_id`/`label`/`priority`/`media_types`/`entity_kinds`/`catalog_persistence_allowed`/署名）。前端「查找作品」来源下拉与聊天搜索兜底默认源都由该目录驱动；新 Provider 注册并启用后自动出现，无需改前端名单。
- 通用单源检索：`GET /api/v2/catalog/lookup-sources/{source_id}/search?query&limit&language`（`CatalogService.search_source`）把受管 Provider 的 `ProviderSearchRequest`/`ProviderSearchPage` 无损投影给前端，仍保持每源独立、不做服务端联合搜索；`catalog_persistence_allowed=false` 的源（如 TMDB 只读预览）只展示结果，不提供「加入收藏」。
- 搜索结果卡片的「已收藏」徽标走 `POST /api/v2/library/lookup`（body `{media_ids}`，1–50 个），只返回当前 owner 的 `{media_id, library_item_id, status}`，未收藏条目静默忽略；避免逐条查询收藏态。
- `GET /api/v2/catalog/search` 仅保留为有界兼容入口，旧 `policy=auto` 主要由既有调用使用；Media MCP 与新前端不再调用，退役计划见 `docs/reports/source-provider-media-boundary-implementation-progress.md`。
