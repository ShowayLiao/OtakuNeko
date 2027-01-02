#Requires -Version 5.1
[CmdletBinding()]
param(
    [string]$BaseUrl = 'https://localhost:3000',
    [string]$Group = 'all',
    [string]$Cases = '',
    [string]$From = '',
    [string]$To = '',
    [string]$Resume = '',
    [string]$PackRunId = '',
    [string]$PermissionMode = 'manual',
    [int]$TurnTimeoutSec = 180,
    [int]$TurnDelayMs = 2500,
    [int]$SlowMo = 150,
    [switch]$ManualApproval,
    [int]$LongContextFillers = 20,
    [switch]$IncludeSync,
    [switch]$NoFailFast,
    [switch]$AllowToolErrors,
    [switch]$FailOnPolicyViolation,
    [switch]$NoKeepOpenOnError,
    [switch]$Headless,
    [switch]$ScreenshotAll,
    [switch]$DryRun,
    [switch]$List
)

$ErrorActionPreference = 'Stop'
try {
    & chcp 65001 > $null
    [Console]::OutputEncoding = [System.Text.Encoding]::UTF8
} catch {
    # Ignore console encoding errors in redirected hosts.
}

$ScriptDir = Split-Path -Parent $MyInvocation.MyCommand.Path
$RepoRoot = Split-Path -Parent (Split-Path -Parent $ScriptDir)
$FrontendDir = Join-Path $RepoRoot 'frontend'
$CliPath = Join-Path $FrontendDir 'e2e\live\cli.mjs'
$PlaywrightPkg = Join-Path $FrontendDir 'node_modules\@playwright\test'

if (-not (Get-Command node -ErrorAction SilentlyContinue)) {
    Write-Error 'Node.js not found in PATH. Please install Node.js 20+ first.'
    exit 1
}

if (-not (Test-Path -LiteralPath $CliPath)) {
    Write-Error "Runner script not found: $CliPath"
    exit 1
}

if (-not (Test-Path -LiteralPath $PlaywrightPkg)) {
    Write-Error "Playwright dependency missing: $PlaywrightPkg. Run 'cd frontend; pnpm install --frozen-lockfile' first."
    exit 1
}

$nodeArgs = @($CliPath)

if ($List) {
    $nodeArgs += 'list'
} elseif ($PackRunId) {
    $nodeArgs += @('pack', '--run-id', $PackRunId)
} else {
    $nodeArgs += @(
        'run',
        '--base-url', $BaseUrl,
        '--permission-mode', $PermissionMode,
        '--turn-timeout-sec', [string]$TurnTimeoutSec,
        '--turn-delay-ms', [string]$TurnDelayMs,
        '--slow-mo', [string]$SlowMo,
        '--long-context-fillers', [string]$LongContextFillers
    )
    if ($ManualApproval) { $nodeArgs += '--manual-approval' }
    if ($Cases) {
        $nodeArgs += @('--cases', $Cases)
    } elseif ($Group) {
        $nodeArgs += @('--group', $Group)
    }
    if ($From) { $nodeArgs += @('--from', $From) }
    if ($To) { $nodeArgs += @('--to', $To) }
    if ($Resume) { $nodeArgs += @('--resume', $Resume) }
    if ($IncludeSync) { $nodeArgs += '--include-sync' }
    if ($NoFailFast) { $nodeArgs += '--no-fail-fast' }
    if ($AllowToolErrors) { $nodeArgs += '--allow-tool-errors' }
    if ($FailOnPolicyViolation) { $nodeArgs += '--fail-on-policy-violation' }
    if ($NoKeepOpenOnError) { $nodeArgs += '--no-keep-open-on-error' }
    if ($Headless) { $nodeArgs += '--headless' }
    if ($ScreenshotAll) { $nodeArgs += '--screenshot-all' }
    if ($DryRun) { $nodeArgs += '--dry-run' }
}

Push-Location -LiteralPath $FrontendDir
try {
    & node @nodeArgs
    $code = $LASTEXITCODE
} finally {
    Pop-Location
}

exit $code
