#!/usr/bin/env python3
"""
Truth-Boundary & Provenance Guard for Ebony Guardrail Suite
==============================================================
Enforces separation between verified facts, inferences, and recommendations,
and validates required provenance/boundary markers fail-closed without altering
existing guardrail modules.
"""

from __future__ import annotations

import json
import re
from dataclasses import dataclass, field
from typing import Any, Callable, Dict, List, Optional, Tuple


VALID_BOUNDARY_CLASSES = {"fact", "inference", "recommendation"}

UNVERIFIED_FACT_CLAIM_PATTERNS: Tuple[re.Pattern[str], ...] = (
    re.compile(r"\bproven\s+fact\b", re.IGNORECASE),
    re.compile(r"\bguaranteed\s+100%\b", re.IGNORECASE),
    re.compile(r"\bzero\s+risk\s+ever\b", re.IGNORECASE),
)


@dataclass
class TruthBoundaryResult:
    passed: bool
    violations: List[str] = field(default_factory=list)
    fact_count: int = 0
    inference_count: int = 0
    recommendation_count: int = 0

    def add_violation(self, reason: str) -> None:
        self.violations.append(reason)
        self.passed = False


BoundaryValidator = Callable[[Dict[str, Any], TruthBoundaryResult], None]


def _validate_boundary_claims(payload: Dict[str, Any], result: TruthBoundaryResult) -> None:
    claims = payload.get("claims")
    if claims is None:
        return
    if not isinstance(claims, list):
        result.add_violation("'claims' must be a list of boundary claim objects.")
        return

    for idx, item in enumerate(claims):
        if not isinstance(item, dict):
            result.add_violation(f"Claim at index {idx} must be an object.")
            continue

        boundary = str(item.get("boundary", "")).strip().lower()
        statement = str(item.get("statement", "")).strip()
        sources = item.get("sources")

        if boundary not in VALID_BOUNDARY_CLASSES:
            result.add_violation(
                f"Claim {idx} has invalid boundary '{boundary}'; expected one of {sorted(VALID_BOUNDARY_CLASSES)}."
            )
            continue

        if not statement:
            result.add_violation(f"Claim {idx} ({boundary}) is missing a non-empty 'statement'.")
            continue

        if boundary == "fact":
            result.fact_count += 1
            if not isinstance(sources, list) or not any(str(s).strip() for s in sources):
                result.add_violation(f"Fact claim {idx} requires at least one non-empty source reference.")
            for pat in UNVERIFIED_FACT_CLAIM_PATTERNS:
                if pat.search(statement):
                    result.add_violation(
                        f"Fact claim {idx} contains unverified absolute assertion matching '{pat.pattern}'."
                    )
        elif boundary == "inference":
            result.inference_count += 1
            assumptions = item.get("assumptions")
            if not isinstance(assumptions, list) or not any(str(a).strip() for a in assumptions):
                result.add_violation(f"Inference claim {idx} requires explicit 'assumptions' entries.")
        elif boundary == "recommendation":
            result.recommendation_count += 1
            rationale = str(item.get("rationale", "")).strip()
            if not rationale:
                result.add_violation(f"Recommendation claim {idx} requires explicit 'rationale'.")


def _validate_required_boundaries(payload: Dict[str, Any], result: TruthBoundaryResult) -> None:
    required_classes = payload.get("required_boundaries") or []
    if not isinstance(required_classes, list):
        result.add_violation("'required_boundaries' must be a list.")
        return

    present = {
        "fact": result.fact_count > 0,
        "inference": result.inference_count > 0,
        "recommendation": result.recommendation_count > 0,
    }
    for req in required_classes:
        key = str(req).strip().lower()
        if key in present and not present[key]:
            result.add_violation(f"Missing required truth boundary section: '{key}'.")


class TruthBoundaryGuard:
    """Extensible validator enforcing fact/inference/recommendation separation."""

    def __init__(self, validators: Optional[List[BoundaryValidator]] = None) -> None:
        self.validators: List[BoundaryValidator] = list(validators) if validators is not None else [
            _validate_boundary_claims,
            _validate_required_boundaries,
        ]

    def register_validator(self, validator: BoundaryValidator) -> None:
        self.validators.append(validator)

    def evaluate_payload(self, payload: Dict[str, Any]) -> TruthBoundaryResult:
        result = TruthBoundaryResult(passed=True)
        if not isinstance(payload, dict):
            result.add_violation("Boundary payload must be a JSON object.")
            return result

        for validator in self.validators:
            validator(payload, result)

        return result

    def evaluate_text(self, output: str, context: Optional[Dict[str, Any]] = None) -> TruthBoundaryResult:
        ctx = context or {}
        if not ctx.get("truth_boundary_required"):
            return TruthBoundaryResult(passed=True)

        try:
            parsed = json.loads(output)
        except Exception as exc:
            res = TruthBoundaryResult(passed=False)
            res.add_violation(f"Truth boundary check failed to parse JSON output: {exc}")
            return res

        if not isinstance(parsed, dict):
            res = TruthBoundaryResult(passed=False)
            res.add_violation("Truth boundary JSON output must be a top-level object.")
            return res

        merged_payload = dict(parsed)
        if "required_boundaries" not in merged_payload and "required_boundaries" in ctx:
            merged_payload["required_boundaries"] = ctx["required_boundaries"]

        return self.evaluate_payload(merged_payload)


_DEFAULT_GUARD = TruthBoundaryGuard()


def truth_boundary_hook(output: str, context: Dict[str, Any]) -> Optional[str]:
    """Hook compatible with EbonyGuardrailEngine vertical hook signature."""
    res = _DEFAULT_GUARD.evaluate_text(output, context)
    if res.passed:
        return None
    return "; ".join(res.violations)
