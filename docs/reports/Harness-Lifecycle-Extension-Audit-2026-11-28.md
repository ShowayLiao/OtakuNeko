# Harness 生命周期扩展审计与设计提案

2026-11-28 · P0 审计记录与待评审设计。本次范围覆盖当前工作树中的 Core、Host 装配和应用事件。权限模式、自动审批和交互包含在途修改。审计记录描述本次读到并验证的行为，权限模式 [ADR-0022](../adr/ADR-0022-run-permission-modes.md) 仍标为 Proposed。

适用基线为 [ARCHITECTURE.md](../../ARCHITECTURE.md)、[CONTRACTS.md](../../CONTRACTS.md)、[ADR-0001](../adr/ADR-0001.md) 和 [MIGRATION.md](../migration/MIGRATION.md)。重建批次沿用 [Batch01–16 计划](../superpowers/plans/2026-10-28-harness-rebuild-batch01-16.md) 的入口。本轮为独立设计审计。

## 审计结论

本报告保留 P0 的审计证据和当时的设计建议。后续范围以 [P1 生命周期提案](Harness-Lifecycle-Extension-P1.md) 和 [ADR-0030](../adr/ADR-0030-harness-lifecycle-extensions.md) 为准。

扩展架构可行。当前最大收益来自明确**哪些输入允许影响下一次 Runtime 转换，以及这种影响如何持久化**。规模最小的试点是复用现有 `ApprovalReviewer`，补齐它的失败、预算、恢复和观测合同。上下文来源和终态通知已经有可用扩展入口。

| 领域 | 现有执行和所有权 | 改造判断 |
|---|---|---|
| Run / Loop / Journal | Loop 产生类型化意图。Runtime 校验转换，提交状态版本、事件、Checkpoint 和相关执行记录。 | 保留 Runtime 提交权和 Loop 的确定性。按明确的执行边界引入策略，避免在 `_advance` 挂全局回调。 [Loop 意图](../../backend/src/harness_core/loop/intents.py#L61) · [Runtime 提交](../../backend/src/harness_core/runtime/engine.py#L8591) |
| Permission / Approval | `ToolExecutor` 做 Registry、参数和 Policy 校验。Runtime 按 Run 模式路由。已有 `ApprovalReviewer` 和只读 `ApprovalPreviewProvider`。执行前复验批准证据和当前授权，业务服务检查资源权限和独立确认。 | 先提取 Reviewer 的编排，复用模式和安全校验。允许条件、审批绑定和一次性业务确认继续由各自的 owner 验证。 [Executor](../../backend/src/harness_core/tools/executor.py#L113) · [Reviewer Port](../../backend/src/harness_core/ports/approval_reviewer.py#L14) · [派发前证据验证](../../backend/src/harness_core/runtime/engine.py#L6787) · [业务确认](../../backend/src/otakuneko_services/media_merge.py#L993) |
| Context / Memory | 浏览器 Host 注入 `ContextProvider`。Runtime 从可信身份与 Profile 派生请求，校验来源、时效和可见范围。ContextBuilder 已保存 `included_refs`、`excluded_refs`，并管理裁剪、来源版本和预算。 | 新来源扩展 `ContextProvider`。在最终 Snapshot 构造处派生选入和排除计数；受控详情可按来源引用回读。Provider 返回的候选与 Builder 排除应保留各自的含义。 [上下文读取](../../backend/src/harness_core/runtime/engine.py#L5299) · [Snapshot 构造](../../backend/src/harness_core/context/builder.py#L231) |
| 等待 / 取消 / 恢复 | 审批、提问、核对、Child Run 有各自的状态、关联对象和恢复条件。已有 `suspend()` 处理无执行者的中断恢复场景。 | 共用逻辑优先提取到 Runtime 的提交和 ownership 层。主动暂停另定正在执行的模型和工具如何到达安全点，以及不同恢复命令的权限。 [等待状态](../../backend/src/harness_core/contracts/execution.py#L103) · [suspend](../../backend/src/harness_core/runtime/engine.py#L972) |
| 预算 / 压缩 / 完成 | Runtime 负责预算记账和终态提交。ContextBuilder 有预算评估，压缩已有独立事件。Runtime 在终态验证 Profile 输出，并检查流式提案是否结算。 | 预算与压缩沿用现有类型化机制。完成扩展若要再次调模型，单独评审 Loop 意图、续跑次数和预算。任意追加预算与 Stop Hook 留待独立契约。 [预算账本](../../backend/src/harness_core/runtime/budget.py#L21) · [终态检查](../../backend/src/harness_core/runtime/engine.py#L8366) · [ADR-0014 暂缓项](../adr/ADR-0014-runtime-loop-streaming-control.md#L83) |
| 观测 / 通知 | 有单 Run Journal 事件、短时文本增量、应用级状态 Outbox 和安全 Trace。SQLite 在 Run 状态事务中写入相应的应用事件。 | 按用途消费已有流。Run 详情读单 Run 事件，通知读应用级 Outbox，低延迟文本增量供实时预览。观察者运行在提交边界之外。 [单 Run SSE](../../backend/src/otakuneko_backend/agent_http_api.py#L913) · [Outbox](../../backend/src/harness_adapters/state/sqlite.py#L1125) · [安全 Trace](../../backend/src/harness_core/observability/projection.py#L43) |

## 需要在首批契约处理的发现

1. **自动审批有一次未持久化的 Reviewer 调用窗口。** Reviewer 返回成功后，其证据随工具意图提交。SQLite 探针在这次提交前注入中断。中断前 Reviewer 已调用一次、工具未调用，持久预算只计主模型。重启后 Reviewer 被调用第二次，工具共执行一次，终态预算计三次模型调用，实际合计四次。现有测试验证了主模型决策已提交后的恢复和最终证据绑定；这次探针覆盖 Reviewer 已返回但工具意图尚未落盘的区间。 [调用与记账](../../backend/src/harness_core/runtime/engine.py#L7719) · [意图提交](../../backend/src/harness_core/runtime/engine.py#L7977) · [既有恢复测试](../../backend/tests/harness/integration/test_batch05_restart.py#L312)
2. **Reviewer 的自由文本进入了默认审批事件。** Fake Reviewer 返回合成标记后，`approval.requested.payload.review.reason` 保留了原文本。现有长度检查可限制大小。生产 Reviewer 会解析模型输出的理由，这条路径可把模型复述的内容带进订阅流。新增的观测字段应使用固定原因码，并在首批审查现有字段的兼容迁移。 [模型 Reviewer](../../backend/src/harness_adapters/model/approval_reviewer.py#L89) · [审批投影](../../backend/src/harness_core/events/projector.py#L40)
3. **审批模式当前影响整次 Run 的模型传输。** RunBudget v2 同时只支持一个模型调用预留。Runtime 因此在 `auto` 强制主模型走 `infer`。双入口 Fake 模型验证了 `manual` 用 `stream_control` 并等待人工审批，`auto` 则两轮均走 `infer`，Reviewer 一次、工具一次。首批设计以此行为为基线。恢复 `auto` 下的主模型流式输出，需要把审批提案延到主模型结算后，并单独验证提前派发、流失败、取消与预算。 [Runtime 传输选择](../../backend/src/harness_core/runtime/engine.py#L5531) · [单调用预留](../../backend/src/harness_core/runtime/budget.py#L48)

## 设计方案

| 方案 | 取舍 |
|---|---|
| **现有 Port ＋一个审批生命周期试点（推荐）** | 能落实有证据的恢复和隐私问题，并观察第二个扩展是否真的需要共享机制。短期每个领域保留自己的类型。 |
| 先建统一 Hook Registry / Dispatcher / Reducer | 注册体验统一，前提是能同时冻结多类执行策略的排序、失败、取消和恢复含义。审批、暂停与完成当前具有不同的状态机要求。 |
| 先只做 Observer | 可以最快为 Inspector 提供数据，对决策型扩展和审批恢复的收益较小。 |

### 首批扩展边界

可信 Host 在装配时注入 Reviewer 等各领域接口。每个接口接收最小类型化输入，返回对应领域的结果。首版沿用 `approve | escalate`。后续如果出现具体的权限收紧需求，可独立设计只返回 `abstain | deny | require_approval` 的入口，明确它是否为强制策略、异常处理和合并顺序。

Runtime 按当前调用的身份、能力、参数摘要、策略版本、取消、deadline 和预算做最终校验。批准属于指定 Run 和 invocation。Host 侧业务扩展通过已授权的服务或任务入口发起副作用。插件描述符、动态发现、脚本、通用参数变换、通用 Reducer 等能力由具体消费者触发设计。

### 审批生命周期和恢复

| 持久边界 | 建议语义 |
|---|---|
| 尚未提交 Reviewer 开始记录 | Runtime 在启动 Reviewer 前先提交稳定的 review ID、调用绑定和预算预留。没有开始记录时可按当前授权发起新评审。 |
| 已开始，未提交评审结果 | 重启按模型结果未知结算保守估计。Run 仍合法且有执行预算时转人工审批。取消、deadline 和预算耗尽沿用各自终态。 |
| 评审结果已提交，尚无工具意图 | 恢复时复用有效证据、重新校验当前权限和绑定，再由 Runtime 决定是否提交工具意图。 |
| 已提交工具意图，结果缺失 | 沿用现有恢复语义。可能已派发的写工具进入效果核对。 |
| 已提交工具结果或 Run 终态 | 消费已提交事实。需要发通知或安排任务的 Host 消费者，以事件 ID 去重，按已有可信入口提交请求。 |

候选的安全观测字段为 review ID、Run ID、invocation ID、Reviewer ID 与版本、耗时、结果码、是否采纳和拒绝原因码。具体哪些字段进入 Run 事件、哪些只用于受权诊断，在 ADR 中冻结。观察者失败应隔离。涉及正文的用户审批预览走现有授权读取，并遵守来源权限、撤销和脱敏。

### 设计冻结和验收

1. 形成 Lifecycle ADR 草案，明确 Host 装配、领域 Port、Runtime 提交权和提交后观测的依赖关系。同步提出 ADR-0022 与 Execution / Event Contract 修订，覆盖审批开始与结果的持久化边界、恢复时的人工升级行为、可公开字段和旧记录的兼容读法。实现计划以批准后的契约为输入。
2. 首批试点采用一个 Fake Reviewer、一个合成工具和一个只读事件消费者。验收覆盖正常批准、异常和超时、策略变更、撤销、重复消费、并发 Run 隔离，以及上表中的崩溃窗口。
3. 基线沿用当前 Run 传输选择。若 `auto` 下的实时主模型输出已成为产品要求，再为延迟审批独立安排实施批次。
4. 冻结前确认未知评审的去向、默认审批流可见的原因字段、首个只读消费者的数据源。建议分别采用转人工、固定原因码和现有 Journal 事件投影。随后根据实际试点需求确定 Context、Pause、Completion 和 Run Inspector 的各自计划。

## 本轮验证

工作目录为 `backend/`。受限沙盒无法切换到该目录，经授权在非沙盒复跑。解释器实际路径为 `backend/.venv/Scripts/python.exe`。只使用 Fake 模型、Fake 工具和临时 Journal。

| 检查 | 实际结果 |
|---|---|
| `uv sync --locked` | PASS，退出码 0。解析 55 个包，检查 52 个包。 |
| `uv run --locked python -c` 检查解释器 | PASS，退出码 0。路径位于 `backend/.venv`。 |
| 架构、权限、Context、预算、恢复及应用事件定向 pytest | PASS，退出码 0。119 项通过，1 条 Starlette 测试依赖弃用警告。 |
| 双入口 Fake 流式对照探针，使用 `uv run --locked python -` | PASS，退出码 0。断言确认 `manual` 和 `auto` 走各自入口。 |
| SQLite 崩溃窗口与审批理由合成标记探针，分别使用 `uv run --locked python -` | PASS，均退出码 0。断言复现本报告所列两项行为。探针结果代表复现成功。 |
| 完整 Batch 门禁、真实 Provider、UI | NOT RUN。本轮验收对象为审计与设计。 |

定向 pytest 命令使用 PowerShell 变量 `$testTemp`，其值为 `backend/.artifacts` 下的本轮唯一测试目录。

```powershell
uv run --locked python -m pytest tests/harness/architecture tests/harness/security/test_batch02_dispatch.py tests/harness/security/test_core_v2_observation_privacy.py tests/harness/security/test_context_revocation.py tests/harness/contracts/test_permission_mode_contract.py tests/harness/contracts/test_approval_reviewer_contract.py tests/harness/contracts/test_context_provider.py tests/harness/integration/test_context_baseline.py tests/harness/integration/test_batch05_restart.py tests/harness/integration/test_core_v2_inflight_restart.py tests/harness/integration/test_core_v2_budget_restart.py tests/harness/integration/test_ask_user.py tests/harness/integration/test_child_run_recovery.py tests/harness/integration/test_application_events.py tests/harness/integration/test_application_events_service.py tests/backend/integration/test_agent_permission_modes.py -q -p no:cacheprovider --basetemp $testTemp
```
