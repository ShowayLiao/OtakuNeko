# Structured Message Composer P0 — 现有测试基线记录

- 记录时间：2026-11-29 19:28–19:35（Asia/Shanghai，+08:00）
- 仓库根：`.`
- 关联计划：`docs/superpowers/plans/2026-11-29-structured-message-composer.md`（P0 基线）
- 执行约束：只读基线，不修改源码；本文是本次唯一新增/写入的文件。
- 指定测试文件存在性：7 个文件全部存在（`backend` 3 个、`frontend` 4 个），无“文件不存在”错误。

## 0. 环境说明

| 项 | 值 |
| --- | --- |
| 操作系统 | Windows（DSH workspace-write 受限沙盒） |
| uv | 0.10.10 |
| Python（`sys.executable`） | `backend/.venv/Scripts/python.exe`（已用 `uv run --locked` 实际打印确认） |
| Node / pnpm | Node v24.12.0 / pnpm 11.0.9 |
| 前端测试栈 | vitest 4.1.10、vite 8.1.5 |
| DLL 初始化错误（3221225794 / 0xC0000142） | 未出现 |
| 权限问题 | 有：uv 全局缓存目录写入被拒；`backend\.pytest_cache` 写入被拒；vitest 在沙盒内无法 spawn 子进程（详见下） |
| 非沙盒升级 | 本会话为 delegated subagent，审批/非沙盒升级被禁用（approval disabled），无法用 `sandbox_permissions` 重跑；改用仓库既有报告记录的环境级 workaround（不修改源码、配置或 venv） |

## 1. backend/：uv 锁定环境准备

实际工作目录：`backend`（每次命令前 `Set-Location -LiteralPath ... -ErrorAction Stop` + `Get-Location` 确认）。

| 步骤 | 精确命令 | 退出码 | 结果 |
| --- | --- | --- | --- |
| 1 | `Set-Location -LiteralPath 'backend' -ErrorAction Stop; Get-Location` | 0 | PASS，CWD 确认为 backend |
| 2 | `uv sync --locked`（沙盒默认命令） | 2 | **FAIL（环境）**：`error: Failed to initialize cache at <USER_HOME>/AppData/Local/uv/cache` / `Caused by: failed to open file ...\sdists-v9\.git: 拒绝访问。 (os error 5)`（沙盒禁止写 AppData 下 uv 缓存；同路径读取正常） |
| 3 | `$env:UV_NO_CACHE='1'; uv sync --locked`（同一命令，仅进程级环境变量绕过缓存写入） | 0 | **PASS**：`Resolved 55 packages in 0.96ms` / `Checked 52 packages in 3ms`，未重建 venv、未全局安装 |
| 4 | `$env:UV_NO_CACHE='1'; uv run --locked python -c "import sys; print(sys.executable)"` | 0 | **PASS**：输出 `backend/.venv/Scripts/python.exe` |

说明：步骤 2 是仓库要求的原始命令在沙盒下的真实结果（FAIL/exit 2）；步骤 3 是仅影响进程环境的绕过，语义仍是 `uv sync --locked` 锁定同步。

## 2. 后端定向 pytest

实际工作目录：`backend`；命令前缀均为 `$env:UV_NO_CACHE='1'; uv run --locked python -m pytest ...`。

| 运行 | 日期时间 | 精确命令 | 退出码 | 统计 | 结果 |
| --- | --- | --- | --- | --- | --- |
| A | 2026-11-29 19:29 左右 | `uv run --locked python -m pytest tests/backend/integration/test_http_agent_api.py tests/harness/integration/test_chat_retry_attempts.py tests/harness/contracts/test_context_structured_compaction.py -q` | 1 | 1 failed, 52 passed, 0 skipped（64.63s） | **FAIL（含 1 个偶发失败）** |
| B | 2026-11-29 19:33 左右 | 同 A（完整原命令重复一次） | 0 | 53 passed, 0 failed, 0 skipped（68.78s） | **PASS** |
| C | 2026-11-29 19:32 左右 | 仅失败用例：`uv run --locked python -m pytest "tests/backend/integration/test_http_agent_api.py::test_authenticated_agent_run_reads_personal_memory_from_another_session" -q` | 0 | 1 passed（7.93s） | **PASS** |

运行 A 失败摘要：

- nodeid：`tests/backend/integration/test_http_agent_api.py::test_authenticated_agent_run_reads_personal_memory_from_another_session`
- 首条错误：`E AssertionError: assert 2 == 3`（断言位于 `backend/tests/backend/integration/test_http_agent_api.py:1902`，即 forget 之后等待第 3 次 Fake Model 调用的 2 秒 deadline 超时；`len(model.requests)` 为 2）
- 结论：同一完整命令重跑（运行 B）与单用例重跑（运行 C）均通过，判定为**负载/时序敏感的偶发失败（flaky）**，不是稳定的既有失败。

环境插曲（不影响测试结论）：`backend\.pytest_cache\v\cache` 写入被拒（运行 A：`PytestCacheWarning: could not create cache path ... [WinError 5] 拒绝访问`；运行 B：`[Errno 13] Permission denied ... nodeids`），属沙盒权限，非测试失败。

## 3. 前端定向 vitest

实际工作目录：`.`。

### 3.1 原始命令（沙盒）

| 运行 | 精确命令 | 退出码 | 结果 |
| --- | --- | --- | --- |
| 1 | `pnpm --dir frontend exec vitest run src/components/chat/ChatInput.test.tsx src/components/chat/index.test.tsx src/components/chat/MessageList.test.tsx src/services/agent/client.test.ts` | 1 | **NOT RUN（沙盒环境）**：`failed to load config from frontend/vitest.config.ts` → `[plugin externalize-deps] Error: spawn EPERM`，栈在 vite `optimizeSafeRealPathSync`（`exec("net use")`，`node_modules/.pnpm/vite@8.1.5.../vite/dist/node/chunks/node.js:2483`）；0 个测试运行 |
| 2 | 同文件列表 + 仓库既有 realpath shim（`NODE_OPTIONS=--require`，令 `fs.realpathSync.native` 抛 EISDIR），默认 forks pool | 1 | **NOT RUN（沙盒环境）**：配置可加载，但 forks pool `spawn` 报 `EPERM`（`errno: -4048`），`Test Files no tests / Tests no tests / Errors 4 errors`，并出现 `Timeout terminating forks worker` |
| 3 | 同文件列表 + realpath shim + `--pool=threads` | 0 | **PASS**：`Test Files 4 passed (4)`，`Tests 94 passed (94)`，0 failed / 0 skipped（17.21s） |

运行 3 明细（真实结果）：

| 测试文件 | 用例数 | 结果 |
| --- | --- | --- |
| `src/services/agent/client.test.ts` | 11 | PASS |
| `src/components/chat/ChatInput.test.tsx` | 11 | PASS |
| `src/components/chat/MessageList.test.tsx` | 18 | PASS |
| `src/components/chat/index.test.tsx` | 54 | PASS |
| 合计 | 94 | PASS（exit 0） |

运行 3 使用的环境级 workaround（仅本地沙盒，非项目配置改动；验证后已删除 shim）：

```powershell
$shim = Join-Path $env:TEMP 'onr-vite-realpath-shim.cjs'
# fs.realpathSync.native = () => { throw new Error("EISDIR: illegal operation on a directory, realpath (sandbox)") }
$env:NODE_OPTIONS = "--require `"$shim`""
pnpm --dir frontend exec vitest run --pool=threads <同 4 个测试文件>
```

该做法与仓库既有记录一致：`docs/reports/context-compression-C2.md` §6.2、`docs/reports/data-source-p5-tool-ui-convergence.md` §7（`NODE_OPTIONS` shim + `--pool=threads` 用于受限沙盒取得真实单测结果）。

## 4. 汇总（PASS / FAIL / NOT RUN）

| 检查项 | 状态 | 说明 |
| --- | --- | --- |
| backend uv 锁定同步（原始命令） | FAIL（环境，exit 2） | uv 缓存目录写入被沙盒拒绝 |
| backend uv 锁定同步（`UV_NO_CACHE=1` 绕过） | PASS（exit 0） | 55 resolved / 52 checked，未重建 venv |
| `backend/.venv` 解释器确认 | PASS | `sys.executable` = `backend\.venv\Scripts\python.exe` |
| 后端 3 个测试文件（完整命令） | PASS（53/53，第二次运行） | 首次运行 1 failed（`test_authenticated_agent_run_reads_personal_memory_from_another_session`，时序 flaky，单跑通过） |
| 前端 4 个测试文件（原始命令） | NOT RUN（沙盒环境） | vite 配置加载期 `spawn EPERM`；本会话无法申请非沙盒重跑 |
| 前端 4 个测试文件（shim + threads 替代验证） | PASS（94/94） | 仅本地沙盒环境 workaround，未改源码/配置 |

## 5. 限制与建议

1. 前端原始命令、后端 uv 原始同步命令在本受限沙盒下无法按原样取得退出码；需在放宽沙盒的环境用原始命令复跑确认（本会话审批被禁用，无法自行升级）。
2. 后端完整命令存在一个负载敏感的 flaky 用例：`test_http_agent_api.py::test_authenticated_agent_run_reads_personal_memory_from_another_session`（2 秒 deadline 时序断言）；P0 后续基线建议重跑或单独跟踪，避免误判为确定性回归。
3. 本次未修改任何源码、测试、配置或 venv；`git status` 中既有的 Modified/Untracked 条目均为本会话开始前工作树已有内容。临时 shim 写入 `%TEMP%` 并已删除；未安装任何依赖。
