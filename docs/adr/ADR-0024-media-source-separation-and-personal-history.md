# ADR-0024：媒体 Provider/Source 分离、来源级字段仲裁与个人业务历史

- **日期**：2026-11-22
- **状态**：Accepted（已落地，实施与测试结果见 [媒体数据架构实施报告](../reports/media-data-architecture-implementation.md)）
- **依据**：[ADR-0005 媒体身份与进度](ADR-0005-media-identity-and-progress.md)、[ADR-0006 Provider 能力与存储策略](ADR-0006-provider-capabilities-and-storage.md)、[ADR-0007 媒体库与同步](ADR-0007-media-library-and-sync.md)、[ADR-0012 外部媒体只读与本地 Merge](ADR-0012-external-media-readonly-and-local-merge.md)、[ADR-0013 Provider Registry 与标题来源](ADR-0013-provider-registry-and-title-provenance.md)

## 背景

原实现把「数据身份」（Provider）与「获取方式」（在线 API / 离线 Archive）混为一谈：`ProviderConfig` 同时承载 `base_url/api_key/access_token` 与 `archive_paths`；`media_source_values`、`media_ratings`、`media_images` 只按 `(provider, ...)` 存储，Bangumi API 与 Bangumi Archive 对同一字段互相覆盖；展示标题由 `updated_at` 排序决定，等于让最后一次写入随机仲裁；搜索采用 `slots = limit - local_count` 的 local-first 填充，本地满页时不查远程且仍宣称结果完整；用户个人评分/状态/进度原地覆盖，没有任何可增量消费的业务历史；Archive 依赖「整包 staging 后一次性物化全部媒体」，不能作为可独立安装/更新的本地数据集使用。此外，用户侧只有 `library.write` 等常规 scope，而 Catalog 物化入口要求 `catalog.maintain`，导致候选收藏与首次收藏导入在产品链路不可达。

## 决策

1. **Provider 与 Source 分离。** Provider 继续表示外部身份与领域能力；Source 表示具体获取方式（`online_api` / `offline_archive`）。新增代码级 `SourceDescriptor(source_id, provider_id, kind, capabilities, media_types, entity_kinds, priority, default_ttl_seconds, enabled_by_default, label)`、`SourceRegistration(source, lookup, importer)`；`ProviderRegistration` 未显式声明 Source 时按 `"<provider>.api"`（lookup）与 `"<provider>.archive"`（catalog_import）派生，显式声明时按 `source_id` 合并。`ProviderConfig` 增加 `disabled_source_ids`，`build_registry(additional_sources=...)` 允许组合根注入离线 Archive 的 lookup Source。本阶段不引入数据库驱动的动态插件系统。

2. **外部身份唯一性不变。** `media_external_refs` 仍以 `(provider, entity_type, external_id)` 为唯一键，Source 不进入媒体身份。API 与 Archive 对同一作品解析到同一个 Media ID；切换或卸载 Archive 不重新生成 Media ID、不重建 Personal Library 外键。

3. **公共元数据按 Source 维度并存。** 迁移 SQLite `0013` / PostgreSQL `0012` 为 `media_source_values`、`media_ratings`、`media_images` 增加 `source_id` 并纳入主键；`media_titles` 的 `source` 列语义明确为 `source_id`（唯一约束已含该列）；旧数据回填为 `"<provider>.legacy"`，不猜测原始 API/Archive 归属。`media_external_refs`、`broadcast_slots`、`media_relations` 保持 Provider 级。

4. **确定性字段仲裁。** 新增 `field_resolution.resolve_title` / `resolve_source_value`：优先级为「Source priority（在线 API 100，Archive 200）→ 有可信上游时间优先 → 上游时间倒序 → 本地观察时间倒序 → `source_id` / `title_type` 升序」。`fetched_at` 只表示本系统获取时间，`source_updated_at` 必须来自上游；Archive 发布时间不得冒充单作品更新时间。`CatalogService._recompute_display` 在每次持久化后用该规则重算 `canonical_title` / `canonical_title_source` / `original_language` / `release_year`，`get_media` 返回 `resolved_fields` 与各值的 `source_id`、`freshness`。用户 `custom_title` 仍是 Library 层独立覆盖，不参与 Catalog 仲裁。

5. **（历史决策；通用搜索行为由 ADR-0029 局部替代。）搜索策略与召回范围分离。** 当时 `CatalogSearchRequest.policy ∈ {auto, local_preferred, online_preferred, offline_only}`；`auto`/`online_preferred` 在预算内查询全部符合条件的启用 Source 后按身份去重排序，`local_preferred` 保留本地优先并只查询未填满的 Source，`offline_only` 严格不发远程请求（含详情补全与 refresh）。结果显式返回 `policy`、`queried_sources`、`skipped_sources`、`partial`、`freshness`，cursor digest 包含策略与 Source 游标，避免跨策略重放漏项/重复。该历史行为仅在迁移兼容期保留；新的 Media MCP `media_search` 为本地目录查询，平台搜索由显式 Provider/Source 能力负责。Source 身份、字段 freshness 与失败保留规则仍然有效。详见 [ADR-0029](ADR-0029-source-provider-and-media-business-boundaries.md)。

6. **可信物化入口。** 新增 `CatalogService.materialize_external_ref`（服务端以 `library.write` 校验所有权后执行 Provider 查询与物化，网络调用在事务外；在线元数据不可用且持有可信快照标题时建 minimal Media）与 `MediaCollectionService.collect`（Candidate 收藏：外部身份 → 物化 → Library 写入）。普通用户不获得 `catalog.maintain`；Merge 的 `mapping_missing` 由用户在 Preview 显式选择 `use_remote`，commit 前在事务外用同一物化器补齐 Media，再逐条事务完成 Library/Progress 写入，失败项产生独立 failed receipt。

7. **个人业务历史 append-only。** 新表 `personal_business_events`：`sequence` 作为增量游标，`event_key` 保证同一次操作重放不重复；记录 owner/media/entity/event_type/old/new/occurred_at/recorded_at/source/request_key/operation_id/source_reference。`LibraryService.add/update/remove`、`ProgressService.put/set_unit_states/delete_record`、Merge commit 与新收藏入口在同一事务边界内写事件；首次导入写 `library.imported` 且 `occurred_at = NULL`，不伪造为当天行为；真实本地修改使用当前时间。读取通过 `BusinessEventService`（owner 隔离、游标/时间/媒体/事件类型过滤、有界分页）。

8. **同步恢复与远程取消。** `remote_snapshots` 移除 `entry_count ≤ 5000` 上限；新增 `sync_runs` 持久化分页游标与阶段状态，失败保留 cursor 可续传，`complete` 仅在游标耗尽时成立。完整快照下 `remote_missing` 提供 `keep_local / remove_local / skip`，删除必须由用户确认并保留 Media 与历史事件；不完整快照不产生远程删除结论。

9. **Archive 成为独立数据集。** Archive 以独立 SQLite 索引存在（`catalog_datasets` 记录 `staged → building → ready → active`，旧 active 原子 superseded），由 `business_jobs`（lease/attempt/recover_stale）驱动流式 ZIP/JSONL 解析与构建；`ArchiveIndexLookup` 作为 `bangumi.archive` Source 接入 CatalogService，查询与物化分离，不把全量 Archive 灌入 Media Catalog。管理路由要求仅本地 owner 服务端可获得的 `catalog.manage`，MCP/Agent 不可获得。

10. **个人数据接入与兴趣基础。** 新增 `LibraryQueryService`（有界过滤/游标/统计/媒体批量）、`BusinessEventSourceClient`（业务事件 → 可追溯、幂等 Evidence）、`InterestFoundationService`（结构化分析输入，不调用 LLM）；MCP 只读工具 `library_query`、`library_stats`、`media_batch_get`、`library_history` 受现有身份映射与 owner 隔离约束。

## 适用范围

适用于 OtakuNeko 业务服务、Business Application 与 HTTP/MCP 适配层。Harness Core 不引入媒体业务逻辑；Provider/Source 注册仍为代码级配置，不新增数据库注册表；v1 Run、Journal、审批与 Identity 语义不变。

## 已知边界

- PostgreSQL 迁移与核心 SQL 已按方言实现；已在本机 Docker PostgreSQL 15 的独立空测试库执行全量 `tests/backend`（602 passed / 7 skipped），正式目标环境仍需复跑迁移与备份恢复。
- Archive 使用与再分发的许可仍需人工确认；默认仅在显式配置本地安装源时启用，不随发布镜像分发，也不提供公共再分发服务。
- 首次导入后的历史无法回溯；`source_updated_at` 仅在上游明确提供时写入。
- `insurance`/`Interest Engine` 的自动学习默认关闭，本次仅交付确定性数据与输入契约。
