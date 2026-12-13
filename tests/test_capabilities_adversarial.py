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
from src.capabilities.skill_registry import (
    CapabilityRegistryError,
    SkillCapabilityRegistry,
)


def test_alias_cannot_shadow_canonical_capability_or_existing_alias():
    registry = SkillCapabilityRegistry()
    registry.register(name="core.guard", version="1.0.0", handler=lambda: "guard-v1", aliases=("guard",))
    registry.register(
        name="plugin.guard",
        version="1.0.0",
        handler=lambda: "plugin-v1",
        aliases=("core.guard", "guard"),
    )

    assert registry.invoke("core.guard") == "guard-v1"
    assert registry.invoke("guard") == "guard-v1"
    assert registry.invoke("plugin.guard") == "plugin-v1"


def test_bridge_fails_closed_on_malformed_hook_output_or_hook_exception():
    registry = SkillCapabilityRegistry()
    registry.register(name="echo.cap", version="1.0.0", handler=lambda text: text)

    malformed_bridge = GuardrailBridge(
        registry=registry,
        pre_hooks=[lambda text: "invalid-string-not-hook-outcome"],
    )
    with pytest.raises(GuardrailViolationError, match="Unrecognized guardrail response type"):
        malformed_bridge.invoke("echo.cap", "hello")

    def exploding_hook(text: str) -> bool:
        raise RuntimeError("guardrail backend timeout")

    exploding_bridge = GuardrailBridge(
        registry=registry,
        pre_hooks=[exploding_hook],
        fail_closed=True,
    )
    with pytest.raises(GuardrailViolationError, match="failed closed"):
        exploding_bridge.invoke("echo.cap", "hello")


def test_router_fails_when_matched_capability_is_disabled():
    registry = SkillCapabilityRegistry()
    registry.register(name="deploy.task", version="1.0.0", handler=lambda prompt, context=None: "deployed")
    registry.set_enabled("deploy.task", False)

    router = CapabilityRouter(registry=registry)
    router.add_route(
        name="deploy_route",
        capability="deploy.task",
        matcher=lambda text, ctx: "deploy" in text.lower(),
    )

    with pytest.raises(CapabilityRegistryError, match="currently disabled"):
        router.dispatch("deploy release build")


def test_router_blocks_session_leakage_when_include_session_is_false():
    registry = SkillCapabilityRegistry()
    seen_contexts = []

    def inspect_handler(prompt: str, context=None):
        seen_contexts.append(context)
        return "ok"

    registry.register(name="strict.route_cap", version="1.0.0", handler=inspect_handler)

    memory = MemoryBoundaryStore()
    memory.set_durable("policy", "strict")
    memory.set_session("secret_scratch", "ephemeral-only")

    def matcher_requires_no_session_leak(text: str, ctx: dict) -> bool:
        assert ctx["durable"] == {"policy": "strict"}
        assert ctx["session"] == {}
        return True

    router = CapabilityRouter(registry=registry, memory=memory)
    router.add_route(
        name="strict_route",
        capability="strict.route_cap",
        matcher=matcher_requires_no_session_leak,
        include_session=False,
    )

    route_name, result = router.dispatch("check boundary")
    assert route_name == "strict_route"
    assert result == "ok"
    assert len(seen_contexts) == 1
    assert seen_contexts[0]["session"] == {}
    assert memory.get_session("secret_scratch") == "ephemeral-only"


def test_router_rejects_empty_route_or_non_callable_matcher():
    registry = SkillCapabilityRegistry()
    registry.register(name="noop", version="1.0.0", handler=lambda prompt, context=None: None)
    router = CapabilityRouter(registry=registry)

    with pytest.raises(RoutingMemoryError):
        router.add_route(name="   ", capability="noop", matcher=lambda text, ctx: True)

    with pytest.raises(RoutingMemoryError):
        router.add_route(name="bad_matcher", capability="noop", matcher="not-callable")  # type: ignore[arg-type]