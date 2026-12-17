# Reasoning Effort 选择实现报告

- **日期：** 2026-11-22
- **范围：** 五档思考强度（`off`/`auto`/`low`/`high`/`max`）的契约、按 Run 持久化、能力校验、Provider 映射、HTTP API 与前端选择器
- **状态：** 功能完成；离线测试与构建通过；真实 DeepSeek API 冒烟 **NOT RUN**
- **契约：** [CONTRACTS.md](../../CONTRACTS.md) §1.1 / §7.13 / §7.14；[ADR-0020](../adr/ADR-0020-provider-reasoning-continuation.md)；ARCHITECTURE 规则 10

## 1. 结论

- 用户在聊天输入框可选择五档思考强度；前端只展示目标模型实际支持的档位。
- 档位随 `RunRequest.reasoning` 进入准入，有能力的模型才能被选择；非法或不支持的档位在准入阶段以 HTTP 400 明确拒绝，不创建必败 Run。
- 每个 Run 的 `reasoning_requested` / `reasoning_effective` 以 RunState schema 1.3 持久化，`resume`、崩溃恢复与 Admission 恢复都复用已保存值，不受进程默认配置或前端新默认值影响。
- `auto` 与 `high` 语义分离：`auto` 继续使用 Provider 默认；模型完全不支持 reasoning 时 `auto` 记为 `off`。
- Core 不含 Provider 名称分支；DeepSeek 参数映射仍由 `chat_completions.py` 完成，复用既有 `thinking`/`reasoning_effort` 与 continuation 机制。

## 2. 实现内容

### 2.1 契约（B1）

- `backend/src/harness_core/contracts/reasoning.py`：新增 `ReasoningSelection`（五档）、`ReasoningSelectionInvalid`（`reasoning_invalid`）、`ReasoningSelectionUnsupported`（`reasoning_unsupported`）、`parse_reasoning_selection`、`selection_supported`、`available_selections`；`to_config()` 映射为既有 `ReasoningConfig`。
- `backend/src/harness_core/contracts/execution.py`：`RunRequest.reasoning` 可选；`to_dict()` 仅在显式提供时输出该键（旧请求指纹不变）；`RunState.reasoning_requested`/`reasoning_effective` 输出时 schema 升为 `1.3`，两字段必须同时出现。
- 能力来源沿用既有 `ReasoningCapabilities`（Host 注入的模型 profile），未新增 `capability_source` 等无消费者的抽象。

### 2.2 Runtime 与恢复（B2）

- `backend/src/harness_core/runtime/engine.py`：`_RunSession` 持有本 Run 的 `reasoning` 配置；`_effective_reasoning_mode(session)` 不再读进程级 `self._reasoning`；`ModelRequest(reasoning=...)` 使用会话配置；`_resolve_admitted_reasoning` 在准入时校验并解析 `auto`→`off`；`_initial_state` 持久化两字段；`_commit` 的状态转换保留两字段；`resume()` 以 RunState 已保存值重建配置（旧 1.2 Run 无字段时仍回退进程默认）。
- `backend/src/harness_application/sessions/service.py`：`_run` 在 `reserve` 前用运行时能力校验档位；`reasoning_capabilities()` 暴露当前模型的 reasoning 能力；`recover_admission` 沿用已持久化请求。

### 2.3 Adapter 与 HTTP（B3）

- `backend/src/otakuneko_backend/agent_http_api.py`：`accept_run` 接受可选 `reasoning`；`reasoning_invalid`/`reasoning_unsupported` 映射为 400；新增 `POST /api/v2/agent/models/capabilities`（无需模型凭据）返回 `supported`、`selections`、`default`。`resume`/`answer` 不新增覆盖参数。
- DeepSeek 请求参数映射未改动：`off`→`thinking disabled`、`auto`→省略、`low/high/max`→`thinking enabled` + `reasoning_effort`。

### 2.4 前端（B4）

- `frontend/src/store/useChatModelStore.ts`：保存模型选择与 `reasoning` 偏好（localStorage），维护能力列表与状态。
- `frontend/src/services/agent/modelCheck.ts`：新增 `getModelReasoningCapabilities`。
- `frontend/src/services/agent/client.ts`：`acceptRun` 可选携带 `reasoning`；安全错误码增加 `reasoning_invalid`/`reasoning_unsupported`。
- `frontend/src/components/chat/ReasoningSelector.tsx`（新）：模型切换时拉取能力，仅展示支持档位；不支持时隐藏；原档位失效时显示“已切换为自动”。
- `frontend/src/components/chat/ChatInput.tsx`、`index.tsx`：工具栏接入选择器；发送时只在能力已就绪时使用所选档位，否则回退 `auto`；错误码展示中文提示。

## 3. 验证结果

环境：Windows；`backend/` 使用 `uv run --locked python`；为规避本会话 `NO_PROXY` 含 `[::1]` 导致 `httpx.InvalidURL: Invalid port: ':1]'`，pytest 在 Python 内清理代理变量后运行。

| 命令 | 结果 |
|---|---|
| `pytest tests/harness/contracts/test_reasoning_effort_contract.py` | **PASS** 10 passed |
| `pytest tests/harness/integration/test_reasoning_effort_selection.py` | **PASS** 6 passed |
| `pytest tests/backend/integration/test_http_agent_api.py` | **PASS** 29 passed |
| `pytest tests/harness` | **PASS** 1028 passed / 4 skipped（2 个 live 用例未 opt-in） |
| `pytest tests/backend` | **PASS** 473 passed / 20 skipped（PostgreSQL/long-run 环境跳过） |
| `ruff check src tests` | **PASS** All checks passed |
| `mypy src` | **PASS** no issues found |
| `scripts/check.py --batch Core-P5` | **PASS**（ruff check/format、mypy、pytest 1028 passed / 4 skipped、wheel 构建与隔离安装均通过） |
| `pnpm typecheck` / `pnpm exec vitest run` / `pnpm build` | **PASS** 217 tests；Next.js 构建成功 |
| `HARNESS_LIVE_MODEL_TESTS=1 pytest tests/harness/integration/test_deepseek_thinking_live.py` | **NOT RUN**（未提供 `DEEPSEEK_API_KEY`） |

新增测试覆盖：五档解析与能力矩阵、`RunRequest` 缺省不改变指纹、显式档位往返、RunState 1.3 往返与旧格式兼容、半设置字段拒绝、准入指纹冲突、off/high/max/auto 的模型请求与状态、连续两个 Run 档位互不泄漏、崩溃后恢复持久化档位、HTTP 能力列表、准入拒绝、幂等冲突。

## 4. 已知问题与风险

- `ruff format --check` 的基线漂移已在复审修复中处理：格式化 `backend/src/harness_core/runtime/engine.py`、`backend/src/harness_adapters/state/schema.py`、`backend/src/harness_host/composition.py`、`backend/tests/harness/integration/test_recovery_entry_points.py` 后，`ruff format --check`（Harness 包 + `tests/harness` + `scripts`）通过；复审时又格式化 `backend/src/harness_core/runtime/supervision.py`，并修正 `backend/tests/harness/acceptance/test_model_host_p1.py` 的 httpx 客户端关闭位置（在创建并使用它的同一事件循环内 `aclose`），避免 Python 3.13 下 `RuntimeError: Event loop is closed` 的清理失败。非 Harness 包文件的历史漂移未批量重排。
- 真实 DeepSeek 冒烟未执行：缺少 API Key 与显式 opt-in，按报告记 NOT RUN；离线已用 ScriptedModel 验证请求参数、continuation 持久化与恢复。
- 运行中 Run 的档位未在 UI 单独展示；后续若展示，必须读取 RunState 已持久化值，不能使用选择器当前值。
- 未实现 Subagent 档位继承、数值型思考预算、运行中动态调整档位；这些仍属非目标。
