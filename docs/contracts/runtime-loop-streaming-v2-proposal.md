# Runtime / Loop 流式执行 Contract v2（W0 基础语义已接受）

- **日期：** 2026-11-04
- **状态：** W0A–W9 语义已进入[有效 Contract §7](../../CONTRACTS.md)；各批次实现状态分别记录。
- **决策依据：** [ADR-0014](../adr/ADR-0014-runtime-loop-streaming-control.md)，W0–W9 已接受。

本文列出实施前必须冻结的内部契约与验收条件。字段名是拟议形状；接受 ADR、确定持久化版本并更新 fixtures 前，调用者不得按本文假定现有 Runtime 支持流中派发。

本文记录分批接受的内部契约。W0A–W9 已接受并写入有效 Contract；现有 v1 fixtures 与代码继续定义未迁移 Run 的行为。W4 冻结内部受控流与公开安全投影分离、Chat Completions 等到完整响应再确认工具提案。W5 增量允许具备逐块最终性证据的 Provider 在 `ModelCompleted` 前派发；不支持该证据的 Provider 仍等待完整成功响应。W6 按服务端可信资源作用域在单 Worker 内共享有界 FIFO 调度器。W7 复用既有 Registry、Executor、Port 接入面并冻结其版本、授权、审批、幂等、核对及下游 ACL 消费规则。W9 摘要与搜索边界见有效 Contract §7.12 和下方决议。

## 1. 模型流与完整提案

内部受控事实与公开 `ModelStreamEvent` 分离：Runtime 使用不可序列化的 `stream_control()` 类型事实，普通调用者使用 `stream()` 安全投影。公开流只输出安全文本增量、完成摘要和安全失败码，不以其分块作为执行指令。W4 接受的事实包括 `ModelStreamOpened`、`ProviderToolBlockFinalityUnsupported`、`ModelTextDelta`、`ModelToolCallChunk`、`ModelToolCallBlockClosed`、`ToolProposalReady`、`ModelCompleted` 与 `ModelStreamFailed`。其中 `ModelCompleted` 携带完整归一化 `ModelResponse`，不得由文本增量或普通迭代结束推断。

| 事件 | 必要关联与语义 |
|---|---|
| `ToolProposalReady` | `model_call_id`, 从零开始的 `proposal_index`, Provider tool ID（若有）, 完整 capability/action、规范参数及 digest，Provider 已确认该块封闭且不可变 |
| `ModelCompleted` | `model_call_id`, 完整归一化 `ModelResponse`、全部提案索引；表示模型决策已归一化且不会再有新提案 |
| `ModelStreamFailed` | `model_call_id`, 安全错误类别、已确认的提案集合；表示停止接纳新提案，不撤销已派发 Invocation |

- Adapter 必须按 Provider 的实际块终止信号确认最终性；暂时闭合的 JSON、工具名或请求结束前可能修改的字段均不构成 `ToolProposalReady`。不支持逐块终止的 Provider 只在完整响应后发布就绪提案。
- 同一 `(model_call_id, proposal_index)` 的重复事件若 digest 相同，只能复用同一关联；digest 不同必须拒绝第二次派发，记录协议冲突并按已发生效果处理。Provider tool ID 缺失不影响内部稳定关联。
- 一旦发布就绪提案，最终 `final` 处置不能与同一调用内已接纳提案相矛盾；冲突是 `model_protocol_conflict`，不能以最终文本抹除工具事实。`ModelDecision=invoke|final` 与文本 delta 非终态已由 W0 冻结；已部署 v1 Run 继续遵循其整响应实现。
- Gateway 只解析和归一化，不运行工具或授予权限。Runtime 收到就绪提案后仍须执行 Registry、Schema、Policy、必要 Approval、持久 Invocation Intent、统一 Executor 的完整链。
- Chat Completions 没有逐工具块封闭事实，必须在 `[DONE]` 和 `finish_reason` 到达并完成整个响应校验后才发出 `ToolProposalReady`，同时通过 `ProviderToolBlockFinalityUnsupported` 明确报告限制。W4 Runtime 校验提案集合与 `ModelCompleted.response.decision` 一致；W5 增量只允许有逐块封闭证据的 Provider 提前派发，Chat Completions 仍等待完整成功响应。
- 公开 `ModelStreamEvent` 只接受固定安全字段；旧版 `tool_proposal_delta` 与 `proposal_json_chunk` 不再构造或解码。Reasoning、凭据和原始 Provider payload 始终只可留在受控 Adapter 边界，不能进入公开流。
- W4 每个及累计 Provider data frame 最多 1 MiB，每次响应最多 4096 个 data frame 和 64 个工具提案；单个公开文本增量最多 4 KiB UTF-8，进度订阅队列最多 32 项，满时丢弃最旧的待发送增量。以上限制共同保证内部缓冲和安全公开 payload 有界。
- `ModelStreamFailed.error_code` 只接受 Core 的安全归一化类别或 `provider_http_400`–`provider_http_599`，不能用 Provider 自由文本或响应片段。

## 2. Loop 的输入与输出

Loop 消费有类型且已接纳的事实：模型调用已启动、提案已就绪、Invocation 已提交、结果已提交、模型已完成/失败，以及受控恢复计数。它返回 `CallModel`、`InvokeTool`、`WaitForInFlight`、`Finish`、`Fail` 或版本化恢复意图；这些只表示下一步建议，不产生权威状态。

- `WaitForInFlight` 表示本轮还有模型流、已接纳提案、工具结果或审批待结算；它不能被解释为 `Finish`。
- `CallModel` 的前置条件：上一模型调用有成功的 `ModelCompleted` 终止事实，所有需要反馈的提案都有已提交结果或明确拒绝处置，且没有待审批/待核对阻断；新 `ContextSnapshot` 只能在此前置条件成立后建立。
- 成功推进还须 `ModelCompleted` 证明提案集合封闭，每个已就绪提案有已提交结果或明确拒绝处置，且无待审批、未知副作用、取消/deadline/预算阻断。`ModelStreamFailed` 只关闭接纳通道，不等于成功完成；有待核对结果时 `WaitForInFlight` 或受控阻断，不能 `Finish`。
- 结果可乱序完成，Loop 与 Context 以稳定的模型调用及提案顺序重建反馈。原生 Provider tool 消息必须配对；不可生成无对应调用的结果消息。
- 输出截断、上下文溢出、摘要恢复等 continue 原因须分别有触发条件、计数上限和失败结果。`stop_hook_blocking`、任务提醒及 `/goal` 不属于本版。当前 `length/content_filter/unknown` 不覆盖 normalized decision 的规则保持有效，直到相应 Contract 被接受并替换。

## 3. Runtime、Journal 与恢复

Runtime 独占 RunState 转换及 Journal 提交。模型流任务与工具任务可以并行做 I/O，只有 Runtime 协调路径能接纳事实、预留预算并串行提交。每个工具在执行前必须有稳定 Invocation ID、规范参数 digest、幂等键和已提交的 Intent；同一工作区多 Run 共用调度作用域，但本版不宣称多 Worker 协调。

`AcceptFact` 以 `(run_id, fact_id)` 唯一接纳并持久化归一化事实。Loop 仅对已接纳事实纯计算候选；Runtime 对 `CommitTransition` 执行版本 CAS，并在**同一 Journal 事务**提交 LoopState、已消费事实游标、对应的 Step/ModelCall/Invocation 预留或 Intent 与 durable event。提交失败不替换内存控制状态、不派发新 I/O；已接纳未消费事实可重算。`Finish` 候选必须由同一终态事务提交 RunState、RunResult、适用 FinalAnswer、Checkpoint、最终游标与事件，失败后 Run 仍非终态。`CommitTransition` 成功但派发确认缺失，不能作为写操作未发生的证明，按原 Invocation 的核对语义恢复。

- Checkpoint 新版本须能表示在途 `model_call_id`、按提案序号关联的多个 Invocation/Approval 引用、结果状态、预算预留与继续计数。旧单一 pending 引用不能被当成并发恢复证据；未知主版本拒绝恢复，不丢弃已提交 Invocation。
- `ModelStreamFailed` 后停止新派发；已启动工具继续结算或受控取消，写效果不明先进入 `waiting_reconciliation`。所有相关事实落定前，Run 不得提交 `succeeded`。是否发起新的模型调用由版本化恢复策略、剩余预算和明确的历史关联决定，不能重投已执行工具。
- 已就绪提案必须保留稳定的已提交处置；审批请求/决定持久绑定提案或 Invocation、规范参数摘要、资源与权限范围，派发前重验身份、资源版本、授权和 deadline。模型流失败、取消或终态后迟到的工具回执仍关联原 Invocation 结算/核对，不重新触发 Loop 成功路径。业务 Local Merge 的版本绑定确认与 Harness Approval 分别执行。
- 取消、deadline 或客户端断连不改变既有外部效果。公开安全投影断连不等于取消模型调用或 Run；Runtime 的显式取消/deadline 才中止模型流。取消时已提交而结果缺失的写 Invocation 按现有 unknown 规则处理。
- 公开 SSE/Event/Trace 只呈现安全进度；内部参数、原始 Provider payload 和 reasoning 不进入默认公开投影。内部事件队列须有界，并允许关键执行事实持续被处理。

## 4. ToolResult 与 Observation 的一致投影

`ToolResult` 是调用结果事实；`Observation` 是它的模型可见、始终不可信的反馈视图，不是第二份权威结果。W2 已按 [CONTRACTS.md §7.4](../../CONTRACTS.md#74-observation-与预算账本) 冻结并由 Batch204 实现以下顺序：

```text
Executor 原始结果（短暂受控）
  → 统一 Schema/大小校验与版本化可见投影
  → Journal 原子提交投影后的 ToolResult / Invocation Result / Checkpoint
  → 按已提交内容构造 Observation，交给 Loop / Context
  → 下一次模型调用的不可变 ContextSnapshot
```

- Executor 先验证原始输出的 capability `output_schema` 和大小上限，再由 Runtime 递归移除大小写不敏感的敏感键名字段；投影不截断、不扫描普通文本，投影后仍受 `MAX_TOOL_OUTPUT_BYTES` 限制，但不要求满足可能因敏感键移除而失配的原始 Schema。
- 新结果以 `output_projection_version=observation-projection-v2` 标记；`output_digest` 覆盖投影后的输出。`observation_digest` 使用 `canonical-json-v1` 覆盖完整安全 Observation（版本、调用/能力/动作关联、状态、模型可见内容、输出摘要和错误码），排除自身。
- 同一 Invocation 在未重启与重启恢复后生成的 Observation 必须一致；提交失败时，不得把未持久化 Observation 当作已完成结果继续调用模型。无版本标记的旧 Journal 结果沿用 v1 输出投影和摘要，不由新规则重算。
- 按键名移除不能保证清除自然语言中的秘密，不能将其描述为通用秘密检测。
- `unknown_outcome` 是 Runtime 核对状态，不作为普通失败 Observation 让模型自行重试。被 Policy 拒绝且未执行的提案可产生已关联的拒绝反馈，不计入实际工具调用。

## 5. 预算与并发调度

| 预算 | 拟议语义 |
|---|---|
| 调用/Step/deadline | 现有硬限制继续生效；预留、结算和重启恢复不能重置累计值 |
| Token 准入 | 按每次模型请求的输入估算及输出预留，持久累计已结算量与在途预留；续写、摘要与恢复均占用同一 Run 预算 |
| Provider usage | 实报分别累计；缺失保留 `unknown`，可用预留量保守限制后续准入，不伪装成真实消耗或已证明的实际 token 硬上限 |

W6 已接受 `effect_class`（读/写/外部副作用）与 `concurrency_class`（序列/并发安全）分开判断：只有可信定义同时声明 `READ + PARALLEL_SAFE` 时才可共享；W6 不增加按模型参数计算的并发分类器。每个 Runtime 装配实例持有一个进程内 FIFO 读写调度器，同可信作用域连续读可共享，独占请求阻止之后的读越过；所有作用域共用最多 4 个活动执行槽。服务端提供的 `ExecutionContext.scheduler_scope_key` 与可信 tenant 组成锁键，未提供时使用与所有作用域互斥的全局独占请求。审批等待不占锁；派发前由统一 Executor 复验授权。调度器只保证本进程内顺序，不代替资源 ACL、外部幂等、跨进程 fencing 或原生文件写前检查。

## W5 决策（已接受）

1. 仅逐块封闭且完整校验的提案可以在模型流结束前派发；缺少逐块最终性信号的 Provider 等待完整成功响应。
2. W5 初始采用单 Run 单工具在途；W6 §5 决议覆盖该并发限制，允许多个已提交 Intent 的任务按可信调度定义并发。提案仍按序号提交 Intent；工具完成与模型完成允许任意先后，但所有必要结果及审批/核对处置明确前不得请求下一轮模型或成功结束。
3. Runtime 持久化稳定提案、Invocation Intent、结果和 checkpoint 游标后再派发；Loop 不接触 I/O。恢复依据已提交游标区分尚未派发与可能已派发操作。
4. 缺失结果的已提交写 Intent 进入 reconciliation；仅合同允许的只读重试可以自动重试。该规则不提供 exactly-once 保证。
5. W5 实施映射为 Batch207；具体验收以 [报告](../reports/CoreV2-W5-Batch207.md) 为准。W6–W9 的新增语义另行冻结。

## W6 决策（已接受）

1. 每个 `AgentRuntime` 装配实例共享一个进程内 `ToolScheduler`，全局最多 4 个工具在运行。调度器不拥有 Run/Loop 状态，不写 Journal 或事件。
2. `ExecutionContext.scheduler_scope_key` 由服务端生成并仅用于调度。有效作用域为 `(tenant_id, scheduler_scope_key)`；键缺失时使用与所有作用域互斥的全局独占请求。
3. `effect_class` 与 `concurrency_class` 分别决定执行副作用语义与共享资格；仅 `READ + PARALLEL_SAFE` 共享，其余调用独占。并发分类来自受信 Capability 定义，W6 不解析模型参数来授予共享资格。
4. 每作用域 FIFO 读写队列允许连续共享读并行；排队独占请求阻止后续读越过。租约授予后统一 Executor 复验权限；审批等待不占队列锁。取消移除尚未派发的请求，已开始调用继续由 Runtime 结算，未知写结果进入核对。
5. Runtime 串行提交乱序结果，Loop 和下一 Snapshot 按原提案顺序消费。Runtime 发起的结果核对查询也使用原 Invocation 的可信 Capability/Context 获取同一调度租约；同一 Run 的多个未知结果逐项核对，`pending_invocation_ref` 依提案顺序推进。调度队列不持久化；跨进程互斥、接管与 exactly-once 不在承诺范围。
6. W6 实施映射为 Batch208；验收以 [报告](../reports/CoreV2-W6-Batch208.md) 为准。W7 合同与实现映射为 Batch209；验收以 [报告](../reports/CoreV2-W7-Batch209.md) 为准。W8 Contract 已接受并映射为 Batch210；实现与验收以 [报告](../reports/CoreV2-W8-Batch210.md) 为准。W9 Contract 与实现映射为 Batch211；验收以 [报告](../reports/CoreV2-W9-Batch211.md) 为准。


### W6 Recovery and Budget Addendum

- Checkpoint 2.2 stores the optional trusted `scheduler_scope_key`. Resume reuses it only when the current trusted `ExecutionContext` has the same key; a missing, changed, or legacy key falls back to global-exclusive scheduling. Executor and Adapter calls keep the original trusted Context.
- Cancelling a queued call before lease acquisition releases its tool-call reservation without incrementing `used_tool_calls`. The accepted Step still consumes step budget.

## W7 决策（已接受）

1. 复用既有 `CapabilityRegistry`、`ToolExecutionPort` 与按需使用的 `ToolReconciliationPort`；不新增同义 Port、专用 `CapabilityAdapter` 层或 Core 内业务 Adapter。
2. Registry 按完整 capability/action/version 解析固定定义，只将 allowlist 内的安全投影交给模型；未知、禁用或未获准能力不得投影或派发。
3. Runtime 在统一 Executor 中维持 Registry → Schema/权限字段校验 → Policy → 必要 Approval → 持久稳定 Invocation Intent 的次序，并把规范参数与可信 `ExecutionContext` 分开传给 Adapter。
4. 写入/外部副作用沿用稳定 Invocation/idempotency 与 §7.3 核对语义；未知结果按原 Invocation 查询，确认未执行并重新授权后才用原 key/参数递增 attempt。资源 ACL 始终由下游服务复验。
5. 调度分类只读可信 `CapabilityDefinition`；仅 `READ + PARALLEL_SAFE` 可共享，模型参数不能改变 `effect_class` 或 `concurrency_class`。
6. W7 实施映射为 Batch209；验收结果只以 [报告](../reports/CoreV2-W7-Batch209.md) 为准。

## W8 决议（已接受，Batch210）

- `next_turn` 仅在模型流成功完成、提案集合封闭、必要处置提交且没有在途工具/审批/核对阻断时推进；每次推进使用新 `model_call_id`，共用现有 Run 调用、Step、Token 与 deadline 预算。
- Context recovery 只接受已打开流在没有模型文本、工具块或已接纳提案时给出的安全错误码 `context_length_exceeded`。每 Run 一次，Loop Checkpoint 持久化计数和待执行状态；Runtime 用新 ID 发起恢复，失败调用的 usage 与下一次预算按同一 W3 账本结算。通用错误、unknown、已经出现任何输出或有工具提案的调用不恢复。
- 恢复把可用输入额度减半、保持输出预留，并在该 Run 后续调用中继续使用该额度；必要内容无法装入时安全结束。Context 仍仅作确定性本地投影，不调用模型。
- `length` 不自动续写；未来必须由 Provider 证明精确续接位置且不会重放已执行提案，并单独冻结并验证能力。当前 Provider 不满足此条件；`content_filter`、`unknown`、`error` 也不自动续写。
- W8 Checkpoint 版本为 2.3；旧 2.2 控制状态读入时恢复计数默认为零。该增量不更改 Journal Schema 或执行级工具重试合同。

## W9 决议（已接受，Batch211）

- Session 应用层拥有原始 Transcript 与摘要/词项索引派生存储。摘要是带源版本和 entry refs 的不可信数据，不改写原文；摘要模型调用由 Runtime 计入同一 Run 预算，正文由应用层幂等保存。
- Snapshot 中有效摘要是必需来源，索引可在预算不足时裁剪。授权搜索经 W7 工具路径查询当前可信 Session 的原始 Transcript，并逐次复验 owner/委托 ACL。
- 若 Checkpoint 已提交摘要完成事实，但恢复投影仍提交相同摘要请求，且下一意图需模型或工具执行，Runtime 以 `context_summary_persistence_missing` 受控失败；无需更多模型上下文即可结束时正常结束。
- W9 来源清单与安全事件绑定 Snapshot 来源版本，不输出原始 Transcript、搜索结果或 Provider payload。W9 Contract、恢复和检索规则见 [`CONTRACTS.md` §7.12](../../CONTRACTS.md#712-w9-snapshot-来源autocompact-与原始对话检索)。

## 6. 后续工作包实现与增量合同门禁

1. 新 Contract/Checkpoint/Journal 版本、兼容或拒绝策略、fixtures 与消费者一起落地；不创建无使用者的空 Port。
2. Scripted Fake Model 证明完整提案在模型结束前执行，部分参数绝不派发，Provider 不支持逐块封闭时延后派发。
3. Fake Tool 证明读并发、写屏障、结果乱序、审批等待和取消；同一 Invocation 重复就绪不能产生第二次副作用。
4. 故障注入证明 `AcceptFact` 后崩溃、`CommitTransition` 失败/成功但未派发、`Finish` 终态事务失败、流失败且工具已开始、审批等待/变更、取消后的迟到写结果、重启和未知写结果不导致成功误报或盲目重投；恢复前后 Observation 一致。
5. 预算测试证明续写/摘要/恢复不重置累计调用与估算 token 账本，缺失 usage 保持 unknown；权限、安全事件与依赖门禁按指定 Batch 执行并报告。
