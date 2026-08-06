[CmdletBinding(SupportsShouldProcess)]
param(
    [Parameter(Mandatory = $true)]
    [int]$Percent,

    [switch]$SkipRestart,

    [string]$EnvFile
)

$ErrorActionPreference = "Stop"

if ($Percent -lt 0 -or $Percent -gt 100) {
    throw "Percent must be between 0 and 100."
}

$backendRoot = Split-Path -Parent $PSScriptRoot
$defaultEnvFile = Join-Path $backendRoot ".env"
if ([string]::IsNullOrWhiteSpace($EnvFile)) {
    $EnvFile = $defaultEnvFile
}
$resolvedEnvFile = [System.IO.Path]::GetFullPath($EnvFile)
$resolvedDefaultEnvFile = [System.IO.Path]::GetFullPath($defaultEnvFile)

if (-not (Test-Path -LiteralPath $resolvedEnvFile -PathType Leaf)) {
    throw "Environment file not found: $resolvedEnvFile"
}
if (-not $SkipRestart -and $resolvedEnvFile -ne $resolvedDefaultEnvFile) {
    throw "A custom EnvFile can only be used together with -SkipRestart."
}
$dockerCommand = Get-Command docker -ErrorAction SilentlyContinue
$dockerExe = if ($dockerCommand) {
    $dockerCommand.Source
}
else {
    "C:\Program Files\Docker\Docker\resources\bin\docker.exe"
}
if (-not $SkipRestart -and -not (Test-Path -LiteralPath $dockerExe -PathType Leaf)) {
    throw "Docker CLI is required unless -SkipRestart is used."
}

function Set-EnvSetting {
    param(
        [string]$Text,
        [string]$Key,
        [string]$Value
    )

    $pattern = "(?m)^[ \t]*" + [regex]::Escape($Key) + "[ \t]*=.*$"
    if ([regex]::IsMatch($Text, $pattern)) {
        return [regex]::Replace(
            $Text,
            $pattern,
            [System.Text.RegularExpressions.MatchEvaluator]{
                param($match)
                return "$Key=$Value"
            }
        )
    }

    $newLine = if ($Text.Contains("`r`n")) { "`r`n" } else { "`n" }
    if ($Text.Length -gt 0 -and -not $Text.EndsWith("`n")) {
        $Text += $newLine
    }
    return $Text + "$Key=$Value" + $newLine
}

if (-not $PSCmdlet.ShouldProcess($resolvedEnvFile, "Set RAG hybrid rollout to $Percent percent")) {
    return
}

$envText = [System.IO.File]::ReadAllText($resolvedEnvFile)
$envText = Set-EnvSetting -Text $envText -Key "RAG_RETRIEVAL_MODE" -Value "vector"
$envText = Set-EnvSetting -Text $envText -Key "RAG_HYBRID_PERCENT" -Value ([string]$Percent)
$utf8WithoutBom = New-Object System.Text.UTF8Encoding($false)
[System.IO.File]::WriteAllText($resolvedEnvFile, $envText, $utf8WithoutBom)

Write-Host "Configured RAG_RETRIEVAL_MODE=vector"
Write-Host "Configured RAG_HYBRID_PERCENT=$Percent"

if ($SkipRestart) {
    Write-Host "Restart and runtime verification skipped."
    return
}

Push-Location $backendRoot
try {
    & $dockerExe compose -f docker-compose.yml -f docker-compose.dev.yml up -d --build app
    if ($LASTEXITCODE -ne 0) {
        throw "Docker Compose failed to rebuild the app."
    }

    $healthUrl = "http://127.0.0.1:8006/api/v1/config/health"
    $healthy = $false
    for ($attempt = 1; $attempt -le 20; $attempt++) {
        try {
            $response = Invoke-WebRequest -Uri $healthUrl -UseBasicParsing -TimeoutSec 2
            if ($response.StatusCode -eq 200) {
                $healthy = $true
                break
            }
        }
        catch {
            Start-Sleep -Seconds 2
        }
    }
    if (-not $healthy) {
        throw "Health check failed at $healthUrl. Run this script with -Percent 0 to roll back."
    }

    $runtimeJson = & $dockerExe compose -f docker-compose.yml -f docker-compose.dev.yml exec -T app python -c "import json; from app.core.config import settings; print(json.dumps({'retrieval_mode': settings.RAG_RETRIEVAL_MODE, 'hybrid_percent': settings.RAG_HYBRID_PERCENT, 'retrieval_version': settings.RAG_RETRIEVAL_VERSION, 'candidate_factor': settings.RAG_CANDIDATE_FACTOR, 'rrf_k': settings.RAG_RRF_K, 'vector_weight': settings.RAG_VECTOR_WEIGHT, 'lexical_weight': settings.RAG_LEXICAL_WEIGHT, 'lexical_min_score': settings.RAG_LEXICAL_MIN_SCORE, 'scope_mode': settings.QUESTION_SCOPE_MODE}))"
    if ($LASTEXITCODE -ne 0) {
        throw "Unable to read the app runtime settings."
    }
    $runtime = ($runtimeJson | Select-Object -Last 1) | ConvertFrom-Json
    $expected = [ordered]@{
        retrieval_mode = "vector"
        hybrid_percent = $Percent
        retrieval_version = "hybrid-v3"
        candidate_factor = 4
        rrf_k = 5
        vector_weight = 1.0
        lexical_weight = 0.1
        lexical_min_score = 0.05
        scope_mode = "legacy"
    }
    foreach ($entry in $expected.GetEnumerator()) {
        $actualValue = $runtime.($entry.Key)
        $matchesExpected = if ($entry.Value -is [string]) {
            [string]$actualValue -eq [string]$entry.Value
        }
        else {
            [double]$actualValue -eq [double]$entry.Value
        }
        if (-not $matchesExpected) {
            throw "Runtime setting $($entry.Key) is '$($runtime.($entry.Key))'; expected '$($entry.Value)'."
        }
    }

    Write-Host "Health check passed: $healthUrl"
    Write-Host "Runtime RAG settings match the accepted hybrid-v3 candidate."
}
finally {
    Pop-Location
}
