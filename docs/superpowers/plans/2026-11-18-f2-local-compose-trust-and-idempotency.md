# F2 本机 Compose 信任与幂等实现计划

> **面向 AI 代理的工作者：** 必需子技能：使用 `superpowers:executing-plans` 逐任务执行此计划。先写失败测试再改生产代码。不得提交 commit。

**目标：** 让 F2 在本机 Compose 和本机 HTTPS 反代下正确工作，并为账户绑定创建/解绑和 merge preview 补齐幂等重放。

**架构：** 新增独立的本机 Compose 文件，只将前端发布到宿主机 loopback，后端只接收前端容器的受信请求，SQLite 使用新的 named volume。后端以精确配置的 public origin 判断浏览器 scheme，不采用原始 `X-Forwarded-*`；写操作继续由业务 Service 在事务内 claim/complete 幂等记录。

**技术栈：** Starlette、业务 Service、SQLite/PostgreSQL repository、Next.js Node proxy、Docker Compose、uv、Vitest、pytest。

---

## 文件清单

创建：

- `docs/superpowers/plans/2026-11-18-f2-local-compose-trust-and-idempotency.md`：本计划。
- `backend/tests/backend/integration/test_http_trusted_frontend.py`：后端代理信任、scheme、Cookie 与本机认证测试。
- `backend/business/uv.lock`：业务后端镜像的独立锁文件。
- `backend/business/Dockerfile`：构建业务后端容器。
- `compose.local.yml`：只运行本机前端与业务后端的独立 Compose 配置。
- `.env.local.example`：本机 Compose 环境变量说明，不含实际密钥。
- `docs/runbooks/local-compose.md`：复制环境样例、启动、访问和停止本机 Compose 的简明操作说明。

修改：

- `backend/src/otakuneko_backend/config.py`：public origin、受信前端 secret 与本机代理认证配置。
- `backend/src/otakuneko_backend/http_api.py`：代理校验、Host/Origin/scheme 处理，以及 Idempotency-Key handler 接线。
- `backend/src/otakuneko_services/account_sync.py`：绑定创建和解绑事务重放。
- `backend/src/otakuneko_services/media_merge.py`：merge preview 事务重放。
- `backend/tests/backend/contracts/test_account_connectors.py`：绑定幂等合同测试及调用方 key。
- `backend/tests/backend/integration/test_media_merge.py`：preview 幂等测试及调用方 key。
- `backend/tests/backend/integration/test_http_media.py`：HTTP handler 的 Idempotency-Key 验收。
- `backend/tests/backend/contracts/test_adapter_readiness.py`、`backend/tests/backend/security/test_account_scope.py`、`backend/tests/backend/integration/test_postgres_gate04.py`、`backend/tests/backend/integration/test_stage04_provider_provenance.py`：给直接 Service 调用传递测试 key。
- `frontend/src/lib/apiProxy.ts`：本机 Compose 模式的 local-auth 规则与内部头过滤。
- `frontend/src/app/api/[...path]/route.ts`：服务端添加前后端共享 secret，不转发浏览器伪造值。
- `frontend/server.mjs`：删除浏览器传来的所有内部 `x-otakuneko-*` 头。
- `frontend/src/lib/apiProxy.test.ts`、`frontend/src/lib/apiProxy.integration.test.ts`：代理本机登录和内部头回归测试。
- `docs/adr/ADR-0008-identity-authentication-and-delegation.md`：追加本机受信前端部署决策。
- `docs/compatibility/service-contracts.md`：追加代理、Origin、Cookie、Provider credential 和幂等语义。
- `docs/compatibility/frontend-protocol.md`：追加本机 Compose 和本机 HTTPS 反代契约。
- `docs/reports/Batch14-F2-Frontend-API-Migration.md`：记录本次修复和实际验收证据。

不修改：根 `docker-compose.yml`、旧数据库、旧 worktree、用户未提交的其他代码和文件。

## 任务 0：确认基线和运行环境

- [x] 确认当前目录是 `.`，分支是 `refactor/backend-harness-rebuild`；这是本任务给定的 Reconstruction Worktree，不再嵌套创建 worktree。
- [x] 在 `backend/` 执行 `uv sync --locked`；沙盒缓存权限错误后，按 AGENTS 授权重跑成功。
- [x] 在 `backend/` 执行 `uv run --locked python -c "import sys; print(sys.executable)"`，确认解释器为 `backend/.venv/Scripts/python.exe`。
- [x] 运行当前 backend 基线：`cd /d backend && uv run --locked python -m pytest -p no:cacheprovider --basetemp=.artifacts/pytest-f2-baseline-20261118 tests/backend/contracts/test_identity_lifecycle.py tests/backend/contracts/test_account_connectors.py tests/backend/integration/test_media_merge.py tests/backend/integration/test_http_media.py -q` → 38 passed，1 Starlette deprecation warning。
- [x] 运行当前 frontend 代理基线：`cmd.exe /d /c 'cd /d . && pnpm.cmd --dir frontend exec vitest run src/lib/apiProxy.test.ts src/lib/apiProxy.integration.test.ts'` → 2 files / 16 tests passed。PowerShell launcher 和沙盒默认权限均失败，授权重跑通过。

## 任务 1：后端可信前端与 public-origin 行为

**测试：** 新建 `backend/tests/backend/integration/test_http_trusted_frontend.py`。

- [x] 先写失败测试：非 loopback ASGI peer 携带正确前端 secret、loopback public origin、匹配 Host/Origin 时可以完成 setup 和 local session；同一请求缺 secret 或 secret 错误时拒绝。
- [x] 先写失败测试：configured `https://localhost` 请求成功时 Cookie 带 `Secure`；Origin scheme/Host 与配置不匹配时拒绝；伪造 `X-Forwarded-Proto` 不改变结果。
- [x] 先写失败测试：HTTP provider credential 经受信 loopback public origin 代理成功；非 loopback 明文或未受信代理请求拒绝。
- [x] 运行红灯：定向代理测试最初因配置字段/代理校验缺失失败。
- [x] 实现 `BackendConfig` 的新字段和 `from_env` 校验；proxy secret 至少 32 个 ASCII 字节，受信代理必须配置 public origin，非 loopback bind 仍须 direct TLS 或受信代理。
- [x] 实现内部 secret 头的常量时间校验；后端业务 API secret 缺失/不匹配拒绝，健康检查继续可用。
- [x] 修改 Host allowlist 与请求 scheme helper：proxy 请求采用配置中的唯一 public origin；直接 loopback 继续采用原始 ASGI scheme；不读取 `X-Forwarded-Proto`。
- [x] 调整 local setup/session、Provider credential channel 和 Cookie 创建逻辑，遵循获批规格。
- [x] 重跑上述测试至绿灯，并运行 `test_http_media.py` 与 `test_identity_lifecycle.py`；完整定向回归为 61 passed。

## 任务 2：业务写入幂等重放

**测试：** 扩展 `test_account_connectors.py`、`test_media_merge.py` 和 `test_http_media.py`。

- [x] 为绑定创建写失败合同测试：相同 key + 同 Provider/account 返回相同 binding；不同 account 复用 key 返回 `request_key_reused`；credential 不出现在幂等结果。
- [x] 为解绑写失败合同测试：相同 key 重放原结果且不重复改变 revision/timestamp；不同 binding 复用 key 冲突。
- [x] 为 preview 写失败合同测试：相同 key 返回同一 preview ID/内容且不新增 preview/fields；不同 snapshot 复用 key 冲突。
- [x] 运行红灯：新增服务合同测试因 Service 尚不接收 `request_key` 而失败。
- [x] 给 `register_binding`、`revoke_binding`、`create_preview` 加必需 `request_key` 参数，并在 Service 内按 action、授权范围和规范化参数调用 `begin_idempotent_write` / `finish_idempotent_write`。
- [x] 让绑定 credential 只用于只读 provider 验证；事务内写入的规范化参数只含 provider 与 external account ID。
- [x] 让 preview 的幂等结果保存原 preview ID；重放读取现有 preview，不重算或新建记录。
- [x] HTTP handler 对三个 write route 读取 `Idempotency-Key` 并传给 Service；缺失/无效 key 返回稳定错误。
- [x] 更新 backend 测试中所有直接调用这些 Service 的地方，显式传入测试 key。
- [x] 重跑相关 pytest 文件并确认新增重放断言通过；使用 `backend/.artifacts` 唯一 `--basetemp` 和 `-p no:cacheprovider`。

## 任务 3：前端 Compose local-auth 代理

**测试：** 扩展 `frontend/src/lib/apiProxy.test.ts` 和 `apiProxy.integration.test.ts`。

- [x] 先写失败测试：`localOnlyMode=true`、容器 peer 非 loopback、Host/Origin 均为 loopback 时允许本机 setup/local-session；非 loopback Host/Origin 仍拒绝。
- [x] 先写失败测试：浏览器提供 `x-otakuneko-frontend-proxy-secret` 时转发层丢弃它；route 用服务端配置的 secret 覆盖写入；缺服务端 secret 时不伪造信任。
- [x] 运行相关 Vitest 文件确认红灯。
- [x] 为 local-only mode 增加显式参数，保持非 Compose 默认行为不变；只绕过容器 socket peer 地址判断，不放宽 loopback Host/Origin 检查。
- [x] 更新 Node server 删除所有浏览器提供的 `x-otakuneko-*` 和 proxy secret 内部头。
- [x] 更新 API route 在过滤浏览器请求头后设置服务端 secret，并继续保留精确 Host/Origin 与 Cookie。
- [x] 重跑两组 Vitest 确认绿灯：2 files / 17 tests passed。
- [x] 运行定向 ESLint 与前端 `typecheck`；均退出码 0。

## 任务 4：新增隔离本机 Compose

- [x] 在 `backend/business/` 执行 `uv lock` 建立业务包自己的 `uv.lock`，只锁业务后端包及运行依赖，不改变 `backend/uv.lock`。
- [x] 新建 `backend/business/Dockerfile`，从 backend build context 安装业务包和迁移文件，并运行 `otakuneko-backend`。
- [x] 新建 `compose.local.yml`：SQLite named volume、Compose 内部前后端网络、前端端口只绑定 `127.0.0.1`、后端无 host `ports`；项目名默认为 `otakuneko-local`，不设置固定 `container_name`，测试时用独立 `--project-name`。
- [x] 新建 `.env.local.example`，说明复制后生成三个独立的 32 字节随机 secret；不写可用的默认密钥。
- [x] 新建 `docs/runbooks/local-compose.md`，说明复制 `.env.local.example` 为 `.env.local`，填入密钥，启动、访问和停止服务。
- [x] 使用 `backend/.artifacts/f2-compose-config.env` 中的合成值验证 Compose 展开结果：

```powershell
Set-Location -LiteralPath '.'
Get-Location
$localComposeTestEnv = Join-Path $env:TEMP 'otakuneko-f2-compose.env'
@(
  'OTAKUNEKO_FRONTEND_PORT=3187',
  'OTAKUNEKO_LOCAL_SETUP_SECRET=test-only-setup-secret-1234567890',
  'OTAKUNEKO_HTTP_CURSOR_SECRET=test-only-cursor-secret-1234567890',
  'OTAKUNEKO_FRONTEND_PROXY_SECRET=test-only-proxy-secret-1234567890'
) | Set-Content -LiteralPath $localComposeTestEnv
docker compose --env-file $localComposeTestEnv -f compose.local.yml config
```

  检查前端 loopback 映射、后端无公开端口、独立 volume、健康检查 Host 和服务地址；验证后移除临时 env 文件。
- [x] `git diff -- docker-compose.yml` 为空。

## 任务 5：合同、报告与最终验证

- [x] 在 ADR-0008、service-contracts、frontend-protocol 追加获批的代理信任、public-origin 和幂等合同；保留现有未提交文字，只作增量编辑。
- [x] 在 `backend/` 重新同步并确认解释器位于 `.venv`，运行 Batch14 unified gate、Ruff、全量与定向 mypy；结果和限制已记入报告。Batch14 因当前 `scripts/batches.json` 未登记该 ID 退出 1；全量 mypy 有 33 个非 F2 错误，四个 F2 源文件定向 mypy 通过。
- [x] 运行 frontend API proxy Vitest、Task 3 的 targeted ESLint 和 `typecheck`，均退出码 0。
- [x] 检查 Docker Engine 可用性并记录：Docker pipe 不存在，因此 build/up 与浏览器 Auth smoke 为 NOT RUN。
- [x] 运行 PostgreSQL gate；4 项因 `OTAKUNEKO_TEST_POSTGRES_DSN` 未配置而 skip，按 NOT RUN 记录。
- [x] 更新 F2 报告，列出修改文件、命令/退出码、PASS/FAIL/NOT RUN 和剩余风险。
- [x] 最终检查只聚焦本次改动：安全边界、事务原子性、调用方 key、Compose 端口/卷和工作区 diff；未提交、未自动进入 F3、未清理旧数据。
