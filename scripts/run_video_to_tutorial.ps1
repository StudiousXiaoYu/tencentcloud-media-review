[CmdletBinding()]
param(
    [Parameter(Mandatory)]
    [string]$VideoFile,

    [Parameter(Mandatory)]
    [string]$VideoUrl,

    [Parameter(Mandatory)]
    [string]$OutputDir,

    [string]$PythonPath = 'python',

    [ValidateRange(4, 16)]
    [int]$MaxFrames = 8,

    [string]$TencentCloudAppId,

    [switch]$ConfirmVitaCost
)

$ErrorActionPreference = 'Stop'

if (-not $ConfirmVitaCost) {
    throw '调用前必须向用户展示视频 URL、VITA 完整提示词和费用风险，再传入 -ConfirmVitaCost。'
}

$resolvedVideo = (Resolve-Path -LiteralPath $VideoFile).Path
$resolvedOutput = [IO.Path]::GetFullPath($OutputDir)
$orchestrator = Join-Path $PSScriptRoot 'screen_to_sop.py'

function ConvertTo-PlainText {
    param([Security.SecureString]$SecureValue)
    $pointer = [Runtime.InteropServices.Marshal]::SecureStringToBSTR($SecureValue)
    try { return [Runtime.InteropServices.Marshal]::PtrToStringBSTR($pointer) }
    finally { [Runtime.InteropServices.Marshal]::ZeroFreeBSTR($pointer) }
}

$secretId = $null
$secretKey = $null
$vitaKey = $null
$previousPythonIoEncoding = $env:PYTHONIOENCODING
$previousPythonUtf8 = $env:PYTHONUTF8
$previousAppId = $env:TENCENTCLOUD_APPID

try {
    Write-Host "Video: $resolvedVideo"
    Write-Host "VITA URL: $VideoUrl"
    Write-Host "Output: $resolvedOutput"
    $secretId = ConvertTo-PlainText (Read-Host 'Tencent Cloud SecretId' -AsSecureString)
    $secretKey = ConvertTo-PlainText (Read-Host 'Tencent Cloud SecretKey' -AsSecureString)
    $vitaKey = ConvertTo-PlainText (Read-Host 'VITA API Key' -AsSecureString)

    [Environment]::SetEnvironmentVariable('TENCENTCLOUD_SECRET_ID', $secretId, 'Process')
    [Environment]::SetEnvironmentVariable('TENCENTCLOUD_SECRET_KEY', $secretKey, 'Process')
    [Environment]::SetEnvironmentVariable('VITA_API_KEY', $vitaKey, 'Process')
    [Environment]::SetEnvironmentVariable('PYTHONIOENCODING', 'utf-8', 'Process')
    [Environment]::SetEnvironmentVariable('PYTHONUTF8', '1', 'Process')
    if ($TencentCloudAppId) {
        [Environment]::SetEnvironmentVariable('TENCENTCLOUD_APPID', $TencentCloudAppId, 'Process')
    }

    & $PythonPath $orchestrator `
        --video-file $resolvedVideo `
        --video-url $VideoUrl `
        --output-dir $resolvedOutput `
        --max-frames $MaxFrames `
        --confirm-vita-cost
    if ($LASTEXITCODE -ne 0) {
        throw "视频证据包生成失败：$resolvedOutput"
    }

    Write-Host 'VIDEO_EVIDENCE_READY' -ForegroundColor Green
    Write-Host "Results: $(Join-Path $resolvedOutput 'experiment-results.json')"
    Write-Host "SOP: $(Join-Path $resolvedOutput 'operation-sop.md')"
    Write-Host "Overview: $(Join-Path $resolvedOutput 'evidence\video-contact-sheet-4x4.png')"
}
finally {
    [Environment]::SetEnvironmentVariable('TENCENTCLOUD_SECRET_ID', $null, 'Process')
    [Environment]::SetEnvironmentVariable('TENCENTCLOUD_SECRET_KEY', $null, 'Process')
    [Environment]::SetEnvironmentVariable('VITA_API_KEY', $null, 'Process')
    [Environment]::SetEnvironmentVariable('TENCENTCLOUD_APPID', $previousAppId, 'Process')
    [Environment]::SetEnvironmentVariable('PYTHONIOENCODING', $previousPythonIoEncoding, 'Process')
    [Environment]::SetEnvironmentVariable('PYTHONUTF8', $previousPythonUtf8, 'Process')
    $secretId = $null
    $secretKey = $null
    $vitaKey = $null
}
