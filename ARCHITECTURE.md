# Harness Core — 架构基线 v1

> **状态：** 2026-10-28 的初始架构基线 Accepted；W0–W9 已接受对应 Core v2 Contract。各工作包的实现与验收状态只见 `docs/reports/` 对应报告；契约接受与代码实现状态分别记录。
> **目标：** 构建**独立、通用的 Harness Core**。OtakuNeko 旧代码只作为实现参考，不能决定新架构。  
> **配套规范：** [`CONTRACTS.md`](CONTRACTS.md)、[`ADR-0001.md`](docs/adr/ADR-0001.md)、[`MIGRATION.md`](docs/migration/MIGRATION.md)。  
> **统一执行目标（2026-11-16，2026-11-30 修订）：** [ADR-0019](docs/adr/ADR-0019-unified-runtime-task-query-and-context.md) 接受一个逻辑 MainRuntime、通用 Task Query、统一 Root/Child Run、只读上下文来源与缓存感知上下文；其中动态上下文来源已收敛为生命周期 `context.contribute` 单一扩展点（[ADR-0033](docs/adr/ADR-0033-unified-context-contribution.md)，2026-11-30）。它是目标设计，不改变既有 Batch 验收状态。
> **当前实施计划（2026-10-28）：** 按 [`Batch01–Batch16 计划`](docs/superpowers/plans/2026-10-28-harness-rebuild-batch01-16.md) 执行；原 B00–B18 与重排前计划已归档，不再指导执行。本文仍是架构语义基线，实际完成状态只以 [`docs/reports/`](docs/reports/) 的批次报告为准。P0/P1/P2 是历史能力分期，不代表当前 Batch 状态；Batch01–10/G1 已验收的证据见[阶段一汇总](docs/reports/PHASE1-ACCEPTANCE.md)。

## 一、目标与非目标

构建一个可独立安装的 Agent 执行内核：管理有界、可观测、经过授权的「模型 → 工具 → 反馈」循环。内核应能独立于 Web 前端、FastAPI、OtakuNeko 业务服务、特定数据库、Memory 实现及模型 Provider 演进。

**整个系统建立在三套协议上：**

1. **Execution Protocol（执行协议）：** 谁能运行、Session/Run/Step 生命周期、模型和工具决策、审批、预算、执行事实及恢复。
2. **Context Protocol（上下文协议）：** 从指令、会话历史、工具结果和可选记忆，构造每次调用模型的 `ContextSnapshot`，保留信任标签、来源与 Token 约束。
3. **Memory Protocol（记忆协议）：** Core 通过稳定 Port 查询跨会话知识；Memory Service 管理证据、结构化提案校验、合并、纠正、保留与存储；需 LLM 的语义提取由 Harness Run 执行，见 [ADR-0017](docs/adr/ADR-0017-personal-memory-learning-and-subagent.md)。

**首版不做：** 通用多 Agent Scheduler、动态 Skills/Agent 市场、Workflow DSL、凭未完成工具参数执行的推测式调用、分布式 Worker、向量数据库、通用插件生态、完整生产 UI，以及无明确范围的业务系统重写。后续目标中的通用 Task Query 有界队列不等于多 Agent Scheduler。完整、封闭且已校验的工具提案在模型响应结束前派发属于后续目标设计，不等于凭部分参数推测执行。第二阶段按已确认的多媒体 Backend 目标重建 Media Catalog/Library/Progress 和 Provider 系统；该范围不进入 Core。

## 二、目标架构

```mermaid
flowchart TB
    U[Applications / CLI / Web / SDK] --> T[Transport Adapter: HTTP / SSE / Local API]
    T --> A[Application / Auth: 认证与可信上下文]
    A --> SVC[SessionService: 会话归属、历史、准入]
    SVC -->|受信对话命令| R[MainRuntime / Agent Runtime: Run 状态的唯一控制者]
    BTP[受信任务生产者] -->|通用 Task Query| Q[Task Query 接纳与有界队列]
    Q --> R
    R -->|执行事实| L[Agent Loop: 单一有界决策策略]
    L -->|执行意图| R
    R --> C[Context Engine]
    C --> MR[MemoryReader Port]
    C --> CR[context.contribute 贡献扩展点]
    R --> M[ModelGateway Port]
    R --> D[Invocation Dispatcher]
    D --> G[Capability Registry]
    D --> P[Policy / Approval Port]
    D --> X[ToolExecution Port]
    R --> J[Run Journal / State / Checkpoint Ports]
    R --> E[Runtime Event Port]
    E --> O[Safe Trace / Metrics Projectors]
    M --> MP[Model Provider Adapters]
    X --> CP[Capability Adapters]
    MR --> MS[External Memory Service]
    CR --> CS[已注册的应用上下文来源]
    CP --> B[External Services / Local Resources]
    J --> S[(Harness-owned persistence)]
    B --> DB[(Domain-owned persistence)]
```

图中箭头表示依赖或协作，**不是必须拆成多个网络微服务**。Application/Auth 与 SessionService 属于 Core 外部应用层；它们确认会话和身份，Runtime 对受信上下文及 Run 命令继续复验。`MainRuntime` 表示统一控制职责，复用现有 Agent Runtime/Loop/Journal，而非新增第二套运行内核或要求一个全局 Python 单例。`harness_core` Python 包容纳内核及 Ports；具体 Adapter 在包边界外。初期可由单进程组合执行。Personal Agent 的通用记忆、学习任务与统一 Runtime 协作见[下文目标图](#personal-agent-service-的记忆模块目标设计)。

**G1 后 Core 独立迭代边界：** Batch01–10 已建立的 `CapabilityRegistry`、`ToolExecutionPort` 与按需使用的 `ToolReconciliationPort` 共同构成唯一的外部 Capability Adapter 接入面；本轮复用并验证该接入面，不新增同义 Port，也不交付 OtakuNeko 业务 Adapter、业务 Schema 或原生文件读写实现。Runtime 仍执行 Registry → Schema → Policy → 必要 Approval → 持久 Intent → Executor；外部服务将来通过 Adapter 接入时仍须复验资源权限。此范围见[Core v2 优化计划](docs/superpowers/plans/2026-11-05-harness-core-v2-runtime-loop.md)。

业务 Service / MCP Server 可与 Core 按[独立业务 MCP 接口约定](docs/compatibility/mcp-contract.md)并行开发，直接供标准 MCP 客户端使用；Harness 通过外部 Adapter 接入同一服务。独立服务验收不等待 Core，完整系统集成仍需各自安全门禁；具体依赖与 G2-S/G2-H 证据拆分见当前迁移计划。

### AI 能力的三类应用层调用模式（2026-11-29 固化）

Agent 是应用的通用智能执行能力，而不是所有 AI 功能的唯一入口。AI 能力按应用层契约分三类，共用同一套模型配置、Provider Adapter、可信身份、BYOK 传输、用量与错误基础设施，不引入多套执行内核：

| 模式 | 目的与生命周期 | 执行方式 | 聊天记录 | 输出契约 |
|---|---|---|---|---|
| **Infer（快速推理）** | 固定业务目的、无独立生命周期、页面内嵌 | 单次 Provider 调用，无工具探索；Context Engine `build_inference` 窄入口 | 不产生 | 服务端版本化用途固定指令与 schema；调用日志记录状态/耗时/usage/安全错误 |
| **Tasks（独立工具任务）** | 可多轮、按任务定义工具、后台任务生命周期 | 复用统一 Runtime/Task Query/Run Journal；模型可自行决定调用已授权工具 | 不产生 | 输出按任务 Profile 定义；结果只来自已提交终态 Run |
| **Agent Run（通用对话）** | 不一定固定目的、可多轮、动态工具 | Runtime + Loop + Context Engine，SSE 投影 | 产生 | 不强制固定 schema，由 Session/Transcript 承载 |

- 确定性业务流程的模型推理应优先通过有明确契约的 Infer 完成；需要工具探索、多轮决策或独立长任务时才使用 Tasks；开放式对话使用 Agent Run。
- 三类模式的服务端用途/Profile/预算只能由服务端注册与决定；浏览器提交的模型目标受登记目录约束，用户输入、Memory、ToolResult 不能提升为可信指令。
- 具体契约见 [CONTRACTS.md](CONTRACTS.md) §1.3、§8.2、§8.9；Infer/Tasks 实施见 [Agent 推理与任务计划](docs/superpowers/plans/2026-11-29-agent-inference-and-tasks.md)，内嵌媒介 AI 验收见 [MediaAssist 内嵌 AI 能力报告](docs/reports/MediaAssist-Inline-AI.md)。

## 三、模块职责与数据所有权

| 模块 | 应负责 | 不应负责 |
|---|---|---|
| `runtime` | 对话/Task Query/Child Run 的统一执行控制、Run 生命周期、唯一状态转换、取消、deadline、预算、恢复协调；目标包含通用 Task Query 有界接纳与派发 | 业务 CRUD、PersonalTask 状态、Prompt 拼装、模型厂商 SDK |
| `loop` | 根据已知执行事实和控制状态，纯粹选择下一执行意图；当前处理模型 Decision、待处理提案和结束 | 自行调用 Context/Model/Tool、直接写 RunStore、身份认证、独立签发审批 |
| `context` | 来源选择、信任/来源标签、顺序、每次调用的上下文预算与投影裁剪、不可变 `ContextSnapshot`；目标包含 `context.contribute` 动态贡献与 Run 基线 | 拥有原始会话或长期记忆、执行授权、私自发起模型摘要调用 |
| `models` | 模型无关的请求/响应/Stream Contract 和 Gateway Port | Core 内加载厂商 SDK、自动执行模型提出的工具 |
| `capabilities` | 版本化纯数据能力定义、静态 Registry、模型可见工具投影 | 判断具体资源所有权、导入旧业务 Capability 类 |
| `execution` | 参数校验、Policy、记录调用意图、适配工具、归一结果、处理未知副作用 | 直接写旧业务数据库、绕过 Policy、把模型输出当权限 |
| `policy` | 可信授权决策、Approval 申请与复验、风险/副作用策略 | 把权限交给 Prompt 或模型输出决定 |
| `state` | Run journal、状态、版本化 Checkpoint、Invocation facts、Replay Ports | 业务事实、没有证明的全局 exactly-once 承诺 |
| `events` | 版本化内部事件、durable/ephemeral 划分、安全投影 | 把 UI SSE 或 Trace 当成权威运行状态 |
| `observability` | 安全 Trace、Metrics、延迟、可确认的用量及成本 | 修改 RunState、默认存储原始 Reasoning |
| `memory` | `MemoryReader`/Query Contract、作用域和来源约束 | Core 内 SQL、Embedding、提取 Worker、长期记忆数据表 |
| Transport/Composition Adapter | 装配各 Port、认证、Command/Event 转换、业务集成 | 直接决定 Loop 路径、越过 Runtime 修改 Run |

**Session ≠ Run ≠ Step ≠ Event。** Session 表示会话连续性；Run 是一次受管理的执行；Step 是模型/工具/控制操作；一个 Step 可产生多个 Event。具体契约见 `CONTRACTS.md`。

### 统一 MainRuntime 与通用 Task Query（目标设计）

`MainRuntime` 是一套确定性的控制协议：对话经 SessionService 取得受信历史投影，独立后台任务经 Core 的通用 Task Query 接纳，父 Run 的临时委派经 Runtime 创建 Child Run。三种入口最终使用同一 Run/纯 Loop/Journal/工具执行链。Main Agent 是对话 Profile，不是后台 Task Query 必经的 LLM；独立 Task Run 没有隐含父对话，也不自动继承 Session 历史。Task Query 是接纳信封，不能把当前要求 `session_id` 和用户输入的 `RunRequest` 原样当作后台请求。

Core 拥有通用 Task Query 的稳定请求标识、幂等接纳、依赖/互斥声明的通用检查、有界派发、Run 关联、状态与可重放 RunOutcome；持久化经外部 State Adapter。生产者拥有业务任务、合并规则、来源证据与结果解释。Personal Service 的 PersonalTask/AnalysisTask 是业务工作项，Coordinator 只提交 Task Query 并消费结果，不复制 Core 队列、Journal 或审批。任务生产者可用 Outbox 跨存储可靠提交，但提交确认丢失时必须核对原接纳记录；Run 成功不等于领域提交成功。父 Run 的 Child Run 走受控委派，不先落到 PersonalTask 队列。

受信应用注册版本化 Profile，描述输入输出、上下文策略、工具需求、委派和预算限制；Profile 不赋予权限。生产者可声明任务依赖、互斥、并行与优先级，Runtime 只执行可信通用声明及资源上限，业务合并由生产者完成。当前单 Worker 约束继续有效；跨进程 Worker 需另行证明 lease/fencing、接管和恢复。详情及旧决策关系见 [ADR-0019](docs/adr/ADR-0019-unified-runtime-task-query-and-context.md) 与 [CONTRACTS.md §8](CONTRACTS.md)。

| 先行契约 | 已确定的边界 |
|---|---|
| Run 执行权 | 初期一个 composition/process 拥有同一 Journal 的派发与执行权；同进程可管理多个 Run，第二个执行进程须先具备 lease/fencing。 |
| Journal-first | 已接纳事实先持久化，Runtime 以 CAS 提交状态/游标/Intent；外部副作用只在稳定 Intent 提交后派发，未知结果按原 Invocation 核对。 |
| Task Query | 受信生产者稳定提交键、Core 生成 query ID、每 Query 至多绑定一个 Root Run；接纳与 Run 绑定可在重启后核对。 |
| 权限边界 | 服务端可信 actor/subject/delegation；接纳、派发、读取、恢复和实际工具投递均复验，撤销阻止新的受保护动作。 |
| 上下文来源 | Session History 由 Transcript owner 持有并按授权版本读取；Run Facts 来自 Journal 已提交事实，二者在 Snapshot 中分别追踪。 |
| Memory 数据 | L3 原文归来源 owner，L2 证据、L1 接受的事实/推断和 L0 派生投影各有版本与来源追踪。 |
| 遗忘 | Memory Service 持久约束并即时阻止后续注入、检索和重新学习；原始来源物理删除由其 owner 单独处理。 |

可执行的事务和身份语义见 [CONTRACTS.md §8](CONTRACTS.md)，记忆与遗忘的目标细节见 [Personal Memory v2 §8](docs/contracts/personal-memory-learning-v2.md)。

### Session / Runtime / Loop 的关系

**SessionService 是 Core 外部的应用层入口；Runtime 是一次 Run 的唯一执行驱动者和状态提交者；Loop 是 Runtime 调用的纯控制策略。** 一个 Session 可以先后包含多个 Run；当前准入契约规定同一 Session 同时最多有一个活动 Run。Runtime 通过受信命令接收会话引用与已授权的历史投影，Core 不反向导入 SessionService。Session 历史不代替 Run Journal，Loop 控制状态也不代替 RunState。

```mermaid
flowchart TB
    U[用户请求] --> A[Application / Auth：认证身份]
    A --> SS[SessionService：归属、准入、历史]
    SS -->|受信 Run 命令 + 授权历史投影| R[Runtime：唯一执行驱动与 Run 状态提交]
    R -->|已提交事实 + Loop 控制状态| L[Loop：纯控制策略]
    L -->|候选控制状态 + 下一步意图| R
    R --> C[Context Engine：每次构造 ContextSnapshot]
    R --> M[Model Gateway：模型响应或完整工具提案]
    R --> T[Registry / Policy / Approval / Executor：受控工具执行]
    R -->|提交、加载与恢复| J[(Run Journal / Checkpoint：执行事实)]
    SS --> H[(Transcript：原始会话历史)]
    J -.->|已提交的 FinalAnswer 可供幂等修复| SS
```

图中 **Runtime ↔ Loop 是一次执行内部的事实/意图交互，不是两套模型或工具 I/O 循环**。模型根据本次 `ContextSnapshot` 和可见工具定义提出工具名、参数或最终答复；Loop 不猜测工具、不授予权限。Runtime 对 Loop 意图执行预算、取消、deadline、Policy 和恢复约束检查，负责必要的预留、Invocation Intent、结果与终态提交。业务服务仍独立验证资源 ACL。

**v2 目标提交协议：** Runtime 先用 `AcceptFact(run_id, fact_id)` 幂等接纳归一化结果或完整提案 → Loop 只消费已提交事实并纯计算候选控制状态/意图 → Runtime 在**同一个 Journal CAS 事务**中提交 `CommitTransition`：新 LoopState、已消费事实游标、对应的必要预算预留、Step/ModelCall/Invocation Intent 与 durable event → 提交成功后才派发相关 I/O。`Finish` 也只是候选意图；其提交事务必须同时包含终态 RunState、RunResult、适用的 FinalAnswer、Checkpoint、最终事实游标和 durable event，不能先消费游标再单独提交结果。`AcceptFact` 成功但 `CommitTransition` 失败时，从 Journal 按事实 ID 和游标重算纯策略，不派发 I/O；`CommitTransition` 成功但派发回执缺失时，不能据此认定写工具未执行，须按原 Invocation 核对。这是两次**持久提交**，不是要求把 Loop 计算置于数据库事务中。Observation 只从已提交结果投影进入下一次 `ContextSnapshot`。W0 已接受此基础原子边界；现行 v1 尚未实现它。

**v2 会话接纳边界：** 准入去重沿用有效 Contract 的 `(tenant_id, principal_id, session_id, client_request_id)`；同键同规范输入返回原 Run，同键不同输入拒绝。SessionService 在启动 Run 前持久化稳定 `run_id:user` 消息、会话历史版本、活动槽位和可恢复的准入/启动命令记录。由于 Transcript 与 Journal 分库，目标采用两段幂等接纳与补偿：保留的准入记录可核对缺失的用户 entry、未创建的 Run 和活动槽位；缺原文时不得从请求摘要伪造消息，缺 Run 时不得创建第二个 `run_id`。冻结的是历史引用及顺序，不是永久授权；恢复和派发仍重新验证身份、委托与资源权限。此基础契约由 [ADR-0015](docs/adr/ADR-0015-session-admission-and-transcript-recovery.md) 与 [Session 准入 Contract](docs/contracts/session-admission-v2-proposal.md) 接受，运行时实现待 W0A。

| 层 | 拥有的事实或控制 | 边界 |
|---|---|---|
| SessionService | Session owner、原始 Transcript、会话历史读取与 Run 准入；终态后按已提交 `FinalAnswer` 幂等补写助手消息 | 不决定 Loop 路径，不直接修改 RunState；Transcript 与 Journal 不共享事务 |
| Runtime | 可信 `ExecutionContext` 复验、RunState、预算、取消、deadline、执行调度、Journal/Checkpoint 与恢复 | 是唯一 Run 状态转换者；外部任务只能返回信号或结果，不自行提交状态 |
| Loop | 根据已接纳事实和可恢复的控制状态，提出调用模型、处理已就绪提案、等待、继续、恢复或结束等意图 | 不访问时钟、Journal、Context/Model/Tool I/O，不生成权威 ID 或授权 |

一次请求的**目标时序**如下；完整工具提案在模型仍输出时就绪及并发工具任务仍属于后续 v2 实施目标。W0 已接受 Loop 事实、终止语义与 Observation 基础 Contract；Batch204 已为新 ToolResult 实现提交前统一的版本化 Observation 投影，旧的无版本 Journal 结果继续按 v1 规则重放，详见 [Batch204 报告](docs/reports/CoreV2-W2-Batch204.md)。

```mermaid
sequenceDiagram
    actor U as 用户
    participant S as SessionService
    participant H as Transcript / Admission
    participant R as Runtime
    participant L as Loop
    participant C as Context Engine
    participant M as Model Gateway
    participant T as 工具执行链
    participant J as Journal
    U->>S: 在 Session 中提交请求
    S->>S: 核对归属与 scoped 请求去重、冻结授权历史版本
    S->>H: 幂等保存用户 entry 与可恢复准入记录
    H-->>S: 稳定 run_id、entry_id 与活动槽位
    S->>R: 受信 Run 命令 + 历史投影
    R->>J: 提交初始 RunState / durable event
    R->>L: RunStarted + 控制状态
    L-->>R: CallModel 意图
    R->>C: 请求本次上下文投影
    C-->>R: 不可变 ContextSnapshot
    R->>J: 提交控制状态、事实游标和模型调用预留
    R->>M: 使用 ContextSnapshot 调用模型
    alt 模型直接完成
        M-->>R: 完整模型响应
        R->>J: 先提交模型结果事实
        R->>L: ModelResponseAccepted
        L-->>R: Finish 意图
        R->>J: CAS 原子提交终态、RunResult、FinalAnswer、Checkpoint、最终游标与事件
    else 工具块经协议确认已封闭
        M-->>R: ToolProposalReady
        R->>J: 先提交完整提案事实
        R->>L: 已提交的完整提案事实
        L-->>R: InvokeTool 意图
        R->>T: Registry、参数校验、Policy、必要审批
        R->>J: 提交控制状态、事实游标和稳定 Invocation Intent
        R->>T: 调度执行
        Note over M,T: 模型继续输出与工具执行可重叠；完成次序可交换
        M-->>R: ModelCompleted
        R->>J: 先提交模型结束事实
        R->>L: ModelCompleted
        L-->>R: WaitForInFlight 意图
        R->>J: CAS 提交等待状态、已消费游标与事件
        T-->>R: ToolResult
        R->>J: 先提交结果与可见投影
        R->>L: ToolResultCommitted + Observation
        L-->>R: 必要结果齐备后 CallModel 意图
        R->>C: 请求下一轮上下文投影
        C-->>R: 包含已提交 Observation 的新 Snapshot
        R->>J: 提交控制状态、事实游标和下一调用预留
        R->>M: 使用新 Snapshot 继续调用模型
        M-->>R: 完整最终响应
        R->>J: 先提交模型结果事实
        R->>L: ModelResponseAccepted
        L-->>R: Finish 意图
        R->>J: CAS 原子提交终态、RunResult、FinalAnswer、Checkpoint、最终游标与事件
    end
    R-->>S: 已提交的 Run 结果
    S->>H: 幂等追加或修复 Transcript 助手消息
    S-->>U: 返回结果
```

模型流消费与工具任务在 v2 可以同时进行 I/O，但**事实接纳与 Run 状态提交由 Runtime 串行协调**。模型流结束与必需工具结果提交之前，不得发起下一次模型调用或成功结束 Run；未知写入结果进入核对，不能作为普通失败交给 Loop 盲目重试。SessionService 只在会话边界与 Runtime 协作，不进入每次 Loop 转换。v2 基础事实/意图与提交顺序已由 W0 写入 [有效 Contract](CONTRACTS.md)，实现仍按对应 Batch 验收。

#### 流式轮次何时可以推进（v2 目标）

每当 `ToolProposalReady`、`ModelCompleted`、`ToolResultCommitted` 或已提交的拒绝/等待处置到达，Runtime 按事实 ID 将它交给 `Loop.transition`；Loop 不等到所有异步任务结束才一次性读取事实。Loop 控制状态按 `model_call_id` 记录模型流状态、已就绪提案及其关联处置、已消费事实游标。**工具先完成或模型先完成，判断结果应相同。**

| Loop 判断的问题 | 可依赖的已提交证据 | 未满足时 |
|---|---|---|
| 当前模型流是否成功完成？ | 对应 `model_call_id` 的 `ModelCompleted`；`ModelStreamFailed` 是失败事实，不能当作成功结束 | 等待，或按已冻结恢复策略提出恢复意图 |
| 本轮是否仍可能产生新工具提案？ | 当前流成功关闭后，才确认提案集合封闭；单个 `ToolProposalReady`、可解析 JSON 或客户端断连均不构成封闭证据 | `WaitForInFlight`，不发起下一模型调用 |
| 必要工具结果是否齐备？ | 每个已提交提案按 `(model_call_id, proposal_index, invocation_id)` 关联已提交 `ToolResult`，或有已提交的拒绝处置；待审批、在途调用和未知副作用未结清 | `WaitForInFlight` 或等待审批/核对；不把未知写入当普通失败重试 |
| 是否可进入下一轮？ | 模型流成功完成、提案集合封闭、必要结果齐备且模型 Decision 要求继续 | 候选 `CallModel`；Runtime 再检查取消、deadline、预算、授权并提交下一调用预留。最终答复走候选 `Finish` 和 Runtime 终态检查 |

```mermaid
flowchart TD
    F[Runtime 交付一条已提交的轮次事实] --> L[Loop.transition 更新候选控制状态]
    L --> M{模型流成功完成？}
    M -->|否：仍在输出| W[WaitForInFlight]
    M -->|否：失败| X[有界恢复候选或失败]
    M -->|是| P{本轮提案集合已封闭？}
    P -->|否| W
    P -->|是| T{所有必要提案已有已提交处置？}
    T -->|否| W
    T -->|是| Q{仍有审批或未知副作用？}
    Q -->|是| V[等待审批或核对]
    Q -->|否| D{已接纳的模型 Decision}
    D -->|invoke| C[候选 CallModel]
    D -->|final 且无冲突提案| E[候选 Finish]
    C --> R[Runtime 复验并 CAS 提交游标与调用预留]
    E --> Z[Runtime 复验并 CAS 同事务提交终态结果与游标]
```

这张图只描述 Loop 的**候选控制判断**：即使四项都满足，Runtime 仍有最终安全否决权；`final` 与同一调用内已接纳提案冲突时记录模型协议错误，不能让 Loop 把未结算副作用变成成功答复。W0 已接受 LoopFact、终止证据和版本边界；当前 v1 代码仍按完整响应后的 `invoke|final` 语义运行。

#### W8 两种有界继续路径（Batch210）

“归一化结果”是 Provider Adapter 转换成 Core 契约后的 `ModelCompleted(ModelResponse)` 或 `ModelStreamFailed` 等受控事实；结构校验不会让模型文本或工具参数获得信任和权限。只有模型流完整结束、最终 `ModelDecision` 与已就绪提案一致，`ModelCompleted` 才作为成功结束本次模型调用的证据；**模型调用成功关闭不等于 Run 已完成**。

```mermaid
flowchart TD
    A["一次模型调用<br/>Runtime 校验流事实"] --> B{"受控终结事实"}
    B -->|"ModelCompleted + FINAL"| Finish["Loop 提出 Finish<br/>Runtime 复验并提交 Run 终态"]
    B -->|"ModelCompleted + INVOKE"| Settled{"提案结果或拒绝全部提交？"}
    Settled -->|"否：工具、审批或核对中"| Wait["等待新事实"]
    Wait --> Settled
    Settled -->|"是"| Next["Loop 提出 CallModel<br/>普通 next_turn"]

    B -->|"ModelStreamFailed：context_length_exceeded"| Eligible{"流已打开，且无文本、<br/>工具块或已接纳提案？"}
    Eligible -->|"否"| NoRecovery["不续写；先结算已派发工具<br/>未知效果进入核对"]
    Eligible -->|"是"| Used{"本 Run 已恢复过？"}
    Used -->|"是"| Exhausted["失败：context_recovery_exhausted"]
    Used -->|"否"| Recover["Loop 提出 RecoverContext<br/>Checkpoint 记为一次"]
    Recover --> Half["可用输入额度减半<br/>输出预留不变"]

    B -->|"其他失败或无完成事实"| NoRecovery
    Next --> Guard["Runtime 检查取消、deadline 与同一 Run 预算<br/>分配新 model_call_id"]
    Half --> Guard
    Guard -->|"不允许"| Stop["预算耗尽、取消或超时<br/>Run 受控终止"]
    Guard -->|"允许"| Snapshot["Context Engine 构造新 ContextSnapshot"]
    Snapshot -->|"必要内容放不下"| Capacity["失败：context_capacity_exceeded"]
    Snapshot -->|"可构造"| A
```

工具提案可在 `ModelCompleted` 前经最终性校验后开始执行，但下一次模型调用须等待模型流成功结束及提案全部结算。Context recovery 最多一次；较小输入额度沿用到本 Run 的后续调用。`finish_reason=length`、`content_filter` 和 `unknown` 不单独触发续写。具体规则见 [W8 Contract](CONTRACTS.md)；实施与验收见 [Batch210 报告](docs/reports/CoreV2-W8-Batch210.md)。

### Runtime / Loop 职责细化（2026-11-04）

**SessionService 管会话连续性；Loop 根据执行事实选择下一步动作和继续策略；Runtime 在权限、预算与生命周期约束下驱动执行，并提交权威事实。** Loop 是程序中的控制策略，不是另一个 LLM；调用哪个工具、使用什么参数由模型根据 ContextSnapshot 和工具定义提出。

**现行分工**以 `CONTRACTS.md` 为准：Runtime 驱动模型与工具 I/O、检查预算和权限、提交 Run 事实；Loop 根据完整模型响应及待处理提案返回执行意图；Context Engine 对每次模型调用生成不可变 Snapshot，可按既定预算策略裁剪投影。

**后续目标**包括 Continue site 扩展、完整工具提案就绪事件、流式期间工具调度与 AutoCompact。下表的“目标”行实现状态只以 `docs/reports/` 为准；W0 冻结 W0A–W3 基础 Contract，W4–W9 增量语义已接受。具体数据流见 [Runtime / Loop 与流式执行设计](docs/superpowers/specs/2026-11-04-runtime-loop-streaming-design.md) 与[实施计划](docs/superpowers/plans/2026-11-05-harness-core-v2-runtime-loop.md)。

| 状态 | 问题 | 谁负责 |
|---|---|---|
| 现行 | 这是谁的会话？历史有哪些？ | SessionService；Runtime 仍复验命令与可信上下文 |
| 现行 | 这个 Run 是否允许创建、恢复或取消？ | Runtime；SessionService 协调会话归属与准入 |
| 现行 | 普通 Context 投影如何容纳预算？ | Context Engine 在既定策略内选择、裁剪、构造 Snapshot；Runtime 调用并计量 |
| 目标 | 何时启动模型摘要或上下文超限恢复？ | Loop 选择策略；Runtime 调度和计量；Context Engine 构建新 Snapshot |
| 目标 | 模型输出截断后续写还是结束？ | Loop 按修订后的明确策略选择；当前仍遵循 normalized decision 契约 |
| 现行 | 是否还有待处理工具？何时再次调用模型？ | Loop 根据完整模型 Decision 和已知 Observation 选择 |
| 目标 | 流中工具提案是否完整且不可变？ | Model Adapter / Gateway 按 Provider 协议确认；不能凭工具名或部分 JSON 投递 |
| 现行 | 工具是否允许调用、是否需要审批？ | Policy / Approval，由 Runtime 强制执行；业务 Service 仍检查资源 ACL |
| 目标 | 工具何时获得并发执行槽？ | 受 Runtime 约束的 ToolScheduler；不是多 Agent Scheduler |
| 现行 | 工具参数、输出如何验证？ | Schema 验证与统一 Executor |
| 现行 | 预算预留、结算、deadline、取消 | Runtime；token 准入按 `actual_known + estimated_unknown + reserved` 跨调用累计，Provider 实报可能超过预留或上限 |
| 现行 | Invocation ID、幂等键、执行事实提交 | Runtime 协调执行与持久化模块 |
| 现行 | 外部效果未知后是否允许重投？ | Runtime 的恢复与核对协议，不由普通继续策略决定 |
| 现行 | Run 是否真正进入终态？ | Runtime；Loop 仅提出结束意图 |
| 现行 / 目标 | 原历史如何保存？摘要与索引如何构建？ | SessionService 保留原文；目标 AutoCompact 的派生摘要与索引由 Context Engine 选择，模型摘要由 Runtime 调度 |

#### Continue sites 的候选分工（未生效）

下列名称来自 Claude Code 设计参考，只表示待裁决的继续原因，**不表示必须照搬七个分支**。其中 `next_turn` 对应现有工具后继续的行为，其余仍需确定触发条件、失败语义与 Contract；`stop_hook_blocking` 明确暂缓。Runtime 可以因取消、deadline、预算或授权约束拒绝执行意图；Loop 不做 I/O、不创建权威 ID、不提交 Run 状态。未来策略控制状态须与相应执行事实协调持久化。

| Continue site | Loop 负责 | Runtime / 执行模块负责 |
|---|---|---|
| `next_turn` | 本轮模型流结束、工具结果齐备后进入下一轮 | 确认必要结果已提交；未知副作用先进入核对 |
| `collapse_drain_retry` | 选择折叠恢复 | 调用 Context，形成新 Snapshot |
| `reactive_compact_retry` | 选择更强压缩，限制恢复次数 | 显式调度摘要调用、计入预算、提交结果 |
| `max_output_tokens_escalate` | 判断是否尝试提高输出额度 | 检查 Provider 能力与预算，不硬编码厂商额度 |
| `max_output_tokens_recovery` | 判断是否续写及次数 | 构造受控调用、执行并记录；不重投已执行工具 |
| `stop_hook_blocking` | 将来消费完成检查反馈 | 本阶段暂缓，不接入 Stop Hook / goal 等机制 |
| `token_budget_continuation` | 在约定语义下选择继续 | 累计准入不得因压缩或恢复重置；实报超限后阻止后续调用，但不能撤销本次 Provider 超额消耗 |

#### 故障、恢复与重试的位置

上表的 Continue site 只表示**逻辑上的下一步或模型续写**；同一次模型请求或工具 Invocation 的再次投递是**执行级重试**；进程重启后根据 Journal 继续 Run 是**恢复**。三者共用 Run 预算和已提交事实，但决策边界不同。原始异常先由 Model Gateway / Tool Executor 归一，Runtime 分类、持久化并强制安全约束；Loop 只消费已提交的、足以支持策略判断的事实，不决定副作用是否可以重投。

| 场景 | 决策与执行位置 | 允许的结果 |
|---|---|---|
| 请求重复、会话历史或最终答复缺失 | SessionService 核对 owner/tenant 与请求去重；原始用户消息在启动 Run 前以稳定 entry ID 追加到 Transcript；终态答复以 Journal 的 `FinalAnswer` 幂等修复 | 同一请求返回既有 Run，不新建执行；用户原文缺失时不能仅凭 Journal 摘要重造，须停止并核实；助手消息可从已提交答复修复 |
| 模型失败、中断或流断开 | Gateway 归一失败及是否已启动；Runtime 结算调用、在途工具和预算并提交事实；Loop 仅在版本化策略允许时选择新的模型调用 | 已启动但无响应事实默认不重试；显式恢复须新 `model_call_id`、受控次数和剩余预算；已派发工具不重投 |
| 已知的只读工具失败 | Executor 返回有类型结果；Runtime 依据能力 `retry_class`、失败类别、预算和 deadline 决定是否重试同一 Invocation | 只在契约证明安全时重试；否则提交失败反馈供 Loop 判断下一步 |
| 写入或外部副作用结果未知 | Runtime 保留原 Invocation、参数摘要和幂等键，提交 `unknown_outcome` / `waiting_reconciliation`；查询或人工核对由受控 Adapter 提供证据 | `confirmed_succeeded` 只补记结果；`confirmed_not_applied` 经重新授权后才以原 key/参数重投并增加 attempt；仍未知则继续等待核对 |
| Journal 提交失败或进程重启 | Runtime 停止依赖暂态状态，从 Journal/Checkpoint、已消费事实游标和待处理 Intent 重建；恢复时重新核对身份、权限、版本、deadline 和预算 | 已提交事实可重放纯 Loop 转换；未决副作用先核对；没有持久证据不能声称已完成或安全重试 |
| 取消、deadline、预算耗尽 | Runtime 强制阻止新 I/O 并提交合法状态；已启动工具按真实结果结算，未知写入保留核对事实 | Loop 的继续意图不能绕过这些边界；客户端断连不等于 Run 取消 |
| 准入已占槽但用户原文或 Run 缺失 | SessionService 按持久准入阶段核对 Transcript 与 Journal；原文缺失只能等待同键同内容重试或明确失败并释放槽位；原文已提交则以原 `run_id` 重投受信命令 | 不从摘要重建用户原文，不再建第二个 Run；保留已接受消息与可诊断状态 |
| 模型流失败但已有提前派发工具 | Runtime 提交 `ModelStreamFailed`，停止接纳新提案，逐一结算已接纳提案、审批和已派发 Invocation；Loop 只在这些事实齐备后评估有界恢复 | 失败流不等于成功关闭；未知写结果停在核对，不能提交成功终态或重投 |
| 审批等待与恢复 | Runtime 持久化审批请求、决定及绑定；派发前重验审批者、规范参数摘要、资源版本、权限和 deadline | 旧审批不得覆盖变更后的调用；业务 Local Merge 的确认仍由业务服务独立验证 |
| 取消或终态之后的迟到工具结果 | Runtime 将迟到回执与原 Invocation 关联并记录/核对真实效果，必要时修正可查询诊断状态 | 不重新进入 Loop 成功路径，不以客户端断连触发取消 |
| 部署升级或来源失效 | Runtime 核对 Checkpoint/策略/工具定义版本及 Context 来源引用；兼容迁移明确时才恢复 | 不兼容或授权收缩时受控阻止或降级，并保留 Journal 与未决效果核对入口 |

恢复时序沿用同一 Runtime 权威，恢复触发器不直接修改 RunState；下图是**单 Worker 范围内的 v2 目标**，不是已实现的跨进程租约接管：

```mermaid
sequenceDiagram
    actor C as 已认证恢复请求或重启触发
    participant S as SessionService / Auth
    participant R as Runtime
    participant J as Journal / Checkpoint
    participant T as 工具核对 Adapter
    participant L as Loop
    participant H as Transcript
    C->>S: 请求恢复 run_id
    S->>S: 核对 Session owner、actor 与委托
    S->>R: 受信 resume 命令和新 ExecutionContext
    R->>J: 读取 RunState、Checkpoint、后续事实及命令回执
    J-->>R: 状态版本、事实游标、未决 Invocation
    R->>R: 复验身份、策略、deadline、预算和版本
    alt 已是终态
        R-->>S: 返回已提交 RunResult / FinalAnswer
    else 已提交事实可安全推进且无未决效果
        R->>L: 按游标交付尚未消费的已提交事实
        L-->>R: 候选控制状态与意图
        R->>J: CAS 同事务提交控制状态、游标与所需预留或 Intent
        Note over R,J: 事务成功后才启动新 I/O；失败只重算纯策略
    else 模型已启动但无响应事实且无未决工具
        R->>J: 结算已用调用与预算，记录中断事实
        Note over R,L: 默认不重试；仅显式版本化恢复策略可提出新 model_call_id
    else 存在未决工具调用
        R->>T: 按原 Invocation 查询或核对效果
        alt 已确认成功
            T-->>R: confirmed_succeeded
            R->>J: 提交结果事实；不重投工具
        else 已确认未执行且重新授权通过
            T-->>R: confirmed_not_applied
            R->>J: 提交核对证据与原 Invocation 的新 attempt
            R->>T: 使用原 key 与参数受控重投
        else 仍无法确认
            T-->>R: unknown
            R->>J: 保留 waiting_reconciliation
        end
    end
    opt Journal 已有终态但 Transcript 缺助手消息
        S->>J: 读取已提交 FinalAnswer
        J-->>S: 最终答复
        S->>H: 使用稳定 entry ID 幂等修复
    end
```

**已接受的单 Worker 生命周期目标。** 执行任务退出时，由独立的监督流程读取 Journal。启动和周期扫描负责发现失去执行者的可推进 Run。手动恢复与自动扫描共用 Runtime 的执行权入口，旧执行者退出后才可接管。Runtime 依据已提交事实决定继续、等待或终止，并保留原 Invocation 的未知效果核对路径。详见 [ADR-0022](docs/adr/ADR-0022-run-execution-ownership-and-recovery.md) 与 [Execution Contract §8.8](CONTRACTS.md#88-run-执行归属与恢复)。

**跨进程执行租约与接管尚未纳入当前单 Worker v2 承诺。** `RunState` 的 CAS 只能防止同一版本的并发状态提交，不能阻止失去租约的旧进程继续产生外部副作用。若将持久租约提升为实施范围，须先修订 ADR/Contract，定义租约 owner、过期与续约、fencing token 在 Journal/Executor/业务写边界的验证、接管前未决 Invocation 核对，以及旧进程恢复写入的拒绝测试；不得只在时序图中增加“申请租约”箭头。

#### AutoCompact 边界

用户确认的目标形式是**生成摘要 + index + 近期原文，需要细节时搜索原始对话**。这组职责专指 AutoCompact，不要求每次普通 Context 构建都生成摘要或执行检索。

- Transcript 所属服务保留原始历史；摘要与 index 是带来源引用的派生数据，不覆盖原文或 Journal。
- Loop 决定何时需要摘要更新或上下文恢复；Context Engine 选择摘要、索引和近期内容，并构建有界 Snapshot。
- Runtime 显式调度摘要模型调用，计入预算并记录事实；Context Engine 不私自调用模型。摘要调用须避免递归触发自身的 AutoCompact。
- 对话检索工具在当前可信 Session / 授权作用域内搜索，返回原文片段与稳定引用；检索结果仍是不可信数据，不授予权限。
- **C1–C5 已实现的目标形态（2026-11-23）：** ① `ContextBuilder.evaluate()` 与 `build()` 共用同一确定性 plan，四态预算压力（ok / deterministic_compaction_available / llm_summary_required / uncontainable）驱动主动压缩决策；Provider 窗口来自受信能力或显式配置，生产路径不再假设 1M 窗口，W8 `context_length_exceeded` 只在 Adapter 可证明场景产生。② 同 Run 内 Runtime 可显式调度摘要模型调用，摘要完成后立即按 entry_refs 重建可见历史与 Snapshot（不再等下一次 Run 投影），原始 Transcript/Journal 不变，旧原文仍可经 `session.conversation.expand` / `tool_result.read` 回读。③ 压缩全过程以 `CompactionOperation`（稳定 `operation_id`）与 `context.compaction.started|progress|completed|failed` durable 事件公开，事件与 Journal fact 同一提交边界、只含安全元数据。④ 压缩边界使私有 Provider continuation 失效并降级为合法新续接段（`continuation_degraded`），不得伪造 reasoning/签名。⑤ ToolResult 原文在投影会丢失必要内容时写入可失效 Artifact，删除/撤销后旧引用不可读，Journal 恢复/对账事实不被删除。⑥ 崩溃窗口以已提交事实恢复：摘要 started 后结果未知 `context_summary_unknown`、completed 后应用摘要缺失 `context_summary_persistence_missing`，均不重放写工具、不重置 Run 预算。设计与验收依据：[ADR-0025](docs/adr/ADR-0025-tool-result-artifacts-and-retrieval.md)、[ADR-0026](docs/adr/ADR-0026-compaction-operation-lifecycle-and-events.md)、[ADR-0027](docs/adr/ADR-0027-context-budget-evaluation-and-proactive-autocompact.md)、[ADR-0028](docs/adr/ADR-0028-same-run-auto-compact-and-continuation-boundary.md)。

### Backend 业务边界（Batch11–13）

采用 [ADR-0003](docs/adr/ADR-0003-business-service-boundary.md)、[ADR-0005](docs/adr/ADR-0005-media-identity-and-progress.md) 至 [ADR-0010](docs/adr/ADR-0010-media-plans-calendar-and-legacy-schedule-import.md)，并以 [ADR-0012](docs/adr/ADR-0012-external-media-readonly-and-local-merge.md) 覆盖其中被取代的外部回写/自动拉取语义；ADR-0004 已被取代。Identity/User Service 是唯一本地账号与认证主体，Harness 消费可信 actor/subject/delegation，不拥有登录；HTTP/MCP 共用 Service。SQLite 与 PostgreSQL 是正式业务数据库，各实例显式择一。旧已知测试库不迁入，另有经确认真实快照的一次性 importer；不建长期 API 兼容层。业务开发和 G2-S 不等待 G1。

| Owner | 数据与生命周期 |
|---|---|
| Media Catalog | 多媒体内部身份、名称/别名、粒度/关系与来源资料；各来源独立存储/刷新，私有本地媒体有 owner ACL |
| Media Library / Progress | 用户独立收藏状态、个人评分/标签与类型化观看/阅读进度；引用内部 media_id，无 Provider 仍能运行 |
| Account Connector / Local Merge | 外部账户只读绑定、不可变远端快照、用户确认的本地字段合并与收据；不修改远端业务数据、不接管本地 Library 生命周期 |
| Calendar / Users / Settings | 内部媒体引用的来源播出、用户媒体计划、日历事件和消费活动彼此独立；Identity/User Service 管本地用户、认证身份、会话与配置 |
| Memory Service | 允许的用户长期偏好/记忆及纠正/删除/保留；不成为 Catalog/Library/镜像的权威 |
| Harness Journal | Run/Invocation/Approval/Checkpoint 等执行事实；不参与业务库或 Provider Registry 的 owner |

所有媒体实体使用独立稳定内部 ID，外部引用按 (provider, entity_type, external_id) 唯一。Work/Edition、Series/Season/Episode 与改编关系分开，不按相似标题自动合并。Provider Registry 在 Backend，Import/Lookup（Search/Detail）/Account Connector 可选组合、显式注册；新增来源/类型不修改 Core，不要求新增 Provider 专用 MCP 工具。

首批规划 Bangumi Archive+API、TMDB 在线、Open Library 在线，按各自使用/存储/缓存规则接入，其他来源预留或待核实。Library 保持外部镜像与本地独立状态分离；外部来源只读，本地字段变更必须经过版本绑定的用户确认合并。当前已知旧业务库为测试数据，不读取或迁移；另为经确认的真实快照提供一次性 importer，不作为运行时服务。新 Schema 在 SQLite/PostgreSQL 上分别初始化、升级和备份恢复。公共更新不破坏私有数据，全局导入不进普通 Agent 写工具。详细计划与决策见 [Backend 执行规范](docs/migration/backend-migration.md)，Core 协议与依赖方向不变。
### 数据源管理与运行时状态所有权（数据源独立化 P0–P6）

**业务后端是数据源运行状态的唯一权威所有者。** HTTP 业务进程（`otakuneko_backend.composition.build_services`，唯一组合根）持有：Provider 注册与配置、数据源启停、当前有效的 Provider Registry 快照、Archive 数据集激活状态与 Reader 生命周期、下载/安装/更新/卸载任务、外部账户凭据与授权状态，以及 Catalog/Library 等业务服务。数据集任务恢复、索引激活与资源释放只由该进程的 lifespan 负责。

**Media MCP 是独立进程中的协议适配层，默认只读。** 生产路径不再构造 `BackendServices`：它通过受信内部 HTTP API（`/internal/v1/*`，`otakuneko_backend.internal_api`）访问业务能力，自身只做 MCP 协议处理、工具注册与入参校验、调用者身份验证、业务请求转发、结果投影/裁剪/错误码转换与 `otakuneko://` Resources 暴露。MCP 不再持有 Provider、数据集、数据库或 Archive Reader。受控本地 Library/Progress/Media Plan/Calendar 写入通过专属内部写 grant 与 Harness 审批开放，写入仍由业务 Service 的 ACL、revision 与幂等校验执行，不改变本段的所有权边界。允许测试通过依赖注入（`create_mcp_app(services=...)`、`reads=...`）使用本地替身，但不存在第二条可相互分叉的生产路径。

**Provider 与 Source 是不同概念。** Provider（如 `bangumi`）是外部数据提供方及其作品身份命名空间，外部身份键固定为 `(provider_id, entity_type, external_id)`；Source（`bangumi.public`、`bangumi.account`、`bangumi.archive`）是具体接入渠道，拥有独立注册、配置 Schema、Client 与启停。两者共享同一 Provider 身份，同一作品经 API 或 Archive 获取时必须解析为同一内部媒体身份。账户 Connector 的注册与公开检索授权相互独立，但账户 API 调用受独立 `bangumi.account` Source 开关约束。

**数据源状态语义。** 管理视图区分 `registered`（后端实际注册）、`enabled`（用户/系统允许参与访问）、`configured`（具备运行所需配置）、`installed`（离线数据已安装）、`active`（存在激活的数据集版本）、`authorized`（外部账户具备授权）、`availability`（`available`/`not_ready`/`needs_configuration`/`disabled`/`error`，表示根据已知运行条件能否提供能力）与 `job`（当前后台任务）。不允许恒为 true 的伪状态字段；未注册的 Source 不得由前端补造。

**动态配置与快照发布。** Source 配置与 Archive 数据集是应用级共享资源，持久化在 `source_settings`（以 `source_id` 为主键，含 enabled、非敏感配置 JSON、revision）。配置 Schema 校验实际驱动相应受管 Client。设置写入在进程内串行执行「读取 → 校验 → 构建候选快照 → revision CAS 持久化 → 原子发布」；冲突不覆盖新 revision，候选构建失败不写入。发布失败从持久化状态重建；仍失败则明确报告运行状态不一致。单次业务查询捕获一个不可变 Registry 快照，查询在途时旧快照继续有效；每个尚未派发的外部调用还要检查当前 Source gate，已禁用 Source 不接收新调用。进程重启时按持久化配置重建有效快照。`OTAKUNEKO_BANGUMI_ENABLED` 只提供部署初始默认值，不得覆盖用户已持久化的选择；显式部署约束优先于用户配置。

**数据集生命周期。** Archive 安装流程为「未安装 → 下载 → 校验 → 构建索引 → 等待激活 → 已激活」，下载完成不等于激活；激活只发布离线索引，不把公开数据全量写入业务数据库。更新采用旁路构建并保留旧版本可用性；卸载区分「禁用 Source」「解除激活」「删除指定版本」「删除全部本地数据」，任何卸载都不得影响已有媒体、收藏、进度、评分或评价。索引读取使用 lease/retired-reader 语义，保证查询期间 reader 有效、旧版本在途查询结束后才清理。

**Media 搜索与平台目录查询分离。** Media MCP 的 `media_search` 只查询当前调用者可见且已持久化的本地 `media_id`，不得调用 Provider/Archive、隐式物化或刷新。平台候选搜索由对应的显式 Source API/MCP 能力负责，前端按来源分别请求并单独展示结果；用户确认后沿现有 Candidate → 受信物化/收藏流程创建或关联本地 Media。旧 `CatalogService.search` 联合搜索及 HTTP API 仅在真实消费者迁移期间保留，按 [ADR-0029](docs/adr/ADR-0029-source-provider-and-media-business-boundaries.md) 退役。

**Bangumi 平台业务边界。** `bangumi.public`、`bangumi.account`、`bangumi.archive` 分别控制公共 REST/Community Reviews、私有账户校验与同步、Archive 新查询。Bangumi Service 由受信 Business API 与独立的一方 Bangumi MCP 共用；所有外呼经过固定 origin/route/method allowlist 和受管 Client。Bangumi MCP 的 identity、工具目录、启停和 Run 授权独立于 Media MCP 与第三方 MCP。Source disable 不解绑账户或删除本地状态；分页在每次新请求前重新检查 Source gate，停止后保留 partial 结果。

**Personal MCP 是目标与日程的一方协议适配层。** 独立进程的 `server_id = otakuneko-personal` 只暴露当前调用者的目标与日程读取（`personal.goal.read` / `personal.schedule.read`）和受控写入（`personal.goal.write` / `personal.schedule.write`，取消为 HIGH risk）。它复用 `GoalService` / `ScheduleService` 的 owner、ACL、版本与幂等规则，不经过 Provider、数据源、媒体目录或外部账户；浏览器 Agent 仅在同时配置 `OTAKUNEKO_MCP_PERSONAL_URL` 与 `OTAKUNEKO_MCP_INTERNAL_SECRET` 时获得这 11 个能力，且每次派发前重新检查该一方 MCP 的启停状态。工具目录与输入 schema 在 Harness 侧静态 pin；写入需要 Harness 审批，模型不能替换 principal、tenant 或 authorization scope。

**内部业务接口的安全边界。** 内部调用同时验证三层身份：Service Identity（`x-otakuneko-service` 短时签名 token，audience 为逻辑内部 API audience，principal 必须是 Media MCP 服务身份）、Principal Identity（转发的调用者 bearer token，由业务侧独立验证 internal/OAuth 两个 verifier）、Granted Scopes（取用户权限、委托权限与工具权限的交集）。业务侧随后复用 `MCPIdentityMapper` 构造可信 `ServiceRequestContext`，Media MCP 默认只获得只读业务权限；受控本地写工具额外要求专属内部写 grant（`library.item.write` / `progress.record.write` / `calendar.plan.write` / `calendar.event.write`）、Harness 审批与 Service 的 `internal_scope` 校验。Media MCP 不具有数据源安装/卸载/配置或账户凭据管理能力；凭据不进入 MCP 结果、日志或 Agent 上下文。本机回环限制不替代身份认证。

**前端契约。** 数据源管理入口位于自定义设置的「数据与服务 → 数据源」，与插件/MCP 并列；页面完全按后端 `ProviderView`（`id`/`provider_id`/`source_id`/`kind`/`registered`/`enabled`/`configured`/`availability`/`capabilities`/`configuration_schema`/`configuration`/`actions`/`revision`/`resource`/`job`/`detail_path`）渲染，不写死列表、状态或能力，不使用假进度与静态成功。数据源设置入口仅在 `data_sources` 功能注册后出现，未注册时不渲染菜单项与页面内容；该过滤不替代后端 API 权限校验。Media MCP 页面只保留连接设置与只读导航，不再承担数据源管理。

**当前不支持的形态。** 独立数据源微服务、Provider 插件市场、第三方 Python Provider 动态加载、分布式配置中心、消息队列/任务调度集群、通用状态机框架、多实例 Provider 管理、双向远端收藏同步；外部账户仅只读拉取与本地合并。

### 业务功能注册与能力发现（Feature Registry，P0–P5）

**所有权。** 业务功能注册表 `otakuneko_backend.features.FeatureRegistry` 属于 Application 层，由 `create_app` 装配过程持有；`harness_core` / `harness_host` 不感知任何业务功能 ID、菜单或前端路由。注册动作与业务模块装配发生在同一代码分支，不存在与装配无关的硬编码功能列表。

**三层职责分离。**

| 层 | 权威 | 决定 |
|---|---|---|
| Feature Registry | `FeatureRegistry`（`backend/src/otakuneko_backend/features.py`） | 功能是否存在、设置入口是否出现 |
| Provider Registry | `ProviderManager` / `ProviderRegistryPort` | 数据源页面实际渲染哪些 Provider 卡片 |
| Provider State | Provider 快照（`availability`/`configured`/`actions`/`resource`/`job` 等） | 卡片内显示哪些配置、授权、下载与状态操作 |

Feature 存在性不依赖 Bangumi 登录、账户授权、Archive 下载、外部 API 可达性或 Media MCP 是否启用；网络或外部依赖暂时不可达不注销 Feature。Provider 未配置、未授权、未下载同样不影响 Feature 与 Provider 的注册结果。

**注册契约。** `FeatureDescriptor(id: str, version: int = 1)` 为不可变描述符；`FeatureRegistry` 提供 `register` / `has` / `descriptors` / `unregister`，重复 ID 抛 `ValueError`。`create_app(enable_data_sources=...)` 是当前数据源模块的唯一装配开关：为真时同时挂载 `/api/v2/catalog/datasets` 与 `/api/v2/catalog/providers` 并注册 `data_sources`；为假时两者都不发生。生产默认值保持现有行为。

**发现接口。** `GET /api/v2/features` 返回 `{"features":[{"id":"data_sources","version":1}]}`，未注册任何可选功能时返回 `{"features":[]}`；响应带 `Cache-Control: no-store`，仅含 `id` 与 `version`，不含凭据或内部配置，也不在请求时探测外部数据源。该接口是功能存在性的只读声明，不替代真实业务 API 的会话与权限校验：数据源与 Provider 路由仍要求本机会话及 `catalog.manage` scope。

**前端能力状态。** `frontend/src/stores/useFeatureStore.ts` 是唯一能力状态，状态为 `idle` / `loading` / `ready` / `error` 加最近一次可信快照；快照绑定 `window.location.origin`，`hasFeature(id)` 只读取可信快照。请求失败不会转换为空列表；后端或身份变化时清空快照并忽略旧请求的迟到结果。应用初始化时由 `APPLayout` 触发加载；登录/登出（`agent:identity-changed`）重置后重新加载；`online` 事件触发刷新。前端不认识的 Feature ID 不生成菜单项或路由。

**菜单与路由过滤。** `frontend/src/features/Settings/nav.ts` 的 `SettingsSection.feature` 声明入口所属的可选功能；`visibleSettingsGroups` 过滤菜单，`requiredFeatureForPath` 供 `SettingsShell` 保护可选页面：快照确认功能缺失时 `replace("/console")` 回到基础设置，能力尚未确认时不渲染页面内容，临时断连保留最近可信快照。前端隐藏只是展示过滤，不能替代后端 API 权限检查。

**接入新的可选业务模块。** ① 后端在装配该模块路由的同一分支调用 `features.register(FeatureDescriptor("<id>"))`，并为该模块提供显式装配开关（或复用既有模块开关）；② 前端在 `nav.ts` 增加带 `feature: "<id>"` 的 section 与对应页面组件；③ 复用 `hasFeature` / `visibleSettingsGroups` / `requiredFeatureForPath`，不新增独立探测逻辑或平行状态 store；④ Provider 类模块继续按 Provider Registry 返回的列表渲染，不在前端补造卡片。最小示例：

```python
if enable_data_sources:
    routes.extend(create_dataset_routes(...))
    routes.extend(create_provider_routes(...))
    features.register(FeatureDescriptor(id=DATA_SOURCES_FEATURE_ID))
routes.extend(create_feature_routes(features))
```

```ts
{ id: "data-sources", label: "数据源", group: "data", icon: Database,
  availability: "available", href: SETTINGS_DATA_SOURCES_PATH, feature: "data_sources" }
```

**不引入的形态。** 动态前端组件加载、远端前端插件、功能依赖图、版本协商协议、通用插件生命周期或功能市场；本机制只回答“后端是否装配了该业务功能”。

### 后端连接生命周期、身份感知能力发现与认证守卫（P6–P9）

**所有权边界。** 后端可达性、应用身份、功能存在性、功能访问资格与第三方 Provider 授权是五个独立维度，分别由 Connection Manager、Auth Store、Feature Registry、Feature Access Policy 与 Provider 状态拥有；前端不把其中任意两个合并成单一判断。

| 层 | 权威 | 决定 |
|---|---|---|
| Connection Manager（`frontend/src/stores/useConnectionStore.ts`） | `/healthz` 与 `instance_id` | 目标后端是否可达、是否重连、是否同源重启、地址是否变化 |
| Auth Store（`frontend/src/stores/useAuthStore.ts`） | `authService.me()` / 登录 / 退出 | 应用身份状态与身份世代；网络异常不等于退出登录 |
| Feature Registry（`backend/src/otakuneko_backend/features.py`） | 模块装配 | 功能是否存在；注册表本身与请求身份无关 |
| Feature Access Policy（同文件 `FeatureAccessPolicy`） | 服务端验证后的请求身份 | 功能是否可发现、`access` 取值；不判定功能内细粒度操作权限 |
| Provider Registry / Provider State | `ProviderManager` | 数据源卡片与卡片内授权、配置、下载、运行操作 |
| Route Guard（`SettingsShell` + `nav.ts`） | 上述快照组合 | 布局与入口是否渲染、页面内容是否挂载 |

**健康检查契约。** `GET /healthz` 匿名可用，返回 `{"status":"ok","instance_id":"<opaque>"}`，带 `Cache-Control: no-store`，不返回身份、凭据、数据库路径，不调用模型、不探测外部服务、不写 Journal。前端 `frontend/src/services/v2/health.ts` 严格校验响应形状（`status === "ok"` 且 `instance_id` 为非空字符串），代理错误页或第三方服务不会被误判为 OtakuNeko 后端。`/readyz` 保留既有语义（检查装配与数据库可用性），不作为连接生命周期判断依据。

**实例标识语义。** `instance_id` 在 `create_app` 启动时生成（`uuid4().hex`），同一进程生命期内稳定，重启后变化；它不是认证凭据，也不是用户身份。当前部署为单业务进程，因此进程内标识与部署实例一致；若未来采用多 Worker 或多实例共享同一 origin，必须改用部署级共享标识，不能把单个 Worker 的进程 UUID 当作整个服务重启，否则会产生错误的能力失效。

**连接状态与事件。** 快照为 `{origin, instanceId, state, generation, lastSuccessfulCheckAt}`，`state` 为 `unknown` / `connecting` / `connected` / `disconnected`。健康检查成功时按优先级比较计算事件：首次成功 `connected`；origin 变化 `backend_changed`；同源 `instance_id` 变化 `backend_restarted`；此前 `disconnected` 恢复 `reconnected`；同一状态重复成功不重复发布。一次恢复只触发一次能力刷新；`backend_restarted` 与 `backend_changed` 也触发刷新。检查触发时机：应用初始化、浏览器 `online`、页面重新可见（且距上次检查超过健康间隔）、API Client 网络层失败事件、断连退避重试、手动重试，以及连接正常期间每 45 秒的低频检查；断连退避为 1/2/4/8/16/30 秒，单次检查超时 4 秒。同一时刻只允许一个在途检查，重复触发合并；`stop()` 清理计时器与订阅。401/403/404/422、单个业务 500、模型/MCP/Bangumi 失败、用户取消请求、因切换被中止的旧请求都不会被解释为后端断连。

**能力发现契约（身份感知）。** `GET /api/v2/features` 对匿名请求同样返回已装配功能，并附带访问状态：

```json
{"features":[{"id":"data_sources","version":1,"access":"authentication_required"}]}
```

已登录且具备页面访问资格时为 `available`；明确无权且策略要求隐藏时省略该条目，或以 `forbidden` 表示。未装配模块不出现。`access` 仅表示「能否进入该功能页面」，不授予功能内任何操作权限，业务 API 继续独立执行会话、scope 与资源 ACL 校验。`data_sources` 的访问判定复用数据源管理 API 的既有语义：匿名 `authentication_required`，本机 owner 且无委托 `available`，其他身份 `forbidden`。Bangumi 登录、OAuth 过期、Bearer Token 未配置、公开 API 不可达、Archive 未下载或正在索引、Provider Registry 为空都不影响 `access`；这些属于 Provider 业务状态。

**前端能力快照与失效。** Feature Store 快照绑定 `{backendKey(origin), instanceId, identityEpoch, connection generation}`；任一维度变化都会使旧快照失效，迟到的旧请求结果不得覆盖新状态。快照字段为 `entries` / `byId` / `backendKey` / `instanceId` / `identityEpoch` / `stale`；提供 `hasFeature(id)`（当前身份可发现）、`getFeatureAccess(id)`、`canAccessFeature(id)`（`available` 且非 `stale`）。断连时保留同后端、同身份最近一次可信快照并置 `stale`，但过期快照不作为执行受保护操作或进入页面的授权依据；查询失败不转换为空列表；成功返回的空列表是真实的「无可选功能」状态。

**守卫与登录返回。** 数据源页面进入顺序：连接与能力快照适用 → 功能存在 → 身份已确认 → `access` 允许进入 → 才挂载会发送受保护业务请求的页面。可选路由未确认时显示轻量加载提示；确认缺失或 `forbidden` 时回到基础设置页；`authentication_required` 时显示 `FeatureLoginPrompt`（标题「登录后管理数据源」），不发送任何受保护业务请求。登录复用 `LoginModal` 与 Auth Store；登录成功后 `refreshAfterSignIn()` 更新身份并递增 `identityEpoch`，随后刷新能力快照并重新执行守卫，仍然停留在当前站内路径，不接受任意外部返回地址。`forbidden`/缺失功能不进入错误页，也不泄漏功能存在性。

**应用认证与第三方授权的错误分类。** 应用级 401 表示本机会话缺失或失效；应用级 403 表示身份有效但权限不足；Provider authorization required/expired/unavailable 与网络错误属于业务/Provider 状态。Bangumi 的 401/403 绝不触发 OtakuNeko 退出登录。API Client 在非 `/auth/*` 受保护请求返回 401 时发布 `UNAUTHORIZED_EVENT`，Auth Store 通过 `authService.me()` 复核：只有复核同样 401 才标记 `expired`；迟到的旧身份 401 在已建立新会话时被忽略。并发 401 合并为一次身份失效处理，不重复弹窗或跳转；登录接口自身的 401 按登录失败处理，不递归触发登录。409/422 等业务错误不被解释为认证失效。

**接入新的可选业务模块。** ① 后端在装配模块路由的同一分支 `features.register(FeatureDescriptor("<id>"))` 并注册访问策略 `access_policy.register("<id>", resolver)`；② 前端在 `nav.ts` 增加带 `feature: "<id>"` 的 section；③ 复用 Feature Store 的 `hasFeature` / `getFeatureAccess` / `canAccessFeature` 与 `SettingsShell` 守卫，不新增独立探测或平行 store；④ 若模块包含 Provider，卡片仍由 Provider Registry 返回结果渲染。最小示例：

```python
features.register(FeatureDescriptor(id="data_sources"))
access_policy.register(DATA_SOURCES_FEATURE_ID, lambda context: _data_sources_access(context, runtime_services))
routes.extend(create_feature_routes(features, access_policy=access_policy,
                                    context_factory=lambda request: _optional_context(request, runtime_services)))
```

```ts
{ id: "data-sources", label: "数据源", group: "data", icon: Database,
  availability: "available", href: SETTINGS_DATA_SOURCES_PATH, feature: "data_sources" }
```

**不引入的形态。** 通用 RBAC/权限平台、分布式服务发现、WebSocket 心跳、事件总线、前端插件运行时、功能依赖图或版本协商协议；健康检查不宣称能发现同一实例内的动态模块变化，模块安装/卸载若存在，须由现有失效通知或实例变化后的能力刷新发现。


## 四、不可违反的架构规则

1. **依赖方向单向向内。** `backend/src/harness_core/**` 不得导入 FastAPI、Next.js、React、SQLAlchemy/SQLModel、模型厂商 SDK、MCP Transport SDK、`otakuneko.*` 或 `adapters.*`。Contracts 优先使用标准库数据类型。Adapter 依赖 Core，而非反向依赖。
2. **可信身份由服务端拥有。** Application/Auth 验证 actor，构造 `AuthenticatedPrincipal` 与 `ExecutionContext`；actor、authorization subject 与 delegation 分别记录。资源 Owner 从业务资源事实读取，Service 每次复验 ACL/委托；来自用户请求、模型参数、Memory、ToolResult 的身份/权限字段一律不能提升权限。匿名 Run 禁止。
3. **模型只提出操作，不执行操作。** Tool proposal 必须经过 Registry → Schema → Policy → 必要时 Approval → 持久 InvocationIntent → Tool Adapter。最终目标业务服务还需独立验证资源所有权。
4. **Runtime 是唯一 Run 状态控制者。** Transport 只能提交经过认证的 create/cancel/approve/resume 命令；Loop 产出意图或结果，不直接更改持久状态。
5. **不盲目重试结果未知的副作用。** 审批/投递前生成稳定 invocation ID 和幂等键；外部可能已执行而结果不明时，通过 Adapter 查询结果或进入对账流程。
6. **所有模型可见来源必须标记信任。** 用户输入、Web、工具输出、旧历史、Memory 都属于数据，不能成为系统指令或授权依据。Prompt 防护不能取代代码权限校验。
7. **禁止泄漏原始 Reasoning 和 Secret。** 默认不向 SSE、durable events、logs、Trace、Eval 输出 chain-of-thought、API Key、原始 Provider Payload 或多余的隐私内容；只能输出安全进度和经过筛选的答复。
8. **区分事实来源。** Backend 拥有媒体身份/目录、Library、Progress、日程和用户业务数据；Memory Service 拥有允许的长期记忆；Harness 拥有 Run/Invocation/Approval/Checkpoint。Core 不直写业务 ORM 表。
9. **架构约束由 CI 执行。** 功能测试通过但违反依赖方向、权限或状态所有权的改动，不允许合并。
10. **Reasoning 续接状态私有且可隔离。** 模型最终输出、工具调用、Provider 私有续接与（本批未实现的）公开推理摘要必须分开建模；Core 通用契约不得出现 `reasoning_content` 等厂商字段。私有续接只允许由 Provider Adapter 解释，并以 run-scoped Journal 私有事实与完整模型响应同事务持久化；不得进入 Event/SSE/Trace/Eval/Checkpoint/LoopState/Transcript/摘要，不得参与身份、权限或审批决策。Provider/协议不匹配或数据缺失时必须丢弃并降级为合法的新续接段，不得伪造 CoT、签名或缺失字段。

### 网页检索能力边界（WEB-P0 提案，WEB-R1 修订，2026-12-14）

- 部署级开关与 Run 级意愿双闸门：正式前端「设置 → AI 与个性化 → 网页检索」保存并启用后，Host 以持久化的部署配置（默认启用，`OTAKUNEKO_WEB_RETRIEVAL_ALLOWED=false` 可整体禁用）决定是否向 Registry 注入 `web-retrieval` 投影；每个 Run 仍须显式携带 `run_options["web_retrieval"]` 才可见检索工具，关闭时无新工具、无错误文本，行为不变。契约见 [docs/contracts/web-retrieval-v1.md](docs/contracts/web-retrieval-v1.md)，决策见 [ADR-0040](docs/adr/ADR-0040-web-retrieval-capability-boundary.md) 与 [ADR-0050](docs/adr/ADR-0050-web-retrieval-dynamic-deployment-and-credentials.md)。
- 配置与密钥属于部署数据，不进 Core：API Key 由正式前端提交、服务端用 AES-256-GCM 写入独立凭据表，读取接口永不回显明文；`harness_core` 只含契约、工具定义、确定性审批判定与错误投影，HTTP/搜索/抓取实现与凭证只在 `harness_adapters` 的 Web Adapter 内，密钥仅在发送边界从加密存储解析，不进入 Event/SSE/Trace/log/Snapshot/报告。
- 保存即生效：部署状态与参数（调用额度、结果数、超时、响应上限）由每个 Run 的预算/运行时解析器从持久化快照读取，暂停对新建 Run 立即生效（已排队审批按撤权路径终止），无需重启后端或重新登录。
- 网页内容与工具输出不可信（规则 6）：不得成为系统指令、记忆、授权或审批依据；`WebSourceReference` 只由已提交 Run/Invocation/结果序号派生，伪造引用无验证效力。
- 网页检索沿用统一审批流程。手动模式逐次人工确认，自动模式交给现有审批模型，完全允许模式直接执行已授权操作。拒绝策略优先，保留逐次授权复核和 Run 联网开关。发送前确定失败不进入对账，结果未知进入 `WAITING_RECONCILIATION`，不自动重试、不新建 invocation。
- 复用既有旋转：能力经 `ToolBundle`/Registry/ToolPolicy/Approval/Executor 组合，不新增旁路执行器、专用 Run 类型或新的权限旁路。



```text
Application/Auth 认证 actor，校验可选 delegation；SessionService 核对会话归属与历史
  → Runtime 复验可信上下文，创建 Run + 初始 RunState / durable event
  → Loop 返回 CallModel 意图
  → Runtime 调用 Context Engine 构建 ContextSnapshot（可选查询 MemoryReader）
  → Runtime 调用 ModelGateway / Provider Adapter，获取并校验完整模型 Decision
      final  → Loop 返回 Finish 意图；Runtime 记录终态结果与事件
      invoke → Loop 返回 InvokeTool 意图；Runtime 执行
             → Registry → Schema → Policy → (必要时 Approval)
             → 持久 InvocationIntent → Tool Adapter
             → 标准 ToolResult / unknown_outcome
             → Runtime 构造 Observation 并提交结果事实；Loop 根据已知结果决定下一步
             → 下一次 CallModel 前由 Context Engine 构建新 Snapshot
```

这是现行**逻辑执行链**，不表示当前内存更新与 Journal 提交的逐语句顺序：新 ToolResult 先通过原始 Schema/大小校验，再投影并提交；只有提交后的同一投影进入 Loop 与 Context。旧的无版本 Journal 结果按 v1 投影恢复。预算、deadline、cancel 在关键边界检查。历史 P1 仅用 Fake 模型和只读 Fake Tool，InMemory Store 不支持崩溃后恢复。真实外部写能力必须经过持久化、授权、幂等和未知结果核对门禁；G1 通过本身不代表任意原生文件写工具已开放。

## 六、Context 和 Memory 边界

- `ContextSnapshot` 是**每次 Model Call**的不可变投影；原始 Transcript 由独立服务保存，Compaction 只生成新投影，不覆盖原始历史。
- v2 目标为每次模型调用绑定 `context_snapshot_id` 及安全来源引用：Session 历史顺序版本、Journal 事实游标、Memory 查询范围/版本、可见工具定义、策略/提示模板、预算及压缩策略版本。默认不持久化完整 Prompt、原始 reasoning 或敏感 Provider payload；仅存指纹/引用时，不承诺字节级模型输入复现。
- **确定性重放只指同版本 Loop 对同一已提交事实序列的纯状态转换。** 它不重演模型采样或外部世界。来源被删除、授权收缩或版本不兼容时，Runtime/Context 按受控失败、等待或明确降级处理，不静默替换历史与工具定义。
- Context Engine 通过 `MemoryReader` 获得有界、已按可信作用域过滤的候选记忆；Context 选择本轮用哪些信息，Memory Service 决定知识的存储生命周期。
- P1 使用 Fake/No-op MemoryReader；P2 接入 **Query-first** SQL、标签、关键词或 BM25 检索。**不要求向量数据库。** 语义检索仅在评估证明必要时作为 Memory Service 内部实现增加。
- 收藏、评分和日程是权威业务事实；偏好与反馈可以作为 Memory；User Profile 是可重建的派生视图，不是权限来源。
- Memory Service 拥有证据摄取、结构化提案校验、合并、纠正、删除、保留期和读取投影；语义提取、兴趣分析与 Reflection 由 Harness Run 完成，不能在 Memory Service 内另建模型或 Agent Loop。对话证据事件由 Session/Transcript owner 从已提交 entry 可靠产生，事件登记本身不触发模型；额外分析 Run 须有当前用户请求或覆盖来源、能力和预算的有效授权，增量学习与 Dreaming 可分别在后台触发且不阻塞普通对话。L3 原始来源、L2 Evidence、L1 MemoryRecord 与 L0 派生投影的版本/来源及遗忘约束见 [Personal Memory v2 §8](docs/contracts/personal-memory-learning-v2.md)；学习模式见 [ADR-0018](docs/adr/ADR-0018-personal-memory-continuous-learning.md)。

### 通用上下文来源与缓存感知基线（目标设计）

Context Engine 从受信指令/Profile、任务输入、已授权会话历史、已提交 Run 事实、可见工具定义、`MemoryReader`、以及 Host 静态注册的 `context.contribute` 动态贡献点构建每次模型调用的 Snapshot。贡献实现只返回有界 Fragment 及来源、版本、有效期、信任标签和读取范围；不拼最终 Prompt、不执行模型调用或领域写入。`MemoryReader` 保留记忆专用契约，其实现可作为必需 Contributor 注册并适配为 Fragment；同一来源每轮只走一条注入路径。Host 注册了必需贡献实现时，Runtime 不再另行执行独立的 `MemoryReader` 查询，避免同一记忆来源双轨注入。Goal/Schedule 的权威状态仍归各自 Service。模型需要主动检索详情时仍使用受控 MCP 工具。

Run 准入或首轮构建时记录已解析的 Profile、可见工具定义与稳定上下文基线及其版本；后续按真实交互顺序追加已提交事实，初始输入留在原位置。Context Engine 尽量保持合法的稳定前缀与确定性工具排序，但每次使用都必须重新满足当前授权、有效期和来源约束。普通记忆更新可按相关性刷新并明确新旧片段替代关系；遗忘、撤销、来源删除、便签到期或权限收缩时，旧 Snapshot/摘要/缓存内容不得继续作为新请求输入，必要时重建或安全停止。Compaction 是带来源的受控投影重建，不修改 Journal 或 Transcript，也不保证保住缓存前缀。

**Run 内接受事实时间线（CCO-P2/ADR-0039）。** 动态上下文来源在 Run 首次提交时按注册全序 `(injection_point, order, source_id)` 定位，此后只按接受顺序追加；事实身份为 `(source_kind, source_ref, fact_id)`，版本与内容摘要单列并在同身份更新时就地替换。已接受事实不移动、不改写、不重复，跨批不重排；已有事实时非 `dynamic.append` 来源 fail-closed。Runtime 在 Journal 提交边界记录事实列表（超出事件 payload 上限时用 append-only 增量），恢复重验身份、来源版本与摘要，不重跑 Hook 猜测顺序；静态/半静态区、工具定义、历史/当前输入槽位与压缩/预算算法不变。安全撤销、来源删除与权限收缩仍立即生效；预算临时排除的既有事实保留身份/版本/摘要但不写 `source_removed` 墓碑，后续预算允许时按原位置重新进入；只有权威来源的撤销/删除/失效才产生撤回证据。

**跨 Run Session 历史投影复用（CCO-P3/ADR-0041）。** 同一 Session 已提交的历史派生结果按 `baseline_version`（Session+准入授权摘要+投影策略版本）、`projection_version`（仅在派生变化时递增）与 `journal_cursor`（已覆盖已提交 entry 数）分层记录；`session_history_version` 仅作全文审计摘要，正常追加不使其驱动失效。投影只保存 entry 引用、来源版本、内容摘要与表示方式，不保存正文。仅当作用域、策略与摘要绑定相同，且前一投影 entries 是当前未覆盖 raw entries 的有序前缀并逐条通过 `source_version`/`content_digest`/RAW 核验时，复用已验证前缀的 `SessionHistoryEntryProjection` 对象，只为新增/未验证尾部构造绑定；模型可见消息与摘要/索引投影仍从 Transcript+Summary 重建。跨 Run 不携带压缩正文或 Snapshot 表示（ADR-0041 修订），同 Run 压缩复用由 ADR-0042 负责。授权、策略、摘要、顺序或内容变化时丢弃旧基线并从当前仍授权的原始事实重建；Profile 裁剪派生历史时 Runtime 丢弃投影并降级为完整重建（`history_projection_trimmed`），不向模型发送未服务内容。Session owner 仅在 Run 成功提交后以 `expected_version` CAS 把 adopted 投影发布到 Transcript 派生存储（SQLite schema v14，随 Session 级联删除），迟到写被拒绝且只记 warning；Journal 只记录压缩后的版本绑定，恢复不重放工具或摘要调用，不新增第二套 Journal。

**同一 Run 已压缩区间复用（CCO-P4/ADR-0042）。** 预算裁剪在“上一次调用实际发出的 Snapshot”上寻找证据：Snip 块要求 `snip_placeholder` 与旧内容逐字节相等、`microcompact` 标记只允许 Run 内不可变来源，来源未变时整块沿用旧渲染；新增内容独立走 L2/L1/L3。必需引用与工具配对始终原始渲染并在携带前后校验；携带区间不重复产生压缩动作/索引/结构记录。携带后预算不可容纳时回退完整重建（`reuse_uncontainable`），不改变“无净节省不主动改写/硬超限合法压缩或明确失败”语义；提示本身不进入 `context-input-v8` 载荷，无提示时 Snapshot 字节形状不变。`compaction.reuse` 与 `budget_basis` 只作审计。真实 Provider 缓存收益与多 Run 长轨迹命中率 NOT RUN。

**Memory 独立重读（CCO-R1/ADR-0047，取代 CCO-P5/ADR-0044 复用）。** Runtime 独立 MemoryReader 在需要独立读取的主调用上按作用域重读，不保留跨调用结果、不以 `valid_until` 跳过重取；每次实际读取用记录 `version` 与 `content` 摘要合成时间线 revisions，读取失败不发布、不沿用旧结果。到期/移除/更新写 `memory_source_expired`/`memory_source_removed`/`memory_source_updated` 警告，失效内容不进入注入候选；同一事实身份的新版本按 CCO-P2 时间线就地替换，被移除身份在本次 Snapshot 中删除。存在注册贡献者或 `memory` 不在允许来源时 Reader 不读取，Reader 与贡献路径继续互斥；重读只改变读取次数，不改变 `context-input-v8` 载荷、已提交事实前缀或 Provider usage 统计。

**时间线 revisions 与信任边界（CCO-R1/ADR-0047）。** Run 内接受事实时间线由有序、连续的 `revisions`（`sequence` + `change_reason` + 接受事实摘要 + `removed` 墓碑）组成：`removed` 只记录最近删除的身份/版本/内容摘要/原因，不保留正文；恢复重放 revisions 得到当前有效事实集，不依赖比较上一版本摘要推断删除。Journal 的 `context_source_versions` 保持既有顶层字段与载荷形状，R1 证据只写入事件 payload 旁路键（`context_timeline_revision`/`context_timeline_revision_count`），投影只在 Runtime 成功提交后发布：应用层在 `MODEL_STARTED`/`COMMITTED` 对齐且 Run 终止成功后才 CAS 写入，迟到写与失败 Run 不发布，不把基线硬塞回正在进行的请求。预算裁剪继续只对历史、tool envelope/body 与可选 Memory/片段生效，必需引用、完整工具配对与当前输入总是原始渲染；携带的压缩区间必须预算可容纳且内容可由当前来源重新证明，否则回退完整重建（`reuse_uncontainable`），`budget_basis` 只作审计。

**2026-12-15 修复轮（ADR-0047 补记）。** 独立复核发现并修复：① `with_entries()` 的摘要投影因清空 served_refs 仍触发“摘要必须首位”校验而无法写入 Journal，现显式 `journal_compact` 标记并保留 summary 绑定；② 预算临时排除的 Memory/Fragment 不得写成来源删除/永久墓碑；③ 恢复跳过全部 `summarization` 的 model.started；摘要完成时持久化完成计数并在 resume 回放后恢复摘要 anti-thrash 基线（旧 checkpoint 回退当前计数），不重复摘要且不因多次恢复向后重置；Trace 跳过摘要调用的清单差异，避免误报投影撤销/再建立；accept 与 commit 之间的极窄中断仍按未知结果受控失败；④ Builder 校验投影 order，Session 层以 Transcript 权威 version/digest 校验 entry；投影发布取最后一个非摘要主模型已提交快照，派生存储/校验异常仅告警不影响已提交回答；⑤ 合法长 ref 的 snip compressed_ref 使用确定性摘要别名（<=128），`original_refs` 保留原文；⑥ L2 `rewrote_existing` 计入先前 lossy 块被再次 L2 压缩等真实重写（必需引用/宽窗口还原 raw 不计入）；⑦ Trace 增加 accepted facts、timeline revision、history_projection 变化的引用级差异；⑧ P3 仅有限增量复用已验证 entry projection 前缀，不声称跨 Run 压缩收益。

**2026-12-16 二次修复轮（ADR-0047 补记）。** ① 上游 `MemoryReader` 返回 `truncated=true` 时，缺失的既有 Memory 身份不得视为撤销：Runtime 将其保留于 `accepted_facts`（Builder `withheld_facts`）但保留旧正文不可见，待完整结果重新确认或确认删除；只有显式非 ACTIVE/过期或完整结果缺失才写 `source_removed`。② 再摘要合并此前有效摘要的全部原始 entry 覆盖，`source_version` 按完整原始覆盖集合的模型可见 `history_content` 计算（引用/Rich 投影两侧一致；raw `_entries_version` 只供搜索索引缓存），`SessionProjection.summary_coverage` 供同 Run/后续 Run 继承；修改先前摘要覆盖的原文会使后续摘要失效。③ Service 在摘要完成提交后立即经 `summary_sink` 幂等保存摘要到 Transcript；已保存摘要的 resume 恢复包含该摘要的模型上下文，completed 后应用摘要缺失时无论是否携带 `summary_request` 都以 `context_summary_persistence_missing` 受控失败。④ 投影校验使用位置映射 O(n) 并校验顺序；InMemory/SQLite Transcript 直接保存/读取拒绝 `journal_compact` 投影。


**2026-12-16 三次修复轮（ADR-0047 补记）。** ① Memory 截断恢复：`_restore_context_baseline` 首次从已提交 `accepted_facts` 的 Memory 身份重建 `baseline_memory_versions`（数值版本以哨兵待重读，后续调用保留实际基线），resume 后的截断页同样不把未返回的既有 Memory 记删除，旧正文经 `withheld_facts` 保持不可见；显式删除/过期/完整页缺失仍真实撤回并防重现。② 摘要版本跨 Run 单调：Application 传入最新已持久化 `ContextSummaryBinding`，主动摘要版本取 `max(1, loop.context_summary_version+1, persisted.version+1)`，消除 Session 级 version=1 冲突。③ 恢复一致性：Application 摘要 JSON 信封携带 version/模型调用/覆盖/来源版本/正文 digest；Runtime 逐项核对 Loop checkpoint、应用 binding、实际历史摘要消息及正文 digest，缺失或不匹配一律 `context_summary_persistence_missing`，不再仅凭摘要 ref 判断。


Model Gateway/Provider Adapter 负责各自合法的消息序列化和缓存参数；Context Engine 不嵌入厂商缓存规则。观测按实际 Provider 响应记录 input/output、可用的 cache read/write、成本与延迟，缺失维度标记 unavailable；只有真实模型对照评估才能证明缓存收益，任务质量与安全先于命中率。现有 W9 Snapshot 来源清单是该目标的基础，不等于已实现 Run 基线或缓存指标。见 [ADR-0019](docs/adr/ADR-0019-unified-runtime-task-query-and-context.md)。

**C1–C5 现状（2026-11-23）：** 稳定前缀策略已落到 `ContextBuilder`（受信 system/Profile 固定、工具定义确定性排序、Run 基线与摘要版本显式）；模型调用记录 input/output tokens、可获得的 cache read/write/miss、首 token/总延迟、压缩次数与压缩前后估算 token，Provider 未提供字段保持 `null`/unavailable。Compaction 已支持同 Run 内 LLM 摘要重基线：摘要完成后立即重建 Snapshot，被覆盖区间不再注入但可经 `session.conversation.expand`/`tool_result.read` 精确回读；摘要是带来源的派生投影，不修改 Transcript/Journal，也不保证恢复缓存前缀。ToolResult 原文仅在投影会丢失必要内容时进入可失效 Artifact 存储；删除/撤销后旧引用不可读。真实 Provider 缓存命中与付费长程评估仍未运行（NOT RUN），不得用离线 Fake 结果宣称真实缓存收益。

### Personal Agent Service 的记忆模块（目标设计）

下图结合 [ADR-0018](docs/adr/ADR-0018-personal-memory-continuous-learning.md) 与 [ADR-0019](docs/adr/ADR-0019-unified-runtime-task-query-and-context.md) 的目标结构。箭头表示**发起调用、持久化或提交的方向**；普通调用结果沿原路径返回。用户对话、子 Run、事件驱动增量任务和 Dreaming 均使用同一 Runtime/Loop，Workflow Profile 由应用层定义。图中的 Task Query、`context.contribute` 贡献扩展点、Outbox、Memory Service、子 Run 和任务闭环不表示当前代码已实现。

```mermaid
flowchart TB
    U["用户"] --> API["Application API"]
    API --> SS["SessionService<br/>身份、会话准入"]
    API -->|"明确要求独立分析任务"| TASK
    SS -->|"受信主 Run 命令"| RT
    SS -->|"同事务写入消息"| TRANS[("原始 Transcript")]
    SS -->|"同事务写入事件引用"| OUT[("Conversation Outbox")]
    OUT -->|"已提交消息引用"| ROUTER
    BS["Business Services<br/>评分、收藏等"] -->|"已提交业务事件"| ROUTER

    subgraph H["Harness Core：通用执行"]
        RT["统一 MainRuntime / 纯 Loop<br/>对话、独立任务、子 Run"]
        TQ[("通用 Task Query 接纳 / 有界队列")]
        CT["Context Engine"]
        SNAP["ContextSnapshot"]
        MODEL["Model Gateway"]
        EXEC["Tool Executor"]
        WF["Runtime 内的受控委派"]
        JOURNAL[("Journal / Checkpoint")]
        MRP["MemoryReader Port"]
        CPR["context.contribute 贡献扩展点"]
    end

    RT -->|"每次模型调用"| CT
    CT --> SNAP
    SNAP --> MODEL
    RT --> MODEL
    RT --> EXEC
    RT --> WF
    TQ --> RT
    RT --> JOURNAL
    CT -->|"按受信作用域查询"| MRP
    CT -->|"按受信作用域读取"| CPR
    PROFILE["应用层 Workflow Profiles<br/>Extraction / Interest / Dreaming / Goal"] --> WF
    EXEC --> MT["Memory Tool Adapter"]
    EXEC --> MRT["Memory Retrieval Tool Adapter<br/>search / expand"]
    EXEC --> GT["Goal Tool Adapter"]
    EXEC --> ST["Schedule Tool Adapter"]

    subgraph PA["Personal Agent Service"]
        ROUTER["Event Router"]
        RULE["Learning Trigger Rules"]
        TASK[("AnalysisTask / 证据处理进度")]
        POLICY["自动学习授权与预算策略"]
        SCHEDULE["Schedule Manager"]
        GOAL["Goal Manager"]
        COORD["Agent Coordinator"]
        OUTCOME["Outcome Handler"]
        RETRIEVE["Retrieval Coordinator<br/>候选定位 / 来源核对"]
        TYPES["受信运行时类型注册"]

        subgraph MS["Memory Service"]
            ING["Evidence Ingestion<br/>仅登记来源"]
            PROP["Proposal Validation<br/>证据、权限、版本、幂等"]
            DOMAIN["通用与 Interest 领域规则"]
            EVIDENCE[("L2 证据 / L3 来源引用")]
            STATE[("L1 通用记忆状态")]
            PROJ["L0 可重建投影"]
            NOTE[("临时便签")]
            READ["Memory Reader<br/>作用域、有效期、渐进读取"]
            LIFE["Lifecycle Manager"]
        end
    end

    ROUTER --> ING
    ING -->|"幂等登记"| EVIDENCE
    ING --> RULE
    RULE -->|"确定性规则生成增量任务"| TASK
    SCHEDULE -->|"到期 Dreaming / 智能任务"| TASK
    GOAL -->|"目标复核任务"| TASK
    TASK --> POLICY
    POLICY -->|"授权与预算有效"| COORD
    COORD -->|"幂等提交 Task Query"| TQ
    RT -->|"可查询 RunOutcome / 等待状态"| OUTCOME
    OUTCOME -->|"结合 Receipt 更新精确处理范围"| TASK
    MT --> PROP
    MRT --> RETRIEVE
    RETRIEVE --> READ
    RETRIEVE -->|"按受信主体跨会话搜索 / 读取原文"| SS
    GT --> GOAL
    ST --> SCHEDULE
    PROP --> TYPES
    PROP --> DOMAIN
    PROP -->|"CAS 提交 + Receipt"| STATE
    PROP -->|"便签提交 + Receipt"| NOTE
    PROP -->|"证据关联"| EVIDENCE
    STATE -->|"派生与失效"| PROJ
    MRP --> READ
    CPR -->|"相关目标和日程片段"| GOAL
    CPR -->|"相关时间片段"| SCHEDULE
    READ --> PROJ
    READ --> STATE
    READ --> EVIDENCE
    READ -->|"读时过滤到期与撤销"| NOTE
    LIFE --> NOTE
    LIFE --> STATE
    LIFE --> PROJ
```

- **当前上下文与长期记忆：** SessionService 拥有原始 Transcript；Context Engine 从授权历史、Run 事实和 MemoryReader 候选构造 Snapshot。L0–L3 是通用读取深度，不是四套独立服务；L3 保留来源引用，原始数据由各自 owner 保存。
- **主动检索：** L0 提供线索和稳定引用，当前 Run 有相关引用时通过 `memory.expand` 查细节；L0 无线索或展开不足时通过 `memory.search` 查找 L1/L2 与有权访问的跨会话来源，再按引用展开。两者经受控 Tool Executor 调用，由 Personal Agent Retrieval Coordinator 汇合 Memory Reader 与来源 owner；只读查找不需新子 Run，也不等同于后台学习。
- **三种学习模式：** Online 在当前 Run 提交局部提案；Incremental 由新证据和确定性规则生成持久任务；Dreaming 由 Schedule Manager 触发较广范围反思。事件登记本身不启动模型，增量与 Dreaming 分别授权且共享证据处理进度。
- **通用执行与结果：** Profile 由应用层注册；对话、独立任务和子 Run 共用 Harness Runtime。Coordinator 是 PersonalTask 生产者，可靠提交通用 Task Query 并关联 Run；Outcome Handler 结合可重复消费的 RunOutcome 和业务 Receipt 更新精确任务范围。Memory、Goal、Schedule 各自维护权威数据并独立提交；父 Run 的临时委派由 Runtime 直接受控创建，不进入 PersonalTask。
- **类型与失效：** 受信应用可在运行时注册带版本的个人信息类型，模型只能选择已授权类型；Interest 是 Memory 领域扩展。临时便签单独管理，Reader 每次检查有效期；冲突中的已确认记忆退出无条件 L0，在 L1 留待复核。

## 七、State / Event / Checkpoint 的真实语义

- **RunState：** Runtime 的权威控制状态，通过版本检查更新。
- **InvocationIntent/Result：** 外部工具执行前后持久化事实，具备幂等与 `unknown_outcome` 语义。
- **Checkpoint：** 带版本的恢复快照及待处理工作引用；不能证明外部副作用已提交。
- **RuntimeEvent：** 低频 durable fact + 高频 ephemeral delta；客户端通过游标重放持久事件并去重。
- **Transcript：** 原始会话/模型可见历史，不等同于 Runtime Event；**Trace** 是观测投影，不是状态 Store。
- **RunResult / FinalAnswer：** Journal 终态事务的安全摘要和可展示答案；`Finish` 是 Loop 候选而非终态证据。失败、取消或待核对状态不能投影成成功的助手最终消息。
- **LoopState：** Loop 语义的纯控制数据，由 Runtime 与已消费事实游标共同持久化；不保存原始会话或原始 Provider payload。
- **ProviderContinuation：** Provider 私有续接状态（例如思考模式下必须回传的 assistant 历史原文）以不透明 payload 保存在 Journal 的 run-scoped 私有表；随 `MODEL_COMPLETED` 与 durable 事件/状态/Checkpoint 同事务提交，随 Run 级联删除，每个 Run 只保留最新一条。它不是 RunState/Checkpoint/Transcript/Event 的一部分，也不得进入 SSE/Trace/Eval/日志；只有同一 Provider 与相同续接协议的后续模型调用可读取，否则 Runtime 丢弃并回退到普通语义历史。
- **Transcript 补偿：** SessionService 以稳定 entry ID 幂等写入已提交 FinalAnswer，并由 Session 读取及启动/周期扫描至少一种主动补偿入口核对缺失的助手消息；重复完成通知只产生一条符合版本规则的最终消息。跨存储仍不宣称共同事务。
- **公开事件：** durable 事件按稳定游标安全重放，高频 token delta 可丢失；重连只恢复可证明的进度，不把暂态文本当最终答案。显式认证的取消命令与订阅断连分开。成功、失败、取消及待核对状态均须可查询。
- **版本与保留：** 运行中的 Run 绑定 Contract/策略/Checkpoint/工具定义版本；无兼容或迁移证据时拒绝自动恢复，并保留未决 Invocation 的核对入口。来源按保留/删除规则消失时标记不可完整重放，不重新抓取已无权访问的数据。

**持久化原则：** Harness 自有 RunState、invocation intent/result、durable event append 尽可能在同一数据库事务边界内提交。外部业务效果不能加入该事务，依靠先存意图、稳定幂等键、结果查询和人工对账处理崩溃窗口。当前按**单 Worker**验收；未来增加多 Worker 时再完成 lease/fencing 和恢复并发测试。

## 八、历史能力分期与验收依据

下表记录 2026-10-28 基线的阶段性目标，不表示各项仍待实现，也不替代 [`docs/reports/`](docs/reports/) 的逐批证据。Batch01–10/G1 的当前验收结果见[阶段一汇总](docs/reports/PHASE1-ACCEPTANCE.md)。

| 阶段 | 核心交付 | 必须证明 |
|---|---|---|
| **P0 Foundation** | Contracts/Ports、仓库、ADR、Fake、架构检查、离线 CI | clean install、JSON-safe 版本化契约、身份污染拒绝、无禁止依赖 |
| **P1 Executable Core** | Runtime、单 Loop、简单 ContextBuilder、Fake Memory、Gateway Port、静态 Registry、Dispatcher、基础 Policy、InMemory 状态/事件 | Fake Model → 只读 Fake Tool → Observation → 最终回答；预算/取消/异常/信任测试；两个 Fake Model 可替换 |
| **P2 Reliable Core** | Durable Journal/Checkpoint/Replay、审批绑定、未知结果恢复、Context Compaction、Memory SQL Adapter、安全观测 | crash/restart/dedup/owner/tenant/审批篡改/隐私 canary/事件 replay 全部测试通过 |
| **业务集成** | Backend Service Adapter、真实 Provider、Run owner 分流与回滚 | 先只读后写；未通过幂等与单 owner 安全门禁不得开放写操作 |

测试应通过真实 Runtime 入口运行 Fake Provider；付费真实模型 Benchmark 单独执行，不能替代确定性正确性测试。每个阶段输出实际 **PASS / FAIL / NOT RUN**，不能仅凭 CI 配置存在就宣称通过。

## 九、只预留扩展点，不预实现复杂系统

版本化的 `agent_profile_ref` / `strategy_id`、`parent_run_id`、`parent_step_id`、correlation ID、Capability Metadata 与预算，为受控 Child Run、Skills、Handoff、Workflow 和动态模型路由提供扩展位置。Interest 子 Run 已有具体案例并由 [ADR-0017](docs/adr/ADR-0017-personal-memory-learning-and-subagent.md) 冻结安全语义；[ADR-0019](docs/adr/ADR-0019-unified-runtime-task-query-and-context.md) 进一步固定统一 Runtime 与通用后台任务入口，但父子 Run 和 Task Query 代码仍未实现。其他能力没有具体可测试场景时不引入复杂调度框架。任何改变 Core Contract 或授权语义的改动必须先写 ADR 和测试。

生命周期扩展内核见 [ADR-0030](docs/adr/ADR-0030-harness-lifecycle-extensions.md)（P1 设计冻结，2026-11-29；P2–P9 已落地，阶段验收见 `docs/reports/Harness-Lifecycle-Extension-P*.md`）。设计复用已存在的领域 Port。`backend/src/harness_core/lifecycle/` 提供静态注册、冻结、匹配、排序与六个触发点（`approval.policy`、`approval.review`、`context.contribute`、`run.pause`、`run.before_complete`、`event.committed`）的类型化调用：限时、取消、异常/非法结果隔离、重入拒绝与安全诊断；Host 经该内核静态装配 Reviewer、Approval Policy、Context Contributor、Pause Hook、Completion Hook 与 Trace Observer。Runtime 继续拥有执行授权、预算、事务与恢复；观测层（Standard Trace、Debug Payload Capture、Trace Integrity）只在已提交事实或显式启用边界消费，不进入 Run 控制流。

## 十、依据与规范优先级

初始架构设计参考了 **2026-10-28 的五份 OtakuNeko Harness Foundation Audit**；它们是**当时的静态代码分析，未运行测试**。当前实现及验收事实以本仓库代码和 [`docs/reports/`](docs/reports/) 为准；历史审计的目标建议不自动覆盖已接受的架构决定。

新代码的遵循顺序：**已接受的 ADR + 有效 Contracts → Architecture Baseline → Migration Plan → 旧 OtakuNeko 实现**。拟议 ADR/Contract 在接受并完成版本化落地前不改变该顺序。统一运行与任务/上下文目标由 ADR-0019 修订 ADR-0001/0017/0018 的相应目标表述；身份、数据库与媒体日历决策见 ADR-0008–0010；外部来源只读及本地合并见 ADR-0012。若与既有 Batch11-A 草案冲突，以新 ADR/Contracts 为准，并在实现前同步物理 Schema/报告状态。发生冲突时必须记录新 ADR，而不是为了兼容旧实现悄悄修改内核架构。

## 十一、多 Run 并发与运行隔离契约（P1 固化）

本节固化当前实现已经成立、并经确定性屏障测试与 B0 基线验证的并发语义；后续阶段（P2–P6）只能在此边界内增强，不得重新设计 Harness Core。

1. **Runtime 可重入。** `AgentRuntime` 是进程级共享执行服务，可同时承载多个互不相关的 Run；每个 Run 拥有独立 `_RunSession`（RunState、BudgetTracker、ContextSnapshot、消息历史、Run-scoped 容器）。禁止按 Session 复制 Runtime，也禁止引入多进程 Agent 执行。
2. **根 Run 状态隔离。** 不同根 Run 的取消、失败、审批等待与预算耗尽不改变其他根 Run 的状态、事件或额度；共享基础设施（数据库、Provider、MCP Transport）故障可以同时影响多个 Run，但必须如实反映到各自 Journal 事实。
3. **Session 单活跃 Run。** 同一 Session 同时最多一个活跃 Run（`session_slots` 单槽 + `SessionBusy`）；不同 Session 在资源允许时独立准入。该约束不属于本期改造范围。
4. **Run 预算是执行额度，不是请求计数。** 每个根 Run 拥有独立 RunBudget；累计模型/工具调用额度与“系统同时执行数量”是两类不同约束。开发环境允许累计额度无上限（`None`），但每次消耗仍须完整记账。父子 Run 受同一任务树预算约束，父级总量不得通过反复派生子 Run 被绕过（P3 补齐结算语义）。
5. **Journal 是 durable 事实来源。** RunState、durable event、Checkpoint、Budget snapshot、Invocation intent/result 在同一提交边界内原子提交，per-Run `sequence` 连续，状态版本 CAS。正常读路径不得依赖扫描全量历史；提交热路径只允许使用定向事实（已知 event id、最大 sequence、必要的对账事件），需要全量历史时必须显式隔离为对账场景。
6. **断连不取消。** HTTP/SSE 断开、页面刷新、前端切换 Session 都不取消已接纳的 Run；Run 继续推进并由 Journal/Progress Buffer 提供可恢复投影。取消、审批、恢复、重试必须显式绑定 `session_id` + `run_id`（必要时 `invocation_id`/`approval_id`/`state_version`），不得依赖“当前活跃 Run”等隐式选择。
7. **查询路径只读。** `list_runs`、`get_run_view`、`list_events`、`list_progress`、SSE 轮询不得写业务状态，也不得为“修复”而扫描或修复整个 Session。状态修复的显式入口是：应用启动扫描（`repair_all_transcripts`）、Run 准入前修复、显式 transcript 读取（幂等、健康时零写）、终态提交后的协调。禁止使用永久“已修复”标志掩盖后续异常。
8. **增量事件契约。** 事件读取按 `(run_id, sequence)` 索引做 `after_sequence` + `limit` 分页，不再把全量历史取回 Python 过滤；SSE 每轮只查询目标 Run 的状态与增量事件，并在终态 durable 事件完整交付后关闭。durable 事件与 ephemeral delta 严格区分，ephemeral 不写入 SQLite、不作为最终答案。
9. **全局资源限制独立于 Run 累计预算。** 同时执行的根 Run、模型请求、工具调用数量由 Host / Infrastructure 策略控制并可配置；不得把并发限制实现为累计调用次数上限，也不得写死在 Core 执行逻辑中。等待审批、等待子任务不占用模型/工具执行槽位。
10. **Core 保持业务无关。** Core 只理解通用 Run、Budget、Resource Scope 与事件语义；Bangumi、Media、Memory、Schedule 等业务含义不得进入 Core。工具资源冲突域来自受信 Capability Descriptor / Tool Metadata / Host 策略，模型不得自行声明高风险工具“无冲突”。
11. **执行对象安全回收。** 按 `run_id` 建立的进程级容器（Run Lock、Execution Ownership、CancellationToken、Tool Lease、Progress Buffer、子任务取消链）必须有明确生命周期；终态后可回收且不得在仍有持有者/等待者时删除锁对象（否则会出现同一 Run 两个锁并破坏互斥）。
12. **允许的共享。** 不可变对象、只读配置与受控基础设施（单写者数据库执行器、Provider 客户端、Catalog）可以共享；任何未经隔离的可变执行状态不得跨 Run 共享。

## 十二、Host 并发准入、Provider 限流与前端投影（P4–P5 固化）

本节记录 P4–P5 实际落地的并发边界；实现与验收证据见 `docs/reports/multi-run-P4-lifecycle-and-admission.md` 与 `docs/reports/multi-run-P5-frontend-concurrency.md`。

1. **准入在 Host/Application，Core 不含并发策略。** `RunAdmissionController` 位于 `harness_application.sessions`，只理解通用 `RunKind`（`interactive` / `background`）与计数，不理解业务语义。并发上限来自 `HostConfig`：`max_active_root_runs`、`max_active_interactive_runs`、`max_active_background_runs`，默认 `None`（不限制）并在配置加载时校验为正整数或空。父子 Run 仍受任务树规模与既有预算约束；P4 不引入新的 Core 调度器。
2. **准入只作用于新接纳的 Run。** 交互式 Run 在真正开始执行前于 `_run` 的 Run 锁内预留槽位；后台任务 Run 在 `_recover_task_run` 创建执行任务前预留。已接纳 Run 的恢复、终态结算与 SSE 订阅不经过准入判断；槽位在任务完成回调中释放，失败路径释放且不会重复释放。
3. **超限行为是结构化拒绝，不是静默排队或取消其他 Run。** 达到上限时抛 `RunCapacityExceeded`（`code=run_capacity_exceeded`，含 `capacity`/`limit`/`active`），HTTP 与 Control API 均映射为 429，前端不得把拒绝伪装成 Run 失败。当前不提供跨进程队列；同 Session 单活跃 Run 契约保持不变。
4. **Provider 并发限制属于 Infrastructure，且与 Run 预算严格分离。** 设置 `max_in_flight_model_calls` 时，`build_host` 用 `ModelRequestLimiter` 包裹所选模型网关，以信号量限制共享 Provider 的在途请求数；成功、失败、取消都必须释放槽位；该限制只控制同时执行数量，不改变每个 Run 的累计额度，也不重试结果不明的请求。
5. **活跃 Run 查询是有界、owner 作用域的实时集合。** `SessionService.list_active_runs(identity, limit<=100)` 只读取 journal 的未终态 Run（`RunJournalPort.list_unfinished_runs`）并按 owner 过滤；HTTP `GET /api/v2/agent/runs/active` 与 Control API `GET /v1/runs/active` 暴露同一语义，不得通过扫描全部历史 Run 生成。
6. **前端只做投影，不拥有 Run 生命周期。** 前端以 `useRunExecutionStore` 维护 per-Session 视图（消息、草稿、模型/推理选择、滚动位置、活跃 Run 指针）与 per-Run 执行状态（状态、输出缓冲、活动时间线、durable 游标、ephemeral progress 版本、订阅身份）。切换 Session 只切换渲染目标，不取消后端 Run、不清除其他 Session 的投影；订阅按 `run_id:generation` 管理，同一 Run 同时最多一个活跃订阅，终态关闭。
7. **状态来源优先级。** Run 状态以服务端状态查询/事件为准；侧栏状态来自后端活跃 Run 查询与本地缓存的并集，不得仅凭本地历史推断“已完成/已取消”。durable 事件按 `sequence` 单调应用并去重；ephemeral 文本只累积在内存缓冲，终态以 durable assistant 消息为权威结果，避免最终消息与流式消息重复显示。
8. **身份与重试隔离。** 身份切换清空旧用户的投影缓存；Retry 产生的 Run 保留独立身份，旧 Run 的迟到事件只能更新旧 Run，不得写入新 Run 的缓冲或追加重复用户消息。
9. **资源生命周期。** 前端在 Run 终态后清理输出缓冲与订阅；后端 Run 锁、执行所有权、CancellationToken、工具租约按 P1/P3 契约回收，不得随累计历史 Run 数无界增长。
10. **范围与非目标。** 仍为单进程 asyncio、单 uvicorn worker；不支持跨进程调度、同 Session 多 Run、分布式队列或每 Session 独立 Runtime。浏览器端 E2E 的结果必须在阶段报告中如实标注 PASS/NOT RUN；未运行不得宣称产品体验已验证。

## 十三、全局事件、运行状态同步与通知（P0–P6 固化）

本节记录 2026-11-25 落地的应用级事件、结果可读/已读与通知基础设施。实现与逐项证据见 `docs/reports/global-event-notification-implementation-report.md`。

1. **唯一权威不变。** Journal 是 Run 状态的 durable 权威，Transcript 是会话正文的权威，前端只有一个 Run 状态投影（`useRunExecutionStore`）。全局事件、对账响应与 per-Run SSE 都只是观察通道，不产生第二份状态权威。
2. **事务性 Outbox。** Journal SQLite schema v16 新增 `run_state_outbox`，在 `_commit_in_transaction` 内与 `runs` 状态 UPSERT 同一 `BEGIN IMMEDIATE` 事务写入。只发布生命周期变化（created/start、waiting_approval/waiting_input、pause/resume、终态），不对 token、工具增量或普通 checkpoint 写 Outbox；状态未变化不重复发布；无 `run_owners` 归属的 Run 不发布（不可安全投递）。
3. **事件契约最小化。** `harness_core.contracts.application_events.ApplicationEvent` 只含 `event_id/sequence/event_type/source/subject_id/occurred_at/tenant_id/principal_id/session_id/payload/schema_version`；Run 事件 payload 仅有 `run_id/status/state_version/last_durable_sequence/updated_at/session_id/error_code`（错误码白名单），禁止模型正文、思考、工具结果与凭据。Core 只定义通用事件与 Port，不含 UI、Toast 或业务通知语义。
4. **范围与游标。** 事件按 `(tenant_id, principal_id)` owner 作用域增量读取，`sequence` 为单写者 Journal 内全局自增；owner 过滤造成的序号空洞是正常现象，不代表丢事件。跨数据库不混用局部 sequence，Transcript 使用独立 outbox，不计入此游标。
5. **结果可读与已读分离。** `run.state` 终态只表示 Run 结束；`run.result_readable` 在 assistant Transcript entry 持久化成功后由 Application 层写入（含 `position` 与 `state_version`），表示正文可可靠读取；两者都不等于用户已读。Transcript SQLite schema v12 保存每 entry 的 `position` 与 `session_read_state.read_position`，未读 = `role='assistant' AND position > read_position`，已读游标单调推进。
6. **前端连接与降级。** `GlobalEventsProvider` 在应用层维护单条 `GET /api/v2/agent/events` 连接，生命周期不依赖 ChatPage/当前 Session；`reconcileOnce`（快照 + 活跃 Run + 批量状态查询）承担初始恢复、断线降级、游标过期恢复与低频一致性校验。ChatPage 的 10s 轮询已移除，per-Run SSE 仍只服务当前可见 Run 的详细内容。
7. **通知与传输分离。** `notificationService` 接收通用通知输入（类型/标题/描述/严重程度/来源/去重键/分组键/时长/导航动作），负责有界队列（最多 3 条可见）、稳定去重与身份隔离；Chat 策略决定“是否通知”，Toast Bridge 只负责用现有 `@lobehub/ui` ToastHost 展示右上角通知。业务模块不得自建通知宿主或计时器。
8. **跨标签页。** 同一 origin 通过 BroadcastChannel + 持久去重键尽力避免重复通知，但不声称严格 exactly-once；隐藏标签页继续同步状态，不抢占通知展示。
9. **身份隔离。** 事件、投影、通知去重与通知动作均带身份代次（`identityEpoch`）；身份切换清空旧队列与缓存，旧身份通知不得打开新身份页面。
10. **非目标。** 不建设完整通知中心、桌面推送、复杂通知偏好；不合并业务数据库；不改变 per-Run SSE 的内容流语义。
