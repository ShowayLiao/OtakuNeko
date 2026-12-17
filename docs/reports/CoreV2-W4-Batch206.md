# Core v2 W4｜Batch206 验收报告

- **工作包：** W4：内部模型控制流与安全文本流
- **实施批次：** Batch206
- **状态：** PASS
- **依据：** [Core v2 计划](../superpowers/plans/2026-11-05-harness-core-v2-runtime-loop.md)、[ADR-0014](../adr/ADR-0014-runtime-loop-streaming-control.md)、[Runtime/Loop Contract v2](../contracts/runtime-loop-streaming-v2-proposal.md)

## 基线与适用规则

Batch206 开始前已确认以下基线文件真实存在、可读，并重新读取：

- [ARCHITECTURE.md](../../ARCHITECTURE.md)：依赖向内；Runtime 独占 Run 状态转换；Loop 只生成意图；模型输出不授予权限。
- [CONTRACTS.md](../../CONTRACTS.md)：协议版本边界、模型终态事实、安全事件投影和隐私约束；W4 语义见 §7.7。
- [ADR-0001](../adr/ADR-0001.md)：D02、D04、D05、D09、D12、D13 的模块、信任与失败语义。
- [MIGRATION.md](../migration/MIGRATION.md)：Batch01–Batch16 与 G1 后 Core v2 增量计划分别记录；W4 单独映射到 Batch206。

W4 增量合同另依据 [ADR-0014](../adr/ADR-0014-runtime-loop-streaming-control.md) 与 [Runtime/Loop Contract v2](../contracts/runtime-loop-streaming-v2-proposal.md)。未读取旧 OtakuNeko 源码。

## 实施结果

- 新增不可序列化的内部模型流事实。Runtime 只在完整 `ModelCompleted` 且流正常结束后接受模型决策；部分工具参数、缺失终态、终态后追加事实均不能触发派发。
- 将公开 `ModelStreamEvent` 限制为安全文本、规范化完成元数据和安全错误码；移除公开工具提案 JSON 分块。
- Chat Completions Adapter 在完整响应结束后形成工具提案；无法证明逐工具块封闭时明确表达该能力限制，不提前派发工具。
- 限制 SSE frame、累计响应、frame 数、工具提案数、工具参数和公开文本分块；Runtime 的可选文本进度队列容量为 32，满载时丢弃最旧进度，订阅端异常不会取消 Run。
- 为现有模型包装器和测试替身迁移内部流接口；受控等待在取消或截止时间已到时关闭尚未启动的 awaitable，避免未 await 协程告警。
- 更新合同、ADR、fixture、批次登记、计划和迁移索引；W5–W9 仍未执行。

## 验证

全部 Python 验证均在 `backend/` 使用 uv 项目环境执行。

| 检查 | 实际结果 |
|---|---|
| `uv sync --locked` | PASS，exit 0；Resolved 37 packages，Checked 35 packages |
| `uv run --locked python -c "import sys; print(sys.executable)"` | PASS，exit 0；`backend/.venv/Scripts/python.exe` |
| `uv run --locked python -m pytest tests/harness/contracts/test_core_v2_model_stream.py tests/harness/contracts/test_core_v2_contract_fixtures.py tests/harness/integration/test_core_v2_stream_adapter.py tests/harness/security/test_core_v2_stream_privacy.py -q -p no:cacheprovider --basetemp=.artifacts/batch206-w4-review-fixes` | PASS，exit 0；34 passed |
| `uv run --locked python -m pytest tests/harness/acceptance/test_batch02_vertical_slice.py::test_cancel_during_model_prevents_tool_dispatch tests/harness/acceptance/test_batch02_vertical_slice.py::test_tool_timeout_interrupts_the_call_and_records_its_result -W always::RuntimeWarning -p no:cacheprovider` | PASS，exit 0；2 passed，无 RuntimeWarning |
| `uv run --locked python scripts/check.py --batch Batch206` | PASS，exit 0；overall PASS |
| Ruff | PASS；All checks passed |
| Ruff format | PASS；185 files already formatted |
| mypy | PASS；99 source files，无问题 |
| pytest | PASS；550 passed，2 skipped（Batch01 合同无 `schema_version` 的既有跳过） |
| required tests executed | PASS |
| wheel 构建、离线隔离安装、仓库外导入 | PASS；`harness_core 0.1.0`，未导入业务包 |
| `git diff --check` | PASS，exit 0 |

早期全门禁曾以 exit 1 结束：两处新增测试导入顺序不符合 Ruff，且取消用例产生未 await 协程告警；修复后通过。审查修复后的首次完整门禁又发现合同文件有一处 Ruff 格式差异，执行 `uv run --locked python -m ruff format src/harness_core/contracts/models.py` 后再次运行 `uv run --locked python scripts/check.py --batch Batch206`，最终 overall PASS，覆盖当前全部改动。

## Review 与限制

最终审查阻塞项已修复：Runtime 现确认终态后流耗尽；Provider 错误文本不能穿透为公开错误码；公共失败事件也执行错误码白名单，模型文本事实与公开事件都在 Core 合同层执行 4 KiB UTF-8 上限；聚合响应与提案数量受限；取消前置检查会清理未启动的 awaitable。合同、安全和架构依赖检查均纳入 Batch206 门禁并通过。

Provider 行为使用确定性 `httpx.MockTransport` 与 Fake Model 验证，本批没有调用真实模型服务或网络接口。Chat Completions 无法证明逐工具块封闭，因此 W4 不支持该 Provider 上的早期工具派发；这属于计划中的后续 W5 范围。

本批未创建 Git commit，也未开始 W5。
