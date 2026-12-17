# Core v2 W7 / Batch209 执行报告

## 范围与依据

本批执行 G1 后 Core v2 计划中的 W7「Capability Adapter 接入面合同门禁」，不进入 W8/W9。执行前核对了四份仓库基线：

- `ARCHITECTURE.md`：Runtime 是 Run 状态的唯一提交者；工具必须经过 Registry、Schema、Policy、必要 Approval、持久 Invocation Intent 与统一 Executor；下游服务仍验证资源 ACL。
- `CONTRACTS.md`：§1.4 与 §5 的工具链和安全不变量，§7.3 的稳定 Invocation/未知结果核对，§7.9 的可信副作用与并发分类；W7 的接入面冻结于 §7.10。
- `docs/adr/ADR-0001.md`：Core/Ports/Adapters 单向依赖、静态 Registry、deny-by-default Policy、外部写入需幂等与核对，以及 Fake conformance 门禁。
- `docs/migration/MIGRATION.md`：遵循三阶段入口与当前 Harness Core v2 增量计划，不改写 Batch01–Batch16 或已归档批次状态。

增量依据为 `docs/adr/ADR-0014-runtime-loop-streaming-control.md`、`docs/contracts/runtime-loop-streaming-v2-proposal.md` 与 `docs/superpowers/plans/2026-11-05-harness-core-v2-runtime-loop.md` 的 W7 条款。W7 冻结现有 Port 的使用边界，不创建同义 Port，也不接入真实业务、文件或网络写 Adapter。

此前 §1.4 中按调用参数确定只读/并发安全类别的宽泛表述与 W6 §7.9 的可信定义规则冲突。本批将其收敛为由可信 `CapabilityDefinition` 固定，并仅允许 `READ + PARALLEL_SAFE` 获取共享调度租约；该修订未改变运行时代码行为。

## 变更

- 冻结 W7 接入规则：版本固定与安全投影、完整 Runtime 工具链、可信 Context 与规范参数分离、稳定写入核对、下游 ACL 及 W6 调度分类。
- 扩展 `test_batch02_ports.py` 和 `test_batch07_reconciliation.py`；新增真实 SQLite Journal + Scripted Fake Model/Tool 的 Runtime 集成测试与安全测试。
- 将 W7 映射到 Batch209，并登记合同、恢复、安全、调度及架构依赖门禁。
- 最终只读审查修正了 `CONTRACTS.md` §7 状态说明和实施计划依据段中仍将 W7 列为待冻结的文字，使契约、计划和 ADR 状态一致。
- 现有 Registry、Executor、Ports、Runtime 和 Fake 已满足新合同；本批没有生产代码改动。

## 验证

| 检查 | 命令 | 结果 |
|---|---|---|
| 锁定依赖同步 | `uv sync --locked`（`backend/`） | PASS，exit 0；按当前基础依赖同步。沙盒内首次因 uv 用户缓存权限拒绝退出 2，随后按仓库要求授权非沙盒重跑成功。 |
| Batch12 可选依赖同步 | `uv sync --locked --extra business-mcp`（`backend/`） | PASS，exit 0；为累计门禁恢复锁定的 MCP 依赖。 |
| Python 环境 | `uv run --locked --extra business-mcp python -c print(__import__('sys').executable)`（`backend/`） | PASS，输出 `backend/.venv/Scripts/python.exe`，exit 0。 |
| W7 定向合同/集成/安全测试 | `uv run --locked python -m pytest -p no:cacheprovider --basetemp=.artifacts/batch209-focused-retry tests/harness/contracts/test_batch02_ports.py tests/harness/contracts/test_batch07_reconciliation.py tests/harness/integration/test_core_v2_capability_boundary.py tests/harness/security/test_core_v2_capability_boundary.py` | PASS，37 passed，exit 0。首次收集因测试导入位置错误退出 2，修正后重跑通过。 |
| Batch209 累计门禁 | `uv run --locked --extra business-mcp python scripts/check.py --batch Batch209` | PASS，exit 0：606 passed、2 个既定 skip；Ruff check 通过、207 个 Python 文件格式通过、mypy 106 个源码文件通过；wheel 构建、无索引隔离安装及仓库外导入通过。 |
| 最终差异检查 | `git diff --check` | PASS，exit 0；Git 输出的 LF/CRLF 提示为行尾转换通知。 |

首次累计门禁因新增测试的 Ruff E501/F401 与格式检查失败（exit 1）；修正换行和未使用导入后，定向 Ruff 与格式检查通过，累计门禁最终 PASS。

## 风险与限制

- 测试只使用本地 SQLite Journal、合成副作用账本与 Fake Model/Tool；未调用收费模型、真实业务数据库或外部写接口。
- 未验证真实 Provider、真实业务 Adapter、生产数据库或网络写接口；这些不属于 W7 接入面合同门禁。
- 工作区原有未提交 Batch12 改动未被本批覆盖或改写；累计 Batch209 门禁包含已登记 Batch12 的测试。
