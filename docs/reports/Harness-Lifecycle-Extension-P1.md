# Harness 生命周期扩展 P1 设计记录

2026-11-28 交付；2026-11-29 设计已按现稿冻结（用户确认，ADR-0030 转为 Accepted，契约 v1 转已冻结）。当前阶段产出 ADR、契约和实施路线；P2 前性能基线见下。

## 范围和基线

P0 的复现和源码路径见 [审计报告](Harness-Lifecycle-Extension-Audit-2026-11-28.md)。本次只复核影响设计的调用边界，并运行定向回归。当前工作树的权限模式和交互带有其他在途变更。

- [架构基线](../../ARCHITECTURE.md)、[协议基线](../../CONTRACTS.md)、[ADR-0001](../adr/ADR-0001.md)、[迁移入口](../migration/MIGRATION.md) 和 [Batch01–16 基线计划](../superpowers/plans/2026-10-28-harness-rebuild-batch01-16.md)。
- [审批详情服务](../../backend/src/harness_application/sessions/service.py#L1301) 已校验 Run owner、Session 及审批主体。P3 复用该入口，并补理由来源权限、脱敏和缓存边界。
- [权限模式 ADR](../adr/ADR-0022-run-permission-modes.md) 仍为 Proposed。仓库另有同编号的 [执行归属 ADR](../adr/ADR-0022-run-execution-ownership-and-recovery.md)。P1 使用唯一的 ADR-0030，现有引用用文件路径消歧。
- [ADR-0014](../adr/ADR-0014-runtime-loop-streaming-control.md) 的 Stop Hook 暂缓决议仍有效。P7 专项审查该边界。

## 交付和实现顺序

- [ADR-0030](../adr/ADR-0030-harness-lifecycle-extensions.md) 给出轻量生命周期内核、三类扩展和 Runtime 所有权。
- [Lifecycle Extension Contract v1](../contracts/harness-lifecycle-extensions-v1.md) 给出注册顺序、失败策略、审批崩溃窗口、理由投影、旧事件重放、Auto 流式调度和 Conformance。
- [P1–P10 实施路线](../superpowers/plans/2026-11-28-harness-lifecycle-extensions.md) 明确各阶段依赖、实际消费者及验收。
- 基线文档和迁移入口登记提案。P2 的代码入口是现有 Reviewer。P3 固定审批事务与隐私，P4 恢复 Auto 流式，P5 和 P8 完成另外两类真实消费者。

## 实测门禁

2026-11-29 按补充约束更新 ADR、契约和路线，新增 [迁移与删除清单](../migration/harness-lifecycle-extensions-migration.md)。权限模式、Stop Hook 与默认安全投影的阶段兼容和生效条件见 ADR-0030。文档检查通过，核验了 58 个相对链接、P0–P10 编号、P2–P8 迁移项、契约覆盖和表格结构。运行测试沿用下方 2026-11-28 基线，性能采样列为 P2 变更前门禁。

| 项目 | 结果 |
|---|---|
| `uv sync --locked` | PASS，退出码 0，解析 55 个包并检查 52 个包。 |
| `uv run --locked python -c` 验证解释器 | PASS，退出码 0，路径位于 `backend/.venv/Scripts/python.exe`。 |
| 定向功能、契约、安全与架构回归 | PASS，退出码 0，88 项通过，Starlette 测试依赖有 1 条弃用警告。 |
| 完整 Batch 门禁、真实 Provider 和前端运行态 | NOT RUN。本阶段交付为设计与合同提案。 |

以上 uv 命令在显式确认的 `backend/` 目录非沙盒执行。定向测试用 `uv run --locked python -` 调用 `pytest.main`，参数如下。临时目录由 `TemporaryDirectory` 在 `backend/.artifacts` 创建并清理。

```text
tests/harness/architecture
tests/harness/security/test_batch02_dispatch.py
tests/harness/security/test_core_v2_observation_privacy.py
tests/harness/security/test_context_revocation.py
tests/harness/contracts/test_approval_reviewer_contract.py
tests/harness/contracts/test_context_provider.py
tests/harness/integration/test_batch05_restart.py
tests/harness/integration/test_core_v2_early_dispatch.py
tests/harness/integration/test_core_v2_inflight_restart.py
tests/harness/integration/test_application_events.py
tests/backend/integration/test_agent_permission_modes.py
-q -p no:cacheprovider --basetemp <本轮临时目录>
```
