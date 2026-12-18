# Harness 安全暂停与恢复契约 v1（P6）

> 依据：[ADR-0030](../adr/ADR-0030-harness-lifecycle-extensions.md) 决策 1/5、[Harness Lifecycle Extension Contract v1](harness-lifecycle-extensions-v1.md) §5。
> 本契约先于 P6 实现提交；后续变更必须显式修订版本。

## 1. 原则

主动暂停是**已鉴权的外部控制命令**，不是 Hook 直接改状态。Hook（`run.pause`）只能返回类型化暂停建议；是否真的暂停、在哪个安全点暂停，由 Runtime 判断并事务提交。暂停与恢复都不能伪造执行进度、不能把效果未知的写入标记为已停止或重派，也不能绕过审批、问答、子 Run、效果核对等既有等待语义。

暂停是独立的类型化等待：状态为 `waiting_pause`，关联暂停命令（或 Hook 建议）标识、原因码和可恢复的 Checkpoint。恢复使用现有 Resume 命令路径，验证命令身份、状态版本和归属后清除暂停等待并继续。

## 2. 暂停命令

`PauseRunCommand`：

| 字段 | 约束 |
|---|---|
| `command_id` | 非空；幂等身份，跨进程重启仍有效 |
| `expected_state_version` | 必须等于提交时的 `RunState.state_version`；不匹配返回版本冲突 |
| `actor` | 由受信 Host 提供；必须通过 Run 归属（admission owner）与执行/用户主体校验 |
| `run_id` | 目标 Run |

语义：

- 同一 `command_id` 以相同规范内容重放时，返回首次记录的 `PauseCommandReceipt.state`，不重复改变 Run。
- 同一 `command_id` 用于不同内容或不同 Run 时返回冲突。
- 暂停请求先持久化幂等 receipt，再向 Runtime 提交暂停意图。Runtime 在内存中记录暂停请求（原因码 `pause_requested`），并在下一个合法安全点提交等待状态。
- 对已处于任一 `waiting_*` 状态的 Run，暂停命令返回当前状态（已处于等待，不追加新的等待边界），不报错、不覆盖既有等待指针。
- 对终态 Run，暂停命令返回终态状态，不写终态之后的事实。
- 对 `running`/`recovering`/`interrupted` 且没有活动执行者的 Run，若当前处于合法安全点，Runtime 直接提交暂停等待；若已有在途工作，命令返回当前状态由客户端轮询（暂停请求保持在 receipt 中，Runtime 恢复执行时按安全点处理）。

## 3. 合法安全点

只有在**没有在途工作**时才能提交暂停等待：

- `RunState.current_step_id is None`，且不存在已开始未结束的 Journal Step；
- 没有 `pending_invocation_ref` / `pending_approval_ref` / `pending_question_ref` / `pending_child_intent_ref`；
- 预算没有未结算的 `reserved_model_calls` / `reserved_tool_calls`；
- 流式模型调用已终结（`model_stream_status` 不是 `open`），已提交的提案保持在 Checkpoint/Loop 状态，等待恢复后按既有流式派发规则处理。

Runtime 在操作边界检查暂停意图：一次模型调用或工具派发完成并提交事实之后、下一次模型/工具/审批派发之前。**不会**在模型传输、工具执行或审批等待中中断；在途工作先按其领域语义结算。

- 模型调用在途：继续到终结与预算结算提交；`MODEL_COMPLETED` 之后才允许暂停。
- 工具在途：继续到结果提交（或进入效果核对）。效果未知的工具先走 `waiting_reconciliation`，不能因暂停或恢复被标记为已停止或重派。
- 审批 / 问答 / 子 Run / 效果核对等待中：不叠加暂停等待，直接返回既有等待状态。

## 4. `run.pause` Hook

输入是只读的状态快照（Run 标识、状态、状态版本、Run kind、权限模式、预算快照、当前步骤和 pending 指针）；不提供 Runtime、Journal、工具执行或跨 Run 访问。

输出 `PauseSuggestion`：

- `abstain`：不提供建议。
- `pause`：返回安全原因码（匹配 `[a-z][a-z0-9_]{0,63}`）。

多实例按 `(order, extension_id)` 顺序调用；第一个 `pause` 建议胜出并停止后续调用。Hook 超时、异常、坏结果、重入或取消分别记录安全原因码，**一律不产生暂停**。Hook 建议与命令暂停在同一个安全点合并处理：命令优先，其次 Hook。暂停提交时记录扩展 ID/版本与原因码。

## 5. 持久等待边界

提交暂停等待时，同一事务内：

1. 新的 `RunState`：`status=waiting_pause`、`state_version+1`、`pending_pause_ref` 指向暂停命令（命令驱动）或 `hook:<extension_id>`（Hook 驱动），其余 pending 指针为 `None`；
2. Checkpoint 与 `last_durable_sequence` 同步；
3. 追加 `run.paused` 事件（安全 payload：原因码、扩展 ID/版本、命令引用摘要），随 SSE/分页/CLI 安全投影输出。

暂停等待不启动 Step，不改变预算用量。恢复时校验 `pending_pause_ref`、状态版本与暂停命令 receipt，再提交 `recovering` → `running` 并清除暂停指针；恢复事件为 `run.resumed`。重复 Resume 命令按既有 resume receipt 幂等返回。

## 6. 取消与竞争

- 取消优先：`waiting_pause` 的 Run 收到取消时提交 `cancelled`，清除暂停指针并写 Checkpoint。
- 暂停与恢复竞争：暂停请求先于恢复提交则恢复从暂停等待继续；恢复先完成则后续暂停在下一个安全点重新生效。
- 暂停与取消竞争：取消已提交终态后，暂停命令返回终态；暂停等待提交后，取消照常生效。
- 重复暂停命令 / 重复恢复命令均按 receipt 幂等，不产生第二次状态变化。

## 7. 兼容

- 旧 Checkpoint / `RunState` 没有 `pending_pause_ref` 字段时按 `None` 读取；状态版本只升不降。
- 旧 Run 记录不因新增状态而改变终态语义；恢复只按已提交事实推进。
- 未装配 `run.pause` Hook 的 Host 行为不变；暂停命令仍可用。

## 8. Conformance

1. 暂停命令身份、版本冲突、跨 Run 冲突、重复重放。
2. 各等待类型（审批、问答、子 Run、效果核对）下暂停命令返回原等待状态。
3. 在途模型/工具：暂停延后到结算后；未知工具结果进入效果核对。
4. Hook 建议、弃权、超时、异常、坏结果与多实例顺序。
5. 重复恢复、旧 Checkpoint、取消竞争。
6. SSE/分页/CLI 安全投影只含原因码与安全标识，不含敏感正文。
