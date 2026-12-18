[CmdletBinding()]
param(
    [string]$Suite = "",
    [ValidateSet("offline", "replay", "live")]
    [string]$Mode = "offline",
    [string]$Profile = "standard",
    [string]$Provider = "",
    [int]$Repeat = 0,
    [int]$Warmup = -1,
    [string[]]$Case = @(),
    [string[]]$Label = @(),
    [string]$ReplaySource = "",
    [switch]$AllowPaid,
    [switch]$NoOpen
)

$ErrorActionPreference = "Stop"
$repoRoot = Split-Path -Parent $PSScriptRoot
$backendRoot = Join-Path $repoRoot "backend"
$storeRoot = Join-Path $PSScriptRoot "store"
$exampleStore = Join-Path $storeRoot "providers.example.json"
$localStore = Join-Path $storeRoot "local\providers.json"
$interactive = $PSBoundParameters.Count -eq 0

function Read-JsonFile {
    param([string]$Path)
    Get-Content -Raw -Encoding UTF8 -LiteralPath $Path | ConvertFrom-Json
}

function Invoke-PythonUv {
    param([string[]]$CliArgs)
    Push-Location $backendRoot
    $previousErrorAction = $ErrorActionPreference
    try {
        $env:UV_CACHE_DIR = Join-Path $backendRoot ".artifacts\uv-cache"
        # Native stderr (provider warnings, harness logs) must not abort the
        # script: Windows PowerShell turns redirected stderr into terminating
        # errors when ErrorActionPreference is Stop.
        $ErrorActionPreference = "Continue"
        $output = & uv run --locked python scripts/evaluate.py @CliArgs 2>&1
        $code = $LASTEXITCODE
        foreach ($line in $output) { Write-Host $line }
        return $code
    }
    finally {
        $ErrorActionPreference = $previousErrorAction
        Pop-Location
    }
}

function Resolve-SuitePath {
    param([string]$Name)
    if ($Name) {
        if (Test-Path -LiteralPath $Name -PathType Leaf) {
            return (Resolve-Path -LiteralPath $Name).Path
        }
        $candidate = Join-Path $PSScriptRoot (Join-Path $Name "suite.json")
        if (Test-Path -LiteralPath $candidate -PathType Leaf) {
            return (Resolve-Path -LiteralPath $candidate).Path
        }
        throw "suite not found: $Name"
    }
    $suites = @(
        Get-ChildItem -LiteralPath $PSScriptRoot -Directory |
            ForEach-Object { Join-Path $_.FullName "suite.json" } |
            Where-Object { Test-Path -LiteralPath $_ }
    )
    if ($suites.Count -eq 0) {
        throw "no suite found under $PSScriptRoot (expected <name>/suite.json)"
    }
    if ($suites.Count -eq 1) {
        return $suites[0]
    }
    Write-Host "Available suites:"
    for ($index = 0; $index -lt $suites.Count; $index++) {
        Write-Host ("  [{0}] {1}" -f ($index + 1), (Split-Path -Leaf (Split-Path -Parent $suites[$index])))
    }
    $choice = Read-Host "Choose suite number and press Enter"
    $parsed = 0
    if (-not [int]::TryParse($choice, [ref]$parsed) -or $parsed -lt 1 -or $parsed -gt $suites.Count) {
        throw "invalid suite selection: $choice"
    }
    return $suites[$parsed - 1]
}

function Resolve-ProviderProfile {
    param([string]$Name)
    $storePath = if (Test-Path -LiteralPath $localStore) {
        $localStore
    }
    elseif (Test-Path -LiteralPath $exampleStore) {
        $exampleStore
    }
    else {
        throw "provider store not found: create benchmarks/store/local/providers.json from providers.example.json"
    }
    $store = Read-JsonFile $storePath
    $profiles = $store.profiles
    if (-not $profiles) {
        throw "provider store has no 'profiles' object: $storePath"
    }
    $ids = @($profiles.PSObject.Properties | ForEach-Object { $_.Name } | Sort-Object)
    if (-not $Name) {
        if ($ids.Count -eq 1) {
            $Name = $ids[0]
        }
        elseif ($interactive) {
            Write-Host "Available provider profiles (from $storePath):"
            for ($index = 0; $index -lt $ids.Count; $index++) {
                Write-Host ("  [{0}] {1}" -f ($index + 1), $ids[$index])
            }
            $choice = Read-Host "Choose provider number and press Enter"
            $parsed = 0
            if (-not [int]::TryParse($choice, [ref]$parsed) -or $parsed -lt 1 -or $parsed -gt $ids.Count) {
                throw "invalid provider selection: $choice"
            }
            $Name = $ids[$parsed - 1]
        }
        else {
            throw "multiple provider profiles found; pass -Provider <id>. Available: $($ids -join ', ')"
        }
    }
    $entry = $profiles.PSObject.Properties[$Name]
    if ($null -eq $entry) {
        throw "unknown provider profile: $Name (available: $($ids -join ', '))"
    }
    return [pscustomobject]@{ Name = $Name; Data = $entry.Value; Path = $storePath }
}

function Set-ProviderEnvironment {
    param($Profile)
    $data = $Profile.Data
    if (-not $data.endpoint) { throw "provider profile '$($Profile.Name)' is missing endpoint" }
    if (-not $data.model) { throw "provider profile '$($Profile.Name)' is missing model" }
    $providerId = if ($data.provider_id) { [string]$data.provider_id } else { $Profile.Name }
    $key = ""
    if ($data.api_key_env) {
        $key = [Environment]::GetEnvironmentVariable([string]$data.api_key_env)
    }
    if (-not $key -and $data.api_key) {
        $key = [string]$data.api_key
    }
    if (-not $key) {
        throw "no API key for profile '$($Profile.Name)': set env var '$($data.api_key_env)' or fill api_key in the local store"
    }
    $env:HARNESS_MODEL_ENDPOINT = [string]$data.endpoint
    $env:HARNESS_MODEL_NAME = [string]$data.model
    $env:HARNESS_MODEL_PROVIDER = $providerId
    $env:HARNESS_MODEL_API_KEY = $key
    if ($null -ne $data.supports_tools) {
        $env:HARNESS_MODEL_SUPPORTS_TOOLS = if ($data.supports_tools) { "true" } else { "false" }
    }
    if ($null -ne $data.supports_stream) {
        $env:HARNESS_MODEL_SUPPORTS_STREAM = if ($data.supports_stream) { "true" } else { "false" }
    }
    if ($null -ne $data.max_context_tokens) {
        $env:HARNESS_MODEL_MAX_CONTEXT_TOKENS = [string]$data.max_context_tokens
    }
    if ($null -ne $data.timeout_seconds) {
        $env:HARNESS_MODEL_TIMEOUT_SECONDS = [string]$data.timeout_seconds
    }
    Write-Host "provider profile: $($Profile.Name) | host: $(([uri]$data.endpoint).Host) | model: $($data.model) | key: <set> | store: $($Profile.Path)"
}

$suitePath = Resolve-SuitePath $Suite
$suiteDir = Split-Path -Parent $suitePath
$datasetName = Split-Path -Leaf $suiteDir
$runRoot = Join-Path $suiteDir "runs"
$gatePath = Join-Path $suiteDir "gate.json"
$gate = if (Test-Path -LiteralPath $gatePath) { Read-JsonFile $gatePath } else { $null }

if ($Mode -eq "live") {
    if (-not $AllowPaid -and $interactive) {
        $answer = Read-Host "Live mode will send real paid model calls. Type YES to continue"
        if ($answer -ne "YES") {
            Write-Host "cancelled"
            exit 2
        }
    }
    elseif (-not $AllowPaid) {
        throw "live mode requires -AllowPaid (real paid model calls)"
    }
    Set-ProviderEnvironment (Resolve-ProviderProfile $Provider)
}
elseif ($ReplaySource) {
    if (-not (Test-Path -LiteralPath $ReplaySource)) {
        throw "replay source not found: $ReplaySource"
    }
    $ReplaySource = (Resolve-Path -LiteralPath $ReplaySource).Path
}

$cliArgs = @("context", "run", "--suite", $suitePath, "--profile", $Profile, "--mode", $Mode, "--output-dir", $runRoot)
if ($ReplaySource) { $cliArgs += @("--replay-source", $ReplaySource) }
if ($Repeat -gt 0) { $cliArgs += @("--repeat", "$Repeat") }
if ($Warmup -ge 0) { $cliArgs += @("--warmup", "$Warmup") }
if ($Case.Count -gt 0) { $cliArgs += @("--case") + $Case }
foreach ($item in $Label) { $cliArgs += @("--label", $item) }
if ($Mode -eq "live") {
    $cliArgs += @("--allow-live", "--allow-paid")
    $liveMaxCases = if ($gate -and $gate.live -and $gate.live.max_cases) { $gate.live.max_cases } else { 2 }
    $liveMaxTokens = if ($gate -and $gate.live -and $gate.live.max_total_tokens) { $gate.live.max_total_tokens } else { 20000 }
    $liveMaxOutput = if ($gate -and $gate.live -and $gate.live.max_output_tokens) { $gate.live.max_output_tokens } else { 128 }
    if ($Warmup -lt 0 -and $gate -and $gate.live -and $null -ne $gate.live.warmup) {
        $cliArgs += @("--warmup", "$($gate.live.warmup)")
    }
    $cliArgs += @(
        "--max-cases", "$liveMaxCases",
        "--max-total-tokens", "$liveMaxTokens",
        "--max-output-tokens", "$liveMaxOutput"
    )
}

Write-Host "running: evaluate.py $($cliArgs -join ' ')"
$runExit = Invoke-PythonUv $cliArgs
if ($runExit -ne 0) {
    Write-Host "context run failed (exit $runExit)"
    exit $runExit
}

$runDir = Get-ChildItem -LiteralPath $runRoot -Directory |
    Sort-Object Name -Descending |
    Select-Object -First 1
if ($null -eq $runDir) {
    Write-Host "no run directory produced under $runRoot"
    exit 1
}

$contextReport = Join-Path (Join-Path $runDir.FullName $datasetName) "context-report.json"
if (Test-Path -LiteralPath $contextReport) {
    $payload = Read-JsonFile $contextReport
    $aggregates = $payload.aggregates
    $inputText = if ($null -ne $aggregates.total_input_tokens) { $aggregates.total_input_tokens } else { "-" }
    $cacheReadText = if ($null -ne $aggregates.total_cache_read_tokens) { $aggregates.total_cache_read_tokens } else { "-" }
    $ratioText = if ($null -ne $aggregates.cache_read_ratio) {
        ("{0:P1}" -f [double]$aggregates.cache_read_ratio)
    }
    else { "-" }
    Write-Host "run: $($runDir.Name) | cases: $($aggregates.passed_cases)/$($aggregates.case_count) | input: $inputText | cache_read: $cacheReadText | cache_hit: $ratioText"
}
if ($Mode -eq "live") {
    Write-Host "live capture: $($runDir.FullName)\$datasetName\<case>\replay.jsonl (usage/provider_usage in calls.jsonl)"
    Write-Host "replay offline: .\benchmarks\run-context.cmd -Suite $datasetName -Mode replay -ReplaySource `"$($runDir.FullName)`""
}

$evalArgs = @("context", "evaluate", "--report", $runDir.FullName)
if ($gate) {
    if (Test-Path -LiteralPath $gatePath) {
        $evalArgs += @("--gate", $gatePath)
    }
    if ($null -ne $gate.min_pass_rate) { $evalArgs += @("--min-pass-rate", "$($gate.min_pass_rate)") }
    if ($null -ne $gate.min_completion) { $evalArgs += @("--min-completion", "$($gate.min_completion)") }
    if ($null -ne $gate.max_failing_cases) { $evalArgs += @("--max-failing-cases", "$($gate.max_failing_cases)") }
    if ($null -ne $gate.min_usage_coverage) { $evalArgs += @("--min-usage-coverage", "$($gate.min_usage_coverage)") }
}
$baselinesRoot = Join-Path $suiteDir "baselines"
if (Test-Path -LiteralPath $baselinesRoot) {
    $matchingBaseline = $null
    $matchingGeneratedAt = $null
    foreach ($candidate in (Get-ChildItem -LiteralPath $baselinesRoot -Directory)) {
        $candidateManifest = Join-Path $candidate.FullName "manifest.json"
        if (-not (Test-Path -LiteralPath $candidateManifest)) { continue }
        $manifest = Read-JsonFile $candidateManifest
        $comparison = $manifest.comparison
        if ($null -eq $comparison) { continue }
        if ($comparison.profile -eq $Profile -and $comparison.mode -eq $Mode) {
            # 同一 profile/mode 可能保留多份历史基线：取 generated_at 最新的一份，
            # 避免按目录名排序误选旧基线（旧基线保留但不再被自动选用）。
            $generatedAt = [string]$manifest.generated_at
            if ((($null -eq $matchingBaseline) -or ($generatedAt -gt $matchingGeneratedAt))) {
                $matchingBaseline = $candidate
                $matchingGeneratedAt = $generatedAt
            }
        }
    }
    if ($matchingBaseline) {
        $evalArgs += @("--baseline", $matchingBaseline.FullName, "--baselines-root", $baselinesRoot)
        Write-Host "baseline: $($matchingBaseline.Name)"
    }
    else {
        Write-Host "baseline: none matches profile=$Profile mode=$Mode; comparison skipped (NOT RUN)"
    }
}
Push-Location $backendRoot
try {
    $env:UV_CACHE_DIR = Join-Path $backendRoot ".artifacts\uv-cache"
    $evalText = & uv run --locked python scripts/evaluate.py @evalArgs
    $gateExit = $LASTEXITCODE
}
finally {
    Pop-Location
}
$gateFile = Join-Path $runDir.FullName "gate.json"
[System.IO.File]::WriteAllText($gateFile, $evalText, (New-Object System.Text.UTF8Encoding($false)))
if ($evalText) { Write-Host ($evalText -join "`n") }
$indexPath = Join-Path $runRoot "index.md"
Write-Host "run dir:   $($runDir.FullName)"
Write-Host "run index: $indexPath"
if ($gateExit -ne 0) {
    Write-Host "GATE: FAIL (exit $gateExit)"
    exit $gateExit
}
Write-Host "GATE: PASS"
if ($interactive -and -not $NoOpen) {
    Start-Process explorer.exe $runDir.FullName
}
exit 0

