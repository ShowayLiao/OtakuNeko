# ADR-0019：统一 MainRuntime、通用 Task Query 与上下文来源

- **日期：** 2026-11-16
- **状态：** Accepted（目标设计；不表示代码已实现或批次已验收）
- **依据：** 用户确认采用《OtakuNeko 架构设计原则与指南 v2》的已冻结方向，并确认复用现有 Runtime、由一个逻辑 MainRuntime 统一控制
- **修订范围：** 细化 [ADR-0001](ADR-0001.md) D03/D09/D10、[ADR-0017](ADR-0017-personal-memory-learning-and-subagent.md) 与 [ADR-0018](ADR-0018-personal-memory-continuous-learning.md) 中的后台任务接纳和上下文边界；保留其权限、数据所有权与记忆授权规则
- **有效契约：** [CONTRACTS.md](../../CONTRACTS.md) §8、[Personal Memory v2](../contracts/personal-memory-learning-v2.md)

## 背景

现有 `AgentRuntime`、纯 `LoopEngine`、Journal、MemoryReader 和工具执行链已提供单 Run 的执行基础。当前 `RunRequest` 绑定 Session 和用户输入，不能作为无对话的后台任务请求；`ToolScheduler` 仅协调工具租约，不负责跨 Run 的任务队列。现有 Personal Agent 目标设计中，Coordinator 直接向 Runtime 发内部 Run 命令，尚未明确通用 Task Query 的接纳、调度和结果反馈边界。ContextSnapshot 已有来源清单与压缩语义，但通用只读 ContextProvider、Run 级基线及 Provider 缓存用量仍是目标。

## 决策

1. **一个逻辑 MainRuntime。** 它是确定性的通用执行控制入口，复用现有 Run Runtime、纯 Loop、Journal 和 Tool Executor。Application/SessionService 负责认证、会话归属和对话准入；MainRuntime 接收受信对话命令、通用 Task Query 和父 Run 委派，负责实际 Run 创建、状态转换、派发、取消、预算及恢复。Main Agent 只是对话 Profile，不是后台任务必经的模型调用。不得另建 Personal、Workflow 或 Subagent Runtime。初期一个 composition/process 拥有派发与 Run 执行控制权；这不是限制同一进程内只能有一个活动 Run。第二个进程不得同时接管同一 Harness Journal 的执行，跨进程部署须先另立 lease/fencing 契约并验收。
2. **统一 Run/Loop。** 对话 Run 与独立 Task Run 是 Root Run，Child Run 由父 Run 经 Runtime 受控委派；三者使用相同执行与 Journal 语义。Child Run 继承权限交集和收紧预算，保留稳定父子关联、取消与恢复；独立 Task Run 不自动继承某个 Session 历史，也不因对话窗口关闭而取消。Profile 由受信应用注册并版本化，描述输入输出、上下文、工具需求和限制；Profile 引用不授予权限。
3. **通用 Task Query 接纳。** Core 拥有通用请求的持久接纳、幂等关联、就绪判断、有限派发、状态查询及可重复消费的 RunOutcome；初期将 Query 记录与 Run Journal 放在同一 Harness 自有事务存储，由 Core Port 外的 Adapter 实现。Task Query 是接纳信封，接纳后复用 Run 执行契约，不把现有 Session 绑定的 `RunRequest` 冒充后台请求。生产者声明依赖、互斥和优先级等通用调度信息，并负责业务合并；Runtime 只执行可信声明及资源上限，不理解 Interest、Dreaming 或 Goal。初期单 Worker 可实现有界队列；引入多进程前另需 lease/fencing 与接管证明。
4. **PersonalTask 的所有权。** Personal Agent Service 持有 AnalysisTask/PersonalTask、来源证据、业务合并、授权设置和实际处理进度。Coordinator 只可靠提交 Task Query、保存关联并消费 RunOutcome；它不拥有第二套 Run 队列、Loop、审批或 Journal。Run 成功不等于领域任务完成，Outcome Handler 必须结合结构化结果与领域 Receipt 按精确范围推进进度。Online Learning 仍在当前 Run 通过受控工具提交；增量学习和 Dreaming 在有效独立授权下生成 Task Query。父 Run 临时委派 Child Run 不绕行 PersonalTask 队列。
5. **统一工具边界。** Agent 发起的 Service 查询或变更通过现有 Registry → Schema → Policy → 必要 Approval → 持久 Intent → Executor 和外部 MCP Adapter。Service 内部 Proposal、CAS、Receipt 和资源 ACL 仍由领域持有；确定性内部维护不需要模型或 Proposal。外部能力的传输方式不改变 Core 的通用 Tool Port；不向 Core 加入 Personal Proposal 专用分支。
6. **通用只读上下文来源。** Context Engine 可经受信注册的 ContextProvider 获取有界、带来源版本/有效期/信任标签的 Fragment，Provider 不拼最终 Prompt、不调用模型、不写领域状态。现有 `MemoryReader` 保留为记忆专用读取契约；应用可将它适配为通用 Fragment 来源，但同一来源不得通过两条路径重复注入。Goal、Schedule 等仍由各自 Service 拥有，ContextProvider 不改变权威状态或读取权限。模型主动搜索与展开仍走受控 Tool Executor。
7. **缓存感知但安全优先。** Context Engine 在 Provider 合法消息布局内稳定已授权工具定义、指令和 Profile 顺序，Run 内保留可追溯基线，按真实顺序追加已提交交互；普通更新按相关性刷新。撤销、遗忘、过期、来源删除或权限变化必须阻止旧内容继续发送，必要时重建 Snapshot 或安全停止。Compaction 不修改 Journal/Transcript。Provider Adapter 负责实际序列化和支持的缓存参数，观测归一化可用的缓存 token、成本和延迟；不支持的维度保持 unavailable，不承诺命中率或跨用户缓存复用。

## 保留的安全与恢复边界

可信 `ExecutionContext`、actor/subject/delegation、资源 ACL、审批绑定、稳定 invocation/idempotency、unknown outcome 核对、Journal-first 和安全 Event 规则均保留。Task Query 提交确认丢失时应按稳定键核对原接纳记录，不能再创建一个 Run；RunOutcome 可重放但不能重做领域效果。来源或授权版本失效时，恢复不能把改变后的 ContextSnapshot 当作原模型调用输入。Core 不持有业务数据库，也不声称跨进程 exactly-once。

先行裁决的可检查语义集中在 [CONTRACTS.md §8](../../CONTRACTS.md)：单进程执行权与派发前复验、`AcceptFact`/`CommitTransition` 及外部 Intent 顺序、Task Query 的稳定键与单 Run 绑定、身份/委托撤销、Session History 与 Run Facts 的来源边界。记忆的 Source/Evidence/推断分层及遗忘约束以 [Personal Memory v2](../contracts/personal-memory-learning-v2.md) 为准。原始数据删除的范围、保留期与备份处置需针对具体 owner 再定政策；本 ADR 不以“遗忘”冒充已完成物理删除。

## 与既有决策的关系

ADR-0001 D03 的“单 Agent、单 Worker 起步”仍描述早期交付边界；本 ADR 冻结后续通用任务与委派的目标，不追认早期批次已实现队列。D10 的 Memory Service 所有权和 MemoryReader 保留；“唯一读取入口”限于记忆专用依赖，不排斥通用只读 ContextProvider。ADR-0018 的 `Coordinator → 内部 Run 命令` 目标由 `Coordinator → Task Query → MainRuntime → 独立 Root Run` 细化；它的学习开关、授权、证据进度及 Receipt 规则保持有效。

## 备选方案

- 各 Service 自建执行队列并直接启动 Run：会复制接纳、恢复与结果状态，拒绝。
- 另建 Personal Runtime 或后台 Agent 基类：形成第二套状态权威和权限链，拒绝。
- 立即引入通用 DAG/消息中间件、跨进程 Worker 或独立缓存服务：缺少当前验收证据，暂不采用。

## 验证要求与状态

后续实现须用 Scripted Fake Model、Fake Memory/Tool 与故障注入证明后台任务不消耗 Main Agent 模型调用、非 Personal 生产者可提交、幂等接纳与结果消费、父子权限/预算收紧、撤销后上下文失效、工具单一审批路径及缓存指标缺失语义。真实缓存效果需另用获授权的真实模型对照评估。本文是设计决策；实现和 PASS 状态只由后续 `docs/reports/` 证明。
