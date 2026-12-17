# Harness 生命周期扩展 P10 报告：冻结负载基准对比与收尾

- 日期：2026-11-29
- 阶段：P10（[实施路线](../../superpowers/plans/2026-11-28-harness-lifecycle-extensions.md) 第 67 行；ADR-0030）
- 前序：[P2](Harness-Lifecycle-Extension-P2.md)…[P9](Harness-Lifecycle-Extension-P9.md) 报告
- 基线：[P2 报告](Harness-Lifecycle-Extension-P2.md) 中的 `LifecyclePreP2` 冻结负载

## 1. 范围

按 P2 前冻结的并发负载重跑同一组场景，并与 P2 前的 `LifecyclePreP2` 实测结果比较，保存阶段实测报告；不新增功能，不改变既有验收门禁。P10 是 P2–P9 之后的收尾对比，历史读取回归与四类扩展生产接入已由 P9 覆盖。

## 2. 冻结负载与命令

负载与 P2 前完全一致：场景 `B01 B02 B04 B07`，并发 `1 4 16`，`--warmup 2 --repeat 5 --seed 20261028`，`full` profile；解释器为 `backend/.venv/Scripts/python.exe`。比较前移除本机 HTTP 代理环境变量（否则验收类 HTTP 场景会被代理干扰）。

```powershell
cd backend
uv run --locked python -m benchmarks.concurrency.runner `
  --scenario B01 B02 B04 B07 --concurrency 1 4 16 `
  --warmup 2 --repeat 5 --seed 20261028 `
  --artifacts-root .artifacts/benchmarks/harness-lifecycle `
  --version-tag LifecycleP10
```

产物：`backend/.artifacts/benchmarks/harness-lifecycle/LifecycleP10/{manifest.json,raw-results.json,correctness.json,environment.json,report.md}`；A/B 明细：[compare-pre-p2-vs-p10.md](../../backend/.artifacts/benchmarks/harness-lifecycle/LifecycleP10/compare-pre-p2-vs-p10.md)。

同时验证了 `--compare` 的两种调用：该参数是 `nargs=2` 的纯比较命令（不重跑）；传入版本目录可读取 `raw-results.json`。本仓库该 helper 的指标路径与当前 `aggregate_cell` 输出不一致（`journal_commit` 段已变为 `transaction_latency_ms`），直接调用得到全 `n/a`；上表因此用同一 `aggregate_cell` 聚合器对两份 `raw-results.json` 重新计算，保证 A/B 聚合口径与各阶段 `report.md` 一致。该 helper 的口径漂移记录为已知工具问题，不影响本阶段结论。

## 3. 运行标识

| 项 | LifecyclePreP2（A） | LifecycleP10（B） |
|---|---|---|
| git HEAD | `bcade8b584693056b3ca6504f6d81509474834ed` | 同左 |
| dirty 路径数 | 257 | 345（P2–P9 与在途工作） |
| code fingerprint | `c6d5b489…f6eff` | `37bbb607…2234b` |
| tree stability | stable（attempt 1） | stable（attempt 1） |
| 时间（UTC） | 2026-11-29T05:29:50Z | 2026-11-29T10:58:23Z |

两次运行位于同一 HEAD、同一机器与同一负载；B 侧 dirty 集合更大，包含 P2–P9 全部实现与本工作树其他在途改动。

## 4. 场景状态与正确性

| 场景 | 状态 | 说明 |
|---|---|---|
| B01 单跑问答 | PASS | — |
| B02 多会话并发模型调用 | PARTIAL | `c=16` FAIL：`cross_run_message_pollution: 30`，与基线相同 |
| B04 多跑慢 Mock 工具 | PASS | — |
| B07 多 SSE 长连接持续订阅 | PARTIAL | `c=4/c=16`：`model overlap not proven`，与基线相同 |

`correctness.json` 与基线逐项一致：只有 `cross_run_message_pollution = 30` 非零，其余 9 项为 0；未引入新的正确性差异。P10 运行的 exit code 为 1，原因仅是上述两个与冻结基线相同的 PARTIAL，不是 P10 新增失败；`stderr` 的 `durable settlement skipped: store closed run_id=b07-c16-r12` 是 B07 并发关闭期既有噪声，基线同类。

## 5. A/B 对比（p50；Δ = B − A）

| Cell | wall p50 (ms) | Δ% | per-run p50 (ms) | Δ% | loop p99 (ms) | journal commit p50 (ms) | Δ% |
|---|---|---|---|---|---|---|---|
| B01 c=1 | 20.280 → 37.331 | +84.1% | 20.018 → 37.016 | +84.9% | 1.335 → 1.948 | 1.020 → 2.581 | +153.2% |
| B02 c=1 | 27.878 → 54.695 | +96.2% | 26.578 → 51.904 | +95.3% | 3.585 → 4.112 | 0.979 → 2.405 | +145.6% |
| B02 c=4 | 75.139 → 124.763 | +66.0% | 70.960 → 114.359 | +61.2% | 13.027 → 3.883 | 1.272 → 2.937 | +130.9% |
| B02 c=16 | 249.021 → 485.396 | +94.9% | 226.617 → 433.046 | +91.1% | 13.960 → 7.482 | 1.262 → 2.724 | +115.8% |
| B04 c=1 | 110.506 → 142.940 | +29.3% | 108.588 → 139.889 | +28.8% | 16.304 → 14.561 | 1.439 → 2.520 | +75.1% |
| B04 c=4 | 192.598 → 266.914 | +38.6% | 186.945 → 258.384 | +38.2% | 13.668 → 15.562 | 1.796 → 3.179 | +77.0% |
| B04 c=16 | 488.022 → 740.623 | +51.8% | 472.481 → 695.476 | +47.2% | 21.367 → 11.192 | 1.758 → 3.131 | +78.2% |
| B07 c=1 | 2089.466 → 2073.772 | −0.8% | 20.896 → 21.139 | +1.2% | 12.158 → 7.360 | 1.567 → 2.629 | +67.7% |
| B07 c=4 | 2121.207 → 2157.160 | +1.7% | 56.131 → 60.228 | +7.3% | 13.842 → 7.055 | 1.984 → 2.848 | +43.5% |
| B07 c=16 | 2312.041 → 2745.396 | +18.7% | 195.874 → 259.579 | +32.5% | 11.457 → 9.632 | 1.934 → 3.627 | +87.5% |

写语句数/样本与吞吐明细见 [compare-pre-p2-vs-p10.md](../../backend/.artifacts/benchmarks/harness-lifecycle/LifecycleP10/compare-pre-p2-vs-p10.md)：各 cell 的写语句数与基线完全一致（如 B01 c=1 均为 46，B04 c=16 均为 1120），说明 Journal 写放大没有增加。

## 6. 结论与解释

1. B 侧全部 cell 的 `journal commit p50` 同时升高 43%–153%，且写语句数完全不变；B01 的每跑约 12 次提交，其 `+1.56ms/commit` 正好解释该 cell 约 +17ms 的 wall 增量。这是 SQLite 提交（fsync 路径）整体变慢，而非本批新增写路径。
2. B07（SSE 持续订阅，几乎不经过 P2–P9 的审批/暂停/完成/观测路径）也出现同量级提交变慢（+43%–88%），进一步指向两次运行之间的机器 IO/负载差异（05:29Z 与 10:58Z 同一 HEAD），而不是生命周期内核的局部开销。
3. 正确性计数与场景状态与基线逐项一致；P4 恢复流式、P7 续跑、P8 Observer 等路径未被 B01/B02/B04/B07 覆盖，因此本对比既不能证明也不能否定这些路径的开销。
4. 由于 pre-P2 代码不可从当前共享 dirty 树重建，无法在同一时刻做真正的 A/B 交错重测。**本阶段不把上述 wall 延迟差异认定为生命周期扩展引入的回归，也不声称性能已达标**；若后续需要性能验收，应在安静环境用独立 checkout 重建 pre-P2 树并重跑，或用 `LifecycleP10` 同环境复跑比较方差。

## 7. 总收尾

- P1 设计（ADR-0030 + 契约 v1）→ P2 注册/匹配/类型化调用内核 → P3 `approval.policy` 与审批事务/安全投影 → P4 auto 流式恢复 → P5 Context Contributor → P6 Pause/Wait/Resume → P7 Completion（ADR-0014 W10）→ P8 Standard Trace / Debug Payload Capture / Trace Integrity → P9 收敛与迁移清单复核 → P10 冻结负载对比，均已落地并留有阶段报告。
- 最终门禁：P8 定向 160 passed、P9 定向 177 passed；P9 全量 `tests/harness` 1552 passed / 4 skipped；mypy 仅剩既有 `src/harness_host/tool_composition.py:119 no-any-return`；ruff 对改动文件通过；前端 `pnpm typecheck` 与 574 项 vitest 通过（P3 投影切片）。
- 已知遗留：B02 c=16 `cross_run_message_pollution=30` 与 B07 `model overlap not proven` 为冻结基线既有状态；本机代理变量会让验收 HTTP 测试误报，验证前必须移除；P3 报告记录了一个既有的 MCP media projection 测试失败（他人未完成改动，非本批引入）；本工作树 192–345 个在途改动使 pre-P2 无法重建，性能对比结论以第 6 节限定为准。
- 范围外（按路线）：Inspector UI、外部脚本 Hook、动态插件发现、第三方生态；未在本批实现。
