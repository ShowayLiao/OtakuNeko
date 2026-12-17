# ADR-0038：接受 Context Management Contract v1（目标接受 + 分批判验收）

- 状态：Accepted（2026-12-09）
- 日期：2026-12-09
- 接受对象：[Context Management Contract v1](../contracts/context-management-v1.md)
- 依据审计：[审计 A 映射与冲突](../audits/context-management-contract-2026-12-09/01-mapping-and-conflicts.md)、[审计 B 代码差距](../audits/context-management-contract-2026-12-09/02-context-code-audit.md)、[审计 C Runtime/观测/门禁](../audits/context-management-contract-2026-12-09/03-runtime-observability-audit.md)
- 施工计划：[Context Management Contract v1 施工计划](../superpowers/plans/2026-12-09-context-management-v1.md)
- 关联：[ADR-0019](ADR-0019-unified-runtime-task-query-and-context.md)、[ADR-0025](ADR-0025-tool-result-artifact-continuation.md)、[ADR-0026](ADR-0026-compaction-operation-lifecycle-and-events.md)、[ADR-0027](ADR-0027-context-budget-pressure.md)、[ADR-0028](ADR-0028-same-run-auto-compact-and-continuation-boundary.md)、[ADR-0030](ADR-0030-harness-lifecycle-extensions.md)、[ADR-0032](ADR-0032-budget-driven-session-compaction.md)、[ADR-0033](ADR-0033-unified-context-contribution.md)、[ADR-0035](ADR-0035-run-inspector-trace.md)

## 背景

用户于 2026-12-09 提交 Context Management Contract v1 Draft。契约共 18 节，覆盖：上下文三区域、组件化 System Prompt、统一贡献注册、预定义注入位置、Lifecycle Hook、Mailbox 预留、更新策略与生命周期、ContextBuilder 组装职责、四级渐进压缩（Snip/Microcompact/Collapse/Autocompact）、Search/Expand 原文索引、缓存稳定性、持久化恢复、全生命周期观测、Benchmark 验收与 13 条架构不变量；§18 要求“先契约、再审计、再施工”，且不得为每个概念新建独立模块/数据库/Service。

同日的三份只读审计（映射/代码/Runtime 观测，均基于 HEAD `bde3333`）确认：

- 方向一致：§1/§10/§13/§17/§18 与 `ARCHITECTURE.md` §4/§5/§6、`CONTRACTS.md` §2/§7.12/§8 及既有 ADR 不冲突；既有 `ContextBuilder` 单一 `_plan`、Journal/Checkpoint、Lifecycle 注册内核、L4 摘要链路、Search/Expand、Benchmark 基线均可复用。
- 实现级缺口：三区域与注入位置、组件身份、`ContextBaseline`、贡献注册六类元数据、更新策略枚举、L1/L3 压缩、压缩产物索引用、Snapshot 持久化边界、Before/After 观测、规则版本可识别均未落地或仅部分存在。
- 直接冲突两处：System Prompt 为单字符串，且 continuation/budget notice/controller notes 被拼入 system（与 §4 组件化、§13 静态前缀稳定冲突）。
- 治理问题：契约头部曾自述 Accepted 并引用不存在的 ADR/审计/计划，§19 为空。审计建议先修治理项再接受。

本 ADR 的定位是：**接受目标语义与验收口径，冻结裁决与批次边界；不宣称实现完成。**

## 决策

1. **接受方式（B1）**：`docs/contracts/context-management-v1.md` 状态为 Accepted。接受 = 目标语义、偏差登记方式与验收口径冻结，不等于实现完成或验收通过。§19 是唯一追踪表，逐条登记“条款 → 现状 → 批次 → 偏差”。任何“契约完成”的说法必须以 §19 状态与 `docs/reports/` 的实测结果为准。
2. **逻辑区域与协议结构分离（§3、§3.5）**：Static / Semi-static / Dynamic 是逻辑管理区域；System / Tools / Messages 是模型协议结构。zone 与 injection point 是内部组装元数据，不得自动作为文本发送。首批冻结 8 个注入位置：`static.system.before`、`static.system.after`、`static.tools.extensions`、`semi_static.before_history`、`semi_static.after_history`、`dynamic.before_user_input`、`dynamic.after_user_input`、`dynamic.append`；默认 `dynamic.append`。§6 允许位置集合细化，本 ADR 冻结首批集合，后续扩充需新 ADR。
3. **组件元数据（§2.1）**：`ContextBlock` 以**可选字段**承载 `block_id`、`content_version`、`semantic_type`、`zone`、`injection_point`、`lifecycle`、`update_policy`。稳定语义身份 = `(source.kind, source.ref_id)` + `content_version`；`INSTRUCTION_REF_ID` 常量在指令组件化批次（Ctx-P4）退出。Ctx-P1 引入的字段不得改变既有 `to_dict`/hash 输出（零行为变更）。
4. **基线（§2.4）**：`ContextBaseline` 以逻辑版本表达：扩展 `ContextSourceManifest` 增加 `baseline_version` 与 `baseline_change_reason`，不新建持久实体或数据表。Run 内静态/半静态变化必须产生新基线版本并记录原因；安全撤销（权限、隐私）立即生效，不得因缓存稳定性延迟。
5. **贡献注册（§5）**：新增轻量 `ContextSourceRule`（source_id、semantic_type、injection_point、order、lifecycle、update_policy、authority、trigger、compression_policy），映射到既有 `ExtensionRegistration`，不建第二套注册内核、不恢复已删除的 `ContextProvider` Port，也不让 Core 原生来源绕过注册。注册只允许在应用组合、Profile 初始化或 Run 准入阶段确定；Run 过程中不得由模型输出或外部数据决定自身注入位置、权限或指令权威。
6. **位置校验与确定性（§6、§7.3）**：`ContextBuilder` 校验位置合法性与 zone；非法位置 fail-closed。排序必须使用全序键 `(injection_point, order, source_id)`，不得依赖 dict/set 迭代顺序。静态或半静态更新须由注册规则显式允许、经 Runtime 校验、记录被修改组件与原因，且不修改已发送给模型的历史 Snapshot。
7. **System Prompt 组件化（§4、§13）**：目标形态是组件列表 `(component_id, kind, version, trust, source)`，由 Model Adapter 合并为最终文本；base instruction、trust boundary、extension protocol 为 STATIC/FROZEN；Profile 指令由 Profile 版本化提供；continuation、budget notice、controller notes 属动态控制信息，不得进入 static 区。Ctx-P4 前允许现行“顶层 system 兼容”作过渡，但必须在 §19 登记偏差并记录前缀变化；不得把过渡写法当作目标实现。
8. **Mailbox 预留（§8）**：接受语义预留：`SourceKind.MAILBOX`、语义类型 MAILBOX、默认 `dynamic.append`、幂等 `ref_id`，发送者/接收者/任务作用域字段在 Mailbox 实施批次加入。本次不实现消息路由、Agent Team 或任务调度。进入 Snapshot 不代表消息已被 Agent 处理或确认。
9. **更新策略与生命周期（§9）**：新增枚举 FROZEN/APPEND/SUPERSEDE/REPLACE/REMOVE 与 Global/Profile/Session/Run/Task/Call；二者相互独立；SUPERSEDE/REMOVE 只影响有效投影与后续 Snapshot，不删除 Journal/Transcript 原始事实；所有更新具有稳定身份、明确原因与来源记录。
10. **压缩四级与升级顺序（§11, B8/B15）**：接受 Snip → Microcompact → Context Collapse → Autocompact 与“达标即停、不得无限循环”。压力映射：`ok` 不压缩；`deterministic_compaction_available` 依次 L1→L2→L3 直到 fits；`llm_summary_required` 进入 L4（复用 ADR-0027/0028）；`uncontainable` 走 `context_capacity_exceeded` 安全失败。现状只有 L2 与 L4，L1/L3 在 Ctx-P5，偏差登记于 §19；L2 extractive 动作必须携带被压缩来源引用，在 Ctx-P5 修正。
11. **压缩产物索引（§12, B9）**：新增只读 `ContextOriginalIndex` 契约（压缩产物 ID、原始 Block/Event 引用、范围、Run/Session/Agent 作用域、内容类型、检索元数据、来源与策略版本），从 Journal/Transcript/Artifact 推导，不建独立检索数据库。禁止摘要套摘要：摘要只覆盖原始 entry，折叠链深度 ≤1，超界记录并拒绝；Expand 内容作为动态贡献或工具结果进入当前 Run，不改写既有摘要；原文删除/失效/无权时明确返回不可恢复，禁止伪造。
12. **缓存与压缩权衡（§13, B10）**：静态区稳定、半静态 Run 内冻结、动态增量追加、工具 Schema 与顺序确定；请求指纹与真实 Usage 解析归 Model Adapter；缓存收益评估必须同时看总输入、缓存读/写/未命中、压缩模型消耗、调用次数、成本、延迟与任务质量；不得为命中率永久保留无用内容；真实缓存命中未验证前不得宣称提升。
13. **持久化与恢复（§14, B11）**：复用 Journal/Checkpoint；不强制 Snapshot 正文落库，但必须能通过已提交事实（`model_started` 的 ref/hash/manifest/budget 与 recovery 链）核对与重建；已提交 Snapshot 不可变；恢复不得重复注入已提交内容。**保留 ADR-0033 的 per-call 贡献检索语义**：§14 的“不得重跑 Provider”约束适用于已提交事实（基线、摘要、工具事实），per-call 贡献属于检索而非事实提交；该例外写入契约 §19。
14. **Hook 分类与阶段（§7, B14）**：承认三类扩展——贡献型（typed port，required/optional、限时、幂等）、观测型（只读，失败不得改变执行）、控制型（approval.policy/review、run.pause、run.before_complete）。§7.2 的 14 个阶段是观测逻辑清单，不是 14 个注册点；Ctx-P6 仅增补只读观测锚点（`context.build.before`、`context.projection.after`、`context.snapshot.created`、`context.compaction.before/after`），并在 ADR-0030 追加记录性修订；不扩贡献点语义。
15. **观测边界（§15）**：Before/After 以引用级视图表达（snapshot ref/hash/manifest/budget + 已提交事件与压缩事件）；组件级 diff 需快照正文可重建白名单，不得由 Inspector 自行重建一个未经验证的上下文充当真实模型输入；Inspector UI 改造后置，ADR-0035 边界不变。
16. **验收（§16, B13）**：context-v1 保留为原始基线；新增 context-v2 suite 覆盖静态/半静态注入、Mailbox 模拟、L1–L4、Search/Expand、暂停/重试/崩溃恢复、权限撤销与作用域隔离；真实 Usage 与本地估算分别记录；本地前缀分析不得作为供应商缓存命中证据；无真实运行证据不得宣称缓存性能提升；契约接受 ≠ §16 验收完成。
17. **实施批次（D17）**：按 Ctx-P1…Ctx-P7 推进（见施工计划）。每批独立实现、独立验收、追加到 `backend/scripts/batches.json` 末尾，门禁命令 `uv run --locked python scripts/check.py --batch Ctx-Pn`，结果写 `docs/reports/`；未获明确要求不自动进入下一批、不提交 commit。
18. **不得新建（§18、ADR-0001 D02/D09）**：独立 Context 数据库或 Context Service、第二套贡献注册内核、与 Journal 平行的上下文事实存储、独立 Cache Service、把 Snapshot 正文持久化到新表（除非后续 ADR 明确改变恢复语义）。

## 备选方案

- **只接受“现状 + 分批计划”，不写 §19 偏差表**：实现便宜，但违反 §16/§17 的可验证性要求，且会让“契约 Accepted”被误读为已实现，拒绝。
- **先实现后接受**：与 §18“先确定契约”相反，且会导致批次验收口径随实现漂移，拒绝。
- **为三区域/基线/索引各建独立模块与表**：违反 §18 与 ADR-0001 服务边界，且与 Journal 事实源重复，拒绝。

## 后果

- 正面：目标语义与验收口径冻结；三区域、注入位置、组件身份从隐式顺序变成显式契约；压缩四级与原文索引有可验收定义；Mailbox 预留避免未来二次破坏；治理项（契约状态/引用/§19）闭环。
- 代价：Ctx-P2/Ctx-P4 预计升 `context-input` hash policy（预期 v6）并一次性更新 golden fixture 与 hash 断言；Ctx-P3 改注册与 Runtime 贡献路径；Ctx-P5 触碰压缩、事件白名单与隐私测试；均按高风险批次单独验收。
- 兼容：新增字段全部可选、`from_dict` 向后兼容；Ctx-P1 零行为变更；ADR-0026/0027/0028/0032/0033 语义保持不变，只做扩展；门禁 batch 只追加末尾，不改变既有累积前缀。
- 未验证（与本 ADR 接受无关，保持既有 NOT RUN 口径）：真实 Provider 缓存命中、真实 SSE、长程付费运行、前端 Inspector 消费。

## 未解决问题（跟踪在契约 §19）

- 门禁可信度：`docs/reviews/workspace-review-2026-12-07/SUMMARY.md` 记录 B09-2（cache 回归门禁恒真）与 B10-1（CI `--suite full` 指向不存在目录）。在其修复前，新增 Batch 的 PASS 仅代表当前门禁口径通过，不作为契约达标证据。本 ADR 落库时工作树为干净状态（仅契约、审计目录与参考目录未跟踪），历史 Review 的“133 files WIP”警示不适用于当前状态。
- 观测锚点扩展需 ADR-0030 记录性修订（Ctx-P6）。
- 现有 L2 extractive 压缩不携带原文引用（违反 §17.9），在 Ctx-P5 修正并登记。
- `ContextBuildRequest` 当前无调用方：Ctx-P1 决策为“保留并标注为保留契约”，实际接线方式在 Ctx-P3 再裁决，不删除。
- Ctx-P3 复核 N4 裁决（2026-12-09）：跨重启 lifecycle registry digest 不一致统一 `invalid_context_sources`，不复用 `context_baseline_changed`；记入契约 §19 已知事项 7。
- Ctx-P3 复核 N5 覆盖缺口（恢复 tamper 跨重启 E2E、`build_host(contributor_rules)` Host→Run E2E）留 Ctx-P6/P7；记入契约 §19 已知事项 8。

## Ctx-P4 落地补记（2026-12-09）

- **System Prompt 组件化**：新增 `InstructionComponent`（`component_id`/`kind`/`version`/`content`/`schema_version`），`ContextBuilder` 末尾字段 `instruction_components` 与单字符串 `system_instruction` 互斥并在缺省时合成 `base` 组件；指令 ref 统一为 `instruction:{component_id}:{version}`，取代 `instruction:batch02`/`INSTRUCTION_REF_ID`。`trust` 固定 `trusted_instruction`、来源由 `source_ref` 派生，调用方不能伪造指令权威（决策 3 的最小形态；原计划的显式 trust/source 输入裁决为派生）。
- **动态控制信息**：Budget Notice、Continuation、Controller Notes、检索通知改为 `SourceKind.RUNTIME_CONTROL` 动态控制块（`control:*`），固定 dynamic 尾部；指令组件按 `base → profile → trust_boundary → extension_protocol → configured` 与 Provider 无关地稳定排序。Adapter 负责最终合并（相邻前导 SYSTEM 以 `\n\n` 合并；动态 SYSTEM 控制消息保持独立）。
- **基线版本**：`ContextSourceManifest` 增 `baseline_version`/`baseline_change_reason`，仅主模型调用记录；恢复从已提交 `ModelStarted` 核对，变化缺原因 fail-closed（旧版本无字段不误判）。摘要/复核内部 builder 显式重建自身指令组件，不继承会话静态指令。
- **偏差登记**：控制块 trust/协议映射的过渡裁决、`context-v1` C05b 终局通知压缩（数据集回滚至 HEAD、未重建基线）、真实 Provider 中途 system 更新兼容 NOT RUN，均记入契约 §19 已知事项 10–13；`context-input` hash 口径未升版（仍 v6）。

## Ctx-P5 落地补记（2026-12-09）

- **确定性压缩阶梯**：既有 extractive L2 先行，L1 `snip-v1`（占位符保留协议身份 + original_refs/digest）与 L3 `collapse-v1`（同源多组件折叠为单个 SEMI_STATIC 摘要块，链深 ≤1、不二次折叠、仅在装不下时回退破坏性排除）按“L2→L1→L3→排除”执行；pinned 块、指令与工具定义不参与，预算判定算法与既有 `truncation_actions` 字符串语义不变（决策 9/12）。
- **原文索引**：新增只读 DTO `ContextOriginalIndex`/`ContextOriginalIndexEntry`，记录覆盖范围、策略/版本、chain_depth、原文规模与可选 artifact_ref，不保存正文；只写入 `build_metadata["compaction"]`，不进入 `hash_inputs`、不改 Journal event payload/白名单、不新增持久化字段。
- **边界与兼容**：非溢出 Snapshot 的 refs/内容/hash 与字节形状不变（`context-input-v6` 不升版），`vertical_slice.json` 黄金值与 `context-v1` dataset/baselines 未修改；工具结果不回采原文、不参与跨轮 L3（边界不安全，登记为 P5 边界，契约 §19 已知事项 16）；SUPERSEDE/REMOVE 的投影引擎语义未在 Ctx-P6 实现、留 Ctx-P7；真实 Provider/缓存与长程付费运行 NOT RUN。

## Ctx-P6 落地补记（2026-12-09）

- **持久化边界（决策 13）**：核对确认 Journal 已记录引用级重建所需最小事实——`model.started` 的 snapshot ref/hash、`context_source_versions`、`context_budget`、`compaction_count`，`context.compaction.*` 事件，`run.recovering`/`run.resumed`，以及工具事实；Snapshot 正文不落库，**未新增持久化字段、未改 Journal event payload/ADR-0026 白名单**。恢复不重复注入已提交内容由 3 个既有测试扩展覆盖（来源 ref 唯一、摘要只投影一次、已覆盖原文不重放、恢复后 `fragment_versions` 一致）。
- **Before/After 与 8 类变化（决策 15/16）**：新增只读 `ContextTrace`/`ContextCallTrace`/`ContextStateEntry`/`ContextChange`/`ContextRecovery` DTO 与 `context/trace.py::rebuild_context_trace` 纯函数；只消费已提交事件、引用级表达、不重建正文、不调用生产 Builder；8 类变化在引用级可判定，信息不足时返回 `unavailable_reason`（不猜测）。
- **只读观测锚点（决策 14）**：新增 `context.build.before`/`context.projection.after`/`context.snapshot.created`/`context.compaction.before`/`context.compaction.after` 五个 `ExtensionPoint` 观测型成员，复用既有注册/匹配/定序/超时/诊断语义；Runtime 主模型路径与 LLM 摘要路径均接入，确定性压缩（Builder 压力路径 sink）与摘要压缩（`summary:` operation id）都覆盖。观测失败/超时不影响 Run、`CancelledError` 照常传播、无注册零开销，非溢出 Snapshot 字节形状与 `context-input-v6` 不变；`vertical_slice.json`/`context-v1` dataset/baselines 未修改。ADR-0030 已追加记录性修订。
- **偏差登记**：`SUPERSEDE/REMOVE` 投影引擎语义、durable Hook 诊断审计存储、Inspector 前端/API 消费不在本批（契约 §19 已知事项 16/17/18）；摘要子调用不发 `context.projection.after`（不经过主投影管线，设计边界）；真实 Provider/缓存/长程付费运行 NOT RUN。

## Ctx-P7 落地补记（2026-12-10）

- **context-v2 验收资产**：新增 `backend/evals/harness/datasets/context-v2.json`（schema 2.1，12 场景 D01–D12、repeat 展开 14 样本）与 `backend/evals/harness/suites/context-v2/suite.json`（`context-v2/1.0.0`，`mode=fake` 离线、`assembly=host.control_api`、`replaces=context-v1`）。context-v1 dataset/baselines/suite 未修改，v1 基线保留为历史参照并声明不可与 v2 结果直接比较（决策 16/17）。
- **内容寻址基线**：离线 full profile 实测 14/14 PASS、attempts=38；发布 `backend/evals/harness/baselines/context-v2/3f2b4f472dabb9b82ab900b0a76c2359404cd8a0eb819c7b3934483c0ccb8dde/`（manifest sha256 `5fe5…be15`、report sha256 `8a37…3fc6`），`context compare` 对同配置候选 compatible、differences=[]/regressions=[]；真实 Provider Usage/缓存/付费运行 NOT RUN。
- **benchmark 最小扩展**：`ContextCaseSpec`/dataset 解析新增 `expect_instruction_components`/`expect_mailbox_source`/`expect_dedupe`/`expect_compaction_strategies` 与 `host_hooks=mailbox|dedupe|none`、`summary_mode=llm_summary`；runner 增加 mailbox 投影（仅 active 条目）、指令组件、去重、压缩策略与稳定请求身份断言；`fixture.mailbox_v1` 为共享 catalog 加法项（v1 数据集未声明，v1 fixtures 断言按 `catalog - {mailbox_v1}` 等值校验）。
- **N5 闭环（决策 14 的生产装配路径）**：`build_host`/`build_approval_lifecycle` 增 `context_observers` 参数，按 5 个只读锚点为每个 observer 注册唯一 extension id（`{observer_id}:{point.value}`）；Host→Run E2E 证明注册、失败隔离、无效 observer fail-closed、Host 重建不重放旧观测（`tests/harness/integration/test_core_v2_context_observation.py`）。P6 报告 §2.3/D9 的装配表述勘误已记录（契约 §19 已知事项 19/20）。
- **验证与收口**：定向 38 passed；`check.py --batch Ctx-P7` 11 阶段全 PASS（1974 passed / 4 skipped，208.32s，`GATE_EXIT=0`，日志 `.artifacts/ctxp7-gate.log`）；报告 §9 收口核对含契约 §19 状态覆盖与未 commit 工作树；未 commit。
- **偏差登记**：`SUPERSEDE/REMOVE` 投影引擎语义本批仅记录（N-c，不改引擎）；`backend/benchmark/baselines.py` 默认基线根仍为历史 `context-v1` 目录，v2 命令必须显式 `--baselines-root`；§16 矩阵 5 条 NOT COVERED offline 附既有替代证据、真实 Provider/SSE/长程付费 NOT RUN；Inspector 前端/API 与 durable 诊断审计仍后置（契约 §19 已知事项 21）。
