# Batch03 报告 — 补齐 Session、历史和命令语义

- 日期：2026-10-29
- 批次：Batch03（第一阶段：独立 Harness）
- 状态：实现完成。功能、合同、安全和架构依赖测试通过；统一门禁 FAIL，因为当前 Python 环境没有 Ruff。门禁未进入 wheel 构建与隔离安装；锁定依赖安装和远端 CI 未运行。
- 计划：[`docs/superpowers/plans/2026-10-28-harness-rebuild-batch01-16.md`](../superpowers/plans/2026-10-28-harness-rebuild-batch01-16.md)
- 规范依据：[`ARCHITECTURE.md`](../../ARCHITECTURE.md) 第三至七节（所有权、可信身份、Run 状态、Context、Transcript/Event 边界）；[`CONTRACTS.md`](../../CONTRACTS.md) 1.1、2.1、5（Session/Run、RuntimeCommand、历史信任和 Snapshot）；[`docs/adr/ADR-0001.md`](../adr/ADR-0001.md) D04–D06、D09、D12、D14；[`docs/migration/MIGRATION.md`](../migration/MIGRATION.md) 第一阶段入口。

## 1. 范围与交付

- 新增应用层 `SessionService`，由认证边界提供的不可变 `AuthenticatedIdentity` 构造每个 Run 的 `ExecutionContext`。用户请求不能提供 principal、tenant、权限或可信 owner。
- 新增 InMemory Session Transcript，只保存 user/assistant 消息；它与 Run Journal 的状态、步骤和公开事件分开。Session、Run、Step 和事件可经应用服务按 owner 查询。
- 新增 InMemory Run admission，去重范围为 `(tenant_id, principal_id, session_id, client_request_id)`。同 key、同规范请求复用已有 Run；同 key、不同请求冲突；同 Session 的其他活动 Run 返回 busy。不同 Session 可并发执行。
- 新增版本化 `CreateRunCommand` / `CancelRunCommand`。创建命令以 `client_request_id` 作 command ID，初始期望版本为 0；取消命令校验 actor 和当前 `state_version`，同命令 ID 重放返回原回执，过期版本拒绝。状态转换仍只由 Runtime 执行。
- 每个 Run 在准入时读取一次既有 Transcript 前缀。历史只包含 `session_history` 来源的 user/assistant 消息，并标为 `untrusted_data`；Context Builder 把固定历史、当前输入和工具 Observation 纳入 Snapshot hash。后续 Transcript 写入不会修改既有 Snapshot。
- 对运行任务使用 `asyncio.shield`，调用方断开或取消等待不会隐式取消 Run。
- 以上 Transcript、去重、命令回执、Session owner 和运行结果均为单进程 InMemory 数据；不提供进程重启恢复或多 Worker 协调。

## 2. 修改文件

- Core：`backend/src/harness_core/contracts/session.py`、`backend/src/harness_core/runtime/{admission,commands}.py`、`backend/src/harness_core/context/builder.py`、`backend/src/harness_core/runtime/engine.py`、`backend/src/harness_core/contracts/__init__.py`。
- 应用层：`backend/src/harness_application/identity.py`、`backend/src/harness_application/sessions/{service,transcript}.py` 及包入口。
- 验收：三份 `test_batch03_*` 测试、`tests/harness/fixtures/contracts/vertical_slice.json`、`backend/scripts/batches.json`。
- 安装门禁：`backend/pyproject.toml` 纳入 `harness_application`；`backend/scripts/check.py` 的隔离导入检查覆盖该包。
- CI：`.github/workflows/harness-offline.yml` 现以 `--batch Batch03` 运行统一门禁，并上传 Batch03 JUnit 报告；本次未触发远端 Actions。
- 规范与账本：`CONTRACTS.md`、本计划的 Batch03 检查项/状态表、`docs/migration/MIGRATION.md`。

## 3. 验收结果

环境：Windows，当前解释器为 Python 3.13.5。

| 命令/步骤 | 退出码 | 结果 |
|---|---:|---|
| `python -m pytest tests/harness -q -p no:cacheprovider --junitxml=.artifacts/junit/Batch03.xml`（由统一门禁在 `backend/` 执行） | 0 | PASS（176 passed，2 个 Batch01 显式 allowlist skip） |
| `python -m mypy src`（由统一门禁在 `backend/` 执行） | 0 | PASS（50 个 source files） |
| `required tests executed`（统一门禁的 JUnit 检查） | 0 | PASS；Batch01–Batch03 必需测试均执行，只有既有 allowlist skip |
| `test_core_dependencies.py`（包含在上述 pytest 中） | 0 | PASS；Core 未引入应用层或禁止依赖 |
| `python scripts/check.py --batch Batch03` | 1 | FAIL：`python -m ruff check` 与 `ruff format --check` 因当前解释器无 `ruff` 模块失败；其余 mypy、pytest 和必需测试检查通过 |
| PyYAML workflow 解析及 Batch03 target/artifact 断言 | 0 | PASS；工作流解析成功，门禁目标为 Batch03，JUnit artifact 指向 `Batch03.xml` |
| wheel 构建、隔离安装 | — | NOT RUN：统一门禁在 Ruff 失败后不会进入 clean-install 步骤 |
| 锁定工具链安装 | — | NOT RUN；本轮未安装锁定依赖 |
| GitHub Actions `harness-offline` | — | NOT RUN；工作流已更新为 `--batch Batch03`，本轮未触发远端 CI |
| `git diff --check` | 0 | PASS |

没有调用真实模型、生产数据库或网络写接口。旧 OtakuNeko 源码未用于本批实现，行为以新架构基线和 Batch03 契约为准。

## 4. 已知限制与下一批

Run Journal、Session Transcript、owner 索引、活动 Run 准入和 command receipt 都只存在于当前进程。它们不能支持崩溃恢复、跨进程去重或多 Worker 并发。Batch04 应通过同一 Journal conformance suite 引入事务 SQLite，并持久化 Session Transcript/owner 引用和请求去重，再验证重启与原子提交。

统一门禁仍需在含锁定 Ruff 的环境重跑；在 Ruff、wheel 构建和隔离安装实际通过前，Batch03 的统一验收状态保持 FAIL。

## 2026-11-03 统一门禁复跑（后续证据）

- 状态：**PASS（2026-11-03 复跑）**。此前记录的“统一门禁失败”是 2026-10-29 缺少 Ruff 的历史结果；本节追加后续实际执行证据，不删除或改写历史记录，二者按时间顺序以后者为准。
- 环境：`backend/` 下的 uv 锁定项目环境（`uv.lock`），执行解释器为 `backend/.venv/Scripts/python.exe`。
- 命令：`uv run --locked python scripts/check.py --batch Batch03`
- 结果：PASS，exit 0；Ruff、格式、mypy 111 个源文件、pytest 394 passed / 2 个既定 skip、必需测试执行、wheel 构建、隔离安装与仓库外导入均通过。
- 未运行：GitHub Actions 远端 CI 仍为 NOT RUN；本次复跑不改变该事实。
