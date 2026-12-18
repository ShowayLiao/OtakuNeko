# Context Compression C1 — ToolResult 原文 Artifact 与授权回读

- **阶段**：C1（Context Compression C1–C5 长程任务）
- **负责人**：c1-retrieval
- **日期**：2026-11-23
- **任务**：`task-1`（team task board，owner `c1-retrieval`）
- **范围**：C1.1–C1.6
- **状态**：实施完成、定向验证通过；`scripts/check.py` 全量门禁与 `CONTRACTS.md`/`ARCHITECTURE.md` 合并由 Lead 执行（见 §9）

## 0. 依据与审计行号漂移

实施依据：

- `docs/reports/context-compression-architecture-audit.md`（C1 现状、D1/D5/D7 决策、证据行）
- `ARCHITECTURE.md`（模块所有权、信任边界、Journal-first）
- `CONTRACTS.md` §2.1、§7.12、§8.4、§8.5、附录 A.2/A.4
- `docs/adr/ADR-0025-tool-result-artifacts-and-retrieval.md`（本阶段 ADR，状态 Accepted）
- `AGENTS.md` / Codex 执行策略（批量实现、阶段轻量验证、最终统一 Review + 定向回归）

审计行号漂移（以最新代码为准）：

| 审计引用 | 最新位置/说明 |
| --- | --- |
| `harness_application/sessions/service.py:1938-1953`（摘要先于回复保存） | 原型位于 `_execute`，当前实现已重排为"先 assistant 再摘要"；`_resume` 同步重排。相关方法现约在 `service.py:2320-2480` 区域（因新增 expand/read 方法整体后移）。 |
| `service.py:481-490`（记录用户条目） | 行为不变；`_admit` 中 `append_committed` 写 `f"{run_id}:user"`。 |
| `service.py:1828-1850`（`_commit_assistant_turn`） | 行为不变；幂等依赖 `entry_id=f"{run_id}:assistant"`。 |
| `ports/journal.py:57-59`（`load_invocation/load_result`） | 不变。 |
| `contracts/tools.py:516-540`（ToolResult 校验） | 仍成立；新增 Artifact 可选字段校验（见 §3）。 |
| `events/observations.py:21-35`（敏感键投影） | 不变；新增 Artifact 提示字段注入。 |
| `mcp/provider.py:38,268-310,327-366` | 不变；新增 `result_too_large` 前原文捕获。 |
| `sqlite_transcript.py:340-388`（删除 Session） | 不变；C1.6 在 `SessionService.delete_session` 中追加 Artifact purge，不改 Transcript 删除语义。 |

## 1. 实施目标

- **C1.1** 摘要保存与 assistant 回复落 Transcript 解耦：最终回复先幂等落盘，摘要保存 best-effort 且可诊断；摘要保存失败不丢最终回复。
- **C1.2** ToolResult 原文 Artifact：仅在"投影会丢失原文"的场景保留（超限/被裁剪/失败诊断/写回执/不可重放外部查询），Core Port + SQLite 表 + schema 迁移 + 大小边界 + Journal 引用 + 孤儿清理；写失败明确报告"未完整保留"。
- **C1.3** ToolResult/Observation 稳定 ArtifactRef + 模型可见预览与回读提示，不破坏 ToolInvocation/Observation 协议配对。
- **C1.4** `session.conversation.expand(entry_ref, offset, limit)`：授权范围内原文片段 + `source_version`/`content_digest`，结果 `untrusted_data`，大小上限，归属/ACL 校验。
- **C1.5** 只读能力 `tool_result.read(invocation_id, offset, limit)`：绑定可信 `ExecutionContext`，校验 actor/subject/tenant/Run/Session 范围与来源未撤销；分页、不重放工具、不改状态、不泄露内部路径。
- **C1.6** Session 删除/来源失效后旧引用不可读；Artifact 随资源生命周期清理/失效；不破坏审计与对账 Journal。

## 2. 修改文件

### 2.1 新增

| 文件 | 内容 |
| --- | --- |
| `backend/src/harness_core/contracts/artifacts.py` | Artifact 纯契约：`artifact_ref`（`artifact:sha256:<64hex>`）生成/校验、`ToolResultArtifactDraft`、`StoredToolResultArtifact`、`ArtifactError(code)`、上限常量、错误码、捕获原因集合 |
| `backend/src/harness_core/ports/artifacts.py` | `ToolResultArtifactPort`：`store / load / purge_run / purge_session / prune_orphans` |
| `backend/src/harness_core/tools/artifacts.py` | 共享捕获 helper `store_artifact(...)`：剥敏感键、大小上限、写失败只回填安全码 |
| `backend/src/harness_adapters/tool_result_read.py` | `tool_result.read` CapabilityDefinition + Adapter（映射授权/未找到/Artifact 不可用错误码） |
| `backend/tests/harness/contracts/test_core_v2_tool_result_artifacts.py` | Artifact 契约、ToolResult 字段、Observation 提示、SQLite/InMemory 存储、schema v14→v15 迁移（6 个测试） |
| `backend/tests/harness/security/test_core_v2_tool_result_artifacts.py` | 100K 超限保留+分页回读、跨用户/租户/Session/Run 拒绝、删除后不可读、Journal 回读不重跑、写回执文本重建（3 个场景测试） |
| `backend/tests/harness/security/test_core_v2_session_expand.py` | 授权切片、来源版本/digest、撤销后不可读、第 237 条搜索结果按引用找回（3 个测试） |
| `backend/tests/harness/security/test_core_v2_summary_persistence.py` | 摘要保存失败不丢最终回复、可诊断、失败重试（1 个测试） |
| `docs/adr/ADR-0025-tool-result-artifacts-and-retrieval.md` | 本阶段 ADR（Accepted） |
| `docs/reports/context-compression-C1.md` | 本报告 |

### 2.2 修改

| 文件 | 修改内容 |
| --- | --- |
| `backend/src/harness_core/contracts/tools.py` | `ToolResult` 新增可选 `artifact_ref/artifact_bytes/artifact_preview/artifact_error` 及一致性校验；`to_dict/from_dict` 同步 |
| `backend/src/harness_core/events/observations.py` | Observation 投影注入 `artifact={ref,bytes,preview,read_with}` 或 `artifact_error`（公开事件不变） |
| `backend/src/harness_core/tools/executor.py` | 可选 `artifact_store` 注入；`output_bounds`/`output_schema` 校验失败前捕获原文；失败/未知结果回填 Artifact 字段；所有错误路径不重放 |
| `backend/src/harness_adapters/state/schema.py` | `SCHEMA_VERSION=15`，新增 `SCHEMA_V15`（`tool_result_artifacts` 表 + 2 索引） |
| `backend/src/harness_adapters/state/migrations.py` | 14→15 迁移块；允许版本集合更新 |
| `backend/src/harness_adapters/state/sqlite.py` | `ToolResultArtifactPort` 实现：幂等 `store`、owner-scoped `load`、`purge_run/purge_session`、Journal 打开时孤儿清理；单 Run 配额 |
| `backend/src/harness_adapters/state/inmemory.py` | `InMemoryToolResultArtifacts` 测试实现（含 `bind_run` 辅助） |
| `backend/src/harness_adapters/conversation_search.py` | 新增 `session.conversation.expand` definition + `SessionExpandAdapter`（复用 `session:read` 授权） |
| `backend/src/harness_adapters/mcp/provider.py` | `result_too_large` 前保存已解析 payload（剥敏感键）到 Artifact；`MCPToolExecutor/MCPProvider` 可选 `artifact_store` 参数链 |
| `backend/src/harness_application/sessions/context_projection.py` | 新增 `expand(...)` → `TranscriptExpansion`（切片、`next_offset`、`source_version`、`content_digest`） |
| `backend/src/harness_application/sessions/service.py` | C1.1 摘要/回复重排 + `_commit_context_summary` + `summary_persistence_failures`；C1.4 `expand_transcript_context`；C1.5 `read_tool_result`；C1.6 `delete_session` 后 best-effort purge；`ArtifactUnavailable`；`_journal_result_text` |
| `backend/src/otakuneko_backend/browser_agent.py` | C1 接线：新 capabilities/scopes、两个 `DeferredToolExecutor` 与 bundle、`ToolExecutor(..., artifact_store=journal)`、`SessionService(..., artifacts=journal)`、sessions 后 bind 两个 Adapter；未触碰 `ContextBuilder` 窗口接线 |
| `backend/tests/harness/batch02_support.py` | `make_runtime` 增加 `artifact_store` 参数透传 |

> 工作区存在其他人/并发的未提交修改（C2/C3）：`contracts/{__init__,child_run,context,events,execution,models}.py`、`contracts/compaction.py`、大量既有测试与新增 C2/C3 测试文件等，不属 C1 交付；本阶段未回滚、未重排、未全局格式化。

## 3. 关键设计决策

1. **D1-A：只在投影会丢信息的场景保留原文。** 成功且未截断的结果继续以 Journal `invocation_results` 为原文来源，不双写；磁盘与延迟在主路径不变。
2. **Artifact 是派生存储，不是 Journal 事实。** 不参与 Run 状态转换、不产生新 `EventType`、不进入 Checkpoint、不改变 Journal CAS；删除 Artifact 不会让已提交 Journal 事实失效。
3. **`run_id` 逻辑关联、不建外键。** 捕获可能发生在 Journal commit 之前（Run 行尚不存在）；用 Journal 打开时孤儿清理（`created_at` 早于保留期且 run 不存在）+ Session 删除 best-effort purge + 单 Run 配额回收。
4. **写失败明确报告。** 捕获失败回填 `artifact_error`（`artifact_too_large`/`artifact_run_quota_exceeded`/`artifact_store_failed`），禁止把"未保留"伪装成"已保留"。
5. **Observation 承载模型可见提示。** `Observation.content` 增加 `artifact`/`artifact_error` 字段；公开 Event/SSE/Trace 仍不含 output/预览（`EventProjector.tool_finished` 未改）。`observation_digest` 覆盖新字段，回放幂等。
6. **读取授权模型。** 两个新能力都是 `READ` + `session:read`；Run/Session/tenant/principal 一律来自服务端可信 `ExecutionContext`，模型参数只有 `invocation_id`/`entry_ref`/`offset`/`limit`。服务端依次：`session:read` scope → `_require_session`（owner/tenant）→ `_require_delegated_read`/委托复验 → `admission.owner_for_run` 校验目标 Run 与当前 Session/owner/tenant 一致。读取只做 `load_invocation/load_result` + Artifact load，不重放工具、不写状态、不返回内部路径。
7. **原文以切片返回、结果保持 untrusted_data。** `expand`/`tool_result.read` 每次 ≤4000 字符并带 `next_offset`；`session.conversation.search` 保持 600 字符有界片段不变。
8. **失效语义。** Session 删除后 Transcript 快照与 Artifact 引用均不可读（删除后 owner 校验失败，且 best-effort purge）；`invalidate_source` 后 Transcript 快照过滤条目 → `expand` not-found，旧引用不可读。
9. **C1.1 解耦。** `_execute`/`_resume` 先幂等写 assistant 终态回复，再 best-effort 保存摘要：失败记录到有界 `summary_persistence_failures`（≤64）并 `logger.warning`，不吞异常链（保留 error 类型）；engine 的 `context_summary_persistence_missing` fail-closed 保留为最后防线。
10. **最小增量。** 复用 Existing Journal Port/Executor/Registry/SQLite schema/CAS；未新建第二套工具框架或 Runtime；敏感键沿用 `strip_sensitive_payload_fields`。

## 4. 契约变更（供 Lead 合并 `CONTRACTS.md`/`ARCHITECTURE.md` 的精确文本）

> 以下文本为实现后的准确描述，可直接合并；行号不写死，避免再次漂移。

### 4.1 `CONTRACTS.md` §2.1 / 附录 A.2（ToolResult 与载荷上限）

```text
- ToolResult 增加可选的原文 Artifact 引用（Context Compression C1）：
  artifact_ref（"artifact:sha256:<64 hex>"）、artifact_bytes、artifact_preview（已按
  Observation 规则剥离敏感键，≤512 字符）、artifact_error（安全机器码）。
  带 artifact_ref 必须同时带 artifact_bytes 与 artifact_preview；捕获失败必须带
  artifact_error；artifact_ref 与 artifact_error 互斥。非成功结果不得携带 output 的
  既有约束不变。
- 原文 Artifact（W9 C1）上限：单对象 MAX_TOOL_ARTIFACT_BYTES=1_048_576 字节，
  单 Run 累计 MAX_RUN_ARTIFACT_BYTES=8_388_608 字节；超出时只返回
  artifact_error=artifact_too_large|artifact_run_quota_exceeded，禁止保存截断后的
  "假原文"。读取分页大小 MAX_ARTIFACT_READ_CHARS=4_000 字符。
```

### 4.2 `CONTRACTS.md` §7.12（W9 原文保留与按引用回读）

```text
#### 7.12.x ToolResult 原文保留与按引用回读（Context Compression C1）

- 原文保留范围（D1-A）：仅当投影会丢失信息时保留——output 超过 Capability 的
  output_bounds、output_schema 校验失败、Adapter 截断/超限（如 MCP result_too_large）、
  非 READ 工具的失败诊断、写工具回执、明确不可重放的外部查询结果。成功且未截断的
  结果继续由 Journal invocation_results 承担，不双写。
- 模型可见提示只走 Observation.content：artifact={ref,bytes,preview,
  read_with:"tool_result.read"} 或 artifact_error；公开 Event/SSE/Trace/Eval 不含
  原文与预览。observation_digest 覆盖该内容，回放幂等。
- 只读能力 tool_result.read(invocation_id, offset, limit)：
  * 绑定服务端可信 ExecutionContext；参数中不得出现 tenant/principal/session/run 归属。
  * 要求 session:read scope、Session owner/tenant 匹配、当前委托仍有效
    （DelegationVerifier.is_current）、目标 Run 的 run_owners 与当前 Session/owner/tenant
    一致、来源未删除/撤销。
  * 只读 Journal（load_invocation/load_result）与 Artifact Port；不重放工具、不写状态、
    不返回内部存储路径；每次 ≤4_000 字符；返回 text、source=artifact|journal、
    content_digest、next_offset；结果仍视为 untrusted_data；日志/事件只记录引用与长度。
- 只读能力 session.conversation.expand(entry_ref, offset, limit)：授权与 search 一致
  （owner/tenant/委托/撤销）；返回原文切片、source_version、content_digest、next_offset；
  search 仍返回 ≤600 字符片段。
- 失效：Session 删除后 Transcript 与 Artifact 引用均不可读；invalidate_source 后旧引用
  不可读。Artifact 是派生存储，不参与 Run 状态转换、不产生新 EventType、不进入
  Checkpoint，删除不影响已提交 Journal 事实。
```

### 4.3 `CONTRACTS.md` §8.5（Journal-first、授权与撤销的先行边界）

```text
- ToolResult 原文 Artifact 与按引用回读属于衍生只读存储：写入不改变 Run 权威状态；
  读取仅依赖已提交 Journal 与 Artifact Port，必须由可信 ExecutionContext 派生授权，
  模型参数不能授予身份或资源范围；读取失败统一按 not-found/授权失败处理，不泄露
  内部存储位置；原文/预览不得进入默认 SSE/Event/Trace/log/Eval 输出。
```

### 4.4 `CONTRACTS.md` 附录 A.4（状态、事件与 Journal）

```text
- Journal schema v15 新增 tool_result_artifacts 表（artifact_ref PK、run_id、
  invocation_id、tenant_id、principal_id、capture_reason、media_type、byte_size、
  sha256、preview、content、created_at；索引 run_id 与 (tenant_id,principal_id)）。
  run_id 为逻辑关联、不建外键（捕获可能早于 Journal commit）；相同 artifact_ref
  幂等写入；Journal 打开时清理超过保留期且 Run 不存在的孤儿；Session 删除时
  best-effort purge 归属 Run 的 Artifact；单 Run 配额 8 MiB。
```

### 4.5 `ARCHITECTURE.md`（模块所有权与信任边界）

```text
- ToolResult 原文 Artifact（派生存储）由 Adapter 层实现（SQLiteRunJournal 实现
  ToolResultArtifactPort），Core 只依赖 Port 与纯契约，不导入 adapters。Artifact
  不得成为 Run 权威事实来源，不得参与状态机/CAS/Checkpoint；读取必须经服务端可信
  ExecutionContext 授权，原文/预览不得进入公开事件、SSE、Trace、日志与 Eval。
```

## 5. 数据迁移影响

- **schema 版本**：`harness_adapters/state/schema.py` 的 `SCHEMA_VERSION` 由 14 升为 15；新增 `SCHEMA_V15`：
  - `CREATE TABLE tool_result_artifacts(...)`（见 §4.4）；
  - `CREATE INDEX tool_result_artifacts_run ON tool_result_artifacts(run_id)`；
  - `CREATE INDEX tool_result_artifacts_owner ON tool_result_artifacts(tenant_id, principal_id)`。
- **迁移方式**：`migrations.py` 增加 `if version == 14` 块：`BEGIN IMMEDIATE` → 执行 `SCHEMA_V15` → `PRAGMA user_version = 15` → commit（异常 rollback）。旧库（v14 及更早）打开时自动升级；新库一次建到 v15。
- **不回填**：旧 `invocation_results` 无 Artifact 引用，`tool_result.read` 回退为 Journal 投影文本（`source=journal`），不伪造原文；迁移不需要扫描/重写历史结果。
- **兼容性**：`ToolResult.to_dict/from_dict` 新字段可选且未知字段仍拒绝；旧 v1 Observation 记录不受影响；`InMemoryRunJournal` 行为不变（Artifact 由独立 Port/Fake 提供）。
- **保留/清理**：`SQLiteRunJournal.__init__` 在 schema 迁移后执行孤儿清理（`created_at < now-24h` 且 `run_id` 不在 `runs`）；`SessionService.delete_session` 在 Transcript 删除后 best-effort `purge_session`；`purge_run` 可用但不接入 Run 删除路径（避免 Run 生命周期的隐式耦合）。
- **与 C3 的 schema 协调**：C3 不修改 `sqlite.py`/`schema.py`（Lead 已确认）；本次迁移只加表加索引，不改既有表结构。

## 6. 测试命令与真实结果

所有 Python 命令均在 `backend/` 下使用 `uv run --locked`，且每条命令前置：

```powershell
$env:UV_CACHE_DIR = 'backend/.artifacts/uv-cache'
$t = Join-Path (Get-Location) ('.artifacts\t-' + [guid]::NewGuid().ToString('N').Substring(0,8))
New-Item -ItemType Directory -Force $t | Out-Null
$env:TEMP = $t; $env:TMP = $t
cd backend
```

（沙盒下 Python 3.13 `os.mkdir(mode=0o700)` DACL 问题由 Lead 在 `backend/.venv/Lib/site-packages/sitecustomize.py` 加本地 workaround，非交付物。）

| # | 命令（摘要） | 真实结果 | 退出码 |
| --- | --- | --- | --- |
| 1 | `python -m pytest tests/harness/contracts/test_core_v2_tool_result_artifacts.py tests/harness/security/test_core_v2_tool_result_artifacts.py tests/harness/security/test_core_v2_session_expand.py tests/harness/security/test_core_v2_summary_persistence.py -q` | `13 passed, 1 warning` | 0 |
| 2 | 同上 4 文件 + `tests/harness/security/test_core_v2_conversation_search.py` | `17 passed` | 0 |
| 3 | 4 C1 文件 + `tests/harness/security/test_core_v2_conversation_search.py` + `tests/harness/acceptance/test_core_v2_autocompact.py` | `26 passed, 1 warning` | 0 |
| 4 | 回归 8 文件：`acceptance/test_core_v2_autocompact.py`、`integration/test_batch05_checkpoint_journal.py`、`contracts/test_core_v2_observation.py`、`security/test_core_v2_observation_privacy.py`、`contracts/test_batch04_journal.py`、`acceptance/test_batch03_sessions.py`、`architecture/test_core_v2_loop_dependencies.py`、`security/test_core_v2_conversation_search.py` | `33 passed, 1 warning` | 0 |
| 5 | `python -m ruff check <16 个 C1 源文件 + 5 个 C1 测试文件>` | `All checks passed!` | 0 |
| 6 | `python -m mypy <16 个 C1 源文件>` | `Success: no issues found in 16 source files` | 0 |
| 7 | `python -m pytest tests/harness/contracts/test_tool_composition.py tests/backend/integration/test_browser_agent_byok.py -q` | `7 failed, 23 passed`（全部失败见 §7 NOT VERIFIED） | 1 |

> `PytestCacheWarning: could not create cache path ...\.pytest_cache\...`（WinError 5）为沙盒缓存目录权限警告，不影响结果。

## 7. 验收清单与证据

| 验收项 | 结果 | 证据 |
| --- | --- | --- |
| 100K 字符结果保留并按策略回读 | **PASS** | `security/test_core_v2_tool_result_artifacts.py::test_oversized_result_is_retained_as_artifact_and_paged_back_authorized`：`output_bounds=1024` 的 Capability 返回 100_000 字符 → Executor 捕获 Artifact，`tool_result.read` 以 ≤4000 字符分页拼回完整 `stored.content` 且 `content_digest` 一致 |
| 第 237 条搜索结果经授权引用找回 | **PASS** | `security/test_core_v2_session_expand.py::test_search_result_ref_can_be_expanded_to_full_original_text`：250 条历史中 `history-237`（长文）经 `search_transcript_context` 只返回短片段，再用 `session.conversation.expand` 逐页拼回完整原文（>600 字符） |
| 不可重放工具结果无需重跑即可读 | **PASS** | `security/test_core_v2_tool_result_artifacts.py::test_journal_result_read_returns_payload_without_rerunning_tool`：每次调用返回不同值的读工具，读取后 `invocations == 1`（未重放）；`test_write_receipt_text_can_be_reconstructed_without_side_effects` 以单元级 `_journal_result_text` 验证写回执文本重建且不触发 executor |
| 写工具回执回读无二次副作用 | **PASS（单元级）** | 同上 `test_write_receipt_text_can_be_reconstructed_without_side_effects`：文本来自已持久化 `ToolResult`，读取路径无 executor 引用；真实 Runtime 的写工具审批路径未在 C1 测试中触发（见 NOT RUN） |
| 跨用户/租户/越权 Run 拒绝 | **PASS** | `security/test_core_v2_tool_result_artifacts.py` 覆盖跨 tenant/principal/Session 的 `tool_result.read` 拒绝（`SessionAccessDenied`/not-found 且不泄露内容）；`contracts/test_core_v2_tool_result_artifacts.py::test_sqlite_artifact_store_is_owner_scoped_idempotent_and_bounded` 覆盖 Artifact 存储 owner 过滤 |
| Session 原文按引用展开 | **PASS** | `security/test_core_v2_session_expand.py::test_session_expand_returns_authorized_raw_slices_with_provenance`：offset/limit 精确切片、`source_version`/`content_digest`/`next_offset`/role 正确；`limit>4000`/`offset<0` 拒绝；额外参数 → `invalid_arguments` |
| 来源删除后旧引用不可读 | **PASS** | 删除 Session 后 `purge_session` → `store.load` 返回 `None` 且 `read` 拒绝；`security/test_core_v2_session_expand.py::test_expand_after_source_invalidation_is_unreadable`：`invalidate_source` 后 `expand` 返回 `None`，Adapter 返回 `source_not_found` |
| 原 ToolResult/Observation/Journal 回放不回归 | **PASS** | 回归 8 文件 `33 passed`（含 `test_batch05_checkpoint_journal`、`test_core_v2_observation`、`test_core_v2_observation_privacy`、`test_batch04_journal`、`test_core_v2_autocompact`、`test_batch03_sessions`、`test_core_v2_loop_dependencies`） |
| Summary 保存失败不丢最终回复 | **PASS** | `security/test_core_v2_summary_persistence.py::test_summary_save_failure_keeps_final_reply_and_is_diagnosable`：注入 `save_summary` 抛 `RuntimeError` → Run succeeded、assistant 条目已唯一落盘且等于 `final_answer`、`summary_persistence_failures[(session_id, version)] == "RuntimeError"`、Journal `load_final_answer` 一致；恢复后重试成功且失败表清空 |

### 明确 NOT RUN / NOT VERIFIED

1. **`scripts/check.py --batch ...` 全量门禁：NOT RUN。** 原因：`engine.py`/`composition.py` 由 Lead 并发修改，`browser_agent.py` 窗口接线属 C3；按任务书由 Lead 在最终门禁统一执行。
2. **生产 `browser_agent` HTTP/BYOK 端到端：NOT VERIFIED。** `tests/backend/integration/test_browser_agent_byok.py` 7 个测试失败，错误均为 `ValueError: reserved_output_tokens must leave input capacity`（`src/harness_core/context/builder.py:182`）。该行属 Lead 的 C3 窗口能力接线，C1 未触碰；同一命令中 `tests/harness/contracts/test_tool_composition.py` 通过。C1 能力注册已做 import smoke：`BROWSER_AGENT_CAPABILITIES` 含 `tool_result.read`、`session.conversation.expand`（8 个）。
3. **Runtime 级写工具审批路径回读：NOT RUN。** 非 READ 工具必须走审批流（`ToolPolicy`），C1 测试按单元级验证写回执文本重建；未引入审批框架。
4. **前端原文查看器/展示：NOT RUN。** 不属本阶段（前端不归 C1）。
5. **真实 MCP 服务器端到端 32KB 截断捕获：NOT VERIFIED。** 仅通过 `MCPProviderError(payload=...)` 与 `store_artifact` 单元路径覆盖，未连接真实 MCP Server。

## 8. 兼容性与风险

1. **存储增长有界**：单对象 1 MiB、单 Run 8 MiB、孤儿 24h 清理、Session 删除 purge；正常小结果不双写，主路径零额外写。
2. **Artifact 缺失降级**：过期/被清理后 `tool_result.read` 返回 `artifact_unavailable`（Adapter `not_found`），不伪造原文；此时 Journal 投影文本仍可读（若结果本身 ≤262144 且成功）。
3. **Observation digest 变化**：仅对带 Artifact 字段的结果，`observation_digest` 覆盖新增 `artifact` 内容；同一实现路径回放一致。旧 v1 Observation 记录不受影响；v2 结果若历史上有持久化 Observation，需注意 digest 会与旧记录不同（当前系统 Observation 不持久化为独立事实，风险低）。
4. **paging 截断非原文**：`expand`/`tool_result.read` 返回切片，调用方必须用 `next_offset`；不承诺单次返回全文。
5. **配额拒绝是显式失败**：超过单 Run 配额时只带 `artifact_run_quota_exceeded`，不悄悄丢弃或截断。
6. **能力默认关闭**：两个新能力只在 `browser_agent` 的 grants 与 `harness_host` 的 MCP/business 组合中被显式注册；其它 Profile 需自行加入 `capability_allowlist`。
7. **并发改动**：`engine.py` 与 `context/builder.py` 属 Lead/C3；C1 未编辑。期间 `engine.py` 短暂出现语法错误/事件序列失败，Lead 已修复，C1 最终回归在其修复后通过。

## 9. 需 Lead 处理事项

1. 将 §4 契约增量合并进 `CONTRACTS.md`（§2.1、§7.12、§8.5、附录 A.2/A.4）与 `ARCHITECTURE.md`（模块所有权/信任边界）。
2. `harness_host/composition.py` 已由 Lead 落盘 `ToolExecutor(..., artifact_store=journal)` 与 `SessionService(..., artifacts=journal)`；C1 侧无需再改。
3. 最终门禁：运行 `scripts/check.py`（含 Ruff/mypy/架构测试）并确认 schema v15 迁移在门禁的临时库上可用（C1 已加迁移测试 `test_schema_v14_database_migrates_to_v15_without_backfill`）。
4. `browser_agent.py` 的 C3 窗口接线完成后，重跑 `tests/backend/integration/test_browser_agent_byok.py`；该文件 7 个失败与 C1 无关但需在最终报告中归因。
5. 若需要对外暴露 `tool_result.read`/`session.conversation.expand` 的 HTTP/SSE 视图，属后续阶段（C1 只交付模型可见工具能力与服务层 API）。

## 10. 阶段结论

C1 的六项能力均按 ADR-0025 落地：摘要保存与最终回复解耦（先回复后摘要、失败可诊断不丢回复）；ToolResult 原文仅在投影会丢失信息的场景以派生 Artifact 保留（1 MiB/对象、8 MiB/Run、显式错误码、Journal 引用 + 孤儿清理）；模型通过 Observation 看到稳定预览与回读提示；Session 原文与工具结果均可在可信 `ExecutionContext` 下按引用分页回读，且不重放工具、不改状态、不泄露内部路径；Session 删除/来源撤销后旧引用不可读。定向测试 26 passed、回归 8 文件 33 passed、Ruff/mypy 全绿（真实输出与退出码见 §6）。未运行项已在 §7 明确标注；契约文本增量与全量门禁待 Lead 合并/执行。
