# Batch11-E 实施报告：HTTP、独立部署与性能验收

日期：2026-11-08
范围：Business HTTP API、独立 wheel、SQLite / PostgreSQL 生命周期门禁、备份恢复、并发与容量验收。

**当前状态：PASS。** 2026-11-08 已完成真实 Bangumi OAuth 授权、814 条收藏的完整只读 Snapshot、Preview/Selection/Confirmation 与隔离 SQLite 中的本地 Merge；未对 Bangumi 执行写操作。此后重跑 Batch11-E 独立业务门禁，隔离 PostgreSQL 16 的备份恢复及完整 backend 测试均通过（156 passed、0 skipped）。下文保留各次历史验证记录，最新证据见文末。

## 适用基线

开工前核对并读取了以下基线与本批次契约：

- [ARCHITECTURE.md](../../ARCHITECTURE.md)、[CONTRACTS.md](../../CONTRACTS.md)、[ADR-0001](../adr/ADR-0001.md)、[MIGRATION.md](../migration/MIGRATION.md)、[Batch01–Batch16 计划](../superpowers/plans/2026-10-28-harness-rebuild-batch01-16.md)。
- Batch11–13 业务边界：[ADR-0003](../adr/ADR-0003-business-service-boundary.md)、[ADR-0005](../adr/ADR-0005-media-identity-and-progress.md)、[ADR-0006](../adr/ADR-0006-provider-capabilities-and-storage.md)、[ADR-0007](../adr/ADR-0007-media-library-and-sync.md)、[ADR-0008](../adr/ADR-0008-identity-authentication-and-delegation.md)、[ADR-0009](../adr/ADR-0009-dual-database-and-legacy-import.md)、[ADR-0010](../adr/ADR-0010-media-plans-calendar-and-legacy-schedule-import.md)。
- [Backend migration](../migration/backend-migration.md)、[Service contracts](../compatibility/service-contracts.md)、[MCP contract](../compatibility/mcp-contract.md) 与 [Pre11E 前置验收](Pre11E-Final-Acceptance.md)。

本批次遵循的关键约束：HTTP 只调用 Business Service；身份与权限由服务端可信 session/context 构造；浏览器 session 使用 HttpOnly Cookie 并校验同源与 CSRF；SQLite 和 PostgreSQL 是互斥的正式数据库目标，须分别验证迁移和真实数据库行为；Catalog 搜索需保持契约语义，媒体身份不得按标题自动合并；远端 provider 验证使用只读调用。ADR-0009 与 Service Contract 已明确目录搜索的归一化及子串匹配语义。

## 实施结果

- Business HTTP API 调用现有 Service；Standalone wheel 可在仓库外临时目录安装并启动。
- 完成 SQLite 生命周期、迁移、备份恢复、Cookie/CSRF、OAuth MockTransport、Snapshot/Preview/Selection/Confirmation/本地提交及性能门禁。
- CatalogRepository.search_local 原本使用前置通配符 LIKE 并关联标题表，百万条数据下需要扫描大量行。新增 SQLite FTS5 trigram 索引与 PostgreSQL pg_trgm GIN 索引；服务层继续按归一化标题做字面子串搜索，查询至少 3 个 Unicode 字符时使用 trigram 索引，短查询回退到 LIKE。
- 标题归一化统一采用 NFKC、casefold 和空白折叠。百分号、下划线、引号仍按字面字符处理。SQLite 迁移回填既有本地标题；本地建库事务写入主标题；标题更新同步维护 SQLite 搜索索引。
- 新增 SQLite / PostgreSQL 0006 迁移和升级、索引更新、短查询及特殊字符回归测试。性能测试通过 CatalogRepository.search_local 实测真实查询路径。
- ADR-0009 记录两种数据库的目录子串索引策略；Service Contract 记录统一搜索语义。

SQLite 使用 [FTS5 trigram tokenizer](https://www.sqlite.org/fts5.html#the_trigram_tokenizer)，PostgreSQL 使用 [pg_trgm](https://www.postgresql.org/docs/current/pgtrgm.html)。两种实现均已在隔离真实数据库门禁中验证；PostgreSQL migration 与 GIN 查询的最终证据见下方 2026-11-08 复验记录。

## 性能验收

环境：Windows 11、AMD64、Python 3.13.5、SQLite 3.45.3；WAL、FULL synchronous、5 秒 busy timeout。数据为确定性公开媒体记录，每条记录一个主标题。

| 目录行数 | 导入耗时 | 数据库大小 | 查询 P50 | 查询 P95 | 查询 P99 |
|---:|---:|---:|---:|---:|---:|
| 10k | 0.276s | 9,596,928 bytes | 5.67ms | 7.18ms | 7.79ms |
| 100k | 2.534s | 92,205,056 bytes | 22.04ms | 24.26ms | 27.02ms |
| 1M | 26.547s | 904,802,304 bytes | 25.22ms | **27.42ms** | 28.11ms |

百万条目录的 P95 从优化前 1409.63ms 降至 27.42ms，约快 51.4 倍；相对 300ms 目标留有余量。100k 批量导入期间的查询 P95 为 26.11ms。完整性能门禁已重新执行并通过，性能不再是 Batch11-E 阻塞项。原始 JSON 指标保存在 backend/.artifacts/performance/。

## 验证记录

所有 Python 验证通过 backend 的 uv 项目环境执行。

| 检查 | 命令 / 证据 | 结果 |
|---|---|---|
| 锁定依赖同步 | `uv sync --locked --extra postgresql`（backend/） | PASS，exit 0；psycopg 3.3.6 已安装 |
| Python 环境 | `uv run --locked --extra postgresql python -c "import sys; print(sys.executable)"` | PASS，路径为 backend\.venv\Scripts\python.exe |
| Batch11-E 完整门禁 | `uv run --locked --extra postgresql python scripts/check_backend.py --work-package Batch11-E --require-postgres` | **PASS，exit 0**；实际 PostgreSQL DSN 已配置 |
| wheel build / 内容 | 完整门禁 | PASS，含 Business Services 与迁移 |
| Ruff / 格式 | 完整门禁 | PASS；80 files already formatted |
| mypy | 完整门禁 | PASS；42 source files |
| Architecture dependency review | service / infrastructure imports | PASS；未发现 Web framework、ORM、harness_core 或 otakuneko_backend imports |
| backend 全量测试 | 完整门禁 JUnit：backend/.artifacts/junit/Batch11-E.xml | 152 passed、0 skipped、0 failed；188.91s；2 warnings |
| PostgreSQL required gate | 完整门禁；隔离 PostgreSQL 16.15 | PASS；真实执行 migration、repository/catalog、CAS/幂等与 schema backup/restore 合同 |
| SQLite 1M 性能测试 | tests/backend/performance/test_business_performance.py::test_sqlite_catalog_scale_queries[1000000] | PASS，1 passed；P95 27.42ms（完整门禁复测） |
| Bangumi 公共 Search / Detail | `BangumiLookup` 对 `https://api.bgm.tv` 的真实只读请求 | PASS；搜索 5 个候选（2.404s），对首个候选查询详情成功（2.098s） |
| Bangumi 目录 smoke 脚本 | `scripts/catalog_smoke.py --enable bangumi --query Frieren --limit 5` | 两次返回 partial：一次 `provider_invalid_response`、一次触发 3 秒 provider timeout。单独 adapter Search/Detail 请求成功；不将 partial 记作 smoke PASS |
| Bangumi 账户 Snapshot / 本地 Merge 闭环 | OAuth 客户端配置与用户授权当前不可用 | **NOT RUN**；尚未获得真实账户身份，不能验证私有 Snapshot/Preview/Selection/Confirmation/Commit |

本轮真实 PostgreSQL 验收还修正了 migration 0006 的 `pg_trgm` operator class 显式 schema 作用域、psycopg mapping row 的计数读取，以及升级测试中随迁移序列动态核对最新版本的断言。首次复跑时复用了旧测试数据库公共 schema，旧 checksum 留存导致三项报错；改用全新专用测试数据库后最终门禁通过。旧 worktree、既有容器数据库和真实用户数据均未用于验收。

## 代码审查修复复核（2026-11-07）

- HTTP 边界新增 Host 校验：只接受配置主机；loopback 绑定额外接受 `localhost`、`127.0.0.1` 和 `::1`；通配绑定只接受 IP 字面量。恶意 Host 即使带有与自身匹配的 Origin，也会在路由前收到 400，不能取得本地 session cookie。
- SQLite 与 PostgreSQL 的 0006 迁移现在在记录迁移完成前调用统一的 `normalize_catalog_title` 回填全部既有标题；SQLite 随后重建 FTS5 索引。回填与迁移账本处于同一事务。
- 新增 HTTP Host、SQLite Unicode 回填及 PostgreSQL Unicode 回填回归测试；Batch11-E PostgreSQL gate 同时要求执行 PostgreSQL 回归用例。

| 检查 | 命令 / 证据 | 结果 |
|---|---|---|
| 锁定依赖同步 | `uv sync --locked`（backend/） | PASS，exit 0 |
| Python 项目环境 | `uv run --locked python -c "import sys; print(sys.executable)"` | PASS，指向 `backend/.venv/Scripts/python.exe` |
| 定向回归 | HTTP、SQLite schema lifecycle、PostgreSQL migrations 与 backend gate 测试 | 14 passed、2 skipped；PostgreSQL 两例因未配置 DSN 跳过 |
| Batch11-E 统一门禁 | `uv run --locked python scripts/check_backend.py --work-package Batch11-E` | FAIL，exit 1；wheel、Ruff、格式、mypy 与 SQLite 必需门禁通过；全量测试 145 passed、9 skipped、0 failed；失败原因是 required PostgreSQL DSN 未设置 |
| PostgreSQL Unicode 迁移回归 | `test_postgres_search_migration_normalizes_legacy_local_titles` | NOT RUN；当前环境缺少 `OTAKUNEKO_TEST_POSTGRES_DSN` |

修复前新增的 Host 与 SQLite Unicode 回归用例均按预期失败；修复后通过。最新复核未连接 PostgreSQL，因此本次 Python 回填逻辑的 PostgreSQL 执行结果仍待真实数据库验证；上一轮 PostgreSQL PASS 记录未覆盖本次新增代码。

## 当时的限制与待办（记录于 OAuth 验收前；当前状态见文末）

1. 完成 Bangumi 用户授权后，重跑 authenticated OAuth 与私有 Snapshot/Preview/Selection/Confirmation/本地 Commit 闭环；凭据应在本地环境配置，不要写入报告。
2. 公共 Bangumi 搜索/详情端点在 E 的 3 秒来源时限附近波动；本轮记录到一次 invalid response 和一次 timeout。无需放宽服务时限即可直接 adapter 完成真实只读 Search/Detail，但后续完整账户闭环仍需在实际授权环境验证。
3. Standalone 当前仅覆盖 loopback Local Owner session，Remote IdP verifier 尚未接入启动组合根，不能将 standalone 描述为远程身份生产就绪。
4. OAuth 账户闭环证据补齐前，Batch11-E 与 Batch11 整体保持 INCOMPLETE；暂不开始 Batch11-F。
5. 未读取、导入或修改旧 worktree、既有数据库或真实用户数据；未创建 Git commit。

## 主要修改文件

- HTTP / 组合与配置：backend/src/otakuneko_backend/http_api.py、composition.py、config.py。
- 搜索与服务：backend/src/otakuneko_infrastructure/catalog_repository.py、backend/src/otakuneko_services/normalization.py、catalog.py、library.py。
- Snapshot / Merge 分页：backend/src/otakuneko_backend/http_api.py、backend/src/otakuneko_services/media_merge.py、backend/src/otakuneko_infrastructure/media_merge_repository.py。
- 数据库：backend/migrations/sqlite/0006_catalog_substring_search.sql、backend/migrations/postgresql/0006_catalog_substring_search.sql。
- 门禁与测试：backend/scripts/check_backend.py、repository_sets.py、Catalog routing、schema lifecycle、PostgreSQL migration 与 Gate04 测试、business performance、HTTP 与 standalone 测试。
- 契约与决策：[ADR-0009](../adr/ADR-0009-dual-database-and-legacy-import.md)、[Service contracts](../compatibility/service-contracts.md)。

## 2026-11-07 Git review 修复复核

此前的百万条 P95 27.42ms 仅覆盖唯一标题，不能代表常见词。新增常见词样本后，修复前百万条查询 P95 2721.10ms，超过 ADR-0009 的 300ms 目标。SQLite 新增 0007 最近更新顺序索引；Repository 先检查有界的最近 512 条候选，结果不足一页时回退到原 FTS5 查询，保持稀有词与分页语义。新增排序、分页和稀有词回退测试。百万条合成数据复测：唯一标题 P95 28.72ms，常见词 P95 4.22ms，性能测试 exit 0。0006 的 NFKC/casefold/空白归一化已由迁移执行器在同一事务中实现，原 review 将 SQL `lower()` 中间步骤误判为最终数据，已核正。

| 检查 | 命令或证据 | 结果 |
|---|---|---|
| 锁定环境 | `uv sync --locked --extra postgresql`；`uv run --locked --extra postgresql python -c "import sys; print(sys.executable)"` | exit 0；解释器位于 `backend/.venv` |
| SQLite 百万条常见词 | `uv run --locked --extra postgresql python -m pytest tests/backend/performance/test_business_performance.py::test_sqlite_catalog_scale_queries[1000000]`，设置 `OTAKUNEKO_RUN_PERFORMANCE=1`，临时目录位于 `.artifacts` | exit 0；P95 4.22ms；原始 JSON 位于 `.artifacts/performance/` |
| PostgreSQL Unicode 升级 | `uv run --locked --extra postgresql python -m pytest tests/backend/integration/test_postgres_migrations.py -k normalizes_legacy_local_titles`，使用新建的隔离 PostgreSQL 15 容器 | exit 0；1 passed。测试改为读取数据库内部归一化列，不改变 `list_titles()` 的公开投影 |
| Batch11-E 完整业务门禁 | `uv run --locked --extra postgresql python scripts/check_backend.py --work-package Batch11-E --require-postgres`，设置 UTF-8 与隔离 DSN | **exit 1**；154 passed、1 skipped；wheel、Ruff、mypy、SQLite 性能与真实 PostgreSQL 迁移测试通过；宿主机缺少 `pg_dump/pg_restore`，必需备份测试被 skip |
| PostgreSQL 备份恢复补充 | 在本轮隔离容器内对合成表执行 `pg_dump`、删除测试 schema、`pg_restore` 并核对恢复值 | exit 0；恢复值为 `synthetic-backup-check`；此补充不替代必需 pytest 用例的 PASS |

Batch11-E 仍为 **INCOMPLETE**：正式备份恢复用例未运行，Bangumi OAuth 私有账户闭环仍为 NOT RUN。未读取或修改既有数据库、旧 worktree 与真实用户数据。

## 2026-11-08 PostgreSQL 正式门禁复核

使用一次性 `postgres:16` 容器及隔离测试数据库，未连接已有 `otakuneko-db` 容器。Windows 宿主机的 PostgreSQL 16.15 可移植客户端仅解压至 `backend/.artifacts/postgres-win`，通过本轮进程的 `PATH` 提供给原 pytest 用例；没有改写备份测试或安装系统服务。

| 检查 | 命令 / 证据 | 结果 |
|---|---|---|
| uv 锁定环境与解释器 | `uv sync --locked --extra postgresql`；`uv run --locked --extra postgresql python -c "import sys; print(sys.executable)"` | PASS，exit 0；解释器为 `backend/.venv/Scripts/python.exe` |
| PostgreSQL 原正式备份恢复用例 | `uv run --locked --extra postgresql python -m pytest tests/backend/integration/test_postgres_migrations.py::test_postgres_migration_ledger_and_backup_restore -q -rs --basetemp=.artifacts/pg-backup-native -p no:cacheprovider` | PASS，exit 0；1 passed，未 skip |
| Batch11-E 完整独立业务门禁 | `uv run --locked --extra postgresql python scripts/check_backend.py --work-package Batch11-E --require-postgres`；设置隔离 `OTAKUNEKO_TEST_POSTGRES_DSN` 和客户端 `PATH` | **PASS，exit 0**；155 passed、0 skipped、2 warnings；wheel、Ruff、格式、mypy、SQLite 和 PostgreSQL required gates 均 PASS |
| Bangumi 真实账户 OAuth/只读快照与本地 Merge | 等待应用客户端配置及用户在本机完成授权 | **NOT RUN**；Fake/Mock 闭环不替代真实账户证据 |

截至上表记录时，独立门禁已通过，但 Batch11-E 仍等待真实 Bangumi 账户闭环。前文 2026-11-07 的备份测试 skip 和 PostgreSQL 环境缺口均为历史记录；前者已由上表证据消除，OAuth 闭环及最终门禁见下节。

## 2026-11-08 Bangumi OAuth 闭环与最终复验

按用户授权在本机完成真实 Bangumi OAuth。客户端凭据只从 `backend/.artifacts/bangumi-oauth.env.ps1` 读取，未写入输出或报告。授权码通过 `127.0.0.1:8000` 回调一次性交换；随后使用隔离临时 SQLite 数据库完成账户绑定、真实账号收藏读取、快照映射，以及 Merge Preview、Selection、Confirmation 与本地提交 API 流程。真实 Snapshot 为 814 条，完整性为 `complete`；`LOCAL_MERGE_PASS`。未调用 Provider 写接口，临时数据库在脚本退出时清理。

真实闭环首次发现完整 Snapshot/Preview 响应可能超过 256 KiB。HTTP API 现为 Snapshot 与 Merge Preview 增加分页：`limit` 默认 20、最大 100，短期签名游标绑定资源 ID；新增带 ACL/绑定状态检查的 Preview GET。单条记录超过响应上限时返回 413。Service Contract 已记录该 HTTP 行为。新增 800 条合成数据回归，验证 Snapshot 与 Preview 可完整翻页、游标篡改被拒绝、他人不能读取 Preview。

| 检查 | 命令 / 证据 | 结果 |
|---|---|---|
| Bangumi 真实 OAuth 与账户闭环 | 本地回调 + 隔离 SQLite；不输出 token/code | PASS；OAuth 交换、账户绑定、814 项完整 Snapshot、Preview、Selection、Confirmation、Local Merge 均通过 |
| 大 Snapshot/Preview 分页回归 | `tests/backend/integration/test_http_media.py::test_large_snapshot_and_preview_are_bounded_and_pageable` | PASS；800 条合成条目完整读取，游标篡改返回 400，未授权 Preview 读取返回 401 |
| 锁定依赖同步 | `uv sync --locked --extra postgresql`（backend/） | PASS，exit 0 |
| Python 项目环境 | `uv run --locked --extra postgresql python -c "import sys; print(sys.executable)"` | PASS，路径为 `backend/.venv/Scripts/python.exe` |
| Batch11-E 完整独立业务门禁 | `uv run --locked --extra postgresql python scripts/check_backend.py --work-package Batch11-E --require-postgres` | **PASS，exit 0**；156 passed、0 skipped、2 warnings；SQLite 与隔离 PostgreSQL 必需门禁均通过 |
| wheel / Ruff / 格式 / mypy | Batch11-E 完整门禁 | PASS；wheel 构建和内容检查、Ruff、80 files 格式检查、42 个业务源码 strict mypy 均通过 |
| PostgreSQL 备份恢复 | Batch11-E 完整门禁；一次性 PostgreSQL 16 容器 + PostgreSQL 16.15 客户端 | PASS；必需 `pg_dump/pg_restore` 用例实际执行并通过；测试后已停止本轮专属容器 |

Batch11-E 验收现已全部完成并记为 **PASS**。Batch11 汇总仍为 INCOMPLETE，因为 Batch11-F 尚未执行；本轮没有自动进入下一批次或创建 Git commit。未读取、导入或修改旧 worktree、既有容器数据库与真实旧数据。
