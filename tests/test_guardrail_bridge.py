import sys
from pathlib import Path

import pytest

REPO_ROOT = Path(__file__).resolve().parents[1]
if str(REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(REPO_ROOT))

from src.capabilities.guardrail_bridge import (
    GuardrailBridge,
    GuardrailOutcome,
    GuardrailViolationError,
)
from src.capabilities.skill_registry import SkillCapabilityRegistry


def test_bridge_passes_clean_payload_and_applies_sanitization():
    registry = SkillCapabilityRegistry()
    registry.register(
        name="docs.summarize",
        version="1.0.0",
        handler=lambda text: f"SUMMARY::{text}",
        aliases=("summarize",),
    )

    bridge = GuardrailBridge(
        registry=registry,
        pre_hooks=[lambda text: GuardrailOutcome(allowed=True, sanitized_value=text.strip())],
        post_hooks=[lambda output: (True, "", output.upper())],
    )

    result = bridge.invoke("summarize", "  clean operator note  ")
    assert result == "SUMMARY::CLEAN OPERATOR NOTE"


def test_bridge_fails_closed_on_pre_hook_violation():
    registry = SkillCapabilityRegistry()
    called = False

    def risky_handler(cmd: str) -> str:
        nonlocal called
        called = True
        return cmd

    registry.register(name="ops.execute", version="1.0.0", handler=risky_handler)
    bridge = GuardrailBridge(
        registry=registry,
        pre_hooks=[lambda cmd: (False, "blocked unsafe command")],
    )

    with pytest.raises(GuardrailViolationError, match="blocked unsafe command"):
        bridge.invoke("ops.execute", "DROP TABLE sessions;")

    assert called is False


def test_bridge_fails_closed_on_post_hook_violation():
    registry = SkillCapabilityRegistry()
    registry.register(
        name="intel.report",
        version="1.0.0",
        handler=lambda: {"claim": "unverified assertion", "source": None},
    )

    def truth_check(report: dict) -> bool:
        return bool(report.get("source"))

    bridge = GuardrailBridge(
        registry=registry,
        post_hooks=[truth_check],
    )

    with pytest.raises(GuardrailViolationError, match="post guardrail blocked"):
        bridge.invoke("intel.report")


def test_bridge_backward_compatible_without_hooks():
    registry = SkillCapabilityRegistry()
    registry.register(name="health.ping", version="1.0.0", handler=lambda: "pong")

    bridge = GuardrailBridge(registry=registry)
    assert bridge.invoke("health.ping") == "pong"