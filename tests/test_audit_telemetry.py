import sys
from pathlib import Path

import pytest

REPO_ROOT = Path(__file__).resolve().parents[1]
if str(REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(REPO_ROOT))

from src.capabilities.audit_telemetry import AuditTelemetryRecorder
from src.capabilities.guardrail_bridge import GuardrailBridge, GuardrailViolationError
from src.capabilities.routing_memory import CapabilityRouter, MemoryBoundaryStore
from src.capabilities.skill_registry import SkillCapabilityRegistry


def test_recorder_logs_allowed_pre_and_post_guardrail_events():
    registry = SkillCapabilityRegistry()
    registry.register(
        name="text.upper",
        version="1.0.0",
        handler=lambda text, context=None: text.upper(),
    )

    recorder = AuditTelemetryRecorder()
    bridge = GuardrailBridge(
        registry=registry,
        pre_hooks=[recorder.as_pre_hook(lambda text: (True, "clean", text.strip()))],
        post_hooks=[recorder.as_post_hook(lambda out: (True, "safe", out))],
    )

    result = bridge.invoke("text.upper", "  ebony  ")
    assert result == "EBONY"

    allowed_events = recorder.by_kind("guardrail_allowed")
    assert len(allowed_events) == 2
    assert [ev.stage for ev in allowed_events] == ["pre", "post"]
    assert all(ev.capability == "text.upper" and ev.allowed is True for ev in allowed_events)


def test_recorder_logs_blocked_guardrail_event_on_violation():
    registry = SkillCapabilityRegistry()
    registry.register(name="exec.cmd", version="1.0.0", handler=lambda cmd: cmd)

    recorder = AuditTelemetryRecorder()
    bridge = GuardrailBridge(
        registry=registry,
        pre_hooks=[recorder.as_pre_hook(lambda cmd: (False, "forbidden token", cmd))],
    )

    with pytest.raises(GuardrailViolationError, match="forbidden token"):
        bridge.invoke("exec.cmd", "rm -rf /")

    blocked = recorder.by_kind("guardrail_blocked")
    assert len(blocked) == 1
    assert blocked[0].stage == "pre"
    assert blocked[0].capability == "exec.cmd"
    assert blocked[0].allowed is False
    assert "forbidden token" in blocked[0].reason


def test_recorder_tracks_router_selection_and_dispatch_with_scoped_memory():
    registry = SkillCapabilityRegistry()
    registry.register(
        name="status.report",
        version="1.0.0",
        handler=lambda prompt, context=None: f"{context['durable'].get('env')}:{prompt}",
    )

    memory = MemoryBoundaryStore()
    memory.set_durable("env", "prod")
    memory.set_session("scratch", "ephemeral")

    recorder = AuditTelemetryRecorder()
    bridge = GuardrailBridge(
        registry=registry,
        pre_hooks=[recorder.as_pre_hook()],
        post_hooks=[recorder.as_post_hook()],
    )
    router = CapabilityRouter(registry=registry, memory=memory, bridge=bridge)
    router.add_route(
        name="status_route",
        capability="status.report",
        matcher=recorder.wrap_matcher(
            route_name="status_route",
            capability="status.report",
            matcher=lambda prompt, ctx: "status" in prompt.lower(),
        ),
        include_session=False,
    )

    route_name, output = router.dispatch("check status")
    recorder.record_dispatch(route_name=route_name, capability="status.report", allowed=True)

    assert route_name == "status_route"
    assert output == "prod:check status"

    selected = recorder.by_kind("route_selected")
    assert len(selected) == 1
    assert selected[0].route_name == "status_route"
    assert selected[0].metadata["has_session"] is False
    assert selected[0].metadata["durable_keys"] == ["env"]

    dispatched = recorder.by_kind("route_dispatched")
    assert len(dispatched) == 1
    assert dispatched[0].capability == "status.report"

    recorder.clear()
    assert recorder.events() == []