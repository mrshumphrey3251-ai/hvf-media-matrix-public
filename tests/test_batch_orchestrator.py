import sys
from pathlib import Path

import pytest

REPO_ROOT = Path(__file__).resolve().parents[1]
if str(REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(REPO_ROOT))

from src.capabilities.audit_telemetry import AuditTelemetryRecorder
from src.capabilities.batch_orchestrator import BatchOrchestrator, BatchOrchestratorError
from src.capabilities.guardrail_bridge import GuardrailBridge
from src.capabilities.route_policy import RoutePolicyResolver
from src.capabilities.routing_memory import CapabilityRouter, MemoryBoundaryStore
from src.capabilities.skill_registry import SkillCapabilityRegistry


def _build_orchestrator(max_steps=None, stop_on_error=True, fallback="safe.default"):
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
    memory.set_durable("cluster", "ebony-core")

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
    orchestrator = BatchOrchestrator(
        resolver=resolver,
        telemetry=telemetry,
        max_steps=max_steps,
        stop_on_error=stop_on_error,
    )
    return orchestrator, telemetry


def test_batch_orchestrator_runs_sequential_steps_with_receipts():
    orchestrator, _ = _build_orchestrator()

    summary = orchestrator.run_batch(["cpu alert", "status check"])
    assert summary.total_attempted == 2
    assert summary.succeeded_count == 2
    assert summary.failed_count == 0
    assert summary.halted_early is False
    assert summary.steps[0].route_name == "alert_route"
    assert summary.steps[0].output == "ops:cpu alert"
    assert summary.steps[1].route_name == "fallback"
    assert summary.steps[1].output == "safe:status check"
    assert all(step.receipt is not None for step in summary.steps)


def test_batch_orchestrator_halts_fail_closed_on_blocked_step():
    orchestrator, _ = _build_orchestrator(stop_on_error=True, fallback=None)

    with pytest.raises(BatchOrchestratorError, match="halted at step 2"):
        orchestrator.run_batch(["disk alert", "unroutable prompt", "memory alert"])

    assert len(orchestrator.runs) == 1
    assert orchestrator.runs[0].total_attempted == 2
    assert orchestrator.runs[0].succeeded_count == 1
    assert orchestrator.runs[0].failed_count == 1
    assert orchestrator.runs[0].halted_early is True


def test_batch_orchestrator_enforces_max_steps_budget():
    orchestrator, _ = _build_orchestrator(max_steps=2)

    with pytest.raises(BatchOrchestratorError, match="exceeding max_steps=2"):
        orchestrator.run_batch(["one alert", "two alert", "three alert"])