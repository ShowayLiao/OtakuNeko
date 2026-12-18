# P3 — Core 局部并发语义与工具调度修复报告

> 状态：完成。B0/B1/B2/B2b/B3 已冻结于 `.artifacts/benchmark/multi-run/`。
> 本阶段只修复审计确认存在的 Core 并发语义缺陷，不重写 Runtime / LoopEngine / ContextBuilder。
> B3 实测暴露并修复了一个 P2b 引入的 transcript 单写者缺陷（见 2.5），修复后的全量回归与
> 46 项定向测试均通过。

## 1. 原始问题及代码证据

1. **父子 Run 共享同一个取消令牌。**
   - `backend/src/harness_core/runtime/engine.py:3867-3888` 在 resume 与 fresh 两条路径都把
     `cancellation=parent_session.cancellation` 传给子 Run；`_tokens[child] is _tokens[parent]`。
   - `backend/src/harness_core/runtime/engine.py:897-900` `cancel()` 直接 `token.cancel()`，
     因此取消子 Run 会连带取消父 Run 及其它兄弟 Run。
   - `backend/src/harness_core/runtime/cancellation.py` 原本只有单个 `asyncio.Event`，没有父子关系。
   - `_consume_persisted_cancel`（`engine.py:1886+`）恢复已取消 Run 时不取消对应 token，
     重启后仍可能派生出新的可执行子 Run（trap A）。

2. **父子 Run 预算不结算。**
   - `backend/src/harness_core/contracts/child_run.py` 的 `derive_child_scope` 只用父 Run 当时的
     `remaining_*` 做一次快照；`engine.py:3898-3932` `_complete_child` 从不把子 Run 的实际消耗写回父 Run。
   - 结果是父级任务树预算可以被反复派生子 Run 绕过；`ChildRunObservation`（`child_run.py:139-177`）
     不携带 usage，必须读取子 Run 的 durable `RunState.budget_snapshot` 才能结算。

3. **工具并发上限硬编码。**
   - `backend/src/harness_core/tools/scheduler.py:18` `_MAX_ACTIVE_TOOLS = 4` 为模块常量，
     `ToolScheduler.__init__` 没有参数，`engine.py:527` 直接 `ToolScheduler()`；
     Host / composition 无法配置，`backend/src/harness_host/config.py` 也没有对应字段。

4. **Run 级锁容器只增不减。**
   - `backend/src/harness_core/runtime/ownership.py:71` `_locks[run_id]` 永不删除（只删 `_holders`）。
   - `backend/src/harness_application/sessions/service.py` 有 6 处
     `self._run_locks.setdefault(run_id, asyncio.Lock())`（213/450/634/780/845/979/1081 附近），
     `_forget_task` 只清理 `_tasks`。
   - 直接删除锁不安全：done-callback 在释放锁之后、被授予的等待者尚未恢复时运行，
     此时 `lock.locked()` 为 False，第三个进入者会为同一 Run 新建第二把锁，破坏互斥。

## 2. 实际修改内容

### 2.1 每 Run 独立 CancellationToken（单向向下传播）

- `backend/src/harness_core/runtime/cancellation.py` 重写：
  - `CancellationToken(*, parent: CancellationToken | None = None)` 维护 `_event`、`_parent`、`_children`；
  - `derive()` 派生子 token（父已取消时立即标记子已取消）；
  - `detach()` 从父节点解绑，父后续取消不再影响该子；
  - `cancel()` 幂等，并递归取消所有仍存活的子 token；
  - `cancelled` / `wait()` 语义保持不变。
- `backend/src/harness_core/runtime/engine.py`：
  - `_start_child_run` 的 resume 与 fresh 路径改为
    `child_token = parent_session.cancellation.derive()`，传入 `cancellation=child_token`，
    并在 `finally` 调用 `child_token.detach()`；
  - 父 Run 已取消时不再启动新的可执行子 Run，直接返回结构化
    `ChildRunObservation(status=CANCELLED, safe_error_code="parent_cancelled")`；
  - 父已取消且存在非终态子 Run 时显式 `await self.cancel(intent.child_run_id, ...)`；
  - `_consume_persisted_cancel` 入口处 `session.cancellation.cancel()`（trap A），保证恢复后
    的父 Run 不能继续派生子 Run。

### 2.2 任务树预算结算（settle-only，恰好一次）

- `backend/src/harness_core/runtime/budget.py` 新增 `RunBudgetTracker.settle_child(child: RunBudget)`：
  - 只结算**已终止且已持久化**的子 Run；
  - `used_model_calls` / `used_tool_calls` / `used_steps` 进行有界累加
    （上限为 `max_* - reserved_*`，且不低于父级已有 used，避免伪造一致性）；
  - token 维度只累计子 Run **已知真实 usage**；子 Run 的未知 usage 估算不上升为父级事实
    （估算属于子 Run 自己的账本，避免把估计值混入父级上下文容量）；
  - 失败/取消的子 Run 已发生消耗不退还；嵌套子 Run 通过子 Run 自身累计快照只计一次。
- `backend/src/harness_core/runtime/engine.py`：
  - `_accept_stream_loop_fact(..., before_advance: Callable[[], None] | None = None)`，在
    `accepted.fact_sequence <= session.loop.accepted_fact_cursor` 的幂等短路之后、
    `_advance` 之前调用；
  - `_complete_child` 读取 `durable_child = await self._journal.load_run(intent.child_run_id)`，
    子 Run 终态时传入 `before_advance=lambda: session.budget.settle_child(...)`，
    使结算与 `ChildRunCompletedCommitted` 事实在同一 Journal 提交中持久化，重放不会重复结算。
- 序列化子 Run 逐一执行，因此本阶段不引入并发预留（Reserve）；该前提在报告中显式记录，
  作为未来并发派生子 Run 的前置条件。

### 2.3 工具并发上限配置化

- `backend/src/harness_core/tools/scheduler.py`：
  `ToolScheduler(*, max_active_tools: int = _MAX_ACTIVE_TOOLS)`，校验 `>= 1`，
  `_can_grant` 使用实例字段 `self._max_active_tools`。
- `backend/src/harness_host/config.py`：新增 `tool_scheduler_max_active_tools: int = 4`，
  加入 `_CONFIG_FIELDS` 白名单并校验为正整数。
- `backend/src/harness_host/composition.py`：构造 Runtime 时注入
  `ToolScheduler(max_active_tools=config.tool_scheduler_max_active_tools)`。
- 资源冲突域仍为 owner 级 workspace scope（保守默认），本阶段未放宽；
  未引入第二套调度器，避免 ABBA 死锁。

### 2.4 Run 级锁生命周期

- `backend/src/harness_core/runtime/ownership.py`：新增 `_waiters` 计数；
  `_acquire` 在 `await lock.acquire()` 前登记、恢复后递减；`_release` 释放锁后，
  仅当没有 holder 也没有 waiter 时删除 `_locks[run_id]`。
- `backend/src/harness_application/sessions/service.py`：新增
  `@asynccontextmanager async def _run_lock(run_id)`，用同样的 holder/waiter 计数回收
  `_run_locks`；6 处 `setdefault + async with lock` 改为 `async with self._run_lock(run_id)`。

### 2.5 B3 暴露的 P2b 回归：transcript 连接跨线程事务冲突

B3（P3 树）出现 4 次 `sqlite3.OperationalError: cannot start a transaction within a transaction`，
直接杀死 4 个 Run 任务，并经 `service.resume_run` 造成 1 次 `terminal_state_inconsistencies`
（B05 c16 样本 0 的 writer 卡在 WAITING_APPROVAL），另有 144 条 teardown
"Cannot operate on a closed database" traceback。B1=0、B2=0、B2b 已出现 8 次事务冲突
→ 这是 P2b 引入的真实回归，而非 harness 缺陷。

根因：`backend/src/harness_application/sessions/context_projection.py:264 _current_index`
在事件循环线程直接调用 `self._transcript.save_index(index)`，而
`backend/src/harness_application/sessions/sqlite_transcript.py:1049 save_index` 会在
transcript 连接上执行 `BEGIN IMMEDIATE`；该连接同时被 P2b 新增的 `transcript-store`
专用写线程使用，于是两条线程在同一连接上交错开事务。

修复（单写者 + 事务级互斥，不改变持久化语义）：

- 新增 `backend/src/harness_application/sessions/serialized.py`：`serialized` 装饰器让方法
  全程持有 `self._lock`（`threading.RLock`），`new_lock()` 供 Store 与 title-job store 共享。
- `backend/src/harness_application/sessions/sqlite_transcript.py`：`__init__` 创建
  `self._lock = new_lock()`；28 个连接访问方法（含 `save_index`、`save_summary`、`append*`、
  `snapshot`、`session_title` 等）加 `@serialized`；`SqliteTitleJobStore(self._connection, lock=self._lock)`
  共享同一把锁。
- `backend/src/harness_application/sessions/titles.py`：`SqliteTitleJobStore` 接受可选 `lock`
  参数（独立使用时自建 RLock），10 个方法加 `@serialized`。
- `backend/src/harness_application/sessions/service.py`：`_release_admission` 对
  `journal.load_run`/`admission.complete` 增加 `StoreExecutorClosed`、`sqlite3.ProgrammingError`
  的明确跳过日志（关闭竞态不再产生 teardown traceback；durable settlement 语义不变）。
- 新增回归测试 `test_transcript_connection_access_is_serialized_across_threads`：
  写线程持续 `append_committed` 的同时在 loop 线程循环调用 `save_summary`/`session_title`，
  断言无异常且 40 条消息完整。修复后全量 `tests/harness` 1324 passed / 4 skipped /
  10 failed（10 项为其他会话并发修改 model/business/MCP adapter 导致的既有失败，与 P3 无关）。

## 3. 涉及文件及模块

| 文件 | 变更 |
|---|---|
| `backend/src/harness_core/runtime/cancellation.py` | 重写为 token 树（derive/detach/递归取消） |
| `backend/src/harness_core/runtime/engine.py` | 子 token 派生与 detach；trap A；父取消时禁止派生子 Run；`before_advance` 结算钩子 |
| `backend/src/harness_core/runtime/budget.py` | `settle_child` 有界结算 + 已知 token usage 累计 |
| `backend/src/harness_core/tools/scheduler.py` | `max_active_tools` 构造参数 |
| `backend/src/harness_core/runtime/ownership.py` | `_waiters` 计数与锁对象回收 |
| `backend/src/harness_application/sessions/service.py` | `_run_lock` 上下文管理器 + 6 处替换 |
| `backend/src/harness_host/config.py` | `tool_scheduler_max_active_tools` 配置字段与校验 |
| `backend/src/harness_host/composition.py` | 注入配置化 ToolScheduler |
| `backend/src/harness_application/sessions/serialized.py` | 新增：连接级事务互斥装饰器与 `new_lock()` |
| `backend/src/harness_application/sessions/sqlite_transcript.py` | 共享 RLock；28 个连接访问方法 `@serialized` |
| `backend/src/harness_application/sessions/titles.py` | title-job store 共享同一把锁；10 个方法 `@serialized` |
| `backend/src/harness_application/sessions/service.py` | `_release_admission` 关闭竞态显式处理 |
| `backend/tests/harness/integration/test_p3_concurrency_semantics.py` | 新增 14 个 P3 回归测试 |

## 4. Core 契约变更

- `CancellationToken` 增加父子派生语义；`cancel()` 从"设置事件"变为"幂等 + 向下传播"。
  符合 `CONTRACTS.md` 已规定的"取消只沿父→子单向传播"，并新增隔离/幂等/禁止新子 Run 约束。
- `RunBudgetTracker` 新增 `settle_child`；父 Run 的 durable `budget_snapshot` 现在会包含
  子 Run 已结算消耗（同一任务树预算），这是有意为之的持久化语义变更。
- `validate_journal_commit` 的 budget continuity 校验不变：结算只增加 used 计数，
  不改变 `max_*` 上限，因此不会触发"预算上限提升"违规。

## 5. API 契约变更

无新增 HTTP API；`HostConfig` 新增可选字段 `tool_scheduler_max_active_tools`（默认 4，
非法值在配置加载期拒绝），现有 JSON 配置不写该字段时行为与改造前一致。

## 6. 持久化 Schema 变更

无。`SCHEMA_VERSION` 保持 15；预算结算复用 `runs.state_json` 中的 `RunState.budget_snapshot`。

## 7. 新增及修改测试

新增 `backend/tests/harness/integration/test_p3_concurrency_semantics.py`（14 tests）：
（该文件在编辑过程中因一次 PowerShell 文本重写事故丢失换行，已按原语义与测试名重写；
行为断言与测试名保持不变。）

| 测试 | 覆盖 |
|---|---|
| `test_parent_cancel_propagates_to_all_descendants` | 父取消级联到子/孙 |
| `test_child_cancel_does_not_cancel_parent_or_siblings` | 子取消不反向、不影响兄弟 |
| `test_detached_child_is_no_longer_cancelled_by_parent` | detach 后解除联动 |
| `test_deriving_from_a_cancelled_parent_yields_cancelled_child_and_cancel_is_idempotent` | 已取消父不可派生可执行子 + 幂等 |
| `test_settle_child_is_clamped_to_the_bounded_parent_limit` | 有界维度结算不超父级上限 |
| `test_settle_child_sums_unbounded_dimensions_truthfully` | 无界维度真实累计，估算不上升为父级事实 |
| `test_ownership_lock_is_reclaimed_after_the_last_holder_leaves` | ownership 锁对象回收 |
| `test_ownership_keeps_one_lock_while_a_waiter_is_pending` | 等待者存在时不得重建第二把锁 |
| `test_service_reclaims_run_locks_after_short_runs` | 多次短 Run 后 `_run_locks`/waiter 清空 |
| `test_tool_scheduler_concurrency_limit_comes_from_configuration` | 调度器上限配置化 + 非法值拒绝 |
| `test_host_config_accepts_a_tool_scheduler_limit` | HostConfig 字段与校验 |
| `test_terminal_run_statuses_are_used_for_settlement_checks` | 结算只接受终态 |
| `test_cancelling_only_the_child_leaves_the_parent_running` | 运行时级：取消子 Run，父 Run 继续并成功观察到 CANCELLED 子结果 |
| `test_transcript_connection_access_is_serialized_across_threads` | P2b 回归：loop 线程与写线程并发访问 transcript 连接不产生事务冲突 |

既有测试无需修改；`test_child_run_recovery.py` 等父子 Run 恢复测试全部保持通过。

## 8. 实际测试命令与结果

所有命令在 `backend/` 下用 `backend/.venv/Scripts/python.exe` 执行（`uv run` 在本机沙盒中
因 uv cache 权限失败，见 P2 报告记录）。

| 命令 | 结果 |
|---|---|
| `python -m pytest tests/harness/integration/test_p3_concurrency_semantics.py -q -p no:cacheprovider` | 14 passed |
| `python -m pytest tests/harness/integration/test_{p3_concurrency_semantics,child_run_recovery,p2_nonblocking,p1_read_path,chat_retry_attempts}.py -q -p no:cacheprovider` | 46 passed |
| `python -m ruff check src/harness_application/sessions tests/harness/integration/test_p3_concurrency_semantics.py` | All checks passed |
| `python -m mypy src/harness_core/runtime/cancellation.py src/harness_core/runtime/budget.py src/harness_core/runtime/ownership.py src/harness_core/tools/scheduler.py src/harness_application/sessions/{serialized,sqlite_transcript,titles,service}.py` | Success: no issues found in 8 source files |
| `python .artifacts/sanitized/run_pytest.py tests/harness -q -p no:cacheprovider`（sanitized launcher 清理重复 NO_PROXY） | **1324 passed, 4 skipped, 10 failed in 81.64 s** |
| `python -m pytest tests/harness -q -p no:cacheprovider`（bench-b0 在 B3 前执行） | 1310 passed / 10 failed（同一批既有失败） |

10 项失败均为其他会话并发修改 `backend/src/harness_adapters/model/*`、
`backend/src/harness_adapters/business/*`、`backend/src/otakuneko_backend/mcp/*` 导致的既有失败
（`test_model_remaining_p0` ×3、`test_model_tools_p0` ×1、`test_batch09_streaming` ×1、
`test_batch12_mcp_read` ×5），与 P3 修改无关；P3 修改前基线同样为 10 failed。

## 9. Benchmark 原始结果路径

- B0：`.artifacts/benchmark/multi-run/B0/`（P1 改造前基线，不可覆盖）
- B1：`.artifacts/benchmark/multi-run/B1/`（P1 权威对比）
- B2：`.artifacts/benchmark/multi-run/B2/`（环境受污染，仅作参考）
- B2b：`.artifacts/benchmark/multi-run/B2b/`（P2 权威对比）
- B3：`.artifacts/benchmark/multi-run/B3/`（P3 冻结，**测量时含 2.5 的 P2b transcript 缺陷**：
  4 个 Run 任务因事务冲突被杀，B04 c8 / B06 c16 各 1 个样本 gate timeout，B05 c16 记录
  `terminal_state_inconsistencies=1`；tree_stability stable=true，attempt 1）
- B3b：`.artifacts/benchmark/multi-run/B3b/`（**P3 权威测量**：transcript 单写者修复后，
  manifest 28,234 / raw 69,710,391 / correctness 26,241 / environment 6,456 / report 25,375 B；
  tree_stability stable=false attempt=3，attempts 1–2 因其他会话修改 backend/src 被守卫丢弃，
  known_gaps 记录移动的树；B0/B1/B2/B2b/B3 未被改动）

### B3b 关键数据（per-run p50/p95 ms · runs/s · loop p95/p99 ms）

| 场景 | B2b | B3（含缺陷） | **B3b（权威）** |
|---|---|---|---|
| B01 c1 | 30.67/31.19 · 31.9 · 2.83/2.83 | 30.8/31.2 · 31.8 · 2.5/2.5 | **17.6/18.3 · 54.4 · 0.7/0.7** |
| B02 c16 | 390.31/416.90 · 35.2 · 4.66/7.75 | 396.2/438.5 · 35.9 · 3.4/6.4 | **195.9/209.2 · 71.0 · 10.2/12.8** |
| B03 c16 | 643.86/726.15 · 22.4 · 4.46/6.70 | 664.1/767.4 · 22.6 · 4.2/7.3 | **381.4/413.5 · 39.3 · 14.1/31.8** |
| B06 c16 | 443.03/549.21 · 33.5 · 7.93/26.39 | 365.6/382.2 · 39.3 · 11.3/15.9 | **367.0/393.8 · 40.0 · 12.5/14.3** |
| B09 2000 commit p50 | 23.42 ms | 23.03 ms | **24.02 ms** |
| B07/B08 稳态写事务 | 无 poll 驱动写 | 无 poll 驱动写 | **无 poll 驱动写（BEGIN Δ3/窗口，为延迟落地的 Run 提交）** |

B3b 全部预期修复确认：`cannot start a transaction within a transaction` 0 次（B3 4 次、B2b 8 次）；
`Cannot operate on a closed database` 0 次（B3 144、B2b 192）；样本错误/任务失败 0；
B05 c16 `terminal_state_inconsistencies` 0（B3 1）。B04/B05/B06/B12 由 PARTIAL 转为 PASS。
正确性：除 B0 以来既有的 `cross_run_message_pollution=60`（B02 c16 30 + B11 c16 30，基准
answer-fragment 误报）外全部为 0。

## 10. 相对 B0 变化

| 指标 | B0 | B3b（P3 权威） |
|---|---|---|
| B02 c16 loop lag p99 | 399.5 ms | **12.8 ms** |
| B03 c16 loop lag p99 | 361.2 ms | **31.8 ms** |
| B06 c16 loop lag p99 | 315.9 ms | **14.3 ms** |
| B02 c16 per-run p50 | 510.7 ms | **195.9 ms** |
| B09 500 events rows/commit | 373 | **127** |
| B09 500 events commit p50 | 16.87 ms | **6.86 ms** |
| B07/B08 长历史 SSE 稳态写事务 | 51/101 per poll（h=50/100） | **0** |
| B01 c1 runs/s | 24.6 | **54.4** |

P1（读路径写放大归零、增量事件、Journal 定向提交）与 P2（数据库写离循环、loop lag 下降）
的收益在 P3 树上完整保留；B3b 的吞吐与延迟也优于 B1，说明 P2b 的 transcript 串行化没有
引入长期开销。相对 B1 唯一退化是 B01 c1（17.6 vs 15.5 ms，约 13 %），属 executor hop 的
已知代价（P2 报告 §11 已归因）。

## 11. 相对上一阶段（B2b）变化

| 指标 | B2b | B3b | 说明 |
|---|---|---|---|
| B01 c1 throughput | 31.9 runs/s | 54.4 runs/s | +70 % |
| B02 c16 throughput | 35.2 runs/s | 71.0 runs/s | +102 % |
| B03 c16 throughput | 22.4 runs/s | 39.3 runs/s | +75 % |
| B06 c16 throughput | 33.5 runs/s | 40.0 runs/s | +19 % |
| B02 c16 per-run p50 | 390.3 ms | 195.9 ms | 约减半 |
| B02 c16 commit p50 | 29.04 ms | 21.14 ms | 队列等待下降 |
| B02 c16 loop lag p99 | 7.75 ms | 12.8 ms | 仍在 B1 的 1/18 |
| B09 2000 事件 | 23.42 ms | 24.02 ms | ±3 % |

提升主要来自 B3b 窗口内并发写线程受阻减少（transcript 串行化去除了事务冲突与重试）以及
运行环境波动；两者均如实记录，不以单一混合平均值替代。

## 12. 未解决问题

1. 子 Run 目前仍串行执行，因此 `Reserve` 语义未实现；并发派生子 Run 前必须先补齐原子预留。
2. 子 Run 结算需要额外 `journal.load_run(child_run_id)`；P2b 之后这是 loop 线程上的 WAL 读，
   已测量为轻量（<0.1 ms 量级），但未单列基准。
3. `RunExecutionOwnership` 与 `SessionService._run_locks` 的回收依赖"无 holder/waiter"判定；
   极端取消路径（等待者被取消后不恢复）已通过 finally 递减覆盖，但未做长跑 soak（P6）。
4. 工具资源冲突域仍为 owner 级 workspace；按业务资源细化属于 P4/P6 的扩展项，需
   Host 策略与可信 Capability Descriptor 支持。
5. B2b 期间遗留的 90 条 teardown "Cannot operate on a closed database" traceback 属 P2 结算
   与关闭竞态（不影响样本正确性），P3/P6 应继续观察并按需修复。

## 13. 对后续阶段影响

- P4 可直接复用 `tool_scheduler_max_active_tools` 的 Host 配置注入方式扩展
  `max_active_*` / `max_in_flight_*` 字段。
- P4.2 的"父子 Run 不产生资源准入死锁"依赖本阶段的独立 token 与结算语义。
- P6 的故障注入将复用本阶段的 token 树测试作为取消隔离基线。
- 长跑 soak 需要验证本阶段两处容器（`_locks`/`_run_locks`）在大量短 Run 后确实不增长。
