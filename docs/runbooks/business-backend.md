# Business Backend 部署与恢复手册（Batch11-E）

本手册只描述独立 Business Backend。HTTP 入口调用 Business Service，不启动 Harness Core、MCP Server 或前端。SQLite 和 PostgreSQL 是两个单独部署目标；每个实例只能明确选择其中一个，不能双写或失败后自动切换。

## 安装与启动

先构建并检查 Business wheel：

```powershell
Set-Location -LiteralPath '<repository>/backend'
uv sync --locked
uv run --locked python -m build --no-isolation --wheel --outdir .artifacts/business-wheel business
```

在隔离环境安装 wheel。PostgreSQL 部署还需安装 `psycopg[binary]>=3.2,<4`；SQLite 部署不需要该 driver。

```powershell
python -m venv .venv
.venv\Scripts\python -m pip install '<path-to-wheel>'
```

SQLite 至少显式配置：

```powershell
$env:OTAKUNEKO_DB_BACKEND='sqlite'
$env:OTAKUNEKO_SQLITE_PATH='<persistent-volume>/business.sqlite3'
$env:OTAKUNEKO_HTTP_HOST='127.0.0.1'
$env:OTAKUNEKO_HTTP_PORT='18000'
$env:OTAKUNEKO_HTTP_CURSOR_SECRET='<shared-random-secret-at-least-32-bytes>'
$env:OTAKUNEKO_LOCAL_SETUP_SECRET='<one-time-secret>'
```

PostgreSQL 部署选择：

```powershell
$env:OTAKUNEKO_DB_BACKEND='postgresql'
$env:OTAKUNEKO_POSTGRES_DSN='<service-database-dsn>'
$env:OTAKUNEKO_HTTP_HOST='127.0.0.1'
$env:OTAKUNEKO_HTTP_PORT='18000'
$env:OTAKUNEKO_HTTP_CURSOR_SECRET='<shared-random-secret-at-least-32-bytes>'
$env:OTAKUNEKO_LOCAL_SETUP_SECRET='<one-time-secret>'
```

`OTAKUNEKO_HTTP_CURSOR_SECRET` must contain at least 32 UTF-8 bytes and stay the same across all HTTP workers and restarts so active pagination cursors remain valid. Store it with deployment secrets; do not commit it.

非 loopback 监听必须同时配置 `OTAKUNEKO_HTTP_TLS_CERTFILE` 与 `OTAKUNEKO_HTTP_TLS_KEYFILE`。当前可直接使用的认证流程是 loopback-only Local Owner 初始化与本地 session；Remote IdP credential verification 尚未接入 standalone `main`, 因此不要开放远程 session 创建或把 TLS 当作身份认证。

可选配置 `OTAKUNEKO_BANGUMI_ENABLED=true` 启用 Bangumi Provider。OAuth 需要同时配置 `OTAKUNEKO_BANGUMI_CLIENT_ID`、`OTAKUNEKO_BANGUMI_CLIENT_SECRET` 与 `OTAKUNEKO_BANGUMI_REDIRECT_URI`；redirect URI 应使用浏览器实际访问的前端地址加 `/api/v2/auth/bangumi/callback`（前端代理转发到后端），以便回调携带同源 session Cookie。默认关闭时，外部来源不可用不影响本地媒体库和 readiness。TMDB 与 Open Library 不会因为此开关而启用。

TMDB 在线检索默认关闭，还需要部署者显式允许：`OTAKUNEKO_TMDB_READ_ALLOWED=true` 只开启「允许只读查询」，不会自动启用来源。启用后，owner 在 Web 前端「数据源 → TMDB → 高级配置」的 API Token 输入框填写 TMDB API Read Access Token（v4 Bearer Token 或 v3 api_key），保存后服务端用 AES-256-GCM 加密存放，设置接口与日志不会回显明文；本机单用户模式（`local_single_user`）下 Token 也可用部署注入的 `OTAKUNEKO_TMDB_READ_ACCESS_TOKEN` 作为兜底；Cloud 多用户模式（`server_multi_user`）由 Owner 确认仅允许每账号个人 BYOK，Token 只能在工具内按账号保存，部署级变量不会生效且不会读取 local-owner 的 `tmdb.api` 记录。凭据加密密钥优先取 `OTAKUNEKO_SOURCE_CREDENTIAL_KEY`（urlsafe base64 的 32 字节），否则首次写入时在数据目录 `credentials/source-credential.key` 生成（权限 0600）；生产部署应把该密钥或文件纳入备份与 Secret 管理，丢失后已保存的 Token 无法解密，只能重新填写。TMDB 首版只做在线 Search/Detail/发现；自动路径 `catalog_persistence_allowed=false`（不物化目录、不绑外部引用、不做批量导入），另设 `explicit_import_allowed=true` 仅允许用户在预览中手动「导入并收藏」一次（Batch16，见下段）；真实 TMDB smoke 与「条款/许可确认」仍需单独记录，不得以离线 Fake 测试替代。

手动导入（Batch16）：用户在「搜索作品 → 来源 TMDB」打开候选预览后点击「导入并收藏」，前端调用既有 `POST /api/v2/library/collect`（`provider=tmdb`、`entity_type=movie|tv`、`external_id`），后端经 `CatalogService.materialize_external_ref` 一次性物化本地 media 并写入 Library item，之后可正常设置收藏状态/进度/评分；搜索、自动刷新、封面补全、绑定与批量导入对 TMDB 仍返回 `storage_policy_blocked` 且不产生外部请求。重复点击/同幂等键重放返回既有条目，不同键重复收藏返回 `conflict`（提示已收藏）；导入是快照、不自动刷新，跨来源重复仍用手动合并。持久化导入同样受 TMDB Terms 约束（非商业、非 ML/AI 关联、署名、缓存 ≤6 个月），需部署者确认用途；真实 smoke 默认 **NOT RUN**，结果记录在 `docs/reports/TMDB-Manual-Import.md`。

启动命令：

```powershell
.venv\Scripts\otakuneko-backend.exe
```

服务启动时会对所选数据库运行版本化 migrations。`/healthz` 检查进程，`/readyz` 检查本地业务服务装配；ready 不表示任何 Provider 或外部 API 可用。首个 Local Owner 只能通过 loopback 调用 `POST /api/v2/auth/setup`，并在 `X-Local-Setup-Secret` 头提供一次性 setup secret。初始化完成后该入口永久关闭；之后用 `POST /api/v2/auth/sessions/local` 获取 session。浏览器 session 由 HttpOnly、SameSite=Lax Cookie 承载，HTTPS 时附加 Secure；有状态写请求必须通过精确 Host/Origin 检查与 CSRF 防护，不使用 Bearer token。

Uvicorn access log 关闭，以免 OAuth callback query 被默认访问日志记录。HTTP handlers 使用服务端 session 身份，owner、actor、subject 与 scope 不接受来自请求 JSON 的值。Provider token 只从 loopback/TLS 的 `X-Provider-Credential` 读取；本地 merge 必须带有绑定到确认流程的 `X-Merge-Confirmation`。本 API 不提供向远端 Provider 写回能力。

## SQLite 备份与恢复

运行中 SQLite 数据库可能使用 WAL。不要只复制 `.sqlite3` 主文件。使用 SQLite online backup API 创建一致性备份：

```python
import sqlite3

with sqlite3.connect(r"<persistent-volume>/business.sqlite3") as source:
    with sqlite3.connect(r"<backup-volume>/business-backup.sqlite3") as destination:
        source.backup(destination)
```

恢复时先停止 Backend，把经校验的备份恢复到目标文件位置，再启动服务。启动会核对 migration ledger 并应用尚未执行的版本。恢复后检查 `PRAGMA integrity_check` 与 `PRAGMA foreign_key_check`，并用隔离 owner 确认身份、Library/Progress、Plan/Calendar 与 operation receipt 可读。不要把恢复旧备份解释为撤销外部副作用；当前 E API 不写远端 Provider。

## PostgreSQL 备份与恢复

使用 PostgreSQL 自带的 custom-format dump。DSN 应从受保护的部署 Secret 注入，不写入命令日志或报告：

```powershell
pg_dump --format=custom --file business.dump $env:OTAKUNEKO_POSTGRES_DSN
```

在指定恢复目标上执行恢复。`--clean` 会删除备份中对应的对象，执行前确认目标数据库和 schema：

```powershell
pg_restore --exit-on-error --no-owner --no-privileges --clean --if-exists `
  --dbname $env:OTAKUNEKO_POSTGRES_DSN business.dump
```

恢复后重启服务并检查 `schema_migrations` 的 version/name/checksum、关键 owner-scoped 记录及外键关系。备份恢复只覆盖当前所选 PostgreSQL 实例；不会同步到 SQLite。

## 验收范围与限制

- 真实 SQLite 规模、写入并发与读取延迟记录在 `backend/.artifacts/performance/`；性能结果绑定当前机器与 Python 版本，不代表其他部署容量。
- PostgreSQL migration、Repository Contract、备份/恢复必须在隔离真实 PostgreSQL schema 上运行。Fake 和 SQLite 结果不能替代。
- Bangumi OAuth/API 与真实账号 Snapshot 需要独立授权和受控网络环境。Mock/Fake 闭环只验证应用行为，不证明真实账号或平台可用性。
- TMDB 只读检索需部署许可开关（`OTAKUNEKO_TMDB_READ_ALLOWED`）与用户/部署凭据；离线测试只证明错误映射、分页与凭据隔离，不证明真实 TMDB API 可用性或条款合规。TMDB 条款禁止与 ML/AI 应用关联使用，启用前须由项目 owner 确认非商业、非 ML/AI 关联或取得书面协议。
- 当前 standalone 入口没有内置 Remote IdP verifier。仅凭可信 issuer 配置、TLS 或一个客户端提交的 issuer/subject 字段不能创建已验证远程身份。
- 历史数据导入另属 Batch11-F；运行时不读取旧 worktree 或数据库。

## TMDB Agent 只读接入（Batch15）

Agent 的 TMDB 访问是**独立可撤销的只读子集**，与现有 Business HTTP 的 TMDB 行为互不影响（见 [ADR-0036](../adr/ADR-0036-tmdb-agent-access.md)、[MCP 契约 §12](../compatibility/mcp-contract.md)）：

- `OTAKUNEKO_TMDB_AGENT_ALLOWED=true` 允许 Agent 使用 TMDB，默认 `false`。它依赖 `OTAKUNEKO_TMDB_READ_ALLOWED=true`；若只开 Agent 而没开只读访问，后端启动失败并给出明确错误，避免半开状态。
- 还需 `OTAKUNEKO_MCP_TMDB_URL`（TMDB MCP 侧车 `/mcp` 公共 URL，同时是调用方 token audience）与 `OTAKUNEKO_MCP_INTERNAL_SECRET`；URL 必须 HTTPS 或 loopback HTTP 且无 userinfo，未配对时启动失败。
- 侧车独立运行（`OTAKUNEKO_MCP_CATALOG=tmdb`，默认端口 8003），不携带 TMDB 凭据、不读业务数据库，只经内部只读 API `/internal/v1/tmdb/*` 复用 `TmdbService`；TMDB Token 仍只保存在后端加密设置或部署注入，不传给侧车。
- 每个 owner 的 Agent 开关为 MCP 设置页的 `otakuneko-tmdb`（默认关闭，旧存储缺键按关闭处理）；关闭即时生效、无需重启侧车。全部条件（只读许可 ∧ Agent 许可 ∧ `tmdb.api` 启用且有凭据 ∧ MCP URL/secret ∧ per-owner 开关）同时满足才可用；任一缺失时目录不可见且不产生外部请求。
- 允许 Agent 使用 TMDB 前，部署者必须确认 TMDB 条款覆盖 Agent/自动化使用，并把结论记录到 `docs/compatibility/provider-matrix.md` 的 TMDB 段。未确认时保持默认关闭（Park），不得以技术默认值替代许可判断。
- TMDB 数据不物化、不缓存磁盘/数据库，响应 `Cache-Control: no-store`；撤销后无派生数据需要清理。真实 TMDB smoke 默认 **NOT RUN**，需部署者确认许可并显式配置后执行，结果与命令记录在 `docs/reports/TMDB-Agent-Access.md`。
- 故障排查：目录无 `otakuneko-tmdb` 先查双层许可、`OTAKUNEKO_MCP_TMDB_URL` 与 per-owner 开关；工具可见但调用 `tool_server_disabled` 是 per-owner 开关关闭；`authentication_required`/`permission_denied` 检查 TMDB Token、内部 secret/audience 与路径；`upstream_unavailable`/`source_disabled` 检查 `tmdb.api` 状态与网络；429 只回传 `retry_after_seconds`，不自动重试。
