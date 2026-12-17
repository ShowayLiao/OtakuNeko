# TODO：审批模式（Always ask / Risk-based / Auto-allow read / Deny）

- 状态：Proposed（安全敏感，实施前必须 ADR + Contract 修订）
- 来源：2026-11-03 Policy/Approval 分析
- 目标：在保持“模型/用户不能授予权限”的前提下，提供可配置的审批策略模式，而不是仅由能力定义隐式决定。

## 当前行为

`ToolPolicy.authorize` 只有三种结果：`allow` / `deny` / `require_approval`。
是否需要审批由 `requires_human_approval` 推导：

```
approval_policy_ref 非空
或 effect_class != READ
或 risk_class == HIGH
```

只读 + 低风险 + 无 approval policy 自动允许；写/高风险必须人工审批。没有 always-ask、auto-approve、allow-all 等可配置模式。

## 待定义的模式（名称可在 ADR 中调整）

- [ ] `always_ask`：所有工具调用进入审批，包括只读？需明确是否会破坏只读体验。
- [ ] `risk_based`：当前默认；只读低风险 allow，写/高风险 require approval。
- [ ] `auto_allow_read`：只读能力自动允许，所有有副作用能力仍审批。
- [ ] `deny_writes` / `deny_all`：拒绝写或全部工具调用（用于锁定/事故模式）。
- [ ] `break_glass_allow`（可选）：显式、短期、可审计的高风险放行；必须单独授权，不能由普通用户请求触发。

最终模式集合以 ADR 为准，不要求一次实现全部。

## 设计要求

- [ ] 模式来自**服务端可信策略配置**，不是用户输入、模型输出、Memory、ToolResult 或请求体字段。
- [ ] 模式纳入 `policy_version` / Checkpoint capability/policy fingerprint；模式变化必须使旧审批失效。
- [ ] `ApprovalRequest` / `validate_approval_binding` 继续绑定 run、invocation、principal、tenant、session、capability、arguments digest、resource digest 和 policy_version。
- [ ] `HIGH` risk 不能被静默自动放行；任何 break-glass 必须显式记录 actor、原因、到期时间和事件。
- [ ] 仍先执行 capability allowlist、scope、owner 检查；审批模式不能扩大授权范围。
- [ ] 缺审批策略、未知能力、缺 scope 仍然默认拒绝。
- [ ] 审批命令保持 idempotent：`command_id` 重放同内容返回 receipt，不同内容冲突。
- [ ] 审批过期、取消、拒绝、撤销、消费状态转换保持现有不变量。

## 验收 / 测试

- [ ] 伪造 mode 字段（用户/模型/请求体）不生效；只有可信配置能选择模式。
- [ ] 每种模式下：只读、写、高风险、未知能力、缺 scope、缺 approval policy 的决策矩阵测试。
- [ ] HIGH risk 在 auto/allow 模式下仍不能无审批执行。
- [ ] 模式变更后，旧 pending approval 被拒绝/撤销，不能继续执行。
- [ ] approve/reject/revoke/expire/cancel 的状态转换和事件仍通过现有安全测试。
- [ ] 审计事件不包含 reasoning、密钥或敏感 provider payload。

## 涉及文件

- `backend/src/harness_core/policy/authorization.py`
- `backend/src/harness_core/policy/approval.py`
- `backend/src/harness_core/runtime/approval.py`
- `backend/src/harness_core/runtime/engine.py`
- `backend/src/harness_core/contracts/approval.py`
- `backend/src/harness_core/contracts/tools.py`
- `backend/tests/harness/contracts/test_batch06_digests.py`
- `backend/tests/harness/acceptance/test_batch06_approval.py`
- `backend/tests/harness/security/test_batch06_tampering.py`

## 前置条件

- [ ] 先写 ADR（审批模式、威胁模型、审计与回滚）。
- [ ] 更新 CONTRACTS 的 Policy/Approval 语义。
- [ ] 明确 `policy_version` 与 Checkpoint/审批失效关系。
- [ ] 未经安全评审不得实现“完全允许”或自动放行写操作。
