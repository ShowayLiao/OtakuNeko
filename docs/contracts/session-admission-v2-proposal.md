# Session 准入与 Transcript 修复 Contract v2

- **日期：** 2026-11-05
- **状态：** W0 接受基础语义；W0A 已按 Batch202 实现，验收见[报告](../reports/CoreV2-W0A-Batch202.md)。
- **依据：** [ADR-0015 草案](../adr/ADR-0015-session-admission-and-transcript-recovery.md)

本文定义的 scoped 去重、稳定 `run_id`、历史冻结、持久准入阶段、Transcript 补偿和不承诺跨存储 exactly-once 已由 W0 接受。W0A 在 Journal Schema v5 中新增 `session_admissions_v2`，实际实现与故障恢复证据见 Batch202 报告；旧准入记录不自动改写。

## 1. 准入与持久阶段

入口认证生成可信 ExecutionContext；客户端可提供稳定 `client_request_id`，不能提供身份、授权范围或权威 `run_id`。准入 key 沿用 `(tenant_id, principal_id, session_id, client_request_id)`，同 key 同规范请求返回原 Run/准入状态，异内容冲突；其他 key 遇活动槽位返回 busy。

SessionService 协调 `run_admissions`、`session_slots` 与 Transcript 用户 entry。Journal 保存 scoped key/request digest、稳定 `run_id` 和 owner；Schema v5 的 `session_admissions_v2` 保存 `phase`、`history_version`、`history_refs_json`、`failure_code`。用户 entry ID 固定为 `{run_id}:user`，不重复存入 Journal。`history_version` 是冻结时 append-only Transcript entry 数，refs 是此前授权历史的有序 entry IDs，不存原文。阶段为 `reserved`、`user_recorded`、`run_created`、`admission_failed`；failure code 只记录稳定诊断代码。阶段前进必须幂等且可从当前持久 Transcript/Journal 事实重建，不以进程内回调为唯一证据。当前独立 Transcript 与 Journal **不共享事务**。

1. `reserved` 但缺用户 entry：不启动 Run、不凭摘要还原原文；同键同内容重试可补写原文。owner 可显式结束无法继续的准入，持久记录 `owner_abandoned` 并释放槽位；状态查询保留失败原因。
2. 用户 entry 持久化后：以稳定 `run_id:user` 幂等追加，不能重复形成两条消息；冻结其前的已授权历史顺序。若 Runtime 尚无该 Run，启动扫描只按 Transcript/Journal 事实修复阶段与活动槽位；同键同内容请求重新验证身份/委托后，才按原 `run_id` 补投命令。无法授权则保留 entry 并给出受控阻止结果。
3. Runtime 创建：同一 `run_id` 与相同命令摘要幂等；冲突命令拒绝。模型/工具启动前必须可验证原始用户 entry 与历史引用；不使用 Session 客户端自报的身份或权限。
4. Run 终态或准入失败后，按已提交状态更新/释放活动槽位；已保存的用户 entry 不因释放而删除。会话读取、Run 启动前协调与 Host 启动扫描能发现并修复阶段/槽位和 Journal 的可证明差异。无 RunState 的阶段通过 Session Run 列表查询；owner 可调用 `POST /v1/runs/{run_id}/admission/fail` 结束安全可控的悬挂准入。

## 2. 助手最终消息投影

Runtime 在单个 Journal CAS 事务中提交终态 RunState、RunResult、适用的 FinalAnswer、Checkpoint 与事件。SessionService 只对已提交、可展示的成功 FinalAnswer 使用稳定 `run_id:assistant` entry ID 幂等追加；重复通知、会话读取与启动/周期补偿不得生成第二条最终消息。若未来允许修订答案，须显式定义消息版本或替换语义。失败、取消、待核对只可按产品契约展示状态，不伪装为成功答复。Transcript 写入失败不回滚已提交的 Run 终态；保留待补偿证据。

## 3. W0A 实现验收

- 覆盖同键重放、异内容冲突、活动槽位 busy、跨 tenant/Session 拒绝、权限收缩、原文缺失、消息已写但 Run 未建、Runtime 拒绝、终态助手消息补偿和重复通知。
- 每个故障窗口重启后仍可查询准确准入状态；不丢已接受原文、不创建第二个 Run、不从请求 digest 重建原文。Schema v4 到 v5 只做 additive migration；没有历史快照的旧 admission 不被伪造或自动重放。
- 不要求新微服务、通用 Outbox 或跨存储事务；单 Worker 保持当前执行者前提，不能据此宣称跨进程 exactly-once。
