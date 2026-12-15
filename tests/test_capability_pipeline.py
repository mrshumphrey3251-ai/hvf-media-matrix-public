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


def test_bridge_sanitizes_input_and_blocks_disallowed_token():
    registry = SkillCapabilityRegistry()
    registry.register(
        name="ops.format_note",
        version="1.0.0",
        handler=lambda text: f"NOTE::{text}",
        aliases=("format_note",),
    )

    def _pre_hook(payload: str) -> GuardrailOutcome:
        cleaned = payload.strip()
        if "BLOCKED_TOKEN" in cleaned:
            return GuardrailOutcome(allowed=False, reason="blocked token detected")
        return GuardrailOutcome(allowed=True, sanitized_value=cleaned)

    def _post_hook(output: str):
        return (True, "", output.replace("NOTE::", "VERIFIED::"))

    bridge = GuardrailBridge(
        registry=registry,
        pre_hooks=[_pre_hook],
        post_hooks=[_post_hook],
    )

    assert bridge.invoke("format_note", "  shift handoff complete  ") == "VERIFIED::shift handoff complete"

    with pytest.raises(GuardrailViolationError):
        bridge.invoke("format_note", "contains BLOCKED_TOKEN")


def test_registry_and_bridge_persist_artifact_in_tmp_path(tmp_path: Path):
    registry = SkillCapabilityRegistry()
    artifact_file = tmp_path / "receipt_check.txt"

    def _write_receipt(value: str) -> str:
        target = artifact_file
        target.write_text(value, encoding="utf-8")
        return str(target)

    registry.register(
        name="audit.write_receipt",
        version="1.0.0",
        handler=_write_receipt,
        aliases=("write_receipt",),
    )

    bridge = GuardrailBridge(registry=registry)
    written_path = Path(bridge.invoke("write_receipt", "ok-state"))

    assert written_path == artifact_file
    assert written_path.read_text(encoding="utf-8") == "ok-state"
