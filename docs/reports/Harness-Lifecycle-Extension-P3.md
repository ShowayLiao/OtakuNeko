# Harness 生命周期扩展 P3 报告：权限与审批

2026-11-29 · 阶段 P3（对应 [P0–P10 路线](../superpowers/plans/2026-11-28-harness-lifecycle-extensions.md) 的 P3 三项）。P2 基线见 [P2 报告](Harness-Lifecycle-Extension-P2.md)。

## 范围

1. 接入 `approval.policy` 与 `approval.review`：同一 Host 的两种权限策略实际调用，验证 `Deny`、强制人工、弃权优先级；复验规范参数摘要、授权、资源、策略/Reviewer 版本与时效；默认不改变旧装配。
2. SQLite 在评审开始事务前后、Reviewer 实际返回后、结果提交后、工具派发后注入故障，验证实际用量、未报告用量的估算与未知调用结果；旧 Checkpoint、旧批准、既有未知效果路径回归。
3. SSE、分页、CLI、恢复与 UI 真实投影 canary；旧事件重放去除理由；审批详情继续给出可解释的安全结果；删除前端事件正文回退。

## 契约修订

- `CONTRACTS.md §1.8` 增加「Registered approval policy (P3)」：匹配策略在 Registry、Schema 规范化、身份、确定性授权与确定性策略之后、审批路由之前运行；`deny` 在任何模式终止该次调用；`require_human_approval` 即使 `auto` 或 `full_access` 也要求真人审批；弃权/无匹配沿用旧路由；策略只能约束，失败按拒绝并带原因码；未注册策略的 Host 行为不变。
- `docs/adr/ADR-0022-run-permission-modes.md` 追加决策 8（P3 修订；ADR 状态仍为 Proposed，验收标准见其原文）。
- [生命周期契约 v1](../contracts/harness-lifecycle-extensions-v1.md) §1/§2 的注册、顺序、单例、超时、取消、失败、重入、持久边界与安全投影语义按现稿实现，未修改契约文本。

## 交付

| 位置 | 变更 |
|---|---|
| `backend/src/harness_core/contracts/approval_policy.py`（新） | `ApprovalPolicyDecision`（abstain/deny/require_human_approval）、`ApprovalPolicyRequest`（绑定 Run/调用/参数摘要/策略与主体） |
| `backend/src/harness_core/ports/approval_policy.py`（新） | `ApprovalPolicy` 受信策略 Protocol（`policy_id`、`policy_version`、`decide`） |
| `backend/src/harness_core/lifecycle/registry.py` | `approval.policy` 为多实例触发点（`singleton=False` 注册）；`approval.review` 保持单例；排序与重叠校验 |
| `backend/src/harness_core/lifecycle/kernel.py` | `decide_policy`：按 (order, extension_id) 顺序调用、Deny 短路、RequireHuman 记候选、全弃权、超时/取消/异常/坏结果→Deny、重入→Deny、诊断只留安全元数据 |
| `backend/src/harness_core/runtime/engine.py` | 审批路由三处接入策略（流式提案提交、非流式准备、恢复 replay）；评审持久化（started/resolved/applied）、确定性 invocation id、孤儿评审预留结算、证据复验复用 |
| `backend/src/harness_core/contracts/events.py`、`events/projector.py` | 新增 review 事件类型与投影；`public_event` 白名单投影剥离理由与内部事实 |
| `backend/src/harness_core/contracts/approval.py` | `approval_review_projection`（事件安全投影，不含理由）；审批详情投影保留理由 |
| `backend/src/harness_host/composition.py` | `build_approval_lifecycle(reviewer, policies)`；`build_host(approval_policies=...)` |
| `backend/src/harness_host/control_api.py`、`backend/src/otakuneko_backend/agent_http_api.py` | 事件页与 SSE 统一经 `public_event` |
| `backend/src/harness_adapters/model/approval_reviewer.py` | `reviewer_id` 对无 `provider_id` 的测试/宿主模型回退，修复 P2 起的 HTTP 装配回归 |
| `frontend/src/components/chat/ApprovalPanel.tsx` | 删除 `reviewReason` 事件正文回退，只从审批详情读取理由 |
| `backend/tests/harness/lifecycle/test_policy.py`、`test_policy_engine.py`（新） | 13 项内核策略测试 + 4 项真实 Runtime 模式测试 |
| `backend/tests/harness/integration/test_batch05_restart.py` | 新增 started 崩溃保守结算、resolved 崩溃证据复用两项测试 |
| `backend/tests/harness/security/test_batch02_dispatch.py` | 追加安全投影/事件序列断言；旧断言改为事件正文不含理由 |

## 行为验证

- **策略优先级。** `deny` 压过 `require_human_approval` 并短路后续策略；`require_human_approval` 压过弃权；全体弃权或无匹配时沿用模式旧路由；超时、异常、非法结果、重入均按拒绝记录原因码，且不泄漏 payload。
- **同一 Host 两种模式。** `full_access` 下策略 `deny` 阻止派发并记录 `error_code='approval_policy_denied'`；`manual` 下同样被拒；`auto` 下 `require_human_approval` 进入 `WAITING_APPROVAL`、Reviewer 调用为 0、审批记录无 review；`auto` 下弃权仍走既有自动评审。
- **复验。** 证据绑定 Run/Invocation、capability+version、规范参数摘要、资源摘要、主体/委托/租户、策略与 Reviewer 版本、时效；恢复与派发前复验，失效则转人工，不重审。

## 持久化、预算与恢复

- 评审开始与预算预留同事务提交 `approval.review.started`；Reviewer 返回与实际用量同事务提交 `approval.review.resolved`；Runtime 采纳/转人工提交 `approval.review.applied`。默认投影只含安全 ID、版本、耗时、结果码。
- 非流式 invocation id 改为确定性值（`sha256(run_id, model_call_id, proposal_id)`），使崩溃重放能命中已提交评审事实。
- 崩溃窗口：`started` 后崩溃 → 恢复时一次保守结算（`review_outcome_unknown`），Reviewer 调用 0 次，转人工，`used_model_calls` 与 `estimated_unknown_*` 符合预期；`resolved` 后崩溃 → 复用合法证据直接派发，Reviewer 全程只调 1 次，Run `SUCCEEDED`。旧 Checkpoint、旧批准与既有未知效果路径的既有重启测试全部通过。

## 安全投影 canary

- SSE 事件流、控制面事件页、CLI events 统一经 `public_event`：`approval.requested.review` 只保留 outcome/reviewer/version/reviewed_at；review 内部事实（evidence、review_record）不进入对外事件；旧事件重放同样剥离理由。
- 审批详情接口继续经 `approval_projection` 返回可解释理由，已有 HTTP 审批往返测试覆盖。
- 前端审批面板删除事件正文回退，理由只来自详情接口；`pnpm test` 574 项通过。

## 门禁

| 命令 | 结果 |
|---|---|
| `cd backend; Get-Location; uv sync --locked; uv run --locked python -c "import sys; print(sys.executable)"` | PASS；Resolved 55 / Checked 52；解释器 `backend\.venv\Scripts\python.exe` |
| `uv run --locked python -m ruff check <P3 改动文件>` | exit 0，All checks passed |
| `uv run --locked python -m ruff format --check <P3 改动文件>` | 修复 2 个文件后 exit 0 |
| `uv run --locked python -m mypy src/harness_core src/harness_adapters src/harness_application src/harness_host src/otakuneko_backend` | 仅 1 项既有错误 `src/harness_host/tool_composition.py:119 no-any-return` |
| `uv run --locked python -m pytest tests/harness/security/test_batch02_dispatch.py tests/harness/lifecycle tests/harness/contracts/test_approval_reviewer_contract.py tests/harness/contracts/test_approval_reviewer_identity.py tests/harness/contracts/test_mcp_composition.py tests/harness/integration/test_batch05_restart.py tests/harness/integration/test_p4_api_contract.py tests/harness/integration/test_batch10_fault_matrix.py tests/harness/acceptance/test_batch10_standalone.py tests/backend/integration/test_http_agent_api.py tests/backend/integration/test_http_agent_events.py -q --basetemp .artifacts\pytest-tmp-p3gate3 -p no:cacheprovider` | 161 passed，1 warning |
| `uv run --locked python -m pytest tests/harness/lifecycle tests/harness/security/test_batch02_dispatch.py -q --basetemp .artifacts\pytest-tmp-p3life -p no:cacheprovider` | 67 passed |
| 全量 `pytest tests -q`（移除 `HTTP_PROXY` 等代理变量后） | 2707 passed、29 skipped、1 failed；唯一失败 `tests/backend/integration/test_mcp_server.py::test_streamable_http_auth_acl_directory_and_safe_projection` 与 P3 无关：工作树中在途的 media projection 改动让 `otakuneko_services/media_reads.py` 的 `project_library_query` 读取 `LibraryQueryItem` 尚不存在的 `display_title`/`bangumi_id`，属既有未完成工作，本阶段未改动该路径 |
| `cd frontend; pnpm typecheck` / `pnpm test` | PASS / 56 files、574 tests passed |

全量运行的 11 项 acceptance HTTP 失败在移除本机代理变量（`HTTP_PROXY`/`HTTPS_PROXY`/`ALL_PROXY`/`NO_PROXY` 等，值为 `http://127.0.0.1:7890`）后消失，属环境问题而非回归。

## 风险与遗留

- `ADR-0022` 仍为 Proposed：本次只追加 P3 决策修订，未单方面接受 ADR。
- 全量套件的 1 项失败来自工作树中另一条在途工作（media projection），本阶段未修复以避免改动他人未完成路径；P3 定向门禁与 `tests/harness` 相关面均通过。
- 审计发现 3（`auto` 主模型被强制非流式）留待 P4。
- 评审理由仍以自由文本存在于审批详情接口（按当前授权校验后返回）；事件、SSE、CLI 与重放面已剥离。

## 下一步

P4：恢复 `auto` 主模型流式，验证文本增量早于终结、评审晚于终结与预算提交，移除强制非流式分支。
