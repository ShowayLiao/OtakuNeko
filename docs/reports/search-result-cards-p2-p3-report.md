# 搜索结果卡片 P2/P3 报告（收藏态徽标 + 在线兜底 + C2-light 物化引用）

日期：2026-11-29
范围：在 P1（结果卡片化 + local-search 投影）之上完成 P2 与 P3。

## 结论

- P2：新增 `POST /api/v2/library/lookup` 批量收藏态端点；聊天「搜索动画」结果卡片对已收藏条目显示「已收藏」徽标，一次请求覆盖当前结果页，不逐条查询。
- P3：本地结果 < 3 条时前端追加一次 Bangumi 在线检索作为兜底（本地结果优先展示，在线候选另起一段）；在线候选被选为聊天引用时调用 `POST /api/v2/catalog/external-refs/materialize`（C2-light：仅创建/复用本地媒体，不建收藏项），再用返回的 `media_id` 走既有本地引用路径。
- 服务端仍只有两个独立搜索入口（local-search 与 bangumi/search），未引入跨源联合搜索，未修改 ADR-0029；`materialize` 按外部身份幂等，不接受客户端标题等展示信息（保持 ADR-0031 的信任边界）。

## 变更文件

### 后端

| 文件 | 变更 |
|---|---|
| `backend/src/otakuneko_services/contracts.py` | 新增 `LibraryLookupEntry{media_id, library_item_id, status}`、`LibraryLookupResult{items}` |
| `backend/src/otakuneko_infrastructure/repositories.py` | 新增 `list_library_items_by_media_ids(tenant_id, owner_id, media_ids)`（空集合早退，带 owner 作用域） |
| `backend/src/otakuneko_services/library.py` | 新增 `LibraryService.lookup_media(context, media_ids)`：去重、1–50 个、单 id ≤128，要求 owner 与 `library.read` |
| `backend/src/otakuneko_backend/http_api.py` | 新增处理器 `library_lookup`、`catalog_materialize_external_ref`；路由 `POST /api/v2/library/lookup`、`POST /api/v2/catalog/external-refs/materialize` |
| `backend/tests/backend/contracts/test_library_lookup.py` | 新增：返回已收藏条目与状态、忽略未收藏 id、去重、空/超量参数被拒 |
| `backend/tests/backend/integration/test_http_media.py` | 新增 HTTP 用例：setup → 建媒体 → 加收藏 → lookup 命中；空批量 400；未知 provider 400 `unknown_provider`；携带额外字段 400 |

### 前端

| 文件 | 变更 |
|---|---|
| `frontend/src/services/v2/types.ts` | 新增 `LibraryLookupEntry`、`LibraryLookupResult`、`MaterializationResult` |
| `frontend/src/services/v2/library.ts` | 新增 `libraryService.lookup(mediaIds)` |
| `frontend/src/services/v2/catalog.ts` | 新增 `catalogService.materializeExternalRef(input)` |
| `frontend/src/components/chat/SearchBar.tsx` | 本地结果 <3 条时自动检索在线候选（首个 `available` 且支持 `lookup_search` 的 Source）；在线候选卡片选中时先物化再加引用；已收藏徽标；请求序号防竞态；错误/空态提示 |

### 文档

| 文件 | 变更 |
|---|---|
| `docs/compatibility/service-contracts.md` | 路由映射表补两行；§16.8 补「搜索结果收藏态」「平台候选显式物化（仅媒体）」两行 |
| `docs/compatibility/frontend-protocol.md` | 新增「搜索结果卡片交互」行，明确前端兜底编排与 C2-light 物化 |
| `docs/runbooks/catalog.md` | §9.6 补 lookup、materialize 与搜索兜底说明 |

## 验证

| 检查 | 命令 | 结果 |
|---|---|---|
| 后端定向 | `uv run --locked python -m pytest tests/backend/contracts/test_library_lookup.py tests/backend/integration/test_http_media.py -q -p no:cacheprovider --basetemp .artifacts/pytest-tmp-p2b` | 21 passed, 1 warning in 71.61s |
| 后端 Ruff | `uv run --locked python -m ruff check src/... tests/...` | All checks passed |
| 后端格式 | `uv run --locked python -m ruff format --check src/otakuneko_services/library.py src/otakuneko_services/contracts.py src/otakuneko_infrastructure/repositories.py src/otakuneko_backend/http_api.py tests/backend/contracts/test_library_lookup.py` | 5 files already formatted |
| 后端 mypy | `uv run --locked python -m mypy src` | 23 pre-existing errors in 9 files（archive_index/archive_datasets/repository_sets 等），本次改动文件无错误 |
| 前端类型 | `pnpm run typecheck` | 通过（`tsc --noEmit` 无输出） |
| 前端 ESLint | `pnpm exec eslint src/components/chat/SearchBar.tsx src/services/v2/{types,catalog,library}.ts` | exit 0 |
| 前端单测（定向） | `pnpm exec vitest run src/components/chat src/components/collection` | 12 files / 161 tests passed |
| 前端单测（全量） | `pnpm exec vitest run` | 62 files / 646 tests passed |
| 后端回归子集 | `uv run --locked python -m pytest tests/backend/contracts tests/backend/integration/test_http_media.py tests/backend/integration/test_library_query.py tests/backend/integration/test_media_collection.py tests/backend/security -q -p no:cacheprovider --basetemp .artifacts/pytest-tmp-p2-final` | 366 passed, 7 skipped（PostgreSQL 未配置）, 0 failed |

**统计口径（2026-12-07 复核，B08-3）**：上表数字是各命令在当时的实际输出快照，不能横向比较——Line 52 的 12 files/161 tests 与 Line 71 的 11 files/162 tests 是不同时点/不同子集命令的结果，Line 53 的全量 62 files/646 tests 亦为当时快照。此后工作树含未提交改动（含 B08‑1 记录的 `ChatInput` 用例确定性失败），上述“通过”声明当前不可复现；后续引用请以最新 CI/门禁输出为准。

未执行：浏览器端 E2E/视觉验收（本地无在线 Bangumi Source 时兜底路径只能看到「在线来源不可用」提示）。

## 已知限制

1. 在线兜底依赖已配置且 `available` 的 Bangumi Source；未配置时面板提示「未启用可用的 Bangumi 在线来源」，本地结果不受影响。
2. ~~在线候选只有标题/类型/年份/评分，没有封面（`BangumiCandidate` 无封面字段），卡片显示占位图。~~ 已于 2026-11-30 修复，见「后续修复：在线候选封面」。
3. 兜底只取首个可用 Source、单页最多 10 条，不做在线分页（避免在聊天面板内叠加两套分页状态）。
4. `materialize` 需要 `library.write` scope；失败时卡片内提示「加入引用失败，请稍后重试」。物化只创建本地媒体，不产生收藏项——与 `POST /library/collect` 的语义不同。
5. 已收藏徽标使用任意 `status`（planned/in_progress/completed/on_hold/dropped）统一显示「已收藏」，未区分状态文案。
6. 浏览器 E2E/视觉验收未运行。

## 后续修复：在线候选封面（2026-11-30）

- 后端契约：`ProviderSearchItem.cover_url: str | None = None`；`bangumi.public` 搜索取上游 `images.large|common|medium|small|grid` 首个 http(s) URL（`poster_image`，不编造 URL），archive 候选保持 `null`；`BangumiCandidate.cover_url` 原样透传，HTTP 搜索响应 `items[].cover_url` 可空。
- 前端：`BangumiCandidate.cover_url: string | null`；`SearchBar` 在线候选行向 `MediaResultRow` 传 `coverUrl`；缺图或加载失败仍显示「暂无封面」占位。
- 验证：后端定向 `pytest tests/backend/contracts/test_provider_cover_images.py tests/backend/unit/test_bangumi_service.py tests/backend/integration/test_bangumi_source_split.py` → 32 passed；`ruff check`（7 文件）通过、`mypy`（3 文件）Success；前端 `pnpm run typecheck`、`eslint` exit 0；`vitest run src/components/chat src/components/collection` → 11 files / 162 tests passed。
- 边界：候选详情投影（`/api/v2/bangumi/subjects/{external_id}`）仍不返回封面，收藏/引用物化后的本地 `cover_url` 不受影响；archive/TMDB 搜索候选不填封面。

## 下一步建议

- 浏览器验收：聊天 `+` → 搜索动画 → 输入本地不存在的作品名，确认「在线候选」段与「加入引用」后的 chip 展示。
- 可选增强：在线候选详情预览（复用现有 FindWorksPanel 详情弹窗）、徽标按 status 显示差异化文案。
