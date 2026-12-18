# ADR-0042：同一 Run 复用已压缩区间，避免无收益历史重写

- 状态：Accepted（2026-12-13）
- 日期：2026-12-13
- 关联：[ADR-0039](ADR-0039-context-append-and-projection.md)（Run 内接受事实时间线）、[ADR-0041](ADR-0041-session-history-projection-reuse.md)（跨 Run 历史投影复用）；[ADR-0032](ADR-0032-budget-driven-session-compaction.md)（预算驱动的会话压缩）、[ADR-0028](ADR-0028-same-run-auto-compact-and-continuation-boundary.md)（同 Run 自动压缩与续接边界）；[ADR-0001](ADR-0001.md)
- 施工计划：[Context Cache Optimization](../superpowers/plans/2026-12-12-context-cache-optimization.md) §6（CCO-P4）
- 契约：[Context Management v1](../contracts/context-management-v1.md) §11、§13、§14

## 背景

CCO-P2 保证同一 Run 内已提交事实的最长公共前缀不移动，CCO-P3 保证跨 Run 的已提交历史投影可复用；但 Builder 的预算裁剪仍只在“当前投影 + 新增内容”上独立执行：窗口不变、历史增长时，每次调用都会对同一批旧原文重新运行 L2 extractive / L1 Snip / L3 Collapse。压缩结果逐次漂移，已稳定的前缀被反复改写，模型侧缓存与来源版本随之失效；这部分开销不产生新的上下文覆盖。

CCO-P4 在 Builder 内把“上一次调用实际发出的 Snapshot”作为压缩证据：同一来源若已被确定性压缩，且来源内容未变，则沿用其渲染表示，新内容只压缩一次；若携带的投影无法容纳本次调用，则回退到从原始来源的完整重建。

## 决策

1. **压缩复用是 Builder 内部优化，不改变上下文协议。** 输入仍为权威原始来源（历史消息、Memory、Fragments、工具交换）；`previous_snapshot` 只是可选提示（同一 Run 上一调用的 `ContextSnapshot`），不是事实来源，也不进入 `context-input-v8` 的输入 hash 载荷。无提示时字节形状与 P3 完全一致。
2. **只复用可验证的确定性压缩。** Snapshot 块若带 `content_version=snip-v1`，则要求 `snip_placeholder(ref, fresh_content)` 与旧内容逐字节相等——placeholder 内嵌原内容 digest，可证明来源未变；若带 `<compactor policy>:microcompact`，则只允许 Run 内不可变来源（`SESSION_HISTORY`、`TOOL_RESULT`）。其余块（普通渲染、无标记 L2、Fragment 版本变化、Memory 内容变化）一律重新渲染或重新压缩，不携带旧内容。
3. **整块携带，不拼接压缩文本。** 复用单位是 `(SourceKind, ref)` 对应的已渲染块或 L3 collapse 块：历史 turn 以整 turn 采用旧块，工具协议交换携带原生 TOOL 关联身份的已缩短 body，纯历史 collapse 组从旧 metadata 的 collapse entry 取 `compressed_ref`+覆盖 refs 复用；Memory/Fragment 的 collapse 组不跨调用携带（其来源可能变化）。
4. **新增内容独立压缩。** 复用块预置后，未覆盖的新 turn、Memory、Fragment 仍走既有 L2/L1/L3 阶梯；携带区间不再计入 `actions`/`index_entries`/`structure_records`，避免“同一批原文重复跑 L1–L3”和重复事件。
5. **保留必需内容与工具协议。** `required_history_refs` 中的块始终以原始渲染进入投影；`_validate_tool_pairing` 在携带前后各校验一次，assistant tool call 与 TOOL 消息的配对/`tool_call_id` 不被压缩或携带破坏；当前用户输入、引用、控制块从不参与携带。
6. **不可容纳时回退完整重建。** 若预置复用后必需基线超限，或 L3 后仍不满足 `estimated + reserved <= limit`，这次携带被放弃（内部 `_ReuseRebuild`），Builder 用 `previous_snapshot=None` 重新完整规划；失败不暴露给调用方，元数据记录 `fallback_reason="reuse_uncontainable"`。
7. **不新增策略参数与主动性改写。** 复用只减少重复工作，不改变“无净节省不主动改写”“硬超限继续合法压缩或明确失败（无次数上限）”的既有预算语义；不启用 75% 预留等实验性窗口参数。
8. **元数据可审计。** `Snapshot.build_metadata["compaction"]` 新增 `reuse`（`policy_version="context-compaction-reuse-v1"`、`attempted`、`source_snapshot_id`、`reused_intervals`、`reused_refs`、`rewrote_existing`、`fallback_reason`）；受压调用中每条 L1/L2/L3 结构记录追加 `budget_basis`（`required_input_tokens`/`allowed_input_tokens`/`reserved_output_tokens`），说明每次必需重写的预算依据。计数单位：interval=一个携带的 turn / collapse 组 / 工具块组，ref=其中包含的块引用；追加新内容不计改写。
9. **Runtime 在同一 Run 内传递上一 Snapshot。** 引擎在 `build_arguments` 中仅当 `session.snapshots` 非空时传入 `previous_snapshot=session.snapshots[-1]`，预算预评估（`evaluate_context_budget`）使用同一提示以保持 evaluate 与 build 一致；恢复路径的 `_merge_journal_source_versions` 前缀校验不受影响（复用不改变已提交来源版本，也不引入第二条时间线）。

## 备选方案

- **不再复用、维持每次全量裁剪（P3 现状）**：已稳定区间被反复改写，缓存前缀失效；P1 固定轨迹实测显示旧 Snapshot 中 20/20 个已压缩 ref 在下一次 Fresh 调用中消失或被改写（0 保留），拒绝。
- **把压缩结果写回历史/Transcript**：改变追加事实语义并让派生进入原始记录，违反事实/派生边界（ADR-0039/ADR-0041），拒绝。
- **无验证直接采用旧 Snapshot 块**：Fragment 新版本或 Memory 内容变化会被旧渲染覆盖（P4 实现中真实出现该回归），拒绝。
- **在 Builder 外维护“上一投影”缓存**：引入第二套状态与恢复问题，且与 Run 会话的 Snapshot 记录重复，拒绝。
- **改变预算比例（如固定 75% 预留）来减少压缩**：无实验证据且改变预算契约，拒绝；仅作为后续实验条件保留。

## 后果

- 正面：窗口不变、历史增长时已压缩区间不再重复压缩/改写，前缀稳定；新内容只付一次压缩成本；必需内容与工具配对始终受保护；不可容纳时行为与 P3 等价。
- 代价：Builder 增加一个可选参数与带标记复用的分支；Snapshot 的 `content_version` 在多一条 L2 路径上被写入，需保持其“确定性压缩标记”语义（不进入输入 hash）；`build_metadata["compaction"]` 形状扩展。
- 边界：跨 Run 复用仍由 ADR-0041 负责（本 ADR 只在同一 Run 内）；Memory/Fragment 的 L2 块不跨调用携带；真实 Provider 缓存收益、真实多 Run 长轨迹的缓存命中率 NOT RUN；REPLACE/SUPERSEDE/REMOVE 块级引擎不在本 ADR。
