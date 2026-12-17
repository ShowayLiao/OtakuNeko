# ADR-0030：Harness 轻量生命周期扩展内核

- 状态：Accepted（P1 设计已按现稿冻结，2026-11-29；实现自 P2 起，P2–P9 已落地，阶段状态以 `docs/reports/` 为准；P10 基准对比见 [P10 报告](../reports/Harness-Lifecycle-Extension-P10.md)）
- 日期：2026-11-28，补充约束修订于 2026-11-29
- 依据：[P0 审计](../reports/Harness-Lifecycle-Extension-Audit-2026-11-28.md)
- 契约：[Lifecycle Extension Contract v1](../contracts/harness-lifecycle-extensions-v1.md)
- 计划：[P1–P10 实施路线](../superpowers/plans/2026-11-28-harness-lifecycle-extensions.md)
- 迁移：[迁移与删除清单](../migration/harness-lifecycle-extensions-migration.md)

## 背景

Core 已通过 `ApprovalReviewer`、`ContextProvider` 等 Port 扩展能力。P0 复现了自动评审重复调用并漏计预算、评审理由进入默认事件、`auto` 停用主模型流式入口。目标是在保留现有执行机制的基础上，逐批把可扩展的策略和观测接入明确的生命周期边界。

## 决策

1. Host 静态注册可信 Native 扩展。Approval、Context、Pause、Completion 和 Observer 各自定义类型、数量、决策和失败规则，共享 P2 的注册、匹配、顺序、限时、取消、执行身份及安全观测。Runtime 依赖类型化边界和领域 Port。Hook 获得最小输入，无权直接修改 Run、扩大资源权限、改预算或接管持久化。
2. Core 保留状态转换、强制授权、执行调度、预算、事务与恢复所有权。Loop 继续消费已提交事实并产出意图。审批策略只可弃权、拒绝或强制人工。Reviewer 使用独立的持久评审操作和既有预算，Runtime 在恢复与派发前复验。工具仍经统一 Executor 和业务资源授权。
3. P4 单独恢复 `auto` 的主模型流式执行。需要 Reviewer 的工具提案等主模型成功终结与预算结算先提交，失败或取消保留未派发和已派发效果之间的区别。
4. P5 在真实模型调用前运行动态 Context Contributor，通过现有权限、来源、时效和 ContextBuilder 预算规则；记录候选到最终模型请求的关联。P6 保留控制命令、Hook 请求和各类等待的独立语义。P7 在成功终态提交前校验类型化继续请求并受预算、取消、次数和重复检测约束。
5. P8 实现 Standard Trace、Debug Payload Capture、Trace Integrity。Observer 在提交后通过共享内核消费安全事实。受控捕获独立授权、脱敏、限时保留，覆盖实际模型请求、输出、Context、工具和安全异常摘要。Trace Integrity 基于已提交事实检查缺口。进度增量用于预览。
6. 每阶段接入真实生产调用路径并验证等价迁移，随后删除重复执行和临时桥接。向后兼容采用版本化读取、投影或迁移。Native 扩展信任模型、现有单 Worker 保证和依赖方向保持有效。Inspector UI、外部脚本 Hook、动态插件发现和第三方生态在本轮范围之外。

## 现有契约与生效条件

| 基线 | 明确的修订及生效阶段 |
|---|---|
| [权限模式 ADR-0022](ADR-0022-run-permission-modes.md) 与 [CONTRACTS §1.8](../../CONTRACTS.md#18-run-permission-modes-proposed) | P3 补可信权限策略的优先级。强制人工约束优先于 `auto` 或 `full_access`；没有匹配策略时沿用旧模式。补评审事务、恢复复验、授权理由和旧事件投影。仓库另一份 ADR-0022 记录执行归属，引用使用文件路径。 |
| [ADR-0014](ADR-0014-runtime-loop-streaming-control.md) 与 W4–W6 | P4 只改变 `auto` 的主模型传输和待评审提案时序。P7 的 Stop Hook 专项修订获批后，按新的继续执行、失败与恢复契约启用。 |
| [Context 来源边界](../../CONTRACTS.md) | P5 由 Runtime 和来源 owner 校验权限，ContextBuilder 确定选入。普通 Provider、Memory 和 Session owner 继续覆盖各自来源。 |
| [默认安全投影与丢增量语义](../../ARCHITECTURE.md) | P8 按受控细节契约增设捕获。默认不采集正文。原始 reasoning、私有续接、凭据和原始敏感 Provider payload 仍禁止发布。完整性以提交事实和实际调用捕获状态为依据。 |

## 验收

P2 起每个代码阶段都要证明真实生产装配中的调用与结果。三类消费者必须复用共享注册和执行基础设施。P10 从 Host 追加 Approval Policy、Context Contributor、Completion Hook 和 Observer，验证无需修改 Core 主循环及核心算法。审批恢复与隐私、Auto 流式、动态 Context、控制和 Trace 完整性均按阶段留证。P2 前保存不可覆盖的 Fake 性能基线，P10 同负载复测。阶段状态以 `docs/reports/` 的实际命令退出码和验收结果为准。

## Ctx-P6 记录性修订（2026-12-09）

本修订只记录既有契约的落地事实，不改变本 ADR 的决策语义。

- **新增 5 个只读观测锚点**：`context.build.before`、`context.projection.after`、`context.snapshot.created`、`context.compaction.before`、`context.compaction.after`。它们与既有 `ExtensionPoint` 一样经 `ExtensionRegistry` 注册、匹配、定序、10s 限时与诊断；handler 形状限定为 `ContextObservationObserver`（`observe_context`），属于“观测型”扩展。
- **不扩贡献点语义**：这些锚点只接收只读 `ContextObservation`（引用级、无正文/reasoning/密钥），不修改 Run、预算、Snapshot、Journal 或执行结果；失败/超时只写内核诊断，`CancelledError` 照常传播。贡献型（`context.contribute`）与控制型（approval/review、run.pause、run.before_complete）语义不变。
- **无注册零开销**：Runtime 仅在对应点已注册时构造并派发观测；未注册时不产生额外对象/事件，Snapshot 字节形状与 `context-input-v6` hash 不变。
- 实现与验收见 `docs/reports/Context-Management-Contract-Ctx-P6.md`；契约 §19 已知事项 17 记录同类裁决。
