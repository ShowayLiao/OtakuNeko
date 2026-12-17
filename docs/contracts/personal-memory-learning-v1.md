# Personal Agent 记忆学习契约 v1（目标语义）

- **日期：** 2026-11-11
- **状态：** Accepted design contract；实现、数据迁移和门禁尚未执行
- **决策依据：** [ADR-0017](../adr/ADR-0017-personal-memory-learning-and-subagent.md)、[总契约](../../CONTRACTS.md)、[ADR-0015](../adr/ADR-0015-session-admission-and-transcript-recovery.md)

本文冻结业务与执行边界，不把下列字段宣称为当前已实现的 Python DTO。实现须增加版本化 Contract Fixture，并以 `docs/reports/` 记录验收。

> **后续修订：** [ADR-0018](../adr/ADR-0018-personal-memory-continuous-learning.md) 与 [v2 目标契约](personal-memory-learning-v2.md) 增加通用 Memory、事件驱动增量学习、三个独立开关及 AnalysisTask 闭环。本文保留为历史设计；与 v2 不同时，以 v2 为准。

## 1. 所有权与依赖

| 事实或控制 | 唯一 owner | 允许的消费方式 |
|---|---|---|
| 原始 user/assistant 对话、Session 归属 | 应用层 SessionService / TranscriptStore | 已授权历史读取与稳定 `entry_id`；Context 仅获得模型可见投影 |
| Run、父子关系、调用意图、结果、预算与恢复 | Harness Runtime / Journal | Coordinator 发受信任务，Tool Adapter 返回受控结果；业务服务不写 Journal |
| 收藏、评分、进度、媒体及日历业务事实 | 各 Domain Service | 来源版本、事件引用、经授权读取；Memory 不覆盖权威业务值 |
| 证据引用、记忆假设、便签与画像投影 | Personal Agent Service 内的 Memory Service | Core 仅通过 MemoryReader Port 读取；写入经 Memory Tool 或受信 Service API |
| Dreaming 设置、任务与授权依据 | Personal Agent Service | Coordinator 复验设置及有效委托，再提交独立 Harness Run |

Memory Service 内实现 Evidence、Memory State、Proposal Validator/Committer、Projection、Reader 和 Lifecycle 组件即可；不要求多个微服务。Interest Memory 是其领域模块。语义提取、兴趣分析和 Reflection 由 Harness 中的主 Run、子 Run 或独立授权 Run 执行；Memory Service 不直接调用 LLM。

## 2. 已提交消息与证据事件

`conversation.message_committed` 的最小逻辑载荷：`schema_version`、稳定 `event_id`、`tenant_id`、`session_id`、`entry_id`、`run_id`、`role`、`source_version`、`committed_at`。`event_id` 由事件类型、`session_id` 与稳定 `entry_id` 唯一确定；同一 entry 的重复投递使用同一个 ID。身份、owner、subject 和委托从可信 Session/Identity 记录复核，不能由事件正文或模型重新指定。事件只需来源引用，不携带整段对话、模型 reasoning 或工具原始结果。

1. 用户消息在 `TranscriptStore.append(run_id:user)` 持久提交后即 eligible；无须等待 Run 成功。Assistant 仅在 Journal 已提交 `FinalAnswer` 且 SessionService 以 `run_id:assistant` 幂等补写 Transcript 后才算消息已提交。失败、取消、待审批或待核对 Run 不生成成功 Assistant 消息。
2. 事件由 Transcript 所属应用层产生。实现必须将 entry 与 Outbox 在同一 Transcript 数据库事务中原子写入；消费者使用持久游标投递、确认与重试，不引入外部消息队列。不可在写入后只调用进程内 `BackgroundTasks`。重复 append 不生成第二个逻辑事件。Journal Event/SSE、Compaction Summary 和 W9 词项索引均不是此事件的权威来源。既有 Transcript 历史不因上线 Outbox 而自动启动分析；用户主动请求历史分析时另按当前授权读取。
3. 消费者以 `(tenant_id, session_id, entry_id, source_version)` 幂等登记来源；同一来源版本在显式工具与隐式事件两条路径重复出现，也只计一次证据。来源更正、删除或权限收缩时，登记新版本或撤销旧证据并使受影响投影失效。
4. 初版只有 `role=user` 的消息和已由业务服务确认的业务状态/事件可作为偏好证据候选。Assistant 文本、模型分析、ToolResult、检索结果和系统提示不独立证明用户偏好；子 Run 输出也不反向发出新的对话证据事件。
5. 事件摄取只登记来源及处理游标，**不自动启动模型**。用户关闭相关记忆设置时，不摄取新的偏好证据；既有数据按纠正、撤销和删除设置处理。分析任务必须由当前 Run 的受控动作、用户明确操作，或有效 Dreaming 授权与调度触发。

## 3. 完整子 Run 与独立 Dreaming Run

| 属性 | 主 Run 发起的子 Run | Dreaming 独立 Run |
|---|---|---|
| 发起者 | 主 Run 中经 Registry、Schema、Policy 和必要审批的通用委派能力 | Coordinator 根据持久任务、有效设置与授权构造受信内部命令 |
| 关联 | `parent_run_id`、`parent_step_id`、稳定 `child_run_id`、触发 invocation | `task_id`、授权/设置版本、来源游标，无父 Run |
| 上下文 | 最小任务输入与授权来源引用；不继承全部 Transcript 或父 Run 工具结果 | 授权来源的有界证据与任务配置；不伪造用户输入消息 |
| 权限 | 服务端从父 Run 当前权限取交集，并固定 profile、allowlist、预算、deadline | 服务端从 system actor、授权 subject、有效委托及设置得出最小权限 |
| 执行 | 与普通 Run 共用 Runtime/Loop/Journal；子 Run 派生深度上限 1 | 与普通 Run 共用 Runtime/Loop/Journal；无父 Run |
| 结果 | 结构化结果或失败/超时，经父 Runtime 持久提交为 Observation | Coordinator 消费终态 RunOutcome；业务效果以 Memory Service receipt 为准 |

受信 `ChildRunCommand` 的目标最小字段为 `parent_run_id`、`parent_step_id`、`invocation_id`、稳定 `child_run_id`、`agent_profile_ref`、`task_input`、授权来源引用、预算、deadline 与委派深度；身份、subject、allowlist、预算上限和子 ID 由服务端构造或收紧，模型仅能提供受校验的任务文本与目标。独立 `DreamingTaskCommand` 至少绑定 `task_id`、设置/授权版本、actor/subject/delegation refs、证据游标、profile、预算与 deadline。这两种内部命令不伪装为外部用户 `RunRequest`，且都需由 Runtime 按受信执行上下文复验。

子 Run 不占用父 Session 的第二个活动槽位，不走面向用户对话的 `SessionService.run()`，不向公共 Transcript 追加用户或助手消息。主 Agent 可提出任务文本与目标，但文本不能增加工具、scope、预算或委派深度。Runtime 必须先持久化父委派 intent 与稳定子 ID，再启动子 Run；重启后按同一 ID 核对，不创建第二个子 Run。父 Run 持久记录 `waiting_child` 及待处理子引用；目标状态转移为 `running → waiting_child → running|cancelled|failed|timed_out`，恢复中的父 Run 可回到 `waiting_child`。这需要版本化扩展现有 RunState/Checkpoint，尚未由当前代码支持。子 Run 终结、失败或 deadline 到达时，由父 Runtime 提交一次结构化 Observation 并恢复。父取消传播给子 Run；已开始的外部副作用仍遵守原有 unknown/reconciliation 规则。禁止子 Run 再请求委派，即使模型生成相应工具名。

Interest Subagent 的首个 profile 只允许按作用域读取证据和记忆、生成 `MemoryChangeProposal`；子结果必须通过版本化输出 Schema 校验，格式无效时返回明确的子任务失败，不能把自由文本伪装成可提交提案。主 Run 再通过受控 Memory Tool 提交。Dreaming 独立 Run 可使用受控提交工具。两条写入路径都由同一个 Memory Service 做业务 ACL、证据/版本检查和幂等提交。普通提取任务可用同一 Run 的小预算 profile；不预设第二套 `Single-step` Runtime。

## 4. Memory Proposal 与五级兴趣假设

最小结构化对象：

```text
SourceRef: source_kind, source_id, source_version, observed_at, subject_ref
Evidence: evidence_id, source_ref, excerpt_or_digest, relation(support|contradict), status
InterestHypothesis: memory_id, domain, claim, applicability, confidence_level,
                    verification_state, evidence_refs, observed_at, updated_at,
                    status(active|review_required|superseded|revoked), version
TemporaryNote: note_id, content, source_ref, valid_until_or_condition,
               validity_basis, status(active|expired|revoked), version
MemoryChangeProposal: schema_version, proposal_id, origin_run_id?, operation,
                      target_id?, expected_version?, source_refs_with_versions,
                      evidence_changes, proposed_state, idempotency_key
```

- `confidence_level` 只允许 `极低 / 低 / 中 / 高 / 极高` 五个文字等级；不把现有 v1 `MemoryRecord.confidence: float` 直接解释为该字段。`verification_state` 区分“未向用户确认 / 用户确认 / 用户纠正”；用户确认仍不使偏好陈述变为不可修正事实。
- 证据集合或来源版本没有变化时，重复总结、重读或再次运行模型不能提高可信度。来源删除、评价更正和反例进入时，先确定性地将受影响假设标为 `review_required`，从高可信 L0 投影中排除，待下一次有权分析时重新评估；不能保留失效来源支撑的高可信摘要。Bangumi 来源的 `updated_at` 表示**评价更新的时间**。L0 画像是高可信 L1 假设的可重建投影，不构成新的证据。
- L0–L3 是渐进读取深度：L0 摘要/索引、L1 假设状态、L2 证据、L3 原始来源引用；Memory Pipeline 是 `来源 → 证据 → 提案 → 校验/CAS → 投影` 的变更过程。Reader 初次返回有界 L0/L1，确需解释冲突、时效或出处时才按授权展开 L2/L3；展开本身不启动额外 Run，也不自动重新评估可信度。
- `operation` 初版限 `create / update / supersede / revoke`；确定性过期由有效期过滤处理，物理清理另按保留策略执行。`merge` 在具体验收案例出现前不扩展通用提交语义。
- Memory Service 校验 schema、可信身份与 subject、来源当前版本及权限、证据唯一性、目标 `expected_version`、便签期限和幂等键。相同 key + 相同规范提案返回原 receipt；相同 key + 不同提案冲突。版本变化返回 `version_conflict`，来源无效返回 `source_unavailable`，无权返回 `access_denied`；失败不得部分提交。提交成功后在同一 Memory 事务中保存状态和 receipt；显式写入后的下一次 Reader 查询必须看到新状态或使用带版本读取直接取权威状态，不能因投影异步重建而返回旧记忆。投影仍可由权威状态重建。
- 便签失效优先级：用户明确期限或结束条件、可靠业务事件、模型结构化时间解释、有界默认期限。Reader 每次按当前时间和有效状态过滤；后台清理落后也不返回过期便签。到期、用户撤销、用户要求删除是不同操作；便签不自动变成目标或日历提醒。

## 5. 额外 Run 的授权与判例

完整分析的判断依据是**是否需要额外一次有界、可恢复的 Harness Run 来跨多来源重新解释记忆**，不是工具调用次数，也不是读取到 L2/L3。主 Run 内能用现有上下文和少量证据提交局部提案时，直接完成。敏感或高影响判断仍按现有 Policy 提问，不因“局部”而绕过确认。

| 场景 | 路径 | 是否另问用户 |
|---|---|---|
| “记住我这两周不想看恐怖片” | 当前 Run 提交临时便签 | 不问是否启动子 Run；期限不明时可问有效期 |
| “上次推荐太血腥，以后少推荐这类”且只涉及一条明确偏好 | 当前 Run 为相关 L1 假设补充新证据并提出局部修正 | 不问是否启动子 Run |
| 新评分或收藏记录已提交 | 只登记稳定来源与待分析游标 | 不启动 Run；后续由当前对话或授权 Dreaming 消费 |
| L0 摘要与新证据冲突，但当前 Run 展开 L1–L3 后可确定一条假设的修正 | 当前 Run 局部提交；L0 由投影重建 | 不问是否启动子 Run |
| 多个兴趣簇互相矛盾，需要跨大量评分和对话重组画像 | 生成具体待确认分析任务；用户下轮同意后新主 Run 启动 Interest Subagent | 用户本轮未明确要求时要问一次 |
| 用户说“重新分析我的兴趣画像” | 当前主 Run 直接启动 Interest Subagent | 不重复询问本次分析授权 |
| 已到期的 Dreaming 任务，设置有效且来源在授权范围内 | Coordinator 启动独立 Run | 不逐次询问；禁用或撤销后不得再启动 |
| 只是重读同一假设或重新生成摘要，没有新证据版本 | 不改可信度，不启动分析 Run | 不问 |
| 来源被删除或评分更正 | 确定性撤销/更新证据并使投影失效；下次有权分析时重新解释 | 不因删除本身立即启动额外 Run |

主 Run 需要询问时只提出会改变当前判断的具体问题，优先一次一个。待确认任务至少持久保存 `task_id`、分析范围、来源引用、提出时版本与截止时间；用户下轮确认后仍复验来源和授权。取消、拒绝或超时不得静默执行。Dreaming 设置初次启用必须完成用户可见告知并记录设置版本；旧用户不能仅凭新默认值被追溯授权。设置关闭后不启动新任务，已运行任务按取消策略处理。

## 6. 实施验收门槛

实施批次须使用 Scripted Fake Model、Fake Memory/Tool、持久化故障注入验证：Transcript 已提交但事件未投递的补偿；事件和显式写入重复；父委派 intent 已提交但子 Run 尚未创建的恢复；子 Run 失败/超时/取消与父恢复；无效委托、禁用 Dreaming、来源删除和权限收缩；CAS 冲突；便签到期的读时过滤；五级可信度只随证据变化；SQLite/PostgreSQL 的 Memory 事务与 receipt。每项以实际报告证明，不以本设计文档宣称 PASS。
