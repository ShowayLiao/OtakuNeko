# Batch05 — Checkpoint 与重启恢复

日期：2026-10-29

## 规范基线

开始 Batch05 前已读取并确认以下文件存在且可读：[`ARCHITECTURE.md`](../../ARCHITECTURE.md)、[`CONTRACTS.md`](../../CONTRACTS.md)、[`ADR-0001`](../adr/ADR-0001.md)、[`MIGRATION.md`](../migration/MIGRATION.md) 和 [Batch01–Batch16 计划](../superpowers/plans/2026-10-28-harness-rebuild-batch01-16.md)。本批遵守 Runtime 独占 Run 状态转换、服务端重建可信身份与权限、Journal 事实优先于 Checkpoint、未知调用预算不退还、敏感 provider 数据不落入默认输出，以及不承诺 exactly-once。既有 Checkpoint 合同足以覆盖本批，无需新增 ADR；数据字段及恢复语义已补入 `CONTRACTS.md`。

旧实现依据 Legacy Reference Policy 只读检查：先执行 `git worktree list --porcelain`，确认参考 worktree 为 `<LEGACY_WORKSPACE>`（`feature-harness`），再用 Git 只读命令查看相关 checkpoint 源码和测试行为。新实现按当前 Contract 重建，没有复制旧 Harness 目录或旧依赖关系。

## 实现

- 新增带 `checkpoint_version=1.0`、完整性摘要、Loop 控制状态、RunBudget、策略/工具定义摘要、policy/deadline、Journal sequence 和 pending refs 的 Checkpoint。Observation body、provider credentials 和 raw reasoning 不写入 Checkpoint。
- Checkpoint 与 RunState、事件、Step、invocation facts 和终态结果在 Journal 的同一事务内提交。SQLite schema 迁移到 v2；InMemory Journal 仅用于同进程测试，不声明跨进程恢复。
- 增加 Runtime `resume` 和 Session `resume_run`。恢复时重新验证 owner、原请求摘要、policy、工具定义、策略版本、absolute deadline 和 Journal 引用；从 Journal 事实恢复已完成工具结果。Checksum 只用于检测损坏，不作为身份、权限或事实来源。
- 模型调用已启动但没有响应事实时按未知结果结算预算。默认不重试；明确允许且预算充足时才以新的 `model_call_id` 重试。未知工具结果仅对只读、可安全重试且无幂等键要求的定义自动重放；其他调用进入 `waiting_reconciliation`。
- Deadline 使用持久的绝对 UTC 值，进程内转换为 monotonic 剩余时间。到期后不启动新调用，已开始的未知调用预算先结算。
- 新增真实子进程 kill/restart 测试，覆盖 Run started、模型响应提交、工具结果提交、终态提交、模型调用中和只读工具调用中六个窗口；重复恢复不重放已提交的模型响应、工具结果或终态。
- Adapter 返回 `unknown_outcome` 时，Runtime 会持久化结果并进入 `waiting_reconciliation`，不继续模型循环；新增相应回归。
- 恢复时校验 Observation invocation 归属当前 Run；支持工具结果后的后续模型 Step 恢复；默认禁止重试时，未知模型调用的预算结算和失败终态原子提交。
- 增补 [`恢复 runbook`](../runbooks/recovery.md)、[`CONTRACTS.md`](../../CONTRACTS.md)、批次清单、CI Batch05 门禁及 Batch05 计划状态。

## 验收

| 检查 | 结果 | 证据 |
|---|---|---|
| 功能、合同、安全和架构回归 | PASS | 统一门禁中的 `python -m pytest tests/harness -q -p no:cacheprovider --basetemp=<本轮临时目录> --junitxml=.artifacts/junit/Batch05.xml`：退出码 0，259 passed、2 skipped。跳过项是 Batch01 已允许的两项不带 `schema_version` 的旧版 RunBudget 版本测试。全套包含 Batch05 子进程恢复、安全拒绝、Adapter unknown outcome、SQLite 原子性及 Core 依赖边界测试。 |
| 类型检查 | PASS | 统一门禁中的 `python -m mypy src`：退出码 0，62 source files，无错误。 |
| Batch05 统一离线门禁 | PASS | `uv run --locked python scripts/check.py --batch Batch05`：退出码 0。必需文件、Ruff lint、92 个文件格式检查、mypy、pytest、必需测试执行校验及构建安装检查全部通过。 |
| wheel 构建、隔离安装与仓库外导入 | PASS | `python -m build --no-isolation --outdir .artifacts/dist` 生成 sdist 和 wheel；新建隔离 venv，以 `pip install --no-index --no-deps` 安装后，从仓库父目录使用 `python -I` 导入三个发行包，版本 `0.1.0`。各步骤退出码均为 0。 |
| uv sync --locked (user-provided output) | PASS | Installed 25 packages, including `ruff==0.17.3`. |
| GitHub Actions | NOT RUN | Remote workflow has not run. |
| 编译与批次配置 | PASS | `python -m compileall -q <backend>/src <backend>/tests/harness <backend>/scripts` 退出码 0；`backend/scripts/batches.json` JSON 解析通过且最后一个批次为 Batch05。 |

本次复验修复了 Ruff lint/format 和新版 mypy 的冗余 cast；pytest 临时目录改为在 `.artifacts` 下逐次创建并清理，仓库外导入检查使用仓库父目录。本地 Batch04 和 Batch05 门禁均在授权的非沙盒进程中实际通过。同一项目 venv 在 Codex 受限沙盒中导入 `_ctypes` 失败、非沙盒进程中成功，证明此前 DLL 初始化错误与执行沙盒有关，不能据此归因于 Conda PATH；无需重建现有项目 venv。

## 已知限制

- 恢复仅支持单 Worker SQLite 部署；当前没有多 Worker fencing。
- 未知写入结果需等待 Batch07 的 reconciliation 能力；Batch05 不会自动猜测副作用是否发生。
- 审批等待恢复属于 Batch06。跨外部系统不提供 exactly-once 保证。
- 本地门禁、构建及隔离安装已通过；远端 CI 未运行。Codex 执行原生工具时需使用本次已验证的授权非沙盒进程。

Batch06 尚未开始。后续工作须由用户另行指定。
