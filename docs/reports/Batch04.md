# Batch04 报告：事务 Journal 与持久化 Session

- 日期：2026-10-29
- 批次：Batch04（第一阶段：独立 Harness）
- 实现状态：完成
- 验收状态：PASS（本地统一离线门禁）；远端 GitHub Actions 未执行。
- 计划：[Batch01–Batch16 实施计划](../superpowers/plans/2026-10-28-harness-rebuild-batch01-16.md)

## 适用基线

开始 Batch04 前实际读取并核对以下文件存在且可读：

- [`ARCHITECTURE.md`](../../ARCHITECTURE.md)：依赖向内、Runtime 独占 Run 状态转换、Core/Adapter 所有权及信任边界。
- [`CONTRACTS.md`](../../CONTRACTS.md)：Session/Run/Step/Event 区分、CAS 与 durable sequence、ToolInvocation/ToolResult 和安全输出约束。
- [`ADR-0001.md`](../adr/ADR-0001.md)：纯 Core、单一状态权威、外部副作用及恢复语义限制。
- [`MIGRATION.md`](../migration/MIGRATION.md) 和本批次 [Batch01–Batch16 计划](../superpowers/plans/2026-10-28-harness-rebuild-batch01-16.md)：第一阶段以 Batch01–Batch10 为准，Batch04 引入事务 SQLite Journal，Checkpoint/恢复仍归 Batch05。

本批按上述基线实现单 Worker 本地 SQLite；不把 Journal 与应用 Transcript 混成跨库事务，不宣称 exactly-once，也不自动恢复非终态 Run。

## Legacy reference

`git worktree list --porcelain` 确认旧工作区 `<LEGACY_WORKSPACE>` 位于 `feature-harness`。通过只读 `git show` 检查旧 `run_store.py`、`event_store.py`、`idempotency.py`、`checkpoint.py` 及对应 RunStore/EventStore/Checkpoint 测试：旧实现验证了状态转移、事件幂等追加、owner scope、键名级事件敏感字段过滤和 SQLite 重开测试。本批只参考这些行为与风险；旧实现依赖应用 SQLModel/Alembic 与业务模型，未复制其目录或依赖，新实现遵循独立 Harness Core/Adapter 边界和 ADR-0002 的单事务 Journal。

## 交付

- `SQLiteRunJournal` 和版本化迁移将 RunState CAS、durable events、Step、Invocation、预算、终态 RunResult/FinalAnswer、取消回执、请求去重、owner 与 Session 活动槽位放入 SQLite；写入冲突整体回滚。
- 应用层 `SQLiteTranscript` 单独持有 Session owner 与 user/assistant 文本；稳定 entry ID 支持幂等追加和终态回答修复。
- InMemory 与 SQLite Journal 使用共享提交校验。终态提交必须含匹配 RunResult；工具结果先在当前 Run 中作为原始 observation 使用，Journal 保存时递归移除命中保留敏感键名的输出字段。
- 启动校验要求 `foreign_keys=ON`、WAL、`synchronous=FULL` 并拒绝未知 schema。SQLite 仍只支持本机单 Worker。
- 创建失败且尚无 RunState 时释放活动槽位并保留去重记录；原 key 重试会原子重占槽位，若已有其他活动 Run 则返回 busy。
- SessionService 只 join 尚在运行的同 key Task；完成后清理内存引用，再以 Journal 判定终态恢复、缺少 RunState 重试或非终态 busy，避免缓存失败 Task 阻断重试或 Transcript 修复。
- 独立审查后的回归修复：模型 `finish_reason=error` 终结为失败；取消回执先持久化、重放时重发幂等取消信号；Session 准备阶段异常释放活动槽位；Tool schema enum 比较按 JSON 类型语义处理；Runtime 终态后释放取消令牌且不缓存完整 RunOutcome。清理了 3 处未使用导入。
- 新增 ADR-0002，并将离线 GitHub Actions 必需目标和 JUnit artifact 推进到 Batch04。PR Fake/合成 Eval baseline gate 仍留到 Batch10 的稳定离线 Eval 后。

主要实现位于 `backend/src/harness_adapters/state/`、`backend/src/harness_core/state/commit.py`、`backend/src/harness_core/runtime/` 和 `backend/src/harness_application/sessions/`。新增合同、原子性、跨进程重开、owner/privacy 和 review 回归测试位于 `backend/tests/harness/{contracts,integration,security}/`。

## 验收记录

| 命令 / 检查 | 退出码 | 结果 |
|---|---:|---|
| `uv run --locked python scripts/check.py --batch Batch04` | 0 | **PASS**：必需文件、Ruff lint/format、mypy、pytest、必需测试执行校验、构建、隔离安装及仓库外导入全部通过。 |
| `python -m ruff check src tests/harness scripts`（统一门禁内） | 0 | PASS：无 lint 错误。 |
| `python -m ruff format --check src tests/harness scripts`（统一门禁内） | 0 | PASS：92 个文件符合格式。 |
| `python -m mypy src`（统一门禁内） | 0 | PASS：62 个 source files 无问题。 |
| `python -m pytest tests/harness -q -p no:cacheprovider --basetemp=<本轮临时目录> --junitxml=.artifacts/junit/Batch04.xml`（统一门禁内） | 0 | PASS：259 passed，2 个既有 allowlist skip；本次工作区含 Batch05，门禁执行全部 Harness 测试。 |
| `python -m build --no-isolation --outdir .artifacts/dist`（统一门禁内） | 0 | PASS：构建 `harness_core-0.1.0.tar.gz` 和 wheel。 |
| 隔离 venv 中 `pip install --no-index --no-deps`，随后 `python -I` 在仓库父目录导入 | 0 | PASS：三个发行包导入成功，版本为 `0.1.0`。 |
| `git diff --check` | 0 | PASS。 |
| GitHub Actions `harness-offline` | — | NOT RUN：未触发远端 CI。 |

本次修复了 Ruff 导入/格式、长 SQL 字符串、测试辅助函数 lint 及新版 mypy 的冗余 cast 问题。门禁为 pytest 在 `.artifacts` 下逐次创建并清理临时目录，避免 Windows TEMP 不可写后退回旧沙盒私有目录；仓库外导入检查直接使用仓库父目录，保留 `-I` 和无 `PYTHONPATH` 的隔离约束。

以上本地门禁在授权的非沙盒进程中运行。同一个项目 venv 在 Codex 受限沙盒中导入 `_ctypes` 失败，在非沙盒进程中成功，确认此前 DLL 初始化错误与执行沙盒有关，不能据此归因于 Conda PATH。Ruff 已安装。门禁中的测试禁止网络，未调用收费模型、生产数据库或真实用户数据。

## 限制

- 敏感字段投影按保留键名递归匹配，不能识别任意普通字段中的自然语言秘密值；本次测试验证的是 reasoning、credential 和 provider payload 等保留键名不会进入 Journal。当前 Run 的 observation 仍使用原始结果，进程重开后读取的是投影结果。
- 非终态 Run 重启后保持 busy，恢复与 reconciliation 留给 Batch05。部署仍限定单 Worker/本机文件，不支持多主机或 exactly-once。
- 本地门禁已通过；远端 Actions 仍未运行。Codex 执行原生工具时需使用本次已验证的授权非沙盒进程。
