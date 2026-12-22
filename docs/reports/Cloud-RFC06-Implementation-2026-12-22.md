# Cloud RFC-06 实施与验证报告

- 日期：2026-12-22
- 工作树：`.artifacts/worktrees/cloud-rfc-01-04`（分支 `feat/cloud-rfc-01-04`，基线 `2d36f1b9`）
- 关联：GitHub Issue #43（RFC-06 定稿）
- 状态：**实现与离线/隔离验证完成；完整 Cloud 栈运行时未做生产验收，未推送镜像、未部署生产。**
- 团队任务：共享任务 `task-1`（容器栈）、`task-2`（运维与 start_all）、`task-3`（CI/发布/文档）均 completed；Lead 完成 backend/src、密钥/内部 HTTP 边界与 drain，并汇总最终验证。

## 1. 规范基线

- `AGENTS.md`、`CLAUDE.md`、`ARCHITECTURE.md`、`CONTRACTS.md`、`ADR-0001/0008/0009/0011`、`docs/migration/MIGRATION.md`
- `frontend/AGENTS.md`（前端容器入口变更）
- RFC-06 定稿全文（Issue #43）：容器单机拓扑、Nginx/Certbot、全外置密钥、CI 不可变镜像与回退、全栈一致备份恢复校验、5 类告警、10/25/50 压测、start_all 双模式。

## 2. 已实现交付

### 容器与公网反代

- 新增 `compose.cloud.yml`：`postgres:16-alpine`、单 backend、frontend、四个第一方 MCP sidecar（`mcp-media`/`mcp-bangumi`/`mcp-personal`/`mcp-tmdb`）、`nginx`、`certbot`；仅 `nginx` 发布宿主机端口，其他业务/数据库容器无 host ports。
- 生产镜像使用 `OTAKUNEKO_BACKEND_IMAGE` / `OTAKUNEKO_FRONTEND_IMAGE`（CI 的 `ghcr.io/...:sha-<git_sha>`），后端/前端 Dockerfile 支持同一 backend 镜像运行主服务与 `otakuneko-mcp` sidecar；business wheel 安装 `postgresql+mcp` extra、`argon2-cffi`、`psycopg pool`，非 root 运行，附件卷声明。
- 宿主机持久化只用 `/srv/otakuneko/pgdata` 与 `/srv/otakuneko/attachments`；密钥全部来自外部 0600 环境文件或 Docker Secrets，不在容器内生成。
- `frontend/server.mjs` 与 Dockerfile 支持显式 `OTAKUNEKO_FRONTEND_PLAIN_HTTP_BEHIND_PROXY=true` 仅用于 Cloud 内网 HTTP，本地 TLS/HTTPS 行为保留；非法值与 TLS 冲突 fail-closed。
- `compose.cloud-preview.yml`：独立 `otakuneko-cloud-preview` 项目与独立 PG/附件卷，本地构建预览镜像，仅 loopback 端口（默认 `127.0.0.1:8080` / `:8443`），localhost mkcert 证书，`OTAKUNEKO_CLOUD_PREVIEW=true` 仅注入预览 backend 与 personal sidecar；Cloud 注册开放、本机免密入口仍关闭。

### Nginx 与 Certbot

- `deploy/nginx/templates/default.conf.template`：`/api/v2/*` 直转 `backend:8000`，`/*` 转 `frontend:3000`；`auth_zone` 5r/m burst 5（register/login/password recover）、`trial_redeem_zone` 5r/m burst 3、`api_zone` 30r/s burst 60，超限 429。
- `deploy/nginx/snippets/proxy_headers.conf` 覆写 `Host`、`X-Otakuneko-Proxy-Secret`、`X-Otakuneko-Client-Ip`，清空客户端 `Forwarded/X-Real-IP/X-Forwarded-*` 等输入；上游 DNS 动态解析容器重建。
- SSE 专用片段/路由关闭 `proxy_buffering`/`proxy_cache`、注入 `X-Accel-Buffering: no`、长连接 timeout 3600s。
- `deploy/nginx/entrypoint.sh` + 模板：有证书时渲染 HTTPS；首次签发前只提供 ACME webroot 引导；`deploy/certbot/issue-initial.sh` 与 `renew-loop.sh` 提供首次签发和 12 小时续期循环，Nginx 定期 reload 读取新证书。

### 后端 Cloud 运维边界（Lead）

- `config.py`：`server_multi_user` 强制校验外部 PostgreSQL DSN、HTTP cursor、reverse proxy、MCP internal、account credential 等，启用试用时另需 invite token 和 trial model key；密钥字段 `repr=False`；`OTAKUNEKO_CLOUD_PREVIEW` 只允许 loopback HTTPS 且仅 Cloud 模式；`OTAKUNEKO_ALLOW_INTERNAL_MCP_HTTP` 仅在显式 Cloud 模式允许私网 HTTP。
- `mcp/server.py`、`internal_api.py` 同步收口私网 HTTP 例外：仅 `server_multi_user` + 显式 flag，支持 sidecar 绑定 `0.0.0.0`、访问 `http://backend:8000/internal/v1` 与 sidecar URL；local 模式保持 HTTPS/loopback 限制。
- `composition.py`/`trial.py`：trial profile JSON 可不含密钥，`OTAKUNEKO_TRIAL_MODEL_API_KEY` 外部注入并覆盖占位值；模型 Key 不进入 repr/日志。
- 新增 `cloud_runtime.py`：`DrainGate` + `DrainAwareServer`；Cloud SIGTERM/SIGINT 先进入 drain，新 Run/model-task 准入返回 `503 service_draining` + `Retry-After`，`/readyz` 返回 503、`/healthz` 保持存活，窗口（默认 20s）后触发优雅退出并由 lifespan 关闭 PostgreSQL 连接池；`stop_grace_period: 50s`。local main 行为保持原样。

### 备份恢复、告警、定时任务与 start_all

- `deploy/cloud/backup.sh`：`pg_dump -Fc` 单库一致快照 + manifest + 附件 rsync 增量硬链接池 + 可选加密/异地 hook + 本地 7 天/异地 30 天保留；失败非零并 webhook 告警。
- `deploy/cloud/verify-restore.sh` + `lib/db_checks.sh`：临时隔离 `postgres:16-alpine`（无宿主机端口）执行 `pg_restore`，校验 `schema_migrations`、关键表行数与 manifest 一致、FK 有效、`trial_accounts` 余额守恒 `spent + reserved <= granted` 与账本对账；写报告，失败非零告警。
- `deploy/cloud/alerts.py`：5 类保命规则纯评估器/CLI（体验预算 70/90/100% 与小时飙升、PG 池等待/超时/慢查询、Run/SSE/429/5xx、磁盘 80%/附件 5GB 水位、备份/恢复失败）；webhook 有超时且不打印 URL/secret。
- `deploy/systemd/`：每日备份与每周自动恢复校验 service/timer。
- `start_all.ps1`/`start_all.sh`/`start_all.bat`：默认 local 裸机与 compose.local 行为不变；新增 `cloud-preview` 模式，独立 `.env.cloud-local`（0600、随机全部外部密钥、占位 trial JSON、loopback HTTPS）、mkcert、独立卷与 compose 叠加启动/停止，非 loopback 绑定拒绝。

### CI、发布回退、压测与运维文档

- `.github/workflows/cloud-release.yml`：PR 仅校验镜像不推送；protected main / manual 经 `cloud-release` environment 推送不可变 `sha-<GITHUB_SHA>` 的 backend/frontend GHCR 镜像，含 provenance/SBOM，不发布 latest。工作流包含 harness-offline、business-offline（真实 PG + require）、frontend-quality、deploy-config 门禁。
- `deploy/cloud/release.sh`：0600/必需密钥/HTTPS/渲染模式预检 → 强制成功备份 → 拉取并确认目标镜像 → Expand 迁移守卫 → 原子切镜像 → backend+MCP → `/readyz` → 只读 DB 检查 → frontend/nginx reload → 冒烟 → 保存 previous/current 状态；失败 fail-closed。
- `deploy/cloud/rollback.sh`：回切指定 `sha-` 镜像，检查迁移不回退、关键表行数不下降、金丝雀登录/`/me`/收藏读取、trial 余额与 PG 账本一致及登出失效。
- `deploy/cloud/smoke.sh`：默认只读健康检查；synthetic 需隔离环境显式开关，不调用付费模型；HTTPS 强校验，不输出正文/密码/邀请码/Cookie。
- `deploy/cloud/loadtest.js`：k6 10/25/50 并发 SSE + 业务读 + 并发体验兑换/扣费脚本，P50/P95/P99 与错误率；仅为配置资产，禁止作为实测容量基线。
- `docs/runbooks/cloud-operations.md`：主机目录/0600 密钥、DNS/TLS 首次签发与续期、预发布隔离、CI/发布回滚、备份恢复、告警接线、压测前置条件与 NOT RUN 边界。

## 3. 验证结果

| 检查 | 命令/范围 | 结果 |
| --- | --- | --- |
| 锁文件与依赖 | backend：`uv lock --check`；business：`uv lock`、`uv lock --check`、`uv sync --locked --dry-run ... --extra postgresql --extra mcp` | PASS，exit 0；锁定 argon2-cffi、psycopg pool、mcp extras |
| Compose 渲染 | `docker compose --env-file .env.cloud.example -f compose.cloud.yml config -q`；追加 `-f compose.cloud-preview.yml` | PASS，均 exit 0 |
| RFC-06 全部静态/夹具测试 | backend：`uv run --locked python -m pytest ../deploy/tests -q` | PASS：71 passed，exit 0 |
| 后端 Cloud/回归套件 | backend：`uv run --locked python -m pytest tests/backend/unit/test_cloud_foundations.py tests/backend/unit/test_cloud_runtime.py tests/backend/unit/test_dev_reload.py tests/backend/unit/test_backend_config.py tests/backend/unit/test_trial_invite.py tests/backend/contracts/test_trial_service.py tests/backend/contracts/test_password_identity.py tests/backend/integration/test_cloud_auth_http.py tests/backend/integration/test_cloud_trial_http.py -q` | PASS：110 passed，exit 0 |
| Ruff | 变更 backend 源码与测试；deploy/tests | PASS：changed backend All checks passed；deploy tests 由子任务记录通过 |
| 前端入口语法/单测 | `node --check frontend/server.mjs`、`pnpm exec eslint server.mjs`；stack 测试内 stub 验证 plain HTTP 拒绝/显式允许/TLS 冲突 | PASS，exit 0（未构建 Next 生产镜像） |
| 真实 PG 备份/恢复隔离演练（cloud-ops） | 临时 dev `postgres:16-alpine` + 23 个迁移 + 合成 trial 数据：`backup.sh` ×3、硬链接增量、加密 upload hook 异地副本、`verify-restore.sh`、篡改计数、失败 webhook | PASS：备份 exit 0，硬链接同 inode/变更新 inode，verify 22 checks exit 0；篡改 manifest → exit 1；upload 失败 → exit 1 且收到 `backup.failed`；临时资源已清理 |
| start_all cloud-preview 夹具（cloud-ops） | stub docker/mkcert/curl 验证生成 `.env.cloud-local`、独立 compose 项目/卷、loopback TLS、幂等重启、stop、非 loopback 拒绝；`start_all.ps1 help` | PASS，exit 0（不是完整容器启动） |
| GitHub Actions / GHCR 发布 | CI workflow 实跑、build-push、provenance | NOT RUN：未触发、未推送；注册表不可达/未授权 |
| 生产镜像构建与完整 compose up | backend/frontend/nginx/certbot 容器启动 | NOT RUN：拉取 `nginx:1.27-alpine` 失败（Docker Hub 不可达）；只做 Dockerfile dry-run、compose config 与静态/夹具验证 |
| Nginx/Certbot 实跑 | nginx -t、真实 TLS 签发/续期、SSE/429 实测 | NOT RUN：镜像/公网 DNS/端口不可用 |
| release/rollback/冒烟/压测/线上采集 | `release.sh`/`rollback.sh`/`smoke.sh synthetic`/`loadtest.js` | NOT RUN：无隔离预发布集群、GHCR 镜像、Owner 发布授权或压测窗口；无实测 P50/P95/P99 或 RPO/RTO |

## 4. 未关闭风险与缺口

1. **完整栈运行时未验收**：镜像构建、Nginx/Certbot、TLS、SSE 不缓冲、入口限流、发布回滚、真实 start_all cloud-preview up 均未运行。Docker Hub 拉取失败，不声称容器已能启动。
2. **告警只交付规则评估 + 备份/恢复接线**：5 类规则有单测/CLI，但体验、PG 池、流量/429/5xx、磁盘/附件的生产采集任务未部署；系统 timer 仅备份与每周恢复校验。
3. **发布/回滚为未实跑脚本**：Expand 迁移守卫依赖镜像内 `/app/business/.venv` 路径和迁移布局，首次真实镜像需验证；金丝雀数据/`/etc/otakuneko/cloud-verify.env` 需运维预置，否则 fail-closed；Harness PG schema 若多版本演化需扩展守卫。
4. **压测无实测基线**：`loadtest.js` 未执行，10/25/50 并发与 5MB/20MB/5GB、限流阈值仍需在隔离环境压测后回填；单 IP 5r/m 登录/兑换限制需独立来源或预置会话。
5. **可选密钥与外部数据源**：`OTAKUNEKO_SOURCE_CREDENTIAL_KEY` 在模板/release 强制非占位，但 backend config 本身仅按需校验；TMDB/Bangumi/BYOK 实调用未验证。
6. **Web Retrieval 不存在**：`OTAKUNEKO_WEB_RETRIEVAL_KEY` 已外置，可留空，非空时校验格式，但 HEAD 仍无 Web Retrieval 运行时消费者，不能据此声称联网搜索已上线。
7. **仅本地提交**。本次按授权拆为五个提交，未推送，未部署。

## 5. 建议下一步

1. 在可访问镜像 registry 的 CI/隔离主机执行 backend/frontend 镜像构建、`docker compose ... up`、nginx -t、首次 Certbot 签发与续期演练。
2. 准备隔离预发布与合成金丝雀，实际执行 synthetic smoke、release/rollback、备份恢复和 10/25/50 压测，回填限流/连接池/机器规格与 RPO/RTO。
3. 部署五类告警采集器并接入 webhook；验证 SSE/429/体验预算告警在线。
4. 完成 RFC-02/03 前述缺口并引入 Web Retrieval 后再接其密钥消费者。

## 提交前复核

- Personal MCP 的 Compose 白名单排除试用、邀请码、反代、游标和 Bangumi 密钥，保留内部 MCP、数据库与账户加密配置。恢复 MCPHTTPSettings.transport_security 方法并验证 DNS 重绑定防护。
- Nginx 两个探针共享每 IP 2 r/s 限额，burst 4。公网就绪成功只返回 `{"status":"ok"}`，发布、回滚、冒烟同步更新。试用可显式关闭，预留 Web Retrieval 密钥可空。发布和回滚内嵌脚本统一使用 PYTHON_BIN。
- 工作目录为本工作树 backend。沙盒 uv 缓存写入失败（exit 1），授权后 `uv sync --locked`、解释器路径检查均 PASS（exit 0），确认 backend/.venv/Scripts/python.exe。
- 首轮定向回归 87 passed、3 failed（旧断言，exit 1），更新后 91 passed（exit 0）。扩展回归 `uv run --locked python -m pytest tests/backend/unit/test_cloud_foundations.py tests/backend/unit/test_cloud_runtime.py tests/backend/integration/test_cloud_auth_http.py tests/backend/integration/test_cloud_trial_http.py tests/backend/unit/test_backend_config.py tests/backend/unit/test_trial_invite.py tests/backend/contracts/test_trial_service.py tests/backend/contracts/test_password_identity.py tests/backend/unit/test_dev_reload.py ../deploy/tests -q --tb=short` PASS，182 passed（exit 0）。
- 修复 MCP 方法归属后 `uv run --locked python -m pytest tests/backend/unit/test_cloud_runtime.py tests/backend/integration/test_mcp_server.py tests/backend/integration/test_mcp_internal_harness.py tests/backend/integration/test_mcp_tmdb_server.py tests/backend/acceptance/test_personal_standalone.py -q --tb=short` 17 passed、1 skipped（exit 0）。未配置 OTAKUNEKO_TEST_POSTGRES_DSN，真实 PostgreSQL standalone 用例未运行。
- 定向 Ruff 检查通过。Git Bash 在沙盒内初始化失败，授权后对 release.sh、rollback.sh、smoke.sh 执行 bash -n，均 PASS（exit 0）。未执行线上发布、回滚或生产探测。
