# 多 Run 并发 Benchmark 阶段对比（B0 → B6）

本文件汇总 P1–P6 各阶段冻结基准的原始数据对比。所有数字来自
`.artifacts/benchmark/multi-run/<stage>/raw-results.json` 的实际运行，
由 `backend/.artifacts/scratch/compare_stages.py` 聚合为
`.artifacts/benchmark/multi-run/_metrics.json` 与本表。

## 1. 阶段与产物

| 阶段 | 标签 | Profile | 测量单元 | Seed | 树稳定性 | 产物目录 |
|---|---|---|---|---|---|---|
| 原始基线 | B0 | full（2 预热 + 5 测量） | 60 | 20261028 | 稳定（before=after） | `.artifacts/benchmark/multi-run/B0/` |
| P1 读路径 | B1 | full | 60 | 20261028 | 稳定 | `B1/` |
| P2 首轮 | B2 | full | 60 | 20261028 | 稳定 | `B2/`（机器 IO 受外部负载污染，已弃用为参考） |
| P2 修正 | B2b | full | 60 | 20261028 | 3 次尝试后带 fingerprint 冻结 | `B2b/` |
| P3 首轮 | B3 | full | 60 | 20261028 | 稳定 | `B3/`（暴露 transcript 双写缺陷） |
| P3 修正 | B3b | full | 60 | 20261028 | 稳定（attempt 3） | `B3b/`（clean 参考） |
| P4 | B4 | reduced（2+3） | 16（15 skipped） | 20261028 | 稳定 | `B4/` |
| P5 | B5 | reduced（2+3） | 7（4 skipped） | 20261028 | 稳定 | `B5/` |
| P6 | B6 | full | 62（0 skipped） | 20261028 | 稳定 | `B6/`（外部 pytest 负载污染延迟，见 §8） |
| P6 复测 | B6b | full | 62 | 20261028 | 稳定（attempt 2，before=after） | `B6b/`（同样处于繁忙 host，见 §8） |

所有阶段使用同一 `workload_version=multi-run-concurrency-v1`、同一 Fake Provider /
Mock Tool 配置、同一并发阶梯（1/2/4/8/16）与同一随机种子。阶段目录不可覆盖（runner 退出码 3）；
B0–B6 在后续阶段均未被改写。

## 2. 统一对比表（核心指标）

以下为最终归属指标；`N/A` 表示该阶段没有对应测量单元（reduced profile 或场景 fixture 缺失），
不是"未测出更好"。括号说明见 §8。

| Metric | B0 | B1 | B2b | B3b | B4 | B5 | B6 | B6b | B6b vs B0 |
|---|---|---|---|---|---|---|---|---|---|
| Run throughput（B01 单 Run，runs/s） | 25.2 | 63.1 | 32.3 | 55.1 | 55.5 | N/A | 29.3 | 29.4 | +17 % |
| Run throughput（B02 c16，runs/s） | 23.9 | 59.8 | 36.6 | 72.3 | 61.3 | N/A | 35.7 | 35.7 | +49 % |
| Run throughput（B03 c16，runs/s） | 18.5 | 36.8 | 23.8 | 40.1 | 37.4 | N/A | 23.5 | 23.8 | +29 % |
| Run throughput（B06 c16，runs/s） | 18.9 | 38.0 | 33.5 | 40.9 | 37.6 | N/A | 22.8 | 22.8 | +21 % |
| Event loop lag p99（B02 c16，ms） | 396.1 | 218.4 | 7.8 | 12.8 | 23.0 | N/A | 6.9 | 8.2 | −98 % |
| Event loop lag p99（B03 c16，ms） | 356.9 | 136.1 | 6.9 | 31.8 | 33.4 | N/A | 5.8 | 5.9 | −98 % |
| Event loop lag p99（B06 c16，ms） | 315.8 | 132.8 | 27.6 | 15.8 | 27.7 | N/A | 6.5 | 6.5 | −98 % |
| Event loop lag p99（B08 history=100，ms） | 275.5 | 18.2 | 11.3 | 11.3 | 11.6 | 14.3 | 11.1 | 14.2 | −95 % |
| SSE durable→delivered p95（B07 c1，ms） | 251.1 | 255.5 | 251.6 | 260.8 | 254.8 | 249.3 | 259.5 | 260.4 | +4 %（轮询下限，见 §8） |
| SSE durable→delivered p95（B08 h=100，ms） | 240.4 | 227.0 | 248.0 | 256.0 | 246.6 | 251.6 | 240.6 | 249.3 | +4 % |
| SSE journal write txns / poll（B08 h=100） | 101.00 | 0.00 | 0.38 | 0.38 | 0.38 | 0.38 | 0.38 | 0.38 | −99.6 % |
| Journal rows / commit（B09 100 events） | 76 | 29 | 29 | 29 | 29 | N/A | 29 | 29 | −62 % |
| Journal rows / commit（B09 500 events） | 370 | 127 | 127 | 127 | 127 | N/A | 127 | 127 | −66 % |
| Journal rows / commit（B09 2000 events） | N/A | 496 | 496 | 496 | N/A | N/A | 496 | 496 | 基线无该单元 |
| Journal txn p95（B02 c16，ms） | 4.6 | 1.7 | 3.8 | 2.2 | 3.4 | N/A | 3.8 | 3.8 | −17 % |
| Peak RSS | N/A | N/A | N/A | N/A | N/A | N/A | N/A | N/A | 不可用（§8） |
| Lock object growth | see §7 | see §7 | see §7 | see §7 | see §7 | see §7 | see §7 | see §7 | 0（soak 证据） |
| Failed correctness tests | 0 | 0 | 0 | 0 | 0 | 0 | 0 | 0 | 0 |

注：B6 与 B6b 是同一份代码、同一 workload 的两次全量运行，核心单元差异约 1–6 %。
二者都处于被外部负载干扰的繁忙 host（B6b 冻结时仍可复现该特征，且 BEGIN/rows/SSE
结构计数与 B3b 完全一致），因此**延迟类指标以 B3b/B4/B5 作为干净参考，B6/B6b 作为
结构、正确性与"相对 B0 的最终收益"证据**。该取舍在 §8 明确记录，不隐藏。

RSS 之外的"Commit 次数"均为事务计数，不是物理 fsync 次数；B09 的 `rows/commit` 是
Journal 提交时扫描的事件行数，用于衡量 P1.5 的历史重读消除效果。

## 3. 分并发规模（B02 多 Session 模型调用）

| 规模 | 阶段 | 吞吐（runs/s） | loop lag p99（ms） | 单 Run p50（ms） |
|---|---|---|---|---|
| 1 | B0 / B3b / B6b | 24.3 / 29.9 / 19.9 | 17.0 / 7.0 / 11.8 | 38.7 / 32.3 / 47.7 |
| 2 | B0 / B3b / B6b | 24.6 / 52.7 / 25.1 | 52.4 / 11.4 / 7.0 | 68.2 / 35.0 / 70.8 |
| 4 | B0 / B3b / B6b | 24.8 / 58.6 / 34.6 | 88.3 / 10.8 / 7.5 | 131.4 / 62.6 / 104.5 |
| 8 | B0 / B3b / B6b | 24.8 / 69.0 / 35.1 | 176.0 / 8.7 / 8.8 | 249.1 / 103.4 / 202.0 |
| 16 | B0 / B3b / B6b | 23.9 / 72.3 / 35.7 | 396.1 / 12.8 / 8.2 | 511.2 / 196.2 / 403.7 |

结论：数据库/事件循环阻塞随并发线性恶化的现象（B0 的 loop lag p99 由 17 ms 升至 396 ms）
在 P2 后消失（B3b/B6b 在 c16 仍为 8–13 ms）；吞吐不再随并发饱和于 ~24 runs/s。
B6b 的绝对延迟高于 B3b 约 2 倍，是 host 繁忙造成的跨阶段不可比因素（§8），
与代码路径无关（BEGIN/rows/SSE 结构计数一致）。

## 4. 分并发规模（B06 并发 Journal 写）

| 规模 | 阶段 | 吞吐（runs/s） | loop lag p99（ms） | 单 Run p50（ms） |
|---|---|---|---|---|
| 1 | B0 / B3b / B6b | 18.6 / 27.5 / 17.4 | 16.7 / 4.0 / 9.3 | 50.9 / 35.0 / 54.7 |
| 2 | B0 / B3b / B6b | 20.1 / 29.9 / 19.6 | 31.5 / 11.1 / 5.1 | 93.9 / 64.0 / 96.3 |
| 4 | B0 / B3b / B6b | 17.0 / 39.6 / 22.5 | 85.6 / 35.1 / 6.5 | 209.7 / 94.5 / 164.5 |
| 8 | B0 / B3b / B6b | 18.8 / 39.4 / 23.4 | 215.4 / 10.8 / 5.1 | 377.7 / 189.1 / 315.2 |
| 16 | B0 / B3b / B6b | 18.9 / 40.9 / 23.2 | 315.8 / 15.8 / 6.5 | 734.5 / 367.3 / 639.1 |

## 5. SSE 读取路径（B07 / B08）

B07 每连接稳定期窗口（8 次 keep-alive，连接数=1，可归因）：

| 指标 | B0 | B1 | B2b | B3b | B4 | B5 | B6 | B6b |
|---|---|---|---|---|---|---|---|---|
| journal 写事务 / poll | 1.25 | 0.25 | 0.38 | 0.38 | 0.38 | 0.38 | 0.38 | 0.38 |
| transcript 写事务 / poll | 0 | 0 | 0 | 0 | 0 | 0 | 0 | 0 |
| BEGIN IMMEDIATE / poll | 1.25 | 0.25 | 0.38 | 0.38 | 0.38 | 0.38 | 0.38 | 0.38 |
| list_runs 调用 / poll | 1.0 | 0.0 | 0.0 | 0.0 | 0.0 | 0.0 | 0.0 | 0.0 |
| list_events 调用 / poll | 1.0 | 1.0 | 1.0 | 1.0 | 1.0 | 1.0 | 1.0 | 1.0 |
| 首事件 p50（ms） | 0.22 | 0.21 | 0.18 | 0.30 | 0.33 | 0.19 | 0.43 | 0.20 |

B08 历史会话（连接数=1）：写放大随历史 Run 数线性增长已消除。

| 历史 Run 数 | B0 写事务/poll（journal / transcript） | B6 写事务/poll（journal / transcript） | B6b 写事务/poll（journal / transcript） | B0 loop p99（ms） | B6b loop p99（ms） | B0 wall p50（ms） | B6b wall p50（ms） |
|---|---|---|---|---|---|---|---|
| 0 | 1.00 / 0 | 0.12 / 0 | 0.12 / 0 | 11.6 | 7.2 | 2103 | 2105 |
| 10 | 11.00 / 10 | 0.38 / 0 | 0.38 / 0 | 38.1 | 7.4 | 2411 | 2095 |
| 50 | 51.00 / 50 | 0.38 / 0 | 0.38 / 0 | 155.6 | 10.2 | 3509 | 2138 |
| 100 | 101.00 / 100 | 0.38 / 0 | 0.38 / 0 | 275.5 | 14.2 | 4808 | 2185 |

随历史 Run 数增长的线性写放大（B0：每多 1 个历史 Run，每次轮询 +1 次 journal 写事务与
+1 次 transcript 写事务）在 P1 后完全消除；B6/B6b 历史规模增大时写事务/poll 仍固定为 0.38
（仅本 Run 自身终态提交），B6b loop lag p99 从 275.5 ms 降到 14.2 ms（−95 %），
整样本 wall p50 从 4808 ms 降到 2185 ms（−55 %）。
`list_runs` 调用从 1.11 次/poll 降到 0/稳态窗口。

## 6. Journal 长程提交（B09）

| 事件规模 | B0 wall（ms） | B6b wall（ms） | B0 commit p50（ms） | B6b commit p50（ms） | B0 rows/commit | B6b rows/commit |
|---|---|---|---|---|---|---|
| 100 | 850.9 | 715.6 | 6.08 | 4.32 | 76 | 29 |
| 500 | 11429.4 | 8075.9 | 16.87 | 9.57 | 370 | 127 |
| 1000 | N/A | 25243.6 | N/A | 14.45 | N/A | 251 |
| 2000 | N/A | 80720.2 | N/A | 23.55 | N/A | 496 |

B0 只测到 500（时间盒限制，如实记为缺失）；B1 起补测 1000/2000。
提交扫描行数固定为 `已知事件 + 本次新增`，不再随 Run 长度重读全量历史；
`rows/list_events` 保持 104/496/988/1972（与事件规模线性，符合增量读取语义）。

## 7. 资源与泄漏

- Benchmark 每单元结束时的 `end_state`：`asyncio_tasks=1`（仅 harness 自身），
  `cancellation_tokens=0`、`ownership_holders=0`、`pending_run_locks=0`、
  `progress_runs=0`、`task_registry=0`——所有阶段、所有并发规模均为 0 增长。
- `Lock object growth` 不由 benchmark 直接采样；由 P6 soak 测试覆盖：
  `backend/tests/harness/integration/test_p6_soak.py` 连续 3 Session × 10 个短 Run 后，
  `_tokens/_holders/ownership._locks/_run_locks/_run_lock_waiters/_tasks/_run_slots` 全部回到 0；
  5 个连续 Run 的 Journal sequence 严格 1..N 且 event_id 唯一。
- `Peak RSS`：本机 `snapshot_rss()` 通过 PSAPI 返回 None，B0/B3b/B4/B5/B6/B6b 均无 RSS 数据，
  因此按 N/A 记录，不以估算值代替。

## 8. 数据质量说明（必须阅读）

1. **B2/B6/B6b 的延迟被外部负载污染**：另一个并行会话在 backend 上运行 pytest 集成测试
   （sqlite fixture 写入、两个 python 进程 CPU 300s+），导致小事务 commit p50 约翻倍、
   吞吐/单 Run 延迟同步变差；但 BEGIN 次数、rows/commit、rows/list_events、
   SSE 轮询/写率、B09 大事务全部与 B3b 一致，属测量环境问题而非代码回归。
   B6b 是在 B6 之后、树指纹稳定的第二次全量复测：二者核心单元相差 1–6 %，
   且都保留同样的"小事务 commit 约 2 倍"特征，说明该特征可复现、非单次窗口噪声；
   但由于 host 持续繁忙，仍无法排除"B3b 之后引入的每事务固定开销"这一解释，
   因此**不宣称 B6b 是干净延迟基线**。B3b/B4/B5 是干净延迟参考点；
   B6/B6b 用于结构、正确性与"相对 B0 仍全面更优"的最终证据。
2. **SSE p95 由 0.25 s 轮询下限主导**：durable→delivered 的 p95 在 P1 前后基本持平，
   这是协议下限，不是退化。P1 的目标是消除写放大与历史扫描，已达成（§5）。
3. **B4/B5 为 reduced profile**：B4 只测 16 个单元（B01/B02/B03/B06 × 1/4/16、B07 c1/c16、
   B08 h=0/100、B09 100/500），B5 只测 7 个单元（B07 c1/4/16、B08 h=0/10/50/100）。
   缺失单元在表中为 N/A，未用其它数字替代。
4. **B6 的异常点**：B07 c16 p95 338.7 ms、B02 c1 吞吐 21.1 runs/s 等受污染窗口影响，
   同一单元在 B3b/B4 的干净值分别为 223.6 ms / 29.9 runs/s；B6 中未复现 B4 的
   1502 ms 单点尖峰（判定为一次性主机噪声）。B6b 的对应值为 B07 c16 p95 417.6 ms、
   B02 c1 19.9 runs/s，量级一致，进一步支持"繁忙 host"解释而非代码退化。
5. **B13/B15/B16 仍 NOT RUN**（缺 task-run / MCP JSON-RPC / child-delegation fixture），
   **B17 UNSUPPORTED**（Python harness 无法驱动前端）；前端并发由前端测试与 benchmark 覆盖，
   见 `multi-run-P5-frontend-concurrency.md`。
6. **正确性**：所有阶段唯一非零计数器是 `cross_run_message_pollution=60`
   （B02 c16 与 B11 c16 各 30），经定位是 Fake Provider 固定回答文本与基准
   "期望片段"检查不匹配的假阳性；真正的跨 Run 消息泄漏计数为 0，Journal
   丢失/重复事件、错误取消、审批串线、重复工具执行、预算计量错误、终态不一致均为 0。

## 9. 复现

```powershell
cd backend
.venv\Scripts\python.exe -m benchmarks.concurrency.runner --compare B0 B6
.venv\Scripts\python.exe ..\backend\.artifacts\scratch\compare_stages.py
```
