# ADR-0037：TMDB 显式导入的受控写入边界

- 状态：Accepted（2026-12-04）；Batch16 实施完成。TMDB 仍默认停用；导入能力要求部署许可、`tmdb.api` 启用与 Token 就绪；搜索、自动刷新、封面补全与批量导入仍只读。
- 日期：2026-12-04
- 依据：[TMDB 手动导入工作包](../superpowers/plans/2026-12-04-tmdb-manual-import.md)（Batch16）。[ADR-0006](ADR-0006-provider-capabilities-and-storage.md)（Provider 能力与存储策略）、[ADR-0012](ADR-0012-external-media-readonly-and-local-merge.md)（外部媒体只读与本地合并）、[ADR-0029](ADR-0029-source-provider-and-media-business-boundaries.md)（Source Provider 与业务边界）、[ADR-0034](ADR-0034-agent-media-collect.md)（Agent 受控 collect 契约）、[Provider 能力与来源条件矩阵](../compatibility/provider-matrix.md) §10。
- 上游：[TMDB 源服务计划](../superpowers/plans/2026-12-01-tmdb-source-service.md)（任务 1–4，`catalog_persistence_allowed=false` 已落地）、[TMDB Agent 接入工作包](../superpowers/plans/2026-12-02-tmdb-agent-access.md)（Batch15，只读 MCP）。用户于 2026-12-04 选定「方案 A：从 TMDB 预览显式导入为本地媒体，之后可收藏/记进度」。

## 背景

- TMDB 已作为受管 Source（`tmdb.api`）接入 Business HTTP 与只读 MCP，但 `tmdb-online-v1` 的 `catalog_persistence_allowed=false` 使所有目录写入路径（物化、外部引用绑定、ensure、批量导入、自动刷新、封面补全）以 `storage_policy_blocked` 拒绝。
- 用户需要「把 TMDB 预览导入本地库并收藏/记进度」。TMDB 没有账户收藏同步语义，唯一可行路径是复用现有 trusted 写入用例：`CatalogService.materialize_external_ref`（元数据来自服务端 Provider lookup）→ `_persist_entity`（单事务原子写）→ `MediaCollectionService.collect` → `LibraryService.add`（HTTP `POST /api/v2/library/collect`）。
- 若直接把 `catalog_persistence_allowed` 改为 `true`，搜索、自动刷新与封面补全都会开始落库，违反「外部来源只读、写入必须显式」的既有基线（ADR-0012/ADR-0029）。

## 决策

1. **新增显式导入策略位，默认拒绝。** `StoragePolicy` 增加 `explicit_import_allowed: bool = False`（位于 `catalog_persistence_allowed` 之后）。`catalog_persistence_allowed` 仍是自动/后台写入总开关；`explicit_import_allowed` 只授权 trusted user action 经 `materialize_external_ref`/collect 物化一次，不授权搜索落库、自动刷新、封面补全或批量导入。只有 `tmdb-online-v1` 设为 `true`，其余来源保持默认 `false`。
2. **唯一显式写入口复用现有用例。** 不新增 HTTP 路由、不新增遥测或第二套物化通路；前端只调用既有 `POST /api/v2/library/collect`（`provider="tmdb"`、`entity_type="movie"|"tv"`、`external_id`）。`materialize_external_ref` 的公开签名、幂等语义与 `MaterializationResult` 不变。
3. **门禁分层。** `materialize_external_ref` 使用 `_require_user_import(descriptor)`（`catalog_persistence_allowed or explicit_import_allowed`）；`_persist_entity(..., explicit_import=False)` 在共享入口二次校验 `catalog_persistence_allowed or (explicit_import and explicit_import_allowed)`。`link_external_ref`、`ensure_external_entity`、`refresh_media`、`refresh_media_if_stale`、`_refresh_cover`、`import_entities` 保持 `explicit_import=False`，继续拒绝 TMDB。
4. **信任边界不变。** 客户端只提供外部身份三元组；标题/简介/日期/评分/图片 URL 全部来自服务端 Provider lookup；owner/tenant 来自服务端 `ExecutionContext`；显式导入仍需 `library.write`，客户端不得提供标题、URL、owner 或 `source_id`。TMDB 响应仍是外部不可信数据。
5. **字段范围按来源策略。** 只写 `tmdb-online-v1` 允许的最小归一化字段（标题/原名、简介、发行/首播日期、时长、来源评分）与图片 URL（不下载图片）；缓存语义沿用 30 天字段 TTL、180 天保留上限；预览与已导入详情展示 TMDB 署名通知。
6. **幂等与冲突。** 物化按 `(provider, entity_type, external_id)` 幂等：重复点击/同 `request_key` 重放返回既有 media 与 `reused_media=true`，不新增行；同一候选不同 key 重复收藏返回 `conflict`/`duplicate_library_item`，前端提示并打开既有条目，不做自动去重或自动合并（跨来源重复仍走手动合并，ADR-0012）。
7. **导入是快照，不自动刷新。** `tmdb-online-v1` 的自动刷新仍被禁用；重新导入按 external ref 返回 existing，不更新字段。后续如需「显式刷新已导入条目」，须另立契约与工作包。
8. **许可与开关 fail closed，Agent 导入不在本批。** 导入要求部署者确认 TMDB Terms（非商业、非 ML/AI 关联、署名、缓存 ≤6 个月；持久化判断由部署者承担）+ `OTAKUNEKO_TMDB_READ_ALLOWED=true` + `tmdb.api` 启用 + Token 就绪；任一不满足即返回稳定错误且不产生外呼。Agent 侧 `library_collect` 已在 ADR-0034 工作包实现（MCP 注册 `backend/src/otakuneko_backend/mcp/write_tools.py`、本地包装 `backend/src/otakuneko_services/local_writes.py`，内部 `POST /internal/v1/library/collect` 复用同一 `MediaCollectionService.collect`），但本批不新增/不启用 Agent 写路径；TMDB 因同一策略位自动可用，仍需另行验收（2026-12-07 修订，同步 B06 §6）。

## 备选方案

| 方案 | 结果 |
| --- | --- |
| 直接 `catalog_persistence_allowed=true` | 拒绝。会让搜索、自动刷新与封面补全自动落库，违反「外部来源只读、写入显式」基线。 |
| 新增专用 `POST /api/v2/tmdb/import` | 拒绝。引入第二套物化通路、身份与幂等语义，绕过 `MediaCollectionService.collect` 的受信用例（ADR-0034 已拒绝同类方案）。 |
| 新增 `catalog_import` capability + importer | 拒绝。`CatalogImport` 是 archive manifest 流式导入协议，不适合在线单条显式导入；会误导 `import_entities` 语义。 |
| TMDB 账户收藏同步 | 不适用。TMDB 无本地账户收藏语义，也不接入 `session_id` 用户 API。 |
| Agent 一并开放 TMDB 导入 | 推迟。Agent 写工具（ADR-0034 `library_collect`）已实现但不在本批范围；本批只覆盖 Web 手动导入，Agent 侧导入需另行验收（2026-12-07 修订）。 |

## 影响

- 代码：`backend/src/otakuneko_services/provider_contracts.py`（字段 + docstring）、`catalog.py`（`_require_user_import`/`_persist_entity` 门禁）、`backend/src/otakuneko_infrastructure/providers/tmdb/registration.py`（`explicit_import_allowed=true`）、`tmdb/lookup.py`（评分映射与标题语言修正）；前端 `FindWorksPanel.tsx`、`tmdbPreview.ts`、`TmdbCandidatePreview.tsx`。不新增 HTTP 路由、不新增环境变量、不新增 migration、不改 MCP 契约与默认值。
- 测试：新增 `backend/tests/backend/integration/test_tmdb_manual_import.py`；扩展 `tests/backend/contracts/test_providers.py`、`tests/backend/integration/test_catalog_routing.py`、`tests/backend/integration/test_media_collection.py`、`frontend/src/components/collection/FindWorksPanel.test.tsx`。
- 文档与门禁：本 ADR、`docs/compatibility/provider-matrix.md` §10、`docs/runbooks/business-backend.md`、`backend/scripts/batches.json` 的 `Batch16`、`docs/reports/TMDB-Manual-Import.md`。
- 已知限制：导入后不自动刷新；跨来源重复靠手动合并；缓存到期清理任务需确认不删除用户导入的 media/Library 行（只允许清 source_values/images）；真实 TMDB smoke 默认 NOT RUN。

## 验收

实施时按 `docs/reports/TMDB-Manual-Import.md` 记录实际命令与结果：

- 契约：`StoragePolicy` 默认 `explicit_import_allowed=false`；TMDB 为 `catalog_persistence_allowed=false` + `explicit_import_allowed=true`；其它来源不变。
- 目录：显式 materialize 成功且只外呼 1 次；`ensure/link/import/refresh/封面补全` 仍 `storage_policy_blocked` 且 0 外呼；停用源不产生外呼。
- HTTP：`POST /api/v2/library/collect` 201/幂等/冲突；`GET /api/v2/catalog/media/{id}` 可回读；Token 不回显；搜索不落库。
- 前端：TMDB 预览出现导入操作并传参正确；成功后打开本地详情；署名展示。
- 门禁：`uv run --locked python scripts/check.py --batch Batch16`；真实 smoke 未获授权前记 NOT RUN。
