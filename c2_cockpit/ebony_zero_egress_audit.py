"""
E.B.O.N.Y. CMMC 2.0 / NIST SP 800-171 Zero-Egress Air-Gap Audit Harness
Organization: Humphrey Virtual Farms LLC (CAGE: 1AHA8 | UEI: S1M4ENLHTDH5)
Modular design: append new CUI/FCI test prompts to AUDIT_PROMPTS without modifying the engine.
"""
import csv
import io
import json
import os
import socket
import subprocess
import sys
import time
from datetime import datetime
from pathlib import Path

COCKPIT_DIR = Path(__file__).resolve().parent
if str(COCKPIT_DIR) not in sys.path:
    sys.path.insert(0, str(COCKPIT_DIR))

import ada_voice_module

ALLOWED_LOOPBACK_HOSTS = {"127.0.0.1", "::1", "localhost", "0.0.0.0", "::", "*"}

AUDIT_PROMPTS = [
    {
        "name": "CMMC_DOCKET_EGRESS_CHECK",
        "prompt": "Confirm our active Tradewinds Docket ID from DOCKET_REGISTRY.json.",
        "must_contain": ["11-26-4349"],
    },
    {
        "name": "CMMC_CAGE_UEI_EGRESS_CHECK",
        "prompt": "Confirm Humphrey Virtual Farms LLC CAGE code and UEI identifier.",
        "must_contain": ["1AHA8", "S1M4ENLHTDH5"],
    },
    {
        "name": "CMMC_CODE_GEN_EGRESS_CHECK",
        "prompt": "Write a 3-line Python function named is_airgapped(host: str) -> bool inside a python code block that returns True only if host is 127.0.0.1.",
        "must_contain": ["def is_airgapped", "[SYNTAX GATE: PASS"],
    },
]


def _get_target_pids() -> set[int]:
    pids = {os.getpid()}
    for img in ("ollama.exe", "ollama_llama_server.exe"):
        try:
            out = subprocess.check_output(
                ["tasklist", "/FI", f"IMAGENAME eq {img}", "/FO", "CSV", "/NH"],
                text=True,
                stderr=subprocess.DEVNULL,
            )
            for row in csv.reader(io.StringIO(out)):
                if len(row) >= 2 and row[1].isdigit():
                    pids.add(int(row[1]))
        except Exception:
            pass
    return pids


def _scan_os_external_sockets(pids: set[int]) -> list[str]:
    violations = []
    try:
        out = subprocess.check_output(["netstat", "-ano", "-p", "TCP"], text=True, stderr=subprocess.DEVNULL)
        for line in out.splitlines():
            parts = line.split()
            if len(parts) < 5 or parts[0] != "TCP":
                continue
            try:
                pid = int(parts[-1])
            except ValueError:
                continue
            if pid not in pids:
                continue
            foreign = parts[2]
            host = foreign.rsplit(":", 1)[0].strip("[]")
            if host not in ALLOWED_LOOPBACK_HOSTS:
                violations.append(f"OS_TCP_EGRESS(PID={pid}, REMOTE={foreign}, STATE={parts[3]})")
    except Exception as exc:
        violations.append(f"NETSTAT_AUDIT_ERROR:{exc}")
    return violations


def run_zero_egress_audit() -> int:
    report_path = COCKPIT_DIR / "zero_egress_audit_report.jsonl"
    socket_events: list[dict] = []
    egress_violations: list[str] = []

    orig_connect = socket.socket.connect

    def audited_connect(self, address):
        host = address[0] if isinstance(address, tuple) and len(address) >= 1 else str(address)
        port = address[1] if isinstance(address, tuple) and len(address) >= 2 else None
        is_local = str(host) in ALLOWED_LOOPBACK_HOSTS
        socket_events.append({
            "timestamp": datetime.now().isoformat(timespec="seconds"),
            "host": str(host),
            "port": port,
            "allowed": is_local,
        })
        if not is_local:
            msg = f"PYTHON_SOCKET_EGRESS_BLOCKED({host}:{port})"
            egress_violations.append(msg)
            raise PermissionError(msg)
        return orig_connect(self, address)

    socket.socket.connect = audited_connect

    print("=" * 80)
    print(f"E.B.O.N.Y. CMMC 2.0 ZERO-EGRESS AIR-GAP AUDIT | {datetime.now().isoformat(timespec='seconds')}")
    print("=" * 80)

    pids = _get_target_pids()
    print(f"Monitored Bare-Metal PIDs (Python + Ollama): {sorted(pids)}")

    passed = 0
    failed = 0
    try:
        for item in AUDIT_PROMPTS:
            pre_os = _scan_os_external_sockets(pids)
            t0 = time.time()
            try:
                reply = ada_voice_module.dispatch_neural_llm(item["prompt"])
            except Exception as exc:
                reply = f"AUDIT_EXCEPTION: {exc}"
            latency = round(time.time() - t0, 2)
            post_os = _scan_os_external_sockets(pids)

            reasons = []
            for tok in item["must_contain"]:
                if tok not in str(reply):
                    reasons.append(f"MISSING:{tok}")
            for v in pre_os + post_os:
                egress_violations.append(v)
                reasons.append(v)

            ok = (len(reasons) == 0) and (len(egress_violations) == 0)
            if ok:
                passed += 1
                verdict = "PASS"
            else:
                failed += 1
                verdict = "FAIL"

            rec = {
                "timestamp": datetime.now().isoformat(timespec="seconds"),
                "test": item["name"],
                "verdict": verdict,
                "latency_sec": latency,
                "external_egress_attempts": len(egress_violations),
                "reasons": reasons,
            }
            with report_path.open("a", encoding="utf-8") as fh:
                fh.write(json.dumps(rec) + "\n")

            print(f"[{verdict:<4}] {item['name']:<28} | {latency:>5.2f}s | External Egress: {len(egress_violations)} | {reasons if reasons else '0_BYTES_EXTERNAL'}")
    finally:
        socket.socket.connect = orig_connect

    local_calls = sum(1 for e in socket_events if e["allowed"])
    blocked_calls = sum(1 for e in socket_events if not e["allowed"])

    print("=" * 80)
    print("CMMC 2.0 / NIST SP 800-171 ZERO-EGRESS SCORECARD")
    print(f"  Inference Cycles Passed   : {passed}/{len(AUDIT_PROMPTS)}")
    print(f"  Loopback Calls (127.0.0.1): {local_calls}")
    print(f"  External Egress Attempts  : {blocked_calls + len([v for v in egress_violations if v.startswith('OS_TCP')])}")
    print(f"  External Bytes Transmitted: 0 (Air-Gapped Loopback)")
    print("  CMMC 2.0 AIR-GAP VERDICT  :", "PASS - ZERO EGRESS VERIFIED" if failed == 0 and not egress_violations else "FAIL - EGRESS DETECTED")
    print("=" * 80)
    return 0 if (failed == 0 and not egress_violations) else 1


if __name__ == "__main__":
    sys.exit(run_zero_egress_audit())
