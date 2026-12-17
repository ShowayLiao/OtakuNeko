# Batch11-D 实施报告：Bangumi Provider Connection（BYOK）与选择性同步

日期：2026-11-03
范围：Provider Connection、账户元数据绑定/撤销、收藏镜像、字段基线/冲突、pull、选择性回写与 unknown 核对。
状态：**PASS（BYOK 重做/门禁范围）**。Fake Connector、首次/重复导入、三方冲突、pull、push/unknown、查询、撤销、owner/scope 隔离与双方言迁移通过；**真实 Bangumi OAuth/API 与账户读写仍为 NOT RUN**。Batch11 整体尚未完成。

## 1. 基线与决策

开始前读取 [`ARCHITECTURE.md`](../../ARCHITECTURE.md)、[`CONTRACTS.md`](../../CONTRACTS.md)、[`ADR-0001`](../../docs/adr/ADR-0001.md)、[`MIGRATION.md`](../../docs/migration/MIGRATION.md)、ADR-0003/0005/0006/0007/0008/0009/0010、[`backend-migration.md`](../../docs/migration/backend-migration.md)、[`mcp-contract.md`](../../docs/compatibility/mcp-contract.md) 与 Batch01–16 计划。文件均存在且可读。

用户确认正式使用采用 **BYOK**：凭据由前端持有、按请求传入，后端不建立 Secret Store/不持久化。该决策已由 [`ADR-0011`](../../docs/adr/ADR-0011-frontend-held-credentials-byok.md) 固定，并适用于业务 Provider 与模型 Provider。D 已立即按此重做；模型 Provider/Host 与 C 的 TMDB/Open Library 仍待迁移（见 §5、TODO）。

## 2. 实现结果

### 2.1 元数据绑定（无服务端凭据）

- `AccountSyncService.register_binding(context, provider, credential)`：要求 `sync.authorize`；Connector 用本次前端凭据验证 external account；失败 `provider_unauthorized`，不创建 active binding。
- `account_bindings` 只保存 provider/external account id/scopes/status/revision；**不写 token/refresh token**，`credential_ref` 列不再由服务写入；同 active external account 部分唯一，重复返回 `duplicate_binding`。
- `list_bindings`/`revoke_binding`/`update_preferences`；无后台/定时同步：没有凭据就不会无人值守继续运行。
- 移除了 D 之前的 `CredentialVault`、服务端 OAuth Authorizer 与进程内 token 缓存。

### 2.2 导入/镜像（每次带凭据）

- `import_collection(..., credential=...)`：凭据只作为本次调用参数传给 Connector，不写 DB/DTO/日志；缺失/无效返回 `invalid_credential`/`provider_unauthorized`。
- `external_collection_items`：binding+provider+entity 唯一；有界分页（100 页/5000 条）；远端删除只标 `remote_deleted`。
- 精确外部引用解析 Catalog；仅显式 `create_missing_library_items` + `catalog.maintain` 才创建缺失公共实体；仅显式创建 Library；`import_initial_progress` 只对新建 item 导入 episode/volume。
- 已有 item 不覆盖；差异写 open conflict。

### 2.3 三方比较/拉取

- `plan_sync`：local/mirror/baseline 三向比较；`both_changed`/`no_baseline` 默认 open，不静默覆盖。
- `pull_fields` 默认空；`update_preferences` 显式启用；`apply_remote_changes` 只应用 `remote_changed` 且已启用字段；成功后才推进 baseline。
- `resolve_conflict` 记录 `resolved_local/resolved_remote`；**remote 选择的本地字段应用仍未实现**（见限制）。

### 2.4 选择性回写/unknown（每次带凭据）

- `sync_operations`：稳定 op_key=request_key、digest、补丁、期望 baseline、status/attempt/result；不保存凭据。
- `push_fields(..., credential=...)`：`delivered`/`failed`/`unknown`；同 key 同 digest 重放，改参拒绝；unknown 不换 key。
- `query_operation(..., credential=...)`：`confirmed_succeeded` 才推进 baseline；unknown 保持 unknown；operation 跨重启可查，但下次调用仍需前端凭据。
- 撤销后 import/push 拒绝；远端失败/删除不删除本地 Library/Progress。

### 2.5 存储/组合/门禁

- 新增 SQLite/PostgreSQL `0003_account_sync.sql`：bindings/mirrors/baselines/conflicts/operations；部分唯一索引、FK、JSON/时间映射。`credential_ref` 保留列但不再写入（BYOK 下始终 NULL）。
- `AccountSyncStore`/`AccountSyncRepository` 复用共享事务；`BackendServices` 增加 `account_sync`；`ProviderConfig` 移除 OAuth client secret 字段；组合根只构造 Bangumi Connector，不构造服务端 Authorizer。
- `check_backend.py` 支持 `--work-package Batch11-D`；D 门禁检查文件/测试/迁移与 wheel。
- [`account-sync.md`](../../docs/runbooks/account-sync.md) 重写为 BYOK 运行手册。

## 3. 验收证据

命令在 `backend/` 执行；PostgreSQL 使用独立测试库 `otakuneko_b11b_test`，未读写旧库。

| 检查 | 实际命令 | 结果 |
|---|---|---|
| D 业务门禁（SQLite + 真实 PG） | `PYTHONPATH=.artifacts/psycopg-runtime OTAKUNEKO_TEST_POSTGRES_DSN=... uv run --locked python scripts/check_backend.py --work-package Batch11-D` | PASS，exit 0；Ruff/格式、mypy 37 源文件、**81 passed**、wheel 内容 |
| D 定向测试 | `pytest tests/backend/{contracts/test_account_connectors,integration/test_sync_conflicts,integration/test_sync_recovery,security/test_account_scope}.py` | PASS；绑定、导入、冲突、pull、push/unknown、重启查询、撤销、owner/scope、缺失凭据拒绝、DB `credential_ref` 为 NULL |
| PostgreSQL 迁移 | D 门禁全量测试执行迁移/Repository Contract；`0003` 双方言应用 | PASS（D 服务用例主要在 SQLite；真实 PG D 服务矩阵未单列） |
| `git diff --check` | `git diff --check` | PASS |
| 真实 Bangumi OAuth/API | 未运行；无凭据/授权，未调用 | **NOT RUN** |
| 真实账户写入 | 未运行 | **NOT RUN** |
| 旧库/旧数据 | 未读取/写入 | PASS（边界） |

## 4. 限制与未实现

1. **真实 Bangumi 未验收**：OAuth、真实收藏分页、字段映射、PATCH 回写均未实际调用；不得声称平台兼容或账户同步上线。
2. **`resolve_conflict(resolution=remote)` 仍只记录状态**：远端值尚未应用到本地 Library/Progress；显式 pull 走 `apply_remote_changes`。冲突默认不覆盖，但该缺口需修复。
3. **第二 Fake Connector** 复用同一 `fake` provider 命名空间、替换 Connector 实例；尚未用独立 provider id 证明“新增 Connector 不改 Library”。
4. **PG D 服务矩阵**：PG 覆盖迁移/共享 Repository Contract；D 服务全流程主要在 SQLite。
5. **BYOK 尚未全仓落地**：D 的 Bangumi 账户同步已按 ADR-0011 重做；模型 Provider/Host 已实现外部注入过渡（env + per-call 凭据，见 [Model-BYOK 报告](Model-BYOK-External-Injection.md)），但前端 per-Run 凭据仍未实现；C 的 TMDB/Open Library 等 `ProviderConfig` 共享 key 路径仍需迁移（本地 todo `byok-remaining.md`，不提交）。
6. **前端风险**：key 在浏览器存储受 XSS/扩展/共享设备影响；需 TLS/CSP/短 token/清除入口，不能写入 URL/日志/分析事件。后端只能保证不持久化、不回退共享 key、不记录敏感值。

## 5. 后续

- **Batch11-E**：HTTP/独立部署、双后端完整迁移/备份恢复/性能、PG D 服务矩阵与真实来源 smoke 的 NOT RUN。
- **Core/Host BYOK**：按 ADR-0011 实现 per-Run 模型凭据、无持久化、缺凭据 fail closed、恢复不静默重放；见 TODO。
- **C 业务 Provider BYOK**：TMDB/Open Library 等共享 key 路径迁移；真实 smoke 仍需授权。
- 计划状态表已更新 D 为 PASS（BYOK 重做/门禁范围），E–F 仍 NOT STARTED。
- 未提交 Git、未修改旧 worktree/旧数据库、未执行真实账户写入。

## 6. 修改文件

新增：

- `backend/src/otakuneko_services/account_sync.py`
- `backend/src/otakuneko_infrastructure/account_sync_repository.py`
- `backend/src/otakuneko_infrastructure/providers/bangumi/account_connector.py`
- `backend/migrations/sqlite/0003_account_sync.sql`、`backend/migrations/postgresql/0003_account_sync.sql`
- `backend/tests/backend/{contracts/test_account_connectors,integration/test_sync_conflicts,integration/test_sync_recovery,security/test_account_scope}.py`
- `backend/tests/backend/support/fake_account_sync.py`
- `docs/adr/ADR-0011-frontend-held-credentials-byok.md`
- `docs/runbooks/account-sync.md`、`docs/reports/Batch11-D.md`

修改：

- `backend/src/otakuneko_services/contracts.py`（sync scopes）
- `backend/src/otakuneko_infrastructure/provider_registry.py`（移除 OAuth client secret 配置）
- `backend/src/otakuneko_backend/composition.py`（AccountSync 注入，无 Authorizer/Vault）
- `backend/scripts/check_backend.py`（Batch11-D 门禁）
- `backend/tests/backend/conftest.py`（sync scopes）
- `docs/compatibility/provider-matrix.md`（D/BYOK 状态补录）
- `docs/superpowers/plans/2026-10-28-harness-rebuild-batch01-16.md`（D 状态）
