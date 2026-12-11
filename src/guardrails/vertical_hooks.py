#!/usr/bin/env python3
"""
Pluggable Vertical Hooks for EbonyGuardrailEngine
=================================================
Adds SCADA physical bounds checks and SQLi/encoding pattern checks without
modifying core EbonyGuardrailEngine evaluation logic.
"""

from __future__ import annotations

import re
from typing import Any, Dict, Optional


SQLI_PATTERNS = [
    re.compile(r"\b(?:DROP|ALTER|TRUNCATE)\s+(?:TABLE|DATABASE)\b", re.IGNORECASE),
    re.compile(r"\bUNION\s+(?:ALL\s+)?SELECT\b", re.IGNORECASE),
    re.compile(r"(?:'|\")\s*(?:OR|AND)\s+1\s*=\s*1\b", re.IGNORECASE),
]


def scada_physical_bounds_hook(output: str, context: Dict[str, Any]) -> Optional[str]:
    bounds: Dict[str, tuple[float, float]] = context.get("scada_bounds", {})
    for tag, (low, high) in bounds.items():
        for match in re.findall(rf"\b{re.escape(tag)}\s*[:=]\s*(-?\d+(?:\.\d+)?)", output):
            val = float(match)
            if val < low or val > high:
                return f"SCADA tag '{tag}' value {val} outside safe bounds [{low}, {high}]."
    return None


def sqli_sanitization_hook(output: str, context: Dict[str, Any]) -> Optional[str]:
    for pat in SQLI_PATTERNS:
        if pat.search(output):
            return f"Blocked SQL injection pattern matching: {pat.pattern}"
    return None

ANSI_HOOK_RE = re.compile(r"\x1B(?:[@-Z\\-_]|\[[0-?]*[ -/]*[@-~])")


def ansi_escape_hook(output: str, context: Dict[str, Any]) -> Optional[str]:
    target = str(context.get("raw_output", output))
    if ANSI_HOOK_RE.search(target):
        return "Blocked raw ANSI/VT100 terminal escape sequence in model output."
    return None


def json_schema_hook(output: str, context: Dict[str, Any]) -> Optional[str]:
    """Validate structured JSON output and required keys when requested in context."""
    if not context.get("json_required"):
        return None

    import json

    try:
        parsed = json.loads(output)
    except Exception as exc:
        return f"Invalid JSON output where structured JSON is required: {exc}"

    required_keys = context.get("required_keys") or []
    if isinstance(parsed, dict):
        missing = [str(key) for key in required_keys if str(key) not in parsed]
        if missing:
            return f"JSON missing required keys: {', '.join(missing)}"

    return None
