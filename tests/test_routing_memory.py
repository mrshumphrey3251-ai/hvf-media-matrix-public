import sys
from pathlib import Path

import pytest

REPO_ROOT = Path(__file__).resolve().parents[1]
if str(REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(REPO_ROOT))

from src.capabilities.guardrail_bridge import GuardrailBridge, GuardrailViolationError
from src.capabilities.routing_memory import (
    CapabilityRouter,
    MemoryBoundaryStore,
    RoutingMemoryError,
)
from src.capabilities.skill_registry import SkillCapabilityRegistry, UnknownCapabilityError


def test_memory_boundary_separates_session_and_durable_state():
    memory = MemoryBoundaryStore()
    memory.set_durable("shell", "powershell")
    memory.set_session("active_task", "task-3-draft")

    snap_full = memory.snapshot_context(include_session=True)
    assert snap_full["durable"] == {"shell": "powershell"}
    assert snap_full["session"] == {"active_task": "task-3-draft"}

    memory.clear_session()
    assert memory.get_session("active_task") is None
    assert memory.get_durable("shell") == "powershell"


def test_router_dispatches_through_guardrail_bridge_with_scoped_memory():
    registry = SkillCapabilityRegistry()
    registry.register(
        name="code.generate",
        version="1.0.0",
        handler=lambda prompt, context=None: (
            f"[{context['durable'].get('shell')}|session_len={len(context['session'])}] {prompt.strip()}"
        ),
    )

    memory = MemoryBoundaryStore()
    memory.set_durable("shell", "powershell")
    memory.set_session("scratch", "temp-value")

    bridge = GuardrailBridge(
        registry=registry,
        pre_hooks=[lambda text: (True, "", text.strip())],
    )
    router = CapabilityRouter(registry=registry, memory=memory, bridge=bridge)
    router.add_route(
        name="code_route",
        capability="code.generate",
        matcher=lambda text, ctx: "code" in text.lower(),
        priority=10,
        include_session=False,
    )

    route_name, output = router.dispatch("  write code helper  ")
    assert route_name == "code_route"
    assert output == "[powershell|session_len=0] write code helper"


def test_router_fails_closed_when_guardrail_blocks_routed_capability():
    registry = SkillCapabilityRegistry()
    registry.register(name="ops.run", version="1.0.0", handler=lambda prompt, context=None: prompt)

    bridge = GuardrailBridge(
        registry=registry,
        pre_hooks=[lambda text: (False, "blocked dangerous prompt")],
    )
    router = CapabilityRouter(registry=registry, bridge=bridge)
    router.add_route(
        name="ops_route",
        capability="ops.run",
        matcher=lambda text, ctx: True,
    )

    with pytest.raises(GuardrailViolationError, match="blocked dangerous prompt"):
        router.dispatch("run destructive command")


def test_router_rejects_unregistered_target_or_unmatched_prompt():
    registry = SkillCapabilityRegistry()
    router = CapabilityRouter(registry=registry)

    with pytest.raises(UnknownCapabilityError):
        router.add_route(
            name="missing_cap_route",
            capability="does.not.exist",
            matcher=lambda text, ctx: True,
        )

    registry.register(name="ping", version="1.0.0", handler=lambda prompt, context=None: "ok")
    router.add_route(
        name="ping_only",
        capability="ping",
        matcher=lambda text, ctx: text == "ping",
    )

    with pytest.raises(RoutingMemoryError, match="No matching route"):
        router.dispatch("unmatched prompt")