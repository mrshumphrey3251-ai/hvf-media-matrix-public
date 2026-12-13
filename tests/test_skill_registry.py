import sys
from pathlib import Path

import pytest

REPO_ROOT = Path(__file__).resolve().parents[1]
if str(REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(REPO_ROOT))

from src.capabilities.skill_registry import (
    CapabilityRegistryError,
    CapabilitySpec,
    DuplicateCapabilityError,
    IncompatibleCapabilityError,
    SkillCapabilityRegistry,
    UnknownCapabilityError,
)


def test_register_and_invoke_capability():
    registry = SkillCapabilityRegistry(platform_version="1.2.0")
    spec = registry.register(
        name="routing.intent_check",
        version="1.0.0",
        handler=lambda text: f"routed:{text.strip().lower()}",
        description="Routes incoming intent text.",
        tags=("routing", "core"),
        aliases=("route_intent",),
    )

    assert spec.name == "routing.intent_check"
    assert registry.has("routing.intent_check")
    assert registry.has("route_intent")
    assert registry.invoke("route_intent", "  Build Registry  ") == "routed:build registry"
    assert [c.name for c in registry.list_capabilities(tag="routing")] == ["routing.intent_check"]


def test_additive_registration_rejects_duplicate_without_overwriting():
    registry = SkillCapabilityRegistry()
    registry.register(name="memory.recall", version="1.0.0", handler=lambda: "v1")

    with pytest.raises(DuplicateCapabilityError):
        registry.register(name="memory.recall", version="2.0.0", handler=lambda: "v2")

    assert registry.invoke("memory.recall") == "v1"


def test_version_compatibility_enforced():
    registry = SkillCapabilityRegistry(platform_version="1.0.0")

    with pytest.raises(IncompatibleCapabilityError):
        registry.register(
            CapabilitySpec(
                name="swarm.distributed_sync",
                version="2.0.0",
                handler=lambda: "ok",
                min_platform_version="2.0.0",
            )
        )


def test_backward_compatible_legacy_handler_invocation():
    registry = SkillCapabilityRegistry()

    def legacy_zero_arg_hook():
        return "legacy-ok"

    def legacy_dict_hook(payload):
        return f"mode={payload.get('mode')}"

    registry.register(name="legacy.zero", version="0.9.0", handler=legacy_zero_arg_hook)
    registry.register(name="legacy.dict", version="0.9.0", handler=legacy_dict_hook)

    assert registry.invoke("legacy.zero", "extra-ignored-arg") == "legacy-ok"
    assert registry.invoke("legacy.dict", mode="safe") == "mode=safe"


def test_disable_enable_and_unknown_capability():
    registry = SkillCapabilityRegistry()
    registry.register(name="audit.check", version="1.0.0", handler=lambda: True)

    registry.set_enabled("audit.check", False)
    assert [c.name for c in registry.list_capabilities()] == []
    assert [c.name for c in registry.list_capabilities(include_disabled=True)] == ["audit.check"]

    with pytest.raises(CapabilityRegistryError):
        registry.invoke("audit.check")

    registry.set_enabled("audit.check", True)
    assert registry.invoke("audit.check") is True

    with pytest.raises(UnknownCapabilityError):
        registry.get("nonexistent.skill")