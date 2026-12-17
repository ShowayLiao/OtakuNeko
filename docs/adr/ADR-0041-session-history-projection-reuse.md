# ADR-0041：跨 Run 复用 Session 历史投影（2026-12-15 限定为已验证前缀增量复用）

- 状态：Accepted（2026-12-13）
- 日期：2026-12-13
- 关联：[ADR-0039](ADR-0039-context-append-and-projection.md)（Run 内接受事实时间线）、[ADR-0038](ADR-0038-context-management-contract-v1.md) 决策 13（持久化与恢复）；[ADR-0032](ADR-0032-budget-driven-session-compaction.md)（预算驱动的会话压缩）、[ADR-0028](ADR-0028-same-run-auto-compact-and-continuation-boundary.md)（同 Run 自动压缩与续接边界）；[ADR-0001](ADR-0001.md)
- 施工计划：[Context Cache Optimization](../superpowers/plans/2026-12-12-context-cache-optimization.md) §5（CCO-P3）
- 契约：[Context Management v1](../contracts/context-management-v1.md) §9、§10、§13、§14

## 背景

CCO-P2 解决了同一 Run 内动态事实的追加稳定性，但 Session 历史投影仍由应用层在每个新 Run 从头重建：即使上一 Run 已提交过部分历史的派生结果，后续 Run 仍重新计算整段历史的 served 引用与摘要覆盖，Run 边界再次失去已稳定的前缀。历史越长，重复派生越无收益，也越容易因为无关的全文版本变化而重写已发送区间。

CCO-P3 在不改变原始事实权威（Transcript 追加事实、Journal 执行事实）的前提下，把“同一 Session 已提交的纯历史派生投影”版本化保存，并在作用域、覆盖区间、摘要与策略兼容时复用；不匹配时从当前仍授权的原始事实重建。

## 决策

1. **投影只记录派生，不记录正文。** `SessionHistoryProjection` 记录按序的 `SessionHistoryEntryProjection`（`entry_ref`、`source_kind=SESSION_HISTORY`、`source_version`、`content_digest`、`representation`），以及 `served_refs`/`retained_refs`/`excluded_refs` 范围、`summary_ref`/`summary_digest`/`summary_version` 与 `change_reason`。原始消息体仍只存在于 Transcript；投影是 `untrusted_data` 派生，不是事实来源。
2. **三类版本分离。** `baseline_version`（`digest_json({schema: session-history-baseline-v1, session_id, authorization_version, policy_version})`）标识稳定配置身份；`projection_version` 仅在派生结果实际变化时单调递增；`journal_cursor` 为已派生覆盖的已提交 entry 数；完整 `session_history_version` 保留全文审计摘要，正常追加不因其增长而使已覆盖区间失效。
3. **复用条件。** 只有同 Session、同作用域（`authorization_version` 覆盖 tenant/principal/roles/scopes/授权主体/委托/Profile 版本/policy/来源 allowlist/run_kind）、覆盖区间按 entry 顺序及逐条 `source_version`/`content_digest` 匹配、摘要版本与投影策略兼容时，才采用已提交投影。授权、策略、摘要、顺序或区间内容任一变化 → 废弃旧基线，从当前仍获授权的原始事实重建（新 `baseline_version`），旧派生内容不进入新投影。
4. **正常追加不重压缩。** 新 Run 复用已提交 baseline，只追加新增 entry 的投影；固定已压缩区间的表示与顺序逐项不变。预算裁剪与临时排除不固化为持久投影：`excluded_refs` 只表达显式排除的派生范围，不记录上次裁剪结果。
5. **Builder 输出可重建引用与摘要。** `build` 可接收可选 `history_projection`，但只在同时提交 `ContextSourceManifest` 时接受（`ContractValidationError("history_projection requires the committed source manifest")`），并校验 `served_refs` 与按序历史消息逐项一致；`source_versions.history_projection` 与 `build_metadata["history_projection"]`（版本统计，不含 entry 列表）纳入 `context-input-v8`。无来源清单的旁路 Builder 调用不接收投影，字节形状不变。
6. **Runtime 记录实际采用版本。** `run`/`resume` 在构造 Run 会话前用 `validate_session_history_projection` 校验投影与逻辑历史；若 Profile 裁剪使派生历史 refs 与 `served_refs` 不一致，则丢弃投影、降级为完整重建并记录 warning `history_projection_trimmed`，不把未服务内容送入 Snapshot。`ModelStarted.context_source_versions` 只保存压缩后的版本绑定（`with_entries()`），entry 明细留在已提交 Snapshot 清单；恢复不重放工具或摘要调用。
7. **Session owner 仅发布已提交事实的派生结果。** 只有成功 Run 的最后一个已提交 Snapshot 中的投影才被发布，写入以 `expected_version=base_projection_version` 做 CAS；迟到或旧版本写被拒绝（`TranscriptConflict`），发布失败只记录 warning 并丢弃一次复用机会，不回滚已提交 Run。Task 路径与无 `session:read` 的委托路径不投影、不发布。
8. **复用现有 Transcript 边界。** SQLite schema v14 新增 `transcript_history_projections`（`session_id` 主键并随 `application_sessions` 级联删除、`session_history_version`、`projection_version > 0`、`payload` JSON、`updated_at`），关闭重开可读；InMemory 实现只承诺进程内行为。不新增第二套 Journal，也不把投影正文写入存储。

## 2026-12-15 修订：有限范围的真实增量复用与发现缺口修复

原实现只维护投影版本/发布元数据，每次仍从当前 entries 重建全部 `SessionHistoryEntryProjection`，与上文“复用已提交派生、固定区间不再重新压缩”的表述不符。本修订明确并落地有限范围：

- **真实增量范围**：`SessionContextProjection._history_projection` 仅在前一投影与当前 `policy_version`、`baseline_version`、摘要绑定一致，且前一 `entries` 的 ref 序列是当前未覆盖 raw entries 的有序前缀时，逐条核验 `source_version`/`content_digest`/`RAW` 后直接沿用已验证前缀的 `SessionHistoryEntryProjection` 对象，只为新增/未验证尾部构造新绑定。授权、策略、摘要、顺序或任一前缀 entry 版本/摘要变化时不复用旧对象。
- **未实现范围**：当前仍从 Transcript entries + Summary 重建模型可见消息、摘要/索引投影；不跨 Run 复用压缩正文或 Snapshot 表示，`history_projection` 不被 Builder 当作压缩证据。同 Run 已压缩区间复用由 ADR-0042 的 `previous_snapshot` 负责；本 ADR 不声称跨 Run 命中率或延迟收益，真实 Provider 性能仍 NOT RUN。
- **Journal 紧凑形态**：`with_entries()` 保留 summary 绑定并带显式 `journal_compact=true` 标记，不携带 entries/served_refs；`from_dict` 严格校验该标记，Builder 拒绝采用 journal-compact 投影。普通完整投影仍须满足“摘要必须位于 served_refs 首位”的约束。
- **Session 权威校验**：`SessionContextProjection` 用 Transcript 权威 entry 的 `source_version` 与 `content_digest` 校验投影 entry（`validate_projection_against_entries`），不匹配时不得发布/采用旧对象；Builder 只校验 served refs 顺序与消息一致，不假装能从已投影消息反推被引用的原始正文摘要。
- **发布隔离**：只在实际存在且被采用的主模型（排除 `call_kind=summarization` 快照）清单中取投影，并在助手消息提交成功后 CAS 发布；派生投影的保存/解析/校验等任何 `Exception` 只记 warning（`CancelledError` 仍传播），不回滚已提交回答。

## 备选方案

- **每 Run 全量重建（P2 现状）**：无复用、重复派生、Run 边界前缀反复失效，拒绝。
- **把投影正文或折叠块写入 Transcript**：改变追加事实语义并让派生进入原始记录，违反事实/派生边界，拒绝。
- **为历史投影新建 Journal/表之外的存储体系**：违反“不得新增第二套 Journal”与 ADR-0038 决策 18，拒绝。
- **仅按 `session_history_version` 判断复用**：正常追加必然改变全文摘要，投影永远失效，拒绝。
- **弱化租户/作用域匹配以扩大复用**：跨租户或失权内容存在泄漏风险，拒绝。

## 后果

- 正面（有限范围）：同 Session 跨 Run 在配置、授权、摘要与策略稳定且前缀逐条匹配时复用已校验的 entry projection 绑定，避免重复构造该前缀对象；失效时旧派生零泄漏；迟到写不覆盖新版。消息/摘要投影仍重建，跨 Run 压缩字节复用不在实现范围。
- 代价：Transcript schema 升到 v14 且两个存储实现同步；发布存在 expected-version 冲突窗口（只告警）；投影元数据进入 manifest/`build_metadata` 并推动 `context-input-v8` 升版；应用层需保留 Task/委托路径的既有降级。
- 边界：真实 Provider 缓存收益与真实跨进程恢复 NOT RUN；REPLACE/SUPERSEDE/REMOVE 块级引擎、跨 Session 共享投影不在本 ADR；`SUMMARY`/`EXCLUDED` 表示枚举已保留，但当前生产路径只产出 `RAW` entry，被摘要覆盖区间由 `summary_*` 字段表达。
