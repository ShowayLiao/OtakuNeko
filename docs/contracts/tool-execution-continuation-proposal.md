# 工具执行、续跑与预算契约提案

2026-11-21 · 提案，供评审。2026-11-22 更新：§3 的运行语义已落地为 [ADR-0023](../adr/ADR-0023-budget-wrap-up-reservation-and-termination.md) 与 [Execution Contract §7.11](../../CONTRACTS.md#711-w8-有界继续策略)：收尾预留一个 Step、末轮受信预算提示、硬拒后结清并以 `failed / budget_exhausted` 直接终止、安全投影 `budget_dimension`；浏览器 Profile 相应调整为 `RunBudget(12, 20, 24)`。

**模型提出工具调用，Runtime 在剩余 Run 预算内通过调度器执行。上轮结果结算后，只要 Run 允许再次调用模型，Loop 就继续同一个 Run，由模型根据结果决定补查或回答。**

适用于 Conversation、Task 和 Child Run 经统一 Executor 进入 Harness 的所有能力。以 [Execution Contract §1.1–1.6、§7.2–7.4、§7.8–7.11、§8.7](../../CONTRACTS.md)、[架构基线](../../ARCHITECTURE.md)、[ADR-0001](../adr/ADR-0001.md)和[迁移入口](../migration/MIGRATION.md)为基础。

## 1. 调度与准入

| 约束 | 作用域 | 到达限制时 |
| --- | --- | --- |
| 执行并发与资源互斥 | 同一 Runtime 实例及可信调度作用域 | 已接纳的调用排队，槽位释放后继续；沿用 §7.9 的共享读、独占与队列规则。 |
| 模型响应的提案数量及载荷边界 | 单次模型调用 | 沿用 Provider Adapter 的有界解析及协议错误；已派发调用仍须结算。 |
| 硬预算与 deadline | 整个 Run，父子按 §8.7 分配 | 停止接纳耗尽维度对应的新操作，已启动工具按实际结果结算。后续模型轮次、恢复和委派沿用同一账本。 |

- Runtime 按稳定提案顺序准入，并依次执行 Registry、参数校验、Policy、必要 Approval，持久化 Invocation Intent 和预算预留后再调度。所有启动的尝试都计入工具调用和 Step 预算，包括失败与超时。预算拒绝不派发、不计工具调用。排队期间取消时释放未执行的工具调用预留，已接纳 Step 按 §7.9 计数。
- Runtime 使用可信 Profile 与 Host 限制裁决有效预算。保留 `max_tool_calls` 的硬上限和现有字段。通用交互 Profile 若无独立的工具配额需求，建议将该字段设为该 Profile 的 `max_steps`，让模型调用、工具调用共同受 Step、deadline 等已有边界约束。浏览器 Profile 的固定 8 次总额按此调整。显式配置的工具硬配额继续生效。
- 一批合法提案超过可用硬额度时，Runtime 为未能接纳的提案提交与原提案关联的 `rejected / budget_exhausted` 处置。它必须区分已用额度与在途预留。若预算不足仅由可能释放的预留引起，先等相关预留结算，再判断能否接纳。调度容量不足只表现为等待。

## 2. 一轮结算后自动推进

1. 当前模型调用成功关闭并确认提案集合后，Runtime 等待每个提案都有已提交的结果或拒绝。待审批和未知副作用进入既有等待流程。工具可以乱序完成，下一次 Snapshot 按原始提案顺序配对结果。
2. Context Engine 将已提交的安全 Observation 送回模型，包括成功、已知失败、超时、拒绝及可公开的错误码和重试提示。Runtime 按 §7.11 为新的 `model_call_id` 检查并预留模型调用所需预算。一次工具失败、一次输出为空或一批工具全部失败，只要具备继续条件，都进入此路径。
3. 模型可基于成功证据回答，或发出新提案补查缺口。新的合法提案走完整准入链。对同一 Invocation 的执行级重试沿用 §7.3 的分类、尝试计数和预算；未知写入用原 Invocation 核对，禁止换键重投。模型输出不得给自己续预算、延长 deadline 或绕过核对及审批。

## 3. 硬限制与交付

- 工具额度刚好用完，且本轮提案均已执行时，如果剩余预算允许调用模型，Runtime 仍提交普通 `next_turn`，并在 Snapshot 提供工具预算已满的受信状态。正常的最终答复可以照常提交。若模型仍请求工具，Runtime 按下条记录实际阻断。
- 当已无可释放的预留且有效工具提案因硬预算被拒，或模型调用预算不足以进入下一轮时，Runtime 先结清已接纳工作。若存在待审批或未知副作用，按相应等待规则处理。结清后以现有 `RunResult` 的 `failed / budget_exhausted` 完成受控停止，并通过安全投影说明受限维度。预算阻断分支不再调用模型。deadline 和取消走各自既有语义。
- HTTP、SSE 和界面依据 Runtime 的已提交状态展示终止原因。仍获授权的已提交结果可通过既有结果查询或安全投影呈现。预算阻断时，界面表明任务未完成及已得到的部分结果，不生成成功 `FinalAnswer`。原始 Provider payload、工具私有信息及 reasoning 不进入公开投影。

## 4. 接受与验收

本提案涉及运行终态的语义变更。接受时按 [Contract §6](../../CONTRACTS.md#6-contract-change-process) 补 ADR 及新版契约，更新 fixtures 与 HTTP、SSE、界面消费者约定。新语义按版本启用，历史 Run 与旧版 Checkpoint 按原版本读取和恢复。首批实现复用 Runtime、Loop、Scheduler 和 Journal，随后调整浏览器 Profile。

- 使用 Scripted Fake Model/Fake Tool 模拟首批 8 个只读调用、并发为 4、其中 3 个失败。验证全部结果配对进入第二轮，模型只提交 3 个补查，最终成功；全批失败但有余量时同样进入下一轮。
- 区分执行槽满、预算预留尚未结算与硬预算实际不足。覆盖排队取消释放预留、最后一个额度用完后正常调用模型收尾，以及后续提案被硬配额拒绝后以明确原因终止。
- 验证早派发与整响应两条路径、乱序完成、拒绝处置不派发、模型预算耗尽、重启恢复不重置预算，以及未知副作用仍按原 Invocation 核对。各路径的状态查询和 SSE 必须与 Journal 证据一致。
