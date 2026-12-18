# 审计 C：Lifecycle Hook / 上下文观测 / 持久化恢复 / Runtime 调用链 / 门禁与批次

- 审计对象：`docs/contracts/context-management-v1.md`（19 节，§19 待补）的 §5.3、§6、§7、§9、§10、§14、§15、§17，对照 `backend/src/` 现有实现与 `backend/scripts/` 门禁。
- 审计基线：当前工作区快照；工作区存在未提交 WIP（`docs/reviews/workspace-review-2026-12-07/SUMMARY.md` 记录 tracked 133 files、真实 +10201/−780），且 `docs/contracts/context-management-v1.md` 为未跟踪新增文件。本文所有结论以工作区代码为准，不承诺与 HEAD 一致。
- 审计方式：只读代码 + 交叉核对 ADR/测试/报告；未运行 `uv sync`、pytest、ruff、mypy；未修改 `src/`、`scripts/`、既有文档。唯一写入文件为本文件。
- 约定：所有结论带 `file:line`；无法从代码确认的写「未验证」，不猜测。相关上下游结论见同目录 `01-mapping-and-conflicts.md`、`02-context-code-audit.md`，本文不重复其逐节映射表，只做本线（Hook/观测/持久化/准入/门禁）的实证与操作步骤。

---

## §1 Lifecycle Hook 现状

### 1.1 注册模型：六个固定扩展点，Host 组装期注册，Runtime 只拿冻结内核

- 扩展点枚举只有 6 个：`APPROVAL_POLICY`、`APPROVAL_REVIEW`、`CONTEXT_CONTRIBUTE`、`RUN_PAUSE`、`RUN_BEFORE_COMPLETE`、`EVENT_COMMITTED`（`backend/src/harness_core/lifecycle/registry.py:28-36`）。
- 单例约束仅 `APPROVAL_REVIEW`（`registry.py:43`；`approval.policy` 显式允许多实例，`registry.py:39-43` 注释）。超时上下界 1–60_000 ms（`registry.py:20-21`）。
- 注册入口是 Host 的组装函数 `build_approval_lifecycle(...)`（`backend/src/harness_host/composition.py:232-335`）：
  - 由 reviewer / policies / contributors / required_contributors / pause_hooks / completion_hooks / observers 七类静态参数生成注册（`composition.py:252-334`）；每项固定 `timeout_ms=10_000`（`composition.py:270/281/293/306/318/330`）。
  - 组装完成后 `return LifecycleKernel(registry.freeze())`（`composition.py:335`），Runtime 仅持冻结内核；文档字符串明确「trusted Host owns the static registrations；Runtime only receives the frozen kernel, so Run input can never add, replace or re-scope a policy, reviewer, contributor or pause hook；registration failures surface before any durable file is created」（`composition.py:241-249`）。
  - 无任何扩展时返回 `None`（`composition.py:252-261`），Runtime 走无 Hook 路径。
- 结论（对 §5.3「注册时机」）：静态内置扩展的注册时机满足「应用组装/Profile 初始化期、Run 准入之前、durable 文件创建之前」；但**没有**「Run 级规则快照/版本登记」——注册集合只在 Host 进程内存在（见 §4.3）。

### 1.2 六个扩展点的能力类型与触发阶段（实测接线）

Lifecycle Kernel 的公开方法（`backend/src/harness_core/lifecycle/kernel.py`）：

| Kernel 方法 | 扩展点 | 能力类型 | 返回/失败语义 |
|---|---|---|---|
| `review(...)` :331 | `approval.review` | 控制型（裁决） | 返回裁决；单例 |
| `decide_policy(...)` :414 | `approval.policy` | 控制型（裁决） | 多实例聚合策略结果 |
| `review_completion(...)` :651 | `run.before_complete` | 控制型（干预） | 完成前裁决 |
| `suggest_pause(...)` :772 | `run.pause` | 控制型（干预） | 建议暂停 |
| `contribute_context(...)` :524 | `context.contribute` | 贡献型（产出被 Builder 消费） | 返回 fragments/warnings；可选失败降级、必需失败阻断 |
| `observe_event(...)` :867 | `event.committed` | 观测型（只读） | 无返回；失败/超时不改变 Run |

Runtime 侧实际调用点（`backend/src/harness_core/runtime/engine.py`）：

- `approval.policy`：`engine.py:8694` `outcome = await kernel.decide_policy(...)`。
- `approval.review`：`engine.py:9012` `outcome = await kernel.review(request, ...)`；reviewer 身份查询 `engine.py:8878` `kernel.reviewer_identity(...)`（Kernel 侧 `kernel.py:306/331`）。
- `run.pause`：`engine.py:4401` 检查 `has_point(ExtensionPoint.RUN_PAUSE)`，`engine.py:4427` `lifecycle.suggest_pause(...)`。
- `run.before_complete`：`engine.py:4302` 检查 `has_point(RUN_BEFORE_COMPLETE)`，`engine.py:4329` `lifecycle.review_completion(...)`。
- `context.contribute`：`engine.py:6590` `_lifecycle.has_point(CONTEXT_CONTRIBUTE)`，`engine.py:6602` `self._lifecycle.contribute_context(...)`（由 `_call_model` 在 `engine.py:6079` 调用 `self._contribute_context(...)`；定义 `engine.py:6594`）。
- `event.committed`：`engine.py:10021` 检查 `has_point(EVENT_COMMITTED)`，`engine.py:10025` `await lifecycle.observe_event(event, run_kind=run_kind)`。

### 1.3 顺序、超时、隔离与错误处理

- 顺序：同一扩展点内按注册 `order`（Host 组装期用 `enumerate` 赋序，`composition.py:274/286/299/311/323`）+ `extension_id` 决定稳定顺序；单例点只选一个（Kernel `_select_single`，`kernel.py:1027`）。贡献型片段在 `_contribute_context` 内按 Kernel 统一顺序取得（`engine.py:6594-6680`）。
- 超时：每次调用使用 `asyncio.wait_for(..., timeout_ms)`（`kernel.py:583-586` 等各点同构），取消传播（`kernel.py:589-591`）。
- 错误隔离：贡献型可选扩展失败 → 记录 warning 并继续构建（`kernel.py:618-625`）；标记 `required=True` 的贡献者失败 → 使本次 build 失败（`kernel.py:620-623`；Host 通过 `required_contributors` 注册，`composition.py:286-298`）；重复 source ref 去重并告警（`kernel.py:627-639`）。
- 观测型：`observe_event` best-effort，超时/异常只记诊断，不改变 Run 结果（`kernel.py:867-946`），并按 `(extension_id, event_id)` 有界去重（`kernel.py:292-294/948-953`）。
- 诊断：每次调用记录 `LifecycleCallRecord` 到内存 ring（`kernel.py:301-304`；`_record` `kernel.py:1063`），**不写入 Journal，不发布事件，不持久化**。这是 §1.4 与 §15 的直接缺口（事后无法审计某 Run 的 Hook 调用与耗时）。

### 1.4 与契约 §7.2「14 个逻辑阶段」的覆盖差距

契约 §7.2 要求每个逻辑阶段都有稳定锚点；现有实际锚点如下（✅=有可观察/可注入锚点；⚠=只有事件记录无 Hook；❌=无锚点）：

| 契约逻辑阶段 | 现状 | 证据 |
|---|---|---|
| Session Initialize | ❌ | 无 Hook 点；会话创建在应用层（`harness_application/sessions/service.py`） |
| Run Admission | ❌（仅数据层准入） | `ports/admission.py:19-55`、`runtime/admission.py:79-146`；无 `run.admission` Hook |
| Baseline Preparation / Freeze | ❌ | 冻结逻辑内联在 `engine.py:6003-6024`（工具定义基线）与 `_restore_context_baseline`（`engine.py:6743-6803`），无 Hook |
| Before Context Build | ❌ | build 前无独立锚点；贡献在 build 内部发生（`engine.py:6079/6594`） |
| Contribution Acceptance | ✅ | `context.contribute`（`engine.py:6590/6602`） |
| Context Projection | ❌ | Builder 内部（未读 builder 细节，标注 未验证是否可插桩） |
| Budget Assessment | ⚠ | 预算结果进 `model_started` payload（`engine.py:6306`），无 Hook |
| Before Compaction | ❌（只有 durable 事件） | `context.compaction.started`（`engine.py:6283-6295` 区域事件构造） |
| After Compaction | ⚠ | `context.compaction.completed`（同上区域）；无 Hook |
| Snapshot Created | ⚠ | snapshot 只在内存 `_RunSession.snapshots`（`engine.py:438`，`engine.py:6260` 追加），无独立事件/Hook；`model_started` 只携带 ref/hash（`engine.py:6297-6314`） |
| Request Rendered | ⚠ | `model_started` payload 记录 ref/hash/manifest（`engine.py:6297-6314`） |
| Model Call Completed | ⚠（事件） | `MODEL_COMPLETED` 事件 + usage（公共字段 `events.py:294-300`；Journal payload 由 projector 生成，未逐行核验） |
| Tool Exchange Completed | ⚠（事件） | ToolInvocation 事件链（未逐项核验，标注 未验证） |
| Run Resume | ❌ | resume 路径复用 `_call_model`/`_restore_context_baseline`，无 Hook |
| Run Completed | ⚠（仅完成前） | `run.before_complete`（`engine.py:4302/4329`） |

结论：**14 个阶段中只有 1 个阶段有真正的可注入 Hook（Contribution Acceptance）**；观测型 Hook 只有「事件提交后」一个全局锚点（`event.committed`），无法按阶段挂载。契约 §7.2 的「取消贡献、修改投影、拒绝快照、发起压缩、暂停恢复等扩展需求」目前只能靠控制型扩展点（approval/pause/completion）间接满足，缺少 Context 生命周期的阶段锚点。

### 1.5 分类学缺口：契约 §7.1 只区分「贡献型/观测型」，实现里有第三类「控制型」

实现中的 6 个点可归为三类：控制型 4 个（approval.policy、approval.review、run.pause、run.before_complete）、贡献型 1 个（context.contribute）、观测型 1 个（event.committed）。契约 §7.1 只要求区分贡献型与观测型，未定义控制型的裁决语义（谁最终生效、失败是否阻断 Run、多实例冲突如何裁决）。这是需要在 §7 或 §19 补齐的规范缺口，而不是实现缺口；但若不补，后续新增 Hook 会把「控制」误塞进贡献/观测两类。

---

## §2 上下文观测现状

### 2.1 已有事件模型：Journal 里字段较全，公共投影被裁剪

- `model_started` 的 Journal payload 由 `engine.py:6297-6314` 构造，字段含：`snapshot_id`、`snapshot_hash`、`compaction_count`（`len(snapshot.truncation_actions)`，`engine.py:6305`）、`context_budget`（`engine.py:6306`）、`source_versions`（即 `ContextSourceManifest`，`engine.py:6307`）、provider、call_kind、attempt、retry 关联；与事件一起提交（`engine.py:6315-6323`），并把 fragment 版本设为基线（`engine.py:6324`）。
- 公共投影（SSE/前端）刻意裁剪：`events.py:291-295` 注释说明「request / message hashes、cache keys、snapshot hashes、context budget、source versions 留在 Journal」，`MODEL_STARTED` 只公开 `model_call_id/call_kind/attempt`（`events.py:295`，完整定义 `events.py:294-300`）。
- Run Inspector 侧的合法字段白名单 `_SAFE_EVENT_FIELDS[MODEL_STARTED]` 含 `context_snapshot_ref/hash、compaction_count、context_budget、context_source_versions、provider_id、model_id`（`backend/src/harness_host/run_inspector_contract.py:157-170`）。

### 2.2 Run Inspector 的数据来源与已消费字段

- Inspector 只消费已提交 Journal facts，不写 Journal/Transcript（`backend/src/harness_host/run_inspector.py:3-7` docstring）。
- `_consume_model`（`run_inspector.py:999-1055`）：MODEL_STARTED 时记录 `provider_id/model_id/compaction_count`（`run_inspector.py:1012-1026`），并以 `context_snapshot_ref/hash` 建一个 `"context_snapshot"` 操作节点，把 model 操作与它 relate 为 `context_input`（`run_inspector.py:1030-1051`）。
- 压缩：`run_inspector.py:990-996` 消费 `CONTEXT_COMPACTION_*`，`_consume_compaction` 在 `run_inspector.py:1354-1392`。
- 已消费：快照 ref/hash、压缩计数、context 操作节点。
- **未消费**：`context_source_versions`、`context_budget` 虽在安全白名单内，`_consume_model` 未读取/投影它们（`run_inspector.py:1012-1046` 只读 provider/model/compaction_count/ref/hash）。
- debug capture 读取：`run_inspector.py:2297-2302`，读取范围常量为 `DEBUG_CAPTURE_READ_SCOPE`（`backend/src/harness_host/debug_capture.py:35`）。

### 2.3 before/after 上下文视图与 diff：不存在

契约 §15.2 要求每个事件能给出「as-of before 上下文」与「as-of after 上下文」两个完整逻辑视图；§15.3 要求组件级变更类型（Added/Removed/Modified/Moved/Unchanged/Compressed/Restored/Superseded）。

现状：
- 有：单个 Snapshot 的 ref/hash、source manifest（版本化字段）、budget、压缩计数；相邻 Snapshot 可通过 manifest 版本字段做**粗粒度差异**（session_history_version、baseline_fragment_versions、compaction_policy_version、session_order_version 等）。
- 无：
  - 块级 before/after 视图（Snapshot 本体不落库，见 §3.2）；
  - 组件级变更分类（无 Added/Removed/… 类型，也没有「被压缩条目 ↔ 原文 refs」的索引）；
  - 变更原因（contract §15.1 要求 component change + reason；现有 payload 无 reason 字段）；
  - 观测型 Hook 的调用记录（`kernel.diagnostics()` 仅在内存，`kernel.py:301-304`）。
- 结论：§15.2/§15.3/§15.4 的「数据锚点」目前只完成约「ref + 版本清单」一层；before/after 视图与 diff 完全缺失。同目录 `01-mapping-and-conflicts.md` 的 C12 已有相同判断。

### 2.4 最小可行锚点（不要求 UI 改造）

按「不改 Runtime 行为、只增安全字段」的思路，最小锚点可以是：

1. **复用现有 `model_started` payload**（避免新增事件类型）：已含 `context_source_versions`（完整 manifest）、`context_budget`、`compaction_count`、snapshot ref/hash；需补 `contribution_outcomes`（每个贡献者的 accepted/discarded/失败码，来自 `contribute_context` 的 warnings/诊断）与 `compaction_plan_summary`（strategy/entry_count，事件已有一部分）。
2. **让 Inspector 消费已有字段**：把 `context_source_versions`、`context_budget` 投影到 context 操作节点（安全白名单已允许，`run_inspector_contract.py:157-170`；当前未消费，`run_inspector.py:1012-1046`）。这样 UI 侧即可从「版本清单」渲染两次 Snapshot 的组件级 diff，无需 Core 新事件。
3. **压缩可追溯索引**：契约 §17.9 要求有损压缩可追溯。当前 compaction 事件只含计数（`contracts/compaction.py:144-210`，ADR-0028 决策 3 明确不含 entry_refs/正文）；最小补法是在 completed 事件加「被压缩 entry refs 的稳定引用列表」（仅 refs，不含正文），并写入 W9 的 search/expand 返回（应用层 `context_projection.py:158-273` 已有检索/展开入口）。
4. **Hook 诊断入 Journal（可选）**：新增 `lifecycle.call_recorded` 类事件或在 commit 边界聚合，使「某 Run 用了哪些 Hook、耗时、失败」可审计（当前 `kernel.py:301-304` 仅内存）。

以上 4 点均不要求改 UI；1/2/3 是契约 §15/§17.9 的最小落点。

---

## §3 持久化与恢复现状

### 3.1 实际持久化的内容

| 内容 | 持久化位置 | 证据 |
|---|---|---|
| Session 历史（原文、追加写） | 应用层 Transcript（`harness_application/sessions/context_projection.py` 的 `SessionProjection`/`TranscriptStore`） | `context_projection.py:38-41, 139-156, 158-205, 231-273` |
| W9 摘要与索引 | 应用层 `TranscriptStore.save_summary(TranscriptSummary(text/version/source_version/covered_entry_refs/model_call_id))` | `context_projection.py:139-156` |
| Run 事件/facts、Loop facts | Core Journal（`contracts/journal.py`、`events/projector.py`） | 事件提交流：`engine.py:6315-6323` 等 `_advance` 路径 |
| Checkpoint | `harness_core/state/checkpoint.py`；2.6 起只加 `context_summary_request_fact_id` 摘要请求指针（ADR-0028 决策 9） | `docs/adr/ADR-0028-...md` 决策 9 |
| Admission 状态 | `AdmissionPort`（内存实现 `runtime/admission.py:79-181`；SQLite 实现 `harness_adapters/state/sqlite.py:2299-2415`） | `ports/admission.py:19-84` |

在 `state/{journal,commit,recovery}.py` 中对 `manifest`、`compaction`、`baseline_fragment` 做全量 grep **无命中**——状态层没有上下文基线/压缩投影的字段（本次审计实际执行）。

### 3.2 未持久化的内容（恢复时不可还原或只能重算）

- `ContextSnapshot` 本体：只存在于进程内 `_RunSession.snapshots`（`engine.py:438`）与 `RunOutcome.snapshots`（`engine.py:396`），`session.snapshots.append(snapshot)`（`engine.py:6260` 区域；`engine.py:5308` 为另一路径）。**不落 Journal**。
- 贡献 fragment 原文与生命周期：只在当次 build 内由 `_contribute_context`（`engine.py:6594-6680`）交给 Builder，无持久化。
- 压缩投影细节：compaction 事件只含 operation 元数据与计数（`contracts/compaction.py:88-97, 144-210`）；被压缩 entry 的 refs/正文不在 Core 事件中（ADR-0028 决策 3：「不含摘要正文、逐条 entry refs、原文」）。
- debug capture：显式「不进 Run state 或 Journal」（`harness_host/debug_capture.py:7`），内存存储、按权限读取（`debug_capture.py:161/224/227/305`）。
- Hook 诊断：`kernel.diagnostics()` 内存 ring（`kernel.py:301-304`）。

### 3.3 恢复路径的真实机制

恢复基线 `_restore_context_baseline`（`engine.py:6743-6803`）的做法是**从已提交事件反推**，而非从持久化快照读回：

1. 计算当前 `session.history` 的 order digest（`engine.py:6746-6752`）。
2. 遍历本 Run 已提交 `MODEL_STARTED` 事件，取 `context_source_versions` 反序列化为 `ContextSourceManifest`（`engine.py:6756-6776`）：
   - 跳过摘要模型调用（`model_call_id == loop.context_summary_model_call_id`，`engine.py:6759-6762`）；
   - 校验 `visible_tool_definitions_version` 全 Run 不变，否则抛 `ContractValidationError("Run tool baseline changed in durable history")`（`engine.py:6769-6775`）；
   - 记录首次 `session_order_version` 与最新 `fragment_versions`（`engine.py:6755-6776`）。
3. `compaction_rebased = context_summary_status == "completed" 且 history 中出现 SESSION_SUMMARY`（`engine.py:6778-6780`），据此允许历史 order 变化；否则 order 变化直接抛 `Session history order changed during the Run`（`engine.py:6781-6797`）。
4. 重建 `session.session_order_version`、`baseline_tool_definitions_version`、`baseline_fragment_versions`（`engine.py:6798-6803`）。

结论：
- **可恢复**：来源版本基线（manifest）、工具定义基线、历史顺序一致性校验、压缩重启后的 rebase 判定。
- **不可恢复**：Snapshot 正文（含未压缩的逐条 messages、reasoning/protocol exchange 细节）、贡献者片段原文、历史压缩条目的精确集合、调试证据（除非开启 debug capture 且未过期）。
- W9 的摘要/索引靠应用层 Transcript 恢复（`context_projection.py:139-156/158-205`），Core 不直接读；`_restore_context_baseline` 只在 `compaction_rebased` 时容忍历史变化（`engine.py:6781-6801`），无法校验「摘要 ⇒ 原文集合」的一致性。

### 3.4 W9 source manifest 与 checkpoint 的复用点

- `ContextSourceManifest` 是 §9/§14 最现成的复用点：字段为 `session_history_version`、`journal_cursor`、`memory_scope_version`、`visible_tool_definitions_version`、`policy_template_version`、`run_budget_version`、`compaction_policy_version`，可选 `session_order_version`、`fragment_versions`、`schema_version`（契约定义 `contracts/context.py:588-668`）；引擎侧生成于 `_source_manifest`（`engine.py:6682`），写入 `model_started` payload（`engine.py:6307`），恢复时反序列化（`engine.py:6766`）。
- **可复用**：manifest 已覆盖 §14 的大部分「来源版本」要求，且已进 Journal，天然可作恢复校验锚点。
- **缺口**：manifest 没有校验「选择策略版本」（selection policy `recent-turns-v1` 未入 manifest）、没有「贡献规则/扩展注册版本」（无法证明某次 Snapshot 用的规则集）、没有 `lifetime`/`update_policy` 字段（§9）；`session_history_version` 是摘要 digest 而非可比较一致性证明（Peer 02 §2.10 同判断）。
- Checkpoint 侧：无 manifest/compaction 字段（3.1 grep 结果），因此 checkpoint 不能作为「上下文快照持久化」的第二来源。

### 3.5 契约 §9 / §14 差距

- §9 更新策略（FROZEN/APPEND/SUPERSEDE/REPLACE/REMOVE）与生命周期（Global/Profile/Session/Run/Task/Call）：实现中没有任何「上下文更新记录」类型；贡献片段只在当次 Snapshot 内（贡献型 Hook 契约见 §7.1），无 SUPERSEDE/REMOVE 的稳定身份与原因记录。`ContextSourceManifest` 也无 lifetime 维度。
- §14 恢复要求：
  - 「保持原始 Session 历史」——应用层 Transcript 追加写（`context_projection.py:139-156`），满足（但 Core 不拥有）。
  - 「区分贡献、归类、来源版本」——版本有、贡献来源只在当次 build 内（无持久化），部分满足。
  - 「工具交换/模型调用」——Journal 事件满足（`events.py`,`engine.py` 调用链）。
  - 「压缩投影/摘要/索引」——应用层保持，Core 侧只有计数事件；跨层契约未定义。
  - 「生命周期」——完全缺失。
  - 「Snapshot 血缘」——ref/hash 有，但正文不可还原（3.2）。
  - 「恢复后不得因重跑 Hook/Provider 重复注入已提交内容」——恢复路径只重建基线（`engine.py:6743-6803`），不重放贡献；是否满足取决于 Builder 是否无副作用与贡献是否幂等——**未验证**（本审计未细读 `context/builder.py` 实现）。
  - 「使用引用/内容寻址/差异，而非无界原文」——manifest/fragment 版本是引用式，Snapshot 内仍是完整 messages（内存态），可接受但无差异表达。

---

## §4 Runtime 调用链与准入冻结

### 4.1 一次模型调用的 Context 构建链路（与 02 报告交叉一致）

入口 `RuntimeEngine._call_model`（`engine.py:5900`），按序：

1. 工具定义基线冻结：`registry.list_visible(...)` 取当前可见工具，首轮写 `session.tool_definitions`，之后每次必须与已冻结版本一致，否则 `context_baseline_changed`（`engine.py:6003-6024`）。
2. 计算 source allowlist 与 contributor 分支（`engine.py:6030-6041`）；无 contributor 时才走 legacy MemoryReader（peer 02 报告 `engine.py:6043-6077`）。
3. 调用贡献 Hook：`_contribute_context`（`engine.py:6079`；定义 `engine.py:6594-6680`），内部 `kernel.contribute_context`（`engine.py:6602`）。
4. 组装 Snapshot：`builder.build(...)`（peer 02 记录为 `engine.py:6141`；本轮未逐行复核，标注 未验证行号）。
5. 压缩事件 + model_started 事件：`engine.py:6283-6295` 生成 compaction 事件；`engine.py:6297-6314` 生成 model_started（含 manifest/budget/ref/hash）；`engine.py:6315-6323` 随 `_advance` 一起提交；`engine.py:6324` 更新 `baseline_fragment_versions`。
6. Snapshot 挂在内存 `session.snapshots`（`engine.py:6260` 区域）。

### 4.2 Run admission 时确定了什么

- 准入数据模型：`AdmissionState/AdmissionPhase/AdmissionReservation`（`ports/admission.py:19-55`）；阶段 `RESERVED → USER_RECORDED → RUN_CREATED`，失败 `ADMISSION_FAILED`（`runtime/admission.py:79-181`；SQLite 实现 `harness_adapters/state/sqlite.py:2299-2415`）。
- 准入内容：request fingerprint（`admission.py:29-56`，委托请求绑定 actor 身份与 session）、进程内单活跃 Run（`SessionBusy`，`admission.py:24-26`）、幂等冲突（`IdempotencyConflict`，`admission.py:28-31`）。
- 历史冻结：应用层 `SessionService` 在准入时调用 `freeze_history(...)`（`harness_application/sessions/service.py:590`），把 `history_version` 固定在准入瞬间；`_read_admission_history`（`service.py:2566`）按该版本读历史；恢复/对账路径 `service.py:1079-1147`、`supervision.py:278/388-410`。
- 冻结的语义：**准入只冻结「历史前缀版本 + 请求身份」**，不冻结：可见工具集、上下文源 allowlist、贡献规则集、预算策略、Hook 注册集合。这些是在每次 `_call_model` 时重新计算/校验（`engine.py:6003-6024` 会检测工具集漂移；其余无准入期校验）。

### 4.3 当前 Run 使用的规则版本是否可识别

- Hook/扩展版本只存在于 Host 进程内冻结 registry（`composition.py:263-335`）；`kernel.diagnostics()` 只给内存记录（`kernel.py:301-304`），不写 Journal。
- `ContextSourceManifest` 有 `policy_template_version`、`visible_tool_definitions_version`、`compaction_policy_version` 等，但**没有** `lifecycle_registry_version` / 扩展注册指纹 / selection policy 版本（`contracts/context.py:588-668` 字段清单）。
- `model_started` payload 也没有 hook 版本字段（`engine.py:6297-6314`）。
- 结论：**同一进程内**可从 registry 识别规则版本；**从 Run 记录/Journal/Checkpoint 事后识别不可行**（无字段）。这是 §5.3「当前 Run 使用的规则版本必须可识别」与 §6「规则版本与注入位置」的直接差距。最小修法：manifest 增 `lifecycle_registry_digest`（对 `(extension_id, version, point, order)` 排序后的 digest）并在 `model_started` 保留；或在准入时冻结并写 checkpoint。

### 4.4 §5.3 / §6 / §10 差距汇总

- §5.3 注册时机：静态注册满足（Host 组装期、durable 前、Run input 不可改，`composition.py:241-249`）；缺 Run 级规则快照（4.3）。
- §6 注入位置：注册项只有 `point/order/timeout_ms/singleton/required`（`composition.py:265-334`），没有契约 §6 的逻辑位置（static.system.before/after、semi_static.before/after_history、dynamic.before/after_user_input/append）与更新策略；贡献片段只能进入 Builder 现有固定槽位。位置元数据缺失 = 契约 §6 无法被表达（Peer 01 C5 已判）。
- §10 Builder 契约：Builder 由 Runtime 调用、模型调用与摘要由 Runtime 调度（`engine.py:6297-6323` 事件提交在 Runtime 侧；`_maybe_request_proactive_summary` `engine.py:5021` 定义），符合「Builder 不得直接执行模型调用」的意图；但 Builder 是否纯函数、是否可独立验证、是否禁止读业务服务——**未验证**（未读 `context/builder.py` 实现细节，Peer 02 已测部分）。

---

## §5 门禁与批次集成机制

### 5.1 `scripts/check.py` 的校验项与执行顺序（主流程 `scripts/check.py:258-335`）

| 顺序 | 校验 | 关键行为 | 证据 |
|---|---|---|---|
| 1 | 加载批次定义 | `BATCHES_FILE = ROOT / "scripts" / "batches.json"`；`--batch X` 解析为**累积前缀**（执行到 X 为止的所有 batch，不只有 X） | `check.py:30`、主流程 `258-335` |
| 2 | 校验 `batches.json` 结构 | 顶层 `schema_version/allowed_skips/batches`；batch 项只允许 `id/required_files/required_tests` | 见 5.2 |
| 3 | `required_files` 存在性 | 先于 lint 执行（fail fast）；相对路径默认按 `backend/` 解析，`CONTRACTS.md`/`ARCHITECTURE.md`/`docs/` 等按仓库根解析 | `check.py:82-100` |
| 4 | Ruff lint | `ruff check`（仅 Harness 包） | `check.py:35-40`、主流程 |
| 5 | Ruff format 检查 | `ruff format --check` | 主流程 |
| 6 | mypy | `mypy src` | 主流程 |
| 7 | pytest + JUnit 校验 | pytest 产出 JUnit XML 到 `.artifacts`；逐模块核对 required tests 的 executed/skipped 计数；required 测试被 skip 直接失败，except `allowed_skips` 白名单（白名单须双向匹配：多余条目也失败） | `check.py:108-151` |
| 8 | 干净安装 | 构建 wheel（`--no-isolation`）→ 定位唯一 `harness_core` wheel → 排除业务包 → 建隔离 venv → `pip install --no-index --no-deps` → 在仓库外 `import` 验证 | `check.py:176-255` |
| 9 | 汇总 | 任何一步失败 exit 1；打印 summary | `check.py:50-59`、`258-335` |

### 5.2 `batches.json` 字段与累积语义

- 顶层只有 `schema_version`、`allowed_skips`、`batches` 三个键（本次实际运行确认）。
- 34 个 batch，实际 id 序列（照录）：`Batch01..Batch10, Batch201..Batch208, Batch12, Batch209..Batch211, Core-P1..Core-P3, Personal-P2, Core-P4, Core-P5, Batch14, Core-P6a, Core-P6b, G2-H, Batch15, Batch16`。历史 id 命名不统一（`Batch201`、`Core-P1`、`G2-H` 混用）。
- 每个 batch 只有 `id`、`required_files`、`required_tests` 三个字段（全部 34 项并集确认）。
- 最后一项 `Batch16`：12 个 required_files、0 个 required_tests（仅文件存在性约束）。
- 顶层 `allowed_skips` 只有 2 条，均为 `tests.harness.contracts.test_batch01_contracts::...run_budget`（精确 pytest node id）。
- 语义：`--batch` 是**累积前缀**，因此「新增 batch」只能追加到末尾才不会改变既有 batch 的 required 集合与 CI 覆盖；插入中间会改变后续所有 batch 的累积内容。

### 5.3 新增一个 Batch 的可执行步骤（照做清单）

1. **先落代码/测试文件，再改门禁**：新增契约测试建议放 `backend/tests/harness/contracts/`（现有命名如 `test_context_compaction_events.py`），Hook 行为测试放 `backend/tests/harness/lifecycle/`（目录已存在），端到端/恢复放 `backend/tests/harness/acceptance/` 与 `integration/`。pytest 默认只收集 `tests/harness`（`backend/pyproject.toml:62-64`），conftest 已注入仓库根路径并封锁网络（`backend/tests/harness/conftest.py:15-17, 25-45`），新测试不要依赖网络或外部服务。
2. **追加 batch 条目到 `backend/scripts/batches.json` 的 `batches` 数组末尾**，形如：
   ```json
   {
     "id": "Core-P7",
     "required_files": [
       "docs/contracts/context-management-v1.md",
       "src/harness_core/lifecycle/registry.py",
       "src/harness_core/runtime/engine.py",
       "tests/harness/contracts/test_context_management_v1.py"
     ],
     "required_tests": [
       "tests.harness.contracts.test_context_management_v1"
     ]
   }
   ```
   注意：`required_files` 相对 `backend/` 解析，`docs/`、`CONTRACTS.md`、`ARCHITECTURE.md` 前缀的路径按仓库根解析（`check.py:82-86`）；`required_tests` 是 pytest 模块 dot path，文件内所有用例都必须执行（skip 需进顶层 `allowed_skips`）。
3. **补齐 required_files 中列出的所有文件**：`required_files` 在 lint 之前校验（fail fast），缺文件则门禁第一步即失败（`check.py:89-100`）。
4. **不要把新测试放进 `allowed_skips`**：`allowed_skips` 是全局顶层、精确 node id、双向匹配（多写也失败，`check.py:142-148`）。契约测试应保持必过；若确实需要临时 skip，需同时改顶层数组并在报告里写明理由。
5. **如需 CI 覆盖新 batch**：CI 当前固定跑 `--batch Batch10`（`.github/workflows/harness-offline.yml:60`）。把该参数改为新 batch id（或另加 job）。注意 CI 的 `--suite/--profile` 参数若被引入，必须与真实 pytest 目录一致（`SUMMARY.md` B10-1 记录了 `--suite full` 指向不存在目录的问题，属未修阻塞）。
6. **本地验证命令**（必须在 `backend/`，本次审计未执行）：
   ```powershell
   uv sync --locked
   uv run --locked python -c "import sys; print(sys.executable)"   # 必须指向 backend/.venv
   uv run --locked python scripts/check.py --batch <新 batch id>
   ```
   门禁会在 `.artifacts` 下创建并清理 pytest 临时目录；保留该机制。
7. **不要改 `allowed_skips` 之外的既有 batch 字段**；如必须调整既有 batch（例如补 required_tests），视为对历史验收口径的变更，应在报告里单独说明并重跑影响范围内的 batch。
8. **文档同步**：新增 Batch 的验收结果只以 `docs/reports/` 为准；同时若本契约仍未 Accepted，§19 的「实现状态/验收锚点」清单应由契约作者补齐（审计不改既有文档）。

### 5.4 新增契约测试应放哪（目录约定）

- 契约/类型/序列化：`backend/tests/harness/contracts/`（如 `test_context_compaction_events.py`、`test_batch01_contracts.py`）。
- 安全/隐私：`backend/tests/harness/security/`（如 `test_context_compaction_privacy.py`）。
- 生命周期行为（贡献/观测/控制型扩展）：`backend/tests/harness/lifecycle/`。
- 端到端与恢复：`backend/tests/harness/acceptance/`（如 `test_core_v3_compaction_runtime.py`、`test_core_v3_compaction_recovery.py`）与 `backend/tests/harness/integration/`（如 `test_context_baseline.py`）。
- 架构依赖审查：`backend/tests/harness/architecture/`（目录存在；新增 hook 若引入依赖方向变化需加此目录用例）。

### 5.5 当前门禁可信度警告（与新增 Batch 直接相关）

`docs/reviews/workspace-review-2026-12-07/SUMMARY.md` 已记录两个会让「门禁绿」失真的阻塞：
- B09-2：cache 回归门禁恒真（`cache_read_ratio` vs `weighted_cache_hit_ratio` 口径不一致，`max_cache_hit_drop` 永不触发）；
- B10-1：CI 中 `--suite full` 指向不存在的目录 / 与真实 suite 不一致。
另有 `B01-1`（MemoryReader 与 context contribution 全局互斥，新增 Contributor 会静默丢 memory 源）、`B09-1`（baseline provider_source 新键导致 HEAD 与已提交 baseline 不可比）等。**在这些问题修复前，新增 Batch 的「PASS」不能作为契约达标证据。** 另：工作区 tracked 变更 133 files 且 `docs/contracts/context-management-v1.md` 未跟踪入仓，验收入口本身尚未冻结。

---

## §6 冲突、风险与必须解决的阻塞

### 6.1 本线（Hook/观测/持久化/准入/门禁）的阻塞项

| # | 阻塞 | 影响契约条款 | 证据 | 建议的最小修法 |
|---|---|---|---|---|
| B-1 | 14 个逻辑阶段只有 1 个可注入锚点（Contribution Acceptance）；观测锚点仅 `event.committed` | §7.2、§7.3 | §1.4 表；`registry.py:28-36` | 至少新增 `context.build.before`、`context.projection.after`、`context.snapshot.created`、`context.compaction.before/after` 5 个观测点（可复用 Kernel 的 observe 路径，不改贡献语义） |
| B-2 | 契约只分贡献/观测两类，实现有第三类「控制型」 | §7.1 | `kernel.py:306/331/414/651/772` | 契约补「控制型」定义（失败是否阻断、多实例裁决、幂等要求） |
| B-3 | 规则版本不可从 Run 记录识别 | §5.3、§6 | §4.3；`contracts/context.py:588-668`、`composition.py:263-335` | manifest 增 `lifecycle_registry_digest` + selection policy 版本；准入时写 checkpoint |
| B-4 | before/after 上下文视图与组件级 diff 不存在；Snapshot 不落库 | §15.2、§15.3、§15.4、§14 | §2.3、§3.2 | 见 §2.4 四步；先补 manifest 级 diff（数据已有），再补块级（需 snapshots 持久化或可重建视图） |
| B-5 | Hook 诊断只在内存，不可事后审计 | §15.1、§17 | `kernel.py:301-304` | 诊断记录按 commit 边界聚合成 Journal 安全字段（或 debug capture 通道） |
| B-6 | `ContextSourceManifest` 缺 lifetime/update-policy/selection 版本 | §9、§14 | `contracts/context.py:588-668` | 契约 §19 明确「哪些版本进 manifest」；实现侧加可选字段并保持 `from_dict` 向后兼容（与 02 报告附录 B 一致） |
| B-7 | 门禁可信度（B09-2/B10-1 + 未提交 WIP） | §16 验收、§18 | `docs/reviews/workspace-review-2026-12-07/SUMMARY.md` B09-2/B10-1；`check.py:108-151`、CI `harness-offline.yml:60` | 先修门禁再宣称 PASS；新 batch 追加到末尾并用 `--batch <新id>` 全量重跑 |

### 6.2 其他真实风险

1. **规格 vs 实现的验收口径冲突**：契约 §15.4 要求 Inspector 只消费「已提交事实」且不能把未经验证的重建当作真实模型输入；当前 Inspector 已只读 Journal，但 `context_source_versions`/`context_budget` 未消费（§2.2），一旦有人用 manifest 反推「真实输入」，会越过「Snapshot 正文不落库」的事实边界——需要契约明确「manifest 级 diff 是合法视图，块级视图必须有快照持久化或重建白名单」。
2. **恢复路径依赖事件反推**（`engine.py:6743-6803`）：若某次提交的事件序列缺失/被裁剪，或 `MODEL_STARTED` 的 `context_source_versions` 字段被后续 schema 变更移除，恢复将无法校验基线；建议把「model_started 必带 manifest」写成契约/测试约束（当前实现总是带，见 `engine.py:6307`，但无契约测试保护——未验证是否存在该测试）。
3. **新增 Contributor 会静默丢 memory 源**（SUMMARY B01-1）：新增 Hook 测试若覆盖 contributor，需要显式回归 memory 源；否则门禁绿但行为退化。
4. **Hook 超时统一 10s**（`composition.py` 各处 `timeout_ms=10_000`）：对慢贡献者（如远程检索）不可调；契约 §7.3 若要求「超时可配置」，当前只能改 Host 组装代码。`ExtensionRegistration` 本身支持每项 timeout（`registry.py:20-21` 上下界），Host 侧未暴露配置。

### 6.3 未验证 / 未覆盖范围（诚实声明）

1. `context/builder.py` 的实现细节（是否纯函数、是否有副作用、贡献片段的位置映射）——未读，§10/§14 中相关判断标注「未验证」。
2. `events/observations.py`（6,982 B）未读；`events/projector.py` 仅通过事件字段与读到的片段交叉引用，未逐段核验。
3. Runtime recovery（`backend/src/harness_core/runtime/recovery.py`）本轮只做 grep 级核验（压缩/摘要/基线字段无命中），未逐函数读；`supervision.py` 只核验了 admission 相关行。
4. `harness_core/lifecycle/kernel.py` 的超时/降级行号来自早前完整阅读与后续 grep 交叉，未在最终快照逐行重读（文件未改动，风险低）。
5. 未执行任何 pytest/uv 命令，因此「哪些测试当前通过」未验证；门禁结论均基于脚本逻辑与历史报告。
6. 未核对 W9 原始决议文档与 `CONTRACTS.md §7.12` 的行号对应（仅从 ADR 引用确认 W9 范围）；W9 source manifest 的契约原文行号未逐条核对。
7. 未检查前端 SSE 对公共事件字段的实际消费（§2.1 公共投影裁剪的后端事实已核，前端影响未验证）。

### 6.4 对 Lead 的一句话结论

Hook 基础设施（注册/顺序/超时/隔离/权限边界）已具备且质量高于契约当前描述，但契约 §7.2 所需「阶段锚点」、§15 所需「before/after 观测」、§5.3/§6 所需「规则版本可识别」、§14 所需「Snapshot 持久化边界」均未落地；新增 Batch 接入门禁本身是纯配置追加（`batches.json` 末尾 + tests 目录约定 + CI `--batch`），真正的阻塞在「门禁可信度」与「契约 §19 未补、验收口径未冻结」。

---

## 附录 A：本次审计实际读取/引用的关键文件

- 契约：`docs/contracts/context-management-v1.md`（§5–§17、§19 待补）、`docs/contracts/harness-lifecycle-extensions-v1.md`、`docs/adr/ADR-0028-...md`、`docs/adr/ADR-0032-...md`
- Lifecycle：`backend/src/harness_core/lifecycle/registry.py`、`kernel.py`、`backend/src/harness_host/composition.py`
- Runtime：`backend/src/harness_core/runtime/engine.py`（`_call_model`、`_contribute_context`、`_source_manifest`、`_restore_context_baseline`、compaction/model_started 事件、Hook 调用点）、`runtime/admission.py`、`ports/admission.py`、`runtime/supervision.py`（admission 相关段）、`runtime/recovery.py`（grep 级）
- 观测：`backend/src/harness_core/contracts/events.py`、`events/projector.py`（引用）、`backend/src/harness_host/run_inspector.py`、`run_inspector_contract.py`、`debug_capture.py`
- 持久化/应用层：`harness_application/sessions/context_projection.py`、`service.py`（admission/freeze 段）、`harness_adapters/state/sqlite.py`（admission 段）、`harness_core/state/`（grep）
- 门禁：`backend/scripts/check.py`（全文）、`backend/scripts/batches.json`、`backend/pyproject.toml`、`backend/tests/harness/conftest.py`、`.github/workflows/harness-offline.yml`
- 报告/评审：`docs/reviews/workspace-review-2026-12-07/SUMMARY.md`、`docs/reports/Context-Engineering-Benchmark-*`（标题级）、`docs/reports/context-compaction-budget-driven.md`（ADR 引用级）
- 同目录：`01-mapping-and-conflicts.md`、`02-context-code-audit.md`（交叉引用，未重复其逐节表）

## 附录 B：门禁新增 Batch 的最短 checklist

1. 测试文件落到 `backend/tests/harness/{contracts|lifecycle|acceptance|integration|security}/`，离线、无网络。
2. `backend/scripts/batches.json` → `batches` 末尾追加 `{id, required_files, required_tests}`。
3. required_files 全部存在；required_tests 模块内无 skip（否则改顶层 `allowed_skips`，需理由）。
4. 需要 CI 覆盖则改 `.github/workflows/harness-offline.yml:60` 的 `--batch`。
5. `cd backend; uv sync --locked; uv run --locked python scripts/check.py --batch <新id>`。
6. 结果写 `docs/reports/`；契约 §19 状态由契约作者同步。
