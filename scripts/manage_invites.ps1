#Requires -Version 5.1
# OtakuNeko 体验邀请码交互式管理台（Windows PowerShell 5.1）
# 双击仓库根目录的 manage_invites.bat 启动，或在命令行运行：
#   .\manage_invites.bat
#   .\manage_invites.bat -Target production
[CmdletBinding()]
param(
    [ValidateSet('preview', 'production')]
    [string]$Target = 'preview'
)

$ErrorActionPreference = 'Stop'
try {
    & chcp 65001 > $null
    [Console]::OutputEncoding = [System.Text.Encoding]::UTF8
} catch {
    # 控制台编码设置失败不影响运行
}

$Root = Split-Path -Parent (Split-Path -Parent $MyInvocation.MyCommand.Path)
Set-Location -LiteralPath $Root
$script:CurrentTarget = $Target

function Write-Section([string]$Text) {
    Write-Host ''
    Write-Host ('=' * 64)
    Write-Host "  $Text"
    Write-Host ('=' * 64)
}

function Write-Info([string]$Text) { Write-Host "[信息] $Text" }
function Write-Ok([string]$Text) { Write-Host "[OK] $Text" -ForegroundColor Green }
function Write-Warn([string]$Text) { Write-Host "[提示] $Text" -ForegroundColor Yellow }
function Write-Err([string]$Text) { Write-Host "[错误] $Text" -ForegroundColor Red }

function Get-CloudPreviewProject {
    $project = 'otakuneko-cloud-preview'
    if (-not (Test-Path -LiteralPath (Join-Path $Root '.git') -PathType Leaf)) { return $project }
    $pathBytes = [Text.Encoding]::UTF8.GetBytes([IO.Path]::GetFullPath($Root).ToLowerInvariant())
    $sha = [Security.Cryptography.SHA256]::Create()
    try { $digest = $sha.ComputeHash($pathBytes) } finally { $sha.Dispose() }
    $suffix = [BitConverter]::ToString($digest, 0, 6).Replace('-', '').ToLowerInvariant()
    return "$project-$suffix"
}

function Get-TargetContext {
    if ($script:CurrentTarget -eq 'production') {
        return [pscustomobject]@{
            Name        = 'production'
            Label       = '生产环境 (.env.cloud)'
            EnvFile     = '.env.cloud'
            EnvPath     = Join-Path $Root '.env.cloud'
            Project     = $null
            ComposeArgs = @('compose', '--env-file', '.env.cloud', '-f', 'compose.cloud.yml')
        }
    }
    $project = Get-CloudPreviewProject
    $composeArgs = @('compose', '-p', $project, '--env-file', '.env.cloud-local', '-f', 'compose.cloud.yml', '-f', 'compose.cloud-preview.yml')
    $devContainer = ''
    if (Get-Command docker -ErrorAction SilentlyContinue) {
        $devContainer = ((& docker ps -aq --filter "label=com.docker.compose.project=$project" --filter 'label=otakuneko.preview.dev=true' 2>$null) -join '').Trim()
    }
    if (-not [string]::IsNullOrWhiteSpace($devContainer)) {
        $composeArgs += @('-f', 'compose.cloud-dev.yml')
    }
    return [pscustomobject]@{
        Name        = 'preview'
        Label       = "本地云端预览 (.env.cloud-local / $project)"
        EnvFile     = '.env.cloud-local'
        EnvPath     = Join-Path $Root '.env.cloud-local'
        Project     = $project
        ComposeArgs = $composeArgs
    }
}

function Read-EnvValue([string]$EnvPath, [string]$Key) {
    if (-not (Test-Path -LiteralPath $EnvPath)) { return $null }
    foreach ($line in (Get-Content -LiteralPath $EnvPath)) {
        if ([string]::IsNullOrWhiteSpace($line) -or $line.TrimStart().StartsWith('#')) { continue }
        $idx = $line.IndexOf('=')
        if ($idx -lt 1) { continue }
        if ($line.Substring(0, $idx).Trim() -ne $Key) { continue }
        $val = $line.Substring($idx + 1).Trim()
        if ($val.Length -ge 2) {
            $first = $val[0]
            $last = $val[$val.Length - 1]
            if (($first -eq "'" -and $last -eq "'") -or ($first -eq '"' -and $last -eq '"')) {
                $val = $val.Substring(1, $val.Length - 2)
            }
        }
        return $val
    }
    return $null
}

function Set-EnvKeyAtomic([string]$EnvPath, [string]$Key, [string]$FormattedValue) {
    if (-not (Test-Path -LiteralPath $EnvPath)) {
        throw "未找到环境文件 $EnvPath。"
    }
    $lines = [System.IO.File]::ReadAllLines($EnvPath, [System.Text.Encoding]::UTF8)
    $updated = New-Object System.Collections.Generic.List[string]
    $found = $false
    foreach ($line in $lines) {
        if (-not $found -and -not [string]::IsNullOrWhiteSpace($line) -and -not $line.TrimStart().StartsWith('#')) {
            $idx = $line.IndexOf('=')
            if ($idx -ge 1 -and $line.Substring(0, $idx).Trim() -eq $Key) {
                $updated.Add("$Key=$FormattedValue")
                $found = $true
                continue
            }
        }
        $updated.Add($line)
    }
    if (-not $found) {
        $updated.Add("$Key=$FormattedValue")
    }
    $tmp = "$EnvPath.tmp.$PID"
    try {
        [System.IO.File]::WriteAllLines($tmp, $updated, (New-Object System.Text.UTF8Encoding($false)))
        Move-Item -LiteralPath $tmp -Destination $EnvPath -Force
    } finally {
        if (Test-Path -LiteralPath $tmp) {
            Remove-Item -LiteralPath $tmp -Force -ErrorAction SilentlyContinue
        }
    }
}

function Format-MaskedKey([string]$Value) {
    if ([string]::IsNullOrWhiteSpace($Value)) { return '未配置' }
    if ($Value.StartsWith('REPLACE_WITH_')) { return '未替换占位符' }
    if ($Value.StartsWith('sk-otakuneko-preview-placeholder-')) { return '本地占位假 Key（可测兑换，聊天不扣费）' }
    if ($Value.Length -le 8) { return "已配置（长度 $($Value.Length)）" }
    $prefix = $Value.Substring(0, 3)
    $suffix = $Value.Substring($Value.Length - 4)
    return "已配置（${prefix}****${suffix}，长度 $($Value.Length)）"
}

function Format-MicroCny([int64]$Micro) {
    $yuan = [decimal]$Micro / [decimal]1000000
    return ('¥' + $yuan.ToString('0.##'))
}

function Read-SecretPlaintext([string]$Prompt) {
    $secure = Read-Host -Prompt $Prompt -AsSecureString
    $ptr = [Runtime.InteropServices.Marshal]::SecureStringToBSTR($secure)
    try {
        return [Runtime.InteropServices.Marshal]::PtrToStringBSTR($ptr)
    } finally {
        if ($ptr -ne [IntPtr]::Zero) {
            [Runtime.InteropServices.Marshal]::ZeroFreeBSTR($ptr)
        }
    }
}

function Test-BackendRunning($Ctx) {
    if (-not (Get-Command docker -ErrorAction SilentlyContinue)) { return $false }
    if (-not (Test-Path -LiteralPath $Ctx.EnvPath)) { return $false }
    $cid = ((& docker @($Ctx.ComposeArgs) ps -q backend 2>$null) -join '').Trim()
    return (-not [string]::IsNullOrWhiteSpace($cid))
}

function Invoke-TrialAdminJson($Ctx, [string[]]$AdminArgs) {
    $composeArgs = $Ctx.ComposeArgs
    $raw = (& docker @composeArgs exec -T backend otakuneko-trial-admin @AdminArgs)
    if ($LASTEXITCODE -ne 0) {
        throw "执行 otakuneko-trial-admin $($AdminArgs[0]) 失败（退出码 $LASTEXITCODE）。"
    }
    return (($raw -join "`n") | ConvertFrom-Json)
}

function Reload-BackendStack($Ctx) {
    $composeArgs = $Ctx.ComposeArgs
    Write-Info '正在重载 backend 及共享网络的 4 个 MCP sidecar（约 5-15 秒）...'
    & docker @composeArgs up -d --no-build --no-deps --wait --wait-timeout 180 backend mcp-media mcp-bangumi mcp-tmdb mcp-personal
    if ($LASTEXITCODE -ne 0) {
        throw '重载 backend 失败，请检查 docker compose logs backend。'
    }
    Write-Ok 'backend 与 MCP sidecar 已重载并恢复健康。'
}

function Get-DefaultProfileId($Ctx) {
    $rawJson = Read-EnvValue -EnvPath $Ctx.EnvPath -Key 'OTAKUNEKO_TRIAL_PROFILES_JSON'
    if ([string]::IsNullOrWhiteSpace($rawJson)) { return 'deepseek_chat' }
    try {
        $parsed = $rawJson | ConvertFrom-Json
        $props = @($parsed.PSObject.Properties | Select-Object -ExpandProperty Name)
        if ($props.Count -gt 0) { return [string]$props[0] }
    } catch {
        # fallback below
    }
    return 'deepseek_chat'
}

function Read-DefaultInput([string]$Label, [string]$DefaultValue) {
    $raw = Read-Host "$Label [默认 $DefaultValue]"
    if ([string]::IsNullOrWhiteSpace($raw)) { return $DefaultValue }
    return $raw.Trim()
}

function Show-Dashboard($Ctx) {
    Write-Section 'OtakuNeko 体验邀请码交互式管理台'
    Write-Host "  当前环境: $($Ctx.Label)"
    if (-not (Test-Path -LiteralPath $Ctx.EnvPath)) {
        Write-Warn "  未找到 $($Ctx.EnvFile)。如使用本地预览，请先运行 start_all.bat cloud-preview。"
        return $null
    }
    $keyStatus = Format-MaskedKey (Read-EnvValue -EnvPath $Ctx.EnvPath -Key 'OTAKUNEKO_TRIAL_MODEL_API_KEY')
    $defaultProfile = Get-DefaultProfileId $Ctx
    Write-Host "  模型 Key: $keyStatus"
    Write-Host "  默认档位: $defaultProfile"

    if (-not (Test-BackendRunning $Ctx)) {
        Write-Warn '  容器状态: backend 未运行（仍可先配置 Key/档位；发码/设预算需先启动容器）'
        return $null
    }
    Write-Host '  容器状态: backend 运行中' -ForegroundColor Green
    try {
        $report = Invoke-TrialAdminJson $Ctx @('report')
        $pauseLabel = if ($report.paused) { '已暂停 (PAUSED)' } else { '正常开放' }
        $totalBudget = Format-MicroCny ([int64]$report.total_budget_micro)
        $totalSpent = Format-MicroCny ([int64]$report.total_spent_micro)
        $totalReserved = Format-MicroCny ([int64]$report.total_reserved_micro)
        $dailyBudget = Format-MicroCny ([int64]$report.daily_budget_micro)
        $dailySpent = Format-MicroCny ([int64]$report.daily_spent_micro)
        Write-Host "  通道状态: $pauseLabel | 短码已发 $($report.issued_short_codes) / 累计兑换 $($report.redemptions) / 作废规则 $($report.revoked_codes)"
        Write-Host "  全站预算: 总额 $totalBudget（已用 $totalSpent / 冻结 $totalReserved） | 今日 $dailyBudget（已用 $dailySpent）"
        if ([int64]$report.total_budget_micro -le 0 -or [int64]$report.daily_budget_micro -le 0) {
            Write-Warn '  注意：全站预算当前为 0，兑换成功后聊天会返回 402；建议先选 [4] 设置预算。'
        }
        return $report
    } catch {
        Write-Warn "  读取体验报表失败：$($_.Exception.Message)"
        return $null
    }
}

function Action-SetBudget($Ctx) {
    if (-not (Test-BackendRunning $Ctx)) {
        throw 'backend 容器未运行，无法写入数据库预算。请先启动服务。'
    }
    Write-Section '设置全站总预算与每日预算'
    $totalCny = Read-DefaultInput '全站总预算（元，如 100）' '100'
    $dailyCny = Read-DefaultInput '全站每日预算（元，如 20）' '20'
    $res = Invoke-TrialAdminJson $Ctx @('set-budget', '--total-cny', $totalCny, '--daily-cny', $dailyCny)
    Write-Ok ("预算已更新：总额 {0}，日额 {1}。" -f (Format-MicroCny ([int64]$res.total_budget_micro)), (Format-MicroCny ([int64]$res.daily_budget_micro)))
}

function Action-IssueCodes($Ctx, $Report) {
    if (-not (Test-BackendRunning $Ctx)) {
        throw 'backend 容器未运行，无法签发有状态短码。请先运行 start_all.bat cloud-preview（或启动生产栈）。'
    }
    Write-Section '签发体验短码（NEKO-XXXX-XXXX）'
    if ($null -ne $Report -and ([int64]$Report.total_budget_micro -le 0 -or [int64]$Report.daily_budget_micro -le 0)) {
        $init = Read-DefaultInput '检测到全站预算为 0，是否现在顺手初始化预算？(y/n)' 'y'
        if ($init.ToLowerInvariant() -in @('y', 'yes')) {
            Action-SetBudget $Ctx
        }
    }
    $defaultChannel = if ($Ctx.Name -eq 'preview') { 'preview' } else { 'beta' }
    $channel = Read-DefaultInput '发放渠道名（自动生成 <渠道>_<日期>_<序号>，如 wx / discord / preview）' $defaultChannel
    $countText = Read-DefaultInput '生成数量（整数）' '5'
    $budgetCny = Read-DefaultInput '单码额度（元，如 2 或 5）' '2'
    $expiresDaysText = Read-DefaultInput '有效天数（0 表示永不过期）' '30'
    $defaultProfile = Get-DefaultProfileId $Ctx
    $profile = Read-DefaultInput '体验模型档位 profile' $defaultProfile

    $issueArgs = @(
        'issue',
        '--channel', $channel,
        '--count', $countText,
        '--budget-cny', $budgetCny,
        '--profile', $profile,
        '--json'
    )
    $expiresDays = 0
    if (-not [int]::TryParse($expiresDaysText, [ref]$expiresDays) -or $expiresDays -lt 0) {
        throw "有效天数必须为非负整数（0 表示永不过期），当前输入：$expiresDaysText"
    }
    if ($expiresDays -gt 0) {
        $issueArgs += @('--expires-days', "$expiresDays")
    }

    $issued = Invoke-TrialAdminJson $Ctx $issueArgs
    $manifestDir = Join-Path $Root '.local/trial-manifests'
    New-Item -ItemType Directory -Force -Path $manifestDir | Out-Null
    $csvPath = Join-Path $manifestDir ("$($issued.batch).csv")
    $jsonPath = Join-Path $manifestDir ("$($issued.batch).json")

    $csvLines = New-Object System.Collections.Generic.List[string]
    $csvLines.Add('cid,code,batch,profile,budget_cny,expires_at,recipient,channel,notes')
    $expText = if ($issued.expires_at) { [string]$issued.expires_at } else { '' }
    foreach ($item in $issued.codes) {
        $csvLines.Add("$($item.cid),$($item.code),$($issued.batch),$($issued.profile),$budgetCny,$expText,,$channel,")
    }
    [System.IO.File]::WriteAllLines($csvPath, $csvLines, (New-Object System.Text.UTF8Encoding($false)))
    [System.IO.File]::WriteAllText($jsonPath, (($issued | ConvertTo-Json -Depth 6) + "`n"), (New-Object System.Text.UTF8Encoding($false)))

    Write-Ok "已成功签发批次 $($issued.batch)（共 $($issued.count) 个，单码 ¥$budgetCny，档位 $($issued.profile)）："
    Write-Host ''
    foreach ($item in $issued.codes) {
        Write-Host "  $($item.cid)   $($item.code)" -ForegroundColor Cyan
    }
    Write-Host ''
    Write-Info "发放登记表 CSV: $csvPath（位于 .local/ 已忽略，切勿提交 Git）"
    Write-Info "完整 JSON 清单: $jsonPath"
}

function Action-ConfigureApiKey($Ctx) {
    if (-not (Test-Path -LiteralPath $Ctx.EnvPath)) {
        throw "未找到 $($Ctx.EnvFile)，请先初始化该环境。"
    }
    Write-Section "配置体验模型 API Key（写入 $($Ctx.EnvFile)）"
    $current = Format-MaskedKey (Read-EnvValue -EnvPath $Ctx.EnvPath -Key 'OTAKUNEKO_TRIAL_MODEL_API_KEY')
    Write-Host "  当前状态: $current"
    Write-Host '  说明: 推荐使用上游平台独立子 Key 并设置上游硬限额；输入过程不回显明文。'
    $newKey = Read-SecretPlaintext '请输入新的 OTAKUNEKO_TRIAL_MODEL_API_KEY（直接回车取消）'
    if ([string]::IsNullOrWhiteSpace($newKey)) {
        Write-Info '已取消修改。'
        return
    }
    $trimmed = $newKey.Trim()
    if ($trimmed.IndexOfAny([char[]]@("`r", "`n")) -ge 0) {
        throw 'API Key 不能包含换行符。'
    }
    Set-EnvKeyAtomic -EnvPath $Ctx.EnvPath -Key 'OTAKUNEKO_TRIAL_MODEL_API_KEY' -FormattedValue $trimmed
    Write-Ok "已安全写入 $($Ctx.EnvFile)（$(Format-MaskedKey $trimmed)）。"
    if (Test-BackendRunning $Ctx) {
        $reload = Read-DefaultInput '是否立即重载 backend 容器使新 Key 生效？(y/n)' 'y'
        if ($reload.ToLowerInvariant() -in @('y', 'yes')) {
            Reload-BackendStack $Ctx
        }
    } else {
        Write-Info 'backend 当前未运行，下次启动服务时将自动读取新 Key。'
    }
}

function Action-ConfigureProfile($Ctx) {
    if (-not (Test-Path -LiteralPath $Ctx.EnvPath)) {
        throw "未找到 $($Ctx.EnvFile)，请先初始化该环境。"
    }
    Write-Section "配置体验模型档位（OTAKUNEKO_TRIAL_PROFILES_JSON）"
    $rawJson = Read-EnvValue -EnvPath $Ctx.EnvPath -Key 'OTAKUNEKO_TRIAL_PROFILES_JSON'
    $profilesMap = [ordered]@{}
    if (-not [string]::IsNullOrWhiteSpace($rawJson)) {
        try {
            $parsed = $rawJson | ConvertFrom-Json
            foreach ($prop in $parsed.PSObject.Properties) {
                $profilesMap[$prop.Name] = $prop.Value
            }
        } catch {
            Write-Warn '当前 OTAKUNEKO_TRIAL_PROFILES_JSON 解析失败，将使用默认模板重建。'
        }
    }
    $defaultProfileId = if ($profilesMap.Count -gt 0) { [string]@($profilesMap.Keys)[0] } else { 'deepseek_chat' }
    $profileId = Read-DefaultInput '档位 ID（发码时的 --profile，只用字母数字下划线）' $defaultProfileId
    $existing = if ($profilesMap.Contains($profileId)) { $profilesMap[$profileId] } else { $null }

    $curDisplay = if ($existing -and $existing.display_name) { [string]$existing.display_name } else { 'Managed Trial' }
    $curModel = if ($existing -and $existing.model_name) { [string]$existing.model_name } else { 'deepseek-flash' }
    $curEndpoint = if ($existing -and $existing.endpoint) { [string]$existing.endpoint } else { 'https://api.deepseek.com/chat/completions' }
    $curHit = if ($existing -and $null -ne $existing.cache_hit_micro_per_1m) { [string]$existing.cache_hit_micro_per_1m } else { '100000' }
    $curMiss = if ($existing -and $null -ne $existing.cache_miss_micro_per_1m) { [string]$existing.cache_miss_micro_per_1m } else { '1000000' }
    $curOut = if ($existing -and $null -ne $existing.output_micro_per_1m) { [string]$existing.output_micro_per_1m } else { '2000000' }
    $curMaxOut = if ($existing -and $null -ne $existing.max_output_tokens) { [string]$existing.max_output_tokens } else { '8192' }

    $displayName = Read-DefaultInput '前端展示名称 display_name' $curDisplay
    $modelName = Read-DefaultInput '上游模型名 model_name' $curModel
    $endpoint = Read-DefaultInput '上游接口地址 endpoint' $curEndpoint
    $currentPolicy = if ($existing) { 'off' } else { 'high' }
    if ($existing -and $existing.PSObject.Properties['reasoning_policy']) {
        $currentPolicy = [string]$existing.reasoning_policy
    }
    $levels = @('off', 'low', 'high', 'max')
    do {
        $policy = Read-DefaultInput '思考强度（0 关闭 / 1 低 / 2 高 / 3 最高，DeepSeek Flash 模型名填 deepseek-flash）' $currentPolicy
        if ($policy -match '^[0-3]$') { $policy = $levels[[int]$policy] }
        $policy = $policy.ToLowerInvariant()
        if ($policy -notin $levels) { Write-Warn '请输入 0–3 或 off / low / high / max。' }
    } until ($policy -in $levels)
    if ($policy -ne 'off') { Write-Info '请确认上游支持 DeepSeek 思考协议。思考会消耗输出额度，请留足最大输出和预算。' }
    $cacheHit = [int64](Read-DefaultInput '缓存命中单价（微元/百万 tokens，1元=1000000）' $curHit)
    $cacheMiss = [int64](Read-DefaultInput '缓存未命中单价（微元/百万 tokens）' $curMiss)
    $outputPrice = [int64](Read-DefaultInput '输出单价（微元/百万 tokens）' $curOut)
    $maxOut = [int](Read-DefaultInput '单次最大输出 max_output_tokens' $curMaxOut)

    $profilesMap[$profileId] = [ordered]@{
        display_name            = $displayName
        model_name              = $modelName
        reasoning_policy        = $policy
        endpoint                = $endpoint
        cache_hit_micro_per_1m  = $cacheHit
        cache_miss_micro_per_1m = $cacheMiss
        output_micro_per_1m     = $outputPrice
        max_output_tokens       = $maxOut
    }
    $compactJson = ($profilesMap | ConvertTo-Json -Depth 6 -Compress)
    if ($compactJson.Contains("'")) {
        throw '档位配置中不允许包含单引号。'
    }
    Set-EnvKeyAtomic -EnvPath $Ctx.EnvPath -Key 'OTAKUNEKO_TRIAL_PROFILES_JSON' -FormattedValue "'$compactJson'"
    Write-Ok "已更新 $($Ctx.EnvFile) 中的档位 $profileId（不含 API Key）。"
    if (Test-BackendRunning $Ctx) {
        $reload = Read-DefaultInput '是否立即重载 backend 容器使新档位生效？(y/n)' 'y'
        if ($reload.ToLowerInvariant() -in @('y', 'yes')) {
            Reload-BackendStack $Ctx
        }
    }
}

function Action-ListBatches($Ctx) {
    if (-not (Test-BackendRunning $Ctx)) {
        throw 'backend 容器未运行，无法查询批次列表。'
    }
    Write-Section '已签发短码批次明细（不含明文与哈希）'
    $res = Invoke-TrialAdminJson $Ctx @('batches')
    $items = @($res.batches)
    if ($items.Count -eq 0) {
        Write-Info '当前还没有已签发的有状态短码批次。'
        return
    }
    foreach ($b in $items) {
        $amt = Format-MicroCny ([int64]$b.budget_micro)
        $exp = if ($b.expires_at) { [string]$b.expires_at } else { '永不过期' }
        Write-Host ("  - {0} | 档位 {1} | 单码 {2} | 已发 {3} / 已兑 {4} / 作废 {5} / 过期 {6} / 剩余 {7} | 过期: {8}" -f `
            $b.batch, $b.profile, $amt, $b.issued, $b.redeemed, $b.revoked, $b.expired, $b.available, $exp)
    }
}

function Action-Revoke($Ctx) {
    if (-not (Test-BackendRunning $Ctx)) {
        throw 'backend 容器未运行，无法执行作废操作。'
    }
    Write-Section '作废邀请码（单码或整批）'
    Write-Host '  1. 按单码 ID 作废（如 preview_20261224_01_0002）'
    Write-Host '  2. 按整批批次号一键作废（如 preview_20261224_01）'
    $sub = (Read-Host '请选择 [1/2，回车取消]').Trim()
    if ($sub -notin @('1', '2')) { return }
    $reason = Read-DefaultInput '作废原因（可选，用于审计记录）' 'manual revoke'
    if ($sub -eq '1') {
        $codeId = (Read-Host '请输入 code_id（如 preview_20261224_01_0002）').Trim()
        if ([string]::IsNullOrWhiteSpace($codeId)) { return }
        $res = Invoke-TrialAdminJson $Ctx @('revoke', '--code-id', $codeId, '--reason', $reason)
        Write-Ok "已作废单码 $($res.code_id)。"
    } else {
        $batchId = (Read-Host '请输入批次号 batch（如 preview_20261224_01）').Trim()
        if ([string]::IsNullOrWhiteSpace($batchId)) { return }
        $res = Invoke-TrialAdminJson $Ctx @('revoke', '--batch', $batchId, '--reason', $reason)
        Write-Ok "已整批作废前缀 $($res.pattern)（后续所有未兑换和已兑换调用均会拦截）。"
    }
}

function Action-TogglePause($Ctx, $Report) {
    if (-not (Test-BackendRunning $Ctx)) {
        throw 'backend 容器未运行，无法切换暂停状态。'
    }
    $isPaused = ($null -ne $Report -and [bool]$Report.paused)
    if ($isPaused) {
        $confirm = Read-DefaultInput '当前处于已暂停状态，是否恢复体验通道？(y/n)' 'y'
        if ($confirm.ToLowerInvariant() -in @('y', 'yes')) {
            Invoke-TrialAdminJson $Ctx @('resume') | Out-Null
            Write-Ok '已恢复官方体验通道。'
        }
    } else {
        $confirm = Read-DefaultInput '当前正常运行，确认紧急暂停全站体验通道？(y/n)' 'n'
        if ($confirm.ToLowerInvariant() -in @('y', 'yes')) {
            Invoke-TrialAdminJson $Ctx @('pause') | Out-Null
            Write-Ok '已紧急暂停全站体验通道。'
        }
    }
}

function Action-BanCode($Ctx) {
    if (-not (Test-BackendRunning $Ctx)) {
        throw 'backend 容器未运行，无法执行封禁。'
    }
    Write-Section '封禁邀请码关联账号（同时作废该码并吊销会话）'
    $codeId = (Read-Host '请输入要封禁的 code_id（回车取消）').Trim()
    if ([string]::IsNullOrWhiteSpace($codeId)) { return }
    $reason = Read-DefaultInput '封禁原因' 'abuse'
    $res = Invoke-TrialAdminJson $Ctx @('ban', '--code-id', $codeId, '--reason', $reason)
    Write-Ok "已处理 $($res.code_id)：作废=$($res.revoked)，封禁账号=$($res.banned)，吊销会话数=$($res.revoked_sessions)。"
}

function Action-SwitchTarget {
    if ($script:CurrentTarget -eq 'preview') {
        $confirm = Read-DefaultInput '切换到生产环境 (.env.cloud) 将操作真实生产配置与数据库，确认切换？(y/n)' 'n'
        if ($confirm.ToLowerInvariant() -in @('y', 'yes')) {
            $script:CurrentTarget = 'production'
            Write-Warn '已切换到生产环境 (.env.cloud)。请谨慎操作。'
        }
    } else {
        $script:CurrentTarget = 'preview'
        Write-Info '已切回本地云端预览 (.env.cloud-local)。'
    }
}

function Main {
    while ($true) {
        $ctx = Get-TargetContext
        $report = Show-Dashboard $ctx
        Write-Host ''
        Write-Host '  1. 签发体验短码（NEKO-XXXX-XXXX，自动生成批次与 CSV 清单）'
        Write-Host '  2. 配置 / 更换体验模型 API Key（隐藏输入，自动重载后端）'
        Write-Host '  3. 配置体验模型档位（模型名 / 接口地址 / 思考强度 / 单价 / 最大输出）'
        Write-Host '  4. 设置全站总预算与每日预算（元）'
        Write-Host '  5. 查看批次明细（已发 / 已兑 / 作废 / 过期 / 剩余）'
        Write-Host '  6. 作废邀请码（单码或整批一键止损）'
        Write-Host '  7. 紧急暂停 / 恢复体验通道'
        Write-Host '  8. 封禁邀请码关联账号'
        Write-Host '  9. 切换目标环境（本地预览 / 生产 .env.cloud）'
        Write-Host '  0. 退出'
        Write-Host ('-' * 64)
        $choice = (Read-Host '请输入数字 [0-9]').Trim()
        try {
            switch ($choice) {
                '1' { Action-IssueCodes $ctx $report }
                '2' { Action-ConfigureApiKey $ctx }
                '3' { Action-ConfigureProfile $ctx }
                '4' { Action-SetBudget $ctx }
                '5' { Action-ListBatches $ctx }
                '6' { Action-Revoke $ctx }
                '7' { Action-TogglePause $ctx $report }
                '8' { Action-BanCode $ctx }
                '9' { Action-SwitchTarget }
                '0' { Write-Info '已退出邀请码管理台。'; return }
                default { Write-Warn '请输入 0 到 9 之间的数字。' }
            }
        } catch {
            Write-Err $_.Exception.Message
        }
        Write-Host ''
        Read-Host '按 Enter 返回主菜单' | Out-Null
    }
}

Main
