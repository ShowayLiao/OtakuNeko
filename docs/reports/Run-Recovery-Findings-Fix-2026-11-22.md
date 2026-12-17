# Run 恢复与租约问题修复报告（2026-11-22）

## 范围

针对 Run 执行所有权、恢复入口、监督预算与准入补偿的 6 项发现及 1 项验收测试失败进行修复。
未提交 Git commit，未修改旧 Worktree。

## 修复

| 编号 | 发现 | 修复 |
| --- | --- | --- |
| P1-1 | 未拿到 Journal 租约的 Host 仍可执行 Run；关闭顺序颠倒 | `RunSupervisor` 新增 `execution_right_held()` / `stop()`；`HostComposition.startup()` 获取租约失败即返回并绑定执行门禁；`SessionService` 在 `_run`/`resume_run`/`recover_run`/`recover_admission`/`reconcile_run`/`resume_agent_run` 检查门禁，失败抛 `ExecutionUnavailable`（HTTP 503）。`aclose()` 改为 stop → `sessions.aclose()` → 释放租约。 |
| P1-2 | 恢复时用默认 Profile 重建请求，丢失 `input_ref`/run options/指纹 | `run_admissions` 持久化原始 `RunRequest`（Schema V14 `request_json`）；新增 `request_for_run` Port/实现；`recover_run`/`recover_admission`/`resume_agent_run` 改用持久化请求并执行 `verify_request`；持久化缺失（旧行）时标记 `request_unavailable`。 |
| P1-3 | 恢复漏掉浏览器 Run 与 Task Run | 引擎新增 `suspend()`，浏览器启动把遗留 RUNNING/RECOVERING Run 置为可查询的 `interrupted`（`model_credential_unavailable`），等待认证 Resume；`SessionService.recover_run` 对 `run_kind=="task"` 走 `_recover_task_run`，从 RUN_BOUND 预约重建可信上下文后调用 `runtime.resume_task`；`build_host` 可选接收 `task_queries`/`task_context_factory`。 |
| P1-4 | 子 Run 正常等待耗尽父 Run 恢复预算 | 扫描时按未完成子 Run 构建 `pending_children`；父 Run 处于 WAITING_CHILD 且存在未完成子 Run 时只 WAIT（`child_run`），不再反复恢复；无子 Run 时才按 `child_recovery` 恢复并消费终态。 |
| P2-5 | abandon 派发后进程退出可永久卡住 | `_RETRY_ABANDON_CODES={"abandon_dispatched","recovery_attempts_exhausted"}`：已派发 abandon 但未提交终态时再次执行幂等 abandon，而不是停在 `recovery_limit`。 |
| P2-6 | 准入扫描固定前 32 条导致饥饿 | 新增 `_rotate_admissions` 游标轮转，`_settle_admissions` 与 `_advance_admissions` 共用同一批窗口。 |
| 测试 | `test_run_supervision.py:644` 在补偿前断言准入 | 新增 `_wait_for_admission` 轮询助手；两个 Host 恢复测试先等待 `run_created` 再断言准入与 Transcript。 |

## 修改文件

- `backend/src/harness_core/ports/admission.py`
- `backend/src/harness_core/runtime/admission.py`
- `backend/src/harness_core/runtime/supervision.py`
- `backend/src/harness_core/runtime/engine.py`
- `backend/src/harness_core/contracts/execution.py`
- `backend/src/harness_adapters/state/schema.py`
- `backend/src/harness_adapters/state/migrations.py`
- `backend/src/harness_adapters/state/sqlite.py`
- `backend/src/harness_application/sessions/service.py`
- `backend/src/harness_host/composition.py`
- `backend/src/harness_host/control_api.py`
- `backend/src/otakuneko_backend/browser_agent.py`
- `backend/tests/harness/integration/test_run_supervision.py`
- `backend/tests/harness/integration/test_recovery_entry_points.py`（新增）

## 验证（均在 `backend/` 下，`uv run --locked`，`UV_CACHE_DIR=.artifacts\uv-cache`）

| 命令 | 结果 |
| --- | --- |
| `python -m ruff check src tests` | PASS（`All checks passed!`，exit 0） |
| `python -m mypy --no-incremental src` | PASS（215 files，exit 0） |
| `pytest tests/harness/integration/test_run_supervision.py` | PASS 19 |
| `pytest tests/harness/integration/test_recovery_entry_points.py` | PASS 7 |
| 定向套件（准入、浏览器 BYOK、子 Run、Task Query、监督） | PASS 77 |
| `pytest tests`（清理 NO_PROXY 后） | 1475 passed / 24 skipped / 3 failed |

3 项失败均为 `tests/harness/acceptance/test_model_host_p1.py` 的 teardown：
`asyncio.run(client.aclose())` 在已关闭的 Proactor 事件循环上报
`RuntimeError: Event loop is closed`（httpx 0.28.1）。断言部分均通过，属环境问题，非本次改动回归。
未清理 `NO_PROXY` 时另有 `test_model_faults_p1` 8 项因 `[::1]` 被 httpx 解析为非法端口而失败，同样为环境问题。

## 已知风险与限制

- 浏览器只在启动时挂起遗留 Run；运行中丢失租约不会取消正在执行的 Run 任务（门禁只阻止新入口）。
- 仍无常驻 TaskQueryDispatcher，`QUEUED` Task Run 仍等待 `task_dispatch`。
- 旧数据库行没有 `request_json`，恢复会以 `request_unavailable` 失败，需要人工处理。
