# Host 模型凭据外部注入（BYOK 过渡）运维手册

日期：2026-11-03。适用：本地 Harness Host 使用 OpenAI-compatible Chat Completions endpoint。当前是 **外部注入过渡形态**；前端 per-Run 发送尚未实现。最小真实模型 smoke 已通过；完整工具/429/超时/多轮矩阵 **NOT RUN**。

## 1. 当前链路

```text
backend/.env（默认；--env-file 可改）
  → CLI 读取 HARNESS_MODEL_*（key 仅进程内存，已有进程 env 优先）
  → InjectedModelGateway（每次模型调用解析凭据）
  → ChatCompletionsModelGateway
  → 上游 Authorization: Bearer <credential>
```

- **直接编辑 `backend/.env`**，不要再建单独的模型 env 文件；该文件已被 `.gitignore` 忽略，不得提交。
- CLI 默认加载当前目录 `.env`（`--env-file` 可指定其他路径），然后加载 `HostConfig`；已有进程环境变量优先于文件。
- 未设置任何 `HARNESS_MODEL_*`：Host 继续使用 `model_profile` 的 Fake，本地离线行为不变。
- 设置任一项但配置不完整：启动失败（fail closed），不回退 Fake 或共享 key。
- Key 不写入 `HostConfig` JSON、SQLite、Journal、Trace、SSE、Eval、日志或错误文本。
- CLI 读取后从环境移除 `HARNESS_MODEL_API_KEY`；它只存在于进程内存的 Adapter 中。

## 2. 环境变量（backend/.env）

| 变量 | 必需 | 说明 |
|---|---|---|
| `HARNESS_MODEL_ENDPOINT` | 是 | 完整 Chat Completions URL，如 `https://api.example.com/v1/chat/completions`；非 localhost 必须 HTTPS |
| `HARNESS_MODEL_NAME` | 是 | 上游 model id |
| `HARNESS_MODEL_API_KEY` | 是 | 上游 key；不落盘、不打印 |
| `HARNESS_MODEL_PROVIDER` | 否 | 默认 `external`，仅审计/标签 |
| `HARNESS_MODEL_TIMEOUT_SECONDS` | 否 | 默认 60，正数 |
| `HARNESS_MODEL_MAX_CONTEXT_TOKENS` | 否 | 正整数；不设则未知 |
| `HARNESS_MODEL_SUPPORTS_TOOLS` | 否 | 默认 `true`；Host 工具调用必需 |
| `HARNESS_MODEL_SUPPORTS_STREAM` | 否 | 默认 `false` |
| `HARNESS_MODEL_SUPPORTS_STRUCTURED_OUTPUT` | 否 | 默认 `true` |

`backend/.env` 已包含 `OTAKUNEKO_PROVIDER_KEY` 与空白的模型变量；只填写模型三项必填即可。PowerShell：

```powershell
cd backend
uv run --locked python -m harness_host --config .harness-host.json serve
```

自定义文件（可选，参数放在子命令前）：

```powershell
uv run --locked python -m harness_host --env-file .env.local serve
```

不要把 key 写进 `.harness-host.json`、命令行参数、URL 或日志；命令行参数会出现在进程列表和 shell 历史。`.env` 必须保持 gitignored，不能提交。

### 2.1 会话标题任务（可选）

会话标题由后端在一条对话轮次的 assistant 文本落库后自动生成（与落库同事务登记任务），不再依赖前端 Run 监听。生成调用沿用当前请求携带的 BYOK 凭据（仅进程内短期缓存、不落盘）；服务端没有 `HARNESS_MODEL_*` 时不使用共享 key。调度参数：

| 变量 | 默认 | 说明 |
|---|---|---|
| `HARNESS_TITLE_SCAN_PERIOD_SECONDS` | `30` | worker 扫描到期任务的间隔（秒，正数） |
| `HARNESS_TITLE_BACKFILL_PERIOD_SECONDS` | `300` | 遗留无标题会话的补偿扫描间隔（秒，正数） |
| `HARNESS_TITLE_MAX_ATTEMPTS` | `5` | 单会话最多尝试次数（整数，≥1） |

失败分类：provider 网络失败、超时、`provider_unavailable`、`title_generation_failed` 可重试，按 15s/60s/300s/1800s 退避（±20% 抖动）；认证/权限、模型不可用等不可重试错误直接进入 `exhausted`。无可用凭据（`title_credential_unavailable`）不计尝试次数，等下一次带凭据的请求后再执行。任务状态保存在 `session-transcript.sqlite3` 的 `session_title_jobs` 表，进程重启后可继续。结构化日志事件为 `session_title.*`，只含 `session_id`/`attempt`/`error_code`/`duration_ms`，不含凭据与对话正文。

## 3. 安全边界

- 环境变量对同用户进程/管理员可能可见；这是单用户本机过渡方案的已知风险，不是多租户隔离。
- 不提供共享服务端 key 回退；无 key 时模型调用 fail closed。
- `ChatCompletionsConfig.api_key`/`ExternalModelSettings.api_key` 均 `repr=False`；错误只包含安全 code。
- 前端 XSS/共享设备仍可窃取浏览器中的 key；正式前端必须 TLS、CSP、短生命周期 token、清除入口，不写 URL/Referer/分析事件。
- 不把 key 放进模型消息、工具参数、Memory、ContextSnapshot、RunRequest 或 Event。

## 4. Per-Run 替换（为前端预留）

`InjectedModelGateway` 每次 `infer`/`stream` 都解析当前凭据；默认使用注入凭据，运行作用域可用：

```python
from harness_adapters.model.credentials import use_model_credential

with use_model_credential(frontend_credential):
    await sessions.run(identity, request)
```

当前 Control API **尚未**接收前端模型凭据 header；该 hook 已存在，未来只需在受信 Transport/Run 边界设置作用域，无需修改 Core/Runtime。恢复/后台 Run 没有凭据时必须重新提供或失败，不应复用旧凭据。

## 5. 故障排查

| 现象 | 处理 |
|---|---|
| `external model injection requires endpoint, name and API key` | 三项必填；确认没有只设置其中一项 |
| `model endpoint must be an absolute HTTP(S) URL` | 使用完整 `https://.../v1/chat/completions`，不要 query/fragment/凭据 |
| `provider_authentication_failed` | key 无效/过期；重新由前端提供，勿复用旧 key |
| `provider_http_401/403` | 上游认证/权限问题；检查 endpoint/model/key，不打印 key |
| `provider_http_404` | endpoint 必须是完整 Chat Completions 路径（如 `https://api.deepseek.com/chat/completions`），不能只填 base URL；再检查 model id |
| Host 仍用 Fake | 未设置 `HARNESS_MODEL_*`；或启动失败已 fail closed |
| 工具调用不被模型支持 | 设置 `HARNESS_MODEL_SUPPORTS_TOOLS=true` 且使用支持 tools 的模型；否则 Host 工具流程无法完成 |

## 6. 验证与基础验收

### 6.1 必跑门禁（离线、可重复）

```powershell
uv run --locked python -m pytest tests/harness/integration/test_model_injection.py tests/harness/security/test_env_file.py -q
uv run --locked python -m pytest tests/harness/acceptance/test_model_provider_acceptance.py tests/harness/acceptance/test_model_transport_p0.py tests/harness/acceptance/test_model_tools_p0.py tests/harness/acceptance/test_model_stream_p0.py tests/harness/acceptance/test_model_concurrency_p0.py tests/harness/acceptance/test_model_remaining_p0.py tests/harness/acceptance/test_model_faults_p1.py tests/harness/acceptance/test_model_host_p1.py -q
uv run --locked python scripts/check.py --batch Batch10
```

已加入 Batch10 required tests，覆盖：

| 能力 | 验收方式 |
|---|---|
| 401/403/404/5xx/429/408/504 | MockTransport 状态码 → typed/safe 错误 |
| malformed JSON/HTML/redirect | `ProviderProtocolError`，不泄漏正文 |
| 超时/连接失败 | `ProviderTimeoutError` / safe transport error |
| 工具 schema | 嵌套 object/array/enum/default、非法参数、未知/并行 tool、const 不支持时安全拒绝 |
| 结构化输出 | 未声明能力时 `ModelCapabilityError`；json_schema/json_object 支持分支 |
| 流式 | 正常、缺 `[DONE]`、半截 JSON、部分 tool args、非法 UTF-8、usage 异常、慢流、连接中断、调用方关闭 |
| 多轮/角色 | user/assistant/tool 角色顺序、tool result 映射为不可信 user data |
| 上下文/预算 | ContextBuilder 历史截断、超限拒绝、reserved output 非法 |
| 并发 | 两个 Run 的不同凭据不串用；两个 Host Session 并发；同 Session busy |
| 本地故障代理 | 429→手动重试、timeout→手动重试、流式断开、本地并发、HTML/redirect、连接失败、大响应 |
| Host 端到端 | Control API 运行真实本地模型；trace/Journal 不含 key canary |

C02（自动 `Retry-After`/backoff）尚未实现；当前验收明确为“安全失败 + 手动重试”，不是自动恢复。

### 6.2 真实 Provider 基础验收（需 `.env`，会产生计费）

```powershell
uv run --locked python scripts/model_smoke.py --env-file .env
uv run --locked python scripts/model_acceptance.py --env-file .env --case all
uv run --locked python scripts/model_p2_acceptance.py --env-file .env --case auth
uv run --locked python scripts/model_p2_acceptance.py --env-file .env --case not-found
uv run --locked python scripts/model_p2_acceptance.py --env-file .env --case long-context
uv run --locked python scripts/model_p2_acceptance.py --env-file .env --case complex-tools
uv run --locked python scripts/model_p2_acceptance.py --env-file .env --case concurrency
```

当前已通过（DeepSeek-compatible `deepseek-flash`，完整 `/chat/completions`）：

| 用例 | 结果 |
|---|---|
| 普通 final answer | PASS |
| 工具调用（简单/复杂 schema） | PASS |
| 多轮（两次 final） | PASS |
| 流式（完成 + 非空文本） | PASS |
| 无效 key 401 / 错误 endpoint 404 | PASS（安全失败） |
| 72,000 字符长上下文 | PASS |
| 2 路并发 | PASS |
| 真实 429/超时/流式中断 | NOT RUN（未强制制造；由离线/本地故障测试覆盖） |

真实脚本是配置真实 endpoint 后的发布前验收步骤；不要在 CI 中默认调用收费模型。单次通过不覆盖长时间 soak、Provider 侧限流恢复、Host ContextBuilder 4096 截断、浏览器 XSS 等组合矩阵。报告见 [Model-BYOK-External-Injection](../reports/Model-BYOK-External-Injection.md)。
