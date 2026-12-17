# 浏览器真实聊天、BYOK 与流式输出接线计划

**目标**　在现有聊天页使用用户自己的模型 Key，看到正文边生成边显示。Windows 裸机是默认启动方式，Docker Compose 提供同等功能。

**范围**　单用户本机、一个服务端配置的 Chat Completions 模型、纯文本多轮聊天、取消、刷新历史和断线恢复。业务工具、Personal Memory、后台模型任务和生产切换另行验收。

**基线**　[ARCHITECTURE.md](../../../ARCHITECTURE.md)、[CONTRACTS.md](../../../CONTRACTS.md)、[ADR-0001](../../adr/ADR-0001.md)、[迁移入口](../../migration/MIGRATION.md)、[Batch01–16 计划](2026-10-28-harness-rebuild-batch01-16.md)、[Batch14 前端计划](2026-11-16-frontend-worktree-migration.md)、[ADR-0011 BYOK](../../adr/ADR-0011-frontend-held-credentials-byok.md)、[ADR-0014 流式控制](../../adr/ADR-0014-runtime-loop-streaming-control.md)及[前端协议](../../compatibility/frontend-protocol.md)。以 [F3 报告](../../reports/Batch14-F3-Agent-Application-Frontend.md)和[真实模型报告](../../reports/Model-BYOK-External-Injection.md)为既有证据。

## 1. 固定聊天与凭据契约

- [x] 在 `docs/compatibility/frontend-protocol.md` 和相应 fixture 约定 `X-Model-Credential`。由已登录浏览器随创建 Run 的 POST 提供。显式恢复若会继续调用模型，随该 POST 重新提供。建会话、GET 状态、GET SSE 和取消沿用现有 Cookie 认证。
- [x] Key 缺失返回安全错误。验证发生在新准入或新投递之前。已接纳 Run 的同键请求复用原 Run，凭据不参与请求摘要，重放不替换正在使用的 Key。模型 ID 和 HTTPS endpoint 来自后端配置，首版只接受配置好的上游。
- [x] 沿用 `message.delta` 和已提交终态。增量使用独立事件 ID、空 sequence 和正文 payload。重连游标只跟踪 durable event。

**验收**　合同 fixture 覆盖缺 Key、重复创建、正文增量与 durable 游标。Key 无字段进入 `RunRequest`、上下文或任何持久记录。

## 2. 装配真实聊天后端

涉及 `backend/src/otakuneko_backend/composition.py`、`config.py`、`http_api.py` 以及现有 Harness 状态、会话和模型 Adapter。

- [x] 为业务 HTTP 入口构建一套 SQLite Journal、Transcript、SessionService 和 Runtime，挂载到现有 `create_app()`。复用已验证的构件。启动时运行现有会话修复，关闭时收尾任务并释放模型 HTTP client 与 SQLite 连接。
- [x] 给纯文本 Agent Profile 配置空 capability 集。用现有 Cookie 构造可信身份，保留会话归属和 Run 准入。开放创建会话和 Run 所需的应用写操作。
- [x] 复用 Chat Completions Adapter，通过后端配置指定 endpoint 和模型 ID。浏览器入口启用真实模型前显式检查配置完整，缺配置时给出清晰的不可用状态。

**验收**　默认启动入口可在隔离 SQLite 上挂载 Agent。通过现有测试替身验证登录后创建 Run、第二轮读取历史、重启后读已提交 Transcript，以及未登录与其他主体无法访问。

## 3. 接入前端 BYOK

涉及 `backend/src/otakuneko_backend/agent_http_api.py`、`backend/src/harness_application/sessions/service.py`、模型凭据 Adapter、`frontend/src/features/Settings/ApiSettings.tsx`、`frontend/src/services/agent/client.ts` 和现有同源代理。

- [x] 在现有设置界面接入聊天使用的 Key 输入和清除操作，首版只保留在网页内存中。发送 Run 时由 Agent client 加头。代理只把该凭据头转给受信的 Agent 创建与恢复路由。
- [x] 在 HTTP 认证与同源验证后提取 Key，将凭据作用域绑定到实际执行的异步任务。使用现有 `use_model_credential` 机制，按正常完成、失败和取消路径释放。接入缺 Key、无效 Key 和上游不可用的安全提示。
- [x] 校验真实 BYOK 请求的 HTTPS 浏览器来源及受信代理。浏览器 URL、持久存储、Journal、Checkpoint、Prompt、SSE、Trace 和日志均排除 Key。重启后需要模型调用的显式恢复由用户重新提供凭据。

**验收**　两个并发测试 Run 各自只使用自己的 Key。缺失或重复请求不会产生额外模型调用。凭据安全用例以合成 canary 验证存储、日志和事件投影。

## 4. 把正文增量送到页面

涉及 `backend/src/harness_application/sessions/service.py`、`backend/src/otakuneko_backend/agent_http_api.py`、Runtime 的现有 `progress_sink` 和 `frontend/src/components/chat/index.tsx`。

- [x] 将 Runtime 已有的安全文本进度投影成当前 Run 的 `message.delta`，送到鉴权后的 SSE。复用有界进度机制，为订阅前已到的增量保留有限的进程内缓冲。SSE 合并临时正文和 Journal 事件，断开订阅不取消 Run。
- [x] 前端用现有增量渲染，同一事件只追加一次。收到终态后用已提交答案校准并刷新 Transcript。断线只 GET 重连，刷新后由状态和历史恢复。

**验收**　让测试模型发出首段后停住，Playwright 在模型放行前看到正文。再验证快首段、分段增长、终态一致、取消、断线无第二次 POST，以及 reasoning 和凭据 canary 不出现在浏览器或公开事件里。

## 5. 交付裸机与 Docker 启动方式

- [x] **裸机默认**。在 Windows 用 `backend/` 的锁定 uv 环境启动 Python 后端，用 `frontend/` 的锁定 pnpm 依赖启动 Next.js，SQLite 写入独立本机目录。给现有前端服务器接入 localhost TLS 证书和私钥配置，后端监听回环地址。文档列明证书、同源代理、应用密钥、模型 endpoint/ID、启动与停止命令。
- [x] **Docker 可选**。更新 `backend/business/Dockerfile`，确保运行镜像包含业务包和 Harness 包。更新 `compose.local.yml`、`.env.local.example` 和 `docs/runbooks/local-compose.md`，传入相同的非敏感模型配置、挂载前端 TLS 证书和数据卷。前端只发布回环地址，后端走容器私网。
- [x] 两套启动方式均在浏览器配置模型 Key。文档提供隔离数据位置、初始化登录以及启动失败的诊断入口。

**验收**　裸机在 Docker Engine 停止时通过健康检查、登录、纯文本流式聊天和刷新历史。Compose 实际构建镜像并用同样的浏览器场景通过验收。

> 上述勾选表示实现与文档项已完成；真实 Provider 调用及 Compose 镜像/浏览器验收状态见 [本次实施报告](../../reports/Browser-Agent-BYOK-Streaming.md)，其中 Compose Engine 和授权测试 Key 尚不可用。

## 6. 验收顺序与记录

1. 从 `backend/` 显式确认当前目录，执行 `uv sync --locked` 和 `uv run --locked python -c "import sys; print(sys.executable)"`，确认解释器位于 `backend/.venv`。执行 Agent HTTP、模型注入、前端协议 fixture 与安全测试，并对修改范围运行 Ruff、mypy 和架构依赖审查。
2. 用隔离 SQLite 和可控测试流运行前端 Agent client、SSE、聊天测试及 `pnpm --dir frontend exec playwright test --project=fake-backend e2e/agent.fake.spec.ts`。对裸机与 Compose 使用相同的合成验收场景。
3. 两种模式的离线测试通过后，用用户授权的测试 Key 分别做一次限量真实模型验收。页面收到完成前的正文，第二轮能引用第一轮信息，刷新后历史完整。
4. 在 `docs/reports/` 记录实际命令、退出码、PASS/FAIL/NOT RUN、镜像与浏览器结果。此次接线的结果单独记录，Batch14 整体验收依照 F5 的范围判定。
