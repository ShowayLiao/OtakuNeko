# 搜索结果卡片 P1 报告：本地搜索投影 + 聊天结果卡片

日期：2026-11-29
分支：`refactor/unified-tool-registration`（HEAD `bcade8b5`，工作区含大量既有未提交改动）
范围：P1（A 卡片化 + B1 `MediaSummary` 投影）；后续 P2/P3 未开始
相关：[ADR-0029](../adr/ADR-0029-source-provider-and-media-business-boundaries.md) · [ADR-0031](../adr/ADR-0031-structured-message-references.md)

## 1. 结论

- **P1 完成**：聊天「搜索动画」结果从纯文本行改为图四式卡片；本地搜索响应在批次查询中补充封面/展示标题/社区评分/Bangumi 外部 ID，前端无需逐条补详情（无 N+1）。
- 未改动既有「添加作品」面板（`FindWorksPanel` 已是同款卡片）；未新增搜索端点、未改 ADR-0029 边界：仍只有 `GET /api/v2/catalog/local-search`，不访问外部 Source、不物化。
- 后端定向测试 24 passed、Ruff clean、mypy 无新增；前端 ESLint clean、chat/collection 单测 154 passed、全量 637/639。
- 浏览器 E2E 与视觉验收 **NOT RUN**（未启动 Next 开发服务器）；**未提交 git**。

## 2. 变更

### 2.1 后端（B1 投影，additive）

| 文件 | 变更 |
|---|---|
| `backend/src/otakuneko_services/catalog.py` | `MediaSummary` 增加可选字段 `cover_url`、`display_title`、`community_rating`（`LibraryCommunityRating`）、`bangumi_id`，默认 `None`；新增 `_summaries_with_projection(tx, rows)`，在 `search_local` 事务内复用 `list_cover_images_batch` / `list_ratings_batch` / `list_translated_titles_batch` / `list_external_refs_batch(..., "bangumi")` 一次填充四条结果，再用 `cover_url_from_rows` / `display_title_from_rows` / `community_rating_from_rows` 投影；仅当 translated 标题不同于 canonical 标题时填 `display_title` |
| `backend/tests/backend/unit/test_media_search.py` | 新增 `test_local_search_projects_cover_rating_translated_title_and_bangumi_id`（封面/评分/翻译标题/Bangumi 外部 ID，含 `attach_external_ref` 后再查） |
| `backend/tests/backend/integration/test_http_media.py` | local-search 响应断言新增字段存在且未命中时为 `null`（验证 dataclass JSON 投影） |

兼容性：字段为可选增量，`MediaDetails`/relations/refresh 等其它 `MediaSummary` 场景保持未设置；Media MCP `media_search` 使用显式字段字典投影，不受影响。

### 2.2 前端（A 卡片化）

| 文件 | 变更 |
|---|---|
| `frontend/src/services/v2/types.ts` | `MediaSummary` 增加可选 `cover_url`/`display_title`/`community_rating`/`bangumi_id` |
| `frontend/src/components/media/MediaResultRow.tsx`（新增） | 通用结果行：44px 封面（`MediaPoster` + `media-poster--thumb`）+ 标题 + meta/badge 行 + 右侧操作；主体按钮 `aria-label="{selectLabel}：{title}"` |
| `frontend/src/app/globals.css` | 新增 `.media-result-list` / `.media-result-row` 系列（圆角 10、subtle 边框、hover、11px meta、评分色）；`.ant-tag` 在 meta 内去掉右外边距 |
| `frontend/src/components/chat/SearchBar.tsx` | 结果改为 `MediaResultRow`：封面、`display_title ?? title`、`类型 · kind`、年份、`★ 评分`，右侧「详情」按钮调 `openMediaDetail(media_id)`；点击卡片主体仍是「加入引用」；面板宽度 320 → 420px；`toSearchContextItem` 透传 `cover`/`score` |

## 3. 验证

| 命令 | 结果 |
|---|---|
| `uv run --locked python -m pytest tests/backend/unit/test_media_search.py tests/backend/integration/test_http_media.py -q -p no:cacheprovider --basetemp .artifacts/pytest-tmp-p1` | **24 passed, 1 warning**（66.87s） |
| `uv run --locked python -m ruff check src/otakuneko_services/catalog.py tests/...` | All checks passed |
| `uv run --locked python -m mypy src` | 23 pre-existing errors / 9 files；catalog.py 无错误 |
| `pnpm exec eslint src/components/chat/SearchBar.tsx src/components/media/MediaResultRow.tsx src/services/v2/types.ts` | exit 0 |
| `pnpm exec vitest run src/components/chat src/components/collection` | 12 files / 154 tests passed |
| `pnpm exec vitest run`（全量，首次） | 61 files 通过、639 tests 中 637 通过；2 个失败位于 `src/components/chat/index.test.tsx` 的 approval 时序用例 |
| `pnpm exec vitest run src/components/chat/index.test.tsx` | 单文件隔离重跑 57/57 通过 |
| `pnpm exec vitest run`（全量，复跑） | **62 files / 639 tests 全部通过**（首次 2 个失败为并行负载下的时序抖动，与本改动无关） |
| `pnpm run typecheck` | 仅 3 条既有错误：`e2e/reference-visual-qa.mock.spec.ts(569/578/586) TS2345`（该文件为工作区既有未跟踪文件，本次未改） |

环境说明：`uv sync`/pytest 在受限沙盒下访问本机 uv 缓存与 `backend/pytest-of-<USER>` 失败（`WinError 5`）；按 AGENTS.md 以非沙盒重跑，并用 `--basetemp .artifacts/pytest-tmp-*` 规避坏目录。ACL 修复脚本判定该目录连 ACL 都不可读（`VERDICT=UNREADABLE`，未修复），报告见 `backend/.artifacts/acl-repair-20261129/`。

## 4. 文档

- `docs/compatibility/service-contracts.md`：`MediaSummaryDTO` 增加可选投影字段说明；§16.8 本地目录搜索行补充字段与 MCP 不受影响。
- `docs/compatibility/frontend-protocol.md`：本地目录搜索行补充“可直接消费投影字段渲染卡片，无需逐条补详情”。
- `docs/runbooks/catalog.md` §9.6：本地目录条目补充投影字段。

## 5. 已知限制 / 风险

- 封面与评分只来自本地已持久化数据；无封面时走 `MediaPoster` 占位；`display_title` 仅在有中文/无语言翻译标题时出现。
- 「详情」在 Popover 内打开全局 `MediaDetailModal`，弹窗层级与 Popover 关闭行为未做浏览器验收（`NOT RUN`）。
- 已收藏徽标未做（P2：`POST /api/v2/library/lookup` 批量收藏态）。
- `backend/pytest-of-<USER>` 权限问题未解决，后续 pytest 仍需 `--basetemp .artifacts/...`。
- 仓库既有 `frontend/e2e/reference-visual-qa.mock.spec.ts` typecheck 错误未修复（不在本次范围）。

## 6. 下一步（已获用户批准）

- **P2**：`POST /api/v2/library/lookup`（按 media_ids 批量返回本人收藏态）+ 卡片「已收藏」徽标/跳转。
- **P3**：本地结果 < 3 条时自动在线兜底（前端编排 local-search → `bangumi/search`，不引入服务端联合搜索）；远程候选选中时走 C2-light（`POST /api/v2/catalog/external-refs/materialize` 仅物化、不建收藏项）转本地 `media_id` 引用。
