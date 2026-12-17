# Context Compression C2：Compaction 生命周期事件与前端展示

- **日期**：2026-11-23
- **状态**：契约 / Projector / 前端消费完成；`engine.py` 埋点已由 Lead 落盘并通过 C4/C5 验收（4 passed，见第 9 节）；仅真实浏览器/进程级 SSE 重连 NOT RUN
- **负责人**：c2-observe（shared task-2；task-6：C2 前端重连去重补测 + 本文 engine 集成章节）
- **依据**：[Context Compression 架构审计](./context-compression-architecture-audit.md)（C2、§6.2 安全字段、§6.3 展示语义、D2/D3）、[ARCHITECTURE.md](../../ARCHITECTURE.md)、[CONTRACTS.md](../../CONTRACTS.md) §1.6 / §7.12 / §8.6 / 附录 A.2–A.4、[ADR-0026](../adr/ADR-0026-compaction-operation-lifecycle-and-events.md)
- **边界**：未修改 `backend/src/harness_core/runtime/engine.py`、`CONTRACTS.md`、`ARCHITECTURE.md`（Lead 独占）；契约增量以本文第 3 节精确文本提交。

## 1. 实施目标

审计 C2 的缺口：压缩只有 `model.*` 事件和 `compaction_count`，前端只能把摘要调用显示成普通模型行，刷新后也没有可恢复的压缩状态。本轮在**不新增 Journal 表、不新增通知通道、不新增事件总线**的前提下：

1. 定义 Compaction Operation 的稳定标识 `operation_id`（可重算、无映射表、重放幂等）。
2. 新增 4 类 durable 事件 `context.compaction.started/progress/completed/failed`，并给出**载荷白名单**；事件只是既有 Journal 事实的安全投影。
3. 复用 `EventEnvelope` / `EventProjector` / `JournalCommit` / SSE `run.event` / 前端 `activityTimeline` 现有管线。
4. 前端按后端事实展示「正在生成上下文摘要 / 上下文压缩完成 · 128K → 47K / 上下文压缩失败」，并按 `event_id`/`operation_id` 去重、重放与收尾，不出现永久 Loading。
5. 确定性（extractive）压缩由 Lead 裁决**只发 durable `completed`**：同步短操作，避免前端闪烁，同时保留 durable 完成记录。

## 2. 修改文件

| 文件 | 类型 | 说明 |
| --- | --- | --- |
| `docs/adr/ADR-0026-compaction-operation-lifecycle-and-events.md` | 新增（60 行） | operation 身份、阶段状态机、事件白名单、durable 语义、前端消费、non-goals |
| `backend/src/harness_core/contracts/compaction.py` | 新增（320 行） | `CompactionStrategy` / `CompactionPhase` / `CompactionOperation` / `compaction_operation_id()` / 4 个 payload builder / `validate_compaction_payload()` |
| `backend/src/harness_core/contracts/events.py` | 修改（240 行；128–131 行新增） | `EventType` 增加 `CONTEXT_COMPACTION_STARTED/PROGRESS/COMPLETED/FAILED`；`EventEnvelope` 结构不变 |
| `backend/src/harness_core/contracts/__init__.py` | 修改（270 行） | 导出 compaction 公共名；**未**注册进 `CONTRACT_TYPES`（见 4.5） |
| `backend/src/harness_core/events/projector.py` | 修改（697 行；343–480 行新增） | `context_compaction_started/progress/completed/failed`，全部 durable，payload_type `ContextCompactionStarted/Progress/Completed/Failed` |
| `backend/tests/harness/contracts/test_context_compaction_events.py` | 新增（482 行） | operation 身份/往返、payload 白名单与非法形状、Projector 投影、Journal 提交/回放/去重、SSE 重连 fake 流回放 |
| `backend/tests/harness/security/test_context_compaction_privacy.py` | 新增（159 行） | 隐私 canary、`SensitivePayloadError` 防线、序列化文本不含正文/refs |
| `frontend/src/lib/activityTimeline.ts` | 修改（650 行） | `kind/family="compaction"`、4 类事件映射、`formatTokenCount`、merge/hasDetail/detailLines/processStateLabel |
| `frontend/src/components/chat/ActivityItem.tsx` | 修改（236 行） | compaction 行使用 `Layers` 图标 |
| `frontend/src/lib/activityTimeline.test.ts` | 修改（412 行；task-6 追加 5 个重连/去重用例） | 17 个单测 |
| `frontend/src/components/chat/ActivityTimeline.test.tsx` | 修改（234 行；task-6 追加 2 个重放渲染用例） | 7 个组件测试 |
| `docs/reports/context-compression-C2.md` | 修改 | task-6 增补第 9 节 engine 集成证据，并更新最终测试/验证结果 |
| `frontend/src/components/chat/ActivityTimeline.tsx` | **未修改** | 现有行/汇总逻辑直接消费新 kind |

`engine.py` 的 `model.started.compaction_count`（埋点落盘后位于 `engine.py:5264` 附近）保持原样，不与新事件重复表达同一信息；`engine.py` 的完整埋点位置见第 5、9 节。

## 3. 契约变更（精确文本，供 Lead 合并 CONTRACTS.md）

### 3.1 §1.6 增补：Compaction 生命周期事件

```markdown
### 1.6 补充（C2）：Compaction 生命周期事件

- 新增 durable 事件类型：`context.compaction.started`、`context.compaction.progress`、
  `context.compaction.completed`、`context.compaction.failed`。它们与其它 durable 事件一样由
  已提交的 Loop/Journal 事实产生，进入同一 Run 的 durable sequence 与 `JournalCommit`；
  不新增 Journal 表、不新增通知通道、不新增事件总线。
- 事件 payload 只允许以下白名单键：`operation_id`、`strategy`、`phase`、`ordinal`、
  `summary_version`、`estimated_tokens_before`、`estimated_tokens_after`、`entry_count`、
  `duration_ms`、`error_code`、`model_call_id`。
- 禁止放入事件：摘要正文、summary prompt、transcript 原文、`entry_refs` 明文或完整
  `SourceRef` 集合、tool 原文、provider payload/reasoning、usage 明细、任何 secret。
  数值必须来自后端事实（`ContextSnapshot.estimated_input_tokens`、token estimator 或
  provider `usage`/`latency_ms`）；未知时省略字段，禁止用 0 或伪造百分比冒充未知。
- `operation_id` 是稳定身份：`cmp:{run_id}:{strategy}:{trigger_ref}`。`trigger_ref` 是触发该
  操作的已提交事实 id：LLM 摘要用 `ContextSummaryRequestedCommitted.fact_id`，确定性截断用
  触发压缩的 `model_call_id`。`ordinal` 只用于同 Run 内展示排序，不参与身份；重放或重复投影
  同一触发不得产生新的 `operation_id`。
- 状态机：`started(phase=preparing)` → `progress(phase=summarizing)`（LLM 摘要仅在开始模型
  调用时发一次）→ `completed` | `failed`；`started` 可直接到终态。终态之后不再接受非终态事件。
  确定性截断是同步短操作，只发 `completed`（不发 started/progress），前端据此避免闪烁；
  durable 完成记录仍保留。
```

### 3.2 §7.12 增补：Compaction 可观测性与安全投影

```markdown
### 7.12 补充（C2）：Compaction 可观测性与安全投影

- Runtime 在既有事实提交点投影 `context.compaction.*`：摘要请求事实提交时发 `started`
  （`entry_count=len(entry_refs)`，operation 缓存在 Runtime session）；摘要模型调用开始事实
  提交时发一次 `progress`（`phase=summarizing`、`model_call_id`、
  `estimated_tokens_before=summary snapshot.estimated_input_tokens`）；完成/失败事实提交时发
  `completed`/`failed`。确定性截断在构造快照后、与 `model.started` 同一次提交发 `completed`。
- `completed.estimated_tokens_before/after` 使用现有事实估算：LLM 摘要的 before 为请求快照
  `estimated_input_tokens`，after 为 `estimate_text_tokens(summary_text)`；确定性截断的 before 为
  快照构建评估事实 `build_metadata["budget_assessment"].untrimmed_input_tokens`（该事实缺失时
  省略），after 为 `snapshot.estimated_input_tokens`，`entry_count` 为
  `len(snapshot.truncation_actions)`。`duration_ms` 使用 provider `latency_ms` 或 Runtime
  monotonic/Snapshot 构建计时；未知时省略。
- `failed.error_code` 只使用现有安全错误码（如 `context_summary_failed`、
  `invalid_context_summary`、`context_summary_capacity_exceeded`、`budget_exhausted`、
  `cancelled`、`deadline`、`run_interrupted`），不得包含 provider 错误文本。
- 事件只是既有事实的安全投影，不改变摘要事实、预算结算与 Run 状态机；恢复场景下若摘要事实
  已开始但结果未知，仍按 §7.12 现有规则受控失败，不依据事件重试。
```

### 3.3 附录 A.4 增补：Compaction 事件与 Journal

```markdown
### A.4 补充（C2）：Compaction 事件与 Journal

- `context.compaction.*` 全部为 durable fact 事件，必须经 `JournalCommit` 提交并与
  `RunState.last_durable_sequence` 对齐；同一 `event_id` 在单次提交内或跨提交重复提交必须被拒绝。
- `CompactionOperation`（`contracts/compaction.py`）是 Runtime 投影 DTO，**不**注册进
  `CONTRACT_TYPES` / `vertical_slice.json`；跨语言 fixture 契约暂不扩展（见 ADR-0026）。
```

### 3.4 实际代码签名

```python
# backend/src/harness_core/contracts/events.py
class EventType(StrEnum):
    ...
    CONTEXT_COMPACTION_STARTED = "context.compaction.started"
    CONTEXT_COMPACTION_PROGRESS = "context.compaction.progress"
    CONTEXT_COMPACTION_COMPLETED = "context.compaction.completed"
    CONTEXT_COMPACTION_FAILED = "context.compaction.failed"

# backend/src/harness_core/contracts/compaction.py
class CompactionStrategy(StrEnum):
    EXTRACTIVE = "extractive-v1"
    LLM_SUMMARY = "llm-summary-v1"

class CompactionPhase(StrEnum):
    PREPARING = "preparing"
    SUMMARIZING = "summarizing"

def compaction_operation_id(
    *, run_id: str, strategy: CompactionStrategy, trigger_ref: str
) -> str:  # f"cmp:{run_id}:{strategy.value}:{trigger_ref}"

@dataclass(frozen=True, slots=True, kw_only=True)
class CompactionOperation:
    operation_id: str
    run_id: str
    strategy: CompactionStrategy
    ordinal: int  # >= 1，仅展示排序
    trigger_ref: str
    summary_version: int | None = None  # llm-summary-v1 必填
    schema_version: str = CURRENT_SCHEMA_VERSION

def compaction_started_payload(operation, *, estimated_tokens_before=None, entry_count=None) -> dict
def compaction_progress_payload(operation, *, model_call_id=None,
    estimated_tokens_before=None, entry_count=None) -> dict  # phase 固定 summarizing
def compaction_completed_payload(operation, *, estimated_tokens_before=None,
    estimated_tokens_after=None, duration_ms=None, entry_count=None,
    model_call_id=None, summary_version=None) -> dict
def compaction_failed_payload(operation, *, error_code: str, duration_ms=None,
    entry_count=None, model_call_id=None) -> dict
def validate_compaction_payload(event_type: EventType | str, payload: Mapping[str, Any]) -> None

# backend/src/harness_core/events/projector.py（均 durable，run_id 取自 operation.run_id）
def context_compaction_started(*, event_id, operation: CompactionOperation, sequence: int,
    occurred_at: str, estimated_tokens_before=None, entry_count=None,
    step_id=None, model_call_id=None, correlation_id=None) -> EventEnvelope
def context_compaction_progress(*, event_id, operation, sequence, occurred_at,
    model_call_id: str, estimated_tokens_before=None, entry_count=None,
    step_id=None, correlation_id=None) -> EventEnvelope
def context_compaction_completed(*, event_id, operation, sequence, occurred_at,
    estimated_tokens_before=None, estimated_tokens_after=None, duration_ms=None,
    entry_count=None, step_id=None, model_call_id=None, correlation_id=None) -> EventEnvelope
def context_compaction_failed(*, event_id, operation, sequence, occurred_at,
    error_code: str, duration_ms=None, entry_count=None,
    step_id=None, model_call_id=None, correlation_id=None) -> EventEnvelope
```

## 4. 关键决策

1. **Operation 身份 = `cmp:{run_id}:{strategy}:{trigger_ref}`，不是新的持久化实体**。`trigger_ref` 取已提交事实 id，重放可重算；`ordinal` 只排序。无需映射表，恢复时可直接从 Journal 事实重建。见 ADR-0026 决策 1。
2. **四事件状态机**：`started(preparing) → progress(summarizing) → completed|failed`；`started` 可直达终态；终态不可逆；同一 Run 至多一个非终态 operation。见 ADR-0026 决策 2。
3. **全部 durable，`progress` 也 durable**：`progress` 与 `ContextSummaryStartedCommitted` 同一 commit，页面刷新后重放能恢复「正在生成上下文摘要」；事件不是压缩结果事实（摘要持久化仍由 `save_summary` 与 Journal 事实负责）。见 ADR-0026 决策 3。
4. **白名单强约束**：`validate_compaction_payload()` 对 11 个允许键做 `reject_unknown_fields`，再对必需字段/枚举/非负整数做类型校验；Projector 四个方法内部都先校验再 `EventEnvelope`（`EventEnvelope` 的敏感键与 32 KiB 上限是第二道防线）。审计 §6.2 里的 `usage` 字段**故意不加入**：摘要模型调用的 usage 已在 `model.completed` 事件中，复制会造成两套计量不一致。
5. **不注册 `CONTRACT_TYPES`**（Lead 裁决）：`test_batch01_contracts.py:133-134` 断言 fixture 键集合等于 `CONTRACT_TYPES`，`CompactionOperation` 属于运行时 DTO，不碰共享 `vertical_slice.json`。
6. **extractive 只发 `completed`**（Lead 裁决）：同步截断与模型调用同一提交周期，started 行只能闪烁；durable completed 保留 `operation_id/strategy/estimated_tokens_after/entry_count`。前端另有显式分支：即使收到 extractive `started` 也返回 `null`（防御旧事件/未来回退）。
7. **前端防闪烁不靠定时器**：完全由事件语义驱动；`activity-compaction-{operation_id}` 稳定行 id + `mergeActivity` 的 settled-wins 保证重放/重复投递不翻状态。
8. **数值只来自事实**：无 before 估算时 `completed` 只显示「上下文压缩完成」不带区间；详情行按存在字段显示「压缩前/压缩后/条目/耗时/错误/状态」。

## 5. Lead engine 埋点清单（已落盘）

> 本节是 mid-term 交付给 Lead 的原始清单，Lead 已按此落盘（验收见第 9 节）；方法名优先，行号以落盘后代码为准。
> 所有事件都先 `_stamp(session)` 取 `sequence/occurred_at`，再随事实提交进同一 `JournalCommit`
> （`JournalCommit` 要求 sequence 严格递增且 `new_state.last_durable_sequence == 最后一个事件 sequence`；
> 多个事件同一次提交时按 sequence 升序放入 `events` 元组）。实际实现中 `event_id` 直接复用
> `_stamp()` 生成的 `_ids("evt")`（非确定性）；因为事件与事实同一次原子提交、未提交事件不会持久化，
> 恢复时不会重复投递，`Journal` 的重复 `event_id` 检查仍是最终防线（见第 10 节风险 4）。

| # | 调用点（方法 / 当前行） | 事件 | operation 来源 | payload 建议 |
| --- | --- | --- | --- | --- |
| 1 | `_accept_summary_request`（4033–4051），构造 `ContextSummaryRequestedCommitted` 时 | `context.compaction.started` | `fact_id = self._ids("fact")`；`operation = CompactionOperation(operation_id=compaction_operation_id(run_id=..., strategy=LLM_SUMMARY, trigger_ref=fact_id), run_id=..., strategy=LLM_SUMMARY, ordinal=self._next_compaction_ordinal(session), trigger_ref=fact_id, summary_version=request.summary_version)`；建议把 operation 存到 session（如 `session.summary_operation`）供后续事件复用 | `estimated_tokens_before/entry_count` 此时无事实 → 省略。`event_id=f"compaction-started-{fact_id}"`；`step_id=None`。把事件放进 `_accept_stream_loop_fact(..., events=(started,))` |
| 2 | `_summarize_context`（4075–4341），`ContextSummaryStartedCommitted` 提交处（4173–4183） | `context.compaction.progress` | 复用第 1 步的 operation（或从 `ContextSummaryRequestedCommitted.fact_id` 重建） | `phase=summarizing`、`model_call_id=model_call_id`、`estimated_tokens_before=snapshot.estimated_input_tokens`（有事实，可选）。`event_id=f"compaction-progress-{model_call_id}"`；放进该事实的 `events=(progress,)`（Lead 裁决：只发一次，不做高频 progress） |
| 3 | `_summarize_context` 成功分支（4279–4313），`ContextSummaryCompletedCommitted` 提交处 | `context.compaction.completed` | 复用第 1 步 operation | `estimated_tokens_before=snapshot.estimated_input_tokens`；`estimated_tokens_after=estimate_text_tokens(summary_text)`（`harness_core.context.budget`）；`duration_ms=response.latency_ms`；`entry_count=len(source.entry_refs)`；`model_call_id`；`summary_version=source.summary_version`。先 `_stamp` 再放进 `events=(model_completed, compaction_completed)`；`event_id=f"compaction-completed-{model_call_id}"` |
| 4 | `_accept_summary_failure`（4053–4073）及其所有调用点：4082、4092、4100、4137、4145、4155、4215、中断分支、异常分支、invalid 分支（4272–4276） | `context.compaction.failed` | 复用第 1 步 operation；若失败早于 operation 建立（理论上 `_accept_summary_request` 已提交）按同一 `trigger_ref` 重建 | `error_code` 只用现有安全码：`context_summary_failed`、`invalid_context_summary`、`context_summary_capacity_exceeded`、`budget_exhausted`、`cancelled`、`deadline`、`context_summary_source_unavailable`、`run_interrupted`；已知时带 `model_call_id`、`duration_ms`。`event_id=f"compaction-failed-{operation.operation_id}"`。注意与同次提交里已有事件（如 `model_failed`）按 sequence 升序排列 |
| 5 | `_call_model` 常规模型调用，`_stamp` 后构造 `model.started` 的同一提交（4918–4946；`compaction_count=len(snapshot.truncation_actions)` 在 4932 行） | `context.compaction.completed` | `trigger_ref=model_call_id`；`operation = CompactionOperation(operation_id=compaction_operation_id(run_id=..., strategy=EXTRACTIVE, trigger_ref=model_call_id), ..., strategy=EXTRACTIVE, ordinal=..., trigger_ref=model_call_id)` | 仅当 `snapshot.truncation_actions` 非空时发；`estimated_tokens_after=snapshot.estimated_input_tokens`、`entry_count=len(snapshot.truncation_actions)`；不发 started/progress。先 `_stamp` 该事件，再 `_stamp` 现有 `model.started`，`events=(compaction_completed, started)`；`event_id=f"compaction-completed-{model_call_id}"`。**不**在 `_summarize_context` 的快照路径重复投影 extractive completed（该次压缩已由 LLM summary operation 表达，避免同一周期两行） |
| 6 | W8 Run 恢复路径（Lead 裁决由 Lead 实施） | `context.compaction.failed` | 从 checkpoint/Journal 已提交的 `ContextSummaryRequestedCommitted.fact_id` 重建 operation | `error_code="run_interrupted"`；与 `run.recovering`/`run.interrupted` 同批投影，保证前端不残留 running 行 |

补充约定：

- `ordinal`：Run 内单调计数器（Lead 内存实现）。恢复时 ordinal 可从已重放事件的最大值 +1 重新开始；因为它不参与 `operation_id`，不影响去重与身份。
- `started/progress` 只用于 LLM summary；确定性截断只发 `completed`。
- 若同一次 `_advance` 里要附带多个新事件，务必按 sequence 升序排列；`EventEnvelope` 已强制 durable 事件 `sequence >= 1`、payload 敏感键/大小校验。
- 恢复场景：如果 `ContextSummaryStartedCommitted` 已提交但模型调用结果未知，仍按 CONTRACTS §7.12 现有规则受控失败并投影 `failed`，不得依据事件重试。

### 5.1 最终实现与原始清单的差异（2026-11-23 落盘）

- `started`：携带 `entry_count=len(request.entry_refs)`；operation 缓存到 `session.active_compaction`；`event_id` 由 `_stamp()` 直接生成（非确定性）。
- `progress`：携带 `estimated_tokens_before=snapshot.estimated_input_tokens`、`entry_count=len(source.entry_refs)`、`step_id`；与 `ContextSummaryStartedCommitted` 同一提交，`model.started` 在下一个 commit。
- `completed`：携带 `estimated_tokens_before=snapshot.estimated_input_tokens`、`estimated_tokens_after=estimate_text_tokens(summary_text)`、`duration_ms=response.latency_ms`、`entry_count=len(source.entry_refs)`；与 `model.completed` 同一次提交，compaction 先 `_stamp`（sequence 在前）。
- 确定性截断 `completed`：仅当 `snapshot.truncation_actions` 非空且 `session.loop.context_recovery_count == 0`；before=`build_metadata["budget_assessment"].untrimmed_input_tokens`（评估事实缺失时省略）、after=`snapshot.estimated_input_tokens`、`duration_ms=Snapshot 构建耗时`、`entry_count=len(truncation_actions)`；与该次 `model.started` 同一次 `_advance`（`events=(*compaction_events, started)`）。
- `failed`：统一由 `_accept_summary_failure` 构造，与调用方事件按 sequence 排序提交；W8 恢复由 `_finish` 的 fail-closed 路径补发 `failed(error_code="run_interrupted")` 并清空 `active_compaction`。
- `ordinal`：`session.compaction_ordinal` 自增；operation 身份仍只由 run+strategy+trigger_ref 决定。
- 非目标未实现：确定性截断的 started/progress、高频 progress、依据事件重试。

## 6. 测试命令与真实结果

环境：Windows + PowerShell；后端每个新进程先设 `UV_CACHE_DIR=backend/.artifacts/uv-cache`，并按 Lead 提供的沙盒 TEMP 流程创建临时目录；前端测试使用下述沙盒 workaround（见 6.2 说明）。

### 6.1 后端

```powershell
$env:UV_CACHE_DIR = 'backend/.artifacts/uv-cache'
$t = Join-Path (Get-Location) ('.artifacts\t-' + [guid]::NewGuid().ToString('N').Substring(0,8))
New-Item -ItemType Directory -Force $t | Out-Null
$env:TEMP = $t; $env:TMP = $t
cd backend
```

| 命令 | 真实结果 | 退出码 |
| --- | --- | --- |
| `uv run --locked python -m pytest tests/harness/contracts/test_context_compaction_events.py tests/harness/security/test_context_compaction_privacy.py -q -p no:cacheprovider` | `16 passed in 0.08s` | 0 |
| `uv run --locked python -m pytest tests/harness/contracts/test_context_compaction_events.py tests/harness/security/test_context_compaction_privacy.py tests/harness/contracts/test_core_v2_journal_facts.py tests/harness/contracts/test_core_v2_context_provenance.py tests/harness/contracts/test_batch04_journal.py -q -p no:cacheprovider` | `32 passed in 0.28s`（journal/事件投影定向回归） | 0 |
| `uv run --locked python -m pytest tests/harness/contracts/test_batch01_contracts.py -q -p no:cacheprovider` | `129 passed, 2 skipped in 0.17s`（`CONTRACT_TYPES` fixture 不变量回归） | 0 |
| `uv run --locked python -m mypy src/harness_core` | `Success: no issues found in 87 source files` | 0 |
| `uv run --locked python -m ruff check <6 个本次改动/新增后端文件>` | `All checks passed!` | 0 |
| `uv run --locked python -m pytest tests/harness/acceptance/test_core_v3_compaction_runtime.py tests/harness/acceptance/test_core_v3_compaction_recovery.py -q -p no:cacheprovider` | `4 passed in 0.19s`（C4/C5 engine 集成验收：同 Run 摘要生效 + 崩溃恢复 fail-closed；task-6 复验） | 0 |

测试覆盖要点：

- **契约/白名单**：operation id 稳定性与作用域、`CompactionOperation` 往返与未知字段拒绝、4 个 builder 只产生白名单键、非法形状（缺字段/错误 phase/ordinal=0/负 token/非法 strategy/failed 缺 error_code）被拒绝。
- **隐私 canary**：摘要正文/transcript/prompt/`entry_refs`/`source_refs`/reasoning/provider payload 作为 payload 键被拒；`EventEnvelope` 对 `reasoning`/`api_key` 等敏感键抛 `SensitivePayloadError`；四个事件 `to_dict()` 经 `json.dumps` 后不含 canary 字符串、payload 键 ⊆ 白名单、大小 ≤ `MAX_EVENT_PAYLOAD_BYTES`；`trigger_ref`/`run_id` 不进入 payload。
- **Journal/幂等**：四个事件可在同一 Run 顺序提交（durable sequence 严格递增）；`EventEnvelope.from_dict()` JSON 往返与原事件相等；重复回放按 `event_id` 去重；跨 commit 重复 `event_id` 抛 `JournalError` 且事件流长度不变；同一 commit 内重复 `event_id` 抛 `ContractValidationError`。
- **SSE 重连（fake 事件流层）**：`test_sse_reconnect_replays_only_missing_durable_events` 模拟页面刷新（`after_sequence=0` 全量回放）与断线重连（只补发 `sequence > after_sequence` 的事件），两次投递按 `event_id` 合并不产生重复行且最终为终态。
- **去重/恢复**：前端单测覆盖「同一事件流回放两次不产生重复行、不把终态翻回 running」「Run 结束/取消/超时后 `settleActivities` 收尾未完成行」「未知事件与 ephemeral 事件返回 null 不崩溃」。
- **回归**：前端单测覆盖既有 `model.*`/`tool.*` 活动快照不变；后端 `test_core_v2_context_provenance.py`/`test_batch04_journal.py` 通过。
- **engine 集成（Lead 落盘，task-6 复验）**：`tests/harness/acceptance/test_core_v3_compaction_{runtime,recovery}.py` 共 4 passed，覆盖同 Run 摘要生效、主动摘要、`completed` 崩溃窗口 resume、`started` 崩溃窗口 fail-closed（`run_interrupted`）；详见第 9 节。

已知环境插曲（非 C2 引起）：一次 pytest collection 失败于并发队友当时正在编辑的 `backend/src/harness_adapters/state/sqlite.py:129` 的 `IndentationError`，20s 后重跑通过；另一次 `mypy src` 全量有 30 个 `otakuneko_*` 历史模块错误（与本次无关），`mypy src/harness_core` 干净；本次仅修复了自己 `compaction.py:from_dict` 的 4 个 typing 错误。

### 6.2 前端

沙盒限制：本沙盒下 `pnpm vitest` 会在 Vite 加载配置时因 `windowsSafeRealPathSync` 调用 `exec("net use")` 触发 `spawn EPERM`，且默认 forks pool 也无法 spawn。可复现的 workaround（仅影响本地沙盒，不是项目配置改动）：

```powershell
$patch = Join-Path $env:TEMP 'vite-realpath-patch.mjs'
@'
import fs from "node:fs";
fs.realpathSync.native = () => {
  throw new Error("EISDIR: illegal operation on a directory, realpath (sandbox)");
};
'@ | Set-Content -Encoding UTF8 $patch
cd frontend
node --import ("file:///" + ($patch -replace '\\','/')) node_modules/vitest/vitest.mjs run --pool=threads `
  src/lib/activityTimeline.test.ts src/components/chat/ActivityTimeline.test.tsx
```

| 命令 | 真实结果 | 退出码 |
| --- | --- | --- |
| 上述 vitest（`--pool=threads`，2 个文件） | `Test Files 2 passed (2)`, `Tests 24 passed (24)`（17 lib + 7 组件；含 task-6 追加的 7 个重连/去重用例），1.88s | 0 |
| `pnpm typecheck`（`tsc --noEmit`） | 无输出（成功） | 0 |
| `pnpm lint`（eslint） | `2 problems (0 errors, 2 warnings)`，均为无关既有文件（`IntegrationsListPage.tsx`/`McpDetailPage.tsx` 的 `<img>` 警告） | 0 |

正常开发机/CI 直接 `cd frontend; pnpm vitest run src/lib/activityTimeline.test.ts src/components/chat/ActivityTimeline.test.tsx` 即可，无需 workaround。

## 7. 前端验证结果

- **jsdom 组件级验证：PASS**。完成行渲染「上下文压缩完成 · 128K → 47K」；运行行渲染「正在生成上下文摘要」；失败行渲染「上下文压缩失败」+ 详情「错误 context_summary_failed」；未知事件流不崩溃、容器为空；既有 model/tool 行无回归；extractive `started` 不产生行（防闪烁），durable completed 仍成行。task-6 补测：整段 durable 事件流重复投递只产生一行（同 `event_id` 去重）、`started → failed` 重放后只剩失败行且无 running 文案、cursor 重连（只投递缺失事件）与全量回放结果收敛。
- **真实浏览器联调：NOT RUN**。原因：Runtime 埋点已由 Lead 落盘（第 9 节），但真实浏览器/进程级 SSE 重连仍需启动后端与现有 dev server，本沙盒不具备该条件（且约束禁止启动/替换 dev server）。可执行步骤：
  1. 启动后端与现有前端 dev server，打开同一会话。
  2. 触发 LLM 摘要（长会话/降低 context limit 使 W9 提议 `SummarizeContext`），观察活动区出现运行行「正在生成上下文摘要」，完成后同一行（同 id）变为「上下文压缩完成 · XK → YK」，展开出现压缩前/后、条目、耗时。
  3. 摘要进行中刷新页面：SSE 从 `after_sequence=0` 重放 durable 事件后，运行行应恢复为「正在生成上下文摘要」；Run 结束后应收尾，不出现永久 Loading。
  4. 普通模型调用触发确定性截断时，只应看到完成行（无 running 闪烁）。
  5. 断网/重连：重复投递的同一 `event_id` 不产生重复行、不翻转终态。

## 8. 通过与未通过项

| 项 | 状态 |
| --- | --- |
| 4 个 `EventType` + 白名单载荷契约 | PASS |
| Projector 四方法（durable、payload_type、envelope 字段） | PASS |
| 隐私 canary / 敏感键防线 / payload 上限 | PASS |
| Journal 顺序提交、回放往返、`event_id` 去重（同 commit / 跨 commit） | PASS |
| `CONTRACT_TYPES` fixture 回归（未注册 CompactionOperation） | PASS |
| 前端 4 类事件映射、token 格式化、详情行、防闪烁 | PASS（单测 + 组件测试） |
| 重放去重、settle、永不永久 Loading | PASS（单测） |
| 既有 `model.*`/`tool.*` 活动无回归 | PASS |
| 旧前端遇未知事件不崩溃 | PASS（未知事件返回 null + 组件空容器测试） |
| SSE 重连语义（后端 fake 事件流 + 前端重放去重/settle） | PASS |
| 前端重连/去重补测（task-6：重复投递、cursor 重连收敛、`started→failed` 无残留） | PASS（lib 5 + 组件 2 用例） |
| `pnpm typecheck` / `pnpm lint` | PASS（lint 仅 2 个无关既有 warning） |
| Runtime 埋点（`engine.py` 投影 4 类 `context.compaction.*`） | PASS（Lead 落盘；C4/C5 acceptance 4 passed，见第 9 节） |
| 真实浏览器联调 / 进程级 SSE 网络重连 | NOT RUN（沙盒不能启动 dev server；已有 fake 事件流 + 前端重放测试覆盖） |

## 9. engine 集成证据（C4/C5，Lead 落盘并验收）

Lead 已在 `backend/src/harness_core/runtime/engine.py` 按第 5 节签名落盘投影（本节行号为落盘后当前工作区状态；方法名优先）。`contracts/compaction.py`、`EventType`、`EventProjector` 均未再改动，联调无需我改 `backend/src`。

### 9.1 落盘装置

| 机制 | 位置 | 说明 |
| --- | --- | --- |
| `CompactionOperation` / `compaction_operation_id` import | engine.py:48、50 | 与 contracts 完全一致 |
| Session 状态 | engine.py:392 `compaction_ordinal`、396 `active_compaction` | ordinal 仅 Run 内排序；operation 身份可重算 |
| `_new_compaction_operation` | 4068–4098 | 自增 ordinal，构造并缓存 operation（`cache=False` 时不缓存，用于 extractive） |
| `_summary_compaction_operation` | 4100–4114 | 复用 `active_compaction`，否则从 `loop.context_summary_request_fact_id` 重建（恢复路径） |
| started 投影 | `_accept_summary_request` 4229–4264 | `entry_count=len(request.entry_refs)`，与 `ContextSummaryRequestedCommitted` 同一提交 |
| progress 投影 | `_summarize_context` 4407–4430 | 一次；`estimated_tokens_before=snapshot.estimated_input_tokens`；与 `ContextSummaryStartedCommitted` 同一提交 |
| completed 投影（LLM） | `_summarize_context` 4526–4574 | before/after/duration/entry_count 均来自事实；与 `model.completed` 同一提交（compaction sequence 在前） |
| failed 投影 | `_accept_summary_failure` 4266–4301 | 统一构造；与调用方事件按 sequence 排序提交；清空 `active_compaction` |
| extractive completed 投影 | `_call_model` 5223–5279 | 仅 `truncation_actions` 非空且 `context_recovery_count == 0`；与该次 `model.started` 同一次 `_advance` |
| W8 fail-closed | `_finish` 7807–7825 / 提交 7860–7873 | `FAILED` 且 `context_summary_status=="started"` → `failed(run_interrupted)` |
| 事件时间线 | `_stamp` 8049–8055 | 同一次提交内 sequence 严格递增 |

### 9.2 提交与恢复语义（与契约一致）

- 每个 `context.compaction.*` 事件都与对应的 Loop 事实同一次 `JournalCommit` 提交；事件不是状态真相，恢复仍从已提交事实重建，不依据事件重试。
- LLM 摘要：`started`（请求事实）→ `progress`（开始模型调用事实）→ `completed`（完成事实）/ `failed`（失败事实）；`progress` 仅一次，不做高频进度。
- 确定性截断：只发 `completed`，与该次 `model.started` 同一提交；不发 started/progress。
- W8 恢复：`completed` 已提交 → resume 继续（不重跑摘要）；`started` 已提交但结果未知 → fail-closed，投影 `context.compaction.failed(error_code="run_interrupted")`，前端不残留 running 行。

### 9.3 acceptance 测试证据（Lead 编写，task-6 复验）

| 测试文件 | 用例 | 关键断言 |
| --- | --- | --- |
| `tests/harness/acceptance/test_core_v3_compaction_runtime.py` | 同 Run 摘要生效 | 3 次模型调用；summary 覆盖的旧历史不再进入下一 Snapshot（`SESSION_HISTORY` refs 不含 covered），原始 transcript 仍保留；`continuation_degraded` 警告；started==1、progress==1、extractive completed==1、LLM completed==1；payload `operation_id` 以 `cmp:` 开头、`entry_count==len(covered)`、`after < before`、`model_call_id` 与 outcome 一致；payload 键 ⊆ 11 白名单；`repr(payload)` 不含正文 canary |
| 同上 | 主动摘要 | `context_limit=3000` 触发 proactive；started 的 strategy==`llm-summary-v1`、`entry_count==len(outcome.context_summary.entry_refs)`；completed==1；覆盖历史不进入恢复后的 Snapshot |
| `tests/harness/acceptance/test_core_v3_compaction_recovery.py` | completed 崩溃窗口 resume | 摘要已持久化后 resume → `SUCCEEDED`；3 次模型调用；应用层 transcript 保留覆盖原文；不重跑摘要 |
| 同上 | started 崩溃窗口 fail-closed | resume → `FAILED`、`terminal_error=="context_summary_unknown"`；恰好 1 个 `context.compaction.failed` 且 `error_code=="run_interrupted"`；`len(model.requests)==1`（不盲目重试） |

复验命令与结果（task-6，实际执行）：

```powershell
cd backend
uv run --locked python -m pytest tests/harness/acceptance/test_core_v3_compaction_runtime.py tests/harness/acceptance/test_core_v3_compaction_recovery.py -q -p no:cacheprovider
# 4 passed in 0.19s   (exit 0)
```

## 10. 兼容性风险

1. **旧前端**：`AgentEventEnvelope.event_type` 是 `string`，`activityFromEvent` 的 `switch` 对未知类型返回 `null`，不会崩溃（已测）。旧版本会在收到新事件时完全忽略，不影响既有展示。
2. **事件消费方**：`EventType` 仅为 Projector 构造产物的枚举；`state/commit.py`、`runtime/recovery.py` 只对既有类型做特定判断，未发现穷举 EventType 的代码路径；新增类型对 Journal/SSE 透明（`EventEnvelope.from_dict` 不校验事件类型）。
3. **计量语义**：`estimated_tokens_*` 是 `TokenEstimator` 估算值（非 provider 精确 token），UI 文案未加「约」前缀；后续若需要更严格语义，可在前端加「约」或由后端补 usage 字段（本轮明确不加，避免与 `model.completed.usage` 重复）。
4. **operation 身份与恢复**：`operation_id` 依赖 `trigger_ref`（fact id/model_call_id），可重算、无映射表。落盘实现中 `event_id` 直接由 `_stamp()` 的 `_ids("evt")` 生成（非确定性）；由于事件与事实同一次原子 `JournalCommit` 提交，未提交的事件不会持久化，恢复从最后提交状态重新投影，不会重复投递，`Journal` 的重复 `event_id` 拒绝仍是最终防线。
5. **ordinal**：为展示排序字段，恢复后重新计数不影响身份；若 UI 依赖 ordinal 跨恢复严格连续，需要额外持久化（本轮非目标）。
6. **event 体积**：单事件仅标量白名单字段，最多 4 事件/operation、progress 仅一次，对 SSE/日志体积影响可忽略。

## 11. 审计行号与既有代码差异说明

- 审计报告引用 `engine.py:4075-4341` 的既有摘要路径：Lead 落盘埋点后该方法整体后移（`_accept_summary_failure` 约 4266、`_summarize_context` progress 约 4407、completed 约 4526；`_call_model` extractive 约 5223）；本报告第 5/9 节按落盘后行号给出调用点，并以方法名为主，行号漂移时以方法名为准。
- 审计 §6.2 建议的 `usage`（input/output/cache）字段未纳入白名单：summary 模型调用的 usage 已由 `model.completed` 承载，避免两套计量不一致（见第 4 节）。
- 审计时期 `EventType` 为 25 个，现为 29 个（新增 4 个 `context.compaction.*`）。
- 审计 §6.3 中「确定性压缩 = 正在整理上下文」：本轮 extractive `started` 不发事件、前端也返回 `null`，该文案仅用于 `processStateLabel`（当检测到运行中的 compaction 行时）。行内展示走「上下文压缩完成」，与 Lead 裁决一致。

## 12. 阶段结论

C2 **完成**：事件契约、载荷白名单、Projector API、Journal/SSE 兼容、前端 activityTimeline 与组件展示、契约/隐私/去重/恢复/回归测试均已落地并实测通过；`engine.py` 埋点已由 Lead 落盘（第 9 节）并通过 C4/C5 验收（4 passed）。task-6 补齐前端重连/去重补测（24 tests passed）与本文 engine 集成章节。唯一未执行项是真实浏览器/进程级 SSE 重连（NOT RUN，沙盒无法启动 dev server），可在具备 dev server 的环境按第 7 节步骤复验。

**ADR-0026**：`docs/adr/ADR-0026-compaction-operation-lifecycle-and-events.md`。
