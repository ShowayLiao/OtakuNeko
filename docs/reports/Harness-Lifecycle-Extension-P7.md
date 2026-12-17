# Harness Lifecycle Extensions — P7 报告（Completion Hook / `run.before_complete`）

- 日期：2026-11-29
- 阶段：P7（路线文件 `docs/superpowers/plans/2026-11-28-harness-lifecycle-extensions.md` 第 51 行）
- 设计依据：ADR-0030、`docs/contracts/harness-lifecycle-extensions-v1.md`（P1 冻结）§5、本阶段修订的 `docs/adr/ADR-0014-runtime-loop-streaming-control.md`（W10 / P7 决议）
- 状态：**已实现并验证**；定向门禁 149 passed；全量 `tests/harness` 1520 passed / 4 skipped（2026-11-29）

## 1. 范围

按路线要求，本阶段先提交 ADR-0014 专项修订，再由真实 Host 装配完成策略：

- `run.before_complete` 只在 Loop 产出成功候选、且既有终态前置校验通过后运行，**先于终态事务**。
- Hook 只能返回 `accept` 或受限 `continue`；Runtime 校验取消、deadline、预算、`max_continuations` 与重复候选。
- 采纳的继续决定作为类型化 Loop 事实（`ContinuationCommitted`）与 `run.continued` 安全事件同事务持久化，下一次模型调用以新操作身份执行。
- 恢复按序号重放已提交事实，不重复调用 Hook；失败、取消、限次与旧 Run 行为保持不变。

## 2. 契约与 ADR 变更

| 文件 | 变更 |
|---|---|
| `docs/adr/ADR-0014-runtime-loop-streaming-control.md` | 新增「W10 / P7 决议：Completion Hook」五条（触发点与候选、只读评估与有限继续、限次/去重、类型化事实与重放、弃权/失败语义），并更新「不采纳的做法」与生效条件 |
| `backend/src/harness_core/contracts/completion.py` | 新增 `CompletionDecision`（`accept`/`continue`）、`CompletionRequest`（候选内容/摘要、预算、调用计数、续跑计数与上限）、`CompletionSuggestion`（`continue` 必须带受限指令；`accept` 不得带指令）、`completion_digest`、`require_completion_reason_code` |
| `backend/src/harness_core/ports/completion_hook.py` | 新增 `CompletionHook` 端口（`hook_id`、`hook_version`、`async review(request)`） |
| `backend/src/harness_core/loop/state.py` | `LoopState` 增加 `continuation_count`/`continuation_prompt`/`continuation_candidate_digest`；checkpoint roundtrip；`record_continuation()` 拒绝非 FINAL 候选与重复摘要 |
| `backend/src/harness_core/loop/facts.py` | 新增 `ContinuationCommitted` Loop 事实（指令只进私有 Journal 事实，公开事件不含） |

## 3. 实现

| 层 | 文件 | 内容 |
|---|---|---|
| 内核 | `backend/src/harness_core/lifecycle/kernel.py` | `review_completion(request, *, run_kind)`：按 `(order, extension_id)` 顺序调用；首个 `continue` 胜出并停止，`accept` 视为弃权；超时/异常/坏结果/重入按安全码记录且**一律不续跑**；返回 `LifecycleCompletionOutcome`；构造时校验 handler 实现 `CompletionHook` |
| 事件 | `backend/src/harness_core/contracts/events.py`、`backend/src/harness_core/events/projector.py` | `EventType.RUN_CONTINUED='run.continued'`；`run_continued(...)` 只投影 `continuation_index`、扩展身份与原因码，不含指令 |
| 事实 | `backend/src/harness_core/loop/facts.py` | `ContinuationCommitted` 编码/解码；`LoopEngine.apply` 校验续跑序号连续后调用 `record_continuation` |
| Runtime | `backend/src/harness_core/runtime/engine.py` | `AgentRuntime(max_continuations=3)`；`_drive` 的 Finish 分支先 `_maybe_continue_on_completion()`；采纳前重查取消/deadline/预算；提交 `ContinuationCommitted` + `run.continued` 后重新 plan 产出 `CallModel`；`_call_model` 将续跑指令作为 `<controller_continuation>` 追加到可信控制器系统指令；`_replay_pending_loop_facts` 重放已提交续跑事实 |
| Host | `backend/src/harness_host/composition.py` | `build_approval_lifecycle(..., completion_hooks=())` 注册 `run.before_complete`；`build_host(..., completion_hooks=(), max_continuations=3)` |
| 测试装配 | `backend/tests/harness/support.py`、`backend/tests/harness/batch02_support.py` | `approval_lifecycle(..., completion_hooks)`、`make_runtime(..., completion_hooks, max_continuations)` |

## 4. 行为验证

新增测试：

- `backend/tests/harness/lifecycle/test_completion_hook.py`（8 项）：内核按序调用、`accept` 弃权、首个 `continue` 胜出、缺省原因码 `completion_continued`、失败/超时/坏结果不续跑、重入、未匹配、非法 handler、隐式多实例拒绝。
- `backend/tests/harness/security/test_p7_completion.py`（7 项）：
  - 受控续跑：第一次 FINAL 触发 Hook `continue`，第二次模型调用的系统指令含 `<controller_continuation>` 与指令正文；`run.continued` 恰好 1 条、载荷不含指令；第二次 FINAL 后 `accept` → SUCCEEDED。
  - 无 Hook 的正常终态路径不变（模型仅调用一次，无 `run.continued`）。
  - `max_continuations=1` 时限次后正常成功；同一候选摘要不会二次续跑；Hook 抛异常不阻断成功。
  - 预算耗尽时跳过完成评估（Hook 未被调用）。
  - SQLite 崩溃恢复：在 `run.continued` 提交后注入故障；重启恢复按已提交事实重放，不重复评估同一候选，只对新的最终候选调用一次 Hook，最终成功；持久事件中 `run.continued` 仅 1 条。

## 5. 门禁

在 `backend/` 执行（先移除本机 `HTTP_PROXY` 等 9 个代理变量，避免 acceptance 测试误报；`--basetemp .artifacts/... -p no:cacheprovider` 规避 Windows 临时目录 ACL 问题）：

| 检查 | 命令（摘要） | 结果 |
|---|---|---|
| 定向 pytest | lifecycle + p7_completion + architecture + batch02_dispatch + p4_auto_streaming + p5_context_contribution + p6_pause_run + approval_reviewer_contract + batch05_restart + core_v2_early_dispatch + core_v2_inflight_restart + core_v2_budget_restart | **149 passed**（8.35s） |
| 新增测试 | `pytest tests/harness/lifecycle/test_completion_hook.py tests/harness/security/test_p7_completion.py` | **15 passed** |
| Ruff lint | `ruff check` P7 改动文件 | PASS |
| Ruff format | `ruff format --check` P7 改动文件 | PASS |
| mypy | `mypy src/harness_core src/harness_host src/harness_application` | 仅 1 项**既有**错误 `src/harness_host/tool_composition.py:119 no-any-return` |
| 全量 | `pytest tests/harness -q` | **1520 passed、4 skipped**（skip 原因：2 项契约无 `schema_version`、2 项需 `HARNESS_LIVE_MODEL_TESTS=1`） |

## 6. 已知限制与风险

- **触发点唯一**：Completion Hook 只在成功候选通过既有终态前置校验后评估一次；失败、取消、deadline 与已终态路径不触发。
- **续跑指令信任边界**：指令只进入下一次模型调用的可信控制器系统指令与私有 `ContinuationCommitted` 事实，不进入 SSE/事件正文/默认 Trace。
- **次数上限由 Host 传入**：默认 3；限次或候选摘要重复时按正常成功终态结束。
- **诊断未进 Trace**：内核诊断仍在 `LifecycleKernel.diagnostics`，Standard Trace 消费归 P8。
- **尚未接入 Inspector/UI**：本阶段是 Runtime 语义；前端无行为变化。
- **恢复语义**：重放已提交续跑事实时按 Loop 事实序号应用；不会重新调用 Completion Hook 评估同一候选。

## 7. 下一步

P8：三项观测——Standard Trace（Host 注册 Journal 诊断 Observer 经内核消费已提交事实）、Debug Payload Capture（受控存储与授权读取）、Trace Integrity（缺口/重复/关联错误诊断）。
