# 多 Run 并发改造 P1：基线冻结与读路径治理

> 阶段：P1（固定原始基线 B0、固化并发契约、治理 SSE 读路径、增量事件查询、Journal 提交去全量重扫）
> 代码状态：P1 生产代码已落地并通过定向测试；B1 基准由 bench-b0 在冻结 B0 之后执行。
> 本文所有数字来自实际运行；未执行/不可执行项显式标注 NOT RUN / UNSUPPORTED。

## 1. 原始问题与代码证据

改造前审计（[harness-core-multi-run-concurrency-audit.md](harness-core-multi-run-concurrency-audit.md)）与本次代码复核一致确认以下读路径缺陷：

1. **SSE 轮询写放大。** `backend/src/otakuneko_backend/agent_http_api.py` 的 `_event_stream` 每 0.25s 轮询一次，每次调用 `SessionService.list_runs`；`list_runs` 先执行 `_repair_session_state`，对 Session 内所有已准入 Run 调用 `admission.complete`（无条件 `BEGIN IMMEDIATE` UPDATE + 条件 DELETE），再对终态 Run 执行 `_repair_assistant_entries` → `_commit_assistant_turn` → `SQLiteTranscript.append_committed`（无条件写事务 + title job ensure + outbox 事件）。
2. **代价随历史线性增长。** 每个连接每轮轮询为每个终态历史 Run 产生约 1–2 个 fsync 级写事务；B0 实测 history=100 时 journal 写事务/poll = 101、transcript 写事务/poll = 100（见第 9 节 B0 数据）。
3. **SSE 每次全量读事件。** `SessionService.list_events` 直接 `journal.list_events(run_id)` 且无 `after/limit`，SSE 在 Python 中过滤 `sequence <= last_sequence`；事件越多，每次轮询取回的行数越多。
4. **Journal 提交全量重扫事件。** `SQLiteRunJournal._commit_in_transaction` 每次提交执行 `SELECT event_json FROM runtime_events WHERE run_id=? ORDER BY sequence`，把 Run 全部历史事件反序列化为 `EventEnvelope` 供 `validate_journal_commit` 使用；长 Run 提交成本 O(n)，累计 O(n²)。B0 B09 实测：events=100 时 rows/commit=79、rows/list_events=104；events=500 时 rows/commit=373、rows/list_events=496，提交 p50 从 6.08ms 升至 16.87ms。
5. **契约缺口。** ARCHITECTURE.md / CONTRACTS.md 未集中固化“查询路径只读、断连不取消、增量游标、全局资源限制与 Run 累计预算分离”等并发契约；原审计 G.2 的分类统计也存在口径错误（把 T08 并入 PASS 区间、混用非标准标签）。

## 2. 实际修改内容

### 2.1 增量事件游标（P1.4）

- `RunJournalPort.list_events(run_id, *, after_sequence=0, limit=None)`：新增 keyword-only `limit`。
- `SQLiteRunJournal.list_events`：`limit is None` 时保持原 SQL；否则追加 `LIMIT ?`，仍为 `WHERE run_id=? AND sequence>? ORDER BY sequence`，使用 `(run_id, sequence)` 主键索引，不取全量。
- `InMemoryRunJournal.list_events`：过滤后切片。
- `SessionService.list_events(identity, session_id, run_id, *, after=0, limit=None)`：保留 Session 归属、委托范围与 Run ownership 校验。
- `backend/src/harness_host/control_api.py` 事件端点：允许 `after`/`limit`，`limit` 上限 `MAX_EVENT_PAGE_SIZE`，适配器取 `limit+1` 用于判断 `next_after`；`_event_page` 按条数与响应字节上限截断。

### 2.2 SSE 读路径治理（P1.3 / P1.4）

`_event_stream` 改为：

- 每轮只查目标 Run 的增量事件：`list_events(..., after=last_sequence, limit=200)`；返回满页立即继续取下一页，不足一页才进入状态检查。
- 终态判断改为 `get_run_view(identity, session_id, run_id)`（只读该 Run 的 RunState + Admission），不再调用 `list_runs`，不再触发 Session 级修复。
- 保持既有外部协议：`id: <sequence>`、`event: run.event`、`: keep-alive`、终态 durable 事件完整发送后关闭、断连不取消 Run。
- `run_status` 同样改用 `get_run_view`，避免状态查询触达 Session 全量 Run 清单与修复。
- `run_events` 的响应头前鉴权探针改为 `list_events(..., limit=1)`。

### 2.3 状态修复入口收敛（P1.3）

- `SessionService._authorize_run_read`：统一 Run 读取授权（Session 归属 + 委托读范围 + `owner_for_run` 所有权），供 `list_events`、`list_progress`、`get_run_view` 使用。
- 新增只读 `SessionService.get_run_view`：只返回目标 Run 的 `SessionRunView`（`steps=()`），不修复、不列步骤。
- `list_runs`、`title_generation_source`、`generate_session_title` 移除 `_repair_session_state`；SSE/状态查询路径不再触发修复。
- `get_transcript` 保留显式修复入口：transcript 读取允许补写丢失的 assistant durable 消息（幂等；健康状态零写），以维持“transient append 失败后读取可恢复”的既有验收语义。
- `delete_session` 在 `begin_session_delete` 前显式修复，保持删除语义。
- `admission.complete`：先读 `session_admissions_v2.phase` 与 `session_slots.active_run_id`，当 phase 已正确且无需释放槽位时直接返回，**不开启写事务**；仅在需要更新 phase 或释放槽位时走原事务。
- `_repair_assistant_entries`：使用 `_repair_session_state` 已取得的 transcript 快照，若 `{run_id}:assistant` 已存在则跳过；`_commit_assistant_turn` 仅对真正缺失项执行。

### 2.4 Journal 提交去全量重扫（P1.5）

- `harness_core/state/commit.py` 新增 `JournalEventFacts`（`known_event_ids`、`last_sequence`、`reconciliation_by_invocation`）与 `JournalEventFacts.from_events`；`validate_journal_commit` 接受 `event_facts`，无 facts 时回退由 `existing_events` 推导（InMemory 与既有测试路径不变）。CAS、预算连续性、sequence 单调、Checkpoint 绑定、Invocation/Result 幂等、审批/问题状态机等校验全部保留。
- `SQLiteRunJournal._commit_in_transaction`：正常路径改为 `SELECT event_id ... WHERE run_id=? AND event_id IN (...)` + `SELECT COALESCE(MAX(sequence),0)`；仅当某个提交 Result 对同一 invocation 已存在 durable 结果（对账分支）时，才限定读取相关 `tool.reconciled` 事件并构造 reconciliation facts。不再读取全部历史事件。

### 2.5 契约固化（P1.2）

- `ARCHITECTURE.md` 新增“十一、多 Run 并发与运行隔离契约（P1 固化）”：Runtime 可重入、根 Run 隔离、Session 单活跃 Run、Run 预算与任务树预算、Journal durable 事实与定向校验、断连不取消、查询只读与修复入口、增量事件契约、全局资源限制与累计预算分离、Core 业务无关、执行对象回收、允许共享的边界。
- `CONTRACTS.md` 新增“十一、多 Run 并发读取与提交契约（P1）”：`list_events` 游标语义、Application 读接口、SSE 每轮允许的读取、状态修复入口与幂等要求、`JournalEventFacts` 提交校验事实、Control API 分页约束。
- 修正审计 G.2 分类：PASS 16（T01–T07、T09–T12、T14、T15、T17、T18、T20）、PARTIAL 1（T08）、NOT RUN 2（T13、T16）、UNSUPPORTED 1（T19），并说明原统计把 T08 误计入 PASS 区间、标签口径不统一。

## 3. 涉及文件与模块

| 层 | 文件 | 修改 |
|---|---|---|
| Core Port | `backend/src/harness_core/ports/journal.py` | `list_events` 增加 `limit` |
| Core State | `backend/src/harness_core/state/commit.py` | `JournalEventFacts` + `validate_journal_commit(event_facts=)` |
| Adapter | `backend/src/harness_adapters/state/sqlite.py` | 增量 `LIMIT`；admission.complete 幂等短路；commit 定向事实查询 |
| Adapter | `backend/src/harness_adapters/state/inmemory.py` | 增量切片 |
| Application | `backend/src/harness_application/sessions/service.py` | `_authorize_run_read`、`get_run_view`、修复入口收敛、assistant 补偿跳过 |
| Host | `backend/src/harness_host/control_api.py` | 事件分页 `after/limit` |
| Backend | `backend/src/otakuneko_backend/agent_http_api.py` | SSE 增量分页 + 目标 Run 状态读取 |
| Tests | `backend/tests/harness/integration/test_p1_read_path.py`（新增） | 5 个 P1 回归测试 |
| Tests | `backend/tests/backend/integration/test_http_agent_api.py` | 适配新的读接口 seam |
| Docs | `ARCHITECTURE.md`、`CONTRACTS.md`、审计报告 G.2 | 契约与分类订正 |

未修改：Journal Schema（仍为 v15）、RunState/Budget 结构、Approval 绑定、ToolScheduler、Provider/MCP 层、前端。

## 4. 契约修改

- **Core Contract：有。** `RunJournalPort.list_events` 新增 keyword-only `limit`（向后兼容）；`validate_journal_commit` 新增可选 `event_facts`（`existing_events` 保留为兼容路径）。新增 `JournalEventFacts` 值对象。
- **API 契约：有（向后兼容）。** Control API 事件端点新增可选 `limit`；SSE 事件协议与字段不变（`id`/`event: run.event`/`data`），`after`/`Last-Event-ID` 语义不变。
- **持久化 Schema：无。** 无迁移、无新增表/列；B0 与 P1 使用同一 schema v15。
- **安全/授权语义：无放宽。** Run 读取仍需 Session 归属 + 委托读范围 + ownership 校验；SSE 鉴权前置逻辑保留。

## 5. 测试与验证命令（实际执行）

环境：Windows 10/11、Python 3.13.5（`backend/.venv`）、pytest 9.2.0、SQLite（WAL + synchronous=FULL）、单 uvicorn worker。
说明：本机环境存在 `NO_PROXY` 重复键且含 `[::1]` 的缺陷，导致 httpx 在构造 `AsyncClient()` 时抛 `InvalidURL: Invalid port: ':1]'`；测试通过 `.artifacts/sanitized/run_pytest.py` 启动器在进程内清洗代理变量后执行。该启动器不修改仓库代码，仅用于得到可信的本地结果。

| 命令 | 结果 |
|---|---|
| `python .artifacts/sanitized/run_pytest.py tests/harness/integration/test_p1_read_path.py tests/harness/acceptance/test_core_v2_architecture_e2e.py -q` | **9 passed**，EXIT=0 |
| `python .artifacts/sanitized/run_pytest.py tests/backend/integration/test_http_agent_api.py -q` | **29 passed**，EXIT=0 |
| `python .artifacts/sanitized/run_pytest.py tests/harness/integration/test_batch202_session_admission.py tests/harness/integration/test_provider_continuation_journal.py tests/harness/integration/test_batch04_atomicity.py tests/harness/integration/test_batch04_journal.py -q` | **44 passed**，EXIT=0 |
| `python .artifacts/sanitized/run_pytest.py tests/harness -q` | **1303 passed, 4 skipped, 10 failed**（10 项为并发外部改造导致的 model/MCP 既有失败，见第 12 节；非 P1 文件） |
| `python -m pytest tests/harness/test_benchmark_harness.py -q`（bench-b0 执行） | **9 passed**，EXIT=0 |

新增回归测试（`test_p1_read_path.py`，SQLite Journal + SQLite Transcript + 真实 SessionService，`set_trace_callback` 统计写语句）：

1. 终态 Run 的正常轮询路径（`list_events`/`list_progress`/`get_run_view` × 8 轮）不产生任何写语句。
2. 历史 Run 数量增长不增加轮询写语句（3 个终态 Run 后读取 transcript 仍零写）。
3. 修复幂等：`repair_all_transcripts` 连续两次，第二次零写，assistant 条目恰好 1 条。
4. 事件游标分页：`after_sequence` + `limit=2` 连续取页、SQL 含 `LIMIT`、无全历史扫描。
5. 正常提交不再重扫事件历史：第二次提交的 SQL 中不存在 `SELECT event_json FROM runtime_events ... ORDER BY sequence`，且出现 `event_id IN`。

## 6. 基准与 B1 对比

B0 冻结于 `.artifacts/benchmark/multi-run/B0/`（manifest 含脏树指纹与 `known_gaps`，不覆盖）。B1 由 bench-b0 使用同一 workload（`multi-run-concurrency-v1`）、seed=20261028、profile=full（2 warmup + 5 measured）生成于 `.artifacts/benchmark/multi-run/B1/`（manifest、raw-results、correctness、environment、report 齐全，原始样本全量保留）。

B1 场景状态：PASS B01/B03/B04/B05/B06/B08/B09/B10/B12/B18；PARTIAL B02（c=16 `cross_run_message_pollution=30`，与 B0 同为基准 expected-answer-fragment 误报）、B07（c≥2 时多连接共享计数器不可单独归因）、B11（同 B02 c=16 误报）、B14（仅验证两个 fake target 路由，未覆盖 host 凭证通道）；NOT RUN B13/B15/B16、UNSUPPORTED B17 与 B0 相同。

**SSE 读路径（核心验收）**

| 指标 | B0 | B1 | 判定 |
|---|---|---|---|
| B08 稳态（8 keep-alive polls，c=1）BEGIN IMMEDIATE Δ，history 0/10/50/100 | 8/168/808/1608 | 0/0/0/0 | 历史规模增长不再产生写事务 |
| B08 稳态 journal 写事务/poll，history 0/10/50/100 | 1/11/51/101 | 0/0/0/0 | PASS |
| B08 稳态 transcript 写事务/poll | 0/10/50/100 | 0/0/0/0 | PASS |
| B08 全样本（45 polls）journal/transcript write commits | 5610/5525 | 90/100 | 降为每 Run 一次终态提交 |
| B08 `list_runs` 调用/poll | 1.11 | 0.111（仅场景准备期一次；稳态窗口为 0） | SSE 不再轮询整 Session |
| B07 `list_runs` 调用/poll（c=1..16） | 1.11 | 0 | PASS |
| B07 `get_run_view`/poll | 不存在 | 1.0（仅目标 Run） | 符合 P1.4 |
| B07 rows/list_events p50/p95/max（c=1） | 104（B09 口径：104/496） | 0.0/8.0/8.0 | 只读增量 |
| B08 history=100 wall p50 | 4786.67 ms | 2107.41 ms | −56% |
| B07 durable→delivered p50/p95（c=1） | 232.72/258.55 ms | 229.56/257.99 ms | 基本不变（0.25 s 轮询间隔主导，符合预期） |

说明：B07 稳态窗口 c=1 仍记录 BEGIN IMMEDIATE Δ=2、journal writes 10（0.25/poll），来自该窗口内 Run 正常终态提交（journal commit + admission.complete），不是读路径修复写入；B08 纯订阅场景为 0 已证明读路径零写。

**Journal 提交路径（B09，单 Run 持续提交）**

| events | B0 wall p50 / commit p50 / rows per commit | B1 wall p50 / commit p50 / rows per commit |
|---|---|---|
| 100 | 850.9 ms / 6.08 ms / 79 | 605.85 ms / 3.564 ms / 29 |
| 500 | 11515.6 ms / 16.87 ms / 373 | 6362.09 ms / 7.881 ms / 127 |
| 1000 | NOT RUN（B0 时间盒） | 21365.90 ms / 12.351 ms / 251 |
| 2000 | NOT RUN（B0 时间盒） | 77639.27 ms / 22.076 ms / 497 |

rows/commit 从随历史线性增长（79→373）变为每次提交只读本次提交涉及的事件（29→127→251→497 为提交事件数本身的线性），全历史重读已消除。B09 的 wall 仍随事件数超线性（100→2000 约 128 倍），来源是 Run 内部逐事件路径与基准脚本开销，不是 commit 全历史扫描；列为 P2/P6 的待查项。

## 7. 相对 B0 的变化

| 指标（同 workload、同 seed、同 profile） | B0 | B1 | 变化 |
|---|---|---|---|
| B01 单 Run wall p50 / per-run p50 / throughput | 38.93 ms / 38.63 ms / 24.6 runs/s | 15.71 ms / 15.46 ms / 63.04 runs/s | −60% / −60% / +156% |
| B01 commit p50 | 3.47 ms | 1.261 ms | −64% |
| B02 wall p50 c=1/2/4/8/16 | 37.8/75.7/159.0/314.6/659.3 ms | 16.41/31.41/62.69/121.26/263.59 ms | −57%…−60% |
| B02 c=16 per-run p95 / loop lag p99 | 510.71 ms / 399.5 ms | 329.89 ms / 230.71 ms | −35% / −42% |
| B06 c=16 wall p50 / loop lag p99 | 832.20 ms / 315.9 ms | 420.14 ms / 133.34 ms | −50% / −58% |
| B02 loop lag p99 c=8 | 176.1 ms | 60.43 ms | −66% |
| 单 Run 中位完成耗时回归 | — | 38.63 → 15.46 ms（改善） | 无退化 |
| 正确性（跨 Run 污染等 9 项硬指标） | 全 0（除基准误报 60） | 全 0（除基准误报 60） | 保持 |

结论：P1 的目标（稳态 SSE 业务写事务为 0、读路径不触发历史修复、增量事件不读全历史、history 增长不导致写事务线性增长、Journal 普通提交不再全量重读）全部由 B1 实测数据支持；同时单 Run 与多 Run 吞吐均有显著改善，未发现性能退化。B0 原始数据未被覆盖。

## 8. 相对上一阶段的变化

P1 是首个实施阶段（上一阶段为审计与 B0 基线冻结）。相对 B0：读路径（SSE/状态查询不再触发修复写事务、不再 list 整个 Session）、事件游标（after+limit 增量分页）、Journal 提交路径（`JournalEventFacts` 定向读取取代全历史重读）、admission/transcript 修复幂等化；无 Schema 变更、无预算/工具调度/前端变更。B1 仅新增基准侧兼容修复（新关键字 API、`get_run_view`、B08 attributable 展示），基准测量口径与 B0 完全一致。

## 9. B0 基线关键数据（原始基线，供对比）

| 指标 | B0 实测 |
|---|---|
| B01 单 Run wall p50 | 38.93 ms；per-run p50/p95 = 38.63/40.31 ms；throughput 24.6 runs/s |
| B02 wall p50 (c=1/2/4/8/16) | 37.8 / 75.7 / 159.0 / 314.6 / 659.3 ms |
| B02 event loop lag p99 (c=8/16) | 176.1 / 399.5 ms |
| B07 SSE polls/sample (c=1/2/4/8/16) | 9 / 18 / 36 / 72 / 146.8 |
| B07 journal 写事务/poll（c=1，稳态窗口） | 1.25（BEGIN IMMEDIATE Δ10 / 8 polls）；c1–c8 全程平均 2.333 |
| B07 transcript 写事务/poll | 0.444（c1–c8） |
| B07 durable→delivered p50/p95（c=1） | 232.7 / 258.6 ms |
| B08（c=1）journal 写事务/poll，history 0/10/50/100 | 1 / 11 / 51 / 101 |
| B08（c=1）transcript 写事务/poll，history 0/10/50/100 | 0 / 10 / 50 / 100 |
| B08 `list_runs` 调用/poll | 1.11 |
| B09 events=100 | wall 850.9 ms、commit p50 6.08 ms、rows/commit 79、rows/list_events 104 |
| B09 events=500 | wall 11515.6 ms、commit p50 16.87 ms、rows/commit 373、rows/list_events 496 |
| B0 正确性 | 除 benchmark 侧 `cross_run_message_pollution=60`（B02/B11 c16 的 expected-answer-fragment 检查）外，其余 9 项计数为 0 |

## 10. 未解决问题

1. B0/B1 的 `cross_run_message_pollution` 计数来自基准自身的 `expected_answer_fragment` 检查（c16 下模型脚本与 Run 绑定错位），不是真实消息串线；需在基准侧修正并保留 B0 原始数据（不覆盖 B0）。
2. B0 B08 `attributable_alone` 显示为 False 属基准展示缺陷（数据本身为单连接），B1 前由 bench-b0 修复。
3. B0 B09 受时间盒限制只跑了 100/500 事件；B1 要求补齐 1000/2000。
4. 本机 `NO_PROXY` 重复键 + `[::1]` 环境缺陷需在正式门禁前由环境侧修复；当前以进程内清洗启动器作为受控 workaround，报告中已如实记录。
5. 10 项 model/MCP 测试失败来自并行外部改造（`harness_adapters/model`、`harness_adapters/business`、`otakuneko_backend/mcp` 为脏文件），非 P1 引入；P6 完整门禁时需在干净树或明确归属下复核。
6. 前端多 Session 并发为 P5 范围，当前 NOT RUN（本机 vitest/vite 仍受 `spawn EPERM` 限制，且 P5 尚未实施）。

## 11. 对后续阶段的影响

- P2（数据库非阻塞化）：P1 已消除读路径写事务与提交全量重扫，剩余阻塞主要来自同步 fsync；P2 的受控执行器设计不受 P1 接口变更影响，`list_events(limit)` 与 `JournalEventFacts` 均为纯增量。
- P3（Core 并发语义）：P1 仅固化契约，未改 CancellationToken/Budget/ToolScheduler；P3 按 `docs/analysis`（`.artifacts/analysis-p3/core-concurrency-map.md`）实施派生 token、结算式预算、可配置工具并发与锁引用计数。
- P4（生命周期与准入）：SSE 现在只依赖目标 Run 状态读取，为 P4 的 Run 查询/取消/审批 API 留出清晰边界。
- P5（前端）：服务端增量游标与 `get_run_view` 可直接支撑前端按 Run 订阅与断线续传。
- P6：本阶段的回归测试、B0/B1 原始数据、门禁记录将作为最终验收输入。
