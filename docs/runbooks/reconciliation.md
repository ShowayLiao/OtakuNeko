# 副作用未知结果核对

Batch07 为外部副作用定义安全恢复流程。当前实现只使用独立 SQLite 合成账本；生产业务写入仍关闭。本手册描述应用层和 Runtime 的合同，不代表已有生产业务核对端点。

## 何时需要核对

当工具可能已产生副作用，但 Runtime 没有持久化到成功结果时，Run 会进入 `waiting_reconciliation`，并保存原 `Invocation` 与 `unknown_outcome`。这可能发生在效果完成后响应丢失、进程在效果提交后退出、工具调用超时或 Adapter 抛错时。

在 Run 保持等待期间：

- 不要创建另一个 Run 重做同一业务动作。
- 不要通过新 key 重试，也不要把 `unknown` 当作“未执行”。
- 取消 Run 不撤销效果；取消后原 unknown 结果仍留在 Journal，且不会自动重投。

## Query 核对

能力必须声明 `reconciliation_mode=query` 并配置 `ToolReconciliationPort`。Runtime 使用原 Invocation、可信上下文和当前 Policy 调用 `query_outcome`。Adapter 应以业务服务可查询的稳定 request key 或等价唯一标识查状态。

Runtime 只接受三种结论：

| 结论 | Runtime 行为 |
|---|---|
| `confirmed_succeeded` | 校验结果 Schema 和大小，记录核对审计及成功结果；不再次执行效果 |
| `confirmed_not_applied` | 先记录核对审计，再复验当前权限、审批、deadline 和预算；符合时用原 Invocation/key 重投 |
| `unknown` | 保留 `unknown_outcome` 与 `waiting_reconciliation`，不派发调用 |

查询异常、超时、返回其他 Invocation，或确认成功但结果不符合输出 Schema 时，都按 `unknown` 处理。Adapter 不得仅凭本地超时声称效果未执行。

## 人工核对

能力没有查询接口时，声明 `reconciliation_mode=manual`。由授权操作人员在权威业务服务、审计记录或业务方确认渠道检查原效果。只有证据足以确认结果时才可提交：

1. 核对身份、tenant、action、版本、原参数对应的业务对象及 Runtime 提供的 idempotency key。
2. 若业务方确认已成功，提交 `confirmed_succeeded` 和符合 output Schema 的安全结果。
3. 只有权威业务证据明确证明未执行时，才提交 `confirmed_not_applied`。Runtime 会复验当前授权、已消费审批绑定、deadline 和剩余预算，再决定是否以原 key 重投。
4. 证据不完整或互相矛盾时，提交/保留 `unknown`；不要重投。

应用层入口为 `SessionService.reconcile_run`。它从认证身份构造 actor，并核对 Run 所属会话、原请求与待核对 Invocation。命令还绑定 `expected_state_version` 和 `command_id`：相同 ID、相同内容可重放；改内容或过期状态版本会被拒绝。人工核对是可信操作员对业务证据的记录，不取代业务服务的资源权限检查。

核对来源、主体、命令摘要、Invocation 与结果摘要写入 `tool.reconciled` 审计事件；事件不包含工具输出原文。不要把凭据、原始 provider payload 或不必要的个人数据放进人工结果。

## 当前验证边界

Batch07 测试用独立合成效果数据库模拟幂等、效果前后进程退出以及响应丢失。通过这些测试仅证明该 Fake 和 SQLite Journal 的指定恢复路径，不证明不同生产系统间 exactly-once，也不开放真实业务写入。外部 Adapter 仍需映射可信 key，并由目标业务服务自行执行当前主体与资源授权。
## Batch10 Host command

The local CLI sends authenticated commands to `127.0.0.1` through the Control API. For `waiting_reconciliation`, inspect `status`, verify the synthetic ledger or authoritative service, then submit `reconcile` using the original Run, request ID, and current state version. Use `unknown` when evidence is incomplete; never treat a timeout as proof that the effect did not happen.
