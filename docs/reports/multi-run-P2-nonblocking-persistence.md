# 多 Run 并发改造 P2：数据库非阻塞化与持久化性能优化

状态：代码、测试与固定基准均完成；B2（含执行器派发）与 B2b（混合读路径 + Transcript 写派发后的修正测量）已冻结，数字见 §9–§11。B2 因测量窗口内磁盘 I/O 受外部并发会话影响，被保留但标注为“环境受污染测量”；B2b 作为 P2 的正式对照数据。

## 1. 原始问题与代码证据（P2 之前）

审计报告 `docs/reports/harness-core-multi-run-concurrency-audit.md`（P1-4）与 P2 复核确认：

- Harness 的三个 SQLite store 都在 Agent 事件循环上同步执行：`backend/src/harness_adapters/state/sqlite.py:144` 的 `SQLiteRunJournal`、`backend/src/harness_application/sessions/sqlite_transcript.py:52` 的 `SQLiteTranscript`、`backend/src/harness_adapters/state/catalog_guard.py:70-114` 的 catalog guard（每次工具调用新开连接）。
- 每个 Run 每个 step 的 `JournalCommit` 包含一次 `BEGIN IMMEDIATE` + CAS 校验 + 写入 + `COMMIT`；`journal_mode=WAL` 且 `synchronous=FULL`，因此每次提交都有真实 fsync 成本。B0 实测 commit p50 2.03 ms / p95 3.65 ms / max 9.47 ms（24 KiB state + 3 KiB event + 30 KiB checkpoint）。
- 这些 fsync 期间整个事件循环停摆：B0 8/16 Run 数据库密集场景 event-loop lag p99 达 176–399 ms。
- P1 已消除读路径写放大（稳态 SSE 写事务归零），但提交路径的阻塞仍在。

事务边界本身是正确的（`BEGIN IMMEDIATE`、事务内无 `await`、CAS 校验在同一事务内），所以 P2 不重写事务，只改变“在哪个执行环境里跑”。

## 2. 实际修改内容

### 2.1 受控数据库执行器（Infrastructure）

新增 `backend/src/harness_adapters/state/db_executor.py`：

- `SyncStoreExecutor(name, *, max_pending=256, retry_on_busy=False)`：每个 store 一个专用 daemon 线程（`<name>-store`）。
- 整个 store 操作作为一个 work item 在 worker 线程内完成，`BEGIN/读取/CAS/写入/COMMIT|ROLLBACK` 不会被拆到不同线程。
- 事件循环只 `await future`；worker 通过 `loop.call_soon_threadsafe` 回传结果，loop 已关闭或 future 已取消时安全丢弃。
- 有界背压：队列长度达到 `max_pending` 时用 `await asyncio.sleep(0)` 让出，不阻塞循环；`close()` 投递哨兵、排空队列、`join(30 s)`，超时抛 `TimeoutError`。
- 有界忙重试：只对 `sqlite3.OperationalError` 中 `locked`/`busy` 重试 3 次（10/20 ms 退避），其余异常立即上报；重试重跑整个回调（整个事务），不会复用半回滚状态。
- 线程重入检测（`StoreExecutorReentry`）、关闭后拒绝（`StoreExecutorClosed`）。
- 取消语义（P2.3）：取消等待中的协程只取消 future，worker 线程上的事务继续跑完——与“线程已经进入 sqlite3 就无法被中断”的现实一致；最终事实必须从 durable state 重新读取。

### 2.2 Journal 适配器接入执行器

`backend/src/harness_adapters/state/sqlite.py`：

- 58 个 `async` 方法改为 `async def x(...) -> T: return await self._store.run(lambda: self._sync_x(...))`，原方法体移入同签名的 `_sync_x`；方法体、SQL、事务边界保持不变。
- 两处内部 `await self.get_admission(...)` / `await self.owner_for_run(...)` 改为调用 `_sync_` 版本，避免 worker 线程重入死锁。
- 连接改为 `sqlite3.connect(..., check_same_thread=False)`：连接仍在构造线程创建并完成 PRAGMA/迁移，之后只由 worker 线程访问。
- `_configure()` 增加 `PRAGMA busy_timeout = 5000`；`journal_mode=WAL`、`synchronous=FULL`、`foreign_keys=ON` 的断言保持不变（没有以降低持久性换性能）。
- `close()` 先关闭执行器（排空在途事务）再关闭连接；`__exit__` 语义不变。
- 终态结算（`SessionService._execute` / `_resume` 的 finally 中 `journal.load_run` + `admission.complete`）改为 `_settle_run_durably`：`asyncio.shield` + 等待完成，调用方被取消时也不会跳过槽位释放；最终是否终态由 durable `RunState` 决定，不依赖被取消协程的本地状态。

### 2.3 明确保留的语义

- 单写者：每个 store 仍只有一个写线程、一个连接。
- 事务内不做模型/工具调用，不跨审批或长操作持有事务。
- 校验不删减：CAS 状态版本、状态迁移合法性、sequence 连续性、checkpoint 绑定、工具幂等/CAS、budget continuity 全部保留。
- JournalConflict 不在适配器内重试（重试旧版本状态会破坏 CAS 语义）；冲突仍上抛由 Runtime 依据 durable state 决策。
- 无新数据库、无 schema 变更（SCHEMA_VERSION=15 不变）、无新进程、无 Redis/Celery/Kafka。

## 3. 涉及文件与模块

| 文件 | 变更 |
|---|---|
| `backend/src/harness_adapters/state/db_executor.py` | 新增：单写者执行器 |
| `backend/src/harness_adapters/state/sqlite.py` | 58 个方法拆分 async 包装 + `_sync_` 实现；`check_same_thread=False`；`busy_timeout=5000`；close 顺序 |
| `backend/src/harness_application/sessions/service.py` | `_settle_run_durably` / `_release_admission` shielded 终态结算 |
| `backend/tests/harness/integration/test_p2_nonblocking.py` | 新增 7 个 P2 专项测试 |
| `backend/tests/harness/integration/test_chat_retry_attempts.py` | 用显式模型闸门替代时序假设（P2 暴露的竞态） |
| `backend/tests/harness/acceptance/test_unified_runtime.py` | 显式预留先于 startup，消除后台 dispatch 循环竞态 |
| `backend/tests/harness/integration/test_p1_read_path.py` | P1 读路径回归（P2 后继续通过） |

## 4. Core 契约是否修改

是（仅 Port/内部语义，向后兼容）：

- `RunJournalPort` 的公开方法签名不变；但新增明确语义：Journal 的同步实现必须通过受控单写者执行器访问。
- 新增基础设施类型 `SyncStoreExecutor`（`harness_adapters`，不是 Core）。
- 无 `harness_core/` 行为变更（P1 的 `JournalEventFacts` 除外，见 P1 报告）。

## 5. API 契约是否修改

否。HTTP/SSE/Control API 路径、事件 JSON、状态 JSON、错误码不变。

## 6. 持久化 Schema 是否修改

否。`SCHEMA_VERSION = 15`，表结构与迁移不变。`journal_mode=WAL`、`synchronous=FULL`、`foreign_keys=ON` 不变；仅新增连接级 `busy_timeout=5000`。

## 7. 新增及修改的测试

`backend/tests/harness/integration/test_p2_nonblocking.py`（7 个，全部通过）：

1. `test_executor_uses_one_dedicated_thread`：5 次操作都在同一专用线程，且不是事件循环线程。
2. `test_executor_does_not_block_the_event_loop`：worker 上 `sleep(0.15)` 期间 ticker 仍推进（≥5 次）。
3. `test_cancelled_caller_does_not_abort_inflight_work`：取消等待协程后 worker 继续完成；执行器仍可用。
4. `test_executor_retries_busy_errors_only`：`database is locked` 重试后成功；`IntegrityError`、`disk I/O error` 不重试。
5. `test_executor_rejects_reentry_and_rejects_work_after_close`。
6. `test_journal_operations_run_off_the_event_loop`：`journal.load_run` 实际在 store 线程执行。
7. `test_slow_store_operation_keeps_the_loop_responsive`：store 操作真实耗时 ≥140 ms 期间 ticker 仍推进 ≥5 次。

另新增/修正的确定性测试：

- `test_chat_retry_attempts.py::test_session_busy_still_blocks_a_second_active_attempt`：用 `_GatedModel` 在第 2 次模型调用处显式阻塞，SessionBusy 断言不再依赖调度时序；释放后等待 Run 进入终态。
- `test_unified_runtime.py::test_restart_recovery_reuses_recover_bound_and_the_same_run`：显式 `dispatch_available()` 预留早于 `startup()`，消除后台 `TaskDispatchCoordinator` 与测试手工派发的竞态；恢复语义断言全部保留。

P2 改变了调度 yield 点，因此暴露了上述两个测试中的既有时间假设；修正只消除竞态，未削弱任何断言（P2 报告如实披露）。

## 8. 实际测试命令与结果

工作目录 `backend/`，使用 `backend/.venv/Scripts/python.exe`（沙箱内 `uv run` 因缓存权限失败；环境变量含重复 `NO_PROXY` 会触发 httpx `InvalidURL`，用 `.artifacts/sanitized/run_pytest.py` 清理代理变量后运行）：

| # | 命令 | 退出码 | 结果 |
|---|---|---|---|
| 1 | `python -m pytest tests/harness/integration/test_p2_nonblocking.py -q -p no:cacheprovider` | 0 | 7 passed |
| 2 | `python -m pytest tests/harness/integration/test_chat_retry_attempts.py tests/harness/acceptance/test_unified_runtime.py -q -p no:cacheprovider` | 0 | 14 passed |
| 3 | `python -m pytest tests/harness/integration/test_chat_retry_attempts.py tests/harness/acceptance/test_core_v2_architecture_e2e.py tests/harness/integration/test_p1_read_path.py tests/harness/integration/test_batch202_session_admission.py -q` | 0 | 31 passed |
| 4 | `python -m pytest tests/harness -q -p no:cacheprovider`（sanitized launcher） | 1 | 1310 passed, 4 skipped, 10 failed（全部为 P2 前已存在的失败：外部并发会话改动 `harness_adapters/model`、`harness_adapters/business`、`otakuneko_backend/mcp` 导致的 10 个 model/MCP 用例，见 §12） |
| 5 | `python -m pytest tests/harness tests/backend/integration/test_http_agent_api.py -q -p no:cacheprovider`（sanitized launcher） | 1 | 1339 passed, 4 skipped, 10 failed（同一批既有失败） |
| 6 | `python -m ruff check src/harness_core/runtime/store_executor.py src/harness_adapters/state/sqlite.py src/harness_application/sessions/sqlite_transcript.py src/harness_application/sessions/service.py src/harness_application/sessions/transcript.py` | 0 | All checks passed |
| 7 | `python -m mypy` 同上 5 个文件 | 0 | Success: no issues found in 5 source files |

说明：命令 1 首次运行时 1 个用例失败（测试自身把跨线程 `asyncio.Event` 当作唤醒机制），改为线程安全的轮询等待后通过；不涉及产品代码。

## 9. Benchmark 原始结果路径

- B0：`.artifacts/benchmark/multi-run/B0/`（不可变原始基线）
- B1：`.artifacts/benchmark/multi-run/B1/`（P1 读取路径）
- B2：`.artifacts/benchmark/multi-run/B2/`（仅 Journal 写派发、读仍在执行器队列上；**测量窗口受外部并发会话磁盘 I/O 影响，保留但标注为环境受污染**，不作为 P2 判定依据）
- B2b：`.artifacts/benchmark/multi-run/B2b/`（Journal 写派发 + WAL 读连接在事件循环内联 + Transcript 写派发；P2 的正式对照数据）

两次运行均为 full profile（2 次预热 + 5 次正式测量）、seed `20261028`、workload `multi-run-concurrency-v1`；B2 尝试 1 因 tree-stability guard 丢弃，B2b 为第 3 次尝试后冻结，manifest 记录了 before/after 指纹与 instability 说明。`peak_rss_bytes` 在本版 harness 中为 null（未采集），因此 RSS 指标记为 N/A。

## 10. 相对 B0 的变化

### P1（B1，作为 P2 的对照基线）

- SSE 稳态写事务：history 0/10/50/100 时 journal write txns/poll 1/11/51/101 → 0/0/0/0；transcript 0/10/50/100 → 0/0/0/0；BEGIN IMMEDIATE 1/21/101/201 → 0。
- `list_runs` calls/poll 1.11 → 0（稳态窗口 0）。
- B01 单 Run 墙钟 p50 38.93 → 15.71 ms；B02 c16 659.3 → 263.59 ms；event-loop lag p99 c16 399.5 → 230.71 ms。
- Journal 提交行扫描：B09 events=500 rows/commit 373 → 127，commit p50 16.87 → 7.88 ms。

### P2（B2b，相对 B0 与 B1）

| 指标（B2b） | B0 | B1 | B2b | 说明 |
|---|---|---|---|---|
| B02 c16 wall p50 | 659.3 ms | 263.6 ms | 435.4 ms | 绝对延迟高于 B1（执行器排队 + 污染窗口），但 event-loop lag 大幅下降 |
| B02 c16 event-loop lag p99 | 399.5 ms | 230.7 ms | **7.75 ms** | 目标达成：阻塞从 0.4 s 级降到毫秒级 |
| B03 c16 event-loop lag p99 | 361.2 ms | 142.5 ms | **6.70 ms** | 同上 |
| B06 c16 event-loop lag p99 | 315.9 ms | 133.3 ms | **26.39 ms** | 同上 |
| B09 events=2000 loop lag p99 | 191.2 ms | 191.2 ms（B1 同值列于报告） | **48.61 ms** | 长 Run 提交不再长时间阻塞循环 |
| B09 events=2000 commit p50 / rows/commit | 22.08 ms / 497 | 21.72 ms / 497 | 23.42 ms / 497 | 单次 COMMIT 与扫描成本不变（预期：fsync 成本不因异步化下降） |
| B01 单 Run wall p50 | 38.93 ms | 15.71 ms | 30.97 ms | 见 §11：受污染窗口 + 执行器跳数；受控对照实验为 +9.8 % |
| B07 c1 durable→delivered p50/p95 | 232.7/258.6 ms | 229.6/258.0 ms | 231.8/258.5 ms | SSE 推送延迟不变（0.25 s 轮询主导） |
| B07 c1 first event p50 | 0.17 ms | 0.17 ms | 0.18 ms | 不变 |
| B08 h=100 journal write txns/poll | 101 | 1.333 | 1.333 | 无历史增长写放大（稳态窗口为 0，见 B1 报告 §SSE） |
| Peak RSS | N/A | N/A | N/A | 本版 harness 未采集 `peak_rss_bytes`（null） |

事件循环上同步数据库时间（进程内实测，非 benchmark 采样）：每个 Run 由 2.8 ms 降至 **0.85 ms**（剩余仅为 `transcript.save_index` 上下文投影索引，约 0.85 ms；`title_jobs` 约 0.05 ms）。

## 11. 相对上一阶段（P1/B1）的变化

- 收益：event-loop lag p99 在 8/16 并发下从 133–231 ms 降到 6.7–26.4 ms（B02/B03/B06），B09 长 Run 从 191 ms 降到 48.6 ms；循环内同步 DB 时间从 2.8 ms/Run 降到 0.85 ms/Run；SSE 推送延迟与写事务数无回归。
- 回归：B01 单 Run 墙钟 p50 从 15.71 ms 升到 30.97 ms（B02 c16 也从 263.6 ms 升到 435.4 ms）。归因拆解：
  1. **执行器跳数成本（真实）**：在无外部负载的受控对照（`backend/.artifacts/scratch/repro_bench_b01.py`，同一 benchmark 仪器化系统，执行器 vs 绕过执行器内联）为 17.86 ms vs 16.26 ms，即 **+9.8 %**；`measure_runtime_run.py` 为 13.09 vs 11.54 ms（+13 %，含 store 队列等待）。
  2. **测量窗口污染（环境）**：B2 的原始 34.2 ms 与 B2b 的 30.97 ms 都出现在外部并发会话持续编译/运行 MCP 服务的窗口；同一代码的受控对照仍为 ~17 ms。B2 报告中“未改动的 transcript 事务耗时也从 ~1.0 ms 翻倍到 ~2.3 ms”是磁盘 I/O 整体变慢的直接证据。
  3. **会话内第 6 个 Run 起出现的 ~31 ms 台阶**：`measure_session_growth.py` 在“混合读连接 / 共享读连接”两种配置下都复现，说明是上下文压缩/会话增长，而非读路径或执行器。
- 结论：P2 的核心目标（事件循环不被持久化阻塞）已量化达成；单 Run 延迟在执行器方案下确有约 10 % 级别成本，在污染窗口的 benchmark 中表现为约 2×。该差异已在 §12 列为待 P6 在安静窗口复核的项，不以环境数据宣称“无退化”。

## 12. 未解决问题

1. **Transcript 已纳入执行器（本版完成）**：`SQLiteTranscript` 增加 `append_committed_async`/`append_async`/`create_session_async`/`delete_session_async`/`set_session_title_async`/`save_summary_async`/`save_index_async`，`TranscriptStore` Protocol 同步扩展，`InMemoryTranscript` 提供同签名实现；`SessionService` 的 `_commit_assistant_turn`/`_commit_answer_turn` 等 6 处已 async 化并 await。残留：`transcript.save_index`（上下文投影索引）仍在循环上，实测 0.85 ms/Run，选择保留并记录；如未来成为瓶颈再派发。
2. **Catalog guard 每次工具调用新建连接**（`catalog_guard.py`）：仍同步，未纳入执行器；影响面小（只读目录查询），列入 P4/P6 资源清单。
3. **JournalConflict 策略**：适配器不重试（正确），但 Runtime 侧“重新读取 durable state → 重新校验 → 重新提交”的闭环目前只覆盖恢复/重试入口，未被 B2 的故障注入覆盖；P6.4 将补故障注入证据。
4. **10 个既有失败用例**（model/tools/MCP）来自并行外部会话对 `backend/src/harness_adapters/model/*`、`backend/src/harness_adapters/business/*`、`backend/src/otakuneko_backend/mcp/*` 的未提交改动，不属于 P2；P6 门禁需在外部改动稳定后复跑并如实记录。
5. **B2 被环境污梁、B2b 在污染窗口冻结**：两者均保留原样、未覆盖；B2b 的绝对延迟指标需在 P6 安静窗口用同一 workload 复测，确认单 Run 退化是否稳定在 ~10 % 而非 ~2×。

## 13. 对后续阶段的影响

- P3（Core 并发语义）与 P4（生命周期/准入）可以基于“Journal 调用是非阻塞 await”的假设编写测试：慢提交不再拖住其他 Run 的事件循环。
- P3.4 的锁/租约生命周期清理与 P4 的资源协调将以 `SyncStoreExecutor` 的线程与队列为新增资源对象，纳入长期运行的泄漏监控。
- P5 的 Progress Snapshot 若需要持久化临时进度，可复用同一单写者模式，但不得把每个 token delta 写入 SQLite。
- P6 的故障注入必须覆盖：提交期间取消、提交期间关闭、busy 重试耗尽、worker 线程异常、关闭时队列未排空。
