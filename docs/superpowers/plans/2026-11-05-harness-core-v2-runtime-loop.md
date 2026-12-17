# Harness Core v2：Runtime / Loop 与上下文改进计划

> **面向 AI 代理的工作者：** 实施前读取本计划列出的四份基线、有效 Contract 和 ADR；按仓库批次协议使用 `executing-plans` 执行用户指定的工作包。本文是计划，不授权自动进入下一包、提交 Git 或修改旧报告。

**目标：** 在 Batch01–10/G1 已验收基础上，独立优化 Harness Core，使[Session / Runtime / Loop 关系](../../../ARCHITECTURE.md#session--runtime--loop-的关系)在代码与端到端验收中成立；实现可恢复的流式工具提前派发、受控并发、准确的结果反馈与预算，以及摘要＋索引＋原文检索的 AutoCompact。仅保留并验证通用 Capability Adapter 接入面，不实施 OtakuNeko 业务集成或原生文件读写。

**架构：** SessionService 管原始会话与准入；Loop 依据已接纳事实选择下一动作；Runtime 协调并发 I/O、强制权限/预算并串行提交事实。Provider Adapter 只在工具块被协议确认完整后交付私有提案；Context Engine 每次模型调用构建不可变 Snapshot。外部 Capability Adapter 复用现有 `CapabilityRegistry`、`ToolExecutionPort` 与按需使用的 `ToolReconciliationPort`；原始 Transcript 与检索由应用层拥有。

**技术栈：** Python 3.12+、asyncio、uv 锁定环境、现有 SQLite Journal/Transcript 与 InMemory Fake、pytest、Ruff、mypy；工作包先用 Scripted Fake Model、Fake Tool/Memory 离线验收，不引入真实 Provider 或用户数据作为必需门禁。

---

## 0. 本轮范围与方案选择

本轮以 **Harness Core 独立发布与独立验收**为界：可以使用 Scripted Fake Model、Fake Memory、Fake Read/Write Tool 和临时 Transcript/Journal；不读取真实用户数据，不接入 OtakuNeko HTTP/MCP/业务数据库，不实现媒体、身份业务服务或具体文件系统工具。应用层最小 SessionService 与可信身份解析是 Core 运行的必要边界，不等于开发 OtakuNeko Backend。

| 方案 | 权衡 | 决定 |
|---|---|---|
| 继续在 Batch11–13 中顺带改 Core | 会把 Core 验收依赖业务实现与业务数据 | 不采用 |
| 复制一套新的 Core / Capability Port | 可暂时隔离改动，但会出现两套状态和工具入口 | 不采用 |
| 沿现有 Core Contract 分包演进，用 Fake 验证 Capability Adapter 接入面 | 可独立验收，保留现有 G1 证据和安全链；需要版本化迁移 | **采用** |

```mermaid
flowchart LR
    A[应用层 SessionService / 可信身份] --> R[Runtime：唯一 Run 状态提交]
    R <--> L[Loop：纯控制转换]
    R --> C[Context Engine]
    R --> M[Model Gateway]
    R --> X[Registry → Policy / Approval → Executor]
    X --> P[Capability Adapter 接入面]
    P -.本轮用 Fake 验收.-> F[Fake Read / Write / Reconcile]
    P -.后续独立接入.-> B[OtakuNeko 或其他外部服务]
```

**接入面的含义：** 现有 `ToolExecutionPort` 是调用入口，副作用能力按 `ToolReconciliationPort` 提供结果核对，`CapabilityRegistry` 提供版本化定义；它们合起来是一条受控工具路径。不要为了命名再增加 `CapabilityAdapter` 类，也不要让 Adapter 绕过 Registry、Schema、Policy、Approval、Invocation Intent 或业务资源 ACL。Core 完成的证据只来自 Fake/合成适配器与独立安装门禁，后续业务接入另行验收。

**完成次序：** 先冻结 W0 的可迁移语义，再做 W0A 会话准入、W1 原子转换、W2 Observation、W3 预算；之后 W4 安全流、W5 早派发、W6 并发、W7 接入面合同、W8 有界继续、W9 AutoCompact。W3 可在 W0 后与 W0A/W1 的无共享变更并行。每包依赖和最终端到端门槛见下文；本计划不自动成为实施 Batch。

**Core v2 独立验收门槛：** 所有实施包在 `docs/reports/` 有功能、合同、安全、架构门禁证据；独立安装的 `harness_core` 不导入 OtakuNeko、Web/ORM/Provider SDK 或具体 Capability Adapter；真实 SessionService + SQLite Journal/Transcript + Scripted Fake Model/Fake Tool 完成两轮会话、早派发、乱序结果、重启恢复与最终答复修复；W7 的 Fake Read/Write/Reconcile 证明通用接入面完整。此门槛不等待 OtakuNeko Backend、G2-S 或 G2-H，不以真实业务接入、文件写能力或真实 Provider 的逐块封闭特性作为通过条件。Provider 能力仍须单独如实记录支持/不支持。

## 1. 地位、依据与当前差距

本计划是 **G1 之后的 Core 增量计划**，不重编号或覆盖 [Batch01–Batch16 主计划](2026-10-28-harness-rebuild-batch01-16.md)。[阶段一验收](../../reports/PHASE1-ACCEPTANCE.md)记录 Batch01–10/G1 已通过；[2026-11-04 HCR 修复报告](../../reports/HCR-001-002-009-010-fixes-2026-11-04.md)另记录后续代码变更及其当时的验证结果，不代表本计划任何工作包 PASS。W0 已映射到 Batch201，合同/fixture 语义门禁见 [W0 报告](../../reports/CoreV2-W0-Batch201.md)；W0A 已映射到 Batch202，验收见 [W0A 报告](../../reports/CoreV2-W0A-Batch202.md)；W1 已映射到 Batch203，验收见 [W1 报告](../../reports/CoreV2-W1-Batch203.md)；W2 已映射到 Batch204，验收见 [W2 报告](../../reports/CoreV2-W2-Batch204.md)；W3 已映射到 Batch205，实施与验收见 [W3 报告](../../reports/CoreV2-W3-Batch205.md)；W4 已映射到 Batch206，实施与验收见 [W4 报告](../../reports/CoreV2-W4-Batch206.md)；W5 已映射到 Batch207，实施与验收以 [W5 报告](../../reports/CoreV2-W5-Batch207.md) 为准；W6 已冻结增量 Contract 并映射 Batch208，实施与验收以 [W6 报告](../../reports/CoreV2-W6-Batch208.md) 为准；W7 Contract 已冻结并映射 Batch209，实施与验收见 [W7 报告](../../reports/CoreV2-W7-Batch209.md)；W8 Contract 已冻结并映射 Batch210，实施及验收以 [W8 报告](../../reports/CoreV2-W8-Batch210.md) 为准；W9 Contract 已冻结并映射 Batch211，实施与验收以 [W9 报告](../../reports/CoreV2-W9-Batch211.md) 为准。实施任一后续工作包前，须将其映射到用户指定的 Batch 与 `backend/scripts/batches.json` 必需测试清单，并按 [AGENTS.md](../../../AGENTS.md) 重读以下四份可读基线：[ARCHITECTURE.md](../../../ARCHITECTURE.md)、[CONTRACTS.md](../../../CONTRACTS.md)、[ADR-0001](../../adr/ADR-0001.md)、[MIGRATION.md](../../migration/MIGRATION.md)。新语义依据 [ADR-0014](../../adr/ADR-0014-runtime-loop-streaming-control.md)、[Runtime/Loop Contract](../../contracts/runtime-loop-streaming-v2-proposal.md)、[ADR-0015](../../adr/ADR-0015-session-admission-and-transcript-recovery.md)、[Session 准入 Contract](../../contracts/session-admission-v2-proposal.md)和[详细设计](../specs/2026-11-04-runtime-loop-streaming-design.md)；其中 W0A–W8 基础条款已接受，W9 条款已在 `CONTRACTS.md` §7.12 冻结，实施由 Batch211 验收。

当前代码事实：

| 能力 | 当前落点 | 需要改变的点 |
|---|---|---|
| Session / Run 边界 | 应用层 `SessionService` 保存归属与原始 Transcript，冻结本次历史并协调准入；Journal 单独保存 Run 事实 | 用真实 SessionService→Runtime 入口验收归属、历史冻结、单活动 Run、终态修复和跨存储失败；确保 Core 不反向依赖应用层 |
| Loop / Runtime | `next_intent()` 只看完整 Decision/队首提案；`_drive()` 执行 I/O，Runtime 内部还处理部分失败/恢复分支并直接更新 LoopState | 先建立事实 → 纯状态转换 → 意图 → Runtime 约束/提交/执行的接口；继续策略逐步从 Runtime 分支移入 Loop，不建第二个 I/O Loop |
| 模型流 | Runtime `stream=False` 并调用 `infer()`；Chat Completions Adapter 等 `[DONE]` 才发送工具提案分片；现行 `ModelStreamEvent.safe_payload` 的 `proposal_json_chunk` 可还原完整工具参数 | 修订现行流契约及消费者：内部控制流承载参数，对外投影只输出允许的安全进度；按 Provider 能力决定能否提前派发 |
| Observation | 当前轮先更新暂态 LoopState，Journal 再按敏感键投影结果；恢复从 Journal 重建 | 同一模型可见投影先提交、后交 Loop；未重启与恢复后一致 |
| 预算 | 调用/Step 累计；输入/输出 token 只作当前调用预留；`ModelResponse.usage` 可记录在事件中，但不结算到 RunBudget | 增加可恢复的跨调用估算准入账本，并把未知真实 usage 保留为未知 |
| 恢复 | Checkpoint 1.0 与 RunState 只有单 pending Invocation/Approval 引用 | 表达在途模型与多个工具；保留旧事实、明确升级/拒绝策略 |
| 工具并发 | `effect_class` 与 `concurrency_class` 已定义 | Runtime 按可信 `CapabilityDefinition` 和 `ExecutionContext.scheduler_scope_key` 调度；仅 `READ + PARALLEL_SAFE` 可共享，其余独占；每作用域 FIFO，缺失作用域全局独占，并发上限 4，结果按提案序号消费 |
| Context | `extractive-v1` 首尾摘录；Transcript 目前有 append/snapshot，没有摘要索引或搜索接口 | 有界摘要＋覆盖索引＋近期原文；授权搜索返回原始片段和稳定引用 |

上述差距依据当前代码逐项核对：`loop/strategy.py`、`loop/state.py` 和 `runtime/engine.py`；`contracts/models.py`、`harness_adapters/model/chat_completions.py`；`runtime/budget.py`、`contracts/execution.py`；`events/observations.py`、`state/commit.py`；`context/compaction.py` 与 `harness_application/sessions/{transcript,sqlite_transcript}.py`（均位于 `backend/src/`）。其中有效 `CONTRACTS.md` §1.3、附录 A.5 **确实允许**在 `ModelStreamEvent` 中传输工具提案 JSON；不能仅凭字段名 `safe_payload` 宣称参数不会出现在可见流。现有 Host 未使用该流驱动 Run，这不等于它已具备新的对外安全投影。§1.4/§1.6 也明确规定了当前“本轮原始 Observation、Journal 键名脱敏结果”的不同语义；W2 必须通过版本化 Contract 改变它，而非只改调用顺序。

**目标交互契约：** Runtime 用 `AcceptFact` 幂等提交 Provider/工具事实，再向 Loop 交付有类型、已提交的 `LoopFact`；`Loop.transition(control_state, fact)` 纯粹返回候选 `next_control_state + intents`。Runtime 检查权限、预算、deadline 与恢复约束，在**同一 Journal CAS 事务**中提交新控制状态、已消费事实游标、该意图所需的预留/Step/Invocation Intent 与 durable event；成功后才启动相关 I/O。`Finish` 候选则在同一终态事务中提交 RunState、RunResult、适用 FinalAnswer、Checkpoint、最终游标和事件。事实提交与转换提交之间崩溃时，从 Journal 重算纯策略；转换提交失败不派发，提交成功但缺派发回执的写效果仍须核对。工具名与参数始终由模型提出，Loop 不猜测工具、不授予执行权。Loop 控制状态属于策略数据，由 Runtime 负责持久化。模型可见 Observation 必须从已提交结果投影构造。

**Session 边界：** SessionService 按有效 Contract 的 scoped `client_request_id` 核对 owner/tenant、持久占用活动槽位、保存稳定用户 entry 与准入阶段，冻结授权历史引用及顺序版本，再向 Runtime 幂等发送同一 `run_id` 的受信命令。Runtime 复验 `ExecutionContext` 与命令绑定，后续模型/工具循环不回调 SessionService 决定路径。原始 Transcript 属 SessionService；RunState、Invocation、Checkpoint、最终结果属 Journal。两种存储不共享事务，需以持久准入记录补偿跨存储窗口；终态助手消息由至少一种主动触发器按已提交 `FinalAnswer` 幂等修复。恢复不能把 Transcript 当作 Run 状态，下一 Run 也不能读到上一 Run 未提交的最终答复。

**职责与依赖：**

```mermaid
flowchart LR
    S[SessionService / Transcript] -->|已授权历史与派生候选| R[Runtime 协调与提交]
    R -->|已提交事实 + 控制状态| L[Loop.transition 纯状态转换]
    L -->|新控制状态 + 执行意图| R
    R --> C[Context Engine]
    R --> M[ModelGateway 私有控制流]
    R --> T[ToolExecutor / Scheduler]
    R --> J[Journal / Checkpoint]
    T --> F[Capability Adapter 接入面：本轮 Fake 验收]
```

图中摘要与索引由应用层存取，Context 只消费有来源的投影；Core 不导入应用层。图示为协作，不要求 Core 反向依赖 SessionService。

## 2. 文件归属与验收入口

| 文件或目录 | 计划职责 |
|---|---|
| `CONTRACTS.md`、`docs/adr/ADR-0014-runtime-loop-streaming-control.md`、`docs/contracts/runtime-loop-streaming-v2-proposal.md`、`docs/adr/ADR-0015-session-admission-and-transcript-recovery.md`、`docs/contracts/session-admission-v2-proposal.md` | 分别冻结执行转换和跨存储准入语义、版本及失败规则；更新前仍按 v1 运行 |
| `backend/src/harness_core/contracts/models.py`、`ports/models.py`，现有流消费者及安全投影 | 为 Runtime 定义私有完整提案/模型结束/失败事件；修订含参数的既有 `tool_proposal_delta` 对外暴露规则与兼容路径 |
| `backend/src/harness_adapters/model/chat_completions.py`、`fakes/models.py` | Provider 流归一、无逐块封闭时回退整响应、Scripted Fake 可控时序 |
| `backend/src/harness_application/sessions/{service,transcript,sqlite_transcript}.py` | Session owner、原始历史、持久准入阶段、单活动 Run 槽位和终态答复主动补偿；W0A 验收并修复跨存储窗口 |
| `backend/src/harness_core/loop/{intents,state,strategy}.py`，按实际消费者拟增 `loop/facts.py` | 有类型事实、纯状态转换、在途工作和有界继续策略；不做 I/O |
| `backend/src/harness_core/runtime/{engine,budget,recovery}.py`；按实际消费者拟增 `runtime/model_calls.py`、`runtime/invocation_tasks.py` | `engine.py` 保留唯一协调和状态提交；辅助模块承担模型流消费、在途工具任务，不产生第二个 Run 状态权威 |
| `backend/src/harness_core/contracts/{execution,journal,tools}.py`、`state/{checkpoint,commit,recovery}.py`、`events/observations.py` | 多在途引用、预算与 Observation 投影的一致 Contract；事实单独接纳，控制游标与所需预留/Intent 在同一 CAS 事务提交，崩溃时按事实 ID 重算纯策略 |
| `backend/src/harness_adapters/state/{schema,migrations,sqlite,inmemory}.py` | 必要的 Journal 版本迁移、原子提交与离线故障注入 |
| `backend/src/harness_core/tools/{executor,registry,validation}.py`、拟增 `tools/scheduler.py` | 保留工具安全流水线；只有实际消费并发控制时才引入 Scheduler |
| 现有 `backend/src/harness_core/ports/tools.py`、`harness_adapters/fakes/tools.py`、`harness_adapters/fakes/side_effects.py` | W7 复用并验证 Capability Adapter 接入面；不新增同义 Port 或具体文件/业务 Adapter |
| `backend/src/harness_core/context/{builder,compaction}.py`、`harness_application/sessions/{service,transcript,sqlite_transcript}.py`；拟增 `harness_application/sessions/context_projection.py`、`harness_adapters/conversation_search.py` | 分开普通裁剪与 AutoCompact；W9 扩展派生历史投影与授权搜索，原文仍归应用层；模型检索经受控工具 Adapter |
| `backend/tests/harness/{contracts,integration,security,acceptance}/` | 新版本 fixtures、故障、隐私、并发、恢复与真实 Runtime 入口验收 |

实施中如发现单独持久化字段不需要数据库表变更，保留现有事务结构；不要为了未来分布式 Worker 预建队列、lease 或新的服务。**持久执行租约/跨进程接管未纳入本单 Worker v2 范围**，现有 CAS 不能替代 fencing；若要将它作为 v2 的 P0 验收条件，必须先接受新的 ADR/Contract 和工作包，定义旧进程失去租约后的外部写拒绝。公开事件的持久游标重放已有 Contract；真正持续 SSE 与传输层断线重连尚非 W4 的交付范围，不能以安全文本流测试冒充。

## 3. 工作包与依赖

```mermaid
flowchart LR
    C0[W0 契约冻结] --> A[W0A Session 准入与补偿]
    A --> C1[W1 Runtime / Loop 关系]
    C1 --> C2[W2 Observation 一致]
    C0 --> C3[W3 预算账本]
    C1 --> C4[W4 安全模型流]
    C2 --> C4
    C4 --> C5[W5 提前派发与恢复]
    C3 --> C5
    C5 --> C6[W6 并发调度]
    C6 --> C7[W7 Capability Adapter 合同门禁]
    C3 --> C8[W8 有界继续策略]
    C5 --> C8
    C8 --> C9[W9 AutoCompact / 对话检索]
```

W0A 是首个代码工作包，先证明跨存储准入与补偿，再由 W1 用现行单工具路径证明 Runtime/Loop 行为等价。W2 以 W1 的事实/候选状态接口为基础；W3 可在 W0 后独立实施。W0 冻结 W0A–W3 必需的基础语义和版本策略；W4–W9 各自涉及的新流式、并发、Capability Adapter 合同或继续语义，在对应代码包开始前增量修订并接受对应 ADR/Contract、版本和 fixtures。W9 的只读原文检索可在可信 Session 作用域确定后独立推进；模型摘要与恢复继续等待 W3/W8。每包独立验收，不因某包通过而自动进入下一包。

### W0｜冻结基础 v2 Contract 与迁移规则

**修改：** ADR-0014/0015、两个 Contract v2 草案、`CONTRACTS.md` 中 W0A–W3 必需条款及相关 contract fixtures；按指定实施 Batch 更新 `docs/migration/MIGRATION.md` 与 `backend/scripts/batches.json`。其余语义在 W4–W9 前按实际消费者增量冻结。不改 ADR-0001、历史报告。

- [x] 明确 W4/W5 开始前必须接受的模型终止语义：现有 `ModelResponse` 是互斥的 `final|invoke`；若允许流中已派发工具与后续文本共存，须规定文本是否仅作非终态进度、最终答复何时有效、冲突/断流时如何收束已执行工具。冻结前不得提前派发。
- [x] 冻结 `LoopFact`、`LoopTransition` 与 `LoopIntent` 的字段、提交顺序及重放规则：`AcceptFact` 幂等提交事实，Loop 只处理已提交事实，Runtime 的 `CommitTransition` 在同一 CAS 事务中提交控制状态、游标和该意图所需预留/Intent/事件；`Finish` 同事务提交终态结果、Checkpoint 和最终游标。事实提交与转换提交之间崩溃只重算纯策略，不重复外部派发。明确哪些恢复选择归 Loop、哪些取消/预算/授权拒绝归 Runtime。
- [x] 冻结故障与重试分类矩阵：区分重复请求去重、进程恢复、Loop 的逻辑继续、同一 Invocation 的执行级重试，以及 Provider Adapter 内部请求重试。模型已启动但无响应事实默认不重试；显式模型恢复须新 `model_call_id`、明确次数和预算，且先结算本轮已派发工具。只读工具仅按已声明失败/幂等契约重试；未知写结果先核对，`confirmed_not_applied` 才能用原 key/参数及重新授权后的新 attempt 重投。为每一类固定提交事实、错误码、预算结算与禁止路径。
- [x] 为 `last_consumed_loop_fact_sequence`（或等价的明确字段）定义 Checkpoint/RunState 版本与 Journal CAS 规则；它表示 Loop 已消费事实的位置，不能拿现有 `last_durable_sequence`（整个 Journal 的写入位置）冒充。提案、模型结果、工具结果都要有可去重事实 ID；重放不能重复预算预留或 Invocation Intent。
- [x] 将 SessionRef、RunRequest、ExecutionContext、RunState、Transcript 与 Journal 的所有权和交互写入有效 Contract 与 fixtures：沿用 scoped `client_request_id`，持久准入阶段与稳定 user entry、历史版本及活动槽位；Runtime 复验可信命令；终态 `FinalAnswer` 先提交 Journal，再由主动补偿幂等修复 Transcript；跨存储失败不可宣称共同事务。
- [x] 分开 Adapter 的“已完整解析参数”和 Executor 的“应用 Schema default 后规范参数/digest”；固定 `(model_call_id, proposal_index)` 的重复/冲突规则。
- [x] W4 前补充 Provider 逐块终止能力矩阵：不能证明块已封闭时，仅在整响应后派发。将现行 `tool_proposal_delta` 中的参数归为受控内部数据，逐一核对现有测试/消费者，规定兼容或弃用及对外安全投影；不得把现有 `safe_payload` 字段名当成脱敏证据。
- [x] 固定旧 Checkpoint 1.0、Journal v3/v4、在途审批/写操作的迁移策略（当前 v1 基线为 v4）。优先让既有 Run 由 v1 恢复路径运行至终态或经验证迁移；不兼容时拒绝自动恢复并保留 Journal/待对账入口，不得丢失 pending Invocation、重建为“未执行”或把拒绝恢复当作清理 Run 的许可。Run owner 按 ADR-0001 D16 保持稳定。
- [x] W2/W3 前固定 Observation 可见投影版本、旧结果重放语义、digest 所指对象，以及估算 token 准入与实际 usage 的分账规则；W6 前另固定单 Worker 调度作用域。每项接受后再改变对应代码和 fixtures。

**完成判据：** W1–W3 用到的 Contract 与 fixtures 对同一事实只有一种解释；旧 Run 的继续、迁移或受控拒绝路径写清；W4–W9 的未决语义和各自冻结点明确列出。此包是语义门禁，不把文档审查记录成运行测试 PASS。

### W0A｜Session 准入与跨存储补偿

**修改：** `harness_application/sessions/{service,transcript,sqlite_transcript}.py`、现有 Run admission/Journaling 消费接口与必要的 Schema 迁移；先接受 ADR-0015/Session 准入 Contract，再按实际消费者加字段。**测试：** 用 Fake Transcript/Journal 在真实 `SessionService.run()` 入口做合同、集成和安全故障注入。

- [x] 沿用 `(tenant_id, principal_id, session_id, client_request_id)` 去重；同键同规范输入返回原 `run_id`，异内容冲突，不同 key 在活动 Run 时 busy。持久准入阶段绑定稳定 `run_id:user` entry、活动槽位、历史引用和顺序版本。
- [x] 覆盖“预留成功但原文未写”“原文已写但 Run 未创建”“Runtime 拒绝/重启”三个窗口：无原文时只允许同键同内容补交或明确失败释放槽位；原文已写时仅用原 `run_id` 幂等重投，重验身份、委托和会话归属；保留原文与可查询失败状态。
- [x] 终态 Journal 提交后由 SessionService 以稳定 `run_id:assistant` 幂等投影安全 FinalAnswer；读取修复之外至少有启动或周期扫描主动补偿。重复完成通知只产生一条助手最终消息；失败、取消、待核对不投影成成功答复。
- [x] 使用独立 Transcript/Journal 故障注入证实槽位恢复和版本迁移；不以模拟的共同事务掩盖跨存储窗口，不引入微服务或通用 Outbox。

**完成判据：** 重启后准入状态与持久消息/Run 事实一致；不会凭 digest 伪造原文、生成重复 Run 或遗留不可诊断活动槽位；主动补偿恢复缺失的成功助手消息。

### W1｜Runtime / Loop 关系改造（先保持现行行为）

**修改：** `loop/{state,strategy,intents}.py`，按实际消费者拟增 `loop/facts.py`；`runtime/engine.py`、`state/checkpoint.py`；应用层 `sessions/service.py` 仅在边界测试暴露真实缺口时调整。**测试：** 新增 `tests/harness/contracts/test_core_v2_loop_transition.py`、`integration/test_core_v2_runtime_loop_boundary.py`、`integration/test_core_v2_session_runtime_boundary.py`、`architecture/test_core_v2_loop_dependencies.py`。

- [x] 先用 Scripted Fake 固定现有四条路径：直接 final、单工具后继续、Policy 拒绝、未知写结果等待核对；旧 Run 结果与公开安全事件保持等价。
- [x] 从真实 `SessionService.run()` 入口用 Fake Model/Journal/Transcript 验收两次顺序 Run：第一轮的用户消息与已提交助手答复出现在第二轮授权历史；创建时冻结的历史不被后续写入改变。覆盖跨 Session/tenant 拒绝、同 Session 第二个不同请求活动 Run 返回 busy、相同请求幂等重放、用户消息追加失败时不启动 Run 且同请求重试不产生重复 entry、终态答复在 Transcript 写入失败后从 Journal 修复；SessionService 不修改 RunState，Runtime 不写原始 Transcript。旧 v1 行为未变时无需重写应用层实现。
- [x] 清点 `runtime/engine.py` 中的继续、等待、终止与错误分支并按职责归类：是否继续/选择恢复路径归 Loop，取消、deadline、预算、授权、未知副作用核对与最终状态提交归 Runtime；W1 只移动现有可等价表达的判断，新增恢复语义留到 W8。
- [x] 定义 `LoopFact`（首版覆盖 Run 已启动、完整模型响应已提交、工具结果已提交、提案拒绝已提交）及不可变 `LoopTransition(next_state, intents)`；把 `record_model_response`、`record_observation` 与 `next_intent` 的分散调用合为一个纯转换入口。Runtime 先提交原始执行事实及稳定 fact ID，再从 Journal 向 Loop 交付该事实；转换结果先作为候选值，连同已消费 fact ID/游标提交成功后才替换运行中 LoopState。恢复时对游标之后的已提交事实重放纯转换；`unknown_outcome` 仍由 Runtime 阻止普通继续并进入核对。（v1 实现中事实与转换在同一次 Journal CAS 事务提交，尚无独立的 AcceptFact 事实表；W2/W5 出现第二个写入者时再拆分为两段提交。）
- [x] W1 的 `ToolResultCommitted` 只给 Loop 提供提案关联、状态与已提交结果引用，不把模型可见 output 塞进 Loop 控制状态；现行 v1 的本轮原始 Observation 与 Journal 投影差异在 W1 保持既有契约，W2 才按版本化 Contract 统一并让下一次 ContextSnapshot 只读取已提交投影。W1 的行为等价测试不得误称此差异已修复。
- [x] Runtime 的唯一 `_drive()` 读取已提交事实并调用转换入口，再按权限、预算、取消、deadline 验证意图；按具体意图在**一次 CAS 事务**中提交控制游标与所需 Step、预算预留或 Invocation Intent。`Finish` 的事务同时提交终态 RunState/RunResult/适用 FinalAnswer/Checkpoint/最终游标/事件。注入“事实已提交、转换未提交”“转换提交失败”“转换成功但派发前崩溃”“Finish 事务失败”，证明重启只重算纯策略，已提交 Invocation 不重复派发。Loop 不读时钟、不生成权威 ID、不访问 Journal/Provider/Executor。（v1 事实与转换同事务提交，因此以“提交失败→未派发”“提交后崩溃→恢复不重投”“Finish 事务失败→非终态可恢复”等价覆盖。）
- [x] 将“是否有待处理工作、是否可以请求下一模型调用或结束”的控制判断放在 Loop；Runtime 保留终态合法性、预算和授权的最终强制检查。流失败、输出截断与压缩策略先不改变现行 Contract，由 W5/W8 再扩展。
- [x] 用已提交 `ModelResponseAccepted`、`ToolResultCommitted`、拒绝/等待处置分别验证 Loop 的逐事实转换；对每一种不满足下一轮前置条件的状态返回等待或失败候选，而不是让 Runtime 在 `_drive()` 中另做一套继续判断。W5 再加入流未完成和提案集合未封闭的状态。

**完成判据：** 现有单模型/单工具行为与恢复结果不变；真实 SessionService→Runtime→Loop 路径证明会话连续性与 Run 状态分离；Loop 单元测试不需要 ModelGateway/Journal/时钟，架构测试证明 Loop 无 I/O 依赖且 Core 不导入应用层；Runtime 仍是唯一 Run 状态提交者。

### W2｜提交后的 Observation 一致投影

**修改：** `state/commit.py`、`events/observations.py`、`runtime/engine.py`、实际 Observation 恢复消费者 `runtime/recovery.py`；必要时 `contracts/tools.py`。**测试：** 新增 `tests/harness/contracts/test_core_v2_observation.py`、`integration/test_core_v2_observation_restart.py`、`security/test_core_v2_observation_privacy.py`。

- [x] 用 Fake Tool 返回普通字段、敏感键及嵌套输出，先写未重启/重启恢复的 Observation 等价测试；明确这不构成任意文本秘密扫描。
- [x] 保留 Executor 对原始成功结果的 `output_schema` 与 `output_bounds` 校验；在受控执行边界生成版本化、有界的模型可见 ToolResult 投影，明确投影后的 Schema/大小规则。Journal 提交和当前轮 Observation 使用同一投影，`output_digest` 对该投影重新计算；旧 Journal 结果按已冻结版本重放，不用新规则悄悄改写历史。
- [x] Journal 提交失败时，Loop 不消费未提交结果；已发出的副作用按现有 unknown/reconciliation 路径处理，不重新执行工具。
- [x] 同时覆盖执行前拒绝的反馈：它没有成功的 Invocation Intent，也不增加 `tool_calls`，但其已提交的关联和模型可见内容必须可恢复。保留 invocation/capability/action/status/error 关联及 ContextSnapshot 的 `untrusted_data` 标签；复跑已有 Batch04/05/07/08 相关测试。

**完成判据：** 同一 Invocation 在继续执行和重启恢复后的模型可见 Observation 相同；提交失败不能进入下一次模型调用或成功终态。

### W3｜可恢复的累计预算账本

**修改：** `contracts/execution.py::RunBudget`、`runtime/budget.py`、`state/checkpoint.py`、`state/recovery.py`；必要时 Journal 适配器。**测试：** 新增 `tests/harness/contracts/test_core_v2_budget.py`、`integration/test_core_v2_budget_restart.py`。

- [x] 用两次普通模型调用与重启固定累计准入、预留和结算；W3 不创建无消费者的摘要调用。
- [x] 按 W0 契约分开累计的**准入扣减值**、在途预留和 Provider 实报 usage（可为 unknown）。调用开始先提交预留；完成、失败或恢复时按已冻结规则结算并原子写入 RunState/Checkpoint。重启不能把已启动但无结果的调用计为未发生，也不能重置累计值。
- [x] 未提供 usage 时保留 unknown，估算或预留可保守扣减后续准入；若实报 usage 超过预留，记录实际值并阻止超额后的新调用，不声称能倒转已发生消耗。Adapter 当前无内部重试；调用/Step/deadline 原有硬限制保持。

**后续验证（W8/W9）：** 续写、摘要和压缩接入后，复验它们共用同一 Run 预算，且预算耗尽不能通过继续策略绕过。

**完成判据：** 两次调用与重启后累计准入不回退，未知 usage 不变成 0，预留与结算没有双计；现有预算/恢复测试仍通过。实际 token 硬上限不在此包承诺内。

### W4｜内部模型控制流与安全文本流

**修改：** `contracts/models.py`、`ports/models.py`、`harness_adapters/model/{chat_completions,streaming}.py`、`harness_adapters/fakes/models.py`、`runtime/engine.py`。**测试：** 新增 `tests/harness/contracts/test_core_v2_model_stream.py`、`integration/test_core_v2_stream_adapter.py`、`security/test_core_v2_stream_privacy.py`。

- [x] 定义供 Runtime 消费的私有、带类型的提案就绪/模型结束/失败事件；依据 W0 修订现行 `ModelStreamEvent.tool_proposal_delta` 的含参数语义，明确哪些现有调用者可继续读取受控流、哪些对外调用者只能读取安全投影。不能把旧 `proposal_json_chunk` 直接转发 SSE/Event/Trace；reasoning、凭据与原始 Provider payload 仍按有效隐私契约排除。
- [x] Scripted Fake 分块发出工具名、半个 JSON、完整 JSON、块终止、模型结束，证明前四种状态中只有**协议确认的块终止**可使工具就绪。
- [x] Adapter 用实际 Provider 协议判断最终性；Chat Completions 若没有逐块终止证据，保留到完整响应后的回退。既有 `stream()` 消费者按 W0 的兼容/弃用决策迁移，不能把现有含参数分块原样当成公开安全投影。
- [x] 将流式文本、拒绝标志、工具提案、finish reason 与 nullable usage 组装为符合修订后 Decision/ModelCompleted 契约的完整终止事实；用同一 Fake 输入比较 `infer()` 与流式终态的语义。仅有 `completed` 事件或文本片段不等于可提交的 `FinalAnswer`。
- [x] 把 `ModelCompleted`、`ModelStreamFailed`、流仍开放及 Provider 无逐块封闭能力分别归一为可供 Runtime 提交的不同事实；公开连接断开只影响安全进度投影，不改变模型调用或 Run 状态。Adapter 内任何实际请求重试必须按 W0 规则可计数、可归因，不得对 Runtime 隐藏一次可能已发出的请求。
- [x] Runtime 先接入安全文本流与取消/断连语义，维持工具执行顺序不变。文本增量是临时进度；最终答复仍以提交的 `FinalAnswer` 为准，不能把未完成文本当作 Run 成功。内部缓冲必须有界，慢速公开消费者不能阻塞关键控制事实的提交。

**完成判据：** Core 消费端可在响应结束前收到安全文本增量；公开投影不含工具参数、reasoning 或凭据；不完整工具提案零派发；不支持逐块完成的 Provider 明确延后，绝不声称已实现早派发。现有 Host 的分页事件 API 不因此自动变成持续 SSE。

### W5｜模型仍在输出时派发完整工具提案

**修改：** `loop/{intents,state,strategy}.py`、`runtime/{engine,recovery}.py`，按消费者拟增 `runtime/model_calls.py`、`runtime/invocation_tasks.py`；`contracts/{execution,journal,tools}.py`、`state/{checkpoint,commit,recovery}.py`、`harness_adapters/state/{schema,migrations,sqlite,inmemory}.py`。**测试：** 新增 `tests/harness/integration/test_core_v2_early_dispatch.py`、`integration/test_core_v2_inflight_restart.py`、`integration/test_core_v2_session_stream_path.py`、`security/test_core_v2_early_dispatch.py`。

- [x] 先用一个自动允许的 Fake Read Tool：块终止后派发、模型继续生成；证明 `tool_started < model_completed`，同时不在部分 JSON 时派发。
- [x] 通过真实 SessionService→Runtime→Loop 入口运行同一 Fake 流式场景：模型提出完整工具块，Runtime 经工具安全链执行并提交结果，Loop 在模型结束与必要结果提交后才请求下一轮，最终 Journal 的 `FinalAnswer` 修复到同一 Session 的 Transcript。该验收不以直接调用 Loop/Runtime 的单元测试替代。
- [x] Runtime 按提案序号提交稳定 Invocation Intent 后启动任务；W5 在 W6 调度器交付前同一 Run 只允许一个实际执行中的工具，后续已就绪提案按序等待，不凭 `effect_class=read` 自行并发。Loop 可返回 `WaitForInFlight`，模型结束和必要工具结果均提交前不能再次 `CallModel` 或 `Finish`。
- [x] Loop 对每条已提交的 `ToolProposalReady`、`ModelCompleted`、`ToolResultCommitted` 和拒绝处置重新计算轮次状态：模型流未成功结束时仍可能出现新提案；只有本轮提案集合封闭、所有必要提案已提交结果/拒绝处置且无待审批或未知副作用时，才可提出下一次 `CallModel`。覆盖“工具先完成”和“模型先完成”两种到达顺序，以及一条流中连续新增第二个提案；任何中间状态都不能提前结束或开始下一轮。
- [x] `ToolProposalReady` 先以稳定 `(model_call_id, proposal_index)` 提交私有、不可变的提案事实；Loop 只消费这份已提交事实，Runtime 再提交已消费游标和关联的 Invocation Intent 后才能派发。注入提案事实提交后、Intent 提交前崩溃，重放只能产生同一稳定关联，不得凭新 ID 执行第二次。
- [x] 在模型流结束前不把已派发提案当作可撤销草稿。`ModelCompleted` 的最终响应与已提交提案冲突、流失败、审批等待和取消都要保留已发生的 Invocation/结果，并按 W0 冻结的失败或等待状态结算；不能以最终文本覆盖工具事实。
- [x] `ModelStreamFailed` 停止新提案，但逐项保留已接纳提案的结果、拒绝、审批或核对处置；失败流不得作为成功关闭。取消、deadline 或预算耗尽后的迟到工具回执仍写回原 Invocation 的事实/诊断，不重新进入 Loop 成功路径。重启审批等待时读取持久绑定，派发前重验规范参数、资源版本、身份、授权与时效。
- [x] 只在 W4/W5 已有实际消费者时，把模型流消费和在途工具任务从大型 `runtime/engine.py` 移入专用辅助模块；它们只返回事实，`engine.py` 保留唯一状态提交和调度决策，不再建一层执行循环。
- [x] 将当前“取第一个 pending proposal”的状态转换改为按 `model_call_id + proposal_index + invocation_id` 关联；W5 先验证模型结束与单工具结果的两种到达次序。W6 允许多个安全工具并发后，再验证乱序结果按原提案顺序进入下一次 Snapshot。
- [x] 为在途模型、一个执行中工具、其余已就绪/待审批提案和预算建立新版 Checkpoint/RunState 表达；允许模型仍运行时已有 Invocation Intent，但多工具同时执行的状态扩展留到 W6。明确 Journal 原子提交、重放顺序和终态条件。旧 v1 Run 按 W0 的继续/迁移/受控拒绝规则处理。SQLite schema 仅在现有表确实无法表达引用时升级。
- [x] 注入模型断流、取消、Journal 提交失败、审批请求/结果提交失败和重启；已执行写不能因流失败被重投，未知结果先核对。审批等待不派发工具，也不持有执行锁；恢复后审批绑定的 Invocation、参数摘要和时效须重新验证。已提交 ModelCompleted 与 ToolResult 的两种次序在重启后仍给出同一 Loop 意图。

**完成判据：** 单个 Fake Read Tool 与模型输出窗口实际重叠；模型/工具两种完成次序都不会提前发起下一模型调用；同一 Run 的第二个工具不会与第一个重叠；重启后已提交 Invocation 不重复执行，未知写结果保留核对入口。真实 Provider 若没有逐块封闭能力，其提前派发验收记为不支持/NOT RUN。

### W6｜单 Worker 有界工具调度

**修改：** 拟增 `tools/scheduler.py`，由 `runtime/engine.py` 实际消费；按需调整 `contracts/tools.py` 和 `tools/executor.py`。**测试：** 新增 `tests/harness/integration/test_core_v2_tool_scheduler.py`、`tests/harness/integration/test_core_v2_tool_scheduler_runtime.py`、`tests/harness/contracts/test_core_v2_scheduler_scope.py`、`tests/harness/security/test_core_v2_scheduler_scope.py`。

> W6 仅覆盖 W5 的“同一 Run 单工具在途”并发限制；W5 的稳定 Intent、流失败、审批、取消及未知结果恢复规则继续有效。W6 实施前已按 `ExecutionContext.scheduler_scope_key` 冻结作用域、FIFO 读写屏障、全局并发上限 4 和按提案顺序消费结果；历史 W5 报告保持其当时实现状态。

- [x] 用 Fake Tool 的开始/结束屏障写出 `读 A、读 B → 写 C → 读 D`：A/B 可重叠，C 等待两者，D 不跨越 C；并发数量有上限。
- [x] 按可信 CapabilityDefinition 分别应用 `effect_class` 与 `concurrency_class`；只有 `READ + PARALLEL_SAFE` 可共享，模型参数不能改变并发类别；无效契约值拒绝。
- [x] 同一 AgentRuntime 装配实例内的 Session/Run 共用 Scheduler；调度键使用服务端可信 `scheduler_scope_key` 与 `tenant_id`，缺失作用域进入全局独占屏障；写请求形成 FIFO 屏障。审批等待不占锁，出队后由 Executor 复验权限，排队取消不派发。
- [x] 提交仍由 Runtime 串行协调，工具结果允许乱序完成；Scheduler 不写 RunState、不直接生成公开事件。
- [x] 对并发读工具注入乱序完成、已知失败和取消：Runtime 按稳定关联提交各结果，Loop 逐事实保持 `WaitForInFlight`，直到本轮模型流关闭且全部必要结果齐备；下一次 Snapshot 按原提案顺序重建，不按完成顺序拼接。

**完成判据：** 顺序屏障、并发上限、跨 Session 作用域和取消可重复验证；未声明安全的工具绝不并发。

### W7｜Capability Adapter 接入面合同门禁

**修改：** 优先复用 `backend/src/harness_core/ports/tools.py`、`tools/{registry,executor}.py` 与现有 Fake Adapter；只有合同测试暴露真实缺口时才改对应 Contract/实现。不创建新的 `CapabilityAdapter` 同义类、文件系统 Adapter 或 OtakuNeko 业务 Adapter。**测试：** 扩展 `tests/harness/contracts/test_batch02_ports.py`、`test_batch07_reconciliation.py` 与新 `integration/test_core_v2_capability_boundary.py`、`security/test_core_v2_capability_boundary.py`。

- [x] 用纯合成的 Read、Write、External Side Effect 定义验证 `CapabilityRegistry` 的版本固定与模型可见投影；未知/禁用能力既不投影也不派发。
- [x] Fake `ToolExecutionPort` 验证每个调用经过 Registry、Schema、Policy、必要 Approval、持久 Invocation Intent，再到 Executor；模型参数不能携带可信 actor/subject/tenant/scope，Adapter 收到的 `ExecutionContext` 与规范参数分离。
- [x] Fake 写能力用稳定 invocation/idempotency key 注入“效果已发生、回执丢失”；有 `ToolReconciliationPort` 时按原 Invocation 查询，没有可靠核对时停在 `waiting_reconciliation`，不换 key 重试。确认未执行后重验授权并以原 key/参数增加 attempt。
- [x] 用 W6 调度器验证可信 `effect_class` 与并发安全声明分别生效；Fake 业务资源拒绝模拟下游 ACL。检查 Core 可独立安装、无 OtakuNeko/ORM/Transport SDK 导入。后续接入任意业务服务只需在 Core 外实现同一接入面并单独验收资源授权。

**完成判据：** Fake Read/Write/Reconcile 在真实 Runtime 路径通过合同、安全和恢复测试；未接入任何真实文件、业务库或网络写接口；Core 的工具接入面不新增重复 Port。

### W8｜有界继续策略

**修改：** `loop/{intents,state,strategy}.py`、`runtime/{engine,budget}.py`、`context/{builder,compaction}.py`。**测试：** 新增 `tests/harness/acceptance/test_core_v2_continuation.py`、`integration/test_core_v2_continuation_restart.py`。

- [x] 只实现已由对应 Contract 冻结且有真实触发路径的继续原因：工具后下一轮、上下文超限恢复，以及在 Provider 能证明边界且不会重复已执行工具时才启用的输出截断续写。每种有恢复次数、预算和失败结果；若截断续写的 Provider 语义无法证明，本包明确不启用它。Stop Hook、提醒、`/goal`、`/loop` 继续暂缓。
- [x] 将 Loop 的逻辑继续与 Runtime 的执行级重试分开验收：`next_turn`/上下文恢复/允许的续写产生新模型调用意图；读取工具的安全重试、未知写入的核对与原 Invocation 重投留在 Runtime 执行协议内。模型已启动但无响应事实默认不重试；显式恢复不得复用旧 `model_call_id`、重置预算或重投已执行工具。
- [x] Context 的普通投影裁剪仍为本地确定性步骤；Loop 选择昂贵恢复策略，Runtime 调度并计入同一预算，不在 Context 内私自调用模型。
- [x] 用 Scripted Fake 覆盖 `length`、`content_filter`、`unknown` 与 `error`：`content_filter`/`error` 不默认续写，`unknown` 不凭推测续写，`length` 也须满足已冻结的安全前提；旧 normalized decision 契约在版本切换前保持有效。
- [x] 重启后继续计数和模型调用预算不重置；已执行工具不因续写而重投，预算/能力不支持时安全终止。

**完成判据：** 每个启用的继续原因都能在 Fake 中触发、停止并恢复；没有未结算工具时才允许下一模型调用或成功终态。

### W9｜AutoCompact 与原始对话检索

**修改：** `context/{builder,compaction}.py`、`runtime/{engine,budget}.py`；应用层 `sessions/{service,transcript,sqlite_transcript}.py` 负责原文与派生数据；按实际消费者增设 `harness_application/sessions/context_projection.py` 与 `harness_adapters/conversation_search.py`，均有 Fake 消费者。**测试：** 新增 `tests/harness/acceptance/test_core_v2_autocompact.py`、`acceptance/test_core_v2_architecture_e2e.py`、`security/test_core_v2_conversation_search.py`。

- [x] 保留原始 Transcript entry 的追加与稳定 ID；派生摘要和词项索引记录 Session、覆盖 entry refs、版本及来源，更新派生数据不改写原 entry。Snapshot 组合摘要、索引、近期原文，继续遵守每次模型调用的来源/信任标签与 token 预算。索引先用查询优先实现，不引入向量数据库。
- [x] 每次模型调用持久绑定安全的 Snapshot 标识与来源版本：Session 历史、Journal 游标、Memory 范围/版本、可见工具定义、策略/提示模板、预算与压缩策略。纯 Loop 对同版本已提交事实可确定性重放；不承诺模型采样、外部效果或仅凭指纹复原完整 Prompt。来源删除、授权收缩或版本不兼容时受控拒绝/等待/明确降级，不静默替换。
- [x] Loop 决定何时更新摘要；Runtime 显式调度摘要模型调用、预留与结算同一 Run 预算，并防止摘要调用递归触发 AutoCompact。普通 Context 投影仍只作确定性裁剪，不强制生成摘要。
- [x] 对话搜索工具从可信 ExecutionContext 与应用层 Session owner/委托事实确定可查范围；模型参数只能包含查询词/有界结果数，不能指定其他 Session、tenant 或 subject。应用层逐次复验 ACL，只查授权原始 entry，返回有界原文片段与稳定引用；对外事件不携带检索原文。工具输出仍为不可信数据，不能授予权限。摘要过期时重建派生投影，不改写原文。
- [x] 对话检索若暴露给模型，只通过 W7 已验收的工具接入面装配 Session 所有的检索 Adapter；它读取本项目的 Transcript，不连接 OtakuNeko 业务 Service，也不为业务 Adapter 追加新 Core Port。
- [x] 用同一 Session 的多轮 Run 和长对话 Fake 证明：下一 Run 的 ContextSnapshot 使用已授权的摘要、索引、近期原文；模型可经受控搜索找回被摘要略去的原始片段；跨 Session/tenant 检索被拒绝。取消、摘要失败、预算不足时有界停止，不循环调用付费模型。
- [x] 在 `test_core_v2_architecture_e2e.py` 从 `SessionService.run()` 入口串起两轮会话、Fake 流式模型、完整工具提案、工具结果、下一模型调用和最终答复；分别注入结果事实与控制游标之间崩溃、Journal 结果提交失败、Transcript 助手消息写入失败。断言恢复只重放纯 Loop 转换，已执行工具不重投，下一 Snapshot 只含已提交 Observation，最终答复可从 Journal 修复进 Transcript。将此测试登记为最后一个相关实施 Batch 的必需验收项。

**完成判据：** 长对话能用“摘要＋索引＋近期原文”构造有界 Snapshot，并按权限检索到原文；恢复成本计账，原文不被摘要覆盖；三层贯通验收覆盖正常执行与三个故障窗口。

## 4. 验证、审查与交付

W0 已按用户指定映射到 Batch201；契约/fixture 门禁与 Runtime 功能门禁分开记录。后续每个工作包均按 [AGENTS.md](../../../AGENTS.md) 在 `backend/` 中执行；命令先显式确认当前目录。以下 W2 定向命令仅在对应测试文件创建后运行；`$BatchId` 必须设为已在 `backend/scripts/batches.json` 登记、且由用户指定的实际 Batch ID：

```powershell
Set-Location -LiteralPath 'backend'
Get-Location
uv sync --locked
uv run --locked python -c "import sys; print(sys.executable)"
uv run --locked python -m pytest tests/harness/contracts/test_core_v2_observation.py tests/harness/integration/test_core_v2_observation_restart.py -q
uv run --locked python -m ruff check src/harness_core src/harness_adapters tests/harness
uv run --locked python -m mypy src
uv run --locked python scripts/check.py --batch $BatchId
```

`Batch10` 是既有 G1 基线，不是 v2 工作包的验收 ID。用户指定新 Batch 后，先把该包的 required files/tests 加入 `backend/scripts/batches.json`，再运行该 Batch 的统一门禁；不得在 `batches.json` 尚不认识该 ID 时声称通过。定向功能测试、合同测试、安全测试、架构依赖审查与完整门禁均记录实际命令、退出码和 PASS/FAIL/NOT RUN；`backend/.venv` 以 `sys.executable` 核对，测试临时目录沿用 `.artifacts` 机制。W0 的文档/fixture 审查与后续运行门禁分别记载。遇本机 uv/Ruff 沙盒 DLL 或缓存权限问题，按仓库授权流程复跑原命令，不用全局 Python 替代。

最终统一 Review 重点：Run 状态单一写入者、Core 对业务/Provider SDK 的依赖方向、工具授权链、重复副作用、旧 Checkpoint 恢复、预算绕过、投影隐私、跨 Session 读写顺序。集中修复真实阻塞问题后做定向回归；每包在 `docs/reports/` 单独报告，不改写 Batch01–10 既有结论，也不自动提交 Git。

**整体验收场景：** 有逐块封闭证据的 Fake 完整工具块可在模型结束前启动；不完整块零派发；并发安全的两个读重叠而写形成屏障；工具/模型完成顺序可交换但下一轮只读取已提交结果；流失败、重启和取消不重复写；Observation 恢复前后一致；摘要可按引用检索回原文；对外事件无工具参数、原始检索结果、reasoning、凭据。真实 Provider 的提前派发仅在其逐块封闭能力经独立 smoke 验证后记录 PASS，否则如实记 NOT RUN/不支持。单 Worker 调度、估算 token 准入和本地版本检查分别保持其已说明的边界，不宣称跨进程锁、实际 token 硬上限或 exactly-once。

**跨工作包故障矩阵：** W0A 验证同键重放、预留后原文缺失、原文已写但 Run 未建、终态缺助手消息；W1 验证 `AcceptFact` 后崩溃、`CommitTransition` 失败及成功但派发前崩溃、`Finish` 事务失败；W5 验证流失败且工具已开始、结果早于/晚于 `ModelCompleted`、审批等待重启及授权或参数变化；W7 用 Fake 写能力验证效果已发生但回执丢失；W5/W8 验证取消后迟到结果；W9 验证版本不兼容、来源失效与 Snapshot 引用。各场景只按已提交事实判断下一步。多进程旧 owner 继续写入须由未来 lease/fencing ADR 验收，不属于本单 Worker v2。

### 架构完成门槛：图中的每条关键路径均需有证据

下表对应 [ARCHITECTURE.md 的三层关系图与目标时序图](../../../ARCHITECTURE.md#session--runtime--loop-的关系)。单个工作包通过不表示整张图已经落地；只有下列适用门槛都在各包 `docs/reports/` 报告中有实际运行证据，才能称 v2 目标架构完成。真实 Provider 不支持逐块封闭时，必须明确记录该 Provider 的提前派发能力为不支持，不能以 Fake 的通过替代真实能力声明。

| 架构断言 | 实施包 | 必须证明的行为 |
|---|---|---|
| SessionService 是应用层入口与历史 owner | W0、W0A、W1 | 认证归属、跨 tenant/Session 拒绝、单 Session 活动 Run 准入、两次顺序 Run 的历史冻结与延续；Core 对应用层零反向导入 |
| 用户消息持久化与重复请求 | W0、W0A | 稳定 user entry、准入阶段和活动槽位可恢复；原文缺失不从 digest 伪造，消息已写但 Run 未建仅以原 `run_id` 补投；同键异内容冲突 |
| Transcript 与 Journal 分开，最终答复可修复 | W0A、W1、W5、W9 | Journal 先提交终态；Transcript 写入失败由读取及至少一种主动触发器按已提交 `FinalAnswer` 幂等修复；原文不被摘要覆盖 |
| 终态与审批事实均可恢复 | W0、W1、W5 | 终态 RunState、RunResult/FinalAnswer、Checkpoint 与 durable event 在 CAS JournalCommit 中一致；审批请求/决定持久化且恢复时重验主体、参数摘要、权限与时效 |
| Runtime 是唯一 Run 驱动与状态提交者 | W1、W5、W6 | Loop、模型流任务、工具任务、Scheduler 都不能写 RunState；`AcceptFact` 与 `CommitTransition` 分次提交，后者同事务含游标与所需预留/Intent；`Finish` 同事务含终态结果；失败不派发，恢复不盲重投 |
| Loop 是可独立测试的纯策略 | W1、W8 | `Loop.transition` 只由事实与控制状态确定候选状态/意图；继续和等待选择在 Loop；无时钟、Journal、Provider、Tool I/O 依赖 |
| 模型提出提案，Runtime 才能受控执行 | W0、W4、W5、W7 | 部分工具名/JSON 不派发；已封闭提案经 Registry、Schema、Policy、必要审批与先提交 Invocation Intent，才进入 Fake Executor；外部能力只通过现有 Capability Adapter 接入面扩展 |
| 模型与工具 I/O 可重叠，状态提交串行 | W5、W6 | `tool_started < model_completed`；模型/工具完成次序可交换；在途工作未结清不能再次调用模型或成功结束；乱序结果按关联与提案顺序进入 Snapshot |
| Loop 按已提交事实判断轮次关闭 | W0、W1、W5、W6 | 分别核对模型流完成、提案集合封闭、必要工具结果齐备、下一轮前置条件；每条事实到达后纯转换；流仍开放或新增第二提案时保持等待，重启重放得到同一意图 |
| Observation 只来自已提交结果投影 | W2、W5 | 本轮与重启恢复后模型可见内容相同；提交失败不被 Loop 消费；未知写结果停在核对入口而非普通重试 |
| 每次模型调用使用受控上下文与同一预算 | W3、W8、W9 | 每次构建不可变 Snapshot 并绑定安全来源版本；累计预算不重置；授权搜索只返回允许的原文与引用；重放承诺仅限同版本纯 Loop 转换 |
| 故障、恢复和执行级重试各有唯一 owner | W0、W0A、W1、W3、W5、W7、W8 | Gateway/Executor 归一错误，Runtime 按 Journal/Checkpoint 恢复并执行重试门禁，Loop 只选逻辑继续；模型无响应默认不重试、未知写入先核对、确认未执行才以原 key/参数重投；取消后的迟到结果和版本不兼容可诊断 |

最终按真实 `SessionService.run()` 入口做一次贯通验收：两轮会话、Fake 流式模型、一个完整工具提案、一次工具结果、一次后续模型调用及最终答复；同时注入 Journal 提交失败和 Transcript 修复场景。其证据须同时覆盖上表，不以分别通过的低层单元测试代替。该验收可并入最后一个相关实施 Batch 的 acceptance 测试，并纳入其 `batches.json` 必需清单；未指定实施 Batch 前不提前创建空测试或声称 PASS。
