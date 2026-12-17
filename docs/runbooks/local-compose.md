# 本机 Agent 启动手册

Windows 默认从 PowerShell 启动后端和前端，无需运行 Docker Engine。也可以使用 Docker Compose。两种方式都通过 `https://localhost:3000` 访问，同源 `/api/v2` 代理保留浏览器的 Host 和 Origin。Windows 后端默认监听 `127.0.0.1:18000`，端口被其他程序占用时启动器会自动改用备用端口。Compose 只发布前端的回环端口，后端由前端通过 Compose 项目的私有网络访问。

## 一键启动（推荐）

Windows 双击仓库根目录的 `start_all.bat`，按菜单选择启动方式。也可以在终端中直接指定模式：

| 命令 | 作用 |
| --- | --- |
| `start_all.bat local` | 裸机启动：后端、MCP 和前端各开一个窗口；端口被占用时自动改用备用端口 |
| `start_all.bat docker` | Docker Compose 启动 |
| `start_all.bat restart` | 强制重启裸机实例：停止启动器记录的后端、MCP 和前端进程后重新启动 |
| `start_all.bat stop` | 停止裸机实例和 Docker Compose 服务（保留数据卷和本机数据目录） |
| `start_all.bat check` | 只检查环境，不启动服务 |

macOS / Linux / Git Bash 使用 `./start_all.sh`，参数相同（`local`、`docker`、`stop`、`check`）；Windows 额外支持 `restart`。Windows 资源管理器中双击 `.sh` 不会执行，请用 `.bat` 或 Git Bash。

裸机模式默认监视 `backend/src` 下的 Python 源码。保存修改后，后端和 Windows 上由启动器启动的 MCP 会自动替换工作进程，端口和数据目录沿用原配置。重载时正在进行的请求或 SSE 连接可能中断。在 `.env.local` 中设置 `OTAKUNEKO_DEV_RELOAD=0` 可关闭。启动器会复用由它启动且配置未变的实例；`.env.local`、端口或证书变化后自动重建。端口被其他程序占用时，启动器只清理由它启动的旧实例（窗口标题为 `OtakuNeko ...` 或记录在注册表中的进程），不会结束其他程序，并自动改用下一个空闲端口。裸机实例记录在 `.local/run/local-instances.json`，可用 `start_all.bat stop` 停止或 `start_all.bat restart` 强制重启。

脚本首次运行会自动：

1. 从 `.env.local.example` 创建 `.env.local`，并生成 `OTAKUNEKO_LOCAL_SETUP_SECRET`、`OTAKUNEKO_HTTP_CURSOR_SECRET`、`OTAKUNEKO_FRONTEND_PROXY_SECRET` 三个随机密钥。
2. 若缺少 `.local/tls/` 证书，调用 mkcert 生成并信任本地 CA；未安装 mkcert 时会询问是否用 winget 安装（macOS/Linux 提示安装命令）。
3. 检查配置；聊天模型与 API Key 稍后在网页「API管理」中填写（见后文）。
4. 裸机模式自动同步 uv/pnpm 依赖、等待健康检查通过并打开 `https://localhost:3000`；Docker 模式自动 `up -d --build` 并在就绪后打开浏览器。

`start_docker.bat`、`start_docker.sh` 是 Docker 模式的快捷入口，等价于 `start_all docker`。`dev_infra.bat` 已废弃：当前架构使用 SQLite，不再需要 PostgreSQL / Redis 容器。

## 准备本机证书和配置

一键启动脚本会自动创建证书和 `.env.local`；需要手动配置、迁移已有配置或排查问题时按本节执行。

在仓库根目录运行以下命令。先按 [mkcert 的 Windows 安装说明](https://github.com/FiloSottile/mkcert#windows)安装 mkcert，再用运行浏览器的 Windows 用户信任本地 CA。

```powershell
New-Item -ItemType Directory -Force .local/tls | Out-Null
mkcert -install
mkcert -cert-file .local/tls/localhost.pem -key-file .local/tls/localhost-key.pem localhost
```

首次创建 `.env.local` 时，为本机账户初始化、HTTP 游标签名和前端代理信任分别生成随机密钥。

```powershell
function New-LocalSecret {
    $bytes = [byte[]]::new(32)
    $rng = [System.Security.Cryptography.RandomNumberGenerator]::Create()
    try { $rng.GetBytes($bytes) } finally { $rng.Dispose() }
    [BitConverter]::ToString($bytes).Replace('-', '').ToLowerInvariant()
}

if (-not (Test-Path -LiteralPath .env.local)) {
    Get-Content -LiteralPath .env.local.example | ForEach-Object {
        if ($_ -match '^OTAKUNEKO_(LOCAL_SETUP_SECRET|HTTP_CURSOR_SECRET|FRONTEND_PROXY_SECRET)=$') {
            "$_$(New-LocalSecret)"
        } else {
            $_
        }
    } | Set-Content -LiteralPath .env.local -Encoding ascii
}
```

如果已经有 `.env.local`，按示例补齐 TLS 配置，保留已有应用密钥。使用示例的一行一个 `NAME=value` 格式，Windows 路径使用正斜杠。聊天模型（Provider、模型、API Key）在网页「API管理」中配置，保存在当前浏览器，无需写入 `.env.local`；内置服务商的地址随应用提供。

若希望固定前端端口，可在 `.env.local` 中设置 `OTAKUNEKO_FRONTEND_PORT`。端口被其他程序占用时，启动器会自动改用备用端口，实际端口以启动输出和 `.local/run/local-instances.json` 为准。两种方式均由该端口构造可信来源；自动切换端口后需同步更新 `OTAKUNEKO_BANGUMI_REDIRECT_URI` 的回调端口。证书和私钥都放在 Git 忽略的 `.local/tls/` 中，保留在本机。

## Windows 裸机启动

在仓库根目录打开两个 PowerShell 窗口。后端在 `.local/browser-agent-data/business.sqlite3` 创建独立 SQLite 数据库，数据目录会在停止后保留。

第一个窗口启动后端。

```powershell
$settings = Get-Content -Raw -Encoding utf8 -LiteralPath .env.local | ConvertFrom-StringData
$state = New-Item -ItemType Directory -Force .local/browser-agent-data
$env:OTAKUNEKO_SQLITE_PATH = Join-Path $state.FullName 'business.sqlite3'
$env:OTAKUNEKO_DB_BACKEND = 'sqlite'
$env:OTAKUNEKO_HTTP_HOST = '127.0.0.1'
$env:OTAKUNEKO_HTTP_PORT = '18000'
$env:OTAKUNEKO_PUBLIC_ORIGIN = "https://localhost:$($settings.OTAKUNEKO_FRONTEND_PORT)"
$env:OTAKUNEKO_ALLOW_LOCAL_AUTH_VIA_PROXY = 'true'
$env:OTAKUNEKO_ALLOW_REMOTE_REGISTRATION = 'false'
$env:OTAKUNEKO_BANGUMI_ENABLED = 'false'

foreach ($name in @(
    'OTAKUNEKO_LOCAL_SETUP_SECRET'
    'OTAKUNEKO_HTTP_CURSOR_SECRET'
    'OTAKUNEKO_FRONTEND_PROXY_SECRET'
)) {
    [Environment]::SetEnvironmentVariable($name, $settings[$name], 'Process')
}

Set-Location -LiteralPath backend
Get-Location
uv sync --locked
uv run --locked python -c "import sys; print(sys.executable)"
$env:PYTHONPATH = (Resolve-Path -LiteralPath src).Path
uv run --locked python -m otakuneko_backend.http_api
```

确认命令显示的 Python 在 `backend/.venv` 中。保持后端运行，在第二个窗口启动前端。使用 `frontend/package.json` 指定的 pnpm 版本和锁定依赖。

```powershell
$settings = Get-Content -Raw -Encoding utf8 -LiteralPath .env.local | ConvertFrom-StringData
$env:OTAKUNEKO_FRONTEND_TLS_CERTFILE = (Resolve-Path -LiteralPath $settings.OTAKUNEKO_FRONTEND_TLS_CERTFILE -ErrorAction Stop).Path
$env:OTAKUNEKO_FRONTEND_TLS_KEYFILE = (Resolve-Path -LiteralPath $settings.OTAKUNEKO_FRONTEND_TLS_KEYFILE -ErrorAction Stop).Path
$env:OTAKUNEKO_FRONTEND_PROXY_SECRET = $settings.OTAKUNEKO_FRONTEND_PROXY_SECRET
$env:API_PROXY_URL = 'http://127.0.0.1:18000'
$env:NODE_ENV = 'development'

Set-Location -LiteralPath frontend
pnpm install --frozen-lockfile
pnpm dev --hostname 127.0.0.1 --port $settings.OTAKUNEKO_FRONTEND_PORT
```

停止时，在前端窗口和后端窗口分别按 `Ctrl+C`。

## Docker Compose 启动

在仓库根目录运行以下命令。Compose 将证书和私钥以只读文件挂载到前端。后端在命名卷 `otakuneko-local_business-data` 中使用 `/data/business.sqlite3`。继续使用此前 Compose 配置的卷，以便升级后保留已有账户和业务数据。该卷独立于 Windows 裸机目录 `.local/browser-agent-data`。首次使用全新卷时，需要初始化本地账户。

```powershell
docker compose --env-file .env.local -f compose.local.yml up -d --build
docker compose --env-file .env.local -f compose.local.yml ps
```

后端健康后，Compose 才启动前端。停止服务并保留数据库时运行以下命令。

```powershell
docker compose --env-file .env.local -f compose.local.yml down
```

## 初始化账户和使用聊天

1. 在浏览器打开 `https://localhost:3000`，端口以本地配置为准。若浏览器显示证书警告，先修复证书信任。
2. 首次打开本机登录窗口时，选择「初始化本地账户」，填入显示名称和 `.env.local` 中的 `OTAKUNEKO_LOCAL_SETUP_SECRET`。后续使用「本机登录」。
3. 在账户菜单的「API管理」中启用服务商、填写 API Key 并点击「检查连接」确认可用；Key 保存在当前浏览器，每个服务商只填一次。回到聊天输入框旁选择模型后直接发送。
   - 聊天 Agent 内置三个只读工具：搜索本会话历史、Bangumi 公开资料查询、Bangumi 观众评价。Bangumi 工具直接访问 `https://api.bgm.tv` 与 `https://bgm.tv`，无需额外配置；如需经系统代理访问外网，按 `HTTPS_PROXY`/`HTTP_PROXY` 设置；可用 `OTAKUNEKO_BANGUMI_USER_AGENT` 覆盖请求 UA（默认 `OtakuNeko/1.0`）。工具结果一律按不可信数据处理。
4. 输入一条消息，观察回答逐段出现，再刷新页面核对历史。

## 排查启动问题

- 裸机后端启动后，从另一个窗口运行 `curl.exe --noproxy "*" -fsS -H "Host: localhost:3000" http://127.0.0.1:18000/healthz`。使用实际前端端口作为 Host。将路径改为 `/readyz` 可检查应用装配。前端可用 `curl.exe --noproxy "*" --ssl-revoke-best-effort -fsS https://localhost:3000/ -o NUL` 检查 HTTPS。两个探测均直连本机，避免系统代理拦截回环流量。
- 启动时提示端口被占用并改用备用端口：这是启动器为避免结束其他程序自动选择的空闲端口，实际端口见启动输出或 `.local/run/local-instances.json`。如需回到默认端口，先释放对应端口，再运行 `start_all.bat restart`。
- Compose 无法启动时，运行 `docker compose --env-file .env.local -f compose.local.yml ps` 和 `docker compose --env-file .env.local -f compose.local.yml logs --tail 100 backend frontend` 检查容器状态。确认本机证书和私钥文件存在，且 Docker Desktop 可读取其所在目录。
- TLS 无法启动时，确认 `OTAKUNEKO_FRONTEND_TLS_CERTFILE` 与 `OTAKUNEKO_FRONTEND_TLS_KEYFILE` 指向同一对可读的 PEM 文件。若浏览器拒绝证书，使用运行浏览器的 Windows 用户执行 `mkcert -install`，确认访问的主机名为 `localhost`。
- 初始化或登录被拒绝时，核对浏览器的 HTTPS 来源、实际端口及两个服务的代理密钥。若收到 `backend_unavailable`，先检查后端健康状态。
- Agent 不可用时，先检查后端浏览器 Agent 数据目录和前端代理是否正常；模型认证或模型不可用时，在「API管理」中重新「检查连接」，按提示区分 Key 无效、模型不可用或网络失败。排查时只记录错误码，避免导出含请求头的浏览器网络记录。
