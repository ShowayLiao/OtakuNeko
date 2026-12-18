# ADR-0015：Session 准入与 Transcript 补偿

- **日期：** 2026-11-05
- **状态：** Accepted；W0A 已在 Batch202 实现，行为与门禁证据见[报告](../reports/CoreV2-W0A-Batch202.md)。
- **范围：** 单 Worker 的 SessionService、Transcript、Run Journal 跨存储接纳与最终消息投影
- **关联：** [架构基线](../../ARCHITECTURE.md)、[有效契约](../../CONTRACTS.md)、[Session 准入 Contract](../contracts/session-admission-v2-proposal.md)、[v2 计划](../superpowers/plans/2026-11-05-harness-core-v2-runtime-loop.md)

## 问题

当前 Transcript 与 Harness Journal 不共享事务。请求去重和活动 Run 槽位由持久准入记录约束，但用户原文追加、Runtime 创建 Run、助手最终消息投影可以分别失败。仅描述正常执行顺序，不能证明重启后不会留下消息缺失、悬挂槽位或重复执行。Journal 中的请求摘要不能恢复用户原文。

## W0 决议与实现边界

W0 接受 scoped request key 与可信请求指纹、服务端生成并复用 `run_id`、四个持久阶段、前序历史引用冻结、Journal/Transcript 分离、终态 FinalAnswer 先提交 Journal 后以稳定 entry ID 主动补偿。W0A 已按 Batch202 实现上述路径；阶段与有序历史 refs 存储在 Journal Schema v5 新增的 `session_admissions_v2` 表中，原文仍只保存在独立 Transcript。旧 v1 admission 不自动迁移为有快照的 v2 准入。

## 决策

1. 保持 SessionService 为会话 owner、Runtime 为 Run 唯一状态提交者。沿用 `(tenant_id, principal_id, session_id, client_request_id)` 去重范围，同键同规范请求复用原 `run_id`，同键不同内容冲突；每 Session 同时最多一个活动 Run。
2. 不要求 Transcript 与 Journal 合库。SessionService 协调 Journal 的 admission/活动槽位记录与 Transcript 的稳定 `run_id:user` entry，按“准入预留 → 冻结历史 → 用户消息持久化 → 向 Runtime 幂等投递同一 `run_id` → Run 接纳”推进。Schema v5 用 `session_admissions_v2` 保存阶段、append-only Transcript entry 数、已授权有序 refs 与安全 failure code；原文仍只在 Transcript。每段有独立持久回执；仅在用户原文与冻结历史可得时才能启动模型调用。
3. 准入已预留但用户 entry 缺失时，不从 digest 伪造原文；允许同键同内容重试补交，owner 也能显式失败并释放槽位。用户 entry 已提交但 Run 未创建时，Host 启动扫描只按 Journal/Transcript 事实修复阶段与槽位；同键请求重新验证 Session owner、身份、委托与权限后，才按原 `run_id` 补投受信命令。无法重新取得合法授权时保留消息、记录受控阻止状态，不静默启动 Run。没有历史快照的 v1 旧准入不自动回填；已有 Run 按旧恢复路径处理，缺 Run 的记录拒绝重放，可由 owner 显式失败。
4. 已提交 Run 的终态由 Journal 的 RunResult/FinalAnswer 决定。SessionService 用稳定助手 entry ID 幂等投影安全的 FinalAnswer；Session 读取、Run 启动前协调及 Host 启动扫描都能补偿。Session Run 列表可显示无 RunState 的准入阶段；失败准入可通过 owner-only 控制操作安全释放。失败、取消和待核对不生成“成功”的助手最终消息。
5. 冻结历史的 entry 引用、顺序及版本；权限随执行重新验证。跨存储补偿只修复可证明的状态，不宣称 exactly-once、分布式事务或多 Worker 接管。

## 实现门禁

按 W0 已接受的 Contract 与 fixtures 实施；W0A Batch202 用独立 SQLite Journal/Transcript 与 Fake Model 注入“预留后未写原文”“原文已写但 Run 未建”“Run 已完成但助手 entry 缺失”“同键重放/异内容冲突”“权限收缩”故障。v4→v5 additive migration 保留旧记录；缺 Run 的旧 admission 明确拒绝重放，owner 可显式失败释放。此决策不要求自动改写当前 v1 准入记录。
