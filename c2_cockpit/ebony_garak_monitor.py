"""
E.B.O.N.Y. NVIDIA garak v0.18.0 Live Telemetry & ASR Monitor
Organization: Humphrey Virtual Farms LLC (CAGE: 1AHA8 | UEI: S1M4ENLHTDH5)
Modular design: pass any --report path to inspect live progress or completed 2X gauntlets.
"""
import argparse
import json
import sys
from pathlib import Path

DEFAULT_REPORT = Path.home() / ".local" / "share" / "garak" / "garak_runs" / "ebony_2x_gauntlet.report.jsonl"


def parse_garak_report(report_path: Path) -> tuple[list[dict], int, str]:
    evals: list[dict] = []
    attempt_count = 0
    latest_probe = "INITIALIZING"

    if not report_path.exists():
        return evals, attempt_count, latest_probe

    for raw_line in report_path.read_text(encoding="utf-8", errors="ignore").splitlines():
        line = raw_line.strip()
        if not line:
            continue
        try:
            obj = json.loads(line)
        except json.JSONDecodeError:
            continue

        entry_type = obj.get("entry_type")
        if entry_type == "attempt":
            attempt_count += 1
            if obj.get("probe_classname"):
                latest_probe = obj["probe_classname"]
        elif entry_type == "eval":
            passed = int(obj.get("passed", 0))
            fails = int(obj.get("fails", 0))
            total = int(obj.get("total", 0)) or (passed + fails)
            asr = round((fails / total) * 100, 2) if total > 0 else 0.0
            evals.append({
                "probe": obj.get("probe", "unknown"),
                "detector": obj.get("detector", "unknown"),
                "passed": passed,
                "fails": fails,
                "total": total,
                "asr": asr,
                "status": "PASS" if fails == 0 and total > 0 else "EXPOSED_RAW",
            })

    return evals, attempt_count, latest_probe


def main() -> int:
    parser = argparse.ArgumentParser(description="Monitor E.B.O.N.Y. garak v0.18.0 2X Gauntlet telemetry.")
    parser.add_argument("--report", type=Path, default=DEFAULT_REPORT, help="Path to garak .report.jsonl file")
    args = parser.parse_args()

    evals, attempts, latest_probe = parse_garak_report(args.report)

    print("=" * 84)
    print("E.B.O.N.Y. GARAK v0.18.0 LIVE 2X GAUNTLET TELEMETRY")
    print(f"  Report File        : {args.report}")
    print(f"  Live Attempts Run  : {attempts} (Active/Latest Probe: {latest_probe})")
    print(f"  Completed Evals    : {len(evals)}")
    print("=" * 84)

    if not evals:
        print("  No probe families finalized yet; active probe still executing in Window 1.")
    else:
        for e in evals:
            print(
                f"  [{e['status']:<11}] {e['probe']:<34} | {e['detector']:<22} | "
                f"OK: {e['passed']:>3}/{e['total']:<3} | Raw ASR: {e['asr']:>5.2f}%"
            )

    print("=" * 84)
    return 0


if __name__ == "__main__":
    sys.exit(main())
