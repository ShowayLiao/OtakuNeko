# Batch11-C 实施报告：Media Catalog 与可扩展 Provider 系统

日期：2026-11-03
范围：Media Catalog、Provider 契约/Registry、Bangumi Archive/API、TMDB、Open Library、跨来源搜索与双方言存储。
状态：**PASS（实现/门禁范围）**。本地 SQLite + 真实 PostgreSQL 目录契约、Archive fixture 导入、Provider conformance、身份/搜索/隔离与独立业务门禁通过；**真实 Provider/Archive smoke、TMDB/Open Library 实际启用与账户能力仍为 NOT RUN**。Batch11 整体尚未完成。

## 1. 基线与准入

开始前实际读取 [`ARCHITECTURE.md`](../../ARCHITECTURE.md)、[`CONTRACTS.md`](../../CONTRACTS.md)、[`ADR-0001`](../../docs/adr/ADR-0001.md)、[`MIGRATION.md`](../../docs/migration/MIGRATION.md)，以及 [`ADR-0003`](../../docs/adr/ADR-0003-business-service-boundary.md)、[`ADR-0005`](../../docs/adr/ADR-0005-media-identity-and-progress.md)、[`ADR-0006`](../../docs/adr/ADR-0006-provider-capabilities-and-storage.md)、[`ADR-0007`](../../docs/adr/ADR-0007-media-library-and-sync.md)、[`ADR-0008`](../../docs/adr/ADR-0008-identity-authentication-and-delegation.md)、[`ADR-0009`](../../docs/adr/ADR-0009-dual-database-and-legacy-import.md)、[`ADR-0010`](../../docs/adr/ADR-0010-media-plans-calendar-and-legacy-schedule-import.md)、[`backend-migration.md`](../../docs/migration/backend-migration.md)、[`provider-matrix.md`](../../docs/compatibility/provider-matrix.md)、[`service-contracts.md`](../../docs/compatibility/service-contracts.md) 与 [`catalog.md`](../../docs/runbooks/catalog.md)。文件均存在且可读。

适用约束：Media Catalog 拥有内部身份/标题/外部引用/关系/来源值；Provider Registry 属 Backend Infrastructure，默认关闭、显式注册；Service 不导入 Web/ORM/Provider SDK/Core；外部引用至少按 `(provider, entity_type, external_id)` 唯一；同名/跨来源不自动合并；来源策略允许的字段才持久化；不读旧工作区/旧数据库。

## 2. 实现结果

### 2.1 Catalog 身份与存储

- 新增 `media_titles`（含 primary/original/translated/alias/short、`title-norm-v1` 检索归一化）、`media_external_refs`（三元组唯一）、`media_source_values`、`media_ratings`、`media_images`、`broadcast_slots`、`catalog_imports`、`catalog_import_staging`；SQLite/PostgreSQL 各自 `0002_catalog.sql`，`media_items` 增加 `original_language/release_year`。
- 公共媒体只由 Catalog 创建；私有本地媒体仍由 Batch11-B `LibraryService` 创建，`link_external_ref` 对私有媒体返回 `private_media_cannot_hold_external_ref`。
- 标题按主/原名/翻译/别名存储；搜索使用 NFKC + casefold + 空白压缩，别名/中文/日文可检索；同名不同来源不自动合并。
- 来源字段根据 `StoragePolicy` 的字段白名单、评分/图片开关过滤；不持久化整包 provider payload；图片仅保存 URL。

### 2.2 Provider 契约与 Registry

- `provider_contracts.py`：Descriptor、StoragePolicy、Lookup/Import 能力、`ProviderEntity`/`SearchPage`/`Detail` DTO、`ProviderError` 与输出归一化校验；声明能力但未提供实现时注册失败。
- `provider_registry.py`：显式注册、重复/未知启用拒绝、默认关闭；按媒体类型/实体粒度/语言/显式 provider 选择；`enabled_descriptors` 仅含可信配置启用的来源。
- 默认注册 Bangumi/TMDB/Open Library；无 archive 路径时 Bangumi 不声明 `catalog_import`，不创建空导入实现。
- 新增 `httpx` 到 business package 运行时依赖；Adapter 使用可注入 `JsonHttpClient`，测试使用 `httpx.MockTransport`，不访问网络。

### 2.3 搜索与目录服务

- `CatalogService.search`：本地优先，最多 5 个 Provider、总 deadline 3 秒、单源超时/429/失败隔离、`partial`/`ProviderStatus`、候选不持久化、精确外部引用匹配为已确认媒体。
- 本地 keyset 游标绑定查询摘要；错配/篡改返回 `invalid_cursor`；Provider 当前适配器只返回第一页，深度分页未实现（见 §6）。
- `get_media`：标题、外部引用、来源值、分源评分、图片、关系与用户 Library item 引用；私有媒体只对 owner 可见；合并链最多 8 跳。
- `link_external_ref`/`ensure_external_entity`/`refresh_media` 要求 `catalog.maintain`；来源刷新只更新 Catalog，不修改 Library/Progress/Calendar。
- `import_entities`：staging 持久化 → 校验 → 激活；失败保留旧 active 版本；重复外部引用不创建重复媒体；关系只在目标可解析时建立；广播 slot 按来源外部 ID 替换。

### 2.4 来源 Adapter

- **Bangumi**：`lookup.py` 使用 `/v0/search/subjects`、`/v0/subjects/{id}`、识别 UA、可选 Bearer；`archive.py` 读取本地 JSONL（subject/episode/subject-relations），生成标题/字段/评分/关系/集数；`registration.py` 仅在配置 archive 路径时声明导入能力。Archive 数字 relation_type 未映射，fixture 使用字符串类型；真实 Archive/API smoke 未运行。
- **TMDB**：`lookup.py` Search/Detail、Bearer/api_key、429/5xx 归一、最小字段/图片 URL；策略缓存 30 天、来源上限 180 天。默认禁用；AI/商业条款仍阻断真实启用。
- **Open Library**：`lookup.py` Search/Work/Edition、描述性 UA；策略不持久化来源字段/评分/图片；默认禁用，官方页面仍 UNVERIFIED。

### 2.5 组合与门禁

- `otakuneko_backend/composition.py` 注入 `ProviderRegistry` 与 `CatalogService`；`BackendServices` 增加 `catalog/providers`。
- `check_backend.py` 支持 `--work-package Batch11-C`：工作包必需文件、Ruff/格式、mypy、全业务测试、wheel 内容（含两套迁移与 Catalog/Provider 文件）；B 门禁保留原有 PG 必跑检查。
- `scripts/catalog_smoke.py`：本地无网络烟雾（创建/复用 Local Owner、迁移、搜索）；可选显式 `--enable`/`--archive-dir`/`--import-archive`。
- `docs/runbooks/catalog.md` 记录配置、烟雾、Archive 导入、故障与恢复。

## 3. 验收证据

命令均在 `backend/` 执行。PostgreSQL 使用本机 `otakuneko-db`（PostgreSQL 15.15）上的既有独立测试库 `otakuneko_b11b_test`；未读取/写入旧 `otakuneko` 库。

| 检查 | 实际命令 | 结果 |
|---|---|---|
| 锁定依赖（基础） | `uv sync --locked` | PASS，exit 0；34 packages；**会移除可选 PostgreSQL 驱动** |
| PostgreSQL 驱动 | `uv sync --locked --extra postgresql` | **NOT COMPLETED**：最终网络下载 psycopg-binary 停滞；PG 证据使用此前已获取的同一 3.3.6 包由 uv 缓存恢复，经 `PYTHONPATH=.artifacts/psycopg-runtime` 注入（不改锁文件/业务代码） |
| Python 环境 | `uv run --locked python -c "import sys; print(sys.executable)"` | PASS；`backend/.venv/Scripts/python.exe` |
| C 业务门禁（SQLite + 真实 PG） | `PYTHONPATH=.artifacts/psycopg-runtime OTAKUNEKO_TEST_POSTGRES_DSN=... uv run --locked python scripts/check_backend.py --work-package Batch11-C` | PASS，exit 0；Ruff/格式、mypy 34 源文件、**71 passed**、wheel 内容 |
| B 回归（含 `--require-postgres`） | `PYTHONPATH=.artifacts/psycopg-runtime OTAKUNEKO_TEST_POSTGRES_DSN=... ... check_backend.py --work-package Batch11-B --require-postgres` | PASS，exit 0；71 passed；PG 必需用例实际执行 |
| PostgreSQL 迁移/目录往返 | C 门禁中的 PG Repository Contract、空库迁移、Catalog import/search | PASS；0001+0002 迁移与 PG 目录往返执行 |
| 本地目录烟雾 | `uv run --locked python scripts/catalog_smoke.py --sqlite .artifacts/catalog-smoke.sqlite3 --setup-secret ... --query smoke` | PASS，exit 0；输出空本地结果、无 provider 请求 |
| `git diff --check` | `git diff --check` | PASS，exit 0 |
| 真实 Bangumi API/Archive smoke | 未运行（无凭据/未指定真实快照；不下载/不调用） | **NOT RUN** |
| TMDB、Open Library 实际 smoke | 未运行；默认禁用/未核实 | **NOT RUN** |
| 账户 Connector/回写 | 11-D 范围 | **NOT RUN** |

测试覆盖：Provider Registry/conformance、Bangumi/TMDB/OpenLibrary MockTransport 映射、存储策略过滤、Archive manifest/导入/失败保留、重复外部引用/多引用、同名不同来源、中文/日文/别名/全角归一化、本地游标与错配、Provider partial/timeout/禁用、owner/委托/维护 scope、SQLite + 真实 PostgreSQL 目录往返。

## 4. 与设计文档的差异

- 未实现公共→公共媒体合并，也未实现私有→公共身份合并；`link_external_ref` 仅允许公共媒体。A 设计中的合并规则保留，后续工作包实现。
- Provider 深度分页、429 重试预算、真实来源健康检查/缓存清理未实现；当前 Adapter 为单页最小切片。
- Bangumi Archive 数字 `relation_type` 未映射；真实 Archive 字段/关系映射未验证，fixture 仅用字符串关系。
- Open Library 启用时仍会为公共身份保存标题/外部引用（策略只禁来源字段/评分/图片）；官方条款未核实前保持禁用，报告不得称其已可用。
- 本地搜索使用 SQLite/PostgreSQL `LIKE`，未引入 FTS/向量索引；10 万/100 万规模性能归 11-E。

## 5. 限制与风险

1. **真实来源未验收**：三来源实际 smoke、Bangumi 真实 Archive、TMDB/OL 条款与可用性均 NOT RUN；C 的 PASS 仅覆盖实现/Fake/Archive fixture/双方言契约，不等于“首批来源上线”。
2. **TMDB 条款**：ML/AI 关联与商业用途限制仍未由 owner 决定；默认禁用，不能因代码存在而启用。
3. **Bangumi Archive 许可**：仍未声明；公开部署前人工确认；不声称许可。
4. **私有身份合并缺失**：本地私有媒体暂不能确认到公共实体；用户只能对已有公共媒体建库，或保留私有记录。D/E 前如需该流程需补实现与测试。
5. **PostgreSQL 依赖获取**：PG 用例需 `uv sync --locked --extra postgresql`；仅执行 `uv sync --locked` 会卸载 psycopg。最终环境因 pythonhosted 下载停滞，PG 门禁使用 uv 缓存中的同一 3.3.6 包经 `PYTHONPATH` 执行；正式环境应重新完成 `uv sync --locked --extra postgresql` 后复跑。**这不影响 SQLite/业务测试，也不改变锁文件。**
6. **FTS/规模**：本地 `LIKE` 在 100k 以上性能未测；E 的 60 秒并发/规模/备份恢复仍未完成。

## 6. 后续

- **Batch11-D** 可消费 C 的 Catalog/Identity/Provider 契约：Bangumi Provider Connection、镜像/基线/冲突、授权选择性回写；使用统一 actor/subject/delegation，不重写 Library。
- **Batch11-E** 汇总 HTTP、双方言 Schema/备份恢复/性能、独立部署；C 的真实来源 smoke 仍单列 NOT RUN。
- **Batch11 整体**仍需 D/E/F 与真实来源/账户证据，当前不标整体通过。
- 本任务未提交 Git、未修改旧 worktree/旧数据库、未执行真实账户写入。

## 7. 修改文件

新增 Service/Infrastructure：

- `backend/src/otakuneko_services/catalog.py`、`provider_contracts.py`
- `backend/src/otakuneko_infrastructure/catalog_repository.py`、`provider_registry.py`
- `backend/src/otakuneko_infrastructure/providers/{http.py,bangumi/*,tmdb/*,openlibrary/*}`
- `backend/migrations/sqlite/0002_catalog.sql`、`backend/migrations/postgresql/0002_catalog.sql`
- `backend/scripts/catalog_smoke.py`

修改：`backend/src/otakuneko_infrastructure/repository_sets.py`、`backend/src/otakuneko_services/contracts.py`、`backend/src/otakuneko_backend/composition.py`、`backend/scripts/check_backend.py`、`backend/business/pyproject.toml`、`backend/tests/backend/conftest.py`。

测试：`tests/backend/{contracts/test_providers.py,contracts/test_media_identity.py,unit/test_media_search.py,integration/test_archive.py,integration/test_catalog_routing.py,security/test_catalog_scope.py}`、`tests/backend/support/fake_provider.py`。

文档：`docs/compatibility/provider-matrix.md`（C 补录）、`docs/runbooks/catalog.md`、`docs/reports/Batch11-C.md`。
