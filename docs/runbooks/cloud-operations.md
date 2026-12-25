# Cloud 单机运维手册（RFC-06）

本手册覆盖 OtakuNeko Cloud 单机部署的持续交付、预发布冒烟、发布/回退、备份恢复校验、轻量告警与负载压测基线。配套资产位于仓库根目录的 [compose.cloud.yml](../../compose.cloud.yml)、[.env.cloud.example](../../.env.cloud.example)、[deploy/cloud](../../deploy/cloud)、[deploy/certbot](../../deploy/certbot)、[deploy/nginx](../../deploy/nginx)、[deploy/systemd](../../deploy/systemd) 与 [.github/workflows/cloud-release.yml](../../.github/workflows/cloud-release.yml)。

> **执行边界（必读）**：本手册与相关脚本是已交付的运维资产；本次实现**没有**对生产环境执行任何发布、部署、镜像推送、回滚、备份、恢复或压测动作，也没有提交 Git commit。所有生产变更（首次部署、每次正式发布、回退、恢复演练）都必须由 Owner 单独授权后，由具备宿主机权限的操作者执行。静态测试只验证文件/契约内容，不代表运行时验收；未实测项在交付报告中标记为 **NOT RUN**。

## 1. 资产清单

| 资产 | 作用 |
| --- | --- |
| `compose.cloud.yml` | 生产拓扑：`postgres:16-alpine`、单进程 `backend`、`frontend`、第一方 MCP Sidecar（media/bangumi/personal/tmdb）、`nginx`、`certbot`。仅 `nginx` 发布 80/443，其余服务只在 Docker 私有网络。 |
| `.env.cloud.example` | 宿主机外部密钥模板；复制为 `.env.cloud` 并 `chmod 600`，不得提交真实值。 |
| `deploy/nginx/`、`deploy/certbot/` | Nginx + Certbot 反代、SSE 不缓冲、入口限流与首次证书签发/续期。 |
| `deploy/cloud/backup.sh`、`.lib/` | 每日全量 `pg_dump -Fc` + 附件增量硬链接池备份、清单、保留策略、加密/上传钩子与失败告警。 |
| `deploy/cloud/verify-restore.sh`、`deploy/systemd/` | 每周临时 PG 容器恢复校验与 systemd timer。 |
| `deploy/cloud/alerts.py` | 5 类保命告警纯规则评估器与 Webhook 通知。 |
| `deploy/cloud/release.sh` | `deploy <sha>` 发布编排：预检、强制备份、拉取不可变镜像、Expand-only 迁移守卫、滚动、`/readyz`、DB 校验、冒烟、保存状态。 |
| `deploy/cloud/rollback.sh` | 回退到指定 `sha-<prev>` 并验证登录、业务数据完整性与体验额度/账本一致性。 |
| `deploy/cloud/smoke.sh` | 默认只读 `health` 冒烟；`synthetic` 仅用于隔离预发布环境，绝不调用付费模型。 |
| `deploy/cloud/issue-invites.sh` | 方案 A 体验邀请码宿主机封装脚本：调用容器内 `otakuneko-trial-admin issue` 签发有状态短码 `NEKO-XXXX-XXXX`、导出 `0600` 发放登记 CSV/JSON 并检查全局预算是否为 0。 |
| `manage_invites.bat` / `scripts/manage_invites.ps1` / `deploy/cloud/manage-invites.sh` | 交互式体验邀请码管理台（数字菜单）：支持安全隐藏输入配置 `OTAKUNEKO_TRIAL_MODEL_API_KEY`（自动重载 backend+MCP）、配置档位/全站预算、交互签发短码、查批次、单码/整批作废、暂停/恢复与封禁。 |
| `deploy/cloud/loadtest.js` | k6 单机负载基线脚本（10 / 25 / 50 并发流式 SSE + 业务读 + 体验码兑换/扣费模拟）；仅资产，**NOT RUN**。 |
| `.github/workflows/cloud-release.yml` | 全门禁通过后才发布不可变 `ghcr.io/<owner>/otakuneko-{backend,frontend}:sha-<git_sha>`。 |

## 2. 宿主机目录、依赖与权限

有状态宿主机目录只有两处（与 RFC-06 §3 一致）：

| 路径 | 内容 | 权限/属主 |
| --- | --- | --- |
| `/srv/otakuneko/pgdata` | PostgreSQL 数据目录（compose 命名卷绑定到此处） | 由 postgres 容器用户持有；不要手工改写其中文件 |
| `/srv/otakuneko/attachments` | 附件卷，backend 挂载为 `/data/attachments` | 必须对容器 uid `10001` 可写 |

其余运维状态（与业务数据卷分离）：

- `/srv/otakuneko/backups/snapshots/<UTC时间戳>/`：`database.dump`、`attachments/`、`manifest.json`；`reports/` 存放恢复校验 JSON。可用 `OTAKUNEKO_BACKUP_ROOT` 覆盖，但生产默认路径即 `/srv/otakuneko/backups`。
- `/var/lib/otakuneko/cloud-release/`：发布状态 `release-state.env`（无密钥）、`history.log`、`logs/`（备份日志）、`reports/`（`db_checks.sh live` 报告）；可用 `OTAKUNEKO_CLOUD_STATE_DIR` 覆盖。目录保持 `0700`。
- `/etc/otakuneko/cloud-verify.env`：仅用于回滚后验证的合成金丝雀账户凭据，必须 `0600`，见第 7 节。

准备示例（由 Owner 授权的操作者在宿主机执行）：

```bash
sudo install -d -m 0755 /srv/otakuneko
sudo install -d -m 0700 /srv/otakuneko/pgdata
sudo install -d -m 0755 /srv/otakuneko/attachments
sudo install -d -m 0700 /srv/otakuneko/backups /var/lib/otakuneko/cloud-release
# attachments 必须对 backend 运行用户 uid 10001 可写（按宿主实际 uid 映射调整）
sudo chown -R 10001:10001 /srv/otakuneko/attachments
```

宿主机需要：Docker Engine + Docker Compose v2（`docker compose version`；preview override 使用 `!override`，需要较新的 Compose v2）、`bash`、`python3`、`curl`、`flock`（util-linux）、`rsync`、`stat`、`awk`、`sed`、`mktemp`，以及备份加密/上传钩子所需的工具。私有 GHCR 镜像需操作者预先 `docker login ghcr.io`（`read:packages`），脚本自身不保存 registry 凭据。

## 3. 外部密钥（`.env.cloud`，`0600`）

生产密钥全部由宿主机 `.env.cloud` 显式注入，**禁止容器内自动生成**。从模板创建后必须替换全部占位符：

```bash
cp .env.cloud.example .env.cloud
chmod 600 .env.cloud
# 编辑并替换所有 REPLACE_WITH... 占位符；不要提交 .env.cloud
```

必需项（`release.sh` 发布前强制非空且非占位符）：

- 镜像：`OTAKUNEKO_BACKEND_IMAGE`、`OTAKUNEKO_FRONTEND_IMAGE`（`ghcr.io/<owner>/otakuneko-{backend,frontend}:sha-<40位git sha>`）。
- 对外入口/TLS：`OTAKUNEKO_PUBLIC_ORIGIN`（公网 HTTPS origin，无路径/查询/凭据/回环地址）、`OTAKUNEKO_CERTBOT_EMAIL`、`OTAKUNEKO_CERT_NAME`（默认 `otakuneko`）。
- PostgreSQL：`OTAKUNEKO_POSTGRES_USER`、`OTAKUNEKO_POSTGRES_DB`、`OTAKUNEKO_POSTGRES_PASSWORD`、`OTAKUNEKO_POSTGRES_DSN`（DSN 中用户/密码/库名必须与前三项一致，指向 `postgres:5432`；密码使用 URL-safe 随机值）。
- 内部通信与游标：`OTAKUNEKO_REVERSE_PROXY_SECRET`（≥32 字节 ASCII，Nginx 覆写 `X-Otakuneko-Proxy-Secret`）、`OTAKUNEKO_HTTP_CURSOR_SECRET`、`OTAKUNEKO_MCP_INTERNAL_SECRET`。
- 静态加密主密钥（32 字节 urlsafe-base64）：`OTAKUNEKO_ACCOUNT_CREDENTIAL_KEY`、`OTAKUNEKO_SOURCE_CREDENTIAL_KEY`（生产契约要求填充；模板为该项提供占位符，发布前必须替换为真实 urlsafe-base64 32 字节密钥并离线备份）。这些密钥丢失将导致已加密凭据不可解密，必须离线安全备份。
- `OTAKUNEKO_WEB_RETRIEVAL_KEY` 预留可空，非空时必须是 32 字节 urlsafe-base64 密钥。
- 纯 BYOK 部署设置 `OTAKUNEKO_TRIAL_ENABLED=false`，可留空邀请码密钥、试用 API Key 和试用配置。默认开启试用时需要以下配置。
- 体验通道：`OTAKUNEKO_INVITE_TOKEN_SECRET`、`OTAKUNEKO_TRIAL_MODEL_API_KEY`（DeepSeek 独立子 Key + 上游平台硬限额；不得把 API Key 写入 profile JSON）。`OTAKUNEKO_TRIAL_PROFILES_JSON` 也由 `release.sh` 要求非空。
- 可选外部数据源：`OTAKUNEKO_TMDB_READ_ALLOWED` / `OTAKUNEKO_TMDB_AGENT_ALLOWED`（默认 false）只控制部署许可；**Cloud TMDB 仅支持每账号个人 BYOK**，用户在「插件与 MCP → otakuneko-tmdb → 管理 → 个人检索凭据」保存自己的 Token，密文按账号隔离。`OTAKUNEKO_TMDB_READ_ACCESS_TOKEN` 仅适用于 `local_single_user`，在 `server_multi_user` 被忽略；如误设非空值，后端启动日志仅按变量名告警、不输出值，也不会回退读取 `tmdb.api` 的 local-owner 记录。
- 可选 Provider 出站代理：`OTAKUNEKO_PROVIDER_PROXY`（仅传给 backend 的 provider 客户端；默认留空直连，不读取宿主机隐式代理，不写入日志，不传给 MCP sidecar）。容器内必须使用容器可达地址。
- 可选 Bangumi OAuth：`OTAKUNEKO_BANGUMI_CLIENT_ID` / `OTAKUNEKO_BANGUMI_CLIENT_SECRET` / `OTAKUNEKO_BANGUMI_REDIRECT_URI`（`OTAKUNEKO_BANGUMI_ENABLED=false` 默认关闭）。个人 Bangumi 账户在工具内用 Access Token 绑定。可选值不参与发布强制校验。

`release.sh`/`rollback.sh` 只解析 `.env.cloud` 的键值，不 `source` 执行它；渲染后的 `docker compose config` 含密钥，只写入 `0600` 临时文件，失败时也不会打印。不要用 `bash -x` 运行发布/回滚脚本。`.env.cloud.example` 为 `OTAKUNEKO_SOURCE_CREDENTIAL_KEY` 提供 `REPLACE_WITH_...` 占位符；发布前生成 32 字节 urlsafe-base64 值填入，占位符会被 `release.sh` 拒绝。

## 4. DNS、TLS 首次签发与续期

1. 将 `OTAKUNEKO_PUBLIC_ORIGIN` 的域名 DNS 解析到本机公网地址；放行入站 TCP 80 与 443（80 仅用于 ACME HTTP-01 与 301 跳转 HTTPS）。
2. 在 `.env.cloud` 中设置 `OTAKUNEKO_PUBLIC_ORIGIN`、`OTAKUNEKO_CERTBOT_EMAIL`（可选 `OTAKUNEKO_CERT_NAME`）。
3. 在仓库根目录执行首次签发：

```bash
sh deploy/certbot/issue-initial.sh .env.cloud
```

   该辅助脚本先用 compose 启动仅 `nginx` 的 HTTP-ACME 配置（webroot 位于共享卷 `/var/www/certbot`），通过一次性 `certbot` 服务执行 `certbot certonly --webroot --webroot-path /var/www/certbot`，然后重启 `nginx` 加载真实证书并渲染 HTTPS 配置。证书落盘前 Nginx 对非 ACME 请求返回 503 维护响应；不要在此阶段把 503 当作应用故障。详见 [deploy/certbot/README.md](../../deploy/certbot/README.md)。
4. 续期：compose 的 `certbot` 服务运行 `renew-loop.sh`，每 12 小时执行 `certbot renew --webroot`；Nginx entrypoint 每 6 小时自动 reload 以加载续期证书，不需要宿主机 cron、Docker socket 或 `openssl`。验收时可查看 `docker compose --env-file .env.cloud -f compose.cloud.yml logs --tail=50 certbot` 与 `nginx` 日志，并用 `curl -fsS https://<域名>/healthz` 检查证书链。
5. 隔离预发布/本地 `cloud-preview` 不使用 Let's Encrypt：沿用 mkcert 生成的 `.local/tls/localhost.pem` 与 `localhost-key.pem`，origin 为 `https://localhost:${OTAKUNEKO_PREVIEW_HTTPS_PORT:-8443}`；preview 端口由 `OTAKUNEKO_PREVIEW_HTTP_BIND/PORT`（默认 `127.0.0.1:8080`）与 `OTAKUNEKO_PREVIEW_HTTPS_BIND/PORT`（默认 `127.0.0.1:8443`）控制，`OTAKUNEKO_NGINX_*` 仅用于生产 compose。访问自签根证书时可设 `OTAKUNEKO_CLOUD_CA_CERT`/`SMOKE_CA_CERT` 指向 CA PEM。脚本从不关闭 TLS 校验（禁止 `curl -k`/`--insecure`）。

## 5. CI 门禁与不可变镜像

`.github/workflows/cloud-release.yml` 是自包含的发布流水线：

1. 门禁（全部在发布作业之前完成）：
   - `harness-offline`：`uv sync --locked`、`scripts/check.py --batch Batch10`、`core_smoke.py --scenario full`、离线评估 `--fail-on-regression`；
   - `harness-benchmark` 与 `harness-context-benchmark`：确定性基准、离线上下文基准、baseline 对比与 replay 确定性；
   - `business-offline`：真实 `postgres:16` service，`uv sync --locked --extra postgresql`，`OTAKUNEKO_TEST_POSTGRES_DSN` + `scripts/check_backend.py --work-package Batch11-B --require-postgres`；
   - `frontend-quality`：`pnpm install --frozen-lockfile`、`pnpm lint`、`pnpm typecheck`、`pnpm test`、`pnpm build`；
   - `deploy-config`：离线运行 `deploy/tests` 静态契约断言（不需要 Docker daemon）。
2. 发布（`publish-images`）仅在以下条件成立时运行：仓库变量 `CLOUD_RELEASE_ENABLED=true` 且在受保护的 `main` 上手动触发或 push（`github.ref == 'refs/heads/main' && github.ref_protected == true`）。作业使用受保护环境 `cloud-release`（Owner 在 GitHub 配置 Required reviewers / 仅允许 main 部署，即正式对外发布的 Owner 授权闸门），权限为 `contents: read`、`packages: write`、`id-token: write`。
3. 发布作业通过 `docker/login-action@v3` 登录 `ghcr.io`，用 `docker/build-push-action@v6` 构建并推送：
   - `ghcr.io/<owner>/otakuneko-backend:sha-<github.sha>`
   - `ghcr.io/<owner>/otakuneko-frontend:sha-<github.sha>`

   `provenance: mode=max`、`sbom: true`、`platforms: linux/amd64`；不推送 `:latest` 或可变标签。`<owner>` 由 `GITHUB_REPOSITORY_OWNER` 转小写得到，与 `.env.cloud` 的仓库前缀一致。
4. PR 只运行 `validate-images`：`push: false`、不登录 registry、不授予 `packages: write`，只验证两个 Dockerfile 可构建。
5. 一次性 GitHub 配置（Owner 在仓库 Settings 完成，本次未执行）：为 `main` 启用分支保护（必需检查）；创建 `cloud-release` Environment 并配置 Required reviewers（至少 Owner）与部署分支限制；确认 Actions 的默认 `GITHUB_TOKEN` 可写 packages；按需设置 GHCR 包可见性。完成审批配置后再将仓库变量 `CLOUD_RELEASE_ENABLED` 设为 `true`。发布作业生成含提交 SHA、镜像名和摘要的 `cloud-images.json`。CI 不负责部署，生产发布由第 7 节人工 SOP 执行。

## 6. 隔离预发布、冒烟与端到端验证

**预发布必须隔离**：独立域名/端口、独立 PostgreSQL 库/卷、独立测试用子 Key 与体验邀请码、离线模拟模型上游；不得复用生产 `.env.cloud`、生产数据库或真实用户数据。本地 `cloud-preview` 可通过 `start_all` 的 `cloud-preview` 模式（见 [local-compose.md](local-compose.md)）或：

```bash
docker compose --env-file .env.cloud-local -f compose.cloud.yml -f compose.cloud-preview.yml up -d --build
```

`smoke.sh` 两种模式：

- `SMOKE_MODE=health`（默认，生产只读）：检查 `GET /healthz`（进程存活）、`GET /readyz`（公网仅返回 `{"status":"ok"}`，后端确认 PostgreSQL 可用，连接池指标仅由容器内直连探针提供）、`GET /api/v2/auth/bootstrap`（`server_multi_user`、`no-store`）、未认证 `GET /api/v2/me` 返回 401。不写数据、不调用模型。
- `SMOKE_MODE=synthetic`（仅隔离预发布；需显式 `SMOKE_ALLOW_SYNTHETIC=1`）：注册随机 `smoke_*` 合成账户 → `/me` → 创建本地媒体、收藏条目、进度、观看计划并读回 → 查询体验额度 → 若提供 `SMOKE_TRIAL_CODE` 则兑换合成邀请码并核对 `spent + reserved <= granted`、`available = max(0, granted - spent - reserved)` → `POST /api/v2/agent/models/check`（`{"mode":"managed_trial"}`，仅本地绑定校验，不探测上游不扣费）→ SSE 响应头探针（`text/event-stream`、`X-Accel-Buffering: no`）→ 登出隔离（旧 Cookie 401）→ 登录往返 → 再次登出。脚本**不发送 BYOK 凭据、不接受 Agent Run、不调用任何付费模型**；响应体不打印，密码/邀请码/会话 Cookie 只存在 `0600` 临时文件，退出即清理。

示例（仅隔离预发布；`SMOKE_CA_CERT` 仅当使用自签 mkcert CA）：

```bash
SMOKE_BASE_URL=https://preview.example.test \
SMOKE_MODE=synthetic SMOKE_ALLOW_SYNTHETIC=1 \
SMOKE_TRIAL_CODE="<隔离预发布专用合成邀请码>" \
bash deploy/cloud/smoke.sh
```

完整预发布端到端（注册 → 引导 → 收藏/进度/周计划 → 体验码兑换与离线模拟模型对话 → 合成 BYOK 测试 Key 对话 → 登出隔离）以及迁移/回退演练属于隔离预发布验收活动，必须在 Owner 授权下另行执行并留存证据；`smoke.sh` 与 `loadtest.js` 不等同于该全流程 E2E，本次均 **NOT RUN**。合成模式会残留合成账户，勿对生产开启开放注册或运行合成模式。

## 7. 正式发布 SOP（`release.sh deploy <sha>`）

### 7.1 发布前一次性/每次准备

- Owner 已对这一具体 commit 的正式对外发布给出授权；所需门禁全绿，GHCR 上两种镜像均存在且可拉取（`sha-<40位sha>`）。
- 宿主机已 `docker login ghcr.io`（读权限）；`.env.cloud` 为 `0600` 且全部必需项（含 `OTAKUNEKO_SOURCE_CREDENTIAL_KEY`）非空、非占位符；备份与告警环境（`OTAKUNEKO_ALERT_WEBHOOK_URL` 等）已按第 9/10 节配置。
- **回滚验证金丝雀**：回滚脚本要求一个专用合成金丝雀账户（不是 Owner 或真实用户），至少已收藏 1 条业务数据，并已兑换合成体验邀请码使 `trial_accounts` 已有余额；将用户名/密码写入 `/etc/otakuneko/cloud-verify.env`（`0600`，只含 `CLOUD_VERIFY_USERNAME=` 与 `CLOUD_VERIFY_PASSWORD=` 两行，密码不要含换行，权限不符会拒绝回滚）：

  ```bash
  sudo install -m 600 /dev/null /etc/otakuneko/cloud-verify.env
  # 由 Owner 授权的操作者填入合成金丝雀的 CLOUD_VERIFY_USERNAME / CLOUD_VERIFY_PASSWORD
  ```

  在隔离预发布环境可按冒烟流程注册合成账户、写入至少一条收藏并兑换合成邀请码；生产环境必须由 Owner 单独授权创建和投放合成金丝雀凭据。不要把真实用户密码放进该文件。未配置金丝雀时 `rollback.sh` 会 fail-closed（不会冒险切换后声称已验证）。

### 7.2 执行

```bash
cd <仓库根目录>
bash deploy/cloud/release.sh deploy <完整的40位小写git-sha>
```

脚本严格按顺序 fail-closed 执行：

1. **预检**：解析 `.env.cloud`，要求普通文件（非符号链接）`0600`、必需密钥非空且非占位符、公网 HTTPS origin、渲染后的 compose 为 `server_multi_user` + PostgreSQL（业务与 Harness 均 postgresql）、后端镜像为 `ghcr.io/<owner>/otakuneko-backend:sha-<sha>`、前端镜像同前缀、四个 MCP Sidecar 复用后端镜像、仅 nginx 发布端口；`OTAKUNEKO_CLOUD_PREVIEW` 必须未启用。任何不符立即退出，不触碰现场。
2. **强制升级前备份**：调用 `deploy/cloud/backup.sh`；仅当退出码为 0 且日志报告 `backup complete`、snapshot 目录含 `status=complete` 的 `manifest.json` 与 `database.dump` 才继续。备份失败时镜像和 `.env.cloud` 均未改动；日志存于 `$STATE_DIR/logs/backup-*.log`。
3. **拉取不可变镜像**：`docker compose ... pull backend frontend` 拉取 `sha-<sha>`；同时确保上一版本后端镜像在本地可用（缺失则拉取），作为回滚基线。
4. **迁移回滚兼容守卫（Expand-only）**：读取上一镜像与新后端镜像内打包的 PostgreSQL 迁移文件；上一版本已有迁移必须逐字节一致（否则 checksum/回滚风险拒绝）；所有新增迁移必须为 Expand-only——出现 `DROP` 任何对象、`TRUNCATE`、`DELETE FROM`、`ALTER TABLE ... DROP/RENAME`、列类型变更、`SET NOT NULL`、`RENAME` 等收缩语句即中止，尚未切换镜像。破坏性收缩必须按 Expand/Contract 拆成多次发布并由 Owner 另行授权，脚本不会自动执行。首次部署无上一镜像时记录“无基线”并跳过对比，但后续发布强制执行。
5. **原子更新镜像标签并滚动**：只原子替换 `.env.cloud` 中 `OTAKUNEKO_BACKEND_IMAGE`/`OTAKUNEKO_FRONTEND_IMAGE` 两行（保持 0600 及其他密钥行逐字节不变）。先 `up -d --no-deps` 重建 backend 与 MCP Sidecars，校验运行中 backend 的实际镜像等于新 ref；等待公网 `/readyz`（经 Nginx 到 backend；后端仅在启动迁移完成、连接池可用且数据库查询成功后才返回 200）。随后运行 `deploy/cloud/lib/db_checks.sh live` 只读校验：业务与 Harness 迁移账本连续/checksum 合法、无未验证外键、体验账户 `spent+reserved<=granted`、账户预留/支出与账本逐户一致、全局控制总额/日预留一致；报告写入 `$STATE_DIR/reports/`。
6. **前端与冒烟**：重建 frontend 并校验实际镜像等于新 ref；`nginx -s reload`；运行 `deploy/cloud/smoke.sh`（默认 `health`；`OTAKUNEKO_CLOUD_SMOKE_MODE=synthetic` 仅可用于隔离预发布并需相应 `SMOKE_*` 许可）。升级后冒烟失败视为发布失败，不保存成功状态。
7. **保存状态**：仅全部通过后原子写入 `$STATE_DIR/release-state.env`（`CURRENT_SHA`、`PREVIOUS_SHA`、镜像仓库/当前镜像、最近备份快照与时间等，无密钥；`0600`）并追加无密钥 `history.log`。

**失败处置**：若在切换镜像之后失败，脚本非零退出且不会把新版本记为成功；状态仍指向上一个已验证 sha。按第 8 节执行回滚并保留失败日志；不要手工把镜像标签改回历史版本或绕过 `/readyz`/冒烟。

## 8. 回滚与验证 SOP（`rollback.sh <prevsha>`）

触发条件：发布后出现严重异常（登录不可用、业务读写错误、体验额度/账本异常、迁移与旧版本不兼容等），且 Owner/值班决定回退。回滚是一次生产变更，须按授权与事故流程执行。

```bash
cd <仓库根目录>
bash deploy/cloud/rollback.sh <上一版本完整的40位小写git-sha>
```

脚本步骤（任何验证失败均非零退出，**不得宣称回滚成功**）：

1. 校验 `.env.cloud`（`0600`、非占位符、公网 origin、非 preview）、金丝雀验证文件（普通文件 `0600`、用户名合法、密码非空）与目标 compose 渲染（同生产拓扑约束，镜像为目标 `sha-<prev>`）。
2. 确保目标 backend/frontend 镜像本地存在（缺失则按目标 tag 拉取）。
3. **切换前只读检查**：`db_checks.sh live` 必须 `ok`；并读取 tracked 表行数快照（`users`、`library_items`、`progress_records`、`media_plans`、`calendar_entries`、`trial_accounts`、`trial_redemptions`、`trial_ledger_entries`）与金丝雀 DB 事实。若切换前数据库完整性已失败，拒绝在未理解状态时盲目切换。
4. 原子改写 `.env.cloud` 两行镜像标签为目标 `sha-<prev>`；先重建 backend 与 MCP Sidecars，校验运行镜像，等待公网 `/readyz`。
5. **切换后核对**：
   - `db_checks.sh live` 再次通过（账本/余额守恒、控制汇总、迁移连续、外键已验证）；比较两次报告中迁移表计数不得回退；
   - 8 张 tracked 表行数逐一 `post >= pre`（不得减少；失败列出丢失行数的表）；仅比较迁移报告和行数，不修改业务数据；
   - 重建 frontend、校验镜像、`nginx -s reload`，运行只读 `health` 冒烟；
   - **登录**：金丝雀经公网 HTTPS `POST /api/v2/auth/login`，要求 200、`HttpOnly; Secure; SameSite=Lax` Cookie、`/api/v2/me` 200 且 `user_id` 一致、状态 active；
   - **业务数据**：金丝雀至少 1 条 `library_items`（且不允许已丢失）；`GET /api/v2/library/items?limit=100` 读回条数必须等于 `min(DB 中金丝雀收藏数, 100)`；进度/计划保留在库中；
   - **体验额度与账本一致**：`GET /api/v2/trial/status` 必须 `bound=true`；`granted_micro`/`spent_micro`/`reserved_micro`/`status` 与 PostgreSQL `trial_accounts` 金丝雀行完全一致；`spent + reserved <= granted` 且 `available = max(0, granted - spent - reserved)`；`db_checks.sh live` 已确认账户与 `trial_ledger_entries`、全局控制守恒；
   - 最后删除金丝雀会话并确认旧 Cookie 访问 `/api/v2/me` 返回 401。
6. 全部通过后才原子保存状态：`CURRENT_SHA=<prev>`、`PREVIOUS_SHA=<被回退的 sha>`（便于再次前进/回滚），保留最近备份信息，记录 `LAST_ROLLBACK_AT` 与无密钥历史行。若回退脚本中途失败，状态仍是回退前状态，需人工处置并保留日志；不要直接手工清理数据库或卷。

说明：回滚只负责回到已发布过的旧不可变镜像并验证；旧镜像必须能读取 Expand 后的 schema（由发布时的 Expand-only 守卫与预发布迁移/回退演练保证）。回滚不会撤销已应用的 expand 迁移（向前兼容设计），Contract 阶段需后续单独发布。

## 9. 备份与恢复验证

### 9.1 每日一致性备份（`backup.sh`）

```bash
bash deploy/cloud/backup.sh
# 可选参数：--compose-file FILE --env-file FILE --project-name NAME --postgres-service postgres
```

- 单次 `pg_dump -Fc` 从运行中的 compose `postgres` 服务导出整库（业务账本 + 体验账本 + Harness Journal/Transcript/Host schema 同一一致快照），随后在临时无端口 `postgres:16-alpine` 容器恢复以采集权威表行数、迁移证据与 trial 事实写入 `manifest.json`；不是对运行数据库做破坏性操作。
- 附件以 `rsync -aH --link-dest=<previous>/attachments` 增量同步到硬链接池；本地保留 7 天（`OTAKUNEKO_BACKUP_LOCAL_RETENTION_DAYS`），异地保留 30 天（`OTAKUNEKO_BACKUP_REMOTE_RETENTION_DAYS`）。
- 可选异地/加密：`OTAKUNEKO_BACKUP_REMOTE_DIR`（挂载的异地盘）、`OTAKUNEKO_BACKUP_ENCRYPT_CMD`（加密钩子，产物写 `$OTAKUNEKO_BACKUP_STAGING_DIR`，不得改动硬链接池）、`OTAKUNEKO_BACKUP_UPLOAD_CMD`（上传钩子）。钩子契约见脚本头部；生产应配置加密钩子与告警 Webhook（`OTAKUNEKO_ALERT_WEBHOOK_URL`），否则异地/明文与失败静默风险由操作者承担。脚本失败会向 Webhook 发送脱敏失败通知并返回非零。
- 隔离性：backup 只读取生产 compose 的 postgres；恢复验证使用独立临时容器/端口禁用。备份前需确保 `/srv/otakuneko/attachments` 存在（compose 挂载同路径）。
- systemd：`deploy/systemd/otakuneko-backup.service` + `otakuneko-backup.timer`（每日）；`otakuneko-restore-verify.service` + `otakuneko-restore-verify.timer`（每周）。unit 约定仓库位于 `/opt/otakuneko`，可选运维环境文件为 `/etc/otakuneko/backup.env`（`EnvironmentFile=-/etc/otakuneko/backup.env`，不存在也可运行；应保持 `0600`，可放 `OTAKUNEKO_ALERT_WEBHOOK_URL`、加密/上传钩子命令、保留期/异地目录覆盖；不要把 `.env.cloud` 直接挂给 unit）。安装启用（Owner 授权后）：将/链接仓库放到 `/opt/otakuneko`，复制 unit 到 `/etc/systemd/system/`，按需创建 `/etc/otakuneko/backup.env` 后 `systemctl daemon-reload && systemctl enable --now otakuneko-backup.timer otakuneko-restore-verify.timer`。

### 9.2 每周自动恢复校验（`verify-restore.sh`）

```bash
bash deploy/cloud/verify-restore.sh                    # 校验最新 complete 快照
bash deploy/cloud/verify-restore.sh --snapshot /srv/otakuneko/backups/snapshots/<UTC时间戳>
```

在临时、无主机端口、`--network none`、tmpfs 数据目录的 `postgres:16-alpine` 中执行 `pg_restore --exit-on-error`，校验：dump SHA-256/字节数与 manifest 一致、附件树文件数/字节数一致、`schema_migrations` 版本/name/checksum 与 manifest 一致且各迁移表从 1 连续、全部 tracked 表行数与 manifest 一致、零未验证（`NOT VALID`）外键、`trial_accounts` 满足 **`spent_micro + reserved_micro <= total_granted_micro`**、账户 `reserved_micro`/`spent_micro` 与 `trial_ledger_entries` 逐户对账、`trial_global_control` 总额/日预留一致。报告写入 `$OTAKUNEKO_BACKUP_ROOT/reports/restore-verify-*.json`；配置 `OTAKUNEKO_ALERT_WEBHOOK_URL` 时无论 PASS/FAIL 均通知（失败告警）；失败返回非零。真实备份与恢复实测（含异地恢复、RPO/RTO 记录）需在 Owner 授权的演练窗口执行并回填报告；本次 **NOT RUN**。

## 10. 五条保命告警（`alerts.py`）

`deploy/cloud/alerts.py` 为无依赖规则评估器：读取一个 JSON 快照（stdin 或 `--input`），可选 `--notify`/`--notify-always` 经 `OTAKUNEKO_ALERT_WEBHOOK_URL` POST（超时 `OTAKUNEKO_ALERT_WEBHOOK_TIMEOUT_SECONDS`，URL 与已知密钥在输出/告警中脱敏；不会打印 Webhook URL）。退出码：0 评估/通知成功（可能存在告警）；2 输入/用法错误；3 Webhook 配置或投递失败。阈值可用 `--thresholds JSON` 覆盖。

```bash
python3 deploy/cloud/alerts.py --input snapshot.json --notify
```

快照字段示例见脚本头部；五类规则与默认阈值：

| 告警族 | 触发 | 默认阈值/说明 |
| --- | --- | --- |
| 1. 体验成本水位（`trial_budget`） | 全站总预算与当日预算使用率（`(spent+reserved)/budget`），以及每小时消耗相对基线飙升（`hourly_spike_ratio` 或 `hourly_spend_micro/hourly_baseline_micro`） | 70% warning / 90% critical / 100% exhausted（每作用域仅报最高档）；小时消耗 ≥ 3× 基线；预算为 0 时该作用域禁用 |
| 2. PG 健康（`pg_health`） | `business_pool`/`harness_pool` 的 `requests_waiting`、`wait_timeouts`、`slow_queries`、`max_query_seconds` | 等待队列 ≥3 warn / ≥10 critical；等待超时 ≥1；慢查询计数 ≥1 或单查询 ≥5s |
| 3. 流量与错误（`traffic_*`） | 活跃 Run / 活跃 SSE 并发相对上限、`status_429` 比例、`status_5xx` 比例（`requests_total` 为分母） | 并发 ≥80% warn / ≥100% critical；429 ≥15% warn / ≥30% critical；5xx ≥2% warn / ≥5% critical |
| 4. 单机磁盘（`disk_*`） | 各文件系统使用率、附件用量相对全站配额 | 文件系统 >80% warn、>90% critical；附件达 5 GB 硬顶的 80% warn、95% critical |
| 5. 备份与恢复状态（`backup`/`restore_verify`） | 每日备份失败或超过 26 小时未成功；每周恢复校验失败或超过 192 小时未成功 | `backup_max_age_hours=26`、`restore_max_age_hours=192`；`backup.sh`/`verify-restore.sh` 失败会自动经 `alerts.py --notify` 上报 |

> 采集接线说明：`alerts.py`、`backup.sh`、`verify-restore.sh` 与 systemd 备份/恢复计时器已提供；生产若要把体验预算、PG 池、流量/错误、磁盘/附件指标持续送入 `alerts.py`，Owner 还需在宿主机配置只读指标采集任务/ Cron 生成快照 JSON 并调用 `alerts.py --notify`（本次交付不包含生产采集器，属于运维接线缺口；不要在未配置时声称五类告警已在线）。Webhook 通道可用 `alerts.py --notify-always` 在演练窗口做投递验证；本次未发送任何真实通知。

## 11. 单机压测基线（`loadtest.js`，k6，NOT RUN）

`deploy/cloud/loadtest.js` 是 **配置脚本，不是实测报告**。本次交付**没有**运行 k6、没有启动隔离压测环境、没有生成任何实测延迟/错误率；报告中的阈值为初始建议基线，最终线上规格、连接池上限与限频/并发阈值必须由隔离环境压测结果固化。**严禁对生产运行压测**。

隔离环境准备（由 Owner 授权的预发布/压测窗口）：独立预发布栈、合成模型离线 mock 上游（作为 managed trial profile 的 endpoint，行为可控且不收费）、专用合成账号与邀请码、合成 SSE/扣费 fixture 端点；不得引用真实用户、生产邀请码、BYOK Key 或付费模型 Key。

k6 场景（仅用 k6 内置模块；`http.get` 会缓冲到响应结束，因此 SSE 目标必须是有界并正常关闭的流）：

- `stream_10` / `stream_25` / `stream_50`：默认 `K6_LEVELS=10,25,50`，逐级运行 `K6_LEVEL_SECONDS`（默认 60s）并发有界 SSE 流，同时记录 `timings.waiting`（TTFB → `sse_ttfb_ms`）与 `timings.duration`（整条流 → `sse_stream_ms`）；
- `reads_10` / `reads_25` / `reads_50`：同级别并发业务读（默认 `/api/v2/me`、`/api/v2/library/items?limit=20`、`/api/v2/plans?limit=20`、`/api/v2/trial/status`、`/api/v2/settings`、`/api/v2/agent/sessions?limit=20`，可用 `K6_BUSINESS_READ_PATHS_JSON` 覆盖），记录 `business_read_ms` 与错误率；
- `trial_redeem`：并发用全新合成账号兑换唯一合成邀请码（`K6_REDEEM_USERS_JSON` + `K6_TRIAL_CODES_JSON`，`K6_REDEEM_VUS` 默认 25），调用真实 `POST /api/v2/trial/redeem`（`K6_TRIAL_REDEEM_PATH`）并校验 `bound=true` 与余额不变量，记录 `trial_op_ms`、`trial_errors`；
- `trial_deduct`：并发的体验扣费模拟。`K6_TRIAL_DEDUCT_MODE=fixture`（默认）向 `K6_TRIAL_DEDUCT_FIXTURE_URL` POST `{schema_version:"1.0", fixture:"trial_deduct", client_request_id, amount_micro}`，由隔离 fixture 驱动合成账户预留/结算；`K6_TRIAL_DEDUCT_MODE=app` 则走真实 backend managed_trial Run + 离线 mock 模型，真实发生预留/结算及 SSE 事件流，要求 `K6_FIXTURE_USERS_JSON`（或 `K6_DEDUCT_USERS_JSON`）提供已兑换体验码的合成账号。记录 `trial_op_ms`、`trial_errors`；
- SSE 模式：`K6_SSE_MODE=fixture`（默认，GET `K6_SSE_FIXTURE_URL`，需返回 `text/event-stream`、至少 `K6_SSE_MIN_EVENTS` 条 `data:` 后关闭）或 `K6_SSE_MODE=app`（真实创建会话 → 接受 `model:{"mode":"managed_trial"}` Run → 读取真实 Run events SSE → 终态 `succeeded` 校验，同时自然验证扣费；绝不发送 BYOK 凭据）。

指标与阈值：k6 自动输出 `http_req_duration`/`http_req_failed`；自定义 `sse_ttfb_ms`、`sse_stream_ms`、`business_read_ms`、`trial_op_ms`、`sse_stream_errors`、`business_read_errors`、`trial_errors`、`cloud_errors`。`summaryTrendStats` 包含 `med`（即 **P50**）、`p(90)`、**P95**、**P99** 与 avg/min/max。初始建议阈值（非实测）：总错误率 <1%（`K6_MAX_ERROR_RATE`）、SSE TTFB P95 <1500ms / P99 <3000ms、整条有界流 P95 <30000ms、业务读 P95 <500ms / P99 <1000ms、体验操作 P95 <500ms；可用 `K6_SSE_TTFB_P95_MS` 等环境变量覆盖。示例命令：

```bash
k6 run --summary-export .artifacts/cloud/load-summary.json \
  -e K6_BASE_URL=https://load-preview.example.test \
  -e K6_FIXTURE_USERS_JSON="$(cat /secure/synthetic-users.json)" \
  -e K6_SSE_FIXTURE_URL=https://load-preview.example.test/__loadfix/sse \
  -e K6_TRIAL_DEDUCT_FIXTURE_URL=https://load-preview.example.test/__loadfix/trial-deduct \
  -e K6_TRIAL_CODES_JSON="$(cat /secure/synthetic-codes.json)" \
  -e K6_REDEEM_USERS_JSON="$(cat /secure/redeem-users.json)" \
  deploy/cloud/loadtest.js
```

注意：Nginx 入口对认证（register/login/recover 5r/m，burst 5）与 `/api/v2/trial/redeem`（5r/m，burst 3）按真实 TCP 对端 IP 限流。若从单一 IP 直接经生产同款 Nginx 发起 25/50 个并发登录或兑换，会先触发入口 429，这属于限流生效而非后端容量；隔离压测应在经 Owner 授权的 fixture 前门/独立源地址/预置会话下执行，并如实记录压测拓扑与是否绕过入口限流，报告还需记录 CPU、内存、PG 连接池（`/readyz` 的 `postgres_pool`/`harness_postgres_pool` 指标）与 P50/P95/P99、错误率，方可固化线上参数。隔离 fixture 端点、离线模型、k6 运行及负载报告均为待办；**NOT RUN**。

## 12. 体验邀请码发放与预算管理（RFC-04）

当前 Cloud 采用 **纯服务端 CLI（方案 A）** 管理体验邀请码，不在公网暴露管理员发码接口。支持两种码形态并存：

- **有状态短码（推荐，`NEKO-XXXX-XXXX`）**：通过 `otakuneko-trial-admin issue`（或宿主机脚本 `deploy/cloud/issue-invites.sh`）签发，数据库表 `trial_invite_codes` 仅保存以 `OTAKUNEKO_INVITE_TOKEN_SECRET` 计算的 HMAC-SHA256 摘要，永不落盘明文；支持批次防碰撞校验与批次使用率查询。
- **离线加密码（兼容，`otk1.<base64url>`）**：通过 `otakuneko-trial-admin mint` 离线签发，不依赖数据库，仍可在前端正常兑换。

### 12.1 首次开启必须先设置全站预算

数据库迁移初始化后，`trial_global_control` 的 `total_budget_micro` 与 `daily_budget_micro` 均为 **0**。未设置预算前，用户虽然能兑换成功，但首次聊天调用会触发 402 `trial_global_budget_exhausted`。上线或预发布首次放码前，必须先配置全站总预算与每日预算（低于上游 DeepSeek 子 Key 硬限额）：

```bash
docker compose --env-file .env.cloud -f compose.cloud.yml exec backend \
  otakuneko-trial-admin set-budget --total-cny 100 --daily-cny 20
```

### 12.2 批次命名、签发与发放清单

- **批次命名规范**：统一使用 `<渠道>_<YYYYMMDD>_<两位序号>`（如 `wx_20261224_01`、`discord_20261224_01`）。推荐直接传 `--channel <渠道>` 由服务端按库内记录自动分配递增序号，杜绝复用同一 `--batch` 导致 `code_id` 碰撞。
- **交互式数字菜单管理台（最省事，Windows 双击 / Linux SSH 通用）**：
  - Windows 双击仓库根目录的 `manage_invites.bat`（或运行 `.\manage_invites.bat`，生产环境用 `.\manage_invites.bat -Target production`）；
  - Linux / macOS 宿主机运行 `bash deploy/cloud/manage-invites.sh`（支持 `--preview` / `--production`）。
  - 进入后按数字菜单即可自行完成：隐藏输入并保存 `OTAKUNEKO_TRIAL_MODEL_API_KEY`（并自动重载 `backend` 与 4 个共享网络 MCP sidecar）、调整模型档位与全站/每日预算、交互式签发 `NEKO-XXXX-XXXX` 短码并导出 `.local/trial-manifests/<batch>.csv`、查看批次消耗、单码/整批作废、暂停/恢复与封禁。

- **通过宿主机脚本签发（适合非交互批量/自动化）**：

```bash
bash deploy/cloud/issue-invites.sh \
  --channel wx --count 20 --budget-cny 2 --profile deepseek_chat --expires-days 30
```

  脚本会调用容器内 `otakuneko-trial-admin issue`，自动把 `0600` 权限的 JSON 清单与带 `recipient,channel,notes` 列的发放登记 CSV 写入 `--out-dir`（默认 `.local/trial-manifests`，位于 `.gitignore` 中）；若检测到全局预算为 0 会在 stderr 输出告警。**生成的清单含可兑换明文邀请码，严禁提交到 Git 或通过公开渠道明文留存。**

- **本地 `cloud-preview` 一键出码**：在已启动 `start_all.bat cloud-preview` / `cloud-dev` 后，运行：

```powershell
start_all.bat cloud-invite -Count 3 -BudgetCny 5 -Channel preview
```

  若本地预览预算为 0，启动器会自动初始化为总额 ¥100 / 日额 ¥20 并签发短码，同时在 `.local/trial-manifests/` 写入本地 CSV 清单。

### 12.3 常用运维巡检与止损命令

```bash
# 查看全站预算、活跃账户与已签发短码统计（不含明文与哈希）
docker compose --env-file .env.cloud -f compose.cloud.yml exec backend \
  otakuneko-trial-admin report

# 按批次查看短码签发/已兑换/已作废/已过期/剩余可用数量
docker compose --env-file .env.cloud -f compose.cloud.yml exec backend \
  otakuneko-trial-admin batches

# 按渠道批次一键整批作废（泄露止损，不影响其他批次）
docker compose --env-file .env.cloud -f compose.cloud.yml exec backend \
  otakuneko-trial-admin revoke --batch wx_20261224_01 --reason "channel leak"

# 作废单张邀请码 / 紧急全局暂停 / 恢复
docker compose --env-file .env.cloud -f compose.cloud.yml exec backend \
  otakuneko-trial-admin revoke --code-id wx_20261224_01_0003 --reason "manual revoke"
docker compose --env-file .env.cloud -f compose.cloud.yml exec backend \
  otakuneko-trial-admin pause
docker compose --env-file .env.cloud -f compose.cloud.yml exec backend \
  otakuneko-trial-admin resume
```

## 13. 本次交付的验证边界与待办

- 已执行（静态）：见 [Cloud-RFC06-Implementation-2026-12-22.md](../reports/Cloud-RFC06-Implementation-2026-12-22.md) 中的实际命令、退出码和结果。
- **NOT RUN（不得声称通过）**：GitHub Actions 实际运行/镜像推送、首次 TLS 签发与续期、真实 `release.sh deploy`、真实 `rollback.sh`、备份/恢复演练、systemd timer、告警采集/Webhook 投递、隔离预发布 E2E、k6 压测、任何生产部署或变更。
- 未提交 commit、未推送镜像、未对生产执行任何操作；正式发布/回退/恢复演练均需 Owner 明确授权。
