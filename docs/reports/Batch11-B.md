# Batch11-B 实施报告：基础业务服务与 Repository

日期：2026-10-30  
范围：Identity、Library、Progress、Media Plan、Calendar、Activity 与 SQLite/PostgreSQL Repository 初始实现。  
状态：**PASS（本地 SQLite + 真实 PostgreSQL 15 独立测试库）**。SQLite、双方言 Repository Contract、PostgreSQL 空库迁移/服务切片与离线业务门禁通过；性能、备份恢复及远端 CI 仍按 Batch11-E 与 NOT RUN 记录。

## 架构基线与本批适用约束

开始前核对并实际读取了 [`ARCHITECTURE.md`](../../ARCHITECTURE.md)、[`CONTRACTS.md`](../../CONTRACTS.md)、[`ADR-0001`](../../docs/adr/ADR-0001.md)、[`MIGRATION.md`](../../docs/migration/MIGRATION.md) 和 Batch01–16 执行计划。Batch11 另读取 [`ADR-0003`](../../docs/adr/ADR-0003-business-service-boundary.md)、[`ADR-0005`](../../docs/adr/ADR-0005-media-identity-and-progress.md)、[`ADR-0006`](../../docs/adr/ADR-0006-provider-capabilities-and-storage.md)、[`ADR-0007`](../../docs/adr/ADR-0007-media-library-and-sync.md)、[`ADR-0008`](../../docs/adr/ADR-0008-identity-authentication-and-delegation.md)、[`ADR-0009`](../../docs/adr/ADR-0009-dual-database-and-legacy-import.md)、[`ADR-0010`](../../docs/adr/ADR-0010-media-plans-calendar-and-legacy-schedule-import.md)、[`backend-migration.md`](../../docs/migration/backend-migration.md)、[`backend-schema.md`](../../docs/migration/backend-schema.md)、[`service-contracts.md`](../../docs/compatibility/service-contracts.md) 与 [`mcp-contract.md`](../../docs/compatibility/mcp-contract.md)。以上文件均存在且可读取。

本批落实的条款包括：依赖由业务边界向基础设施单向流动；Harness Core 不依赖 OtakuNeko 业务包；服务端认证上下文区分 actor、owner/authorization subject 与 delegation，并在每次资源操作重新检查 session/grant 和 scope；远程身份注册、绑定、解析和会话签发统一接受凭据并经注入的 verifier 验证；系统主体 allowlist 从配置传至 IdentityService；Repository 写入使用事务、原子幂等 request key 占位与 revision；Library、Progress、Plan、Activity、Calendar 生命周期相互分离，reading 总量仅允许用于 edition 粒度媒体；SQLite 与 PostgreSQL 是独立正式目标，运行时显式选择单一后端，不双写、不静默切换。B 使用本地合成媒体与关系数据，不读取已知旧 worktree 或数据库。

## 实现结果

- Identity/Auth：本地 Owner 初始化、稳定本地 User、ExternalIdentity、session token digest、principal 构造、委托 grant 与撤销/过期复验；外部身份相关入口不能直接接收调用者构造的 issuer/subject；Profile 与 Provider profile snapshot 分离。`OTAKUNEKO_TRUSTED_SYSTEM_PRINCIPALS` 配置经过组合根传递。
- Library：本地媒体及可见媒体收藏；标签 NFKC/casefold/空白归一、完整替换、revision 部分更新、资源 owner 隔离、按状态/标签/类型/标题过滤和 keyset 分页。
- Progress：类型化 episodic/completion/reading 记录；非 edition 媒体拒绝带 total 的 reading 记录；受 `contains` 关系和实体粒度校验的单元状态；观看/阅读计数派生、冲突拒绝、同事务删除。
- Calendar：版本化 Media Plan、消费 Activity、用户事件和需确认的 Agent Proposal；revision 更新/取消/确认；按 IANA 时区展开受限的 weekly recurrence。
- Infrastructure：独立 SQLite 与 PostgreSQL 初始迁移及 RepositorySet；媒体关系类型/规则、Library 标签关联、Progress 单元状态和双数据库类型映射。
- 幂等：事务内以唯一键 `ON CONFLICT DO NOTHING` 原子创建 `in_progress` 占位，完成时更新占位；竞争请求读取摘要和状态，已完成时重放原结果，参数不同则返回 key 冲突。
- 门禁：`backend/scripts/check_backend.py` 独立于 Harness Core 检查业务包、测试、依赖边界和 wheel 包内容；pytest 临时目录在 `backend/.artifacts` 中管理。

## 验收证据

依赖同步命令在 `backend/` 执行：

| 检查 | 实际命令 | 结果 |
|---|---|---|
| 锁定依赖同步 | `uv sync --locked` | PASS，exit 0 |
| Python 环境 | 独立门禁检查 `sys.executable` 位于 `backend/.venv` | PASS：`backend/.venv/Scripts/python.exe` |
| 业务统一门禁 | `uv run --locked python scripts/check_backend.py --work-package Batch11-B` | PASS，exit 0 |
| Ruff | 门禁中的 `ruff check` | PASS |
| 格式 | 门禁中的 `ruff format --check` | PASS |
| mypy | 门禁中的业务包 `mypy --strict` | PASS，18 个源文件无问题 |
| 功能/合同/安全/架构/SQLite 集成测试 | 门禁执行 `pytest tests/backend`，临时目录位于 `.artifacts` | PASS：35 passed，2 skipped，1 warning |
| Wheel 构建与内容 | 门禁中的 no-isolation wheel build 和包内容检查 | PASS |
| `git diff --check` | `git diff --check` | PASS，exit 0；仅有 Git 行尾转换提示 |
| PostgreSQL Contract/集成 | `OTAKUNEKO_TEST_POSTGRES_DSN` 指向独立 `otakuneko_b11b_test` 库 | PASS（2026-10-31 补录，见文末）：2 个真实 PG 用例通过；旧 `otakuneko` 库未读写业务记录 |

业务测试使用独立临时 SQLite 文件和合成数据，覆盖本地媒体、身份 verifier 边界、委托 ACL、资源隔离、Progress edition 粒度、幂等占位/重放、Library/Progress、日历/计划与 Repository 合同；另以真实文件验证 1 写入者 + 5 查询者、2 写入者 + 5 查询者并发，以及 10,000 条设置记录的索引查询 P95 小于 300ms。未调用生产数据库、外部写接口、收费模型或旧数据。uv 用户缓存受沙盒权限限制，`uv sync --locked` 和统一门禁按仓库指令通过授权非沙盒进程执行；门禁确认解释器为 `backend/.venv/Scripts/python.exe`。一次独立裸 pytest 命令未能使用默认临时目录，未产生测试结果；统一门禁已按要求在 `.artifacts` 下运行并通过。门禁结果中的 PASS 仅适用于已实际执行的检查。

验证过程记录：初次统一门禁曾因本轮代码的 Ruff 格式和 mypy 类型窄化失败（exit 1），修复后复跑通过；新增 SQLite smoke 的首次门禁也仅因 Ruff 格式失败（exit 1），格式修正后最终门禁 exit 0。一次未设置 `--basetemp` 的定向 pytest 在默认临时目录权限处失败（exit 1，未执行测试）；不将其算作功能失败或通过证据。

## 最终 Review 与限制

- Service 与 Infrastructure 通过 `tests/backend/architecture/test_dependencies.py` 依赖检查；业务服务不导入 Harness Core、Web 框架、ORM 或 Provider SDK。
- 本轮审查确认并修复了三项重要问题：外部身份裸断言入口、非 edition reading total、幂等查询后插入竞态；另补齐系统主体 allowlist 配置链路。SQLite 离线用例覆盖新增行为及文件数据库并发/10,000 条记录容量 smoke。
- PostgreSQL DDL、迁移和 Repository 代码已实现并打包；2026-10-31 已在独立测试库完成真实 PostgreSQL 的 Repository Contract 与迁移/服务切片检查（见文末补录），此前 DSN 不可用的限制已解除。
- 当前 SQLite 测试是短时并发与 10,000 条索引查询 smoke；60 秒并发负载、100,000/1,000,000 条规模、100,000 条导入、备份/恢复与完整 P50/P95/P99 基准仍需在 Batch11-E 执行并记录，不能由本次 smoke 推断通过。
- 公共来源目录、Provider Registry 与来源播出由 Batch11-C 提供；本报告不将其未实现/未运行范围计作 B 的通过证据。
- 没有修改 Batch01–08 报告、旧 worktree、旧数据库或用户真实数据；未创建 Git commit。

## 后续

PostgreSQL 补验已于 2026-10-31 完成（见文末补录），Batch11-B 在本地 SQLite + 真实 PostgreSQL Contract/迁移范围内记为 PASS。60 秒并发、100,000/1,000,000 条规模、备份恢复与完整性能基准仍留待 Batch11-E，远端 CI 仍为 NOT RUN。Batch11-C 是否并行推进按主计划及用户指示决定。

## Review 修复补录（2026-10-30）

修复独立 review 发现的 Identity/Profile 并发问题：解绑前先锁定 owner 用户行，PostgreSQL 使用 `SELECT ... FOR UPDATE`，SQLite 使用写事务锁；Profile 更新检查 CAS 影响行数为 1，失败时返回当前 revision 的 `revision_mismatch`。Harness 与业务 Backend 的发布配置已分离，`check_backend.py` 从 `backend/business/pyproject.toml` 构建 `otakuneko-backend` wheel，继续检查服务和两套迁移均在 wheel 内。

`uv run --locked python scripts/check_backend.py --work-package Batch11-B`：PASS，exit 0；Ruff、格式、mypy 18 个业务源码文件、38 passed/2 skipped，以及业务 wheel 构建和内容检查通过。归档检查确认业务 wheel 仅含 `otakuneko_services`、`otakuneko_infrastructure`、`otakuneko_backend` 三个包根，不包含 Harness 包。新增 SQLite 用户锁并发测试与 PostgreSQL `FOR UPDATE` SQL 生成断言均通过。真实 PostgreSQL Contract/集成检查在该补录时为 NOT RUN（`OTAKUNEKO_TEST_POSTGRES_DSN` 未设置），当时状态为 PARTIAL；2026-10-31 已用独立测试库完成补验，最新状态见下。

## PostgreSQL 复验补录（2026-10-31）

- **实例复用**：复用本机 Docker 中已在运行的 `otakuneko-db`（PostgreSQL 15.15-alpine），未另起实例。该实例原有 `otakuneko` 库是旧应用库，按迁移规则只读；本轮仅做元数据/行数核对（未读取业务记录内容、未导入、未修改或删除），确认其为非空旧数据（`collection` 1058、`subject` 1058、`users` 1），因此不可作为测试目标；另建独立测试库 `otakuneko_b11b_test`（owner `otaku`），由 `migrations/postgresql/0001_business_core.sql` 建出全新业务 Schema。
- **Redis**：Batch11-B 没有 Redis 依赖或缓存用例，`otakuneko-redis` 未使用、未写入。
- **环境**：`uv sync --locked --extra postgresql` 安装 psycopg 3.3.6，`uv.lock` 无变化；`OTAKUNEKO_TEST_POSTGRES_DSN` 仅在进程环境设置，不写入仓库，口令不在本报告回显。
- **范围**：真实 PostgreSQL 覆盖 Repository Contract 与空库迁移/服务切片；身份、ACL、委托、Plan/Activity 等服务级用例仍按现有 SQLite fixture 运行，完整跨方言服务矩阵与性能/备份基准留待 Batch11-E。

| 检查 | 实际命令 | 结果 |
|---|---|---|
| 锁定依赖与 psycopg | `uv sync --locked --extra postgresql` | PASS，exit 0；psycopg 3.3.6 |
| 完整业务门禁（含真实 PostgreSQL） | `uv run --locked python scripts/check_backend.py --work-package Batch11-B`（`OTAKUNEKO_TEST_POSTGRES_DSN` 指向 `otakuneko_b11b_test`） | PASS，exit 0；Ruff、格式、mypy 18 个源文件、pytest **40 passed**（原先跳过的 2 个 PG 用例已实际执行）、业务 wheel 构建与内容检查通过 |
| 迁移重复执行 | `pytest ... test_postgresql_repository_contract ... test_postgres_migration_opens_empty_schema_and_supports_service_slice -q` | PASS，exit 0；2 passed；在已迁移库上重跑，`schema_migrations` 校验与事务回滚正常 |
| 旧库保护 | `docker exec otakuneko-db psql -U otaku -d ...` 只读元数据/行数核对 | PASS；旧库为非空旧数据（1058/1058/1），未读取业务记录、未写入；测试库与旧库分离 |
| 远端 CI / 完整性能与备份 | 未运行 | **NOT RUN**，留待 Batch11-E |

测试库可重复使用；如需完全重置：`docker exec otakuneko-db psql -U otaku -d postgres -c "DROP DATABASE otakuneko_b11b_test"` 后重新 `CREATE DATABASE otakuneko_b11b_test OWNER otaku`。
