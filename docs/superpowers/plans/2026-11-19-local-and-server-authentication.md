# 本机免密与服务器多用户认证实施计划

**状态**　提案，供确认部署和认证方案。

**目标**　本机应用首次从网页初始化，日常无需输入用户名或密码。服务器部署支持多用户登录。两种部署复用业务用户、浏览器会话和资源归属模型。

**架构**　由部署选择 `local_single_user` 或 `server_multi_user`。业务后端的 Identity Service 签发会话并解析可信用户，本机使用已初始化的唯一 Owner，服务器使用经验证的 OpenID Connect（OIDC）身份。前端根据后端报告的模式呈现相应入口。

## 当前差距

| 项目 | 当前实现 | 改动 |
|---|---|---|
| 本机首次使用 | `LoginModal.tsx` 有初始化流程，但要求手动输入 `.env.local` 的初始化密钥。启动脚本已经能生成密钥。 | 前端只收一次显示名称，提交后自动进入。启动器和同源代理在服务端协作完成初始化鉴权。 |
| 本机日常使用 | `POST /api/v2/auth/sessions/local` 已经免密。浏览器 Cookie 缺少显式持久期限，服务端会话默认 12 小时。 | 刷新、重开浏览器和服务重启时复用仍有效的会话。过期、清除 Cookie 或主动退出后，显示「进入本机」，点一次即可进入。 |
| 服务器浏览器认证 | `IdentityService` 已有外部身份映射和通用会话。现有浏览器代理拦截远程凭据入口，组装也没有完整的浏览器 OIDC 流程。 | 服务端显式选择部署模式，接入受信 OIDC 登录和用户准入策略。服务器模式关闭本机初始化和本机会话创建。 |
| 外部业务同步 | Bangumi 用户 Token 按请求提供，账号绑定只保存元数据。 | 复用现有同步授权。服务器登录身份与 Bangumi 数据连接继续独立。 |

本机免密的信任来自安装所在机器和仅供本机访问的入口。显示名称用于展示，用户归属由服务端解析。同一台机器上能访问该入口的人共享本机 Owner。需要区分多人身份时，部署服务器模式。

服务器首版使用由部署方配置的 IdP。用户可在 IdP 的网页上输入账号密码，完成后回到 OtakuNeko。可选的内建账号密码需要另行设计密码存储、注册、限速、找回、重置和撤销，属于单独的认证工作。两种部署可以同时运行，各自签发 Cookie、保存数据。把本机数据迁往服务器时，按经授权的用户映射处理。

## 文件与职责

| 文件 | 职责 |
|---|---|
| `docs/adr/ADR-0008-identity-authentication-and-delegation.md`、`docs/compatibility/frontend-protocol.md`、`docs/compatibility/service-contracts.md` | 记录部署模式、网页初始化、会话期限、OIDC 和失败语义。 |
| `backend/src/otakuneko_backend/config.py`、`http_api.py`、`composition.py`、`backend/src/otakuneko_services/identity.py` | 验证部署配置、限定认证入口、复用 Owner 创建与会话记录、装配受信外部身份。服务器 OIDC 流程在业务后端单独装配。 |
| `frontend/src/components/Modal/LoginModal.tsx`、`frontend/src/components/header/User.tsx`、`frontend/src/services/v2/auth.ts` | 显示首次启动、本机重新进入与服务器登录三个状态，已有会话通过 `GET /api/v2/me` 恢复。 |
| `frontend/src/app/api/[...path]/route.ts`、`frontend/src/lib/apiProxy.ts`、`frontend/server.mjs` | 按部署模式限制路由，保留可信入口、Host、Origin 和 Cookie 边界。 |
| `start_all.ps1`、`.env.local.example`、`compose.local.yml`、`docs/runbooks/local-compose.md` | 本机启动自动准备机器间密钥；文档引导用户到浏览器完成初始化。检查其它启动入口是否经过同一组装。 |

## 阶段一　网页初始化与本机免密

- [ ] 先修订 ADR-0008 和 HTTP 协议。明确后端是部署模式权威。本机浏览器仅从 loopback 暴露的同源前端进入，Compose 后端仅在内部网络可达。服务器模式即使从回环地址或可信代理到达，也拒绝本机初始化和登录。后端同时校验会话认证方式适用于当前部署模式。
- [ ] 拟定 `GET /api/v2/auth/bootstrap`。本机返回 `mode=local_single_user` 与 `owner_initialized`。服务器只返回 `mode=server_multi_user`。响应禁止缓存，只公开展示登录入口所需的信息，已有用户资料继续使用 `GET /api/v2/me`。
- [ ] 复用本机 `POST /api/v2/auth/setup` 和原子 Owner 创建。网页只发送显示名称。同源代理丢弃浏览器提供的初始化密钥头，通过部署模式、受信来源、精确 Host/Origin 检查后，仅为该初始化路由注入启动器生成的密钥。密钥只供前端服务端和业务后端使用。并发初始化只允许一个 Owner。若创建成功但响应中断，网页重新查询状态并允许一键进入已有 Owner。
- [ ] 网页首次打开呈现「初始化本机」。提交成功后获得 Cookie 并进入应用。已有 Owner 优先恢复会话，失效后显示「进入本机」。本机 Cookie 的持久期限与服务端会话有效期一致，退出同时撤销服务端会话和清除 Cookie，页面停在未登录状态，等待用户操作。
- [ ] 更新启动提示和使用说明。在 Windows 裸机与本机 Compose 上，用空库和已有 Owner 两种隔离实例各验收一次。覆盖初始化只填显示名称、重开浏览器、重启、过期、一键重进、主动退出、并发初始化、跨来源拒绝和远程伪造代理请求被拒绝。验证旧 Owner 的 `user_id` 与既有业务及聊天记录归属。

## 阶段二　服务器多用户

- [ ] 在单独的服务器部署配置中启用 HTTPS 与受信 OIDC 提供商，按需接受明确配置的 HTTPS 反向代理。去除远程部署对本机代理开关的依赖，验证反向代理自身来自 loopback 时也无法触发本机入口。前端依据后端模式展示服务器登录。
- [ ] 在协议中明确拟新增的 `POST /api/v2/auth/oidc/start` 与 `GET /api/v2/auth/oidc/callback`。采用授权码流程、PKCE、与浏览器绑定的一次性 state 和 nonce、精确 callback，并在服务端验证签名、issuer、audience、时效和 subject。回调只跳回固定同源地址。使用现有业务会话机制签发 Cookie。 [OIDC Core](https://openid.net/specs/openid-connect-core-1_0.html#CodeFlowAuth) · [OWASP 会话管理](https://cheatsheetseries.owasp.org/cheatsheets/Session_Management_Cheat_Sheet.html)
- [ ] 初版只接纳被管理员在 IdP 中授予此应用访问权限的人，以已验证的 `(issuer, sub)` 查找或创建本地用户。以首个授权用户访问和后续再次登录验证 `user_id` 稳定。跨用户同名、同邮箱的测试证明不会误合并，也不会因首次登录自动获得管理员权限。禁用用户后复验会话撤销。
- [ ] 在隔离的测试 IdP 和两个合成用户上验收浏览器登录、回调重放拒绝、准入拒绝和注销。验证用户 A 不能访问用户 B 的收藏、日历、Agent Session、Transcript 或 Run/SSE。Personal 只对实际接入的服务端授权链做跨用户回归。按实际部署矩阵验证 SQLite/PostgreSQL、受信代理与服务重启。

## 验证入口

- [ ] Python 验证从 `backend/` 中先执行 `Get-Location`、`uv sync --locked`、`uv run --locked python -c "import sys; print(sys.executable)"`，确认解释器位于 `backend/.venv`。
- [ ] 后端定向回归执行 `uv run --locked python -m pytest tests/backend/contracts/test_identity_lifecycle.py tests/backend/contracts/test_identity_profile_concurrency.py tests/backend/integration/test_http_trusted_frontend.py tests/backend/integration/test_http_agent_api.py`。新增浏览器认证合同用例集中到 `tests/backend/integration/test_browser_auth_modes.py`。
- [ ] 前端执行 `pnpm.cmd --dir frontend exec vitest run src/services/v2/auth.test.ts src/lib/apiProxy.test.ts src/lib/apiProxy.integration.test.ts src/components/header/User.test.tsx` 及 `pnpm.cmd --dir frontend typecheck`。新增 `frontend/e2e/auth-modes.spec.ts` 覆盖本机和测试 IdP 的浏览器流程。
- [ ] 对照 `ARCHITECTURE.md`、`CONTRACTS.md`、`docs/adr/ADR-0001.md`、`docs/migration/MIGRATION.md` 与 Batch14 计划审查可信身份、会话撤销及资源隔离。各阶段在 `docs/reports/` 分别记录功能、合同、安全和架构审查的实际命令、退出码和 PASS/FAIL/NOT RUN。

## 改动边界

认证由业务后端和浏览器入口处理。Harness Core 和 Personal Service 继续消费服务端提供的可信用户身份。模型 API Key 属于独立的模型调用授权，本计划只验证用户登录与退出不会混淆身份。
