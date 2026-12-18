# Context Management Contract v1 施工计划（Ctx-P1–Ctx-P7）

> 执行代理按批次推进并留存验证证据；仅执行获授权的批次，不自动跨批、不提交 commit。契约语义以 [Context Management Contract v1](../../contracts/context-management-v1.md) 与 [ADR-0038](../../adr/ADR-0038-context-management-contract-v1.md) 为准；本计划只负责批次边界、文件落点与验收方式。

**目标** 按 ADR-0038 的分批判验收，把契约目标逐批落到现有 Harness Core：先类型/契约，再装配，再注册与校验、指令组件化、压缩四级与索引、持久化与观测，最后用 context-v2 做可复现验收。

**架构** 复用现有 `ContextBuilder` 单一 `_plan`、`ContextSnapshot`/`ContextSourceManifest`、Lifecycle `ExtensionRegistry`/`Kernel`、Journal/Checkpoint、`DeterministicCompactor` 与 ADR-0027/0028 的 L4 摘要链路、`session.conversation.*`/`tool_result.read` 回读与 `ModelRequestEvidence`。禁止新建平行 Context 存储/注册内核/检索库。

**技术栈** Python、uv、pytest、Ruff、mypy、SQLite Journal、httpx MockTransport、TypeScript/Vitest（仅 Inspector 消费确认时）。

---

## 1. 范围与前提

- 基线：HEAD `bde3333`（2026-12-09）。审计：`docs/audits/context-management-contract-2026-12-09/01–03`。施工只改当前 Reconstruction Worktree；旧 OtakuNeko worktree 只读。
- 每批范围只做本批声明的事项；发现跨批需求时先记入该批报告的“后续批次”或契约 §19，不在本批顺手改。
- **hash/golden 风险**：任何改变消息顺序、system 内容或 manifest 字段集的批次都必须显式升 `context-input` hash policy（预计 `context-input-v6`），并一次性更新 `backend/tests/harness/fixtures/contracts/vertical_slice.json`（`:412` `snapshot_hash`）、`backend/tests/harness/acceptance/test_core_v2_reasoning_context.py`（hash_policy_version 与 hash 断言）、`test_batch08_snapshot.py`（hash_inputs 断言）与 `context_source_manifest_w9.json`。Ctx-P1 必须保持这些不变。
- **强不变量**：`_validate_tool_pairing`（`backend/src/harness_core/context/builder.py:753,965-985`）要求 assistant tool call 与 tool result 相邻、call id 唯一；L1/L3 压缩不得作用于破坏配对的边界。
- **确定性**：新增注册迭代必须用全序 `(injection_point, order, source_id)`；禁止依赖 dict/set 迭代顺序。
- **基线严格等值**：`context_baseline_changed`（`engine.py:6018-6024`）与 `context_source_removed`（`:6653`）的 fail-closed 语义保留；Ctx-P3 只在“已注册来源”维度扩展，不放松失败语义。
- **门禁可信度**：`docs/reviews/workspace-review-2026-12-07/SUMMARY.md` 的 B09-2（cache 回归门禁恒真）、B10-1（CI `--suite full` 目录不一致）在修复前，门禁 PASS 只代表当前口径通过，不自动作为契约达标证据；相关修复独立立项，不塞进本计划。
- **批次接入**：在 `backend/scripts/batches.json` 的 `batches` 数组**末尾**追加 `{id, required_files, required_tests}`（`--batch` 为累积前缀）；`required_files` 中 `docs/`、`CONTRACTS.md`、`ARCHITECTURE.md` 按仓库根解析，其余按 `backend/`；`required_tests` 为 pytest 模块 dot path，skip 必须进顶层 `allowed_skips` 并写理由。
- **Python 环境**：所有验证在 `backend/` 执行。受限沙箱下 `uv` 默认缓存（`<USER_HOME>/AppData/Local/uv/cache`）不可写时，使用 `$env:UV_CACHE_DIR = <repo>\backend\.uv-cache` 后执行 `uv sync --locked` / `uv run --locked ...`（本次审计已实测该方式可用，不改变依赖与锁文件）；`backend/.uv-cache` 在验证结束后清理，不作为交付物。
- 每批交付物：源码/测试变更 + `backend/scripts/batches.json` 条目 + `docs/reports/Context-Management-Contract-<batch>.md`（命令、退出码、PASS/FAIL/NOT RUN、偏差）+ 契约 §19 对应状态更新。

## 2. 批次总览

| 批次 | 内容 | 依赖 | 风险 |
| --- | --- | --- | --- |
| Ctx-P1 | 契约类型骨架：区域/注入位置/生命周期/更新策略/语义类型枚举、`ContextSourceRule`、`ContextBlock` 可选组件元数据、`SourceKind.MAILBOX` 预留、`ContextBuildRequest` 保留标注；零行为变更 | 无 | 低（只要不触碰 to_dict/hash） |
| Ctx-P2 | Builder 插槽化：`_plan` 位置解析与全序排序、成本预计算、默认路径等价旧顺序；升 `context-input-v6` 并更新 fixture/断言 | P1 | 高（hash/golden） |
| Ctx-P3 | 注册元数据与 Runtime 校验：`ExtensionRegistration.context_rule`、Kernel 传递、`engine._contribute_context` 校验来源/位置/权威/生命周期，规则版本进 manifest/checkpoint | P1 | 高（Runtime/注册路径） |
| Ctx-P4 | System Prompt 组件化与基线版本：`InstructionComponent` 列表、Adapter 合并、动态控制信息出 static 区、`ContextSourceManifest.baseline_version/change_reason` | P1（与 P2 有 builder 文件重叠，串行） | 高（行为/协议） |
| Ctx-P5 | L1/L2/L3 与压缩索引：Snip 占位符 + Collapse 投影 + 策略升级编排、`ContextOriginalIndex`、L2 动作携带 source ref、Search/Expand 引用命名空间 | P2 | 高（压缩/隐私/事件） |
| Ctx-P6 | 持久化与观测：Snapshot 可重建白名单、Before/After 引用级视图、只读观测锚点（`context.build.before` 等 5 个）、Hook 诊断落安全字段、规则版本恢复校验 | P2/P3 | 高（恢复/事件白名单） |
| Ctx-P7 | context-v2 验收：场景数据集与 suite、真实/估算 usage 分列、基线比较、Mailbox 模拟、暂停恢复、权限撤销；保留 context-v1 基线 | 全部 | 中（评测口径） |

## 3. Ctx-P1 契约类型骨架（本次执行）

- [x] 在 `backend/src/harness_core/contracts/context.py` 新增枚举：`ContextZone`（static/semi_static/dynamic）、`InjectionPoint`（ADR-0038 冻结的 8 值，带 `zone` 派生属性）、`ContextLifecycleScope`（global/profile/session/run/task/call）、`ContextUpdatePolicy`（FROZEN/APPEND/SUPERSEDE/REPLACE/REMOVE）、`ContextSemanticType`（instruction/tool_definition/history/user_input/reference/tool_exchange/memory/session_summary/session_index/mailbox/context_attachment/runtime_control）。
- [x] 新增 `ContextSourceRule`（frozen dataclass：source_id、semantic_type、injection_point=dynamic.append、order=0、lifecycle=session、update_policy=append、authority=untrusted_data、trigger、compression_policy），校验：identifier 规则、order 界、injection point 合法、authority 不得越权提升（只能取 TrustLabel 的既有枚举值，不新增提权通道）；序列化遵循 `contracts/context.py` 现有 to_dict/from_dict 约定。
- [x] `ContextBlock` 增加**可选**字段：block_id、content_version、semantic_type、zone、injection_point、lifecycle、update_policy；全部默认 None 且不得进入既有 `to_dict` 输出（保持旧 fixture/golden hash 字节级不变）。
- [x] `SourceKind` 增加 `MAILBOX`（预留，无实现消费者）。
- [x] `ContextBuildRequest` 保留并在 docstring 标注“保留契约，接线方式在 Ctx-P3 裁决”，不删除。
- [x] `contracts/__init__.py` 按现有导出模式导出新类型（若该文件维护 `__all__`）。
- [x] 新增 `backend/tests/harness/contracts/test_context_management_v1.py`：枚举值与 ADR-0038 一致；`InjectionPoint.zone` 映射；`ContextSourceRule` 校验与默认值；`ContextBlock` 旧字典（不含新字段）`from_dict` 向后兼容、`to_dict` 输出与升级前逐字节一致；新字段回环；`SourceKind.MAILBOX` 存在且旧 SourceKind 值不变。
- [x] `backend/scripts/batches.json` 末尾追加 `Ctx-P1`：required_files 含本契约、ADR-0038、本计划、`src/harness_core/contracts/context.py`、`tests/harness/contracts/test_context_management_v1.py`；required_tests 为 `tests.harness.contracts.test_context_management_v1`。
- [x] 验收：新增契约测试 PASS；`uv run --locked python -m pytest tests/harness/contracts tests/harness/acceptance/test_core_v2_reasoning_context.py tests/harness/acceptance/test_batch08_snapshot.py` PASS（证明零行为变更）；`ruff check`、`ruff format --check`、`mypy src` PASS；`scripts/check.py --batch Ctx-P1` 记录实际结果（历史 WIP/门禁可信度问题按 §1 记录，不粉饰）。

## 4. Ctx-P2 Builder 插槽化

- [x] `ContextBuilder._plan` 抽出装配计划：按 `injection_point` 生成段槽位，默认无 placement 时保持 instruction→history→current→reference→tool→memory→fragment 旧顺序；有 placement 时按 `(injection_point, order, source_id)` 全序插入；`evaluate()` 与 `build()` 继续共享同一 `_plan`（ADR-0027 根基）。
- [x] 预计算每块成本与累计前缀成本，避免 O(来源×块²) 重复估算；保持既有裁剪优先级（工具 body → 可选 history/memory/fragments）与 `required_history_refs` 语义。
- [x] 升 `context-input-v6`（`_hash_policy_version`），更新 `vertical_slice.json`、`test_core_v2_reasoning_context.py`、`test_batch08_snapshot.py` 的 golden 断言，并在报告中记录新旧 hash 对照。
- [x] 新增/扩展置位测试：8 位置合法插入、非法位置 fail-closed、同 order 用 source_id 决胜、默认路径与旧顺序等价、重复来源仍拒绝。

## 5. Ctx-P3 注册元数据与 Runtime 校验

- [x] `ExtensionRegistration` 增加可选 `context_rule: ContextSourceRule | None`；`registry.match()` 校验规则与 point 一致；Host 组装期注册（`backend/src/harness_host/composition.py`）。
- [x] `LifecycleKernel.contribute_context` 传递 rule 元数据；`engine._contribute_context` 校验来源注册、位置合法、authority 不越权、lifecycle 作用域；未注册来源结构不可达，规则/来源不一致复用既有失败码（required → `context_contribution_invalid`；Builder 未知规则 → `invalid_context_sources`）。
- [x] 规则版本可识别：`ContextSourceManifest` 增 `lifecycle_registry_digest` 与 selection policy 版本；准入时写入 manifest（随 `model_started` 事实持久化；独立 Checkpoint 字段归 Ctx-P6），恢复时核对。
- [x] 测试：`test_context_provider.py`、`test_p5_context_contribution.py` 扩展；新增未注册来源、越权 authority、非法 placement、规则版本变化的失败/恢复用例；回归 memory 源不被静默丢弃（SUMMARY B01-1）。
- 实现取舍（2026-12-09，复核 N3/N4 记录）：digest 写 `ContextSourceManifest` 而非独立 Checkpoint 字段（P6）；未新增“未注册来源”失败码；跨重启 digest 不一致统一 `invalid_context_sources`（见 Ctx-P3 报告 §6 D1/D2、复核 N4 裁决）。

## 6. Ctx-P4 System Prompt 组件化与基线版本

- [x] 新增 `InstructionComponent`（component_id、kind、version、trust、source、content），`ContextBuilder` 接受组件列表并保留单字符串兼容构造；Adapter（`backend/src/harness_adapters/model/chat_completions.py`）负责最终合并（前导连续 SYSTEM 以 `\n\n` 合并 + run 级 prompt_cache_key；当前无分段 hash）
- [x] `instruction:{component_id}:{version}` 取代 `instruction:batch02` 常量 ref；base/trust/protocol 组件 STATIC/FROZEN；Profile 指令由 Profile 版本化提供（`contracts/profile.py`、`harness_application/assist.py`）。
- [x] budget notice、continuation、controller notes 移出 static 区，改为动态控制信息（等价表达受供应商能力约束时保留兼容写法并在 §19 登记偏差与前缀变化）。
- [x] `ContextSourceManifest` 增 `baseline_version`/`baseline_change_reason`；Run 内 static/semi-static 变化产生新版本与原因；安全撤销立即生效。
- [x] 测试：`test_context_controller_notes.py`、`test_core_v2_run_budget_notice.py`、摘要相关快照断言；新增指令组件身份/版本、Profile 覆盖、基线变化原因、撤销立即生效用例。

落地补记（2026-12-09）：组件契约实现字段为 `component_id`/`kind`/`version`/`content`/`schema_version`；`trust` 固定 `trusted_instruction`、来源由 `source_ref` 派生（避免调用方伪造指令权威），对应 §19 已知事项 10–11 的偏差登记；显式组件与 `system_instruction` 互斥，单字符串在 `__post_init__` 合成 `base` 组件（version=`sha256:<内容摘要前16>`）；控制块 ref 为 `control:retrieved_context_notice|run_budget|controller_notes|continuation`，紧贴 dynamic 尾部；`context-v1` C05b 保持 HEAD 数据集（`max_input_tokens=900`、title 既有“600/180”），仅将“最后模型调用”终局 run-budget 通知压缩为单行 44B（实测 required=778 ≤ allowed=780），未调整/重建基线（见 §19 已知事项 10）。

## 7. Ctx-P5 L1/L2/L3 与压缩产物索引

- [x] L1 Snip：对确认无需完整正文的组件做占位符替换，保留 block/ref 身份与原文引用，不破坏工具配对（不得单独 Snip assistant tool call 或其 result 的一侧）。
- [x] L3 Collapse：多组件折叠为短表示，保存折叠组件身份、覆盖范围、原文引用、有效表示、策略版本；可恢复投影，不删除原文。
- [x] 编排：`deterministic_compaction_available` 时按 L1→L2→L3 升级、达标即停；预算与 `evaluate/build` 一致；不改变 ADR-0032 “预算驱动、Runtime 调度摘要”的边界。
- [x] `ContextOriginalIndex` 只读 DTO + 推导函数（Journal/Transcript/Artifact），字段覆盖契约 §12.1；禁止摘要套摘要（chain depth ≤1，超界记录并拒绝）。
- [x] L2 `DeterministicCompactor` 动作携带被压缩来源引用（升级 `truncation_actions` 为类型化动作或新增 build_metadata 记录，不进 hash）。
- [x] Search/Expand 引用命名空间扩展（`session.conversation.search/expand`、`tool_result.read`），权限逐次复验；不可恢复必须显式返回。
- [x] 隐私测试：`tests/harness/security/test_context_compaction_privacy.py` 扩展，事件/SSE 不得泄露原文、摘要正文、reasoning。

落地补记（2026-12-09）：L2 extractive 保持先行，L1 snip/L3 collapse 仅在 L2 后仍溢出时启动（见 §19 已知事项 14）；L1 占位保留 role/source/trust/tool 身份与原文 digest；L3 折叠块为 SEMI_STATIC `SESSION_SUMMARY` 语义、`SourceKind` 取被覆盖来源种类，链深 ≤1 且不二次折叠；`ContextOriginalIndex` 只进 `build_metadata["compaction"]`，不改 `truncation_actions` 既有字符串语义与 hash（`context-input-v6` 不升版）；Search/Expand 复用既有能力与 ACL 逐次复验；非溢出 Snapshot 的 refs/内容字节形状不变，`vertical_slice.json`、`context-v1` dataset 与 baselines 未改（见 Ctx-P5 报告 §4/§6）。

## 8. Ctx-P6 持久化与观测

- [x] Snapshot 持久化边界：Journal 记录可重建所需的最小事实（引用/清单/预算/策略版本），不存正文；恢复路径核对 manifest 与 hash；恢复后不得重复注入已提交内容（per-call 贡献例外见 ADR-0038 决策 13）。
- [x] Before/After 引用级视图：基于 `model_started` 的 snapshot ref/hash/manifest/budget 与压缩事件重建；`ContextTrace` 只读 DTO；8 类变化（Added/Removed/Modified/Moved/Unchanged/Compressed/Restored/Superseded）在引用级可判定。
- [x] 只读观测锚点：`context.build.before`、`context.projection.after`、`context.snapshot.created`、`context.compaction.before/after`（观测型，失败不影响执行），并补 ADR-0030 记录性修订；Hook 诊断按 commit 边界落安全字段、可事后审计（**边界**：本批未实现 durable 落盘，诊断仍为内存 ring；见 P6 报告 §6.2 与 10 复核 N7，已记入契约 §19 已知事项 18，durable 审计留后续 Trace/Inspector 批次）。
- [x] Inspector 只消费已提交事实（ADR-0035 不变）；块级视图需白名单，禁止把重建视图当作真实模型输入展示；UI 改造不在本批。
- [x] 测试：`test_context_baseline.py`、`test_core_v2_observation_restart.py`、`test_core_v3_compaction_recovery.py` 扩展；新增恢复不重复注入、观测锚点只读、诊断审计用例。

落地补记（2026-12-09）：持久化边界核对确认 Journal 已有最小事实足以引用级重建（`model.started` 的 snapshot ref/hash、`context_source_versions`、`context_budget`、`compaction_count`；`context.compaction.*`；`run.recovering`/`run.resumed`；工具事实），**未新增持久化字段、未改 Journal event payload/ADR-0026 白名单**。新增 `contracts/context_trace.py`（8 类变化/引用级 DTO）与 `context/trace.py::rebuild_context_trace` 纯函数重建器，不调用生产 Builder、不重建正文。5 个只读锚点复用 lifecycle 注册内核（新增 `ExtensionPoint` 观测型成员 + `observe_context`），Runtime 主模型路径与摘要路径均接入；观测失败/超时只进诊断不影响 Run、`CancelledError` 传播、无注册零开销、Snapshot 字节形状与 `context-input-v6` 不变；`vertical_slice.json`、`context-v1` dataset/baselines 未改。`SUPERSEDE/REMOVE` 投影引擎语义与 durable 诊断审计存储未在本批（契约 §19 已知事项 16/17/18）。门禁见 Ctx-P6 报告。

## 9. Ctx-P7 context-v2 验收与基线

- [x] `backend/evals/harness/datasets/context-v2.json` + `suites/context-v2`：固定多轮、固定工具执行、静态/半静态注入、动态尾部注入、Mailbox 模拟、去重、L1/L2/L3/L4、Search/Expand、暂停/重试/崩溃恢复、权限撤销与作用域隔离（**离线可达范围**：D01–D12 / repeat 展开 14 样本，fallback 为 host.control_api；L1/L3/L4/Search-Expand/暂停恢复按 §16 矩阵记录 NOT COVERED offline 并给既有替代证据，见 v2 报告 §4；Mailbox 为离线脚本投影、不实现路由）。
- [x] 真实 Usage 与本地估算分列记录；`backend/benchmark/baselines.py` 内容寻址基线保留 context-v1 并新增 context-v2 候选；本地前缀分析不得宣称真实缓存命中（**v2 基线** `a680…`；fake usage 分列已测、真实 Provider Usage NOT RUN；`prefix_diagnostic_calls=24` 仅本地证据边界）。
- [x] 报告 `docs/reports/Context-Management-Contract-v2-Benchmark.md`：场景覆盖表、PASS/FAIL/NOT RUN、与 context-v1 基线对比、未验证项（真实 Provider 缓存/SSE/长程付费）。
- [x] 更新契约 §19 全部对应状态；Ctx-P1–P6 的偏差逐条闭环或保留为已知偏差（Ctx-P7 行与已知事项 21 已落；P6 复核 N5 闭环、N-c 记录）。

落地补记（2026-12-10）：context-v2 实测 14 样本全 PASS、基线 `3f2b4f472dabb9b82ab900b0a76c2359404cd8a0eb819c7b3934483c0ccb8dde`（`context compare` compatible/无回归）。benchmark 最小扩展新增 `expect_instruction_components`/`expect_mailbox_source`/`expect_dedupe`/`expect_compaction_strategies` 与 `host_hooks=mailbox|dedupe|none`、`summary_mode=llm_summary`；`fixture.mailbox_v1` 为共享 catalog 加法项，v1 数据集/基线未改。N5 闭环：`build_host(context_observers=...)` 装配 5 锚点 + Host→Run E2E（`test_core_v2_context_observation.py`，4 tests）。边界：`backend/benchmark/baselines.py` 默认基线根仍为历史 `context-v1` 目录，v2 命令必须显式 `--baselines-root`；SUPERSEDE/REMOVE 引擎语义按 N-c 仅记录、不改引擎；Inspector 前端/API 与 durable 诊断审计仍未做（契约 §19 已知事项 21）。门禁见 Ctx-P7 报告 §5.8（`GATE_EXIT=0`，1974 passed / 4 skipped，11 阶段全 PASS）；§16 矩阵按任务书 15 条逐条给出（10 COVERED / 5 NOT COVERED offline + 替代证据），报告 §9 收口核对记录契约 §19 状态覆盖与未 commit 工作树。

## 10. 验收与门禁

- 每批命令（在 `backend/`）：
  ```powershell
  $env:UV_CACHE_DIR = (Resolve-Path .).Path + '\.uv-cache'
  uv sync --locked
  uv run --locked python -c "import sys; print(sys.executable)"   # 必须指向 backend/.venv
  uv run --locked python -m pytest <定向测试>
  uv run --locked python -m ruff check src tests
  uv run --locked python -m ruff format --check src tests
  uv run --locked python -m mypy src
  uv run --locked python scripts/check.py --batch Ctx-Pn
  ```
- 报告必须记录：命令、实际退出码、PASS/FAIL/NOT RUN、未验证项与原因；不得用计划或历史报告代替实测。
- 批次完成判定：本批 required_tests 全 PASS、定向回归 PASS、ruff/mypy PASS、`check.py --batch Ctx-Pn` 结果如实记录（若因历史门禁缺陷 FAIL，需区分“本批引入”与“既有问题”并给出证据，不得宣称 PASS）。
- 契约 §19 状态与 `docs/reports/` 是唯一完成依据；计划勾选不代表验收通过。

## 11. 已知风险与偏差登记

1. hash/fixture 连锁：P2/P4 预计升 `context-input-v6`；一次改齐并复核 Inspector/事件/基准的依赖字段，不留下部分升级。
2. 工具配对：L1/L3 必须绕过 assistant/tool 边界；违反会触发 `invalid_context_sources` 或供应商协议错误。
3. 基线严格等值：P3 增加注册维度时不得放宽 `context_baseline_changed`/`context_source_removed`。
4. 门禁可信度：B09-2/B10-1 修复前，PASS 只代表当前口径；报告中明确引用。
5. 现行偏差（登记于 §19）：System Prompt 单字符串与动态信息拼入 system（P4 收敛）、L1/L3 缺失与 L2 无原文引用（P5）、Snapshot 不持久（P6）、14 阶段仅少量锚点（P6）、规则版本不可识别（P3）。
6. 未验证：真实 Provider 缓存命中、真实 SSE、长程付费运行、前端 Inspector 消费；沿用 C1–C5 与 Benchmark 报告的 NOT RUN 口径。

## 12. 不做什么

- 不新建独立 Context 数据库/Service、第二套注册内核、平行事实存储、独立 Cache Service。
- 不实现 Mailbox 路由/Agent Team/任务调度（仅语义预留）。
- 不改 ADR-0035 Inspector 只读边界与 UI（UI 后置）。
- 不修复 B09-2/B10-1 门禁缺陷（独立立项）。
- 不自动进入下一批次、不提交 commit、不做破坏性清理。
