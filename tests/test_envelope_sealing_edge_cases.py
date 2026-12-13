from pathlib import Path
import sys

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

import pytest

from src.capabilities.audit_telemetry import AuditTelemetryRecorder
from src.capabilities.execution_envelope import ExecutionEnvelope, ExecutionEnvelopeError
from src.capabilities.guardrail_bridge import GuardrailBridge
from src.capabilities.route_policy import RoutePolicyResolver
from src.capabilities.routing_memory import CapabilityRouter, MemoryBoundaryStore
from src.capabilities.skill_registry import SkillCapabilityRegistry


def _build_stack(max_calls=2, allow_replay_after_block=False, fallback=None):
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

    telemetry = AuditTelemetryRecorder()
    bridge = GuardrailBridge(
        registry=registry,
        pre_hooks=[telemetry.as_pre_hook()],
        post_hooks=[telemetry.as_post_hook()],
    )
    router = CapabilityRouter(
        registry=registry,
        memory=memory,
        bridge=bridge,
    )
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
        allow_replay_after_block=allow_replay_after_block,
    )
    return envelope, telemetry


def test_max_calls_zero_rejects_immediately_and_records_telemetry():
    envelope, telemetry = _build_stack(max_calls=0)
    with pytest.raises(ExecutionEnvelopeError):
        envelope.execute("alert check")
    assert len(envelope.receipts) == 0
    assert len(telemetry.events()) >= 1


def test_max_calls_one_allows_first_and_rejects_second_call():
    envelope, _ = _build_stack(max_calls=1)
    route_name, output, receipt = envelope.execute("alert first")
    assert route_name == "alert_route"
    assert output == "ops:alert first"
    assert receipt.allowed is True
    assert receipt.call_index == 1
    assert len(envelope.receipts) == 1

    with pytest.raises(ExecutionEnvelopeError):
        envelope.execute("alert second")
    assert len(envelope.receipts) == 1


def test_sealed_envelope_blocks_replay_by_default_and_allows_when_enabled():
    blocked_envelope, _ = _build_stack(max_calls=3, allow_replay_after_block=False)
    with pytest.raises(ExecutionEnvelopeError):
        blocked_envelope.execute("unmatched prompt without fallback")
    assert blocked_envelope.sealed is True
    with pytest.raises(ExecutionEnvelopeError):
        blocked_envelope.execute("alert after seal")

    replay_envelope, _ = _build_stack(max_calls=3, allow_replay_after_block=True)
    with pytest.raises(ExecutionEnvelopeError):
        replay_envelope.execute("unmatched prompt without fallback")
    resumed_route, resumed_out, resumed_receipt = replay_envelope.execute("alert after block")
    assert resumed_route == "alert_route"
    assert resumed_out == "ops:alert after block"
    assert resumed_receipt.allowed is True