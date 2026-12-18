# Context 管理契约 vs 现有实现代码审计

- 审计对象：`docs/contracts/context-management-v1.md`（19 节，§19 待补）与 `backend/src/harness_core` 的 Context 现状实现
- 审计基线：`bde3333`（工作区另有未跟踪的 `docs/contracts/context-management-v1.md`）
- 审计方式：只读代码 + 既有 ADR/测试/fixture 交叉核对；未运行 pytest/uv，未修改 src 与既有文档
- 约束：所有结论带 `file:line`；无法从代码确认的写「未验证」，不做猜测
- 输出：本文件是本次审计唯一写入物

---

## §1 现状总览

### 1.1 一次模型调用的 Context 生成链路

入口 `RuntimeEngine._call_model`（`backend/src/harness_core/runtime/engine.py:5900`），按以下顺序组装：

| # | 步骤 | 关键位置 |
|---|---|---|
| 1 | 取 `ContextBuilder`，用 Profile 整串替换 `system_instruction` | `contracts/profile.py:367`；`engine.py:5927-5932`（`session.profile.system_instruction`） |
| 2 | 把 Session Summary 引用加入 `required_history_refs` | `engine.py:5933-5944` |
| 3 | Loop continuation 指令以 `<controller_continuation>…</controller_continuation>` 文本追加进 `system_instruction` | `engine.py:5945-5954` |
| 4 | 按恢复次数/剩余预算收缩 input budget 与 `reserved_output_tokens` | `engine.py:5955-6002` |
| 5 | 可见工具定义：`registry.list_visible`，首次冻结 `session.tool_definitions`，之后每次必须等版本一致，否则 `context_baseline_changed` | `engine.py:6003-6024` |
| 6 | 计算 source allowlist（profile policy → execution context → child→空 → 默认 `{"memory"}`，并强制剔除 `"session"`） | `context/builder.py:142-160`；`engine.py:6026-6031` |
| 7 | 构造 `ContextProviderRequest`（`run_kind`、`source_allowlist`、`baseline_fragment_versions`、`memory_query_hint`） | `context/builder.py:107-139`；`engine.py:6032-6041` |
| 8 | 无 contributor 时才走 legacy MemoryReader（limit=20、token_budget=allowed） | `engine.py:6043-6077` |
| 9 | 调 `context.contribute`（Lifecycle Kernel 串行 await、超时、必需失败、冲突去重、诊断记录） | `lifecycle/kernel.py:524-649`；`engine.py:6078-6083, 6594-6680` |
| 10 | 取降级历史、协议交换、continuation 映射、Run 预算通知，必要时先发主动摘要请求 | `engine.py:6094-6138`；`_degraded_history` :5611；`_protocol_exchange` :5661；`_maybe_request_proactive_summary` :5021-5115 |
| 11 | 生成 `ContextSourceManifest`（8 个版本字段） | `engine.py:6112-6119, 6682-6740` |
| 12 | `ContextBuilder.build(...)` → `_assemble` → `_plan`（选择、压缩、裁剪、预算、hash） | `context/builder.py:204-241, 273-367, 407-813` |
| 13 | 预算不可容纳 → `ContextBudgetExceeded` → `context_capacity_exceeded`；非法来源 → `invalid_context_sources` | `engine.py:6141-6167`；`context/budget.py:31-41` |
| 14 | 把 memory 检索元数据、context warnings 回填进 build_metadata | `engine.py:6172-6198` |
| 15 | `messages_from_snapshot` → `ModelRequest(context_snapshot_ref=snapshot_id, projected_tool_definitions=...)` | `context/builder.py:847-861`；`engine.py:6204-6229` |
| 16 | `budget.start_model(input_tokens=estimated_input_tokens, output_tokens=reserved_output_tokens)` | `engine.py:6231-6241` |
| 17 | Snapshot 与请求追加进 in-memory session；若发生截断则提交 `context.compaction.started/completed`（extractive） | `engine.py:6259-6279`；`events/projector.py:606-735` |
| 18 | Adapter 渲染：写 `prompt_cache_key`、解析真实 Usage、产出 `ModelRequestEvidence`（request/messages/system/tools 哈希） | `harness_adapters/model/chat_completions.py:804-806, 318-351, 1344-1381`；`contracts/models.py:448-489` |

补充：`evaluate()` 与 `build()` 共用同一个 `_plan`（`context/builder.py:369-405`），因此预算评估与实际装配结果在同一次输入下必然一致——这是 ADR-0027 的落地点。

### 1.2 三个数据结构的实际形态

| 类型 | 位置 | 实际字段要点 | 关系 |
|---|---|---|---|
| `ContextMessage` | `contracts/context.py:415-497` | `role`、`content`、`trust`、`source`（`SourceRef{kind, ref_id, schema_version}`）、`assistant_tool_calls`、`tool_call_id`、`continuation_ref`、`parts`、`schema_version` | 唯一权威的「逻辑消息」；`SourceKind` 含 INSTRUCTION/USER_INPUT/SESSION_HISTORY/TOOL_RESULT/MEMORY/MODEL_OUTPUT/SESSION_SUMMARY/SESSION_INDEX/CONTEXT_PROVIDER（:47-69） |
| `ContextBlock` | `contracts/context.py:499-585` | `ContextMessage` 全部字段 + `token_estimate` | **不是独立组件**：由 `_block()`（`builder.py:863-879`）从 `ContextMessage` 派生，唯一新增是 token 估算；无 id/zone/placement/lifecycle/update_policy |
| `ContextSnapshot` | `contracts/context.py:883-1013` | `snapshot_id`、`snapshot_hash`、`run_id`、`model_call_id`、`blocks`、`projected_tool_definitions`、`estimated_input_tokens`、`reserved_output_tokens`、`included_refs`、`excluded_refs`、`truncation_actions`、`warnings`、`build_metadata`、`source_versions`、`schema_version` | 逻辑不可变（frozen）；无 `baseline_id`/`baseline_version`，也无「渲染记录」字段 |
| `ContextFragment` | `contracts/context.py:1194-1237` | `source`、`trust`、`content`、`source_version`、`expires_at`、`truncated` | 外部动态贡献的唯一载荷；禁止 trusted_instruction、禁止 session 来源、Memory 必须 untrusted |
| `ContextSourceManifest` | `contracts/context.py:588-668` | `session_history_version`、`journal_cursor`、`memory_scope_version`、`visible_tool_definitions_version`、`policy_template_version`、`run_budget_version`、`compaction_policy_version`、`session_order_version`、`fragment_versions` | 事实上的「基线版本集合」，但无 baseline 对象/变更原因 |

关系链：`ContextFragment(s)` + 原生消息 → `ContextMessage` → `ContextBlock`（加 token）→ `ContextSnapshot`（加 id/hash/预算/裁剪记录）→ `ModelRequest`（渲染）。`ContextBlock` 的语义身份实际由 `(source.kind, source.ref_id)` 隐式承担；`source.ref_id` 由 builder 生成（如 `user_ref:reference:<id>`、`summary:<sid>:<v>`，见 `builder.py:484-506`、`context_projection.py:98-125`）。

### 1.3 承载 Context 的其他层

- 应用层 `SessionContextProjection.project()` 把 Session 原文、有效摘要（SESSION_SUMMARY）、索引（SESSION_INDEX）投影成 `ContextMessage` 序列，`summary_request` 恒为 `None`（ADR-0032）：`harness_application/sessions/context_projection.py:67-139`。
- Session 历史访问用独立 Port 做「冻结视图再校验」：`ports/session_history.py:10-19`（实现 `harness_application/sessions/service.py` 中 `_SessionHistoryAccess`）。
- 工具结果原文存储与回读：`contracts/artifacts.py:28-29, 80-152`（`artifact:sha256:`、1MiB/8MiB 上限、preview 512/read 4_000 字符）；`tool_result.read` 能力 `harness_adapters/tool_result_read.py:42-211`；工具观测进入上下文时走 `provenance.tool_envelope`（`context/provenance.py:14-25`，含 invocation/capability/action/status + original/output digest）。
- 会话检索/展开能力：`session.conversation.search`（`harness_adapters/conversation_search.py:24, 50-157`）与 `session.conversation.expand`（同文件 :174-303；`service.py:2131-2160`；`context_projection.py:160-272`）；注册在浏览器 Agent：`otakuneko_backend/browser_agent.py:241-267, 793-805, 1288`。
- 压缩事件/状态机：`contracts/compaction.py:29-141`（`cmp:{run_id}:{strategy}:{trigger_ref}`、payload 白名单）、`contracts/events.py:130-133`、`events/projector.py:606-735`；摘要四类 loop fact：`loop/facts.py:183-263`；Loop 状态：`loop/state.py:158-246`。

---

## §2 契约逐项差距

判定口径：✅ 已满足；◐ 部分满足（有等价机制但语义/身份缺失）；❌ 缺失。

### 2.1 §2 核心概念

| 契约要求 | 现状（file:line） | 差距 | 需要改造的位置 |
|---|---|---|---|
| 2.1 Block 表达稳定身份、语义类型、逻辑区域、注入位置、内容版本、指纹、来源、信任/权威、生命周期、更新策略、压缩策略 | `ContextBlock` 仅 `ContextMessage` + `token_estimate`（`contracts/context.py:499-585`）；身份隐含在 `source.ref_id`（`builder.py:863-879`） | ❌ 无 zone/placement/order/lifecycle/update_policy/authority/compression_policy；`token_estimate` 不是内容指纹（内容指纹仅 tool 结果有 digest，`provenance.py:14-25`） | 扩展 `contracts/context.py:ContextBlock`（新增可选字段，保持 `from_dict` 向后兼容）；`builder._block` 填充 |
| 2.2 ContextContribution 为「贡献请求」，不是最终消息，也不直接改 Snapshot | 现有动态贡献 = `ContextFragment`（`contracts/context.py:1194-1237`），结果只是候选，由 builder 去重/预算/装配（`lifecycle/kernel.py:148-171` 注释明确）；fragment 无「变更请求」语义 | ◐ 只有 ADD；无 SUPERSEDE/REPLACE/REMOVE 请求形态 | 在 `contracts/context.py` 增加轻量 `ContextContribution{source, target_ref?, update_policy, fragment|payload}`，或给 `ContextFragment` 加 `update_policy`/`supersedes` |
| 2.3 Registry 管理来源/位置/触发/权限/执行顺序，不存正文、不执行模型调用 | Lifecycle `ExtensionRegistry`（`lifecycle/registry.py:172-234`）只登记 6 个扩展点；`ExtensionRegistration` 有 `extension_id/version/point/order/match/timeout_ms/singleton/required/handler`（:114-169） | ◐ 没有 context 专用注册元数据；`order` 是调用顺序，不是注入顺序 | `lifecycle/registry.py` 增加可选 `context_rule` 字段；match 复用 `run_kind/capability/action`；`context.contribute` 额外携带 placement/lifecycle/update 策略 |
| 2.4 ContextBaseline 有版本与变更原因 | 只有 `ContextSourceManifest` 8 个版本串（`contracts/context.py:588-668`）+ 会话级 `baseline_tool_definitions_version`、`baseline_fragment_versions`（`engine.py:440-442, 6318-6324, 6743-6803`） | ◐ 无 baseline 对象/ID；变更原因只在日志与失败码（`context_baseline_changed`） | 在 Snapshot/SourceManifest 增加 `baseline_id` 与 `baseline_reason`；由 Runtime 在冻结/重基线时提交 |
| 2.5 Projection 可选择/排序/过滤/裁剪/折叠/摘要替换，且不改原文 | 已有三处「投影」：应用层会话投影（`context_projection.py:67-139`）、builder 内选择/裁剪（`builder.py:550-795`）、摘要替换（ADR-0028） | ◐ 投影没有显式身份/版本；折叠（collapse）不存在 | 显式化 `ContextProjection`（可在 build_metadata 记录 projection 版本），勿再建第二套存储 |
| 2.6 Snapshot 关联 Model Call/Run/Session/Baseline/有效 Block 顺序/注入与压缩决策/Token/渲染记录；不可原地修改 | Snapshot 有 run/model_call id、blocks、budget_assessment、source_versions（`contracts/context.py:883-1013`）；frozen dataclass；渲染记录只有 `ModelRequestEvidence` 在适配器（`contracts/models.py:448-489`） | ◐ 缺 baseline 关联、缺 placement/order 记录、缺渲染记录反向引用（Adapter 侧证据未回挂 snapshot） | 扩展 Snapshot 字段；把 `ModelRequestEvidence` 的 request/messages hash 写回 snapshot 或事件 |

### 2.2 §3 三区域与 §6 Injection Point

| 契约要求 | 现状（file:line） | 差距 | 需要改造的位置 |
|---|---|---|---|
| 逻辑三区域（Static/Semi-static/Dynamic） | 全仓库 grep 无 `zone`/`placement`（Core/应用/适配器均无命中）；实际顺序是 `_plan.ordered()` 硬编码：instruction → 选中历史 → 当前用户 → 引用块 → 工具块 → memory → fragment（`context/builder.py:550-559`） | ❌ 无区域概念，只有「实际消息顺序」 | 定义 `ContextZone` + `InjectionPoint` 枚举；`_plan` 组装改为按 placement 插槽归并 |
| §3.1 Static：base/profile/trust boundary/extension protocol instructions、稳定工具定义 | system prompt 是单个字符串（`builder.py:185-202, 455-467`）；工具定义在 snapshot 中冻结（`engine.py:6003-6024`） | ◐ 工具定义部分满足；指令无组件身份 | 见 §2.3 |
| §3.2 Semi-static：用户配置 prompt、Session 配置、摘要/索引、已提交历史；Run 开始冻结 | 历史 + 摘要/索引由应用层投影后作为 `history` 传入（`engine.py:6094-6106`；`context_projection.py:67-139`）；冻结靠 `SessionHistoryAccess.ensure_current`（`ports/session_history.py:10-19`，`engine.py:6200-6202`） | ◐ 无「区域冻结版本」，只有消息级digest 校验；Session Summary/Index 是普通 SESSION_SUMMARY/SESSION_INDEX 消息 | 引入区域版本 + placement；投影来源升级为 contributor 或显式 baseline 输入 |
| §3.3 Dynamic：当前输入、引用附件、assistant 消息、tool call/result、Mailbox、subagent result、memory、activated prompt、runtime control | 当前输入/引用/tool 交换/memory/fragment 均已存在，但都平铺在同一 block 列表（`builder.py:476-559`）；subagent 结果以 `_child_context_observation` 注入（`runtime/recovery.py:92, 144`）；runtime control 只有 run budget notice 与 controller notes（`builder.py:63-90, 462-467`） | ◐ 有内容无区域/位置；Mailbox 完全没有 | 同上；Mailbox 见 2.12 |
| §6 预定义注入位置（static.system.before/after、semi_static.before/after_history、dynamic.before/after_user_input、append） | 无任何位置枚举；只有 `ordered()` 固定序列；默认动态位置等价于「tool/memory/fragment 之后」 | ❌ 完全缺失；贡献者无法选择位置 | 新增 `InjectionPoint` 枚举与 `ContextRegistration.placement`；builder 插槽化；默认 `dynamic.append` |
| §6 对静态/半静态区域更新必须注册允许 + Runtime 校验 + 可识别被改组件 + 记录变化 + 不改已发送 Snapshot | 半静态更新只有摘要替换路径（ADR-0028），无注册允许机制；`baseline_fragment_versions` 变化会 fail-closed（`engine.py:6018-6024, 6653`） | ❌ 无更新许可校验与变化记录 | Runtime 校验层（`_contribute_context`）+ 新 baseline 事件 |
| §6 位置是内部元数据，不自动发给模型 | 现无位置，故无泄漏；未来需保证渲染器不输出 placement | — | Adapter 渲染契约（`contracts/models.py` 渲染边界） |

### 2.3 §4 System Prompt 组件化

| 契约要求 | 现状（file:line） | 差距 | 需要改造的位置 |
|---|---|---|---|
| 不得提前合并为不可区分字符串；Base/Profile/Configured/Trust Boundary/Extension Protocol 各有独立来源、稳定身份、版本；合并由 Model Adapter 完成 | 所有指令地址都是单个 `system_instruction: str`：`ContextBuilder` 字段（`builder.py:185-202`）；Host 硬编码演示句（`harness_host/composition.py:457-470`）；应用层按 purpose 整串传入（`harness_application/assist.py:631`）；Loop continuation 追加（`engine.py:5945-5954`）；摘要用另一套整串（`engine.py:5231-5249`）；Profile 直接替换整串（`engine.py:5928-5932`） | ❌ 无组件化；版本只有 `policy_template_version=digest({policy_version, template_digest})`（`engine.py:6682-6740`）间接表达 | 在 `contracts/context.py` 增加 `InstructionComponent{component_id, kind, trust, text, version}` 列表；`ContextBuilder` 收组件而非字符串；Adapter 负责最终拼接（`chat_completions.py` 渲染点） |
| Budget/Continuation/Controller Notes 优先用动态控制信息表达；不支持时允许顶层 System 更新并记录前缀变化 | 三者全部拼进 system prompt（`builder.py:63-90, 460-467`；`engine.py:5945-5954`） | ◐ 有前缀变化，但无「兼容策略」标记；hash 版本靠 `context-input-vN` 粗粒度表达 | 同上；在 build_metadata 记录 `system_prefix_changed`/原因 |

### 2.4 §5 上下文贡献与统一注册

| 契约要求 | 现状（file:line） | 差距 | 需要改造的位置 |
|---|---|---|---|
| 来源统一注册（Core 原生/Profile/Provider/Prompt Registry/Memory/Workflow/Hook） | 动态来源统一走 `context.contribute`（ADR-0033）：`ports/context_contributor.py:40-49`；Host 装配 `context_contributors`（`composition.py:359-381`，`build_approval_lifecycle` 内 :235-239）；`required_contributors` 排在普通 contributor 前（ADR-0033） | ◐ 只统一了「动态贡献」；原生 Static/Semi-static 来源（system prompt、历史投影、工具定义）不在注册表内 | `lifecycle/registry.py` 扩展注册信息；原生模块也登记 placement（不必走 Hook） |
| 注册信息：Source ID / 语义类型 / Trigger / Placement / Order / Lifecycle / Refresh / Update / Authority / Compression | `ExtensionRegistration` 只有 extension_id/version/point/order/match/timeout/singleton/required（`lifecycle/registry.py:114-169`） | ❌ 除 Source ID/Trigger/Order 外全部缺失 | 增加 `ContextSourceRule`（可放在 `contracts/context.py`，字段见上） |
| 注册时机：组合、Profile 初始化或 Run 准入；Run 使用规则版本可识别；运行中不得由模型/外部数据决定位置权限 | Host 组合期注册并 `freeze()`（`lifecycle/registry.py:172-234`；`composition.py:359-381`）；Run 侧无规则版本 | ◐ 冻结/禁止运行期变更已有；无规则版本号进 Snapshot | 规则版本进 `ContextSourceManifest`/`build_metadata` |
| 职责：Registry 管规则；Runtime 控时机/校验/顺序/去重/持久化；Builder 生成投影；来源不改已提交 Snapshot | 现状分工基本一致：Kernel 管调用与诊断（`kernel.py:524-649`），Runtime 做 allowlist/过期/重复/移除校验（`engine.py:6594-6680`），Builder 装配（`builder.py:407-813`） | ✅ 职责边界已符合 | 保持 |

### 2.5 §9 更新策略与生命周期

| 契约要求 | 现状 | 差距 | 需要改造的位置 |
|---|---|---|---|
| FROZEN/APPEND/SUPERSEDE/REPLACE/REMOVE | grep 无 `SUPERSEDE/FROZEN/update_policy`；等价行为零散：工具定义 FROZEN（`engine.py:6018-6024`）、fragment 过期/移除（`:6639-6660`）、摘要 REPLACE 历史（ADR-0028）、memory 以 SUPERSEDED 状态存在但属 Memory 域（`contracts/memory.py:41`） | ❌ 无语义枚举、无统一执行路径；`REMOVE` 只在 fragment 校验层、无法表达「组件从投影失效」 | `ContextSourceRule.update_policy` + builder 投影阶段执行；Runtime 记录变更原因 |
| 生命周期 Global/Profile/Session/Run/Task/Call | 隐式存在：Global≈Host 构造 builder；Profile≈覆盖 system prompt；Session≈history 投影；Run≈exchange/observations；Call≈当前用户输入/预算通知；Task 无对应（`contracts/context.py` 全库无 Task 生命周期） | ❌ 无枚举，Task 缺失 | 同上加 `LifecycleScope` 枚举；Task 作用域可先映射到 Run（若 Task Run 概念存在，见 `runtime/commands.py` reserve task run） |
| 生命周期与更新策略独立、所有更新有稳定身份/原因/来源；安全撤销立即生效 | fragment 校验有 expires/removed/conflict 原因（`engine.py:6639-6660`）；上下文级撤销只有 `ensure_current` 失败（`session_history.py`） | ◐ 只有零散原因码，无统一「更新记录」 | 新 baseline/update 事件（复用 projector 模式） |

### 2.6 §10 ContextBuilder 组装契约

| 契约要求 | 现状（file:line） | 差距 | 需要改造的位置 |
|---|---|---|---|
| 组装顺序：读基线→读当前 Run 消息→收贡献→解析位置与顺序→生命周期/去重/更新→构建投影→评估预算→压缩计划→最终校验→不可变 Snapshot | `_plan` 的当前顺序：校验 tool pairing → 分 turn → memory/fragment 唯一性与路径冲突检查 → 拼 instruction/current/引用 → 选历史 → 工具块（exchange 优先，否则 observations 经 tool_envelope）→ ordered 固定段序 → 预算裁剪分阶段（tool→history→memory→fragment）→ 再次 pairing 校验 → hash（`builder.py:407-795`） | ◐ 步骤 5「解析位置与顺序」不存在；其余基本对应；压缩计划是即时裁剪而非「计划对象」 | 拆出 `ContextAssemblyPlan`（含 placement 排序、压缩计划列表），使 §11 的 L1–L3 可编排、可记录 |
| 确定性；无外部副作用；不得改状态机/扩权/确认邮箱/调模型/删 Journal/依赖业务 | builder 为纯函数式（无 I/O，`builder.py:185-202`）；摘要模型调用在 Runtime（`engine.py:5191-5320`）；无业务依赖 | ✅ 符合 | 保持；新增 placement 也必须是纯数据 |

### 2.7 §11 渐进式压缩 L1–L4

| 契约要求 | 现状（file:line） | 差距 | 需要改造的位置 |
|---|---|---|---|
| 区分原始记录与模型输入投影；先保稳定前缀；分级升级、有目标预算/最大尝试/失败策略 | 原文在 Journal/Artifact/Transcript；投影裁剪只改内存 Snapshot（`builder.py`）；预算压力评估 `budget.py:70-129`（80% 触发） | ◐ 无「最大尝试/压缩计划/升级顺序」显式编排；升级只有「预算不够继续裁」 | `ContextAssemblyPlan` + 压缩策略版本 |
| L1 Snip：占位符替换、保留身份与原文引用、不破坏工具配对、不只看年龄 | 无 Snip 级别实现；最接近的是工具块压缩（`builder.py:625-646`）与历史 turn 压缩（`:686-699`），均为「按 token 重排后压缩」，非占位符；`truncation_actions` 只记录 `"{policy_version}:{ref_id}"`（:642） | ❌ 无占位符语义、无「省略」声明、无原文引用回链 | 新增 Snip 投影：block 身份 + placeholder + original_ref；复用 `tool_result.read`/expand 作为回读路径 |
| L2 Microcompact：字段裁剪/条目限制/文本截断/去重/类型投影；确定性；支持注册专属压缩器；可进入前压缩 | `DeterministicCompactor`（`context/compaction.py:85-93`，policy_version `extractive-v1`）→ `extractive_summary`（:75-81）→ `structured_summary`（:59-72：JSON 字段保留、单值 25 项、字符串 120、深度 8、文本首 96 + `[...lossy extract...]` + 尾 64） | ◐ 压缩策略是单一函数、无按来源注册；无去重；`structured_summary` 未暴露注册点 | 把 compactor 改为按 `SourceKind`/extension 的注册表（`ContextSourceRule.compression_policy`）；保留 `extractive-v1` 作为默认 |
| L3 Collapse：多组件折叠、保存折叠身份/覆盖范围/原文引用/有效表示/策略版本；可恢复读时投影 | 无 Collapse 类型与实现；`ContextSummaryCandidate` 是 LLM 摘要候选（`contracts/context.py:835-848`），不是折叠 | ❌ 完全缺失 | 新增 `CollapseProjection`（建议放 `contracts/compaction.py` 或 `contracts/context.py`），记录 covered block/event refs；Snapshot 引用折叠产物 |
| L4 Autocompact：受控独立模型调用、单独 Usage、保任务/指令/未完成交换、记录覆盖范围与索引映射、新基线版本、支持恢复 | 已有完整闭环：主动摘要前置条件与预算评估（`engine.py:4987-5152`）、摘要 Snapshot 构建与请求（`:5191-5320`）、四类 fact + 事件、Loop 状态（`loop/state.py:158-246`）、同 Run 生效（ADR-0028，`engine.py:6324, 6653`）、恢复基线（`:6743-6803`） | ◐ 功能闭环，但：Snapshot 不记录 baseline id；摘要 prompt 为硬编码长模板（`:5231-5242`）；覆盖范围只到 entry_refs，无「摘要→压缩产物→原文」索引对象 | 摘要请求别名/版本化；baseline id 入 Snapshot；索引落 Journal（见 §2.8） |
| §11.6 升级顺序 Snip→Microcompact→Collapse→Autocompact，达标即停、不无限循环 | 现顺序是「工具块压缩→历史 turn 压缩→排除→memory/fragment 压缩/排除→uncontainable」（`builder.py:625-750`）；L4 由 Runtime 预算评估触发（`budget.py:70-129`） | ◐ 有隐式顺序，无显式策略编排，无「跳过/收益判断」 | 同上 `ContextAssemblyPlan` |

### 2.8 §12 Search / Expand

| 契约要求 | 现状（file:line） | 差距 | 需要改造的位置 |
|---|---|---|---|
| 原文索引：压缩产物 ID、原 Block/Event ID、范围、作用域、类型、检索元数据、版本；可多级解析 | 有 Session Summary→`covered_entry_refs`（`context_projection.py:91-125`；`facts.py:187, 718-720`）；工具结果→artifact/journal（`artifacts.py`、`provenance.py`）；压缩事件**刻意**不带 refs（ADR-0026，`contracts/compaction.py:29-43`） | ❌ 无「压缩产物→原始 block/event 范围」的持久索引；Collapse/Snip 无产物身份 | 新增压缩产物索引记录（Journal fact 或事件扩展），字段按 §12.1 |
| Search：返回有限匹配摘要/来源/可展开引用 | `session.conversation.search`（`conversation_search.py:24, 50-157`；`service.py:2104-2129`），限 10 条、snippet 600 字符 | ◐ 只搜 Session 原文，不搜「被压缩产物」 | 扩展该能力的查询范围或新增 op（复用同一 capability，不建 DB） |
| Expand：按合法引用读原文/受控范围，作为新动态贡献或工具结果进入当前 Run，不改摘要、不重插全部历史 | `session.conversation.expand`（`conversation_search.py:174-303`；`service.py:2131-2160`）与 `tool_result.read`（`tool_result_read.py:42-211`） | ◐ 两个展开入口已存在且限长；无「摘要产物引用」展开 | 扩展 entry_ref 命名空间（如 `summary:vN`/`collapse:...`）映射到已有存储 |
| 复用 Session History Reader/Journal/Artifact/Memory；当前 Run 被压缩信息不得依赖未完成长期记忆 | 全部复用已有：`SessionHistoryAccess`、Journal、Artifact、Transcript | ✅ 边界符合 | 保持 |
| 权限校验、原文删除/失效明确不可恢复 | 两工具均要求 `session:read`/run 授权（`conversation_search.py:99-157, 231-303`；`tool_result_read.py` 错误码含 `artifact_unavailable`/`permission_denied`） | ✅ 基本符合 | 保持并向压缩产物扩展 |

### 2.9 §13 缓存稳定性

| 契约要求 | 现状（file:line） | 差距 | 需要改造的位置 |
|---|---|---|---|
| 静态稳定、半静态 Run 内冻结、动态追加、工具 schema 顺序稳定、不重复注入、不每 Step 重取 | 工具定义首次冻结并强校验（`engine.py:6003-6024`）；半静态靠 `ensure_current`（`ports/session_history.py`）；去重：同一 source 不得经两条路径（`builder.py:441-454`）、fragment ref 唯一（`engine.py:6642`） | ◐ 静态区目前是字符串、无版本；「不每 Step 重取」无显式约束（memory 每 call 查询，`engine.py:6043-6077`） | 区域版本 + 贡献缓存；贡献结果只在变化时重取 |
| Adapter 负责协议渲染/工具渲染/指令权威/供应商缓存配置/请求指纹/Usage | 已实现：`prompt_cache_key` 按 run 生成（`chat_completions.py:804-806`）、请求/消息/系统/tools 哈希（`contracts/models.py:448-489`）、Usage 解析（`:1344-1381`） | ✅ 符合 | 保持；组件化后用 `system_prompt_hash` 分段表达 |
| 综合评估总输入/缓存读/未命中/写/压缩消耗/调用次数/成本延迟/质量；不得为缓存保留无用内容 | 有 Usage/cache token 字段（`contracts/models.py:289-321`）与事件白名单（`contracts/events.py:330-332`），benchmark 有 cache-v1 相关测试（`backend/tests/harness/benchmark/test_context_cache_pipeline.py` 等，未逐条执行） | ◐ 指标较全；「压缩模型消耗」未单独计入预算/指标（摘要 usage 与主调用分列，但无聚合口径确认——**未验证**） | 指标聚合层（Cost/Usage 汇总），不属 Core 装配 |

### 2.10 §14 持久化与恢复

| 契约要求 | 现状（file:line） | 差距 | 需要改造的位置 |
|---|---|---|---|
| 恢复：冻结基线版本、已接受贡献、动态顺序、工具交换、压缩投影、摘要与索引、已提交 Snapshot；不得重复注入 | `RunJournalPort` 无 snapshot/context 持久化方法（`ports/journal.py:36-119`）；Snapshot 只存内存 `session.snapshots`（`engine.py:6259-6260`）；恢复时 `_restore_context_baseline` 只恢复 tool version 与 latest fragment versions（`:6743-6803`）；事件里只有 `context_snapshot_ref`/`context_snapshot_hash`（`events/projector.py:445-446`、`run_inspector.py:1030-1040`） | ❌ 已提交 Snapshot 正文不可从 Journal 恢复；动态消息顺序靠 Session 投影重建；无「已接受贡献」持久记录 | 在 Journal 增补快照摘要记录（blocks 引用 + hash + manifest，不存全文）；恢复路径复用 ADR-0028 baseline |
| 不重复保存完整正文；允许不可变引用/内容寻址/差异 | 已有 artifact 内容寻址（`artifacts.py:28-29`）、tool envelope digest（`provenance.py`） | ✅ 机制可复用 | 索引与快照都用引用 |
| 恢复时不得重跑 Hook 重复注入 | fragment 有 baseline 版本校验与 current 校验（`engine.py:6639-6660`） | ◐ 有 fragment 级保护；无 snapshot 级「已提交则跳过贡献」 | 恢复路径以 Journal 事实为准（ADR-0026 模式） |

### 2.11 §8 Mailbox 预留

| 契约要求 | 现状 | 差距 |
|---|---|---|
| 原生消息语义、默认动态尾部注入、来源与消息身份、发送者/接收者/任务作用域、去重与恢复、压缩与保留、生命周期观测 | 全仓库（`backend/src`）grep `mailbox` **零命中**；`SourceKind` 无 mailbox 类型（`contracts/context.py:47-69`）；无发送者/接收者/去重语义 | ❌ 完全没有预留。最小预留应在 `contracts/context.py` 增加 `SourceKind.MAILBOX`（或 `ContextMessageKind`）+ 动态尾部 placement + 消息身份字段骨架，不实现路由 |

---

## §3 可复用组件与扩展点清单

1. **Registry 挂在 Lifecycle 层，不新建第二套注册表。** `ExtensionRegistry`（`lifecycle/registry.py:172-234`）已具备 append-only、freeze、`(order, extension_id)` 稳定排序、`match`、`required`、超时与诊断。建议给 `ExtensionRegistration` 增加可选 `context_rule: ContextSourceRule | None`，仅在 `point == CONTEXT_CONTRIBUTE` 时由 `LifecycleKernel.contribute_context` 校验并透传；`ContextSourceRule` 放 `contracts/context.py`（Source ID/语义类型/Trigger/Placement/Order/Lifecycle/Refresh/Update/Authority/Compression）。这样不改变 6 个扩展点的语义，也不破坏 ADR-0033。
2. **Builder 的组装循环插槽化。** 现在 `_plan.ordered()`（`builder.py:550-559`）是固定段序，裁剪在 `:625-750` 按段顺序进行。建议抽出 `ContextAssemblyPlan`：先按 placement 把「指令组件 / 历史段 / 当前输入 / 引用 / 工具交换 / memory / fragment / 原生静态贡献」归类，再在同一插槽内用 `(order, extension_id)` 稳定排序；渲染仍复用 `_block`/`ContextMessage`（`builder.py:863-879`），避免新增消息类型。默认行为可由「无 placement 的旧输入走旧顺序」保证零回归。
3. **类型扩展而非新建。** 扩展 `contracts/context.py` 中的 `ContextBlock`（zone/placement/lifecycle/update_policy/source_version）、`ContextSnapshot`（baseline_id/assembly 版本）、`ContextSourceManifest`（registration 版本）；`ContextFragment` 增加可选 `update_policy`/`supersedes`。不要另造 Block/Snapshot。`ContextBuildRequest`（`contracts/context.py:684-788`）目前在 `src/` 无任何消费者（仅 `contracts/__init__.py:47,226` 导出），是现成的「builder 输入契约」位置：要么消费它（推荐），要么删除，避免出现第三个入口。
4. **压缩层复用与两级化。** 保留 `DeterministicCompactor` + `extractive-v1` 作为 L2 默认；新增「按来源的压缩器注册」挂在 `ContextSourceRule.compression_policy`；新增 `CollapseProjection`（L3）与 `SnipProjection`（L1）作为「投影产物」类型，由 Snapshot 引用，不新建存储。压缩事件复用 `contracts/compaction.py` 的四段状态机；但 §12.1 需要 refs，而 ADR-0026 payload 白名单刻意禁止 refs（`contracts/compaction.py:29-43`），需要新增独立「压缩产物索引」记录（Journal fact 或新事件类型），不要改 ADR-0026 的隐私口径。
5. **Search/Expand 复用现有工具，不建新库。** `session.conversation.search/expand`（`conversation_search.py:24,174`）与 `tool_result.read`（`tool_result_read.py:42-211`）已覆盖原文与工具结果；扩展的是引用命名空间与授权校验，不是存储。应用层 `SessionContextProjection`（`context_projection.py:67-272`）应作为 Semi-static 的输入提供者（可作为 required contributor 注册），不要在 Core 内再实现一遍会话投影。
6. **避免重复存储/重复抽象的三个具体点：**
   - 不要为 Context 新建数据库/文件存储：复用 Journal（事实）、Artifact（内容寻址，`artifacts.py:80-152`）、Transcript（会话条目）。
   - 不要把 `ContextBlock` 再包一层「ContextItem」：zone/placement 直接作为 block 元数据，渲染时丢弃。
   - 不要为静态指令另建 Prompt Registry：先让 `ContextBuilder` 接受组件列表，Profile/Configured 指令从现有 `contracts/profile.py:367` 与 `harness_application/assist.py:631` 的字符串拆出（拆分点最小），再决定是否引入宿主级模板表。
7. **确定性 hash 政策的挂点。** `hash_inputs`（`builder.py:815-845`）目前只覆盖 messages/工具定义/reserved_output/source_versions，且版本号 `context-input-v2..v5` 由「是否 exchange、是否带 source_versions」决定（`:951-963`）。任何改变消息内容或顺序的改造（placement 会让消息顺序改变）都必须升到 `context-input-v6`，并同步 golden fixture（见 §4.1）。

---

## §4 风险与影响

### 4.1 契约/fixture/确定性（最高风险）

- **hash 与 golden fixture 会被打破。** `vertical_slice.json:412` 固定 `snapshot_hash`；`test_core_v2_reasoning_context.py:77,200,222,353,365` 断言 `hash_policy_version` 为 v2/v4/v5；`test_batch08_snapshot.py:49-110` 直接对 `hash_inputs` 断言。任何 placement 插槽化/指令组件化都会改变 messages 顺序或内容 → 必须显式升 `context-input-v6`，并一次性更新 fixture、相关断言与 `ContextSourceManifest`（`context_source_manifest_w9.json` 的字段集）。这是「先做类型/契约，再做装配」的直接理由。
- **工具配对是强不变量。** `_validate_tool_pairing`（`builder.py:965-985`，调用点 :753）要求 tool result 必须有匹配的 assistant tool call 且 call id 唯一；`_protocol_exchange`（`engine.py:5661`）走「primary path」时只允许对 role TOOL 的块做压缩（`builder.py:625-646`）。L1 Snip / L3 Collapse 若作用在工具块上，必须保留 assistant/tool 相邻与 id 对应，否则会出现 `invalid_context_sources` 或供应商协议错误。
- **确定性依赖稳定排序。** 现有 `ordered()` 用显式 sorted（`builder.py:550-559`）、`history_turns` 按 USER 切分（`context/selection.py:11-18`）。新增注册表迭代必须用 `(placement, order, extension_id)` 全序，禁止依赖 dict/set 迭代顺序，否则同输入不同 Snapshot hash，直接违反 §7.3/§10。
- **已提交 Snapshot 不可变 + 现在只存内存。** `session.snapshots.append`（`engine.py:6259-6260`）与 `ModelRequest` 均在内存；Journal 只留 ref/hash（`events/projector.py:445-446`）。引入持久化会触及 Journal schema、事件 payload 白名单与恢复路径（`engine.py:3444-3450` 已从 start event 读 ref），必须与 `contracts/events.py` 白名单同步升级，否则事件投影校验会拒绝新字段。
- **baseline 严格等值会导致误失败。** `session.baseline_tool_definitions_version` 任何变化即 `context_baseline_changed`（`engine.py:6018-6024`），fragment 缺失即 `context_source_removed`（`:6653`）。Static/Semi-static 区域一旦加入动态贡献，必须同时扩展 baseline 版本定义与失败语义，否则启动即失败。

### 4.2 与 ADR-0033/0026/0028/0032 的兼容

- **ADR-0033（统一 context.contribute）**：ContextContributor 是唯一动态贡献接口，`derive_context_provider_request` 已保留契约类型（`context/builder.py:107-139`）。扩展点应加在「注册元数据 + builder 插槽」，不要恢复被删除的独立 `ContextProvider` Port；`required` 失败仍走 `ContextSourceUnavailable` 终止（`kernel.py:592-597`）。风险是「有 contributor 就不走 MemoryReader」（`engine.py:6078-6083`）这一互斥：把 Memory 注册为 required contributor 后，behavior 会变化，需要契约测试覆盖。
- **ADR-0026（压缩 operation/事件）**：payload 白名单禁 refs/摘要正文（`contracts/compaction.py:29-43`）。§12.1 的索引需求不能塞进这四个事件，否则破坏隐私口径与本 ADR；应新增独立索引事实并复用 `events/projector.py` 模式。`context.compaction.*` 的 `trigger_ref` 语义（model_call_id 或 summary request fact id）必须保持。
- **ADR-0028（同 Run 摘要生效 + expand 回读）**：摘要替换是「投影替换」，不是删除；`covered_entry_refs` 是唯一原文映射（`context_projection.py:98-125`）。L3 Collapse 必须沿用「投影层替换 + 原文引用」模型，否则会与「不得形成摘要套摘要」冲突；摘要 hardcoded 模板（`engine.py:5231-5242`）也会成为指令组件化的首批改造对象，需同步改摘要快照 hash 断言（`test_core_v3_*`）。
- **ADR-0032（预算驱动摘要）**：summary_request 由应用层恒为 None（`context_projection.py:128`），摘要只由 Runtime `llm_summary_required` 触发（`engine.py:5068-5091`）。新增 L3 Collapse 必须同样「预算驱动、Runtime 调度」，不得让 Builder/应用层自行请求摘要，否则回退到 E 类问题。
- **ADR-0027（evaluate/build 共享 _plan）**：`evaluate()` 与 `build()` 共用 `_plan` 是评估与装配一致性的根基（`builder.py:369-405`）。插槽化改造必须保持单一路径，不能给 evaluate 单独实现一份「预演」。

### 4.3 性能

- `_plan` 当前对候选集合反复 `cost_of()`（`builder.py:561-574`），历史 turn 循环为倒序逐 turn 重算（`:686-699`），fragment/memory 亦逐块重算（`:701-750`）。加入 placement 与更多来源后，若仍按「每次重算全量成本」实现，会变成 O(来源数 × 块数²) 的 token 估算（当前估算本身是 bytes/字符计数，单次不贵但次数多）。建议在插槽化时预计算每块成本与累计前缀成本，保持现有裁剪语义。
- 摘要/压缩若新增独立模型调用，必须继续通过 `budget.start_model` 与独立 Usage 记录（ADR-0026/`engine.py:6231-6241`、`:5309-5320`），否则会破坏「摘要模型消耗单独统计」。

### 4.4 测试影响面（需在 Batch 内显式点名）

- 契约/装配：`tests/harness/acceptance/test_core_v2_reasoning_context.py`、`test_batch08_snapshot.py`、`test_batch02_vertical_slice.py`、`tests/harness/contracts/test_context_*.py`、`test_core_v2_context_provenance.py`、`test_core_v2_run_budget_notice.py`。
- 长上下文/压缩：`tests/harness/acceptance/test_batch08_long_context.py`、`test_core_v3_compaction_runtime.py`、`test_core_v3_compaction_recovery.py`、`test_core_v3_long_run_context.py`、`tests/harness/security/test_context_compaction_privacy.py`、`test_p5_context_contribution.py`。
- 恢复/基线：`tests/harness/integration/test_context_baseline.py`、`test_core_v2_observation_restart.py`、`test_core_v3_cache_and_usage.py`。
- fixture：`tests/harness/fixtures/contracts/context_source_manifest_w9.json`（当前 8 字段 + `compaction_policy_version: "extractive-v1"`）、`vertical_slice.json:412`。

---

## §5 建议的最小 Batch 拆分

原则：先类型/契约，后装配；先纯函数与离线测试，后 Runtime 接线；先不改变现有行为，再逐个开关。

| Batch | 内容 | 文件范围（相对 `backend/src`） | 依赖/并行 |
|---|---|---|---|
| **B1（必须先做）** 契约与类型骨架 | ① `ContextZone`/`InjectionPoint`/`LifecycleScope`/`UpdatePolicy` 枚举；② `ContextSourceRule`（注册元数据）；③ `ContextBlock` 可选元数据、`ContextSnapshot.baseline_id`/`assembly_version`；④ `SourceKind.MAILBOX` 预留 + 动态尾部默认位置；⑤ `ContextContribution` 轻量类型；⑥ `ContextBuildRequest` 要么消费要么删除 | `harness_core/contracts/context.py`、`harness_core/contracts/__init__.py`、`harness_core/contracts/compaction.py`（仅类型，不改实现） | 无；其余全部依赖它。必须同步 `tests/harness/contracts/test_context_provider.py` 的 `from_dict` 兼容断言 |
| **B2** Builder 插槽化（零回归） | `_plan` 拆出 `ContextAssemblyPlan`；`ordered()` 改为「默认策略：无 placement 时旧顺序」；放置映射表；预计算成本；升 `context-input-v6` 与 `hash_inputs` 政策 | `harness_core/context/builder.py`、`harness_core/context/selection.py`、`tests/harness/fixtures/contracts/vertical_slice.json`、`tests/harness/acceptance/test_core_v2_reasoning_context.py`、`test_batch08_snapshot.py` | 依赖 B1；B2 与 B3 可并行（不同文件），但 B2 的 placement 排序需要 B1 枚举 |
| **B3** Registry 元数据与 Runtime 校验 | `ExtensionRegistration.context_rule`；`LifecycleKernel.contribute_context` 传递 placement/lifecycle/update；`engine._contribute_context` 按规则校验（来源/位置/权威/生命周期）；规则版本进 manifest | `harness_core/lifecycle/registry.py`、`harness_core/lifecycle/kernel.py`、`harness_core/runtime/engine.py`（`_contribute_context`/`_source_manifest`）、`harness_host/composition.py` | 依赖 B1；与 B2 并行；改 engine 的测试（`test_context_provider.py`/`test_p5_context_contribution.py`） |
| **B4** System Prompt 组件化 | `InstructionComponent` 类型；`ContextBuilder` 接受组件列表并保留旧 `system_instruction` 兼容构造；`engine`/`composition`/`assist` 拆分调用点；Adapter 负责最终拼接与分段 hash | `harness_core/contracts/context.py`（若 B1 未放）、`harness_core/context/builder.py`、`harness_core/runtime/engine.py:5927-5954, 5231-5249`、`harness_host/composition.py:457-470`、`harness_application/assist.py:631`、`harness_adapters/model/chat_completions.py` | 依赖 B1；与 B2 有 builder 文件重叠 → 串行或同一人。测试：`test_context_controller_notes.py`、`test_core_v2_run_budget_notice.py`、摘要测试 |
| **B5** L1/L2/L3 与压缩产物索引 | compactor 注册（按 source）；`SnipProjection`/`CollapseProjection`；压缩产物→原始 refs 索引（Journal fact/新事件）；Search/Expand 引用命名空间扩展；`ContextAssemblyPlan` 编排升级顺序 | `harness_core/context/compaction.py`、`harness_core/context/builder.py`、`harness_core/contracts/compaction.py`、`harness_core/contracts/context.py`、`harness_core/loop/facts.py`、`harness_core/events/projector.py`、`harness_core/contracts/events.py`、`harness_adapters/conversation_search.py`、`harness_application/sessions/service.py` | 依赖 B2（编排）；与 B6 并行；隐私测试 `test_context_compaction_privacy.py` |
| **B6** 持久化与恢复 + 观测 | Journal 快照摘要记录与恢复路径；`context_snapshot`/baseline 事件字段；Inspector 只消费不改装（§15 边界）；恢复后不得重跑贡献 | `harness_core/ports/journal.py`、`harness_core/contracts/journal.py`、`harness_core/runtime/engine.py`（`_restore_context_baseline`/`_call_model` 尾段）、`harness_core/events/projector.py`、`harness_host/run_inspector*.py` | 依赖 B2/B3；Inspector 只读校验可最后做 |
| **B7** 验收与基线 | benchmark 场景补齐（Snip/Microcompact/Collapse/Autocompact/Search-Expand/Mailbox 模拟/暂停恢复）；cache-v1 对比；fixture/版本升级记录 | `backend/tests/harness/**`、`backend/docs`/`docs/reports`（按仓库规范） | 依赖全部；不阻塞 B1–B6 实施 |

**建议的第一个 Batch 范围（文件级）**：`harness_core/contracts/context.py` + `harness_core/contracts/__init__.py` + `harness_core/contracts/compaction.py`（仅类型）+ 对应契约测试（`tests/harness/contracts/test_context_provider.py`、`test_core_v2_context_provenance.py`）。判断标准：新增字段全部可选且 `from_dict` 向后兼容；现有 fixture 与 golden hash 不变；不触碰 builder/runtime 行为。

---

## 附录 A：关键文件索引（本次审计实际读取）

- 契约：`docs/contracts/context-management-v1.md`（§2–§18，799 行）；`docs/contracts/harness-lifecycle-extensions-v1.md`
- Context 核心：`context/{builder,budget,compaction,provenance,selection,tokens,window}.py`、`context/__init__.py`（仅 docstring）
- 契约类型：`contracts/context.py`、`contracts/compaction.py`、`contracts/artifacts.py`、`contracts/models.py`（ModelRequest/Evidence/Usage）、`contracts/events.py`
- Ports：`ports/context_contributor.py`、`ports/journal.py`、`ports/session_history.py`
- Lifecycle/Runtime：`lifecycle/registry.py`、`lifecycle/kernel.py`、`runtime/engine.py`（`_call_model`/`_contribute_context`/`_source_manifest`/`_summarize_context`/`_restore_context_baseline`）、`runtime/recovery.py`、`loop/facts.py`、`loop/state.py`
- 应用/适配器/Host：`harness_application/sessions/{context_projection,service}.py`、`harness_application/assist.py`、`harness_adapters/{conversation_search,tool_result_read}.py`、`harness_adapters/model/chat_completions.py`、`harness_host/{composition,run_inspector,run_inspector_contract}.py`
- ADR：ADR-0025/0026/0027/0028/0032/0033（`docs/adr/`）
- 测试/fixture：见 §4.4

## 附录 B：未验证 / 待确认

1. 摘要模型的实际 Usage 是否已与主调用 Usage 在报表层聚合（仅确认字段与事件存在，未核对聚合口径）。
2. `context_baseline_changed` 在真实部署（browser_agent BYOK profile）下的触发频率与恢复路径，未运行集成测试。
3. `structured_summary` 的 JSON 字段保留策略对真实 provider payload 的收益，未做 benchmark（仅代码确认）。
4. Inspector 侧是否已有可展示 Snapshot 正文的合法路径（`run_inspector.py:1030-1040` 只读 ref/hash），未逐端点验证。
5. Mailbox 是否在非 Core 层（`otakuneko_*`）已有雏形：grep `mailbox` 在 `backend/src` 零命中，但未检查前端/协议层命名。
