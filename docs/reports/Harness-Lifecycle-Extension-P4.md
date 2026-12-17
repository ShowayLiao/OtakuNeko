# Harness 生命周期扩展 P4 报告：`auto` 主模型流式

> 阶段：P4（`auto` 模式恢复主模型流式，评审晚于终结与预算提交）。
> 依据：[`ADR-0030`](../adr/ADR-0030-harness-lifecycle-extensions.md)、[`harness-lifecycle-extensions-v1`](../contracts/harness-lifecycle-extensions-v1.md) §3。
> 上游：[P2 报告](Harness-Lifecycle-Extension-P2.md)、[P3 报告](Harness-Lifecycle-Extension-P3.md)。

## 范围

`docs/superpowers/plans/2026-11-28-harness-lifecycle-extensions.md` P4：

- 用支持明确工具块闭合的 Fake Model 验证文本增量早于终结、评审晚于终结和预算提交。
- 模拟流失败、Deadline、取消及重启，验证只有合法进入派发的工具可执行或核对。
- 删除 `auto` 强制非流式分支。

## 交付

| 位置 | 变更 |
|---|---|
| `backend/src/harness_core/runtime/engine.py` `_call_model` | `stream = self._model.capabilities.supports_stream`；删除 `auto` 排除。注释说明评审是第二次模型调用，必须等提案调用终结并结算单次预留。 |
| `backend/src/harness_core/runtime/engine.py` `_start_ready_streamed_tools` | `auto` 且提案需要审批、流仍 `OPEN` 时不派发（`continue`），等 `ModelCompleted` 结算后重扫。 |
| `backend/src/harness_core/runtime/engine.py` `_start_ready_streamed_tools` | 审批分支统一为 `_request_approval(..., loop_fact=intent_fact)`：审批自己提交 intent fact；崩溃早于该提交从 READY 重放，晚于则按 `WAITING_APPROVAL` 恢复。 |
| `backend/src/harness_core/runtime/engine.py` `_dispatch_prepared_tool` | 审批后派发时按 `proposal_index` 与 `model_call_id` 回退绑定流式提案，使 `approval-consumed` 的 intent fact 与已评审 invocation 在同一 commit 提交。 |
| `backend/src/harness_core/runtime/engine.py` `_register_proposal_invocation` | 同一 invocation 重复扫描不重复累计工具签名（评审等待期间 READY 提案会被重扫）。 |
| `backend/src/harness_core/runtime/engine.py` `_resume_streamed_ready_tools` + resume 路径 | 崩溃恢复后若流式调用已终结但提案仍 READY，先走正常流式派发/审批收尾，再进入 `_drive`；`UNKNOWN_OUTCOME` 仍抛 `RecoveryError` 交恢复策略处理。 |
| `backend/tests/harness/security/test_p4_auto_streaming.py` | 新增 3 项：`auto` 流式文本/提案在终结前不评审不派发；终结后评审并执行；评审转人工；流失败不评审不派发。 |

## 行为验证

- **文本增量早于终结**：`_AutoStreamModel` 先产出 `ModelStreamOpened`、`ModelTextDelta`、工具块闭合与 `ToolProposalReady`，测试断言在 `ModelCompleted` 之前 `reviewer.requests == []` 且无工具执行。
- **评审晚于终结与预算提交**：放行 `complete_model` 后断言 `MODEL_COMPLETED < APPROVAL_REVIEW_STARTED < APPROVAL_REVIEW_RESOLVED < APPROVAL_REVIEW_APPLIED`，且此时预算单次预留已结算（`used_model_calls == 3`：提案、评审、收尾回答；`reserved_model_calls == 0`）。评审快照仅经 `approval.review` 内核调用，不改变主模型流式。
- **转人工**：`ESCALATE` 在终结后进入 `WAITING_APPROVAL`，`approval.review.reason` 保留在审批详情/内部记录中；事件正文按 P3 的安全投影不含理由。
- **流失败**：`ModelStreamFailed` 使 Run 直接 `FAILED`，无评审、无派发、无 `approval.review.started`。
- **Deadline/取消/重启**：由 P4 定向门禁中的 `tests/harness/integration/test_core_v2_early_dispatch.py`、`test_core_v2_inflight_restart.py`、`test_core_v2_budget_restart.py`、`test_batch05_restart.py` 覆盖，沿用既有恢复语义（含 `UNKNOWN_OUTCOME` 不盲目重试）。
- **只有合法进入派发的工具可执行**：三项测试都断言终结前无工具调用；恢复路径按既有 dispatch/审批状态机收尾，不绕过审批与预算。

## 门禁

| 命令 | 结果 |
|---|---|
| `cd backend; uv sync --locked` | PASS（Resolved 55 / Checked 52） |
| `uv run --locked python -c "import sys; print(sys.executable)"` | `backend\.venv\Scripts\python.exe` |
| `uv run --locked python -m ruff check src/harness_core/runtime/engine.py tests/harness/security/test_p4_auto_streaming.py` | exit 0，All checks passed |
| `uv run --locked python -m ruff format --check src/harness_core/runtime/engine.py tests/harness/security/test_p4_auto_streaming.py` | 2 files already formatted |
| `uv run --locked python -m mypy src/harness_core src/harness_host src/otakuneko_backend` | 仅 1 项既有错误 `src/harness_host/tool_composition.py:119 no-any-return` |
| P4 定向 pytest（`test_batch05_restart.py`、`test_batch02_dispatch.py`、`test_approval_reviewer_contract.py`、`tests/backend/integration/test_agent_permission_modes.py`、`test_core_v2_early_dispatch.py`、`test_core_v2_inflight_restart.py`、`test_core_v2_budget_restart.py`、`test_p4_auto_streaming.py`，`--basetemp .artifacts\pytest-tmp-p4gate -p no:cacheprovider`） | 56 passed，1 warning |
| `uv run --locked python -m pytest tests/harness -q --basetemp .artifacts\pytest-tmp-p4full -p no:cacheprovider`（移除 `HTTP_PROXY` 等代理变量） | 1474 passed、4 skipped（2 项契约无 `schema_version`、2 项需 `HARNESS_LIVE_MODEL_TESTS=1`） |

## 风险与遗留

- `auto` 主模型流式后，所有既有 `auto` 用例默认走流式路径；P4 修复了流式 READY 重扫的签名重复计数、审批后流式提案绑定、崩溃恢复的非流式派发三条路径，回归面已覆盖 P4 定向门禁与 `tests/harness`。
- 评审仍在提案调用终结后进行：终结前不评审，因此 `auto` 的“快”取决于提案调用本身；评审的 1284-token 快照计入 `estimated_unknown_input_tokens`，大上下文下仍可能触发 `context_capacity_exceeded`（与 P3 相同，属预算语义）。
- P4 未改变审批事件、投影与持久化边界；相关回归沿用 P3 门禁。
- `ADR-0022` 仍为 Proposed：P3 已追加决策修订，P4 只落实实现。

## 下一步

P5：通过真实 Host 为已授权 Profile 注入动态项目上下文来源，经 `ContextProvider` 后由 P2 内核不重复调用地获得贡献，并以实际 ModelGateway 输入断言候选/选入/排除/裁剪。
