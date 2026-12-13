import sys
from pathlib import Path

import pytest

REPO_ROOT = Path(__file__).resolve().parents[1]
if str(REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(REPO_ROOT))

from src.capabilities.audit_telemetry import AuditTelemetryRecorder
from src.capabilities.execution_envelope import ExecutionEnvelope, ExecutionEnvelopeError
from src.capabilities.guardrail_bridge import GuardrailBridge
from src.capabilities.route_policy import RoutePolicyResolver
from src.capabilities.routing_memory import CapabilityRouter, MemoryBoundaryStore
from src.capabilities.skill_registry import SkillCapabilityRegistry


def _build_envelope(telemetry=None, max_calls=None, fallback=None):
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
        pre_hooks=[telemetry.as_pre_hook()] if telemetry else [],
        post_hooks=[telemetry.as_post_hook()] if telemetry else [],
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
    envelope = ExecutionEnvelope(
        resolver=resolver,
        telemetry=telemetry,
        max_calls=max_calls,
    )
    return envelope, resolver


def test_envelope_dispatches_and_records_receipt_with_telemetry():
    telemetry = AuditTelemetryRecorder()
    envelope, _ = _build_envelope(telemetry=telemetry)

    route_name, output, receipt = envelope.execute("power alert")
    assert route_name == "alert_route"
    assert output == "ops:power alert"
    assert receipt.allowed is True
    assert receipt.status == "succeeded"
    assert receipt.capability == "ops.alert"
    assert receipt.telemetry_events_after >= 2


def test_envelope_seals_after_blocked_call_and_rejects_replay():
    envelope, _ = _build_envelope(fallback=None)

    with pytest.raises(ExecutionEnvelopeError, match="No matching route found"):
        envelope.execute("unroutable input")

    assert envelope.sealed is True
    with pytest.raises(ExecutionEnvelopeError, match="sealed and cannot replay"):
        envelope.execute("power alert")


def test_envelope_enforces_max_calls_budget():
    envelope, _ = _build_envelope(max_calls=1)

    _, _, first_receipt = envelope.execute("power alert")
    assert first_receipt.call_index == 1

    with pytest.raises(ExecutionEnvelopeError, match="exceeded max_calls=1"):
        envelope.execute("second alert")