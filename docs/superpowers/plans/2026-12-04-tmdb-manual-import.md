# TMDB 手动导入工作包（Batch16）

> 状态：已实施（Batch16，2026-12-04，未提交 commit；验收结果见 [TMDB 手动导入报告](../../reports/TMDB-Manual-Import.md)）。用户已于 2026-12-04 选定方案 A：**从 TMDB 预览显式导入为本地媒体，之后可收藏/记进度；搜索与自动刷新仍不落库**。
>
> 上游：[TMDB 源服务计划](./2026-12-01-tmdb-source-service.md)（任务 1–4 已完成，`catalog_persistence_allowed=false`）、[TMDB Agent 接入工作包](./2026-12-02-tmdb-agent-access.md)（Batch15 已完成）。本工作包只新增「用户显式导入本地目录」这一条写入路径，不改变搜索/详情/Agent 只读语义。
>
> 阅读基线：`ARCHITECTURE.md`、`CONTRACTS.md`、`docs/adr/ADR-0001.md`、`docs/adr/ADR-0006-provider-capabilities-and-storage.md`、`docs/adr/ADR-0012-external-media-readonly-and-local-merge.md`、`docs/adr/ADR-0029-source-provider-and-media-business-boundaries.md`、`docs/adr/ADR-0034-agent-media-collect.md`、`docs/migration/MIGRATION.md`、`docs/migration/backend-work-package-rules.md`。条款与来源矩阵见 `docs/compatibility/provider-matrix.md`。

## 1. 背景与现状

- TMDB 已作为受管 Source（`tmdb.api`）接入 Business HTTP（5 条 `/api/v2/tmdb/*`）与 Agent 只读 MCP（`otakuneko-tmdb`，Batch15）。
- `tmdb-online-v1` 策略当前 `catalog_persistence_allowed=false`：搜索/预览可用，但物化、外部引用绑定、目录维护、批量导入、自动刷新、封面补全全部以 `storage_policy_blocked` 拒绝（`backend/src/otakuneko_services/catalog.py:1772` 的 `_require_catalog_persistence`）。
- 已有的可信写入链路已经存在，不需要新建第二套：
  - `CatalogService.materialize_external_ref`（`catalog.py:1032`，trusted user action 入口，只需 `library.write`，元数据来自服务端 Provider lookup）与 `_persist_entity`（`catalog.py:1539`，原子写 media/external_ref/titles/source_values/ratings/images）；
  - `MediaCollectionService.collect`（`backend/src/otakuneko_services/media_collection.py`）= materialize + `LibraryService.add`，对应 HTTP `POST /api/v2/library/collect`（`http_api.py:3665`）；
  - 前端 `libraryService.collectCandidate` 已被 Bangumi/通用在线来源使用（`frontend/src/components/collection/FindWorksPanel.tsx:370,450`）。
- 阻碍只有策略开关：`registration.py:18` 的 `catalog_persistence_allowed=False`，且 `_persist_entity` 在共享入口二次校验。TMDB 预览目前明确不提供 collect（`FindWorksPanel.tsx:427-448`、`frontend/src/services/media/tmdbPreview.ts` 头注释）。
- 因此本工作包是「策略与门禁的最小扩展 + 前端接入」，不是重写导入服务。

## 2. 目标与非目标

### 目标

1. TMDB 作品预览窗口提供「导入并收藏」显式操作；成功后生成真实本地 `media_id` 与 Library item，可继续使用现有收藏状态/进度/评分/笔记/标签能力。
2. 保持自动路径只读：搜索、搜索驱动的引用绑定、自动刷新、封面补全、批量导入、ensure/link 仍拒绝 TMDB；只有用户显式导入可写。
3. 复用现有可信物化与收藏用例（`materialize_external_ref` → `_persist_entity` → `LibraryService.add`），不新增第二条物化通路、不新增外部写接口。
4. 署名与条款落地：预览与已导入详情展示 TMDB 署名通知；仅保存策略允许的最小字段与图片 URL，不下载图片、不做衍生数据集、缓存语义沿用 `tmdb-online-v1`（30 天字段 TTL、6 个月上限）。
5. 双数据库（SQLite/PostgreSQL）与离线可重复测试；真实 TMDB smoke 默认 NOT RUN。

### 非目标

- 不做自动导入、批量导入、全量镜像、定期同步；不接 TMDB 账户收藏同步（TMDB 无本地账户收藏语义）。
- 不做 Agent/MCP 的导入写工具。Agent 侧收藏工具是 ADR-0034 的 `library_collect`（已在 Agent 工作包实现：`backend/src/otakuneko_backend/mcp/write_tools.py` 注册、内部 `POST /internal/v1/library/collect` 复用同一 `MediaCollectionService.collect`）；本批仍不新增/不启用 Agent 写路径，TMDB 会因同一策略位自动可用但需另行验收（2026-12-07 修订）。
- 不做跨来源自动去重/自动合并；仍用现有手动合并（ADR-0012）。不做离线导入（Provider 必须在线）。
- 不做图片下载/代理/本地缓存，不做自动到期清理新任务，不改 Docker 侧车，不改变 Batch15 的只读 MCP 契约。
- 不做导入后自动刷新（见 §9 风险与 v2 建议）。

## 3. 准入前提

- **用户决策（2026-12-04）**：选择方案 A，并由部署者承担 TMDB 条款判断——非商业、非 ML/AI 关联用途、按 Terms 署名、缓存不超过 6 个月。实施时把该决定记录到 `docs/compatibility/provider-matrix.md` §10 与 `docs/adr/ADR-0037-tmdb-explicit-import.md`。
- **启用组合（全部满足才可导入）**：`OTAKUNEKO_TMDB_READ_ALLOWED=true` ∧ `tmdb.api` 已启用 ∧ Token 已配置（Web 数据源页或 `OTAKUNEKO_TMDB_READ_ACCESS_TOKEN`）。
- **默认值不变**：TMDB 仍默认停用、Agent 仍默认关闭；本工作包不新增环境变量，不把任何默认值改成开启。条款不满足时本工作包 Park 或保持导入不可用。

## 4. 架构与数据流

```text
FindWorksPanel（来源 tmdb）→ 搜到候选 → 打开共享详情窗（TmdbCandidatePreview）
  └─ 用户点击「导入并收藏」
       └─ POST /api/v2/library/collect
            { provider: "tmdb", entity_type: "movie"|"tv", external_id, status: "planned" }
            └─ MediaCollectionService.collect
                 ├─ CatalogService.materialize_external_ref
                 │    ├─ 显式导入门禁 _require_user_import(descriptor)
                 │    ├─ Source Registry 快照 → TmdbLookup.get_entity(ProviderDetailRequest)
                 │    ├─ normalize_provider_entity
                 │    └─ _persist_entity(explicit_import=True)：media + external_ref +
                 │       titles + source_values + ratings + 图片 URL（按 tmdb-online-v1）
                 └─ LibraryService.add(owner, media_id, status/rating/notes/tags)
       └─ 返回 CollectedMedia；前端关闭预览并打开真实详情（可改收藏状态/进度）
```

- **为什么复用 collect**：它与 Bangumi/通用在线来源走同一份 trusted materialization、幂等键与个人库语义；新增专用导入 API 会引入第二套身份证与审计旁路（ADR-0034 备选方案已明确拒绝）。
- **信任边界**：客户端只提供外部身份三元组；标题/封面/字段全部来自服务端 Provider lookup；owner/tenant 来自服务端 `ExecutionContext`；TMDB 响应仍是不可信第三方数据。
- **幂等**：物化按 `(provider, entity_type, external_id)` 幂等（重复点击返回既有 media）；Library 写入按 `request_key` 幂等；同一候选不同 key 重复收藏返回 `conflict`（前端提示已收藏并打开既有条目）。

## 5. 安全不变量

1. 自动写入路径门禁不变：`link_external_ref`、`ensure_external_entity`、`refresh_media`、`refresh_media_if_stale`、`import_entities`、封面补全继续按 `catalog_persistence_allowed` 拒绝；只有 `materialize_external_ref`（及调用它的 collect）可按 `explicit_import_allowed` 放行。
2. 新策略位默认 `False`，只有 TMDB 的 `tmdb-online-v1` 设为 `True`；其它来源行为不变。
3. 显式导入仍要求 `library.write`（由 `materialize_external_ref` 与 `LibraryService.add` 各自校验），身份/租户来自服务端上下文，客户端不得提供标题、URL、owner 或 `source_id`。
4. 参数两层校验：`ProviderEntityRef` 长度约束；TMDB 的 `entity_type` 必须是 `movie`/`tv`（`TmdbLookup.get_entity` 拒绝其它值）；`external_id` 纯数字长度受限；服务端强制 `include_adult=false`。
5. 每次派发前检查 Source 启用状态与 Source Registry 快照；撤销/停用后新请求不得再外呼（已存在数据按现有过期/禁用策略处理）。
6. 凭据与 upstream payload 不进入日志、SSE、事件、工具结果或设置响应；错误码脱敏，资料响应 `Cache-Control: no-store`。
7. 只写本地、不写 Provider；导入失败（lookup 失败/事务失败）返回稳定错误码，不产生半条目录行（`_persist_entity` 在单事务内）。
8. 重复导入不得创建第二条 media：以 external ref 唯一性兜底；不同 `request_key` 的重复收藏归为 `conflict`。

## 6. 任务分解

顺序：P0 → P1 → P2 → P3 → P4 → P5。P3（前端）可在 P1 完成后与 P2 并行。

### P0 策略位与来源注册

文件：

- `backend/src/otakuneko_services/provider_contracts.py`
- `backend/src/otakuneko_infrastructure/providers/tmdb/registration.py`
- `docs/compatibility/provider-matrix.md`

实现要点：

1. `StoragePolicy` 新增 `explicit_import_allowed: bool = False`（放在 `catalog_persistence_allowed` 之后），docstring 说明：`catalog_persistence_allowed` 是自动/后台写入总开关；`explicit_import_allowed` 只允许可信用户动作（`materialize_external_ref`/collect）物化，不授权搜索自动写入、刷新、封面补全或批量导入。
2. `TMDB_POLICY = StoragePolicy(..., catalog_persistence_allowed=False, explicit_import_allowed=True)`；更新 `docs/compatibility/provider-matrix.md` 中 `tmdb-online-v1` 行与 §9/§10：自动路径仍阻断、显式导入可用、署名/缓存/条款限制不变。
3. 不改 descriptor capabilities（不新增 `catalog_import`；`CatalogImport` 是 archive manifest 协议，不适用于在线显式导入）。

测试：

- `backend/tests/backend/contracts/test_providers.py`：断言 `StoragePolicy()` 默认 `explicit_import_allowed is False`、TMDB policy 为 True、其它来源仍 False。

### P1 Catalog 显式导入门禁

文件：

- `backend/src/otakuneko_services/catalog.py`

实现要点：

1. 新增 helper（放在 `_require_catalog_persistence` 旁）：
   - `_require_user_import(descriptor)`：`catalog_persistence_allowed or explicit_import_allowed`，否则 `ServiceError("storage_policy_blocked")`；
   - `_persist_entity(..., explicit_import: bool = False)` 内部门禁：`catalog_persistence_allowed or (explicit_import and explicit_import_allowed)`，否则 `storage_policy_blocked`。
2. `materialize_external_ref`：启动门禁改 `_require_user_import`，调用 `_persist_entity(..., explicit_import=True)`；其余调用点（`_refresh_cover`、`import_entities`、`link_external_ref`、`ensure_external_entity`、`refresh_media`、`refresh_media_if_stale`）保持 `explicit_import=False`。
3. 不改变 `materialize_external_ref` 的公开签名、幂等语义与返回值（`MaterializationResult`）；不新增 HTTP 路由。

测试：

- `backend/tests/backend/integration/test_catalog_routing.py` 更新 TMDB 用例：
  - `materialize_external_ref` 现在成功：`created=True`、`media_external_refs` 有 tmdb 行、titles/source_values/ratings/图片 URL 按 `tmdb-online-v1` 写入、Provider `get_entity` 恰好 1 次；
  - `ensure_external_entity`、`link_external_ref`、`import_entities`、显式刷新、自动刷新、封面补全仍 `storage_policy_blocked` 且出站请求 0 次；
  - TMDB source 停用后 materialize 不产生外呼并返回稳定错误（`provider_disabled`/`source_disabled` 既有语义，按现有测试口径）；
  - fake source 的自动物化行为不变。

### P2 Business HTTP 验收（不新增路由）

文件：

- `backend/tests/backend/integration/test_tmdb_manual_import.py`（新建）
- `backend/tests/backend/integration/test_media_collection.py`（扩展）

实现要点与测试：

1. 用 MockTransport 假 TMDB（`/3/movie/{id}`、`/3/tv/{id}`、`/configuration`）与真实 `build_services`/`create_app`：
   - 启用 `tmdb.api`（`source_settings.update(..., configuration={"language":"zh-CN","access_token":...}, expected_revision=0)`）后 `POST /api/v2/library/collect` → 201，返回 `CollectedMedia`（`media_id`/`item`/`materialization="created"`）；
   - `GET /api/v2/catalog/media/{media_id}` → 含 tmdb external ref、标题/简介/发行日期/评分/海报 URL；
   - 同 `request_key` 重放 → 不新增行、`reused_media=true`；同一候选换新 key → `conflict`/`duplicate_library_item`（按现有 collect 语义），库中仍只有一条 item；
   - `entity_type` 使用 `movie`/`tv`（不要用 DTO 的 `work`/`series`），补一条非法 `entity_type` → 400/invalid；
   - Token 不出现在任何响应/日志字段；响应 `Cache-Control` 正确。
2. 源停用/缺 Token/许可关闭时 collect 不产生外呼，返回 `source_disabled`/`source_needs_configuration`/`storage_policy_blocked` 中既定码；确认错误码稳定。
3. 搜索仍不物化：调用 TMDB search 后目录无写入、`media_external_refs` 无 tmdb 行。

### P3 前端导入交互与署名

文件：

- `frontend/src/components/collection/FindWorksPanel.tsx`
- `frontend/src/components/collection/FindWorksPanel.test.tsx`
- `frontend/src/services/media/tmdbPreview.ts`
- `frontend/src/components/media/TmdbCandidatePreview.tsx`
- `frontend/src/components/media/TmdbCandidatePreview.test.tsx`

实现要点：

1. `FindWorksPanel` 新增 `collectTmdbCandidate(candidate: TmdbCandidate)`：
   - `libraryService.collectCandidate({ provider: "tmdb", entity_type: candidate.media_type, external_id: candidate.external_id, status: "planned" }, { idempotencyKey: idempotencyKeyFor(...) })`；
   - 成功：`message.success`、`onCollected?.(item)`、`onOpenLibraryItem(item)`；
   - `conflict`/`duplicate_library_item`：提示「已在收藏」并 `onReload()`/打开既有条目，不重复写入；
   - 失败：`tmdbErrorMessage(caught)` 显示。
2. `openTmdbCandidate` 改为传入 `collect` 与 `onCollected`：`openMediaPreview({ ...buildTmdbCandidatePreview(details, candidate), collect: () => collectTmdbCandidate(candidate), onCollected })`；删除「只读预览、无 collect」注释，改为说明显式导入语义。
3. `tmdbPreview.ts` 更新头注释与函数注释（预览投影本身仍不伪造个人数据；collect 由调用方注入，与 `candidatePreview.ts` 模式一致）。
4. `TmdbCandidatePreview` 增加 TMDB 署名通知（与 `tmdb-online-v1.attribution_text` 同文；常量处注释「与 StoragePolicy.attribution_text 同步」），`data-testid="tmdb-attribution"`。
5. 测试：
   - `FindWorksPanel.test.tsx`：TMDB 来源搜索 → 打开候选 → 预览窗出现导入按钮 → 点击调用 `collectCandidate`（参数 provider/entity_type/external_id 正确）→ 触发 `onCollected`/打开条目；`conflict` 分支不重复写入；TMDB 搜索仍 `not.toHaveBeenCalled` 物化接口（若 mock catalogService，断言无 materialize 调用）。
   - `TmdbCandidatePreview.test.tsx`：渲染详情 + 署名；仍无本地个人数据（`model.collection` 为空由上层保证）。
6. 不改 `MediaDetailModal` 的通用 collect 按钮逻辑（`preview.collect` 已通用）。

### P4 ADR、文档与 Batch 门禁

文件：

- `docs/adr/ADR-0037-tmdb-explicit-import.md`（新建，Accepted 2026-12-04）
- `docs/compatibility/provider-matrix.md`（更新 TMDB 策略行、§9、新增 §10 补录）
- `docs/compatibility/service-contracts.md`（如已有 collect 契约段落：补一句「`explicit_import_allowed` 的来源可经同一 use case 显式导入；搜索/自动刷新不写」；若无对应段落则不新增章节）
- `docs/runbooks/business-backend.md`（TMDB 段补：导入入口与条款提示）
- `backend/scripts/batches.json`（新增 Batch16）
- `docs/reports/TMDB-Manual-Import.md`（新建，验收时填实际结果）
- 本计划文件

Batch16 `required_files` 建议：

```text
scripts/batches.json
src/otakuneko_services/provider_contracts.py
src/otakuneko_services/catalog.py
src/otakuneko_infrastructure/providers/tmdb/registration.py
tests/backend/contracts/test_providers.py
tests/backend/integration/test_catalog_routing.py
tests/backend/integration/test_media_collection.py
tests/backend/integration/test_tmdb_manual_import.py
docs/adr/ADR-0037-tmdb-explicit-import.md
docs/superpowers/plans/2026-12-04-tmdb-manual-import.md
docs/reports/TMDB-Manual-Import.md
docs/compatibility/provider-matrix.md
```

`required_tests`：`["tests/backend/integration/test_tmdb_manual_import.py"]`（前端测试由单独命令验收）。

### P5 最终验收

按 `backend/` 的 uv 环境执行并记录实际退出码：

```powershell
cd backend
uv sync --locked
uv run --locked python -c "import sys; print(sys.executable)"
uv run --locked python -m pytest tests/backend/contracts/test_providers.py tests/backend/integration/test_catalog_routing.py tests/backend/integration/test_media_collection.py tests/backend/integration/test_tmdb_manual_import.py -q --basetemp=.artifacts\pytest-b16 -p no:cacheprovider
uv run --locked python -m pytest tests/backend -q --basetemp=.artifacts\pytest-b16-full -p no:cacheprovider
uv run --locked python scripts/check.py --batch Batch16
```

前端：

```powershell
cd frontend
pnpm test src/components/collection/FindWorksPanel.test.tsx src/components/media/TmdbCandidatePreview.test.tsx
pnpm typecheck
```

真实 smoke：**NOT RUN**（需部署者配置真实 Token 且确认条款；报告单列 `NOT RUN`，不得用 Mock 结果冒充实来源验收）。给用户的手动验收步骤：重启 `start_all.bat restart` → 数据源页确认 TMDB 已启用/Token 就绪 → 搜索作品选 TMDB → 打开候选预览 → 点「导入并收藏」→ 在收藏页修改状态/进度 → 再打开同一候选确认提示已收藏且不重复。

## 7. 测试矩阵

| 层 | 覆盖 | 文件 |
| --- | --- | --- |
| 契约 | `StoragePolicy.explicit_import_allowed` 默认值、TMDB=True、其它=False | `tests/backend/contracts/test_providers.py` |
| 目录 | 显式 materialize 成功且写 media/ref/字段/评分/图片；其余 6 条写入路径仍 blocked 且 0 外呼；停用/多来源共存 | `tests/backend/integration/test_catalog_routing.py` |
| 收藏用例 | collect 幂等重放、重复收藏冲突、失败回滚、owner 隔离 | `tests/backend/integration/test_media_collection.py` |
| HTTP | `/library/collect` 201/幂等/冲突/错误码；`/catalog/media/{id}` 回读；Token 不泄漏；搜索不落库 | `tests/backend/integration/test_tmdb_manual_import.py` |
| 前端 | TMDB 预览导入按钮、参数正确、成功/冲突分支、署名、无本地数据伪造 | `FindWorksPanel.test.tsx`、`TmdbCandidatePreview.test.tsx` |
| 安全 | 自动路径拒写、凭据不回显、错误脱敏、Source 停用零外呼 | 上述后端测试 + 既有 `test_http_tmdb*` |

## 8. 验收标准

1. P5 命令全部 PASS（或记录环境性既有失败并注明与本次无关）；Batch16 门禁 PASS。
2. TMDB 候选在预览中可显式导入并收藏；重复点击/重放不产生第二条 media/library 行。
3. 搜索、自动刷新、封面补全、绑定、批量导入对 TMDB 仍返回 `storage_policy_blocked` 且 0 外呼。
4. 其它来源（Bangumi/Open Library/fake）行为回归不变。
5. 条款/署名/缓存与 `docs/compatibility/provider-matrix.md` 一致；真实 smoke 记 NOT RUN。
6. 无新增环境变量、无默认开启项；TMDB 默认仍停用，Agent TMDB 仍默认关闭。

## 9. 风险与未决

- **条款风险（人工）**：TMDB Terms 禁止 ML/AI 关联使用、商业用途需书面协议、缓存 ≤6 个月、禁止衍生数据集；持久化导入需要部署者确认用途。默认关闭；不满足时 Park。
- **导入后不自动刷新**：`tmdb-online-v1` 的自动刷新仍被禁用，导入记录是快照；重新导入按 external ref 幂等返回 existing、不会更新字段。v2 可评估「用户显式刷新已导入条目」的受控路径（需单独契约），本批不做。
- **跨来源重复**：同一作品可能已有 Bangumi 条目；本批不做自动合并，记录为已知限制，继续用手动合并（ADR-0012）。
- **缓存到期清理**：需要实施时确认现有 `max_retention_days=180` / 来源清理任务不会删除用户导入的 media 行或 Library item（只允许清 source_values/images）；若清理会波及收藏，需在该任务中把 TMDB 导入行纳入保护或调整清理策略，并加测试。
- **entity_type 映射**：collect 必须用 Provider 外部类型 `movie`/`tv`（不是 DTO 的 `work`/`series`）；P2 测试固定该契约，前端按 `candidate.media_type` 传值。
- **前端冲突 UX**：不同 key 重复收藏返回 `conflict`；前端只提示并打开既有条目，不做自动去重。
- **Agent 侧**：ADR-0034 的 `library_collect` 已实现（2026-12-07 核对，见 §2 非目标）；本批不开放 Agent 导入。TMDB 因同一策略位自动可用，需另行验收。

## 10. 交付物

- 代码：`provider_contracts.py`、`catalog.py`、`tmdb/registration.py`；前端 `FindWorksPanel.tsx`、`tmdbPreview.ts`、`TmdbCandidatePreview.tsx`（不改 HTTP 路由与 MCP 契约）。
- 测试：新增 `test_tmdb_manual_import.py`，扩展 `test_catalog_routing.py`、`test_media_collection.py`、`test_providers.py`、`FindWorksPanel.test.tsx`、`TmdbCandidatePreview.test.tsx`。
- 文档：ADR-0037、本计划、provider-matrix 更新、Batch16 门禁、`docs/reports/TMDB-Manual-Import.md`。
- 不提交 commit；报告实际命令、退出码、PASS/FAIL/NOT RUN 与剩余风险。
