# Core v2 W3 — Batch205 验收报告

- **日期：** 2026-11-06
- **工作包：** W3｜可恢复的累计预算账本
- **实施 Batch：** Batch205（按用户指定；后续批次按序号接续）
- **状态：** PASS
- **依据：** [Core v2 计划](../superpowers/plans/2026-11-05-harness-core-v2-runtime-loop.md)、[ADR-0014](../adr/ADR-0014-runtime-loop-streaming-control.md)、[Runtime/Loop Contract v2](../contracts/runtime-loop-streaming-v2-proposal.md)

## 适用基线

开始 Batch205 前已重新读取并核对四份仓库基线：

- [ARCHITECTURE.md](../../ARCHITECTURE.md)：Runtime 是预算、Run 状态和恢复的唯一控制者；预算耗尽阻止新 I/O；Loop 不执行副作用。
- [CONTRACTS.md](../../CONTRACTS.md)：§1.1、§1.6、§7.3–7.6；持久状态由 Journal/Checkpoint 原子保存，缺失 usage 保留 unknown；W0 冻结 `actual_known + estimated_unknown + reserved`。
- [ADR-0001](../adr/ADR-0001.md)：D04 Runtime 唯一状态转换者、D12 按持久事实恢复、D14 离线合同与架构门禁、D16 稳定 Run owner。
- [MIGRATION.md](../migration/MIGRATION.md)：Core v2 是 G1 后增量工作；不重写 Batch01–16 历史；Batch205 独立登记和报告。

同时遵循 [ADR-0014](../adr/ADR-0014-runtime-loop-streaming-control.md) 的 W0 预算/重试决议及旧 Checkpoint 保留规则。没有读取旧 OtakuNeko worktree。

## 实现

- `RunBudget` v2 分开保存 Provider 已知输入/输出 usage、未知 usage 的估算、在途预留和估算器版本。旧无版本预算载荷按 v1 解码并保留原序列化/结算语义。
- 模型调用开始前先把输入估算、输出预留与估算器版本写入 RunState/Checkpoint；响应按维度结算，缺失维度将预留转入未知估算，结果未知的恢复也按同一规则结算。
- 累计准入按 `actual_known + estimated_unknown + reserved` 检查。实报超出预留或上限时仍记录实际值，并阻止后续调用；不宣称 Provider token 硬上限。
- 新 Checkpoint 写入 2.0；旧 Checkpoint 1.0 与旧预算仍可解码和恢复。预算存于既有 Journal/Checkpoint JSON payload，无需 SQLite 表结构迁移。
- 当前模型 Adapter 没有内部重试实现。一个 Runtime `infer` 不做隐式重发；若未来 Adapter 支持重试，仍须遵守 Contract §7.3 的可见请求与 `not_sent` 规则。

## 修改文件

- 核心：`backend/src/harness_core/contracts/execution.py`、`runtime/budget.py`、`runtime/engine.py`、`state/checkpoint.py`、`state/recovery.py`。
- 合同与迁移：`CONTRACTS.md`、`docs/migration/MIGRATION.md`、`docs/superpowers/plans/2026-11-05-harness-core-v2-runtime-loop.md`、`docs/reports/CoreV2-W3-Batch205.md`。
- Fixture/门禁：`backend/scripts/batches.json`、`backend/tests/harness/fixtures/contracts/runtime_loop_v2.json`、`test_core_v2_contract_fixtures.py`。
- 测试：`test_core_v2_budget.py`、`test_core_v2_budget_restart.py`、`test_batch02_ports.py`、`test_batch05_checkpoint.py`、`test_batch05_restart.py`。

## 验收证据

| 检查 | 实际命令/结果 |
|---|---|
| 依赖同步 | `uv --directory <backend> sync --locked`：exit 0，Resolved 37 / Checked 35；因沙盒拒绝 uv 用户缓存，按仓库流程获准以非沙盒方式执行。 |
| Python 解释器与目录 | `uv --directory <backend> run --locked python -c "import os, sys; print(os.getcwd()); print(sys.executable)"`：exit 0；当前目录为 `backend/`，解释器为 `backend/.venv/Scripts/python.exe`。 |
| TDD 初始失败 | 定向预算/Checkpoint/fixture 测试在实现前：exit 1，7 failed / 1 passed。 |
| W3 定向验证 | 最终纳入 Batch205 全量门禁：W3 合同、SQLite 重启、fixture 与旧 Checkpoint 兼容测试均通过。 |
| 恢复回归 | 首轮受影响回归：exit 1，1 failed / 165 passed；旧的 Batch05 重试测试在 4096 输入预算下被新累计估算正确拦截。该测试提高到 8192 以继续单独验证显式恢复重试，生产预算默认值未变；定向复跑预算恢复用例：exit 0，3 passed。 |
| 定向 pytest 临时目录尝试 | 未经统一门禁直接运行 pytest：exit 1，42 passed / 14 setup errors；默认 `backend/pytest-of-<USER>` 不可访问。按仓库规定改由统一门禁使用 `backend/.artifacts` 临时目录，正式批次 pytest PASS。 |
| Batch205 完整门禁 | `uv --directory <backend> run --locked python scripts/check.py --batch Batch205`：exit 0；Ruff PASS，182 files formatted，mypy 99 个文件 PASS，pytest 523 passed / 2 skipped；wheel 构建、离线安装及仓库外导入 PASS；必需文件与测试清单 PASS。 |
| 差异空白检查 | `git diff --check -- <W3 与相关合同/计划的 tracked paths>`：exit 0；新建报告与测试文件另扫尾随空白，无匹配项。 |

## 风险与后续

- 实报 usage 可能超过预留；本实现只能记录超额并阻止后续调用，不能撤销已发生的 Provider 消耗。
- W8/W9 接入续写、摘要和压缩时，仍需确认这些调用共用同一 Run 账本；W3 不创建无消费者的摘要调用。
- 工作区另有并行 Backend 改动，未纳入 Batch205 文件或验证范围。

## 2026-11-07 旧版取消路径回归

旧 `RunBudget` 1.0 的 Run 在等待审批和等待 unknown outcome 核对时，取消路径曾默认创建 Checkpoint 2.0，触发版本不匹配。两个取消路径现沿用已加载 Checkpoint 的版本；新增 SQLite Journal 回归覆盖两种状态。测试在修复前 2 failed，修复后 2 passed。`uv run --locked --extra postgresql python scripts/check.py --batch Batch205` 在 `backend/` 执行，exit 0：525 passed、2 个既定 skip；Ruff、mypy、构建、隔离安装及仓库外导入均 PASS。契约依据为 [`CONTRACTS.md`](../../CONTRACTS.md) §7.4 的旧 RunBudget/Checkpoint 1.0 持续使用原版本语义。
