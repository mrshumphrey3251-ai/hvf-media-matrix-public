from pathlib import Path
import sys

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

import pytest

from src.capabilities.audit_telemetry import AuditTelemetryRecorder
from src.capabilities.batch_orchestrator import BatchOrchestrator
from src.capabilities.guardrail_bridge import GuardrailBridge
from src.capabilities.ledger_auditor import LedgerAuditor
from src.capabilities.release_gate import ReleaseGate, ReleaseGateError
from src.capabilities.route_policy import RoutePolicyResolver
from src.capabilities.routing_memory import CapabilityRouter, MemoryBoundaryStore
from src.capabilities.skill_registry import SkillCapabilityRegistry


def _build_stack(fallback="safe.default", strict=True):
    telemetry = AuditTelemetryRecorder()
    registry = SkillCapabilityRegistry()
    registry.register(
        name="ops.alert",
        version="1.0.0",
        handler=lambda prompt, context=None: f"ops:{prompt}",
    )
    registry.register(
        name="safe.default",
        version="1.0.0",
        handler=lambda prompt, context=None: f"safe:{prompt}",
    )
    memory = MemoryBoundaryStore()
    memory.set_durable("env", "ebony-prod")
    bridge = GuardrailBridge(
        registry=registry,
        pre_hooks=[telemetry.as_pre_hook()],
        post_hooks=[telemetry.as_post_hook()],
    )
    router = CapabilityRouter(registry=registry, memory=memory, bridge=bridge)
    resolver = RoutePolicyResolver(
        router=router,
        registry=registry,
        bridge=bridge,
        telemetry=telemetry,
        fallback_capability=fallback,
    )
    resolver.add_policy_route(
        name="alert_route",
        capability="ops.alert",
        matcher=lambda prompt, ctx: "alert" in prompt.lower(),
        priority=10,
    )
    orchestrator = BatchOrchestrator(resolver=resolver, telemetry=telemetry)
    auditor = LedgerAuditor(strict=True)
    gate = ReleaseGate(
        orchestrator=orchestrator,
        telemetry=telemetry,
        auditor=auditor,
        strict=strict,
    )
    return orchestrator, auditor, gate


def test_pass_k_5_sequential_batch_and_ledger_audits():
    k = 5
    trial_results = []
    for trial in range(k):
        orchestrator, auditor, _ = _build_stack(fallback="safe.default", strict=True)
        summary = orchestrator.run_batch([f"trial-{trial} alert", f"trial-{trial} status"])
        report = auditor.audit_batch_run(summary=summary)
        trial_results.append(report.passed and summary.failed_count == 0)

    assert len(trial_results) == k
    assert all(trial_results)


def test_pass_k_5_release_gate_strict_repeatability():
    k = 5
    gate_outcomes = []
    for trial in range(k):
        _, _, gate = _build_stack(fallback="safe.default", strict=True)
        report = gate.evaluate([f"gate-{trial} alert check", f"gate-{trial} baseline check"])
        gate_outcomes.append(report.passed and all(chk.passed for chk in report.checks))

    assert len(gate_outcomes) == k
    assert all(gate_outcomes)


def test_release_gate_empty_probes_fails_closed_in_strict_mode():
    _, _, gate = _build_stack(fallback="safe.default", strict=True)
    with pytest.raises(ReleaseGateError):
        gate.evaluate([])