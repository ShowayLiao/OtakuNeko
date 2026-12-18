# P9 — 收敛与扩展装配复核报告

日期：2026-11-29
阶段：P9（迁移清单复核、全扩展 Host 装配、边界覆盖）
权威依据：[ADR-0030](../../adr/ADR-0030-harness-lifecycle-extensions.md)、[生命周期扩展契约 v1](../../contracts/harness-lifecycle-extensions-v1.md)、[P0–P10 实施路线](../superpowers/plans/2026-11-28-harness-lifecycle-extensions.md) 第 52、64–66 行、[迁移清单](../../migration/harness-lifecycle-extensions-migration.md)。

## 范围

1. 迁移清单逐项记录生产路径证据、等价测试、删除证据与历史兼容测试，并复核当前工作树与清单一致。
2. Host 测试装配同时接入 Approval Policy、Context Contributor、Completion Hook、Observer（含 Approval Reviewer 与 Pause Hook），通过同一内核完成认证、路由、调度与投影；确认 Core 主循环、ContextBuilder 选择算法、既有 Runtime 状态机与事务路径无需为本批追加修改。
3. 覆盖非法注册、结果冲突、异常、超时、取消、递归、配置隔离、版本变化、恢复、权限撤销与持久化故障；架构测试约束扩展对 Runtime、私有 Journal 及其他 Run 上下文的访问。

## 交付

| 组件 | 路径 | 说明 |
|---|---|---|
| 全扩展 Host 测试 | `backend/tests/harness/integration/test_p9_extensions_host.py` | 真实 `build_host` 同装配六类扩展；一次 Run 内完成审批、工具写入、贡献上下文、续跑、观察与暂停评估 |
| 扩展边界测试 | `backend/tests/harness/architecture/test_extension_boundaries.py` | 内核/端口 import 边界、内核方法签名、扩展请求契约不可变 |
| 迁移清单复核 | `docs/migration/harness-lifecycle-extensions-migration.md` | 每行生产入口 + 等价测试 + 报告链接；新增 P9 行记录复核范围与边界证据 |
| 路线勾选 | `docs/superpowers/plans/2026-11-28-harness-lifecycle-extensions.md` | 第 52、64–66 行已标记完成并链接本报告 |

## 行为验证

- **全扩展单内核**：`build_host` 同时注册 `recording-policy`（abstain）、Approval Reviewer（approve）、`project-background` Contributor、`completion-hook`（一次 continue，之后 accept）、`pause-policy`（abstain）与 `StandardTraceObserver`。一次 Run：3 次模型调用、1 次审批、1 次工具执行、1 次受限续跑；结果 SUCCEEDED，最终答复为续跑后的第二版；事件序含 `approval.review.started/applied`、`run.continued`、`tool.completed`、`run.completed`；`run.continued` payload 仅含索引/扩展身份/原因码，不含续跑指令；续跑指令只出现在下一次模型调用的系统消息中。
- **配置隔离**：未装配扩展的同构 Host 完成同一脚本 Run，无 `run.continued`，模型调用次数不受另一 Host 影响。
- **非法注册**：五类扩展各给一个缺协议方法的 handler，`build_host` 均在创建持久化目录前抛 `ValueError('invalid lifecycle extension: ...')`，`data_dir` 未创建。
- **依赖边界**：`harness_core/lifecycle` 与六个扩展端口不导入 `harness_adapters`、`harness_host`、`harness_application`、`sqlite3`、`harness_core.runtime`、`harness_core.state`、`harness_core.events`、`harness_core.loop`、`harness_core.tools`；内核公开方法不含 `session`/`journal`/`runtime`/`run_state` 参数；`ApprovalPolicyRequest`、`CompletionRequest`、`PauseHookRequest` 为 frozen 快照且不含 Journal/RunState 字段。

## 覆盖矩阵（跨阶段汇总）

| 要求 | 证据 |
|---|---|
| 非法注册 | 每个触发点的内核测试 + P9 五类 Host 拒绝 |
| 结果冲突 | approval.policy DENY 压过 review/人工（P3）、completion CONTINUE 与 ACCEPT 聚合（P7）、review escalated 与 applied（P3） |
| 异常/超时/坏结果 | reviewer、policy、contributor、completion、pause、observer 六个触发点各自隔离测试 |
| 取消 | pause 取消竞争（P6）、completion 采纳前取消（P7）、观察者/内核 CancelledError 传播（P8） |
| 递归 | 六触发点重入返回 REENTRANT 且记录诊断 |
| 配置隔离 | P9 双 Host 测试 |
| 版本变化 | Reviewer 身份/版本与证据复验（P3）、扩展注册版本记录 |
| 恢复 | P3 评审 started/resolved 崩溃窗口、P6 暂停重启、P7 续跑事实重放 |
| 权限撤销 | P5 allowlist 撤销、P8 capture revoke/过期 |
| 持久化故障 | P3/P6 SQLite 崩溃注入与故障矩阵套件 |
| Core 无需追加修改 | P9 全扩展场景只用 Host 装配与既有 Runtime/ContextBuilder/事务路径；本阶段未修改 Core 控制流 |

## 门禁

| 检查 | 命令 | 结果 |
|---|---|---|
| 定向门禁 | `pytest tests/harness/lifecycle tests/harness/architecture tests/harness/security/test_batch02_dispatch.py tests/harness/security/test_p4_auto_streaming.py tests/harness/security/test_p5_context_contribution.py tests/harness/security/test_p6_pause_run.py tests/harness/security/test_p7_completion.py tests/harness/integration/test_batch05_restart.py tests/harness/integration/test_p5_host_contribution.py tests/harness/integration/test_p8_standard_trace.py tests/harness/integration/test_p8_debug_capture.py tests/harness/integration/test_p8_trace_integrity.py tests/harness/integration/test_p9_extensions_host.py tests/harness/acceptance/test_batch10_standalone.py -q --basetemp .artifacts\pytest-tmp-p9gate -p no:cacheprovider` | 177 passed（11.92s） |
| 全量 | `pytest tests/harness -q --basetemp .artifacts\pytest-tmp-p9full -p no:cacheprovider`（移除代理变量后） | 1552 passed、4 skipped（137.47s） |
| Ruff | P9 新测试 `ruff check` / `ruff format` | All checks passed；格式化已应用 |
| mypy | `mypy src/harness_core src/harness_adapters src/harness_application src/harness_host src/otakuneko_backend` | 仅既有 `src/harness_host/tool_composition.py:119: Returning Any ... [no-any-return]`（233 files） |

## 已知限制与风险

- P9 Host 场景使用内置 synthetic 写工具与离线 Fake Model，不调用真实 Provider 或业务数据库；生产模型路径由既有适配器与 P4 流式测试覆盖。
- 扩展点仍无外部脚本/动态插件装配入口（明确在范围外）；所有扩展必须在 Host 启动时静态注册。
- 五个触发点的失败隔离依赖内核逐次 `wait_for` 超时；单次超时配置上限 60s，尚无全局预算耗尽观测（属 P8 Observer 可观察范畴）。
- `P10` 基准与最终对比尚未执行；本报告的 1552/4 数字是功能门禁，不是性能结论。

## 下一步

P10：按 P2 前冻结负载（B01/B02/B04/B07 × 并发 1/4/16，`--version-tag LifecycleP10 --compare LifecyclePreP2`）完成基准对比并保存报告；复核 `ARCHITECTURE.md`/ADR 状态与迁移清单的最终一致性，形成阶段总结。
