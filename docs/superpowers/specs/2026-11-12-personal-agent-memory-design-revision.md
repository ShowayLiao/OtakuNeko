# Personal Agent Memory 设计变更报告与目标流程

> 后续统一执行决策见 [ADR-0019](../../adr/ADR-0019-unified-runtime-task-query-and-context.md)：下文“Coordinator → 受信内部 Run 命令”现由“Coordinator → 通用 Task Query → MainRuntime → 独立 Root Run”细化；本报告保留 2026-11-12 的审计和记忆领域语义。

- **日期：** 2026-11-12
- **状态：** 目标设计已按 [ADR-0018](../../adr/ADR-0018-personal-memory-continuous-learning.md) 与 [Memory v2 Contract](../../contracts/personal-memory-learning-v2.md) 冻结；不代表实现验收
- **范围：** 文档与未来实施影响，不修改 Python、业务数据库或已有用户数据

## 1. 现状审计与变更理由

| 已有组件或文档 | 当前事实 | 本次处理 |
|---|---|---|
| `backend/src/harness_application/sessions/service.py`、`transcript.py` | SessionService 拥有原始 user/assistant Transcript 与准入；不存在已实现的 Conversation Outbox | 保留所有权；设计同事务 Outbox 与独立消费进度 |
| `backend/src/harness_core/runtime/engine.py`、`loop/`、`state/` | 已有通用 Runtime、Loop、Journal 和工具执行链；未发现通用子 Run/内部任务准入的实现 | 复用单 Runtime；未来增加父子和内部 Run 合同，不建专用 Dreaming Runtime |
| `backend/src/harness_core/ports/memory.py`、`contracts/memory.py` | 有 `MemoryReader` Port、Query 与旧数值 confidence DTO；Memory Service 尚未落地 | 保留读取边界；另设通用 Memory 目标 DTO 与版本化渐进读取扩展 |
| [ADR-0017](../../adr/ADR-0017-personal-memory-learning-and-subagent.md)、[Memory v1](../../contracts/personal-memory-learning-v1.md) | 固定了子 Run、安全、事件摄取与 Interest 假设，但把后台语义分析主要放在 Dreaming/用户触发之后 | 新 ADR 正式增加授权事件驱动增量学习与通用 Memory，不改写历史验收 |

保留：Transcript/Journal 分离、同事务 Outbox 的目标边界、稳定来源版本、受信执行身份、工具 Policy/Approval、Memory CAS/Receipt、子 Run 可靠恢复、五级兴趣可信度、便签读时失效、SQLite/PostgreSQL 双目标。变更：三种学习模式、三个独立开关、通用类型注册、AnalysisTask 精确证据进度、Outcome 闭环，以及主 Run 在既有授权覆盖时可直接启动子 Run。

## 2. 目标架构与数据流

[ARCHITECTURE.md 的 Personal Agent Memory 图](../../../ARCHITECTURE.md#personal-agent-service-的记忆模块目标设计)展示统一 Runtime、Session/Working Memory、通用 L0–L3、事件触发和任务反馈。Workflow Profile 是应用层配置，Harness Core 只执行；Goal/Schedule 保持各自权威数据。箭头表示调用/提交，返回值沿调用链返回。

### 2.1 普通对话与当前上下文

```mermaid
sequenceDiagram
    participant U as 用户
    participant S as SessionService/Transcript
    participant H as Harness Runtime
    participant C as Context Engine
    participant M as MemoryReader
    participant L as Model Gateway
    U->>S: 消息
    S->>S: 同事务持久化 entry 与 Outbox 引用
    S->>H: 受信主 Run 命令与授权历史
    H->>C: 构造本次 Snapshot
    C->>M: 按受信作用域查询 L0/L1 与有效便签
    M-->>C: 有界候选、来源与版本
    C-->>H: ContextSnapshot
    H->>L: 模型调用
    L-->>H: 最终答复或工具提案
    H-->>S: 已提交 FinalAnswer/RunOutcome
    S-->>U: 回复
```

当前 Session 历史、Run Observation/Compaction 与长期 Memory 在 Context Engine 汇合。普通对话不强制触发 Memory Tool 或新的分析 Run；Compaction 不能直接写长期记忆。

### 2.2 当前 Run 形成个人记忆、兴趣假设或便签

```mermaid
sequenceDiagram
    participant H as 当前 Harness Run
    participant T as 受控个人信息工具
    participant M as Memory/Goal/Schedule Services
    H->>H: 语义分类，选择已注册类型
    H->>T: 一个或多个结构化领域提案
    T->>M: 分别校验来源、ACL、版本、幂等
    M-->>T: 各领域独立 Receipt/错误
    T-->>H: 已提交 Observation
    H->>H: 准确汇总成功与失败项
```

Online Learning 默认开启且可关闭；关闭后仅响应明确“记住”。用户明确陈述的非敏感事实可自动保存，敏感/高影响内容需询问。已授权完整子 Run 可以由主 Run 直接启动；超出授权再询问。Memory、Goal、Schedule 不要求分布式原子提交。

### 2.3 事件驱动增量学习

```mermaid
sequenceDiagram
    participant S as Transcript Outbox/Business Event
    participant E as Evidence Ingestion
    participant Q as Learning Rules/Task Store
    participant A as Authorization Policy
    participant C as Coordinator
    participant H as 统一 Harness Runtime
    participant M as Memory Service
    participant O as Outcome Handler
    S->>E: 已提交来源 ID 与版本
    E->>E: 幂等登记，不调用模型
    E->>Q: 新证据与精确待处理范围
    Q->>A: 达到阈值，生成持久 AnalysisTask
    A->>A: 复验增量开关、来源、类型、预算
    A->>C: 可执行任务
    C->>H: 受信内部 Run 命令
    H->>M: 受控 Memory Proposal
    M-->>H: Memory Receipt
    H-->>O: RunOutcome 或等待状态
    O->>Q: 终态结合 Receipt 更新精确已处理范围
```

事件消费、证据登记和语义分析各有独立进度。任务运行时新增的证据不会被误标为已处理；失败前已提交的效果以 Receipt 为准，剩余范围继续待处理。Incremental 与 Dreaming 共用证据处理记录，避免重复分析。

### 2.4 Dreaming / Reflection

```mermaid
sequenceDiagram
    participant S as Schedule Manager
    participant Q as AnalysisTask/共同证据进度
    participant C as Coordinator
    participant H as 统一 Harness Runtime
    participant M as Memory Service
    participant O as Outcome Handler
    S->>Q: 到期且 Dreaming 授权有效
    Q->>Q: 检查待处理证据与反思需求
    alt 无实际需求
        Q->>Q: 标记 skipped，不调用模型
    else 有实际需求
        Q->>C: 冻结证据范围和设置版本
        C->>H: 受信 Reflection Profile 内部 Run
        H->>M: 有变更时提交受控提案
        M-->>H: Receipt（仅有提交时）
        H->>H: 无变更时形成结构化 no-change 结果
        H-->>O: 终态 RunOutcome
        O->>Q: 核对结果与 Receipt，更新精确范围
    end
```

Dreaming 的知情默认开启只在已记录有效设置后成立；旧用户不追溯授权。增量学习默认关闭且可独立开启；二者都关闭时当前 Run 仍按 Online 设置运行。

### 2.5 临时便签到期及后续读取

```mermaid
sequenceDiagram
    participant H as 新 Harness Run/Context Engine
    participant R as Memory Reader
    participant M as Memory State/便签
    participant L as Lifecycle Manager
    H->>R: 查询当前有效记忆
    R->>M: 按受信主体读取并检查状态、时间、结束条件
    M-->>R: 有效 L0/L1 与便签，必要时展开 L2/L3
    R-->>H: 排除过期/撤销和无条件 L0 中的待复核记录
    L->>M: 稍后清理或重建投影
```

事件型便签缺可靠结束信号时保存有界兜底期限并标注推断。清理延迟不影响读时失效；原始 Transcript 的旧表述仍保留历史语义，不能重新变成当前有效偏好。

### 2.6 后续对话渐进读取记忆

```mermaid
flowchart TD
    Q["B 对话：用户询问历史细节"] --> C["Context Engine 有界预取 L0/L1"]
    C --> R{"L0/L1 有相关稳定引用？"}
    R -->|有| E["Agent 经 Tool Executor 调用 memory.expand"]
    R -->|无| S["Agent 经 Tool Executor 调用 memory.search"]
    S --> M["检索有权访问的 L1/L2 与来源索引"]
    M -->|找到候选引用| E
    M -->|无结果或无权读取| N["说明无法核实，不猜测细节"]
    E --> V["按当前主体复验来源、版本、有效期与预算"]
    V --> L["展开 L1/L2；必要时向 Source owner 读取 L3 原文"]
    L -->|细节不足、来源过期或矛盾且仍有预算| S
    L -->|无法核实或预算耗尽| N
    L -->|核对充分| A["按原话强度回答并保留出处"]
```

`memory.search` 由 Personal Agent 的 Retrieval Coordinator 汇合 Memory Service 与 SessionService/Business owner 的有界搜索；`memory.expand` 按引用核对细节。跨会话原文的索引和读取权仍属于 SessionService，L3 在 Memory 里只是引用。即使 A 对话中的“喜欢《命运石之门》第 23 集第 10 分钟”尚未形成 L1，B 对话也应能通过授权来源搜索定位、展开并准确复述；“喜欢”不能被答成“最喜欢”。旧对话的按需只读搜索不回填长期记忆，不需后台学习授权或完整子 Run。

渐进展开不在读取时重新计算兴趣可信度；已确认但待复核的旧记忆可带冲突标记进入 L1，不能作为无条件 L0 偏好。当前代码的对话搜索工具仅限当前 Session，尚不满足这里的跨会话目标。

## 3. 实施影响与依赖顺序

1. **基础契约。** 版本化 Memory 通用记录、受信类型注册、授权设置、AnalysisTask/Receipt 与渐进读取；明确 `memory.search` / `memory.expand` 的只读 Tool 契约及跨会话来源读取边界。Core 现有 MemoryReader 继续可用，扩展前做 Fixture/兼容验证。
2. **独立 Memory Service。** 在 SQLite/PostgreSQL 上验证 Source/Evidence、L1/L0、便签、CAS/Receipt、ACL、删除/纠正及读时失效；提供 L1/L2 候选检索，来源 owner 提供受控跨会话搜索与原文读取，不依赖 Harness Core 才能独立验收。
3. **通用 Harness 执行扩展。** 父子 Run 与内部 Run、授权 Profile/预算、稳定 intent、取消/恢复/Observation；仍只有一个 Runtime/Loop。不得把应用 Workflow 代码导入 Core。
4. **可靠学习闭环。** Session 同事务 Outbox、业务事件摄取、任务/进度、Coordinator、Outcome Handler；先用 Fake Model 和故障注入验证重复、崩溃、部分提交及授权撤销。
5. **领域与体验。** Interest、Habit、Personal Fact 分类规则；三个用户设置、可查看/撤销的变更记录和必要确认提示；再进行有界实际模型评估。

具体阈值、冷却间隔、默认预算与 UI 文案属于实施策略，需版本化配置和评估，不在此固定数字。当前代码尚无 Memory Service、Conversation Outbox、父子 Run 或 AnalysisTask；本设计不得被计为 Batch13 或后续批次的实现 PASS。

## 4. 尚未固定的实施参数

本轮已确认后台授权范围、历史回看、类型注册、已确认记忆复核和用户反馈方式；没有阻断目标架构的未决产品选择。证据阈值、批次大小、冷却间隔、Dreaming 周期、预算数值及 UI 文案将在各实施工作包用离线案例和成本评估确定，不能在缺乏评估时写成全局常数。
