# ADR-0018：Personal Agent 通用记忆与持续学习修订

- **日期：** 2026-11-12
- **状态：** Accepted（目标设计；不表示已实现）
- **修订：** [ADR-0017](ADR-0017-personal-memory-learning-and-subagent.md) 的后台触发、授权和领域覆盖；保留 [ADR-0015](ADR-0015-session-admission-and-transcript-recovery.md) 的 Session/Transcript 所有权
- **细化契约：** [Personal Memory v2](../contracts/personal-memory-learning-v2.md)
- **统一执行补充：** [ADR-0019](ADR-0019-unified-runtime-task-query-and-context.md) 将后台分析的受信内部 Run 命令细化为通用 Task Query 接纳；本 ADR 的学习授权、来源和领域结果规则继续有效

## 原因

ADR-0017 将对话外的语义分析主要限定在 Dreaming 到期或用户操作，漏掉了证据积累后按规则触发的增量学习。旧细化契约以 InterestHypothesis 为中心，也缺少通用 MemoryRecord、持久 AnalysisTask、精确证据进度及 RunOutcome/业务 Receipt 闭环。原架构图把主、子、Dreaming Run 画为并列执行组件，容易误解为多套 Runtime。

## 决策

1. **一套执行系统。** 一个逻辑 MainRuntime 复用 Harness 现有 Runtime/Loop、Context、Model、Tool、Journal 与通用子 Run/独立任务 Run 执行；它不是第二套运行内核。Memory Extraction、Interest Analysis、Dreaming 等 Workflow Profile 在应用层定义，交给同一 Harness 执行；Workflow 类型不决定 Root/Child 关系。Personal Agent Service 管理持久任务、授权与个人状态，不直接调用 LLM。后台独立任务通过 Core 通用 Task Query 接纳；父 Run 临时委派由 Runtime 直接控制。
2. **两类记忆。** 应用层 SessionService 拥有原始 Transcript；Harness Context Engine 构造当前模型上下文与 Compaction；Personal Agent 内的 Memory Service 拥有跨会话记忆。L0–L3 是通用的渐进读取和追溯视图，Memory Pipeline 是证据到提案、提交、投影的变更过程。Interest 是 Memory 的一个领域扩展；Goal/Schedule 分别拥有自己的权威状态。
3. **三种学习模式。** Online Learning 在当前 Run 中完成局部记忆操作；Incremental Learning 从已登记证据经确定性规则生成持久 AnalysisTask，在有效授权下提交通用 Task Query，由 MainRuntime 派发独立 Root Run；Dreaming 由周期任务以同一路径触发较广范围 Reflection。事件摄取不直接调用模型，后台任务不先经过 Main Agent 的模型判断。增量分析不必等 Dreaming；无变化的 Dreaming 可以跳过模型调用。三者共用 Memory Service、证据及提交接口。
4. **三个独立开关。** 对话内自动记忆默认开启，可单独关闭；关闭后当前 Run 仅处理用户明确的“记住”指令。Dreaming 在用户知情并记录设置后默认开启，旧用户不被追溯授权。事件驱动增量分析默认关闭，用户主动开启后才自动启动其 Run。Dreaming 与增量分析分别授权、分别设置来源、Workflow、可写记忆类型及预算；已授权的主 Run 在其来源、能力和预算范围内可直接启动子 Run，超出范围才询问。任一后台开关关闭仅阻止对应额外 Run；Dreaming 仍开启时可登记其授权范围内的新证据。两者都关闭时，当前 Run 仍可按对话内设置处理记忆。
5. **来源与历史。** 默认自动学习来源仅为已提交的用户对话与用户本地创建或确认的业务记录；缓存于本地的外部账户快照仍属于外部来源，Provider 数据需要另行授权用于记忆。启用后台学习默认只处理启用后的新证据；回看此前历史需独立授权或用户主动请求。授权撤销后不再启动新任务，已运行任务在下一控制边界停止新的受保护读取/写入；已发生但结果未知的效果仍需核对。
6. **通用类型注册。** 首版提供受信的运行时 Memory 类型注册接口，注册类型 ID/版本、Schema、归属服务、有效期规则、允许的操作及投影/读取策略；注册信息可持久化并版本化。只有受信应用配置或管理入口可注册，LLM 只能从当前获准的类型中分类和提案，不能创建表、Schema、权限或新类型。语义类型（如 habit、interest）与生命周期（如 temporary）可组合。Goal/Schedule 类型路由到各自 Service，不写入 Memory Store。
7. **自动提交与复核。** 在相关授权内，可自动保存用户明确陈述的非敏感个人事实，并更新未获用户确认的非敏感假设；每条保留来源、适用期限、可撤销记录。敏感/高影响内容需询问。新证据与已确认记忆冲突时，将其退出无条件 L0 摘要，在 L1 保留旧内容和冲突标记，相关时向用户求证；后台不直接覆盖。后台变更进入可查看、可撤销的历史，只有需确认或高影响变更主动提示。
8. **共同进度与独立业务结果。** Incremental 和 Dreaming 共用按来源版本记录的证据处理进度；一个任务完成的精确范围可满足另一个任务的相同待处理证据，不能仅凭 Run 成功推进全部游标。AnalysisTask 持久保存输入范围、授权版本、Task Query/Run 关联、状态与业务 Receipt。Personal Agent Coordinator 只可靠提交任务、核对接纳和消费可重复获取的 RunOutcome，不复制 Core 队列或 Journal。RunOutcome 不代替 Memory 提交 Receipt；部分合法提交后失败时，保留已提交结果与未处理证据。Memory、Goal、Schedule 各自提交并返回结果，部分失败不虚构整体成功，也不要求跨服务原子回滚。
9. **便签。** 事件型有效期没有可靠结束事件或日期时，先保存有界兜底期限并注明系统推断，必要时问用户。Reader 每次按状态、时间和结束条件过滤；后台清理落后不能让已失效便签进入当前有效记忆。
10. **主动渐进检索。** Context Engine 可预取有界 L0/L1，但 L0 只是摘要和线索，不是原话证据。当前 Run 需要历史细节时，若 L0 有相关稳定引用，就通过受控 `memory.expand` 展开并核对 L1/L2、必要的 L3 原文；若 L0 没有相关引用，就通过 `memory.search` 定位有权限访问的记忆、证据及跨会话来源，再按返回引用展开。展开不足、来源过期或互相矛盾时可继续搜索。查询与展开是当前 Run 的只读工具调用，不需启动完整子 Run，也不受后台学习开关控制；原始 Transcript 的跨会话搜索和原文读取由其 owner 授权，Memory Service 不接管原文。

## 保留的边界与实施要求

保持 ADR-0001 的 Core 依赖方向、Runtime 唯一状态权威、MemoryReader Port、可信 ExecutionContext、工具统一执行、CAS/幂等/未知结果核对。保留 ADR-0017 的稳定 child_run_id、父委派 intent、`waiting_child`、权限交集、取消传播和禁止子 Run 再派生。Transcript/Outbox 同事务、事件去重与来源失效仍按既有目标契约执行。新设计需先通过 Fake Model、权限、故障注入和 SQLite/PostgreSQL 合同测试；本 ADR 不更改现有实现或批次 PASS 状态。
