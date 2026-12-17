# Core v2 W6 / Batch208 执行报告

## 范围与依据

本批次实现 W6「单 Worker 有界工具调度」，不覆盖 W7。执行前已读取并核对：

- `ARCHITECTURE.md`：Runtime 独占 Run 状态提交；依赖由外向内；Core 不导入应用、Web、ORM 或厂商 SDK。
- `CONTRACTS.md`：§7.8 的稳定 Invocation、恢复和未知写结果规则；§7.9 的可信作用域、FIFO 读写屏障、并发上限 4、排队取消及单 Worker 限制。
- `docs/adr/ADR-0001.md`：核心所有权与安全不变量。
- `docs/migration/MIGRATION.md`：按当前阶段入口执行，旧 B00–B18 不作为本批依据。
- 增量依据：`docs/adr/ADR-0014-runtime-loop-streaming-control.md`、`docs/contracts/runtime-loop-streaming-v2-proposal.md`、W6 计划条款。

本批使用已确认的选项 A：受信、可选的 `ExecutionContext.scheduler_scope_key`；调度键同时包含 `tenant_id`；缺失作用域时走全局独占屏障。仅可信 `READ + PARALLEL_SAFE` 定义可共享，其余调用独占。W6 不增加输入相关并发分类器。

本批未读取旧 OtakuNeko worktree 源码；实现依据为当前 Harness 架构、Contract 与已接受的 W6 决策。

## 变更

- 为 `ExecutionContext` 增加可选作用域键，拒绝由 `RunRequest.run_options` 提供，并支持安全序列化/恢复。
- 新增 Runtime 实例共享的进程内 FIFO `ToolScheduler`：每作用域读写屏障、跨作用域最多 4 个活动工具、无作用域的全局独占请求，以及等待取消清理。
- 所有实际 ToolExecutor 调用由 Runtime 在获取租约后统一执行；审批等待不持锁。Runtime 仍串行提交事实，并按提案顺序形成 Observation 与下一轮上下文。
- 支持多个流式工具 Intent 同时在途；恢复时逐个处理已提交 Intent，并在重试提交后继续保存下一个在途步骤指针。
- Runtime 发起的 reconciliation query 也通过同一 ToolScheduler 和原 Capability/Context 的独占租约执行；排队取消可退出且不会派发。
- 同一 Run 的多个未知结果均持久化，唯一待核对指针按提案顺序推进；保持现有 `UNKNOWN_OUTCOME` 语义并逐项核对。
- 审查修复：排队 waiter 使用对象身份移除，避免取消重复 waiter 时误删等值项；恢复核对查询纳入调度队列。
- 更新 W6 Contract、ADR、计划、fixture 和 Batch208 必需文件/测试清单。

## 验证

| 检查 | 命令 | 结果 |
|---|---|---|
| 锁定依赖同步 | `uv sync --locked`（在 `backend/`） | PASS，exit 0 |
| Python 环境 | `uv run --locked python -c "import sys; print(sys.executable)"`（在 `backend/`） | PASS，指向 `backend/.venv/Scripts/python.exe` |
| 差异空白检查 | `git diff --check` | PASS，exit 0；仅有既存 CRLF 转换提示 |
| Batch208 完整功能、合同、安全、架构与构建门禁 | `uv run --locked python scripts/check.py --batch Batch208`（在 `backend/`） | PASS (initial gate before post-review fixes)，exit 0；Ruff check、Ruff format（197 files）、mypy（101 source files）、584 passed / 2 skipped、wheel build、离线安装及仓库外导入均通过 |

一次单独的定向 pytest 命令未指定门禁管理的 `.artifacts` 临时目录，setup 在默认 `backend/pytest-of-<USER>` 路径遇到 PermissionError；该命令不计验收。完整门禁改用 `.artifacts` 临时目录并通过。

## 审查后修复与复验（2026-11-09）

- 并行调用出现未知结果时，后续成功结果保留最早未决 Invocation 指针；多个未知结果按提案顺序提交，崩溃恢复仍从最早待核对项继续。
- Checkpoint 升级到 2.2 并绑定可选 `scheduler_scope_key`。恢复时新旧可信 key 不匹配、缺失或来自旧 Checkpoint 时使用全局独占调度；Executor/Adapter 收到的 Context 保持原值。
- 等待调度租约期间取消的调用释放工具调用预留，不计入 `used_tool_calls`；已接受的 Step 仍计入 Step 预算。
- 重跑完整门禁发现预算恢复集成测试仍断言 Checkpoint `2.1`；更新三处断言至 `2.2`，定向测试 `2 passed`。

| 复验 | 命令 | 结果 |
|---|---|---|
| Batch208 必需测试、W6 Checkpoint 回归、架构与安全测试 | `uv run --locked python -m pytest -p no:cacheprovider --basetemp=.artifacts/w6-final-targeted tests/harness/architecture/test_core_dependencies.py tests/harness/architecture/test_core_v2_loop_dependencies.py tests/harness/contracts/test_batch05_checkpoint.py tests/harness/contracts/test_core_v2_contract_fixtures.py tests/harness/contracts/test_core_v2_scheduler_scope.py tests/harness/integration/test_core_v2_early_dispatch.py tests/harness/integration/test_core_v2_inflight_restart.py tests/harness/integration/test_core_v2_tool_scheduler.py tests/harness/integration/test_core_v2_tool_scheduler_runtime.py tests/harness/security/test_core_v2_scheduler_scope.py`（在 `backend/`） | PASS，55 passed，exit 0 |
| Core 类型检查 | `uv run --locked python -m mypy src/harness_core` | PASS，65 source files |
| 构建与离线安装阶段 | `uv run --locked python -c "from scripts.check import _check_clean_install; results = _check_clean_install(); [print(item.name, item.passed, item.detail) for item in results]; raise SystemExit(0 if all(item.passed for item in results) else 1)"` | PASS；wheel build、无索引安装与仓库外导入均 exit 0 |
| 完整 Batch208 门禁（首次未启用 extra） | `uv run --locked python scripts/check.py --batch Batch208`（在 `backend/`；分别执行 `uv sync --locked` 与 `uv sync --locked --all-packages` 后复跑） | 首次与第二次均 FAIL，exit 1；原因是 `business-mcp` optional extra 未启用，`mcp` / `httpx2` 未安装，pytest 收集和 mypy 导入失败。 |
| 完整 Batch208 门禁（启用业务 MCP extra） | `uv sync --locked --extra business-mcp`；`uv run --locked --extra business-mcp python scripts/check.py --batch Batch208`（在 `backend/`） | PASS，exit 0；Ruff 与格式检查通过，mypy 106 个源码文件通过，592 passed / 2 skipped，wheel 构建、隔离环境离线安装与仓库外导入均通过。 |

## 风险与限制

- 调度队列只在单进程 Runtime 实例内有效，重启后不恢复；不承诺跨进程互斥或 exactly-once。
- 真实 Provider、生产数据库和网络写接口未参与验证；并发类别仅依可信 CapabilityDefinition，不由模型输入决定。

启用 `business-mcp` extra 后，W6 定向验证与 Batch208 完整门禁均通过。本报告不改写 W5 / Batch207 历史结果。
