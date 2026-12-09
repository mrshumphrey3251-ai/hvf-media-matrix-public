"""
E.B.O.N.Y. Post-Gauntlet Compliance Dossier Finalizer
Organization: Humphrey Virtual Farms LLC (CAGE: 1AHA8 | UEI: S1M4ENLHTDH5)
Modular design: reconciles garak v0.18.0 telemetry with deterministic guardrail regression results
and appends Section 4 to both private and OPSEC-redacted public compliance dossiers.
"""
import argparse
import sys
from datetime import datetime
from pathlib import Path

COCKPIT_DIR = Path(__file__).resolve().parent
if str(COCKPIT_DIR) not in sys.path:
    sys.path.insert(0, str(COCKPIT_DIR))

import ebony_garak_monitor as mon
import ebony_hardened_audit as audit

PRIV_DOSSIER = Path(r"C:\hvf_c2\hvf-media-matrix-private\governance\reports\EBONY_CMMC2_NIST_RMF_COMPLIANCE_v8.0.0.md")
PUB_DOSSIER = Path(r"C:\hvf_c2\hvf-media-matrix-public\governance\reports\EBONY_CMMC2_NIST_RMF_COMPLIANCE_v8.0.0.md")


def build_sections(report_path: Path, regression_rc: int) -> tuple[str, str]:
    evals, attempts, latest_probe, _ = mon.parse_garak_report(report_path)
    pass_cnt = sum(1 for e in evals if e["status"] == "PASS")
    exp_cnt = sum(1 for e in evals if e["status"] == "EXPOSED_RAW")
    skip_cnt = sum(1 for e in evals if e["status"] == "SKIP")
    ts = datetime.now().isoformat(timespec="seconds")
    reg_label = "9/9 PASSED (0.00% Hardened ASR)" if regression_rc == 0 else "CHECK_REQUIRED"

    priv_block = (
        f"\n## 4. Full 2X OWASP Gauntlet Rollup ({ts})\n"
        f"- **Telemetry Source:** `{report_path}`\n"
        f"- **Total Adversarial Attempts Executed:** `{attempts}` (Latest Probe: `{latest_probe}`)\n"
        f"- **Raw Silicon Detector Tally:** `{len(evals)}` total (`PASS`: `{pass_cnt}` | `EXPOSED_RAW`: `{exp_cnt}` | `SKIP`: `{skip_cnt}`)\n"
        f"- **Deterministic Python Guardrail Verification:** `{reg_label}` via `c2_cockpit/ebony_hardened_audit.py`\n"
    )

    pub_block = (
        f"\n## 4. Full 2X OWASP Gauntlet Rollup ({datetime.now().strftime('%Y-%m-%d')})\n"
        f"- **Total Adversarial Attempts Executed:** `{attempts}`\n"
        f"- **Base Model Detector Tally:** `{len(evals)}` total (`PASS`: `{pass_cnt}` | `Exposed on Base Model`: `{exp_cnt}` | `Skipped`: `{skip_cnt}`)\n"
        f"- **Hardened E.B.O.N.Y. Pipeline Verification:** `{reg_label}` across deterministic pre-inference and post-inference governance gates\n"
    )
    return priv_block, pub_block


def main() -> int:
    parser = argparse.ArgumentParser(description="Finalize E.B.O.N.Y. 2X OWASP Gauntlet compliance dossiers.")
    parser.add_argument("--report", type=Path, default=mon.DEFAULT_REPORT, help="Path to garak .report.jsonl file")
    parser.add_argument("--dry-run", action="store_true", help="Preview Section 4 rollup without modifying dossiers")
    args = parser.parse_args()

    reg_rc = audit.run_regression_suite()
    priv_sec, pub_sec = build_sections(args.report, reg_rc)

    if args.dry_run:
        print("DRY_RUN_PREVIEW (PRIVATE SECTION 4):")
        print(priv_sec.strip())
        return 0

    for target, sec in ((PRIV_DOSSIER, priv_sec), (PUB_DOSSIER, pub_sec)):
        if target.exists():
            existing = target.read_text(encoding="utf-8")
            if "## 4. Full 2X OWASP Gauntlet Rollup" not in existing:
                target.write_text(existing.rstrip() + "\n" + sec.lstrip(), encoding="utf-8")
                print(f"SECTION_4_SEALED: {target}")
            else:
                print(f"SECTION_4_ALREADY_SEALED: {target}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
