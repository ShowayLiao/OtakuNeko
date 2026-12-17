# Browser Agent BYOK 与流式输出实施报告

> **2026-11-19 后续修订**：聊天模型改为在网页内配置（provider/model/endpoint/Key），Run/Resume 请求体携带 `model`，新增 `POST /api/v2/agent/models/check`；后端 `OTAKUNEKO_AGENT_MODEL_*` 已移除。本报告首版「模型 endpoint/ID 来自后端配置、Key 只存页面内存」的选择已被取代，最新实现与验证见 [Browser-Model-Selection-Connection-Check.md](Browser-Model-Selection-Connection-Check.md)。

## 范围与规范

用户请求是完成 [2026-11-19 实施计划](../superpowers/plans/2026-11-19-browser-agent-byok-streaming.md)。该计划作为本次功能与验收规格；仓库 `AGENTS.md` 是执行约束。本次只实施该计划，没有扩展到 Batch14 的其它验收项。工作区原有 Personal、Batch14 等未提交改动继续保留。

本次核对并适用的基线与补充规范：

- [ARCHITECTURE.md](../../ARCHITECTURE.md)、[CONTRACTS.md](../../CONTRACTS.md)、[ADR-0001](../adr/ADR-0001.md)、[MIGRATION.md](../migration/MIGRATION.md) 及 [Batch01–16 计划](../superpowers/plans/2026-10-28-harness-rebuild-batch01-16.md)：仓库要求的架构、协议和迁移基线。
- [ADR-0011 BYOK](../adr/ADR-0011-frontend-held-credentials-byok.md)、[ADR-0014 Runtime 流控制](../adr/ADR-0014-runtime-loop-streaming-control.md)、[前端协议兼容文档](../compatibility/frontend-protocol.md) 与 `frontend/AGENTS.md`：本计划直接涉及的凭据、流式协议和前端约定。
- 本计划引用的 F3 与模型注入报告用于核实已有行为证据；Batch11–13 专用的 `backend-work-package-rules.md` 与本任务无关。

## 实现

- 后端增加独立 Browser Agent 组合：后端配置 HTTPS 模型 endpoint/model ID，Run Journal 与 Transcript 使用独立 SQLite；Agent profile 不授予工具能力，也不读取 Personal Memory。启动时修复会话，关闭时收尾后台任务并释放存储和模型资源。
- 只在 Run 创建和显式 Resume 请求中接受 `X-Model-Credential`。HTTPS 或可信本地前端代理检查、已登录身份检查先于执行；凭据通过现有请求级 ContextVar 传到实际模型调用，不进入请求摘要、RunRequest、Context、Journal、Transcript、SSE 或日志。缺失凭据、传输不安全及 provider 故障使用安全错误响应。
- Browser Agent 把凭据 ContextVar 清理函数注入 SessionService；实际 Run 与 Resume 后台 Task 在自己的 `finally` 中清空继承的 Key，覆盖成功、异常和取消退出路径。
- SessionService 把模型安全文本增量作为有界、进程内进度流公开；SSE 合并进度与持久 Journal 事件。临时增量没有 durable sequence，断线续订依靠持久事件；Run 继续由原 Runtime 权威状态转换处理。
- 前端设置页在页面内存中保存/清除模型凭据；Agent client 只在 Run/Resume 请求加凭据头。同源代理仅向允许的两个写路由转发该头。聊天页面逐段呈现文本增量，并在终态用 Transcript 校准；刷新后恢复通过状态、历史与显式 Resume 请求完成。
- 增加协议 fixture、安全向量、并发密钥隔离、无 Key/重复请求、持久化泄漏扫描、History 与重启恢复测试，以及 Fake Agent HTTPS Playwright 场景。新增本地 HTTPS 启动说明、环境变量示例、Docker 镜像和 Compose 配置；Browser Agent 数据卷独立于原业务卷。

## 验收记录

状态仅按本次命令的退出码与完整输出记录。

| 检查 | 结果 |
| --- | --- |
| `uv --directory 'backend' sync --locked` | PASS，退出码 0。沙盒首次拒绝访问 uv cache；按仓库流程在授权执行环境重跑同一命令后通过。 |
| `uv --directory 'backend' run --locked python -c "import os,sys; print(os.getcwd()); print(sys.executable)"` | PASS，退出码 0；当前目录为 `backend/`，解释器为 `backend/.venv/Scripts/python.exe`。 |
| TDD 前置命令 `uv --directory 'backend' run --locked python -m pytest -p no:cacheprovider --basetemp .artifacts/browser-agent-endpoint-red tests/backend/integration/test_browser_agent_byok.py::test_agent_model_endpoint_requires_https_even_for_loopback -q` | 修复前 FAIL，退出码 1；两个 loopback HTTP 参数都未触发 ValueError，确认配置偏差。修正后由下方最终目标套件覆盖并通过。 |
| TDD 前置命令 `uv --directory 'backend' run --locked python -m pytest -p no:cacheprovider --basetemp .artifacts/browser-agent-context-red tests/backend/integration/test_browser_agent_byok.py::test_execution_task_clears_its_inherited_credential_after_run -q` | 修复前 FAIL，退出码 1；完成的 Task 上下文仍读到合成 Key，确认需要在执行 Task 内清理。 |
| `uv --directory 'backend' run --locked python -m pytest -p no:cacheprovider --basetemp .artifacts/browser-agent-context-green tests/backend/integration/test_browser_agent_byok.py::test_execution_task_clears_its_inherited_credential_after_run -q` | PASS，退出码 0；Run 完成后执行上下文读取为 `None`。 |
| TDD 前置命令 `uv --directory 'backend' run --locked python -m pytest -p no:cacheprovider --basetemp .artifacts/browser-agent-context-preparation-red-2 tests/backend/integration/test_browser_agent_byok.py::test_execution_task_clears_credential_when_history_projection_fails -q` | 修复前 FAIL，退出码 1；历史投影在 `try/finally` 之前抛错时没有调用凭据清理。 |
| `uv --directory 'backend' run --locked python -m pytest -p no:cacheprovider --basetemp .artifacts/browser-agent-context-preparation-green tests/backend/integration/test_browser_agent_byok.py::test_execution_task_clears_credential_when_history_projection_fails -q` | PASS，退出码 0；投影失败路径也清理任务上下文。 |
| `uv --directory 'backend' run --locked python -m pytest -p no:cacheprovider --basetemp .artifacts/browser-agent-resume-recovery tests/backend/integration/test_browser_agent_byok.py::test_explicit_resume_uses_the_new_credential_for_model_recovery -q` | PASS，退出码 0；在模型调用前模拟中断，Resume 实际模型调用只收到新 Key。 |
| `uv --directory 'backend' run --locked python -m pytest -p no:cacheprovider --basetemp .artifacts/browser-agent-contracts-final tests/backend/integration/test_browser_agent_byok.py tests/backend/integration/test_http_agent_api.py tests/harness/contracts/test_frontend_protocol_v1_fixtures.py tests/harness/security/test_frontend_protocol_v1_security_vectors.py -q` | PASS，退出码 0；26 passed，1 条 Starlette 弃用警告。 |
| `uv --directory 'backend' run --locked python -m pytest -p no:cacheprovider --basetemp .artifacts/browser-agent-http-regression-final tests/backend/integration/test_http_agent_api.py tests/backend/integration/test_http_media.py -q` | PASS，退出码 0；23 passed，1 条 Starlette 弃用警告。 |
| `uv --directory 'backend' run --locked python -m ruff check src/harness_core/runtime/engine.py src/harness_core/runtime/commands.py src/harness_application/sessions/service.py src/harness_adapters/model/credentials.py src/otakuneko_backend/browser_agent.py src/otakuneko_backend/composition.py src/otakuneko_backend/config.py src/otakuneko_backend/http_api.py src/otakuneko_backend/agent_http_api.py tests/backend/integration/test_browser_agent_byok.py tests/backend/integration/test_http_agent_api.py tests/harness/contracts/test_frontend_protocol_v1_fixtures.py tests/harness/security/test_frontend_protocol_v1_security_vectors.py` | PASS，退出码 0；`All checks passed!`。 |
| `uv --directory 'backend' run --locked python -m ruff check src` | FAIL，退出码 1；唯一报告是未由本次任务修改的 `src/otakuneko_backend/mcp/server.py:1:1`（I001 导入顺序；属于工作区已有 Personal 改动）。本次改动范围 Ruff 通过。 |
| `uv --directory 'backend' run --locked python -m mypy src` | FAIL，退出码 1；全量源码检查只剩未修改的 `src/otakuneko_services/account_sync.py:343,351` 两个既有类型错误（BindingView 与 dict 类型不匹配）。 |
| `pnpm.cmd --dir 'frontend' exec vitest run src/features/Settings/ApiSettings.test.tsx src/components/chat/index.test.tsx src/services/agent/client.test.ts src/lib/apiProxy.test.ts src/lib/apiProxy.integration.test.ts` | PASS，退出码 0；5 个文件、63 tests passed。 |
| `pnpm.cmd --dir 'frontend' typecheck` | PASS，退出码 0；`tsc --noEmit`。 |
| `pnpm.cmd --dir 'frontend' exec eslint src/features/Settings/ApiSettings.tsx src/features/Settings/ApiSettings.test.tsx src/components/chat/index.tsx src/components/chat/index.test.tsx src/services/agent/client.ts src/services/agent/client.test.ts src/services/agent/modelCredential.ts src/services/v2/http.ts src/lib/apiProxy.ts src/lib/apiProxy.test.ts src/lib/apiProxy.integration.test.ts src/app/api/'[...path]'/route.ts` | PASS，退出码 0。 |
| `pnpm.cmd --dir 'frontend' test` | FAIL，退出码 1；24 个文件中 162 passed、2 failed。失败在未改动的 `Settings/DataSettings.test.tsx`（“导入数据”按钮断言）与 `services/v2/business.test.ts`（merge-preview URL 断言）。 |
| `pnpm.cmd --dir 'frontend' build` | PASS，退出码 0；Next.js 编译、TypeScript 与静态页面生成完成。 |
| `$env:OPENSSL_CONF='C:\ProgramData\anaconda3\Library\ssl\openssl.cnf'; pnpm.cmd --dir 'frontend' exec playwright test --project=fake-backend e2e/agent.fake.spec.ts` | PASS，退出码 0；3 passed。未设置该变量时首次启动 FAIL（系统 OpenSSL 默认配置路径不存在）；使用已安装 OpenSSL 随附配置重跑后通过。 |
| `$env:OTAKUNEKO_LOCAL_SETUP_SECRET='synthetic-compose-local-setup-secret'; $env:OTAKUNEKO_HTTP_CURSOR_SECRET='synthetic-compose-http-cursor-secret'; $env:OTAKUNEKO_FRONTEND_PROXY_SECRET='synthetic-compose-frontend-proxy-secret'; docker compose -f 'compose.local.yml' config --quiet` | PASS，退出码 0。 |
| 同样设置以上三个合成变量后运行 `docker compose -f 'compose.local.yml' build` | FAIL，退出码 1；Docker Desktop Linux Engine 管道 `//./pipe/dockerDesktopLinuxEngine` 不存在，当前机器没有可连接的 Engine，因此未能构建镜像或运行 Compose 浏览器验收。 |
| `git -C '.' diff --check` | PASS，退出码 0；只有工作区 CRLF 转换提示，没有空白错误。 |

## 未完成的外部验收与限制

- 计划中的真实 provider 限量调用未运行：会话中没有提供明确授权的测试 API Key。离线 Fake 模型覆盖了流式、并发隔离、恢复与凭据泄漏测试；没有访问收费模型、真实用户数据或外部写接口。
- Docker Compose 的实际镜像构建和健康检查端到端未运行：本机 Docker Desktop Linux Engine 不可用。Compose 配置插值/结构检查已通过。
- 全量 mypy 与前端 Vitest 仍有上述仓库既有失败；它们不在本次改动范围内，没有顺手修改。
- 本次 pytest 的 `backend/.artifacts/browser-agent-*` 临时目录及今日 Fake Agent E2E 生成的 `backend/otakuneko-agent-e2e-*` 目录已清理；保留了此前日期的目录和其他既有工作区数据。
