# 前端直连新服务协议（Batch14 目标契约）

- **版本/状态：** `frontend-protocol/1.0`，F0 于 2026-11-16 完成目标契约审阅；2026-11-19 修订：浏览器按请求提交模型目标，并新增 `POST /api/v2/agent/models/check`；2026-11-21 修订：新增 Agent AskUser 问题/答案协议（Batch14 F4 提案，见 §3.1）；2026-11-29 修订：新增 Agent 快速推理与独立工具任务路由（§3.2，待批准提案）。实现与验证状态见 `docs/reports/Batch14-F4-AskUser.md`。本文件与 Fixture 不表示 Batch14、G2 或浏览器联调已通过。
- **权威顺序：** 已接受 ADR 与 `CONTRACTS.md` → `ARCHITECTURE.md` → 本协议 → 旧前端代码。业务字段与已实现路由以 `docs/compatibility/service-contracts.md` 为准；修改身份、Run owner 或副作用语义须先修订相应 Contract/ADR。
- **范围：** 将 `feature/frontend-agent-contracts` 的可用前端界面和测试移到重建 worktree。旧 `backend/app/`、`/api/v1/chat` 和旧 DTO 不作为新服务的兼容目标。

## 1. 当前事实与目标边界

| 能力 | 当前代码事实 | Batch14 目标 |
|---|---|---|
| 业务 HTTP | `otakuneko_backend/http_api.py` 提供 `/api/v2` Auth、Catalog、Library、Progress、Plan、Calendar、Settings 等路由 | 前端按现有 Service Contract 直接消费；不转换为旧 collection/subject/schedule DTO |
| Harness | `harness_host/control_api.py` 是 loopback、Host 可信身份配置的 `/v1` JSON 控制入口；不是浏览器会话 API，也未提供浏览器 SSE | `harness_application/api/` 装配经业务认证的浏览器 Agent API 和安全 SSE；不把 Host 凭据给浏览器 |
| Personal | Personal-P1 提供领域与双数据库基础；目前没有浏览器 HTTP 入口 | 在实际 Personal 工作包提供授权读取、纠正、遗忘和设置契约后再接入真实 UI |
| AskUser | 旧前端仅有 Mock/不可用 adapter；F4 起新 Core 定义内建 `ask_user` 的版本化问题/答案协议、Journal 持久化与 Run 暂停恢复（见 §3.1） | 由 `AskUserCard` 接入真实 Run 状态与答案路由；实际开放状态以 `docs/reports/Batch14-F4-AskUser.md` 的验收为准 |

前端浏览器只访问同一站点 origin 下的 `/api/v2`。开发与部署的反向代理必须在实际请求中验证 Cookie、Host、Origin 和流式响应；不能只凭 Next rewrite 配置推断可用。业务浏览器 Session 使用 `otakuneko_session` HttpOnly、SameSite=Lax Cookie，HTTPS 时 Secure；浏览器 API 不接受 `Authorization: Bearer`。不从请求体、查询或旧 `localStorage` token 构造 actor、subject、owner、tenant、scope 或 delegation。若使用 `X-Delegation-Ref`，服务端逐次复验授权。反向代理转发到 loopback 后端时，不能把代理本身的 loopback 地址当作真实浏览器的本地身份；远端入口必须拒绝本地 setup/session 路由，且以真实请求测试这一边界。

Agent JSON 请求体是封闭对象；未知字段及 `principal_id`、`authorization_subject_ref`、`delegation_ref`、`owner_ref`、`tenant_id`、`scopes` 等身份/授权字段返回安全的 `400 invalid_request`，不能忽略后继续把它们传入服务。身份只从有效 Cookie Session 及服务端复验的委托构造。

写业务效果的请求使用 `Idempotency-Key`；相同键和同一规范内容复用原效果，内容不同返回安全冲突。业务 Auth 的创建/撤销遵循既有端点语义。非安全方法须经过后端当前的精确 Host/Origin 与 CSRF 检查；代理不能静默修改成另一个 authority。Provider 凭据只按现有 `X-Provider-Credential` 的单次请求边界传输，不进入 URL、日志、持久 Session 或普通响应。

## 2. 已有业务 API 的前端映射

下表只固定前端入口；请求/响应字段、分页、错误码和资源 ACL 复用 `service-contracts.md`，不另造第二套 DTO。

F0 的合成 SQLite HTTP 样本保留在 `backend/tests/harness/contracts/fixtures/frontend_protocol_v1/business-api-samples.json`。它们是 `http_api.py` 当前实际返回的原始 JSON body，不是新 DTO。**F2 决定（2026-11-17）：** 保留现有 HTTP 投影并由 `service-contracts.md` §1.1/§1.4/§10 明确记录——成功响应直接返回 endpoint DTO（不带 §1.4 envelope），错误体为 `{error:{code,current_revision?}}`，时间为 `datetime.isoformat()`（`+00:00`、微秒），分页游标在 DTO 内 `next_cursor`。前端只按 endpoint DTO 消费，不建立运行时转换层；不改后端投影。

| 前端流程 | 方法与路径 | 迁移要点 |
|---|---|---|
| 本地初始化/登录、退出、当前用户 | `POST /api/v2/auth/setup`、`POST /api/v2/auth/sessions/local`、`DELETE /api/v2/auth/session`、`GET /api/v2/me` | 初始化仅 loopback、一次性 setup secret、尚无 Owner；不提供用户名即登录的 `/auth/login` 回退 |
| 远端身份和 Bangumi 连接 | `POST /api/v2/auth/sessions`、`POST /api/v2/auth/bangumi/start`、`GET /api/v2/auth/bangumi/callback` | 只使用经验证的外部身份与受信 callback；外部账户绑定不等同本地登录 |
| 本地目录搜索与媒体详情 | `GET /api/v2/catalog/local-search`、`GET /api/v2/catalog/media/{media_id}` | `media_id` 是内部 opaque ID；外部 `(provider, entity_type, external_id)` 不能作为本地 ID 或同标题合并依据。Collections 的「本地目录」来源使用 local-search，owner 搜索包含本人私有条目，不访问外部 Source。local-search 结果可直接消费 `cover_url`/`display_title`/`community_rating`/`bangumi_id` 可选投影字段渲染卡片，无需逐条补详情请求 |
| Bangumi 在线/离线检索 | `GET /api/v2/bangumi/search`、`GET /api/v2/bangumi/subjects/{external_id}`、`GET /api/v2/bangumi/sources` | 来源显式区分 `bangumi.public`（在线 API）与 `bangumi.archive`（离线快照）；返回真实 `status`、`freshness`、`dataset_version` 与分页。前端不直连 `api.bgm.tv`，也不经 MCP |
| 在线检索来源目录（动态） | `GET /api/v2/catalog/lookup-sources` | 由后端 Provider Registry 动态投影已启用且具备 `lookup_search` 的在线源（`source_id`/`provider_id`/`label`/`priority`/`media_types`/`entity_kinds`/`catalog_persistence_allowed`/署名）；「查找作品」来源下拉与聊天搜索兜底默认选中项都由该目录计算，新注册并启用的 Provider 无需前端改动即自动出现 |
| 外部候选加入收藏 | `POST /api/v2/library/collect` | 候选以稳定 `(provider, entity_type, external_id)` 与 `source_id` 提交；服务端经受管 Provider 物化成功后才存在本地 `media_id`；重复提交幂等，Source 已停用则按当前 gate 拒绝 |
| 搜索结果卡片交互（聊天「搜索动画」） | `GET /api/v2/catalog/local-search`、`POST /api/v2/library/lookup`、`GET /api/v2/catalog/lookup-sources`、`GET /api/v2/catalog/lookup-sources/{source_id}/search`、`GET /api/v2/bangumi/search`、`POST /api/v2/catalog/external-refs/materialize` | 本地结果 <3 条时由前端自行追加一次在线检索作为兜底：来源取 `lookup-sources` 目录中第一个可持久化的在线源，Bangumi 源仍走 `bangumi/search`（保留 freshness），其它源走通用 `lookup-sources/{source_id}/search`（每源独立，不引入服务端联合搜索，遵循 ADR-0029）；卡片「已收藏」徽标走批量 `library/lookup`，不逐条请求；在线候选被选为聊天引用时先显式 `materialize`（C2-light：只创建/复用本地媒体、不建收藏项），再用返回的 `media_id` 走既有本地引用路径；物化按外部身份幂等，不接受客户端标题 |
| 旧跨源联合搜索（兼容弃用） | `GET /api/v2/catalog/search` | 仅为仓库内既有调用保留的有界兼容入口；Media MCP 与新前端不使用 `policy=auto`，新代码不得依赖；退役计划见实施进度报告 |
| 本地媒体、收藏与进度 | `/api/v2/library/media`、`/api/v2/library/items`、`/api/v2/progress/{media_id}` 及其 unit/record 子路由 | Library 与 Progress 分开保存；进度单位按媒体类型显示，不假设均为 Episode |
| 媒体计划、日历、消费活动 | `/api/v2/plans`、`/api/v2/calendar/entries`、`/api/v2/activities` | SourceAiring、用户 Plan、CalendarEvent、Activity 是不同对象；旧 schedule DTO 不进入新客户端 |
| 设置、外部快照与本地合并 | `/api/v2/settings`、`/api/v2/account-bindings`、`/api/v2/snapshots`、`/api/v2/merge-previews`、`/api/v2/operations` | 只执行明确用户选择的本地 Merge；确认引用走受信请求头；远端删除或失败不删除本地记录 |

## 3. 浏览器 Agent API：Batch14 新增目标

以下 `/api/v2/agent` 路由的本机文本 BYOK 与流式范围已在 2026-11-19 的 Browser Agent 接线中实现；这不代表 Batch14 的 F5 验收或 G2 完成。不能把现有 Host `/v1` 当作浏览器 API。所有请求用同一浏览器 Session；Application 从 Identity Service 构造可信 `ExecutionContext`，SessionService/Runtime 执行归属、委托、状态和审批检查。`schema_version` 使用 `1.0`；无身份或失权返回安全错误，不泄露资源存在性。模型 endpoint 与 name 由浏览器在每次 Run/Resume/连接检查请求中提交，服务端不持有固定模型配置。当前浏览器 Profile 开放文本对话与内建 `ask_user` 交互能力（`effect_class=interaction`，答案提交时重新提交模型目标与凭据）；业务工具 capability allowlist 仍为空，不接业务工具或 Personal Memory。

| 方法与路径 | 最小输入 | 最小安全输出/语义 |
|---|---|---|
| `POST /api/v2/agent/sessions` | 空 JSON；`Idempotency-Key` | `201 {schema_version, session_id}`；Session 归当前受信 subject |
| `GET /api/v2/agent/sessions?limit&cursor` | `limit` 1–50，签名/不透明 cursor | `{schema_version, items:[{session_id, created_at, title}], next_cursor}`；只列当前可读 Session；`title` 为服务端生成的短标题，尚未生成时为 `null`（前端显示通用标签，不自行用首条消息内容冒充）；新 Session 时间来自已提交的 SessionRef，迁移前记录没有可信时间时为 `null` |
| `GET /api/v2/agent/sessions/{session_id}/transcript?limit&cursor` | `limit` 1–100，cursor | `{schema_version, entries:[{entry_id,run_id,role,content,turn_id,attempt_no,retry_of_run_id?,client_request_id?}], next_cursor}`；user entry 包含与其 Run admission 对应的 `client_request_id`；历史记录没有 admission 时为 `null`。assistant entry 不含该字段。`turn_id`/`attempt_no` 标识逻辑 Turn 与尝试序号，`retry_of_run_id` 仅重试 Attempt 携带。仅已提交且授权的用户/Assistant 文本，不含 reasoning/tool 原文 |
| `POST /api/v2/agent/sessions/{session_id}/runs` | `{schema_version, client_request_id, input, model:{name,endpoint}, retry_of_run_id?}`；`Idempotency-Key`；`X-Model-Credential` | `202 {schema_version,session_id,run_id,status,state_version,last_durable_sequence}`；同 Session/client_request_id 同请求复用 Run，异内容冲突；接纳后异步执行，HTTP/SSE 断开不重启 Run；带 `retry_of_run_id` 时创建同 Turn 的新 Attempt（目标须为当前最新失败 Attempt，否则 `409 retry_conflict`） |
| `GET /api/v2/agent/sessions/{session_id}/runs/{run_id}` | 无 | `{schema_version,run_id,status,state_version,last_durable_sequence,pending_approval_ref?,pending_invocation_ref?,pending_question?,final_answer?,safe_error_code?}`；`status="waiting_input"` 时必有安全投影 `pending_question`，answered/cancelled/expired 后移除；终态以此及已提交 Transcript 核对 |
| `GET /api/v2/agent/sessions/{session_id}/runs/{run_id}/events?after=N` | `Accept: text/event-stream`；`after` 或 `Last-Event-ID` | 仅当前 Run 的安全 `EventEnvelope` 投影；已提交 durable event 的 `id` 为十进制 sequence，delta 不设 `id`；两种游标同时给出且不一致返回 400 |
| `POST /api/v2/agent/sessions/{session_id}/runs/{run_id}/cancel` | `{schema_version,command_id,expected_state_version}`；`Idempotency-Key` | 当前 Run 状态；取消是 Runtime 命令，不由浏览器断开隐式触发 |
| `POST /api/v2/agent/sessions/{session_id}/runs/{run_id}/approvals/{approval_id}` | `{schema_version,command_id,expected_state_version,decision}`；`Idempotency-Key` | 审批回执；`decision` 仅为 `approve/reject/revoke`，审批仍绑定原 invocation/参数/资源并复验权限 |
| `POST /api/v2/agent/sessions/{session_id}/runs/{run_id}/resume` | `{schema_version,command_id,expected_state_version,model:{name,endpoint}}`；`Idempotency-Key`；`X-Model-Credential` | 原 Run 状态；仅用于明确可恢复状态，不创建第二 Run；必须重新提供密钥与模型目标 |
| `POST /api/v2/agent/sessions/{session_id}/runs/{run_id}/questions/{question_id}/answer` | `{schema_version,command_id,expected_state_version,answer,model:{name,endpoint}}`；`Idempotency-Key` 必须等于 `command_id`；`X-Model-Credential` | 原 Run 状态投影加 `receipt`；仅接受当前 pending question，question 变 answered、Run 进入 `recovering`，应用层随即用本次凭据 resume；同 command 重放返回原 receipt，跨 Session/Run/问题引用 404，版本/过期/幂等冲突 409 |
| `POST /api/v2/agent/models/check` | `{schema_version,model:{name,endpoint}}`；`X-Model-Credential` | `200 {schema_version,status:"ok"}`；不创建 Session/Run/Transcript；成功仅表示目标接受最小探测调用 |
| `POST /api/v2/agent/sessions/{session_id}/title` | `{schema_version,model:{name,endpoint}}`；`X-Model-Credential` | `200 {schema_version,title}`；Session 已有标题时直接返回现有标题，不调用模型；否则要求首轮 user/assistant 已提交，由调用方模型生成一次并持久化；未就绪返回 `409 title_not_ready`，生成失败返回安全 Provider 错误码且不改变现有标题 |
| `DELETE /api/v2/agent/sessions/{session_id}` | 无 body；`Idempotency-Key` | `204`；删除当前可读 Session 的 Transcript 与应用摘要；Session 仍有非终态 Run 时返回 `409 conflict`；不删除 Runtime/Journal 中已提交的 Run 事实 |

`X-Model-Credential` 只可随登录后的 Run 创建、显式 Resume、AskUser 答案提交、标题生成和连接检查 POST 提交，不能放入 JSON body、URL、Session、Transcript、Journal、Checkpoint、Context、Prompt、Trace、公开事件或日志。浏览器仅在 HTTPS 页面调用；Next 同源代理按 HTTPS、方法和精确 Agent 路径筛选并转发此头（含答案路由 `/api/v2/agent/sessions/{session_id}/runs/{run_id}/questions/{question_id}/answer` 的完整路径），其他路由会丢弃该头。后端只接受 HTTPS 请求或携带已配置可信前端代理密钥且 public origin 为 HTTPS 的转发请求。缺少密钥返回 401 `authentication_required`；不安全/不受信传输返回 403 `secure_transport_required`。模型 endpoint 和 name 由浏览器按请求提交（设置保存在浏览器 localStorage），服务端不再从后端配置读取固定模型；连接检查也使用同一 `X-Model-Credential` 头。用户刷新后若需继续模型调用，必须在 Resume 请求重新提供密钥与模型目标。

后端在认证、同源检查和安全传输检查后读取凭据，并用 `use_model_credential` 与 `use_model_target` 将它们绑定到实际异步 Run/Resume task；Resume 必须同时重新提供密钥与模型目标。密钥与目标不参与 idempotency digest；同一请求重放复用原 Run 和原 task 凭据/目标，不会替换正在运行的凭据/目标或新增模型调用。模型目标校验：`name` 1–120 字符且匹配 `^[A-Za-z0-9][A-Za-z0-9._:/-]*$`；`endpoint` 为绝对 HTTP(S) URL、含 host 且无 userinfo/query/fragment，非 loopback 必须 HTTPS，`localhost`/`127.0.0.1`/`::1` 允许 HTTP；路径未以 `/chat/completions` 结尾时由服务端补全。`POST /api/v2/agent/models/check` 使用调用方密钥与目标发起一次最小非流式探测（10 秒超时、不跟随重定向），只返回 `ok` 或安全错误码。Provider 拒绝密钥或暂不可用时，Run status 使用安全码 `provider_authentication_failed`、`model_not_available`、`provider_network_failed` 或 `provider_unavailable`；不输出 Provider 原始错误、响应或密钥。

`POST .../runs` 的 `Idempotency-Key` 必须与 body 中的 `client_request_id` 相同；二者共同标识一次用户发送。相同身份范围、key 与规范化 body 重放返回原 Run；改 key 内容冲突返回 `409 idempotency_conflict`。`X-Model-Credential` 不参与幂等指纹。`202` 仅在请求准入、身份绑定与 Runtime 创建的首个 Run 事实已提交后返回，并带该 Run 的实际 status/version/durable sequence；HTTP handler 不等待 Run 终态。`SessionService.accept_run()` 提供异步接纳边界；Runtime 仍独占 Run 状态转换，HTTP/SSE 断开不取消执行。

重试是同一逻辑 Turn 的新 Attempt，不是恢复已失败 Run：`retry_of_run_id` 指明目标 Run，服务端校验其属于当前 Session 与 owner、处于 `failed` 终态、是该 Turn 最新 Attempt，且 `input.text` 与原 Turn 规范输入一致；任一不满足返回 `409 retry_conflict`（`{error:{code:"retry_conflict",reason}}`，`reason` ∈ `unknown_run`、`not_failed`、`missing_turn`、`stale_attempt`、`input_mismatch`）。重试的 Transcript 追加携带 `turn_id`、`retry_of_run_id`，并在同一存储事务内以 `expected_previous_run_id` 校验最新 Attempt 后分配 `attempt_no`；并发重试只有一个成功，另一个返回 `409 retry_conflict`。重试不重复写入原 Turn 的用户文本；幂等重放仍按 `client_request_id` 返回既有 Run 且不产生新 Attempt。`GET transcript` 按 Turn 投影语义由前端完成：每 Turn 只展示最新 Attempt 的 user/assistant，旧 Attempt 保留在 Transcript 中供审计，失败 Attempt 无 assistant entry 时显示失败占位。

新建 Session 的 `created_at` 由服务端生成并持久化为 UTC RFC3339 时间；`SessionRef.created_at` 对新 Session 保持非空。迁移前的 `application_sessions` 只有 session/owner/tenant，且没有可追溯的创建时间；列表用 application 层 Session 摘要表示这类记录，`created_at` 为 `null`。不得用首条 transcript/outbox 的提交时间或列表请求时间冒充 Session 创建时间。列表按已知时间倒序排列，未知时间的 legacy 记录排在其后，再按 `session_id` 倒序；cursor 锚定 `(created_at, session_id)`。

Run `status` 只取 Core 的 `queued/running/waiting_approval/waiting_input/waiting_reconciliation/interrupted/recovering/succeeded/failed/cancelled/timed_out`；`waiting_input` 表示 Run 正等待 AskUser 答案，必须同时携带 `pending_question`。通用错误体为 `{error:{code}}`，错误码安全且稳定；认证失效为 401，资源不可见为 404，状态或幂等冲突为 409，参数/游标错误为 400。具体可显示文案由前端本地映射，不能展示原始异常。

Agent Contract Fixture 固定以下错误码：Cookie 缺失/无效 401 `unauthenticated`；Run/Resume/检查缺少模型密钥 401 `authentication_required`；资源不可见或委托已失效 404 `not_found`；无效请求/身份字段/模型目标 400 `invalid_request`；游标错误 400 `invalid_cursor`；Browser Agent 数据目录不可用 503 `agent_unavailable`；不安全凭据传输 403 `secure_transport_required`；状态冲突 409 `conflict`；幂等键冲突 409 `idempotency_conflict`；聊天重试目标不合法或已被取代 409 `retry_conflict`；标题生成未就绪 409 `title_not_ready`、生成失败 502 `title_generation_failed`；检查探测结果 401 `provider_authentication_failed`、400 `model_not_available`、502 `provider_network_failed`、503 `provider_unavailable`；AskUser 答案的资源不可见统一 404 `not_found`，版本/幂等/过期/已取消冲突 409 `conflict`，缺少模型密钥 401 `authentication_required`。响应只含 `{error:{code}}`，不回显输入、主体或异常详情。

SSE 使用 `event: run.event`、`data: <安全 EventEnvelope JSON>`；durable 事件 `id` 等于 `sequence`，ephemeral `message.delta/progress.delta` 不占 durable sequence，且永不输出 SSE `id`。当前进程只在有界内存中为最多 64 个 Run 各保留最近 32 条安全正文增量；这是供订阅前重放的临时缓冲，不是进程恢复存储。客户端以 `(run_id,event_id)` 去重，发现 durable sequence 缺口后按最后已确认游标重连/补拉；重连只 GET events，绝不重新 POST run。浏览器断线、超时或刷新不等于 Run 成功、失败或取消。终态只认 Run status/已提交事实；`message.delta` 仅用于即时展示，刷新后的历史以 Transcript 为准。SSE/Event/Trace 不包含原始 reasoning、密钥、完整 Provider payload 或未筛选 ToolResult。

本机 Browser Agent 接线通过 Business HTTP 入口以独立 SQLite Journal/Transcript 组装 `SessionService` 和 Runtime；只要 harness 包可导入且存在服务端数据目录就自动装配（SQLite 默认 `<业务 SQLite 父目录>/browser-agent`，PostgreSQL 需显式 `OTAKUNEKO_AGENT_DATA_DIR`，否则不启动 Browser Agent 且不阻塞业务启动）。模型 endpoint/name 由浏览器按请求提供，服务端无固定模型配置。生产键只有离线合成测试，未在此协议或报告中声称真实 Provider 请求通过。此目标不授予浏览器直接调用 Host loopback 管理端口的权利。

本版不提供用户任意重命名 Session；标题仅在首轮 Assistant 回复后由服务端生成一次并持久化，生成失败时列表返回 `title: null`，前端显示通用标签。`DELETE /api/v2/agent/sessions/{session_id}` 删除 Session 的 Transcript 与应用摘要；仍有非终态 Run 时返回 409，前端随后刷新列表。旧前端相应操作须调用服务端接口，不能在浏览器本地删除显示记录后伪称服务端已删除。新 Session 的 `created_at` 由服务端持久化；迁移前且无法确认创建时间的记录以 `null` 返回，前端应显示通用 Session 标签，不得补造时间。

### 3.1 Agent AskUser 协议（Batch14 F4 提案）

内建 `ask_user` 允许浏览器 Agent 提出一个问题并把 Run 暂停在 `waiting_input`；答案由受信命令接纳后，Run 回到 `recovering` 并由应用层用本次请求的模型目标与凭据 resume 同一 Run。问题、答案与回执是 Runtime/Journal 的 durable 事实，前端只消费安全投影与事件引用；完整不变量见 `CONTRACTS.md §1.7`，实现与验收状态以 `docs/reports/Batch14-F4-AskUser.md` 为准（当前为 NOT RUN 占位，路由在实现落齐前可能不可用）。

**状态投影。** `GET /api/v2/agent/sessions/{session_id}/runs/{run_id}` 在 `status="waiting_input"` 时返回 `pending_question`。投影由服务端从 durable question 生成，只含展示所需字段：

```json
{
  "schema_version": "1.0",
  "run_id": "run-001",
  "status": "waiting_input",
  "state_version": 7,
  "last_durable_sequence": 10,
  "pending_question": {
    "question_id": "question-001",
    "kind": "choice",
    "question": "Which title should I open?",
    "options": [
      {"option_id": "option-1", "label": "First title"},
      {"option_id": "option-2", "label": "Second title"}
    ],
    "expires_at": "2026-11-21T00:10:00Z"
  }
}
```

`pending_question` 不含 `principal_id`、`tenant_id`、`session_id`、`invocation_id`、`status`、`answer` 等内部字段。问题在 `answered/cancelled/expired` 后从状态投影移除，Run 进入 `recovering` 或终态。每个 root 浏览器 Run 同时至多一个 pending question；`expires_at` 为创建时刻 +10 分钟与 Run deadline 的较小值，问题与 Run 等待都不会延长 Run deadline。

**SSE 事件。** 仍使用 `event: run.event` 与安全 `EventEnvelope` 投影。`user_input.requested` 只带问题/调用引用与选项类型，`user_input.answered` 只带引用与终态；两者都不含答案正文、选项文本之外的输入、身份、凭据或 invocation 参数。以下为示意（字段以实际 `EventEnvelope` 为准）：

```text
event: run.event
id: 11
data: {"schema_version":"1.0","event_id":"event-...","run_id":"run-001","sequence":11,"occurred_at":"2026-11-21T00:00:00Z","event_type":"user_input.requested","payload_type":"UserInputRequested","payload":{"question_id":"question-001","invocation_id":"invocation-001","kind":"choice","expires_at":"2026-11-21T00:10:00Z"},"durability":"durable_fact"}

event: run.event
id: 12
data: {"schema_version":"1.0","event_id":"event-...","run_id":"run-001","sequence":12,"occurred_at":"2026-11-21T00:00:05Z","event_type":"user_input.answered","payload_type":"UserInputAnswered","payload":{"question_id":"question-001","invocation_id":"invocation-001","kind":"choice","status":"answered"},"durability":"durable_fact"}
```

客户端以 `question_id` 关联状态投影与事件；收到 `user_input.answered` 后不把本地选择当作 Run 事实，仍以随后状态/Transcript 为准。

**答案提交。** 使用当前 Run 的 `state_version` 与投影中的 `question_id`；`answer.command_id`、`Idempotency-Key` 与请求 body 的 `command_id` 必须一致。凭据只放在请求头，且只在 HTTPS 同源代理下允许：

```http
POST /api/v2/agent/sessions/session-001/runs/run-001/questions/question-001/answer
Content-Type: application/json
Idempotency-Key: answer-command-001
X-Model-Credential: <本次浏览器模型凭据>
```

```json
{
  "schema_version": "1.0",
  "command_id": "answer-command-001",
  "expected_state_version": 7,
  "answer": {
    "schema_version": "1.0",
    "question_id": "question-001",
    "kind": "choice",
    "option_id": "option-2"
  },
  "model": {"name": "example-model", "endpoint": "https://api.example.com/v1/chat/completions"}
}
```

text 问题把 `answer` 换成 `{"schema_version":"1.0","question_id":"question-001","kind":"text","text":"..."}`。choice 答案必须恰好一个 `option_id` 且选项属于该问题；text 答案必须恰好一个 1–1000 字符的 `text`；两者不得混用。

成功（200）返回当前 Run 状态投影加 `receipt`。`receipt` 只含命令、Run、问题与 answered 状态，不含答案正文或凭据；应用层随后用本次模型目标/凭据 resume，前端**不**再额外 POST resume：

```json
{
  "schema_version": "1.0",
  "run_id": "run-001",
  "status": "recovering",
  "state_version": 8,
  "last_durable_sequence": 12,
  "receipt": {
    "schema_version": "1.0",
    "command_id": "answer-command-001",
    "command_digest": "sha256:<64 位十六进制>",
    "run_id": "run-001",
    "question_id": "question-001",
    "status": "answered"
  }
}
```

相同 `command_id` 与规范化内容重放返回已存 receipt（200，不重复执行）；同 key 异内容、或问题已由其它命令完成，返回 409。`expected_state_version` 过期、问题已过期或已取消同样返回 409，前端应重新拉取 Run 状态/事件而不是重试同一命令。

**错误。** 通用错误体仍为 `{error:{code}}`：跨 Session/Run/问题引用或 Run 已无匹配 pending question 返回 404 `not_found`；`expected_state_version` 过期、幂等 key 内容冲突、问题过期或已取消返回 409 `conflict`；缺失 `X-Model-Credential` 返回 401 `authentication_required`；body 形状错误、`Idempotency-Key` 与 `command_id` 不一致或缺失返回 400 `invalid_request`。响应不回显问题文本、输入主体或内部异常。

**凭据规则。** `X-Model-Credential` 只在该精确答案路由由 Next 同源代理转发，且仅在 HTTPS 页面使用；其它路由丢弃该头。凭据不参与幂等 digest，不写入 Journal/Checkpoint/Transcript/SSE/Trace/日志/receipt；刷新或重连后如需继续执行，必须由客户端重新提供（答案请求本身携带一次）。

**前端行为。** `AskUserCard` 位于 composer 上方：choice 渲染为可键盘操作的选项列表，text 渲染为带长度限制的输入框；卡片出现时暂停普通发送但保留停止 Run，并保留用户已在 composer 中输入的草稿。刷新或重连后仅凭 `pending_question` 投影重建卡片，不用 transcript 文本冒充问题。答案提交成功后显示 `recovering` 并等待 Run 状态/事件推进；收到 404/409 时移除或刷新卡片并重新同步 Run，不本地伪造 answered 状态。答案提交成功后，服务端还会把「问题 + 回答」作为一条 user Transcript entry 提交（`entry_id` 为 `{run_id}:answer:{question_id}`），因此刷新后的 transcript 与后续 Run 的入场历史都保留该问答；同一 Run 内它仍只作为 tool observation 出现在续跑上下文，不重复注入。

**Fixtures 与测试。** 协议形状由 `backend/tests/harness/contracts/test_frontend_protocol_ask_user_fixtures.py` 固定（状态投影、请求/回执/响应、边界与无效 payload），安全向量由 `backend/tests/harness/security/test_frontend_protocol_ask_user_security.py` 固定（跨 Session/Run/问题、replay/同键异内容、过期/取消、凭据 canary、代理 allowlist）。这些是纯数据/契约测试，不证明路由已实现；实际路由与前端验收以 F4 报告为准。

### 3.2 Agent 快速推理与独立工具任务（2026-11-29 提案）

以下两个入口复用统一 Agent 身份、模型目标目录、BYOK 传输和 Model Gateway；`purpose` 由服务端注册并固定版本 `1.0`，浏览器不能选择版本、修改服务端指令或扩大预算。`build_inference` 作用域、用途、幂等与调用日志契约见 `CONTRACTS.md` §1.3 与 §8.9，本节只固定 HTTP 形状。2026-11-29 已按本提案实现并验收（含下方新增用途），验收记录见 [MediaAssist 内嵌 AI 能力报告](../reports/MediaAssist-Inline-AI.md)。

| 方法与路径 | 请求 | 成功响应 |
|---|---|---|
| `POST /api/v2/agent/infer` | `{schema_version:"1.0", purpose, input, model:{name,endpoint}, reasoning?}`；`Idempotency-Key`、`X-Model-Credential` | `200 {schema_version, invocation_id, output, usage?}` |
| `POST /api/v2/agent/tasks` | `{schema_version:"1.0", purpose:"media.summary.gather", input:{media_id}, tool_capability_ids:["otakuneko.media_get_detail"], model:{name,endpoint}, reasoning?}`；`Idempotency-Key`、`X-Model-Credential` | `202 {schema_version, task_id, status, run_id?, status_url}`；`status_url` 固定为 `/api/v2/agent/tasks/{task_id}` |
| `GET /api/v2/agent/tasks/{task_id}` | 无 body；仅当前用户 Cookie Session | `200 {schema_version, task_id, status, run_id?, output?, safe_error_code?}` |

**已注册快速推理用途。** `media.review.generate`（`input:{media_id, style?}` → `output:{review:string}`，1 次推理/1536 tokens/30 秒，固定指令要求点评正文 ≤400 字）、`media.description.translate`（`input:{media_id}` → `output:{translation:string, truncated?:true}`，不接受 `style`，输出预算按原文长度动态计算、上限 2048 tokens、45 秒，固定指令要求译文与原文长度相当、不扩写不省略、≤4000 字）、`media.preferences.analyze`（`input:{media_id}` → `output:{summary:string, match_level:"high"|"medium"|"low", matched_preferences:string[], potential_mismatches:string[], evidence_sufficiency:"sufficient"|"insufficient"}`，60 秒/2048 tokens，禁止百分制契合度，固定指令限制 summary ≤300 字、两类列表各 ≤5 条且每条 ≤60 字）。服务端硬上限为单用途 deadline ≤120 秒、单次调用 ≤2048 输出 tokens；前端不得自行提交用途指令、token 预算或来源列表。固定 JSON 输出的用途由服务端固定推理档位（当前为 `OFF`），请求中的 `reasoning` 值会被服务端覆盖，避免隐藏推理 token 挤占输出预算。

**请求约束。** 请求体上限 8 KiB；`input.media_id` 为内部 opaque ID、≤128 字符；`input.style` 可选、≤200 字符，按不可信数据处理（仅 `allows_style` 的用途接受，其他用途携带 `style` 返回 `400 invalid_request`）。`model` 和 `reasoning` 沿用 §3 的模型目标与思考档位校验，endpoint 必须精确登记。`infer` 拒绝任何工具字段；`tasks` 要求非空 `tool_capability_ids`，首版只接受 `otakuneko.media_get_detail`，客户端声明超出服务端有效范围的工具时在派发前安全拒绝，不泄露实际授权范围。身份/授权字段、未知字段与超限载荷均返回 `400 invalid_request`，且必须在外部 I/O 前失败。

**凭据与头。** `X-Model-Credential` 只随上述两个 POST 提交；GET 状态不携带也不接受该头。Next 同源代理在既有精确 allowlist 上增加这两个 POST 的完整路径，其他方法与路径仍丢弃该头。两个 POST 的 `Idempotency-Key` 必填，长度为 1–128 字符。

**幂等与重放。** 键按 `(tenant, 认证主体, 入口)` 隔离；规范摘要覆盖规范化用途参数、模型目标、思考档位，工具任务还覆盖排序后的 `tool_capability_ids`；凭据不参与摘要。同键同摘要复用原效果：快速推理已成功时返回 `200` 及原 `invocation_id`、`output`、`usage`，不再调用 Provider；仍在派发中时返回 `409 idempotency_in_progress`，错误体携带 `invocation_id`；已按安全错误结束时返回原安全错误码（HTTP 502/503/504）并携带 `invocation_id`。同键异摘要返回 `409 idempotency_conflict`。工具任务同键同摘要返回原 `task_id`；用户明确再次生成时使用新键。

**取消与费用。** 关闭弹窗或切换作品时前端只中止 HTTP 等待（`AbortController`），不取消已派发的服务端推理；该次调用仍完成并记账。用户明确重新生成时必须使用新的 `Idempotency-Key`，不得用重试静默复用或重新派发。

**快速推理响应。** `200` 返回调用 ID 与通过用途输出 schema 校验的输出；`usage` 不可得时为 `null`；翻译用途在来源被预算截断时输出附带 `truncated:true`。输入超预算、意外工具提案、截断、无效结构或 Provider 超时均映射为安全错误，不创建 Run/Session/Transcript，也不产生流式响应。调用日志（含 `latency_ms`）、超时与输出预算见 `CONTRACTS.md` §8.9。

**工具任务状态。** `202` 表示 Task Query 已持久接纳，不代表 Run 完成；`status` 为 `queued`（等待派发或 Run 尚未起跑）或 `running`，`run_id` 仅在 Run 绑定后出现。`GET` 只返回 `queued`、`running`、`succeeded`、`failed`、`cancelled`、`timed_out`、`interrupted`；`output` 仅在 `succeeded` 时出现，`safe_error_code` 仅在失败/超时/中断时提供安全码。Query 在绑定 Run 前被拒绝时状态为 `failed` 并附安全原因。查询按当前 actor 复验 tenant/subject，跨用户、跨租户与不存在均返回统一 `404 not_found`，不区分两种情况。

**错误。** 通用错误体仍为 `{error:{code}}`：缺少 Cookie 返回 401 `unauthenticated`；POST 缺少模型凭据返回 401 `authentication_required`；无效请求、身份字段、模型目标或超限载荷返回 400 `invalid_request`；幂等冲突返回 409 `idempotency_conflict`，进行中重放返回 409 `idempotency_in_progress`；资源不可见统一 404 `not_found`；Browser Agent 数据目录不可用返回 503 `agent_unavailable`。响应不回显 Provider 原始错误、凭据或提示词。

## 4. 旧前端能力的处置

| 旧实现 | 迁移决策 |
|---|---|
| 导航、设置布局、响应式 Composer、消息/步骤安全展示 | 移植组件和可独立成立的测试；数据源换为本协议，不保留旧 API 分支 |
| `fetcher.ts` 的 `/api/v1/chat`、`thread_id`、旧 SSE、Next `/api/v1/chat` 代理 | 以新 Agent client/SSE parser 替换；不得把旧事件映射当作新 Run 事实 |
| `client.ts` 的 localStorage bearer、旧 `/auth/login`、旧 collection/subject/schedule DTO | 移除旧请求和身份假设；按 `/api/v2` Cookie、内部 media_id 和新业务 DTO 改写 |
| Memory 面板的 demo/unavailable adapter | 可移植明确标识的演示/不可用视图；无 Personal 读/写/开关 API 前不展示为真实长期记忆 |
| AskUser Mock adapter 与组件 | 以 F4 的 `AskUserCard` 与 §3.1 协议替换真实入口：版本化 `pending_question` 投影、答案提交/幂等/恢复/权限合同与安全 fixture 验收后再开放；Mock 测试可保留但不得冒充真实 Run 状态 |

## 5. 验收与变更规则

合同测试至少覆盖：同源 Cookie/Origin/Host/CSRF、跨用户和撤销委托、幂等与同键异内容、Session/Run 归属、审批绑定、AskUser 状态投影与答案幂等/过期/取消、SSE 断线重连/去重/缺口补拉、终态与 Transcript 一致、reasoning/secret canary 不泄漏、模型目标校验与按 Run 隔离、`/agent/models/check` 各安全码映射。业务 API 在 SQLite 与 PostgreSQL 隔离实例分别验证；旧前端 Mock E2E 不替代新后端 Smoke。Batch14 的 PASS、G3 与生产切换状态仍以 `docs/reports/` 的实际命令和证据为准。

## 6. F2 本机 Compose 访问边界

Compose 运行时，用户继续使用桌面浏览器访问 `http://localhost:<端口>`；容器运行的是提供网页的前端 Node 服务和业务后端。只有前端端口发布到宿主机，且必须绑定 `127.0.0.1`；后端不发布宿主机端口。前端 API 路由在服务端把请求转发到 Compose 内部后端地址，并添加服务端配置的共享密钥。

前端 Node 入口删除浏览器传来的所有 `x-otakuneko-*` 与转发链头，再从 TCP socket 注入可信客户端地址。代理路由继续移除浏览器传来的内部头、Hop-by-hop 头和转发链头，同时保留浏览器 Cookie、原始 Host/Origin 与业务 `Idempotency-Key`。`OTAKUNEKO_LOCAL_ONLY_MODE=true` 仅用于上述 loopback 端口发布的本机 Compose：即使 Docker bridge peer 不是 loopback，也只接受 loopback Host/Origin 的 setup/local-session 请求。该开关不能与公网/LAN 发布组合使用。

默认 HTTP public origin 必须与用户打开的 `localhost` 地址完全相同。使用本机 HTTPS 时，TLS 反向代理也只绑定 loopback，原样转发 Host/Origin，并将后端 public origin 配置为实际 HTTPS 地址；Cookie `Secure` 依据此配置决定。任何 `X-Forwarded-*` 都不用于推断 scheme 或客户端身份。此模式不开放远端 IdP 登录。
