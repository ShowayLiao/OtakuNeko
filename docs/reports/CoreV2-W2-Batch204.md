# Core v2 W2 — Batch204 验收报告

- **日期：** 2026-11-06
- **工作包：** W2｜提交后的 Observation 一致投影
- **实施 Batch：** Batch204（按用户指定）
- **状态：** PASS
- **依据：** [Core v2 计划](../superpowers/plans/2026-11-05-harness-core-v2-runtime-loop.md)、[Runtime/Loop Contract v2](../contracts/runtime-loop-streaming-v2-proposal.md)、[ADR-0014](../adr/ADR-0014-runtime-loop-streaming-control.md)

## 适用基线

开始 Batch204 前重新读取并核对以下仓库基线：

- [ARCHITECTURE.md](../../ARCHITECTURE.md)：Runtime 独占 Run 状态转换；Loop 只消费提交事实；Observation 只从已提交投影进入下一次 Context；敏感数据不进入默认公开事件/Trace/log。
- [CONTRACTS.md](../../CONTRACTS.md)：§1.4、§7.4 与附录 A.4；先校验原始 ToolResult，再生成有界、版本化安全投影；Journal、Loop、Context 共用投影；旧版本结果不得按新规则改写。
- [ADR-0001](../adr/ADR-0001.md)：D02 依赖方向、D04 Runtime 单一状态写入者、D09 每次模型调用的 ContextSnapshot、D12 按已提交事实恢复、D13 安全事件、D14 合同/Fake/架构测试、D16 稳定 Run owner。
- [MIGRATION.md](../migration/MIGRATION.md)：Core v2 为 G1 后增量计划；不重编号或覆盖 Batch01–16 的历史验收记录。

同时遵循 [ADR-0014](../adr/ADR-0014-runtime-loop-streaming-control.md) 与 [Runtime/Loop Contract v2 §4](../contracts/runtime-loop-streaming-v2-proposal.md)。本批只实现 W2，不读取或修改旧 OtakuNeko worktree。

## 实现

- `ToolResult` 增加可选 `output_projection_version`。新结果在 Executor 校验原始 `output_schema` 与 `output_bounds` 后，递归移除大小写不敏感的敏感键名字段，并将版本标为 `observation-projection-v2`。投影只移除字段，不截断，也不扫描普通文本；重建后的结果继续执行 `MAX_TOOL_OUTPUT_BYTES` 检查。原始 Schema 不在移除敏感字段后再次验证，因为必需的敏感键可能已被删除。
- `output_digest` 由投影后的输出重算。Observation 的 `observation_digest` 使用 `canonical-json-v1`，覆盖版本、Invocation/Capability/Action 关联、状态、模型可见内容、投影 `output_digest` 和 `error_code`，排除摘要自身。
- Journal commit 与 Runtime/Context 使用同一个投影函数。Runtime 在 Journal 提交成功后才更新 Loop 状态及对外返回 Observation；提交失败时未提交结果不会触发下一模型调用或成功终态。
- W2 重启等价用例使用 SQLite Journal：在工具结果已提交后关闭 Journal，再创建新的 Journal/Runtime 恢复同一 Invocation；比较恢复前后 ToolResult、完整 Observation 摘要与模型可见 Context block，并断言敏感字段未出现、来源仍为 `untrusted_data`。
- 缺少 `output_projection_version` 的旧 Journal 结果通过 `Observation.from_journal_result()` 沿用已存储输出、输出摘要和 v1 模型可见内容，不补算 v2 摘要、不重写历史。
- 执行前拒绝仍由已提交的拒绝事件恢复关联与模型可见内容，不创建 Invocation Intent，不增加 `tool_calls`。Context 的 `untrusted_data` 来源标签由原有 Builder 保持。
- Fixture 明确记录原始 Schema/大小校验、投影后大小限制、原 Schema 不重复校验、无截断、敏感键名过滤和旧结果重放语义。Batch02 Canary 用例现验证敏感输出在 Observation、Context 和公开事件中均不可见；Batch04 Journal 双后端合同断言新结果的 projection version。

## 修改文件

- 实现：`backend/src/harness_core/contracts/tools.py`、`events/observations.py`、`state/commit.py`、`runtime/engine.py`、`runtime/recovery.py`。
- 合同与计划：`CONTRACTS.md`、`ARCHITECTURE.md`、`docs/contracts/runtime-loop-streaming-v2-proposal.md`、`docs/migration/MIGRATION.md`、`docs/superpowers/plans/2026-11-05-harness-core-v2-runtime-loop.md`。
- Fixture/测试/登记：`backend/scripts/batches.json`、`backend/tests/harness/fixtures/contracts/runtime_loop_v2.json`、`backend/tests/harness/contracts/test_core_v2_contract_fixtures.py`、`backend/tests/harness/acceptance/test_batch02_vertical_slice.py`、`backend/tests/harness/contracts/test_batch04_journal.py`、`test_core_v2_observation.py`、`test_core_v2_observation_restart.py`、`test_core_v2_observation_privacy.py`。
- 报告：`docs/reports/CoreV2-W2-Batch204.md`。

计划原列 `state/recovery.py`；Observation 恢复消费者实际位于 `runtime/recovery.py`，本批只改实际消费者，没有扩大到不相关状态恢复逻辑。

## 验收证据

| 检查 | 实际命令/结果 |
|---|---|
| 依赖同步 | `uv sync --locked`：exit 0；Resolved 37 / Checked 35。使用授权的非沙盒进程完成，因受限进程无法访问 uv 用户缓存。 |
| Python 解释器 | `uv run --locked python -c "import sys; print(sys.executable)"`：exit 0；`backend/.venv/Scripts/python.exe`。 |
| TDD 初始红灯 | W2 新测试在实现前：exit 1，5 failed / 1 passed；失败为预期的投影不一致、缺少版本化回放接口。Fixture 扩充断言先于字段更新：exit 1，因缺少 `raw_output_validation` 预期失败。 |
| 定向 W2 / fixture | `uv run --locked python -m pytest tests/harness/contracts/test_core_v2_observation.py tests/harness/integration/test_core_v2_observation_restart.py tests/harness/security/test_core_v2_observation_privacy.py tests/harness/contracts/test_core_v2_contract_fixtures.py -q -p no:cacheprovider --basetemp=.artifacts/w2-green-final`：exit 0，15 passed。 |
| SQLite 重启复核 | `uv run --locked python -m pytest tests/harness/integration/test_core_v2_observation_restart.py::test_observation_matches_journal_projection_during_run_and_after_sqlite_restart -q -p no:cacheprovider --basetemp=.artifacts/w2-sqlite-restart`：exit 0，1 passed。 |
| 受影响回归 | `uv run --locked python -m pytest tests/harness/contracts/test_core_v2_observation.py tests/harness/integration/test_core_v2_observation_restart.py tests/harness/security/test_core_v2_observation_privacy.py tests/harness/contracts/test_core_v2_contract_fixtures.py tests/harness/acceptance/test_batch02_vertical_slice.py::test_sensitive_tool_output_canary_is_removed_before_observation_and_events tests/harness/contracts/test_batch04_journal.py -q -p no:cacheprovider --basetemp=.artifacts/w2-regression-green`：exit 0，26 passed。 |
| Batch204 完整门禁（首次） | `uv run --locked python scripts/check.py --batch Batch204`：exit 1；Ruff check/format 发现新增文件格式问题，mypy 99 source files PASS，pytest 3 failed / 511 passed / 2 skipped。失败用例由 W2 新语义导致：Batch02 仍要求敏感 `reasoning_content` 可见，Batch04 InMemory/SQLite 仍要求 Journal 结果缺少新版本标记。更新旧断言并格式化后重跑。 |
| Batch204 完整门禁（最终及审查修复后） | `uv run --locked python scripts/check.py --batch Batch204`：exit 0，overall PASS。required files/tests、Ruff check、Ruff format（180 files）、mypy（99 source files）、pytest（514 passed / 2 skipped）、wheel 构建、wheel 排除业务包、隔离 venv 安装、仓库外导入均 PASS；required tests executed PASS。2 个既有 skip 均因 Batch01 合同 fixture 没有 `schema_version`。 |

Python 命令均在 `backend/` 执行，使用锁定项目 venv；pytest 临时文件位于 `.artifacts`。

## 风险与后续

- 敏感字段保护是大小写不敏感的递归键名过滤，不会发现普通字符串里的凭据或秘密。
- 无版本字段仍表示旧 v1 Journal 记录；本批不迁移、不重写这些数据，也不改变单 Worker、幂等或未知副作用核对边界。
- 统一代码审查起初发现 W2 重启测试只使用 InMemory Journal；本轮已改为关闭并重新打开 SQLite Journal，并核对相同 Invocation 的完整 Observation 摘要及 Context 信任标签。首次门禁的 3 个旧断言和 Ruff 格式问题已修复，SQLite 定向测试与最终完整门禁均通过。没有未解决的 W2 阻塞风险。下一工作包建议为 W3；不在本批自动开始。
