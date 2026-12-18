# ADR-0023：运行预算的收尾预留与预算耗尽终止语义

- **日期**：2026-11-22
- **状态**：Accepted（已落地，验收结果见 [Run 预算与收尾报告](../reports/Run-Budget-Wrap-Up-2026-11-22.md)）
- **规范**：[Execution Contract §7.11](../../CONTRACTS.md#711-w8-有界继续策略)
- **依据**：[ADR-0001 单 Worker 决策](ADR-0001.md)、[ADR-0014 运行时 Loop 与流式控制](ADR-0014-runtime-loop-streaming-control.md)、[ADR-0019 统一 Runtime](ADR-0019-unified-runtime-task-query-and-context.md)、[Tool Budget 对齐报告](../reports/Tool-Budget-Limit-Alignment-2026-11-21.md)、[工具执行续跑提案](../contracts/tool-execution-continuation-proposal.md)

## 背景

Run 的 Step 预算同时计入模型调用与工具调用。浏览器 Bangumi Agent 的旧配置为 `RunBudget(max_model_calls=12, max_tool_calls=24, max_steps=24)`：由于每次模型调用也消耗一个 Step，`max_tool_calls=24` 实际不可达，先耗尽的必然是 Step。

一次真实 Run 中，第 4 次模型调用批量提出 10 个只读工具提案；Runtime 执行了其中 4 个后 Step 归零，其余 6 个被记为 `REJECTED` / `budget_exhausted`。随后 Loop 仍提出下一轮模型调用，`_call_model` 在构建 Snapshot 之前发现 `remaining_steps <= 0`，直接提交 `FAILED` / `budget_exhausted`。后果是：

1. 模型从未收到那 6 条拒绝结果，也没有机会用已有工具结果生成最终答复；
2. 用户界面同时显示 6 条“工具失败”和笼统的 Run 执行失败，失败原因被 HTTP 安全投影改写为 `run_failed`；
3. “工具额度用完”的观感与实际原因（共享 Step 预算耗尽）不一致，且没有任何预先告知模型预算将尽的信号。

`docs/contracts/tool-execution-continuation-proposal.md` §3 已接受目标语义：额度刚好用完且本轮提案均已执行时，若剩余预算允许调用模型，Run 仍应提交普通 `next_turn` 并允许模型给出最终答复；当硬预算拒绝后无法再调用模型时，Runtime 应先结清已接纳工作，再以 `failed` / `budget_exhausted` 受控停止，且预算阻断分支不再调用模型，并通过安全投影说明受限维度。

## 决策

1. **为最终答复预留一个 Step。** 工具准入前检查剩余预算：当 `remaining_steps <= 1` 或 `remaining_tool_calls <= 0` 时，不再准入新的工具提案；这些提案按“未执行”结算为 `REJECTED`（保留提案/Invocation 关联与预算拒绝原因），不派发 Adapter、不产生外部副作用、不消耗 Step。Runtime 收尾时把最后一个 Step 留给生成最终答复的模型调用。
2. **把权威预算状态告知模型。** 当本次模型调用可能是最后一次有效收尾机会（`remaining_steps <= 2`、`remaining_tool_calls <= 0` 或 `remaining_model_calls <= 1`）时，Runtime 在 `ContextSnapshot` 的系统指令中以 `TRUSTED_INSTRUCTION` 信任标签追加预算余量与“本轮必须收尾、不要发起工具”的要求。该状态只来自 Runtime 账本，不来自用户输入、模型输出、Memory 或工具结果；`ContextSnapshot` 的持久 Schema 与既有 hash 语义不变，审计信息写入 `build_metadata.run_budget`。
3. **硬拒绝后的受控终止。** 若预算拒绝后已不可能再发起模型调用（`remaining_steps <= 0` 或 `remaining_model_calls <= 0`），Runtime 先结清已接纳的工具结果与拒绝处置，再以 `FAILED` / `budget_exhausted` 结束；不再提交一次注定被入口拒绝的模型调用。安全投影必须说明受限维度（`model_calls`、`steps` 或 `tool_calls`），公开投影不暴露内部账本细节。
4. **修正预算形状。** 共享 Step 预算下 `max_tool_calls` 不得等于 `max_steps`；配置必须为模型调用（含收尾调用）保留 Step。浏览器 Profile 调整为 `RunBudget(12, 20, 24)`，使工具维度可达且保留收尾空间；默认 `(8, 16, 16)` 模板不在此 ADR 调整范围内。
5. **区分“未执行”与“失败”。** 因预算未执行的提案在事件与查询投影中保留 `REJECTED` + `budget_exhausted`，客户端据此显示“未执行”，不得渲染为工具执行失败；Run 失败原因通过安全错误码与 `budget_dimension` 传给调用方。

## 适用范围

适用于使用共享 `RunBudget` Step 账本的 v2 Run，包括 Conversation、Task 与 Child Run 的流式和非流式工具派发、审批前派发与恢复路径。v1 Run 与其恢复/重放语义不变；不改变 Journal 表结构、工具 Invocation/idempotency 规则、审批规则或未知副作用核对规则。

预算通知只描述 Runtime 账本，不授予任何权限，也不构成对模型输出的信任提升。预算耗尽仍是受控失败，不承诺已生成最终答复，也不承诺 exactly-once。

## 验收

- 流式与非流式路径：剩余 Step 为 1 或工具额度为 0 时，新提案全部结算为 `REJECTED` 且不调用工具 Adapter；随后模型收到含 `final_answer_reserved` 的受信预算提示并给出最终答复，Run 以 `SUCCEEDED` 结束。
- 预算耗尽且模型仍提出工具提案时，Run 以 `FAILED` / `budget_exhausted` 结束，不产生额外的模型调用，已接纳工具结果与拒绝处置均已提交。
- HTTP 状态投影对 `budget_exhausted` 不再改写为 `run_failed`，并按剩余额度输出 `budget_dimension`；前端把对应提案显示为“未执行”，并展示预算耗尽原因。
- 既有拒绝-续跑回归（`max_tool_calls=2` 的 3 提案场景）保持通过；浏览器 Profile 断言更新为 `(12, 20, 24)`。
- 验收使用 Scripted Fake Model、Fake Tool 和离线测试；不调用收费模型、生产数据库或网络写接口。实施与测试结果以对应的 `docs/reports/` 报告为准。
