# Structured Message Composer P1 — 定向验证记录

- 记录时间：2026-11-29 19:45–19:48（Asia/Shanghai，+08:00）
- 仓库根：`.`
- 关联计划：`docs/superpowers/plans/2026-11-29-structured-message-composer.md`
- P1 变更范围（本次验证对象）：`backend/src/harness_core/contracts/message_input.py`（新增）、`contracts/execution.py`、`contracts/__init__.py`、`otakuneko_backend/agent_http_api.py`、`backend/tests/backend/integration/test_http_agent_api.py`、`frontend/src/services/agent/client.ts` / `client.test.ts`
- 执行约束：只读运行测试；本文是本次唯一新增文件，未修改任何源码、测试、配置或 venv。

## 0. 环境说明

| 项 | 值 |
| --- | --- |
| 操作系统 / 沙盒 | Windows，DSH workspace-write 受限沙盒 |
| uv / Python | uv 0.10.10；解释器 `backend/.venv/Scripts/python.exe`（复用 P0 已确认的 `uv run --locked` 解释器） |
| Node / pnpm / vitest / vite | Node v24.12.0 / pnpm 11.0.9 / vitest 4.1.10 / vite 8.1.5 |
| uv 缓存权限 | 已知沙盒禁止写 `<USER_HOME>/AppData/Local/uv/cache`；本次沿用 P0 记录的进程级 `$env:UV_NO_CACHE='1'`，未重建 venv、未全局安装 |
| DLL 初始化错误（3221225794 / 0xC0000142） | 未出现 |
| 其他沙盒告警 | `backend\.pytest_cache\v\cache` 写入被拒（`[WinError 5] 拒绝访问` / `[Errno 13] Permission denied`），仅 pytest 缓存告警，不影响用例结果 |
| 非沙盒升级 | 本会话为 delegated subagent，审批/非沙盒升级被禁用，无法用 `sandbox_permissions` 重跑 |

P1 指定文件存在性（执行前确认）：7 个文件全部存在。

## 1. backend：测试

实际工作目录：`backend`（每次先 `Set-Location -LiteralPath ... -ErrorAction Stop`，并 `Get-Location` 确认）。

命令前缀：`$env:UV_NO_CACHE='1'; uv run --locked python -m pytest ...`。

| # | 日期时间 | 命令 | 退出码 | 统计 | 结果 |
| --- | --- | --- | --- | --- | --- |
| 1 | 2026-11-29 19:45 左右 | `uv run --locked python -m pytest tests/harness/contracts -q` | 0 | 600 passed, 2 skipped, 0 failed（4.87s） | **PASS** |
| 2 | 2026-11-29 19:46 左右 | `uv run --locked python -m pytest tests/backend/integration/test_http_agent_api.py -q` | 1 | 1 failed, 40 passed, 0 skipped（61.29s） | **FAIL**：唯一失败为已知 flaky（见下） |
| 3 | 2026-11-29 19:46 左右 | 仅 flaky nodeid 单独重跑（同一 pytest 环境） | 0 | 1 passed（6.21s） | **PASS** |
| 4 | 2026-11-29 19:47 左右 | 仅 5 个新增 structured 用例：`uv run --locked python -m pytest tests/backend/integration/test_http_agent_api.py -q -k "<5 个 nodeid 名>"` | 0 | 5 passed, 36 deselected（1.87s） | **PASS** |

运行 1 跳过项（均为既有 batch01 合同用例条件跳过，非 P1 相关）：

- `tests\harness\contracts\test_batch01_contracts.py:148: contract has no schema_version`
- `tests\harness\contracts\test_batch01_contracts.py:158: contract has no schema_version`

运行 2 失败摘要（已知 flaky，非 P1 代码回归）：

- nodeid：`tests/backend/integration/test_http_agent_api.py::test_authenticated_agent_run_reads_personal_memory_from_another_session`
- 首条错误：`E AssertionError: assert 2 == 3`，断言位于 `backend/tests/backend/integration/test_http_agent_api.py:2149`（forget 之后等待第 3 次 Fake Model 调用的 2 秒 deadline 超时；`len(model.requests)` 为 2）
- 该用例在 P0 基线中已判定为负载/时序敏感 flaky（P0 记录：完整命令首跑失败、重跑与单跑通过）；本次复跑结论一致：运行 3 单跑通过。**不属于本次 P1 结构化消息改动的代码 bug。**

运行 4 的 5 个 P1 新增用例（全部 PASS，exit 0）：

- `test_accept_run_accepts_ordered_structured_references`
- `test_accept_run_empty_reference_array_matches_legacy_plain_text`
- `test_accept_run_rejects_changed_structured_reference_for_same_key`
- `test_accept_run_rejects_invalid_structured_input`
- `test_accept_run_marks_unmanaged_attachment_references_unavailable`

## 2. backend：Ruff

实际工作目录：`backend`；命令：

```powershell
$env:UV_NO_CACHE='1'
uv run --locked python -m ruff check src/harness_core/contracts/message_input.py src/harness_core/contracts/execution.py src/harness_core/contracts/__init__.py src/otakuneko_backend/agent_http_api.py
```

- 退出码：**1**
- 汇总：`Found 3 errors.`（`[*] 1 fixable with --fix (1 unsafe fix available with --fix --unsafe-fixes).`）
- `execution.py`、`agent_http_api.py`：无问题。

3 条错误（均在 P1 改动文件内，按要求**未修复**）：

| 规则 | 文件:行 | 摘要 |
| --- | --- | --- |
| I001 | `backend/src/harness_core/contracts/__init__.py:6:1` | Import block is un-sorted or un-formatted（`.memory` 与 `.message_input` 顺序、`MAX_REFERENCE_PAYLOAD_BYTES`/`MAX_REFERENCES` 顺序） |
| E501 | `backend/src/harness_core/contracts/message_input.py:186:101` | Line too long (103 > 100)，行为 `raise ContractValidationError(f"{self.type.value} reference requires an attachment target")` |
| SIM108 | `backend/src/harness_core/contracts/message_input.py:258:5` | Use ternary operator 替代 `if isinstance(value, tuple): items = value else: items = require_sequence(...)` |

## 3. frontend：定向 vitest

实际工作目录：`.`。

原始命令（不带 workaround）在本沙盒下仍会在 vite 配置加载期 `spawn EPERM` 而 NOT RUN（P0 已记录，本次不重复消耗时间）；按 Lead 要求复用 P0 笔记中的环境级 workaround：

```powershell
$shim = Join-Path $env:TEMP 'onr-vite-realpath-shim.cjs'
# fs.realpathSync.native = () => { throw new Error("EISDIR: illegal operation on a directory, realpath (sandbox)") }
$env:NODE_OPTIONS = "--require `"$shim`""
pnpm --dir frontend exec vitest run --pool=threads `
  src/services/agent/client.test.ts src/components/chat/ChatInput.test.tsx `
  src/components/chat/index.test.tsx src/components/chat/MessageList.test.tsx
```

| 日期时间 | 退出码 | 统计 | 结果 |
| --- | --- | --- | --- |
| 2026-11-29 19:47 左右 | 0 | Test Files 4 passed (4)；**95 tests passed**，0 failed，0 skipped（15.56s） | **PASS** |

明细：

| 测试文件 | 用例数 | 结果 |
| --- | --- | --- |
| `src/services/agent/client.test.ts` | 12 | PASS（P0 为 11，本次 +1，对应 P1 references 新用例） |
| `src/components/chat/ChatInput.test.tsx` | 11 | PASS |
| `src/components/chat/index.test.tsx` | 54 | PASS |
| `src/components/chat/MessageList.test.tsx` | 18 | PASS |
| 合计 | 95 | PASS（exit 0） |

workaround 说明：`NODE_OPTIONS` realpath shim + `--pool=threads` 均为仅影响本地受限沙盒的环境手段（与仓库既有记录 `docs/reports/context-compression-C2.md` §6.2、`docs/reports/data-source-p5-tool-ui-convergence.md` §7 一致），不是项目配置改动；shim 写入 `%TEMP%` 并已在验证后删除。原始 vitest 命令需在放宽沙盒的环境复跑确认。

## 4. 汇总（PASS / FAIL / NOT RUN）

| 检查项 | 状态 | 说明 |
| --- | --- | --- |
| `pytest tests/harness/contracts -q` | **PASS**（exit 0） | 600 passed / 2 skipped |
| `pytest tests/backend/integration/test_http_agent_api.py -q` | **FAIL（仅已知 flaky）**（exit 1） | 1 failed (`test_authenticated_agent_run_reads_personal_memory_from_another_session`, `test_http_agent_api.py:2149`, `assert 2 == 3`) + 40 passed；单跑该 nodeid 通过（1 passed） |
| P1 新增 5 个 structured 用例 | **PASS**（exit 0） | 5 passed / 36 deselected |
| `ruff check`（4 个 P1 文件） | **FAIL**（exit 1） | 3 errors：`contracts/__init__.py:6` I001、`contracts/message_input.py:186` E501、`message_input.py:258` SIM108（未修复） |
| 前端 4 文件 vitest（原始命令） | **NOT RUN（沙盒环境）** | vite 配置加载期 `spawn EPERM`（既有限制） |
| 前端同 4 文件（shim + `--pool=threads` 替代验证） | **PASS**（exit 0） | 4 files / 95 tests passed，0 failed / 0 skipped |

## 5. 结论与限制

1. P1 后端功能与合同测试通过：`tests/harness/contracts` 600 passed（2 个既有条件 skip），HTTP 集成全文件除既有 flaky 用例外 40 passed，5 个新增 structured 用例 5/5 通过。
2. HTTP 全文件命令真实退出码为 1，唯一失败是已知时序 flaky 用例（单跑通过，与 P0 基线一致），不是 P1 代码 bug。
3. **Ruff 门禁未通过**：3 条错误都在 P1 改动文件内（`contracts/__init__.py` import 排序、`message_input.py` E501 与 SIM108）；按要求只记录、未修复，需 P1 实施方修正后再复跑。
4. 前端定向 vitest 在沙盒内只能通过已记录的环境 workaround 取得真实结果（95/95 passed）；原始命令需在放宽沙盒环境复跑确认。
5. 本次未修改任何源码、测试、配置或 venv；验证开始时工作树已存在大量 Modified/Untracked 条目（含 P1 实现改动本身），本次新增的唯一文件是本报告；用于前端验证的临时 shim 已从 `%TEMP%` 删除。
