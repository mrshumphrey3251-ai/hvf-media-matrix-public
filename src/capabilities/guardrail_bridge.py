from dataclasses import dataclass, field
from typing import Any, Callable, Iterable, List, Optional, Tuple

from src.capabilities.skill_registry import (
    CapabilityRegistryError,
    SkillCapabilityRegistry,
)


class GuardrailViolationError(CapabilityRegistryError):
    """Raised when a pre- or post-invocation guardrail blocks capability execution."""


@dataclass(frozen=True)
class GuardrailOutcome:
    """Normalized result returned by a guardrail check hook."""

    allowed: bool
    reason: str = ""
    sanitized_value: Any = None


GuardrailHook = Callable[..., Any]


def _normalize_hook_result(result: Any, original_value: Any) -> GuardrailOutcome:
    """Normalize boolean, tuple, dict, or GuardrailOutcome responses fail-closed."""
    if isinstance(result, GuardrailOutcome):
        return result

    if isinstance(result, bool):
        return GuardrailOutcome(
            allowed=result,
            reason="" if result else "Guardrail returned False.",
            sanitized_value=original_value,
        )

    if isinstance(result, tuple) and len(result) >= 1:
        allowed = bool(result[0])
        reason = str(result[1]) if len(result) >= 2 and result[1] is not None else ""
        sanitized = result[2] if len(result) >= 3 else original_value
        return GuardrailOutcome(allowed=allowed, reason=reason, sanitized_value=sanitized)

    if isinstance(result, dict) and "allowed" in result:
        allowed = bool(result["allowed"])
        reason = str(result.get("reason", ""))
        sanitized = result.get("value", original_value)
        return GuardrailOutcome(allowed=allowed, reason=reason, sanitized_value=sanitized)

    if result is None:
        return GuardrailOutcome(allowed=True, reason="", sanitized_value=original_value)

    raise GuardrailViolationError(f"Unrecognized guardrail response type: {type(result).__name__}")


def _resolve_hook_callable(hook: Any) -> GuardrailHook:
    """Adapt callable guardrails or common guardrail/hook objects without mutating them."""
    if callable(hook):
        return hook
    for attr in ("evaluate", "validate", "check"):
        candidate = getattr(hook, attr, None)
        if callable(candidate):
            return candidate
    raise GuardrailViolationError(f"Guardrail hook '{type(hook).__name__}' is not callable.")


def _call_hook_with_compat(
    fn: GuardrailHook,
    capability_name: str,
    payload: Any,
    args: Tuple[Any, ...],
    kwargs: dict,
    stage: str,
) -> Any:
    """Invoke a hook using full metadata first, falling back cleanly on signature mismatch."""
    try:
        return fn(
            capability_name=capability_name,
            payload=payload,
            args=args,
            kwargs=kwargs,
            stage=stage,
        )
    except TypeError:
        try:
            return fn(payload)
        except TypeError:
            return fn()


@dataclass
class GuardrailBridge:
    """Bridges SkillCapabilityRegistry invocations with pre- and post-execution guardrails."""

    registry: SkillCapabilityRegistry
    pre_hooks: List[Any] = field(default_factory=list)
    post_hooks: List[Any] = field(default_factory=list)
    fail_closed: bool = True

    def add_pre_hook(self, hook: Any) -> None:
        """Add a pre-invocation guardrail hook additively."""
        self.pre_hooks.append(hook)

    def add_post_hook(self, hook: Any) -> None:
        """Add a post-invocation guardrail hook additively."""
        self.post_hooks.append(hook)

    def _run_hooks(
        self,
        hooks: Iterable[Any],
        stage: str,
        capability_name: str,
        payload: Any,
        args: Tuple[Any, ...],
        kwargs: dict,
    ) -> Any:
        current = payload
        for raw_hook in hooks:
            fn = _resolve_hook_callable(raw_hook)
            try:
                raw_result = _call_hook_with_compat(
                    fn=fn,
                    capability_name=capability_name,
                    payload=current,
                    args=args,
                    kwargs=kwargs,
                    stage=stage,
                )
            except Exception as exc:
                if self.fail_closed:
                    raise GuardrailViolationError(
                        f"{stage} guardrail failed closed for '{capability_name}': {exc}"
                    ) from exc
                continue

            outcome = _normalize_hook_result(raw_result, current)
            if not outcome.allowed:
                detail = f": {outcome.reason}" if outcome.reason else ""
                raise GuardrailViolationError(
                    f"{stage} guardrail blocked '{capability_name}'{detail}"
                )
            current = outcome.sanitized_value
        return current

    def invoke(self, name_or_alias: str, *args: Any, **kwargs: Any) -> Any:
        """Run pre-hooks, invoke the capability via SkillCapabilityRegistry, and run post-hooks."""
        canonical_name = self.registry.resolve_name(name_or_alias)
        initial_payload = kwargs.get("payload") if "payload" in kwargs else (args[0] if args else None)

        checked_payload = self._run_hooks(
            self.pre_hooks,
            stage="pre",
            capability_name=canonical_name,
            payload=initial_payload,
            args=args,
            kwargs=kwargs,
        )

        if "payload" in kwargs and checked_payload is not initial_payload:
            call_kwargs = dict(kwargs)
            call_kwargs["payload"] = checked_payload
            raw_output = self.registry.invoke(canonical_name, *args, **call_kwargs)
        elif args and checked_payload is not initial_payload:
            call_args = (checked_payload,) + args[1:]
            raw_output = self.registry.invoke(canonical_name, *call_args, **kwargs)
        else:
            raw_output = self.registry.invoke(canonical_name, *args, **kwargs)

        return self._run_hooks(
            self.post_hooks,
            stage="post",
            capability_name=canonical_name,
            payload=raw_output,
            args=args,
            kwargs=kwargs,
        )