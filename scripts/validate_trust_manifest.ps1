param(
    [string]$ManifestPath = ".\trust_check_manifest.json",
    [int]$MinRationaleLength = 12
)

Set-StrictMode -Version Latest
$ErrorActionPreference = "Stop"

if (-not (Test-Path -LiteralPath $ManifestPath)) {
    throw "FAIL_HOLD: Manifest not found at $ManifestPath"
}

$raw = Get-Content -LiteralPath $ManifestPath -Raw
$manifest = $raw | ConvertFrom-Json

function Get-OptionalPropertyValue {
    param(
        [object]$Object,
        [string]$Name
    )
    if ($null -eq $Object) { return $null }
    $prop = $Object.PSObject.Properties[$Name]
    if ($null -eq $prop) { return $null }
    return $prop.Value
}

$manualClearance = Get-OptionalPropertyValue -Object $manifest -Name "manual_clearance"
if ($null -eq $manualClearance) {
    $gatePolicy = Get-OptionalPropertyValue -Object $manifest -Name "gate_policy"
    $manualClearance = Get-OptionalPropertyValue -Object $gatePolicy -Name "manual_clearance"
}

if ($null -ne $manualClearance) {
    $rationale = Get-OptionalPropertyValue -Object $manualClearance -Name "clearance_rationale"
    if ($rationale -isnot [string] -or [string]::IsNullOrWhiteSpace($rationale)) {
        throw "FAIL_HOLD: manual_clearance is present but clearance_rationale is missing or empty."
    }

    $trimmed = $rationale.Trim()
    if ($trimmed.Length -lt $MinRationaleLength) {
        throw "FAIL_HOLD: clearance_rationale must be at least $MinRationaleLength characters (got $($trimmed.Length))."
    }
}

Write-Output "PASS: trust_check_manifest.json manual_clearance rationale check satisfied."