# Core v2 W9：AutoCompact 与原始对话检索（Batch211）

## 范围与适用基线

本批次完成 [Runtime/Loop v2 计划 W9](../superpowers/plans/2026-11-05-harness-core-v2-runtime-loop.md) 及 [Batch211 门禁登记](../../backend/scripts/batches.json) 中指定的 AutoCompact、来源清单、Session Transcript 派生投影和授权对话检索。

开始本批次前实际读取并核对以下基线文件：

- [ARCHITECTURE.md](../../ARCHITECTURE.md)
- [CONTRACTS.md](../../CONTRACTS.md)
- [ADR-0001](../adr/ADR-0001.md)
- [MIGRATION.md](../migration/MIGRATION.md)
- [主计划 Batch01–16](../superpowers/plans/2026-10-28-harness-rebuild-batch01-16.md)
- [ADR-0014 Runtime/Loop streaming control](../adr/ADR-0014-runtime-loop-streaming-control.md)
- [Runtime/Loop v2 proposal](../contracts/runtime-loop-streaming-v2-proposal.md)
- [W9 Contract §7.12](../../CONTRACTS.md#712-w9-snapshot-来源autocompact-与原始对话检索)

适用约束：Runtime 独占 Run 权威状态转换，Loop 只输出结构化意图；每次模型调用使用带来源版本、信任标签和预算的 ContextSnapshot；Session 与派生 Transcript 数据由应用层持有，Core 不依赖应用 Web/ORM 或业务层；历史与检索结果均不提升权限；检索须通过 W7 工具接入面并在应用层逐次授权；摘要与工具副作用不得盲目重试，亦不宣称 exactly-once。

## 实施内容

- 冻结 W9 ContextSourceManifest、Snapshot 来源版本、ModelStarted 安全来源记录和 Checkpoint 2.4 摘要生命周期语义；保留旧 Snapshot hash 以及 Checkpoint 2.3 读取兼容。
- 在 Session 应用层保存独立的摘要和确定性词项索引，引用原始 Transcript entry 与来源版本；摘要不改写原文。SQLite Transcript store 增加派生数据迁移。
- Loop 决定是否请求摘要，Runtime 使用同一 RunBudget 调度一次非递归摘要模型调用；摘要失败、取消或预算耗尽均有界停止。
- 每轮构造 Snapshot 时组合有效摘要、索引及近期原文；派生来源在预算裁剪中保留，历史按确定性规则裁剪。
- 通过 W7 Execution Registry/Executor 暴露 query/limit 对话搜索。SessionService 依据可信主体、owner/tenant 与委托 ACL 搜索授权 Transcript，返回有界片段和稳定引用；公开事件不含原文结果。
- 端到端覆盖两轮 Session、工具调用及三个恢复窗口：已提交事实后的游标故障、Journal 结果提交失败、Transcript 最终答复写入失败。

## 验证记录

以下命令均在 `backend/` 执行；Python 检查使用仓库 uv 锁定环境，pytest 临时目录位于 `.artifacts`。

| 检查 | 命令 / 结果 |
|---|---|
| 依赖同步 | `uv sync --locked` — PASS，退出码 0；35 packages 已就绪。 |
| Python 环境 | 通过临时项目脚本运行 `uv run --locked python scripts/_w9_python_path.py` — PASS，输出 `backend/.venv/Scripts/python.exe`；核对后删除临时脚本。 |
| 首轮统一门禁 | `uv run --locked python scripts/check.py --batch Batch211` — FAIL，退出码 1；发现 W9 Ruff/mypy 问题，且全量测试收集需要工作区 Batch12 的 `business-mcp` 可选依赖。 |
| 可选依赖 | `uv sync --locked --extra business-mcp` — PASS，退出码 0；安装锁定的 MCP 离线测试依赖。 |
| 第二轮统一门禁 | `uv run --locked --extra business-mcp python scripts/check.py --batch Batch211` — FAIL，退出码 1；发现 8 个历史哈希/Checkpoint 断言和 ContextBuilder 测试替身未跟进 W9 合同。 |
| Batch211 最终统一门禁 | `uv run --locked --extra business-mcp python scripts/check.py --batch Batch211` — PASS，退出码 0。Ruff、格式、mypy（108 source files）、所需测试清单、wheel 构建、隔离安装及业务包边界均 PASS；pytest 为 644 passed、2 skipped。 |
| 差异空白检查 | `git diff --check` — PASS，退出码 0。 |

修正后的 8 个兼容回归命令（退出码 0，8 passed）：

```text
uv run --locked --extra business-mcp python -m pytest tests/harness/acceptance/test_batch02_vertical_slice.py::test_fake_model_a_completes_search_and_final_answer tests/harness/acceptance/test_batch02_vertical_slice.py::test_fake_model_b_replaces_model_without_loop_change tests/harness/contracts/test_batch02_ports.py::test_every_model_request_matches_a_snapshot tests/harness/integration/test_core_v2_budget_restart.py::test_two_model_calls_keep_cumulative_budget_across_sqlite_restart tests/harness/integration/test_core_v2_budget_restart.py::test_recovered_inflight_model_call_moves_reservation_to_unknown_estimate tests/harness/integration/test_core_v2_continuation_restart.py::test_context_recovery_count_and_budget_survive_restart tests/harness/integration/test_core_v2_observation_restart.py::test_observation_matches_journal_projection_during_run_and_after_sqlite_restart tests/harness/integration/test_core_v2_observation_restart.py::test_preexecution_rejection_observation_is_recoverable_without_tool_dispatch -q -p no:cacheprovider --basetemp=.artifacts/pytest-w9-regression-fix --tb=short
```

### 代码审查修复复验（2026-11-11）

| 检查 | 命令 / 结果 |
|---|---|
| 锁定依赖同步 | `uv sync --locked` — PASS，退出码 0；`uv sync --locked --extra business-mcp` — PASS，退出码 0。 |
| Python 环境 | `uv run --locked --extra business-mcp python -c "import sys; print(sys.executable)"` — PASS，输出 `backend/.venv/Scripts/python.exe`。 |
| 定向回归 | 下方四项 pytest 命令 — PASS，退出码 0，4 passed。 |
| 首轮修复后统一门禁 | `uv run --locked --extra business-mcp python scripts/check.py --batch Batch211` — FAIL，退出码 1；新测试缺少仍被既有用例使用的 `SessionService` 导入，Ruff 同时报告导入顺序与格式。修正后重跑。 |
| 最终统一门禁 | `uv run --locked --extra business-mcp python scripts/check.py --batch Batch211` — PASS，退出码 0；Ruff、格式（219 文件）、mypy（108 source files）、必需测试清单、wheel 构建、隔离安装与业务包边界均 PASS；pytest 为 648 passed、2 skipped。 |
| 差异空白检查 | `git diff --check` — PASS，退出码 0。 |

```text
uv run --locked --extra business-mcp python -m pytest tests/harness/acceptance/test_core_v2_autocompact.py::test_resume_fails_closed_if_completed_summary_is_missing_from_transcript_store tests/harness/acceptance/test_core_v2_autocompact.py::test_large_session_index_is_dropped_when_it_exceeds_context_budget tests/harness/security/test_core_v2_conversation_search.py::test_chinese_substring_query_finds_original_transcript_entry tests/harness/security/test_core_v2_conversation_search.py::test_multi_term_query_snippet_contains_a_matched_term -q -p no:cacheprovider --basetemp=.artifacts/pytest-w9-review-green --tb=short
```

## 已知限制

- 验收使用离线 Fake，不代表任何真实模型 Provider 的摘要质量或能力。
- SQLite 迁移已覆盖；摘要和索引是可重建派生数据，不替代 Transcript/Journal 的权威记录。
- 对话索引采用有界、确定性词项检索；摘要仍是标记为不可信的模型输出。
- 本批次不改变 W0–W8 或 v1 Run 的兼容和恢复语义，不声称跨进程 exactly-once。

## 结论

Batch211 初次验收的 644 passed、2 skipped 结果保留在上表。2026-11-11 代码审查后补充以下修复，并按上方记录重新执行最终门禁：

- 摘要完成事实已持久化、但应用层仍提交同一待摘要请求时，如果下一意图需要继续模型或工具执行，Runtime 现在以 `context_summary_persistence_missing` 受控失败；只需结束 Run 时仍可正常结束。
- 摘要仍是必需 Snapshot 来源；SESSION_INDEX 改为可裁剪来源，过预算时确定性移除，不阻塞模型调用。
- 中文连续文本以重叠二元词项检索，单个中文字符按原文子串检索；返回片段锚定当前结果实际命中的词项。

修复前回归用例复现了恢复时继续执行、超大索引触发 `context_capacity_exceeded`、中文子串检索失败和多词结果片段不含命中项。最终 pytest 为 648 passed、2 skipped；两个 skip 仍是 Batch01 契约测试对不含 `schema_version` 格式的既有条件跳过。
