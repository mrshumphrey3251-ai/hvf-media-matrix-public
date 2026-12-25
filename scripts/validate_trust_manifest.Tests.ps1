Set-StrictMode -Version Latest
$ErrorActionPreference = "Stop"

$script:ScriptUnderTest = Join-Path $PSScriptRoot "validate_trust_manifest.ps1"
$script:PesterMajor = 3
$loadedPester = Get-Module -Name Pester | Sort-Object Version -Descending | Select-Object -First 1
if ($null -ne $loadedPester) {
    $script:PesterMajor = $loadedPester.Version.Major
}
else {
    $availPester = Get-Module -Name Pester -ListAvailable | Sort-Object Version -Descending | Select-Object -First 1
    if ($null -ne $availPester) {
        $script:PesterMajor = $availPester.Version.Major
    }
}

function Assert-ExitCodeNotZero {
    param([int]$Actual)
    if ($script:PesterMajor -ge 5) {
        $Actual | Should -Not -Be 0
    }
    else {
        $Actual | Should Not Be 0
    }
}

function Assert-ExitCodeZero {
    param([int]$Actual)
    if ($script:PesterMajor -ge 5) {
        $Actual | Should -Be 0
    }
    else {
        $Actual | Should Be 0
    }
}

function Assert-OutputMatch {
    param(
        [string]$Actual,
        [string]$Pattern
    )
    if ($script:PesterMajor -ge 5) {
        $Actual | Should -Match $Pattern
    }
    else {
        $Actual | Should Match $Pattern
    }
}

function Invoke-ValidatorSubprocess {
    param(
        [string]$ManifestPath,
        [int]$MinRationaleLength = 12,
        [int]$MinSignatureLength = 16
    )

    $psi = New-Object System.Diagnostics.ProcessStartInfo
    $psi.FileName = "powershell.exe"
    $psi.Arguments = "-NoProfile -ExecutionPolicy Bypass -File `"$($script:ScriptUnderTest)`" -ManifestPath `"$ManifestPath`" -MinRationaleLength $MinRationaleLength -MinSignatureLength $MinSignatureLength"
    $psi.RedirectStandardOutput = $true
    $psi.RedirectStandardError = $true
    $psi.UseShellExecute = $false
    $psi.CreateNoWindow = $true

    $proc = [System.Diagnostics.Process]::Start($psi)
    $stdout = $proc.StandardOutput.ReadToEnd()
    $stderr = $proc.StandardError.ReadToEnd()
    $proc.WaitForExit()

    return [PSCustomObject]@{
        ExitCode = $proc.ExitCode
        StdOut   = $stdout
        StdErr   = $stderr
    }
}

$script:TempRoot = Join-Path ([System.IO.Path]::GetTempPath()) ("ebony_pester_" + [Guid]::NewGuid().ToString("N"))
New-Item -ItemType Directory -Path $script:TempRoot -Force | Out-Null

try {
    Describe "validate_trust_manifest.ps1 fail-closed governance" {
        It "fails closed when the manifest file is missing" {
            $missingPath = Join-Path $script:TempRoot "does_not_exist.json"
            $res = Invoke-ValidatorSubprocess -ManifestPath $missingPath

            Assert-ExitCodeNotZero -Actual $res.ExitCode
            Assert-OutputMatch -Actual ($res.StdErr + $res.StdOut) -Pattern "FAIL_HOLD:"
        }

        It "fails closed when manual_clearance.clearance_rationale is blank" {
            $manifestPath = Join-Path $script:TempRoot "blank_rationale.json"
            '{"manual_clearance":{"clearance_rationale":"   "}}' | Set-Content -LiteralPath $manifestPath -NoNewline

            $res = Invoke-ValidatorSubprocess -ManifestPath $manifestPath

            Assert-ExitCodeNotZero -Actual $res.ExitCode
            Assert-OutputMatch -Actual ($res.StdErr + $res.StdOut) -Pattern "FAIL_HOLD:"
        }

        It "fails closed when manual_clearance.clearance_rationale is shorter than minimum length" {
            $manifestPath = Join-Path $script:TempRoot "short_rationale.json"
            '{"manual_clearance":{"clearance_rationale":"too short"}}' | Set-Content -LiteralPath $manifestPath -NoNewline

            $res = Invoke-ValidatorSubprocess -ManifestPath $manifestPath -MinRationaleLength 12

            Assert-ExitCodeNotZero -Actual $res.ExitCode
            Assert-OutputMatch -Actual ($res.StdErr + $res.StdOut) -Pattern "FAIL_HOLD:"
        }

        It "fails closed when recorder_state is DISABLED without a signed state-change record" {
            $manifestPath = Join-Path $script:TempRoot "disabled_unsigned.json"
            '{"schema_version":"2.0.1","recorder_state":"DISABLED","manual_clearance":{"clearance_rationale":"Witnessed HOLD verification pending"}}' | Set-Content -LiteralPath $manifestPath -NoNewline

            $res = Invoke-ValidatorSubprocess -ManifestPath $manifestPath

            Assert-ExitCodeNotZero -Actual $res.ExitCode
            Assert-OutputMatch -Actual ($res.StdErr + $res.StdOut) -Pattern "FAIL_HOLD:"
        }

        It "passes when recorder_state is DISABLED with a valid signed state-change record" {
            $manifestPath = Join-Path $script:TempRoot "disabled_signed.json"
            $payload = '{"schema_version":"2.0.1","recorder_state":"DISABLED","manual_clearance":{"clearance_rationale":"Witnessed HOLD verification pending"},"signed_state_change_record":{"record_id":"SCR-20261225-01","signer":"witness-operator","signature":"9f86d081884c7d659a2feaa0c55ad015a3bf4f1b2b0b822cd15d6c15b0f00a08"}}'
            $payload | Set-Content -LiteralPath $manifestPath -NoNewline

            $res = Invoke-ValidatorSubprocess -ManifestPath $manifestPath

            Assert-ExitCodeZero -Actual $res.ExitCode
            Assert-OutputMatch -Actual $res.StdOut -Pattern "PASS:"
        }

        It "fails closed when audit.recorder_state is DISABLED without a signed state-change record" {
            $manifestPath = Join-Path $script:TempRoot "audit_disabled_unsigned.json"
            $payload = '{"audit":{"recorder_state":"DISABLED"},"manual_clearance":{"clearance_rationale":"Witnessed HOLD verification pending"}}'
            $payload | Set-Content -LiteralPath $manifestPath -NoNewline

            $res = Invoke-ValidatorSubprocess -ManifestPath $manifestPath

            Assert-ExitCodeNotZero -Actual $res.ExitCode
            Assert-OutputMatch -Actual ($res.StdErr + $res.StdOut) -Pattern "FAIL_HOLD:"
        }

        It "passes when audit.recorder_state is DISABLED with a valid signed state-change record" {
            $manifestPath = Join-Path $script:TempRoot "audit_disabled_signed.json"
            $payload = '{"schema_version":"2.0.1","audit":{"recorder_state":"DISABLED","signed_state_change_record":{"record_id":"SCR-AUDIT-01","signer":"witness-operator","sha256":"9f86d081884c7d659a2feaa0c55ad015a3bf4f1b2b0b822cd15d6c15b0f00a08"}},"manual_clearance":{"clearance_rationale":"Witnessed HOLD verification pending"}}'
            $payload | Set-Content -LiteralPath $manifestPath -NoNewline

            $res = Invoke-ValidatorSubprocess -ManifestPath $manifestPath

            Assert-ExitCodeZero -Actual $res.ExitCode
            Assert-OutputMatch -Actual $res.StdOut -Pattern "PASS:"
        }

        It "fails closed when gate_policy.recorder_state is DISABLED without a signed state-change record" {
            $manifestPath = Join-Path $script:TempRoot "gate_policy_disabled_unsigned.json"
            $payload = '{"schema_version":"2.0.1","gate_policy":{"recorder_state":"DISABLED","manual_clearance":{"clearance_rationale":"Witnessed HOLD verification pending"}}}'
            $payload | Set-Content -LiteralPath $manifestPath -NoNewline

            $res = Invoke-ValidatorSubprocess -ManifestPath $manifestPath

            Assert-ExitCodeNotZero -Actual $res.ExitCode
            Assert-OutputMatch -Actual ($res.StdErr + $res.StdOut) -Pattern "FAIL_HOLD:"
        }

        It "passes when gate_policy.recorder_state is DISABLED with a valid signed state-change record" {
            $manifestPath = Join-Path $script:TempRoot "gate_policy_disabled_signed.json"
            $payload = '{"schema_version":"2.0.1","gate_policy":{"recorder_state":"DISABLED","manual_clearance":{"clearance_rationale":"Witnessed HOLD verification pending"},"signed_state_change_record":{"record_id":"SCR-GATE-01","approved_by":"witness-operator","signature":"9f86d081884c7d659a2feaa0c55ad015a3bf4f1b2b0b822cd15d6c15b0f00a08"}}}'
            $payload | Set-Content -LiteralPath $manifestPath -NoNewline

            $res = Invoke-ValidatorSubprocess -ManifestPath $manifestPath

            Assert-ExitCodeZero -Actual $res.ExitCode
            Assert-OutputMatch -Actual $res.StdOut -Pattern "PASS:"
        }

        It "fails closed when schema_version is missing" {
            $manifestPath = Join-Path $script:TempRoot "missing_schema.json"
            $payload = '{"recorder_state":"DISABLED","manual_clearance":{"clearance_rationale":"Witnessed HOLD verification pending"},"signed_state_change_record":{"record_id":"SCR-20261225-01","signer":"witness-operator","signature":"9f86d081884c7d659a2feaa0c55ad015a3bf4f1b2b0b822cd15d6c15b0f00a08"}}'
            $payload | Set-Content -LiteralPath $manifestPath -NoNewline

            $res = Invoke-ValidatorSubprocess -ManifestPath $manifestPath

            Assert-ExitCodeNotZero -Actual $res.ExitCode
            Assert-OutputMatch -Actual ($res.StdErr + $res.StdOut) -Pattern "FAIL_HOLD:"
        }

        It "fails closed when schema_version mismatches 2.0.1" {
            $manifestPath = Join-Path $script:TempRoot "schema_mismatch.json"
            $payload = '{"schema_version":"1.0.0","manual_clearance":{"clearance_rationale":"Witnessed HOLD verification pending"}}'
            $payload | Set-Content -LiteralPath $manifestPath -NoNewline

            $res = Invoke-ValidatorSubprocess -ManifestPath $manifestPath

            Assert-ExitCodeNotZero -Actual $res.ExitCode
            Assert-OutputMatch -Actual ($res.StdErr + $res.StdOut) -Pattern "schema_version mismatch"
        }

        It "keeps INFO_YABS telemetry non-scoring on valid 2.0.1 manifests" {
            $manifestPath = Join-Path $script:TempRoot "info_yabs_201.json"
            $payload = '{"schema_version":"2.0.1","telemetry_source":"INFO_YABS","recorder_state":"DISABLED","manual_clearance":{"clearance_rationale":"Witnessed HOLD verification pending"},"signed_state_change_record":{"record_id":"SCR-20261225-01","signer":"witness-operator","signature":"9f86d081884c7d659a2feaa0c55ad015a3bf4f1b2b0b822cd15d6c15b0f00a08"}}'
            $payload | Set-Content -LiteralPath $manifestPath -NoNewline

            $res = Invoke-ValidatorSubprocess -ManifestPath $manifestPath

            Assert-ExitCodeZero -Actual $res.ExitCode
            Assert-OutputMatch -Actual $res.StdOut -Pattern "INFO_YABS telemetry is non-scoring"
        }

        It "corrupt JSON fails closed with non-zero exit code" {
            $manifestPath = Join-Path $script:TempRoot "corrupt.json"
            '{not-json' | Set-Content -LiteralPath $manifestPath -NoNewline
            $res = Invoke-ValidatorSubprocess -ManifestPath $manifestPath
            Assert-ExitCodeNotZero -Actual $res.ExitCode
        }

        It "rejects numeric schema_version 2.01 as FAIL_HOLD" {
            $manifestPath = Join-Path $script:TempRoot "num_ver.json"
            $payload = '{"schema_version":2.01,"manual_clearance":{"clearance_rationale":"Witnessed HOLD verification pending"}}'
            $payload | Set-Content -LiteralPath $manifestPath -NoNewline
            $res = Invoke-ValidatorSubprocess -ManifestPath $manifestPath
            Assert-ExitCodeNotZero -Actual $res.ExitCode
            Assert-OutputMatch -Actual ($res.StdErr + $res.StdOut) -Pattern "FAIL_HOLD:"
        }

        It "fails closed on nested audit DISABLED with short signature" {
            $manifestPath = Join-Path $script:TempRoot "short_sig.json"
            $payload = '{"schema_version":"2.0.1","audit":{"recorder_state":"DISABLED","signed_state_change_record":{"record_id":"SCR-1","signer":"op","signature":"short"}},"manual_clearance":{"clearance_rationale":"Witnessed HOLD verification pending"}}'
            $payload | Set-Content -LiteralPath $manifestPath -NoNewline
            $res = Invoke-ValidatorSubprocess -ManifestPath $manifestPath
            Assert-ExitCodeNotZero -Actual $res.ExitCode
            Assert-OutputMatch -Actual ($res.StdErr + $res.StdOut) -Pattern "FAIL_HOLD:"
        }

        It "holds real BMTC-20261225-0001 artifact at FAIL_HOLD when present" {
            $realPath = Join-Path $PSScriptRoot "..\artifacts\trust_check\BMTC-20261225-0001\trust_check_manifest.json"
            if (-not (Test-Path -LiteralPath $realPath)) { return }
            $res = Invoke-ValidatorSubprocess -ManifestPath $realPath
            Assert-ExitCodeNotZero -Actual $res.ExitCode
            Assert-OutputMatch -Actual ($res.StdErr + $res.StdOut) -Pattern "FAIL_HOLD:"
        }
    }
}
finally {
    if ($script:TempRoot -and (Test-Path -LiteralPath $script:TempRoot)) {
        Remove-Item -LiteralPath $script:TempRoot -Recurse -Force
    }
}
