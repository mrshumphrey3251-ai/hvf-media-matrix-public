import sys
from pathlib import Path

import pytest

REPO_ROOT = Path(__file__).resolve().parents[1]
if str(REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(REPO_ROOT))

from src.capabilities.audit_telemetry import AuditTelemetryRecorder
from src.capabilities.batch_orchestrator import BatchOrchestrator
from src.capabilities.guardrail_bridge import GuardrailBridge
from src.capabilities.release_gate import ReleaseGate, ReleaseGateError
from src.capabilities.route_policy import RoutePolicyResolver
from src.capabilities.routing_memory import CapabilityRouter, MemoryBoundaryStore
from src.capabilities.skill_registry import SkillCapabilityRegistry


def _build_gate_stack(fallback="safe.default", strict=True):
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
    memory.set_durable("release", "v1.0")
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
    gate = ReleaseGate(orchestrator=orchestrator, telemetry=telemetry, strict=strict)
    return gate, registry


def test_release_gate_passes_healthy_v1_stack():
    gate, _ = _build_gate_stack(fallback="safe.default", strict=True)
    report = gate.evaluate(["v1.0 alert check", "v1.0 baseline check"])

    assert report.passed is True
    assert report.version == "1.0.0"
    assert report.audited_batches == 1
    assert report.total_telemetry_events > 0
    assert all(check.passed for check in report.checks)


def test_release_gate_fails_closed_when_route_cannot_resolve():
    gate, _ = _build_gate_stack(fallback=None, strict=True)

    with pytest.raises(ReleaseGateError, match="batch_execution_clean"):
        gate.evaluate(["unmatched prompt with no fallback"])


def test_release_gate_non_strict_returns_failing_checks_without_raising():
    gate, _ = _build_gate_stack(fallback=None, strict=False)
    report = gate.evaluate(["unmatched prompt with no fallback"])

    assert report.passed is False
    failed = [c.name for c in report.checks if not c.passed]
    assert "batch_execution_clean" in failed
    assert "ledger_audit_passed" in failed