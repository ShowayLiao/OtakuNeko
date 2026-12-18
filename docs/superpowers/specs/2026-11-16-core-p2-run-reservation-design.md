# Core-P2 持久 Run Reservation 设计

**状态：** 已获用户批准。P2 完成持久队列与 Run reservation；P3 完成 Profile 装配和实际 Run 执行。

## 目标

在不伪造 Session、不调用模型或工具的前提下，为 Core-P2 实现持久 Task Query 队列、唯一 Root Run reservation、原子 Journal 提交与重启核对。P2 持久化 Run 的排队起点；P3 在同一 Runtime/Journal 上解析受信 Profile 并实际执行该 Run。

## 范围

### Core-P2

- SQLite Journal 持久化 Task Query、调度状态、优先级、互斥键、依赖和唯一 Run 关联；扩展当前 v7 Schema，并保留旧 Journal 读取。
- 队列容量与并发上限由受信 Runtime 配置提供。就绪选择按 priority 降序、接受顺序 FIFO；互斥键在同一时间最多有一个活动 Run。
- 依赖必须位于相同可信 producer / tenant / authorization subject 范围。依赖全部成功终结后才就绪；依赖失败或取消时，下游 Query 进入拒绝终态。审批或核对等待不占活动执行槽，但保留已绑定 Run。
- 引入最小、版本化的 sessionless `TaskRunStart` 表示与 Journal reservation 语义。现有 `RunRequest` 仍专用于 Conversation，不能被 Task Query 伪造成 Session 请求。`ExecutionContext` 增加明确的 run kind：Conversation 要求有效 `session_id`，Task 允许 `session_id=None`；两种路径都要求服务端构造的可信身份与授权上下文。
- `TaskRunStart` 是由已接纳 Query 派生的 Core 内部执行信封，至少冻结 `query_id`、`profile_id/version`、`input_ref/version`、budget、deadline 和 schema version；不含 actor、subject、delegation、tenant、scope 或 Session 字段。受信 Query Authority 单独保存并提供 actor、subject、delegation、tenant、scope 与授权来源，Runtime/Application 在派发和恢复时重新构造并复验 `ExecutionContext`，不可从执行信封或用户 payload 反推身份。信封保留来源引用，不在 P2 解析业务输入或 Profile。
- 一笔 SQLite 事务同时写入 `query_id → run_id`、初始 QUEUED `RunState`、初始 Checkpoint 与 durable event。失败时整体回滚；提交后回执丢失时，重启按 Query ID 读回同一 reservation。
- P2 实现一笔 SQLite 事务同时提交终态 `RunResult` 与 Query CLOSED 状态/稳定结果引用的 Journal 能力，并以存储合同测试验证原子性和可重复读取；P3 的实际执行路径调用该能力完成终态提交。结果读取不会重新执行。
- sessionless Run 的可信主体与审批绑定由 actor、subject、delegation、tenant、run_id 及 query 关联；会话 Run 仍要求有效 session。P2 只冻结/持久化该绑定语义，不派发模型或工具 I/O。
- Core-P2 的 Runtime dispatcher 只选择并持久化 reservation；Profile 解析、输入解析与真实 `AgentRuntime` 执行归 Core-P3。

### Core-P3

- Application 可信注册、版本化并解析 Profile、输入/输出 Schema、上下文策略和工具需求。
- 对 P2 已绑定的 reservation 复验当前授权和来源，在同一 MainRuntime 中实际运行 Conversation、Independent Root Run 与 Child Run。
- 实现模型/工具循环、审批与核对的实际服务流程，以及 Root/Child Run 恢复执行。

## 架构与数据流

```mermaid
flowchart LR
    P[Trusted Producer] --> A[TaskQueryAdmission]
    A --> Q[(SQLite Journal: Task Query Queue)]
    D[TaskQueryDispatcher] --> Q
    D -->|one transaction| R[(RunState + Checkpoint + Event)]
    R --> Q
    R -. P3 resolves Profile and executes .-> E[Same MainRuntime / AgentRuntime]
    E -->|terminal Journal commit| R
    E -->|same transaction closes Query| Q
```

- Core 持有队列状态、reservation、Run 关联和调度事实；Application/Auth 提供可信 producer authority 与当前授权复验能力。
- Core 不读取业务数据库、不导入业务包或 Provider SDK。P2 的 reservation 不触发外部 I/O。
- 单个 composition/process 独占该 Journal 的派发与执行控制；不加入跨进程 lease/fencing，不声称 exactly-once。
- 独立 Run 不携带 Session 历史；初始 context/history 为空。`session_id=None` 只允许出现在可信的独立 Task Run 上下文；Conversation API 保持 session-bound。
- Core Contract 显式区分 `run_kind=conversation|task`。`ExecutionContext.session_id` 可空只适用于 task；`ApprovalRequest`/`CommandActor` 的 session binding 对 task 可空，身份仍绑定 actor、subject、delegation、tenant、query 和 Run。Conversation 构造及 SessionService 继续要求非空 session。

## 事务与失败语义

1. 接纳 Query：按稳定 scoped submission key 幂等保存；同键同摘要返回原 Query，同键异摘要冲突。
2. 选择 Query：派发前重新核对当前授权、deadline、依赖、互斥和并发上限。已撤销或不合法的 Query 不创建 Run。
3. 创建 reservation：Query 绑定、初始 RunState、Checkpoint 和 durable event 同事务提交。事务失败时 Query 保持未绑定状态；不得先发模型/工具请求。
4. 恢复 reservation：按 Query ID 读取原 `run_id` 和 Journal 状态；不生成第二个 Run。P3 负责之后的实际执行恢复。
5. 结束 Run：RunResult 与 Query CLOSED / result reference 同事务写入。提交后结果查询只读既有 Journal 事实。
6. SQLite 事务结果未知时，通过 Query ID 和 Run Journal 核对；不得创建新 Query/Run 盲目重试。真实外部写效果仍使用现有 Invocation/idempotency/unknown-outcome 规则。

## 安全约束

- Task Query request/model payload 不拥有 actor、subject、delegation、tenant、scope、Profile 注册权或工具权限。
- Application 在 Query 派发前提供当前可信身份/授权结果；Query 接纳时的授权快照不视为永久授权。
- Command 与 Approval 仍绑定 actor、subject、delegation、tenant 和 Run；Session 仅对 Conversation Run 为必需字段。
- P2 只持久化和验证无 Session 的绑定形状，不开放额外的真实模型/工具副作用路径；Profile 解析、Context 构建和模型/工具 I/O 由 P3 接入。
- 原始 reasoning、密钥和 provider payload 不进入公开 Event / Trace / log。

## 验收测试

- SQLite 重启后 Query 接纳、同键重放、异摘要冲突、旧 v6 Journal migration 和旧 Run 读取。
- Queue 容量、优先级/FIFO、依赖成功/失败/取消、互斥及等待审批/核对的活动槽位规则。
- 注入初始 RunState、Checkpoint、event 写入失败，证明 Query 与 Run reservation 整体回滚。
- 模拟 reservation 提交后回执丢失并重启，证明 Query 始终绑定同一 Run。
- 注入终态 RunResult / Query 关闭写入失败，证明两者原子提交；成功后可重复读取结果。
- Contract/security tests 验证 Conversation 仍要求 Session、独立 TaskRunStart 不创建 Session、身份字段不能来自请求，以及审批/命令绑定包含 actor/subject/delegation/tenant/Run。
- P2 测试使用 SQLite 临时数据库及 Fake producer/authority/RunStart；reservation 测试不构造 Profile、不调用模型/工具或网络写接口。Scripted Fake Model 留给 P3 的实际执行验收。

## 不在本设计范围

- Core-P3 的完整 Profile Registry、实际模型/工具执行与 Child Run。
- 第二执行进程接管、分布式队列、lease/fencing、exactly-once。
- Provider 缓存收益评估、真实模型费用调用、业务数据库或 Personal Service 集成。

## 计划和报告

- 更新 `docs/superpowers/plans/2026-11-16-unified-runtime-core.md`：P2 交付持久队列与 Run reservation；Profile 解析和实际 Root Run execution 明确移至 P3。
- 在 `CONTRACTS.md §8` 补齐 sessionless TaskRunStart、reservation 与事务绑定的可执行语义；仅当设计审查确认既有 ADR-0019 不足时才新增 ADR。
- Core-P2 报告记录真实门禁与当前 P2/P3 边界；Core-P1 与历史 Batch 报告不改写。
