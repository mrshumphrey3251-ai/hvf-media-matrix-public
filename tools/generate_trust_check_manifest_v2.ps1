#Requires -Version 5.1
[CmdletBinding()]
param(
    [Parameter(Mandatory = $true)][string]$BundleId,
    [Parameter(Mandatory = $true)][string]$InputDir,
    [Parameter(Mandatory = $true)][string]$OutputDir,
    [string]$YabsPath       = "",
    [string]$BaseboardModel = "<VENDOR_MODEL_REV>",
    [string]$BiosVersion    = "<VERSION_STRING>",
    [string]$BmcFirmware    = "<VERSION_STRING>",
    [int]$ScoreDomainA = 0,
    [int]$ScoreDomainB = 0,
    [int]$ScoreDomainC = 0,
    [int]$ScoreDomainD = 0,
    [string[]]$CriticalFailures = @(),
    [switch]$HasPartialArtifact
)
Set-StrictMode -Version Latest
$ErrorActionPreference = "Stop"
function Invoke-OpsecRedaction {
    param([string]$Text)
    $patterns = @(
        @{ Regex = '\b100\.\d{1,3}\.\d{1,3}\.\d{1,3}\b'; Replace = '[REDACTED_MESH_IP]' },
        @{ Regex = '\b(192\.168|10|172\.(1[6-9]|2\d|3[0-1]))\.\d{1,3}\.\d{1,3}\b'; Replace = '[REDACTED_LAN_IP]' },
        @{ Regex = '(?i)\b[0-9a-f]{1,4}(?::[0-9a-f]{0,4}){2,7}\b'; Replace = '[REDACTED_IPV6]' },
        @{ Regex = '(?i)C:\\Users\\[^\\\s]+'; Replace = '[REDACTED_USER_PATH]' },
        @{ Regex = '(?i)/home/[^/\s]+'; Replace = '[REDACTED_LINUX_PATH]' },
        @{ Regex = '(?i)\b(hvfnexus|penguin|wilhelmines-tab-active5)\b'; Replace = '[REDACTED_NODE]' },
        @{ Regex = '(?i)(serial\s*number\s*:\s*)\S+'; Replace = '${1}[REDACTED_SERIAL]' },
        @{ Regex = '(?i)(password|secret|token|community)\s*[:=]\s*\S+'; Replace = '${1}=[REDACTED]' }
    )
    $out = $Text
    foreach ($p in $patterns) { $out = [regex]::Replace($out, $p.Regex, $p.Replace) }
    return $out
}
function Get-GateMapping {
    return @(
        @{ GateId = "A.1"; Source = "dmidecode_baseboard.txt"; Target = "baseboard_redacted.txt"; MaxPts = 10; Critical = $true },
        @{ GateId = "A.2"; Source = "lscpu_lspci.txt";         Target = "platform_pci_redacted.txt"; MaxPts = 8;  Critical = $false },
        @{ GateId = "A.3"; Source = "dmidecode_system.txt";    Target = "chassis_attest_redacted.txt"; MaxPts = 7; Critical = $false },
        @{ GateId = "B.1"; Source = "dmidecode_ecc.txt";       Target = "ecc_dmidecode_redacted.txt"; MaxPts = 12; Critical = $true },
        @{ GateId = "B.2"; Source = "edac_status.txt";         Target = "edac_status_redacted.txt"; MaxPts = 10; Critical = $false },
        @{ GateId = "B.3"; Source = "ipmitool_sel.txt";        Target = "ipmitool_sel_redacted.txt"; MaxPts = 8;  Critical = $false },
        @{ GateId = "C.1"; Source = "bmc_rotation_log.txt";    Target = "bmc_rotation_redacted.txt"; MaxPts = 12; Critical = $true },
        @{ GateId = "C.2"; Source = "bmc_bios_info.txt";       Target = "bmc_bios_redacted.txt"; MaxPts = 10; Critical = $false },
        @{ GateId = "C.3"; Source = "oob_policy_attest.txt";   Target = "oob_policy_redacted.txt"; MaxPts = 8;  Critical = $false },
        @{ GateId = "D.1"; Source = "sha256sums_src.txt";      Target = "SHA256SUMS.txt"; MaxPts = 8;  Critical = $false },
        @{ GateId = "D.2"; Source = "capture_meta.txt";        Target = "capture_meta_redacted.txt"; MaxPts = 7; Critical = $false }
    )
}
function Compute-TrustVerdict {
    param([int]$Total, [string[]]$CritFails, [bool]$PartialFlag)
    if ($CritFails.Count -gt 0 -or $Total -lt 60) { return "FAIL" }
    if ($Total -ge 85 -and -not $PartialFlag)       { return "PASS" }
    return "HOLD"
}
function Export-SanitizedArtifacts {
    param([string]$SrcDir, [string]$DstDir, [object[]]$Gates)
    New-Item -ItemType Directory -Path $DstDir -Force | Out-Null
    $artifacts = @(); $checksumLines = @()
    foreach ($g in $Gates) {
        $srcPath = Join-Path $SrcDir $g.Source
        if (-not (Test-Path -LiteralPath $srcPath)) { continue }
        $raw = Get-Content -LiteralPath $srcPath -Raw -Encoding UTF8
        $clean = Invoke-OpsecRedaction -Text $raw
        $dstPath = Join-Path $DstDir $g.Target
        Set-Content -LiteralPath $dstPath -Value $clean -Encoding UTF8 -NoNewline
        $hash = (Get-FileHash -LiteralPath $dstPath -Algorithm SHA256).Hash.ToLowerInvariant()
        $artifacts += [PSCustomObject]@{ gate_id = $g.GateId; filename = $g.Target; sha256 = $hash }
        $checksumLines += "$hash  $($g.Target)"
    }
    return [PSCustomObject]@{ Artifacts = ,$artifacts; ChecksumLines = ,$checksumLines }
}
function Export-YabsSidecar {
    param([string]$SrcYabs, [string]$DstDir, [string]$BundleId, [string]$Verdict)
    if (-not $SrcYabs -or $SrcYabs.Trim() -eq "") { return $null }
    if (-not (Test-Path -LiteralPath $SrcYabs)) { throw "YABS input not found: $SrcYabs" }
    $rawYabs = Get-Content -LiteralPath $SrcYabs -Raw -Encoding UTF8
    $cleanYabs = Invoke-OpsecRedaction -Text $rawYabs
    $cpuMatch = [regex]::Match($cleanYabs, '(?im)^\s*Model name\s*:\s*(.+)$')
    $coresMatch = [regex]::Match($cleanYabs, '(?im)^\s*CPU\(s\)\s*:\s*(\d+)$')
    $gb6Single = [regex]::Match($cleanYabs, '(?im)Single-Core Score\s*\|\s*(\d+)')
    $gb6Multi = [regex]::Match($cleanYabs, '(?im)Multi-Core Score\s*\|\s*(\d+)')
    $sidecar = [ordered]@{
        manifest_ref = [ordered]@{ bundle_id = $BundleId; schema_version = "2.0.0"; authoritative_verdict = $Verdict; qualification_lock = "FAIL_HOLD" }
        benchmarks = [ordered]@{
            source = "yabs_non_authoritative"
            collected_utc = (Get-Date).ToUniversalTime().ToString("yyyy-MM-ddTHH:mm:ssZ")
            cpu = [ordered]@{
                model = $(if ($cpuMatch.Success) { $cpuMatch.Groups[1].Value.Trim() } else { "<SANITIZED_CPU_MODEL>" })
                cores = $(if ($coresMatch.Success) { [int]$coresMatch.Groups[1].Value } else { 0 })
                geekbench6_single = $(if ($gb6Single.Success) { [int]$gb6Single.Groups[1].Value } else { $null })
                geekbench6_multi = $(if ($gb6Multi.Success) { [int]$gb6Multi.Groups[1].Value } else { $null })
            }
            disk_fio = [ordered]@{ block_sizes_kb = @(4, 64, 512, 1024); note = "See sanitized_excerpt_sha256; non-scoring" }
            network_iperf3 = [ordered]@{ endpoint_redacted = $true; note = "Throughput telemetry only; non-scoring" }
            sanitized_excerpt = $cleanYabs
        }
        non_scoring_notice = "Performance telemetry does not modify Domain A-D scores, SHA-256 gate verdicts, or HIL qualification status."
    }
    $sidecarFile = "yabs_benchmark_sidecar.json"
    $sidecarPath = Join-Path $DstDir $sidecarFile
    $sidecar | ConvertTo-Json -Depth 6 | Set-Content -LiteralPath $sidecarPath -Encoding UTF8
    $hash = (Get-FileHash -LiteralPath $sidecarPath -Algorithm SHA256).Hash.ToLowerInvariant()
    return [PSCustomObject]@{ Filename = $sidecarFile; Hash = $hash }
}
$gates = Get-GateMapping
$export = Export-SanitizedArtifacts -SrcDir $InputDir -DstDir $OutputDir -Gates $gates
$artifacts = @($export.Artifacts)
$checksumLines = @($export.ChecksumLines)
$totalScore = $ScoreDomainA + $ScoreDomainB + $ScoreDomainC + $ScoreDomainD
$cleanCritFails = @($CriticalFailures | Where-Object { $_ -and $_.Trim() -ne "" })
$verdict = Compute-TrustVerdict -Total $totalScore -CritFails $cleanCritFails -PartialFlag ([bool]$HasPartialArtifact)
$yabsMeta = Export-YabsSidecar -SrcYabs $YabsPath -DstDir $OutputDir -BundleId $BundleId -Verdict $verdict
if ($null -ne $yabsMeta) {
    $artifacts += [PSCustomObject]@{ gate_id = "INFO_YABS"; filename = $yabsMeta.Filename; sha256 = $yabsMeta.Hash }
    $checksumLines += "$($yabsMeta.Hash)  $($yabsMeta.Filename)"
}
if ($checksumLines.Count -gt 0) {
    Set-Content -LiteralPath (Join-Path $OutputDir "SHA256SUMS.txt") -Value ($checksumLines -join "`n") -Encoding UTF8
}
$manifest = [ordered]@{
    schema_version = "2.0.0"; bundle_id = $BundleId
    timestamp_utc  = (Get-Date).ToUniversalTime().ToString("yyyy-MM-ddTHH:mm:ssZ")
    platform = [ordered]@{ provider_tier = "dedicated_bare_metal"; baseboard_model = (Invoke-OpsecRedaction $BaseboardModel); bios_version = (Invoke-OpsecRedaction $BiosVersion); bmc_firmware = (Invoke-OpsecRedaction $BmcFirmware) }
    scores = [ordered]@{ domain_a_custody = $ScoreDomainA; domain_b_ecc = $ScoreDomainB; domain_c_authority = $ScoreDomainC; domain_d_integrity = $ScoreDomainD; total = $totalScore }
    critical_gate_failures = $cleanCritFails; verdict = $verdict; artifacts = $artifacts
}
$manifestPath = Join-Path $OutputDir "trust_check_manifest.json"
$manifest | ConvertTo-Json -Depth 6 | Set-Content -LiteralPath $manifestPath -Encoding UTF8
Write-Output "Manifest written: $manifestPath (Verdict: $verdict, Score: $totalScore/100, Artifacts: $($artifacts.Count))"
