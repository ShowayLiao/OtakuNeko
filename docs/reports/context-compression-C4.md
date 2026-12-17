# Context Compression C4：LLM Summary 同 Run 生效、来源引用与恢复

- **日期**：2026-11-23
- **状态**：C4 代码、事件、崩溃窗口恢复与定向测试已完成并通过（Runtime 4 个新增验收测试、既有 autocompact 8 个测试、定向回归 43 个测试均 PASS）。真实 Provider 长程评估与付费 Benchmark NOT RUN。
- **负责人**：Lead（shared task 之外的 engine/契约/文档工作；C1/C2/C3 前置能力分别由 c1-retrieval、c2-observe、c3-budget 交付）
- **依据**：[Context Compression 架构审计](./context-compression-architecture-audit.md)（C4、D3/D4/D6/D7、§7.2 契约影响、§7.4 验收）、[ARCHITECTURE.md](../../ARCHITECTURE.md)（AutoCompact 边界、Context/Memory 边界）、[CONTRACTS.md](../../CONTRACTS.md) §2.1/§7.12/§8.4/A.4/A.8、[ADR-0027](../adr/ADR-0027-context-budget-evaluation-and-proactive-autocompact.md)、[ADR-0028](../adr/ADR-0028-same-run-auto-compact-and-continuation-boundary.md)

## 1. 实施目标与审计缺口

审计 C4 记录了四个缺口：

1. **同 Run 不生效**：`_summarize_context()` 成功后只把摘要消息插入 `session.history` 头部并替换旧 `SESSION_SUMMARY`，被摘要覆盖的旧正文仍留在可见历史中，下一次主模型 Snapshot 仍重复注入旧正文；摘要实际只在下一次 Run 的投影中才部分生效。
2. **无可审计的压缩操作**：没有稳定 `operation_id`，无法区分同一 Run 的多次压缩，也没有 started/progress/completed/failed 阶段事件。
3. **失败语义不安全**：摘要失败后仍无条件用原（可能过大）上下文继续；无防 Compaction Thrashing 机制。
4. **摘要持久化跨存储且无恢复路径**：Journal Summary Fact 与 Transcript summary 之间、Snapshot 重建与主模型调用之间的崩溃窗口未定义；压缩改变 Provider 连续历史后仍可能复用旧私有 continuation。

C4 交付：同 Run 摘要边界与立即重建、结构化摘要与校验、压缩操作身份与事件、失败分级与防 thrash、continuation 安全降级、7 个崩溃窗口的恢复路径、应用层摘要持久化补偿。

## 2. 实际修改文件

| 文件 | 类型 | 说明 |
| --- | --- | --- |
| `backend/src/harness_core/runtime/engine.py` | 修改 | 摘要结构化 prompt；`_valid_context_summary_text` 校验；`_new_compaction_operation`/`_summary_compaction_operation`；`_accept_summary_request`/`_accept_summary_failure` 事件埋点；`_summarize_context` 同 Run 重基线 + continuation 清理；`_call_model` 的 extractive completed 事件、`continuation_degraded` warning、主动摘要调用；`_finish` 的 `run_interrupted` failed 事件；`resume` 的 started fail-closed；`RunOutcome.context_summary_request` |
| `backend/src/harness_core/loop/state.py` | 修改 | `LoopState.context_summary_request_fact_id`（字段/校验/checkpoint 序列化四处同步） |
| `backend/src/harness_core/loop/facts.py` | 修改 | 允许 completed/failed 后以更高 `summary_version` 再次请求；记录 `request_fact_id`；清空旧 model_call_id/digest |
| `backend/src/harness_core/state/checkpoint.py` | 修改 | `CHECKPOINT_VERSION = "2.6"`（新增压缩请求事实引用，兼容读取旧版本） |
| `backend/src/harness_application/sessions/service.py` | 修改 | `_commit_context_summary` 在投影 summary_request 缺失/版本不符时回退 `outcome.context_summary_request`，保证 Runtime 主动摘要可持久化 |
| `backend/tests/harness/acceptance/test_core_v3_compaction_runtime.py` | 新增 | 同 Run 摘要重基线、主动压缩触发两个 Runtime 验收测试 |
| `backend/tests/harness/acceptance/test_core_v3_compaction_recovery.py` | 新增 | completed 崩溃后恢复继续、started 崩溃后 fail-closed 两个恢复测试 |
| `backend/tests/harness/integration/test_core_v2_budget_restart.py`、`test_core_v2_continuation_restart.py`、`backend/tests/harness/contracts/test_batch05_checkpoint.py` | 修改 | Checkpoint 版本断言 2.5 → 2.6 |
| `CONTRACTS.md`、`ARCHITECTURE.md` | 修改 | C2/C3/C4 契约与实现现状（见 §3） |
| `docs/adr/ADR-0028-same-run-auto-compact-and-continuation-boundary.md` | 新增 | 同 Run 生效、崩溃窗口、continuation 边界决策 |

（C1 的 ToolResult Artifact/回读、C2 的事件契约/前端轨迹、C3 的预算评估/窗口/W8 分类分别见各自报告与 ADR-0025/0026/0027。）

## 3. 契约变更

1. **§7.12 同 Run 生效**：摘要 Completed fact 提交后立即把被覆盖 entry refs 移出当前 Run 可见历史，下一次模型调用重建 Snapshot；不重建 Root Run、不改 Transcript/Journal。
2. **§7.12 结构摘要**：10 段结构化摘要、四类信息来源区分、≤16 KiB/控制字符校验、`invalid_context_summary` 有界失败不重试。
3. **§7.12 压缩边界与 continuation**：压缩成功后丢弃私有 continuation、清空 protocol exchange、`continuation_degraded` warning，不伪造 reasoning/签名。
4. **§7.12 崩溃窗口**：started → `context_summary_unknown`；completed + 应用摘要缺失 → `context_summary_persistence_missing`；不重放写工具、不重置预算。
5. **§7.12 主动触发**：仅 `llm_summary_required` 触发；压力 epoch 去重与单 Run 有界次数；摘要不递归。
6. **§1.6/§8.7 Checkpoint 2.6**：新增 `context_summary_request_fact_id`，旧版本兼容读取。
7. **§2.1/A.4**：压缩操作事实与 `context.compaction.*` 事件同一次 `_advance` 提交、事件为安全投影、恢复以 fact/checkpoint 为准。

## 4. 关键设计决策

1. **同 Run 摘要边界（D4 方案 B）**：摘要提交后 `session.history = (summary_message, *未被 entry_refs 覆盖且非旧 SESSION_SUMMARY 的消息)`；被覆盖内容仍可通过 C1 的 `session.conversation.expand` / `tool_result.read` 回读，摘要本身标记为 `untrusted_data`。
2. **摘要提示结构化**：要求覆盖 Current Goal/User Constraints/Important Decisions/Completed Work/Current State/Next Steps/Unresolved Issues/Relevant Files/Resources/Errors and Fixes/Source References，区分用户明确要求、已提交事实、工具观察与模型推断；明确不得编造或授权。
3. **摘要输出校验**：`_valid_context_summary_text` 检查 strip 非空、≤16 KiB、无控制字符（除 \t\n\r）；不合法按 `invalid_context_summary` 一次性失败，不循环重试（有界）。
4. **失败分级（C4.6）**：`llm_summary_required` 才会主动请求；摘要失败时若原 Snapshot 仍可构建则按可选优化继续（Loop 走 CallModel），否则既有 `context_capacity_exceeded` 受控失败；completed 但应用层摘要缺失 → `context_summary_persistence_missing`。
5. **防 Compaction Thrashing**：`_MAX_PROACTIVE_SUMMARIES = 3`、`entry_refs` 与上次相同则跳过、摘要完成后至少再经过 2 次模型调用才允许下一次主动摘要（`proactive_summary_baseline_model_calls`）；LoopState 要求更高 `summary_version`。
6. **压缩操作身份**：复用 ContextSummary facts，`operation_id = cmp:{run_id}:{strategy}:{trigger_ref}`；`trigger_ref` 取 `ContextSummaryRequestedCommitted.fact_id`（LLM summary）或主模型调用 `model_call_id`（extractive）；ordinal 仅展示；重复事实/恢复不产生第二次语义提交。
7. **Continuation 安全前置（C4.4）**：摘要成功即清空进程内 continuations/protocol_exchange，置 `continuation_reset_pending=True`，下一次 Snapshot 加 `continuation_degraded` warning；不伪造 reasoning/signature。
8. **崩溃窗口（C4.5）**：resume 在 `_replay_pending_loop_facts` 后对 `context_summary_status=="started"` 直接 `_finish(FAILED, context_summary_unknown)`（结果未知、不重试摘要调用），`_finish` 补 `context.compaction.failed(run_interrupted)`；completed 后应用摘要缺失仍由既有 `context_summary_persistence_missing` 失败。
9. **Checkpoint 2.6**：新增 `context_summary_request_fact_id` 绑定已提交请求事实，避免恢复时用内存暂态猜测压缩操作；旧版本缺省兼容。

## 5. 数据迁移影响

- Checkpoint 版本 2.5 → 2.6：additive 字段，`from_dict` 对旧版本缺省 `None`；无需数据库迁移。
- 无新数据库表；同 Run 摘要仍写入既有 `transcript_summaries`（应用层），Journal 只新增既有 fact 的事件投影。
- `RunOutcome` 新增 `context_summary_request` 字段（frozen dataclass，additive，默认 None）；有构造点的内部方法已同步。
- 无 Transcript/Journal 原始数据迁移；旧 Run 恢复读取旧 Checkpoint 正常。

## 6. 关键测试与真实结果

命令（Windows，`$env:UV_CACHE_DIR` 与 `TEMP` 按项目约定设置，`cd backend`）：

```powershell
uv run --locked python -m pytest tests/harness/acceptance/test_core_v3_compaction_runtime.py tests/harness/acceptance/test_core_v3_compaction_recovery.py -q -p no:cacheprovider
uv run --locked python -m pytest tests/harness/acceptance/test_core_v2_autocompact.py -q -p no:cacheprovider
uv run --locked python -m ruff check src/harness_core/runtime/engine.py
```

结果：

| 命令/范围 | 结果 |
| --- | --- |
| `test_core_v3_compaction_runtime.py + test_core_v3_compaction_recovery.py` | **4 passed，exit 0** |
| `test_core_v2_autocompact.py` | **8 passed，exit 0** |
| 定向回归 8 文件（autocompact、continuation、compaction events/privacy、context_provenance、budget_restart、continuation_restart、batch08_long_context） | **43 passed，exit 0** |
| `ruff check src/harness_core/runtime/engine.py` | All checks passed，exit 0 |
| 全量 tests/harness + tests/backend | 见 C5 报告 / final 报告（统一回归后回填） |

测试断言要点：

- `test_summary_within_run_removes_covered_history_from_next_snapshot`：3 个模型请求；摘要后请求的 `SESSION_HISTORY` 与 `covered_entry_refs` 无交集、含 `SESSION_SUMMARY`；旧正文不再出现；transcript 原文仍在；`continuation_degraded` warning；started 1 / progress 1 / completed 2（extractive + llm-summary）；payload 白名单、`operation_id` 前缀、`entry_count`、`after < before`、不含摘要正文。
- `test_proactive_summary_is_requested_before_the_snapshot_exhausts_history`：3 seeds、`context_limit=3000`；摘要非 None、3 请求、`summary-request:` ref、started/completed 各 1、应用层摘要落库。
- `test_resume_continues_after_committed_summary_is_projected`：completed 摘要经应用层保存后 resume 继续，final answer 正确、transcript 原文保留。
- `test_resume_after_summary_started_emits_failed_compaction_event`：resume 受控失败 `context_summary_unknown`、恰 1 个 `context.compaction.failed`（`run_interrupted`）、摘要模型调用不重试（requests==1）。

## 7. 通过的验收项（C4）

| 审计验收项 | 状态 | 证据 |
| --- | --- | --- |
| 一次 Run 内连续多轮 ToolResult | PASS | runtime 测试（search 工具 + seeds） |
| 达阈值触发 LLM Summary | PASS | proactive 测试 + 既有 projection/autocompact 测试 |
| 摘要成功后立即重建 Snapshot | PASS | 第 3 个模型请求含新投影 |
| 新 Snapshot 不再包含已覆盖全部旧正文 | PASS | `covered refs` 与 `SESSION_HISTORY` 无交集 |
| 模型能够继续当前任务 | PASS | final answer 正确 |
| 模型能回读旧 Session 内容 | PASS | C1 `session.expand` 测试（C1 报告） |
| 模型能回读完整 ToolResult | PASS | C1 `tool_result.read` 测试（C1 报告） |
| 摘要失败不无限循环 | PASS | 有界次数/epoch/失败即停；autocompact 失败测试 |
| 摘要操作崩溃后受控恢复 | PASS | recovery 测试 2 个窗口 |
| Summary 不覆盖权威原始历史 | PASS | transcript 原文断言、Journal 事实未改 |
| Provider continuation 不被非法复用 | PASS（离线） | `continuation_degraded` warning + continuation 清空断言 |
| Journal、预算和前端事件一致 | PASS（离线） | 事件与 fact 同一次 `_advance`；前端见 C2 报告 |

## 8. 未通过 / 未执行项

1. **真实 Provider 长程评估**：NOT RUN（需外部密钥/网络/费用）。
2. **真实 Provider 跨压缩 continuation 行为**：NOT RUN；当前仅验证安全降级路径，未验证厂商 `reasoning_content` 在重建历史下的具体表现。
3. **非流式上下文超限精确错误码**：仍按既有 Core 语义走 `model_error`（契约有意，见 C3 报告 §7.2）。
4. **同一压力状态下的语义连续性**：依赖摘要质量，无法离线证明“永不遗漏”；以回读工具兜底。
5. **应用层投影 backlog 与 Runtime 主动摘要并发**：两者都写 `transcript_summaries`，以版本幂等 + 回退逻辑处理；未做多进程并发压测。

## 9. 兼容性风险

- Checkpoint 2.6 新增字段，旧版本可读但新的旧版本（≤2.5）无法读取 2.6 文件；升级需要保持单版本 rolling 兼容策略（仓库既有模式）。
- `context.compaction.*` 为新增事件类型：旧前端/旧消费者忽略未知事件（EventEnvelope.from_dict 不校验枚举）。SSE 真实重连仍为 NOT RUN。
- 摘要重基线改变 Session 历史顺序：`_restore_context_baseline` 仅对 `context_summary_status=="completed"` 且有 SESSION_SUMMARY 的恢复允许顺序变化，其他顺序变化仍按契约违规失败。
- 首次模型调用不主动摘要（Loop 需 `model_calls>0` 才出 SummarizeContext）：长历史续跑首调仍靠确定性裁剪，记录为已知限制。

## 10. 阶段结论

**C4 PASS（离线验收）**：LLM Summary 同 Run 生成→提交→重建 Snapshot→继续主模型执行的闭环已可运行，摘要不覆盖权威历史且被覆盖内容可经受权工具回读；压缩操作有稳定身份与可审计事件；失败与崩溃窗口按已提交事实受控恢复。真实 Provider 行为与付费长程评估未验证，按要求标注 NOT RUN。
