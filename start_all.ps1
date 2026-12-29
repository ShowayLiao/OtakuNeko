#Requires -Version 5.1
# OtakuNeko 本地启动器：裸机 / Docker Compose / cloud-preview 本地云端联调
# Windows 双击 start_all.bat（本脚本由它调用）；macOS/Linux 用 start_all.sh。
[CmdletBinding()]
param(
    [Parameter(Position = 0)]
    [string]$Mode
)

$ErrorActionPreference = 'Stop'
try {
    & chcp 65001 > $null
    [Console]::OutputEncoding = [System.Text.Encoding]::UTF8
} catch {
    # 控制台编码设置失败不影响启动
}

$Root = Split-Path -Parent $MyInvocation.MyCommand.Path
Set-Location -LiteralPath $Root
$BackendDir = Join-Path $Root 'backend'
$FrontendDir = Join-Path $Root 'frontend'
$StateDir = Join-Path $Root '.local/browser-agent-data'
$LogDir = Join-Path $Root '.local/logs'
$script:Interactive = $false
# 实例状态用于区分“本项目启动器启动的进程”和“其他程序”，避免误杀。
$script:LauncherVersion = 2
$script:InstanceDir = Join-Path $Root '.local/run'
$script:InstanceFile = Join-Path $script:InstanceDir 'local-instances.json'
$script:ForceRestart = $false
$script:McpEnabled = $false

function Write-Section([string]$Text) {
    Write-Host ''
    Write-Host ('=' * 60)
    Write-Host "  $Text"
    Write-Host ('=' * 60)
}

function Write-Info([string]$Text) { Write-Host "[信息] $Text" }
function Write-Ok([string]$Text) { Write-Host "[OK] $Text" -ForegroundColor Green }
function Write-Warn([string]$Text) { Write-Host "[提示] $Text" -ForegroundColor Yellow }
function Write-Err([string]$Text) { Write-Host "[错误] $Text" -ForegroundColor Red }

function Get-RandomHex {
    param([int]$ByteCount = 32)
    if ($ByteCount -lt 1) { throw 'ByteCount must be positive.' }
    $bytes = New-Object byte[] $ByteCount
    $rng = [System.Security.Cryptography.RandomNumberGenerator]::Create()
    try { $rng.GetBytes($bytes) } finally { $rng.Dispose() }
    return ([BitConverter]::ToString($bytes)).Replace('-', '').ToLowerInvariant()
}

function Get-RandomUrlSafeKey {
    # 32 random bytes encoded as unpadded urlsafe base64 (matches backend key validation).
    $bytes = New-Object byte[] 32
    $rng = [System.Security.Cryptography.RandomNumberGenerator]::Create()
    try { $rng.GetBytes($bytes) } finally { $rng.Dispose() }
    return ([Convert]::ToBase64String($bytes)).Replace('+', '-').Replace('/', '_').TrimEnd('=')
}

function Ensure-EnvFile {
    $envPath = Join-Path $Root '.env.local'
    if (Test-Path -LiteralPath $envPath) { return }
    $examplePath = Join-Path $Root '.env.local.example'
    if (-not (Test-Path -LiteralPath $examplePath)) {
        throw '缺少 .env.local.example，无法生成本机配置。'
    }
    Write-Host ''
    Write-Info '首次运行：从 .env.local.example 创建 .env.local 并生成随机密钥...'
    $replacements = @{
        'OTAKUNEKO_LOCAL_SETUP_SECRET='     = 'OTAKUNEKO_LOCAL_SETUP_SECRET=' + (Get-RandomHex)
        'OTAKUNEKO_HTTP_CURSOR_SECRET='     = 'OTAKUNEKO_HTTP_CURSOR_SECRET=' + (Get-RandomHex)
        'OTAKUNEKO_FRONTEND_PROXY_SECRET='  = 'OTAKUNEKO_FRONTEND_PROXY_SECRET=' + (Get-RandomHex)
    }
    $lines = foreach ($line in (Get-Content -LiteralPath $examplePath)) {
        if ($replacements.ContainsKey($line)) { $replacements[$line] } else { $line }
    }
    Set-Content -LiteralPath $envPath -Value $lines -Encoding ascii
    Write-Info '已创建 .env.local。'
}

function Import-EnvFile([string]$Path) {
    if (-not (Test-Path -LiteralPath $Path)) {
        throw "缺少 $([System.IO.Path]::GetFileName($Path))。"
    }
    foreach ($line in (Get-Content -LiteralPath $Path)) {
        if ([string]::IsNullOrWhiteSpace($line)) { continue }
        if ($line.TrimStart().StartsWith('#')) { continue }
        $idx = $line.IndexOf('=')
        if ($idx -lt 1) { continue }
        $name = $line.Substring(0, $idx).Trim()
        $value = $line.Substring($idx + 1).Trim()
        if ($value.Length -ge 2) {
            $first = $value[0]
            $last = $value[$value.Length - 1]
            if (($first -eq "'" -and $last -eq "'") -or ($first -eq '"' -and $last -eq '"')) {
                $value = $value.Substring(1, $value.Length - 2)
            }
        }
        [System.Environment]::SetEnvironmentVariable($name, $value, 'Process')
    }
}

function Import-EnvSettings {
    $envPath = Join-Path $Root '.env.local'
    Import-EnvFile -Path $envPath
    if (-not $env:OTAKUNEKO_FRONTEND_PORT) {
        $env:OTAKUNEKO_FRONTEND_PORT = '3000'
    }
}

function Import-CloudLocalEnv {
    Import-EnvFile -Path (Join-Path $Root '.env.cloud-local')
    if (-not $env:OTAKUNEKO_PREVIEW_HTTP_BIND) { $env:OTAKUNEKO_PREVIEW_HTTP_BIND = '127.0.0.1' }
    if (-not $env:OTAKUNEKO_PREVIEW_HTTPS_BIND) { $env:OTAKUNEKO_PREVIEW_HTTPS_BIND = '127.0.0.1' }
    if (-not $env:OTAKUNEKO_PREVIEW_HTTP_PORT) { $env:OTAKUNEKO_PREVIEW_HTTP_PORT = '8080' }
    if (-not $env:OTAKUNEKO_PREVIEW_HTTPS_PORT) { $env:OTAKUNEKO_PREVIEW_HTTPS_PORT = '8443' }
    if (-not $env:OTAKUNEKO_FRONTEND_TLS_CERTFILE) { $env:OTAKUNEKO_FRONTEND_TLS_CERTFILE = './.local/tls/localhost.pem' }
    if (-not $env:OTAKUNEKO_FRONTEND_TLS_KEYFILE) { $env:OTAKUNEKO_FRONTEND_TLS_KEYFILE = './.local/tls/localhost-key.pem' }
}

function Get-EnvValue([string]$Name) {
    # 不用 Env: provider：进程环境里可能存在大小写不同的重复变量（如 http_proxy/HTTP_PROXY），
    # 会导致 Get-Item Env: 抛 "已添加了具有相同键的项"。
    $value = [System.Environment]::GetEnvironmentVariable($Name, 'Process')
    if ($null -eq $value) { return '' }
    return [string]$value
}

function Resolve-LocalPath([string]$Path) {
    if ([System.IO.Path]::IsPathRooted($Path)) { return $Path }
    return [System.IO.Path]::GetFullPath((Join-Path $Root ($Path -replace '^\./', '')))
}

function Assert-Settings {
    foreach ($name in @('OTAKUNEKO_LOCAL_SETUP_SECRET', 'OTAKUNEKO_HTTP_CURSOR_SECRET', 'OTAKUNEKO_FRONTEND_PROXY_SECRET')) {
        if (-not (Get-EnvValue $name)) {
            throw ".env.local 缺少 $name（至少 32 字节）。可删除 .env.local 让脚本重新生成。"
        }
    }
}

function Find-Mkcert {
    $cmd = Get-Command mkcert.exe -ErrorAction SilentlyContinue
    if ($cmd) { return $cmd.Source }
    $links = Join-Path $env:LOCALAPPDATA 'Microsoft/WinGet/Links'
    if (Test-Path -LiteralPath (Join-Path $links 'mkcert.exe')) {
        $env:PATH = "$links;$env:PATH"
        return (Join-Path $links 'mkcert.exe')
    }
    $packages = Join-Path $env:LOCALAPPDATA 'Microsoft/WinGet/Packages'
    if (Test-Path -LiteralPath $packages) {
        $found = Get-ChildItem -LiteralPath $packages -Recurse -Filter 'mkcert.exe' -ErrorAction SilentlyContinue |
            Select-Object -First 1
        if ($found) {
            $env:PATH = "$($found.DirectoryName);$env:PATH"
            return $found.FullName
        }
    }
    return $null
}

function Install-Mkcert {
    if (-not $script:Interactive) {
        throw '未找到 mkcert。请先安装后重试: winget install --id FiloSottile.mkcert -e --accept-source-agreements --accept-package-agreements'
    }
    Write-Warn '未找到 mkcert（生成并信任本地 HTTPS 证书需要它）。'
    $answer = Read-Host '是否现在用 winget 安装 mkcert? [Y/N]'
    if (($answer + '').Trim().ToUpperInvariant() -ne 'Y') {
        throw '已取消。请安装 mkcert 后重新双击 start_all.bat: winget install --id FiloSottile.mkcert -e --accept-source-agreements --accept-package-agreements'
    }
    & winget install --id FiloSottile.mkcert -e --accept-source-agreements --accept-package-agreements
    if ($LASTEXITCODE -ne 0) {
        throw 'mkcert 安装失败。请手动安装后重试。'
    }
    $mkcert = Find-Mkcert
    if (-not $mkcert) {
        throw 'mkcert 安装后仍未找到可执行文件。请关闭本窗口，重新双击 start_all.bat 再试。'
    }
    Write-Ok 'mkcert 已安装。'
}

function Ensure-Tls {
    if (-not (Get-EnvValue 'OTAKUNEKO_FRONTEND_TLS_CERTFILE')) {
        $env:OTAKUNEKO_FRONTEND_TLS_CERTFILE = './.local/tls/localhost.pem'
    }
    if (-not (Get-EnvValue 'OTAKUNEKO_FRONTEND_TLS_KEYFILE')) {
        $env:OTAKUNEKO_FRONTEND_TLS_KEYFILE = './.local/tls/localhost-key.pem'
    }
    $cert = Resolve-LocalPath $env:OTAKUNEKO_FRONTEND_TLS_CERTFILE
    $key = Resolve-LocalPath $env:OTAKUNEKO_FRONTEND_TLS_KEYFILE
    $env:OTAKUNEKO_FRONTEND_TLS_CERTFILE = $cert
    $env:OTAKUNEKO_FRONTEND_TLS_KEYFILE = $key
    if ((Test-Path -LiteralPath $cert) -and (Test-Path -LiteralPath $key)) { return }

    Write-Host ''
    Write-Info '未找到本地 HTTPS 证书。聊天必须通过 HTTPS，开始生成...'
    $mkcert = Find-Mkcert
    if (-not $mkcert) { Install-Mkcert; $mkcert = Find-Mkcert }
    if (-not $mkcert) { throw '未找到 mkcert。请安装后重试。' }

    New-Item -ItemType Directory -Force -Path (Join-Path $Root '.local/tls') | Out-Null
    & $mkcert -install
    if ($LASTEXITCODE -ne 0) { throw 'mkcert -install 失败。' }
    & $mkcert -cert-file $cert -key-file $key localhost
    if ($LASTEXITCODE -ne 0) { throw 'mkcert 生成本地证书失败。' }
}

function Invoke-Preflight {
    Ensure-EnvFile
    Import-EnvSettings
    Assert-Settings
    Ensure-Tls
}

function Test-TcpPort([string]$HostName, [int]$Port) {
    $client = New-Object System.Net.Sockets.TcpClient
    try {
        $async = $client.BeginConnect($HostName, $Port, $null, $null)
        if (-not $async.AsyncWaitHandle.WaitOne(500)) { return $false }
        $client.EndConnect($async)
        return $true
    } catch {
        return $false
    } finally {
        $client.Close()
    }
}

function Wait-TcpPortFree([string]$HostName, [int]$Port, [int]$TimeoutSeconds = 10) {
    for ($i = 0; $i -lt ($TimeoutSeconds * 4); $i++) {
        if (-not (Test-TcpPort -HostName $HostName -Port $Port)) { return $true }
        Start-Sleep -Milliseconds 250
    }
    return (-not (Test-TcpPort -HostName $HostName -Port $Port))
}

function Test-BackendHealth([int]$Port = 18000, [int]$FrontendPort = 0) {
    if (-not $FrontendPort) { $FrontendPort = [int]$env:OTAKUNEKO_FRONTEND_PORT }
    & curl.exe --noproxy '*' --silent --fail --max-time 3 -H "Host: localhost:$FrontendPort" "http://127.0.0.1:$Port/healthz" -o NUL
    return ($LASTEXITCODE -eq 0)
}

function Initialize-LocalOwnerIfNeeded([int]$BackendPort = 18000, [int]$FrontendPort = 0) {
    if (-not $FrontendPort) { $FrontendPort = [int]$env:OTAKUNEKO_FRONTEND_PORT }
    $setupSecret = Get-EnvValue 'OTAKUNEKO_LOCAL_SETUP_SECRET'
    if ([string]::IsNullOrWhiteSpace($setupSecret)) {
        Write-Warn '未找到 OTAKUNEKO_LOCAL_SETUP_SECRET，跳过自动初始化本机账户。'
        return
    }
    $displayName = Get-EnvValue 'OTAKUNEKO_LOCAL_OWNER_NAME'
    if ([string]::IsNullOrWhiteSpace($displayName)) { $displayName = 'Local Owner' }
    $payload = [System.Text.Encoding]::UTF8.GetBytes((@{ display_name = $displayName } | ConvertTo-Json -Compress))
    $uri = "http://127.0.0.1:$BackendPort/api/v2/auth/setup"
    $request = [System.Net.HttpWebRequest]::Create($uri)
    $request.Method = 'POST'
    $request.Proxy = $null
    $request.Timeout = 10000
    $request.Host = "localhost:$FrontendPort"
    $request.Headers.Add('Origin', "https://localhost:$FrontendPort")
    $request.Headers.Add('X-Local-Setup-Secret', $setupSecret)
    $proxySecret = Get-EnvValue 'OTAKUNEKO_FRONTEND_PROXY_SECRET'
    if (-not [string]::IsNullOrWhiteSpace($proxySecret)) {
        $request.Headers.Add('X-OtakuNeko-Frontend-Proxy-Secret', $proxySecret)
    }
    $request.ContentType = 'application/json; charset=utf-8'
    $request.ContentLength = $payload.Length

    $reqStream = $null
    $response = $null
    try {
        $reqStream = $request.GetRequestStream()
        $reqStream.Write($payload, 0, $payload.Length)
        $reqStream.Close()
        $reqStream = $null
        $response = $request.GetResponse()
        Write-Ok '已自动初始化本机账户，打开页面后可直接点击本地登录。'
    } catch [System.Net.WebException] {
        $errResp = $_.Exception.Response
        if ($null -eq $errResp) {
            Write-Warn '自动初始化本机账户未收到响应，可稍后在登录弹窗中使用 .env.local 中的密钥完成初始化。'
            return
        }
        try {
            $statusCode = [int]$errResp.StatusCode
            $reader = New-Object System.IO.StreamReader($errResp.GetResponseStream(), [System.Text.Encoding]::UTF8)
            try {
                $body = $reader.ReadToEnd()
            } finally {
                $reader.Dispose()
            }
            if ($statusCode -eq 409 -and $body -match 'setup_already_completed') {
                Write-Info '本机账户已初始化，跳过自动初始化。'
                return
            }
            Write-Warn "自动初始化本机账户失败（HTTP $statusCode），可稍后在登录弹窗中使用 .env.local 中的密钥完成初始化。"
        } finally {
            $errResp.Dispose()
        }
    } catch {
        Write-Warn '自动初始化本机账户失败，可稍后在登录弹窗中使用 .env.local 中的密钥完成初始化。'
    } finally {
        if ($null -ne $reqStream) { $reqStream.Dispose() }
        if ($null -ne $response) { $response.Dispose() }
    }
}

function Test-FrontendHealth([int]$Port = 0) {
    # mkcert 本地 CA 没有吊销列表，仍校验证书信任与主机名。
    if (-not $Port) { $Port = [int]$env:OTAKUNEKO_FRONTEND_PORT }
    & curl.exe --noproxy '*' --ssl-revoke-best-effort --silent --fail --max-time 5 "https://localhost:$Port/" -o NUL
    return ($LASTEXITCODE -eq 0)
}

function Open-Browser([int]$Port = 0) {
    if (-not $Port) { $Port = [int]$env:OTAKUNEKO_FRONTEND_PORT }
    Start-Process "https://localhost:$Port" | Out-Null
}

function Get-ListeningPid([int]$Port) {
    # 优先用 netstat：它只依赖 TCP 表，不受 CIM/WMI 权限影响（受限沙箱或非管理员环境也能拿到 PID）。
    try {
        $pattern = '^\s*TCP\s+\S+:' + $Port + '\s+\S+\s+LISTENING\s+(\d+)\s*$'
        foreach ($line in (& netstat -ano -p TCP)) {
            if ($line -match $pattern) { return [int]$Matches[1] }
        }
    } catch {
        # netstat 不可用时退回 CIM
    }
    try {
        $conn = Get-NetTCPConnection -State Listen -LocalPort $Port -ErrorAction Stop | Select-Object -First 1
        if ($conn) { return [int]$conn.OwningProcess }
    } catch {
        # 端口可能刚被释放，交给调用方按“无法确认占用者”处理
    }
    return $null
}

# ---------------------------------------------------------------------------
# 进程归属识别：用于区分“本启动器启动的本项目窗口进程”和“其他程序/手动进程”。
# 只自动结束前者；后者一律不杀，改用备用端口。
# ---------------------------------------------------------------------------

function Get-ProcessRecord([int]$ProcessId) {
    if (-not $ProcessId) { return $null }
    try {
        return Get-CimInstance Win32_Process -Filter "ProcessId = $ProcessId" -ErrorAction SilentlyContinue
    } catch {
        return $null
    }
}

function Get-ProcessChain([int]$ProcessId) {
    # 从进程本身向上收集父进程链（最多 8 层），用于识别 cmd 窗口标题和 python -m 主进程。
    $chain = New-Object System.Collections.ArrayList
    $seen = @{}
    $current = [int]$ProcessId
    for ($depth = 0; $depth -lt 8; $depth++) {
        if (-not $current) { break }
        if ($seen.ContainsKey($current)) { break }
        $seen[$current] = $true
        $record = Get-ProcessRecord $current
        if (-not $record) { break }
        [void]$chain.Add($record)
        $current = [int]$record.ParentProcessId
    }
    return $chain
}

function Get-ProjectKindFromCommandLine([string]$CommandLine) {
    if (-not $CommandLine) { return '' }
    if ($CommandLine -match 'otakuneko_backend\.http_api') { return 'backend' }
    if ($CommandLine -match 'otakuneko_backend\.mcp\.server') { return 'mcp' }
    if ($CommandLine -match 'OtakuNeko Backend') { return 'backend' }
    if ($CommandLine -match 'OtakuNeko (Media|Bangumi|TMDB) MCP') { return 'mcp' }
    if ($CommandLine -match 'OtakuNeko Frontend') { return 'frontend' }
    if ($CommandLine -match 'server\.mjs') { return 'frontend' }
    return ''
}

function Test-ProjectCommandLine([string]$CommandLine) {
    if (-not $CommandLine) { return $false }
    if ($CommandLine.IndexOf($Root, [StringComparison]::OrdinalIgnoreCase) -ge 0) { return $true }
    if ($CommandLine -match 'OtakuNeko (Backend|Media MCP|Bangumi MCP|TMDB MCP|Frontend)') { return $true }
    return $false
}

function Test-LauncherManagedProcess([int]$ProcessId) {
    # 只有带启动器窗口标题的进程树才允许被自动结束；手动启动的同项目进程不在此列。
    if (-not $ProcessId) { return $false }
    foreach ($record in (Get-ProcessChain $ProcessId)) {
        if ([string]$record.CommandLine -match 'OtakuNeko (Backend|Media MCP|Bangumi MCP|TMDB MCP|Frontend)') { return $true }
    }
    return $false
}

function Get-ProcessServiceKind([int]$ProcessId) {
    $owned = $false
    $kind = ''
    foreach ($record in (Get-ProcessChain $ProcessId)) {
        $commandLine = [string]$record.CommandLine
        if (-not $owned -and (Test-ProjectCommandLine $commandLine)) { $owned = $true }
        if (-not $kind) {
            $recordKind = Get-ProjectKindFromCommandLine $commandLine
            if ($recordKind) { $kind = $recordKind }
        }
    }
    if (-not $owned -or -not $kind) { return 'other' }
    return $kind
}

function Get-ServiceKindLabel([string]$Kind) {
    switch ($Kind) {
        'backend' { return '本项目后端' }
        'mcp' { return '本项目 MCP' }
        'frontend' { return '本项目前端' }
        default { return '其他程序' }
    }
}

function Get-PortOwner([int]$Port) {
    $ownerPid = Get-ListeningPid $Port
    if ($null -eq $ownerPid) { return $null }
    $processName = '未知进程'
    $commandLine = ''
    $proc = Get-ProcessRecord $ownerPid
    if ($proc) {
        $processName = [string]$proc.Name
        $commandLine = [string]$proc.CommandLine
    } else {
        $fallback = Get-Process -Id $ownerPid -ErrorAction SilentlyContinue
        if ($fallback) { $processName = $fallback.ProcessName }
    }
    return [pscustomobject]@{
        Port = $Port
        Pid = $ownerPid
        Name = $processName
        CommandLine = $commandLine
        Kind = Get-ProcessServiceKind $ownerPid
        Managed = Test-LauncherManagedProcess $ownerPid
    }
}

function Write-PortOwner([int]$Port) {
    $owner = Get-PortOwner $Port
    if (-not $owner) {
        Write-Host "  端口 $Port 被占用，但无法识别占用进程（可能需要以当前用户重新打开启动器）"
        return
    }
    $label = Get-ServiceKindLabel $owner.Kind
    if ($owner.Managed) { $label = "$label，由启动器管理" }
    Write-Host "  端口 $Port 当前由 PID $($owner.Pid)（$($owner.Name)，$label）占用"
    if ($owner.CommandLine) { Write-Host "  命令: $($owner.CommandLine)" }
}

function Get-ProjectKillTarget($Owner) {
    # 优先结束启动器创建的 cmd 窗口（/T 连带 uv/python/node 子进程），避免 reloader 残留。
    if (-not $Owner) { return 0 }
    $chain = Get-ProcessChain ([int]$Owner.Pid)
    foreach ($record in $chain) {
        if ([string]$record.CommandLine -match 'OtakuNeko (Backend|Media MCP|Bangumi MCP|TMDB MCP|Frontend)') {
            return [int]$record.ProcessId
        }
    }
    foreach ($record in $chain) {
        if ([string]$record.CommandLine -match 'otakuneko_backend\.(http_api|mcp\.server)') {
            return [int]$record.ProcessId
        }
    }
    return [int]$Owner.Pid
}

function Stop-ProcessTree([int]$ProcessId) {
    if (-not $ProcessId) { return $false }
    $previous = $ErrorActionPreference
    $ErrorActionPreference = 'Continue'
    try {
        $taskkill = Join-Path $env:SystemRoot 'System32\taskkill.exe'
        if (-not (Test-Path -LiteralPath $taskkill)) { $taskkill = 'taskkill.exe' }
        & $taskkill /PID $ProcessId /T /F *> $null
        return ($LASTEXITCODE -eq 0)
    } catch {
        return $false
    } finally {
        $ErrorActionPreference = $previous
    }
}

function Stop-ProjectPortOwner($Owner) {
    # 只结束“由启动器管理”的本项目进程；其他程序或手动进程返回 false，由调用方改用备用端口。
    if (-not $Owner) { return $false }
    if ($Owner.Kind -eq 'other' -or -not $Owner.Managed) { return $false }
    $targetPid = Get-ProjectKillTarget $Owner
    if (-not $targetPid) { return $false }
    Write-Info "停止本项目旧实例：端口 $($Owner.Port)（PID $($Owner.Pid)，$(Get-ServiceKindLabel $Owner.Kind)）"
    [void](Stop-ProcessTree $targetPid)
    if (-not $Owner.Port) { return $true }
    return (Wait-TcpPortFree -HostName '127.0.0.1' -Port ([int]$Owner.Port) -TimeoutSeconds 10)
}

# ---------------------------------------------------------------------------
# 端口规划：按 .env.local 推导基准端口；被其他程序占用时顺延到附近空闲端口。
# ---------------------------------------------------------------------------

function Get-UrlLoopbackPort([string]$Url) {
    if ([string]::IsNullOrWhiteSpace($Url)) { return 0 }
    try { $uri = [Uri]$Url } catch { return 0 }
    if (-not $uri.IsAbsoluteUri) { return 0 }
    $hostName = $uri.Host -replace '^\[', '' -replace '\]$', ''
    if ($hostName -eq 'localhost' -or $hostName -eq '127.0.0.1' -or $hostName -eq '::1') {
        return [int]$uri.Port
    }
    return 0
}

function Get-BasePortPlan {
    $backendPort = 18000
    $backendValue = Get-EnvValue 'OTAKUNEKO_HTTP_PORT'
    if ($backendValue) { $backendPort = [int]$backendValue }

    $mediaUrl = Get-EnvValue 'OTAKUNEKO_MCP_INTERNAL_URL'
    if (-not $mediaUrl) { $mediaUrl = 'http://127.0.0.1:8001/mcp' }
    $mediaPort = Get-UrlLoopbackPort $mediaUrl
    if (-not $mediaPort) {
        $mediaPortValue = Get-EnvValue 'OTAKUNEKO_MCP_PORT'
        if ($mediaPortValue) { $mediaPort = [int]$mediaPortValue } else { $mediaPort = 8001 }
    }

    $bangumiUrl = Get-EnvValue 'OTAKUNEKO_MCP_BANGUMI_URL'
    if (-not $bangumiUrl) { $bangumiUrl = 'http://127.0.0.1:8002/mcp' }
    $bangumiPort = Get-UrlLoopbackPort $bangumiUrl
    if (-not $bangumiPort) {
        $bangumiPortValue = Get-EnvValue 'OTAKUNEKO_MCP_BANGUMI_PORT'
        if ($bangumiPortValue) { $bangumiPort = [int]$bangumiPortValue } else { $bangumiPort = 8002 }
    }

    $tmdbUrl = Get-EnvValue 'OTAKUNEKO_MCP_TMDB_URL'
    if (-not $tmdbUrl) { $tmdbUrl = 'http://127.0.0.1:8003/mcp' }
    $tmdbPort = Get-UrlLoopbackPort $tmdbUrl
    if (-not $tmdbPort) {
        $tmdbPortValue = Get-EnvValue 'OTAKUNEKO_MCP_TMDB_PORT'
        if ($tmdbPortValue) { $tmdbPort = [int]$tmdbPortValue } else { $tmdbPort = 8003 }
    }

    $frontendPort = 3000
    $frontendValue = Get-EnvValue 'OTAKUNEKO_FRONTEND_PORT'
    if ($frontendValue) { $frontendPort = [int]$frontendValue }

    return [pscustomobject]@{
        BackendPort = [int]$backendPort
        MediaPort = [int]$mediaPort
        BangumiPort = [int]$bangumiPort
        TmdbPort = [int]$tmdbPort
        FrontendPort = [int]$frontendPort
        MediaUrl = [string]$mediaUrl
        BangumiUrl = [string]$bangumiUrl
        TmdbUrl = [string]$tmdbUrl
        ConfigHash = ''
    }
}

function Find-FreePort([int]$StartPort, $Reserved, [int]$Attempts = 20) {
    for ($i = 0; $i -lt $Attempts; $i++) {
        $candidate = $StartPort + $i
        if ($candidate -gt 65535) { break }
        if ($Reserved -and $Reserved.ContainsKey($candidate)) { continue }
        if (-not (Test-TcpPort -HostName '127.0.0.1' -Port $candidate)) { return $candidate }
    }
    return 0
}

function Resolve-LocalPortPlan($BasePlan, [bool]$McpEnabled) {
    # 先清理本启动器管理的旧实例；被其他程序占用时顺延取备用端口，并把最终端口写进计划。
    $reserved = @{}
    foreach ($port in @($BasePlan.BackendPort, $BasePlan.MediaPort, $BasePlan.BangumiPort, $BasePlan.TmdbPort, $BasePlan.FrontendPort)) {
        $reserved[[int]$port] = $true
    }
    $plan = [pscustomobject]@{
        BackendPort = [int]$BasePlan.BackendPort
        MediaPort = [int]$BasePlan.MediaPort
        BangumiPort = [int]$BasePlan.BangumiPort
        TmdbPort = [int]$BasePlan.TmdbPort
        FrontendPort = [int]$BasePlan.FrontendPort
        MediaUrl = [string]$BasePlan.MediaUrl
        BangumiUrl = [string]$BasePlan.BangumiUrl
        TmdbUrl = [string]$BasePlan.TmdbUrl
        ConfigHash = ''
    }
    $services = @(
        [pscustomobject]@{ Name = '后端'; Key = 'BackendPort'; Enabled = $true; Attempts = 20 },
        [pscustomobject]@{ Name = 'Media MCP'; Key = 'MediaPort'; Enabled = $McpEnabled; Attempts = 20 },
        [pscustomobject]@{ Name = 'Bangumi MCP'; Key = 'BangumiPort'; Enabled = $McpEnabled; Attempts = 20 },
        [pscustomobject]@{ Name = 'TMDB MCP'; Key = 'TmdbPort'; Enabled = $McpEnabled; Attempts = 20 },
        [pscustomobject]@{ Name = '前端'; Key = 'FrontendPort'; Enabled = $true; Attempts = 10 }
    )
    foreach ($service in $services) {
        if (-not $service.Enabled) { continue }
        $port = [int]$plan.($service.Key)
        $owner = Get-PortOwner $port
        if ($owner -and $owner.Managed) {
            [void](Stop-ProjectPortOwner $owner)
            $owner = Get-PortOwner $port
        }
        if (Test-TcpPort -HostName '127.0.0.1' -Port $port) {
            $fallback = Find-FreePort -StartPort ($port + 1) -Reserved $reserved -Attempts $service.Attempts
            if (-not $fallback) {
                Write-PortOwner $port
                throw "端口 $port 被占用，且附近没有可用备用端口。请关闭占用进程，或在 .env.local 中修改对应端口后重试。"
            }
            $reason = '其他程序'
            if ($owner -and $owner.Kind -ne 'other') { $reason = '非启动器启动的本项目进程' }
            Write-Warn "端口 $($port) 被$($reason)占用，$($service.Name)改用备用端口 $($fallback)。"
            Write-PortOwner $port
            if ($service.Key -eq 'FrontendPort') {
                Write-Warn "前端改用备用端口后，浏览器请访问 https://localhost:$fallback；若使用 Bangumi 登录，回调地址仍按 .env.local 配置，需要同步更新 Bangumi 应用回调。"
            }
            $port = $fallback
        }
        $plan.($service.Key) = $port
        $reserved[$port] = $true
    }
    if ($McpEnabled) {
        if (Get-UrlLoopbackPort $plan.MediaUrl) { $plan.MediaUrl = "http://127.0.0.1:$($plan.MediaPort)/mcp" }
        if (Get-UrlLoopbackPort $plan.BangumiUrl) { $plan.BangumiUrl = "http://127.0.0.1:$($plan.BangumiPort)/mcp" }
        if (Get-UrlLoopbackPort $plan.TmdbUrl) { $plan.TmdbUrl = "http://127.0.0.1:$($plan.TmdbPort)/mcp" }
    }
    return $plan
}

# ---------------------------------------------------------------------------
# 本地实例状态：记录实际启动的端口与进程，供下次启动复用或清理。
# ---------------------------------------------------------------------------

function Read-LocalInstanceState {
    if (-not (Test-Path -LiteralPath $script:InstanceFile)) { return $null }
    try {
        $raw = Get-Content -LiteralPath $script:InstanceFile -Raw -ErrorAction Stop
        if ([string]::IsNullOrWhiteSpace($raw)) { return $null }
        return ($raw | ConvertFrom-Json -ErrorAction Stop)
    } catch {
        return $null
    }
}

function Save-LocalInstanceState($State) {
    try {
        New-Item -ItemType Directory -Force -Path $script:InstanceDir | Out-Null
        ($State | ConvertTo-Json -Depth 6) | Set-Content -LiteralPath $script:InstanceFile -Encoding utf8
    } catch {
        Write-Warn "无法写入本地实例状态文件：$($_.Exception.Message)"
    }
}

function Get-LocalConfigHash($Plan, [bool]$McpEnabled) {
    # 配置变化（.env.local、端口、证书）会改变哈希，下次启动自动重启，而不是沿用旧进程。
    $envPath = Join-Path $Root '.env.local'
    $envHash = ''
    if (Test-Path -LiteralPath $envPath) {
        try { $envHash = (Get-FileHash -LiteralPath $envPath -Algorithm SHA256).Hash } catch { $envHash = '' }
    }
    $tlsParts = @()
    foreach ($name in @('OTAKUNEKO_FRONTEND_TLS_CERTFILE', 'OTAKUNEKO_FRONTEND_TLS_KEYFILE')) {
        $value = Get-EnvValue $name
        $resolved = ''
        $ticks = ''
        if ($value) {
            $resolved = Resolve-LocalPath $value
            if (Test-Path -LiteralPath $resolved) { $ticks = (Get-Item -LiteralPath $resolved).LastWriteTimeUtc.Ticks }
        }
        $tlsParts += "$name=$resolved|$ticks"
    }
    $parts = @(
        "launcher=$($script:LauncherVersion)"
        "envFile=$envHash"
        "backend=$($Plan.BackendPort)"
        "media=$($Plan.MediaPort)"
        "bangumi=$($Plan.BangumiPort)"
        "tmdb=$($Plan.TmdbPort)"
        "frontend=$($Plan.FrontendPort)"
        "mediaUrl=$($Plan.MediaUrl)"
        "bangumiUrl=$($Plan.BangumiUrl)"
        "tmdbUrl=$($Plan.TmdbUrl)"
        "mcpEnabled=$McpEnabled"
        "devReload=$(Get-EnvValue 'OTAKUNEKO_DEV_RELOAD')"
        "bangumiEnabled=$(Get-EnvValue 'OTAKUNEKO_BANGUMI_ENABLED')"
        ($tlsParts -join ';')
    ) -join "`n"
    $sha = [System.Security.Cryptography.SHA256]::Create()
    try { $hashBytes = $sha.ComputeHash([System.Text.Encoding]::UTF8.GetBytes($parts)) } finally { $sha.Dispose() }
    return ([BitConverter]::ToString($hashBytes)).Replace('-', '').ToLowerInvariant()
}

function New-LocalStatePlan($Plan) {
    return [pscustomobject]@{
        BackendPort = [int]$Plan.BackendPort
        MediaPort = [int]$Plan.MediaPort
        BangumiPort = [int]$Plan.BangumiPort
        TmdbPort = [int]$Plan.TmdbPort
        FrontendPort = [int]$Plan.FrontendPort
        MediaUrl = [string]$Plan.MediaUrl
        BangumiUrl = [string]$Plan.BangumiUrl
        TmdbUrl = [string]$Plan.TmdbUrl
    }
}

function Get-PlanFromState($State) {
    $plan = $State.plan
    return [pscustomobject]@{
        BackendPort = [int]$plan.BackendPort
        MediaPort = [int]$plan.MediaPort
        BangumiPort = [int]$plan.BangumiPort
        TmdbPort = [int]$plan.TmdbPort
        FrontendPort = [int]$plan.FrontendPort
        MediaUrl = [string]$plan.MediaUrl
        BangumiUrl = [string]$plan.BangumiUrl
        TmdbUrl = [string]$plan.TmdbUrl
        ConfigHash = [string]$State.configHash
    }
}

function Test-ServiceReady([string]$Kind, $Plan, [int]$Port = 0) {
    if ($Kind -eq 'backend') {
        $owner = Get-PortOwner $Plan.BackendPort
        if (-not $owner -or $owner.Kind -ne 'backend') { return $false }
        return (Test-BackendHealth -Port $Plan.BackendPort -FrontendPort $Plan.FrontendPort)
    }
    if ($Kind -eq 'frontend') {
        $owner = Get-PortOwner $Plan.FrontendPort
        if (-not $owner -or $owner.Kind -ne 'frontend') { return $false }
        return (Test-FrontendHealth -Port $Plan.FrontendPort)
    }
    $owner = Get-PortOwner $Port
    if (-not $owner -or $owner.Kind -ne 'mcp') { return $false }
    return (Test-TcpPort -HostName '127.0.0.1' -Port $Port)
}

function Test-LocalInstanceReusable($State, [bool]$McpEnabled) {
    # 复用条件：启动器版本一致、按当时端口重算的配置哈希一致、各服务仍由本项目进程监听且健康。
    # 允许上次因端口顺延用了备用端口；只要配置没变就继续复用，避免反复重启。
    if (-not $State -or -not $State.plan) { return $false }
    if ([int]$State.launcherVersion -ne $script:LauncherVersion) { return $false }
    $plan = Get-PlanFromState $State
    if ([string]$State.configHash -ne (Get-LocalConfigHash -Plan $plan -McpEnabled $McpEnabled)) { return $false }
    if (-not (Test-ServiceReady 'backend' $plan)) { return $false }
    if (-not (Test-ServiceReady 'frontend' $plan)) { return $false }
    if ($McpEnabled) {
        if (-not (Test-ServiceReady 'mcp' $plan $plan.MediaPort)) { return $false }
        if (-not (Test-ServiceReady 'mcp' $plan $plan.BangumiPort)) { return $false }
        if ($plan.TmdbUrl -and (Get-UrlLoopbackPort $plan.TmdbUrl) -and -not (Test-ServiceReady 'mcp' $plan $plan.TmdbPort)) { return $false }
    }
    return $true
}

function Stop-LocalProjectInstances([int[]]$Ports = @()) {
    # 结束“本启动器创建”的裸机实例（含旧版脚本创建的窗口，按窗口标题识别），绝不结束其他程序。
    $stopped = 0
    $candidatePorts = New-Object System.Collections.ArrayList
    $killed = @{}
    $state = Read-LocalInstanceState
    if ($state -and $state.services) {
        foreach ($name in @('backend', 'mediaMcp', 'bangumiMcp', 'tmdbMcp', 'frontend')) {
            $service = $state.services.$name
            if (-not $service) { continue }
            $servicePort = 0
            if ($service.port) { $servicePort = [int]$service.port }
            if ($servicePort -and -not $candidatePorts.Contains($servicePort)) { [void]$candidatePorts.Add($servicePort) }
            foreach ($field in @('windowPid', 'listeningPid')) {
                $recordedPid = 0
                if ($service.$field) { $recordedPid = [int]$service.$field }
                if (-not $recordedPid) { continue }
                $kind = Get-ProcessServiceKind $recordedPid
                if ($kind -eq 'other') { continue }
                $targetPid = 0
                if ($field -eq 'windowPid') {
                    $targetPid = $recordedPid
                } else {
                    $syntheticOwner = [pscustomobject]@{ Port = $servicePort; Pid = $recordedPid; Kind = $kind; Managed = $true; Name = ''; CommandLine = '' }
                    $targetPid = Get-ProjectKillTarget $syntheticOwner
                }
                if (-not $targetPid -or $killed.ContainsKey($targetPid)) { continue }
                Write-Info "停止本项目旧实例：端口 $servicePort（PID $targetPid，$(Get-ServiceKindLabel $kind)）"
                if (Stop-ProcessTree $targetPid) { $stopped++ }
                $killed[$targetPid] = $true
            }
        }
    }
    foreach ($port in $Ports) {
        if ($port -and -not $candidatePorts.Contains([int]$port)) { [void]$candidatePorts.Add([int]$port) }
    }
    foreach ($port in ($candidatePorts | Select-Object -Unique)) {
        $owner = Get-PortOwner $port
        if (-not $owner -or $owner.Kind -eq 'other' -or -not $owner.Managed) { continue }
        $targetPid = Get-ProjectKillTarget $owner
        if ($killed.ContainsKey($targetPid)) { continue }
        Write-Info "停止占用端口 $port 的本项目旧实例（PID $($owner.Pid)，$(Get-ServiceKindLabel $owner.Kind)）"
        if (Stop-ProcessTree $targetPid) { $stopped++ }
        $killed[$targetPid] = $true
    }
    foreach ($port in ($candidatePorts | Select-Object -Unique)) {
        if ($port) { [void](Wait-TcpPortFree -HostName '127.0.0.1' -Port ([int]$port) -TimeoutSeconds 5) }
    }
    Remove-Item -LiteralPath $script:InstanceFile -Force -ErrorAction SilentlyContinue
    return $stopped
}

function Test-DockerCommand {
    # docker 写 stderr 时，`*> $null` 在 $ErrorActionPreference='Stop' 下会直接抛错；
    # 这里临时放宽，只按退出码判断。
    param([string[]]$Arguments)
    $previous = $ErrorActionPreference
    $ErrorActionPreference = 'Continue'
    try {
        & docker @Arguments *> $null
        return ($LASTEXITCODE -eq 0)
    } finally {
        $ErrorActionPreference = $previous
    }
}

function Start-Local {
    Invoke-Preflight

    foreach ($tool in @('uv', 'node', 'pnpm')) {
        if (-not (Get-Command $tool -ErrorAction SilentlyContinue)) {
            throw "未找到 $tool。请先安装后重试。"
        }
    }
    if (-not (Get-Command curl.exe -ErrorAction SilentlyContinue)) {
        throw '未找到 curl.exe（Windows 10+ 自带），无法做健康检查。'
    }

    # 端口先按 .env.local 推导基准；被本启动器旧实例占用时自动结束，被其他程序占用时顺延到备用端口。
    $script:McpEnabled = -not [string]::IsNullOrWhiteSpace((Get-EnvValue 'OTAKUNEKO_MCP_INTERNAL_SECRET'))
    $basePlan = Get-BasePortPlan

    Write-Host ''
    Write-Info '[0/7] 检查端口占用与旧实例...'
    $previousState = Read-LocalInstanceState
    $reused = $false
    if (-not $script:ForceRestart -and (Test-LocalInstanceReusable -State $previousState -McpEnabled $script:McpEnabled)) {
        $plan = Get-PlanFromState $previousState
        $reused = $true
        Write-Ok '本启动器上次启动的实例仍在运行且配置未变化，直接复用（不再新开窗口）。'
    } else {
        if ($script:ForceRestart) {
            Write-Info '强制重启：停止本启动器管理的旧实例后重新启动。'
        } elseif ($previousState) {
            Write-Info '旧实例的配置已变化或服务不健康，停止本启动器管理的旧实例后重新启动。'
        }
        [void](Stop-LocalProjectInstances -Ports @($basePlan.BackendPort, $basePlan.MediaPort, $basePlan.BangumiPort, $basePlan.TmdbPort, $basePlan.FrontendPort))
        $plan = Resolve-LocalPortPlan -BasePlan $basePlan -McpEnabled $script:McpEnabled
        $plan.ConfigHash = Get-LocalConfigHash -Plan $plan -McpEnabled $script:McpEnabled
    }
    Write-Host "  后端: 127.0.0.1:$($plan.BackendPort)"
    if ($script:McpEnabled) {
        Write-Host "  Media MCP: 127.0.0.1:$($plan.MediaPort)"
        if (-not [string]::IsNullOrWhiteSpace($plan.TmdbUrl)) {
            Write-Host "  TMDB MCP: $($plan.TmdbUrl) (internal HMAC; Agent read-only TMDB data)"
        }
        Write-Host "  Bangumi MCP: 127.0.0.1:$($plan.BangumiPort)"
    } else {
        Write-Host '  MCP: 未启用（缺少 OTAKUNEKO_MCP_INTERNAL_SECRET）'
    }
    Write-Host "  前端: https://localhost:$($plan.FrontendPort)"
    Write-Host '  停止: start_all.bat stop；强制重启: start_all.bat restart'

    Write-Host ''
    Write-Info '[1/7] 同步后端依赖（uv sync --locked）...'
    Push-Location $BackendDir
    try {
        & uv sync --locked
        if ($LASTEXITCODE -ne 0) { throw '后端依赖同步失败，请检查网络后重试。' }
    } finally { Pop-Location }

    Write-Info '[2/7] 安装前端依赖（pnpm install --frozen-lockfile）...'
    Push-Location $FrontendDir
    try {
        & pnpm install --frozen-lockfile
        if ($LASTEXITCODE -ne 0) { throw '前端依赖安装失败，请检查网络后重试。' }
    } finally { Pop-Location }

    New-Item -ItemType Directory -Force -Path $StateDir | Out-Null
    New-Item -ItemType Directory -Force -Path $LogDir | Out-Null

    $env:OTAKUNEKO_SQLITE_PATH = Join-Path $StateDir 'business.sqlite3'
    $env:OTAKUNEKO_DB_BACKEND = 'sqlite'
    $env:OTAKUNEKO_HTTP_HOST = '127.0.0.1'
    # 基准端口 18000 高于 Windows 客户端临时端口段（本机 MaxUserPort=15000），避免 bind 竞争。
    $env:OTAKUNEKO_HTTP_PORT = [string]$plan.BackendPort
    $env:OTAKUNEKO_FRONTEND_PORT = [string]$plan.FrontendPort
    $env:OTAKUNEKO_PUBLIC_ORIGIN = "https://localhost:$($plan.FrontendPort)"
    $env:OTAKUNEKO_ALLOW_LOCAL_AUTH_VIA_PROXY = 'true'
    $env:OTAKUNEKO_ALLOW_REMOTE_REGISTRATION = 'false'
    # .env.local 可显式开启在线数据源；未设置时保持关闭（与历史默认行为一致）。
    $env:OTAKUNEKO_BANGUMI_ENABLED = if ((Get-EnvValue 'OTAKUNEKO_BANGUMI_ENABLED').ToLower() -eq 'true') { 'true' } else { 'false' }
    $env:OTAKUNEKO_TMDB_READ_ALLOWED = if ((Get-EnvValue 'OTAKUNEKO_TMDB_READ_ALLOWED').ToLower() -eq 'true') { 'true' } else { 'false' }
    $env:OTAKUNEKO_TMDB_AGENT_ALLOWED = if ((Get-EnvValue 'OTAKUNEKO_TMDB_AGENT_ALLOWED').ToLower() -eq 'true') { 'true' } else { 'false' }
    $env:API_PROXY_URL = "http://127.0.0.1:$($plan.BackendPort)"
    $env:NODE_ENV = 'development'
    if (-not (Get-EnvValue 'OTAKUNEKO_DEV_RELOAD')) { $env:OTAKUNEKO_DEV_RELOAD = '1' }
    if ((Get-EnvValue 'OTAKUNEKO_DEV_RELOAD') -eq '1' -and -not $reused) {
        Write-Info '本次新启动的后端和 MCP 进程会在 backend/src 下的 Python 文件修改后自动重载。'
    }

    # Windows 代理工具有时把 IPv6 环回写成 "[::1]"，httpx 的 URLPattern 无法解析该形式，
    # 会让所有出站请求在创建客户端时抛 InvalidURL。这里只规范化本次启动的进程环境。
    if ($env:NO_PROXY) {
        $env:NO_PROXY = (($env:NO_PROXY -split ',') | ForEach-Object { $_.Trim() } | Where-Object { $_ -and -not $_.StartsWith('[') }) -join ','
    }
    if (-not $env:NO_PROXY) { $env:NO_PROXY = 'localhost,127.0.0.1' }

    if ($script:McpEnabled) {
        $env:OTAKUNEKO_MCP_PORT = [string]$plan.MediaPort
        $env:OTAKUNEKO_MCP_INTERNAL_URL = $plan.MediaUrl
        $env:OTAKUNEKO_MCP_BANGUMI_URL = $plan.BangumiUrl
        $env:OTAKUNEKO_MCP_TMDB_URL = $plan.TmdbUrl
        # 端口顺延后 issuer/resource 必须指向实际端口，否则 MCP 鉴权校验失败；非环回地址（外部代理）保持用户配置。
        $issuer = Get-EnvValue 'OTAKUNEKO_MCP_ISSUER_URL'
        if (-not $issuer -or (Get-UrlLoopbackPort $issuer)) { $issuer = "http://127.0.0.1:$($plan.MediaPort)" }
        $env:OTAKUNEKO_MCP_ISSUER_URL = $issuer
        $resource = Get-EnvValue 'OTAKUNEKO_MCP_RESOURCE_URL'
        if (-not $resource -or (Get-UrlLoopbackPort $resource)) { $resource = $plan.MediaUrl }
        $env:OTAKUNEKO_MCP_RESOURCE_URL = $resource
        if (-not (Get-EnvValue 'OTAKUNEKO_MCP_HOST')) { $env:OTAKUNEKO_MCP_HOST = '127.0.0.1' }
        if (-not (Get-EnvValue 'OTAKUNEKO_MCP_CATALOG')) { $env:OTAKUNEKO_MCP_CATALOG = 'business' }
    } else {
        $env:OTAKUNEKO_MCP_INTERNAL_URL = ''
        $env:OTAKUNEKO_MCP_BANGUMI_URL = ''
        $env:OTAKUNEKO_MCP_TMDB_URL = ''
    }

    $startedAt = [DateTime]::UtcNow.ToString('o')
    if ($reused -and $previousState.startedAt) { $startedAt = [string]$previousState.startedAt }
    $backendWindowPid = 0
    $mediaWindowPid = 0
    $bangumiWindowPid = 0
    $tmdbWindowPid = 0
    $frontendWindowPid = 0
    if ($reused) {
        if ($previousState.services.backend.windowPid) { $backendWindowPid = [int]$previousState.services.backend.windowPid }
        if ($previousState.services.mediaMcp.windowPid) { $mediaWindowPid = [int]$previousState.services.mediaMcp.windowPid }
        if ($previousState.services.bangumiMcp.windowPid) { $bangumiWindowPid = [int]$previousState.services.bangumiMcp.windowPid }
        if ($previousState.services.tmdbMcp.windowPid) { $tmdbWindowPid = [int]$previousState.services.tmdbMcp.windowPid }
        if ($previousState.services.frontend.windowPid) { $frontendWindowPid = [int]$previousState.services.frontend.windowPid }
    }

    if ($reused) {
        Write-Info '[3/7] 后端已在运行，跳过启动。'
    } else {
        Write-Info '[3/7] 启动后端（新窗口）...'
        $backendWindowPid = [int](Start-Process -FilePath 'cmd.exe' `
            -ArgumentList '/k', 'title OtakuNeko Backend && set PYTHONPATH=src && uv run --locked python -m otakuneko_backend.http_api' `
            -WorkingDirectory $BackendDir -PassThru).Id
        Write-Host ''
        Write-Info "[等待] 后端健康检查 http://127.0.0.1:$($plan.BackendPort)/healthz ..."
        $backendReady = $false
        for ($i = 0; $i -lt 60; $i++) {
            if (Test-BackendHealth -Port $plan.BackendPort -FrontendPort $plan.FrontendPort) { $backendReady = $true; break }
            Start-Sleep -Seconds 1
        }
        if (-not $backendReady) {
            throw '后端健康检查未通过，请查看 "OtakuNeko Backend" 窗口的错误信息。'
        }
        Write-Ok '后端已就绪。'
    }

    Initialize-LocalOwnerIfNeeded -BackendPort $plan.BackendPort -FrontendPort $plan.FrontendPort

    if ($script:McpEnabled) {
        if ($reused) {
            Write-Info "[4/7] Media MCP 已在监听 127.0.0.1:$($plan.MediaPort)，跳过启动。"
        } else {
            Write-Info '[4/7] 启动 Media MCP（新窗口）...'
            $mediaWindowPid = [int](Start-Process -FilePath 'cmd.exe' `
                -ArgumentList '/k', "title OtakuNeko Media MCP && set OTAKUNEKO_MCP_PORT=$($plan.MediaPort) && set OTAKUNEKO_MCP_RESOURCE_URL=$($plan.MediaUrl) && set OTAKUNEKO_MCP_ISSUER_URL=http://127.0.0.1:$($plan.MediaPort) && set PYTHONPATH=src && uv run --locked python -m otakuneko_backend.mcp.server" `
                -WorkingDirectory $BackendDir -PassThru).Id
            Write-Host ''
            Write-Info "[等待] Media MCP 监听 127.0.0.1:$($plan.MediaPort) ..."
            $mcpReady = $false
            for ($i = 0; $i -lt 60; $i++) {
                if (Test-TcpPort -HostName '127.0.0.1' -Port $plan.MediaPort) { $mcpReady = $true; break }
                Start-Sleep -Seconds 1
            }
            if (-not $mcpReady) {
                throw "Media MCP 未在 127.0.0.1:$($plan.MediaPort) 就绪，请查看 'OtakuNeko Media MCP' 窗口。"
            }
            Write-Ok 'Media MCP 已就绪。'
        }
    } else {
        Write-Warn '[4/7] 未配置 Media MCP 共享密钥，跳过（Agent 不启用媒体 MCP 工具）。'
    }

    if ($script:McpEnabled) {
        if ($reused) {
            Write-Info "[5/7] Bangumi MCP 已在监听 127.0.0.1:$($plan.BangumiPort)，跳过启动。"
        } else {
            Write-Info '[5/7] 启动 Bangumi MCP（新窗口）...'
            $bangumiWindowPid = [int](Start-Process -FilePath 'cmd.exe' `
                -ArgumentList '/k', "title OtakuNeko Bangumi MCP && set OTAKUNEKO_MCP_CATALOG=bangumi && set OTAKUNEKO_MCP_PORT=$($plan.BangumiPort) && set OTAKUNEKO_MCP_RESOURCE_URL=$($plan.BangumiUrl) && set OTAKUNEKO_MCP_ISSUER_URL=http://127.0.0.1:$($plan.BangumiPort) && set PYTHONPATH=src && uv run --locked python -m otakuneko_backend.mcp.server" `
                -WorkingDirectory $BackendDir -PassThru).Id
            Write-Host ''
            Write-Info "[等待] Bangumi MCP 监听 127.0.0.1:$($plan.BangumiPort) ..."
            $bangumiMcpReady = $false
            for ($i = 0; $i -lt 60; $i++) {
                if (Test-TcpPort -HostName '127.0.0.1' -Port $plan.BangumiPort) { $bangumiMcpReady = $true; break }
                Start-Sleep -Seconds 1
            }
            if (-not $bangumiMcpReady) {
                throw "Bangumi MCP 未在 127.0.0.1:$($plan.BangumiPort) 就绪，请查看 'OtakuNeko Bangumi MCP' 窗口。"
            }
            Write-Ok 'Bangumi MCP 已就绪。'
        }
    } else {
        Write-Warn '[5/7] 未配置 MCP 共享密钥，跳过 Bangumi MCP（Agent 不启用 Bangumi 工具）。'
    }

    if ($script:McpEnabled -and -not [string]::IsNullOrWhiteSpace($plan.TmdbUrl)) {
        if ($reused) {
            Write-Info "[6/7] TMDB MCP is already listening on 127.0.0.1:$($plan.TmdbPort), skipping."
        } else {
            Write-Info '[6/7] Starting TMDB MCP (new window)...'
            $tmdbWindowPid = [int](Start-Process -FilePath 'cmd.exe' `
                -ArgumentList '/k', "title OtakuNeko TMDB MCP && set OTAKUNEKO_MCP_CATALOG=tmdb && set OTAKUNEKO_MCP_PORT=$($plan.TmdbPort) && set OTAKUNEKO_MCP_RESOURCE_URL=$($plan.TmdbUrl) && set OTAKUNEKO_MCP_ISSUER_URL=http://127.0.0.1:$($plan.TmdbPort) && set PYTHONPATH=src && uv run --locked python -m otakuneko_backend.mcp.server" `
                -WorkingDirectory $BackendDir -PassThru).Id
            Write-Host ''
            Write-Info "[wait] TMDB MCP listening on 127.0.0.1:$($plan.TmdbPort) ..."
            $tmdbMcpReady = $false
            for ($i = 0; $i -lt 60; $i++) {
                if (Test-TcpPort -HostName '127.0.0.1' -Port $plan.TmdbPort) { $tmdbMcpReady = $true; break }
                Start-Sleep -Seconds 1
            }
            if (-not $tmdbMcpReady) {
                throw "TMDB MCP did not become ready on 127.0.0.1:$($plan.TmdbPort); see the 'OtakuNeko TMDB MCP' window."
            }
            Write-Ok 'TMDB MCP is ready.'
        }
    } else {
        Write-Warn '[6/7] MCP is disabled or OTAKUNEKO_MCP_TMDB_URL is not configured; skipping TMDB MCP (Agent cannot use TMDB tools).'
    }
    if ($reused) {
        Write-Info '[7/7] 前端已在运行，跳过启动。'
    } else {
        Write-Info '[7/7] 启动前端（新窗口）...'
        $frontendWindowPid = [int](Start-Process -FilePath 'cmd.exe' `
            -ArgumentList '/k', "title OtakuNeko Frontend && pnpm dev --hostname 127.0.0.1 --port $($plan.FrontendPort)" `
            -WorkingDirectory $FrontendDir -PassThru).Id
        Write-Host ''
        Write-Info '[等待] 前端 HTTPS 编译就绪（首次启动可能需要几十秒）...'
        $frontendReady = $false
        for ($i = 0; $i -lt 180; $i++) {
            if (Test-FrontendHealth -Port $plan.FrontendPort) { $frontendReady = $true; break }
            Start-Sleep -Seconds 1
        }
        if (-not $frontendReady) {
            throw '前端 HTTPS 检查未通过，请查看 "OtakuNeko Frontend" 窗口，并确认证书受信任且访问地址使用 localhost。'
        }
        Write-Ok '前端已就绪。'
    }

    $mediaPort = 0
    $bangumiPort = 0
    $tmdbPort = 0
    $mediaListeningPid = 0
    $bangumiListeningPid = 0
    $tmdbListeningPid = 0
    if ($script:McpEnabled) {
        $mediaPort = [int]$plan.MediaPort
        $bangumiPort = [int]$plan.BangumiPort
        $tmdbPort = [int]$plan.TmdbPort
        $mediaListeningPid = [int](Get-ListeningPid $plan.MediaPort)
        $bangumiListeningPid = [int](Get-ListeningPid $plan.BangumiPort)
        $tmdbListeningPid = [int](Get-ListeningPid $plan.TmdbPort)
    }
    $state = [pscustomobject]@{
        launcherVersion = $script:LauncherVersion
        configHash = [string]$plan.ConfigHash
        startedAt = $startedAt
        updatedAt = [DateTime]::UtcNow.ToString('o')
        plan = New-LocalStatePlan $plan
        services = [pscustomobject]@{
            backend = [pscustomobject]@{
                port = [int]$plan.BackendPort
                windowPid = $backendWindowPid
                listeningPid = [int](Get-ListeningPid $plan.BackendPort)
            }
            mediaMcp = [pscustomobject]@{ port = $mediaPort; windowPid = $mediaWindowPid; listeningPid = $mediaListeningPid }
            bangumiMcp = [pscustomobject]@{ port = $bangumiPort; windowPid = $bangumiWindowPid; listeningPid = $bangumiListeningPid }
            tmdbMcp = [pscustomobject]@{ port = $tmdbPort; windowPid = $tmdbWindowPid; listeningPid = $tmdbListeningPid }
            frontend = [pscustomobject]@{
                port = [int]$plan.FrontendPort
                windowPid = $frontendWindowPid
                listeningPid = [int](Get-ListeningPid $plan.FrontendPort)
            }
        }
    }
    Save-LocalInstanceState $state

    Write-Ok '正在打开浏览器...'
    Open-Browser -Port $plan.FrontendPort

    Write-Section '启动完成'
    Write-Host "  前端: https://localhost:$($plan.FrontendPort)  （必须用 localhost）"
    Write-Host "  后端: http://127.0.0.1:$($plan.BackendPort)/healthz"
    if ($script:McpEnabled) {
        Write-Host "  Media MCP: $($plan.MediaUrl) （内部 HMAC 认证，Agent 已挂载六只读媒体工具）"
        if (-not [string]::IsNullOrWhiteSpace($plan.TmdbUrl)) {
            Write-Host "  TMDB MCP: $($plan.TmdbUrl) (internal HMAC; Agent read-only TMDB data)"
        }
        Write-Host "  Bangumi MCP: $($plan.BangumiUrl) （内部 HMAC 认证，Agent 可查询 Bangumi 公开数据与评论）"
    }
    Write-Host '  停止: start_all.bat stop（裸机实例和 Compose 服务都会停止）'
    Write-Host '  强制重启: start_all.bat restart'
    Write-Host '  首次使用：在登录窗口初始化本地账户，显示名 + .env.local 中的'
    Write-Host '  OTAKUNEKO_LOCAL_SETUP_SECRET；然后在设置页输入模型 API Key'
    Write-Host '  （Key 只保存在当前页面内存，刷新后需重输）。'
}

function Get-CloudPreviewProject {
    # 主工作树沿用原有数据卷。链接工作树各自生成数据库密码，不能共用同一个 Compose 项目。
    $project = 'otakuneko-cloud-preview'
    if (-not (Test-Path -LiteralPath (Join-Path $Root '.git') -PathType Leaf)) { return $project }
    $pathBytes = [Text.Encoding]::UTF8.GetBytes([IO.Path]::GetFullPath($Root).ToLowerInvariant())
    $sha = [Security.Cryptography.SHA256]::Create()
    try { $digest = $sha.ComputeHash($pathBytes) } finally { $sha.Dispose() }
    $suffix = [BitConverter]::ToString($digest, 0, 6).Replace('-', '').ToLowerInvariant()
    return "$project-$suffix"
}

function Ensure-CloudLocalEnv {
    $envPath = Join-Path $Root '.env.cloud-local'
    if (Test-Path -LiteralPath $envPath) { return }
    Write-Host ''
    Write-Info '首次运行 cloud-preview：生成 .env.cloud-local（随机密钥 + 占位体验档）...'
    $pgPass = Get-RandomHex -ByteCount 24
    $trialJson = '{"deepseek_chat":{"display_name":"Managed Trial","model_name":"deepseek-flash","reasoning_policy":"high","endpoint":"https://api.deepseek.com/chat/completions","cache_hit_micro_per_1m":100000,"cache_miss_micro_per_1m":1000000,"output_micro_per_1m":2000000,"max_output_tokens":8192}}'
    $lines = @(
        '# OtakuNeko Cloud preview local environment (generated by start_all.ps1).'
        '# Local-only Cloud policy preview: loopback HTTPS, compose project'
        '# otakuneko-cloud-preview with isolated named volumes. Never commit this file'
        '# and never reuse its random values for production (.env.cloud).'
        'OTAKUNEKO_CLOUD_PREVIEW=true'
        'OTAKUNEKO_BACKEND_IMAGE=otakuneko-cloud-preview-backend:local'
        'OTAKUNEKO_FRONTEND_IMAGE=otakuneko-cloud-preview-frontend:local'
        ''
        '# Loopback-only listeners and mkcert files mounted by compose.cloud-preview.yml.'
        'OTAKUNEKO_PREVIEW_HTTP_BIND=127.0.0.1'
        'OTAKUNEKO_PREVIEW_HTTP_PORT=8080'
        'OTAKUNEKO_PREVIEW_HTTPS_BIND=127.0.0.1'
        'OTAKUNEKO_PREVIEW_HTTPS_PORT=8443'
        'OTAKUNEKO_FRONTEND_TLS_CERTFILE=./.local/tls/localhost.pem'
        'OTAKUNEKO_FRONTEND_TLS_KEYFILE=./.local/tls/localhost-key.pem'
        'OTAKUNEKO_PUBLIC_ORIGIN=https://localhost:8443'
        ''
        '# Cloud preview policy: registration open, local passwordless login disabled.'
        'OTAKUNEKO_ALLOW_REMOTE_REGISTRATION=true'
        'OTAKUNEKO_ALLOW_INTERNAL_MCP_HTTP=false'
        ''
        '# PostgreSQL inside the isolated preview compose project (no host port).'
        'OTAKUNEKO_POSTGRES_USER=otakuneko'
        'OTAKUNEKO_POSTGRES_DB=otakuneko'
        ('OTAKUNEKO_POSTGRES_PASSWORD=' + $pgPass)
        ('OTAKUNEKO_POSTGRES_DSN=postgresql://otakuneko:' + $pgPass + '@postgres:5432/otakuneko')
        ''
        '# Externally generated random secrets (never generated inside containers).'
        ('OTAKUNEKO_HTTP_CURSOR_SECRET=' + (Get-RandomHex))
        ('OTAKUNEKO_REVERSE_PROXY_SECRET=' + (Get-RandomHex))
        ('OTAKUNEKO_MCP_INTERNAL_SECRET=' + (Get-RandomHex))
        ('OTAKUNEKO_INVITE_TOKEN_SECRET=' + (Get-RandomHex))
        ('OTAKUNEKO_ACCOUNT_CREDENTIAL_KEY=' + (Get-RandomUrlSafeKey))
        ('OTAKUNEKO_WEB_RETRIEVAL_KEY=' + (Get-RandomUrlSafeKey))
        ('OTAKUNEKO_SOURCE_CREDENTIAL_KEY=' + (Get-RandomUrlSafeKey))
        ''
        '# Managed trial placeholder: fake upstream key + valid profile JSON. The'
        '# upstream endpoint is never called by start_all; only a real key would work.'
        ('OTAKUNEKO_TRIAL_MODEL_API_KEY=sk-otakuneko-preview-placeholder-' + (Get-RandomHex -ByteCount 16))
        ("OTAKUNEKO_TRIAL_PROFILES_JSON='" + $trialJson + "'")
        ''
        '# Internal MCP sidecars on the private compose network.'
        'OTAKUNEKO_MCP_INTERNAL_URL=http://127.0.0.1:8001/mcp'
        'OTAKUNEKO_MCP_BANGUMI_URL=http://127.0.0.1:8002/mcp'
        'OTAKUNEKO_MCP_PERSONAL_URL=http://127.0.0.1:8004/mcp'
        'OTAKUNEKO_MCP_TMDB_URL=http://127.0.0.1:8003/mcp'
        ''
        '# Local preview features.'
        'OTAKUNEKO_TMDB_READ_ALLOWED=true'
        'OTAKUNEKO_TMDB_AGENT_ALLOWED=true'
        '# 可选：provider（TMDB/Bangumi）出站代理，仅本部署配置显式传入 backend；留空直连。'
        'OTAKUNEKO_PROVIDER_PROXY='
        '# 云端预览的 TMDB 凭据仅由每个账号在 TMDB 工具内自行保存（BYOK）；'
        '# 部署级 OTAKUNEKO_TMDB_READ_ACCESS_TOKEN 在 server_multi_user 下不生效，不在此生成。'
        'OTAKUNEKO_PREVIEW_BANGUMI_ENABLED=true'
        'OTAKUNEKO_PREVIEW_WEB_RETRIEVAL_ALLOWED=true'
        'OTAKUNEKO_PREVIEW_TRIAL_ENABLED=true'
        'OTAKUNEKO_BANGUMI_CLIENT_ID='
        'OTAKUNEKO_BANGUMI_CLIENT_SECRET='
        'OTAKUNEKO_BANGUMI_REDIRECT_URI='
    )
    $tmp = $envPath + '.tmp.' + $PID
    try {
        Set-Content -LiteralPath $tmp -Value $lines -Encoding Ascii
        Move-Item -LiteralPath $tmp -Destination $envPath -Force
    } finally {
        if (Test-Path -LiteralPath $tmp) { Remove-Item -LiteralPath $tmp -Force -ErrorAction SilentlyContinue }
    }
    Write-Info '已创建 .env.cloud-local（仅用于本机 cloud-preview，请勿提交）。'
}

function Assert-CloudPreviewSettings {
    foreach ($name in @(
        'OTAKUNEKO_POSTGRES_PASSWORD', 'OTAKUNEKO_POSTGRES_DSN', 'OTAKUNEKO_HTTP_CURSOR_SECRET',
        'OTAKUNEKO_REVERSE_PROXY_SECRET', 'OTAKUNEKO_MCP_INTERNAL_SECRET', 'OTAKUNEKO_ACCOUNT_CREDENTIAL_KEY',
        'OTAKUNEKO_WEB_RETRIEVAL_KEY', 'OTAKUNEKO_SOURCE_CREDENTIAL_KEY', 'OTAKUNEKO_INVITE_TOKEN_SECRET',
        'OTAKUNEKO_TRIAL_MODEL_API_KEY', 'OTAKUNEKO_TRIAL_PROFILES_JSON')) {
        if ([string]::IsNullOrWhiteSpace((Get-EnvValue $name))) {
            throw ".env.cloud-local 缺少 $name。可删除该文件让 start_all 重新生成（本地预览密钥会更换）。"
        }
    }
    if ((Get-EnvValue 'OTAKUNEKO_CLOUD_PREVIEW') -ne 'true') {
        throw '.env.cloud-local 必须设置 OTAKUNEKO_CLOUD_PREVIEW=true。'
    }
    foreach ($name in @('OTAKUNEKO_PREVIEW_HTTP_BIND', 'OTAKUNEKO_PREVIEW_HTTPS_BIND')) {
        $bind = Get-EnvValue $name
        if (@('127.0.0.1', 'localhost', '::1') -notcontains $bind) {
            throw "cloud-preview 仅允许 loopback 绑定（$name=$bind）；请改回 127.0.0.1。"
        }
    }
    $httpPort = 0
    $httpsPort = 0
    if (-not [int]::TryParse((Get-EnvValue 'OTAKUNEKO_PREVIEW_HTTP_PORT'), [ref]$httpPort) -or $httpPort -lt 1 -or $httpPort -gt 65535) {
        throw 'OTAKUNEKO_PREVIEW_HTTP_PORT 必须是 1-65535 的端口。'
    }
    if (-not [int]::TryParse((Get-EnvValue 'OTAKUNEKO_PREVIEW_HTTPS_PORT'), [ref]$httpsPort) -or $httpsPort -lt 1 -or $httpsPort -gt 65535) {
        throw 'OTAKUNEKO_PREVIEW_HTTPS_PORT 必须是 1-65535 的端口。'
    }
    if ($httpPort -eq $httpsPort) {
        throw 'cloud-preview 的 HTTP 与 HTTPS 端口不能相同。'
    }
    $origin = Get-EnvValue 'OTAKUNEKO_PUBLIC_ORIGIN'
    if ($origin -notmatch '^https://localhost(:[0-9]+)?/?$') {
        throw 'cloud-preview 要求 OTAKUNEKO_PUBLIC_ORIGIN 为 https://localhost:<HTTPS 端口>。'
    }
    try {
        $parsed = (Get-EnvValue 'OTAKUNEKO_TRIAL_PROFILES_JSON') | ConvertFrom-Json -ErrorAction Stop
    } catch {
        throw 'OTAKUNEKO_TRIAL_PROFILES_JSON 不是合法的体验档 JSON 对象。'
    }
    if ($null -eq $parsed -or $null -eq $parsed.deepseek_chat) {
        throw 'OTAKUNEKO_TRIAL_PROFILES_JSON 必须包含 deepseek_chat 占位体验档。'
    }
    $script:CloudPreviewHttpPort = $httpPort
    $script:CloudPreviewHttpsPort = $httpsPort
}

function Start-CloudPreview([string]$Action) {
    Ensure-CloudLocalEnv
    Import-CloudLocalEnv
    Assert-CloudPreviewSettings
    Ensure-Tls

    $httpsPort = [int]$env:OTAKUNEKO_PREVIEW_HTTPS_PORT
    $httpPort = [int]$env:OTAKUNEKO_PREVIEW_HTTP_PORT
    $url = "https://localhost:$httpsPort"

    if (-not (Test-Path -LiteralPath (Join-Path $Root 'compose.cloud.yml')) -or -not (Test-Path -LiteralPath (Join-Path $Root 'compose.cloud-preview.yml'))) {
        throw '缺少 compose.cloud.yml 或 compose.cloud-preview.yml。'
    }
    if (-not (Get-Command docker -ErrorAction SilentlyContinue)) {
        throw '未找到 docker。请安装并启动 Docker Desktop: https://www.docker.com/products/docker-desktop/'
    }
    if (-not (Test-DockerCommand @('info'))) {
        throw 'Docker Engine 未运行。请启动 Docker Desktop，等待其就绪后重试。'
    }
    if (-not (Test-DockerCommand @('compose', 'version'))) {
        throw '需要 Docker Compose v2（docker compose 子命令）。'
    }
    Write-Host ''
    $project = Get-CloudPreviewProject
    Write-Info "本地预览项目: $project（按工作树隔离数据卷）"
    $compose = @('compose', '-p', $project, '--env-file', '.env.cloud-local',
        '-f', 'compose.cloud.yml', '-f', 'compose.cloud-preview.yml')
    $dev = $Action -eq 'cloud-dev'
    if ($dev) {
        $compose += @('-f', 'compose.cloud-dev.yml')
    }
    & docker @compose config --quiet
    if ($LASTEXITCODE -ne 0) { throw '预览配置无效，开发模式需要 Docker Compose 2.32 或更新版本。' }

    $build = @('backend','frontend')
    $targets = @()
    if ($Action -in @('cloud-frontend','cloud-backend')) {
        $running = @(& docker @compose ps --status running --services)
        if ($LASTEXITCODE -ne 0) { throw '无法确认预览状态。' }
        $devContainer = & docker ps -aq --filter "label=com.docker.compose.project=$project" --filter 'label=otakuneko.preview.dev=true'
        if ($LASTEXITCODE -ne 0 -or $devContainer -or $running -notcontains 'nginx' -or $running -notcontains 'backend' -or $running -notcontains 'frontend') {
            throw '单独更新需要运行中的普通预览。请先退出开发监听并执行 start_all.bat cloud-update。'
        }
        if ($Action -eq 'cloud-frontend') {
            $build = @('frontend')
            $targets = @('--no-deps','frontend')
        } else {
            $build = @('backend')
            $targets = @('--no-deps','backend','mcp-media','mcp-bangumi','mcp-tmdb','mcp-personal')
        }
    }
    Write-Info "[1/3] 增量构建 $build（保留运行中的预览）..."
    & docker @compose build @build
    if ($LASTEXITCODE -ne 0) { throw '构建失败，未切换预览容器。' }
    & docker @compose up -d --no-build --wait --wait-timeout 180 @targets
    if ($LASTEXITCODE -ne 0) { throw '预览更新失败，请检查 docker compose 服务状态。' }

    Write-Info '[2/3] 等待 Nginx HTTPS 就绪...'
    $ready = $false
    $deadline = [DateTime]::UtcNow.AddSeconds(300)
    while ([DateTime]::UtcNow -lt $deadline) {
        & curl.exe --noproxy '*' --ssl-revoke-best-effort --silent --fail --max-time 5 "$url/readyz" -o NUL
        if ($LASTEXITCODE -eq 0 -and (Test-FrontendHealth -Port $httpsPort)) { $ready = $true; break }
        Start-Sleep -Seconds 1
    }
    if ($ready) {
        Write-Ok 'cloud-preview 服务已就绪。'
        if ($Action -in @('cloud-preview','cloud-dev')) { Open-Browser -Port $httpsPort }
    } else {
        Write-Warn "300 秒内 $url 未就绪。请运行以下命令查看状态和日志："
        Write-Host "  docker $compose ps"
        Write-Host "  docker $compose logs --tail 100 backend frontend nginx"
        throw 'cloud-preview 前端 HTTPS 未就绪，请确认本地证书受信任且容器health正常。'
    }

    Write-Section 'cloud-preview 本地云端联调启动完成'
    Write-Host "  前端: $url  （必须使用 localhost HTTPS，仅回环监听）"
    Write-Host "  入口: HTTP http://localhost:$httpPort -> HTTPS 跳转"
    Write-Host '  模式: server_multi_user（开放注册、关闭本机免密登录、Cloud 限流/并发/配额策略）'
    Write-Host "  数据: 独立项目 $project 的命名卷（不影响 .local、compose.local.yml 或 /srv/otakuneko）"
    Write-Host '  密钥: 全部来自 .env.cloud-local（首次运行已生成随机值；体验模型为占位配置）'
    Write-Host "  日志: docker $compose logs -f --tail 100"
    Write-Host '  停止: start_all.bat stop（保留独立数据卷）'
    if ($dev) {
        Write-Info '后端重启时请求可能短暂返回 502/503。修改依赖或构建配置后请重新运行 cloud-dev。'
        Write-Info '监听前端 src/public 和后端 src。Ctrl+C 退出监听，再运行 cloud-update 返回普通预览。'
        & docker @compose watch --no-up --prune=false
        if ($LASTEXITCODE -ne 0) { throw '开发监听已停止。' }
    }
}

function Start-Docker {
    Invoke-Preflight

    # Docker 模式只向宿主机发布前端端口（后端在 Compose 私有网络内）。
    $frontendPort = [int]$env:OTAKUNEKO_FRONTEND_PORT
    Write-Host ''
    Write-Info '[0/3] 检查前端端口占用...'
    if (Test-FrontendHealth) {
        Write-Warn "检测到 https://localhost:$frontendPort 已有实例在运行（已启动的容器或裸机模式），跳过 Compose 启动。"
        Write-Warn '如需 Docker 模式，请先停止该实例：容器用 start_all.bat stop，裸机模式在对应窗口按 Ctrl+C。'
        Open-Browser -Port $frontendPort
        return
    }
    if (Test-TcpPort -HostName '127.0.0.1' -Port $frontendPort) {
        Write-PortOwner $frontendPort
        throw "端口 $frontendPort 已被其他程序占用。请关闭占用进程，或在 .env.local 修改 OTAKUNEKO_FRONTEND_PORT 后重试。"
    }
    Write-Info "端口 $frontendPort 空闲。"

    if (-not (Get-Command docker -ErrorAction SilentlyContinue)) {
        throw '未找到 docker。请安装并启动 Docker Desktop: https://www.docker.com/products/docker-desktop/'
    }
    if (-not (Test-DockerCommand @('info'))) {
        throw 'Docker Engine 未运行。请启动 Docker Desktop，等待其就绪后重试。'
    }
    if (-not (Test-DockerCommand @('compose', 'version'))) {
        throw '需要 Docker Compose v2（docker compose 子命令）。'
    }

    Write-Host ''
    Write-Info '[1/3] 构建并启动容器（首次构建可能需要几分钟）...'
    & docker compose --env-file '.env.local' -f 'compose.local.yml' up -d --build
    if ($LASTEXITCODE -ne 0) {
        Write-Host '  可运行以下命令查看原因:'
        Write-Host '    docker compose --env-file .env.local -f compose.local.yml ps'
        Write-Host '    docker compose --env-file .env.local -f compose.local.yml logs --tail 100 backend frontend'
        throw 'Compose 启动失败。'
    }

    Write-Info '[2/3] 等待前端 HTTPS 就绪...'
    $ready = $false
    for ($i = 0; $i -lt 180; $i++) {
        if (Test-FrontendHealth -Port $frontendPort) { $ready = $true; break }
        Start-Sleep -Seconds 1
    }
    if ($ready) {
        Write-Ok '服务已就绪，正在打开浏览器...'
        Open-Browser -Port $frontendPort
    } else {
        Write-Warn '前端 HTTPS 检查未通过。请运行以下命令查看状态和日志：'
        Write-Host '  docker compose --env-file .env.local -f compose.local.yml ps'
        Write-Host '  docker compose --env-file .env.local -f compose.local.yml logs --tail 100 backend frontend'
        throw 'Docker Compose 前端未就绪，请确认本地证书受信任。'
    }

    Write-Section 'Docker Compose 启动完成'
    Write-Host "  前端: https://localhost:$($env:OTAKUNEKO_FRONTEND_PORT)  （必须用 localhost）"
    Write-Host '  数据: 命名卷 otakuneko-local_business-data（down 不删除）'
    Write-Host '  查看日志: docker compose --env-file .env.local -f compose.local.yml logs -f --tail 100'
    Write-Host '  停止服务: start_all.bat stop'
}

function Stop-Services {
    # 同时停止本启动器管理的裸机实例、本地 Docker Compose 与 cloud-preview；其他程序/手动进程不受影响。
    $envPath = Join-Path $Root '.env.local'
    if (Test-Path -LiteralPath $envPath) {
        Import-EnvSettings
        $basePlan = Get-BasePortPlan
        $stoppedLocal = Stop-LocalProjectInstances -Ports @($basePlan.BackendPort, $basePlan.MediaPort, $basePlan.BangumiPort, $basePlan.TmdbPort, $basePlan.FrontendPort)
    } else {
        $stoppedLocal = Stop-LocalProjectInstances
    }
    if ($stoppedLocal -gt 0) {
        Write-Ok "已停止 $stoppedLocal 个裸机模式实例。"
    } else {
        Write-Info '未发现本启动器管理的裸机模式实例（其他程序或手动启动的进程不会被结束）。'
    }

    $dockerReady = $false
    if ((Get-Command docker -ErrorAction SilentlyContinue) -and (Test-DockerCommand @('info'))) { $dockerReady = $true }

    if (-not (Test-Path -LiteralPath $envPath)) {
        Write-Warn '未找到 .env.local，跳过本地 Docker Compose 停止。'
    } elseif (-not $dockerReady) {
        Write-Warn 'Docker 未运行，无需停止本地 Docker Compose 服务。'
    } else {
        & docker compose --env-file '.env.local' -f 'compose.local.yml' down
        if ($LASTEXITCODE -ne 0) { throw '停止本地 Docker Compose 服务失败，请检查上方输出。' }
        Write-Ok 'Docker Compose 本地服务已停止（数据卷 otakuneko-local_business-data 保留，可再次启动）。'
    }

    $previewEnvPath = Join-Path $Root '.env.cloud-local'
    if (-not (Test-Path -LiteralPath $previewEnvPath)) {
        Write-Info '未找到 .env.cloud-local，无需停止 cloud-preview 服务。'
        return
    }
    if (-not $dockerReady) {
        Write-Warn 'Docker 未运行，无需停止 cloud-preview 服务。'
        return
    }
    if (-not (Test-Path -LiteralPath (Join-Path $Root 'compose.cloud.yml')) -or -not (Test-Path -LiteralPath (Join-Path $Root 'compose.cloud-preview.yml'))) {
        throw '缺少 compose.cloud.yml 或 compose.cloud-preview.yml，无法停止 cloud-preview。'
    }
    $project = Get-CloudPreviewProject
    & docker compose -p $project --env-file '.env.cloud-local' -f 'compose.cloud.yml' -f 'compose.cloud-preview.yml' down
    if ($LASTEXITCODE -ne 0) { throw '停止 cloud-preview 服务失败，请检查上方输出。' }
    Write-Ok "cloud-preview 服务已停止（独立数据卷 ${project}_* 保留，可再次启动）。"
}

function Show-ToolStatus([string]$Name) {
    if (Get-Command $Name -ErrorAction SilentlyContinue) {
        Write-Host "  [OK]   $Name"
    } else {
        Write-Host "  [缺失] $Name"
    }
}

function Invoke-Check {
    Write-Host ''
    Write-Info '[检查] 仅做环境预检，不会启动服务。'
    Ensure-EnvFile
    Import-EnvSettings

    Write-Host ''
    Write-Host '  --- 工具 ---'
    foreach ($tool in @('uv', 'node', 'pnpm', 'mkcert', 'curl.exe', 'docker')) {
        Show-ToolStatus $tool
    }

    Write-Host ''
    Write-Host '  --- 配置 (.env.local) ---'
    foreach ($name in @('OTAKUNEKO_LOCAL_SETUP_SECRET', 'OTAKUNEKO_HTTP_CURSOR_SECRET', 'OTAKUNEKO_FRONTEND_PROXY_SECRET')) {
        if (Get-EnvValue $name) { Write-Host "  [OK]   $name" } else { Write-Host "  [缺失] $name" }
    }
    foreach ($name in @('OTAKUNEKO_MCP_INTERNAL_SECRET', 'OTAKUNEKO_MCP_INTERNAL_URL')) {
        if (Get-EnvValue $name) { Write-Host "  [OK]   $name（Media MCP 启用）" } else { Write-Host "  [缺失] $name（Agent 媒体 MCP 工具不启用）" }
    }
    Write-Host '  [提示] 聊天模型与 API Key 在网页「API管理」中配置，保存在当前浏览器'

    Write-Host ''
    Write-Host '  --- 文件 ---'
    $cert = Resolve-LocalPath (Get-EnvValue 'OTAKUNEKO_FRONTEND_TLS_CERTFILE')
    $key = Resolve-LocalPath (Get-EnvValue 'OTAKUNEKO_FRONTEND_TLS_KEYFILE')
    if (Test-Path -LiteralPath $cert) { Write-Host "  [OK]   TLS 证书: $cert" } else { Write-Host '  [缺失] TLS 证书（裸机/Docker 都将自动尝试用 mkcert 生成）' }
    if (Test-Path -LiteralPath $key) { Write-Host '  [OK]   TLS 私钥' } else { Write-Host '  [缺失] TLS 私钥' }
    if (Test-Path -LiteralPath (Join-Path $BackendDir '.venv/Scripts/python.exe')) {
        Write-Host '  [OK]   后端虚拟环境 backend\.venv'
    } else {
        Write-Host '  [提示] 后端虚拟环境不存在，裸机启动时会自动 uv sync'
    }
    if (Test-Path -LiteralPath (Join-Path $FrontendDir 'node_modules')) {
        Write-Host '  [OK]   前端依赖 node_modules'
    } else {
        Write-Host '  [提示] 前端依赖未安装，裸机启动时会自动 pnpm install'
    }

    Write-Host ''
    Write-Host '  --- 端口 ---'
    $basePlan = Get-BasePortPlan
    $mcpEnabled = -not [string]::IsNullOrWhiteSpace((Get-EnvValue 'OTAKUNEKO_MCP_INTERNAL_SECRET'))
    $portRows = @(
        [pscustomobject]@{ Name = '后端'; Port = [int]$basePlan.BackendPort; Enabled = $true },
        [pscustomobject]@{ Name = 'Media MCP'; Port = [int]$basePlan.MediaPort; Enabled = $mcpEnabled },
        [pscustomobject]@{ Name = 'Bangumi MCP'; Port = [int]$basePlan.BangumiPort; Enabled = $mcpEnabled },
        [pscustomobject]@{ Name = '前端'; Port = [int]$basePlan.FrontendPort; Enabled = $true }
    )
    foreach ($row in $portRows) {
        if (-not $row.Enabled) {
            Write-Host "  [跳过] $($row.Name) $($row.Port)（未配置 OTAKUNEKO_MCP_INTERNAL_SECRET）"
            continue
        }
        if (Test-TcpPort -HostName '127.0.0.1' -Port $row.Port) {
            Write-Host "  [占用] $($row.Name) $($row.Port)"
            Write-PortOwner $row.Port
        } else {
            Write-Host "  [空闲] $($row.Name) $($row.Port)"
        }
    }

    Write-Host ''
    Write-Host '  --- 本地实例（裸机模式） ---'
    $state = Read-LocalInstanceState
    if (-not $state -or -not $state.plan) {
        Write-Host '  [提示] 未找到本启动器记录的裸机实例'
    } else {
        Write-Host "  上次启动: $($state.startedAt)"
        $statePlan = Get-PlanFromState $state
        Write-Host "  后端 $($statePlan.BackendPort) / Media MCP $($statePlan.MediaPort) / Bangumi MCP $($statePlan.BangumiPort) / 前端 $($statePlan.FrontendPort)"
        if (Test-LocalInstanceReusable -State $state -McpEnabled $mcpEnabled) {
            Write-Host '  [复用] 实例与当前配置一致且健康，下次 local 启动会直接复用'
        } else {
            Write-Host '  [重建] 实例配置已变化或服务不健康，下次 local 启动会停止并重启本启动器实例'
        }
    }
    Write-Host '  [提示] 裸机模式端口来自 .env.local；被本启动器旧实例占用时自动清理，被其他程序占用时自动顺延备用端口'
    Write-Host '  [提示] 停止裸机实例: start_all.bat stop；强制重启: start_all.bat restart'

    Write-Host ''
    Write-Host '  --- Docker ---'
    $dockerRunning = $false
    if (Get-Command docker -ErrorAction SilentlyContinue) {
        $dockerRunning = Test-DockerCommand @('info')
    }
    if ($dockerRunning) { Write-Host '  [OK]   Docker Engine 运行中' } else { Write-Host '  [提示] Docker Engine 未运行（仅影响 Docker 模式）' }

    Write-Host ''
    Write-Host '  --- Cloud 本地联调 (cloud-preview) ---'
    $cloudLocalPath = Join-Path $Root '.env.cloud-local'
    if (Test-Path -LiteralPath $cloudLocalPath) {
        Write-Host "  [OK]   .env.cloud-local 已生成（独立项目 $(Get-CloudPreviewProject)，独立数据卷）"
        Write-Host '  [提示] 默认回环入口: https://localhost:8443 / http://localhost:8080'
        Write-Host '  [提示] 启动或重建: start_all.bat cloud-preview；停止: start_all.bat stop（保留数据卷）'
    } else {
        Write-Host '  [提示] 尚未生成 .env.cloud-local；首次运行 start_all.bat cloud-preview 时生成随机密钥与占位体验档'
    }
}

function Show-Usage {
    Write-Host '用法: start_all.bat [local|docker|cloud-preview|cloud-update|cloud-frontend|cloud-backend|cloud-dev|restart|stop|check]'
    Write-Host ''
    Write-Host '  local          裸机启动：后端/MCP/前端各开一个窗口；自动复用本启动器上次启动的实例'
    Write-Host '  docker         Docker Compose 启动（compose.local.yml；只占用前端端口，后端在容器内网）'
    Write-Host '  cloud-preview  本地云端联调：独立 PG 卷 + server_multi_user + Cloud 策略 + localhost HTTPS'
    Write-Host '                 （默认 https://localhost:8443 / http://localhost:8080；首次生成 .env.cloud-local 与 mkcert 证书）'
    Write-Host '  cloud-update   增量构建并切换到普通预览，不打开新窗口'
    Write-Host '  cloud-frontend 仅构建并更新普通预览的前端'
    Write-Host '  cloud-backend  仅构建并更新普通预览的后端和四个 MCP 服务'
    Write-Host '  cloud-dev      前端热更新，后端保存后自动重启，需保持监听窗口运行'
    Write-Host '  restart        强制重启本启动器启动的裸机实例（改了配置或代码需要重新加载时使用）'
    Write-Host '  stop           停止本启动器启动的裸机实例、本地 Docker Compose 与 cloud-preview 服务（保留各自数据卷）'
    Write-Host '  check          只检查本机环境、端口占用、本地实例与 cloud-preview 配置状态，不启动服务'
    Write-Host ''
    Write-Host '  端口冲突时：本启动器实例会被自动停止；其他程序占用时自动顺延到附近空闲端口。'
    Write-Host '  cloud-preview 仅允许回环地址；可通过 .env.cloud-local 中 OTAKUNEKO_PREVIEW_*_PORT 调整端口。'
    Write-Host '  不带参数双击运行会显示菜单；start_all.bat cloud-preview 直接启动本地云端联调。'
}

function Show-Menu {
    $script:Interactive = $true
    Write-Section 'OtakuNeko 本地启动器（裸机 / Docker / cloud-preview 本地云端联调）'
    Write-Host '  1. 裸机启动（Windows 本机进程，推荐）'
    Write-Host '  2. Docker Compose 启动（HTTPS）'
    Write-Host '  3. 本地云端联调 cloud-preview（独立 PG 卷 + Cloud 策略 + localhost HTTPS）'
    Write-Host '  4. 强制重启裸机实例'
    Write-Host '  5. 停止服务（裸机实例 + Docker 本地 + cloud-preview，保留数据卷）'
    Write-Host '  6. 环境检查（不启动服务）'
    Write-Host '  7. 退出'
    Write-Host '  8. cloud-update    增量构建，返回普通预览'
    Write-Host '  9. cloud-frontend  仅更新预览前端'
    Write-Host ' 10. cloud-backend   更新预览后端和 MCP'
    Write-Host ' 11. cloud-dev       本地云端热更新'
    Write-Host ('=' * 60)
    while ($true) {
        $choice = Read-Host '请选择 [1-11]'
        switch (($choice + '').Trim()) {
            '1' { $script:Mode = 'local'; return }
            '2' { $script:Mode = 'docker'; return }
            '3' { $script:Mode = 'cloud-preview'; return }
            '4' { $script:Mode = 'restart'; return }
            '5' { $script:Mode = 'stop'; return }
            '6' { $script:Mode = 'check'; return }
            '7' { return 'exit' }
            '8' { $script:Mode = 'cloud-update'; return }
            '9' { $script:Mode = 'cloud-frontend'; return }
            '10' { $script:Mode = 'cloud-backend'; return }
            '11' { $script:Mode = 'cloud-dev'; return }
            default { Write-Host '  请输入 1-11。' }
        }
    }
}

function Main {
    try {
        if (-not $Mode) {
            $menuResult = Show-Menu
            if ($menuResult -eq 'exit' -or -not $script:Mode) { return }
        }
        switch (($Mode + '').Trim().ToLowerInvariant()) {
            'local' { Start-Local }
            'docker' { Start-Docker }
            { $_ -in @('cloud-preview','cloud-update','cloud-frontend','cloud-backend','cloud-dev') } { Start-CloudPreview $_ }
            'restart' {
                $script:ForceRestart = $true
                Start-Local
            }
            'stop' { Stop-Services }
            'check' { Invoke-Check }
            'help' { Show-Usage }
            '--help' { Show-Usage }
            '-h' { Show-Usage }
            default {
                Write-Err "未知模式: $Mode"
                Write-Host ''
                Show-Usage
                exit 1
            }
        }
    } catch {
        Write-Host ''
        Write-Err $_.Exception.Message
        exit 1
    } finally {
        if ($script:Interactive) {
            Write-Host ''
            Read-Host '按 Enter 键关闭此窗口（服务在独立窗口中继续运行）' | Out-Null
        }
    }
}

Main
