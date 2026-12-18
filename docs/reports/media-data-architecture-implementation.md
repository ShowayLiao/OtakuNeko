# 媒体数据架构实施报告（Catalog / Provider / Source / Personal Library / Interest Foundation）

- **日期**：2026-11-22
- **任务来源**：`docs/reports/catalog-provider-library-architecture-audit.md` 的 P0/P1 问题清单与产品契约
- **架构决策**：[ADR-0024](../adr/ADR-0024-media-source-separation-and-personal-history.md)
- **分支/基线**：`refactor/unified-tool-registration`，HEAD `1861045`；本次实施保留工作树中原有未提交修改，未执行 reset/clean/force push。

## 7.1 实施总览

| 阶段 | 状态 | 实际改动 | 关键契约 | 验证 |
|---|---|---|---|---|
| Stage 1 Media 物化与收藏闭环 | 完成 | `CatalogService.materialize_external_ref`、`MediaCollectionService.collect`、HTTP `POST /api/v2/library/collect`、Merge `mapping_missing → use_remote`（事务外物化 + 逐条事务）、`ProviderDescriptor.media_types` 扩展 | 外部身份 `(provider, entity_type, external_id)` 唯一；用户仅需 `library.write`；普通用户不获得 `catalog.maintain` | `test_media_collection.py`（collect/首购/mapping_missing）、`test_media_data_architecture_e2e.py` |
| Stage 2 收藏完整性 / 同步恢复 / 业务历史 | 完成 | `sync_runs` 持久化分页与续传、收藏字段扩展（tags/创建时间/privacy）、`personal_business_events` append-only、`remote_missing → keep_local/remove_local/skip`、`BusinessEventService` + `GET /api/v2/library/history` | 失败保 cursor；`complete` 仅游标耗尽；事件与状态同事务、`event_key` 幂等；首次导入 `occurred_at=NULL` | `test_sync_recovery.py`、`test_media_merge.py`、`test_media_collection.py` |
| Stage 3 Source 架构 / 新鲜度 / 查询策略 | 完成 | `SourceDescriptor/SourceRegistration`、`ProviderConfig.disabled_source_ids`、`build_registry(additional_sources)`、Source 维度持久化、`field_resolution` 确定性仲裁、搜索 `policy` 与 `queried/skipped/partial/freshness`、`refresh_media_if_stale`、cursor 绑定策略 | 同一媒体一个 Media ID；旧 Archive 不无条件覆盖 API；`offline_only` 零远程请求 | `test_providers.py`、`test_media_search.py`（14）、`test_stage04_provider_provenance.py` |
| Stage 4 Archive 独立索引与数据集管理 | 完成（可用） | 独立 SQLite `ArchiveIndex`（流式 ZIP/JSONL）、`catalog_datasets` 状态机、`business_jobs` lease/恢复、`ArchiveDatasetService`、`dataset_api.py`、前端设置中心 Archive 管理区 | 构建失败保留旧 active；查询不读未完成版本；卸载不删 Library；`catalog.manage` 仅本地 owner | `test_archive_index.py`（7）、`test_archive_datasets.py`（20）、`test_archive.py` |
| Stage 5 Personal Agent 数据接入与 Interest Foundation | 完成（数据基础） | `LibraryQueryService`、`BusinessEventSourceClient`、`InterestFoundationService`、MCP `library_query/library_stats/library_history/media_batch_get`、Business adapter capability 与 wire schema 同步 | owner 来自可信上下文；批量/分页有界；业务事件转 Evidence 幂等；不调用 LLM | `test_library_query.py`（5）、`test_business_evidence.py`（5）、`test_mcp_server.py`、`test_mcp_client_fixture.py` |

## 7.2 架构图（实际实现）

```mermaid
flowchart TD
    HTTP["HTTP API v2<br/>/catalog/* /library/* /merge-previews/*<br/>/catalog/datasets & jobs"]
    MCP["MCP Business Server<br/>10 read-only tools"]
    APP["Business Application<br/>http_api.py / dataset_api.py<br/>MCPReadTools + MCPIdentityMapper"]
    SVC["Business Services<br/>CatalogService · LibraryService · ProgressService<br/>AccountSyncService · MediaMergeService<br/>MediaCollectionService · BusinessEventService<br/>LibraryQueryService · InterestFoundationService"]
    JOBS["BusinessJobService / ArchiveDatasetService"]
    REG["Provider / Source Registry<br/>ProviderDescriptor + SourceDescriptor/Registration"]
    ONLINE["Online Sources<br/>bangumi.api (HTTP lookup, OAuth account connector)"]
    ARCHIVE["Offline Source<br/>bangumi.archive → independent SQLite index"]
    DB["Media Catalog<br/>media_items · media_external_refs<br/>media_titles/source_values/ratings/images (source_id)"]
    LIB["Personal Library<br/>library_items · progress_records<br/>library_tags · plans/calendar"]
    EVT["personal_business_events<br/>append-only, sequence cursor"]
    EVID["BusinessEventSourceClient<br/>Evidence (idempotency_key)"]
    AGENT["Personal Agent / Memory<br/>(existing MemoryReader & MCP boundaries)"]

    HTTP --> APP
    MCP --> APP
    APP --> SVC
    APP --> JOBS
    SVC --> REG
    JOBS --> ARCHIVE
    REG --> ONLINE
    REG --> ARCHIVE
    SVC --> DB
    SVC --> LIB
    SVC --> EVT
    EVT --> EVID
    EVID --> AGENT
    DB -. "resolved display fields (field_resolution)" .-> SVC
```

要点：搜索/详情只读 Catalog 与 Source；只有用户收藏、Merge commit、Archive 构建等受信用例才物化 `Media`；Source 刷新只写 Source 维度字段，个人 Library 与 `personal_business_events` 不被覆盖；Harness Core 不包含媒体业务逻辑。

## 7.3 数据库迁移

新增迁移（不改已执行旧迁移）：

- `backend/migrations/sqlite/0013_sources_events_jobs.sql`
- `backend/migrations/postgresql/0012_sources_events_jobs.sql`

变更内容：

| 类别 | 对象 | 说明 |
|---|---|---|
| 重建/改键 | `media_source_values` | 增加 `source_id` 并纳入主键 `(media_id, source_id, field_name)`；旧行回填 `"<provider>.legacy"` |
| 重建/改键 | `media_ratings` / `media_images` | `source_id` 纳入主键；`media_images` 增加 `source_updated_at` |
| 语义 | `media_titles.source` | 明确为 `source_id`（唯一约束已含该列）；FTS 内容表未重建 |
| 重建 | `remote_snapshots` | 移除 `entry_count ≤ 5000` CHECK（改为 `>= 0`） |
| 列扩展 | `remote_snapshot_items` | `remote_title`、`remote_media_type`（收藏 Mapped Media 的候选标题） |
| 重建 | `merge_selections` / `merge_decisions` | `choice` CHECK 增加 `remove_local` |
| 新表 | `personal_business_events` | append-only 业务历史，`sequence` 增量游标，`event_key` 唯一幂等 |
| 新表 | `sync_runs` | 收藏读取 run 的持久 cursor/phase/status/completeness |
| 新表 | `business_jobs` | 后台任务（lease/attempt/recover），部分唯一索引限制同 kind+provider 并发 |
| 新表 | `catalog_datasets` | Archive 数据集版本与 active 状态（部分唯一索引保证单 active） |
| 索引 | `library_items_owner_created`、`library_items_owner_rating` | Stage 5 历史/评分查询 |

回填与兼容：

- `media_source_values/media_ratings/media_images` 旧数据按 `<provider>.legacy` 归属，无法区分 API/Archive 时不做猜测。
- 迁移在隔离库验证：全新库 72 张表；升级路径（先 0001–0012 → 插入 legacy 行 → 应用 0013）后 legacy 行 `source_id='bangumi.legacy'`、版本号 1..13、`PRAGMA foreign_key_check` 无违规。
- SQLite 迁移需要重建被 FK 引用的表，因此 `SqliteDatabase.transaction(foreign_keys=False)` 支持迁移期关闭 FK，迁移完成后统一 `PRAGMA foreign_key_check`。

PostgreSQL：迁移与 SQL 使用同一 Repo/Executor 方言映射实现。已在真实 PostgreSQL 15（本机 Docker）的**独立空测试库** `otakuneko_arch_test` 上执行全量 `tests/backend`：**602 passed, 7 skipped**；skip 为 1 个需要本机客户端工具（psql/pg_dump）的备份恢复用例与 6 个仅在 Batch11-E gate 运行的 SQLite 长性能用例。用户既有的 `otakuneko` 库含无关旧表且无 schema ledger，仅用于诊断、未清空或写入；测试库为本次新建、可随时删除。

## 7.4 API / MCP 变化

HTTP（v2）：

| 方法/路径 | 变化 | 权限 |
|---|---|---|
| `GET /api/v2/catalog/search` | 新增 `policy`；响应新增 `policy/queried_sources/skipped_sources/freshness`；候选含 `source_id` | `catalog.read` |
| `GET /api/v2/catalog/media/{id}` | 支持 `?refresh=true&policy=`；响应含 `resolved_fields` 与各值 `source_id` | `catalog.read` |
| `POST /api/v2/library/collect` | 新增：Candidate 收藏（外部身份 → 物化 → Library） | `library.write` |
| `GET /api/v2/library/history` | 新增：业务事件增量查询 | `library.read` |
| `GET /api/v2/catalog/sources` | 新增：Source 与 active dataset 状态 | `catalog.manage`（仅本地 owner） |
| `GET /api/v2/catalog/datasets` | 新增：数据集版本列表 | `catalog.manage` |
| `POST /api/v2/catalog/datasets/install` | 新增：后台安装/更新，需 `Idempotency-Key`，返回 202 job | `catalog.manage` |
| `GET /api/v2/catalog/jobs/{job_id}` / `POST .../cancel` | 新增：任务状态与取消 | `catalog.manage` |
| `POST /api/v2/merge-previews`、`.../commit` | `mapping_missing` 可选 `use_remote`；完整快照 `remote_missing` 可选 `keep_local/remove_local/skip`；提交写业务事件 | `sync.read` / `sync.write` |
| `GET /api/v2/mcp/servers` | 新增：只读 MCP 目录（Core 可用性、configured/disabled、10 个只读工具及其 scope、provider/source 状态）；不返回内部 URL/secret | 登录会话 |

MCP（Business server，只读）：

- `media_search` 新增 `policy`；结果含来源覆盖状态。
- 新增 `library_query`、`library_stats`、`library_history`、`media_batch_get`；参数有界（limit ≤ 100、media_ids ≤ 50、event_types ≤ 16）。
- Browser Agent 的系统提示词不包含任何工具名、工具描述或参数说明，只保留跨工具行为规则（以工具结果作答、不虚构、不声称工具列表外能力、不把单页/部分结果当完整、不可信数据处理、交互工具使用规则）；工具名/描述/参数完全由本次请求的工具列表（函数定义，即 `CapabilityDefinition.description` 与 `input_schema`）承载，能力说明维护在 `harness_adapters/business/definitions.py` 与各原生工具定义中。因此关闭/未配置 Media MCP 时提示词完全不变、只减少工具列表条目；工具列表内容随实际授权的 capability 集合变化。
- 新增只读目录 `GET /api/v2/mcp/servers`：暴露 Core 可用性与业务 MCP 的 configured/disabled 状态、工具目录（capability_id/name/description/operation/required_scopes）与 provider/source 列表；不返回内部地址或密钥，工具授予仍由服务端决定。
- 前端 `/console/integrations` 与 `/console/integrations/mcp/media`、`.../providers/bangumi` 已从 fixture 改为读取该目录与真实账号绑定；第三方 MCP 仍仅为本地草稿（后端未提供外部 MCP 运行时）。
- Business harness adapter 的工具目录/能力/wire schema 已同步（10 个工具），目录不一致仍会 fail-closed。
- 写操作不通过 MCP 暴露；`catalog.manage` 只由 HTTP 适配层为本地 owner 服务端追加。

## 7.5 测试结果

实际执行的命令（均在 `backend/` 下，使用锁定 uv 环境；pytest 使用工作区 basetemp 规避本机临时目录 ACL 问题）：

```powershell
uv run --locked python -m pytest tests/backend -q -p no:cacheprovider --basetemp=.pytest-tmp-report
```

- 结果（SQLite 默认库）：**585 passed, 24 skipped, 1 warning**（214.33s）。skip 为 18 个 `OTAKUNEKO_TEST_POSTGRES_DSN` 未配置的 PG 用例与 6 个仅在 Batch11-E gate 运行的 SQLite 长性能用例。
- 结果（真实 PostgreSQL）：设置 `OTAKUNEKO_TEST_POSTGRES_DSN=postgresql://…/otakuneko_arch_test` 并加 `--extra postgresql` 后运行同一命令：**602 passed, 7 skipped, 1 warning**（279.58s）。skip 为 1 个需要 psql/pg_dump 的备份恢复用例与 6 个性能 gate 用例；说明 PG 迁移、Repository、Catalog/Library/Merge/业务事件与 MCP 路由在真实 PG 上可运行。
- 分组细化：
  - `pytest tests/backend/integration tests/backend/contracts`：329 passed, 15 skipped（195.48s）。
  - `pytest tests/backend/contracts tests/backend/architecture tests/backend/security tests/backend/unit`：349 passed, 7 skipped。
  - `pytest tests/backend/integration`（含全部业务集成）：205 passed, 8 skipped。
  - 定向：`test_media_collection.py` 3；`test_media_data_architecture_e2e.py` 2；`test_library_query.py` 5；`test_business_evidence.py` 5；`test_archive_index.py` 7；`test_archive_datasets.py` 20；`test_media_search.py` 14；`test_mcp_directory_api.py` 3。
  - MCP 目录/系统提示词相关定向：`test_http_media.py`、`test_mcp_directory_api.py`、`test_mcp_server.py`、`test_browser_agent_media_tools.py`、`test_mcp_client_fixture.py`、`test_mcp_internal_harness.py`、`contracts/test_providers.py` → 33 passed。
- ruff：`uv run --locked python -m ruff check src tests/backend` → All checks passed（用户并行 WIP 的 `test_memory_forget.py`/`personal_forget_support.py` 既有 lint 问题已在协作中由对应会话处理，本任务未回退其改动）。
- 前端：`npx tsc --noEmit` 通过；`npx eslint <changed>` 通过；`npx vitest run src/features/Integrations` → validation.test.ts 19 passed。Integrations 页面已接入真实目录 API（`frontend/src/services/v2/mcp.ts`）。`DataSettings.test.tsx` 仍为 HEAD 既有 stale 失败（断言按钮/告警数量与组件不符），本次未改其断言。
- 未验证项：真实 Bangumi API/Archive 下载与 OAuth（离线 fixture/Fake 代替）；浏览器端 E2E 视觉验收（仅类型/静态检查与单测）；Archive 实际大文件性能指标；第三方（外部）MCP 运行时配置（后端未提供，前端仍为本地草稿）。

E2E 场景覆盖：

| 场景 | 覆盖情况 |
|---|---|
| E2E-1 首次导入 | 通过：`test_media_collection::test_first_import_materializes_missing_media_and_keeps_history`（mapping_missing → use_remote → Media+Library+Progress+`library.imported`） |
| E2E-2 搜索并收藏 | 通过：collect 物化复用、重复请求不产生第二 Media/Library |
| E2E-3 评分冲突 | 通过：`test_media_data_architecture_e2e::test_e2e_first_import_then_rating_conflict_requires_explicit_choice`（首购写 baseline；第二次 preview `both_changed`，未确认不改本地；use_remote 后历史 8→10） |
| E2E-4 来源新鲜度 | 部分覆盖：Source 维度共存与确定性仲裁由 `test_stage04_provider_provenance.py` 覆盖；`offline_only`/刷新由 `test_media_search.py` 覆盖；未用真实 Archive+API 数据做对拍 |
| E2E-5 Archive 更新失败 | 通过：`test_archive_datasets` 构建失败保留旧 active、任务状态可查询、重试不破坏旧数据 |
| E2E-6 兴趣分析输入 | 通过：`test_e2e_interest_input_uses_local_library_only`（无 Provider 调用、按游标增量、owner 隔离） |

## 7.6 遗留问题

必须修复（本任务范围外，但影响使用）：

- 无。

可后续优化：

1. `DataSettings.test.tsx` 在 HEAD 即为 stale 失败用例（断言按钮/告警数量与组件不符），需单独更新测试或组件。
2. Archive 数据集前端只做最小状态展示与轮询，未做版本回滚/手动指定本地路径 UI。
3. `sync_runs` 尚无查询 API（仅作为持久化续传状态）；如需运维可见性可补 GET。
4. 首次导入后的 baseline 通过 `merge_decisions` 隐式表达；未提供管理端历史 baseline 查询 UI。
5. 真实 PostgreSQL 已在本机独立测试库验证；正式部署仍需按目标环境重新执行迁移与备份恢复（备份恢复用例需 psql/pg_dump，本轮 skip）。
6. 外部（第三方）MCP 的运行时配置尚未实现：前端页面保留本地草稿，无后端 OAuth/连接代理。

需要外部条件：

1. Archive 的使用与再分发许可待人工确认；确认前不默认启用远程安装源、不随镜像分发。
2. 真实 Bangumi 账户授权与真实 Archive 文件验证需要测试账户与文件，本次以离线 fixture 代替。

## 7.7 建议人工 Review 的重点（≤10）

1. `backend/migrations/sqlite/0013_sources_events_jobs.sql` / `backend/migrations/postgresql/0012_sources_events_jobs.sql`：表重建、legacy 回填、CHECK 放宽、唯一索引（迁移安全与数据保留）。
2. `backend/src/otakuneko_services/field_resolution.py`：展示标题/来源值的确定性排序规则（来源仲裁是否满足产品预期）。
3. `backend/src/otakuneko_services/catalog.py`：`_persist_entity`/`_recompute_display`/`materialize_external_ref`/`search` policy 分支（身份唯一性、事务外网络调用、cursor 与策略绑定）。
4. `backend/src/otakuneko_services/media_merge.py`：`mapping_missing` 物化、`remove_local` 删除与事件、首购 baseline 写入（用户状态覆盖与幂等）。
5. `backend/src/otakuneko_services/library.py` / `progress.py`：业务事件与状态更新的同事务边界、事件 `event_key` 幂等。
6. `backend/src/otakuneko_backend/http_api.py`：`catalog.manage` 仅本地 owner 服务端追加、collect/history 路由权限边界。
7. `backend/src/otakuneko_services/archive_datasets.py` + `archive_index.py`：active 原子切换、失败保留旧版、ZIP/下载安全（路径穿越、大小、重定向、校验）。
8. `backend/src/otakuneko_services/library_query.py` + `interest_foundation.py`：owner 隔离、有界批量、不调用 LLM 的结构化输入契约。
9. `backend/src/harness_adapters/business/definitions.py`：MCP 工具目录/wire schema 与 server 精确一致（fail-closed 语义）。
10. `frontend/src/app/collections/page.tsx`、`frontend/src/features/Settings/DataSettings.tsx`：Candidate 收藏与 Merge/Archive 交互的按钮状态、错误反馈与权限可用性。
