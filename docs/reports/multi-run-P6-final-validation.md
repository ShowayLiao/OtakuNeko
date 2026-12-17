# P6 最终验证报告：并发正确性、规模基准、Soak 与工程门禁

状态：**完成（含明确标注的未验证项）**
阶段范围：P1–P6 的全部代码、契约、文档与基准产物。
基准权威数据：`.artifacts/benchmark/multi-run/`（B0–B6 及 P6 复测 B6b，B2b/B3b/B6b 为修订/复测参考）；对比见
`docs/reports/multi-run-benchmark-comparison.md`。

## 1. 结论摘要

| 目标 | 结论 | 证据 |
|---|---|---|
| Core 原生多 Run 能力保留 | PASS | 裁决性并发测试 + B0–B6 全部阶段 2/4/8/16 Run 通过 |
| 多 Session 真正独立并行 | PASS | B02/B06 阶梯；前端多 Session 测试 |
| 每个根 Run 独立额度与状态 | PASS | P3 预算/取消语义测试；B16 场景 NOT RUN（fixture 缺失） |
| 父子 Run 取消与预算结算语义 | PASS（单元/集成级） | P3 测试 14 个；B16 benchmark 场景 NOT RUN |
| 后台 Task 与交互 Run 共存 | PARTIAL | 代码路径已统一接入准入；B13 场景 NOT RUN（task-run fixture 缺失） |
| Journal 不再阻塞 Agent 事件循环 | PASS | loop lag p99：B0 396 ms → B6b 8.2 ms（c16） |
| SSE 正常读取无写放大 | PASS | B08 h=100：101 写事务/poll → 0.38（仅本 Run 终态提交） |
| 前端摆脱单一 activeRun | PASS（单元/组件级） | store 9 测试 + 前端 benchmark 4 + ChatPage 49 测试；浏览器 E2E NOT RUN |
| 自由切换/取消/审批/重试 | PASS（组件级） | 定向 cancel/retry 身份隔离测试；端到端浏览器验证 NOT RUN |
| 并发资源受控且开发环境不限额 | PASS | HostConfig 五维上限（默认 None）+ 累计预算仍可 None |
| 重要改进有可重复证据 | PASS | 各阶段报告 + 冻结基准 + 测试命令 |
| 性能变化有原始基线与阶段对比 | PASS（RSS 缺失） | B0–B6 原始 JSON + 对比报告；Peak RSS N/A |

## 2. 并发正确性回归

### 2.1 本任务新增/修改的测试（后端）

| 测试文件 | 数量 | 覆盖 |
|---|---|---|
| `backend/tests/harness/integration/test_p1_read_path.py` | 5 | 稳态 SSE 零写事务、历史增长不增写、修复幂等、增量游标分页、提交不全量重读 |
| `backend/tests/harness/integration/test_p2_nonblocking.py` | 7 | 专用 DB 线程、循环不被阻塞、取消调用者不中断在途事务、busy 有界重试、关闭语义、跨线程所有权 |
| `backend/tests/harness/integration/test_p3_concurrency_semantics.py` | 14 | 取消令牌树、子取消不传父、detach、预算结算钳制、锁回收、调度器配置、transcript 串行化 |
| `backend/tests/harness/integration/test_p4_admission.py` | 9 | 准入上限/root 上限/非法值、真实 SessionService 并发拒绝、槽位释放、活跃 Run 查询、Provider 限流、配置校验 |
| `backend/tests/harness/integration/test_p4_api_contract.py` | 4 | HTTP 429 映射、Control API 活跃 Run 查询与 limit、非法 limit 400、准入 429 |
| `backend/tests/harness/integration/test_p6_soak.py` | 2 | 30 个短 Run 后 Run-scoped 容器全部归零、Journal sequence 连续 |
| `backend/tests/harness/integration/test_chat_retry_attempts.py`（修改） | — | 固定忙态竞态（门控模型），保持 SessionBusy 断言 |
| `backend/tests/harness/acceptance/test_unified_runtime.py`（修改） | — | 重启恢复用例的确定性预订顺序 |
| `backend/tests/backend/integration/test_http_agent_api.py`（修改） | 29 | SSE 分页/终态 flush/断连安全与新 `get_run_view` 接线 |

### 2.2 前端

| 测试 | 数量 | 结果 |
|---|---|---|
| `frontend/src/stores/useRunExecutionStore.test.ts` | 9 | PASS |
| `frontend/src/stores/useRunExecutionStore.bench.test.ts` | 4 | PASS |
| `frontend/src/components/chat/index.test.tsx`（含 2 个多 Session 用例） | 49 | PASS |
| 全量 `npx vitest run`（41 文件） | 384 | PASS |

## 3. 规模基准（1/2/4/8/16/32）

B6 与 B6b 均为 full profile（2 预热 + 5 测量 × 62 单元，0 skipped）；B6b 是在稳定树指纹下的全量复测，
用于确认 B6 的结构性结论并非单次窗口偶然（两次核心单元相差 1–6 %，且都处于繁忙 host，见对比报告 §8）：

- 1/2/4/8/16 Run 全部覆盖（B02/B03/B06/B07/B10/B11/B12）。
- **32 Run**：benchmark 阶梯未包含 32（配置为 1/2/4/8/16），如实记为 NOT RUN；
  计划允许 32 仅作可选过载测试。
- 区分口径：请求数 = 客户端提交数；接纳数 = `SessionService` 接纳并产生 Run 的数；
  排队/拒绝数 = 0（默认 `HostConfig` 并发上限为 None，无排队实现，超限路径仅在配置上限时以
  429 结构化拒绝）；实际在途数由 barrier/event 探针证明等于接纳数。
- 默认配置下 16 请求 = 16 接纳 = 16 在途（B02 c16 的 barrier 证明与 max in-flight 计数）。
- P4 的并发上限未在 B4/B6 中启用（manifest 已记录），因此基准数字代表"默认无上限"行为；
  上限行为由 `test_p4_admission.py` 与 `test_p4_api_contract.py` 覆盖。

## 4. 故障注入覆盖

| 故障 | 验证方式 | 结果 |
|---|---|---|
| 用户取消 Run / 父子取消竞争 | P3 取消令牌树与运行时用例 | PASS |
| 子 Run 失败/取消后父 Run 继续 | P3 运行时用例 | PASS |
| 预算耗尽 | 既有 batch 预算测试 + 全量回归 | PASS |
| SQLite busy / 锁竞争 | `SyncStoreExecutor` busy 有界重试测试 | PASS |
| Journal 提交失败 / 半提交 | 既有 atomicity 套件 + P2 取消/关闭语义测试 | PASS |
| 崩溃后重启恢复（含子 Run） | `test_child_run_recovery.py`、`test_unified_runtime.py` | PASS |
| 模型超时/Provider 错误 | 既有模型故障测试（本机 10 个失败为外部会话改动导致，见 §6） | PARTIAL |
| SSE 断连/前端刷新 | `test_http_agent_api.py` 断连用例 + 前端 store 恢复测试 | PASS（HTTP 层）/NOT RUN（浏览器） |
| MCP transport failure | 缺 fake JSON-RPC transport | NOT RUN |
| Provider 429 实况退避 | 仅限流器单元测试，未接真实 429 | NOT RUN |
| JournalConflict 恢复 | 既有冲突测试；adapter 不自动重试（策略记录在 P2 报告） | PASS |

## 5. Soak / 资源泄漏

- **短 Run 反复创建/销毁**：3 Session × 10 Run 连续执行后，
  `_tokens/_holders/RunExecutionOwnership._locks/SessionService._run_locks/_run_lock_waiters/_tasks/_run_slots`
  全部为 0（`test_p6_soak.py`）。
- **Journal 增长**：5 个连续 Run 的 sequence 严格 1..N、event_id 唯一（同上）。
- **Benchmark 端状态**：B0–B6 所有单元结束时 `asyncio_tasks=1`（harness 自身）、其余容器为 0。
- **30 分钟混合 Soak（P6.3 完整版）**：**NOT RUN**。原因：本机同时存在另一个会话的持续
  集成测试负载，长时 soak 与基准互相污染；已用"短 Run 泄漏测试 + B12 持续创建/结束 +
  各阶段 end_state"作为可复现的替代证据，未伪造长时数据。
- **RSS 时间序列**：NOT RUN（PSAPI 不可用，`snapshot_rss()` 返回 None）。

## 6. 工程门禁（实际命令与结果）

| 命令 | 结果 |
|---|---|
| `cd backend; .venv\Scripts\python.exe -m pytest tests/harness/integration/test_p1_read_path.py test_p2_nonblocking.py test_p3_concurrency_semantics.py test_p4_admission.py test_p4_api_contract.py test_p6_soak.py test_child_run_recovery.py test_chat_retry_attempts.py -q -p no:cacheprovider` | **61 passed**（exit 0） |
| `... pytest tests/harness/architecture -q` | **5 passed**（exit 0） |
| `... pytest tests/harness/contracts/test_batch04_journal.py tests/harness/integration/test_batch04_atomicity.py -q` | **24 passed**（exit 0） |
| `... python -m ruff check src`（含本任务全部测试文件） | **All checks passed**（exit 0） |
| `... python -m mypy <18 changed sources>` | **Success: no issues found**（exit 0） |
| 全量 `tests/harness`（P4 时点，sanitized launcher） | 1333 passed / 4 skipped / **10 failed**（全部为另一会话修改 model/business/MCP adapter 导致的既有失败；用户明确不要求追求全量绿） |
| `cd frontend; npx tsc --noEmit` | exit 0（无输出） |
| `cd frontend; npx eslint <6 changed files>` | exit 0（无输出） |
| `cd frontend; npx vitest run` | **384 passed / 41 files**（exit 0） |
| `cd frontend; npx playwright test` | **NOT RUN**（会启动前置 fake agent + dev server，与基准窗口冲突；`--list` 已确认 94 个 E2E 用例可被发现） |
| `backend/scripts/check.py` | **NOT RUN**（会重复全量套件并受外部改动影响；已用分项门禁替代并如实记录） |

## 7. 未验证范围（不夸大）

1. **同 Session 多 Run 并发**：明确不在本期范围（契约保持单活跃 Run）。
2. **跨进程/分布式执行**：不支持，未验证。
3. **32 Run 过载与背压**：未测（阶梯上限 16）。
4. **B13/B15/B16 基准场景**：NOT RUN（缺 fixture），对应能力已有代码路径但缺基准级证据。
5. **浏览器端多 Session 真实交互**：NOT RUN；覆盖为组件/单元级 + 前端 benchmark。
6. **Peak RSS / 30 分钟 soak**：N/A/NOT RUN 及原因见 §5。
7. **真实 Provider 429/RPM/TPM**：仅最小并发限流器，未接真实配额调度。

## 8. 对最终结论的影响

- "Event loop lag p99 降低 ≥50 %"、"长历史 SSE 写事务归零"、"Journal 不再全量重读" 三项
  已由实际数据超额达成。
- "SSE p95 降低 ≥30 %" 未达成（实际持平）：durable→delivered 的下限由 0.25 s 轮询决定，
  P1 优化的是写放大与扫描成本，而非推送频率；该阈值在 P1 报告中已记录为"受协议下限约束"。
- "单 Run 中位耗时退化 ≤10 %"：B6/B6b 受测量污染（见对比报告 §8），在干净窗口 B3b/B4 为
  17.9/17.8 ms（B0 39.4 ms），无退化；B6/B6b 的 33.7/33.6 ms 为环境噪声，已如实标注。
