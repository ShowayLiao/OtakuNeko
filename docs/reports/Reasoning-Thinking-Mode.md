# Provider 无关 Reasoning / DeepSeek Thinking Mode 实现报告

- **日期：** 2026-11-20
- **范围：** Harness Core Model Gateway 通用 Reasoning 契约、DeepSeek Chat Completions 完整思考模式（多轮 / Tools / 流式）、Provider 私有续接持久化、Journal-first 恢复、Context/Compaction、错误分类、测试与文档
- **状态：** 功能完成；DeepSeek 真实 API 闭环已实测；未提交 commit
- **契约：** [CONTRACTS.md](../../CONTRACTS.md) §1.3 / §2.1 / §7.7 / §7.13 / A.2；[ARCHITECTURE.md](../../ARCHITECTURE.md) 规则 10、§七；[ADR-0020](../adr/ADR-0020-provider-reasoning-continuation.md)

## 1. 结论

DeepSeek 在启用思考模式时已能完成“多轮对话 → 模型思考 → Tool Call → 工具执行 → 模型继续思考 → 最终回答”，并可在进程重启后保持协议正确：

- 真实 API 验收（`HARNESS_LIVE_MODEL_TESTS=1`，`deepseek-flash`）：工具闭环 + 跨 Run 历史 replay **2 passed**（9.87s）。
- 离线全量 `tests/harness`：**845 passed / 15 failed / 4 skipped**；15 个失败均定位为既有测试/环境问题（见 §4），与本次改动无关。
- 定向契约/安全/推理套件：**426 passed / 2 skipped**。
- Core 不 import Adapter/Web/vendor SDK；原始 Reasoning 未进入 Event/SSE/Checkpoint/Transcript/Trace/Eval；Journal 恢复不重复执行工具、不重复提交模型响应。

## 2. 实现内容

### 2.1 Core 通用契约

- 新增 `backend/src/harness_core/contracts/reasoning.py`：`ReasoningMode`、`ReasoningConfig`、`ReasoningCapabilities`、`ProviderContinuation`（不透明 payload、128 KiB、digest、Provider/协议隔离）。
- `contracts/models.py`：`ProviderCapabilities.reasoning`；`ModelRequest.reasoning` 与私有 `continuations`；`ModelResponse.provider_continuation`（私有，不进入 `to_dict()`）；新增 5 个安全流错误码。
- `contracts/context.py`：`AssistantToolCall` 与 `ContextMessage/ContextBlock` 可选 `assistant_tool_calls` / `tool_call_id` / `continuation_ref`；默认序列化与 hash 字节不变。
- `context/builder.py`：`protocol_exchange` 原生 assistant/tool 历史、`continuation_tokens` 计入预算与 metadata、配对校验、仅压缩 tool body、hash `context-input-v4/v5`。
- `runtime/engine.py`：有效 Reasoning 模式解析、历史续接目录合并与降级、当前 Run 原生 exchange、`ModelRequest.reasoning/continuations`、模型响应与续接同事务提交、流式 evidence、崩溃重放、`run/resume(continuations=...)`。
- 持久化：`contracts/journal.py` 新增 `ProviderContinuationRecord` 与 `JournalCommit.provider_continuation` 配对校验；`ports/journal.py` 新增 `load_latest_provider_continuation`；SQLite schema v10 `provider_continuations` 私有表（单一事务写入、每 Run 仅保留最新、FK 级联删除、ref 稳定保存）；InMemory parity；`state/commit.py` 配对校验。
- Application：`history_reader.py` / `context_projection.py` / `service.py` 从 Journal 解析已提交 assistant 续接，按 Transcript `entry_id` 重绑并随 history 传给 Runtime；continuation 绝不写入 Transcript/RunOutcome/SSE/日志。
- Host：`HARNESS_MODEL_REASONING_MODE` / `_EFFORT` / `_PROTOCOL`；DeepSeek endpoint 自动推断协议；`build_external_model` 生成 reasoning profile；composition/CLI 注入 `ReasoningConfig`。

### 2.2 DeepSeek Adapter

- `features.py` / `chat_completions.py` / `errors.py` / `streaming.py`：
  - `thinking: {"type":"enabled"|"disabled"}`；`auto` 省略参数按服务端默认；`reasoning_effort` 别名映射，未知值明确失败；不发送 `tool_choice`。
  - 非流式捕获完整 `reasoning_content`；流式按序拼接 `delta.reasoning_content`，与 `content` / `tool_calls` 独立累加。
  - 工具增量按稳定 index 聚合，空/缺失字段不覆盖已得值；ID 缺失/结构错误拒绝，不伪造。
  - assistant 历史从 `ProviderContinuation.payload` 回放（content/reasoning_content/tool_calls），tool 消息使用原生 `role=tool` + `tool_call_id`。
  - 错误细分：HTTP/认证/`provider_request_invalid`/`provider_reasoning_continuation_incomplete`/`provider_stream_protocol_error`/`provider_tool_call_invalid`/`provider_response_incomplete`；不记录正文、密钥或原始推理。

### 2.3 关键语义

- **有效模式：** `enabled` 不支持 → `ModelCapabilityError("reasoning_unsupported")`；`auto` 不支持 → `disabled`；`disabled` 不持久化续接。
- **降级：** 历史 continuation 缺失/不兼容/跨 Provider 时，assistant 消息转为 `untrusted_data` 普通消息，前缀固定 `"[continuation unavailable; prior assistant answer follows as data]\n"`，Snapshot 记录 `continuation_degraded`；绝不伪造推理、签名或 Tool Call ID。
- **Journal-first：** `accept_fact` 与状态提交间崩溃由私有 `_evidence` 中的完整响应 + 续接记录重放覆盖；已提交模型响应重启后不重调模型、不重复执行工具。
- **重启后的当前 Run exchange：** 进程内原生 exchange 不重建，回退 legacy observation 投影（合法新续接段 + `protocol_exchange_incomplete` warning）；跨 Run 历史继续使用已提交续接。

## 3. 测试覆盖（任务 §9 场景）

| # | 场景 | 覆盖位置 |
|---|---|---|
| 1 | 首轮无工具 + 思考 | `test_core_v2_reasoning_flow.py`、live `disabled/thinking` |
| 2 | 多轮历史 + 思考 + Tools | `test_core_v2_reasoning_flow.py`、`test_reasoning_history_replay.py`、live |
| 3 | 未调用工具的 assistant reasoning 历史回传 | `test_core_v2_reasoning_flow.py`（history replay）、adapter tests |
| 4 | 单次/连续/并行 Tool Calling | `test_core_v2_reasoning_flow.py`、`test_batch09_reasoning_adapter.py` |
| 5 | 流式 Reasoning + Tool Calls | `test_core_v2_reasoning_flow.py`、`test_batch09_reasoning_adapter.py` |
| 6 | 流式中途断开 | `test_core_v2_reasoning_flow.py`（`provider_response_incomplete`） |
| 7 | 工具执行前崩溃恢复 | `test_core_v2_reasoning_flow.py`（重启、工具只执行一次） |
| 8 | 已提交模型事实后重启 | `test_core_v2_reasoning_flow.py`、`test_provider_continuation_journal.py` |
| 9 | Compaction 与协议续接 | `test_core_v2_reasoning_context.py`、`test_core_v2_reasoning_flow.py`（预算 + ref 保留） |
| 10 | Provider / 思考模式切换 | `test_core_v2_reasoning_flow.py`（DISABLED 不持久化、协议不匹配降级） |
| 11 | 旧会话缺 Reasoning | `test_core_v2_reasoning_flow.py`（降级）、`test_reasoning_history_replay.py` |
| 12 | 非思考模式回归 | `test_core_v2_reasoning_flow.py`、`test_model_remaining_p0.py`、全量套件 |

## 4. 验证结果（实际命令 / 退出码）

环境：`backend/`，`UV_CACHE_DIR=backend/.artifacts/uv-cache`，`PYTHONPATH=backend/.local`（`pytest_safe_tmp` 修复本沙盒 0o700 tmpdir 权限问题），fresh `PYTEST_DEBUG_TEMPROOT`，`-p no:cacheprovider`。

| 命令 | 结果 |
|---|---|
| `uv sync --locked` | **PASS** exit 0；解释器 `backend/.venv/Scripts/python.exe` |
| `pytest tests/harness/contracts tests/harness/integration/test_core_v2_reasoning_flow.py test_reasoning_history_replay.py test_provider_continuation_journal.py tests/harness/acceptance/test_core_v2_reasoning_context.py tests/harness/security/{test_batch09_provider_payload,test_core_v2_stream_privacy,test_batch05_checkpoint,test_batch01_authority}.py -q` | **PASS** 426 passed / 2 skipped，exit 0 |
| `HARNESS_LIVE_MODEL_TESTS=1 pytest tests/harness/integration/test_deepseek_thinking_live.py -q` | **PASS** 2 passed（9.87s），exit 0；真实 `api.deepseek.com` / `deepseek-flash` |
| `pytest tests/harness -q` | **FAIL** exit 1：845 passed / 15 failed / 4 skipped（失败分类见下） |
| `ruff check`（本次修改的 contracts/context/adapters/state/host/application/测试） | **PASS** All checks passed，exit 0 |
| `mypy src` | **FAIL** exit 1：2 个既有错误，均在未修改的 `src/otakuneko_services/account_sync.py:343,351`；本次改动文件无新错误 |
| Core 依赖方向 grep（`harness_adapters|harness_application|harness_host|httpx|openai|anthropic` in `harness_core`） | **PASS** 无匹配 |

全量套件 15 个失败的独立核对：

1. `acceptance/test_model_faults_p1.py` 8 个：因本会话环境 `NO_PROXY` 含 `[::1]`，httpx 0.28.1 解析出 `Invalid port ':1]'`。在 Python 内清理代理变量后该文件 **8 passed**；测试文件与 HEAD 一致。
2. `acceptance/test_model_host_p1.py` 3 个：功能断言通过，finally 中跨事件循环 `client.aclose()` 抛 `RuntimeError: Event loop is closed`；测试文件与 HEAD 一致，属既有测试环境问题。
3. `integration/test_batch12_mcp_host_fixture.py` 4 个：Observation `server_directory_changed` 失败；测试文件与 HEAD 一致，application-worker 独立运行同套件亦复现，属既有/环境问题。

真实 API 说明：一次重复运行时跨 Run replay 用例曾因上游瞬时失败返回非 SUCCEEDED；单独重跑及随后整文件重跑均通过。已在 §6 记为剩余风险，不声称完全无抖动。

## 5. Review 记录

- **契约兼容：** 默认 `ContextMessage` 序列化、legacy Snapshot hash（v2/v3）字节不变；非思考路径仍走 legacy observations；旧 fixture 通过可选键向后兼容；`ModelRequest/ModelResponse.to_dict()` 不含私有续接。
- **隐私：** 原始 reasoning 只存在于 Journal 私有表与 Adapter 私有 payload；Event/SSE/Checkpoint/Transcript/摘要/Trace/Eval 均未新增 reasoning 字段；既有 canary 安全测试全部通过。
- **Journal 恢复/幂等：** 续接记录与 `model_completed` 同 commit 配对；重放使用稳定 fact/event id；已提交模型响应不重调，工具结果不重复执行；未知结果仍按既有 reconciliation 语义。
- **Core 通用性：** Core 只认 `ReasoningConfig`/`ReasoningCapabilities`/不透明 `ProviderContinuation`；`reasoning_content` 未进入 Core 字段；Adapter 独占厂商映射。
- **最小抽象：** 未新增服务/数据库，复用现有 Journal/Context/Runtime 路径；公开推理摘要仅保留能力位，不实现。

## 6. 剩余风险与限制

1. **其他 Provider 未实测：** OpenAI Responses / Claude Thinking blocks / Gemini Thought signatures 仅以模拟续接结构证明抽象可承载，未实现、未验证；不得声称兼容。
2. **真实 API 抖动：** live 用例依赖外部服务；出现一次不可复现的瞬时失败（后续连续通过），CI 中应作为 opt-in 手动门禁。
3. **超大 CoT：** 单个 `ProviderContinuation.payload` 上限 128 KiB；极端长推理会 fail-closed，不会截断伪造。
4. **重启后的当前 Run 原生 exchange 不重建：** 走合法 legacy 降级（可能损失一次协议续接段），但不会重复工具或伪造历史；跨 Run 已提交续接不受影响。
5. **Compaction 预算：** 续接字节计入输入预算；历史过大时会被正常裁掉并降级（warning），不保证长历史永远原生 replay。
6. **环境限制：** 本沙盒需 `UV_CACHE_DIR`/pytest tmpdir 修复才可运行测试；这些是本机工作区辅助（`backend/.local`、`backend/.artifacts`），未提交仓库。
7. **未提交/未跑：** 未 commit；未运行远端 CI；未运行 `tests/backend` 与 `scripts/check.py` 全门禁（后者受本沙盒 0o700 问题及 2 个既有 mypy 错误影响）；其余 Provider live 测试 NOT RUN。

## 7. 变更文件（本任务）

- Core：`contracts/reasoning.py`（新）、`contracts/{context,models,journal}.py`、`ports/journal.py`、`context/builder.py`、`runtime/{engine,commands}.py`、`state/commit.py`
- Adapter：`model/{chat_completions,features,errors,streaming}.py`、`state/{schema,migrations,sqlite,inmemory}.py`、`fakes/models.py`
- Application/Host：`harness_application/sessions/{history_reader,context_projection,service}.py`、`harness_host/{model_injection,composition,cli}.py`
- 测试：`contracts/test_batch09_reasoning_adapter.py`、`acceptance/test_core_v2_reasoning_context.py`、`integration/{test_core_v2_reasoning_flow,test_reasoning_history_replay,test_provider_continuation_journal,test_deepseek_thinking_live}.py`（均新增）、`model_acceptance_support.py`、`acceptance/test_model_remaining_p0.py`、`batch02_support.py`、`integration/test_core_v2_observation_restart.py`、`fixtures/contracts/vertical_slice.json`、journal schema pin 测试
- 文档：`CONTRACTS.md`、`ARCHITECTURE.md`、`docs/adr/ADR-0020-provider-reasoning-continuation.md`、本报告
