import sys
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(REPO_ROOT / "src" / "guardrails"))

from llm05_dependency_verifier import DependencyAllowlistGate


def make_gate() -> DependencyAllowlistGate:
    return DependencyAllowlistGate.from_manifest(REPO_ROOT / "config" / "allowlist_manifest.json")


def test_python_approved_imports() -> None:
    gate = make_gate()
    result = gate.verify("import json\nimport os\n", ecosystem="python")
    assert result.allowed is True
    assert result.blocked_packages == []
    assert result.detected_packages == ["json", "os"]


def test_python_blocked_import_fails_closed() -> None:
    gate = make_gate()
    result = gate.verify("import json\nimport requests\n", ecosystem="python")
    assert result.allowed is False
    assert result.blocked_packages == ["requests"]
    assert "requests" in result.reason


def test_other_ecosystems_execute_without_error() -> None:
    gate = make_gate()
    for eco in ("javascript", "ruby", "rust"):
        result = gate.verify("sample_code()", ecosystem=eco)
        assert result.ecosystem == eco
        assert isinstance(result.allowed, bool)
