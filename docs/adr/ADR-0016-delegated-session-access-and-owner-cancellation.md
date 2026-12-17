# ADR-0016：委托 Session 访问与主体取消权

- **状态：** Accepted（2026-11-05，Harness Core 身份绑定安全修正）
- **依据：** [ADR-0001](ADR-0001.md)、[ADR-0008](ADR-0008-identity-authentication-and-delegation.md)、[有效契约](../../CONTRACTS.md) A.9

## 问题

仅比较 Session 的授权 subject 与 tenant，会让过期或撤销的委托 actor 读取原始 Transcript、Run 事件和历史投影。另一方面，取消命令只接受创建 Run 的 actor；委托撤销后，用户本人无法停止等待审批或核对的 Run，活动槽位可能一直被占用。

## 决策

1. Application 的 SessionService 在委托 Run 准入、恢复、核对和 Session 读取入口重新验证 grant 与当前有效 scopes。缺少 verifier、验证失败或抛错时拒绝。ToolExecutor 派发前的复验继续保留；业务服务仍独立核验资源 ACL。
2. 委托 actor 读取原始 Transcript、Run 列表与事件，或把已有 Session 历史加入模型上下文，须具有有效的 `session:read` scope。没有该 scope 的委托 actor 可以用当前请求启动获准的 Run，但模型上下文不含既有会话历史。直接用户读取自己的 Session 不要求新增 scope。
3. 创建委托 Run 的原 actor 与对应的直接用户 subject 均可取消它。用户取消只请求 Runtime 停止执行并释放活动槽位；它不替换原执行身份，不恢复 Run，不重投 Invocation，也不把未知外部结果判为未发生。原 Invocation 和 unknown 事实继续留在 Journal 供审计与后续受控核对。
4. 恢复与既有自动/人工核对仍绑定原执行 actor。若 grant 已撤销，用户可取消被阻塞的 Run；如何在新授权下确认未知结果属于单独的核对流程，不由取消命令暗中完成。

## 验收

用离线 Fake verifier、真实 SessionService、SQLite Journal/Transcript 验证：撤销后不能读取或准入；写权限不泄漏既有历史；有效 `session:read` 可读取；跨 subject 不能取消；原 subject 在撤销后可取消委托 Run，并可在同一 Session 新建 Run。记录锁定 uv 环境的测试与架构门禁。
