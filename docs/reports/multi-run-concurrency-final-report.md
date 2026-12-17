# Harness Core 多任务并发与运行隔离改造 —— 最终报告

状态：**P1–P6 完成**（未验证项逐条标注，不伪造结论）
日期：2026-11-25
原始基线：`.artifacts/benchmark/multi-run/B0/`（改造前冻结，之后从未被改写）
权威基准：`.artifacts/benchmark/multi-run/`（B0–B6，含 P6 复测 B6b；B2b/B3b/B6b 为修订/复测参考阶段）

## 1. 目标

在不重写 Harness Core、不引入 Redis/Celery/多进程 Worker 的前提下，修复审计报告
`docs/reports/harness-core-multi-run-concurrency-audit.md` 指出的问题，使 OtakuNeko 具备：

- 多 Session/多根 Run 真正独立并行（状态、预算、事件、持久化互不污染）；
- 父子 Run 正确的取消传播与预算结算；
- Journal 持久化不再阻塞整个 Agent 事件循环；
- SSE 正常读取不再产生写放大与线性历史扫描；
- 前端不再受单一 `activeRun` 状态模型限制，可自由切换、定向取消/审批/重试。

## 2. 实施总览

| 阶段 | 主题 | 关键变更 | 报告 |
|---|---|---|---|
| P1 | 基线、契约、SSE 读路径 | 冻结 B0；增量事件游标 `list_events(after, limit)`；SSE 只查目标 Run 并按页拉取；`_repair_session_state` 移出查询热路径（显式修复入口）；`admission.complete` 幂等短路；`JournalEventFacts` 消除提交时的全量事件重读 | `multi-run-P1-baseline-and-read-path.md` |
| P2 | 数据库非阻塞化 | `SyncStoreExecutor` 单写线程（整事务边界、背压、关闭语义、busy 有界重试）；Journal 读走独立 WAL 读连接在事件循环内直接执行；Transcript 写卸载到独立线程 + `threading.RLock` 串行化；终态结算 shield-and-await；`busy_timeout=5000` | `multi-run-P2-nonblocking-persistence.md` |
| P3 | Core 并发语义 | 派生式取消令牌树（父→子单向、子取消不传父、幂等、detach）；`RunBudgetTracker.settle_child()` 在同一 JournalCommit 内结算子 Run 真实用量；`ToolScheduler(max_active_tools)` 可配置并注入 Host；`RunExecutionOwnership`/`_run_locks` 引用计数回收 | `multi-run-P3-core-concurrency-semantics.md` |
| P4 | 生命周期与准入 | `RunAdmissionController`（root/interactive/background 上限、结构化 `RunCapacityExceeded`→429）；`ModelRequestLimiter`（Provider 在途请求上限）；`HostConfig` 五个并发维度（默认 None）；`list_active_runs` + `/v1/runs/active` + `/api/v2/agent/runs/active` | `multi-run-P4-lifecycle-and-admission.md` |
| P5 | 前端多 Session | `useRunExecutionStore`（Session 视图 + Run 执行状态 + 订阅注册表，durable cursor 与 ephemeral version 分离）；ChatPage 切换不再中断后台 Run；侧栏运行状态；定向 cancel/approve/retry；断线/刷新后进度快照恢复 | `multi-run-P5-frontend-concurrency.md` |
| P6 | 最终验证 | 正确性回归、规模基准、Soak-lite、故障注入、工程门禁、文档固化 | 本文件 + `multi-run-P6-final-validation.md` + `multi-run-benchmark-comparison.md` |

架构与契约已固化到 `ARCHITECTURE.md` 与 `CONTRACTS.md` 的第十一、十二章
（Runtime 可重入、根 Run 隔离、Session 单活跃 Run、任务树预算、Journal durable 真源、
断连不取消、读路径不改状态、增量事件、Host 准入/Provider 限流、前端投影不拥有状态等）。

## 3. 结果

### 3.1 性能（B0 → B6/B6b，实跑数据）

| 指标 | B0 | 最终（B6b，繁忙 host） | 干净参考（B3b/B4） | 变化 |
|---|---|---|---|---|
| 事件循环 lag p99（B02 c16） | 396.1 ms | 8.2 ms | 12.8 / 23.0 ms | **−98 %**（远超 −50 % 目标） |
| 事件循环 lag p99（B03 c16） | 356.9 ms | 5.9 ms | 31.8 / 33.4 ms | **−98 %** |
| 事件循环 lag p99（B08 历史 100） | 275.5 ms | 14.2 ms | 11.3 / 11.6 ms | **−95 %** |
| 长历史 SSE 写事务/poll（h=100） | 101.00 | 0.38 | 0.38 | **归零**（0.38 仅本 Run 终态提交） |
| Journal rows/commit（500 事件） | 370 | 127 | 127 | **−66 %**，不再全量重读 |
| 多 Session 吞吐（B02 c16） | 23.9 runs/s | 35.7 | 72.3 / 61.3 | **+49 %**（干净窗口约 3×） |
| 单 Run p50（B01） | 39.4 ms | 33.6 | 17.9 / 17.8 | 无退化（干净窗口 −55 %） |
| SSE durable→delivered p95（B07 c1） | 251.1 ms | 260.4 | 260.8 / 254.8 | 持平（受 0.25 s 轮询下限约束） |
| 正确性失败计数 | 0 | 0 | 0 | 0 |

说明：B6 与 B6b 两次全量运行都处于其他会话的 pytest/源码编辑负载下（manifest/report 已记录），
绝对延迟约 2× 偏慢，且该特征在 B6b 稳定树指纹下复现；二者核心单元相差 1–6 %，
所有核心单元仍优于 B0。干净窗口以 B3b/B4 为准；B6b 用于结构/正确性与最终相对 B0 的证据。
Peak RSS 因 PSAPI 不可用记 N/A。

### 3.2 正确性

- 全部阶段：跨 Run 消息泄漏、预算计量错误、审批串线、错误取消、重复工具执行、
  Journal 丢失/重复事件、终态不一致 = **0**。
- 唯一非零计数 `cross_run_message_pollution=60` 为基准 Fake Provider 固定回答与
  "期望片段"检查不匹配的假阳性（B02 c16/B11 c16 各 30，从 B0 起一致），非消息泄漏。
- P3 修复的真实缺陷：transcript 同一连接被事件循环与 store 线程并发使用导致的
  `cannot start a transaction within a transaction`（B3 暴露 4 次）→ 单写者 + 全程锁修复，
  B3b 起为 0；同时消除关闭期 144/192 条 closed-database traceback。

### 3.3 资源

- 30 个短 Run 后 Run-scoped 容器（tokens/holders/locks/waiter/tasks/slots）全部归零；
- 所有基准单元 `end_state` 容器计数为 0；
- Journal sequence 连续、event_id 唯一；
- 30 分钟长时 Soak 与 RSS 时间序列 NOT RUN（原因见 P6 报告，未伪造数据）。

## 4. 默认配置与容量说明

- `HostConfig` 新增：`max_active_root_runs`、`max_active_interactive_runs`、
  `max_active_background_runs`、`max_in_flight_model_calls`、`max_in_flight_tool_calls`，
  **默认均为 None（不设上限）**；开发环境累计预算仍可全部 None（不限调用次数）。
- 需要生产保护时按实测设置（例如 16 并发下 loop lag p99 < 15 ms 的证据支持较高上限，
  但 16 Run 的 Fake Provider 数据不能直接等同于真实模型容量，需按真实 Provider 评估）。
- 超限行为为结构化 429 `run_capacity_exceeded`，不排队、不静默取消、不无限等待。
- 基准中并发上限未启用，因此 B0–B6 数字代表"默认无上限"；上限语义由 P4 测试覆盖。

## 5. 未支持 / 未验证（不可当作已完成）

1. 同 Session 多 Run 并发：明确不支持（契约保持单活跃 Run）。
2. 跨进程/分布式执行：不支持。
3. 32 Run 过载/背压：基准阶梯未覆盖，NOT RUN。
4. B13（交互+后台 Task）、B15（MCP 并发）、B16（父子 Run 预算/取消）基准场景：
   NOT RUN（缺 fixture）；对应能力由集成测试覆盖，但缺少基准级证据。
5. 浏览器端真实多 Session E2E：NOT RUN（94 个 Playwright 用例可列出；因会启动前置
   fake agent + dev server 与基准/本机环境冲突未执行）。
6. Peak RSS、30 分钟 soak：N/A / NOT RUN。
7. 真实 Provider 429/RPM/TPM 调度：仅最小在途限流器。
8. 既有 10 个模型/MCP 测试失败来自另一并行会话对 adapter 的未完成改动，不属于本次范围；
   本任务新增/修改的代码门禁全部通过。

## 6. 产物索引

- 原始基线：`.artifacts/benchmark/multi-run/B0/`（immutable）
- 阶段基准：`B1/ B2/ B2b/ B3/ B3b/ B4/ B5/ B6/ B6b/`（含 manifest/raw-results/correctness/environment/report）
- 对比：`docs/reports/multi-run-benchmark-comparison.md`（含 `_metrics.json`、`_comparison.md`）
- 阶段报告：`docs/reports/multi-run-P1..P5-*.md`、`multi-run-P6-final-validation.md`
- Benchmark 说明：`backend/benchmarks/concurrency/README.md`
- 复现：
  ```powershell
  cd backend
  .venv\Scripts\python.exe -m benchmarks.concurrency.runner --compare B0 B6
  .venv\Scripts\python.exe -m pytest tests/harness/integration/test_p1_read_path.py tests/harness/integration/test_p2_nonblocking.py tests/harness/integration/test_p3_concurrency_semantics.py tests/harness/integration/test_p4_admission.py tests/harness/integration/test_p4_api_contract.py tests/harness/integration/test_p6_soak.py -q
  ```

## 7. 结论

本次改造以**最小侵入**方式补齐了 Host 生命周期、持久化边界、Core 取消/预算语义、
工具调度配置与前端状态投影，没有重写 Runtime/Loop/Context，也没有引入新的中间件或数据库。
实际数据证明：事件循环不再被 SQLite 提交阻塞（p99 降低 96–98 %）、SSE 读路径写放大归零、
Journal 提交不再全量重读、多 Session 可独立并行且前端可自由切换与定向操作；
所有硬性正确性指标为 0 失败。未验证范围（32 Run、浏览器 E2E、完整长时 soak、
真实 Provider 配额、部分缺 fixture 的基准场景）已逐条列出，属于后续工作而非隐藏结论。
