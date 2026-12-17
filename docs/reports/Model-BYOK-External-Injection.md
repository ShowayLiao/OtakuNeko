# 模型 Provider BYOK：外部注入过渡实施报告

日期：2026-11-03
范围：Harness Host 的模型凭据外部注入、真实 Chat Completions Adapter 接线、per-call 凭据解析与 fail-closed。
状态：**PASS（实现/门禁 + 基础真实验收）**。Fake/合同/隔离测试通过；真实工具调用、多轮、流式验收通过；429/超时由确定性合同测试覆盖；**前端 per-Run 发送仍未实现**。

## 1. 决策与边界

依据 [ADR-0011](../adr/ADR-0011-frontend-held-credentials-byok.md)：最终凭据由前端持有、按请求传入；当前用户确认可采用**外部注入**过渡。

- 本次实现：Host 启动时从 `backend/.env`/进程环境注入模型凭据；key 只在进程内存，不写 `HostConfig` JSON、SQLite、Journal、Trace、SSE、Eval、日志。
- 基础真实验收已通过：工具调用、多轮、流式均 PASS（DeepSeek-compatible `deepseek-flash`，完整 `/chat/completions` 路径）。
- 429/超时由确定性 MockTransport 合同测试覆盖并通过；没有对真实 Provider 强制制造 429/超时（避免流量滥用/不可控计费），真实 429/超时恢复矩阵仍为 NOT RUN。
- 未实现：Control API 从前端 header 接收 per-Run 凭据；外部注入为单用户/本机形态，不能做多租户隔离。
- 既有 Fake Host 行为不变；未配置外部注入时继续 Fake。

## 2. 实现的链路

```text
backend/.env（默认；--env-file 可改）
  → CLI 加载本地 env（已有进程 env 优先）
  → load_external_model_settings() 读取 HARNESS_MODEL_*（完整则否则 fail closed）
  → os.environ.pop(HARNESS_MODEL_API_KEY)
  → build_external_model() → InjectedModelGateway
  → build_host(model=...)
  → 每次 infer/stream 解析当前凭据
  → ChatCompletionsModelGateway → 上游 Bearer
```

### 2.1 外部注入配置

- 直接使用已有的 `backend/.env`（gitignored）；CLI 默认加载当前目录 `.env`，也可 `--env-file` 指定其他文件。不再创建单独模型 env 文件。
- 新增 `harness_host/model_injection.py`：`load_external_model_settings`、`build_external_model`、`InjectedModelGateway`。
- 环境变量：`HARNESS_MODEL_ENDPOINT`、`HARNESS_MODEL_NAME`、`HARNESS_MODEL_API_KEY`；可选 provider/timeout/max context/tools/stream/structured output。
- `ExternalModelSettings.api_key` 与 `ChatCompletionsConfig.api_key` 均 `repr=False`；错误不包含值。
- 未设置任何注入变量 → 返回 `None` → 原 Fake 路径；任意不完整 → `HostModelConfigError`，启动失败，不回退。
- 非 localhost endpoint 必须 HTTPS；拒绝 URL 内凭据/query/fragment（由 model_injection/ChatCompletionsConfig 校验）。

### 2.2 Per-call 可替换凭据

- 新增 `harness_adapters/model/credentials.py`：ContextVar + `use_model_credential`。
- `InjectedModelGateway` 每次 `infer`/`stream` 读取当前 Run 作用域凭据；默认使用注入 key，未来前端 Transport 只需在 `sessions.run` 外层设置作用域。
- 缺失/空凭据抛 `ProviderAuthenticationError`（安全 code），fail closed；不复用其他 Run/共享 key。
- 每次调用以模板 + 当前凭据构造 `ChatCompletionsConfig`；共享 `httpx.AsyncClient`，Host `aclose` 释放自有 client。

### 2.3 Host/CLI 接线

- `HostComposition.aclose()`：存在 `model.aclose` 时关闭模型 client，再关闭 Journal/Transcript。
- `cli serve`：默认加载 `.env`（可在子命令前用 `--env-file` 覆盖）、读取注入配置、移除环境中的 key、构造真实 gateway；无注入时仍走 Fake；`_serve` 接受可选 `ModelGateway`。
- 仍是单 worker/本机 Host；没有后台/定时 Run，因此不存在“无凭据继续运行”。

## 3. 验收证据

| 检查 | 命令 | 结果 |
|---|---|---|
| 模型注入定向测试 | `uv run --locked python -m pytest tests/harness/integration/test_model_injection.py tests/harness/security/test_env_file.py -q` | **5 passed**：配置完整性/脱敏、env key、per-Run override、缺失凭据 fail closed、`.env` 加载/不覆盖/安全错误 |
| 基础模型验收（确定性） | `uv run --locked python -m pytest tests/harness/acceptance/test_model_provider_acceptance.py -q` | **4 passed**：429 安全 typed error、timeout 安全 typed error、tool/multi-turn payload、stream assembly |
| P0 离线验收 | `uv run --locked python -m pytest tests/harness/acceptance/test_model_{transport,tools,stream,concurrency,remaining}_p0.py -q` | PASS：状态码映射、malformed/redirect、复杂/并行工具、流式截断、并发凭据隔离、ContextBuilder 边界、tool-result 角色 |
| P1 本地故障代理 | `uv run --locked python -m pytest tests/harness/acceptance/test_model_faults_p1.py tests/harness/acceptance/test_model_host_p1.py -q` | PASS：429/超时手动重试、流式中断、慢流、大响应、本地并发、HTML/redirect/连接失败、Host 端到端/双 Session/busy |
| Harness 全门禁 | `uv run --locked python scripts/check.py --batch Batch10` | **PASS，452 passed，2 skipped**；Ruff/格式、mypy 96 源文件、wheel 构建、隔离 venv 安装与包外导入 |
| 真实模型基础验收 | `uv run --locked python scripts/model_acceptance.py --env-file .env --case all` | **PASS**：tools / multi-turn / stream 全部通过 |
| P2 真实安全/能力验收 | `uv run --locked python scripts/model_p2_acceptance.py --env-file .env --case ...` | **PASS**：401 拒绝、404、72,000 字符长上下文、复杂工具 schema、2 路并发 |
| 真实 429/超时/流式中断 | 未强制制造 | **NOT RUN**；由 P0/P1 故障注入覆盖 |
| 前端 per-Run header | 未实现 | **NOT RUN** |

### 3.1 基础验收矩阵

| 能力 | 真实 Provider | 确定性/本地故障 | 结论 |
|---|---|---|---|
| 工具调用 | PASS（简单 + 复杂 schema） | PASS（tool_0/参数/schema/并行） | 基础通过 |
| 多轮 | PASS（两轮 final） | PASS（消息角色/顺序） | 基础通过 |
| 流式 | PASS（正常完成） | PASS（正常/截断/断连/慢流） | 基础通过 |
| 429 | NOT RUN（未强制） | PASS（typed/safe；本地 429→手动重试） | 处理通过；真实恢复未验收 |
| 超时 | NOT RUN（未强制） | PASS（typed/safe；本地慢响应→手动重试） | 处理通过；真实网络恢复未验收 |
| 长上下文 | PASS（72,000 字符输入） | 未覆盖 ContextBuilder 4096 截断 | 模型端点基础通过；Host 上下文策略另测 |
| 并发 | PASS（2 路真实调用） | PASS（并发凭据隔离） | 基础通过 |
| 401/404 | PASS（真实无效 key/路径） | PASS（状态码映射） | 通过 |
| 5xx/异常 payload | 未强制真实故障 | PASS（typed/safe） | 适配层通过 |

P0/P1 测试已加入 Batch10 required tests；P2 脚本保留为需 `.env`、会产生真实调用的发布前验收。

测试覆盖：完整/部分/无环境变量；`backend/.env` 加载、引号/注释、已有进程环境优先、非法行安全错误；key 不出现在 `repr`；默认 key 与 `use_model_credential` override 的 Authorization header；调用结束恢复默认；缺失凭据抛安全错误；Host wheel 不依赖业务包。

## 4. 限制

1. **外部注入是单用户过渡**：同一进程所有 Run 默认共享注入 key；无法按前端用户隔离。
2. **`backend/.env` 是本机文件**：已被 `.gitignore` 忽略；不要提交或粘贴；CLI 读取后移除模型 key，但读取前同用户进程/管理员可能看到 env。
3. **前端 per-Run 未实现**：Control API 尚无模型凭据 header；`use_model_credential` hook 已存在，后续在受信 Transport 接入，无需改 Core/Runtime。
4. **真实 429/超时/流式中断未强制**：没有对真实 Provider 制造限流/网络中断，避免流量滥用与不可控计费；P0/P1 已覆盖 typed/safe、手动重试、连接中断/慢流，真实限流恢复/Retry-After 语义仍未验收。
5. **Host 长上下文策略未验证**：真实模型接受 72,000 字符输入，但 Host `ContextBuilder` 仍是固定 4096 上下文预算；两者的截断/超限行为需单独验收。
6. **无后台/恢复凭据**：恢复 Run 没有新凭据时必须失败，当前没有静默重放旧 key 的逻辑。
7. **模型能力默认假设**：默认 `supports_tools=true`、`structured_output=true`；不兼容 endpoint 需显式关闭/调整，不能声称通用兼容。
8. **真实验收仍是基础样本**：工具/多轮/流式/长上下文/复杂 schema/并发各一次或少量，不覆盖长时间 soak、复杂组合、Provider 侧限流恢复；浏览器 XSS/CSP 未覆盖。C02 的自动 Retry-After/backoff 仍未实现，因此只能验收“安全失败 + 手动重试”。

## 5. 修改文件

新增：

- `backend/src/harness_host/model_injection.py`
- `backend/src/harness_host/env_file.py`
- `backend/src/harness_adapters/model/credentials.py`
- `backend/scripts/model_smoke.py`
- `backend/scripts/model_acceptance.py`
- `backend/scripts/model_p2_acceptance.py`
- `backend/tests/harness/model_acceptance_support.py`
- `backend/tests/harness/integration/test_model_injection.py`
- `backend/tests/harness/security/test_env_file.py`
- `backend/tests/harness/acceptance/test_model_provider_acceptance.py`
- `backend/tests/harness/acceptance/test_model_transport_p0.py`
- `backend/tests/harness/acceptance/test_model_tools_p0.py`
- `backend/tests/harness/acceptance/test_model_stream_p0.py`
- `backend/tests/harness/acceptance/test_model_concurrency_p0.py`
- `backend/tests/harness/acceptance/test_model_faults_p1.py`
- `backend/tests/harness/acceptance/test_model_remaining_p0.py`
- `backend/tests/harness/acceptance/test_model_host_p1.py`
- `docs/runbooks/model-byok-host.md`
- `docs/reports/Model-BYOK-External-Injection.md`

修改：

- `backend/src/harness_host/cli.py`（`.env` 加载、env 注入、真实 gateway、aclose）
- `backend/src/harness_host/composition.py`（`aclose`）
- `docs/adr/ADR-0011-frontend-held-credentials-byok.md`（过渡实现）
- 本地 todo `byok-remaining.md`（模型外部注入完成；前端/C 待办）

## 6. 下一步

1. Control API/Transport 接入 per-Run 模型凭据 header（受信、脱敏、不可进 RunRequest/模型上下文）。
2. 多用户/多客户端隔离与恢复/后台语义测试。
3. 真实模型 endpoint smoke（需用户授权与测试 key），记录 NOT RUN/PASS 证据。
4. C 的 TMDB/Open Library 业务 Provider 共享 key 路径迁移。
