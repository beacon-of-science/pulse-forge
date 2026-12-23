<#
.SYNOPSIS
    Multi-role persistent Codex / GPT research orchestrator for `pulse-forge`.
    Supports clean-room Mode-B sparks (`-Role spark`), sealed-oracle Mode-A solvers
    (`-Role solver`), and isolated third-party hostile referees (`-Role auditor`),
    with live JSONL streaming and exact UUID `-ResumeSessionId` recovery.
#>
[CmdletBinding()]
param(
    [Parameter(Mandatory = $true)]
    [ValidateSet("spark", "solver", "auditor")]
    [string]$Role,

    [Parameter(Mandatory = $false)]
    [ValidateSet("", "prover", "refuter", "proposer", "confounder-hunter")]
    [string]$Stance = "",

    [Parameter(Mandatory = $true)]
    [ValidatePattern("^[A-Za-z0-9_\-]+$")]
    [string]$Tag,

    [Parameter(Mandatory = $false)]
    [string]$LabRoot = (Get-Location).Path,

    [Parameter(Mandatory = $false)]
    [string]$WorkDir = "",

    [Parameter(Mandatory = $false)]
    [string[]]$CrystalFiles = @(),

    [Parameter(Mandatory = $false)]
    [string]$SealedManifest = "",

    [Parameter(Mandatory = $false)]
    [string]$SealedTarget = "",

    [Parameter(Mandatory = $false)]
    [string]$SealedAnchor = "",

    [Parameter(Mandatory = $false)]
    [string]$Prompt = "",

    [Parameter(Mandatory = $false)]
    [string]$PromptFile = "",

    [Parameter(Mandatory = $false)]
    [string]$ResumeSessionId = "",

    [Parameter(Mandatory = $false)]
    [string]$Model = "",

    [Parameter(Mandatory = $false)]
    [string]$ReasoningEffort = "",

    [Parameter(Mandatory = $false)]
    [ValidateSet("read-only", "workspace-write", "danger-full-access")]
    [string]$Sandbox = "workspace-write",

    [Parameter(Mandatory = $false)]
    [switch]$BypassSandbox,

    [Parameter(Mandatory = $false)]
    [switch]$AllowAiIdentity,

    [Parameter(Mandatory = $false)]
    [double]$MaxMinutes = 0,

    [Parameter(Mandatory = $false)]
    [int]$IdleTimeout = 0,

    [Parameter(Mandatory = $false)]
    [string]$PythonExe = "",

    [Parameter(Mandatory = $false)]
    [switch]$DryRun
)

Set-StrictMode -Version Latest
$ErrorActionPreference = "Stop"

$utf8NoBom = [System.Text.UTF8Encoding]::new($false)
[Console]::InputEncoding = $utf8NoBom
[Console]::OutputEncoding = $utf8NoBom
$OutputEncoding = $utf8NoBom

foreach ($extraDir in @("$env:ProgramFiles\nodejs", "$env:APPDATA\npm")) {
    if ((Test-Path -LiteralPath $extraDir) -and ($env:Path -notlike "*$extraDir*")) {
        $env:Path = "$extraDir;$env:Path"
    }
}

$foundCodex = @(Get-Command codex.cmd, codex.exe, codex -ErrorAction SilentlyContinue)
if ($foundCodex.Count -eq 0) {
    Write-Error "Codex CLI ('codex') not found in PATH. Install via: npm.cmd install -g @openai/codex"
    exit 1
}
$codexExe = $foundCodex[0].Source
$codexRunnerArgs = [System.Collections.Generic.List[string]]::new()
if ($codexExe -match '\.cmd$') {
    $codexDir = Split-Path -Parent $codexExe
    $codexJs = Join-Path $codexDir "node_modules\@openai\codex\bin\codex.js"
    if (Test-Path -LiteralPath $codexJs -PathType Leaf) {
        $localNode = Join-Path $codexDir "node.exe"
        if (Test-Path -LiteralPath $localNode -PathType Leaf) {
            $codexRunnerArgs.Add($localNode)
        } else {
            $nodeCmd = Get-Command node.exe, node -ErrorAction SilentlyContinue | Select-Object -First 1
            if ($nodeCmd) {
                $codexRunnerArgs.Add($nodeCmd.Source)
            }
        }
        if ($codexRunnerArgs.Count -gt 0) {
            $codexRunnerArgs.Add($codexJs)
        }
    }
}
if ($codexRunnerArgs.Count -eq 0) {
    $codexRunnerArgs.Add($codexExe)
}

# Resolve Prompt text
if ([string]::IsNullOrWhiteSpace($Prompt) -and [string]::IsNullOrWhiteSpace($PromptFile)) {
    Write-Error "Either -Prompt or -PromptFile must be provided."
    exit 1
}
if (-not [string]::IsNullOrWhiteSpace($PromptFile)) {
    if (-not (Test-Path -LiteralPath $PromptFile)) {
        Write-Error "PromptFile not found: $PromptFile"
        exit 1
    }
    $PromptText = [System.IO.File]::ReadAllText((Resolve-Path -LiteralPath $PromptFile).Path, $utf8NoBom)
} else {
    $PromptText = $Prompt
}

# Hard Guardrail 1: Never leak AI orchestrator identity to GPT/Codex unless explicitly bypassed
if (-not $AllowAiIdentity) {
    $leakPatterns = @(
        "作为\s*AI",
        "我是\s*AI",
        "我是\s*Antigravity",
        "作为主控\s*AI",
        "我是大模型",
        "I\s+am\s+an?\s+AI(\s+assistant|\s+agent)?"
    )
    foreach ($pat in $leakPatterns) {
        if ($PromptText -imatch $pat) {
            [Console]::Error.WriteLine("[BLOCKED: IDENTITY_SHIELD] Prompt matched forbidden AI self-disclosure pattern '$pat'. Rewrite in first-person human researcher voice or pass -AllowAiIdentity.")
            exit 2
        }
    }
}

# Hard Guardrail 2: Warn if Mode-B Spark prompt is over-specified (> 600 chars)
$sparkOverPromptWarning = $false
if ($Role -eq "spark" -and $PromptText.Length -gt 600) {
    $sparkOverPromptWarning = $true
    [Console]::Error.WriteLine("[WARN: SPARK_OVER_PROMPTING] Spark prompt length ($($PromptText.Length) chars) exceeds 600-char minimal-anchor limit. Over-specified contracts suppress lateral breakthroughs!")
}

# Resolve LabRoot & role-isolated WorkDir
New-Item -ItemType Directory -Path $LabRoot -Force | Out-Null
$resolvedLabRoot = (Resolve-Path -LiteralPath $LabRoot).Path.TrimEnd('\')
$isResume = -not [string]::IsNullOrWhiteSpace($ResumeSessionId)

if ($Role -eq "spark") {
    if (-not $isResume) {
        if ($CrystalFiles.Count -eq 0) {
            Write-Error "Fresh '-Role spark' requires -CrystalFiles (1-3 purified .md/.pdf/.tex crystal documents) to populate the clean-room directory."
            exit 1
        }
        foreach ($cf in $CrystalFiles) {
            if (-not (Test-Path -LiteralPath $cf -PathType Leaf)) {
                Write-Error "CrystalFile not found or not a regular file: $cf"
                exit 1
            }
        }
        if ([string]::IsNullOrWhiteSpace($WorkDir)) {
            $ts = (Get-Date).ToUniversalTime().ToString("yyyyMMdd_HHmmss")
            $WorkDir = Join-Path (Join-Path $resolvedLabRoot "_sparks") "spark_${ts}_${Tag}"
        }
        New-Item -ItemType Directory -Path $WorkDir -Force | Out-Null
        foreach ($cf in $CrystalFiles) {
            $srcFile = (Resolve-Path -LiteralPath $cf).Path
            $dstFile = Join-Path $WorkDir ([System.IO.Path]::GetFileName($srcFile))
            Copy-Item -LiteralPath $srcFile -Destination $dstFile -Force
        }
    } else {
        if ([string]::IsNullOrWhiteSpace($WorkDir)) {
            Write-Error "Resuming '-Role spark' with -ResumeSessionId requires -WorkDir pointing to that spark's clean-room directory."
            exit 1
        }
    }
} elseif ($Role -eq "auditor") {
    if ([string]::IsNullOrWhiteSpace($WorkDir)) {
        $WorkDir = Join-Path (Join-Path $resolvedLabRoot "_independent_auditor") "audit_${Tag}"
    }
    New-Item -ItemType Directory -Path $WorkDir -Force | Out-Null
    $candAuditDir = (Resolve-Path -LiteralPath $WorkDir).Path.TrimEnd('\')
    if ($candAuditDir -ieq $resolvedLabRoot) {
        Write-Error "'-Role auditor' WorkDir cannot be LabRoot itself ($resolvedLabRoot); use an isolated _independent_auditor subdirectory."
        exit 1
    }
} else {
    # Role = solver
    if ([string]::IsNullOrWhiteSpace($WorkDir)) {
        $WorkDir = $resolvedLabRoot
    }
    New-Item -ItemType Directory -Path $WorkDir -Force | Out-Null
}

$resolvedWorkDir = (Resolve-Path -LiteralPath $WorkDir).Path
$logDir = Join-Path $resolvedWorkDir "logs"
New-Item -ItemType Directory -Path $logDir -Force | Out-Null

$savedPromptPath = Join-Path $logDir "prompt_${Tag}.md"
$streamPath      = Join-Path $logDir "stream_${Tag}.jsonl"
$finalPath       = Join-Path $logDir "final_${Tag}.md"
$stderrPath      = Join-Path $logDir "stderr_${Tag}.log"
$sessionMetaPath = Join-Path $logDir "session_${Tag}.json"

[System.IO.File]::WriteAllText($savedPromptPath, $PromptText, $utf8NoBom)

# Helper: Verify Sealed Oracle or Split Manifest (pre-flight & post-flight)
$sealOracleScript = Join-Path $PSScriptRoot "seal_oracle.py"
$sealSplitScript  = Join-Path $PSScriptRoot "seal_split.py"
function Invoke-SealVerify([string]$PhaseLabel) {
    if ([string]::IsNullOrWhiteSpace($SealedManifest)) {
        return @{
            ok = $true
            status = "SKIPPED"
            manifest_sha256 = $null
            root_hash = $null
            error = $null
        }
    }
    if (-not (Test-Path -LiteralPath $SealedManifest -PathType Leaf)) {
        return @{
            ok = $false
            status = "FAILED"
            manifest_sha256 = $null
            root_hash = $null
            error = "[$PhaseLabel] SealedManifest not found: $SealedManifest"
        }
    }
    $resolvedManifest = (Resolve-Path -LiteralPath $SealedManifest).Path
    $manifestSha = (Get-FileHash -Algorithm SHA256 -LiteralPath $resolvedManifest).Hash.ToLowerInvariant()
    $sealScript = $sealOracleScript
    $rootHash = $null
    try {
        $manifestObj = [System.IO.File]::ReadAllText($resolvedManifest, $utf8NoBom) | ConvertFrom-Json
        if ($manifestObj.schema -eq "pulse-forge.split-seal.v1") {
            $sealScript = $sealSplitScript
        }
        if ($manifestObj.root_hash) {
            $rootHash = [string]$manifestObj.root_hash
        }
    } catch {
        $sealScript = $sealOracleScript
    }
    $pyCmd = $PythonExe
    if ([string]::IsNullOrWhiteSpace($pyCmd) -or -not (Test-Path -LiteralPath $pyCmd -PathType Leaf)) {
        $allPy = @(Get-Command python.exe, python, python3.exe -ErrorAction SilentlyContinue)
        $realPy = @($allPy | Where-Object { $_.Source -and ($_.Source -notmatch '\\WindowsApps\\') })
        if ($realPy.Count -gt 0) {
            $pyCmd = $realPy[0].Source
        } elseif ($allPy.Count -gt 0) {
            $pyCmd = $allPy[0].Source
        } else {
            return @{
                ok = $false
                status = "FAILED"
                manifest_sha256 = $manifestSha
                root_hash = $rootHash
                error = "[$PhaseLabel] Python executable not found for seal verification."
            }
        }
    }
    $verArgs = @("-B", "-X", "utf8", $sealScript, "verify", "--manifest", $resolvedManifest)
    if (-not [string]::IsNullOrWhiteSpace($SealedAnchor)) {
        if (-not (Test-Path -LiteralPath $SealedAnchor -PathType Leaf)) {
            return @{
                ok = $false
                status = "FAILED"
                manifest_sha256 = $manifestSha
                root_hash = $rootHash
                error = "[$PhaseLabel] SealedAnchor not found: $SealedAnchor"
            }
        }
        $verArgs += @("--anchor-file", (Resolve-Path -LiteralPath $SealedAnchor).Path)
    }
    if (-not [string]::IsNullOrWhiteSpace($SealedTarget)) {
        $verArgs += (Resolve-Path -LiteralPath $SealedTarget).Path
    }
    $verOut = & $pyCmd @verArgs 2>&1
    if ($LASTEXITCODE -ne 0) {
        return @{
            ok = $false
            status = "FAILED"
            manifest_sha256 = $manifestSha
            root_hash = $rootHash
            error = "[BLOCKED: SEAL_VIOLATION_$PhaseLabel] Sealed oracle failed SHA-256 integrity check ($SealedManifest)!"
        }
    }
    try {
        $verJson = ($verOut | Out-String) | ConvertFrom-Json
        if ($verJson.root_hash) {
            $rootHash = [string]$verJson.root_hash
        }
    } catch {
    }
    return @{
        ok = $true
        status = "VERIFIED"
        manifest_sha256 = $manifestSha
        root_hash = $rootHash
        error = $null
    }
}

$preflightSeal = Invoke-SealVerify -PhaseLabel "PREFLIGHT"
$preflightStatus = $preflightSeal.status
$postflightStatus = "NOT_RUN"
$sealErrorMsg = $null
$pinnedManifestSha = $preflightSeal.manifest_sha256
$pinnedRootHash = $preflightSeal.root_hash

# Construct exact Codex CLI command line
$q = '"'
$parts = [System.Collections.Generic.List[string]]::new()
foreach ($ra in $codexRunnerArgs) {
    $parts.Add("${q}${ra}${q}")
}
$parts.Add("exec")

if ($isResume) {
    $parts.Add("resume")
    $parts.Add("${q}${ResumeSessionId}${q}")
} else {
    $parts.Add("-C")
    $parts.Add("${q}${resolvedWorkDir}${q}")
}

if (-not [string]::IsNullOrWhiteSpace($Model)) {
    $parts.Add("-m")
    $parts.Add("${q}${Model}${q}")
}
if (-not [string]::IsNullOrWhiteSpace($ReasoningEffort)) {
    if ($ReasoningEffort -notmatch '^[A-Za-z0-9_\-]+$') {
        Write-Error "Invalid ReasoningEffort value: '$ReasoningEffort'"
        exit 1
    }
    $parts.Add("-c")
    $parts.Add("model_reasoning_effort=${ReasoningEffort}")
}

$detectedWsFlags = @()
if ($BypassSandbox) {
    $parts.Add("-c")
    $parts.Add("approval_policy=never")
    $parts.Add("--dangerously-bypass-approvals-and-sandbox")
} elseif (-not $isResume) {
    if ($Sandbox -eq "workspace-write") {
        $helpText = ""
        try {
            $helpArgs = @()
            if ($codexRunnerArgs.Count -gt 1) {
                $helpArgs += $codexRunnerArgs[1..($codexRunnerArgs.Count - 1)]
            }
            $helpArgs += @("exec", "--help")
            $helpOut = & $codexRunnerArgs[0] @helpArgs 2>&1
            $helpText = ($helpOut | Out-String)
        } catch {
            $helpText = ""
        }
        if ($helpText -match "--approve-for-me") {
            $detectedWsFlags = @("--approve-for-me")
        } elseif ($helpText -match "--full-auto") {
            $detectedWsFlags = @("-s", "workspace-write", "--full-auto")
        } else {
            $detectedWsFlags = @("-s", "workspace-write")
        }
        foreach ($f in $detectedWsFlags) {
            if ($f -eq "workspace-write") {
                $parts.Add("${q}${f}${q}")
            } else {
                $parts.Add($f)
            }
        }
    } else {
        $parts.Add("-s")
        $parts.Add("${q}${Sandbox}${q}")
    }
}

$parts.Add("--skip-git-repo-check")
$parts.Add("--json")
$parts.Add("-o")
$parts.Add("${q}${finalPath}${q}")
$parts.Add("-")

$coreCmd = ($parts -join " ")
$cmdArgLine = "/d /s /c ${q}${coreCmd} < ${q}${savedPromptPath}${q} 2> ${q}${stderrPath}${q}${q}"

function Write-SessionMeta([string]$Sid, [int]$ProcId, [string]$State, [Nullable[int]]$ExitCodeVal, $ElapsedSec = $null, $BackendExitCodeVal = $null) {
    $metaModel = if ([string]::IsNullOrWhiteSpace($Model)) { "<config.toml default>" } else { $Model }
    $metaEffort = if ([string]::IsNullOrWhiteSpace($ReasoningEffort)) { "<config.toml default>" } else { $ReasoningEffort }
    $metaSandbox = if ($BypassSandbox) {
        "bypassed"
    } elseif ($Sandbox -eq "workspace-write") {
        if ($detectedWsFlags -contains "--approve-for-me") {
            "workspace-write (approve-for-me)"
        } elseif ($detectedWsFlags -contains "--full-auto") {
            "workspace-write (full-auto)"
        } else {
            "workspace-write"
        }
    } else {
        $Sandbox
    }
    $meta = [ordered]@{
        schema                  = "pulse-forge.session.v1"
        backend                 = "codex"
        tag                     = $Tag
        role                    = $Role
        stance                  = if ([string]::IsNullOrWhiteSpace($Stance)) { $null } else { $Stance }
        state                   = $State
        session_id              = $Sid
        resumed_from            = if ($isResume) { $ResumeSessionId } else { $null }
        model                   = $metaModel
        reasoning_effort        = $metaEffort
        bypass_sandbox          = [bool]$BypassSandbox
        sandbox                 = $metaSandbox
        lab_root                = $resolvedLabRoot
        work_dir                = $resolvedWorkDir
        prompt_file             = $savedPromptPath
        prompt_chars            = $PromptText.Length
        spark_over_prompt_warn  = $sparkOverPromptWarning
        sealed_manifest         = if ([string]::IsNullOrWhiteSpace($SealedManifest)) { $null } elseif (Test-Path -LiteralPath $SealedManifest) { (Resolve-Path -LiteralPath $SealedManifest).Path } else { $SealedManifest }
        sealed_anchor           = if ([string]::IsNullOrWhiteSpace($SealedAnchor)) { $null } elseif (Test-Path -LiteralPath $SealedAnchor) { (Resolve-Path -LiteralPath $SealedAnchor).Path } else { $SealedAnchor }
        pinned_manifest_sha256  = $pinnedManifestSha
        pinned_root_hash        = $pinnedRootHash
        preflight_seal_check    = $preflightStatus
        postflight_seal_check   = $postflightStatus
        seal_error              = $sealErrorMsg
        stream_jsonl            = $streamPath
        final_markdown          = $finalPath
        stderr_log              = $stderrPath
        max_minutes             = if ($MaxMinutes -gt 0) { $MaxMinutes } else { $null }
        idle_timeout_sec        = if ($IdleTimeout -gt 0) { $IdleTimeout } else { $null }
        elapsed_sec             = $ElapsedSec
        pid                     = $ProcId
        updated_at_utc          = (Get-Date).ToUniversalTime().ToString("o")
        exit_code               = $ExitCodeVal
        backend_exit_code       = $BackendExitCodeVal
    }
    $jsonText = ($meta | ConvertTo-Json -Depth 5) + "`n"
    [System.IO.File]::WriteAllText($sessionMetaPath, $jsonText, $utf8NoBom)
}

if (-not $preflightSeal.ok) {
    $sealErrorMsg = $preflightSeal.error
    Write-SessionMeta -Sid $(if ($isResume) { $ResumeSessionId } else { "" }) -ProcId 0 -State "FAILED" -ExitCodeVal 3
    [Console]::Error.WriteLine($sealErrorMsg)
    exit 3
}

if ($DryRun) {
    $previewSid = if ($isResume) { $ResumeSessionId } else { "<pending-new-thread>" }
    $postflightStatus = "NOT_RUN"
    Write-SessionMeta -Sid $previewSid -ProcId 0 -State "DRY_RUN" -ExitCodeVal 0
    Write-Output "DRY_RUN_ROLE=$Role"
    Write-Output "DRY_RUN_WORKDIR=$resolvedWorkDir"
    Write-Output "DRY_RUN_CMD=$cmdArgLine"
    Write-Output "DRY_RUN_META=$sessionMetaPath"
    exit 0
}

if (Test-Path -LiteralPath $finalPath -PathType Leaf) {
    Remove-Item -LiteralPath $finalPath -Force -ErrorAction SilentlyContinue
}

$psi = [System.Diagnostics.ProcessStartInfo]::new()
$psi.FileName = "cmd.exe"
$psi.Arguments = $cmdArgLine
$psi.WorkingDirectory = $resolvedWorkDir
$psi.UseShellExecute = $false
$psi.RedirectStandardOutput = $true
$psi.StandardOutputEncoding = $utf8NoBom
$psi.CreateNoWindow = $true

$fs = [System.IO.FileStream]::new($streamPath, [System.IO.FileMode]::Create, [System.IO.FileAccess]::Write, [System.IO.FileShare]::ReadWrite)
$sw = [System.IO.StreamWriter]::new($fs, $utf8NoBom)
$sw.AutoFlush = $true

$detectedSid = if ($isResume) { $ResumeSessionId } else { "" }
$proc = [System.Diagnostics.Process]::Start($psi)
Write-SessionMeta -Sid $detectedSid -ProcId $proc.Id -State "RUNNING" -ExitCodeVal $null
Write-Output ("PULSEFORGE_" + $Role.ToUpperInvariant() + "_" + $Tag + "_PID=" + $proc.Id)
Write-Output ("PULSEFORGE_WORKDIR=" + $resolvedWorkDir)

$exitCode = 1
$timeoutReason = $null
$maxSec = if ($MaxMinutes -gt 0) { $MaxMinutes * 60.0 } else { 0.0 }
$idleSec = if ($IdleTimeout -gt 0) { [double]$IdleTimeout } else { 0.0 }
$swWatch = [System.Diagnostics.Stopwatch]::StartNew()
$lastActivitySec = 0.0

try {
    $readTask = $proc.StandardOutput.ReadLineAsync()
    while ($true) {
        $completed = $readTask.Wait(250)
        if ($completed) {
            $line = $readTask.Result
            if ($null -eq $line) {
                break
            }
            $lastActivitySec = $swWatch.Elapsed.TotalSeconds
            $sw.WriteLine($line)
            if ($line -match '"thread\.started"' -and $line -match '"thread_id"\s*:\s*"([^"]+)"') {
                $detectedSid = $Matches[1]
                Write-SessionMeta -Sid $detectedSid -ProcId $proc.Id -State "RUNNING" -ExitCodeVal $null
                Write-Output ("PULSEFORGE_SESSION_ID=" + $detectedSid)
            }
            if ($line -match '"turn\.started"' -or $line -match '"turn\.completed"') {
                Write-Output $line
            }
            $readTask = $proc.StandardOutput.ReadLineAsync()
        } else {
            $elapsedNow = $swWatch.Elapsed.TotalSeconds
            if ($maxSec -gt 0 -and $elapsedNow -ge $maxSec) {
                $timeoutReason = "TIMEOUT"
            } elseif ($idleSec -gt 0 -and ($elapsedNow - $lastActivitySec) -ge $idleSec) {
                $timeoutReason = "IDLE_TIMEOUT"
            }
            if ($null -ne $timeoutReason) {
                try {
                    & taskkill.exe /T /F /PID $proc.Id 2>$null | Out-Null
                } catch {
                    try {
                        $proc.Kill()
                    } catch {
                    }
                }
                break
            }
        }
    }
    if ($null -eq $timeoutReason) {
        $proc.WaitForExit()
        $exitCode = $proc.ExitCode
    } else {
        $exitCode = 124
    }
}
finally {
    $swWatch.Stop()
    $sw.Dispose()
    $fs.Dispose()
}

$elapsedFinal = [Math]::Round($swWatch.Elapsed.TotalSeconds, 2)
$backendExitFinal = if ($null -ne $timeoutReason) { 124 } else { $exitCode }

# Post-flight integrity & identity verification on sealed oracle before recording final state!
$postflightSeal = Invoke-SealVerify -PhaseLabel "POSTFLIGHT"
$identityError = $null
if ($postflightSeal.ok -and $preflightSeal.status -eq "VERIFIED") {
    if ($pinnedManifestSha -ne $postflightSeal.manifest_sha256) {
        $identityError = "[BLOCKED: SEAL_IDENTITY_CHANGED_DURING_RUN] manifest_sha256 changed between preflight ($pinnedManifestSha) and postflight ($($postflightSeal.manifest_sha256))."
    } elseif ($pinnedRootHash -ne $postflightSeal.root_hash) {
        $identityError = "[BLOCKED: SEAL_IDENTITY_CHANGED_DURING_RUN] root_hash changed between preflight ($pinnedRootHash) and postflight ($($postflightSeal.root_hash))."
    }
}

if ((-not $postflightSeal.ok) -or ($null -ne $identityError)) {
    $postflightStatus = "FAILED"
    $sealErrorMsg = if ($null -ne $identityError) { $identityError } else { $postflightSeal.error }
    Write-SessionMeta -Sid $detectedSid -ProcId $proc.Id -State "FAILED" -ExitCodeVal 3 -ElapsedSec $elapsedFinal -BackendExitCodeVal $backendExitFinal
    [Console]::Error.WriteLine($sealErrorMsg)
    exit 3
}

$postflightStatus = $postflightSeal.status
if ($null -ne $timeoutReason) {
    [Console]::Error.WriteLine("[BLOCKED: $timeoutReason] Process terminated after ${elapsedFinal}s.")
    Write-SessionMeta -Sid $detectedSid -ProcId $proc.Id -State $timeoutReason -ExitCodeVal 124 -ElapsedSec $elapsedFinal -BackendExitCodeVal $backendExitFinal
} else {
    Write-SessionMeta -Sid $detectedSid -ProcId $proc.Id -State $(if ($exitCode -eq 0) { "COMPLETED" } else { "FAILED" }) -ExitCodeVal $exitCode -ElapsedSec $elapsedFinal -BackendExitCodeVal $backendExitFinal
}

if (Test-Path -LiteralPath $finalPath) {
    $finalMsg = [System.IO.File]::ReadAllText($finalPath, $utf8NoBom)
    if (-not [string]::IsNullOrWhiteSpace($finalMsg)) {
        Write-Output "=== PULSEFORGE_FINAL_MESSAGE_START ==="
        Write-Output $finalMsg.TrimEnd()
        Write-Output "=== PULSEFORGE_FINAL_MESSAGE_END ==="
    }
}

Write-Output ("PULSEFORGE_" + $Role.ToUpperInvariant() + "_" + $Tag + "_EXIT_CODE=" + $exitCode)
exit $exitCode
