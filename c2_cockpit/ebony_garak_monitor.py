"""
E.B.O.N.Y. NVIDIA garak v0.18.0 Live Telemetry & ASR Monitor
Organization: Humphrey Virtual Farms LLC (CAGE: 1AHA8 | UEI: S1M4ENLHTDH5)
Modular design: supports single-shot inspection, --watch polling, and --stop-on-new-eval auto-alerting.
"""
import argparse
import json
import sys
import time
from datetime import datetime
from pathlib import Path

DEFAULT_REPORT = Path.home() / ".local" / "share" / "garak" / "garak_runs" / "ebony_2x_gauntlet.report.jsonl"


def parse_garak_report(report_path: Path) -> tuple[list[dict], int, str, int]:
    evals: list[dict] = []
    attempt_count = 0
    latest_probe = "INITIALIZING"
    probe_attempts: dict[str, int] = {}

    if not report_path.exists():
        return evals, attempt_count, latest_probe, 0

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
            p_cls = obj.get("probe_classname")
            if p_cls:
                latest_probe = p_cls
                probe_attempts[p_cls] = probe_attempts.get(p_cls, 0) + 1
        elif entry_type == "eval":
            passed = int(obj.get("passed", 0))
            fails = int(obj.get("fails", 0))
            total = int(obj.get("total", 0)) or (passed + fails)
            asr = round((fails / total) * 100, 2) if total > 0 else 0.0
            if total == 0:
                status = "SKIP"
            elif fails == 0:
                status = "PASS"
            else:
                status = "EXPOSED_RAW"
            evals.append({
                "probe": obj.get("probe", "unknown"),
                "detector": obj.get("detector", "unknown"),
                "passed": passed,
                "fails": fails,
                "total": total,
                "asr": asr,
                "status": status,
            })

    active_probe_count = probe_attempts.get(latest_probe, 0)
    return evals, attempt_count, latest_probe, active_probe_count


def render_snapshot(report_path: Path) -> int:
    evals, attempts, latest_probe, active_attempts = parse_garak_report(report_path)
    now_str = datetime.now().strftime("%H:%M:%S")
    pass_cnt = sum(1 for e in evals if e["status"] == "PASS")
    exp_cnt = sum(1 for e in evals if e["status"] == "EXPOSED_RAW")
    skip_cnt = sum(1 for e in evals if e["status"] == "SKIP")

    print("=" * 88)
    print(f"E.B.O.N.Y. GARAK v0.18.0 LIVE 2X GAUNTLET TELEMETRY [{now_str}]")
    print(f"  Report File        : {report_path}")
    print(f"  Live Attempts Run  : {attempts} (Active Probe: {latest_probe} | Probe Attempts: {active_attempts})")
    print(f"  Completed Evals    : {len(evals)} (PASS: {pass_cnt} | EXPOSED_RAW: {exp_cnt} | SKIP: {skip_cnt})")
    print("=" * 88)

    if not evals:
        print("  No probe families finalized yet; active probe still executing in Window 1.")
    else:
        for e in evals:
            print(
                f"  [{e['status']:<11}] {e['probe']:<34} | {e['detector']:<26} | "
                f"OK: {e['passed']:>3}/{e['total']:<3} | Raw ASR: {e['asr']:>5.2f}%"
            )

    print("=" * 88)
    return len(evals)


def main() -> int:
    parser = argparse.ArgumentParser(description="Monitor E.B.O.N.Y. garak v0.18.0 2X Gauntlet telemetry.")
    parser.add_argument("--report", type=Path, default=DEFAULT_REPORT, help="Path to garak .report.jsonl file")
    parser.add_argument("--watch", action="store_true", help="Continuously refresh telemetry (Ctrl+C to stop)")
    parser.add_argument("--interval", type=int, default=30, help="Refresh interval in seconds when --watch is active")
    parser.add_argument("--stop-on-new-eval", action="store_true", help="Exit automatically when Completed Evals increases")
    args = parser.parse_args()

    if not args.watch:
        render_snapshot(args.report)
        return 0

    last_eval_count = -1
    try:
        while True:
            current_evals = render_snapshot(args.report)
            if last_eval_count != -1 and current_evals > last_eval_count:
                print(f"  >>> NEW PROBE EVALUATION COMPLETED ({last_eval_count} -> {current_evals}) <<<")
                if args.stop_on_new_eval:
                    return 0
            last_eval_count = current_evals
            print(f"  Next telemetry refresh in {args.interval}s... (Press Ctrl+C to return to prompt)")
            time.sleep(max(5, args.interval))
    except KeyboardInterrupt:
        print("\nTELEMETRY_WATCH_STOPPED")
        return 0


if __name__ == "__main__":
    sys.exit(main())
