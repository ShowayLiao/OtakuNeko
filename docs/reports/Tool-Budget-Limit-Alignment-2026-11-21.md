# 工具次数限制对齐契约（Browser Profile）— 2026-11-21

## 1. 背景与依据

`docs/contracts/tool-execution-continuation-proposal.md` §1 要求：Runtime 使用可信 Profile 与 Host 限制裁决有效预算；保留 `max_tool_calls` 硬上限，但「通用交互 Profile 若无独立的工具配额需求，建议将该字段设为该 Profile 的 `max_steps`，让模型调用、工具调用共同受 Step、deadline 等已有边界约束。浏览器 Profile 的固定 8 次总额按此调整。」

本次只调整配额数值，不改执行/续跑语义。`docs/contracts/tool-execution-continuation-proposal.md` §3 要求的「硬工具配额拒绝后结算已接纳工作并以 `failed / budget_exhausted` 终止、不再调用模型」**尚未实现**，列为待实现；既有实现与 `backend/tests/harness/integration/test_core_v2_tool_budget_rejection.py` 覆盖的是历史卡死回归（被拒提案不派发、Run 不悬挂），该用例明确断言拒绝后仍会再次调用模型并以 `SUCCEEDED` 结束，不覆盖契约的终止语义。

## 2. 改动

| 文件 | 位置 | 改动 |
| --- | --- | --- |
| `backend/src/otakuneko_backend/browser_agent.py` | :232 | Profile `budget_limit`：`RunBudget(12, 8, 24)` → `RunBudget(12, 24, 24)` |
| `backend/src/otakuneko_backend/browser_agent.py` | :254 | `AgentRuntime(budget=...)` 模板同步为 `RunBudget(12, 24, 24)` |
| `backend/src/harness_host/composition.py` | :210 | Host 默认预算 `RunBudget(8, 8, 16)` → `RunBudget(8, 16, 16)` |
| `backend/src/harness_core/runtime/engine.py` | :403 | `_default_budget()`：`RunBudget(8, 8, 16)` → `RunBudget(8, 16, 16)` |
| `backend/tests/backend/integration/test_browser_agent_bangumi_tools.py` | :223, :242 | 断言改为 `(12, 24, 24)`（Profile 与 `runtime._budget_template` 各一处） |

浏览器请求不携带预算（`agent_http_api.py` 只传 `agent_profile_ref`），有效预算取 Profile 与 Runtime 模板的逐字段最小值，因此两者必须一致，本次已同步。

## 3. 生效后的边界

`RunBudgetTracker.start_model` 与 `start_tool` 都对 `used_steps` 加一，故 `used_steps = model_calls + tool_calls + approvals`。工具上限设为 `max_steps` 后：

- 工具调用不再有独立的 8 次硬阈值；真实约束变为 Step 24 与模型调用 12。
- 单次模型响应批量提案时，一个 Run 最多可在 3 次模型调用内接纳约 21 次工具调用（3 + 21 = 24 Step）。
- 逐轮单提案（最常见的分页抓取）模式下上限由 8 提高到 12，同时仍受 `max_model_calls=12` 约束。
- 继续保留 `max_tool_calls` 字段与硬上限语义；显式传入更小 `max_tool_calls` 的 Run（子 Run、测试、脚本）行为不变，父 Run 上限提高会经 `backend/src/harness_core/contracts/child_run.py:224` 自动传导为更宽松的收紧基线。
- 契约 §3/§4 的终止语义**待实现**：额度用完后继续收尾的路径可用；但后续提案被硬配额拒绝后，当前实现只提交该提案的 `rejected / budget_exhausted` 工具处置，随后仍会进入下一轮模型调用，并不保证以 `failed / budget_exhausted` 结束 Run。按契约 §4，该语义变更需经版本化 ADR/契约评审并同步修订 `test_core_v2_tool_budget_rejection.py`，不能视为本次配额调整已覆盖。

未改动 `max_steps`、`max_model_calls` 与 deadline；如需单 Run 更多工具轮次，仍须显式调整 Step 预算。

## 4. 验证（2026-11-21，Windows，`backend/` uv 环境）

环境：`uv sync --locked` → `Resolved 55 packages`、`Checked 52 packages`（无变更）；解释器 `backend/.venv/Scripts/python.exe`。首次 `uv sync` 在受限文件沙盒下因 `Failed to initialize cache ... uv\cache\sdists-v9\.git`（os error 5）失败，按仓库规则以非沙盒方式重跑同一命令后通过；后续命令随会话策略变更直接执行。

| 命令 | 结果 |
| --- | --- |
| `uv run --locked python -m pytest tests/harness/integration/test_core_v2_tool_budget_rejection.py tests/backend/integration/test_browser_agent_bangumi_tools.py -q -p no:cacheprovider --basetemp=.artifacts\pytest-toolbudget-01` | **PASS**：3 passed，exit 0（前一个用例只验证历史卡死回归与当前续跑行为，不验证契约 §3 终止语义） |
| `uv run --locked python -m ruff check <4 个改动文件>` | **PASS**：All checks passed，exit 0 |
| `uv run --locked python -m mypy --strict src/otakuneko_backend src/harness_host src/harness_core` | **PASS**：no issues，104 source files，exit 0 |
| `uv run --locked python -m pytest tests/harness -q -p no:cacheprovider --basetemp=.artifacts\pytest-harness-all` | 首轮 888 passed / 11 failed / 4 skipped；11 个失败全部是 `test_model_faults_p1.py`、`test_model_host_p1.py` 的本地模型传输用例，根因是本会话环境的 `NO_PROXY` / `NODE_USE_ENV_PROXY` 被 `urllib.request.getproxies()` 误解析成代理 scheme，httpx 构造 `URLPattern` 时抛 `httpx.InvalidURL: Invalid port: ':1]'`。清除这两个变量后单跑同两文件：**PASS**，11 passed，exit 0（与本次改动无关，未改传输代码） |
| `uv run --locked python -m pytest tests/backend -q -p no:cacheprovider --basetemp=.artifacts\pytest-backend-all2` | **PASS**：452 passed / 20 skipped，exit 0（20 个 skip 为未配置 `OTAKUNEKO_TEST_POSTGRES_DSN` 的 PostgreSQL 用例与 Batch11-E 性能门禁）。首轮同命令在代理环境变量污染下曾出现 `test_browser_agent_runs_bangumi_api_and_reviews_tool_end_to_end` 1 次失败，清理后连续两次全绿，未能复现失败 traceback |

## 5. 已知风险与限制

- 浏览器 Run 的最终约束由「工具 8 次」变为「Step 24」；模型若反复批量提案仍会在 24 Step 处终止，这是契约期望的行为，不是遗留上限。
- 历史报告 `docs/reports/Bangumi-Reviews-Pagination-v1.1.md:73`、`docs/reports/Bangumi-Official-API-Tools-v2.md:66` 记录的 `RunBudget(12, 8, 24)` 与 `max_tool_calls=8` 保留为当时事实，未回写；当前值以本报告为准。
- `CONTRACTS.md` 只定义 `RunBudget` 字段与计量语义，不含数值配额，本次无须修订；契约提案正文也未改动。
- 契约 §3 的硬配额终止语义（`failed / budget_exhausted` 且不再调用模型）尚未实现；当前「拒绝后仍续跑」的行为由 `test_core_v2_tool_budget_rejection.py` 固化，后续实现需按版本化 ADR/契约变更并同步更新该测试。
- 仓库内其他显式预算（`tests/harness/support.py:21` 的 `make_budget` 默认 4、`scripts/harness_profile.py:613` 的 2、各 fixtures 与子 Run 测试）均为测试或脚本自带配额，未调整。
