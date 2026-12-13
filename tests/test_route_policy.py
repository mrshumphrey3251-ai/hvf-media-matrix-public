import sys
from pathlib import Path

import pytest

REPO_ROOT = Path(__file__).resolve().parents[1]
if str(REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(REPO_ROOT))

from src.capabilities.audit_telemetry import AuditTelemetryRecorder
from src.capabilities.guardrail_bridge import GuardrailBridge
from src.capabilities.route_policy import RoutePolicyError, RoutePolicyResolver
from src.capabilities.routing_memory import CapabilityRouter, MemoryBoundaryStore
from src.capabilities.skill_registry import SkillCapabilityRegistry


def _build_stack(telemetry=None):
    registry = SkillCapabilityRegistry()
    registry.register(
        name="fast.handler",
        version="1.0.0",
        handler=lambda prompt, context=None: f"fast:{prompt}",
    )
    registry.register(
        name="general.handler",
        version="1.0.0",
        handler=lambda prompt, context=None: f"general:{prompt}",
    )
    registry.register(
        name="safe.fallback",
        version="1.0.0",
        handler=lambda prompt, context=None: f"fallback:{prompt}",
    )

    memory = MemoryBoundaryStore()
    memory.set_durable("mode", "sovereign")
    memory.set_session("secret_scratch", "do_not_leak")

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
    )
    return registry, memory, bridge, router, resolver


def test_priority_order_selects_lower_priority_number_first():
    _, _, _, _, resolver = _build_stack()

    resolver.add_policy_route(
        name="general_route",
        capability="general.handler",
        matcher=lambda prompt, ctx: "alert" in prompt.lower(),
        priority=50,
    )
    resolver.add_policy_route(
        name="urgent_route",
        capability="fast.handler",
        matcher=lambda prompt, ctx: "alert" in prompt.lower(),
        priority=10,
    )

    route_name, output = resolver.resolve_and_dispatch("system alert")
    assert route_name == "urgent_route"
    assert output == "fast:system alert"


def test_fallback_dispatches_when_no_route_matches_and_logs_telemetry():
    telemetry = AuditTelemetryRecorder()
    _, _, _, _, resolver = _build_stack(telemetry=telemetry)
    resolver.fallback_capability = "safe.fallback"

    resolver.add_policy_route(
        name="specific_route",
        capability="fast.handler",
        matcher=lambda prompt, ctx: "specific" in prompt.lower(),
        priority=10,
    )

    route_name, output = resolver.resolve_and_dispatch("unmatched request")
    assert route_name == "fallback"
    assert output == "fallback:unmatched request"

    dispatched = telemetry.by_kind("route_dispatched")
    assert len(dispatched) == 1
    assert dispatched[0].route_name == "fallback"
    assert dispatched[0].capability == "safe.fallback"


def test_fails_closed_when_no_route_matches_and_no_fallback_set():
    _, _, _, _, resolver = _build_stack()
    resolver.add_policy_route(
        name="only_fast",
        capability="fast.handler",
        matcher=lambda prompt, ctx: prompt == "exact",
        priority=1,
    )

    with pytest.raises(RoutePolicyError, match="No matching route found"):
        resolver.resolve_and_dispatch("other input")