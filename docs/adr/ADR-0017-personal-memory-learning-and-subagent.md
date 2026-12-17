# ADR-0017：Personal Agent 记忆学习与 Subagent 边界

> 后续统一执行目标见 [ADR-0019](ADR-0019-unified-runtime-task-query-and-context.md)：后台独立任务通过 Core 通用 Task Query 接纳；本 ADR 的父子 Run 安全、委派和记忆所有权规则继续有效。ADR-0018 修订的后台学习授权规则仍以 ADR-0018 为准。

- **日期：** 2026-11-11
- **状态：** Accepted（目标架构契约；不表示已实现或 Batch13 已验收）
- **范围：** Personal Agent Service、Memory Service、对话证据事件、通用子 Run 与授权分析任务
- **关联：** [架构基线](../../ARCHITECTURE.md)、[总契约](../../CONTRACTS.md)、[细化契约](../contracts/personal-memory-learning-v1.md)、[ADR-0001](ADR-0001.md)、[ADR-0008](ADR-0008-identity-authentication-and-delegation.md)、[ADR-0015](ADR-0015-session-admission-and-transcript-recovery.md)

> **后续修订：** [ADR-0018](ADR-0018-personal-memory-continuous-learning.md) 已接受事件驱动增量学习、通用 Memory、独立授权和任务闭环；本 ADR 的父子 Run 安全边界继续有效。发生差异时以 ADR-0018 与 [Memory v2 Contract](../contracts/personal-memory-learning-v2.md) 为准。

## 问题

现有 Core 仅通过 `MemoryReader` 读取长期记忆；应用层 `SessionService` 拥有原始 Transcript。现有代码没有父子 Run 协议，也没有兴趣记忆服务。Batch13 原计划“自动学习默认禁用”，与本轮确定的“用户知情、可关闭的 Dreaming 默认开启”不同。旧 Memory 读取 DTO 使用数值可信度，也与兴趣假设的五级文字可信度要求不同。

## 决策

1. **所有权。** Personal Agent Service 包含 Memory Service、Goal Manager、Schedule Manager 与 Agent Coordinator。Memory Service 内部包含通用记忆基础设施、Interest Memory 领域模块及短期便签；它不实现 LLM、Agent Loop 或模型 Gateway。Harness Core 只依赖通用 MemoryReader Port。原始 Session Transcript 仍由应用层 SessionService 拥有；Context Engine 仅构造每次模型调用的投影。业务收藏、评分、进度和日历仍由各自 Domain Service 拥有。
2. **分析与提交。** 当前主 Run 可以通过受控 Memory Tool 提交局部记忆提案。语义提取、复杂兴趣分析与 Reflection 使用 Harness 的模型执行能力，输出结构化提案；Memory Service 确定性校验证据、作用域、版本与幂等键后提交。Memory Pipeline 描述变更流程，L0–L3 描述已提交记忆的读取深度，两者并存。兴趣结论始终是假设；上层摘要不提供额外证据。
3. **对话事件。** `conversation.message_committed` 由 Session/Transcript 所属应用层根据已提交的稳定 entry 产生，不从 Journal、SSE、Compaction 或模型流派生。事件只登记可追溯来源；收到事件本身不启动 LLM。可靠投递采用与 Transcript entry 同事务写入的 Outbox 和持久消费游标，不引入外部消息队列。只有用户消息和经业务服务确认的业务事件可进入偏好证据候选；Assistant 推断不能作为独立的用户偏好证据。
4. **通用子 Run。** 先为 Harness 定义可恢复的父子 Run 协议，再注册 Interest Subagent。子 Run 使用同一 Runtime、Loop、Journal 和执行控制，禁止继续派生子 Run。父 Run 保留会话活动槽位并等待子结果；子 Run 使用内部任务准入，不调用现有面向用户消息的 `SessionService.run()`，也不写公共 Transcript。主 Agent 可以构造任务文本，服务端固定身份、工具 allowlist、预算与最大深度。子结果作为已提交的结构化 Observation 返回父 Run；超时或失败也形成明确结果，父 Run 可继续。
5. **额外 Run 的授权。** 对话内局部更新不需额外 Run。主 Agent 判断需要完整子 Agent 分析时，若用户未在本轮明确要求该分析，先提出具体范围并结束本轮；应用层持久保存待确认任务。下一轮用户同意后，由新主 Run 启动子 Run，不让原 Run 跨回合挂起。Dreaming 是独立 Run，使用用户知情、默认开启、可关闭且可撤销的持续授权；每次任务都复验该授权。授权只覆盖设置说明中列明的来源与分析范围，不能扩大到外部数据写入或无委托的 system task。事件登记不等于分析授权。
6. **可信度与便签。** Interest Hypothesis 使用五级文字可信度，并单独保存用户验证状态；只有证据集合或来源版本变化才可调整可信度。临时便签属于 Memory Service，但独立于 L0–L3 层级；Reader 每次按有效期和撤销状态过滤，过期不触发 LLM。

## 实现边界与迁移

- 本 ADR 保留 ADR-0001 D10 的“Memory Service 拥有长期知识、Core 仅有 MemoryReader”边界；将其中“提取属于 Memory Service”细化为确定性证据登记与结构化提案校验属于 Memory Service，需 LLM 的语义提取属于 Harness Run。ADR-0008 的后台任务有效委托仍然适用。
- 本 ADR 冻结目标语义，不修改已提交 Run、旧 Checkpoint 或现有 Python DTO。父子 Run 的状态、Journal 关系、Observation 和预算需在实施批次版本化并提供 Contract Fixtures 与故障测试。
- 当前 `MemoryRecord.confidence: float | None` 属旧通用读取 DTO。Interest 领域新 DTO 必须使用五级枚举；若要经通用 Reader 暴露该字段，先发布新版本并验证旧 Snapshot/Fixture 兼容，不以隐式数值映射替代五级语义。
- Batch13 计划中的“自动学习默认禁用”改为：用户知情的 Dreaming 默认开启；用户关闭后不再启动新 Dreaming Run。事件摄取与后台语义分析分别受来源权限、设置和委托约束。此修订不把计划或设计文档标成实现 PASS。

## 拒绝的替代方案

- 每条对话消息都自动启动分析 Run：成本、授权及噪声不可控。
- 让 Memory Service 自建 LLM/Agent Loop：复制 Harness 执行和安全边界。
- 在同一用户 Session 内调用 `SessionService.run()` 创建子 Run：与现有单活动 Run 准入冲突，也会污染用户 Transcript。
- 让模型提示词单独决定子 Agent 权限：提示词不是授权来源。
