# Core v2 W5 实施与验收报告（Batch207）

**状态：** 验收通过
**范围：** 用户请求完成 W5；依据计划中的 W5 验收条件实施。计划内容用于技术验收，不扩大用户请求范围。Batch205（W3）与 Batch206（W4）记录保持不变。

## 基线与约束

开始本批次前复核了以下基线：

- `ARCHITECTURE.md`：Runtime 独占 Run 权威状态转换；Loop 只返回意图；Core 依赖方向与信任边界保持不变。
- `CONTRACTS.md`：Execution / Context / Memory 契约及 W0–W4 v2 基础条款；本批次接受 W5 增量，记录于 §7.8。
- `docs/adr/ADR-0001.md`：Runtime/Loop 权责、Journal 与副作用边界。
- `docs/migration/MIGRATION.md`：当前 G1 后工作包及 Batch201–206 的既有映射。

未读取或修改旧 OtakuNeko 源码与旧数据。本批次仅在 Reconstruction Worktree 中实施，不声称跨进程接管或 exactly-once。

## 完成内容

- 增加经统一校验的模型流消费器。只有 Provider 确认封闭的完整提案可提前触发派发；不支持逐块最终性的 Provider 等完整 `ModelCompleted`。
- Loop 按 `(model_call_id, proposal_index, invocation_id)` 关联有序提案、稳定 Intent、工具结果与审批。W5 同一 Run 最多一个工具执行任务在途；模型完成与工具结果允许不同到达顺序，全部处置完成前不会请求下一轮或结束 Run。
- 增加私有 `loop_facts` Journal Port 与内存/SQLite 实现，SQLite schema 升至 v6。Runtime 串行提交 Loop 状态、事实游标、预算/Invocation 与事件；提案参数、模型响应和原始工具结果不进入公开 Event/SSE/Trace。
- 恢复按 checkpoint 事实游标区分尚未提交的转换与已提交的 Invocation Intent。已提交 Intent 缺少结果时，写操作等待 reconciliation；既有明确安全的只读重试条件保持不变。
- 审批沿用同一稳定 Invocation；批准前不派发。Checkpoint 版本更新为 2.1，Loop strategy 版本更新为 2。
- 增加早派发、SessionService 流路径、批准后正常完成、崩溃后未知写恢复、事实日志隐私和 SQLite v5→v6 迁移测试。

## 验收结果

| 检查 | 实际命令 | 结果 |
|---|---|---|
| 锁定依赖同步 | `uv sync --locked`（工作目录 `backend/`） | PASS，退出码 0 |
| 项目解释器 | `uv run --locked python -c "import sys; print(sys.executable)"`（工作目录 `backend/`） | PASS，`backend/.venv/Scripts/python.exe` |
| Batch207 统一门禁 | `uv run --locked python scripts/check.py --batch Batch207`（工作目录 `backend/`） | PASS，退出码 0 |
| Ruff lint | 由 Batch207 统一门禁执行 | PASS，退出码 0 |
| Ruff format | 由 Batch207 统一门禁执行 | PASS，192 个文件已格式化，退出码 0 |
| mypy | 由 Batch207 统一门禁执行 | PASS，100 个 Harness 源文件无问题，退出码 0 |
| Harness 功能、合同、安全与架构测试 | 统一门禁的 Harness pytest 清单 | PASS，561 passed，2 skipped，退出码 0；跳过项是既有无 `schema_version` 合同用例 |
| 构建与隔离安装 | 统一门禁 build wheel、no-index 安装及仓库外导入检查 | PASS，wheel 构建/安装成功且不包含 OtakuNeko 业务包，退出码均为 0 |
| 必需测试清单 | Batch207 `required_tests` JUnit 校验 | PASS，退出码 0 |
| Patch whitespace | `git diff --check` | PASS |

依赖同步输出显示从本机 venv 卸载了 `psycopg==3.3.6` 与 `psycopg-binary==3.3.6`；`uv.lock` 未修改。本批次只验证 Harness Core 门禁。

## 风险与后续

结果未知的写操作仍需既有核对流程；本批次没有实现多工具并发，留给 W6。未声称 InMemory 可跨进程恢复或提供 exactly-once。旧版 checkpoint 不会按新的 Loop 状态结构静默重解释；部署中是否存在待恢复的 W4 checkpoint 需由实际部署数据盘点确认。

下一工作包建议：W6 并发调度，另行映射用户指定 Batch 并冻结锁、队列和最大并发语义后实施。

## 代码审查修复复验（2026-11-09）

本节记录对 Batch207 的后续代码审查修复；以下复验结果是当前结果。

- 修正模型流生产任务的异常捕获顺序。普通 Exception 归一化为安全的 model_error 并完成失败结算；进程级 BaseException 仍向上传播。
- 模型流失败后不再派发后续就绪提案；尚未启动的提案以稳定 Invocation ID 提交拒绝处置。等待审批的流式提案在失败流恢复时撤销审批并结束 Run。
- 流校验拒绝 ToolProposalReady 后才出现的 ProviderToolBlockFinalityUnsupported；逐块关闭与就绪事实在均提供 Provider tool ID 时必须匹配。
- 新增 5 个回归用例，覆盖以上路径及批准后恢复路径。

| 检查 | 实际命令 | 结果 |
|---|---|---|
| 锁定依赖同步 | backend/ 中执行 uv sync --locked | PASS，退出码 0 |
| 项目解释器 | uv run --locked python -c "import sys; print(sys.executable)" | PASS，指向 backend/.venv/Scripts/python.exe |
| 定向回归 | uv run --locked python -m pytest tests/harness/contracts/test_core_v2_model_stream.py tests/harness/integration/test_core_v2_early_dispatch.py -k "finality_unsupported_after_ready or provider_id_must_match_closed_block or plain_model_stream_exception or stream_failure_does_not_dispatch or approved_streamed_proposal_is_revoked" | PASS，5 passed |
| Batch207 完整门禁 | uv run --locked python scripts/check.py --batch Batch207 | PASS，退出码 0；Ruff、格式、mypy、Harness 测试、wheel 构建及隔离安装均通过 |
| Harness 测试 | Batch207 完整门禁内执行 | PASS，566 passed，2 skipped；均为既有无 schema_version 合同用例 |
| Patch whitespace | git diff --check | PASS，退出码 0 |

锁定依赖同步从本机 venv 卸载了 psycopg 与 psycopg-binary 3.3.6；uv.lock 未修改。
