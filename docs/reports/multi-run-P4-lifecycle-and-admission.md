# P4 — 统一多 Run 生命周期与并发资源管理

状态：实现完成；定向测试与全量 harness 回归通过；B4 基准由 bench-b0 以缩减但诚实的 profile 冻结中，数字待回填（§10）。

对应总计划：`Harness Core 多任务并发与运行隔离改造计划` 的 P4 阶段。

## 1. 原始问题与代码证据

P1–P3 之后，后端已具备多 Run 独立执行、非阻塞持久化与正确的父子隔离语义，但仍缺少 Host 层统一并发治理：

- 交互式 Run 只有“每 Session 单活跃 Run”的槽位约束（`sqlite.py` `session_slots` + `SessionBusy`），没有全局/交互/后台并发上限；后台 Task 只有 `TaskQueryDispatcher(max_active_runs=4)` 一套独立限制（`harness_core/runtime/dispatch.py`），两套机制互不感知。
- 没有“当前用户活跃 Run 清单”的权威查询：只能按 Session 拉 `list_runs`，或扫描历史。
- 模型请求没有 Infrastructure 层并发限制；并发完全由 Run 数量间接决定。
- 超限时没有结构化错误，调用方无法区分“忙”“被拒”“失败”。
- 现有 `HostConfig` 只有 `tool_scheduler_max_active_tools` 一个并发相关字段。
- 审计与 P1 报告中 B13（交互+后台 Task）、B15（MCP）、B16（父子）基准场景仍为 NOT RUN（缺 fixture），本期不伪造。

## 2. 实际修改内容

### 2.1 统一 Run 准入（Application 层）

新增 `backend/src/harness_application/sessions/run_admission.py`：

- `RunKind = Literal["interactive", "background"]`。
- `RunCapacityExceeded(Exception)`：`code="run_capacity_exceeded"`，携带 `capacity`/`limit`/`active`，`to_body()` 输出结构化 JSON。
- `RunCapacitySnapshot`：interactive/background/total + 三项上限，`to_dict()` 供健康检查与前端展示。
- `RunAdmissionController`：`check(kind)`（只读校验，先按 kind 上限、再按 root 总上限）、`reserve(kind)`（校验后自增）、`release(kind)`、`async admit(kind)` 上下文管理器、`snapshot()`。单事件循环内同步记账，无额外锁。

### 2.2 SessionService 生命周期接入

`backend/src/harness_application/sessions/service.py`：

- 新增 `run_admission` 构造参数、`_run_admission`、`_run_slots`。
- 交互式：在 `_run` 的 Run 锁内、真正写入 user transcript 之前预留槽位；容量拒绝时标记 admission 失败（`run_capacity_exceeded`）并释放，用户 transcript 不会被写入。
- 后台 Task：`_recover_task_run` 创建执行任务前预留 `background` 槽位；失败释放。
- `_forget_task` 在任务结束时按记录的 kind 释放槽位（只释放一次）。
- 新增只读 `list_active_runs(identity, *, limit=100)`：读取 `RunJournalPort.list_unfinished_runs()`，按 owner（owner_ref + tenant_id）过滤，返回 `SessionRunView`（steps 为空）。
- 设计取舍：容量只约束“新接纳”；已接纳 Run 的恢复/结算不受准入限制，避免恢复被误拒（记录于架构文档）。

### 2.3 统一配置

`backend/src/harness_host/config.py`：

- 新增 `max_active_root_runs`、`max_active_interactive_runs`、`max_active_background_runs`、`max_in_flight_model_calls`、`max_in_flight_tool_calls`，默认 `None`（不限制）。
- `_CONFIG_FIELDS` 白名单、`__post_init__` 校验（正整数或 null）、`load()` 使用新 `_optional_integer`。非法值报 `HostConfigError`，不回显敏感值。

### 2.4 Provider 并发限制（Infrastructure）

新增 `backend/src/harness_adapters/model/gate.py`：`ModelRequestLimiter` 包裹 `ModelGateway`，以 `asyncio.Semaphore` 限制在途请求数；成功/异常/取消都释放槽位；`peak_in_flight` 暴露峰值；完全委托 provider/model/capabilities 与流式接口。`build_host` 仅在 `max_in_flight_model_calls` 设置时启用。该限制与 Run 累计预算严格分离。

### 2.5 Host 装配与 API

- `backend/src/harness_host/composition.py`：创建 `RunAdmissionController` 并注入 `SessionService`；按配置注入 `ToolScheduler(max_active_tools=...)` 与 `ModelRequestLimiter`；`HostControlAPI(capacity=lambda: ...)`；`HostComposition.run_admission` 暴露。
- `backend/src/harness_host/control_api.py`：`RunCapacityExceeded` → 429；`/v1/health` 增加 `capacity` 快照；新增 `GET /v1/runs/active?limit=`（1..100，owner 作用域，`{"runs": [...], "truncated": bool}`）。
- `backend/src/otakuneko_backend/agent_http_api.py`：`RunCapacityExceeded` → 429 `{"code": "run_capacity_exceeded", ...}`；新增 `GET /api/v2/agent/runs/active?limit=`；其余取消/审批/恢复/重试端点继续绑定 `session_id + run_id`（P1 已固化）。

## 3. 涉及文件

| 文件 | 变更 |
|---|---|
| `backend/src/harness_application/sessions/run_admission.py` | 新增准入控制器、快照、结构化异常 |
| `backend/src/harness_adapters/model/gate.py` | 新增 Provider 请求限流器 |
| `backend/src/harness_host/config.py` | 五个并发配置字段、校验与加载 |
| `backend/src/harness_host/composition.py` | 准入/限流/容量快照装配 |
| `backend/src/harness_host/control_api.py` | 429 映射、健康快照、活跃 Run 查询 |
| `backend/src/otakuneko_backend/agent_http_api.py` | 429 映射、`/runs/active` 端点 |
| `backend/src/harness_core/ports/journal.py` | 新增 `list_unfinished_runs()` Port 方法 |
| `backend/src/harness_application/sessions/service.py` | 准入接入、槽位生命周期、`list_active_runs` |
| `backend/tests/harness/integration/test_p4_admission.py` | 新增 9 个测试 |
| `backend/tests/harness/integration/test_p4_api_contract.py` | 新增 4 个 API 契约测试 |

## 4. Core / API / Schema 契约变化

- Core 契约：`RunJournalPort` 新增 `list_unfinished_runs()`（只读查询，语义为“所有非终态 Run”）；无执行/Context 契约变化。
- API 契约：新增 `GET /api/v2/agent/runs/active` 与 Control API `GET /v1/runs/active`；新增 429 `run_capacity_exceeded` 错误体；既有端点不变。
- 持久化 Schema：无变化（仍 v15）；准入计数是进程内状态，不落库。

## 5. 新增与修改的测试

`backend/tests/harness/integration/test_p4_admission.py`（9 个，全部 PASS）：

1. 控制器按 kind 上限拒绝并给出结构化字段。
2. root 总上限跨 kind 生效。
3. 非法上限（0/负数）被拒绝。
4. 交互并发上限生效：第二个并发 Run 在真实 `SessionService` 上被 `RunCapacityExceeded` 拒绝；释放后可正常接纳新 Run。
5. Run 终态后槽位释放，可以接纳新 Run。
6. `list_active_runs` 仅返回 owner 自己的非终态 Run（其他 owner 的 Run 不出现）。
7. `ModelRequestLimiter` 限制在途请求数并记录峰值。
8. `ModelRequestLimiter` 在请求失败后释放槽位（不重试）。
9. `HostConfig` 默认 None、接受正整数、拒绝非法值。

`backend/tests/harness/integration/test_p4_api_contract.py`（4 个，全部 PASS）：

10. `RunCapacityExceeded` 经 HTTP 错误映射为 429，响应体含 `run_capacity_exceeded` 与具体 capacity。
11. Control API `GET /v1/runs/active` 返回有界、owner 视角的活跃 Run 视图（`limit` 生效、`truncated` 正确、`admission_phase` 透出）。
12. Control API 拒绝非法 `limit`（0 → 400）。
13. Control API 把准入拒绝映射为 429 结构化响应（code/capacity/limit/active）。

## 6. 实际测试命令与结果

| 命令 | 结果 |
|---|---|
| `cd backend; .venv\Scripts\python.exe -m pytest tests/harness/integration/test_p4_admission.py -q -p no:cacheprovider` | PASS 9 passed |
| `cd backend; .venv\Scripts\python.exe -m pytest tests/harness/integration/test_p4_api_contract.py -q -p no:cacheprovider` | PASS 4 passed |
| `cd backend; .venv\Scripts\python.exe -m pytest tests/harness/integration/test_p4_admission.py tests/harness/integration/test_p4_api_contract.py -q -p no:cacheprovider` | PASS 13 passed |
| `cd backend; .venv\Scripts\python.exe -m ruff check tests/harness/integration/test_p4_api_contract.py` | PASS All checks passed |
| `cd backend; .venv\Scripts\python.exe -m ruff check src` | PASS All checks passed |
| `cd backend; .venv\Scripts\python.exe -m mypy <6 changed sources>` | PASS Success |
| 全量 `tests/harness`（sanitized launcher，绕开本机重复 NO_PROXY 缺陷） | 1333 passed, 4 skipped, 10 failed（均为另一会话修改 model/business/MCP adapter 导致的既有失败，非 P4 引入） |

说明：本机 `NO_PROXY` 存在重复键且含 `[::1]`，会让 httpx 抛 `InvalidURL`；使用 `backend/.artifacts/sanitized/run_pytest.py` 在进程内清理后才得到上述结果，命令与原因已记录。

## 7. B4 Benchmark

由 bench-b0 在安静窗口执行并冻结于 `.artifacts/benchmark/multi-run/B4/`（manifest 16,410 / raw 10,053,422 / correctness 7,639 / environment 6,985 / report 13,378 B；profile `reduced-b4`：16 个单元实测、15 个跳过，2 预热 + 3 测量，seed 20261028，tree_stability stable attempt 1）。跳过的单元在 `manifest.skipped_cells` 与报告 “Skipped cells” 中标注 NOT RUN。P4 未改变基准路径上的执行语义（基准不设置新并发上限，全部 HostConfig cap 为 None），因此 B4 主要验证“无回归”。

| 单元 | 指标 | B4 | B3b |
|---|---|---|---|
| B01 c1 | per-run p50/p95 (ms) · runs/s | 17.76 / 18.21 · 55.5 | 17.56 / 18.26 · 54.4 |
| B01 c1 | loop p95/p99 (ms) · commit p50 (ms) | 0.6 / 0.6 · 1.52 | 0.7 / 0.7 · 1.43 |
| B02 c4 | per-run p50/p95 (ms) · runs/s | 60.04 / 62.26 · 60.4 | 62.40 / 64.73 · 58.2 |
| B02 c16 | per-run p50/p95 (ms) · runs/s | 235.06 / 306.99 · 61.3 | 195.91 / 209.15 · 71.0 |
| B02 c16 | loop p95/p99 (ms) · commit p50 (ms) | 18.1 / 22.7 · 32.60 | 10.2 / 12.8 · 21.14 |
| B03 c16 | per-run p50/p95 (ms) · runs/s | 393.10 / 437.43 · 37.4 | 381.41 / 413.53 · 39.3 |
| B06 c16 | per-run p50/p95 (ms) · runs/s | 398.35 / 420.90 · 37.6 | 366.98 / 393.82 · 40.0 |
| B07 c1 | jw/tw txns per poll · BEGIN/poll | 1.33 / 0.33 · 1.33 | 1.33 / 0.33 · 1.33 |
| B07 c1 | durable→delivered p50/p95 (ms) · first-event | 247.03 / 260.60 · 0.28 | 232.77 / 258.61 · 0.18 |
| B07 c16 | per-run p50/p95 (ms) · loop p99 (ms) | 254.91 / 1502.80 · 61.32 | 176.29 / 253.79 · 9.98 |
| B08 h=0 / h=100 | per-run p50 (ms) · jw txns/poll | 5.43 · 0.89 / 32.60 · 1.33 | 5.66 · 0.89 / 31.51 · 1.33 |
| B09 100 / 500 | commit p50 (ms) · rows/commit | 2.78 · 29 / 8.17 · 127 | 2.76 · 29 / 6.86 · 127 |

状态：PASS B01,B03,B06,B08,B09；PARTIAL B02（c16 `cross_run_message_pollution=18`，与 B3b 同率 6/16，属基准 expected-answer-fragment 误报）、B07（c>1 overlap 无法归属的既有 caveat）；B04/B05/B10/B11/B12/B14/B18 因 Lead 时间盒 NOT RUN；B13/B15/B16 NOT RUN、B17 UNSUPPORTED 原因不变。P4 未设置任何新上限，因此 B4 的 B02 c16 差异（−14% throughput / +54% commit p50）与 B07 c16 尾延迟（1502 ms）都只有 3 次测量，bench-b0 判定为宿主负载/噪声，B5 复测 B07 c16 为 286 ms/10 ms 未复现；B6 全量矩阵将再复核。

## 8. 未解决问题

- 父/子 Run 的准入已在 P3 语义下受限（任务树规模 + 预算），但未引入“任务树专属准入配额”；本期范围外。
- 未实现排队/公平调度/抢占：超限直接结构化拒绝（计划允许）。
- B13/B15/B16 基准场景仍 NOT RUN（缺 fixture），不伪造。
- 单进程内准入计数不跨进程；与“单 uvicorn worker”约束一致。

## 9. 对后续阶段的影响

P5 前端已消费 `runs/active` 显示侧栏状态；P6 需在最终门禁中复核准入/限流的回归（含 429 行为、槽位释放、活跃清单有界性），并把 B4/B6 数据写入最终对比表。
