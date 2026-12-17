# ADR-0014：Runtime / Loop 分工、事实提交与流式控制

- **日期：** 2026-11-04
- **状态：** W0–W9 已接受。实现与 Batch 验收状态分别记录。
- **范围：** Harness Core 的单 Worker Run、模型流、工具结果投影、预算和工具并发
- **关联：** [架构基线](../../ARCHITECTURE.md)、[有效契约](../../CONTRACTS.md)、[Runtime/Loop v2 Contract](../contracts/runtime-loop-streaming-v2-proposal.md)、[详细设计](../superpowers/specs/2026-11-04-runtime-loop-streaming-design.md)

## 背景

ADR-0001 D04 已规定 Runtime 是 Run 状态的唯一转换者。当前 Loop 是纯 `next_intent()` 策略，Runtime 驱动模型和工具调用。现有 Chat Completions Adapter 在完整响应结束后才交付工具提案；Runtime 使用非流式 `infer()`。当前轮的 Observation 在 Journal 提交前进入暂态 LoopState，而恢复时又从经键名脱敏的 Journal ToolResult 重建。现有 RunBudget 累计调用和 Step，但 token 字段主要是单次预留量。

用户希望在 Provider 明确封闭一个完整工具调用后、模型继续生成期间派发该工具，并引入原生读写工具。上述变化涉及已有 `ModelDecision`、RunState/Checkpoint、Journal、取消和预算语义，不能只打开 stream 开关。

## W0 决议边界

W0 接受 `CONTRACTS.md` §7 的 v2.0 基础语义，涵盖 Runtime 唯一提交权与纯 Loop、完整模型终止判定、事实/转换/终态事务、提案规范化与去重、重试分类、Observation 版本化投影、未知 usage 分账、旧 Run 非破坏性迁移，以及单进程单 Worker 的范围。SQLite Journal v4 是现行 v1 基线，v2 目标为 schema v5；v3/v4 数据均保留既有恢复语义。Session 准入与跨存储补偿见 ADR-0015。接受表示合同冻结，不表示运行时代码已通过验收。

W4 已冻结内部/公开模型流分离、Chat Completions 以完整响应作为工具最终性及无早期派发的基础边界；W5 的逐块封闭提前派发和单工具恢复语义按下文接受。其他 Provider 的逐块封闭能力仍须逐个证实。W6 的作用域、读写队列、取消和并发上限按下文接受；W7 的既有 Adapter 接入面合同已按下文接受。W8 继续原因及上限按下文接受。W9 摘要、索引、检索及恢复缺失保护按下文接受；不得把本 ADR 中其余拟议细节提前视为有效运行合同。

## W4 决议（已接受）

1. `ModelGateway.stream_control()` 是 Runtime 的内部受控流，使用不可序列化的类型化事实；`ModelGateway.stream()` 是普通调用者唯一的安全流投影。公开事件仅允许文本增量、完成摘要和安全失败码，旧 `tool_proposal_delta` 及 `proposal_json_chunk` 不再公开或解码。
2. Runtime 只把当前模型调用匹配的 `ModelCompleted`（含完整归一化 `ModelResponse`）作为成功模型事实。文本增量仅为临时进度；流失败、缺少完成事实、关联错配或就绪提案与终止 Decision 冲突均不得形成最终答案或执行提案。
3. `ToolProposalReady` 必须来自 Provider 明确的工具块结束证据，并且已完成提案结构校验。Chat Completions 只有响应级结束，没有逐工具块终止证据；Adapter 明确报告不支持逐块最终性，待 `[DONE]` 与 finish reason 后才发布工具就绪事实。W4 的 Runtime 在 `ModelCompleted` 前不派发工具。
4. 消费安全投影的连接断开与 Runtime 取消/deadline 是不同控制：公开消费者断开不得取消模型调用或改 Run 状态。W4 不新增 Host 持续 SSE；Adapter 无权隐藏可能已发送的模型请求重试。
5. Provider stream 的内部缓冲有界：单个及累计 data 为 1 MiB、每次响应最多 4096 个 data frame、最多 64 个工具提案；公开文本增量最多 4 KiB UTF-8，以保持序列化事件不超过 32 KiB。慢订阅者使用容量 32 的有界队列，满时丢弃最旧的待发送文本增量。
6. 内部流失败事实只能携带 Core 定义的安全归一化错误类别或 `provider_http_400`–`provider_http_599`；Provider 自由文本与原始响应不得进入 Run 失败事件。

## W5 决议（已接受）

1. 仅在 Provider 明确证明完整工具块封闭、提案完整且结构有效后提前派发；不支持逐块封闭的 Provider 等待完整 ModelCompleted。
2. W5 初始每个 Run 只允许一个工具执行任务在途；该限制由 W6 决议覆盖。W6 允许多个已提交工具任务在途，且模型完成与工具结果可先后交换；在必要结果、拒绝、审批或核对状态提交前，不发起下一模型调用，也不成功结束。
3. Runtime 在启动 Executor 前以同一 CAS 提交稳定 (model_call_id, proposal_index)、Invocation Intent、预算和 Loop 消费游标。Invocation ID 对同一 Run/模型调用/提案序号稳定；重复关联不能产生第二个派发。
4. 重启后，游标未消费的事实代表 Runtime 转换尚未提交，可先幂等完成该转换；已提交 Intent 缺少结果则按可能已派发处理。写操作进入 reconciliation；只读自动重试仍受现有 READ + READ_ONLY_RETRY + NONE 约束，不宣称 exactly-once。
5. 流失败停止新提案，已派发工具必须完成或进入核对。审批沿用原 Invocation，批准前不派发；批准、消费与工具 Intent 的转换可恢复。
6. Loop facts 使用私有 Journal 表，SQLite schema v6；checkpoint 为 2.1，Loop strategy 为 2。事实参数和原始结果不进入公开事件。与这些规则相符的合同及实现映射见 Batch207 报告。

## W6 决议（已接受）

1. 每个 `AgentRuntime` 装配实例共享一个进程内 `ToolScheduler`，默认最多运行 4 个工具任务。它只管理租约，不修改 Run 状态、Loop 状态、Journal 或事件。
2. 服务端在可信 `ExecutionContext.scheduler_scope_key` 提供可选资源作用域；调度键包括 `tenant_id`，因此不同租户不会因 key 相同而共用锁。没有 key 的能力使用与所有作用域互斥的全局独占请求，保守处理未知范围。
3. 副作用类别与并发安全声明分别判断。仅可信定义中的 `READ + PARALLEL_SAFE` 可共享；序列化能力和所有写/外部副作用均独占。W6 不根据模型参数增加输入相关分类器。
4. 每作用域按 FIFO 排队；连续读可并行，排队独占请求构成屏障，后续读不得越过。全局活动上限为 4。审批等待不占锁，出队获得租约后由统一 Executor 重新校验权限。
5. 取消移除尚未派发的等待任务；已开始的调用按原结果/未知结果路径结算。Runtime 发起的结果核对查询也使用原 Invocation 的可信 Capability/Context 获取同一调度租约。并发工具结果可以乱序到达，但 Runtime 串行提交，Loop/Context 按提案顺序消费；同一 Run 的多个未知结果逐项核对，`pending_invocation_ref` 依提案顺序推进。队列只存在于进程内，不提供跨进程互斥或恢复承诺。
6. W6 实施映射为 Batch208；完成状态以 [报告](../reports/CoreV2-W6-Batch208.md) 为准。


## W6 Addendum: Recovery and Budget Accounting

- Checkpoint 2.2 stores the optional trusted `scheduler_scope_key`. Resume reuses it only when the current trusted `ExecutionContext` has the same key; a missing, changed, or legacy key falls back to global-exclusive scheduling. Executor and Adapter calls keep the original trusted Context.
- Cancelling a queued call before lease acquisition releases its tool-call reservation without incrementing `used_tool_calls`. The accepted Step still consumes step budget.

## W7 决议（已接受，2026-11-09）

1. 通用能力接入面只使用既有 `CapabilityRegistry`、`ToolExecutionPort` 与按需使用的 `ToolReconciliationPort`；不创建同义 Port、专用 `CapabilityAdapter` 层或真实业务/文件/网络写 Adapter。
2. Registry 按完整 capability/action/version 解析固定定义；模型可见工具投影遵循可信 allowlist 且不含内部权限/审批配置。未知、禁用或不在当前 allowlist 的能力不能投影或派发。
3. Runtime 强制执行 Registry → Schema/大小与权限字段校验 → Policy → 必要 Approval → 持久稳定 Invocation Intent → 统一 Executor。Adapter 接收规范参数和可信 `ExecutionContext` 分离的调用；它不能从模型参数取得身份或授权。
4. 写入与外部副作用复用既有稳定 invocation/idempotency 和核对语义。结果未知时保留 `waiting_reconciliation` 并按原 Invocation 核对；只有重新授权且确认未执行后，才用原 key/参数和递增 attempt 重投。
5. `effect_class` 与 `concurrency_class` 只取自可信 CapabilityDefinition。仅 `READ + PARALLEL_SAFE` 使用共享调度租约；业务服务仍独立复验资源 ACL。
6. W7 实施映射为 Batch209；代码与合同验收状态以 [报告](../reports/CoreV2-W7-Batch209.md) 为准。

## W8 决议（已接受，2026-11-10）

1. 工具处置完成后的 `next_turn` 是正常推进，不是执行级重试；新模型调用使用新 ID，遵循同一 Run 的现有调用、Step、Token 与 deadline 上限。
2. 只有已打开流在任何模型文本、工具块或完整提案之前报告固定安全错误码 `context_length_exceeded`，Loop 才可提出一次 `RecoverContext`。当前调用已有提案、出现过输出、尚有工具/审批/unknown 未结算或仅有通用失败时，禁止恢复。Runtime 继续拥有状态提交、取消、deadline 和预算否决权。
3. Context recovery 最多每 Run 一次，计数和待执行标记写入 Checkpoint 2.3；Checkpoint 2.2 读取时默认零次。恢复使用新 `model_call_id`，减半可用输入额度并保留输出预留，该额度在 Run 余下调用中维持；必要内容仍放不入时以 `context_capacity_exceeded` 结束。失败调用的 unknown usage 按 W3 账本结算。
4. `length`、`content_filter`、`unknown` 与 `error` 不自动续写。只有 Provider 以后能证明精确续接边界且不重放已完成提案，并完成独立合同/安全验收，才可另行启用 `length` 续写。当前 Chat Completions Adapter 不提供该能力。
5. W8 Contract 与 fixture 版本为 2.1，实施映射为 Batch210；实现及门禁结果只以 [W8 报告](../reports/CoreV2-W8-Batch210.md) 为准。

## W9 决议（已接受，2026-11-11）

1. 原始 Transcript 仍由应用层拥有并保持追加写入；摘要和词项索引是带源版本与 entry refs 的派生数据，不覆盖原文。摘要模型调用由 Runtime 纳入同一 Run 预算，摘要正文由应用层幂等持久化。
2. Snapshot 必须保留适用摘要；索引可在上下文预算不足时裁剪。授权搜索继续查询当前 Session 的原始 Transcript，并经 W7 工具接入面逐次验证可信主体与 owner/委托 ACL。
3. 若摘要完成事实已提交，但恢复时应用层仍提供相同摘要请求，且下一意图需要模型或工具执行，Runtime 以 `context_summary_persistence_missing` 受控失败；无需模型上下文即可结束 Run 时允许正常结束。
4. Snapshot 来源清单绑定安全版本与游标；公开事件不包含原始 Transcript、搜索结果或模型 Provider payload。Checkpoint 2.4 持久化摘要生命周期状态，旧 Checkpoint 2.3 保持既有读取语义。
5. W9 Contract 与实现映射为 Batch211；验收状态以 [报告](../reports/CoreV2-W9-Batch211.md) 为准。
## W10 / P7 决议：Completion Hook（已接受，2026-11-29）

生命周期扩展 P7 引入 `run.before_complete` 类型化完成策略。它在成功候选通过既有终态校验之后、终态事务之前运行，不改变 Runtime 的终态所有权：

1. **触发点与候选。** 仅当 Loop 产出 `Finish` 成功候选且既有校验（非空 final answer、Profile 校验、未结算副作用检查等）通过后，Runtime 才向已注册的 Completion Hook 发起一次只读评估；失败、取消、deadline、预算阻断和已终态 Run 不触发，Hook 结果不能覆盖这些既有语义。
2. **类型化结果。** Hook 只能返回 `accept` 或受限 `continue`。`continue` 必须携带长度受限的指令与固定 `reason_code`；多实例按 `(order, extension_id)` 顺序评估，第一个 `continue` 胜出并停止，`accept` 视为弃权；超时、异常、坏结果和重入按安全码记录且一律视为 `accept`（不续跑）。Hook 不能授予授权、扩大预算、绕过既有校验或改写已提交的副作用事实。
3. **Runtime 校验与限次。** 采纳前重新检查取消与 deadline，并要求后续模型调用与 Step 的预算仍可预留；每 Run 的续跑次数持久化并受 `max_continuations` 限制（默认 3）；同一 final candidate 的摘要不得重复续跑（重复候选直接终态）。达到限次或重复时按正常成功终态结束。
4. **持久化与重放。** 采纳的继续决定先作为类型化事实（`run.continued`，内部载荷含指令，公开投影只含索引/Hook 身份/原因码）与 Loop 状态同事务提交，再执行下一次模型调用；已提交决定按序号重放，恢复时不重复调用 Hook。续跑使用新的 `model_call_id` 与新的操作身份，既有工具调用、结果与审批记录保持不变；指令只作为可信控制器上下文进入下一次模型调用，不进入对外事件或默认 Trace。
5. **终态语义。** Hook 弃权、未匹配、无 Hook、达到限次、重复候选或失败时，Run 按既有事务正常成功结束；Hook 不在终态提交后或恢复的终态路径运行。

## 不采纳的做法

- 以工具名称或部分参数启动真实读写。
- 让 Loop 自己执行模型、工具或 Journal 操作，从而形成第二套状态控制循环。
- 将 `isReadOnly` 等同于 `isConcurrencySafe`，或把所有读调用跨越写操作重新排序。
- 以模型流失败为理由重投已执行写操作，或用新幂等键绕过未知结果核对。
- 直接搬入 Claude Code 的七个 continue site；无界 Stop Hook、任务提醒、`/goal`、`/loop` 等仍暂缓。W10 的 Completion Hook 是有类型化结果、限次与持久化重放的受控替代。

## 生效条件与验收

W0–W9 的增量 Contract 已接受；W5 实施与门禁结果由 Batch207 报告证明，W6 实施与门禁结果由 Batch208 报告证明，W7 由 Batch209 报告证明，W8 由 Batch210 报告证明，W9 由 Batch211 报告证明；W10（Completion Hook）由 P7 报告证明。旧 Batch 报告不改写；不得根据计划宣称功能已实现。
