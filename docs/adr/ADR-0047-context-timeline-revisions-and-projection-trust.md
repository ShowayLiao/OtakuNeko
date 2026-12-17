# ADR-0047：上下文时间线 revisions、Memory 重读与投影发布信任边界

- 状态：Accepted（2026-12-13）
- 日期：2026-12-13
- 关联：[ADR-0001](ADR-0001.md)、[ADR-0032](ADR-0032-budget-driven-session-compaction.md)、[ADR-0038](ADR-0038-context-source-rules.md)、[ADR-0039](ADR-0039-context-append-and-projection.md)、[ADR-0041](ADR-0041-session-history-projection-reuse.md)、[ADR-0042](ADR-0042-compaction-interval-reuse.md)、[ADR-0044](ADR-0044-memory-source-validity-reuse.md)、[ADR-0033](ADR-0033-unified-context-contribution.md)
- 施工计划：[Context Cache 优化修复 R1](../superpowers/plans/2026-12-13-context-cache-cco-r1.md)、[CCO-R1.1 收尾修复](../superpowers/plans/2026-12-14-context-cache-cco-r1-1.md)
- 审查依据：[Context Cache 独立审查](../reports/Context-Cache-Review-2026-12-13.html)、[Context Cache CCO-R1 独立复审](../reports/Context-Cache-CCO-R1-Independent-Review-2026-12-14.md)
- 契约：[Context Management v1](../contracts/context-management-v1.md) §6、§9、§10、§13、§14；[CONTRACTS.md](../../CONTRACTS.md) §7.12、§8.4

## 背景

独立审查与 280 项定向测试证明 CCO-P2/P3/P5 的若干优化在“来源当前状态”和“实际发送内容”之间缺少可信证据：

1. CCO-P5 以端口返回的 `valid_until` 作为“上次读取仍有效”的证明，但该值不是对所有调用可信的有效期；旧结果会静默掩盖版本、更新、移除或权限变化。
2. CCO-P2 的接受事实时间线只在更新时就地替换，没有记录每次变化的原因与被移除身份；恢复只能比较上一版本摘要，无法区分“删除”与“未变化”，也不能重放时间线。
3. CCO-P4 的压缩区间复用以 `content_version` 标记和同内容比较作为安全证据：`microcompact` 标记只表示“某次压缩产生过”，不证明该旧块内容与当前来源重新渲染一致；必需引用、当前输入与工具协议组也可能被旧携带块替换；旧携带块在预算评估前预置，导致旧块挤掉近期/必需内容。
4. CCO-P3 的投影发布在 Run 终止前执行，失败/等待 Run 的未采用投影可能被持久化；Profile 裁剪后 Builder 的最终清单回退到 Session 原投影，Engine `_source_manifest` 又把该投影写回，导致 Journal/恢复基线宣称采用被裁剪的投影。
5. 内存重读、时间线证据与投影发布的失效语义不一致，恢复与下一次请求可能使用不同版本的事实集合。

本 ADR 记录 R1 的修复语义。它修订并部分取代 ADR-0044 的 Decision 1/2，并向 ADR-0042/ADR-0041 增加约束；不改变既有 Snapshot hash 载荷（`context-input-v8`）、事件白名单或第二套存储。

## 决策

1. **Memory 每次独立读取都重读。** Runtime 独立 `MemoryReader` 路径在需要独立读取的主调用上按作用域重读；不保留跨调用结果，不以 `valid_until`、旧 Hash 或上一 Snapshot 跳过重取。每次实际读取用记录的 `version` 与 `content` 摘要合成时间线 revisions；读取失败不发布、不沿用旧结果。到期/移除/更新以 `memory_source_expired`/`memory_source_removed`/`memory_source_updated` 警告标记，失效内容不进入注入候选。查询摘要仍排除 `token_budget`，但查询摘要只用于诊断/证据，不作为跨调用复用条件。

2. **Run 内接受事实时间线由有序 `revisions` 表示。** 每个 `ContextTimelineRevision` 记录连续 `sequence`、`change_reason`、本次接受的完整事实摘要与 `removed` 墓碑；墓碑只保留身份、已知版本/内容摘要与原因，不保留正文。`ContextTimeline` 由当前 Run 的 revisions 合成：`active_facts` 用于 Snapshot 与预算，`blocked_facts` 阻止被移除身份以旧证据或占位符重新进入。时间线必须从 `sequence=1` 连续编号；更新/删除必须先在本次模型调用中消费，再交由 Runtime 提交证据。

3. **Journal 证据写入事件 payload 旁路键，顶层字段形状不变。** `ModelStarted.context_source_versions` 继续携带既有 `accepted_facts`/`accepted_fact_delta`/版本绑定；R1 证据写入 `context_timeline_revision` 与 `context_timeline_revision_count` 两个旁路键，不新增 Journal 字段、不新增第二套时间线。事件 payload 超出既有上限时必须显式失败，不得静默截断。恢复按事件顺序重放 revisions（含墓碑），得到当前有效事实集；旧事件缺少旁路键时按 R1 前语义兼容读取，不推断删除。

4. **压缩区间复用只在能从当前来源重新证明时发生。** Builder 的上一 Snapshot 只是“可选表示证据”：Snip 块要求 `snip_placeholder(ref, fresh_content)` 与旧内容逐字节相等；`microcompact` 标记要求用当前 `compactor.policy_version` 重新压缩当前原文后与旧渲染逐字节相等；纯历史 L3 组的 `original_refs` 必须全部属于本次原始历史且未与必需引用/被移除事实冲突，且按原文可重新生成同等折叠内容。Memory/Fragment L3 组不跨调用携带。`required_history_refs`、当前输入、工具协议配对与完整工具关系始终原始渲染，不因旧携带块缺失而回退到占位符；携带块不重复产生 actions/index/structure 记录。若携带后预算不可容纳，回退完整重建（`reuse_uncontainable`），不得为了保留旧块而排除近期/必需内容。

5. **携带必须服从当前预算与近期优先。** 旧携带块只是候选，不预置为必选；先用本次原始必需基线判断是否可容纳，再按同一预算与近期优先策略选择可选块；冲突时优先保护当前输入、必需引用、完整工具关系与近期事实。无净节省或预算不足时维持既有“合法压缩或明确失败”语义，不主动扩大窗口或隐藏事件。

6. **Session 历史投影只在成功且被实际采用后发布。** 应用层在 Run 成功后且 `MODEL_STARTED`/`COMMITTED` 事件与最终 `RunState` 对齐时，才以 `expected_version` CAS 发布本次快照 manifest 中实际采用的投影；失败、等待、中断或未采用的投影不发布，迟到写只记 warning。构建时 `ContextSourceManifest.history_projection` 只来自本次实际采用的投影；Profile 裁剪或 Builder 预算排除导致投影不再被服务时，丢弃该投影并写 `history_projection_trimmed`，不得从 Session 原投影或上一清单回填。

7. **恢复与下一次请求使用同一事实集合。** 恢复重放 revisions 后，用当前有效事实集重算 `session_history_version`、`baseline_version` 与 `served_refs`；旧投影若与新事实集合、授权版本或裁剪口径不一致，必须丢弃并完整重建，不能把上一次请求的临时裁剪固化为下一次历史基线。Journal 只记录引用与版本绑定，不记录 Memory/历史正文。

8. **审计口径。** `compaction.reuse` 的 `reused_intervals`/`rewrote_existing` 只统计真实压缩区间的携带与重写；普通原文沿用不计入；`budget_basis` 以本次 `required_input_tokens` 为机械基准。投影数量、Memory 读取次数、时间线 revisions 与实际发送内容分别记录；不把重复读取次数或操作数下降换算成 Provider 缓存收益。

## CCO-R1.1 修订（2026-12-14）

独立复审确认 R1 的语义正确但实现/验证存在三处缺口，本修订补充可执行约束：

9. **携带块服从当前轮次优先级（A）。** 上一 Snapshot 的携带块只是较旧材料的候选，必须与本次轮次统一按“新→旧”排序：每一轮先尝试本次原文（最新轮最优先得到原文），再考虑该轮可重证的携带表示（Snip/同策略重压缩），最后才降至整轮折叠；旧携带块不得因先进入预算而挤掉最新 user/assistant 轮。被带到下一轮次的轮次必须重新生成 index/structure 证据，使下一次构建仍能将其作为可验证候选；折叠块覆盖的轮次在当前窗口可容纳时必须回退为逐轮表示并记 `reuse_quality_regression`。候选的表示质量不得低于同窗口无前序快照的对照构建（原文 > 摘要 > 占位符/折叠覆盖）；冲突的旧契约测试必须改为窗口可同时容纳旧块与最新轮的参数，不得放宽断言。
10. **投影丢弃同时覆盖 Profile 裁剪与 Builder 预算排除（B）。** 若 Builder 最终清单因预算没有覆盖 `served_refs` 的全部历史引用，也必须丢弃 `history_projection`、写 `history_projection_trimmed`，并在构建元数据与 Journal 中保持“未服务完整投影”的事实；无关来源（Memory/指令）的裁剪不得使纯历史投影失效。发布严格发生在助手消息提交成功之后：提交失败、中断、等待、取消与未成功 Run 均不发布；迟到写只警告不覆盖。
11. **Journal 证据带显式格式标识，恢复严格重放（C）。** 写入侧在 `context_source_versions` 增加旁路格式键 `full-v1`（完整事实清单）、`delta-v1`（追加增量+计数）、`revision-v1`（紧凑修订证据+事实计数+连续序号）；无格式键的旧事件只按可自描述的旧形态（完整清单/带计数的追加增量/带计数的紧凑修订）读取，缺失字段不得推断为可信旧版。恢复对每个事件校验格式自洽、revision 序号连续且与事件计数一致、增量与累积事实数一致、同身份同版本摘要变化拒绝、被移除身份不得重现；超过 32768 字节 payload 预算时在派发前受控失败，不截断、不改上限、不跳步。至少一条公开恢复入口（`resume`）的中断再继续测试覆盖可见内容、顺序与工具副作用次数；私有恢复函数测试只作为单元证据。

## 2026-12-15 回归修订

1. 首次布局在首个主模型 Snapshot 提交时确定，即使动态事实为空。此规则收紧 ADR-0039 的首次定位边界。已撤回的同一事实、版本和内容摘要不得直接重现，普通执行与恢复保持一致。完整格式中的空列表必须与重放结果逐项相符。
2. 重试后沿用授权逻辑轮次顺序。成功回答提交后，派生投影的存储故障只记录错误类别，不改变已提交结果。原文和 Journal 的提交错误保持原有处理。
3. 模型可见索引只列出有效摘要覆盖的条目。检索仍覆盖全部获授权条目，旧区间的有序引用和内容版本都匹配时仅对新增条目分词。变更后重建。
4. 实验性 Epoch 引用绑定有序来源、原文摘要和实际摘录。主动工具压缩按各正文字符数独立判定。两项实验开关继续默认关闭。

## 备选与拒绝

- **继续凭 `valid_until` 复用 Memory**：无法证明调用点当前有效性，且会掩盖更新/移除，拒绝。
- **把 `removed` 只存为“与上一版不同”而不保留墓碑**：恢复只能猜测删除原因，且无法阻止旧证据重新进入，拒绝。
- **用 `content_version` 双令牌或内容摘要替换再压缩验证**：仍无法证明旧渲染对应当前来源，且会扩大标记语义，拒绝。
- **把 revisions 写入 Journal 顶层新字段/新表**：破坏既有事件形状与恢复兼容，拒绝。
- **在发布后再校验 Run 状态并删除**：会暴露未采用投影给并发读取者，且迟到写难以回滚，拒绝。
- **为投影/时间线新增第二条持久化事实存储**：与“Journal 只记录引用级证据、不存正文”冲突，拒绝。

## 后果

- 正面：Memory 更新/移除即时可见；时间线可审计、可重放、可拒绝旧证据；必需原文与工具关系不再被旧压缩块替换；投影只在成功 Run 后被采用；Profile 裁剪不再把全量投影写回 Journal/恢复基线。
- 代价：Memory 每次重读增加读取次数；时间线 revisions 与旁路事件增加少量 Journal 证据；压缩复用需要重新压缩验证，runtime 成本略增；每个受预算压力调用可能多一次完整重建的代价（仅在携带不可容纳时）。
- 边界：不改变 `context-input-v8` 载荷形状、adapter/Provider continuation 语义、InMemory 状态跨进程恢复声明；真实 Provider 缓存收益、线上命中率、费用与首 token 延迟均 NOT RUN。

## 2026-12-15 修复轮补充（独立复核实证后的收敛）

- **摘要投影 Journal 可序列化**：`SessionHistoryProjection.with_entries()` 保留 summary 绑定并标记 `journal_compact=true`，紧凑形态不再满足“summary 必须在 served_refs 首位”而崩溃；完整投影仍强制该约束，journal-compact 投影禁止被 Builder 直接采用。
- **预算排除不等于来源删除**：Builder 的最终 `accepted_facts` 保留因本次预算被排除（`excluded_refs`）的既有事实身份/版本/摘要，仅在没有可见块时继续占据时间线位置；Runtime 不会再为它们写 `source_removed` 墓碑，后续预算允许时按原位置重新进入。只有来源真实撤销/删除/失效才产生撤回证据，重现仍拒绝。
- **所有摘要 Loop facts 的恢复语义**：恢复跳过 `call_kind=summarization` 的 `model.started`（兼容旧的当前 `context_summary_model_call_id` 匹配）；恢复在 `_replay_pending_loop_facts` 识别摘要 Loop facts 时不重跑 Provider；摘要完成时将完成时计数持久化到 LoopState/Checkpoint 的 `context_summary_completed_model_calls`；resume 在回放待处理事实后按该值恢复主动摘要 anti-thrash 基线（旧 checkpoint 缺字段才回退当前 `loop.model_calls`），避免刚完成即重复摘要或每次恢复都向后重置。Trace 跳过 `call_kind=summarization` 的清单差异，避免内部摘要被误报为 history_projection 撤销/再建立；长 ref 摘要别名使用 `h:`/`e:` 互斥命名空间，合法落入别名形状的 direct ref 会被转义。accept_fact 与 commit 之间的极窄中断仍由未知结果路径受控失败，不宣称无损恢复该窗口。
- **L2 重写计量**：`rewrote_existing` 计入先前 lossy 块被再次 L2 压缩（或 snip/collapse/排除）的真实重写；未改变内容的 carried 块，以及必需引用/宽窗口仅还原为 raw 的表示不计入（保持既有契约测试为 0），`recompacted_refs` 不再恒为空。
- **长来源引用**：`snip_compressed_ref` 对超过 128 字符上限的合法 `original_ref` 使用确定性摘要别名，`original_refs` 仍保留完整原文引用，彻底消除合法长 ref 触发 snip 时的索引校验崩溃。
- **投影采用/发布信任边界**：Session 应用层用 Transcript 权威 `source_version`/`content_digest` 校验投影 entry；Builder 校验 served refs 顺序；投影发布取最后一个非摘要主模型已提交快照，派生投影保存/解析/校验的任意 `Exception` 仅告警不改变已提交答案（`CancelledError` 不吞）。
- **Trace 覆盖**：`rebuild_context_trace` 增加 accepted facts（added/updated/removed）、timeline policy/revision、history_projection 版本/摘要/引用变化的引用级结构化差异；不写入正文。
- **P3 边界**：跨 Run 仅复用经版本/摘要校验的 `SessionHistoryEntryProjection` 前缀对象，消息/摘要/索引仍重建；详见 ADR-0041 修订。真实性能与质量仍 NOT RUN，不作为默认缓存收益依据。

## 2026-12-16 二次修复轮补充（跨调用、跨摘要与恢复边界）

- **读取器截断不等于来源删除**：Runtime 独立 MemoryReader 返回 `truncated=true` 时，未出现在本页的既有 Memory 身份不再被当作已撤销；其身份/版本/摘要保留在 `accepted_facts`（Builder `withheld_facts`）但旧正文不注入本次 Snapshot。后续完整页重新确认则原位恢复；只有记录显式非 ACTIVE/过期或完整结果确认缺失才产生撤回和 `source_removed`。预算 `excluded_refs` 与读取器截断 withheld 分别处理。
- **多次摘要继承完整来源覆盖**：再摘要的 `entry_refs` 合并此前有效摘要已覆盖的原始 entry 与新摘要区间；`source_version` 按完整原始覆盖集合、以模型可见 `history_content`（含引用/Rich/GenUI 投影，Transcript 顺序的 entry_id/role/content_digest）计算。Application 摘要当前性校验采用同一口径，raw `_entries_version` 仅保留给 Transcript 搜索索引缓存。SessionProjection 暴露 `summary_coverage` 供同 Run/后续 Run 继承；修改第一次摘要覆盖的原文会使第二次摘要失效，旧原文不会因覆盖丢失而重新注入有效摘要之下。
- **摘要即时保存与恢复一致性**：SessionService 在摘要完成事件/检查点提交后立即经 `summary_sink` 将派生摘要写入 Transcript（同版本幂等，失败仅告警，结束时仍重试）。已保存摘要的 resume 必须使用包含当前摘要引用的应用投影；Service 传入的历史含第二次摘要时最终模型请求实际可见该摘要，覆盖集合一致。completed 后应用摘要缺失时，无论 resume 是否携带 `summary_request`，均按 `context_summary_persistence_missing` 受控失败；不静默以原始历史继续。
- **投影校验与存储收紧**：`validate_projection_against_entries` 用位置映射消除 O(n²) 并保持顺序/覆盖检查；InMemory 与 SQLite Transcript 的直接保存/读取均拒绝 `journal_compact` 投影，紧凑形态只存在于 Journal 绑定，不进入派生存储。

## 2026-12-16 三次修复轮补充（中断恢复与跨 Run Session 持久化一致性）

- **Memory 身份基线随恢复重建**：`_restore_context_baseline` 在每次 Runtime 调用链的第一次恢复（fresh Run 或 resume）时，从已提交 `accepted_context_facts` 的 Memory 事实重建 `baseline_memory_versions` 身份键；读取器本地 numeric version 不属于已提交事实，因此用 `_RESTORED_MEMORY_VERSION=0` 哨兵（`MemoryRecord.version>=1`）标记“身份已知、版本待重读”。同一进程后续调用保留实际 MemoryReader 返回的版本基线，不被每次重建覆盖；`memory_source_updated` 忽略哨兵以免恢复后无故告警。截断页未返回的既有 Memory 仍走 `uncertain_memory_ids` → 保留身份、旧正文不渲染、不写墓碑；显式非 ACTIVE/过期或完整页确认缺失仍会真实撤回并写 `source_removed`，已撤回事实重现继续拒绝。新增真实 SQLite Journal 关闭/重开并继续截断页的回归。
- **摘要版本属于 Session，而非单 Run Loop**：Application 的 `SessionProjection` 暴露最新已持久化摘要的 `ContextSummaryBinding`（version/source_version/entry_refs/model_call_id/digest，即使该摘要已陈旧也会给出最新版本用于单调分配）。Runtime 主动摘要版本取 `max(1, loop.context_summary_version + 1, persisted_summary.version + 1)`；新 Run 从已持久化版本继续递增，避免重复 version=1 触发 `TranscriptConflict` 或与新摘要复用同一 `summary:<session>:<version>` 引用。
- **恢复必须证明摘要正文与身份一致**：Service 将 `projected_summary` 绑定传入 Runtime.run/resume；Application 投影的摘要 JSON 信封同时携带 `version`/`text`/`covered_entry_refs`/`source_version`/`model_call_id`/`digest`。恢复在 `_summary_persistence_matches` 中逐项核对 checkpoint Loop 的 version、source_version、entry_refs、model_call_id、summary_digest 与 Application binding，并解析当前历史中唯一匹配 `summary:<session>:<version>` 的消息，核对上述字段及 `digest_json(text)`；任一缺失或不匹配（包括同 ref 的旧正文、篡改摘要、篡改调用身份、版本或覆盖）都以 `context_summary_persistence_missing` 受控失败。旧版纯文本摘要消息仅在提供完整可信绑定且正文 digest 一致时兼容直接 Runtime 调用。
