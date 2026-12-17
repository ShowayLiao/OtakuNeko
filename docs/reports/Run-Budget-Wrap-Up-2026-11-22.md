# 预算收尾预留与预算阻断终止（Browser Agent）— 2026-11-22

## 1. 背景与根因

用户反馈截图：Bangumi Agent 一次 Run 显示「30 项活动 · 执行失败」，其中 20 个工具成功（`bangumi.api` 3 次、`host.clock.now` 1 次、`bangumi.reviews` 16 次），随后 6 条 `bangumi.reviews / fetch` 失败，错误均为 `budget_exhausted`。

定位结论：耗尽的是共享 Step 预算 `max_steps=24`，不是 `max_tool_calls`。`RunBudgetTracker` 的 `start_model` 与 `start_tool` 都会 `used_steps += 1`，因此 4 次模型调用 + 20 次工具调用 = 24 Step。第 4 次模型调用批量提案时，前 4 个提案被接纳执行到 Step 24，其余 6 个被 `start_tool` 拒绝；随后 Loop 仍要提出下一次 `CallModel`，`_call_model` 入口在构建 Snapshot、调用模型之前就因 `remaining_steps <= 0` 直接提交 `FAILED / budget_exhausted`。被拒提案的 REJECTED Observation 从未送达模型，模型没有机会收尾。同时 `max_tool_calls = max_steps = 24` 使工具额度实际不可达（模型调用也消耗 Step），旧浏览器预算还缺独立工具口径。

依据：`docs/contracts/tool-execution-continuation-proposal.md` §3（工具额度用尽仍应允许收尾；硬拒后结算并 `failed / budget_exhausted` 终止、不再调用模型）、`docs/adr/ADR-0023-budget-wrap-up-reservation-and-termination.md`、`CONTRACTS.md` §7.11 增补条款。

## 2. 改动

| 文件 | 位置 | 改动 |
| --- | --- | --- |
| `backend/src/harness_core/contracts/context.py` | `ContextSnapshot` 前 | 新增受信数据类 `ContextRunBudgetNotice`（`remaining_model_calls`/`remaining_tool_calls`/`remaining_steps`/`final_answer_reserved`，非负校验，`to_dict()`） |
| `backend/src/harness_core/contracts/__init__.py` | `.context` 导入 | 导出 `ContextRunBudgetNotice` |
| `backend/src/harness_core/context/builder.py` | 模块级 + `build()` | 新增 `_run_budget_notice_text()`；`build(..., run_budget_notice=None)` 时把权威预算余量追加到系统指令末尾（`TRUSTED_INSTRUCTION`），并在 `build_metadata["run_budget"]` 记录审计值 |
| `backend/src/harness_core/runtime/engine.py` | :4526、:4542-4546、:4794 | `_run_budget_notice()`（触发：`remaining_steps<=2` 或 `remaining_tool_calls<=0` 或 `remaining_model_calls<=1`；`final_answer_reserved = remaining_steps<=2`）；`_call_model` 使用局部 budget 做入口检查并传入 `context_builder.build(..., run_budget_notice=...)` |
| `backend/src/harness_core/runtime/engine.py` | :5714、:5811-5829、:5914 | `_start_ready_streamed_tools` 返回 bool，并在 `InvocationIntentCommitted`/审批之前预检：`remaining_tool_calls<=0` 或 `remaining_steps<=1` 时不 start_tool，直接提交 REJECTED（`budget_exhausted` / `BUDGET`）后继续；同批其余 READY 提案一并结清 |
| `backend/src/harness_core/runtime/engine.py` | :5236-5238、:5282、:5295、:5355、:5499-5508 | `mark_budget_stop()`：预算阻断后若 `remaining_steps<=0` 或 `remaining_model_calls<=0`，置 `terminal_failure=(FAILED,"budget_exhausted")`，结清后终止，不再让 Loop 提交注定被拒的模型调用 |
| `backend/src/harness_core/runtime/engine.py` | :6491-6511、:6689-6701、:6825-6845 | 非流式派发、审批与恢复路径同步预检（有未决审批时 `_fail_approval(..., revoked)`） |
| `backend/src/otakuneko_backend/agent_http_api.py` | :57-64、:199-223 | `_SAFE_TERMINAL_ERRORS` 放行 `budget_exhausted`；`_budget_exhausted_dimension()` 从 `state.budget_snapshot` 推导受限维度；`_view_status` 新增可选 `budget_dimension` |
| `backend/src/otakuneko_backend/browser_agent.py` | :279、:307 | Profile 与 Runtime 预算 `(12, 24, 24)` → `(12, 20, 24)`：`max_tool_calls < max_steps`，为收尾模型调用保留 Step |
| `backend/tests/harness/integration/test_tool_budget_wrap_up.py` | 新增 | 预留拒绝 + 收尾成功；无余量时 FAILED 且不再调用模型 |
| `backend/tests/harness/contracts/test_core_v2_run_budget_notice.py` | 新增 | 受信预算提示进入系统指令、审计 metadata、无提示时哈希稳定、非法值拒绝 |
| `backend/tests/backend/unit/test_agent_status_budget_projection.py` | 新增 | HTTP `budget_dimension` 投影（steps/tool_calls/model_calls/回退 run_failed） |
| `backend/tests/harness/integration/test_core_v2_tool_budget_rejection.py`、`test_core_v2_observation_restart.py`、`backend/tests/backend/integration/test_browser_agent_bangumi_tools.py` | 更新 | 续跑断言补充预算提示/审计；记录 Builder 新参数；预算断言同步 `(12,20,24)` |
| `frontend/src/lib/runFailure.ts` | 新增 | 预算维度/失败原因中文文案（`steps`/`model_calls`/`tool_calls`、无维度兜底、`run_failed` 通用文案） |
| `frontend/src/lib/activityTimeline.ts`、`ActivityTimeline.tsx`、`ActivityItem.tsx` | 更新 | 新增「未执行(rejected)」状态，仅 `payload.status==="rejected"` 且 `error_code==="budget_exhausted"` 时映射；活动汇总拆分为「思考 a / 工具 b / 未执行 c」；展开详情显示「状态：未执行 / 原因：运行预算已用尽，未执行」 |
| `frontend/src/services/agent/client.ts`、`chatDisplayTypes.ts`、`chat/index.tsx`、`AgentMessageRenderer.tsx`、`FinalAnswerBlock.tsx` | 更新 | `AgentRunStatus.budget_dimension?`；失败原因从 durable `run.failed` 事件捕获原始 `error_code`；失败且无答案时不再显示「保留部分答复」，有答案时显示「运行失败，以下是已生成的部分答复。」 |
| `docs/adr/ADR-0023-budget-wrap-up-reservation-and-termination.md` | 新增 | 记录 5 项决策与验收标准 |
| `CONTRACTS.md`、`docs/contracts/tool-execution-continuation-proposal.md` | 更新 | §7 版本 2.2→2.3 并链接 ADR-0023；§7.11 增补 4 条 MUST（收尾预留、受信预算状态、阻断终止+维度投影、预算形状）；提案 §3 标注已落地 |

## 3. 生效后的语义

1. **收尾预留**：工具准入前先检查 `remaining_tool_calls<=0` 或 `remaining_steps<=1`。命中时不派发、不消耗 Step，提案以 REJECTED（未执行、`budget_exhausted`/`BUDGET`）结算；最后 1 个 Step 留给收尾模型调用。
2. **末轮受信提示**：构建 Snapshot 时若 `remaining_steps<=2`、工具额度已尽或只剩 1 次模型调用，在系统指令（`TRUSTED_INSTRUCTION`）末尾追加权威预算余量与明确要求（`final_answer_reserved` 时要求直接给出最终答复）。`ContextSnapshot` 持久 Schema 未变，审计值写入 `build_metadata.run_budget`。
3. **预算阻断终止**：拒绝后若已无模型调用余量（`remaining_steps<=0` 或 `remaining_model_calls<=0`），先结清已接纳工作，再以 `FAILED / budget_exhausted` 终止；不再发起一次注定被入口拒绝的模型调用。HTTP 状态体通过 `budget_dimension`（`model_calls`/`steps`/`tool_calls`）说明受限维度，`safe_error_code` 保留 `budget_exhausted`。
4. **预算形状**：浏览器 Profile 改为 `(12, 20, 24)`，工具额度小于 Step 数，避免「工具额度」不可达，并保证最多 3 次批量工具轮后仍有收尾余量。
5. **UI 呈现**：被拒提案显示「未执行」，与真正失败的 `FAILED` 区分；活动计数按思考/工具/未执行拆分；失败原因按 `budget_dimension` 显示中文文案。

按新语义重放截图场景：前 4 次模型调用与 20 次工具到达 Step 23 后，剩余提案按未执行结算，最后 1 个 Step 用于第 5 次模型调用并在收到收尾提示后作答（预算形状 `(12,20,24)` 下前几轮工具上限为 20 次）。若模型在最后一轮仍请求工具，则结清后以 `FAILED / budget_exhausted` 结束，不再出现旧的「工具全被拒、模型从未收到结果」路径。

## 4. 行为变化与兼容性

- `max_tool_calls=0` 且仍有 Step 余量时：旧行为直接 `FAILED / budget_exhausted`；新行为把提案记为未执行、把 Step 留给收尾模型调用，因此可能 `SUCCEEDED`。对应验收用例 `test_batch02_vertical_slice.py` 已按新语义改为 `SUCCEEDED + 1 条 rejected`。
- `test_batch08_long_context.py` 的 `max_steps` 由 2 改为 1，以保留「硬耗尽后不再产生 I/O」的不变量（`max_steps=2` 时新预留下第 2 步可用于收尾，原断言前提不再成立）。
- `test_core_v2_tool_budget_rejection.py` 继续保证「1 条提案因工具额度被拒、2 次模型调用后 `SUCCEEDED`」；因预算提示文本占用输入 token，测试上下文上限由 4096 调到 8192。
- 非流式路径新增的准入/终止预检暂无独立单测，由现有集成用例间接覆盖；如需可后续补充。
- 浏览器 Profile 的工具上限由 24 降为 20（模型调用仍需 Step），这是有意收紧；历史报告 `Tool-Budget-Limit-Alignment-2026-11-21.md` 中的 `(12,24,24)` 保留为当时事实，当前值以本报告为准。

## 5. 验证（2026-11-22，Windows，`backend/` uv 环境）

环境：复用已同步的 `backend/.venv`；`uv run` 需 `UV_CACHE_DIR`（默认 uv 缓存被 ACL 拒绝，使用仓库内 `.artifacts/uv-cache`）。Windows 上 pytest 临时目录 `0o700` 在当前 ACL 下不可访问（WinError 5），全部命令加 `--basetemp .tmp-* -p no:cacheprovider` 规避；本地模型传输用例需清空 `NO_PROXY/no_proxy/HTTP(S)_PROXY`（否则 `httpx.InvalidURL: Invalid port ':1]'`）。

| 命令 | 结果 |
| --- | --- |
| `uv run --locked python -m pytest tests/harness/integration/test_tool_budget_wrap_up.py tests/harness/integration/test_core_v2_tool_budget_rejection.py tests/harness/integration/test_core_v2_observation_restart.py tests/harness/contracts/test_core_v2_run_budget_notice.py tests/backend/unit/test_agent_status_budget_projection.py -q --basetemp .tmp-final11 -p no:cacheprovider` | **PASS**：15 passed，exit 0 |
| `uv run --locked python -m ruff check src tests` | **PASS**：All checks passed，exit 0 |
| `uv run --locked python -m mypy src` | **PASS**：no issues found in 215 source files，exit 0 |
| `uv run --locked python -m pytest tests/harness/integration -q --basetemp .tmp-final5 -p no:cacheprovider` | **PASS**：304 passed / 2 skipped，exit 0（2 个 skip 为需 `HARNESS_LIVE_MODEL_TESTS=1` 的真实 DeepSeek 用例） |
| `uv run --locked python -m pytest tests/harness/contracts tests/backend/unit tests/harness/acceptance -q --basetemp .tmp-final7 -p no:cacheprovider`（清空代理变量） | **PASS**：749 passed / 2 skipped，exit 0；未清空代理变量时 11 个 `test_model_faults_p1`/`test_model_host_p1` 用例失败，均为 `httpx.InvalidURL: Invalid port ':1]'` 环境问题，清空后单跑 11 passed |
| `uv run --locked python -m pytest tests/backend/integration -q --basetemp .tmp-final10 -p no:cacheprovider`（清空代理变量） | **PASS**：151 passed / 8 skipped，exit 0（8 个 skip 为未配置 `OTAKUNEKO_TEST_POSTGRES_DSN`） |
| `pnpm exec vitest run --pool=threads`（`frontend/`） | **PASS**：23 files / 191 tests passed，exit 0 |
| `pnpm run typecheck`（`frontend/`） | **PASS**：`tsc --noEmit`，exit 0 |

`tests/backend/integration` 首两次全量运行曾失败于既有用例 `test_browser_agent_runs_bangumi_api_and_reviews_tool_end_to_end` 的断言 `assert "253" not in public_tool_events`：`tool.intent`/`tool.completed` 的 `invocation_id` 为 `stream-inv-` + SHA-256 十六进制、`output_digest` 亦为十六进制摘要、`latency_ms` 为整数，随机运行中可能包含子串 `"253"`。该断言与本次改动无关（该文件 diff 仅 2 处预算数值断言），单文件连续运行 12 次全部通过，第三次全量运行 151 passed。属既有测试脆弱性，不构成本次语义回归。

## 6. 已知风险与限制

- **前端测试文件编码事故（已修复，需知晓）**：修复 `frontend/src/components/chat/index.test.tsx` 断言时，PowerShell 5.1 的 `Get-Content`/`Set-Content` 默认按 CP936 解码导致该文件中文损坏；已用 CP936 反向映射逐字符还原，并按 git HEAD 重建 25 行丢失字符（含「待审批操作」「推荐近两年内最好看的治愈系动画」等）。核验：`U+FFFD` 计数 0、无 BOM、2305 行（HEAD 2092 行），全量 vitest 与 typecheck 通过；损坏备份保留在 `%TEMP%\dsh-dFXVwj\index.test.corrupt.bak`。
- 预算提示文本占用少量输入 token；浏览器 Profile 的 1M 上下文可忽略，但接近 `model_context_limit` 的测试需放宽上限（本次已调整 `test_core_v2_tool_budget_rejection.py`）。
- 非流式准入预检与 `mark_budget_stop` 的审批/恢复分支缺少专门单测，仅由集成用例覆盖。
- 完整截图场景（4 次模型调用 + 20 次工具 + 6 条拒绝）未构造为独立 e2e 用例（需脚本化 24 Step），由 `test_tool_budget_wrap_up.py` 覆盖同一状态机路径。
- 本次未创建 git commit；`backend/src/otakuneko_backend/config.py` 与多数 `frontend/` 改动属任务前未提交基线，不在本次范围内。
