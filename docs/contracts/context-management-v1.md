# Harness Context Management Contract v1

> 状态：Accepted（2026-12-09）。接受 = 目标语义、偏差登记方式与验收口径冻结，不代表实现完成；完成状态以 §19 与 `docs/reports/` 实测为准。
> 接受记录：[ADR-0038](../adr/ADR-0038-context-management-contract-v1.md)（目标接受 + 分批判验收）
> 输入来源：2026-12-09 用户提交的 Draft v1（原文语义保留，仅做仓库内格式归一）
> 适用基线：`ARCHITECTURE.md`、`CONTRACTS.md`、`docs/adr/ADR-0001.md`、`docs/migration/MIGRATION.md`
> 适配审计：[01 映射与冲突](../audits/context-management-contract-2026-12-09/01-mapping-and-conflicts.md)、[02 Context 代码差距](../audits/context-management-contract-2026-12-09/02-context-code-audit.md)、[03 Runtime/观测/门禁](../audits/context-management-contract-2026-12-09/03-runtime-observability-audit.md)
> 施工计划：[2026-12-09-context-management-v1](../superpowers/plans/2026-12-09-context-management-v1.md)（Ctx-P1–Ctx-P7）
> 实施状态：Ctx-P1–Ctx-P7 均已完成（2026-12-10 收口；验收证据见 §19.1 与 `docs/reports/Context-Management-Contract-*.md`，门禁以各批报告实测记录为准）。

适用范围：Harness Core、Runtime、ContextBuilder、Lifecycle、Model Adapter、Journal、Host Extensions
设计目标：缓存友好、动态扩展、渐进式压缩、可恢复、全生命周期可观测。

---

## 1. 设计目标

上下文管理系统必须满足以下目标：

1. 尽可能保持模型请求的稳定前缀，提高供应商 Prompt Cache 的实际命中率。
2. 将上下文组织为具有明确身份、来源、位置和生命周期的独立组件。
3. 支持 Core 原生能力及外部扩展通过统一机制贡献上下文。
4. 支持工程师在运行前声明上下文注入位置、时机、权限和更新策略。
5. 支持上下文空间不足时的渐进式压缩。
6. 压缩后的信息必须具备来源追溯及原文恢复能力，受实际存储保留策略和访问授权约束。
7. 支持暂停、重试、崩溃恢复及多 Agent 并发执行。
8. 支持上下文从初始化、注入、组装、压缩、渲染到失效的全生命周期观测。

非目标：

- 不保证供应商实际缓存命中率达到固定数值。
- 不要求所有供应商采用相同消息协议。
- 不以缓存命中率为由牺牲执行正确性、安全性或任务完成质量。
- 不建立与现有 Runtime、Journal、ContextSnapshot 平行的执行和持久化系统。

---

## 2. 核心概念

### 2.1 ContextBlock

ContextBlock 是上下文管理的基本组件。

每个组件应能够表达：

- 稳定身份。
- 语义类型。
- 所属逻辑区域。
- 注入位置。
- 内容及内容版本。
- 内容指纹。
- 来源及原始记录引用。
- 信任等级与指令权威。
- 生命周期。
- 更新策略。
- 压缩及保留策略。

ContextBlock 的语义身份不应因为每次构建 ContextSnapshot 而改变。

### 2.2 ContextContribution

ContextContribution 表示某个已注册来源希望向上下文提供的新内容或变更请求。

它不是最终的模型消息，也不直接修改 ContextSnapshot。

贡献经过来源验证、权限校验、去重及位置解析后，成为有效的 ContextBlock 或上下文变更。

### 2.3 ContextContributionRegistry

统一管理上下文贡献来源及其注册规则。

Registry 管理来源、注入位置、触发时机、更新权限及执行顺序，不负责存储全部上下文正文，也不负责执行模型调用。

### 2.4 ContextBaseline

ContextBaseline 表示当前执行阶段确定的稳定上下文基础。

它由静态区域、半静态区域及必要的固定版本引用组成。

基线发生实质性改变时，必须能够识别新的基线版本及其变更原因。

### 2.5 ContextProjection

ContextProjection 是原始执行记录和已接受上下文贡献在当前条件下的有效视图。

投影可以进行选择、排序、过滤、裁剪、折叠及摘要替换。

改变投影不等于删除原始信息。

### 2.6 ContextSnapshot

ContextSnapshot 是某一次模型调用所使用的不可变逻辑上下文快照。

必须能够关联：

- Model Call。
- Run 和 Session。
- ContextBaseline。
- 有效 ContextBlock 及其顺序。
- 注入与压缩决策。
- Token 估算。
- 实际模型请求渲染记录。

已经生成并提交的 Snapshot 不得原地修改。

---

## 3. 上下文三区域组织契约

上下文必须在逻辑上划分为以下三个区域。

### 3.1 Static Context

静态上下文。

主要包含：

- Base Instructions。
- Profile Instructions。
- Trust Boundary Instructions。
- Extension Protocol Instructions。
- 稳定工具定义。
- 注册在静态区域的其他上下文贡献。

静态区域默认跨 Session、跨 Run 保持稳定。

静态内容可以因 Profile、配置、工具版本及扩展更新而改变，但普通 Agent Loop 不应无条件修改该区域。

### 3.2 Semi-static Context

半静态上下文。

主要包含：

- 用户配置 Prompt。
- Session Configuration。
- 初始个人偏好及环境信息。
- Session Summary。
- Session Index。
- 已提交历史对话。
- 注册在半静态区域的其他上下文贡献。

半静态区域默认在 Run 开始时冻结。

跨 Run 可以更新、追加或重建。

压缩、安全撤销和显式注册的更新规则允许在 Run 内改变半静态区域，但必须记录变化。

### 3.3 Dynamic Context

动态上下文。

主要包含：

- 当前用户输入。
- 用户引用及附件。
- 当前 Run 的 Assistant 消息。
- 供应商允许保留及重放的 Reasoning 内容。
- Tool Call / Tool Result。
- Mailbox Message。
- Subagent Result。
- Memory Attachment。
- Activated Prompt。
- Workflow Instruction。
- Runtime Control。
- 其他已注册的动态上下文贡献。

动态区域默认按照有效注入顺序增量追加。

已经进入上下文的组件应尽可能保持内容及相对顺序不变。

### 3.4 区域边界

历史对话和当前对话构成 Semi-static Context 与 Dynamic Context 的主要边界。

当前 Run 结束后，需要按照 Session 历史保留策略，将必要内容纳入下一次 Run 的历史投影。

不得无条件将全部内部执行信息永久写入 Session 历史。

### 3.5 逻辑组织与协议组织分离

Static、Semi-static、Dynamic 是逻辑管理区域。

System、Tools、Messages 是模型协议结构。

两者不得混为一谈。

Model Adapter 根据供应商能力完成合法的协议映射，同时保留必要的语义及指令权威。

---

## 4. System Prompt 组件化契约

System Prompt 不应在上下文来源层或 Runtime 中提前合并为不可区分的字符串。

应能够独立表达：

- Base Instruction。
- Profile Instruction。
- Configured Instruction。
- Trust Boundary Instruction。
- Extension Protocol Instruction。
- 其他受信指令组件。

每个组件必须具有独立来源、稳定身份及版本。

最终字符串合并或 TextBlock 渲染由 Model Adapter 完成。

条件性安全声明应在语义允许的情况下纳入稳定指令。

执行过程中产生的 Budget、Continuation、Controller Notes 等信息，应优先使用合法的动态控制信息表达方式。

对于不支持等价动态指令表达的供应商，允许使用顶层 System 更新作为兼容策略，并记录相应前缀变化。

---

## 5. 上下文贡献与统一注册契约

### 5.1 注册来源

上下文来源应统一注册。

来源可以是：

- Core 原生模块。
- Profile。
- Context Provider。
- Prompt Registry。
- Memory Provider。
- Workflow。
- Lifecycle Hook。
- 其他可信扩展。

原生功能可以直接提交 ContextContribution，不要求所有原生功能必须通过 Hook 包装。

### 5.2 注册信息

注册规则至少应当能够表达：

- Source ID。
- 支持的语义类型。
- Trigger：触发时机。
- Placement：注入位置。
- Order：稳定顺序或优先级。
- Lifecycle：生命周期。
- Refresh Policy：刷新策略。
- Update Policy：更新策略。
- Authority Policy：允许的指令权威。
- Compression Policy：压缩策略。

具体字段应优先复用现有契约，避免建立多套重复描述。

### 5.3 注册时机

注册规则应当在应用组合、Profile 初始化或 Run 准入阶段确定。

当前 Run 使用的规则版本必须可识别。

运行过程中不得由模型输出或外部数据任意决定自身注入位置、权限或权威等级。

### 5.4 执行职责

ContextContributionRegistry 负责管理注册规则。

Runtime 负责控制贡献接收时机、验证来源、确定有效顺序、去重和持久化必要状态。

ContextBuilder 负责根据有效贡献及注册规则生成上下文投影。

贡献来源不得直接修改已经提交的 ContextSnapshot。

---

## 6. Injection Point 契约

系统必须支持覆盖全部逻辑区域的预定义注入位置。

建议至少提供以下逻辑位置：

Static：

- static.system.before
- static.system.after
- static.tools.extensions

Semi-static：

- semi_static.before_history
- semi_static.after_history

Dynamic：

- dynamic.before_user_input
- dynamic.after_user_input
- dynamic.append

具体位置集合可以根据现有实现细化，但必须具备稳定且明确的语义。

工程师可以在注册阶段选择任意合法位置，而不是只能使用 Dynamic Context。

默认运行时注入位置应为 dynamic.append。

对静态、半静态或已存在前缀的更新：

1. 必须由注册规则显式允许。
2. 必须经过 Runtime 校验。
3. 必须能够识别被修改的组件。
4. 必须记录基线或投影变化及原因。
5. 不得修改已经发送给模型的历史 Snapshot。

注入位置属于内部组装元数据，不应自动作为文本发送给模型。

**Run 内统一追加（CCO-P2/ADR-0039）。** 同一 Run 的首次提交（首个携带已接受事实的 Snapshot）按 `(injection_point, order, source_id)` 全序决定动态块初始位置；此后动态投影只保留已接受事实的首次位置与顺序，并按接受顺序追加新事实，跨批不排序。事实身份为 `(source_kind, source_ref, fact_id)`，版本与内容摘要单列。已有接受事实时，新贡献若要求非 `dynamic.append` 位置则 fail-closed，不得静默回插；安全撤销/来源删除仍立即生效。控制消息不进入事实时间线。

**历史投影复用与注入位置（CCO-P3/ADR-0041）。** 复用已提交的 Session 历史投影不改变本节的注入点与来源定位：Session 历史仍按既有逻辑历史位置进入 Snapshot，投影只记录 served/retained/excluded 引用与派生表示，不携带正文。在版本/摘要/顺序/内容摘要核验通过时复用前缀 entry projection 绑定，消息/摘要/索引仍重建，不跨 Run 复用压缩正文；Profile 裁剪、作用域或引用不匹配时丢弃投影并按当前仍授权的原始事实重建，不移动静态/半静态区与工具定义。

---

## 7. Lifecycle Hook 契约

### 7.1 Hook 类型

贡献型 Hook：

通过统一 ContextContribution 契约提供新内容或变更请求。

观测型 Hook：

读取生命周期数据，不得改变上下文、执行决策或权限状态。

两种 Hook 可以共用现有 Lifecycle 基础设施，但其返回能力必须区分。

### 7.2 生命周期覆盖范围

上下文生命周期应至少能够观测：

- Session Initialize。
- Run Admission。
- Baseline Preparation / Freeze。
- Before Context Build。
- Contribution Acceptance。
- Context Projection。
- Budget Assessment。
- Before / After Compaction。
- Snapshot Created。
- Request Rendered。
- Model Call Completed。
- Tool Exchange Completed。
- Run Resume。
- Run Completed。

上述名称表达逻辑阶段，不强制每个阶段建立独立 Hook 函数。

### 7.3 安全与确定性

Hook 必须具有稳定注册顺序、超时策略及错误处理机制。

相同输入和规则应产生确定性的组装结果。

贡献型 Hook 的结果应具有幂等语义。

观测型 Hook 的失败不得改变正常模型执行结果。

关键执行事实应由 Core 正常记录，不得依赖 Inspector 或观测 Hook 是否成功运行。

---

## 8. Core 原生消息与 Mailbox 契约

Core 应能够表达不同的上下文消息语义，包括：

- User Input。
- Assistant Output。
- Reasoning。
- Tool Call。
- Tool Result。
- Mailbox Message。
- Context Attachment。
- Runtime Control。

内部消息语义类型不等于供应商 API Role。

Mailbox 定位为 Harness Core 的原生通信基础设施，不作为 OtakuNeko 外部业务 Service。

本次上下文改造必须为 Mailbox 预留：

- 原生消息语义。
- 默认动态尾部注入位置。
- 来源及消息身份。
- 发送者、接收者及任务作用域。
- 去重及恢复语义。
- 压缩和保留策略。
- 生命周期观测能力。

Mailbox 未来应由 Core 正常初始化，并按安全执行边界接收消息。

进入 ContextSnapshot 不代表消息已经被 Agent 处理或确认。

当前阶段不要求实现完整 Mailbox 消息路由、Agent Team 和任务调度系统。

---

## 9. 更新策略与生命周期契约

上下文组件应支持以下逻辑更新策略：

- FROZEN：确定后保持稳定。
- APPEND：新增内容尾部追加。
- SUPERSEDE：新版本在语义上取代旧版本。
- REPLACE：显式替换有效投影。
- REMOVE：使组件从后续投影中失效。

生命周期至少应能够表达：

- Global。
- Profile。
- Session。
- Run。
- Task。
- Call。

生命周期与更新策略相互独立。

所有更新操作都必须具有稳定身份、明确原因及来源记录。

**APPEND 的接受顺序语义（CCO-P2/ADR-0039）。** 普通追加以 Run 的接受顺序为准：已接受事实保持首次位置与顺序；同批未接受贡献先按 `(injection_point, order, source_id)` 全序后追加；同身份新版本就地替换（保持位置），重复投递折叠为一条事实。跨批不重新排序，因此普通更新不会移动、改写或重复已发送前缀。拒绝回插、安全撤销与受控失败边界见 §6。

**跨 Run 历史投影复用（CCO-P3/ADR-0041）。** Session 历史派生结果按 `(baseline_version, projection_version)` 版本化保存：`baseline_version` 绑定 Session、准入授权摘要与投影策略版本；`projection_version` 只在实际派生变化时递增；`journal_cursor` 记录已派生覆盖的已提交 entry 数；完整 `session_history_version` 仅作审计摘要，正常追加不因该摘要增长而使已覆盖区间失效。仅在同 Session、同作用域、覆盖区间按 entry 顺序及逐条 `source_version`/`content_digest` 匹配、摘要与策略兼容时复用已提交投影；在后缀追加且前缀逐条核验通过时复用已验证的 entry projection 绑定；消息/摘要/索引仍重建，跨 Run 压缩正文复用未实现。作用域、策略、摘要版本、顺序或区间内容任一变化即废弃旧基线，从当前仍授权的原始事实重建，旧派生内容不进入新投影。

**Memory 来源有效性复用（CCO-P5/ADR-0044，已被 §20/ADR-0047 取代，不再生效）。** 原方案曾允许复用；现行规则是每次需要独立读取的主调用均重读。以下为历史条款：Runtime 的独立 MemoryReader 读取可复用上一次结果，条件为：查询摘要（作用域、策略、检索参数，排除仅作上限的 `token_budget`）相同、上次结果 `truncated=False` 且每条记录带非空 `valid_until` 并均晚于当前时间。任一记录缺少 `valid_until` 或已到期时继续读取，不得依据旧 Hash、上一 Snapshot 或缓存版本推断当前有效性。每次调用仍逐条过滤到期与非 ACTIVE 记录，并与上次已知版本比对写 `memory_source_expired`/`memory_source_removed`/`memory_source_updated`；失效内容不进入候选，同身份新版本按上文既有就地替换语义更新、不重复注入。存在注册贡献者或 `memory` 不在允许来源时不读取、不复用，Reader 与贡献路径继续互斥。

对安全撤销、隐私失效等必须立即生效的情况，不得因为缓存稳定性而延迟处理。

---

## 10. ContextBuilder 组装契约

ContextBuilder 应基于已经确定的输入执行组装：

1. 读取静态和半静态基线。
2. 读取有效的当前 Run 消息。
3. 接收已经验证的 ContextContribution。
4. 解析注册位置和稳定顺序。
5. 应用生命周期、去重和更新规则。
6. 构建有效上下文投影。
7. 评估 Token 预算。
8. 必要时生成压缩计划。
9. 完成最终预算与协议合法性校验。
10. 生成不可变 ContextSnapshot。

**组装与追加重用（CCO-P2/ADR-0039）。** `_plan` 仍是唯一定位来源；`ordered_sequence` 只服务首次提交与同批未接受贡献的排序，已有接受事实的动态槽位由时间线填充，静态/半静态槽位、工具定义、历史与当前输入位置不变。Builder 继续执行工具配对校验；时间线只调整动态块顺序与身份记录，不改变成本与预算判定算法。Runtime 在既有 Journal 提交边界绑定接受顺序、来源版本与可恢复引用；恢复时重验身份与摘要，不重跑 Hook 猜顺序。

**历史投影输入与输出（CCO-P3/ADR-0041）。** Builder 可接收可选的 `SessionHistoryProjection`，但只在同时提交 `ContextSourceManifest` 时接受（否则 `ContractValidationError`），并校验 `served_refs` 与按序历史消息逐项一致；投影只携带引用、来源版本、内容摘要与表示方式，不含正文。清单的 `history_projection` 与 `build_metadata["history_projection"]`（稳定基线版本、投影版本、变更原因、journal 游标、served/retained/excluded 计数、摘要版本）进入 `context-input-v8` hash 与观测，但不改变块布局、预算与压缩算法；无来源清单的旁路 Builder 调用不接收投影，字节形状不变。

ContextBuilder 应尽可能保持确定性，不负责执行具有外部副作用的操作。

ContextBuilder 不得直接：

- 修改 Run 状态机。
- 扩大工具执行权限。
- 确认 Mailbox 消息已处理。
- 调用模型完成摘要。
- 删除 Journal 中的原始执行事实。
- 依赖具体影视业务服务。

需要独立模型调用的操作由 Runtime 执行。

---

## 11. 渐进式上下文压缩契约

### 11.1 基础原则

上下文压缩必须区分原始记录与模型输入投影。

默认情况下优先维持已形成的稳定前缀。

当上下文压力达到配置条件时，应采用渐进式压缩，而不是立即执行整体模型摘要。

压缩必须具有明确的输入预算、目标预算、最大尝试次数和失败处理策略。

压缩策略应能够保护当前任务、有效指令、未完成工具交换及其他必要状态。

### 11.2 L1 — Snip

对确认不再需要完整正文的旧上下文组件进行占位符替换。

要求：

- 默认不调用模型。
- 保留组件身份及原始内容引用。
- 不破坏工具调用与工具结果的协议关联。
- 不仅依据消息年龄判断信息无用。
- 占位符必须准确表达内容已被省略。

### 11.3 L2 — Microcompact

对单个上下文组件进行局部压缩。

可采用：

- 字段裁剪。
- 条目限制。
- 文本截断。
- 重复内容去除。
- 类型专属的结构化投影。

默认使用本地确定性策略。

支持注册专属压缩器。

必要时可以在大型内容首次进入上下文前执行，以避免不必要的 Token 消耗。

### 11.4 L3 — Context Collapse

将多个具有逻辑关联的上下文组件折叠为较短的表示。

Collapse 可以采用确定性聚合、模板或模型摘要。

必须保存：

- 折叠组件身份。
- 覆盖的原始组件或事件范围。
- 原始内容引用。
- 折叠后的有效表示。
- 使用的策略和版本。

Collapse 是可恢复的读时投影，不删除原始记录。

### 11.5 L4 — Autocompact

当局部压缩不足时，执行整体历史摘要及必要的基线重建。

Autocompact 必须：

- 使用受控的独立模型调用。
- 单独统计摘要模型 Usage。
- 保留当前用户任务和有效指令。
- 保留未完成任务及未处理消息。
- 保持合法的工具协议边界。
- 记录摘要覆盖的原始历史范围。
- 建立摘要与原文索引的映射。
- 生成可识别的新基线版本。
- 支持压缩后继续执行及崩溃恢复。

不得仅保存一段摘要文本而丢弃其原始来源关系。

摘要不是原始事实，也不能自行获得更高的指令权威。

### 11.6 策略升级

默认按照以下顺序评估：

Snip → Microcompact → Context Collapse → Autocompact。

不强制每次执行全部级别。

当预算达到目标后停止升级。

允许根据内容类型、协议限制和实际收益跳过不适用的策略。

最终预算仍不满足时，应安全停止或进行有界恢复，不得无限循环压缩。

### 11.7 已压缩区间复用（CCO-P4/ADR-0042）

同一 Run 的后续调用可以把上一调用实际发出的 Snapshot 作为压缩证据，避免对同一批原文重复执行 L1–L3。

- **只携带可验证的压缩。** Snip 块要求 `snip_placeholder` 与旧内容逐字节相等（占位符内嵌原内容 digest）；`<compactor policy>:microcompact` 标记只允许 Run 内不可变来源（`SESSION_HISTORY`/`TOOL_RESULT`）；Memory、Fragments 与普通渲染块重新渲染/压缩，不携带旧内容。
- **整块携带。** 历史 turn 以整 turn 采用旧渲染；工具协议交换保留原生角色/`tool_call_id`；纯历史 L3 collapse 组从旧元数据的 collapse entry 取 `compressed_ref` 与覆盖 refs 复用；Memory/Fragment 的 L3 组不跨调用携带。
- **新增内容独立压缩。** 携带区间不重复计入压缩动作、原文索引或结构记录；新 turn/Memory/Fragment 仍按原阶梯压缩。
- **必需内容与工具协议优先。** `required_history_refs` 始终原始渲染；assistant tool call 与 TOOL 消息的配对在携带前后都校验。
- **不可容纳则回退。** 携带后必需基线超限或 L3 后仍不满足预算时，内部放弃携带并以无提示路径完整重建（`reuse_uncontainable`），不改变既有预算语义。
- **可审计。** `compaction.reuse` 记录尝试、来源 Snapshot、复用区间/引用数与改写数、回退原因；受压结构记录附 `budget_basis`（必需/可用/预留）。该提示不进入 `context-input-v8` hash，也不引入新的持久化时间线。

---

## 12. Context Search / Expand 契约

### 12.1 原文索引

所有发生正文省略、裁剪、折叠或摘要替换的上下文组件，必须保留可追溯的原始内容引用。

索引至少能够表达：

- 压缩产物 ID。
- 原始 Block ID 或 Event ID。
- 原始内容所在范围。
- Run / Session / Agent 作用域。
- 内容类型。
- 必要的检索元数据。
- 来源版本及压缩策略。

多次压缩后，索引仍然必须能够解析至可用的原始记录。

不得形成无法追溯的摘要套摘要链条。

### 12.2 Search

Search 根据查询定位可能相关的被压缩信息。

返回有限数量的匹配摘要、来源及可展开引用，而不是直接恢复全部历史。

### 12.3 Expand

Expand 根据合法引用读取原始内容或其受控范围。

展开内容应作为新的动态上下文贡献或原生工具结果进入当前 Run。

默认不修改原有摘要，不在历史中重新插入全部原始消息。

### 12.4 实现边界

优先复用已有 Session History Reader、Journal、Artifact、Memory Search / Expand 等底层检索能力。

允许建立通用的 Context Search / Expand 接口，但不要求创建独立搜索数据库或重复的存储系统。

当前 Run 的被压缩信息不能依赖尚未完成的长期记忆写入才能检索。

### 12.5 安全与保留

Search 和 Expand 必须验证当前 Agent 对原始记录的访问权限。

原文恢复受实际数据保留、删除和访问策略约束。

对于原文已删除、已失效或无权访问的情况，必须明确返回不可恢复状态，不得伪造原始内容。

---

## 13. 缓存稳定性契约

### 13.1 默认策略

- 静态区域保持稳定。
- 半静态区域默认 Run 内冻结。
- 动态区域默认增量追加。
- 工具 Schema 和顺序保持确定性。
- 相同上下文组件不重复注入。
- 不无条件每 Step 重新获取稳定内容。
- 避免无实际收益的历史替换和重新排序。
- 同 Run 的普通追加使用接受事实时间线（CCO-P2/ADR-0039）：已发送前缀保持位置与顺序，仅尾部追加；跨批不重新排序。
- 跨 Run 的 Session 历史复用已提交投影（CCO-P3/ADR-0041）：在后缀追加且前缀逐条核验通过时复用已验证 entry projection 绑定；消息/摘要/索引仍重建，跨 Run 压缩正文复用未实现；正常追加不因 `session_history_version` 审计摘要变化而重算已覆盖前缀。
- `context-input-v7` 起接受事实的身份、版本与内容摘要纳入 hash；v6 旧 Snapshot 仍可读取，首次携带事实的 Snapshot 建立时间线起点。
- `context-input-v8` 起来源清单中的历史投影身份（baseline/projection 版本、journal 游标与 served/retained/excluded 引用）纳入 hash；v7 及更早 Snapshot 仍可读取。
- 同一 Run 内已压缩区间的复用（CCO-P4/ADR-0042）以上一 Snapshot 为证据，只复用来源未变且可验证的确定性压缩渲染；新增内容独立压缩、必需区间原始渲染，携带区间不重复产生压缩动作或索引。该提示不进入 `context-input-v8` 载荷，无提示时 Snapshot 字节形状不变。
- Memory 每次需要独立读取的主调用均重读（CCO-R1/ADR-0047，取代 CCO-P5/ADR-0044 的跨调用复用）；到期、删除、更新或缺少证据的内容在发送前被过滤或更新并标记原因，不因缓存稳定而复用失权投影。

### 13.2 供应商适配

Model Adapter 负责：

- 合法消息协议渲染。
- Tool Schema 渲染。
- 指令权威保留。
- 供应商缓存配置。
- 请求指纹。
- 真实 Usage 解析。

Core 不直接硬编码供应商缓存协议。

### 13.3 缓存与压缩的权衡

缓存命中率不是唯一优化指标。

必须同时评估：

- 总输入 Token。
- 缓存读取 Token。
- 未命中 Token。
- 缓存写入 Token（供应商支持时）。
- 压缩模型消耗。
- 整个任务的模型调用次数。
- 总成本及延迟。
- 任务完成质量。

不允许通过永久保留无用内容的方式人为提高缓存命中率。

---

## 14. 持久化与恢复契约

优先复用现有 Journal 和内容存储机制。

应当能够恢复：

- 已冻结的基线版本。
- 已接受的上下文贡献。
- 动态消息的有效顺序。
- 已完成的工具协议交换。
- 已生效的压缩投影。
- 摘要与原文索引。
- 已提交的 Snapshot。

恢复时不得因为重新执行 Hook 或 Provider 而重复注入已经提交的内容。

不要求将所有中间投影重复保存为完整正文。

允许通过不可变引用、内容寻址、差异记录及现有持久化机制实现可验证恢复。

**接受事实时间线（CCO-P2/ADR-0039）。** Runtime 在既有 Journal 提交边界持久化 Run 的已接受事实列表：`ModelStarted.context_source_versions` 在事件 payload 上限内直接携带 `accepted_facts`；超过上限时写 append-only 增量（`accepted_fact_delta` + `accepted_fact_count`），恢复按事件顺序合并并与 Snapshot 清单逐项核对。恢复重验事实身份、来源版本元组与 `content_sha256`，不重跑 Hook、不重新猜测顺序；缺失基线/摘要或版本不兼容时受控停止。payload 不包含正文、reasoning 或密钥。

**跨 Run 投影复用与发布边界（CCO-P3/ADR-0041）。** Session owner 把成功 Run 最后 Snapshot 中的 `history_projection` 写入 Transcript 派生存储（SQLite schema v14 `transcript_history_projections`，随 Session 级联删除），写入以 `expected_version=base_projection_version` 做 CAS，迟到或旧版本写被拒绝且不覆盖新版；发布失败只丢弃一次复用机会，不回滚已提交 Run。新 Run 加载已存投影后按当前授权重新核对，不匹配时丢弃并从仍授权的原始事实重建。投影存储只含引用、版本与摘要派生，不含正文；Journal 只记录压缩后的版本绑定，恢复不重放工具或摘要调用，也不把该派生存储当作第二套 Journal。

**已压缩区间复用的恢复边界（CCO-P4/ADR-0042）。** 压缩复用只依赖同一 Run 已提交的 Snapshot（`ModelStarted` 事件对应的清单与块），不新增持久化字段：恢复时若 `session.snapshots` 为空则退化为无提示完整重建；已有 Snapshot 时携带结果与原始来源逐项一致（Snip 占位符 digest 校验、microcompact 标记校验），不依赖未持久化的中间状态。恢复路径的 `accepted_facts` 前缀校验与历史投影版本校验不受影响；复用不改变已提交来源版本、不重放工具调用，也不产生第二套 Journal。

**Memory 读取复用的恢复边界（CCO-P5/ADR-0044）。** Memory 读取复用只存在于同一 Run 的进程内会话状态，不写 Journal、不发布派生存储：恢复时不重放 Reader 或 Hook，重新读取由当前授权与来源有效性决定；已提交 `accepted_facts` 前缀校验与既有 `context_source_versions` 恢复语义不变。复用不改变恢复后的 Snapshot 字节形状；缺少或失效的来源证据只导致重新读取与标记，不导致重复接受已提交贡献。

---

## 15. 上下文生命周期观测契约

### 15.1 基本要求

上下文的观测必须围绕真实执行 Event 展开。

对于每个具有上下文观测意义的事件，应能够关联：

- Event ID。
- Event Type。
- Run ID。
- Model Call ID（如适用）。
- 事件发生前的上下文状态。
- 事件发生后的上下文状态。
- 组件变化及其原因。
- 来源及对应生命周期阶段。
- 估算 Token 变化。
- 供应商实际 Usage（如适用）。

### 15.2 Before / After 语义

对于改变上下文的节点，必须能够获取 Before 与 After 的完整逻辑上下文视图。

对于没有改变上下文的节点，允许 Before 和 After 引用同一个状态。

对于尚未形成上下文的事件，允许不存在 Before 状态，并明确表达其原因。

对于模型响应节点，应区分本次实际发送的上下文与响应完成后的执行状态。

完整视图可以通过引用重建，不要求在每个 Event 中重复存储整个上下文正文。

### 15.3 变化类型

至少应能够识别：

- Added。
- Removed。
- Modified。
- Moved。
- Unchanged。
- Compressed。
- Restored。
- Superseded。

### 15.4 Inspector 边界

Inspector 是观测数据的消费者。

Inspector 不得自行推断或重新构造一个未经生产链路验证的上下文作为真实模型输入。

Inspector 的 UI 改造放在上下文管理机制完成之后。

届时应在对应 Event 或执行节点详情中统一展示：

- Context Before。
- Context After。
- Context Diff。
- Static / Semi-static / Dynamic 完整组成。
- 各组件原文及来源。
- 压缩前后内容。
- 注入与变更原因。
- 实际模型请求。
- Token 消耗及缓存统计。

---

## 16. Benchmark 与验收契约

优先复用现有 cache-v1 Benchmark、真实供应商 Usage 和基线管理能力。

必须覆盖：

- 固定多轮对话。
- 固定 Agent 工具执行。
- 静态及半静态 Hook 注入。
- 动态尾部注入。
- Mailbox 原生消息模拟。
- 上下文去重。
- Snip。
- Microcompact。
- Context Collapse。
- Autocompact。
- Search / Expand 恢复。
- 暂停、重试及崩溃恢复。
- 权限撤销及作用域隔离。

真实 Usage 与本地 Token 估算必须分别记录。

本地稳定前缀分析不能作为供应商实际缓存命中证据。

改造应保留原始性能基线，并支持可比较的候选版本结果。

不允许在缺少真实运行证据时宣称缓存性能已经提高。

---

## 17. 架构不变量

以下规则不得因普通功能扩展而被破坏：

1. Runtime 保持 Run 状态机及执行控制所有权。
2. Journal 保持原始执行事实的记录职责。
3. ContextBuilder 不直接执行外部副作用。
4. 已提交 ContextSnapshot 不可原地修改。
5. 未授权来源不能提升自身指令权威。
6. Hook 的注入规则必须预先注册。
7. 工具调用与结果的协议关联必须完整。
8. 上下文压缩不得无故删除原始执行记录。
9. 所有有损压缩必须具备来源追溯能力。
10. 原始信息恢复必须遵循访问授权及保留策略。
11. Core 保持供应商无关及业务无关。
12. Inspector 不参与生产上下文组装。
13. 缓存优化不得优先于安全、正确性及任务完成质量。

---

## 18. 实施原则

先确定契约，再进行仓库审计和施工。

优先扩展已有 ContextBlock、ContextFragment、ContextSnapshot、Lifecycle Hook、Journal、ModelUsage 及压缩机制。

允许根据真实架构新增轻量的 Contribution Registry 和必要的通用契约。

不得机械地为每个逻辑概念创建独立模块、数据库或 Service。

本契约规定目标语义，不强制具体类名、文件路径及物理存储结构。

---

## 19. 仓库落地说明

> 本节是契约、审计与施工的**唯一追踪表**。状态含义：`已满足`、`部分满足`、`未满足`、`目标接受`。批次对应[施工计划](../superpowers/plans/2026-12-09-context-management-v1.md)；“偏差”未闭环前不得宣称该条完成。完成依据只认 `docs/reports/` 的实测命令与退出码。

| 契约条款 | 现状（2026-12-10，Ctx-P7 收口） | 批次 | 偏差/备注 |
| --- | --- | --- | --- |
| §1 设计目标 | 已满足（离线验收口径）：渐进压缩（Ctx-P5）、引用级 Before/After 观测（Ctx-P6）、context-v2 验收与 fake Usage 分列（Ctx-P7）已落地；真实 Provider Usage/缓存/长程运行 NOT RUN | Ctx-P1…P7 | 真实 Provider 证据边界见 [`v2 Benchmark 报告`](../reports/Context-Management-Contract-v2-Benchmark.md) §7 |
| §2.1 ContextBlock 组件元数据 | 部分满足：仅 role/content/trust/source/tool/token_estimate，身份隐含在 `source.ref_id`；**Ctx-P1 已引入 7 个可选字段（block_id/content_version/semantic_type/zone/injection_point/lifecycle/update_policy），不进入 to_dict**；Ctx-P4 的 Instruction/Control 块使用 zone/injection_point/lifecycle/update_policy 元数据并保持不序列化 | Ctx-P1（已完成，未接线）/ Ctx-P4（组件/控制块使用）/ Ctx-P6（持久化边界核对：不新增字段） | 新字段全部可选；Ctx-P1 零行为变更；`INSTRUCTION_REF_ID` 常量已在 Ctx-P4 退出 |
| §2.2 ContextContribution | 已满足 | 复用 | `ports/context_contributor.py` + `lifecycle/registry.py` |
| §2.3 ContextContributionRegistry | 部分满足：注册内核已扩 `ExtensionRegistration.context_rule`（Ctx-P3：来源/阶段/顺序 + placement/order/lifecycle/update/authority/trigger/compression；`*` 通配、具体来源唯一认领、`lifecycle_registry_digest`）；Core 原生来源仍不经过贡献注册 | Ctx-P3（已完成）/ Ctx-P6（边界核对：无新增注册点语义） | 扩展现有注册内核，不建第二套 |
| §2.4 ContextBaseline | 已满足：`ContextSourceManifest.baseline_version`/`baseline_change_reason` 记录 Run 内 static/semi-static 基线版本与变化原因；恢复从 `ModelStarted` 清单核对，变化缺原因 fail-closed（Ctx-P4，`runtime/engine.py:6796-6851,6870-6967`） | Ctx-P4（已完成） | 不新建持久实体 |
| §2.5 ContextProjection | 部分满足：压缩投影存在；Ctx-P5 起 L1/L3 产物在 `ContextSnapshot` 内以占位/折叠块表达并附 `ContextOriginalIndex`（仅 build_metadata），缺组件级有效视图 | Ctx-P2/P5 | 视图可重建，不改原文 |
| §2.6 ContextSnapshot | 部分满足：不可变、含顺序/预算/source ref；块顺序可由 `ContextSourceRule` placement 全序决定（Ctx-P2，`context/builder.py:646-696`）；Ctx-P4 起 Instruction/Control 块携带 zone/injection_point/lifecycle/update_policy 元数据（不序列化）；Ctx-P5 压缩元数据只进 `build_metadata["compaction"]`（JSON-safe、不进 hash），非溢出 Snapshot 的 refs/内容/字节形状不变；Ctx-P6 持久化边界核对确认 Snapshot 正文不落 Journal、只存重建引用；Ctx-P7 以 context-v2 全量样本（14 样本）验证顺序/预算/source ref 与 v6 字节形状在 mailbox 投影、去重、压缩策略断言下不变 | Ctx-P2/P4/P5/P6/P7 | 引用级持久化，不存正文；v2 未改 Core/hash |
| §3 三区域组织 | 已满足：顺序由显式段槽 + placement 全序生成（Ctx-P2），默认路径逐块等价旧顺序；协议层分区映射由 Adapter 合并前导 SYSTEM 消息完成（Ctx-P4，`harness_adapters/model/chat_completions.py:828-848`） | Ctx-P2（顺序）/ Ctx-P4（协议映射，已完成） | 逻辑分层，不新建模块；首批 8 位置 |
| §3.4 Semi/Dynamic 边界与历史投影 | 已满足 | 复用 | `harness_application/sessions/context_projection.py`、transcript/摘要链路 |
| §3.5 逻辑区域与协议结构分离 | 已满足：System Prompt 拆为 `InstructionComponent` 逻辑组件（base/profile/trust_boundary/extension_protocol/configured），最终合并由 Adapter 完成（Ctx-P4） | Ctx-P4（已完成） | 逻辑区域与协议组织分离 |
| §4 System Prompt 组件化 | 已满足（过渡期偏差见已知事项 10–11）：指令组件化 + 组件身份/版本；Profile 指令由 Profile 版本化提供；budget/continuation/controller notes/检索通知改为动态控制块；Adapter 合并前导 SYSTEM 消息并登记前缀变化（Ctx-P4） | Ctx-P4（已完成） | 真实 Provider 中途 system 更新兼容 NOT RUN |
| §5 统一贡献注册 | 部分满足：六类元数据随 `ContextSourceRule` 在 Host 组装期注册并由内核绑定（Ctx-P3）；Core 原生来源（instruction/history/tools/memory 内置路径）仍可绕过贡献注册；Ctx-P4 未改变该边界 | Ctx-P3（已完成）/ Ctx-P6（持久化边界核对：不改变该边界） | 不恢复已删除的 `ContextProvider` Port |
| §5.3 注册时机与规则版本 | 已满足：`lifecycle_registry_digest` + `selection_policy_version` 仅在存在贡献注册时写入 manifest，恢复时核对（Ctx-P3，`runtime/engine.py:6780-6840`） | Ctx-P3（已完成） | 旧版本无 digest 的运行不误判 |
| §6 注入位置（首批 8 个） | 已满足：`InjectionPoint`/`ContextZone` 已冻结（Ctx-P1）；`ContextBuilder` 已按 8 位置显式段槽 + `(order, source_id)` 全序装配，并对未知/固定/越权位置 fail-closed（Ctx-P2，`context/builder.py:72-115,646-696`）；注册元数据与 Runtime 校验已落地（Ctx-P3：内核规则绑定、manifest digest、越权/未知规则 fail-closed）；Ctx-P4 控制块固定于 dynamic 尾部且不参与静态前缀 | Ctx-P2/P3/P4（已完成） | 默认 `dynamic.append`；位置是内部元数据，不发送 |
| §6 静态/半静态更新约束 | 已满足：Ctx-P3 提供注册允许（STATIC 需 global/profile+FROZEN；SEMI_STATIC 需 ≥session）与 Runtime fail-closed；Ctx-P4 落地 `baseline_version`/`baseline_change_reason` 与恢复核对（`runtime/engine.py:6796-6851,6870-6967`） | Ctx-P3/P4（已完成） | 修改不得改已发 Snapshot |
| §7.1 Hook 贡献/观测分类 | 部分满足：贡献型/观测型 typed port 已有；Ctx-P6 增 5 个只读观测锚点并复用既有注册/匹配/超时/诊断语义；控制型动作（approval.policy/review、run.pause、run.before_complete）沿用既有 typed port，未新增契约表述 | Ctx-P6（已完成） | 控制型动作补记录性说明；不扩贡献点语义（ADR-0030 修订） |
| §7.2 生命周期阶段覆盖 | 已满足：仅 Contribution Acceptance 可注入 + `event.committed`；Ctx-P6 新增 5 个只读锚点 `context.build.before`/`context.projection.after`/`context.snapshot.created`/`context.compaction.before`/`context.compaction.after`（`lifecycle/registry.py:40-57`），Runtime 主模型路径与摘要路径均接入（`runtime/engine.py:5279-5383,6301-6426`）；Ctx-P7 起生产 Host 可经 `build_host(context_observers=...)` 装配（`harness_host/composition.py:244,361,402,423`，Host→Run E2E `test_core_v2_context_observation.py`） | Ctx-P6（已完成）/ Ctx-P7（Host 装配 N5 闭环） | 14 阶段仍是观测清单，不是 14 个注册点 |
| §7.3 安全与确定性 | 部分满足：稳定顺序/10s 超时；诊断只在内存 ring（`LifecycleCallRecord`）；Ctx-P6 起观测结果以只读 `ContextObservation` 复制安全字段（无正文/reasoning/密钥）供已注册观测者消费 | Ctx-P6（已完成）/ 后续 Trace 批次 | durable 诊断审计存储未建（ADR-0038 决策 17/18 不新增存储；见已知事项 17） |
| §8 Core 原生消息语义 | 已满足：`InternalMessageRole` 覆盖 assistant/reasoning/tool_call/tool_result/memory/context_attachment/runtime_control | 复用 | 语义≠供应商 role |
| §8 Mailbox 预留 | 部分满足：`SourceKind.MAILBOX`/`ContextSemanticType.MAILBOX` 已预留，Core `_context_source_scope` 可路由 mailbox 来源且 benchmark 有 `FixtureMailboxContributor` 投影；仍无生产原生 Mailbox 路由/投递/确认服务 | Ctx-P1 + CCO-P2 投影；Mailbox 原生服务未实现 | 进入 Snapshot ≠ 已处理/确认；不声称生产 Mailbox 已上线 |
| §9 更新策略与生命周期 | 部分满足（类型层）：**Ctx-P1 已引入 `ContextUpdatePolicy`（5 值）与 `ContextLifecycleScope`（6 值）及 `ContextSourceRule` 校验（含提权拒绝）**；Ctx-P4 起指令组件以 FROZEN/STATIC 表达、动态控制块以 APPEND/DYNAMIC/RUN 表达；Ctx-P5 的 collapse 块以 SUPERSEDE 表达“新投影替代旧正文”，但不删 Journal、不改原文；Ctx-P7 记录 N-c：SUPERSEDE/REMOVE 的投影引擎化语义（引擎按 update_policy 执行投影替换）**未实现、本批不改引擎**，留后续投影/Inspector 批次（已知事项 21） | Ctx-P1（枚举）+ Ctx-P4（控制块）+ Ctx-P5（折叠投影）+ Ctx-P7（语义记录 N-c） | SUPERSEDE/REMOVE 只影响投影，不删 Journal；见已知事项 16/21 |
| §10 ContextBuilder 组装职责 | 已满足（离线口径）：10 步大体具备；插槽化装配、placement 规则校验与每块成本缓存已落地（Ctx-P2）；注册规则绑定/校验已落地（Ctx-P3）；原文索引与确定性压缩阶梯（extractive→snip→collapse→排除）已落地（Ctx-P5，`context/builder.py:990-1403`、`context/index.py`），资源消耗只依赖块数+actions+excluded 的既有量；Ctx-P6 增加只读 `observation_sink`（默认 None、零开销、不改字节形状）；Ctx-P7 以 context-v2 全量执行验证装配确定性（未改 Builder 语义） | Ctx-P2/P3/P5/P6/P7 | 保持无外部副作用、不确认 Mailbox |
| §11.2 L1 Snip | 已满足：`snip-v1` 占位符保留 role/source/trust/tool 身份与原文 digest，原文仅经 `ContextOriginalIndex` 引用（Ctx-P5，`context/index.py:26-64`）；占位后只缩小、不单独破坏工具配对（Ctx-P5 测试 `test_snip_history_keeps_protocol_identity_and_excludes_remainder`，P7 复核 N4 更正测试名） | Ctx-P5（已完成） | 占位符不携带原文正文 |
| §11.3 L2 Microcompact | 已满足：`DeterministicCompactor` extractive-v1 保持既有就地压缩；Ctx-P5 将命中记录升级为结构化动作（level/policy_version/refs/chars_before/after）写入 `build_metadata["compaction"]`，仍不进 hash；L2 不隐藏正文，故不作为 §17.9 的原文引用来源 | Ctx-P5（已完成） | 既有 `truncation_actions` 字符串语义保持不变 |
| §11.4 L3 Context Collapse | 已满足：`collapse-v1` 将同源多个未装下组件折叠为单个 SEMI_STATIC 摘要块（覆盖范围+refs+原文规模+digest），折叠产物不作为再次折叠来源（chain depth ≤1），失败时回退破坏性排除（Ctx-P5，`context/builder.py:1241-1316`） | Ctx-P5（已完成） | 折叠块为确定性 excerpt，无 LLM 摘要；不删原文 |
| §11.5 L4 Autocompact | 已满足 | 复用 ADR-0027/0028/0032 | 摘要不获得更高指令权威；独立 Usage |
| §11.6 策略升级 | 已满足：四态压力映射不变（ok / deterministic_compaction_available / llm_summary_required / uncontainable）；确定性阶梯为既有 L2 extractive → L1 snip → L3 collapse → 破坏性排除，达标即停；pinned 块/指令/工具定义不参与压缩（Ctx-P5） | Ctx-P5（已完成） | 每级动作与索引可审计，成本只依赖既有量 |
| §12.1 原文索引 | 已满足：新增只读 DTO `ContextOriginalIndex`/`ContextOriginalIndexEntry`（覆盖范围、策略/版本、chain_depth、原文规模、可选 artifact_ref，不存正文），从本轮被 snip/collapse 的块推导并写入 `build_metadata["compaction"]`；L4 的 `covered_entry_refs` 保留（Ctx-P5，`contracts/context_index.py`、`context/index.py`） | Ctx-P5（已完成） | 索引不参与 hash，避免改变非溢出快照字节形状 |
| §12.2/12.3 Search / Expand | 已满足：L1/L3 产物经 `snip-v1:`/`collapse:` ref 命名空间，复用既有 `session.conversation.search/expand` 与 `tool_result.read` 回读原文，权限逐次复验；不可恢复显式返回 `source_not_found`/None（Ctx-P5，`security/test_context_compaction_retrieval.py`） | Ctx-P5（已完成） | 不建独立检索库；跨会话/无 scope 一律拒绝 |
| §12.4 实现边界 | 已满足 | 复用 | 复用 Session History Reader / Journal / Artifact，不建独立检索库 |
| §13.1 默认缓存策略 | 部分满足：Ctx-P4 已把静态单串拆为稳定指令组件，并把 budget/continuation/controller notes/检索通知移出静态区（动态控制块）；Ctx-P7 起 context-v2 报告分列 `prefix_diagnostic_calls=24`（本地前缀分析）与 `provider_cache_hit_*`（离线恒 null）；真实 Provider 缓存命中仍 NOT RUN | Ctx-P4（已完成）/ Ctx-P7（证据边界） | 工具 Schema 顺序确定；不重复注入；前缀变化收益需实测 |
| §13.2 供应商适配 | 部分满足：Adapter 已做协议渲染/Usage 解析与多前导 SYSTEM 合并（Ctx-P4，`harness_adapters/model/chat_completions.py:828-848`）；缓存配置与请求指纹有限 | Ctx-P4（已完成）/ Ctx-P7（NOT RUN） | Core 不硬编码供应商缓存协议 |
| §13.3 缓存与压缩权衡 | 部分满足：C5 已有 usage 观测；Ctx-P7 报告明确本地前缀诊断不得作为真实缓存命中证据（provider 缓存字段恒 null）；真实缓存命中 NOT RUN | Ctx-P7（证据边界 + NOT RUN） | 本地前缀分析不作真实命中证据 |
| §14 持久化与恢复 | 已满足（本批口径）：Journal/Checkpoint 恢复；Snapshot 正文不落库、不新增持久化字段（Ctx-P6 边界核对）；可重建最小事实（`model.started` 的 ref/hash/manifest/budget/compaction_count、`context.compaction.*`、recovery 事件、工具事实）足以重建引用级上下文；恢复不重复注入已提交内容由 3 个扩展测试覆盖（Ctx-P6）；保留 ADR-0033 per-call 贡献语义 | Ctx-P4/P6（已完成） | 见已知事项 3/17 |
| §15.1/15.2 Before / After 视图 | 已满足（引用级，本批口径）：`ContextTrace`/`ContextCallTrace` 只读 DTO + `context/trace.py::rebuild_context_trace` 纯函数从已提交事件重建；块级正文需重建白名单，Inspector 不做无验证重建（Ctx-P6）；Ctx-P7 复核记录 N2/N3：组件级视图、`unavailable_reason` 与来源生命周期映射未实现（Inspector 后续批次），首调用原因仍留后续 | Ctx-P6（已完成）/ Ctx-P7（复核记录） | 引用级视图；块级需重建白名单 |
| §15.3 变化类型（8 类） | 已满足：Added/Removed/Modified/Moved/Unchanged/Compressed/Restored/Superseded 在引用级由相邻调用状态与压缩事件判定（`context/trace.py`，测试 `test_context_management_v1_trace.py`）；Ctx-P7 复核 N1/N4 勘误见已知事项 20 | Ctx-P6（已完成）/ Ctx-P7（勘误记录） | 判定基于 manifest 字段 + `fragment_versions` + order + 压缩元数据，不含正文 |
| §15.4 Inspector 边界 | 部分满足：ADR-0035 只读；Ctx-P6 提供已提交事实的只读观测锚点与 `ContextObservation`/`ContextTrace` DTO 作为唯一来源；Ctx-P7 起生产 Host 可装配观测者（N5 闭环），Inspector 前端/API 未消费 | Ctx-P6（已完成）/ Ctx-P7（Host 装配）/ 后续 Inspector | UI 改造后置，不在本次 |
| §16 Benchmark 与验收 | 已满足（离线验收口径）：context-v1 11 场景保留为历史基线；context-v2 12 场景/14 样本 offline full profile 全 PASS（`context-v2/1.0.0`，基线 `a680…`，compare compatible/无回归）；§16 矩阵按任务书 15 条逐条给出，10 条 COVERED、5 条 NOT COVERED offline 均附既有替代证据（本地前缀证据边界另见报告 §5.2/§7）；真实 Provider/付费运行 NOT RUN | Ctx-P7（已完成） | 矩阵与证据见 [`v2 Benchmark 报告`](../reports/Context-Management-Contract-v2-Benchmark.md) §4；context-v1 基线保留且声明不可比 |
| §17 架构不变量 | 已满足（§17.9 见下行） | 复用 | 见 `ARCHITECTURE.md` §4 与 ADR-0001 |
| §17.9 有损压缩可追溯 | 已满足：L1 snip 与 L3 collapse 均携带 original_refs + 原文 digest + 原文规模并经 `ContextOriginalIndex` 可追溯；L2 extractive 不隐藏正文（仅就地压缩）故不要求原文引用；审计确认对 extractive 压缩不成立的表述已在契约与 ADR 中修正（Ctx-P5） | Ctx-P5（已完成） | 索引只进 build_metadata，不新增 Journal payload |
| §18 实施原则 | 已满足：本次按“先契约→审计→施工计划→分批”执行 | 本次 | 不新建独立 DB/Service/注册内核 |

**接受时的已知事项（ADR-0038 记录）**

1. **保留 ADR-0033 per-call 贡献语义**：§14“恢复不得因重跑 Hook 重复注入”适用于已提交事实（基线、摘要、工具事实）；per-call 贡献属于检索而非事实提交，恢复时按当前 Run 重新检索但不得重复注入同一 `source.ref_id`。Ctx-P3 已落实：内核只绑定实际 accepted 的来源，ref 冲突先赢且后来者不二次绑定（`lifecycle/kernel.py:1053-1091`，`test_source_dropped_by_a_ref_conflict_is_not_bound`）。
2. **hash policy**：Ctx-P1 不得改变任何既有 hash/序列化输出；Ctx-P2 已升 `context-input-v6` 并一次性更新 golden fixture 与 hash 断言（旧 v2/v4/v5 口径合并为 v6，见 [`Ctx-P2 报告`](../reports/Context-Management-Contract-Ctx-P2.md) §3.2）；后续批次若再改 hash 语义需再次统一升级。Ctx-P4 未改变 hash 口径（仍 v6）；指令 ref/content 变化会改变 Snapshot 内容哈希，但 `vertical_slice.json` 不含 instruction 块故形状不变，Acceptance 断言维持 v6。
3. **门禁可信度**：`docs/reviews/workspace-review-2026-12-07/SUMMARY.md` 的 B09-2（cache 回归门禁恒真）与 B10-1（CI `--suite full` 目录不一致）修复前，批次 PASS 只代表当前门禁口径通过，不自动作为契约达标证据。
4. **`ContextBuildRequest` 保留**：当前无调用方，Ctx-P1 标注为保留契约。Ctx-P3 裁决：维持保留，Build 生产路径统一经 `ContextBuilder.build`（贡献规则走 `source_rules`），`ContextBuildRequest` 待 Ctx-P4/P6 组件化与持久化时再评估接线，不删除。
5. **真实运行证据**：真实 Provider 缓存命中、真实 SSE、长程付费运行、前端 Inspector 消费沿用 C1–C5 与 Benchmark 报告的 NOT RUN 口径，不得宣称已完成。
6. **验收批次**：Ctx-P1…Ctx-P7 各自独立验收并写 `docs/reports/Context-Management-Contract-<batch>.md`；契约接受不构成 §16 验收完成的证据。
7. **跨重启 lifecycle registry digest 不一致的失败码（Ctx-P3 复核 N4 裁决，2026-12-09）**：统一走 `invalid_context_sources`（fail-closed、Run FAILED、无静默复用），不复用 `context_baseline_changed`（该码保留给工具定义/历史顺序基线）；task 清单中“应走 `context_baseline_changed`”的预期作废。
8. **Ctx-P3 复核 N5 覆盖缺口（留 Ctx-P6/P7）**：恢复 tamper 仅 helper 级、缺 Journal 篡改跨重启 E2E；`build_host(contributor_rules)` 缺 Host→Run 端到端用例；同一进程内动态修改已冻结 registry 不支持（设计约束）。
9. **Ctx-P3 复核 N1–N3 文档修正**：P3 报告 §4 #2/#3 计数、§1 文档引用已按实测修正；计划 §5 已加注实现取舍（D1/D2）；复核报告条目见 19.1。
10. **Ctx-P4 设计裁决 D1（C05b 终局通知压缩，基准数据未改）**：`RUNTIME_CONTROL` 控制块按普通消息计入 token 估算（与 Provider 实际收到的消息一致，且保留既有裁剪优先级/预算判定算法）。P4 拆分控制信息新增 per-message 估算开销，`context-v1` C05b 第二次调用 allowed=780、原通知 required=835 → 容量失败；复核裁决 B1 为**不改数据集**（`backend/evals/harness/datasets/context-v1.json` 保持 HEAD 的 `max_input_tokens=900`，title 既有“600/180”不动），仅将“最后模型调用”终局分支的 run-budget 控制消息渲染为单行 44B 文本（`Run budget: last call; answer now, no tools.`）；实测 required=778 ≤ 780，断言未削弱、未升 hash 版本、`backend/evals/harness/baselines/context-v1/` 未重建基线（保留为历史参照），详见 P4 报告「设计裁决落地说明」。
11. **Ctx-P4 设计裁决 D2（RUNTIME_CONTROL trust）**：契约 §4 只要求“动态控制信息”；实现将控制块 trust 固定为 `trusted_instruction`、role 固定 SYSTEM、`SourceKind.RUNTIME_CONTROL`（模型内容无法伪造），并以 `control:*` ref 与静态 instruction 区分。该选择属过渡期协议映射裁决，真实 Provider 中途 system 更新的兼容与缓存影响 NOT RUN，留 Ctx-P7。
12. **Ctx-P4 设计裁决 D3（基线记录范围）**：仅主模型调用的 `ModelStarted` manifest 写 `baseline_version`/`baseline_change_reason`；摘要/复核等 Runtime 内部 builder 不写，避免内部调用污染 Run 基线；恢复路径旧版本无 baseline 字段不误判，变化缺原因 fail-closed。
13. **Ctx-P4 已知未验证项**：真实 Provider 对多前导 SYSTEM 合并、中途 SYSTEM 更新与缓存的接受度 NOT RUN；InstructionComponent 尚无 schema 演进用例（P6/P7 按需补）；`context-input-v6` 下 P4 前的 Snapshot 黄金记录（非 fixture）需按新 ref 重新生成，未写入本仓库。
14. **Ctx-P5 设计裁决 D1（压缩阶梯位置与 L2 先行）**：契约 §11.6 的“L1→L2→L3”按主题理解为确定性压缩阶梯；实现保持既有 extractive L2 先行（内容未隐藏时优先原地压缩），仅在 L2 后仍溢出时进入 L1 snip→L3 collapse→破坏性排除，避免改变既有裁剪优先级与预算判定结果。非溢出 Snapshot 的 refs/内容/hash（`context-input-v6`）与字节形状不变，`vertical_slice.json` 黄金值与 `context-v1` dataset/baselines 均未修改（Ctx-P5 报告 §4/§6）。
15. **Ctx-P5 设计裁决 D2（索引与元数据边界）**：`ContextOriginalIndex` 与压缩结构化动作写入 `ContextSnapshot.build_metadata["compaction"]`（JSON-safe），不进入 `hash_inputs`、不新增/修改 Journal event payload 或 ADR-0026 事件白名单、不新增持久化字段；既有 extractive summary 的 `COMPACTED` 事件继续作为唯一压缩事件通道（P6 再做结构化事件）。
16. **Ctx-P5 已知边界（N-b/N-c/N-d）**：08 复核 N-b（原文索引/链深≤1）已在本批实现；N-c（SUPERSEDE/REMOVE 的投影引擎语义）在 Ctx-P7 仅**记录语义与索引口径（不改引擎）**，投影引擎化留后续投影/Inspector 批次（见已知事项 21）；工具结果跨轮 L3 折叠在边界不安全（不得单独折叠 assistant tool call 或 result 一侧），故只对 history/memory/fragments 折叠，工具结果保持既有就地 extractive 压缩；真实 Provider/缓存与长程付费运行仍 NOT RUN。
17. **Ctx-P6 设计裁决（持久化边界与只读观测通道）**：①Journal 已记录可重建所需最小事实（`model.started` 的 snapshot ref/hash、`context_source_versions`、`context_budget`、`compaction_count`；`context.compaction.*`；`run.recovering`/`run.resumed`；工具事实），Snapshot 正文不落库；本批不新增持久化字段、不改 Journal event payload/ADR-0026 白名单。②Before/After 以引用级只读 DTO 表达（`ContextTrace`/`ContextCallTrace`/`ContextChange`），由 `context/trace.py::rebuild_context_trace` 纯函数从已提交事件重建，不调用生产 Builder、不重建正文，避免 Inspector 视图冒充真实模型输入。③5 个只读观测锚点复用 lifecycle 注册内核（新增 `ExtensionPoint` 观测型成员 + `observe_context`），观测失败/超时只进诊断、不影响 Run；`CancelledError` 照常传播；无注册时零开销且不改变 Snapshot 字节形状（`context-input-v6` 不升版、`vertical_slice.json`/`context-v1` dataset/baselines 未改）。④压缩观测覆盖确定性压缩（Builder 压力路径 sink）与 LLM 摘要压缩（摘要路径 `summary:` operation id）两条路径。⑤`SUPERSEDE/REMOVE` 投影引擎语义与 durable Hook 诊断审计存储不在本批（留 Ctx-P7 与后续 Trace/Inspector 批次）。
18. **Ctx-P6 已知边界与未验证项**：Inspector 前端/API 未消费（ADR-0035 不变）；Hook 诊断仍为内存 ring，未 durable 落盘；摘要子调用的 `context.projection.after` 未发出（摘要请求不经过主投影管线，属设计边界）；真实 Provider/缓存/长程付费运行 NOT RUN；Ctx-P3 复核 N5 的 Journal 篡改跨重启 E2E 与 `build_host(contributor_rules)` Host→Run E2E 仍在 P7 覆盖清单。
19. **Ctx-P6 复核 N5（生产 Host 观测注册路径，Ctx-P7 已闭环）**：`build_host`/`build_approval_lifecycle` 增加 `context_observers` 参数（`harness_host/composition.py:244,402`），按 5 个锚点为每个 observer 注册独立 extension（`extension_id=f"{observer_id}:{point.value}"`，:361；id 透传 :423）；Host→Run E2E `tests/harness/integration/test_core_v2_context_observation.py`（4 tests）证明真实 Run 观测、observer 失败隔离、无效 observer fail-closed 与 Host 重建不重放旧观测。P6 报告 §2.3/D9 关于 `composition.py` 装配观测通道的表述勘误记录于已知事项 20 与 P7 报告 §8。
20. **Ctx-P6 复核 N1–N4/N6（报告表述勘误）**：`ContextStateEntry` 实际字段为 key/value/source_kind/role/token_estimate（无 source_id/ref_id/order/压缩状态，且重建器未使用该类）；重建判定为 manifest 字段 + `fragment_versions` 级（非“source_id+引用键”）；`ContextTrace` 无 `unavailable_reason`（畸形 `model.started` 静默跳过，首调用原因留 P7）；`ContextObservation` 无 `from_dict`（只读输出 DTO）；`test_real_model_path_emits_all_five_anchors` 实断言 3 个基础锚点。勘误见 P6 报告 §8。
21. **Ctx-P7 验收口径与未验证项（context-v2 benchmark）**：①验收使用 `context-v2` suite（12 场景 D01–D12、repeat 展开 14 样本、`mode=fake` 离线、`assembly=host.control_api`），基线 `3f2b4f472dabb9b82ab900b0a76c2359404cd8a0eb819c7b3934483c0ccb8dde` 为内容寻址产物；context-v1 dataset/baselines/suite 未修改，v1 基线保留为历史参照且**声明不可与 v2 结果直接比较**。②§16 矩阵 15 行覆盖项（另 2 条证据边界项；任务书按 14 条清单提示，矩阵实际 15 行 + 2 边界项 = 契约 17 条 bullet 全覆盖）：10 条 COVERED（固定多轮/Agent 工具/静态半静态注入/动态尾部/Mailbox 离线投影/去重/Microcompact/权限撤销/Usage 分列（fake）/基线保留与可比较）；5 条 NOT COVERED offline（Snip、Collapse、Autocompact、Search/Expand 恢复、暂停重试崩溃恢复）均以既有 P5/P6 测试与 recovery-v1 作为替代证据，不作覆盖宣称；“本地稳定前缀分析不得作为真实缓存命中证据”这一证据边界项另在报告 §5.2/§7 记录（`provider_cache_hit_*` 为 null）；真实 Provider Usage/缓存/SSE/长程付费运行 NOT RUN。③`backend/benchmark/baselines.py:47` 默认基线根仍为历史 `context-v1` 目录；v2 发布/比较命令**必须显式** `--baselines-root evals/harness/baselines/context-v2`（本批误写产物已删除、未跟踪）；`baseline_id` 由含 `generated_at`/`source` 的 canonical manifest 计算，属内容寻址但**不保证 run 级可复现**，同配置重发布 id 会变化，比较以 `context compare` 语义为准（11 复核 N6）；`SHA256SUMS`/`result_files` 不含 manifest.json 自身（N7）。④`fixture.mailbox_v1` 为共享 fixture catalog 的**加法项**，v1 数据集未声明故 v1 fixtures 断言按 `catalog - {mailbox_v1}` 等值校验，未弱化 v1 严格性。⑤N6：P6 `test_real_model_path_emits_all_five_anchors` 已按复核要求重命名为 `test_real_model_path_emits_five_anchors_and_compaction_anchors`（重命名后仍断言 3 个基础锚点；5 锚点覆盖由基础+压缩相关测试共同构成，未弱化；11 复核 N3）；新增测试按功能命名（`test_context_v2_benchmark.py`、`test_core_v2_context_observation.py`）。⑥Inspector 前端/API 仍未消费（ADR-0035 只读边界不变）。⑦SUPERSEDE/REMOVE（P6 复核转入项 C）：动态来源按调用重新投影（新快照反映最新来源状态）、安全撤销经 `excluded_sources`/expiry 生效（既有 `tests/harness/security/test_context_revocation.py`）；块级 update-log 执行未实现，本批不改引擎。详见 [`v2 Benchmark 报告`](../reports/Context-Management-Contract-v2-Benchmark.md) §4/§6/§7。

### 19.1 批次状态

| 批次 | 状态（2026-12-10） | 验收证据 |
| --- | --- | --- |
| Ctx-P1 契约类型骨架 | **完成**（实现 + 定向验证 + 独立复核通过；批次门禁在非沙箱终端复跑后 PASS） | [`Ctx-P1 报告`](../reports/Context-Management-Contract-Ctx-P1.md)、[`04-ctx-p1-review.md`](../audits/context-management-contract-2026-12-09/04-ctx-p1-review.md) |
| Ctx-P2 Builder 插槽化 | **完成**（实现 + 15 个插槽/等价/一致性测试 + v6 黄金更新 + 定向回归/ruff/mypy；`check.py --batch Ctx-P2` 全部阶段 PASS，`GATE_EXIT=0`，1865 passed / 4 skipped） | [`Ctx-P2 报告`](../reports/Context-Management-Contract-Ctx-P2.md)、[`05-ctx-p2-review.md`](../audits/context-management-contract-2026-12-09/05-ctx-p2-review.md) |
| Ctx-P3 注册元数据与 Runtime 校验 | **完成**（实现 + 11 个注册/绑定/兼容测试 + 4 个内核绑定测试 + 5 个端到端/恢复测试；定向 ruff/mypy 绿；`check.py --batch Ctx-P3` 11 阶段全 PASS：1885 passed / 4 skipped，GATE_EXIT=0；独立复核 PASS） | [`Ctx-P3 报告`](../reports/Context-Management-Contract-Ctx-P3.md)、[`06-ctx-p3-review.md`](../audits/context-management-contract-2026-12-09/06-ctx-p3-review.md) |
| Ctx-P4 System Prompt 组件化与基线版本 | **完成**（实现 + 14 个指令组件/控制块测试 + 7 个基线 manifest 测试 + 2 个 Adapter 合并测试 + 1 个 Profile 组件端到端测试 + 1 个终局通知压缩测试 + 既有测试扩展；定向 ruff/format/mypy 绿；`check.py --batch Ctx-P4` 11 阶段全 PASS：1910 passed / 4 skipped，`GATE_EXIT=0`；返工后独立复核 PASS） | [`Ctx-P4 报告`](../reports/Context-Management-Contract-Ctx-P4.md)、[`08-ctx-p4-fix-review.md`](../audits/context-management-contract-2026-12-09/08-ctx-p4-fix-review.md) |
| Ctx-P5 L1/L2/L3 与压缩索引 | **完成**（实现 + 原文索引 DTO/推导 + L1 snip/L3 collapse/破坏性回退 + 2 个新测试文件与 3 个既有文件扩展 + 隐私/回读安全用例；非溢出 hash 与字节形状不变、dataset/baselines 未改；定向 ruff/format/mypy 绿；`check.py --batch Ctx-P5` 11 阶段全 PASS：1941 passed / 4 skipped，`GATE_EXIT=0`；独立复核 PASS） | [`Ctx-P5 报告`](../reports/Context-Management-Contract-Ctx-P5.md)、[`09-ctx-p5-review.md`](../audits/context-management-contract-2026-12-09/09-ctx-p5-review.md) |
| Ctx-P6 持久化与观测 | **完成**（实现 4 个工作包：持久化边界核对未新增字段、`ContextTrace` 只读 DTO + `rebuild_context_trace` 纯函数重建器与 8 类变化、5 个只读观测锚点双路径接入 + 失败隔离/取消传播/无注册零开销、3 个既有恢复测试扩展证明不重复注入；定向 ruff/format/mypy 绿；`check.py --batch Ctx-P6` 11 阶段全 PASS：1965 passed / 4 skipped，`GATE_EXIT=0`；独立复核 PASS，1965 passed / 4 skipped） | [`Ctx-P6 报告`](../reports/Context-Management-Contract-Ctx-P6.md)、[`10-ctx-p6-review.md`](../audits/context-management-contract-2026-12-09/10-ctx-p6-review.md) |
| Ctx-P7 context-v2 验收 | **完成**（Ctx-P7：context-v2 数据集/suite/内容寻址基线 `a680…`、benchmark 最小扩展（dataset/spec/runner 断言）、N5 生产 Host 观测装配 + Host→Run E2E、§16 15 条矩阵与文档同步；定向 38 passed；全量 `check.py --batch Ctx-P7` 11 阶段全 PASS：1974 passed / 4 skipped（208.32s），`GATE_EXIT=0`；报告 §9 收口核对含契约 §19 状态覆盖 / 未 commit 工作树清单；真实 Provider/付费运行 NOT RUN） | [`v2 Benchmark 报告`](../reports/Context-Management-Contract-v2-Benchmark.md)、数据 `evals/harness/datasets/context-v2.json`、套件 `evals/harness/suites/context-v2/suite.json`、基线 `evals/harness/baselines/context-v2/3f2b4f472dabb9b82ab900b0a76c2359404cd8a0eb819c7b3934483c0ccb8dde/`、[`11-ctx-p7-review.md`](../audits/context-management-contract-2026-12-09/11-ctx-p7-review.md)（独立复核 PASS） |

接受时基线门禁（HEAD `bde3333`，非沙箱终端）：`uv run --locked python scripts/check.py --batch Batch16` → 全部阶段 PASS、`GATE_EXIT=0`、1850 passed / 4 skipped；证据见 [`Context-Management-Contract-Acceptance.md`](../reports/Context-Management-Contract-Acceptance.md) §4。

## 20. CCO-R1 修订（2026-12-13，ADR-0047）

本节收敛 CCO-P5/ADR-0044 中被取代的语义，并声明 R1 的共享边界。实现细节见
[ADR-0047](../../docs/adr/ADR-0047-context-timeline-revisions-and-projection-trust.md)
与 `docs/reports/Context-Cache-Optimization-CCO-R1.md`。

1. **Memory 独立读取不跨调用复用。** 每次需要独立读取的主模型调用按作用域重读；
   读取失败不沿用旧结果；结果以 `(source_ref, fact_id, content_version)` 合成
   Run 内时间线 revisions，到期/移除/更新继续以 `memory_source_*` 警告标记，
   更新与移除产生新的 revision，不是静默复用。
2. **接受事实时间线以 revisions 表述。** `ContextSourceRemoval` 由维护方标记
   removed；`ContextTimelineRevision.sequence` 从 1 连续递增；`apply_timeline_revision`
   按 fact identity 应用，重复、回退或与既有事实冲突的 revision 一律拒绝
   （`context_timeline_append_only`）。既有事实更新保留原位置，不移动已发送前缀。
3. **Journal 旁路证据不改变事件主结构。** `context_source_versions` 顶层键继续是
   完整的来源清单；时间线证据只写入旁路键 `context_timeline_revision`、`context_timeline_revision_count` 与格式键 `context_versions_format`（`full-v1`/`delta-v1`/`revision-v1`，必要时 `accepted_fact_count`/`accepted_fact_delta`），不改 `accepted_facts` 顶层结构。上限为 `MAX_EVENT_PAYLOAD_BYTES=32768` 字节；无法无损记录时在派发前受控失败，不省略证据、不截断。恢复重放 revisions，而不是比较上一版本摘要来推断事实是否被接受。
4. **压缩复用只重证可选项。** 复用块必须经自身策略重算证明（同一策略重算、与当前
   原文一致，且至多一跳可重证）；必需引用、当前输入、完整工具关系与最近轮次不得
   被更低级的摘要替换；工具结果 microcompact 逐次重算；carried collapse 只在预算
   内且覆盖 refs 全部已知时采用；无法证明的旧块退回原文渲染。
5. **历史/投影的信任与发布。** Builder 与 Runtime 不把 Session 原投影或上一清单
   投影回填到当前输入：Profile 裁剪或预算排除的投影被丢弃并写
   `history_projection_trimmed`；应用层只在成功且被采用的 Run 之后发布投影
   （`RunStatus.SUCCEEDED`，`MODEL_STARTED`/`COMMITTED` 已对齐，CAS
   `base_projection_version`），失败、等待、中断或投影未被采用时不发布。
6. **预算与工具窗口。** 默认工具窗口（`MIN_TOOL_ATTEMPTS_WINDOW`）为必需保留区，
   预算/裁剪不得让工具回合从中间断开；历史对照数据不因该修订重写。
7. **不变项。** `context-input-v8` 计算输入与 `ContextSnapshot` 字节形状不变；
   wire 请求形状与既有 Journal 字段不新增结构；真实 Provider 缓存命中、成本与首
   token 延迟仍以 wire 证据为准，本地稳定前缀分析不作为命中证据。

## 21. CCO-R1.1 修订（2026-12-14，ADR-0047）

本节收尾独立复审发现的实现/验证缺口，不改变 `context-input-v8` 载荷与线协议：

1. **携带块与当前轮次统一排序（A）。** 选择顺序为“新→旧轮次”：每轮先试本次原文
   （最新 user/assistant 轮最优先），其次是该轮可重证的携带表示，最后是整轮折叠；
   旧携带块不得先占预算而挤掉最新轮。被带到下一轮次的轮次重新生成 index/structure
   证据；折叠覆盖轮在窗口可容纳时回退逐轮并记 `reuse_quality_regression`，候选表示
   质量不得低于同窗口无前序对照（原文 > 摘要 > 占位符/折叠覆盖）。
2. **投影丢弃与发布证据（B）。** Profile 裁剪或 Builder 预算未覆盖全部 `served_refs`
   时均丢弃 `history_projection` 并写 `history_projection_trimmed`，构建元数据/Journal
   保持“未服务完整投影”事实；Memory/指令裁剪不得使纯历史投影失效。发布严格在助手
   消息提交成功之后；提交失败、中断、等待、取消与未成功 Run 不发布，迟到写只警告。
3. **Journal 格式与恢复严格性（C）。** `context_source_versions` 旁路格式键
   `full-v1`/`delta-v1`/`revision-v1`；无格式旧事件只接受可自描述旧形态（完整清单、
   带计数追加增量、带计数紧凑修订），缺失字段不推断为可信旧版。恢复校验格式自洽、
   revision 连续且计数一致、增量累积事实数、同身份同版本摘要变化拒绝、被移除身份
   不得重现；32768 字节事件预算无法无损记录时在派发前受控失败。公开 `resume` 中断
   再继续测试为强制证据。

## 22. 2026-12-15 修复轮（独立复核实证后的收敛）

本节优先于前文与 CCO-P3/P5 相冲突的表述。三项 P0 修复：① `SessionHistoryProjection.with_entries()` 保留 summary 绑定并显式 `journal_compact=true`，完整投影仍校验摘要首项，journal-compact 投影禁止被 Builder 采用；② Builder 将本次预算排除但来源仍有效的既有事实保留于 `accepted_facts`（无可见块也不写删除墓碑），后续预算允许时原位重现，只有权威来源撤销/删除/失效才撤回；③ 恢复跳过所有 `call_kind=summarization` 的 `model.started`；摘要完成时持久化 `context_summary_completed_model_calls`，resume 在回放后按该值恢复主动摘要 anti-thrash 基线（旧 checkpoint 回退当前计数），避免刚完成即重复摘要或多次恢复向后重置；Trace 跳过摘要调用的清单差异，避免误报 history_projection 撤销/再建立；accept 与 commit 间极窄中断按未知结果受控失败，不宣称无损恢复。其余修复：Builder 校验投影 served 顺序，Session 层以 Transcript `source_version`/`content_digest` 校验 entry；投影发布取最后一个非摘要主模型已提交快照，派生投影保存/解析/校验异常仅告警不改变已提交回答；合法长 ref 的 snip `compressed_ref` 使用确定性摘要别名（<=128），`original_refs` 保持完整；L2 `rewrote_existing` 计入先前 lossy 块被再次 L2 压缩等真实重写（必需引用/宽窗口还原 raw 不计入）；Trace 输出 accepted facts/timeline revision/history_projection 结构化差异。P3 仅为已验证前缀的 entry projection 绑定增量复用，消息/摘要/索引仍重建，不声称跨 Run 压缩收益或 Provider 性能提升；真实质量、费用、延迟、其他 Provider 与默认上线收益仍 NOT RUN。

## 23. 2026-12-16 二次修复轮（跨调用、跨摘要与恢复一致性）

本节优先于前文与其冲突的表述。① **读取器截断**：Runtime 独立 MemoryReader 返回 `truncated=true` 时，本次未出现的既有 Memory 身份不得推断为撤销；Runtime 仍保留其 `accepted_facts` 身份/版本/摘要，但通过 Builder `withheld_facts` 保证未重新确认的旧正文不渲染为可见块、不进入注入候选。后续完整读取重新确认则按原位置重现；记录显式非 ACTIVE/过期，或完整读取确认缺失，才写 `memory_source_removed`/墓碑；已撤回身份重现仍拒绝。② **多摘要来源继承**：再摘要的 `entry_refs` 必须是此前有效摘要已覆盖原始 entry 与新摘要原始 entry 的并集（按 Transcript 顺序），`source_version` 对完整原始覆盖集合、按模型可见 `history_content`（含引用/Rich/GenUI 投影）计算；Application 的摘要当前性校验使用同一口径，raw `_entries_version` 只供搜索索引缓存；`SessionProjection.summary_coverage` 暴露当前有效摘要覆盖的原始消息供同 Run/后续 Run 继承。修改先前摘要覆盖的原文必须使后续摘要失效，旧原文不得在有效摘要之下重新注入。③ **摘要保存与恢复**：Service 在摘要完成事件/检查点提交后立即通过 `summary_sink` 幂等保存派生摘要到 Transcript（失败仅告警，Run 总结时仍可重试）。Resume 时必须核对 `summary:{session_id}:{summary_version}` 已出现在应用提供的历史中；存在则最终模型请求必须实际包含当前摘要，且保存的覆盖范围与版本一致；`context_summary_status=completed` 而应用摘要缺失时，无论是否提供 `summary_request`，均以 `context_summary_persistence_missing` 受控失败，不得以原始历史静默继续。④ **投影校验/存储**：`validate_projection_against_entries` 预建位置映射（O(n)）并保留顺序与无摘要全覆盖检查；InMemory 与 SQLite Transcript 的保存及读取直接拒绝 `journal_compact` 投影，紧凑形态只用于 Journal 版本绑定。真实 Provider 调用、费用/延迟与长期质量仍 NOT RUN。

## 24. 2026-12-16 三次修复轮（中断恢复与 Session 级一致性）

本节优先于前文与其冲突的表述。① **Memory 基线恢复**：Runtime `_restore_context_baseline` 在每个 Run 对象首次恢复时，从已提交 `accepted_facts` 的 `SourceKind.MEMORY` 身份重建 `baseline_memory_versions` 的键集合；读取器本地数值版本不在已提交事实中，使用哨兵 `0`（合法 `MemoryRecord.version>=1`）表示身份已知而版本待完整读取，后续调用保留实际 MemoryReader 返回的版本，不重复重置。截断页缺少既有 Memory 不再视为撤销；`withheld_facts` 保留指向但旧正文不进入 Snapshot；显式非 ACTIVE/过期记录或完整读取确认缺失仍按真实撤回写入墓碑并阻止旧事实重现。② **Session 级摘要版本**：Application `SessionProjection.persisted_summary` 暴露 Transcript 最新已持久化摘要的 `ContextSummaryBinding`（version/source_version/entry_refs/model_call_id/digest；即使摘要已 stale 仍提供最新版本来保证单调）。Runtime 主动摘要版本 = `max(1, loop.context_summary_version+1, persisted.version+1)`；不同 Run 不得重用同一 `summary:<session_id>:<version>`。③ **恢复身份与内容校验**：Application 摘要 JSON 信封包含 `version`、`text`、`covered_entry_refs`、`source_version`、`model_call_id`、`digest`；Service 传入最新 binding。Runtime 对 `context_summary_status=completed` 的 resume 同时核对：checkpoint Loop 的 version/source_version/entry_refs/model_call_id/summary_digest；Application binding 全部字段；当前历史中唯一 `summary:<session_id>:<version>` 消息的 role/trust/内嵌字段以及 `digest_json(text)`。任一缺失或不一致（旧摘要占同 ref、正文被篡改、调用身份/覆盖/版本/来源版本不匹配）均返回 `FAILED` / `context_summary_persistence_missing`；旧版纯文本信封仅在直接 Runtime 调用同时提供完整 binding 且正文 digest 一致时兼容。真实 Provider、费用、长期质量仍 NOT RUN。
