# ADR-0022：单 Worker Run 执行归属、监督与恢复

- **日期**：2026-11-21
- **状态**：Accepted（运行时实现已落地，验收结果见 [Run 执行归属、监督与恢复报告](../reports/Run-Execution-Ownership-2026-11-21.md)）
- **规范**：[Execution Contract §8.8](../../CONTRACTS.md#88-run-执行归属与恢复)、[架构基线](../../ARCHITECTURE.md#故障恢复与重试的位置)
- **依据**：[ADR-0001 单 Worker 决策](ADR-0001.md)、[ADR-0015 Session 准入与补偿](ADR-0015-session-admission-and-transcript-recovery.md)、[ADR-0019 统一 Runtime](ADR-0019-unified-runtime-task-query-and-context.md)、[ADR-0011 BYOK](ADR-0011-frontend-held-credentials-byok.md)、[Batch05 恢复边界](../reports/Batch05.md)

## 背景

RunState、Checkpoint 与 Invocation Intent/Result 提供恢复证据。执行协程可能在提交 RunState 后退出，留下没有执行者的 `running` 记录。此时需要由独立的监督流程发现并处理。恢复所需的写入凭证、用户授权和外部效果证据可能在重启后缺失，因此由 Runtime 按 Journal 事实判定后续动作。

## 决策

1. **退出即检查。** 执行任务正常返回、抛出异常或被取消时，独立于该任务的监督流程读取 Journal。已提交的终态用于结果查询与投影补偿。合法等待保留原因和恢复触发条件。其余已接纳 Run 交给 Runtime 恢复。
2. **启动与周期扫描。** Host 在取得 Journal 的独占执行权后扫描持久记录，并按有界间隔重复扫描。完成通知丢失时，周期扫描会发现失去执行者的 Run。进程崩溃后，由后继进程的启动扫描接手。自动扫描、手动 Resume 和命令触发的续跑使用同一个按 Run ID 串行的执行权入口。接手前确认旧执行任务及其派发子任务已结束，或确认旧进程已退出。
3. **由 Journal 证据决定恢复动作。** Runtime 从已提交事实、Checkpoint、未决 Intent 和命令回执恢复，复验当前权限，沿用 Run ID 和预算。外部写入结果未知时以原 Invocation 和幂等键核对，确认未执行并重新授权后才允许重投。浏览器缺少 BYOK 凭据时提交可查询的 `interrupted` 及恢复原因，等待认证 Resume。确实无法继续且无待核对副作用时提交明确失败。

## 适用范围

覆盖同一 Runtime 执行的 Conversation、Task 和 Child Run。首期部署须确保每个 Journal 同时只有一个执行进程。若旧任务无法安全退出，由 Host 暴露健康故障并交给进程监督重启。自动接管依赖 Journal 可读取、执行进程可重启及监督流程可运行。用户交互、确认凭据或副作用核对可以等待其定义的外部事件。

多 Worker 需另行评审持久租约、单调执行代次，以及 Journal、Executor 和外部副作用边界对过期执行者的拒绝规则。状态 CAS 只约束 Journal 写入，外部效果仍须按原 Invocation 核对。

## 验收

- 注入工具收尾、模型响应提交和 Runtime 外层异常。进程保持运行时，验证退出通知和周期扫描均能发现并处理无人执行的 Run。
- 在准入持久化后、Intent 提交后、外部效果发生但结果未提交时、终态提交后分别结束进程。验证启动扫描保留同一 Run ID、预算、未决结果及命令回执。
- 覆盖通知丢失、Journal 暂时不可用、同一故障点复发和旧任务卡住。验证超时与健康信号、持久恢复次数上限，以及旧任务退出前的接管约束。
- 并发触发手动 Resume、取消和扫描。验证唯一执行者，覆盖缺少 BYOK 凭据、授权撤销、待输入、待审批、Child 依赖与待核对副作用。验证持久状态、查询及 SSE 一致。

验收使用 SQLite、Scripted Fake Model、Fake Tool 和受控故障注入。实施前按 [Contract §6](../../CONTRACTS.md#6-contract-change-process) 固化持久字段、状态投影、版本与兼容 fixtures。实施和测试结果以对应的 `docs/reports/` 报告为准。
