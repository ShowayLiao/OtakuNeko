# Harness Lifecycle Extension Contract v1

P1 已冻结（2026-11-29，按现稿冻结；后续变更需显式修订）。各能力按 [ADR-0030](../adr/ADR-0030-harness-lifecycle-extensions.md) 和 [实施路线](../superpowers/plans/2026-11-28-harness-lifecycle-extensions.md) 分阶段启用。领域契约继续定义各自的执行和恢复语义。

## 1. 注册和调用

Host 在进程装配时注册可信 Native 扩展并冻结注册表。每项包含 `extension_id`、`version`、`point`、`order`、`match`、`timeout_ms`、领域允许的必需性设置，以及该触发点的具体 Port 实现。ID、版本和超时有上限。匹配只检查各点允许的受信 Run kind、Profile、capability/action 或事件类型。全部配置条件满足时才选中。拒绝未知触发点、无效字段、重复注册和重叠的单例匹配。多实例按 `(order, extension_id)` 稳定排序。不同 Host 装配隔离，Run 输入不能改写装配、匹配或授权。

三类扩展复用 P2 的注册、匹配、调用、执行身份、超时、取消、失败归因和执行观测。Runtime 只调用类型化边界。每次调用绑定 Run、操作、扩展 ID 和版本，回调只接收领域所需的不可变输入和有范围的能力。Hook 没有 Runtime、私有 Journal、预算变更或其他 Run 的访问接口。Native 扩展属于受信代码，依赖测试约束其访问方式，运行时校验仍由领域 owner 执行。

决策和贡献调用受点级总时限、单扩展时限、Run deadline 和协作式取消共同约束。超时后返回的结果无效。取消、deadline、扩展超时、异常、非法结果和重入分别记录。禁止在当前 Hook 中重入同一 Run 的控制路径，拒绝同一调用链再次进入同一 Run 的同一触发点。需要恢复的操作保留获选实现和版本。版本变化不能改写已提交决定，恢复时复验有效性与当前授权。

| 触发点 | 输入与结果 | 数量和失败语义 |
|---|---|---|
| `approval.policy` | 已规范化且通过强制校验的调用上下文 → `Abstain\|Deny\|RequireHumanApproval`。 | 多实例。拒绝优先于强制人工，再处理普通 Run 模式。坏结果、超时或异常按拒绝处理。 |
| `approval.review` | `ApprovalReviewRequest → ApprovalReviewResult`。 | 每个调用至多一个 Reviewer。异常、超时和坏结果转人工，Run 取消、deadline 和预算阻断各自按 Runtime 语义处理。 |
| `context.contribute` | 经授权的 Context 请求 → 现有 `ContextProviderResult` / `ContextFragment`。 | 多实例，在共享调用窗口内按顺序获取。可选来源失败记录固定原因并继续，必需来源失败使用 `ContextSourceUnavailable`。 |
| `run.pause` | 安全边界的只读状态 → 类型化暂停建议或弃权。 | P6 启用。由 Runtime 汇总后在合法安全点提交。扩展失败不能伪造暂停或等待。 |
| `run.before_complete` | 通过终态前置校验的成功候选 → 类型化接受或受限继续请求。 | P7 经 ADR 修订后启用。冻结实现版本、拒绝原因、限次和失败语义，结果由 Runtime 校验并提交。 |
| `event.committed` | 已提交安全事实 → 无 Run 决策。 | 多实例。Host 从 Journal / Outbox 读取后通过共享内核投递，各自维护游标。故障与超时隔离于 Run。 |

P2 接入现有 Reviewer 的真实调用路径。其余点按各阶段的实际消费者启用。扩展结果按点定义和验证，领域负责冲突处理。脚本、动态发现、第三方插件、任意工具参数变换和通用结果归并器在本轮范围之外。

## 2. Approval Policy 和自动评审

`approval.policy` 在 Registry、参数规范化、身份、权限和确定性校验之后、审批路由之前调用。只有已配置且匹配的可信策略可约束派发。任何 `Deny` 终止调用，`RequireHumanApproval` 对该调用要求真人审批，即使 Run 选择 `auto` 或 `full_access`。全体弃权或无匹配策略时沿用 §1.8 的路由。新的或变更的策略不能授予 scope、解除硬性拒绝或代替业务资源确认。策略失败按拒绝，原因码可观测。P3 显式修订权限模式契约来承载该语义，并以旧配置回归验证原模式行为。

Runtime 在首次评审前确定稳定的 `review_id` 和 `invocation_id`，绑定 Run、原模型调用、capability/action 与版本、规范参数和资源摘要、主体/委托/租户、当前 Policy 及 Reviewer 版本和有效期。结果恢复和实际派发前复验上述绑定，重新检查当前权限、策略版本、有效期、模式和必要的人类/业务审批。失效证据触发拒绝或合法人工路径。工具仍由统一 Executor 派发。

| 已提交事实 | 事务与恢复 |
|---|---|
| 主模型完成，评审尚未开始 | 复验当前权限和预算。评审开始、稳定调用绑定、预算预留与可恢复进度同事务提交后，才调用 Reviewer。 |
| 评审已开始，结果缺失 | Provider 调用结果未知。一次结算模型调用计数与保守估算，同事务写入下一状态。有权限、时间和后续预算时转人工。取消、deadline、预算不足分别走既有终态。 |
| 评审结果已提交，工具意图缺失 | 结果、证据和预算结算同事务提交。恢复复验后复用合法结果。禁止为已提交的决定重复调用 Reviewer。 |
| 已提交工具意图，结果缺失 | 继续执行既有恢复规则。可能已派发的写操作进入效果核对。 |
| 已提交工具结果或终态 | 按已提交事实恢复和去重。后续人工审批和用户回答各自校验身份、关联对象与命令幂等。 |

预算记录分开表达 Provider 实报用量、未实报部分的保守估算、调用结果是否未知。缺失用量用 `null` 而非零，已有实报部分不重复估算。进程中断只证明结果缺失，禁止据此重发 Provider 调用或自动批准工具。旧 Journal 基于已有可证实事实恢复，缺少新记录不会改变已提交意图的派发判断。

## 3. 审批投影和 Auto 流式

`approval.review.started` 对应开始与预留提交，`approval.review.resolved` 对应返回结果及用量提交，`approval.review.applied` 对应 Runtime 采纳、转人工或拒绝的提交。默认投影只含安全 ID、版本、耗时、允许的结果码和原因码。已持久化的旧事件在对外重放时移除 `review.reason`，保留事件 ID、顺序与内部事实。SSE、分页、恢复和 Trace 统一使用该规则。

审批面板复用现有审批详情接口。读取验证当前身份、租户、Run、Session、审批对象及来源权限，正文按来源和字段脱敏，响应不得进入共享缓存。可以用固定原因码和授权字段生成可解释摘要。未通过来源验证和脱敏的自由文本不得发布。旧记录同样按当前授权和安全投影处理。

P4 允许支持流式的主模型实时输出文本。需要 Reviewer 的提案须等待成功模型终结事实和主模型预算结算耐久提交，之后才可开始评审。流结束、部署迁移或重启均不能给尚未获得派发资格的提案授予执行权。流失败、取消、协议错误或 deadline 时丢弃未获派发资格的提案。无 Reviewer 需求且已满足 W5、权限、审批和 Scheduler 条件的提案沿用现有提前派发规则。已开始的副作用按既有事实和对账路径结算。全程保留单在途模型预算预留。

## 4. Context Contributor

P5 在真实 ModelGateway 调用路径上注册并运行动态 Contributor。首个生产接入由 Host 为受信 Profile 装配，以现有 `context_provider` scope 在调用时读取该 Profile 所授权的版本化项目背景。普通来源仍由 `ContextProvider` 读取，Memory 仍由现有服务和 Port 提供。

> 2026-11-30 修订（ADR-0033）：Core 的独立只读 `ContextProvider` Port 已删除，动态上下文来源统一经本节的 `context.contribute` 扩展点注入；普通来源或 Memory 适配均作为 Contributor 注册（可标记 `required`），必需失败仍以安全码终止 Run。上文保留为 P5 验收时的历史记录，契约类型 `ContextProviderRequest`/`ContextProviderResult`/`SourceKind.CONTEXT_PROVIDER` 未改名。

触发点位于普通来源及其来源权限解析之后、最终评估和构建 Snapshot 之前。Runtime 和来源 owner 校验授权作用域、信任标签、来源归属和有效期。候选统一经 ContextBuilder 的来源检查、去重、排序、预算、裁剪及最终装配路径。申请的信任标签不能提升现有授权。普通来源优先保留其引用，多个贡献重复时只接受第一个合法来源，其余记录冲突原因。

- 同一 `model_call_id` 和同一构建操作只调用一次 Contributor。评估和构建共用当次候选。已提交的模型输入及其 provenance 以现有事实恢复，重放不重跑 Contributor。
- 压缩后按新的模型调用或现有压缩合同要求的新 Snapshot 重建。每次重新校验源版本、撤销和有效期。已压缩片段须满足当前来源规则，当前 Summary 覆盖的历史不因扩展而重复注入。
- 诊断链绑定 `contribution_id`、`model_call_id`、`snapshot_id` 和实际请求引用，区分提交候选、筛选排除、裁剪、实际选入，以及最终发送的投影。未发送时保留真实状态。理由按预算、重复、过期、撤销、非法类型等安全码记录。正文仅在已启用并获授权的 Debug Payload Capture 中读取。

## 5. 暂停、等待与完成

主动暂停是已鉴权的外部控制命令，带幂等身份和状态版本。Hook 返回暂停建议，实际暂停由 Runtime 在安全点判断。审批、Ask User、子 Run 和效果核对等是独立的类型化等待状态，各自保留关联事实、授权、命令和恢复条件。P6 抽取共享 ownership、等待转换、Checkpoint 和恢复编排，并以专项契约定义合法暂停点、在途模型/工具处理及持久等待边界。效果未知的工具继续核对，暂停或恢复不能把未知写入标记为已停止或重派。

P7 先修订 [ADR-0014](../adr/ADR-0014-runtime-loop-streaming-control.md)。Completion Hook 在成功候选通过原有校验后、终态事务前运行。Runtime 校验继续执行的类型化意图、取消、deadline、预算、最大续跑次数及重复候选，并把请求和采纳结果持久化。已提交继续决定按序号重放。合法续跑使用新操作身份，保留既有副作用记录。失败、取消和已完成 Run 保持对应终态语义。

## 6. Observability

### Standard Trace

以已提交 Journal 事实、EventProjector 和应用级 Outbox 为来源，记录 Run、操作、调用、扩展 ID/版本、因果关联、开始/终结、返回/采纳结果、异常分类、安全原因码和恢复关系。Observer 使用 P2 内核处理作用域、调用和失败归因，在提交外维护消费者游标；按 event ID 幂等，慢消费者及失败不能阻塞提交。瞬时文本进度继续使用 `progress_sink`，允许丢失的增量只用于预览。

### Debug Payload Capture

默认关闭，由可信 Host 按明确 Run 范围启用，以及配置保留时间和大小上限。模型 Adapter 在真正交给传输层的边界捕获允许的实际请求字段，并从模型终结响应或已验证终结事实取回允许的输出。保留 Request/Response 与为该调用组装的 Snapshot 的关联。工具参数与结果从已通过校验的真实派发输入、执行结果边界采集。来自 Contributor 的候选、裁剪前后内容及有价值的异常摘要同样经独立脱敏，记录截断、脱敏、缺失和失败状态。禁止把内部请求序列化快照或 `progress_sink` 当作已发请求或完整响应的唯一依据。

受限正文独立存储，逐请求校验环境、独立调试权限、租户、Run 和来源 ACL，并记录详情访问。清除/撤销/到期后旧引用不可读。默认事件不发布正文或可直接访问的地址。原始推理、私有续接、模型/工具凭据、未经审核的原始供应商包及异常堆栈禁止进入调试正文。采集失败仅改变观测状态。

### Trace Integrity

基于已提交事实校验 per-Run 序号缺口、事件重复、因果关联、调用开始/终结或恢复路径，以及已启用采集项与请求/响应的关联状态。Run 尚未完成、已脱敏、策略未启用、过期、结果未知和意外缺失分别呈现。缺失或观察失败记录可诊断原因。检查器只报告观测完整性，Runtime 的权威状态由 Journal 事务保持。

## 7. Conformance 场景

| 场景 | 必测断言 |
|---|---|
| 扩展注册与并发 | 拒绝非法注册、重叠单例、重入及不符类型。证明多实例结果冲突的确定性、异常、超时、取消、配置和并发 Run 隔离。 |
| 权限与版本变化 | `Deny` 始终优先，显式人工要求在各 Run 模式保持有效，撤销、过期、参数或策略变化阻断派发。 |
| 审批和持久化 | 在开始、执行、返回、落盘和派发等边界注入停机或提交失败。未知评审只结算一次，已提交有效证据不重审，未知写入进入核对。 |
| 隐私与旧记录 | 旧状态、Checkpoint、审批可读。历史及新事件、Trace、Eval 和异常信息的 canary 安全，受控载荷按当前权限、撤销和保留策略读取。 |
| Auto 流式 | 终结前可见文本。评审晚于主模型成功终结和预算提交。未获派发资格的提案在失败、取消和恢复时不会执行。 |
| 扩展性 | 由可信 Host 分别新增 Approval Policy、Context Contributor、Completion Hook 和 Observer，全部通过 P2 内核，不改 Core 主循环或核心算法。验证现有真实生产入口和每个扩展的实际结果。 |
| Context 与 Trace | 追踪候选、选入、排除、压缩和真实请求，校验重放、重复、缺失、Observer 异常和采集故障。 |
