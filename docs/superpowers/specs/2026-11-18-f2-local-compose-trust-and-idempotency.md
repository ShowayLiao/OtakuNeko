# F2 本机 Compose、代理信任与写入幂等设计

**状态：** Draft，等待用户审阅
**范围：** Batch14 F2 的验收补充；不进入 F3，也不实现远端 IdP 登录。

## 1. 目标

修复 F2 报告中与部署和重试有关的阻塞项：

1. 在 Docker Compose 前后端分离时，本机用户可以完成 setup、local login 和 logout。
2. 账户绑定创建、解绑和 merge preview 创建按 `Idempotency-Key` 重放，避免网络未知结果时重复写入。
3. 本机 HTTPS 反向代理的浏览器 Origin、Cookie `Secure` 属性和 Provider 凭据通道采用明确可信的 scheme。
4. 交付一个与现有旧 Compose 和数据库隔离的新本机 Compose 配置，供合成数据验收使用。

远端 IdP/OAuth 登录仍排除。此配置不面向互联网或非本机客户端提供服务。

## 2. 依据与当前证据

适用基线和计划：

- `ARCHITECTURE.md`
- `CONTRACTS.md`
- `docs/adr/ADR-0001.md`
- `docs/migration/MIGRATION.md`
- `docs/superpowers/plans/2026-10-28-harness-rebuild-batch01-16.md`
- `docs/superpowers/plans/2026-11-16-frontend-worktree-migration.md`，F2，尤其第 49–51 行
- `frontend/AGENTS.md`
- `docs/adr/ADR-0008-identity-authentication-and-delegation.md`
- `docs/compatibility/frontend-protocol.md`
- `docs/compatibility/service-contracts.md`
- `docs/reports/Batch14-F2-Frontend-API-Migration.md`

当前实现核对结果：

- `frontend/server.mjs` 删除浏览器提供的 forwarding/client-address 头，并把 socket 对端地址注入前端代理；在 Compose 中这个地址是容器网络对端，不是浏览器所在宿主机的 loopback 地址。
- `frontend/src/app/api/[...path]/route.ts` 保留浏览器原始 Host/Origin，但只附加静态 `x-otakuneko-forwarded-by` 标记。
- `backend/src/otakuneko_backend/http_api.py` 以 ASGI 对端地址执行 loopback 限制，以内部 HTTP scheme 比较 Origin，并据此设置 Cookie `Secure`；`backend/src/otakuneko_backend/config.py` 当前要求非 loopback 监听使用后端直连 TLS。
- `AccountSyncService.register_binding`、解绑 handler/service 和 `MediaMergeService.create_preview` 目前未形成完整的键、操作与结果原子重放；通用 `begin_idempotent_write` / `finish_idempotent_write` 和持久化表已存在。
- 根目录 `docker-compose.yml` 是旧业务配置，会启动旧服务并暴露端口；它不能代表当前业务后端的镜像构建方式。当前没有业务后端 Dockerfile。

## 3. 部署设计

新增独立配置 `compose.local.yml`、业务后端镜像构建文件和 `.env.local.example`。不修改根 `docker-compose.yml`，不复用其容器、数据目录或数据库。

Compose 默认只运行前端和业务后端：

- 前端端口固定发布到 `127.0.0.1:${OTAKUNEKO_FRONTEND_PORT:-3000}:3000`。
- 后端不配置 `ports`；仅通过 Compose 项目网络供前端访问。
- 后端默认使用 SQLite，挂载全新的 Compose named volume 到专用数据目录。Compose 项目名和 volume 名与旧部署分离。
- 不加入 PostgreSQL、Redis、qBittorrent 等旧部署服务。后端保留正常出站能力，以便其 Provider 连接器工作。
- `.env.local.example` 只放变量名和生成说明；实际 `.env.local` 不提交版本控制。setup secret、HTTP cursor secret 和前后端共享 secret 使用独立的随机值，至少 32 字节。
- 前端仅在服务端代理中持有后端地址和共享 secret；浏览器继续只请求同源 `/api/v2`。

业务后端 Docker 镜像从 `backend/business/pyproject.toml` 构建安装 `otakuneko-backend` 包，并携带业务迁移文件。为可复现构建，使用业务包自己的锁文件；不改变 Harness Core 的 `backend/uv.lock` 语义。

## 4. 本机前后端信任边界

增加显式配置 `OTAKUNEKO_FRONTEND_PROXY_SECRET`，前端和后端设置同一个至少 32 字节随机值。前端 API route 在过滤浏览器头后才写入内部头 `X-OtakuNeko-Frontend-Proxy-Secret`；Node 入口删除浏览器提供的所有 `x-otakuneko-*` 内部头和该 secret 头。后端使用常量时间比较校验该头，校验失败的业务 API 请求返回安全错误。secret 不写入响应、日志、Service Context 或数据库。

后端只有在以下条件同时满足时，才把代理请求作为本机请求处理：

1. 前端共享 secret 有效。
2. `OTAKUNEKO_ALLOW_LOCAL_AUTH_VIA_PROXY=true` 明确开启。
3. `OTAKUNEKO_PUBLIC_ORIGIN` 是规范化的单一 loopback Origin。
4. 请求的 Host 与 Origin 精确符合该 public origin。

Compose 设置 `OTAKUNEKO_LOCAL_ONLY_MODE=true`。在该显式本机模式下，前端不再把容器 socket peer 当作浏览器身份；它只允许 setup/local-session 请求具有 loopback Host 与 loopback Origin。此信任依赖 Compose 中固定的 loopback 端口发布和后端不发布端口。直接运行前后端且未启用此模式时，现有对端 loopback 检查保持不变。

后端监听地址与可信 Host 分开处理：Compose 后端可监听容器内 `0.0.0.0`，但 Host allowlist 从 `OTAKUNEKO_PUBLIC_ORIGIN` 派生。非 loopback 监听只有在显式受信前端配置成立，或原有直接 TLS 证书配置成立时才可启动。

## 5. Scheme、Cookie 与 Provider 凭据

采用固定 public origin，而不是转发并信任请求中的 `X-Forwarded-Proto`：

- Compose 默认 `OTAKUNEKO_PUBLIC_ORIGIN=http://localhost:<frontend-port>`。
- 所有 unsafe 请求要求浏览器 Origin 与 Host 精确匹配配置 Origin；当前请求来自前端到后端的 HTTP 不代表浏览器使用 HTTP。
- 会话 Cookie 的 `Secure` 属性由已验证的 public origin scheme 决定；配置为 HTTPS 时始终设置 `Secure`。
- Provider 凭据仅在直连 loopback，或有效受信前端代理且 public origin 为 loopback HTTP/HTTPS 时接受。外部明文 HTTP 和未配置代理的非 loopback 请求仍拒绝。
- 如本机需要 HTTPS，可在宿主机配置只监听 loopback 的 TLS 反向代理，使用 `https://localhost[:port]` 作为唯一 public origin，并原样保留 Host/Origin。该代理仅供本机浏览器使用，不可监听 LAN/公网；HTTP 端口不能作为另一种可用 Origin。
- 不读取原始 `X-Forwarded-Proto`、`X-Forwarded-For` 或转发链；不支持多 Origin、多跳代理或远端 ingress。这样 scheme 和本机身份来自管理员配置及 loopback 发布边界，而不是浏览器可伪造的头。

## 6. 幂等写入语义

所有操作在业务 Service 中执行，handler 只读取并传入 `Idempotency-Key`。身份/租户授权、幂等记录、数据写入和结果完成在同一数据库事务内完成；事务提交前失败时不留下成功结果。相同授权范围、action、key 和规范化参数返回原结果；相同 key 配不同参数返回现有 `request_key_reused` 冲突。不得声称 exactly-once。

### 6.1 账户绑定创建

- `POST /api/v2/account-bindings` 必须提供 `Idempotency-Key`。
- Provider credential 仍只从 `X-Provider-Credential` 读取，先做只读身份验证，不写入数据库或幂等结果。
- 规范化操作参数是 `{provider, external_account_id}`。credential 是证明身份的临时材料，不属于绑定操作结果；同一 Provider/account 换用另一有效 credential 仍表示相同绑定意图。
- 验证成功后，在单个 DB 事务中 claim key、创建 binding、完成幂等结果。相同 provider/account 的重放返回相同 binding；key 复用于另一 Provider/account 返回冲突。
- 首次写入仍要求只读 Provider 凭据验证成功。若同一授权范围、action、key 已有已完成结果，而本次验证失败，Service 可只读重放该 key 指向的同 Provider、同 owner/tenant binding；此路径不创建或修改绑定。若 Provider 验证成功，则仍按 `{provider, external_account_id}` 摘要比较，账号变化返回 `request_key_reused`。Provider 无法验证时不能判断凭据是否指向另一账号，因此只允许返回已存在的同 Provider 绑定，不接受新的身份或写入。

### 6.2 账户绑定解绑

- `POST /api/v2/account-bindings/{binding_id}/revoke` 必须读取 `Idempotency-Key` 并传入 Service。
- action arguments 为 binding ID；解绑状态变更与幂等结果在同一事务提交。相同 key 重放原 binding 结果，不能再次变更 revision/timestamp；不同 binding 共用 key 返回冲突。

### 6.3 Merge preview

- `POST /api/v2/merge-previews` 必须提供 `Idempotency-Key`，参数为 snapshot ID。
- preview、fields 和幂等结果引用在同一事务保存。
- 重放取回原 preview ID/内容，不再读取新快照状态重算或创建第二份 preview。preview 到期语义沿用创建时的 expires_at。

本次不把 local-session 的会话 token 放进幂等记录：它会要求持久化可重放的 bearer token，和当前仅保存 token digest 的会话边界冲突。该低影响重试限制保留在报告中，不把它描述为已解决。

## 7. 合同与 ADR 修订提案

实现前在已有文件末尾增补小节，不覆盖工作区中已有改动：

1. `docs/adr/ADR-0008-identity-authentication-and-delegation.md`：记录“loopback 发布 + 受信前端”的本机 Compose 部署模式；精确 public origin、共享 secret、无公开后端端口是信任条件；Setup/local-session 仍禁止远端入口。
2. `docs/compatibility/service-contracts.md`：记录受信前端 secret 验证、独立 Host allowlist、public-origin scheme、Secure Cookie/Provider credential 规则，以及 binding create/revoke 和 merge preview 的 Idempotency-Key 参数/重放行为。
3. `docs/compatibility/frontend-protocol.md`：记录 Compose local-only 模式、loopback 公布端口约束、内部代理头过滤和本机 HTTPS 代理仅允许 loopback ingress；不接受任意 X-Forwarded-*。

这是安全信任语义的补充；若这些条款与上述基线现有文字冲突，实施时先做最小合同修订并让测试覆盖，不以代码绕过原条款。

## 8. 验收

实现后至少验证：

- 配置与 Compose 静态检查：前端端口只绑定 `127.0.0.1`、后端无 host port、数据 volume 为新命名卷、旧 Compose 无 diff。
- Backend config/HTTP tests：Compose 受信前端 setup/login/logout 成功；无效/missing proxy secret、非 loopback origin、Host/Origin 不匹配、未受信明文请求失败；HTTPS public origin 设置 Secure cookie；Provider credential 只在受信本机/HTTPS 通道通过。
- Service tests：binding create/revoke、merge preview 同 key 同参数重放同一资源；同 key 不同参数冲突；重复请求不新增 binding/preview；使用 fake Provider 和隔离 SQLite，不调用真实账号。
- Python 命令只在 `backend/` 的 uv 环境运行，按仓库要求先 `uv sync --locked`、确认 `sys.executable` 位于 `backend/.venv`，再运行相关测试、Ruff、mypy/门禁并记录完整命令和退出码。
- 使用新 Compose project 和合成 setup 数据做浏览器本机 Auth smoke；通过不同端口运行，避免接触已有 `.next/dev/lock`。不删除、不终止未知开发进程或旧数据。
- 按 F2 计划在隔离 PostgreSQL 重跑相关服务合同；不导入真实旧数据库或用户快照。若环境无 Docker/PostgreSQL，则明确记录 NOT RUN。
- 更新 F2 报告，列出命令、退出码、PASS/FAIL/NOT RUN 和剩余限制；完成后不自动进入 F3、不提交 commit、不清理旧 worktree。

## 9. 明确不做

- 远端 IdP 登录、远程 setup/local-session、公开互联网/LAN ingress。
- 修改或运行旧根 Compose、旧 PostgreSQL/Redis/qBittorrent、旧 worktree 或旧数据库。
- 将后端端口发布到宿主机，接受浏览器提供的来源/协议 forwarding headers，或支持任意代理链。
- F3 chat/history API；local-session bearer token 的幂等持久化。
- 未经验证声称 exactly-once、生产数据安全或完整 F2 已验收。
