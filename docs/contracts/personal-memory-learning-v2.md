# Personal Agent 通用记忆与持续学习契约 v2（目标语义）

- **日期：** 2026-11-12
- **状态：** Accepted design contract；取代 [v1](personal-memory-learning-v1.md) 中关于后台触发、Dreaming 唯一性和 Interest 专用基础模型的目标描述；代码尚未实现
- **决策：** [ADR-0018](../adr/ADR-0018-personal-memory-continuous-learning.md) 与 [ADR-0019](../adr/ADR-0019-unified-runtime-task-query-and-context.md)；未修订的父子 Run 安全语义沿用 [ADR-0017](../adr/ADR-0017-personal-memory-learning-and-subagent.md)

本契约定义目标行为，不是当前 `harness_core.contracts.memory.MemoryRecord` 的可导入替代。所有新持久对象须有 `schema_version`、稳定 ID、受信主体绑定、明确 UTC 时间与版本；实现时先新增 Fixture、迁移和合同测试。

## 1. 权威状态、统一执行与两类记忆

| 权威状态 | Owner | 读取或执行边界 |
|---|---|---|
| Session、原始 user/assistant Transcript | 应用层 SessionService / TranscriptStore | Harness 接收经授权的历史投影；Outbox 与 entry 同事务 |
| Run、Loop、ContextSnapshot、Journal、Tool Invocation、子 Run | Harness Runtime 及其通用组件 | Workflow Profile 由应用层定义；Main/Child/Internal 共用 Runtime |
| 通用 Task Query 接纳、调度、Run 关联与 RunOutcome | Core 的逻辑 MainRuntime | 受信生产者提交；独立 Root Run 直接执行，不先调用对话 Main Agent |
| 跨会话个人记忆、证据、便签、投影 | Personal Agent 内 Memory Service | MemoryReader 是记忆专用读取接口；应用可适配为通用 Context Fragment，单来源单路径；Agent 写入经受控 Tool/Service |
| Goal / Schedule | 各自 Domain Service | 个人信息分类可路由提案，不复制权威状态到 Memory |
| 自动学习设置、AnalysisTask/PersonalTask、证据处理进度 | Personal Agent Service | Coordinator 可靠提交 Task Query 并保存关联；Outcome Handler 结合 Receipt 更新任务，不写 Journal 或复制 Core 队列 |

`Model Context = 受信指令/Profile + 当前任务输入 + 经授权的 Session 历史 + 当前 Run Observation/Compaction + 有关长期记忆 + 按需 Goal/Schedule + 可见工具定义`。Context Engine 负责每次模型调用的来源标记、预算和 Snapshot；独立后台 Run 不自动继承对话历史。Memory Service 不做 Prompt Assembly。Compaction Summary 是当前任务的派生上下文，不直接成为长期记忆的证据或权威状态。

## 2. 通用 L0–L3 与 Memory Pipeline

| 深度 | 语义 | 约束 |
|---|---|---|
| L0 | 可重建的摘要、索引与用户画像 | 只投影有效 L1；不形成新的独立证据 |
| L1 | 已接受的通用 MemoryRecord、兴趣假设及状态 | 保留来源、适用范围、有效性、版本和复核状态 |
| L2 | 已登记的 Evidence，可支持/反驳 L1，也可暂未归纳 | 按稳定来源版本去重，删除/更正可追溯 |
| L3 | 原始对话或业务状态的 SourceRef | 原文仍由 Session/Business owner 保存；读时重新验权 |

四级是逻辑读取深度，不强迫四套数据库或每条记忆都有四张记录。`Source → Evidence Ingestion → 必要的 Harness Analysis → MemoryChangeProposal → Validation/CAS → L1 → L0 Projection` 是正交的写入 Pipeline。临时性是有效期属性和便签业务规则，不是第五层；Interest 是领域语义，不是全系统唯一 Memory 类型。

## 3. 类型注册、通用记录与领域提案

受信 `PersonalInformationTypeRegistry` 在运行时注册 `type_id`、`type_version`、`owner_service(memory|goal|schedule)`、输入/输出 Schema、允许的操作、适用期限规则、来源约束、读取/投影策略及领域校验器引用。注册与撤销须持久、版本化、可审计，改变现有类型的语义需新版本；运行中的 Run/Task 绑定其准入时的类型版本，恢复时版本不可用则受控停止。只有受信应用配置或管理入口能注册，模型只可选择当前授权且已注册的类型并提交相应提案，不能用文本创建类型、数据库表、工具或权限。无需通用插件市场或任意代码加载。

初始记忆拥有类型可包含 `personal_fact`、`preference`、`habit`、`interest_hypothesis` 与面向用户临时约束的 `temporary_note`；便签到期仍由有效期字段表达，不是第五层。Goal/Schedule 注册为分类目标，但 Proposal 最终由相应 Service 校验与提交。通用逻辑模型：

```text
SourceRef: source_kind, source_id, source_version, owner_service, subject_ref,
           occurred_at?, observed_at, source_updated_at?, access_scope
Evidence: evidence_id, source_ref, relation(support|contradict|context),
          excerpt_or_digest, valid_status, registered_at
MemoryRecord: memory_id, type_id, type_version, subject_ref, domain?,
              content_or_structured_payload, applicability, evidence_refs,
              source_refs, verification_state?, validity?, status,
              version, created_at, updated_at
InterestHypothesis: MemoryRecord + confidence_level(极低|低|中|高|极高),
                    evidence_set_version, user_confirmation_state
TemporaryNote: MemoryRecord + valid_until_or_condition, fallback_valid_until,
               validity_basis(user|event|model_inference|default),
               status(active|expired|revoked)
```

普通个人事实不强制使用兴趣的五级可信度；明确用户陈述、模型推断和用户确认分别保留来源/验证语义。用户陈述的非敏感事实可在已授权学习中自动保存，须可查看、可撤销。Bangumi `updated_at` 是评价更新时间，不能当作兴趣形成时间。已确认记忆遇到矛盾证据时保持原文和来源，标记 `review_required`，退出无条件 L0 投影；L1 可带冲突标记返回，只有相关时向用户求证，后台不得直接改写。未确认的非敏感假设可在授权范围内自动修正。兴趣可信度只有证据集合或来源版本改变才可变，重复摘要不提高可信度。

`MemoryChangeProposal` 至少绑定 `proposal_id`、`type_id/version`、`operation(create|update|supersede|revoke)`、目标及 `expected_version?`、新状态、证据增减与来源版本、`origin_run_id?`、授权依据、稳定 `idempotency_key`。Memory Service 校验类型版本、Schema、主体和业务 ACL、来源当前版本、证据唯一性、期限、状态转换及 CAS；相同 key/规范内容返回原 Receipt，异内容冲突，失败不部分提交。Receipt 绑定 effect ID、memory ID/version、受理的证据范围及提交状态；显式写入后的 Reader 不得返回旧状态。跨 Memory/Goal/Schedule 的提案各自提交、各自返回 Receipt，部分成功需向用户准确说明，不要求跨服务事务回滚。

## 4. 来源事件、授权与三种学习模式

用户消息持久化为稳定 `run_id:user` 后，由 Session/Transcript owner 在同一事务写入 `conversation.message_committed` Outbox 记录；Assistant 只在已提交 FinalAnswer 幂等补写 Transcript 后才算消息已提交，但其文本不是用户偏好证据。业务事件只引用已提交的权威状态。事件携带稳定 `event_id`、`entry_id/source_ref`、`source_version`、Session/tenant 绑定及提交时间；消费时重新验证主体和来源权限。事件消费、证据登记、语义分析完成是三个不同进度。同一来源版本在显式 Tool 与事件路径重复出现也只登记一次。事件摄取本身不调用模型。

| 模式 | 触发与权限 | 执行 |
|---|---|---|
| Online Learning | 当前对话；独立开关默认开启 | 当前 Run 处理局部提案；关闭后只处理用户明确的“记住”指令 |
| Incremental Learning | 新证据达到确定性规则；独立开关默认关闭，用户主动开启 | 持久 PersonalTask、授权/预算复验后提交通用 Task Query，由 MainRuntime 派发独立 Root Run；无需逐次询问 |
| Dreaming / Reflection | 周期任务；用户知情并记录设置后默认开启，旧用户不追溯授权 | 有实际反思需求才提交 Task Query；无变化可跳过模型 |

后台授权按 actor/subject/delegation、来源集合、Workflow Profile、可写类型、预算、有效期与设置版本绑定。默认来源仅为已提交用户对话和用户本地创建或确认的业务记录；即使外部账户快照缓存于本地，也须单独授权用于记忆。启用后默认只处理新证据；历史回看需独立授权或用户明确请求。增量与 Dreaming 分别授权；关闭增量但 Dreaming 有效时，仍可登记 Dreaming 范围内证据，不能因此启动增量 Run。两者都关闭时，Online Learning 仍按自身开关运行。用户撤销后台授权后不再启动对应 Run，运行中任务在下个受控边界停止新受保护操作；未知外部结果仍按原规则核对。授权不能延伸到收藏/评分、外部 Provider、重要日程等其他领域写入。

主 Run 判断需完整子 Run 时，若当前用户请求或已有授权覆盖来源、能力、工具及预算，可在本轮启动；超出范围时才提出具体请求并在下一轮同意后启动。子 Run 的稳定 ID、持久父委派 intent、`waiting_child`、结果 Observation、权限交集、预算收紧、取消/恢复及禁止再次派生按 ADR-0017 保留。Workflow Profile 与 Run 关系解耦：同一 Interest Profile 可用于当前 Run、子 Run 或授权的独立 Run；Dreaming 不是第二套 Runtime。轻量任务用同一 Runtime 的小预算 Profile。

## 5. AnalysisTask、共享进度与结果闭环

```text
AnalysisTask: task_id, subject_ref, workflow_profile_ref/version,
              trigger_source(user|event|schedule), trigger_reason,
              source_scope, exact_evidence_refs_with_versions,
              authorization_ref/version, budget_snapshot, status,
              linked_query_id?, linked_run_id?, attempt, receipt_refs, result_ref?,
              created_at, deadline?, completed_at?
EvidenceProgress: subject_ref, source_stream, source_ref/version,
                  ingested_at, analyzed_by_task_id?, analyzed_at?
```

任务最小状态为 `queued`、`waiting_authorization`、`running`、`waiting_run`、`succeeded`、`failed`、`cancelled`、`skipped`；`waiting_run` 可映射审批/核对等非终态 Run，不能当作完成。状态更新及 task/query/run/receipt 关联持久化并幂等。触发规则可按新证据数量、批量导入、来源更正、`review_required` 数量或最大等待时间生成任务；阈值、冷却与预算为版本化策略，不在架构中冻结数值。事件注册不直接触发 LLM；规则产生持久任务后，由 Coordinator 复验授权、来源与预算，按稳定键提交 Task Query。Core 负责通用队列与 Run 派发，Personal Service 只保存业务任务及跨边界提交回执；提交确认丢失时核对原键，不能再创建一个 Run。

Incremental 与 Dreaming 共用 `EvidenceProgress`。任务在开始时冻结**精确证据引用及版本**；运行中新增或更正的证据留给后续任务。成功且无记忆变更时，只有结构化结果证明已分析该输入范围，才能标记已处理。已由另一任务完成的相同证据范围不重复分析。多个来源不要求单一整数游标，处理进度由精确范围/分来源游标表达。

Outcome Handler 从 Core 查询或重复消费 RunOutcome；只在 Run 终态后结合结构化结果和各领域 Receipt 更新任务状态与已处理范围，等待审批等非终态仅更新等待状态。Run 成功不等于业务提交，Run 失败也不证明之前的合法提交不存在。Memory Tool 已提交的 Proposal 不由 Outcome Handler 再提交；部分提交后的剩余证据保持待处理，重复 RunOutcome 不重复写记忆或推进进度。分析失败重试使用同一 task/input 范围、受控 attempt 与已记录 Receipt 核对，不盲目重投未知效果。

## 6. 读取、便签到期与用户反馈

现有 Core `MemoryReader.query(MemoryQuery, ExecutionContext)` 继续负责 Context Engine 的被动、有限预取。目标扩展先按受信作用域提供有界 L0/L1 与有效便签，并给 L0 候选保留稳定、可复验的记忆/来源引用。L0 是摘要或索引，不是独立证据；不保证包含全部细节。Reader 每次过滤过期、撤销、权限失效和 `review_required` 的无条件 L0 展示；返回来源、类型版本、状态及必要可信元数据，由 Context Engine 决定是否放入 Snapshot。

被动预取按“基本偏好、有效临时便签、与当前话题相关的长期记忆”排序，并为每组保留有界预算。基本偏好不依赖当前检索词；便签仅在 Reader 此次读取时仍有效才注入；长期记忆使用当前查询提示。每个片段仍保留稳定 Memory 来源引用、来源版本与 `untrusted_data` 信任标签，因此排序不会把记忆变成指令。

用户可通过已认证的 Personal HTTP API 查看和管理 `preference`、`temporary_note`。用户主动新增或纠正时，应用生成受主体范围约束的 SourceRef/Evidence，并经 Memory Proposal/Receipt 提交；纠正与改期携带 `expected_version`。便签 `valid_until` 必须是未来 UTC 时间。遗忘沿用 Forget 服务，UI 提交当前显示版本；存储事务需复验目标版本后才提交 Forget 约束并撤销记忆。读取列表只返回当前主体可见记录，过期便签可供管理界面识别，但不得进入模型上下文。

通用只读上下文来源（2026-11-30 起统一由 `context.contribute` 贡献点承载，见 [ADR-0033](../adr/ADR-0033-unified-context-contribution.md)）可由应用注册 Goal/Schedule 等相关片段；MemoryReader 结果也可经应用 Adapter 变为 Fragment，但同一来源在一次 Snapshot 中不得由两条路径重复注入。Fragment 必须受当前 actor/subject/delegation、来源版本、有效期及读取范围约束，不能成为高优先级指令。Run 基线可保留有效的记忆引用和版本；普通更新须明确替代旧片段，用户遗忘、来源删除、到期或授权撤销时必须阻止旧记忆、摘要和缓存内容进入后续模型请求，不能只追加“忽略旧内容”。Context Engine 构造新 Snapshot，Memory Service 仍负责领域状态和失效；已发送请求不能被追溯撤回。

当前 Run 还可通过 Tool Executor 主动调用两个只读能力；Tool Adapter 位于 Core 外，调用 Personal Agent 的 Retrieval Coordinator，不使 Core 依赖具体 Memory Service：

| 能力 | 进入条件 | 返回与后续动作 |
|---|---|---|
| `memory.expand(ref, depth, budget)` | L0/L1 已给出相关稳定引用，或 `search` 返回记忆/证据/原始来源引用 | 按当前主体重新验权、验版本；记忆引用有界展开 L1/L2，原始来源引用可直接经 Source owner 读取 L3 片段，返回状态和出处 |
| `memory.search(query, filters, budget)` | L0 无相关引用，或展开结果不足、过期、矛盾 | 在有权范围检索 L1/L2 索引；必要时请求 Session/Business owner 搜索跨会话来源，返回候选引用与短片段，随后用 `expand` 核对 |

`search` 必须能发现尚未升为 L1、但存在于 L2 或已提交原始对话中的细节；否则“L0 未命中”分支无法回答跨会话问题。原始 Transcript 和其检索索引仍归 SessionService，Memory Service 只持有允许的证据与 SourceRef；Retrieval Coordinator 可汇合两个 owner 的结果。模型不得指定任意 owner/tenant、越权 Session ID、SQL 或无界深度。按来源读取须重新检查主体、删除/更正状态、时间与预算；工具结果仍作为不可信数据进入下一次 ContextSnapshot。用户当前提问触发的只读历史搜索不等于对旧证据进行后台学习，不受 Online/Incremental/Dreaming 写入开关阻断，也不自动生成记忆提案或子 Run。若扩展 Core Port/DTO，先版本化 Contract/Fixture；实际 SQL/关键词检索留在相应 owner 的 Adapter/Service。

回答只能表达来源支持的强度：旧话“喜欢第 23 集第 10 分钟”不能被提升成“最喜欢”，除非另有明确证据。搜索无结果或来源不可读时应说明无法核实，不凭 L0 摘要猜测精确时间。

便签有效期依次采用用户期限、可靠结束事件、Harness 的结构化解释、有界默认。事件型条件缺少可靠日期或结束事件时先保存有界兜底期限，注明系统推断，必要时询问。Reader 在后台清理前就排除到期便签；旧 Transcript 中的原句保持历史语义，不被提升为当前有效约束。便签到期与 Schedule 提醒是不同动作。

后台提交的记忆变更必须有可查看、可撤销的版本化历史；仅需用户确认或高影响变更主动提示，不逐条打断用户。用户查看、纠正、撤销、彻底删除及来源删除由 Memory Service 按权限与保留策略处理，并使受影响 Evidence、L1 与 L0 失效或进入待复核。

## 7. 设计验收

离线 Fake Model/Tool 与数据库合同测试须证明：普通聊天不强制记忆调用；L0 命中时可按引用主动展开，L0 未命中时可搜索 L2/跨会话原文再展开，缺乏精确证据不猜测“最喜欢”；在线开关关闭仍允许明确“记住”与授权历史只读搜索；增量默认关闭且 Dreaming 开启时只在 Dreaming 范围摄取；达到阈值且有授权才启动内部 Run；授权覆盖时主 Run 可直接启动子 Run；历史数据的后台学习和外部账户须另授权；动态类型注册不得由模型越权；跨领域部分提交准确反馈；重复事件/RunOutcome/Receipt 不重复推进；分析中新增证据不被误标完成；已确认冲突记忆退出 L0；便签到期在读时过滤；SQLite/PostgreSQL 均验证 CAS、幂等、恢复与权限。所有 PASS 只以未来实际实施报告为准。

## 8. Source、Evidence、推断与遗忘的先行契约

本节补齐 [ADR-0019](../adr/ADR-0019-unified-runtime-task-query-and-context.md) 的 Memory 基础语义，仍是**目标设计**。不以这些字段暗示现有 `harness_core.contracts.memory.MemoryRecord` 或数据库已经实现。

### 8.1 原始来源与派生认知

- **L3 原始来源：** `SourceRef` 至少绑定 `owner_service`、`source_kind`、稳定 `source_id`、`source_version`、`subject_ref`、读取作用域与观察时间；消息可进一步绑定稳定 entry/span 引用。Transcript 或业务记录的原文由其 owner 保存；Memory Service 默认只保留引用和必要的有界摘录/摘要，不接管原始权威数据。来源更正、删除或 ACL 变化须能使引用失效。
- **L2 证据：** `Evidence` 绑定稳定 `evidence_id`、精确 SourceRef/片段定位、支持/反驳/背景关系、摘录或摘要、登记时间和有效状态。同一主体、来源版本及片段的 Online/Offline 重复登记返回同一证据，不因重复事件或重复摘要增加兴趣置信度。来源新版本不是旧版本的静默覆盖；旧证据按来源变更规则失效或标记待复核。
- **L1 记忆状态：** `MemoryRecord` 保留类型及版本、主体、内容、显式用户陈述或模型推断的来源语义、证据/来源引用、适用期、复核状态、版本与状态。模型推断不能升级为用户明确事实；用户确认、纠正与新证据须按 CAS/Proposal/Receipt 提交。无证据的推断不得伪装为来自原始记录的事实。
- **L0 派生投影：** 画像、摘要和索引只从当前有效且允许投影的 L1 派生，保存覆盖来源/版本；它们不是新证据。重建 L0 不改变 L1 或 EvidenceProgress；已确认但待复核的冲突记忆、撤销及遗忘目标不得进入无条件投影。`search`/`expand` 返回候选时仍重新检查 L3 owner 的 ACL、版本、删除和当前遗忘约束。

### 8.2 遗忘与禁止重新学习

- **操作范围：** `memory.forget` 是经受信 actor/subject、必要 Approval 和领域 ACL 校验的版本化变更；它比普通 `revoke` 多出禁止重新学习的持续约束。请求须解析到明确的 `memory_id`、`evidence_id`、SourceRef/片段或受信支持的类型范围，绑定稳定操作键及目标版本；同键同内容返回原 Receipt，异内容冲突。自由文本“忘记某主题”若无法可靠解析覆盖范围，必须先澄清或返回受限范围，不能承诺已全局遗忘。
- **原子生效：** Memory Service 在自身事务中提交目标记忆撤销/失效、相关证据状态和最小化的 `ForgetConstraint`，生成绑定目标、范围、版本及结果的 Receipt；衍生 L0/索引失效可异步重建，但 Reader、`context.contribute` 与 `memory.search`/`expand` 从约束提交后立即过滤。应用层给 Agent 投影 Session History 时也须按稳定来源/片段引用应用该约束；Journal 事实仍保留权威执行记录，但其后续模型可见投影须排除被禁止内容。不能安全裁除片段时排除整条模型可见消息或受控停止，不修改原始 Transcript/Journal。约束保存稳定引用或必要摘要，不重新保存被遗忘原文。
- **阻止重新学习：** 证据摄取、Proposal 校验、后台任务生成与派发均检查当前约束。相同来源/片段的重复事件或新版本不能绕过约束再次产生被禁止的 L1；无法精确定位片段时，在 Agent 上下文与学习路径对该来源采取保守排除。关联的待派发 Task Query 不得继续消费该来源；已运行 Run 在下一受控边界停止新的受保护读取/写入，已发出的模型请求和未知工具效果仍按原 Journal/核对规则处理。
- **权威来源边界：** Memory 遗忘使信息退出默认自动注入、Personal Retrieval 和后台学习，不等于删除 SessionService 的原始聊天或其他业务服务的记录。用户直接查看原始记录及各 owner 的删除/保留政策分别处理；原始来源删除时，其 owner 通知 Memory 失效相关 Evidence/L1/L0，并提供独立的删除 Receipt。Journal、已发送 Provider 请求、缓存与备份的保留/清理须按各 owner 的明确政策处理，不能以 Memory Receipt 声称已物理清除全部副本。
- **保证范围：** 对已解析的稳定引用和受信类型范围，遗忘约束必须防止后续注入、检索及重新学习。未建立可识别来源或语义等价关系的全新独立内容，不能仅凭旧引用保证自动识别；需要另行定义主题级匹配与用户确认政策，不用模糊承诺替代验证。

实施验收须覆盖重复事件、来源新版本、索引重建延迟、跨会话检索、运行中授权/遗忘变化、待派发 Task Query、重启恢复与原始来源独立删除；Reader 读时过滤应在 SQLite/PostgreSQL 两种正式业务数据库上验证。物理删除和保留期另按数据 owner 的政策与实际测试验收。
