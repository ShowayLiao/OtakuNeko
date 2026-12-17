# ADR-0011：前端持有凭据（BYOK）与后端无持久密钥

- 日期：2026-11-03
- 状态：Accepted（用户确认正式使用采用前端 BYOK；D 立即重做，模型 Provider/Host 另行按本 ADR 接入）
- 适用范围：Business Provider（Bangumi/TMDB/Open Library）、Model Provider、MCP/业务入口、Harness Host/Adapter、日志/事件/Trace/Eval
- 关联：[ADR-0008](ADR-0008-identity-authentication-and-delegation.md)、[ADR-0007](ADR-0007-media-library-and-sync.md)、[mcp-contract](../compatibility/mcp-contract.md)、[CONTRACTS](../../CONTRACTS.md)

> **2026-11-04 supersession:** For Bangumi user OAuth, ADR-0012 supersedes any refresh-token persistence and the general user-BYOK treatment of public application-level Provider keys. Bangumi user access and refresh tokens are never persisted; public application keys remain distinct trusted deployment credentials.

## 背景

Batch11-D 原实现使用进程内 `CredentialVault`/`credential_ref`，目标是避免 token 进入业务库；用户确认正式产品采用 **bring your own key（BYOK）**：凭据由前端持有，按请求传入后端，后端不建立服务端 Secret Store。该决定同时适用于业务 Provider 与模型 Provider，因此需要明确请求边界、隐私、后台任务和失败语义，避免把“临时内存 vault”误当正式方案。

## 决策

### 1. 凭据所有权与传输

- 凭据（Provider API key、Bangumi OAuth access token、模型 API key 等）由**前端/客户端**持有；后端不提供集中密钥托管，不把某个共享 key 作为默认回退。
- 凭据仅通过 TLS 保护的已认证请求传入；不放入 URL、query、日志、错误文本、事件、Trace、Eval artifact 或模型可见消息。
- 后端只在**单次请求/单次 Run** 的内存中使用凭据；请求结束即丢弃，不写 SQLite/PostgreSQL、Journal、Checkpoint、缓存或磁盘。
- 绑定/账户记录只保存 provider、external account id、granted scopes、状态与审计元数据；不保存 token、refresh token 或可还原密钥的 `credential_ref`。

### 2. Business Service（Batch11-D/E/12）

- `AccountSyncService` 的 import/push/query 等操作每次由调用方传入 transient `credential`；Connector 只在本次调用使用。
- `ProviderConnection` 绑定是**元数据绑定**：注册时用凭据验证 external account（失败不创建 active binding），之后每次同步/回写重新传入凭据。
- 没有凭据时不能执行后台/定时同步；不存在“服务端已有 token 所以无人值守继续跑”的路径。凭据过期/撤销时下一请求失败并要求重新授权。
- 客户端确认提示、绑定成功或模型输出都不能替代服务端 ACL；凭据不改变资源 owner/scope。

### 3. Model Provider / Host（Core 线）

- Host 的受信 Transport 从已认证客户端接收 per-Run 模型凭据；凭据不进入 `RunRequest` 的模型可见字段、消息、工具参数或 Memory。
- Core 不持久化模型凭据；Adapter 仅持有本次调用所需的短生命周期引用，调用结束释放。Journal/Event/Trace/Metrics/Eval 只记录 provider/model 名称与安全状态，不记录 key。
- 缺少凭据时 fail closed；不得回退到共享服务端 key、环境默认 key 或其他 Run 的凭据。不同 Run/客户端不得复用凭据句柄。
- BYOK 下不能假设后台/恢复 Run 自动拥有凭据：恢复请求必须重新提供有效凭据或明确失败；不得用旧凭据静默重放。
- 该能力的具体 DTO/Transport header 在 Core/Host 批次冻结；本 ADR 只固定安全边界。

### 3.1 Host 过渡实现：外部注入（2026-11-03）

- Host 启动时由 CLI 直接加载 `backend/.env`（默认；`--env-file` 可覆盖）或已有进程环境，注入：`HARNESS_MODEL_ENDPOINT`、`HARNESS_MODEL_NAME`、`HARNESS_MODEL_API_KEY`、可选 `HARNESS_MODEL_PROVIDER` / `HARNESS_MODEL_TIMEOUT_SECONDS` / `HARNESS_MODEL_MAX_CONTEXT_TOKENS` / 能力开关。`.env` 已 gitignore；Key 不进入 `HostConfig` JSON、SQLite、Journal、Trace、SSE、Eval 或日志。
- CLI 读取后从进程环境移除 key，构造内存中的 `InjectedModelGateway`；缺失/部分配置 fail closed，不回退 Fake/共享 key。该模式是单用户/本机过渡形态，不能隔离多个前端用户。
- `InjectedModelGateway` 每次模型调用从请求/运行作用域解析凭据；当前默认使用注入凭据，`use_model_credential` 可为一个 Run 覆盖。后续前端 Transport 只需在 Run 调用外设置该作用域，无需改 Core/Runtime。
- 基础验收已成为门禁：P0 离线错误/工具/流式/并发测试与 P1 本地故障代理加入 Batch10 required tests；真实 P2 已通过 401/404、72k 字符长上下文、复杂工具 schema、2 路并发。真实 429/超时/流式中断未强制制造，仍只验证适配层/本地故障行为。
- 最小真实模型 smoke 已通过（DeepSeek-compatible `deepseek-flash` final answer）；完整工具/结构化/429/超时/多轮兼容未验收，不能据此声称通用兼容。

### 4. Frontend/Client 责任

- 前端存储（localStorage/内存）是用户设备边界：XSS、扩展、共享设备会暴露 key；需 CSP、输入转义、避免第三方脚本、明确用户提示和撤销入口。
- 前端不得把 key 写入 URL、Referer、分析事件、崩溃报告或共享日志；使用短生命周期 token，优先 OAuth PKCE/短期 access token，refresh token 由前端安全存储。
- 前端应支持“仅本次会话”/清除 key；后端不提供跨设备共享。

### 5. 失败、错误与审计

- 无效/缺失/过期凭据：返回安全的 `authentication_required`/`provider_unauthorized` 类错误，不回显 key，不回退共享 key。
- 外部写入 unknown：仍需稳定 op key、结果查询和“不换 key 重试”；凭据失效不证明远端未执行。
- 审计只记录凭据类型/provider/账户 id（如已确认）、操作与结果；不记录密钥、Authorization header 或原始 Provider payload。

## 后果

- Batch11-D 立即移除服务端 `CredentialVault`/`credential_ref` 持久化，Connector 改为 per-request credential；绑定改为元数据注册/验证，不再由后端保存 token。
- 真实 Bangumi OAuth/API 仍为 NOT RUN；BYOK 不把 Fake/合同测试变成真实平台证据。
- Core/Host 的模型 Provider BYOK 已实现外部注入过渡：per-call 凭据解析、无持久化、缺凭据 fail closed；最小真实 smoke PASS，完整兼容未验收；前端 per-Run header/Transport 仍未实现。
- 现有 D 报告/运行手册更新；历史报告不重写，以新报告/补录说明取代范围。

### 2026-11-19 修订：浏览器按请求选择模型目标

- 浏览器设置保存用户选择的 Provider base URL 与模型名（前端 localStorage），随 Run 创建、显式 Resume 和连接检查请求提交 `model: {name, endpoint}`；服务端不再配置 `OTAKUNEKO_AGENT_MODEL_ENDPOINT` / `OTAKUNEKO_AGENT_MODEL_NAME`，也不再以后端固定模型作为默认回退。该决定取代 §3.1 中由 Host 环境注入固定 endpoint/name 的过渡形态；`HARNESS_MODEL_*` 外部注入仍保留给 Host/CLI 本机过渡。
- 密钥仍由前端持有并通过 `X-Model-Credential` 每次请求提供；不进入 body、URL、日志、事件、Trace 或持久存储。Run 作用域同时绑定 `use_model_credential` 与 `use_model_target`，执行任务结束清除两者；同一请求重放复用原 Run 的原凭据与原模型目标。
- endpoint 必须是绝对 HTTP(S) URL，带 hostname，无 userinfo/query/fragment；非 loopback 必须 HTTPS；loopback `localhost`/`127.0.0.1`/`::1` 允许 HTTP。路径未以 `/chat/completions` 结尾时由服务端补全，模型 Adapter 只接受完整 POST URL，禁止二次追加。
- 新的 `POST /api/v2/agent/models/check` 用调用方提供的 key 与目标发起一次最小非流式探测（10 秒超时、不跟随重定向），只返回 `ok` 或安全错误码：Provider 401/403 → `provider_authentication_failed`；模型不可用 → `model_not_available`；连接/超时 → `provider_network_failed`；限流/5xx/其他 → `provider_unavailable`。不返回或记录 Provider 原始响应与请求 key。

### 2026-11-21 修订：BYOK endpoint 服务端授权

- 浏览器仍可提交模型名称和 endpoint，但 endpoint 只有在服务端 `OTAKUNEKO_AGENT_MODEL_ENDPOINTS` 精确登记后才可用于连接检查、Run、Resume、标题生成和 AskUser 恢复。服务端先规范化完整 Chat Completions URL，再做精确匹配；未登记目标在任何出站请求或 Run/Session 副作用前拒绝。
- 默认登记 DeepSeek 与 OpenAI 的官方 endpoint。部署管理员可通过环境变量增加自管 Provider；本地 loopback endpoint 也必须显式登记。浏览器凭据不能扩大该目录授权。
- Provider 请求和连接探测均禁用 HTTP 重定向，避免将 BYOK Authorization 转发到另一个目标。自管 endpoint 的 DNS、TLS 证书和服务可达范围属于部署管理员信任边界。

### 2026-11-27 修订：用户明确授权的后台学习凭据

- 后台模型授权在常规连接探测后，再执行一次有超时限制的非流式工具调用探测。探测与正常 Run 一样使用 Provider 默认工具选择，由提示词请求调用测试工具；仅当响应包含预期的工具调用时才授予后台授权。探测失败只返回安全错误码，不保留 Provider 原始响应。
- 用户可在 Personal 学习设置中选择已配置的模型目标和思考强度，并显式授权该模型用于自己的 Incremental/Dreaming 任务。模型目标选择与聊天选择相互独立；服务端继续使用已登记的 endpoint allowlist。
- 前端将所选目标的凭据通过已认证、同源且不重定向的授权请求发送给后端。后端仅将凭据保存在当前进程的主体隔离运行时槽位中，不写数据库、Journal、缓存或日志。授权绑定 tenant、subject、model target 和思考设置，不创建跨用户共享 credential ref。
- 授权存续至用户撤销、凭据替换、subject 授权变更或进程停止。进程重启后授权不存在，设置页须要求用户重新授权。后台任务开始及每次 Provider 调用前须核对当前设置与有效授权；不可用时暂停该 Run 并报告安全状态。
- 进程内授权扩展了后台 Run 使用凭据的期限，范围仅限用户已开启的 Personal 后台学习 Lane、其冻结证据和既定预算。该机制不把凭据持久化，也不授权其他主体、任务或业务 Provider 使用该凭据。

### 2026-11-29 修订：独立工具任务的单次 BYOK 授权寿命与重启失效

- 独立工具任务（非 Session 后台任务，如 `media.summary.gather`）可使用一次性的进程内 BYOK 授权：浏览器提交任务时同时提供 `X-Model-Credential`，后端在当前进程的主体隔离槽位中保存该授权，绑定 tenant、subject、冻结输入引用（`input_ref`/`input_version`）与模型目标。授权在浏览器离开页面后仍可驱动该后台任务，任务结束或授权到期后释放；它不写数据库、Journal、Checkpoint、缓存或日志，不扩大上述 Personal 后台 Lane 的专用范围，也不跨主体共享。
- 派发前、读取上下文前和每次 Provider 调用前，都必须复验当前授权与凭据仍在有效期内且与任务冻结的绑定一致；不可用时不得出站调用模型。工具实际执行前，Policy 与业务服务仍按 `CONTRACTS.md` §1.5 及领域资源 ACL 复验资源权限；凭据与任务授权不能替代资源授权。
- 重启失效语义（单 Worker）：进程重启后内存授权不存在，也不得用旧凭据静默恢复。尚未绑定 Run 的无凭据 Query 拒绝派发；已绑定但从未起跑的 `queued` Run，由 Runtime 在确认绑定、版本、reservation checkpoint 与不存在任何执行事实全部匹配后，以 CAS 安全结算为 `cancelled`，原因 `model_credential_unavailable`，并释放队列名额；已起跑的 Run 沿用既有中断语义，公开安全状态并保留原 Journal。重启不会向 Provider 重投任何模型调用。原任务仍可查询，用户可提交新任务；结果未知的任务保留已有执行事实，不因重启删除或改写。
