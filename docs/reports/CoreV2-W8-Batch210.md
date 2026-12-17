# Core v2 W8 / Batch210 执行报告

## 范围与依据

本批执行 `2026-11-05-harness-core-v2-runtime-loop.md` 的 W8「有界继续策略」，按用户指定映射为 Batch210。执行前核对了以下基线：

- `ARCHITECTURE.md`：Runtime 独占 Run 状态提交；Loop 只返回纯执行意图；每次模型调用使用带来源、信任与预算的 ContextSnapshot。
- `CONTRACTS.md`：§7.3 的同一 Run 累计调用/Token 预算与未知结果语义；§7.11 的 W8 有界继续、Context recovery 和 finish reason 规则。
- `docs/adr/ADR-0001.md`：Core/Ports/Adapters 单向依赖、deny by default、未知外部结果不作 exactly-once 承诺，并使用离线 Fake 验收。
- `docs/migration/MIGRATION.md`：遵循现有阶段入口与 Batch201–209 记录；本报告只记录 Batch210，不改写先前批次结果。
- W8 计划条款：普通 `next_turn` 受现有 Run 预算约束；Context recovery 最多一次；`length` 无 Provider 恢复边界证明时不续写；工具未结算时不得继续；恢复计数和预算须跨重启保留。

W8 Contract 已增量冻结到 `CONTRACTS.md` §7.11、ADR-0014、Runtime/Loop proposal 和 fixture 2.1。用户确认采用保守默认：只允许一次确定性上下文缩减恢复，其他完成原因不自动续写。

## 实现

- 新增纯 Loop `RecoverContext` 意图；仅在已打开流、没有文本/工具流块/提案输出且收到 `context_length_exceeded` 时提出。一次后再次超限以 `context_recovery_exhausted` 结束。若工具尚未结算，Loop 等待其结果。
- Runtime 使用新 `model_call_id`，通过现有预算与 Context Engine 再调用。可用输入额度按 `(model_context_limit - reserved_output_tokens) // 2` 缩减，并在 Run 后续调用保持；必要内容放不下时以 `context_capacity_exceeded` 结束。
- Checkpoint 升至 2.3，保存 recovery 次数/待执行标记；旧 2.2 Loop 状态缺省为零次。未更改 Journal schema、工具 Invocation 或执行级重试规则。
- 增加 Fake 覆盖超限恢复、已有文本后禁止恢复、未结算工具阻止继续、`length/content_filter/unknown` 不自动续写、通用错误不重试、第二次超限、容量不足、重启后计数/预算以及 Loop 依赖边界。

## 验证

- `backend/` 中首次执行 `uv sync --locked`：PASS，exit 0。
- 后续再次执行 `uv sync --locked`：FAIL，exit 1；另一个正在运行的 `scripts/mcp_client_fixture.py` 使用该 venv 并占用 `_cffi_backend.cp313-win_amd64.pyd`，Windows 返回 access denied。未终止该进程。
- `backend/` 中执行 `uv sync --locked --extra business-mcp`：PASS，exit 0。全量累计测试含 Batch12 MCP 用例，因此保留其锁定可选依赖。
- `uv run --locked --extra business-mcp python -c "import sys; print(sys.executable)"`（`backend/`）：PASS，输出 `backend/.venv/Scripts/python.exe`。
- 定向验证命令（`backend/`）：

  ```powershell
  uv run --locked --extra business-mcp python -m pytest -p no:cacheprovider --basetemp=.artifacts/batch210-green5 tests/harness/contracts/test_core_v2_continuation.py tests/harness/acceptance/test_core_v2_continuation.py tests/harness/integration/test_core_v2_continuation_restart.py tests/harness/security/test_core_v2_continuation.py tests/harness/contracts/test_batch05_checkpoint.py tests/harness/contracts/test_core_v2_contract_fixtures.py tests/harness/architecture/test_core_v2_loop_dependencies.py
  ```

  PASS，40 passed，exit 0。
- 累计门禁命令（`backend/`）：`uv run --locked --extra business-mcp python scripts/check.py --batch Batch210`。最终 PASS，exit 0：required files/test execution、Ruff、Ruff format、mypy（106 个 Harness 源文件）、pytest（624 passed、2 个既有 skip）、wheel 构建、无索引隔离安装和仓库外导入均通过。
- 开发期间累计门禁曾因新增文件的 Ruff import 顺序/格式检查失败；已修复后重跑，最终门禁全 PASS。
- `git diff --check`：PASS，exit 0；Git 输出的 LF/CRLF 规范化提示不构成 whitespace error。

## 风险与限制

- 当前 Chat Completions Adapter 不提供可证明的 Context overflow 专用恢复信号；真实 Provider 接入与逐家能力证明未在本批进行。Fake 测试证明 Runtime/Loop 合同，不证明真实 Provider 会触发恢复。
- `finish_reason=length` 继续保持关闭；`content_filter`、`unknown` 和通用错误不触发自动续写。
- 未连接收费模型、生产数据库或网络写接口；W9 AutoCompact 未执行。