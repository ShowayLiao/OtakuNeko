# Batch07 — 幂等副作用与 unknown_outcome

**状态：PASS（本地锁定环境）。** 本批验证只使用独立 SQLite 合成效果账本；没有开放或调用真实业务写接口，也不声称跨服务 exactly-once。

## 规范与范围

开始实现前确认并读取以下基线：[`ARCHITECTURE.md`](../../ARCHITECTURE.md)、[`CONTRACTS.md`](../../CONTRACTS.md)、[`ADR-0001.md`](../../docs/adr/ADR-0001.md)、[`MIGRATION.md`](../../docs/migration/MIGRATION.md) 和当前 Batch01–16 计划。适用约束包括：Runtime 独占 Run 状态转换；工具经 Registry、参数 Schema、当前 Policy、审批和统一 Executor；身份取自可信上下文；副作用使用稳定 key；结果不确定时不得盲目重试；事件与日志不得泄露工具输出原文。新增语义记录于 `CONTRACTS.md` A.7，没有修改 ADR 的已接受架构决策。

## 实现

- Runtime 生成绑定 Invocation、能力/服务、版本、action、主体和 tenant 的稳定幂等 key。副作用能力必须声明幂等；独立 SQLite 合成账本拒绝 key 改参或跨 scope 复用。
- 增加 query/manual 两种核对模式。Query 结果须匹配 Invocation、输出 Schema 和大小上限；无效响应、Adapter 异常、超时、取消或无效副作用结果归为 unknown。
- Runtime 将 unknown 持久化并进入 `waiting_reconciliation`。确认成功只恢复原结果；确认未执行先写审计，再复验授权、已消费审批绑定、预算和 deadline，以原 Invocation/key 递增 attempt 重投。重投后再次 unknown 会等待新的核对，不沿用旧确认重复派发。
- `SessionService.reconcile_run` 将人工核对限制到已认证的 Run 所属主体与会话。取消等待核对的 Run 会保留原 intent 和 unknown 结果，不伪装回滚，也不再自动重投。
- 六个子进程 kill/restart 窗口覆盖 Intent 提交前后、效果提交前后、Result 提交前后；另验证响应丢失、unknown 重投、身份隔离、取消和审批过期后的只读查询。
- 新增 [`reconciliation.md`](../runbooks/reconciliation.md) 操作手册，并把 CI 与锁定批次门禁滚动到 Batch07。

## 独立 Review 后修复

- 缺少 Result 的恢复路径按实际 sequence 顺序提交 unknown 结果事件和核对审计事件。
- 若当前 Invocation attempt 高于持久化 UNKNOWN Result 的 attempt，重投前先结算崩溃留下的预算预留，避免终态 Run 仍有未结算预算。
- `SessionService.reconcile_run` 可从持久化核对审计找到已完成命令；Runtime 仍负责校验命令摘要，并返回终态结果。
- 查询返回 unknown 时若同时收到取消请求，Runtime 先持久化核对事实，再关闭工具 Step 并将 Run 置为 cancelled，保留原 intent 与 unknown Result。
- Fake SQLite 效果账本在每次操作后关闭连接，同时保留事务提交/回滚语义。

## 验收记录

| 检查 | 命令/结果 | 状态 |
|---|---|---|
| 锁定依赖同步 | `uv sync --locked`，退出码 0；25 个锁定包已就绪 | PASS |
| UV 累计门禁 | 在 `backend/` 执行 `uv run --locked python scripts/check.py --batch Batch07`，退出码 0 | PASS |
| Ruff lint / format | 门禁内执行 `ruff check` 与 `ruff format --check`，均退出码 0 | PASS |
| 类型检查 | 门禁内执行 `mypy src`，72 个源文件无错误，退出码 0 | PASS |
| 功能、合同、安全、架构回归 | 门禁内执行 `pytest tests/harness`，322 passed、2 个既定 skip，退出码 0；必需测试实际执行检查通过 | PASS |
| 构建与隔离安装 | wheel 构建、创建隔离 venv、`--no-index --no-deps` 安装及仓库外 `-I` 导入均退出码 0 | PASS |
| 差异空白检查 | `git diff --check`，退出码 0 | PASS |
| 远端 Actions | 本轮没有触发远端工作流 | NOT RUN |

## 故障矩阵

| 中断点/结果 | 恢复行为 | 合成效果数 |
|---|---|---:|
| Intent 提交前 | 没有已提交 Invocation 或外部效果；恢复后按已保存 Loop 意图正常派发 | 1 |
| Intent 提交后、效果前 | Query 确认未执行，重新授权后用原 Invocation/key 重投 | 1 |
| 效果提交后、响应前 | Query 确认成功，恢复结果，不重复执行 | 1 |
| Result 提交前 | Query 确认成功，补记核对与结果，不重复执行 | 1 |
| Result 提交后 | Journal 成功事实恢复，不重复执行 | 1 |
| 重投后再次 unknown | 保留 `waiting_reconciliation`，等待新的核对，不进行第三次派发 | 0（Fake 对应用例） |
| unknown 后取消 | Run 转 `cancelled`；intent 与 unknown 结果保留，不执行回滚或重投 | 1 |

## 限制与后续

远端 CI 尚未运行。Fake 账本只能证明测试中的 SQLite 和 Runtime 恢复路径；生产 Adapter 仍需映射目标业务服务可查询的 request key，并由业务服务执行资源授权。取消后 Run 为终态，unknown 结果保留供审计；本批未实现跨系统补偿或 exactly-once。下一批为 Batch08：Context 选择与 Compaction，本轮未开始。
