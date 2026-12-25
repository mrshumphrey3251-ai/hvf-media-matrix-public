param(
    [string]$ManifestPath = ".\trust_check_manifest.json",
    [int]$MinRationaleLength = 12,
    [bool]$RequireSignedRecorderChange = $true,
    [int]$MinSignatureLength = 16,
    [string]$ExpectedSchemaVersion = "2.0.1"
)

Set-StrictMode -Version Latest
$ErrorActionPreference = "Stop"

if (-not (Test-Path -LiteralPath $ManifestPath)) {
    throw "FAIL_HOLD: Manifest not found at $ManifestPath"
}

$raw = Get-Content -LiteralPath $ManifestPath -Raw
try {
    $manifest = $raw | ConvertFrom-Json
}
catch {
    throw "FAIL_HOLD: invalid manifest JSON: $($_.Exception.Message)"
}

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

    $trimmedRationale = $rationale.Trim()
    if ($trimmedRationale.Length -lt $MinRationaleLength) {
        throw "FAIL_HOLD: clearance_rationale must be at least $MinRationaleLength characters (got $($trimmedRationale.Length))."
    }
}

$recorderState = Get-OptionalPropertyValue -Object $manifest -Name "recorder_state"
$recorderContainer = $manifest
if ($null -eq $recorderState) {
    foreach ($containerName in @("recorder", "audit", "telemetry", "gate_policy")) {
        $container = Get-OptionalPropertyValue -Object $manifest -Name $containerName
        $candidate = Get-OptionalPropertyValue -Object $container -Name "recorder_state"
        if ($null -ne $candidate) {
            $recorderState = $candidate
            $recorderContainer = $container
            break
        }
    }
}

if ($recorderState -is [string] -and $recorderState.Trim().ToUpperInvariant() -eq "DISABLED") {
    if ($RequireSignedRecorderChange) {
        $record = Get-OptionalPropertyValue -Object $manifest -Name "signed_state_change_record"
        if ($null -eq $record) { $record = Get-OptionalPropertyValue -Object $recorderContainer -Name "signed_state_change_record" }
        if ($null -eq $record) { $record = Get-OptionalPropertyValue -Object $manifest -Name "recorder_state_change_signature" }
        if ($null -eq $record) { $record = Get-OptionalPropertyValue -Object $recorderContainer -Name "recorder_state_change_signature" }

        $hasValidSignature = $false
        if ($record -is [string]) {
            if (-not [string]::IsNullOrWhiteSpace($record) -and $record.Trim().Length -ge $MinSignatureLength) {
                $hasValidSignature = $true
            }
        }
        elseif ($null -ne $record) {
            $signer = Get-OptionalPropertyValue -Object $record -Name "signer"
            if ([string]::IsNullOrWhiteSpace([string]$signer)) { $signer = Get-OptionalPropertyValue -Object $record -Name "approved_by" }
            $sig = Get-OptionalPropertyValue -Object $record -Name "signature"
            if ([string]::IsNullOrWhiteSpace([string]$sig)) { $sig = Get-OptionalPropertyValue -Object $record -Name "sha256" }
            $recordId = Get-OptionalPropertyValue -Object $record -Name "record_id"

            if (-not [string]::IsNullOrWhiteSpace([string]$signer) -and
                -not [string]::IsNullOrWhiteSpace([string]$recordId) -and
                -not [string]::IsNullOrWhiteSpace([string]$sig) -and
                ([string]$sig).Trim().Length -ge $MinSignatureLength) {
                $hasValidSignature = $true
            }
        }

        if (-not $hasValidSignature) {
            throw "FAIL_HOLD: recorder_state is DISABLED without a valid signed state-change record (requires record_id, signer, and signature/sha256)."
        }
    }
}

# Enforce Ebony manifest v2.0.1 schema_version (fail-closed)
$schemaProp = $manifest.PSObject.Properties["schema_version"]
$actualSchema = if ($null -ne $schemaProp) { [string]$schemaProp.Value } else { "" }
if ([string]::IsNullOrWhiteSpace($actualSchema)) {
    throw "FAIL_HOLD: missing or blank schema_version (expected $ExpectedSchemaVersion)"
}
if ($actualSchema.Trim() -ne $ExpectedSchemaVersion.Trim()) {
    throw "FAIL_HOLD: schema_version mismatch '$($actualSchema.Trim())' (expected $ExpectedSchemaVersion)"
}

# Keep INFO_YABS telemetry explicitly non-scoring
$telemetryProp = $manifest.PSObject.Properties["telemetry_source"]
if ($null -ne $telemetryProp -and ([string]$telemetryProp.Value).Trim().ToUpperInvariant() -eq "INFO_YABS") {
    Write-Output "INFO: INFO_YABS telemetry is non-scoring"
}

Write-Output "PASS: trust_check_manifest.json rationale and recorder-state checks satisfied."