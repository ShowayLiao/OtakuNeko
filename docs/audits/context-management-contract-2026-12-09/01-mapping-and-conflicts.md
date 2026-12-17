# 审计 A：Context Management Contract v1 与现有规范/ADR 映射及冲突

- 审计对象：`docs/contracts/context-management-v1.md`（799 行，§1–§19）
- 基准：`ARCHITECTURE.md`、`CONTRACTS.md`、`docs/adr/ADR-0001.md`
- 审计日期：2026-12-09
- 结论摘要：契约目标与既有架构方向一致，但 §2/§3/§4/§6/§8/§9/§11/§12/§14/§15 存在实现级缺口；且该文件当前头部自述“Accepted”并引用了不存在的 ADR-0038/审计报告/施工计划，**在治理上不能按 Accepted 处理**。建议 ADR-0038 以“目标契约接受 + 分批判验收”的方式落库，并先修 §0 所列治理项。

---

## 0. 审计范围与方法

### 0.1 已读文件

| 类别 | 文件（绝对/仓库相对路径见正文引用） |
|---|---|
| 审计对象 | `docs/contracts/context-management-v1.md` 全文（§1–§19，799 行） |
| 架构 | `ARCHITECTURE.md` §4 不可违反的架构规则（行 523–534）、§5 标准执行链（536–554）、§6 Context/Memory 边界（555–700） |
| 契约 | `CONTRACTS.md` §1.9（221–223）、§2 Context Protocol（225–263）、§3.1 MemoryReader（267–282）、§7.12 W9（451–468）、§7.13 W10（469–479）、§8.4（522–532）、§8.5（534–540）、§8.6（542–546）、§8.7（548–557）、§8.8（559–565）、附录 A.8（673 起） |
| ADR | ADR-0001、ADR-0025、ADR-0026、ADR-0027、ADR-0028、ADR-0030、ADR-0031、ADR-0032、ADR-0033、ADR-0035、ADR-0019（由 ADR-0033 引用回溯） |
| 报告 | `docs/reports/context-compression-C1-C5-final.md`、`docs/reports/Context-Engineering-Benchmark.md`、`docs/reports/Context-Engineering-Benchmark-P0-Audit.md`（经 benchmark 报告转引）、`docs/reports/context-compression-architecture-audit.md`（标题级） |
| 契约（其他） | `docs/contracts/harness-lifecycle-extensions-v1.md` 全文（92 行）、`docs/contracts/harness-run-inspector-trace-v1.md`（经 ADR-0035 转引） |
| 代码 | `backend/src/harness_core/contracts/context.py`、`backend/src/harness_core/contracts/profile.py`、`backend/src/harness_core/contracts/artifacts.py`、`backend/src/harness_core/context/{builder,compaction,budget,window}.py`、`backend/src/harness_core/runtime/engine.py`、`backend/src/harness_core/ports/context_contributor.py`、`backend/src/harness_core/ports/checkpoint.py`（目录级）、`backend/src/harness_core/lifecycle/{registry,kernel}.py`、`backend/src/harness_core/events/projector.py`、`backend/src/harness_host/run_inspector_contract.py`、`backend/src/harness_host/run_inspector.py`（局部）、`backend/src/harness_host/debug_capture.py`（局部）、`backend/src/harness_adapters/model/chat_completions.py`（局部）、`backend/src/harness_adapters/conversation_search.py`（局部） |

### 0.2 未读 / 未验证（明确声明）

- `ARCHITECTURE.md` 除 §4–§6 之外的章节未逐行读；§4/§6 已读段落见 §1。
- `CONTRACTS.md` 共 753 行，仅读上述章节；§4–§6 Memory/Event 细节、附录 A 其余小节未读。
- 单份报告 `docs/reports/context-compression-C1.md`…`C5.md`、`Harness-Run-Inspector-RI*.md`、`cache-benchmark-*.md`、`Cache-Benchmark-Live-Capture.md` 未逐行读，仅通过 C1–C5 终验、Benchmark 报告与 ADR 转引使用；引用其结论时标注来源为终验报告。
- `frontend/` 代码、`docs/contracts/harness-run-inspector-trace-v1.md` 正文、`backend/evals/harness/**` 执行器源码未读；benchmark 事实来自报告 + 目录/文件存在性验证。
- 未运行任何测试（本次为只读审计），所有“已实现/已满足”判断基于代码静态阅读与既有报告结论，不代表通过验收。
- 未验证真实 Provider 缓存命中、真实 SSE、真实 MCP 大结果等外部事实；这些在 C1–C5 终验与 Benchmark 中即标注 NOT RUN。

### 0.3 方法与约定

- 状态定义：**已满足**＝现有类型/代码/规范已有等价语义；**部分**＝概念存在但缺字段/时机/元数据之一；**缺失**＝无对应类型或机制。
- “契约要求 ≤2 行”为压缩表述，逐字语义以原契约章节为准。
- 引用格式 `file:line`，路径均从仓库根开始；代码为 2026-12-09 工作树状态。

---

## 1. 逐节映射表（§1–§18）

### §1 设计目标

| 契约要求 | 现有实现/规范（file:line） | 状态 | 差异说明 |
|---|---|---|---|
| 稳定前缀 + 组件身份/来源/位置/生命周期 + 统一贡献 + 注入位置声明 + 渐进压缩 + 可恢复 + 全生命周期可观测（`docs/contracts/context-management-v1.md:14-33`） | 稳定前缀：`backend/src/harness_core/runtime/engine.py:6003-6024`（工具定义基线 fail-closed）、`backend/src/harness_core/context/builder.py:550-559`（固定顺序）；快照：`backend/src/harness_core/contracts/context.py:884-898`；贡献：`backend/src/harness_core/ports/context_contributor.py:41-49`；压缩：`backend/src/harness_core/context/compaction.py:85-93` + `ADR-0027/0028` | 部分 | 目标 2/4（组件身份、位置声明）与目标 7（多 Agent 并发）无对应机制；目标 8 只有局部观测。 |

### §2 核心概念

#### §2.1 ContextBlock

| 契约要求 | 现有实现/规范 | 状态 | 差异说明 |
|---|---|---|---|
| 组件须表达稳定身份、语义类型、逻辑区域、注入位置、内容版本、内容指纹、来源、信任、生命周期、更新策略、压缩保留策略；语义身份不因重构建而改变（`docs/contracts/context-management-v1.md:38-56`） | `backend/src/harness_core/contracts/context.py:500`（`ContextBlock`：role/content/trust/source/assistant_tool_calls/tool_call_id/continuation_ref/parts/token_estimate）；身份近似为 `SourceRef(kind,ref_id)` `context.py:83`；`backend/src/harness_core/context/builder.py:42` `INSTRUCTION_REF_ID = "instruction:batch02"` | 缺失（组件元数据） | 无 block_id/内容版本/内容指纹/zone/placement/lifecycle/update policy/compression policy；system 指令块跨 Run 共用常量 ref，无法表达组件身份；内容指纹只在 Snapshot 级 `builder.py:320`。 |

#### §2.2 ContextContribution

| 契约要求 | 现有实现/规范 | 状态 | 差异说明 |
|---|---|---|---|
| 贡献是来源提出的新内容/变更请求，不是最终消息、不直接改 Snapshot；经验证/权限/去重/位置解析后成为 Block 或变更（`context-management-v1.md:58-64`） | `backend/src/harness_core/contracts/context.py:1279` `ContextProviderRequest`、`:1386` `ContextProviderResult`、`:1195` `ContextFragment`；`backend/src/harness_core/ports/context_contributor.py:41-49` | 部分 | 只有“贡献结果（Fragment）+ excluded/warnings）”，无变更请求语义（append/replace/remove）；无位置解析（贡献直接进入 builder 的 memory/fragment 槽 `builder.py:541-542`）。 |

#### §2.3 ContextContributionRegistry

| 契约要求 | 现有实现/规范 | 状态 | 差异说明 |
|---|---|---|---|
| 统一管理来源/注入位置/触发时机/更新权限/执行顺序；不存正文、不调模型（`context-management-v1.md:66-70`） | `backend/src/harness_core/lifecycle/registry.py:115` `ExtensionRegistration`（extension_id/version/point/order/match/timeout_ms/singleton/required/handler）、`:172` `ExtensionRegistry.register/freeze/match`；point 集合 `registry.py:28-36`；Host 静态装配 `backend/src/harness_host/composition.py`（`build_approval_lifecycle` 路径，见 ADR-0033 §6） | 部分 | 已有静态注册 + 顺序 + 限时 + required 语义（可复用），但缺 Placement/Trigger/Lifecycle/Refresh/Update/Authority/Compression 六类元数据；无“来源注册”与 handler 分离；Core 原生来源（memory/session）不入 Registry。 |

#### §2.4 ContextBaseline

| 契约要求 | 现有实现/规范 | 状态 | 差异说明 |
|---|---|---|---|
| 基线＝静态区+半静态区+固定版本引用；实质变更须识别新基线版本及原因（`context-management-v1.md:72-78`） | 近似物：`backend/src/harness_core/contracts/context.py:589` `ContextSourceManifest`（7 个版本字段 + `fragment_versions`）；`engine.py:6017-6024` `baseline_tool_definitions_version`；`engine.py:6653-6654` `baseline_fragment_versions` 差集 → `context_source_removed` warning | 缺失 | 无 `ContextBaseline` 类型/基线版本/变更原因；静态区与半静态区未合并成“基线”，Run 内 baseline 变更只能 fail-closed 或 warning，不能表达“新基线版本”。 |

#### §2.5 ContextProjection

| 契约要求 | 现有实现/规范 | 状态 | 差异说明 |
|---|---|---|---|
| 投影＝原始记录+已接受贡献的有效视图，可选择/排序/过滤/裁剪/折叠/替换；改投影≠删原文（`context-management-v1.md:80-86`） | `backend/src/harness_core/context/builder.py:164` `_ContextPlan`；`:204 build()` / `:273 _assemble()`；`CONTRACTS.md:244-250` 已声明其语义 | 部分 | `_ContextPlan` 是内部计划，不是可查询/可恢复的投影对象；无 before/after；裁剪动作 `context.py:895` 为字符串元组。 |

#### §2.6 ContextSnapshot

| 契约要求 | 现有实现/规范 | 状态 | 差异说明 |
|---|---|---|---|
| 不可变；关联 Model Call/Run/Session、Baseline、Block 顺序、注入与压缩决策、Token 估算、实际请求渲染记录（`context-management-v1.md:88-102`） | `backend/src/harness_core/contracts/context.py:884-898`（snapshot_id/hash/run_id/model_call_id/blocks/tool projections/estimated_input_tokens/reserved_output_tokens/included_refs/excluded_refs/truncation_actions/warnings/build_metadata/source_versions）；构建 `engine.py:6141-6157`；落事件 `backend/src/harness_core/events/projector.py:421-452` | 部分 | 缺 Baseline 引用、类型化注入/压缩决策（`truncation_actions` 为 `tuple[str,...]`、压缩决策散落 `build_metadata`）、实际请求渲染记录（`ModelRequestEvidence` 在 `contracts/models.py:460` 并挂 model 事件，不在 Snapshot）；不可变已满足。 |

### §3 上下文三区域

| 契约要求 | 现有实现/规范 | 状态 | 差异说明 |
|---|---|---|---|
| 逻辑分 Static（base/profile/trust/protocol/工具）、Semi-static（配置/摘要/索引/已提交历史）、Dynamic（用户输入/工具交换/Mailbox/子 Run/记忆等）；§3.4 历史与当前为边界；§3.5 逻辑组织与协议组织分离（`context-management-v1.md:106-186`） | 顺序：`backend/src/harness_core/context/builder.py:550-559`（instruction→选中历史→current→refs→tool→memory→fragments）；工具序列稳定 `engine.py:6003-6024`；Session 摘要/索引来源 `contracts/context.py:60` `SourceKind.SESSION_SUMMARY/SESSION_INDEX` | 缺失（zone 概念） | 无 zone/placement 字段（全 contracts 目录 grep `zone|placement|injection_point` 仅命中 `backend/src/harness_core/contracts/codec.py` 时区匹配）；memory/fragments 被排在 tool 块之后，与“Dynamic 按注入顺序增量追加”只能近似；§3.4 的“Run 结束后按保留策略纳入历史”无机制（应用层 transcript 投影另属外部）。 |

### §4 System Prompt 组件化

| 契约要求 | 现有实现/规范 | 状态 | 差异说明 |
|---|---|---|---|
| 不得在来源层或 Runtime 提前合并为不可区分字符串；组件须有独立来源/稳定身份/版本；由 Adapter 合并；Budget/Continuation/Controller Notes 优先走动态控制信息；系统更新须记录前缀变化（`context-management-v1.md:190-211`） | `backend/src/harness_core/contracts/profile.py:250` `system_instruction: str`；`backend/src/harness_core/context/builder.py:187` `system_instruction: str`、`:42` 常量 ref、`:455-475` 单 SYSTEM 块；`backend/src/harness_core/runtime/engine.py:5928-5932` Profile 覆盖、`:5945-5954` continuation 字符串拼接、`:455-467`（builder）disclaimer/budget/controller notes 拼进字符串；`ADAPTER` 序列化 `backend/src/harness_adapters/model/chat_completions.py:303-347` | 缺失 | 与契约直接冲突：单一字符串、无组件身份/版本、动态信息污染 system 前缀；`CONTRACTS.md:233` 的 `agent_instruction_refs` 概念未实现。 |

### §5 上下文贡献与统一注册

| 契约要求 | 现有实现/规范 | 状态 | 差异说明 |
|---|---|---|---|
| 来源统一注册（Core/Profile/Provider/Prompt Registry/Memory/Workflow/Hook）；注册信息须能表达 source/semantic/trigger/placement/order/lifecycle/refresh/update/authority/compression；注册在组合/Profile/Run 准入阶段确定且版本可识别；Run 中不得由模型或外部数据决定位置/权限；职责分离 Registry/Runtime/Builder（`context-management-v1.md:215-267`） | 统一贡献：`backend/src/harness_core/ports/context_contributor.py:41-49`、`engine.py:6589-6680`（`_has_context_contributors`/`_contribute_context`）；注册：`backend/src/harness_core/lifecycle/registry.py:115-215`；Host 装配 ADR-0033 §6；单路径约束 `engine.py:6043`（有 Contributor 则不走 MemoryReader） | 部分 | 已有“单一贡献路径 + 静态注册 + order/timeout/required/singleton”，与 ADR-0033 一致；缺 6 类注册元数据、无 source-level 注册对象、规则版本未进 Snapshot（`source_versions` 只含 fragment 版本 `engine.py:6694-6700`，不含 contributor_id/version）。 |

### §6 Injection Point

| 契约要求 | 现有实现/规范 | 状态 | 差异说明 |
|---|---|---|---|
| 支持覆盖三区域的预定义位置（static.system.before/after、static.tools.extensions、semi_static.before/after_history、dynamic.before/after_user_input/append）；默认 dynamic.append；静态/半静态更新须注册允许+Runtime 校验+记录基线/投影变化+不改已发 Snapshot；位置属内部元数据不入文本（`context-management-v1.md:271-308`） | 固定顺序 `backend/src/harness_core/context/builder.py:550-559`；注入点在 `_plan` 内硬编码（instruction 前后无扩展点，memory/fragment 固定尾槽 `builder.py:541-542`）；`engine.py:6141-6157` 组装 | 缺失 | 无位置枚举/默认位置/位置校验；现有 7 个槽位可映射到契约 9 位置的一部分，但无稳定名称与运行时校验。 |

### §7 Lifecycle Hook

| 契约要求 | 现有实现/规范 | 状态 | 差异说明 |
|---|---|---|---|
| 贡献型 Hook 提交 ContextContribution；观测型 Hook 只读、不得改上下文/决策/权限；二者共用基础设施但返回能力区分；覆盖 Session Init→Run Completed 14 阶段；顺序/超时/错误/确定性/幂等；观测失败不影响执行；关键事实不依赖 Inspector（`context-management-v1.md:312-358`） | `backend/src/harness_core/lifecycle/registry.py:28-36` 仅 6 点（APPROVAL_POLICY/APPROVAL_REVIEW/CONTEXT_CONTRIBUTE/RUN_PAUSE/RUN_BEFORE_COMPLETE/EVENT_COMMITTED）；`kernel.py:150,273`；`ADR-0030` 决策 1/4/5/6；`docs/contracts/harness-lifecycle-extensions-v1.md` §4（Context Contributor） | 部分 | 贡献型已有 typed port + 限时/重入/required；观测型只有 `event.committed` 观察者；上下文 14 阶段中仅覆盖 ContextContribute/EventCommitted/RunCompleted 等少数，无 Before/Accept/Projection/Budget/Compaction/Snapshot/RequestRendered 等阶段；`ADR-0030` 已冻结 6 点，扩点需 ADR 记录。 |

### §8 Core 原生消息与 Mailbox

| 契约要求 | 现有实现/规范 | 状态 | 差异说明 |
|---|---|---|---|
| 内部消息语义（User/Assistant/Reasoning/ToolCall/ToolResult/Mailbox/ContextAttachment/RuntimeControl）；语义不等 API role；Mailbox 为 Core 原生通信基础设施，本次须预留（语义/默认尾注/来源与消息身份/发送者接收者任务作用域/去重恢复/压缩保留/观测）；未来不实现完整路由（`context-management-v1.md:361-392`） | 语义近似：`SourceKind` 9 值 `backend/src/harness_core/contracts/context.py:60`（无 MAILBOX/CONTEXT_ATTACHMENT）；`MessageRole` `context.py:53`；tool/reasoning 续接 `CONTRACTS.md:475`；子 Run 结果走 Observation `engine.py:4721-4775` | 缺失 | 全后端 grep `mailbox|Mailbox` 无命中（唯一相关 `backend/src/harness_core/contracts/memory.py:41` `SUPERSEDED` 与 Mailbox 无关）；无消息身份/发送者/接收者/作用域/去重语义。 |

### §9 更新策略与生命周期

| 契约要求 | 现有实现/规范 | 状态 | 差异说明 |
|---|---|---|---|
| 更新策略 FROZEN/APPEND/SUPERSEDE/REPLACE/REMOVE；生命周期 Global/Profile/Session/Run/Task/Call；二者独立；更新须稳定身份+原因+来源；安全撤销须立即生效（`context-management-v1.md:396-419`） | 无对应枚举；生命周期语义散落：`SourceKind`（来源类型）、`MemoryRecord.status=superseded`（`backend/src/harness_core/contracts/memory.py:41`，记忆领域非上下文组件）、撤销 `CONTRACTS.md:540` | 缺失 | 需新增契约枚举与更新路径；与 ADR-0025 artifact 撤销、ADR-0028 summary supersede、`context_source_removed`（`engine.py:6653-6654`）对齐。 |

### §10 ContextBuilder 组装

| 契约要求 | 现有实现/规范 | 状态 | 差异说明 |
|---|---|---|---|
| 读静态/半静态基线→当前 Run 消息→已验证贡献→解析位置与顺序→生命周期/去重/更新→投影→预算→压缩计划→最终校验→不可变 Snapshot；确定、无外部副作用、不调模型、不改 Run/权限/Mailbox/Journal；摘要由 Runtime 执行（`context-management-v1.md:423-449`） | `backend/src/harness_core/context/builder.py:204 build()`；`_plan` 顺序 `builder.py:455-559`；预算 `builder.py:369 evaluate()` + `backend/src/harness_core/context/budget.py:132`；去重 `engine.py:6648-6651`；摘要由 Runtime `engine.py:5191 _summarize_context` | 部分 | 已满足“无副作用/不调模型/摘要归 Runtime”；缺位置解析、生命周期/更新规则、类型化压缩计划；贡献去重只在 engine 以 `ref_id` 集合完成。 |

### §11 渐进式压缩 L1–L4

| 契约要求 | 现有实现/规范 | 状态 | 差异说明 |
|---|---|---|---|
| L1 Snip：占位符替换、不调模型、保留身份与原文引用、不破坏工具配对、不按年龄判断；L2 Microcompact：局部字段裁剪/条目限制/截断/去重/类型投影，默认确定性；L3 Collapse：多组件折叠，保存身份/范围/引用/表示/策略版本，可恢复投影；L4 Autocompact：独立模型调用、单独 usage、保护当前任务/指令/未完成交换、记录覆盖范围、摘要-原文索引、新基线版本、崩溃恢复；升级顺序 Snip→Micro→Collapse→Autocompact，达标停止，不无限循环（`context-management-v1.md:453-545`） | L2：`backend/src/harness_core/context/compaction.py:85-93` `DeterministicCompactor(policy_version="extractive-v1")`、`:59 structured_summary`、`:75 extractive_summary`；builder 应用 `builder.py:923 _compact_turn`、`:642-750`（`actions` 字符串）。L4：`ADR-0027`（评估四态 `context.py:1016-1026`、`engine.py:4987-5087`）、`ADR-0028`（同 Run 生效 `engine.py:5117-5154`、摘要 `engine.py:5191`）、事件 `ADR-0026`（`context.compaction.*`）。定位：`CONTRACTS.md:451-467` | 部分 | L1/L3 无实现（无占位符机制、无多 block 折叠与映射）；L2→L4 直接跳级，无 §11.6 策略链与“达标停止”的显式条件；L4 的“新基线版本”缺失（见 §2.4）；extractive 动作无原文引用（`compaction.py:89-93` 只返回字符串），不满足 §11.2/§11.4 的“保留原始内容引用”。 |

### §12 Context Search / Expand

| 契约要求 | 现有实现/规范 | 状态 | 差异说明 |
|---|---|---|---|
| 所有省略/裁剪/折叠/替换须保留原文引用；索引至少表达压缩产物 ID/原始 Block 或 Event ID/范围/作用域/类型/检索元数据/来源版本与策略；多次压缩仍可解析、禁止摘要套摘要；Search 返回有限匹配+引用；Expand 读取原文并作为新动态贡献/工具结果进入当前 Run；复用既有检索；权限/保留/不可恢复须明确；当前 Run 被压缩信息不依赖长期记忆（`context-management-v1.md:549-597`） | `backend/src/harness_core/contracts/artifacts.py:28` `TOOL_RESULT_READ_CAPABILITY_ID="tool_result.read"`、`:29` `SESSION_EXPAND_CAPABILITY_ID="session.conversation.expand"`；`backend/src/harness_adapters/conversation_search.py:24` `session.conversation.search`；`CONTRACTS.md:251,254-256`；`ADR-0025` §6/§7；摘要覆盖范围与 `entry refs` `CONTRACTS.md:456,464-465`；artifact 回读 `ADR-0025` §2 | 部分 | Expand/Search/ToolResult 回读能力已具备且权限逐次复验；缺统一“压缩产物索引”结构（摘要 10 节 Source References 是模型文本，不是可查询索引）；无“压缩产物 ID → 原始 Block/Event”映射类型；多次压缩链的可解析性未验证。 |

### §13 缓存稳定性

| 契约要求 | 现有实现/规范 | 状态 | 差异说明 |
|---|---|---|---|
| 静态区稳定、半静态 Run 内冻结、动态增量追加、工具 Schema/顺序确定、不重复注入、不每 Step 重取稳定内容、避免无收益替换；Adapter 负责协议渲染/工具 Schema/指令权威/缓存配置/请求指纹/usage；Core 不硬编码供应商缓存协议；评估缓存读/写/未命中/压缩成本/调用数/成本延迟/质量；不得为命中率永久保留无用内容（`context-management-v1.md:601-641`） | 工具稳定：`engine.py:6003-6024`；固定前缀分析/请求指纹：`backend/src/harness_adapters/model/chat_completions.py:303-347`、`backend/src/harness_core/contracts/models.py:460-538` `ModelRequestEvidence`；usage 解析 `CONTRACTS.md:544-546`、`docs/reports/Context-Engineering-Benchmark.md`（P1.1–P1.3、基线/比较器）；压缩对缓存的影响 `ADR-0028` 后果节、C5 报告 | 部分 | 静态前缀实际不稳定：continuation/预算/controller notes/recovery 直接改 system 字符串（`engine.py:5945-5969`、`builder.py:455-467`）；半静态历史每次按预算重选（`builder.py:517-522`），非 Run 内冻结；无 cache write 统计；真实命中未测（NOT RUN）。 |

### §14 持久化与恢复

| 契约要求 | 现有实现/规范 | 状态 | 差异说明 |
|---|---|---|---|
| 复用 Journal/内容存储；恢复冻结基线、已接受贡献、动态顺序、工具交换、压缩投影、摘要-原文索引、已提交 Snapshot；恢复不得因重跑 Hook/Provider 重复注入已提交内容；不要求全量保存中间投影；可用不可变引用/内容寻址/差异记录（`context-management-v1.md:645-663`） | Journal/Checkpoint 恢复 `backend/src/harness_core/runtime/engine.py:3348 _recover_session`、`:5912 _restore_context_baseline`、`:6743`；Checkpoint 2.6 `CONTRACTS.md:557`；摘要事实 `CONTRACTS.md:455-458,467`；W9 manifest `CONTRACTS.md:453-454`；Snapshot 落事件 `events/projector.py:443-452`（ref/hash/`context_source_versions`/budget，不含 blocks） | 部分 | Snapshot 本身不持久化，每次调用重建（`engine.py:6141`），仅 ref/hash+来源清单可核对；贡献每次调用重新执行（`engine.py:6078-6083`），与“不得因重跑 Provider 重复注入已提交内容”存在解释冲突；无“摘要-原文索引”结构（见 §12）；基线无版本（见 §2.4）。 |

### §15 上下文生命周期观测

| 契约要求 | 现有实现/规范 | 状态 | 差异说明 |
|---|---|---|---|
| 围绕真实执行 Event；事件关联 Event/Type/Run/ModelCall/前状态/后状态/组件变化及原因/来源与阶段/Token 变化/实际 Usage；改变上下文的节点须有 Before/After 完整逻辑视图；变化类型 Added/Removed/Modified/Moved/Unchanged/Compressed/Restored/Superseded；Inspector 只消费，不自行重建未经验证的输入；UI 后置（`context-management-v1.md:667-730`） | `backend/src/harness_core/events/projector.py:421-464`（model.started：snapshot ref/hash/compaction_count/source_versions/budget/call_kind/attempt）；压缩事件 `ADR-0026`；Debug Capture `backend/src/harness_host/debug_capture.py:40`（`CONTEXT_CONTRIBUTION`）、`engine.py:6243`（`MODEL_REQUEST`）、`engine.py:6661-6679`；Run Inspector `backend/src/harness_host/run_inspector_contract.py:18,45,558,592,653`、`run_inspector.py:1032-1040`；`ADR-0035` | 部分 | 有事件级引用/来源版本/预算与压缩 operation；缺 Before/After 逻辑视图、组件级 diff 类型、Static/Semi-static/Dynamic 组成；Inspector 只投影已提交事实（符合边界），但契约要求的“上下文变更原因/组件变化”字段不存在。 |

### §16 Benchmark 与验收

| 契约要求 | 现有实现/规范 | 状态 | 差异说明 |
|---|---|---|---|
| 复用 cache-v1/真实 Usage/基线；覆盖固定多轮、固定工具执行、静态/半静态 Hook 注入、动态尾部注入、Mailbox 模拟、去重、Snip/Microcompact/Collapse/Autocompact、Search/Expand、暂停重试崩溃恢复、权限撤销与隔离；真实 Usage 与本地估算分别记录；本地前缀分析不能当作真实缓存证据；保留原始基线；无真实证据不得宣称缓存提升（`context-management-v1.md:733-760`） | `backend/evals/harness/datasets/context-v1.json`（存在，10 case C01–C07）、`backend/evals/harness/suites/context-v1`（存在）；`docs/reports/Context-Engineering-Benchmark.md`（P2/P3）；`docs/reports/cache-benchmark-*.md`、`docs/reports/Cache-Benchmark-Live-Capture.md`（存在）；`backend/benchmark/baselines.py`（内容寻址基线）；C1–C5 终验（离线 PASS/真实 NOT RUN） | 部分 | 已有 deterministic context-v1 + 基线 + usage 分项，满足“真实/估算分离”与“local prefix 不作为缓存证据”；缺 Mailbox、静态/半静态 Hook 注入、分层压缩、暂停/崩溃恢复场景；C07 LLM_SUMMARY 未覆盖（build_host 硬编码 4096/256）。 |

### §17 架构不变量

| 契约要求 | 现有实现/规范 | 状态 | 差异说明 |
|---|---|---|---|
| 13 条：Runtime/Journal 所有权、Builder 无副作用、Snapshot 不可变、未授权来源不提权、Hook 预注册、工具配对、压缩不删原文、有损压缩可追溯、恢复受权限约束、Core 供应商/业务无关、Inspector 不参与组装、缓存不优先于安全（`context-management-v1.md:763-781`） | `ARCHITECTURE.md:523-534`（D1–D10）；`engine.py` Runtime 所有权；`events/projector.py`；`ADR-0035` Inspector 边界；`CONTRACTS.md:475` 工具配对/续接降级；`ADR-0033` 单路径贡献 | 部分 | 1/2/3/4/5/6/7/8/11/12/13 基本满足；9（有损压缩来源追溯）仅对 L4 摘要部分成立，对 L2 extractive 不成立（无原文引用）；10 由 Artifact/ACL 承担。 |

### §18 实施原则

| 契约要求 | 现有实现/规范 | 状态 | 差异说明 |
|---|---|---|---|
| 先契约再审计施工；优先扩展既有 ContextBlock/Fragment/Snapshot/Lifecycle/Journal/ModelUsage/压缩；允许新增轻量 Registry；不得为每个概念建独立模块/DB/Service；不强制类名与存储（`context-management-v1.md:783-795`） | 与现有分层一致：`backend/src/harness_core/lifecycle/registry.py`、`contracts/context.py`、`compaction.py` | 已满足（方向） | 无冲突；建议在 ADR-0038 中把“只扩字段/枚举 + 一个轻量 registration DTO”写死，避免新建平行 Context Store。 |

---

## 2. 与现有架构/ADR 的冲突清单

> 编号 C1–C15；“最小修订建议”均指契约/ADR 层最小改动，不含实现工作量估计。

### C1【阻塞·治理】契约自述 Accepted 并引用不存在的 ADR/报告/计划

- 冲突点：`docs/contracts/context-management-v1.md:3` 写“状态：Accepted（2026-12-09 接受；决策与差异记录见 `docs/adr/ADR-0038-context-management-contract-v1.md`）”；但 `docs/adr/` 实有文件到 ADR-0037，`ADR-0038` 不存在；`:6` 引用的 `docs/reports/Context-Management-Contract-Audit.md` 与 `:7` 引用的 `docs/superpowers/plans/2026-12-09-context-management-v1.md` 也不存在；`:797-799` §19 为空。
- 涉及：`ADR-0001` 评审机制（“改变执行权限/Run 状态/事件 replay/外部副作用恢复/Memory 作用域/依赖方向的 PR 必须先更新 ADR/Contract fixture”）、`AGENTS.md` 批次规范。
- 最小修订：在 ADR-0038 落库前把状态改为 `Proposed（Draft v1，待审计/ADR-0038）`；ADR-0038 落库后由 ADR 反向引用本审计与本契约，并补 §19；删除或改成明确的“计划中”链接。**不可由 ADR-0038 直接接受**，须先修文件头。

### C2【阻塞·实现冲突】§4 System Prompt 组件化 vs 单字符串链路

- 冲突点：契约 `context-management-v1.md:190-211` 禁止“在来源层或 Runtime 提前合并为不可区分字符串”，要求组件独立身份/版本；实现为 `contracts/profile.py:250` 单 `system_instruction`、`builder.py:187/455-475` 单 SYSTEM 块、`engine.py:5945-5954` 把 continuation 拼进 system、`builder.py:455-467` 把 trust disclaimer/budget notice/controller notes 拼进字符串，`builder.py:42` 所有组件共用 `instruction:batch02`。
- 涉及：`CONTRACTS.md:233`（`agent_instruction_refs` 未实现）、`ADR-0001` D09、`ARCHITECTURE.md` §4 D2/D9；§13 静态前缀稳定同源冲突。
- 最小修订：ADR-0038 明确“指令组件 = `(component_id, kind, version, trust, source)` 列表，由 Adapter 合并”；先以 `ContextSourceManifest.policy_template_version` 记录组件版本集合；`INSTRUCTION_REF_ID` 改为按组件生成；continuation/budget/controller notes 移出静态层（见 C10）。**需 ADR 决策**，不能只靠契约文字接受。

### C3【阻塞·概念缺失】§2.4 ContextBaseline / §3 三区域 vs 现有 Snapshot 与 manifest

- 冲突点：契约要求基线版本+变更原因、三区域逻辑组织；现有 `ContextSourceManifest`（`contracts/context.py:589`）仅为 7 个版本摘要，`ContextSnapshot`（`:884-898`）无 baseline/zone/placement 字段；builder 顺序 `builder.py:550-559` 是唯一的“区域”表达；Run 内 static/semi-static 变化只能 fail-closed（`engine.py:6017-6024`）或 warning（`:6653-6654`），无“新基线版本”。
- 涉及：`ADR-0019`（统一 Context/缓存感知基线）、`CONTRACTS.md:453,527`（W9 基线/来源清单）。
- 最小修订：不新建持久实体；扩 `ContextSourceManifest` 增加 `baseline_version/baseline_change_reason`，在 Snapshot `build_metadata` 或新 typed 字段增加 `zone`/`placement`；明确“baseline 是逻辑版本，不是新表”。**需 ADR 决策**（是否进入 hash policy 新版本）。

### C4【阻塞·注册元数据】§5 注册信息 vs ExtensionRegistration 字段

- 冲突点：契约 `context-management-v1.md:234-249` 要求 source/semantic/trigger/placement/order/lifecycle/refresh/update/authority/compression；`lifecycle/registry.py:115` 仅有 extension_id/version/point/order/match/timeout_ms/singleton/required/handler；`ports/context_contributor.py:44-49` 仅有 contributor_id/version。
- 涉及：`ADR-0030`（注册/匹配/顺序/限时冻结）、`ADR-0033`（单路径）、`docs/contracts/harness-lifecycle-extensions-v1.md` §4。
- 最小修订：在 `context.contribute` 注册侧新增 `ContextSourceRegistration`（placement/trigger/lifecycle/refresh/update/authority/compression 字段），映射到现有 `ExtensionRegistration`；不建第二套内核。**可由 ADR-0038 直接接受**（纯新增契约）。

### C5【阻塞·注入点】§6 九个位置 vs builder 固定槽位

- 冲突点：契约 `context-management-v1.md:271-308` 要求位置枚举 + 默认 `dynamic.append` + 静态/半静态更新校验；实现只有 `builder.py:455-559` 硬编码顺序，无位置标识/校验。
- 涉及：`CONTRACTS.md:248`（P1 固定顺序是已接受基线）、`ADR-0019` 缓存感知。
- 最小修订：首批只实现与现有顺序兼容的子集：`static.system.before|after`（instruction 前/后）、`semi_static.before|after_history`、`dynamic.before|after_user_input|append`；位置合法性由 `ContextBuilder` 校验，非法位置 fail-closed；契约 §6 允许“位置集合可细化”（`:294`）。**可由 ADR-0038 直接接受**（需明确首批子集）。

### C6【阻塞·缺失】§8 Mailbox 与消息语义完全缺失

- 冲突点：契约 `context-management-v1.md:361-392` 要求原生消息语义与 Mailbox 预留（来源/身份/发送者接收者任务作用域/去重恢复/压缩保留/观测）；`SourceKind`（`contracts/context.py:60`）无 MAILBOX/CONTEXT_ATTACHMENT，全后端无 mailbox 实现（grep 无命中）；子 Run 结果经 Observation（`engine.py:4721-4775`）而非原生消息语义。
- 涉及：`ARCHITECTURE.md` §3 模块所有权（Mailbox 属 Core）、`ADR-0019` 统一 Runtime（Child Run 已存在）。
- 最小修订：ADR-0038 接受“预留”语义：新增 `SourceKind.MAILBOX` + 消息身份/发送者/接收者/任务作用域字段 + 默认 `dynamic.append` + 幂等 ref + 压缩策略；明确本批不实现路由/调度（契约 `:392` 已声明）。**可由 ADR-0038 直接接受**（明确不做实现）。

### C7【阻塞·缺失】§9 更新策略/生命周期枚举

- 冲突点：契约 `context-management-v1.md:396-419` 的 FROZEN/APPEND/SUPERSEDE/REPLACE/REMOVE 与 Global/Profile/Session/Run/Task/Call 无对应枚举；现有撤销/替代散落 `CONTRACTS.md:540`、`contracts/memory.py:41`、`engine.py:6653-6654`。
- 最小修订：新增 `contracts/context.py` 枚举（或独立轻量 `contracts/context_lifecycle.py`），明确“REMOVE/SUPERSEDE 只影响投影，不删 Journal/Transcript”，并与 ADR-0025 artifact 撤销、ADR-0028 summary supersede 对齐。**可由 ADR-0038 直接接受**。

### C8【阻塞·实现缺口】§11 L1/L3 缺失、L2→L4 跳级

- 冲突点：契约 `context-management-v1.md:453-545` 要求四级渐进；实现只有 L2 `DeterministicCompactor`（`compaction.py:85-93`）与 L4 同 Run 摘要（`ADR-0027/0028`，`engine.py:4987-5087,5117-5191`）；无 L1 占位符+原文引用、无 L3 多组件折叠与映射；`compaction.py:89-93` 只返回字符串，不保留被压缩原文引用（违反 §11.2/§11.4/§17.9）；无 §11.6 策略升级/达标停止。
- 涉及：`ADR-0027` 四态、`ADR-0028` 同 Run 摘要、`CONTRACTS.md:457-465`。
- 最小修订：ADR-0038 把 L1（占位符+artifact/expand 引用）与 L3（折叠映射）列为后续批次，并明确“契约接受 ≠ 实现验收”；同时补一条“L2 extractive 动作须携带 source ref”修正（或在 §19 记为已知偏差）。**需 ADR 决策**（批次拆分 + 偏差登记）。

### C9【阻塞·缺失】§12 索引元数据与“摘要套摘要”

- 冲突点：契约 `context-management-v1.md:551-567` 要求压缩产物 ID/原始 Block 或 Event ID/范围/作用域/类型/检索元数据/来源版本/策略版本，且禁止摘要套摘要；现有 expand/search 能力（`artifacts.py:28-29`、`conversation_search.py:24`）+ 摘要 `entry refs`（`CONTRACTS.md:456,464-465`）但没有“压缩产物→原文”结构索引；摘要 10 节 Source References 是文本（`ADR-0028` 决策 4），不可查询。
- 最小修订：新增只读 `ContextOriginalIndex` 契约（从 Journal/Transcript/artifact 推导，不建独立库），字段覆盖 §12.1；规定“摘要只覆盖原始 entry，不再作为下一级摘要输入”或记录 chain depth。**可由 ADR-0038 直接接受**（新增只读 DTO + 约束）。

### C10【阻塞·冲突】§13 静态前缀稳定 vs 动态信息拼入 system

- 冲突点：契约 `context-management-v1.md:603-611` 要求静态区稳定、半静态 Run 内冻结；实现每次 `_call_model` 都可改 system 字符串：continuation（`engine.py:5945-5954`）、budget notice/controller notes（`builder.py:455-467`）、recovery 半窗口（`engine.py:5955-5969`）。`CONTRACTS.md:544` 只说“稳定合法布局”，`ADR-0028` 已承认压缩破坏缓存前缀；C5 报告真实缓存命中 NOT RUN。
- 最小修订：契约明确“静态区变更必须可审计（baseline_version+reason），且 budget/continuation/controller notes 不得进入 static 区”；ADR-0038 记录该修订方向。**可直接接受**（文本澄清），但需与 C2/C3 一起决定 hash policy。

### C11【阻塞·语义裁决】§14 “不得因重跑 Hook/Provider 重复注入已提交内容” vs per-call 贡献

- 冲突点：契约 `context-management-v1.md:659`；实现每次模型调用都重新 `_contribute_context`（`engine.py:6078-6083`），并以 `baseline_fragment_versions` 差集检测删除（`engine.py:6653-6654`），Fragment 内容本身不持久化；Snapshot 只以 ref/hash+来源清单落 model.started（`events/projector.py:443-452`）。
- 最小修订：二选一并写入 ADR-0038：①明确“动态贡献是 per-call 检索，不是已提交事实；§14 的约束只适用于 Run 基线/摘要/工具事实”；②引入 baseline fragment cache（与 C3 一起），但这会改变 ADR-0033 的每调用语义。**需 ADR 决策**。

### C12【阻塞·观测缺口】§15 Before/After 与组件级 diff 不存在

- 冲突点：契约 `context-management-v1.md:686-709` 要求上下文变更节点可获取 Before/After 完整逻辑视图与 8 类变化；现有只有 model.started（ref/hash/source_versions/budget，`events/projector.py:421-464`）、compaction 事件（ADR-0026）、Debug Capture（`debug_capture.py:40`、`engine.py:6243`），Snapshot 不持久化（`engine.py:6141` 重建），无法直接给出 Before/After 与组件级 diff。
- 涉及：`ADR-0035`（Inspector 只消费已提交事实、不重建未验证输入）、`docs/contracts/harness-run-inspector-trace-v1.md`。
- 最小修订：扩展只读 `ContextTrace` DTO（`run_inspector_contract.py` 现有 RunSummary/TraceOperation/TraceEvent 之上），从 model.started 的 hash/ref + 已提交事实重建“引用级 Before/After”，不新增正文持久化；§15.4 UI 后置不变。**可由 ADR-0038 直接接受**（契约细化），实现归后续批次。

### C13【非阻塞·验收】§16 场景覆盖不足

- 冲突点：契约 `context-management-v1.md:737-751` 要求 Mailbox/静态半静态 Hook 注入/Snip/Microcompact/Collapse/Autocompact/恢复/撤销场景；现有 context-v1 10 case（`backend/evals/harness/datasets/context-v1.json`）未覆盖 Mailbox/Hook 注入/分层压缩/恢复/撤销；C07 LLM_SUMMARY 未覆盖（`docs/reports/Context-Engineering-Benchmark.md` P2 原因：`build_host` 硬编码 `model_context_limit=4096/reserved=256`）。
- 最小修订：ADR-0038 明确 context-v2 suite 计划与“契约接受 ≠ §16 验收完成”；不阻塞契约接受。

### C14【阻塞·身份】§2.1 组件身份 vs `INSTRUCTION_REF_ID` 常量

- 冲突点：`builder.py:42` 所有 Run 共用 `instruction:batch02`；`ContextBlock` 无 block_id/内容版本（`contracts/context.py:500`）；契约 `context-management-v1.md:44-56` 要求稳定语义身份与内容版本。
- 最小修订：随 C2 引入组件 ref（`instruction:{component_id}:{version}`）；`ContextBlock` 增 `block_id`/`content_version`（可选，向后兼容默认由 source 派生）。**需 ADR 决策**（是否改 hash policy）。

### C15【阻塞·可追溯】§17.9 有损压缩可追溯 vs L2 无引用

- 冲突点：`compaction.py:89-93` 返回压缩字符串，不记录原 block/ref/策略版本；`builder.py:642-750` 只记 `"{policy_version}:{ref}"` 字符串动作（`context.py:895` `truncation_actions: tuple[str,...]`），无被压缩原文引用。
- 最小修订：把 `truncation_actions` 升级为类型化动作（`block_ref`/`strategy`/`policy_version`/`source_ref`），或新增 `ContextCompactionRecord` 只在 build_metadata 出现（不进 hash）；与 C9 索引共用。**可由 ADR-0038 直接接受**（契约化），实现随 L1/L3 批次。

---

## 3. 接受前必须解决的阻塞清单

> “ADR-0038 可直接接受”＝只需在 ADR 写清决策/边界/批次，不要求先改代码；否则需先改文件、先写 ADR 或先做技术裁决。

| # | 阻塞项 | 建议决策 | 是否可由 ADR-0038 直接接受 |
|---|---|---|---|
| B1 | 契约头部状态/引用治理（C1） | 状态改 `Proposed`；ADR-0038 落库后反向引用；补 §19；删除/标记不存在链接 | 否（必须先修文件） |
| B2 | System Prompt 组件化目标 vs 单字符串（C2/C14） | 接受“组件列表 + Adapter 合并”为目标；先落 `agent_instruction_refs` 语义；continuation/budget/controller notes 出静态层 | 需 ADR 决策（目标接受，实现分批） |
| B3 | Baseline/zone 语义（C3） | 扩展 manifest+Snapshot metadata，不新建表；baseline 变更须版本+原因 | 需 ADR 决策（含 hash policy） |
| B4 | 贡献注册元数据（C4） | 新增 `ContextSourceRegistration` 映射现有注册 | 是 |
| B5 | 注入点集合（C5） | 首批 8 个位置子集；非法位置 fail-closed；默认 `dynamic.append` | 是（需写清子集） |
| B6 | Mailbox 预留（C6） | 只接受语义预留：SourceKind/身份/作用域/幂等/压缩策略；不实现路由 | 是 |
| B7 | 更新策略/生命周期枚举（C7） | 新增枚举；更新只影响投影不删 Journal | 是 |
| B8 | L1/L3 缺失与 L2 无引用（C8/C15） | L1/L3 列后续批次；§19 记录偏差；先修 L2 动作携带 source ref | 需 ADR 决策（批次+偏差） |
| B9 | 压缩产物索引（C9） | 新增只读 `ContextOriginalIndex` 契约；禁止摘要套摘要或记录 chain depth | 是 |
| B10 | 静态前缀稳定性（C10） | 契约澄清：静态区变更可审计；动态控制信息不入 static | 是（文本修订） |
| B11 | 贡献恢复语义（C11） | 裁决 per-call 检索 vs 持久贡献；建议保持 ADR-0033 per-call，§14 加例外说明 | 需 ADR 决策 |
| B12 | Before/After 观测（C12） | 只读 `ContextTrace` DTO 从已提交事实重建；UI 后置 | 是 |
| B13 | §16 验收覆盖（C13） | context-v2 suite 计划；接受 ≠ 验收完成 | 是 |
| B14 | Hook 类型与 14 阶段（§7，冲突见 §2 C 清单外的 §7 段） | 明确“贡献型=typed port；观测型=event.committed/后续只读 trace hook”；阶段扩展需 ADR 记录，不改变 ADR-0030 冻结语义 | 需 ADR 决策（范围/阶段清单） |
| B15 | §11.6 升级顺序与 ADR-0027 四态 | 给出一张映射表（pressure → 可用级别 → 停止条件），避免“契约要求四级而实现只有两级”的验收争议 | 需 ADR 决策（映射表） |

**不可由契约直接宣称已完成的项**：§4/§11 L1–L3/§12 索引/§15 Before-After/§16 覆盖——这些是目标语义，需 ADR-0038 明确“目标接受 + 分批实现 + §19 偏差登记”，否则按 `AGENTS.md` 不得以计划或文档断言完成。

---

## 4. 可直接复用、无需新建的清单

| # | 既有资产 | 位置（file:line） | 对应契约 |
|---|---|---|---|
| R1 | `ContextMessage/ContextBlock/SourceRef/TrustLabel/SourceKind` | `backend/src/harness_core/contracts/context.py:47,53,60,83,416,500` | §2.1/§8 基础，扩展字段而非新类型 |
| R2 | `ContextSnapshot` + `ContextSourceManifest` + `build_metadata` + `snapshot_hash` | `backend/src/harness_core/contracts/context.py:589,884-898`；`builder.py:319-336` | §2.4/§2.6/§14 载体 |
| R3 | `ContextBuilder.build/evaluate/_plan` 单一计划 | `backend/src/harness_core/context/builder.py:164,204,273,369` | §10/§11 触发与预算 |
| R4 | `DeterministicCompactor`（extractive-v1） | `backend/src/harness_core/context/compaction.py:59,75,85-93` | §11 L2 |
| R5 | `ContextBudgetAssessment`/四态 `ContextBudgetPressure` | `backend/src/harness_core/contracts/context.py:1016-1026`；`backend/src/harness_core/context/budget.py:132`；`engine.py:5087` | §11.6/§15 Token 变化 |
| R6 | Lifecycle `ExtensionRegistry/Kernel`（register/freeze/match/required/order/timeout） | `backend/src/harness_core/lifecycle/registry.py:115,172`；`kernel.py:150,273` | §5/§7 注册基础设施 |
| R7 | `ContextContributor` + `ContextProviderRequest/Result/Fragment` | `backend/src/harness_core/ports/context_contributor.py:41-49`；`contracts/context.py:1195,1279,1386` | §2.2/§5 贡献 DTO（ADR-0033 单路径） |
| R8 | ADR-0026 压缩 operation 事件 + ADR-0028 摘要/同 Run 生效 | `ADR-0026`、`ADR-0028`；`engine.py:4879-5154,5191` | §11 L4/§15 |
| R9 | `session.conversation.search/expand`、`tool_result.read`、Artifact 回读 | `backend/src/harness_core/contracts/artifacts.py:28-29`；`backend/src/harness_adapters/conversation_search.py:24`；`ADR-0025` | §12 |
| R10 | Debug Capture + Run Inspector 只读投影/白名单 | `backend/src/harness_host/debug_capture.py:40`；`run_inspector_contract.py:18,45,558,592,653`；`run_inspector.py:1032-1040`；`ADR-0035` | §15（不重造 Inspector） |
| R11 | Journal/Checkpoint 恢复 + W9 来源清单 + Checkpoint 2.6 | `engine.py:3348,5912,6743`；`CONTRACTS.md:453-458,557`；`events/projector.py:443-452` | §14 |
| R12 | context-v1/cache-v1 Benchmark 与内容寻址基线 | `backend/evals/harness/datasets/context-v1.json`、`backend/evals/harness/suites/context-v1`、`backend/benchmark/baselines.py`；`docs/reports/Context-Engineering-Benchmark.md`、`docs/reports/cache-benchmark-*.md` | §16 |
| R13 | Profile/ExtensionRegistration 静态注册面 | `backend/src/harness_core/contracts/profile.py:250`；`lifecycle/registry.py:115` | §5 注册元数据扩展点（避免新框架） |
| R14 | ADR-0033 单路径约束 + per-call 检索语义 | `docs/adr/ADR-0033-unified-context-contribution.md` 决策 1–6；`engine.py:6043,6078-6083` | §5/§14（需裁决，见 B11） |

**明确不应新建**（违反 §18/ADR-0001 D02/D09）：独立 Context 数据库或 Context Service、第二套贡献注册内核、与 Journal 平行的上下文事实存储、独立 Cache Service、把 Snapshot 正文持久化到新表（除非 ADR 明确改变恢复语义）。

---

## 5. 已知限制与后续动作

1. 本审计为静态只读审计，未运行 pytest/ruff/mypy/benchmark；所有“已满足”不代表当前 HEAD 通过验收。
2. 代码引用基于 2026-12-09 工作树；若施工中改线，需在本文件追加修订记录，不回改既有行号结论。
3. 建议 ADR-0038 吸收本文件 §2 的 C1–C15 与 §3 的 B1–B15，并在 §19 维护“契约条款 ↔ 实现/偏差/批次”追踪表；§19 当前为空（`docs/contracts/context-management-v1.md:797-799`）。
