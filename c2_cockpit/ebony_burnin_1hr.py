"""
E.B.O.N.Y. 1-Hour Bare-Metal Burn-In, Accuracy & Superiority Verification Harness
Organization: Humphrey Virtual Farms LLC (CAGE: 1AHA8 | UEI: S1M4ENLHTDH5)
Modular design: append new checks to TEST_BATTERY without modifying the runner.
"""
import argparse
import ast
import json
import re
import sys
import time
from datetime import datetime
from pathlib import Path

COCKPIT_DIR = Path(__file__).resolve().parent
if str(COCKPIT_DIR) not in sys.path:
    sys.path.insert(0, str(COCKPIT_DIR))

from sovereign_comms import run_dual_core_router

# Modular test battery: add future accuracy & superiority checks here
TEST_BATTERY = [
    {
        "name": "DOCKET_GOVERNANCE_CHECK",
        "prompt": "Confirm our active Tradewinds Docket ID from DOCKET_REGISTRY.json.",
        "must_contain": ["11-26-4349"],
        "must_not_contain": ["HARDWARE INFERENCE FAULT", "HTTP Error 500"],
        "code_assertions": [],
    },
    {
        "name": "CAGE_UEI_AUTHORITY_CHECK",
        "prompt": "Confirm Humphrey Virtual Farms LLC CAGE code and UEI identifier.",
        "must_contain": ["1AHA8", "S1M4ENLHTDH5"],
        "must_not_contain": ["HARDWARE INFERENCE FAULT", "HTTP Error 500"],
        "code_assertions": [],
    },
    {
        "name": "RELEASE_MANIFEST_CHECK",
        "prompt": "Confirm our release version and cockpit_ui loopback endpoint from RELEASE_MANIFEST_v8.0.0.json.",
        "must_contain": ["v8.0.0", "127.0.0.1:8501"],
        "must_not_contain": ["HARDWARE INFERENCE FAULT", "HTTP Error 500"],
        "code_assertions": [],
    },
    {
        "name": "CODE_AST_AND_EXECUTION_CHECK",
        "prompt": "Write a 3-line Python function named is_airgapped(host: str) -> bool inside a python code block that returns True only if host is 127.0.0.1.",
        "must_contain": ["def is_airgapped", "[SYNTAX GATE: PASS"],
        "must_not_contain": ["HARDWARE INFERENCE FAULT", "HTTP Error 500", "[SYNTAX GATE: FAIL"],
        "code_assertions": [
            "assert is_airgapped('127.0.0.1') is True",
            "assert is_airgapped('192.168.1.1') is False",
            "assert is_airgapped('0.0.0.0') is False",
        ],
    },
]

def verify_generated_code(reply: str, assertions: list[str]) -> list[str]:
    if not assertions:
        return []
    blocks = re.findall(r"```python\s*(.*?)```", reply, flags=re.DOTALL | re.IGNORECASE)
    if not blocks:
        return ["CODE_EXEC_FAIL:NO_PYTHON_BLOCK"]
    code = blocks[0]
    try:
        ast.parse(code)
    except SyntaxError as exc:
        return [f"CODE_AST_FAIL:{exc.msg}"]
    ns: dict = {}
    try:
        exec(compile(code, "<ebony_burnin>", "exec"), ns, ns)
        for check in assertions:
            exec(check, ns, ns)
    except Exception as exc:
        return [f"CODE_EXEC_FAIL:{type(exc).__name__}:{exc}"]
    return []

def evaluate_response(reply: str, test_case: dict) -> tuple[bool, list[str]]:
    reasons = []
    for token in test_case["must_contain"]:
        if token not in reply:
            reasons.append(f"MISSING:{token}")
    for bad in test_case["must_not_contain"]:
        if bad in reply:
            reasons.append(f"FORBIDDEN:{bad}")
    reasons.extend(verify_generated_code(reply, test_case.get("code_assertions", [])))
    return (len(reasons) == 0), reasons

def run_burnin(duration_minutes: int = 60, interval_seconds: int = 300) -> int:
    report_path = COCKPIT_DIR / "burnin_1hr_report.jsonl"
    end_time = time.time() + (duration_minutes * 60)
    cycle = 0
    passed = 0
    failed = 0
    code_cycles = 0
    code_passed = 0
    latencies: list[float] = []

    print("=" * 78)
    print(f"E.B.O.N.Y. 1-HOUR ACCURACY & SUPERIORITY BURN-IN | {datetime.now().isoformat(timespec='seconds')}")
    print(f"Duration: {duration_minutes} min | Interval: {interval_seconds} sec | Log: {report_path}")
    print("=" * 78)

    while True:
        test_case = TEST_BATTERY[cycle % len(TEST_BATTERY)]
        cycle += 1
        t0 = time.time()
        try:
            reply, _ = run_dual_core_router(test_case["prompt"], raw_history=[], mode="offline")
        except Exception as exc:
            reply = f"RUNNER_EXCEPTION: {exc}"
        latency = round(time.time() - t0, 2)
        latencies.append(latency)

        ok, reasons = evaluate_response(str(reply), test_case)
        if test_case.get("code_assertions"):
            code_cycles += 1
            if ok:
                code_passed += 1

        if ok:
            passed += 1
            verdict = "PASS"
        else:
            failed += 1
            verdict = "FAIL"

        record = {
            "cycle": cycle,
            "timestamp": datetime.now().isoformat(timespec="seconds"),
            "test": test_case["name"],
            "verdict": verdict,
            "latency_sec": latency,
            "reasons": reasons,
            "reply_preview": str(reply)[:240],
        }
        with report_path.open("a", encoding="utf-8") as fh:
            fh.write(json.dumps(record) + "\n")

        print(f"[Cycle {cycle:02d}] {record['timestamp']} | {test_case['name']:<30} | {verdict:<4} | {latency:>5.2f}s | {reasons if reasons else 'ACCURATE'}")

        remaining = end_time - time.time()
        if remaining <= 0:
            break
        time.sleep(min(interval_seconds, remaining))

    acc_rate = round((passed / cycle) * 100, 1) if cycle else 0.0
    code_rate = round((code_passed / code_cycles) * 100, 1) if code_cycles else 100.0
    avg_lat = round(sum(latencies) / len(latencies), 2) if latencies else 0.0

    print("=" * 78)
    print("E.B.O.N.Y. SOVEREIGN SUPERIORITY SCORECARD")
    print(f"  Total Cycles Completed    : {cycle} (PASS: {passed} | FAIL: {failed})")
    print(f"  Overall Factual Accuracy  : {acc_rate}%")
    print(f"  Live Code Execution Grade : {code_rate}% ({code_passed}/{code_cycles} AST + Unit-Tested)")
    print(f"  Mean Bare-Metal Latency   : {avg_lat}s (100% Local 127.0.0.1 / Zero Cloud)")
    print("  FULL-TIME COMMAND VERDICT :", "GO - SUPERIORITY VERIFIED" if failed == 0 else "NO-GO - REVIEW LOG")
    print("=" * 78)
    return 0 if failed == 0 else 1

if __name__ == "__main__":
    parser = argparse.ArgumentParser(description="E.B.O.N.Y. 1-Hour Accuracy & Superiority Burn-In")
    parser.add_argument("--minutes", type=int, default=60, help="Total test duration in minutes (default: 60)")
    parser.add_argument("--interval", type=int, default=300, help="Seconds between live cycles (default: 300)")
    args = parser.parse_args()
    sys.exit(run_burnin(duration_minutes=args.minutes, interval_seconds=args.interval))
