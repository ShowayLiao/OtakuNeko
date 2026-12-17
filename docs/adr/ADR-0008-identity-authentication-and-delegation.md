# ADR-0008：统一用户身份、认证与委托执行

- 日期：2026-10-30
- 状态：Accepted（架构与契约决策；尚未实现）
- 适用范围：Application/Auth、Business Services、MCP、Harness Application、Memory、Journal 与用户数据

## 背景

旧版 `POST /auth/login` 只接受用户名即可创建或取得用户并签发会话，不构成身份认证。现有 Backend 设计虽有 `users` / `user_identities` 草案，但尚未定义本地单用户免密码部署、外部登录身份与 Provider 连接的区别，也未定义后台任务代表用户执行时如何保留 actor、owner 与授权来源。Harness Core 只定义可信执行上下文，不负责注册、登录或建立另一套用户账号。

## 决策

### 1. 本地用户与外部身份

- Identity/User Service 是唯一本地用户权威。每个本地 `user_id` 是服务端生成、稳定、不透明的 UUID；显示名、用户名、邮箱和第三方昵称都不是权限凭据或主键。
- `ExternalIdentity` 的键为 `(issuer, stable_subject)`，其中 `issuer` 由可信 Provider 配置确定，`stable_subject` 来自已验证的 OAuth/OIDC 身份响应。昵称、邮箱及用户提交的 Bangumi ID 不作稳定 subject。
- 一次认证身份最多绑定一个本地用户；一个用户可有多个外部登录身份。已绑定身份登录时映射到现有本地用户；未绑定身份仅能按明确的注册/首用户策略创建新用户。绑定现有用户必须先验证当前本地会话及新 Provider 身份。唯一约束冲突进入显式恢复/人工处理，不自动合并用户。
- `ProviderConnection` 是数据源账户授权，不是 `ExternalIdentity`。Bangumi OAuth 可以用于登录，也可以只用于同步，二者由不同关系记录；不要求每个用户有 Bangumi 账号。解绑 Provider Connection 不删除用户、收藏、进度、日历、记忆或 Harness 历史。
- `UserProfile` 是本地资料权威；`ProviderProfileSnapshot` 是有来源与时间标记的外部资料。同步默认不覆盖用户明确编辑的本地资料。正式使用采用 BYOK：Provider 凭据由前端持有、按请求传入，后端不保存 token/Secret Store；绑定只存 provider/external account/scopes 元数据（见 [ADR-0011](ADR-0011-frontend-held-credentials-byok.md)）。凭据不能作为登录 Session Token 保存或返回。

### 2. 两种认证部署模式

**Local Single User：** 首次初始化通过本机管理命令或一次性本机 setup secret 建立唯一 Owner；初始化原子且不可被任意网络请求重复认领，Owner ID 在重启和升级后保持稳定。默认只监听 loopback。若经反向代理访问，必须显式配置受信代理与公开 Origin。Browser 会话使用高熵 opaque token，服务端只存其摘要，使用 `HttpOnly`、`SameSite` Cookie（HTTPS 下 `Secure`）；写请求检查精确 Host/Origin 并采用 CSRF 防护。不得提供“输入任意用户名即登录”的入口，不默认暴露到 LAN/公网。

**Remote / Authenticated：** Application/Auth 只信任显式配置的 IdP/OAuth Provider；使用授权码流程、PKCE、state/nonce、精确 redirect URI、issuer/audience 校验和短期服务端 Session。Bangumi OAuth 是可选登录身份之一，未来可配置其他 IdP。访问令牌不放入浏览器 `localStorage`，登录回调不会把昵称当身份。

Session 有到期、撤销与轮换语义；登出撤销当前 Session，管理员禁用用户或安全事件可撤销其全部 Session。解绑最后一个可登录身份前必须提供并验证替代登录/恢复路径。失效 Session 不再创建服务请求上下文。新后端不兼容旧任意用户名登录接口。

### 3. Actor、资源 Owner 与委托主体

- `principal_id` 表示经过认证的 **actor**，`principal_kind` 明确为 `user` 或 `system`。普通用户请求中 actor 是本地 `user_id`；系统主体使用单独命名空间的稳定服务身份，不能伪装成人类用户。
- 资源 Owner 从数据库资源行确定，不能由请求体、Tool 参数、MCP `clientInfo` 或模型指定。
- 可选 `authorization_subject_ref` 表示当前被授权访问的本地用户数据主体；普通用户请求默认等于该用户，系统维护任务默认为空。它与 actor 分开记录。
- 可选 `delegation_ref` 只能由服务端在核验有效、未撤销、未过期且范围匹配的委托授权后注入。委托范围是 actor 权限、授权范围及目标业务权限的交集；请求参数不能扩大范围或选择任意用户。Service 每次读取/写入均重新检查资源 ACL 与委托有效性。
- 用户授权的后台任务持久化不可变的 actor、subject、delegation ref、批准范围、到期时间和审计关联。每次派发/恢复均重新核验；授权撤销或到期后停止新的副作用，并将既有 unknown 结果留在核对流程。无用户委托的系统任务只能执行显式系统维护能力，不能读取用户私有数据。
- MCP 凭据认证得到 actor；会话 ID、连接元数据和参数不改变身份。Harness MCP Adapter 传递 Core 产生的可信 actor/subject/delegation binding，Business Service 仍是最终 ACL 权威。

### 4. Harness 与数据归属

不建立 Harness 用户表或 Harness 登录流程。Application/Auth 将认证结果转换为冻结的 `AuthenticatedPrincipal`，再由 Harness Application 构造 `ExecutionContext`。匿名请求不得创建 Run；无用户的系统 Run 必须使用明确系统身份和能力 allowlist。

`ExecutionContext.principal_id` 保持 actor 语义；新增 `principal_kind`、`authorization_subject_ref`、`delegation_ref`。`SessionRef.owner_ref`、Memory 查询 owner scope 按授权 subject 确定；Run、Journal、Approval、ToolInvocation、审计记录同时绑定 actor、subject、delegation。幂等键和审批绑定包含该身份三元组，避免跨主体重放。Core 只存 opaque 引用，不含 Bangumi、OAuth 或业务数据库字段。

### 5. 数据模型与流程

```mermaid
erDiagram
  USER ||--o{ EXTERNAL_IDENTITY : authenticates_with
  USER ||--o{ AUTH_SESSION : owns
  USER ||--o{ PROVIDER_CONNECTION : authorizes
  USER ||--o{ USER_PROFILE : owns
  USER ||--o{ BUSINESS_RESOURCE : owns
  USER ||--o{ MEMORY_RECORD : owns
  USER ||--o{ HARNESS_SESSION : owns
  EXTERNAL_IDENTITY }o--|| IDENTITY_PROVIDER : issued_by
  PROVIDER_CONNECTION }o--|| DATA_PROVIDER : connects_to
  ACTOR ||--o{ DELEGATION_GRANT : may_delegate
  USER ||--o{ DELEGATION_GRANT : subject_of
```

```mermaid
sequenceDiagram
  participant Browser
  participant App as Application/Auth
  participant IdP as IdP or OAuth Provider
  participant Identity as Identity/User Service
  participant Service as Business Service
  participant Harness
  Browser->>App: login / authenticated API request
  App->>IdP: authorization code + PKCE (remote mode)
  IdP-->>App: verified issuer + stable subject
  App->>Identity: resolve ExternalIdentity -> local user_id
  Identity-->>App: local user + session
  App->>App: construct AuthenticatedPrincipal (actor)
  App->>Service: ServiceRequestContext (actor, subject, scopes)
  App->>Harness: ExecutionContext (trusted actor/subject/delegation)
  Harness->>Service: Tool call through Registry/Policy/Executor
  Service->>Service: revalidate grant and resource owner ACL
```

Local Single User skips the remote IdP exchange and resolves the already initialized Owner through the protected local session. Background jobs use the same verified context constructor with an explicit grant, not a forged user ID.

## 后果

- 新 API 的认证与业务请求必须经过同一 Identity/User Service；前端迁移到服务端 Session/OAuth 流程。
- Batch11-A2 固定表、Ports、登录与授权生命周期；Batch11-B/E 实现 Identity/Auth 与真实存储；Batch12/13 使用相同上下文；Batch14 完成端到端浏览器流程。
- 旧登录身份和旧会话不会自动成为新凭据。一次性导入只能在已核实的用户映射下关联记录；无法确认归属的数据进入隔离队列，不按用户名或昵称合并。

## 验收入口

执行规范见 [backend-migration.md](../migration/backend-migration.md) §9。至少验证 Local Owner 重启稳定、远程任意用户名不能登录、OAuth stable subject 唯一绑定、外部资料不覆盖本地资料、登出/解绑/撤销边界、伪造身份拒绝、后台委托失效后停止副作用，以及不同用户的 Library/Calendar/Memory/Journal 隔离。实现状态只能由对应 `docs/reports/` 证据确认。

### Batch12 实现说明（2026-11-09）

MCP OAuth 资源服务器在每次工具调用时验证 bearer token，并将有效的
issuer/subject 映射到本地用户。它构造 `auth_method="mcp_oauth2"` 的受信
`ServiceRequestContext`，不创建或复用浏览器 session。Business Service
检查用户仍为 active，并继续执行 tenant、owner、scope 与当前 delegation
检查。系统身份仍须来自受信 token claims，并由 Identity Service 核验有效委托。
MCP client metadata 和工具参数始终不具备身份权威性。

### 本机 Compose 代理边界补充（2026-11-18）

本机 Compose 可通过单独的前端服务向浏览器提供页面，但只支持本机单用户认证。前端宿主机端口必须绑定 loopback，后端不发布宿主机端口；浏览器的 setup/local-session 请求只有在显式启用 `OTAKUNEKO_LOCAL_ONLY_MODE`、Host 与 Origin 精确匹配且均为 loopback 时才可穿过容器网络。后端还要求受信前端共享密钥、显式启用代理本机认证，以及 loopback `OTAKUNEKO_PUBLIC_ORIGIN`。这组部署条件不构成远端 IdP 登录或 LAN ingress。

后端只信任管理员配置的单一 public origin 来校验 Host/Origin、判断浏览器 scheme 和设置 Cookie `Secure`。浏览器可提供的 `X-Forwarded-*` 不用于身份、地址或 scheme 判定。共享密钥只由前端服务端加入代理请求，不能由浏览器设置。需要 HTTPS 时，TLS 入口也必须只监听 loopback，并在后端配置浏览器实际访问的 HTTPS public origin。
