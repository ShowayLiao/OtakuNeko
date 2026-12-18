# Batch11-F：一次性旧数据导入与迁移核对

日期：2026-11-09
状态：**PASS（合成验收）**；真实旧数据迁移 **NOT RUN**

## 基线与约束

本批次开始前重新读取并核对：`ARCHITECTURE.md`、`CONTRACTS.md`、`docs/adr/ADR-0001.md`、`docs/migration/MIGRATION.md`、`docs/superpowers/plans/2026-10-28-harness-rebuild-batch01-16.md`、Batch11-A2/B/E 报告，以及 Batch11 所需 ADR-0003/0005/0006/0007/0008/0009/0010、`docs/migration/backend-migration.md` 与 `docs/compatibility/mcp-contract.md`。文件均存在且可读取。

适用规则：业务身份只能来自逐项确认的 Owner crosswalk；媒体仅按 `(provider, entity_type, external_id)` 识别；SQLite 与 PostgreSQL 是互斥的正式目标；导入器只作离线维护工具，不进入 HTTP/MCP 或 Business wheel；source 只读，临时 crosswalk/quarantine 不进入运行时 Schema；不明确的旧排期隔离，不将累计进度伪造成 ConsumptionActivity。依据见 `ARCHITECTURE.md` §3–4、`CONTRACTS.md` A.9、ADR-0009/0010、业务 Schema §12.4 与 Batch11-F 计划条目。

前置状态：Batch11-A2、B、C、D、E 的目标 Schema、Repository 与迁移已稳定；E 报告为 PASS。旧 worktree 和已有旧数据库未打开、未读取或修改。本批只读取了 `feature-harness` 中已提交的旧模型定义以核实字段与语义。

## 实施结果

- 新增独立 importer 与 source adapter：只读 SQLite 快照，以及只读、repeatable-read PostgreSQL 隔离恢复快照；manifest 校验来源指纹、schema/mapping 版本、快照恢复证据和 Owner crosswalk。
- Dry-run 使用目标只读事务；apply 需要匹配的 Owner 批准引用、quarantine 审查引用及已校验目标备份/恢复证据。稳定批次键与 UUID、外部身份唯一约束和已有记录检查支持安全复放；已存在的 Library/Progress 不覆盖。
- Library 状态、评分、备注、标签和有明确 episode/volume 单位的累计 Progress 映射到已有 Repository；不创建 Activity。
- 旧 Schedule 全部 quarantine，原因 `ambiguous_schedule_semantics`。原因是旧模型、API schema、前端对星期编号的解释冲突，且旧记录没有足够时区/绝对日期信息。
- 报告及 quarantine 导出仅含指纹、计数、表名、源主键与原因码；staging 保存 crosswalk 和最小字段映射，不保存标题、评论或标签内容。导入器不修改业务 Schema，也不加入 Business wheel。
- SQLite 与 PostgreSQL source 都按最多 250 条 collection 分批流式读取；subject/user 关联在查询端完成，PostgreSQL 行指纹也逐批计算。预检只在内存保留当前批次，跨批去重、标题冲突计数和 quarantine 指纹使用 staging 数据库中的索引/账本。
- Apply 每个 source 批次使用独立目标事务；事务失败只回滚该批，已提交批次通过稳定 ID 和 ledger 安全复放。报告、quarantine sidecar、staging 不得与 manifest、source、目标库或目标备份路径重叠。
- Owner 批准与备份恢复证据都绑定 dry-run 的目标指纹；apply 会核对 CLI 实际选择的 SQLite 路径或 PostgreSQL 连接目标。

主要文件：

- `backend/src/otakuneko_migration/legacy_import/`
- `backend/scripts/import_legacy.py`
- `backend/scripts/check_backend.py`
- `backend/tests/backend/migration/`
- `docs/runbooks/legacy-import.md`

## 验收

本节在 Batch11-F 统一门禁结束后填写实际命令、退出码和测试计数。所有 Python 检查必须使用 `backend/` 的 uv 环境。

| 检查 | 命令 / 证据 | 结果 |
|---|---|---|
| 锁定依赖同步 | `uv sync --locked --extra postgresql` | PASS，exit 0；锁文件依赖一致，PostgreSQL extra 可用 |
| Python 解释器 | `uv run --locked --extra postgresql python -c "import sys; print(sys.executable)"` | PASS；`backend/.venv/Scripts/python.exe` |
| Batch11-F 统一门禁 | `uv run --locked --extra postgresql python scripts/check_backend.py --work-package Batch11-F --require-postgres` | PASS，exit 0；wheel、Ruff、format、Business mypy、importer mypy 均通过 |
| Backend 测试 | 统一门禁 JUnit：`backend/.artifacts/junit/Batch11-F.xml` | PASS；170 passed、6 skipped、0 failed。跳过项仅为 Batch11-E 专属长时性能测试 |
| SQLite/PostgreSQL importer | `tests/backend/migration/` | PASS；17 项 importer 测试及 2 项 schedule 分类测试通过，覆盖流式分批、路径隔离、共享媒体去重、目标绑定、source/target 双数据库、审批、失败回滚与续跑 |
| PostgreSQL 必需门禁与备份恢复 | Batch11-F 统一门禁，使用新建隔离 PostgreSQL 16 容器与缓存的 `pg_dump`/`pg_restore` | PASS；required PostgreSQL cases executed；备份恢复用例实际执行并通过 |
| Ruff / formatting / mypy | 统一门禁输出 | PASS；Ruff 与格式检查通过，Business 42 个模块和 migration 4 个模块严格 mypy 通过 |
| 架构依赖检查 | `rg` 检查 runtime packages；Business wheel 内容门禁 | PASS；runtime packages 无 importer 引用，Business wheel 不含 `otakuneko_migration` |

## 数据迁移范围

没有 Owner 单独指定的真实旧数据快照、身份 crosswalk、quarantine 审查与 apply 授权。本批**未执行真实数据 dry-run 或 apply**，真实历史数据迁移 **NOT RUN**；合成数据验收不能代表生产迁移 PASS。不得据此声称历史数据已迁移。

## 已知限制

- 本版只映射 Bangumi/Douban 的明确外部身份与五种旧收藏状态；不支持的 Provider、类型或不合法字段进入 quarantine。
- 旧类型 `6`（三次元）不推断成 `TV`，与其他不明确类型一样进入 quarantine。
- 所有旧 Schedule 都进入 quarantine。若未来确定字段含义、时区与转换目标，需先更新 ADR-0010 和 mapping version，再执行新 dry-run 与 Owner 审批。
- Windows staging ACL 需由操作者按本地保留策略限制；脚本的 POSIX mode 设置只是尽力处理，不替代 ACL。
