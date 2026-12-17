# Browser 模型选择与连接检查实施报告

## 范围与规范

用户要求：每个服务商只填一次 Key；在聊天输入框旁选择模型后直接发送；「检查连接」使用所选模型和同一个 Key，并明确区分 Key 无效、模型不可用、网络连接失败；内置服务商地址随应用提供；恢复 main 分支的 API 设置与聊天形式。本报告记录该目标的实现与验证，覆盖 2026-11-19 的后续修订，取代 [Browser-Agent-BYOK-Streaming.md](Browser-Agent-BYOK-Streaming.md) 中「模型 endpoint/ID 来自后端配置」的首版选择。

适用规范：`ARCHITECTURE.md`、`CONTRACTS.md`、[ADR-0001](../adr/ADR-0001.md)、[ADR-0011 BYOK](../adr/ADR-0011-frontend-held-credentials-byok.md)（已追加本次修订）、[前端协议兼容文档](../compatibility/frontend-protocol.md)、`frontend/AGENTS.md`。

## 契约变更

- `POST /api/v2/agent/sessions/{id}/runs` 与 `.../resume` 的请求体新增必填 `model`：`{ "name": string, "endpoint": string }`，与既有 `schema_version`/`client_request_id`（或 `command_id`/`expected_state_version`）同级；Run/Resume 不再依赖服务端模型配置。
- 新增 `POST /api/v2/agent/models/check`，使用同一 `X-Model-Credential` 与身份/凭据通道，请求体 `{ "schema_version": "1.0", "model": { "name": ..., "endpoint": ... } }`；成功 `200 {"schema_version":"1.0","status":"ok"}`。
- 检查错误码：`provider_authentication_failed`（401，Key 无效/被拒）、`model_not_available`（400）、`provider_network_failed`（502）、`provider_unavailable`（503）；不区分上游原始响应体，不回显 Key 或 provider payload。
- 模型校验：`name` 1–120 字符（`^[A-Za-z0-9][A-Za-z0-9._:/-]*$`）；`endpoint` 必须为 https（仅 loopback 允许 http）、无 userinfo/query/fragment；基础地址规范化为 `<base>/chat/completions`（已是该路径则原样）。
- 删除 `OTAKUNEKO_AGENT_MODEL_ENDPOINT` / `OTAKUNEKO_AGENT_MODEL_NAME` 配置；Browser Agent 在 harness 包可用且 data dir 可解析时自动构建（SQLite 默认 `<sqlite parent>/browser-agent`，PostgreSQL 需显式 `OTAKUNEKO_AGENT_DATA_DIR`）。

## 实现

后端：

- 新增 `backend/src/harness_adapters/model/targets.py`（`ModelTarget`、per-Run ContextVar、name/endpoint 校验与规范化）与 `backend/src/harness_host/model_probe.py`（10s 超时、不跟随重定向的探测，安全错误映射）。
- `backend/src/harness_host/model_injection.py` 每次模型调用解析当前 Run 的 target，解析不到时回退实例默认设置；并发 Run 通过 ContextVar 隔离。
- `backend/src/otakuneko_backend/agent_http_api.py` 在 Run/Resume 严格校验并传入 `model`，同时包 `use_model_credential` + `use_model_target`；新增 check 路由与可注入 `model_probe` 测试 seam；`_SAFE_PROVIDER_ERRORS` 增加新错误码。
- `backend/src/otakuneko_backend/browser_agent.py` 在无服务端模型配置时也构建组合，`task_context_cleanup` 同时清理 Key 与 target；`http_api.py` 调整自动构建、lifespan 与 unavailable code 接线；`config.py` 移除旧模型字段。
- 更新 `frontend_protocol_v1` fixtures、安全向量、`docs/compatibility/frontend-protocol.md`、`docs/adr/ADR-0011-frontend-held-credentials-byok.md`、相关 integration/unit 测试。

前端：

- 设置页（`frontend/src/features/Settings/ApiSettings.tsx`）删除页面内存「聊天模型 API Key」区，恢复 provider API Key/Endpoint/Proxy/Azure 表单与可用的「检查连接」；检查使用聊天框所选模型（同 provider）或该 provider 首个内置模型、当前 provider 的 Key 与 Endpoint，结果用 Alert 区分成功、Key 无效、模型不可用、网络失败等。
- 新增 `frontend/src/services/agent/modelCheck.ts`、`frontend/src/services/agent/identity.ts`；删除 `frontend/src/services/agent/modelCredential.ts`。
- 新增 `frontend/src/store/useChatModelStore.ts` 承载聊天模型选择；聊天页（`components/chat/index.tsx`、`ChatInput.tsx`）恢复输入框旁 ModelSelector，发送/Resume 时从 `useApiStore` 读取所选 provider 的 Key/Endpoint 并携带 `model`；移除 `hasModelCredential` 门槛与内存 Key 提示；错误文案覆盖缺 Key、缺 Endpoint、Key 被拒、模型不可用、网络失败。
- `frontend/src/lib/apiProxy.ts` 仅对 Run/Resume/check 三个 HTTPS 同源 POST 路由转发 `X-Model-Credential`。
- `frontend/src/store/models.ts` 按 2026-11-20 DeepSeek 官方文档更新为 `deepseek-flash` / `deepseek-v4-pro`（旧 `deepseek-chat` / `deepseek-reasoner` 已不在官方列表）；`components/header/User.tsx` 改用共享 identity 事件。
- e2e：新增 `frontend/e2e/support/seedChatModel.ts`（以 zustand persist 结构写入 provider 配置，仍只在浏览器存储中），更新 `agent.fake.spec.ts` 校验 `model` 与凭据头，更新/新增 `f1-ui.mock.spec.ts` 的 API 管理与本地登录场景。

配置与文档：`.env.local.example`、`compose.local.yml`、`start_all.sh`、`start_all.ps1`、`docs/runbooks/local-compose.md` 移除服务端模型要求，改为在网页「API管理」配置。

## 验收记录

状态仅按本次实际命令与退出码记录。Python 命令均在 `backend/` 下用 `uv run --locked python` 执行，解释器为 `backend/.venv/Scripts/python.exe`。

| 检查 | 结果 |
| --- | --- |
| 后端定向 pytest（targets、probe、agent HTTP API、BYOK、协议 fixtures、安全向量） | PASS，81 passed，退出码 0。 |
| `uv run --locked python -m ruff check src tests` | PASS，退出码 0。 |
| 定向 mypy（harness_adapters/harness_host/harness_application/harness_core/otakuneko_backend） | PASS，139 files，退出码 0。 |
| 全量 `uv run --locked python -m mypy src` | FAIL，退出码 1；仅 2 个既有错误 `src/otakuneko_services/account_sync.py:343`、`:351`（该文件无本次改动）。 |
| 后端全量 pytest（`tests/backend tests/harness`） | 22 failed / 1127 passed / 22 skipped，退出码 1；逐类归因见下，均不在本次改动 diff 内。 |
| `pnpm --dir frontend typecheck` | PASS，退出码 0。 |
| `pnpm --dir frontend lint` | PASS，退出码 0。 |
| `pnpm --dir frontend test` | 2 failed / 182 passed，退出码 1；两个失败为既有问题：`src/features/Settings/DataSettings.test.tsx`「导入数据」按钮、`src/services/v2/business.test.ts` merge-preview URL。 |
| Playwright e2e（desktop/tablet/mobile/fake-backend，共 33 项） | PASS，29 passed / 4 skipped，退出码 0；含 Fake Agent 流式、取消、审批 Resume，以及新增 API 管理/本地登录场景。 |

后端全量 22 个失败的归因（均与本次改动无关）：

- 13 项 `tests/harness/acceptance/test_model_faults_p1.py` / `test_model_host_p1.py`：本机 `NO_PROXY` 含畸形 `[::1]`，httpx 抛 `InvalidURL: Invalid port: ':1]'`（环境问题）。
- 4 项 journal migration：期望 `user_version == 8`，当前为 9（来自其它未提交 schema 改动）。
- 1 项 `test_adapter_readiness`：`ExecutionContext.to_dict` 多字段（来自其它未提交 harness_core 改动）。
- 4 项 MCP fixture/host：来自其它未提交 MCP 改动。

e2e 环境说明：用户正在运行的 Next dev server 占用 `frontend/.next/dev/lock`，因此把 `frontend/` 复制到临时 shadow 目录（node_modules 用 junction，仅在 shadow 的 `next.config.ts` 加 Turbopack root）运行，原仓库与用户进程未改动；运行后已删除 shadow 与日志。e2e 首轮暴露 5 个新 spec 自身的问题（nav 按钮可访问名在 provider 已启用时含「已启用」；跳过用例的 `afterEach` 读不到 diagnostics），已在 `frontend/e2e/f1-ui.mock.spec.ts` 修正后全绿。

### 2026-11-20 修订：DeepSeek 官方模型列表

- 依据 https://api-docs.deepseek.com/zh-cn/ （核对日期 2026-11-20）：官方当前模型为 `deepseek-flash`（DeepSeek-V4.1-Flash-1017，1M 上下文、384K 最大输出、支持图像理解）与 `deepseek-v4-pro`（DeepSeek-V4-Pro-0813，1M 上下文）；`deepseek-chat` / `deepseek-reasoner` 已不在官方列表，`deepseek-v4-flash*` 旧名仍可调用但对应模型已下线。
- `frontend/src/store/models.ts` 现将这两个官方模型作为用户可见选项（`DeepSeek Flash`、`DeepSeek V4 Pro`），并同步 e2e seed（`frontend/e2e/support/seedChatModel.ts`）、`frontend/src/components/chat/index.test.tsx`、`frontend/src/features/Settings/ApiSettings.test.tsx` 中的示例模型名。后端只校验模型名格式，不绑定具体模型，无需改动。
- 验证：`pnpm --dir frontend test -- src/components/chat src/features/Settings/ApiSettings.test.tsx src/services/agent/client.test.ts` → 8 files / 72 tests PASS，退出码 0；`pnpm --dir frontend typecheck` → 退出码 0；`pnpm --dir frontend lint` → 退出码 0。
- 说明：应用未显式发送 `thinking` / `reasoning_effort` 参数，DeepSeek 服务端默认开启思考模式（effort 默认 high）；思考模式下温度参数不生效，与官方当前行为一致。若需要切换思考/非思考或推理强度，需要后续单独增加请求参数与界面控件。

## 风险与未验证项

- 未调用真实 provider：`/models/check` 的错误分类由 `httpx.MockTransport` 与 Fake Agent 离线验证；真实 DeepSeek 响应需用户实际点「检查连接」确认。
- 运行中的后端进程（`start_all` 启动，无 `--reload`）仍是旧代码；需重启应用（两个窗口 Ctrl+C 后重跑 `start_all`）才能使用新契约，前端 dev 会热更新。
- Azure 的 deployment/api-version 路径与通用 OpenAI 兼容探测不匹配，Azure provider 的「检查连接」预计失败；聊天发送仍按配置 Endpoint 直连。如需 Azure 专用检查需后续单独实现。
- 聊天模型初始选择不持久化：刷新后由 ModelSelector 自动选择第一个可用模型（用户可再次切换），provider Key 按 main 行为持久化在浏览器 localStorage。
- 未提交 commit；工作区其它未提交改动（Personal/Batch14 等）保持原样。

## 结论

用户要求已实现：每个服务商只需在「API管理」填一次 Key（保存在当前浏览器）；聊天框旁选择模型后直接发送；「检查连接」使用所选模型与同一 Key，并区分 Key 无效、模型不可用、网络失败；内置服务商地址随应用提供，全程页面操作。后端/前端定向与 e2e 验证通过；剩余失败均为既有或环境问题。
