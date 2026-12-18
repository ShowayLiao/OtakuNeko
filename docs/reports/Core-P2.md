# Core-P2：持久队列、唯一 Run 绑定和调度

**状态：Core-P2 实现及范围内验收通过。仓库统一门禁 exit 1，仅因两份非 Core-P2 文件未通过 Ruff format；详见验证结果。**

## 范围与架构基线

本轮执行 [Core-P2 计划](../superpowers/plans/2026-11-16-unified-runtime-core.md) 中的持久队列、Root Run reservation 与恢复存储。遵循 [ARCHITECTURE.md](../../ARCHITECTURE.md) 的 Runtime 状态所有权、Core 单向依赖和可信执行上下文边界；遵循 [CONTRACTS.md §8.1/§8.2/§8.5](../../CONTRACTS.md) 的 Task Query、sessionless Task 绑定和审批合同；遵循 [ADR-0001](../adr/ADR-0001.md) 的 Journal 事务和不承诺跨进程接管限制，以及已接受的 [ADR-0019](../adr/ADR-0019-unified-runtime-task-query-and-context.md)。迁移入口为 [MIGRATION.md](../migration/MIGRATION.md)。

用户批准的 [Core-P2 Run Reservation 设计](../superpowers/specs/2026-11-16-core-p2-run-reservation-design.md) 将持久接纳与 Run reservation 留在 P2，把可信 Profile 装配和实际 Model/Tool 执行留给 P3。本轮没有执行真实模型或外部工具，也没有声称 exactly-once 或跨进程接管。

## 已交付

- `TaskRunStart` 成为不含身份/权限字段的版本化合同。`ExecutionContext`、`CommandActor` 和 `ApprovalRequest` 显式绑定 `run_kind` 与 `task_query_id`；Conversation 仍必须绑定 Session，`RunRequest` 未改为 sessionless。
- SQLite Harness Journal 升至 Schema v8，增加 Query 状态版本、失败码和持久化 `TaskRunStart`；v6/v7 升级会保留旧 Run 和既有 Query。
- `TaskQueryDispatcher` 按 priority 降序与接受顺序 FIFO 调度，扫描全部依赖后优先判定失败；并发槽已满时继续检查后续候选的 deadline、依赖和可信授权，只跳过 Run reservation。审批/核对等待中的 Run 保留 Query 绑定并释放活动槽位。
- 统一 Review 修复了两项调度问题：未关闭依赖不再遮住后续失败依赖；达到活动上限后仍复核后续 Query 的授权，撤销的 Query 会被拒绝并释放队列容量。
- Query→Run、初始 QUEUED RunState、Checkpoint、durable event 在同一 SQLite 事务提交；终态 RunState/event/RunResult 与 Query CLOSED/result reference 也在同一事务提交。回执丢失后可重启读取原 Run 或终态结果。
- Task 审批验证绑定 Query、Run、principal ID/kind、租户、授权主体和 delegation；Session 专属 API 继续显式拒绝 sessionless Task。
- Core-P2 门禁纳入合同、Session-bound 安全、派发、迁移与恢复测试。

## 验证

Python 命令均在 `backend/` 使用 locked uv 项目环境执行；确认解释器为 `backend/.venv/Scripts/python.exe`。

| 命令 | 结果 |
|---|---|
| `uv sync --locked` | PASS，exit 0。 |
| `uv sync --locked --extra business-mcp` | PASS，exit 0；保留同一工作区 Batch12 验证所需的可选依赖。 |
| `uv run --locked python -c "import os,sys; print(os.getcwd()); print(sys.executable)"` | PASS，exit 0；cwd 为 `backend/`，解释器为 `backend/.venv/Scripts/python.exe`。 |
| Core-P2 合同/安全/派发/恢复定向 pytest（5 个测试文件） | PASS，40 passed。覆盖 deadline、撤销授权、依赖成功/失败/取消、并发/mutex、等待态槽位释放、reservation 各写入点回滚、终态回滚与两类回执丢失恢复。 |
| `uv run --directory backend --locked python -m pytest tests/harness/integration/test_task_query_dispatch.py -q -k "failed_dependency_is_seen_after_an_unresolved_dependency or revoked_candidate_is_rejected_when_active_run_limit_is_full" -p no:cacheprovider --basetemp .artifacts/pytest-core-p2-fix-green-20261116a` | 修复前 exit 1（预期，2 failed）；修复后 exit 0（2 passed）。 |
| `uv run --directory backend --locked python -m pytest tests/harness/integration/test_task_query_dispatch.py -q -p no:cacheprovider --basetemp .artifacts/pytest-core-p2-dispatch-20261116a` | PASS，exit 0，19 passed。 |
| 合同夹具及 v5/v6/v7 迁移兼容 pytest（4 个测试文件） | PASS，140 passed，2 skipped（合同没有 `schema_version`）。 |
| `tests/harness/architecture/test_core_dependencies.py` | PASS，3 passed。 |
| `uv run --locked --extra business-mcp python -m mypy src` | PASS，173 source files，无类型错误。 |
| 全仓 `ruff check src/harness_core src/harness_adapters src/harness_application src/harness_host tests/harness scripts` | PASS，exit 0。 |
| P2 调度器与集成测试文件 `ruff format --check` | PASS，exit 0，2 files already formatted。 |
| Core-P2 修改的 29 个 Python 文件 `ruff format --check` | PASS，29 files already formatted。 |
| `uv run --locked --extra business-mcp python scripts/check.py --batch Core-P2` | FAIL，exit 1。required files、Ruff lint、mypy 和 pytest 均 PASS；全量 Harness pytest 为 708 passed、2 skipped。全仓 Ruff format 只报告 `tests/harness/contracts/test_frontend_protocol_v1_fixtures.py` 和 `tests/harness/security/test_frontend_protocol_v1_security_vectors.py` 两份非 Core-P2 文件。未修改这两份工作区文件。 |
| `git diff --check` | PASS，exit 0。 |

全量脚本的 pytest、合同、安全和架构检查均通过；统一门禁的非零结果仅来自上述两份非 P2 文件的格式检查。真实 Model/Tool 执行按批准的 P2/P3 边界为 NOT RUN。

## 后续

Core-P2 的持久 reservation 与终态绑定已完成。下一步按计划进入 Core-P3：可信 Profile 装配、sessionless Root Run 的实际 Runtime 执行与恢复。P3 开始前需处理或接受当前工作区两份非 P2 Ruff format 问题；本轮未修改它们。
