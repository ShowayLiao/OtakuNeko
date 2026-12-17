# ADR-0032：会话压缩改为预算驱动（移除应用层条数阈值）

- 状态：Accepted（2026-11-29 用户确认；实现与验证结果见 `docs/reports/context-compaction-budget-driven.md`）
- 日期：2026-11-29
- 依据：用户决策（2026-11-29 会话）：「只有检测到快要触及上下文窗口的上限了，再去压缩，而不是没有达到上限，就压缩」；实测 Journal 证据 `run-a98950aa60f04fa28998d01ec0483382`（Session `session-ae2ac5c0627f4fe7b04e0e7114936bab`）
- 关联：[ADR-0027](ADR-0027-context-budget-evaluation-and-proactive-autocompact.md)、[ADR-0028](ADR-0028-same-run-auto-compact-and-continuation-boundary.md)、[ADR-0026](ADR-0026-compaction-operation-lifecycle-and-events.md)、[CONTRACTS §7.12](../../CONTRACTS.md#712-w9-snapshot-来源autocompact-与原始对话检索)
- 迁移：无 Journal/Transcript/Checkpoint schema 变更；无需数据迁移。

## 背景

当前同时存在两套会话压缩机制，触发条件互不相关：

1. **应用层条数阈值摘要（W9 现状）**：`backend/src/harness_application/sessions/context_projection.py` 的 `_RECENT_ENTRY_COUNT = 8`（:30）把最近 8 条原文之外、又未被当前摘要覆盖的条目视为 backlog；只要 backlog 非空就构造 `ContextSummaryRequest`（:128-164），与模型窗口无关。每轮对话新增 2 条 → 每轮都会新产生 backlog → 每轮额外一次摘要模型调用。
2. **Runtime 预算压力压缩（C3/C4）**：`backend/src/harness_core/runtime/engine.py:4978-5072` 的 `_maybe_request_proactive_summary` 只在 `pressure=llm_summary_required`（untrimmed 输入超过 allowed 且构建必须排除可选来源）时请求摘要；`allowed = model_context_limit - reserved_output_tokens`。这也是 [CONTRACTS §7.12:459](../../CONTRACTS.md) 与 ADR-0028 决策 5 规定的唯一摘要触发条件。

实测（BYOK DeepSeek，窗口 1,000,000 / 输出预留 384,000 → allowed=616,000）：

- 主模型调用实际输入仅 21,586 tokens（远未逼近窗口）时，已触发一次应用层摘要：`estimated_tokens_before=442`、`estimated_tokens_after=796`、`entry_count=1`、`duration_ms=2552`。被摘要的 1 条历史只有 9 个字；生成的摘要正文 1,592 字符，后续上下文实际变大。
- 同一 Session 连续 5 个摘要版本中 4 次摘要正文大于源（442→796、1557→1900、2974→3726、4122→5686），仅 v3 变小（2517→2348）。且 before/after 是两种口径（摘要请求快照估算 vs `estimate_text_tokens` 旧公式），不能当作压缩收益。
- 该 Session 从未触发 Runtime 预算压缩——应用层规则抢先压缩，掩盖了正确的窗口压力路径。

用户明确偏好：短会话应直接注入原文；只有接近窗口上限时才压缩。本 ADR 记录把压缩触发统一到预算压力所需的决策与边界。

## 决策

1. **移除应用层条数阈值触发。** `SessionContextProjection.project()` 不再依据最近 8 条窗口/backlog 构造 `ContextSummaryRequest`；`SessionProjection.summary_request` 保持字段但恒为 `None`，应用层不再产生新的摘要请求。
2. **投影内容改为「有效摘要 + 全部未覆盖原文」。** 有有效摘要时注入摘要消息；其余原文按顺序全部注入（不再只投影最近 8 条）。摘要失效（源版本不匹配/被撤销）时与现状一致：丢弃摘要、投影全部原文。`SESSION_INDEX` 改为仅在存在有效摘要时注入（短会话不再因全量投影额外携带约 256 个词项）；`continuation_ref` 过滤与 `_derived_message` 的 untrusted 前缀不变。
3. **Runtime 预算压力成为唯一自动摘要来源。** 摘要请求只由 `llm_summary_required` 产生（阈值 allowed = 窗口 - 输出预留，80% 只触发确定性裁剪）；成功后经既有 `SessionService._commit_context_summary` 按源版本幂等保存，下轮投影使用（ADR-0028 决策 8）。
4. **让 Runtime 看到完整历史。** `backend/src/otakuneko_backend/browser_agent.py:848` 的 BYOK profile `max_history_messages` 由 400 改为 0（不限）。原因：`_profile_history`（`backend/src/harness_core/runtime/engine.py:10098-10110`）在预算评估前截断历史；若保留 400，超长 Session 的旧条目会被静默丢弃且永不摘要。其他 profile 默认 0 不变；测试断言 `backend/tests/backend/integration/test_browser_agent_bangumi_tools.py:302` 同步修改。
5. **首次调用边界沿用 ADR-0028 后果。** Run 起始若已超 allowed，首次模型调用只能依赖确定性裁剪；`required > allowed` 时以 `context_capacity_exceeded` 安全失败。本轮不实现「首次调用前摘要」（需要 Loop 状态机改动），作为后续可选升级。
6. **保留 Runtime 注入与恢复路径。** `Runtime.run/resume(summary_request=...)` 参数与 Journal 摘要请求事实继续存在，用于旧 Run 恢复与测试覆盖；只是应用层不再产生新请求。
7. **不改变事件与前端展示。** `context.compaction.*` 仅在实际压缩时出现；`llm-summary-v1` 的 before/after 口径问题另案处理，不扩大本 ADR。

## 现有契约与生效条件

| 基线 | 修订及生效阶段 |
|---|---|
| [CONTRACTS §7.12:459](../../CONTRACTS.md)（Runtime 压力触发） | 不变；上升为唯一自动摘要来源 |
| [CONTRACTS §7.12:453-454](../../CONTRACTS.md)（应用层保存派生摘要；Runtime 显式调度摘要） | 追加一句：应用层投影不以历史条数自动产生摘要请求；仅按源版本幂等保存 Runtime 发起的摘要结果 |
| [ADR-0028](ADR-0028-same-run-auto-compact-and-continuation-boundary.md) 背景 #1（「现有 W9 摘要只由应用层投影 backlog 驱动」） | 追加注记：该驱动由本 ADR 移除；同 Run 生效、崩溃窗口与 continuation 边界条款不变 |
| [ADR-0027](ADR-0027-context-budget-evaluation-and-proactive-autocompact.md) 决策 2/3（四态与 `needs_llm_summary`） | 不变 |
| `backend/src/harness_application/sessions/context_projection.py` | 删除 `_RECENT_ENTRY_COUNT`、recent/backlog 与 summary_request 构造；投影全部未覆盖原文 |
| `backend/src/otakuneko_backend/browser_agent.py:848` | `max_history_messages=400` → `0` |

## 后果

- 正向：短会话零摘要、少一次模型调用、原文保真；压缩卡只在真正接近 allowed 时出现；Provider 前缀缓存不再被频繁摘要打断；同 Run 与跨 Run 摘要仍由既有事件/存储链路可观测。
- 负向/风险：①长会话每轮 prompt 增长到近 allowed（用户配置约 616K 输入），费用与首 token 延迟上升；②Run 起始已超预算时首调用确定性裁剪（信息有损）或安全失败，切换更小窗口模型/旧长会话时可见；③移除 400 条上限后，超长 Session 每次模型调用的构建成本与内存上升（O(n)）；④摘要正文质量（10 段模板、legacy `estimate_text_tokens`）与 before/after 口径问题仍存在，本 ADR 不解决。
- 升级/回滚：部署时若存在已提交摘要请求的未完成 Run，恢复按 Journal 事实处理（ADR-0028 崩溃窗口条款）；回滚只需恢复投影代码，无 schema/data 迁移。
- 不改变：Transcript 追加写与不可改写、摘要 untrusted 属性、compaction 事件安全字段、continuation 降级、`session.conversation.expand` 回读与检索授权。

## 替代方案

1. **应用层窗口感知**（把 per-Run 模型窗口/输出预留传入投影，估算超阈值才请求摘要）：可保留跨 Run 预压缩并缓解首次调用退化，但需在 application 层复制预算口径、扩展 create/resume 入参或经上下文变量桥接；两套估算容易漂移，且仍与 Runtime 压力判定重复。
2. **配置化/调大 `_RECENT_ENTRY_COUNT`**：改动最小，但仍由条数驱动、与模型窗口无关，未实现用户规则。
3. **移除应用层摘要但保留 400 条上限**：历史被 profile 截断后压力评估看不到旧条目，摘要永不触发 → 静默遗忘，不可接受。

## 验收

- 投影单测：短会话 `summary_request is None` 且投影全部原文；有摘要时只投影未覆盖原文；摘要失效回退全量；continuation 过滤不变。
- 受影响的既有测试（按新语义改写，注入显式 `ContextSummaryRequest` 或小窗口压力驱动）：`backend/tests/harness/acceptance/test_core_v2_autocompact.py`、`test_core_v3_long_run_context.py:172-173/:266`、`test_core_v3_compaction_runtime.py:370-434`、`test_core_v3_compaction_recovery.py:110-113/:213-216/:339-342`、`backend/tests/harness/security/test_forgotten_context.py:84-91`、`backend/tests/harness/integration/test_reasoning_history_replay.py:269-299`、`backend/tests/backend/integration/test_browser_agent_bangumi_tools.py:302`；另有三个依赖「应用层自动摘要」的集成用例改写：`backend/tests/harness/integration/test_context_baseline.py::test_stale_summary_is_dropped_and_corrected_content_is_projected`（原 `.resume` 重建摘要场景）、`backend/tests/harness/integration/test_core_v3_cache_and_usage.py::test_same_run_compaction_keeps_prefix_and_reports_compaction_tokens`、`backend/tests/harness/security/test_core_v2_summary_persistence.py::test_summary_save_failure_keeps_final_reply_and_is_diagnosable`（后两者用 `_inject_summary_request` 包装 `_project_history` 注入一次请求）。
- 压力路径回归：`test_core_v3_compaction_runtime.py` 的 `test_proactive_summary_is_requested_before_the_snapshot_exhausts_history` 等既有用例保持通过。
- 手动：用 BYOK 声明较小窗口（如 8K/2K）快速触发，确认未达 allowed 前无压缩卡、达到后出现一次 `llm-summary-v1` 压缩并在下一轮生效；再用 1M/384K 配置确认短会话无压缩。
- 记录：实施完成后在 `docs/reports/` 落盘验证结果（命令、退出码、PASS/FAIL）。
