# Batch06 — 审批绑定与复验

日期：2026-10-29

## 规范基线

开始前已确认以下文件存在且可读：[`ARCHITECTURE.md`](../../ARCHITECTURE.md)、[`CONTRACTS.md`](../../CONTRACTS.md)、[`ADR-0001`](../adr/ADR-0001.md)、[`MIGRATION.md`](../migration/MIGRATION.md) 与 [Batch01–Batch16 计划](../superpowers/plans/2026-10-28-harness-rebuild-batch01-16.md)。本批遵循 Runtime 独占 Run 状态转换、可信服务端身份、Policy 与 Approval 后统一执行、固定 invocation 语义、敏感值不进入默认事件，以及不对未知副作用盲目重试等约束。审批准入与摘要语义已补入 `CONTRACTS.md` 附录 A.6；属于既有协议的向前兼容扩展，不需修改 ADR。

旧实现仅按 Legacy Reference Policy 只读检查；实现遵循当前 Core Contract，没有复制旧 Harness 架构。

## 实现

- 新增 `approval-json-v1` 规范摘要：仅接收 JSON 值；固定 UTF-8、排序键和紧凑编码，拒绝重复键、非字符串对象键、任意对象及 NaN/Infinity。工具参数先应用 Schema 默认值并完整校验，再作为 Invocation、摘要和审批展示的共同依据；不修改输入对象。
- 新增版本化 `ApprovalRequest`、决定命令与回执。请求绑定 principal、tenant、session、Run、Invocation、能力与版本、action、参数摘要、约定资源字段摘要、policy version 和有效期。安全展示参数为深层不可变映射，并拒绝含敏感键片段的记录；公开审批事件只输出可关联标识，不输出参数值。
- Runtime 将待审批 Run 与 Invocation、Checkpoint、事件和审批记录一并提交到 Journal，状态进入 `waiting_approval`；批准前不调用 Executor/Adapter，也不占用工具调用预算。可信命令校验请求所有者和状态版本，按 command ID 幂等；同 ID 改内容被拒绝。
- 批准后从 Journal 恢复原 Invocation，并复验主体、tenant/session、能力版本、action、参数/资源摘要、期限和 policy version；再通过当前 Tool Policy 检查权限。新 invocation 或改变参数不能复用批准。拒绝、撤销、审批超时、Run deadline 与等待期间取消均终止而不调用工具。
- SQLite schema 迁移至 v3，审批记录与命令回执持久化；审批请求及 Invocation 在同一 Journal commit 中原子保存，命令决定与回执在同一事务中原子保存。InMemory Journal 提供匹配语义供离线测试。
- 加强 Journal 合同：等待状态要求审批与 pending Invocation 引用一致；`approved` 状态只能由可信审批命令路径写入；审批消费必须和对应 Invocation 的分发记录同次提交；关闭审批必须与清除引用的终态 Run 同次提交。
- 取消已暂停的审批 Run 后立即释放 Session admission slot；恢复 pending approval 时先处理取消信号，撤销审批并终结 Run。审批展示超出公开 payload 上限时以安全错误结束 Run，不遗留 `running` 状态。
- Batch02 的旧预期已更新：未声明 approval policy 的写能力仍 fail closed；声明审批的能力会进入等待状态。Batch05 的 deadline 回归现在通过真实 Journal 审批等待事实测试，不再伪造不完整的等待状态。
- `.github/workflows/harness-offline.yml` 与 Batch06 必需测试清单已同步到 Batch06；PR/push 工作流会执行 Batch06 gate，并上传对应 JUnit 证据。远端 Actions 尚未触发。

主要改动位于 `backend/src/harness_core/{contracts,policy,runtime,state}`、`backend/src/harness_adapters/state`、`backend/tests/harness`、`backend/scripts/batches.json` 与本报告；合同细节见 `CONTRACTS.md` 附录 A.6。

## 验收

| 检查 | 命令 / 证据 | 结果 |
|---|---|---|
| Batch06 完整离线门禁 | `uv run --locked python scripts/check.py --batch Batch06`（在 `backend/` 执行），退出码 0 | PASS |
| Ruff lint | 门禁内 `python -m ruff check src tests/harness scripts`，退出码 0 | PASS |
| Ruff format | 门禁内 `python -m ruff format --check src tests/harness scripts`，退出码 0；101 files already formatted | PASS |
| 类型检查 | 门禁内 `python -m mypy src`，退出码 0；67 source files | PASS |
| 功能、合同、安全与架构测试 | 门禁实际运行 `python -m pytest tests/harness -q -p no:cacheprovider --basetemp=<backend>/.artifacts/pytest-woo7d0h8 --junitxml=<backend>/.artifacts/junit/Batch06.xml`，退出码 0；295 passed，2 skipped；Required tests executed 检查通过 | PASS |
| 构建与隔离安装 | wheel/sdist 构建、隔离 venv `--no-index --no-deps` 安装及仓库外 `python -I` 导入，均退出码 0 | PASS |
| GitHub Actions | 本地没有触发远端工作流 | NOT RUN |

首次完整门禁运行发现 3 个回归：Batch02 仍断言“写能力一律不支持”，Batch05 deadline 用例直接伪造没有审批记录的 `waiting_approval` 状态。更新断言和测试夹具后，门禁通过。最终 review 另发现 ISO 时间戳带不同时区偏移时不应按字符串排序；已改为比较实际时刻并加回归。其后修复本次独立 review 确认的会话槽位、展示限额、取消恢复和 CI 目标问题，最终完整门禁退出码 0，295 passed、2 skipped。

## 验收边界与后续

- `resource_digest` 当前覆盖顶层 `resource_id`、`resource_ids`、`resource_ref`、`resource_refs`。它证明固定参数引用未改变，不证明资源归属；对应业务 Service/Adapter 仍必须对当前可信主体执行资源授权。
- 远端 CI 未运行；本地锁定环境中的完整离线门禁已通过。
- 外部副作用结果未知时仍不重试、不声称 exactly-once；恢复核对属于 Batch07。真实业务写能力仍未开放。
- Batch06 已完成。下一批为 Batch07：幂等副作用与 `unknown_outcome` 核对；本轮未开始 Batch07。
