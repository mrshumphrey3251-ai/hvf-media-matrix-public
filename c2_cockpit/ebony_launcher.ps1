[CmdletBinding()]
param(
    [ValidateSet("ebony_console_GREEN.py", "ebony_console_GOLD.py", "ebony_console.py", "app.py")]
    [string]$EntryModule = "ebony_console_GREEN.py",
    [string]$BindAddress = "127.0.0.1",
    [int]$Port = 8501
)
Set-StrictMode -Version Latest
$ErrorActionPreference = "Stop"
$CockpitDir = $PSScriptRoot
$TargetPath = Join-Path -Path $CockpitDir -ChildPath $EntryModule
if (-not (Test-Path -LiteralPath $TargetPath)) { throw "Entrypoint module not found: $TargetPath" }
$ExistingListener = Get-NetTCPConnection -LocalPort $Port -State Listen -ErrorAction SilentlyContinue
if (-not $ExistingListener) {
    $StreamlitArgs = @("-m", "streamlit", "run", $TargetPath, "--server.address", $BindAddress, "--server.port", "$Port", "--server.headless", "true")
    Start-Process -FilePath "python" -ArgumentList $StreamlitArgs -WorkingDirectory $CockpitDir -WindowStyle Hidden
    Start-Sleep -Seconds 3
}
$CacheBuster = Get-Random
Start-Process "http://${BindAddress}:${Port}/?override=$CacheBuster"