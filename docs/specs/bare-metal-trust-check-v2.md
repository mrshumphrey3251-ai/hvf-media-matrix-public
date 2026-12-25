# Bare-Metal Trust-Check Specification (v2.0)

**Status:** Public-Safe Baseline Specification
**Scope:** Hardware custody, memory integrity (ECC), and out-of-band (BMC/BIOS) authority verification
**Design Principle:** Intelligence and execution authority are decoupled. Trust is derived exclusively from reproducible, boot-time, artifact-backed evidence - never from marketing datasheets or vendor assertions.

---

## 1. Weighted Scoring Model & Decision Tiers

Total Score = **100 points** across four independent domains. A provider cannot offset a critical custody or authority failure with points from another domain.

| Tier | Score Range | Gate Override Rule | Operational Verdict |
| :--- | :--- | :--- | :--- |
| **PASS** | 85-100 pts | Zero `CRITICAL` gate failures | Cleared for production bare-metal workloads. |
| **HOLD** | 60-84 pts | Zero `CRITICAL` failures, >=1 `PARTIAL` artifact | Conditional staging only. Non-qualifying until missing evidence is supplied. |
| **FAIL** | 0-59 pts | **OR** any single `CRITICAL` gate failure | Rejected. Do not deploy authoritative or sensitive workloads. |

---

## 2. Evaluation Domains & Weighted Gates

### Domain A: Hardware Custody & Platform Identity (25 Points)

| Gate ID | Criterion | Weight | Critical | Required Evidence Artifact |
| :--- | :--- | :--- | :--- | :--- |
| **A.1** | Exact motherboard vendor, model, and PCB revision disclosed prior to provisioning | 10 pts | Yes | `dmidecode -t baseboard` (sanitized text) |
| **A.2** | CPU stepping and platform chipset match server-grade specifications | 8 pts | No | `lscpu` + `lspci -nn` output |
| **A.3** | Provisioned chassis serial / asset attestation matches delivery manifest | 7 pts | No | Signed delivery manifest + `dmidecode -t system` (redacted for public logs) |

### Domain B: Memory Integrity & Active ECC Verification (30 Points)

| Gate ID | Criterion | Weight | Critical | Required Evidence Artifact |
| :--- | :--- | :--- | :--- | :--- |
| **B.1** | Active multi-bit ECC mode confirmed in SMBIOS tables | 12 pts | Yes | `dmidecode -t 16` and `dmidecode -t 17` |
| **B.2** | OS kernel EDAC driver actively loaded and reporting valid DIMM channels | 10 pts | No | `edac-util -v` or `/sys/devices/system/edac/mc/mc*/` snapshot |
| **B.3** | Baseline zero-uncorrectable-error log state verified over initial boot cycle | 8 pts | No | `ipmitool sel list` (redacted header) |

### Domain C: BMC / Out-of-Band & BIOS Authority Boundary (30 Points)

| Gate ID | Criterion | Weight | Critical | Required Evidence Artifact |
| :--- | :--- | :--- | :--- | :--- |
| **C.1** | Dedicated, isolated BMC/IPMI credential rotation verified on handover | 12 pts | Yes | Credential rotation confirmation log (timestamped, no secrets) |
| **C.2** | BMC firmware and BIOS/UEFI version hashes disclosed | 10 pts | No | `ipmitool mc info` + `dmidecode -t bios` |
| **C.3** | Explicit provider policy on physical console, KVM, and OOB access revocation | 8 pts | No | Signed SLA/TOS clause reference or written attestation |

### Domain D: Reproducibility & Artifact Integrity (15 Points)

| Gate ID | Criterion | Weight | Critical | Required Evidence Artifact |
| :--- | :--- | :--- | :--- | :--- |
| **D.1** | Verification bundle includes SHA-256 checksums for every collected output | 8 pts | No | `SHA256SUMS.txt` |
| **D.2** | Timestamped collection metadata (UTC ISO-8601) and non-root capture disclosure | 7 pts | No | `manifest.json` |

---

## 3. Standardized Artifact Bundle Schema (`trust_check_manifest.json`)

```json
{
  "schema_version": "2.0.0",
  "bundle_id": "BMTC-YYYYMMDD-0001",
  "timestamp_utc": "2026-12-25T14:00:00Z",
  "platform": {
    "provider_tier": "dedicated_bare_metal",
    "baseboard_model": "<VENDOR_MODEL_REV>",
    "bios_version": "<VERSION_STRING>",
    "bmc_firmware": "<VERSION_STRING>"
  },
  "scores": {
    "domain_a_custody": 0,
    "domain_b_ecc": 0,
    "domain_c_authority": 0,
    "domain_d_integrity": 0,
    "total": 0
  },
  "critical_gate_failures": [],
  "verdict": "HOLD",
  "artifacts": [
    {
      "gate_id": "A.1",
      "filename": "baseboard_redacted.txt",
      "sha256": "<HEX_DIGEST>"
    },
    {
      "gate_id": "B.1",
      "filename": "ecc_dmidecode_redacted.txt",
      "sha256": "<HEX_DIGEST>"
    }
  ]
}
```

---

## 4. Extensibility Rules (Forward Compatibility)

1. **Additive Gate IDs Only:** Append new domains (`Domain E`, `Domain F`) without altering `A.1`-`D.2`.
2. **Strict Redaction Before Commit:** Scrub serials, LAN/overlay IPs, MACs, and credentials before public commits.
3. **Fail-Closed Default:** Missing or unsigned artifacts score `0` and cannot pass on verbal confirmation.
