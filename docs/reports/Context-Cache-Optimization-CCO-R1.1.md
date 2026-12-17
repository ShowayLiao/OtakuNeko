# CCO-R1.1：连续增长、历史投影与恢复证据收尾报告

- 批次：CCO-R1.1（CCO-R1 独立复审后的收尾修复）
- 日期：2026-12-14
- 上游计划：`docs/superpowers/plans/2026-12-14-context-cache-cco-r1-1.md`
- 复审来源：`docs/reports/Context-Cache-CCO-R1-Independent-Review-2026-12-14.md`
- 关联决策：`docs/adr/ADR-0047-context-timeline-revisions-and-projection-trust.md`（CCO-R1.1 修订，决策 9/10/11）
- 契约：`CONTRACTS.md` §7.12、§8.4；`docs/contracts/context-management-v1.md` §21
- 门禁：`uv run --locked python scripts/check.py --batch CCO-R1.1`
- 状态：**未提交 commit**；只执行 CCO-R1.1，未进入 R2、R3、R4、P6

## 1. 范围与结论

本批按独立复审报告修复 R1 遗留的三处语义-实现缺口，全部采用“先写失败回归测试、确认旧行为失败原因，再最小修改”的方式落地，未放宽既有验收口径。

| # | 复审缺口 | 修复结论 | 证据 |
| --- | --- | --- | --- |
| A | 连续增长时，旧携带块先进入预算，最新 user/assistant 轮在候选构建中被排除；复审实测最新引用 4/8（对照 8/8），且测试重建第 n 轮当“前驱”而非传第 n−1 轮真实快照 | 携带块降为“较旧材料候选”，与本次轮次统一按新→旧排序；每轮先原文、再该轮可重证的携带表示、最后整轮折叠；旧携带块不得挤掉最新轮；被携带轮次重发 snip index 证据；折叠无法证明不劣于对照时回退无前序构建并记 `reuse_quality_regression` | §4.1、§5.1；`test_continuous_growth_with_real_previous_snapshot_keeps_newest_turn` 等 |
| B | Builder 预算排除后清单仍声明采用完整历史投影：复审 1500/2500/4096 窗口分别仅 0/2/4 条历史可见，清单却都声明 10 条 | 在 Builder 最终清单阶段判定 `served_refs` 是否被完整覆盖；未覆盖则丢弃本次不适用的 `history_projection`、写 `history_projection_trimmed`，构建元数据与 Journal 均保持“未服务完整投影”的事实；无关 Memory 裁剪不使纯历史投影失效；发布继续严格在助手消息提交成功之后 | §4.2、§5.2；`test_builder_budget_exclusion_discards_served_projection_claims` 等 |
| C | 恢复只校验追加兼容与事实前缀，接受缺证：紧凑计数 2→99、移除 revision 与序号、同身份同版本摘要变化均被接受 | Journal 旁路证据带显式格式键 `full-v1`/`delta-v1`/`revision-v1`；写入侧显式表达空事实清单与追加增量下限；恢复按格式自洽、revision 连续/计数一致、增量事实数、同身份同版本摘要、被移除身份重现逐项校验；无法无损记录时派发前受控失败；新增公开 `resume` 中断再继续测试 | §4.3、§5.3；`test_restore_rejects_*`、`test_resume_replays_timeline_revisions_without_repeating_tool_work` |

三项均完成；定向测试 G1–G4 共 40+34+50+31 项通过，Ruff（`src benchmark tests/harness`）与 Harness 类型检查通过；统一门禁 PASS、cache-v3 结果见 §8。真实 Provider 缓存命中、费用与首 token 延迟仍为 **NOT RUN**（见 §9）。

## 2. 基线与改动文件

基线：R1 完成后的工作树（含 CCO-P1..P5、WEB-P0、CCO-R1 的未提交改动），HEAD `bde3333c59cda8f0a19972f556af6489e9461a1c`，本批未提交、未改动历史基线与验收口径；工作树另有并行 Web-Retrieval/GenUI 会话的未跟踪与修改文件，本批为通过统一门禁的格式检查，仅对其中的 4 个文件执行 `ruff format`（无语义修改，见 §9），未改动其他内容。

R1.1 本批新增/修改（file 为当前工作树路径）：

- `backend/src/harness_core/contracts/context.py`
  - 新增 Journal 旁路格式常量 `CONTEXT_JOURNAL_FORMAT_KEY="context_versions_format"`、`full-v1`、`delta-v1`、`revision-v1`；不新增主 manifest 字段，`context-input-v8` 载荷不变。
- `backend/src/harness_core/context/builder.py`
  - 携带块与本次轮次在 L2 统一按“新→旧”调度：被采用的轮次先试原文，放得下保留原文；否则使用上一轮已重证过的携带表示（计入 `reused_intervals`/`reused_refs`，`content_version == SNIP_POLICY_VERSION` 时重发 `snip_entry` 证据）；仍不行才转为 pending。普通 pending 轮保持“原文→microcompact→pending”；L1 只对 pending 轮按新→旧尝试 snip，携带整轮折叠移到 L1 之后并受预算门控，覆盖轮次在当前窗口可容纳时回退逐轮表示——旧携带块不会先占预算挤掉最新轮；
  - 新增质量回退：以无前序构建为对照，`raw > shortened > collapse-covered`；候选表示劣于对照且属质量回归时整体回退并记 `reuse_quality_regression`（`fallback_reason`）；
  - 新增 `_uncovered_served_history_refs`；`_assemble` 在预算未覆盖全部 `served_refs` 时丢弃 `history_projection`、追加 `history_projection_trimmed` 警告，并在构建元数据写排除原因（`builder_budget_exclusion`、未覆盖引用数）。
- `backend/src/harness_core/runtime/engine.py`
  - 写入侧 `_journal_context_versions` 显式标记格式：完整清单=`full-v1`（空清单也显式写空 `accepted_facts`）；追加增量=`delta-v1`（带累计事实数并校验增量 payload 预算）；紧凑修订=`revision-v1`（带事实计数与连续序号）；
  - 恢复侧 `_merge_journal_source_versions` 按格式键分派；`_restore_context_baseline` 严格重放：revision 序号连续且与事件计数一致、重放结果与已提交事实一致、`delta-v1` 增量与累计数一致、同身份同版本摘要变化拒绝、被移除身份不得重现、显式区分空列表与字段缺失；无格式键的旧事件只接受可自描述的旧形态（完整清单/带计数追加增量/带计数紧凑修订）；
  - 无法在 `MAX_EVENT_PAYLOAD_BYTES` 内无损记录时在派发前抛 `ContractValidationError`，不截断、不改事件上限（公共常量仍为 32,768）。
- `backend/src/harness_application/sessions/service.py`
  - 投影发布严格在助手消息提交成功之后（普通 `_execute` 与恢复路径一致）；提交失败/中断/等待/取消/未成功 Run 不发布；迟到写只告警不覆盖（CAS `base_projection_version`，沿用 R1）。
- 测试：
  - `backend/tests/harness/context/test_context_management_v1_compaction.py`：新增“真实前驱连续增长保持最新轮”“窗口足够时关键事实仍为原文”两个用例；`window_growth` 用例改为传入真实快照并按新→旧语义断言（窗口增长允许恢复原文、无复用步必须等于无前序确定性构建）；26 项全部通过。
  - `backend/tests/harness/integration/test_session_projection_reuse.py`：新增 4 项 B 组用例（三窗口预算排除、完整窗口发布、Memory 裁剪不失效、助手提交失败不发布）；17 项全部通过。
  - `backend/tests/harness/integration/test_context_refresh_policy.py`：新增 5 项 C 组用例（三项负例拒绝、旧式完整清单通过、32,768 边界派发前失败），并把既有恢复用例适配显式格式；19 项全部通过。
  - `backend/tests/harness/acceptance/test_core_v2_architecture_e2e.py`：新增公开入口 `test_resume_replays_timeline_revisions_without_repeating_tool_work`（真实 SQLite Journal + 中断注入 + `service.resume_run`）；6 项通过。
  - `backend/tests/harness/contracts/test_context_manifest_baseline.py`、`backend/tests/harness/integration/test_core_v3_cache_and_usage.py`：仅适配 Journal 证据的显式格式键（不改变断言目标），恢复/增量用例继续通过。
- 文档与批次登记：
  - `docs/adr/ADR-0047-context-timeline-revisions-and-projection-trust.md`（决策 9/10/11）；
  - `CONTRACTS.md` §7.12/§8.4 的 CCO-R1.1 补充；`docs/contracts/context-management-v1.md` §21；
  - `backend/scripts/batches.json` 新增 `CCO-R1.1` 条目（报告作为必需文件）。

当前文件指纹（SHA256 前 16 位，便于复核；本批开始前未单独采集“改前”哈希，以 R1 报告记录的工作树状态为基线）：

| 文件 | SHA256 前缀 |
| --- | --- |
| `backend/src/harness_core/context/builder.py` | `7053a20797ba73eb` |
| `backend/src/harness_core/runtime/engine.py` | `beb8be7157cf8108` |
| `backend/src/harness_core/contracts/context.py` | `0f1277ebf7fdbbf7` |
| `backend/src/harness_application/sessions/service.py` | `4434c249391132c8` |
| `backend/tests/harness/context/test_context_management_v1_compaction.py` | `4f648b59ca5b62de` |
| `backend/tests/harness/integration/test_session_projection_reuse.py` | `54a5126a07b3754d` |
| `backend/tests/harness/integration/test_context_refresh_policy.py` | `247d897c5c49eaf8` |
| `backend/tests/harness/contracts/test_context_manifest_baseline.py` | `8d47398ec933273e` |
| `backend/tests/harness/integration/test_core_v3_cache_and_usage.py` | `cf8edb4f8bbf3d1d` |
| `backend/tests/harness/acceptance/test_core_v2_architecture_e2e.py` | `e1fa8360f666aaef` |
| `docs/adr/ADR-0047-context-timeline-revisions-and-projection-trust.md` | `c094ed399561d05b` |
| `CONTRACTS.md` | `0c74b9294bcc2288` |
| `docs/contracts/context-management-v1.md` | `faef376c3d363b42` |
| `backend/scripts/batches.json` | `bb84043c49767fcb` |

## 3. 契约修订

### 3.1 A：携带块服从当前轮次优先级（ADR-0047 决策 9）

上一 Snapshot 的携带块只是较旧材料候选，必须与本次新增轮次统一按“新→旧”排序：最新轮最优先得到原文，其次该轮可重证的携带表示（snip/同策略重压缩），最后才降为整轮折叠。旧携带块不得因先进入预算而挤掉最新 user/assistant 轮；被带到下一轮的轮次必须重新生成 index/structure 证据；折叠覆盖的轮次在窗口可容纳时回退逐轮表示并记 `reuse_quality_regression`；候选表示质量不得低于同窗口无前序对照（原文 > 摘要 > 占位符/折叠覆盖）。原有预算、授权、必需原文与完整工具组约束不变。冲突的旧测试改为“窗口可同时容纳旧块与最新轮”的参数，不放宽断言。

### 3.2 B：预算裁剪后不得声明完整投影（ADR-0047 决策 10）

除 Profile 预裁剪外，Builder 最终清单因预算未覆盖 `served_refs` 的全部历史引用时，也丢弃本次不适用的 `history_projection` 并写 `history_projection_trimmed`，在构建元数据与 Journal 中保持“未服务完整投影”的事实；无关来源（Memory/指令）的裁剪不得使纯历史投影失效。投影发布严格发生在助手消息提交成功之后：提交失败、中断、等待、取消与未成功 Run 均不发布；迟到写只告警不覆盖。区分摘要合法覆盖、模型可见表示与权威游标，不按消息数量直接判定覆盖；临时排除不得固化进下一轮历史。

### 3.3 C：Journal 证据带显式格式标识，恢复严格重放（ADR-0047 决策 11）

写入侧在 `context_source_versions` 旁路增加格式键：`full-v1`（完整事实清单）、`delta-v1`（追加增量+累计计数）、`revision-v1`（紧凑修订证据+事实计数+连续序号）。无格式键的旧事件只按可自描述的旧形态读取，缺失字段不得推断为可信旧版。恢复对每个事件校验格式自洽、revision 序号连续且与事件计数一致、增量与累计事实数一致、同身份同版本摘要变化拒绝、被移除身份不得重现、空列表与字段缺失显式区分。超过 32,768 字节 payload 预算且无法无损记录时在派发前受控失败，不截断、不改上限、不跳步。至少一条公开恢复入口（`resume`）的中断再继续测试覆盖可见内容、顺序与工具副作用次数；私有恢复函数测试只作单元证据。

兼容与回退：主 manifest 字段、`context-input-v8` 载荷与既有事件类型不变；新格式键只在旁路证据中出现并由 R1.1 写入/读取，R1.1 代码可读取 R1 旧事件（按旧形态），R1 旧代码读取 R1.1 新事件时可能因未知旁路字段拒绝——本批未提交、未产生生产 Journal，回退方式为还原本批文件；如需长期前向兼容，后续批次应增加“忽略未知旁路键”的最小修订（本批不扩大范围）。

## 4. 失败测试与修复断言

### 4.1 A：连续增长最新轮被排除

失败测试（先于修复写入）：按复审报告，将第 n−1 轮的实际 `ContextSnapshot` 传给第 n 轮（不重建），窗口 1500、预留 256、每条填充 400 字符，n=2..10；逐轮断言最新 user/assistant 两条引用必须入选，且表示不劣于同窗口无前序对照。修复前候选在奇偶跳变中反复丢失最新轮（复审实测最新引用 4/8；`test_continuous_growth_with_real_previous_snapshot_keeps_newest_turn` 在 n=3 起报 `turn 3: newest reference history-2:user was dropped`）。根因：(1) `_compaction_carryover` 的单跳门控在上一快照为复用构建时直接返回空，导致下一跳退化为重建；(2) 携带块在 L2 已按旧顺序预先占用预算，L1 snip 只处理本次 pending 轮次，最新轮排到 snip 时空间已被旧块占据；(3) 被采用轮次的 snip 证据未重发，下一次构建无法继续作为候选。

修复断言（现均通过）：

- 每轮最新 user/assistant 引用都存在，且 `content_version` 与无前序对照相同（允许同为 snip 摘要，不允许更差）。
- 关键事实用例：窗口 6000、3 轮历史时，传入前序快照后最新轮原文与对照一致进入最终请求（`content_version is None`）。
- 窗口增长用例：有复用步保留旧压缩前缀且 `fallback_reason is None`；无复用步输出必须与无前序确定性构建完全一致（防止“降级后随便构造”）。
- 同历史可复用正例、必需引用 412/417 字符原文、超限失败、工具配对断言保留；窗口收缩重压缩仍计入 `rewrote_existing`。

最终实现方向（首轮统一门禁发现 batch08 回归后修订）：adopted 轮不能靠“L2 跳过 + L1 合并”补位——L2 先按新→旧处理 pending 轮会吃掉预算，轮到更新的 adopted 轮时原文与携带表示都放不下，最新轮被排除并触发质量回退（`reused_intervals=0`）。现改为 adopted 分支直接进入 L2 的统一新→旧循环（原文→携带表示→pending），从结构上保证“更新的轮次先得到表示”；回归证据见 §4.4 与 §5.1。

### 4.2 B：预算排除后仍声明完整投影

失败测试（先于修复写入）：默认 Profile、10 条历史（FakeModelB，交替 user/assistant 400 字符），在 1500/2500/4096 三个窗口运行；断言模型可见历史块数分别 0/2/4，且 Snapshot `source_versions.history_projection is None`、构建元数据 `history_projection_trimmed` 原因 = `builder_budget_exclusion`、未覆盖引用数 10/8/6、Journal `MODEL_STARTED` 的 `context_source_versions` 不含 `history_projection`、运行前后 Session 投影版本与内容不变。修复前 Builder 只在 Profile 预裁剪时丢弃投影，预算排除后仍把原投影放进清单（复审：5029–5037 行按 `derive_excluded_refs` 判断，漏掉 `source_excluded_refs`），三个窗口分别仅 0/2/4 条历史可见却声明 10 条。

修复断言（现均通过）：

- B1 三窗口：警告 `history_projection_trimmed` 存在；manifest 投影为 None；`build_metadata["history_projection_trimmed"]["reason"]=="builder_budget_exclusion"`；模型请求历史消息数 = 可见历史块数（0/2/4）；Journal 无投影；运行前后 `before.projection_version`/`served_refs` 不变（未发布）。
- B2 完整窗口（12000）：无 trimmed 警告，投影保留，可见历史 10 条且全部 RAW；Run 成功后投影版本 +1、`baseline_version` 不变、`served_refs==10`、entries 全 RAW。
- B3 Memory 预算裁剪（limit 2000、memory 3000 字符）：历史块保留、投影保留、无 trimmed 警告、`excluded_refs==["memory:1"]`。
- B4 助手提交中断（monkeypatch `_commit_assistant_turn` 抛错）：Run 失败、Transcript 无助手条目、存储投影不变（错误采用/发布计数 0）。
- 既有 R1 发布时序用例（失败/等待/中断/CAS 迟到写）继续通过。

### 4.3 C：恢复接受缺证、数量不符或无依据变化

失败测试（先于修复写入）：用 FakeModelA + 稳定 Memory 产生两条真实 `model.started` 事件，在内存副本上按复审报告构造三项负例：紧凑清单计数 2 改 99；紧凑清单丢失 revision 证据与序号；完整清单下同身份同版本摘要改变且无修订证据。修复前分别复现“接受且得到 2 事实/1 事实”“接受”“接受”，`_accepted_timeline_append_compatible` 只比较 identity 顺序，不校验版本/摘要。

修复断言（现均通过）：

- 计数 2→99：`ContractValidationError: accepted fact count changed`（revision-v1 计数必须等于重放结果）。
- 移除 revision 与序号（计数=2）：`ContractValidationError: context timeline revision evidence is missing`。
- 完整清单、同身份同版本、摘要改变且无修订：`ContractValidationError: accepted context timeline changed`（同身份同版本只允许完全相等，变化必须由 revision 重放）。
- 旧式无格式完整清单：仍可读取，恢复后 facts 与 ground truth 一致（`test_restore_accepts_a_legacy_unmarked_full_manifest`）。
- 32,768 边界：将 `MAX_EVENT_PAYLOAD_BYTES` monkeypatch 为 1,200，写入侧在派发前抛 `ContractValidationError: ... payload budget`；公共常量仍为 32,768（不截断、不改上限）。
- 公开恢复入口中断再继续（真实 SQLite Journal + 提交后注入进程崩溃）：`service.resume_run` 成功，`tool.invocations == 1`（工具副作用不重复）、`model.requests == 2`，恢复后请求可见新 Memory 正文且不含旧正文，顺序为“用户输入在工具观察之前”，Transcript 为 `[USER, ASSISTANT]`，最终回答正确。
- 合法的更新/删除/清空后追加/纯追加：由 `test_restore_replays_a_journaled_timeline_removal`（既有恢复用例，已适配显式格式）与 `test_core_v3_cache_and_usage.py` 的追加增量用例覆盖，继续通过。

### 4.4 统一门禁发现并修复的 batch08 长上下文回归

- 首轮统一门禁（§8.1）在既有 `tests/harness/acceptance/test_batch08_long_context.py::test_long_conversation_compacts_and_completes_with_two_model_calls` 报 `assert reuse["reused_intervals"] >= 1`（实得 0）：中间版本把 adopted 轮从 L2 移出、改由 L1 合并重排，但 L2 先按新→旧处理 pending 轮并占用预算，轮到更新的 adopted 轮时原文与携带 snip 均放不下 → 最新轮被排除 → 候选质量低于对照 → 触发 `reuse_quality_regression` 回退，压缩动作重发、复用区间 0。
- 修复：恢复“L2 统一新→旧调度”（§4.1 末尾），adopted 轮在自身轮位上先试原文、再试携带表示、最后 pending；L1 仅对 pending 轮按新→旧尝试 snip。该结构下最新轮总是先于较旧轮得到表示，与 §3.1 契约一致。
- 复验：batch08 + 压缩 26 + 投影 17 + e2e 6 共 57 passed；G1–G4 40/34/50/31 全 PASS；batch08 探针 `captured=0`（无质量回退），长上下文运行 `reused_intervals=1`、最新轮保持原文。

## 5. 修复前后量化数据

数据来源：`backend/.artifacts/probe_r11_growth.py`、`backend/.artifacts/probe_r1_1_windows.py`（若存在则引用同源断言）、B/C 组定向测试断言、`backend/.artifacts/cco-r1-1/cache-v3/` 与 `backend/.artifacts/probe_r11_pairing.py`。修复前数值来自独立复审报告与 R1 回归复现。

### 5.1 A：连续增长 8 个候选步（窗口 1500、预留 256、每轮 400 字符，传真实前驱快照）

| 第 n 轮 | 最新 user 表示（候选/对照） | 最新 assistant 表示（候选/对照） | 最新引用入选 | 压缩动作 | 块数 |
| --- | --- | --- | --- | --- | --- |
| 3 | snip/snip | snip/snip | 2/2 | 1 | 4 |
| 4 | snip/snip | snip/snip | 2/2 | 1 | 4 |
| 5 | snip/snip | snip/snip | 2/2 | 1 | 4 |
| 6 | snip/snip | snip/snip | 2/2 | 1 | 4 |
| 7 | snip/snip | snip/snip | 2/2 | 1 | 4 |
| 8 | snip/snip | snip/snip | 2/2 | 1 | 4 |
| 9 | snip/snip | snip/snip | 2/2 | 1 | 4 |
| 10 | snip/snip | snip/snip | 2/2 | 1 | 4 |

汇总：候选最新引用保留 16/16（修复前 4/8），8 个候选步全部与同窗口无前序对照表示一致（snip-v1 摘要，318/333 字符）；该窗口下对照同样只能摘要，故“原文/摘要/占位符/排除”分类为 0/16/0/0，无排除、无占位符替换。复用元数据在该固定窗口缺席（携带区间放不进同一预算），属于“正确性优先于复用”的可接受结果；进入请求的关键事实原文由 6000 窗口用例覆盖（最新轮 user/assistant 均为原文，`content_version is None`）。动作数从 R1 复用构建的 5 降到 1，但本批不把动作减少作为放行条件。

补充（batch08 长上下文配置：40 轮、`context_limit=3000`、budget 10000）：最终实现保留最新轮原文并复用 1 个区间、无质量回退（§4.4）；即“信息质量优先”与“复用仍有收益”在此配置同时成立。

### 5.2 B：三窗口投影与发布明细（默认 Profile、10 条历史、共 5 次种子 Run 后第 6 次 Run）

运行前 Session 投影版本 5、`served_refs=8`。

| 窗口 | 模型可见历史块 | 未覆盖投影引用 | 修复前 | 修复后 |
| --- | --- | --- | --- | --- |
| 1500 | 0 | 10 | 声明 10 条、投影被采用（复审） | 投影丢弃，`history_projection_trimmed` + `builder_budget_exclusion`，Journal 无投影，运行后版本/内容不变 |
| 2500 | 2 | 8 | 同上 | 同上（可见 2 条） |
| 4096 | 4 | 6 | 同上 | 同上（可见 4 条） |
| 12000（正例） | 10（全 RAW） | 0 | — | 投影保留并发布：版本 5→6，`served_refs=10`，运行成功 |

辅助数据：B3 Memory 裁剪仅使 `memory:1` 退出（`excluded_refs=["memory:1"]`），历史块与投影保留、无 trimmed 警告；B4 助手提交失败时错误采用/发布均为 0。

### 5.3 C：恢复正反例矩阵

| 场景 | R1 行为 | R1.1 行为 |
| --- | --- | --- |
| 紧凑计数 2→99 | 接受（2 事实） | 拒绝：`accepted fact count changed` |
| 紧凑清单丢弃 revision 与序号 | 接受（1 事实） | 拒绝：`context timeline revision evidence is missing` |
| 同身份同版本摘要改变、无修订 | 接受 | 拒绝：`accepted context timeline changed` |
| 旧式无格式完整清单 | 接受 | 接受（可自描述旧形态），facts 与 ground truth 一致 |
| 合法更新/删除/清空后追加/纯追加 | 通过 | 通过（revision 重放与追加增量校验） |
| 32,768 字节边界（上限 monkeypatch 为 1,200） | 可能写出超限事件 | 派发前受控失败（`payload budget`），公共上限不变 |
| 公开入口 `resume` 中断再继续 | 未覆盖 | 通过：工具副作用 1 次、模型请求 2 次、可见内容/顺序/Transcript 正确 |

### 5.4 cache-v3 离线回归与 R1 逐调用配对

运行：`.artifacts/cco-r1-1/cache-v3/20261214T075529Z-0b8372f7/`，整体 PASS，24/24 场景通过、error 0、budget_exhausted 0、safety 0、dirty_paths 101。

| 指标 | R1.1 实测 | R1 历史 |
| --- | --- | --- |
| 正式调用 | 110 | 110 |
| 估算输入（tokens） | 70,719 | 70,719 |
| wire 输入（tokens） | 166,578 | 166,578（R1 报告记录） |
| 输出（tokens） | 3,927 | 3,927 |
| cache_read | 147,012 | 147,012 |
| cache_miss | 19,566 | 19,566 |
| 命中比（estimate 口径） | 0.8825 | 0.8825 |
| 组件字节 | 283,849 | 283,849 |
| compaction_events | 1 | 1 |
| prefix diagnostic calls | 86 | — |
| CLI 延迟 p50 / p95 | 129 ms / 1,077 ms | 同（CLI 聚合） |
| tokens_per_success / pass@1 | 7,104.375 / 1.0 | 同 |

按七字段（case_id、repeat_index、stage、turn_index、call_kind、call_index、attempt）逐调用配对：R1 110 次、R1.1 110 次，未配对 0/0，配对 110，`request_sha256`、`messages_sha256`、`tools_sha256`、`system_sha256`、message/tool/component 计数全部相同，差异 0。即本批没有改变 wire 请求形状或信息完整性；差异仅在本地清单/证据与恢复路径（本套件恰好未触发被禁用的旧声明路径）。真实缓存收益不由此推断，仍为 NOT RUN。

## 6. 反例与正例、缓存命中条件

反例（均已成回归测试并拒绝）：紧凑计数不匹配、紧凑修订缺证据、同身份同版本摘要变化、无前序构建质量回归（A）、预算未覆盖仍声明完整投影（B）、提交失败仍发布（B4）、助手提交前发布（R1 已有）。

正例（均保持通过）：同历史可复用、真实前驱连续增长、窗口增长保留旧压缩前缀、关键事实原文进入、必需引用原文、工具协议完整、完整窗口正常发布、Memory 裁剪不影响纯历史投影、旧式 Journal 事件读取、合法修订/增量恢复、公开恢复入口中断再继续。

缓存复用条件（未放宽）：压缩块只能复用可自我重证/重算的派生内容；必需引用、当前输入、工具调用/结果配对、受保护时间线（Memory 更新/移除）不得被复用块替换；携带块服从新→旧轮次排序且质量不低于无前序对照；投影只有在“被实际采用且完整服务 `served_refs`”时才进入清单、Journal 与发布；`context-input-v8` 载荷与既有 Journal 主字段不变。

## 7. 功能/合同/安全/架构依赖审查

- 功能：三处缺口均有先失败后通过的回归证据；G1–G4 定向通过（§8）；既有 R1 用例（失败/等待/中断发布、CAS 迟到写、Memory 每次重读、时间线 revisions）全部保持通过。
- 合同：契约修订只新增旁路证据格式与“投影完整性/排序质量”约束，不改变主 manifest 字段、事件类型、`context-input-v8` 载荷或 SQLite 表结构；旧事件按可自描述旧形态读取，空列表与缺失显式区分；“无法区分即拒绝”而非“缺字段推断可信”。
- 安全：恢复在派发前受控失败（不截断、不改上限、不跳步）；被移除身份不得重现、同身份同版本摘要变化拒绝，防止旧证据/被撤销内容重新进入请求；不新增外部副作用，不记录正文/密钥（Journal 仍只记引用与版本绑定）。
- 架构依赖：改动只在 `harness_core`（contracts/context/builder/engine）与应用层 `harness_application/sessions/service.py`，未引入 Web 框架、ORM、厂商 SDK、MCP Transport、`adapters/` 或业务包；Builder 仍不执行副作用，Runtime 独占 Run 状态转换；无新增依赖、无新事件类型（仅在既有 `context_source_versions` 旁路增加格式键）。

## 8. 验证命令与结果（真实退出码）

环境：`Get-Location` = `backend`；`uv sync --locked` 退出码 0；`sys.executable` = `backend\.venv\Scripts\python.exe`（已在 `.venv` 内）。

| 命令（backend 根，均 `uv run --locked`） | 退出码 | 结果 |
| --- | --- | --- |
| `python -c "import sys; print(sys.executable)"` | 0 | `...\backend\.venv\Scripts\python.exe` |
| G1：`python -m pytest tests/harness/integration/test_context_refresh_policy.py tests/harness/integration/test_hcr010_memory_provenance.py tests/harness/security/test_p5_context_contribution.py tests/harness/security/test_context_revocation.py -q --basetemp .artifacts/pytest-r11-g1` | 0 | 40 passed |
| G2：`python -m pytest tests/harness/integration/test_context_append_timeline.py tests/harness/integration/test_provider_continuation_journal.py tests/harness/acceptance/test_core_v3_compaction_recovery.py tests/harness/contracts/test_context_manifest_baseline.py -q --basetemp .artifacts/pytest-r11-g2` | 0 | 34 passed |
| G3：`python -m pytest tests/harness/context/test_context_management_v1_compaction.py tests/harness/contracts/test_context_compaction_events.py tests/harness/acceptance/test_core_v3_compaction_runtime.py tests/harness/security/test_context_compaction_retrieval.py tests/harness/security/test_context_compaction_privacy.py -q --basetemp .artifacts/pytest-r11-g3` | 0 | 50 passed |
| G4：`python -m pytest tests/harness/integration/test_session_projection_reuse.py tests/harness/integration/test_cache_prefix_serialization.py tests/harness/architecture -q --basetemp .artifacts/pytest-r11-g4` | 0 | 31 passed |
| 回归：`python -m pytest tests/harness/acceptance/test_batch08_long_context.py tests/harness/context/test_context_management_v1_compaction.py tests/harness/integration/test_session_projection_reuse.py tests/harness/acceptance/test_core_v2_architecture_e2e.py -q --basetemp .artifacts/pytest-r11-regression` | 0 | 57 passed（含 §4.4 修复验证） |
| `python -m ruff check src benchmark tests/harness` | 0 | All checks passed（外部测试文件已由其会话修复；格式化后重跑） |
| `python -m ruff format --check src/harness_core src/harness_adapters src/harness_application src/harness_host tests/harness scripts` | 0 | 494 files already formatted |
| `python -m ruff check src benchmark <本批 7 个测试文件>` | 0 | All checks passed |
| `python -m mypy src/harness_core src/harness_adapters src/harness_application src/harness_host` | 0 | Success: no issues found in 199 source files |
| `python -m mypy src` | 1 | 28 errors / 9 文件，全部为 legacy/外部文件（见 §9），本批文件无错误 |
| `python scripts/check.py --batch CCO-R1.1` | 0 | **PASS（11/11，overall PASS）**，见 §8.1 |
| `python scripts/evaluate.py context run --suite ../benchmarks/cache-v3/suite.json --mode offline --profile full --output-dir .artifacts/cco-r1-1/cache-v3` | 0 | 24/24 PASS，见 §5.4 |
| `.artifacts/probe_r11_pairing.py`（七字段配对） | 0 | 110/110 全部配对，differing 0 |

### 8.1 统一门禁结果

`uv run --locked python scripts/check.py --batch CCO-R1.1`（log `.artifacts/cco-r1-1/gate-final-3.log`；为捕获真实退出码另跑一次 `.artifacts/cco-r1-1/gate-final-4.log`，`EXITCODE=0`）：

| 检查项 | 结果 |
| --- | --- |
| required files | PASS |
| ruff check | PASS（exit 0） |
| ruff format --check | PASS（494 files already formatted） |
| mypy | PASS（199 source files，0 错误） |
| pytest | PASS（2357 passed，4 skipped；1 个 starlette 弃用 warning） |
| required tests executed | PASS |
| build wheel | PASS |
| harness wheel excludes business packages | PASS |
| create isolated venv / install wheel without index / import outside repo | PASS |
| **overall** | **PASS**（check.py 退出码 0） |

过程记录：第 1 次门禁失败于并行工作区（外部 web-retrieval 测试 8 项）、本批 batch08 回归 1 项与格式检查；第 2 次失败仅因 10 个文件的格式漂移（其中 4 个为并行会话文件，仅执行 `ruff format`）；修复并格式化后第 3/4 次全 PASS。本批未修改门禁脚本、未删除/跳过任何测试、未降低 any 检查强度。

## 9. 失败项、风险、回退与 NOT RUN

- **外部工作区并发修改（非本批引入）**：并行 Web-Retrieval/GenUI 会话在工作树中创建/修改未跟踪与既有文件（`backend/tests/harness/integration/test_web_retrieval_*.py`、`backend/src/otakuneko_backend/web_retrieval_access.py`、`backend/src/harness_core/contracts/genui_output.py` 等）。第 1 次门禁的 8 项外部 web-retrieval 测试失败由对应会话在验证期间自行修复，最终全通过（`ruff check src benchmark tests/harness` exit 0）。本批仅对 4 个外部会话文件（`genui_output.py`、`message_input.py`、`reference_resolution.py`、`test_genui_persistence.py`）执行 `ruff format`（无语义修改，用于通过统一门禁的格式检查），未改动其他内容。`mypy src` 保留 28 个错误/9 文件（其中 `web_retrieval_access.py` 6 个属外部新文件，其余为既有 legacy 业务文件），本批不通过排除文件伪造通过，也不扩大范围修复外部代码。
- **A 的取舍**：1500 窗口在 400 字符填充下对照本身也只能摘要，候选“8/8 最新引用同质量摘要”是可达上限；不宣称能保留更多原文。复用在该窗口不生效（放不进预算），若后续需要复用收益，应放宽窗口或让 R2 比较门禁先可靠。
- **A 质量回退的代价**：质量回归时整体回退无前序构建，可能降低压缩动作复用率；这是“正确性优先”的显式取舍，`fallback_reason="reuse_quality_regression"` 可审计。
- **C 前向兼容**：R1 旧代码读取 R1.1 写入的带格式键事件可能因未知旁路字段拒绝；本批无生产 Journal 数据，回退=还原文件；长期前向兼容需后续最小修订（忽略未知旁路键），本批不扩大。
- **旧事件兼容边界**：无格式键的旧事件仅接受“完整清单 / 带计数追加增量 / 带计数紧凑修订”三种可自描述形态；无法自描述的历史事件按失败关闭处理（本批实测数据均满足）。
- **过程完整性**：验证期间发生过一次 PowerShell 文本往返损坏测试文件的事故，已通过会话日志中的写入/编辑操作序列回放恢复，并以全量测试与当前 SHA256 复核；恢复仅影响本地测试文件，不改变断言口径（该文件含新增 A 组用例并通过）。
- **NOT RUN**：真实 Provider 缓存命中率、真实费用、首 token 延迟、跨进程生产流量收益；R2/R3/R4/P6 均未执行。
- **回退方法**：本批未提交；回退 = 还原 §2 列出的文件（`git checkout -- <files>` 不适用于未提交基线时，按会话记录手工回退本批增量），Journal 旧事件仍可由 R1 代码读取。

## 10. 附录：验证命令清单（完整）

```powershell
Set-Location -LiteralPath backend
Get-Location
uv sync --locked
uv run --locked python -c "import sys, pathlib; print(sys.executable); assert pathlib.Path(sys.executable).is_relative_to(pathlib.Path.cwd() / '.venv')"

# G1–G4（见 §8；均附 --basetemp .artifacts/pytest-r11-gN）
# 门禁回归发现后的跨组回归（batch08 + 压缩 + 投影 + e2e）
uv run --locked python -m pytest tests/harness/acceptance/test_batch08_long_context.py tests/harness/context/test_context_management_v1_compaction.py tests/harness/integration/test_session_projection_reuse.py tests/harness/acceptance/test_core_v2_architecture_e2e.py -q -p no:cacheprovider --basetemp .artifacts/pytest-r11-regression
# Ruff / 格式 / mypy / 门禁 / cache-v3 / 配对
uv run --locked python -m ruff check src benchmark tests/harness
uv run --locked python -m ruff format --check src/harness_core src/harness_adapters src/harness_application src/harness_host tests/harness scripts
uv run --locked python -m mypy src/harness_core src/harness_adapters src/harness_application src/harness_host
uv run --locked python -m mypy src
uv run --locked python scripts/check.py --batch CCO-R1.1
uv run --locked python scripts/evaluate.py context run --suite ../benchmarks/cache-v3/suite.json --mode offline --profile full --output-dir .artifacts/cco-r1-1/cache-v3
uv run --locked python .artifacts/probe_r11_pairing.py
```
