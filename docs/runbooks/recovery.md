# Run 恢复

Batch05 通过 SQLite Journal checkpoint 支持单 Worker 的进程重启恢复。恢复操作由应用层 `SessionService.resume_run(identity, run_id, original_request, policy=...)` 发起；每次都需要新的认证身份和原始 `RunRequest`。服务校验 Session owner、租户、请求摘要和当前权限，再由 Runtime 验证 Checkpoint 与 Journal。

## 恢复前检查

1. 使用持久化 SQLite Journal 和 Session admission。`InMemoryRunJournal` 与 `InMemoryRunAdmission` 只在本进程有效，不能用于跨进程恢复。
2. 确认只有一个 Worker 打开该 Harness 数据库。Batch05 不实现多 Worker fencing。
3. 重新认证调用者；按原 `run_id`、原 `session_id` 和原始请求内容调用恢复入口。不得从 Checkpoint 重建身份或权限。
4. 保持原始绝对 UTC deadline。恢复不会延长 deadline；等待审批也会消耗 deadline。
5. 确认当前 Loop strategy、policy version 和所有可见 capability 定义与 Checkpoint 记录一致。任一版本或定义变化都会拒绝恢复。

## 支持的边界

| 崩溃位置 | 恢复行为 |
|---|---|
| Run started 后、模型调用前 | 从持久化 Loop 初始状态继续。 |
| 模型响应与 Checkpoint 已提交后 | 从保存的结构化 Decision 继续，不重复该模型调用。 |
| ToolResult 与 Checkpoint 已提交后 | 从 Journal 的 invocation/result 重建 Observation，不重复已完成的工具步骤。 |
| Run 终态提交后 | 只读取已提交的结果，不重新调用模型或工具。 |
| 模型调用开始后、响应未提交 | 原调用按结果未知处理并计入已用预算。默认不重试；只有显式设置 `RecoveryPolicy(retry_unknown_model_call=True)` 且剩余预算充足时，才以新的 `model_call_id` 发起一次新调用。 |
| 工具调用开始后、结果未提交 | 仅当当前定义同时标记为 `READ`、`READ_ONLY_RETRY` 且不要求 idempotency key 时自动重试。其他调用记录 `unknown_outcome` 并停在 `waiting_reconciliation`，等待 Batch07 核对能力。 |
| Adapter 返回 `unknown_outcome` | 先将 ToolResult 和 `waiting_reconciliation` 一起写入 Journal；不把未知结果作为普通 Observation 交给模型，也不继续当前循环。 |

如果原 deadline 已过，Runtime 不再启动新的模型或工具调用，并将 Run 终结为 `timed_out`。恢复会先结算已开始但结果未知的调用预算。Checkpoint checksum 只用于发现损坏；Journal facts、RunState、持久 owner/admission 和新构造的可信 `ExecutionContext` 决定恢复权限与内容。

## 限制

- 当前只覆盖上述已验证的单 Worker 恢复窗口。审批恢复属于 Batch06，未知副作用核对属于 Batch07。
- 对外部副作用不承诺 exactly-once。禁止在 `waiting_reconciliation` 状态下盲目重试。
- 不把 SQLite WAL 文件作为备份恢复方案；数据库备份和多 Worker 部署不属于 Batch05。
- Checkpoint 不保存 provider credentials、活 SDK 对象、原始 reasoning 或 Observation body。
## Host restart procedure

The Batch10 Host uses SQLite Journal and Transcript storage under `data_dir`. Stop the one Host process before copying or restoring those files, then start the Host with the same configuration and trusted identity. Use `status` to inspect durable Runs and resume only with the original session, client request ID, and input.

Runs waiting for approval remain pending across a Host restart; resolve them with the approval bound to the recorded state version. Runs waiting for reconciliation must be checked against the authoritative effect service. Do not blindly resubmit an unknown side effect. The local smoke covers close/reopen recovery for synthetic data; it does not establish multi-worker recovery or cross-service exactly-once behavior.
