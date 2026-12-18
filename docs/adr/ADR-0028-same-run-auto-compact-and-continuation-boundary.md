# ADR-0028：Compaction 同 Run 生效、崩溃窗口恢复与 Provider Continuation 压缩边界

- 日期：2026-11-23
- 状态：Accepted（Runtime/Loop/Context/Event 实现与定向测试已完成；真实 Provider 跨压缩 continuation 行为与付费长程评估 NOT RUN）
- 规范链接：[CONTRACTS §2.1](../../CONTRACTS.md#21-context-protocol-契约)、[§7.12](../../CONTRACTS.md#712-w9-autocompact写总结与索引)、[§8.4](../../CONTRACTS.md#84-context--memory-边界)、[§8.6](../../CONTRACTS.md#86-观测与评估)、[A.4](../../CONTRACTS.md#a4-状态提交事件与-journal-扩展)、[A.8](../../CONTRACTS.md#a8-batch08-context-实现细化)；[ARCHITECTURE 的 AutoCompact 边界与 Context/Memory 边界](../../ARCHITECTURE.md)
- 依据：context-compression 专项审计；W9 契约与 Batch211 AutoCompact；W8 §7.11；ADR-0019（统一 Runtime 与 Context）、ADR-0020（Provider reasoning continuation）、ADR-0022（Run 执行所有权与恢复）、ADR-0026（Compaction 事件）、ADR-0027（预算评估与主动压缩）；实现与测试证据见 [C4 报告](../reports/context-compression-C4.md)、[C5 报告](../reports/context-compression-C5.md)。

## 背景

1. 现有 W9 摘要只由应用层投影 backlog 驱动：`SessionContextProjection` 在历史达到条数阈值后产生待摘要请求，摘要完成后写入 `transcript_summaries`，但当前 Run 的主模型调用仍使用全部旧历史，摘要只在下一次 Run 才生效。长程 Run 无法在同一次执行内通过摘要继续。
2. `_summarize_context()` 成功时只把摘要消息插到 `session.history` 前面并替换旧 `SESSION_SUMMARY`，被摘要覆盖的旧正文仍留在可见投影中；即使摘要成功，下一次 Snapshot 仍会重复注入这些正文。
3. 摘要 Journal 事实（`ContextSummaryStarted/Completed`）与应用层 Transcript summary 属于跨存储提交，二者之间、以及 Snapshot 重建与主模型调用之间存在多个崩溃窗口，恢复路径未定义。
4. 压缩改变了 Provider 所要求的连续历史后，如果继续复用旧的私有 continuation（`reasoning_content`、provider 原生工具历史、签名），会伪造模型私有状态；W9/W10 要求这种情况必须安全降级。
5. 需要在不新增第二套 Runtime、表或事件通道的前提下，复用 `_summarize_context()`、ContextSummary facts、LoopState/Checkpoint、EventProjector 与既有回读工具，完成同 Run 压缩闭环。

## 决策

1. **同 Run 摘要边界。** `ContextSummaryCompletedCommitted` 提交成功后，Runtime 立即把被覆盖 `entry_refs` 从当前 Run 的可见 Session 历史投影中移除，保留未覆盖的近期原文与必需 `required_history_refs`；下一次 `_call_model` 用重建后的历史与新的 `model_call_id` 构建 Snapshot。不重新创建 Root Run，不修改原始 Transcript 与已提交 Journal 事实。被覆盖原文仍可经 `session.conversation.expand` / `tool_result.read` 按稳定引用回读。
2. **压缩操作身份与状态。** 复用现有 `ContextSummaryRequested/Started/Completed/Failed` facts 作为 LLM 摘要状态机；`ContextSummaryRequestedCommitted.fact_id` + `summary_version/source_version/entry_refs` + `model_call_id` 构成稳定操作身份，`operation_id = cmp:{run_id}:{strategy}:{trigger_ref}`（`trigger_ref` 为已提交触发事实 ID 或主模型调用的稳定 `model_call_id`）。`CompactionOperation.ordinal` 由 Runtime 单调递增，仅用于展示，不参与身份。重复事件、恢复与补偿不得产生第二次语义提交；同一 Run 再次请求摘要必须使用更高 `summary_version`（LoopState 校验）。
3. **事件与事实同边界。** `context.compaction.started|progress|completed|failed` durable 事件与对应 Loop fact 在同一次 `_advance` 提交并按 sequence 排序，仅含白名单安全字段（`operation_id/strategy/phase/model_call_id/estimated_tokens_before/after/duration_ms/entry_count/error_code/summary_version`），不含摘要正文、逐条 entry refs、原文、reasoning 或私有 continuation。确定性 `extractive-v1` 压缩只在主模型 Snapshot 构建时发 completed 事件（`trigger_ref=model_call_id`）。事件只是安全投影，恢复以已提交 fact 与 Checkpoint 为准。
4. **结构摘要与校验。** 摘要提示要求结构化覆盖 Current Goal、User Constraints、Important Decisions、Completed Work、Current State、Next Steps、Unresolved Issues、Relevant Files/Resources、Errors and Fixes、Source References，并区分用户明确要求、已提交执行事实、工具观察与模型推断；摘要及后续检索内容始终 `untrusted_data`。摘要输出经非空、≤16 KiB、无控制字符校验；不合法按 `invalid_context_summary` 有界失败，不自动重试摘要模型调用。
5. **主动压缩与失败语义。** 仅 `llm_summary_required` 触发 LLM 摘要；`ok` 与 `deterministic_compaction_available` 不调用摘要模型；`uncontainable` 直接 `context_capacity_exceeded` 安全失败。单压力状态有界（压力 baseline + entry refs 去重 + 单 Run 次数上限），避免 Compaction Thrashing，但不禁止长程 Run 后续真正需要时再次压缩。摘要失败按预算状态区分：仍在安全预算内按可选优化继续原 Snapshot；继续执行必须依赖摘要时进入有界恢复或明确终止；摘要已完成但应用层未保存按 `context_summary_persistence_missing` 受控失败。恢复不重置累计 Run 预算、Step 或 Deadline。
6. **崩溃窗口与恢复路径（按已提交事实）。**
   - 摘要请求事实已提交、摘要调用未开始：resume 由 Loop 重新计划，可重新派发摘要调用（尚未产生模型副作用）。
   - 摘要 started 事实已提交、结果未知：resume 直接受控失败 `context_summary_unknown`，不重试摘要模型调用；`_finish` 补发 `context.compaction.failed(error_code="run_interrupted")`。
   - 摘要 completed 事实已提交、应用层 Summary 未保存：下一次 Run 若投影仍请求同版本摘要且需要模型/工具，按 `context_summary_persistence_missing` 受控失败。
   - 应用层 Summary 已保存、Snapshot 未重建：resume 用已提交投影重建历史与 Snapshot 后继续。
   - 恢复过程不得重放原 Run 的写工具，不得把 LLM 摘要正文当作 Run 权威状态来源。
7. **Provider continuation 边界。** 压缩成功后 Runtime 清空当前进程内 `continuations`、`run_continuations`、`protocol_exchange` 并置 `protocol_exchange_valid=False`；下一次 Snapshot 的 `warnings` 记录 `continuation_degraded`。不得伪造 `reasoning_content`、签名或 provider 原生历史；私有 continuation 不进入 Event/SSE/Trace/摘要。后续调用是合法的新续接段，不要求跨压缩边界的私有 continuation 映射。
8. **应用层摘要持久化。** `RunOutcome.context_summary_request` 携带 Runtime 主动摘要所用的请求版本；`SessionService._commit_context_summary` 优先使用投影的 `summary_request`，缺失或版本不一致时回退 `outcome.context_summary_request`，版本必须与已提交 candidate 一致。摘要保存失败不阻塞已提交 FinalAnswer 落 Transcript（C1 机制），并保留 `summary_persistence_failures` 诊断。
9. **Checkpoint 2.6。** `LoopState` 与 Checkpoint 增加 `context_summary_request_fact_id`，兼容读取旧 2.5 及以下 Checkpoint；恢复以 Checkpoint + 已提交 facts 重建 LoopState，不依赖内存暂态。

## 后果

- 正面：长程 Run 可在同一次执行内压缩并继续，不重启任务；压缩决策与生命周期可审计；崩溃窗口 fail-closed 且不重复副作用；原文可经受权回读工具找回，摘要不被误当作授权或原始证据；隐私边界保持一致。
- 代价与限制：压缩边界会破坏 Provider 缓存前缀并强制丢弃私有 continuation，确定性重基线带来额外模型调用成本；摘要不保证语义无损，精确细节依赖回读工具；主动摘要受压力 epoch 与单 Run 上限约束，极端长 Run 可能需要多轮压缩；首次模型调用不主动摘要（`loop.model_calls > 0` 前置），首次调用只能依赖确定性裁剪。
- 兼容性：不改 `ModelDecision`、ToolResult、ContextSnapshot 结构（仅新增 `build_metadata.budget_assessment` 与 warnings），旧 Journal/Checkpoint/Snapshot 可继续读取；`context.compaction.*` 是新增事件类型，未知事件由旧前端/旧消费者忽略；真实 Provider 的 continuation 与缓存行为需另行验证。

## 验收与证据

- `backend/tests/harness/acceptance/test_core_v3_compaction_runtime.py`：2 passed——同 Run 摘要后旧正文移出下一 Snapshot、transcript 原文保留、continuation 降级 warning、started/progress/completed 事件与白名单；主动摘要在预算耗尽前触发。
- `backend/tests/harness/acceptance/test_core_v3_compaction_recovery.py`：2 passed——completed 摘要经应用层保存后 resume 继续；started 后崩溃 resume 受控失败并补 failed 事件、不重试摘要调用。
- 既有 `tests/harness/acceptance/test_core_v2_autocompact.py` 8 passed；`tests/harness/contracts/test_context_compaction_events.py`、`tests/harness/security/test_context_compaction_privacy.py` 通过；定向回归 43 passed。
- NOT RUN：真实 Provider 跨压缩 continuation 行为、真实浏览器/进程级 SSE 重连、付费长程评估（需外部密钥/费用）。

## 参考

- [context-compression 架构审计](../reports/context-compression-architecture-audit.md)
- [C3 报告](../reports/context-compression-C3.md)、[C4 报告](../reports/context-compression-C4.md)、[C5 报告](../reports/context-compression-C5.md)
- ADR-0019、ADR-0020、ADR-0022、ADR-0026、ADR-0027、ADR-0032

## 更新

- 2026-11-29（[ADR-0032](ADR-0032-budget-driven-session-compaction.md)）：背景 #1 所述「应用层投影 backlog 条数阈值」摘要驱动已移除。会话投影改为注入当前有效摘要与全部未覆盖原文；自动摘要请求只由 Runtime 预算压力触发（`llm_summary_required`）。决策 1、5、6、8、9 及同 Run 生效、崩溃窗口、continuation 边界保持不变；决策 8 中「优先使用投影的 summary_request」仅为兼容保留，投影不再产生新请求。
