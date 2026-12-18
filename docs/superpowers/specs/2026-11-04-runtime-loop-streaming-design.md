# Runtime / Loop 职责与流式工具执行设计

日期：2026-11-04

状态：职责方向由用户确认并要求记录；流式并发、Continue sites 扩展及 AutoCompact 是待实施目标，不代表实现 PASS，也不立即替换有效 Contracts。

## 1. 依据与范围

已读取 `ARCHITECTURE.md`、`CONTRACTS.md`、`docs/adr/ADR-0001.md`、`docs/migration/MIGRATION.md`。保留 ADR-0001 D02/D04/D05/D09/D12/D13：依赖向内、Runtime 独占 Run 状态、Session/Run/Step 分离、每次模型调用的 ContextSnapshot、执行事实与 Checkpoint 分离、安全事件投影。

本次仅记录架构与数据流，不实施新 Batch、不修改运行代码、不改写既有验收状态。没有读取旧 OtakuNeko 源码。Claude Code 分析文档提供机制参考，不具有本项目契约权威。

当前 `DefaultLoopStrategy.next_intent()` 是无 I/O 的控制策略；实际驱动循环在 `AgentRuntime._drive()`。目标不是引入两套互相竞争的执行循环，而是让 Loop 拥有继续策略，Runtime 拥有执行控制。QueryEngine 约对应 SessionService，query 的执行路径选择约对应 Loop；Runtime 保留独立 Run 控制职责。

## 2. 模型、Loop 与 Runtime 的区别

| 主体 | 输入 | 职责 / 输出 |
|---|---|---|
| LLM | ContextSnapshot 投影后的消息和模型可见工具定义 | 生成答复或工具提案；不直接执行工具 |
| Loop | Runtime 提供的有类型执行事实与控制状态 | 选择调用模型、派发已就绪提案、等待本轮结果、恢复或结束等意图 |
| Runtime | Loop 意图、可信 ExecutionContext、当前权威 RunState | 检查权限、预算、取消和 deadline，驱动 I/O，提交事实后通知 Loop |

Loop 是确定的程序策略，不是另一个负责挑选工具的 LLM。LLM 在一次模型调用中生成工具调用块，Gateway 将其解析为结构化提案，Loop 再选择如何推进。Continue sites 的归属与职责表见 [架构基线](../../../ARCHITECTURE.md#runtime--loop-职责细化2026-11-04)。

## 3. 如何从模型流中得到完整工具提案

Runtime 不解析厂商 token 或猜测括号是否闭合。Provider Adapter 消费原生流，将相同工具调用 ID / block index 的名称和参数片段累积；只有 Provider 协议能够确认该调用完整且不再修改、参数可解析并满足提案结构时，才输出一次完整提案就绪事实。

下例仅为逻辑示意，不是任何厂商的真实事件格式：

```text
工具调用开始：id=t1，name=read_file
参数片段：{"path":
参数片段："src/main.py"}
工具调用块结束：t1
    -> 完整提案就绪：t1, read_file, {"path":"src/main.py"}
模型继续生成后续文本或其他工具调用
```

工具名出现、JSON 暂时可解析，均不足以证明调用已经封闭。若某 Provider 只有整条响应结束时才能确认参数最终值，该 Provider 必须等待，不能假装支持提前派发。协议校验之后，ToolExecutor 仍负责具体工具输入 Schema、版本、大小和执行授权校验。

**当前实现限制：** Runtime 使用 `stream=False` / `infer()`；Chat Completions Adapter 的 `stream()` 累积 tool deltas，等待 `[DONE]` 和 finish reason 后才输出提案分片。现有分片不是生成期间的完整提案就绪事件；只打开 `stream=True` 不会实现本设计。

目标需定义专用内部就绪事实（下文暂称 `ToolProposalReady`，名称及版本待 Contract 冻结）。它携带 model_call / proposal / 原始顺序关联、完整不可变参数，不直接成为公开 SSE。重复事实须可识别；相同标识但不同参数不能导致第二次执行。

## 4. 并行执行与单一状态控制者

一次 Loop 决策可以启动异步工作，不要求等待该工作完成才处理下一条事实。Runtime 将模型流消费与工具执行交给受控任务；这些任务通过内部有界事件通道返回事实，不自行写 RunState。Runtime 的协调路径串行检查、预留预算和提交 Journal，I/O 则可重叠。

```mermaid
flowchart TB
    M[模型流消费任务] -->|增量 / 完整提案 / 流结束| Q[内部有界事实通道]
    T1[工具 A 任务] -->|完成结果| Q
    T2[工具 B 任务] -->|完成结果| Q
    Q --> R[Runtime 协调与权威提交]
    R -->|已接纳事实| L[纯 Loop 控制策略]
    L -->|执行意图| R
    R -->|受控启动 / 取消| M
    R -->|授权后调度| S[ToolScheduler]
    S --> T1
    S --> T2
    R --> J[Journal / Checkpoint]
```

Runtime 不应阻塞在“等待整个模型响应”或“等待某个工具结束”的单一操作上而停止处理其他事实。串行化的是状态提交，不是所有模型和工具 I/O。事实通道必须有容量与取消语义；公开文本增量不得阻塞关键执行事实的处理或挤掉未提交结果。客户端断连不等于取消或创建新 Run。

```mermaid
sequenceDiagram
    participant LLM as 模型 / Provider
    participant G as Gateway
    participant R as Runtime
    participant L as Loop
    participant J as Journal
    participant T as ToolExecutor / Scheduler
    LLM->>G: 工具 A 名称、参数片段、调用块结束
    G->>R: ToolProposalReady(A)
    R->>L: 完整提案事实
    L->>R: 执行 A 意图
    R->>T: 参数校验、Policy、必要审批
    R->>J: 提交稳定 Invocation Intent 与预算
    R->>T: 入队并按并发规则执行 A
    Note over LLM,T: 模型继续生成时 A 已可执行
    LLM->>G: 完整工具 B
    G->>R: ToolProposalReady(B)
    R->>L: 完整提案事实
    L->>R: 执行 B 意图
    R->>T: 校验、授权、必要审批
    R->>J: 提交 B Intent 与预算
    R->>T: 并发安全则与 A 重叠，否则等待
    T->>R: A / B 结果，可乱序完成
    R->>J: 提交各 Invocation Result
    R->>L: 已提交的 Observation / 完成关联
    LLM->>G: 模型流结束（也可能早于工具结束）
    G->>R: ModelCompleted
    R->>J: 提交模型结束事实与用量
    R->>L: 模型结束事实
    Note over L,R: 模型结束且必要工具结果齐备后，才可选择 next_turn
    L->>R: 请求下一次模型调用
    R->>R: 检查控制约束，构建新 ContextSnapshot
```

工具副作用开始前仍须完整经过 Registry、Schema、Policy、必要审批、持久 Intent 和统一 Executor；执行时重新授权。Loop 不授予执行权。未知副作用结果先进入 Runtime 核对协议，不能作为普通失败 Observation 继续调用模型。

## 5. 结果存在哪里、给谁

| 阶段 | 数据位置与消费者 |
|---|---|
| Provider 正在输出参数片段 | Adapter 的有界调用缓冲；不能作为工具参数执行 |
| 提案完整且已接纳 | Runtime 控制状态；派发前持久化 Invocation Intent；Loop 用关联选择下一步 |
| 工具完成但尚未提交 | Runtime 受控任务 / 内部通道中的暂态 ToolResult；不声称耐久，不提前喂给下一次模型调用 |
| 工具结果提交成功 | Journal 保存符合有效保留 / 脱敏契约的 Invocation Result，成为执行事实 |
| 提交后通知 Loop | Runtime 提供关联的 Observation 及完成状态；Loop 不另建权威结果库 |
| 下一次模型调用 | Context Engine 从已提交结果生成带来源、信任标签与预算的 Snapshot，Gateway 投影为模型消息 |

结果路径为 **Tool → Runtime → Journal → Loop 的 Observation → ContextSnapshot → 下一次 LLM 调用**。Loop 决定何时使用结果，Context Engine 决定哪些内容以何种有界形式进入模型。调用中途到达的工具结果不会改变已经发出的不可变 Snapshot，也不会自动注入当前正在生成的模型请求。

工具完成顺序可以不同于提案顺序，但 Invocation / proposal / model_call 关联不能丢失。下一轮必须能按稳定顺序重建所有必要结果或明确的拒绝 / 失败；不得制造没有对应调用的原生 provider tool 消息。RunState 成功、Loop 的 final 意图、Provider 的流结束是不同事件。

## 6. ToolScheduler 的目标边界

并发依据可信工具定义 / 规范参数计算的 `isConcurrencySafe`，不能直接把“只读”当作可以无限并发。第一版目标是同工作区共享的读写门控与并发上限：仅声明并发安全的读可共享，写及未声明安全的调用独占，排队写形成顺序屏障，后续读不能越过写。等待审批不持有活动锁；跨 Session 访问同作用域使用同一调度器。不是多 Worker / 多 Agent 调度承诺。

调度防止执行重叠；写前版本检查防止根据旧读取覆盖新内容，两者不能互相替代。原生读写工具是后续待办；本次不建立新工具或锁实现。

## 7. AutoCompact 的专属边界

目标是**生成摘要 + index + 近期原文，细节按需 search 原始对话**：Transcript 所属服务保留原文；Context Engine 选择摘要、索引和近期内容；对话检索工具按可信 Session / 授权范围返回原始片段和稳定引用；Loop 决定摘要更新 / 上下文恢复时机；Runtime 显式调度摘要模型调用并计入预算。

这定义的是 AutoCompact，不把每次普通 Context 构建都变成摘要调用。摘要与索引须有覆盖范围、来源引用、策略版本，不能覆盖原文或充当授权 / 执行事实；摘要调用不能递归触发自身压缩。现有 `extractive-v1` 首尾摘录仍保持原有效语义。

## 8. 实施前的 Contract / ADR 修订方案

以下是后续修订范围，不是本次已启用的字段或行为；具体拟议决策和字段见 [ADR-0014 草案](../../adr/ADR-0014-runtime-loop-streaming-control.md)与 [Contract v2 草案](../../contracts/runtime-loop-streaming-v2-proposal.md)：

1. Model Stream Contract：完整提案就绪、调用封闭、重复 / 冲突、模型结束与失败的事件语义；Provider 不支持提前就绪时明确等待。内部工具参数与安全公开增量分开。
2. Loop Contract：继续原因、恢复计数、单轮模型结束与待处理提案 / Invocation 关联；区分无工作、等待在途工作、结束。策略 ID / 版本随兼容性变化更新。
3. Run / Journal / Checkpoint Contract：同时表达在途模型与多个工具、预算预留、已提交结果和继续状态。现有单 pending 引用不能直接宣称支持并发恢复；新版编码、拒绝不兼容版本和恢复规则必须明确。
4. 失败语义：流失败不撤销已执行工具；恢复不重复投递，未知写效果先核对；不得在有未结算工具时直接丢弃关联并成功结束 Run。模型未知用量保留 unknown。
5. Context / Budget Contract：输出截断的 continuation / escalation 策略、累计计量、AutoCompact 摘要调用和原文检索。当前 `length/content_filter/unknown` 不覆盖 normalized decision 的有效规则保持不变，直到修订生效。
6. Tool Contract：并发安全与读写属性分离、调度作用域、顺序屏障、部分失败与取消；先保留单 Worker 边界。

实施前以新 ADR 记录并发与继续语义的决策，配套更新有效 Contracts、版本与 fixtures；不改写 ADR-0001 的历史决策或旧批次报告。上述边界不等于简单搬移函数 / 打开 stream 开关就能完成。

## 9. 范围外与验收方向

暂不实施任务提醒、Verification Nudge、Stop Hook、`/goal`、`/loop`、通用工作流、多 Agent 调度或自动审批模型。保留 Runtime 唯一状态权威、业务 ACL、稳定幂等和默认不公开 reasoning 的边界。

未来离线验收使用 Scripted Fake Model / Fake Tool：完整 A 提案在模型结束前执行；不完整参数零投递；A/B 并发安全时确有重叠；写屏障不被后续读跨越；结果乱序仍正确关联；模型结束 / 工具结束两种顺序均不提前进入下一轮；流中断 / 重启不重放已执行写；取消、预算、审批和 unknown 保留既有安全语义。
