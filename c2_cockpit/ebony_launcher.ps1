[CmdletBinding()]
param(
    [ValidateSet("ebony_console_GREEN.py", "ebony_console_GOLD.py", "ebony_console.py", "app.py")]
    [string]$EntryModule = "ebony_console_GREEN.py",
    [string]$BindAddress = "127.0.0.1",
    [int]$Port = 8501,
    [int]$OllamaPort = 11434,
    [int]$ThreadCap = 1,
    [string]$OllamaKeepAlive = "15m",
    [switch]$ForceRestart
)
Set-StrictMode -Version Latest
$ErrorActionPreference = "Stop"

# Lock bare-metal thread caps and 100% local loopback AI with 15-min RAM auto-release
$env:OPENBLAS_NUM_THREADS = "$ThreadCap"
$env:OMP_NUM_THREADS = "$ThreadCap"
$env:MKL_NUM_THREADS = "$ThreadCap"
$env:OLLAMA_HOST = "${BindAddress}:${OllamaPort}"
$env:OLLAMA_KEEP_ALIVE = $OllamaKeepAlive

# Auto-wake local Ollama server on 127.0.0.1:11434 (uses ~40MB idle)
$OllamaListener = Get-NetTCPConnection -LocalPort $OllamaPort -State Listen -ErrorAction SilentlyContinue
if (-not $OllamaListener -and (Get-Command ollama -ErrorAction SilentlyContinue)) {
    Start-Process -FilePath "ollama" -ArgumentList "serve" -WindowStyle Hidden
    Start-Sleep -Seconds 3
}

$CockpitDir = $PSScriptRoot
$TargetPath = Join-Path -Path $CockpitDir -ChildPath $EntryModule
if (-not (Test-Path -LiteralPath $TargetPath)) { throw "Entrypoint module not found: $TargetPath" }

$ExistingListener = Get-NetTCPConnection -LocalPort $Port -State Listen -ErrorAction SilentlyContinue
if ($ForceRestart -and $ExistingListener) {
    $ExistingListener | Select-Object -ExpandProperty OwningProcess -Unique | ForEach-Object {
        if ($_ -gt 0) { Stop-Process -Id $_ -Force -ErrorAction SilentlyContinue }
    }
    Start-Sleep -Seconds 1
    $ExistingListener = $null
}

if (-not $ExistingListener) {
    $StreamlitArgs = @("-m", "streamlit", "run", $TargetPath, "--server.address", $BindAddress, "--server.port", "$Port", "--server.headless", "true")
    Start-Process -FilePath "python" -ArgumentList $StreamlitArgs -WorkingDirectory $CockpitDir -WindowStyle Hidden
    Start-Sleep -Seconds 3
}

$CacheBuster = Get-Random
Start-Process "http://${BindAddress}:${Port}/?override=$CacheBuster"
