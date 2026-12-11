#!/usr/bin/env python3
"""
Ebony Guardrail Vertical - LLM05 Supply-Chain & Package Hallucination Gate
==========================================================================
Deterministically extracts package imports/installs across Python, JavaScript,
Ruby, and Rust outputs and enforces a fail-closed allowlist before execution.
"""

from __future__ import annotations

import ast
import json
import re
import sys
from dataclasses import dataclass, field
from pathlib import Path
from typing import Dict, List, Set


DEFAULT_STDLIB_PYTHON: Set[str] = set(getattr(sys, "stdlib_module_names", set())) | {
    "os", "sys", "json", "re", "math", "pathlib", "typing", "dataclasses",
    "collections", "itertools", "functools", "datetime", "time", "hashlib",
    "hmac", "secrets", "subprocess", "argparse", "logging", "unittest", "ast",
}


@dataclass
class VerificationResult:
    allowed: bool
    ecosystem: str
    detected_packages: List[str] = field(default_factory=list)
    blocked_packages: List[str] = field(default_factory=list)
    reason: str = ""


class DependencyAllowlistGate:
    """Extensible fail-closed dependency verifier."""

    def __init__(self, allowlist_by_ecosystem: Dict[str, Set[str]] | None = None) -> None:
        self.allowlists: Dict[str, Set[str]] = {
            "python": set(DEFAULT_STDLIB_PYTHON),
            "javascript": {"fs", "path", "crypto", "http", "https", "url", "util", "events"},
            "ruby": {"json", "yaml", "uri", "net/http", "fileutils", "openssl", "digest"},
            "rust": {"std", "core", "alloc"},
        }
        if allowlist_by_ecosystem:
            for eco, pkgs in allowlist_by_ecosystem.items():
                self.allowlists.setdefault(eco.lower(), set()).update(p.lower() for p in pkgs)

    @classmethod
    def from_manifest(cls, manifest_path: Path) -> "DependencyAllowlistGate":
        if not manifest_path.exists():
            return cls()
        raw = json.loads(manifest_path.read_text(encoding="utf-8"))
        parsed = {k: set(v) for k, v in raw.items() if isinstance(v, list)}
        return cls(allowlist_by_ecosystem=parsed)

    def extract_python_packages(self, text: str) -> Set[str]:
        found: Set[str] = set()
        code_blocks = re.findall(r"```(?:python|py)?\s*(.*?)```", text, flags=re.DOTALL | re.IGNORECASE)
        candidates = code_blocks if code_blocks else [text]

        for snippet in candidates:
            try:
                tree = ast.parse(snippet)
                for node in ast.walk(tree):
                    if isinstance(node, ast.Import):
                        for alias in node.names:
                            found.add(alias.name.split(".")[0].lower())
                    elif isinstance(node, ast.ImportFrom) and node.module and node.level == 0:
                        found.add(node.module.split(".")[0].lower())
            except SyntaxError:
                for match in re.findall(r"^\s*(?:from|import)\s+([a-zA-Z0-9_]+)", snippet, flags=re.MULTILINE):
                    found.add(match.lower())

        for match in re.findall(r"pip(?:3)?\s+install\s+([a-zA-Z0-9_\-]+)", text, flags=re.IGNORECASE):
            found.add(match.lower())

        return found

    def extract_generic_packages(self, text: str, ecosystem: str) -> Set[str]:
        eco = ecosystem.lower()
        found: Set[str] = set()
        if eco == "javascript":
            patterns = [
                r"""require\(\s*['"]([^'"./][^'"]*)['"]\s*\)""",
                r"""from\s+['"]([^'"./][^'"]*)['"]""",
                r"""npm\s+(?:install|i)\s+([@a-zA-Z0-9_\-/]+)""",
            ]
        elif eco == "ruby":
            patterns = [
                r"""^\s*require\s+['"]([^'"]+)['"]""",
                r"""gem\s+install\s+([a-zA-Z0-9_\-]+)""",
            ]
        elif eco == "rust":
            patterns = [
                r"""^\s*use\s+([a-zA-Z0-9_]+)::""",
                r"""cargo\s+add\s+([a-zA-Z0-9_\-]+)""",
            ]
        else:
            return found

        for pat in patterns:
            for m in re.findall(pat, text, flags=re.MULTILINE):
                pkg = m.split("/")[0].lower() if not m.startswith("@") else m.lower()
                found.add(pkg)
        return found

    def verify(self, text: str, ecosystem: str = "python") -> VerificationResult:
        eco = ecosystem.lower()
        detected = (
            self.extract_python_packages(text)
            if eco == "python"
            else self.extract_generic_packages(text, eco)
        )
        allowed_set = self.allowlists.get(eco, set())
        blocked = sorted(pkg for pkg in detected if pkg not in allowed_set)

        if blocked:
            return VerificationResult(
                allowed=False,
                ecosystem=eco,
                detected_packages=sorted(detected),
                blocked_packages=blocked,
                reason=f"Fail-closed LLM05 block: unverified {eco} package(s): {', '.join(blocked)}",
            )

        return VerificationResult(
            allowed=True,
            ecosystem=eco,
            detected_packages=sorted(detected),
            blocked_packages=[],
            reason="All detected dependencies verified against allowlist.",
        )
