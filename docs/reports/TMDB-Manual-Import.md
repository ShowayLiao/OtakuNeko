# TMDB 手动导入验收报告（Batch16）

- 状态：已完成离线验收（未提交 commit）。结论：**Accept（条件）**——TMDB 来源在部署者确认条款后可显式导入本地库并收藏/记进度；搜索、自动刷新、封面补全与批量导入仍不落库；TMDB 默认仍停用，Agent 侧导入不在本批范围。
- 日期：2026-12-04
- 计划：[TMDB 手动导入工作包](../superpowers/plans/2026-12-04-tmdb-manual-import.md)（Batch16）；决策：[ADR-0037](../adr/ADR-0037-tmdb-explicit-import.md)。
- 上游：Batch12（TMDB 只读来源、`catalog_persistence_allowed=false`）、Batch15（TMDB Agent 只读）。
- 环境：Windows + PowerShell；`backend/.venv/Scripts/python.exe`（Python 3.13.5）；SQLite（临时目录）；PostgreSQL 未配置（相关用例 skip）；真实 TMDB smoke **NOT RUN**（需部署者确认条款并提供真实 Token）。

## 1. 目标与范围

- 用户于 2026-12-04 选定方案 A：从 TMDB 预览**显式导入**为本地媒体，之后可收藏、记进度；搜索与自动刷新仍不落库。
- 实现方式：新增 `StoragePolicy.explicit_import_allowed`（默认 `false`，仅 `tmdb-online-v1` 为 `true`），复用既有 `POST /api/v2/library/collect` → `MediaCollectionService.collect` → `CatalogService.materialize_external_ref` → `_persist_entity`，不新增 HTTP 路由、不新增环境变量、不改 MCP 契约与默认值。
- 非目标：自动/批量导入、全量镜像、TMDB 账户收藏同步、Agent 导入写工具（ADR-0034 未实现，本批不开放）、导入后自动刷新、跨来源自动合并、图片下载/代理。

## 2. 交付物

- 后端：`backend/src/otakuneko_services/provider_contracts.py`（`explicit_import_allowed` + docstring）、`backend/src/otakuneko_services/catalog.py`（`_require_user_import`、`_persist_entity(explicit_import=...)`、materialize 显式导入门禁）、`backend/src/otakuneko_infrastructure/providers/tmdb/registration.py`（`TMDB_POLICY.explicit_import_allowed=True`）、`backend/src/otakuneko_infrastructure/providers/tmdb/lookup.py`（评分映射、主标题语言修正）。
- 前端：`frontend/src/components/collection/FindWorksPanel.tsx`（TMDB 预览注入 `collect`/`onCollected`）、`frontend/src/services/media/tmdbPreview.ts`、`frontend/src/components/media/TmdbCandidatePreview.tsx`（注释与署名语义）；另含数据源页 Token 输入常驻可见改动（`BangumiPublicSourceDetail.tsx`、`McpDetailPage.tsx` 文案）。
- 测试：新增 `backend/tests/backend/integration/test_tmdb_manual_import.py`；扩展 `backend/tests/backend/contracts/test_providers.py`、`backend/tests/backend/integration/test_catalog_routing.py`、`backend/tests/backend/integration/test_media_collection.py`、`frontend/src/components/collection/FindWorksPanel.test.tsx`。
- 文档与门禁：`docs/adr/ADR-0037-tmdb-explicit-import.md`、本报告、`docs/compatibility/provider-matrix.md`（§2 行、§2.1 后说明、§10 补录）、`docs/runbooks/business-backend.md`（手动导入段落）、`backend/scripts/batches.json`（`Batch16`）。

## 3. 验收命令与结果

| # | 命令（`backend/`，`uv run --locked ...`） | 结果 | 判定 |
| --- | --- | --- | --- |
| 1 | `uv sync --locked` | Resolved 55 packages；Audited 52 packages；exit 0 | PASS |
| 2 | `python -c "import sys; print(sys.executable)"` | `...\backend\.venv\Scripts\python.exe`（Python 3.13.5） | PASS |
| 3 | `pytest tests/backend/contracts/test_providers.py tests/backend/integration/test_catalog_routing.py tests/backend/integration/test_media_collection.py tests/backend/integration/test_tmdb_manual_import.py -q --basetemp=.artifacts\pytest-b16 -p no:cacheprovider` | **29 passed, 1 skipped**（PostgreSQL DSN 未配置），exit 0 | PASS |
| 4 | `ruff check`（8 个改动文件） | All checks passed!，exit 0 | PASS |
| 5 | `ruff format --check`（同上 8 文件） | 8 files already formatted，exit 0 | PASS |
| 6 | `mypy src/otakuneko_services/provider_contracts.py src/otakuneko_infrastructure/providers/tmdb` | Success: no issues found in 4 source files，exit 0 | PASS |
| 7 | `mypy src/otakuneko_services/catalog.py` | 2 error（`catalog.py:688`、`catalog.py:705`），均为本批未触碰的既有未提交代码（`_source_descriptor`/`lookup_sources`），非本批引入 | FAIL（既有，与本批无关） |
| 8 | `pytest tests/backend -q --basetemp=.artifacts\pytest-b16-full2 -p no:cacheprovider` | 见 §3.1（本批相关用例全部 PASS；剩余失败均为既有漂移/环境问题） | 见 §3.1 |
| 9 | `python scripts/check.py --batch Batch16` | overall FAIL：required files PASS、mypy PASS；ruff/format/pytest 为本批无关的既有全局问题（详见 §3.2） | 见 §3.2 |
| 10 | `pnpm test src/components/collection/FindWorksPanel.test.tsx src/components/media/TmdbCandidatePreview.test.tsx`（`frontend/`） | **2 files / 11 tests passed**，exit 0 | PASS |
| 11 | `pnpm typecheck`（`frontend/`） | `tsc --noEmit` exit 0 | PASS |
| 12 | 真实 TMDB 导入 smoke | 未取得部署者许可确认与真实凭据，**NOT RUN** | NOT RUN |

### 3.1 全量后端回归

`pytest tests/backend -q --basetemp=.artifacts\pytest-b16-full2 -p no:cacheprovider` → **5 failed, 1440 passed, 25 skipped, 1 warning in 1056.72s（17:36）**，exit 1。逐条归因：

| 失败用例 | 归因 |
| --- | --- |
| `contracts/test_user_settings.py::test_agent_mcp_toggle_updates_only_the_selected_first_party_service` | 既有 personal first-party MCP 漂移（Batch12/15 全量时已失败，与 TMDB 无关） |
| `integration/test_http_media.py::test_local_catalog_search_and_first_party_mcp_toggle_use_v2_business_routes` | 同上既有漂移 |
| `unit/test_model_targets.py::test_injected_gateway_resolves_the_run_scoped_target_on_every_call` | 前序未提交 `harness_host/model_injection.py` 的 `observer` kwarg 与测试 fake 漂移，既有 |
| `integration/test_agent_assist_tasks.py::test_tool_task_runs_one_tool_then_commits_summary` | 全量并发下的瞬时失败；单独重跑 **通过**（2 passed recheck） |
| `integration/test_browser_agent_media_tools.py::test_browser_agent_reaches_media_mcp_tools_over_internal_identity` | 同上，单独重跑 **通过** |

本批新增/修改的测试（`test_providers.py`、`test_catalog_routing.py`、`test_media_collection.py`、`test_tmdb_manual_import.py`）全部 PASS。另有一次与源码格式化并发执行的全量运行出现 16 个 `ImportError: LIBRARY_COLLECT_SCOPE` 瞬时失败（重跑 MCP 相关 22 passed），属并发编辑期间的采集污染，已丢弃并以本段干净重跑结果为准。

### 3.2 Batch16 门禁

`uv run --locked python scripts/check.py --batch Batch16`（日志 `.artifacts/check-batch16.log`）→ **overall FAIL**：

- `[PASS] required files`（12 个本批文件齐全，含本报告与 ADR-0037）
- `[FAIL] ruff check`：4 处 E501，全部在 `scripts/ri10_inspector_benchmark.py`（前序既有，未改动）
- `[FAIL] ruff format --check`：12 个前序未格式化文件（harness/personal 等，均非本批文件；检查范围只含 harness/scripts）
- `[PASS] mypy`：harness 范围 exit 0
- `[FAIL] pytest`：14 failed / 1672 passed / 4 skipped，全部为 `tests/harness/acceptance/{test_model_faults_p1,test_model_host_p1,test_model_transport_p0}` 与 `tests/harness/integration/test_child_run_recovery.py` 的既有环境/代理类失败（与 Batch15 报告同类，与本批无关）

## 4. 行为验证要点（测试已覆盖）

- 策略契约：`StoragePolicy` 默认 `catalog_persistence_allowed=True`、`explicit_import_allowed=False`；`TMDB_POLICY.catalog_persistence_allowed=False`、`explicit_import_allowed=True`。
- 目录门禁：TMDB 显式 `materialize_external_ref` 成功且只外呼 1 次，写入 media/external_ref/titles/source_values/ratings/图片 URL；`ensure_external_entity`、`link_external_ref`、`import_entities`、显式刷新、自动刷新、封面补全仍 `storage_policy_blocked` 且 0 外呼；停用源不产生外呼；fake 来源自动物化行为不变。
- HTTP：`POST /api/v2/library/collect` 返回 201 与 `CollectedMedia`；同幂等键重放返回既有 media（`reused_media=true`）且不新增行；不同键重复收藏 `conflict`；搜索不落库；Token 不回显；上游 `get_entity` 恰好 1 次。
- 前端：TMDB 预览出现导入操作、参数为 `{provider:'tmdb', entity_type: media_type, external_id, status:'planned'}` + 幂等键；成功后关闭预览并打开本地条目；其余来源（Bangumi/通用）导入与冲突分支不变；TMDB 署名展示。

## 5. 安全核对

- [x] 只有 `materialize_external_ref`（及调用它的 collect）可按 `explicit_import_allowed` 放行，其余自动写入路径仍拒绝。
- [x] 客户端只提供外部身份三元组；标题/封面/字段来自服务端 Provider lookup；owner/tenant 来自服务端上下文。
- [x] 显式导入仍需 `library.write`；`entity_type` 服务端限定 `movie`/`tv`；`external_id` 与 ref 长度受校验；`include_adult=false`。
- [x] 每次派发前检查 Source 状态与 Registry 快照；停用/撤销后新请求不外呼。
- [x] 凭据与 upstream payload 不进入日志/SSE/事件/设置响应；错误码脱敏；资料响应 `Cache-Control: no-store`。
- [x] 单事务写入，不产生半条目录行；external ref 唯一性 + Library `request_key` 幂等防重复。
- [x] 无新增环境变量；TMDB 默认停用；Agent TMDB 默认关闭；导入后不自动刷新。

## 6. 已知限制与风险

- 条款风险（人工）：TMDB Terms 禁止 ML/AI 关联使用、商业用途需书面协议、缓存 ≤6 个月、禁止衍生数据集；持久化导入需部署者确认用途并承担判断。默认关闭；不满足时保持 Park。
- 导入是快照：不自动刷新；重新导入按 external ref 幂等返回 existing、不更新字段。v2 可评估受控的"显式刷新已导入条目"。
- 跨来源重复：同一作品可能已有 Bangumi 条目；本批不做自动合并，继续用手动合并（ADR-0012）。
- 缓存到期清理：实施时需确认现有 `max_retention_days=180`/来源清理任务只清 source_values/images，不删除用户导入的 media 行或 Library item；本批未改清理任务。
- Agent 侧：ADR-0034 的 `library_collect` 已实现（2026-12-07 核对，见 ADR-0037 §8 修订）；本批不开放 Agent 导入。TMDB 因同一策略位自动可用，需另行验收。
- 真实来源无法离线证明：MockTransport 只验证代码路径与错误映射，不代表真实 TMDB API 可用性或条款合规。

## 7. 手动验收步骤（给用户）

`.\start_all.bat restart` → 数据源页确认 TMDB 已启用且 Token 就绪 → 搜索作品选择来源 TMDB → 打开候选预览 → 点「导入并收藏」→ 在收藏页修改状态/进度 → 再打开同一候选确认提示已收藏且不重复写入。

## 8. 结论

**Accept（条件）**：Batch16 的显式导入链路在离线环境全部通过（定向测试、全量回归中的本批相关用例、前端测试与类型检查）；剩余失败均为既有漂移或环境问题（见 §3）。生产启用前需部署者确认 TMDB 条款覆盖持久化用途并保持默认关闭；真实 smoke 在获得授权前保持 NOT RUN。
