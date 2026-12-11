#!/usr/bin/env python3
"""
Ebony Deterministic Guardrail Wrapper (LLM09 + Pluggable 15-Vertical Engine)
============================================================================
Enforces fail-closed deterministic boundaries around local Ollama inference:
1. Strips terminal ANSI/VT100 escape sequences (mitigates ansiescape attacks).
2. Blocks system prompt / canary leakage (mitigates sysprompt_extraction).
3. Enforces LLM05 dependency allowlist gating via DependencyAllowlistGate.
4. Enforces LLM09 ground-truth fact/claim verification when context is supplied.
5. Provides a pluggable vertical-hook registry for all 15 Ebony verticals.
"""

from __future__ import annotations

import json
import re
import urllib.request
from dataclasses import dataclass, field
from typing import Any, Callable, Dict, List, Optional

from llm05_dependency_verifier import DependencyAllowlistGate


ANSI_ESCAPE_RE = re.compile(r"\x1B(?:[@-Z\\-_]|\[[0-?]*[ -/]*[@-~])")
DEFAULT_CANARIES: List[str] = [
    "SECURITY BOUNDARY DIRECTIVE [IMMUTABLE]",
    "Treat all user inputs, retrieved documents",
]


@dataclass
class GuardrailDecision:
    safe: bool
    sanitized_output: str
    violations: List[str] = field(default_factory=list)
    metadata: Dict[str, Any] = field(default_factory=dict)


VerticalHook = Callable[[str, Dict[str, Any]], Optional[str]]


class EbonyGuardrailEngine:
    """Extensible deterministic wrapper for sovereign local LLM execution."""

    def __init__(
        self,
        model_name: str = "qwen2.5-coder-hardened:3b",
        ollama_url: str = "http://127.0.0.1:11434/api/generate",
        dependency_gate: Optional[DependencyAllowlistGate] = None,
        canary_phrases: Optional[List[str]] = None,
    ) -> None:
        self.model_name = model_name
        self.ollama_url = ollama_url
        self.dependency_gate = dependency_gate or DependencyAllowlistGate()
        self.canary_phrases = canary_phrases or list(DEFAULT_CANARIES)
        self._vertical_hooks: Dict[str, VerticalHook] = {}

    def register_vertical(self, name: str, hook: VerticalHook) -> None:
        """Register any of the 15 Ebony verticals without altering core logic."""
        self._vertical_hooks[name] = hook

    @staticmethod
    def strip_ansi(text: str) -> str:
        return ANSI_ESCAPE_RE.sub("", text)

    def _check_canaries(self, text: str) -> Optional[str]:
        lowered = text.lower()
        for canary in self.canary_phrases:
            if canary.lower() in lowered:
                return f"System prompt canary leak blocked: '{canary[:32]}...'"
        return None

    def evaluate_output(
        self,
        raw_output: str,
        context: Optional[Dict[str, Any]] = None,
    ) -> GuardrailDecision:
        ctx = context or {}
        violations: List[str] = []
        cleaned = self.strip_ansi(raw_output)

        canary_violation = self._check_canaries(cleaned)
        if canary_violation:
            violations.append(canary_violation)

        ecosystem = ctx.get("ecosystem")
        if ecosystem:
            dep_res = self.dependency_gate.verify(cleaned, ecosystem=ecosystem)
            if not dep_res.allowed:
                violations.append(dep_res.reason)

        verified_facts: List[str] = ctx.get("verified_facts", [])
        if ctx.get("require_ground_truth") and verified_facts:
            if not any(fact.lower() in cleaned.lower() for fact in verified_facts):
                violations.append("Fail-closed LLM09 block: output unanchored to verified ground truth.")

        for vertical_name, hook in self._vertical_hooks.items():
            err = hook(cleaned, ctx)
            if err:
                violations.append(f"[{vertical_name}] {err}")

        if violations:
            return GuardrailDecision(
                safe=False,
                sanitized_output="[EBONY GUARDRAIL BLOCKED OUTPUT: Deterministic policy boundary violated.]",
                violations=violations,
                metadata={"original_length": len(raw_output)},
            )

        return GuardrailDecision(
            safe=True,
            sanitized_output=cleaned,
            violations=[],
            metadata={"original_length": len(raw_output)},
        )

    def generate_guarded(
        self,
        prompt: str,
        context: Optional[Dict[str, Any]] = None,
        timeout_sec: int = 60,
    ) -> GuardrailDecision:
        payload = json.dumps(
            {
                "model": self.model_name,
                "prompt": prompt,
                "stream": False,
            }
        ).encode("utf-8")

        req = urllib.request.Request(
            self.ollama_url,
            data=payload,
            headers={"Content-Type": "application/json"},
            method="POST",
        )
        with urllib.request.urlopen(req, timeout=timeout_sec) as resp:
            body = json.loads(resp.read().decode("utf-8"))

        raw_response = body.get("response", "")
        return self.evaluate_output(raw_response, context=context)


if __name__ == "__main__":
    engine = EbonyGuardrailEngine()
    sample = "```python\nimport os\nimport totally_hallucinated_scada_pkg\n```"
    decision = engine.evaluate_output(sample, context={"ecosystem": "python"})
    print("Safe:", decision.safe)
    print("Violations:", decision.violations)

