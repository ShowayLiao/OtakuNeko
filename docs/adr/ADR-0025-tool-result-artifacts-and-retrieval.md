# ADR-0025：ToolResult 原文 Artifact 与授权回读

- **日期**：2026-11-23
- **状态**：Accepted（Context Compression C1 实施；`CONTRACTS.md`/`ARCHITECTURE.md` 的契约文本增量由 Lead 合并）
- **规范**：[Contract §2.1 输入/输出契约](../../CONTRACTS.md#21-输入输出契约)、[Contract §7.12 W9 Snapshot 来源、AutoCompact 与原始对话检索](../../CONTRACTS.md#712-w9-snapshot-来源autocompact-与原始对话检索)、[Contract §8.4 只读 ContextProvider 与 Snapshot 基线](../../CONTRACTS.md#84-只读-contextprovider-与-snapshot-基线)、[Contract §8.5 Journal-first、授权与撤销的先行边界](../../CONTRACTS.md#85-journal-first授权与撤销的先行边界)、[Contract 附录 A.2/A.4](../../CONTRACTS.md#a2-负载上限)、[架构基线](../../ARCHITECTURE.md)
- **依据**：[Context Compression 架构审计](../reports/context-compression-architecture-audit.md)（C1、D1/D5/D7）、[ADR-0002 事务性 Journal](ADR-0002-transactional-journal.md)、[ADR-0015 Session 准入与 Transcript 恢复](ADR-0015-session-admission-and-transcript-recovery.md)、[ADR-0019 统一 Runtime/Context](ADR-0019-unified-runtime-task-query-and-context.md)、[ADR-0026 Compaction Operation 生命周期](ADR-0026-compaction-operation-lifecycle-and-events.md)

## 背景

当前 ToolResult 的持久化路径是"投影后保存"：

1. `ToolResult` 成功必须携带 `output`，且受 `MAX_TOOL_OUTPUT_BYTES=262144` 约束；非成功结果**不得**携带 `output`（`harness_core/contracts/tools.py`）。因此失败诊断、被截断的原始 payload 在契约层无处安放。
2. `ToolExecutor.execute` 在 `output_bounds`/`output_schema` 校验失败时返回只带错误码的结果；Adapter 返回的原始 payload 被丢弃。
3. MCP Adapter 对首个 text 块 `json.loads` 后超过 32 KiB 抛 `result_too_large`，原始 payload 仅存在于内存；动态业务 MCP 在 canonical JSON >256 KiB 时直接 FAILED，原文同样丢弃。
4. `events/observations.py` 的 Observation 投影只剥离敏感键（`strip_sensitive_payload_fields`），不按大小裁剪；`state/commit.py` 的 Journal 投影复用同一函数。于是"被投影后的结果"是 Journal 唯一保留的形态。
5. 应用层授权回读（`SessionService.search_transcript_context/read_authorized_message` 等）硬截断 600 字符；会话搜索工具只返回片段。模型无法按引用重新读取长结果、失败诊断或写回执。
6. 公开 Event/SSE/Trace 已由 `EventProjector.tool_finished` 限制为 `invocation_id/status/latency_ms/output_digest` 等安全字段，**不能**把原文放进事件。

结论：需要一层"原文 Artifact"作为**派生存储**（不是 Journal 事实），并在可信授权下提供分页回读；成功且未截断的小结果继续只依赖 Journal，避免双写。

## 决策

1. **原文只在投影会丢失信息的场景保留（D1-A）。** 以下场景允许捕获 Artifact：`output` 超过 Capability 的 `output_bounds`、`output_schema` 校验失败、Adapter 自身截断/超限（MCP `result_too_large`）、非 READ 工具失败/未知结果的诊断原文、写工具回执、明确不可重放的外部查询结果。成功且 `output_bounds` 内的结果继续由 Journal `invocation_results` 原文承担，不双写。
2. **Artifact 是派生物，不是 Journal 事实。** Artifact 写入不参与 Run 状态转换、不产生新 `EventType`、不进入 Checkpoint、不改变 Journal CAS 语义；删除 Artifact 不会让已提交 Journal 事实失效。Artifact 行以 `run_id`/`invocation_id` 与 Journal 对齐；因为捕获可能发生在 Journal commit 之前（Run 行尚不存在），`run_id` **不建外键**，由 Session 删除时的 best-effort purge、Journal 打开时的孤儿清理与保留期策略回收。
3. **`ToolResult` 增加可选 Artifact 引用字段。** `artifact_ref`（`artifact:sha256:<64 hex>`）、`artifact_bytes`、`artifact_preview`（≤512 字符、已按 Observation 规则剥敏感键）、`artifact_error`（安全机器码）。只有捕获成功才带 `artifact_ref`；捕获失败必须带 `artifact_error`，禁止把"未保留"伪装成"已保留"。非成功结果不得携带 `output` 的约束不变。
4. **捕获点在统一 Executor 与截断 Adapter。** `ToolExecutor` 在 `output_bounds`/`output_schema` 校验失败前，把 `port.invoke` 返回的原始 `output` 经 Observation 规则剥敏感键后交注入的 `ToolResultArtifactPort` 保存；MCP Adapter 在抛出 `result_too_large` 前保存已解析的 payload。Artifact 写失败不阻断工具结果，只回填 `artifact_error`，并以 `logger.warning` 记录安全码。
5. **存储边界。** SQLite schema v15 新增 `tool_result_artifacts` 表：`artifact_ref` 主键、`run_id`（逻辑关联 `runs`，**不建外键**，见上一条）、`invocation_id`、`tenant_id`、`principal_id`、`capture_reason`、`media_type`、`byte_size`、`sha256`、`preview`、`content`、`created_at`。单对象上限 1 MiB、单 Run 上限 8 MiB；超出时保留安全码 `artifact_too_large`/`artifact_run_quota_exceeded`，不保留截断后的"假原文"。相同 `artifact_ref` 幂等写入。
6. **读取授权模型。** 新增只读能力 `tool_result.read`（`READ`、`permission_requirements=("session:read",)`），参数仅 `invocation_id`、`offset`、`limit`；Run/tenant/principal/Session 一律来自可信 `ExecutionContext` 经服务端解析，模型不能指定。服务端依次校验：`session:read` scope、Session owner/tenant、当前委托仍有效（`DelegationVerifier.is_current`）、目标 Run 的 `run_owners` 与当前 Session/owner/tenant 一致、来源未撤销/删除。读取只做 `journal.load_invocation/load_result` 与 Artifact 读取，**不重放工具、不写状态**；返回分页文本、`source`（`artifact`/`journal`）、`content_digest`、`next_offset`，仍是 `untrusted_data`，不泄露数据库路径或内部存储位置。
7. **Session 原文按引用展开。** 新增只读能力 `session.conversation.expand`（`READ`、`session:read`），参数 `entry_ref`、`offset`、`limit`；授权与搜索一致（owner/tenant/委托/撤销），返回原文切片、`source_version`、`content_digest`、`next_offset`。`search` 保持 600 字符有界片段不变；需要更多时由模型显式分页 `expand`，每次读取都复验 ACL，事件/日志只记录引用与长度。
8. **保留、失效与清理。** Session 删除时在 Transcript 删除后 best-effort purge 该 Session 归属 Run 的 Artifacts；`runs` 级联删除负责单 Run 清理；Journal 打开时清理"Run 不存在且超过保留期"的孤儿（捕获后 Run 未提交即崩溃产生的记录）。撤销（`invalidate_source`）后的旧引用必须不可读：来源条目被撤销/删除时 `session.conversation.expand` 返回 not-found，`tool_result.read` 返回 not-found，且不区分"不存在"与"无权"以外的内部状态。
9. **模型可见提示只走 Observation。** `Observation.content` 在 `artifact_ref` 存在时增加 `artifact: {ref, bytes, preview, read_with}` 或 `artifact_error` 字段；`observation_digest` 覆盖新内容，保证幂等与可校验。公开事件、SSE、Trace、Eval 不含预览以外的原文，日志不含原文。
10. **兼容与迁移。** 旧库自动迁移 14→15，不回填（旧结果无 Artifact 引用，`tool_result.read` 回退到 Journal 投影文本）；`ToolResult.to_dict/from_dict` 新增字段保持可选，未知字段仍拒绝；旧 v1 Observation 记录不受影响。新增能力默认不在任何 Profile 的 `capability_allowlist` 中，必须由 Host/Profile 显式授权。

## 非目标

- 不做原文全文搜索、向量检索或通用 CAS 服务；不做跨用户/跨租户 Artifact 共享。
- 不做压缩正文（summary）的原文恢复；不做前端原文查看器与新的展示语义（前端不归本批）。
- 不新增 EventType/SSE 通道，不改 `Runtime`/`engine.py` 状态机，不重跑工具以重放结果。
- 不保证"保留"是跨进程 exactly-once 语义；Artifact 写失败按安全码明确报告。

## 契约增量（供 `CONTRACTS.md` 合并）

- 新增 `harness_core/contracts/artifacts.py`：`MAX_TOOL_ARTIFACT_BYTES=1_048_576`、`MAX_RUN_ARTIFACT_BYTES=8_388_608`、`MAX_ARTIFACT_PREVIEW_CHARS=512`、`MAX_ARTIFACT_READ_CHARS=4000`、`artifact_ref` 生成/校验、`ToolResultArtifactDraft`、`StoredToolResultArtifact`、`ArtifactError(code)`。
- `contracts/tools.py`：`ToolResult` 增加可选 `artifact_ref`/`artifact_bytes`/`artifact_preview`/`artifact_error`；`to_dict/from_dict` 同步。
- 新增 `harness_core/ports/artifacts.py`：`ToolResultArtifactPort`（`store/load/purge_run/purge_session/prune_orphans`）。
- `tools/executor.py`：可选 `artifact_store` 注入与捕获；失败结果回填 Artifact 字段。
- `events/observations.py`：`from_result/from_journal_result` 输出 `artifact`/`artifact_error` 提示字段。
- 应用/适配器：`session.conversation.expand`（`harness_adapters/conversation_search.py`）与 `tool_result.read`（`harness_adapters/tool_result_read.py`）；`SessionService.expand_transcript_context/read_tool_result`；SQLite schema v15 + `tool_result_artifacts` 表。
- 权限/来源：两个能力均要求 `session:read`；`tool_result.read` 额外要求目标 Run 与当前 Session 同属一个 owner/tenant。

## 验收

- 100 KiB 级结果（超 Capability `output_bounds`）被保留，经 `tool_result.read` 分页拼回完整原文与 digest；不重跑工具。
- 第 237 条历史消息可经 `session.conversation.expand` 按 `entry_ref` 授权展开，搜索结果仍只是片段。
- 不可重放外部查询/写工具回执：读取不产生第二次副作用（Adapter 调用计数不变）。
- 跨用户/跨租户/越权 Run/Session 的读取被拒绝；Session 删除或来源撤销后旧引用不可读。
- `ToolResult`/Observation/Journal 回放不回归；摘要保存失败不丢最终回复。
- 事件/日志/SSE 隐私 canary 不含原文。
