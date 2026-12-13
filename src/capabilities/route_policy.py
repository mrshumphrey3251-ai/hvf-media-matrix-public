from dataclasses import dataclass, field
from typing import Any, Callable, Dict, List, Optional, Tuple

from src.capabilities.audit_telemetry import AuditTelemetryRecorder
from src.capabilities.guardrail_bridge import GuardrailBridge
from src.capabilities.routing_memory import CapabilityRouter, MemoryBoundaryStore
from src.capabilities.skill_registry import CapabilityRegistryError, SkillCapabilityRegistry


class RoutePolicyError(RuntimeError):
    """Raised when route priority evaluation or fallback resolution fails closed."""


def _read_memory_map(memory: Optional[MemoryBoundaryStore], scope: str) -> Dict[str, Any]:
    """Read durable or session memory safely across MemoryBoundaryStore shapes."""
    if memory is None:
        return {}
    for attr_name in (
        f"get_{scope}_snapshot",
        f"{scope}_snapshot",
        f"list_{scope}",
        scope,
        f"_{scope}",
    ):
        if hasattr(memory, attr_name):
            attr = getattr(memory, attr_name)
            value = attr() if callable(attr) else attr
            if isinstance(value, dict):
                return dict(value)
    return {}


@dataclass(frozen=True)
class PolicyRoute:
    """Declarative route rule with deterministic priority and matcher."""

    name: str
    capability: str
    matcher: Callable[[str, Dict[str, Any]], bool]
    priority: int = 100
    include_session: bool = False
    enabled: bool = True

    def __post_init__(self) -> None:
        if not self.name or not self.name.strip():
            raise RoutePolicyError("PolicyRoute name cannot be empty.")
        if not self.capability or not self.capability.strip():
            raise RoutePolicyError("PolicyRoute capability cannot be empty.")
        if not callable(self.matcher):
            raise RoutePolicyError("PolicyRoute matcher must be callable.")


@dataclass
class RoutePolicyResolver:
    """Additive priority-ordered route evaluator and fail-closed fallback resolver."""

    router: CapabilityRouter
    registry: Optional[SkillCapabilityRegistry] = None
    bridge: Optional[GuardrailBridge] = None
    telemetry: Optional[AuditTelemetryRecorder] = None
    routes: List[PolicyRoute] = field(default_factory=list)
    fallback_capability: Optional[str] = None
    fallback_include_session: bool = False
    strict_fail_closed: bool = True

    def add_policy_route(
        self,
        name: str,
        capability: str,
        matcher: Callable[[str, Dict[str, Any]], bool],
        priority: int = 100,
        include_session: bool = False,
        enabled: bool = True,
    ) -> PolicyRoute:
        """Register a route rule additively and sync it into CapabilityRouter."""
        route = PolicyRoute(
            name=name,
            capability=capability,
            matcher=matcher,
            priority=priority,
            include_session=include_session,
            enabled=enabled,
        )
        self.routes.append(route)
        self.router.add_route(
            name=name,
            capability=capability,
            matcher=matcher,
            include_session=include_session,
        )
        return route

    def ordered_routes(self) -> List[Tuple[int, PolicyRoute]]:
        """Return enabled routes sorted by (priority, registration_index)."""
        indexed = [
            (idx, r)
            for idx, r in enumerate(self.routes)
            if r.enabled
        ]
        indexed.sort(key=lambda pair: (pair[1].priority, pair[0]))
        return indexed

    def _is_capability_ready(self, capability_name: str) -> Tuple[bool, str]:
        target_registry = self.registry or self.router.registry
        if target_registry is None:
            return True, ""
        try:
            resolved = target_registry.resolve_name(capability_name)
            entry = target_registry.get(resolved)
        except CapabilityRegistryError as exc:
            return False, str(exc)
        if hasattr(entry, "enabled") and not entry.enabled:
            return False, f"Capability '{resolved}' is disabled."
        return True, ""

    def _invoke_capability(
        self,
        capability_name: str,
        prompt: str,
        context: Dict[str, Any],
    ) -> Any:
        target_bridge = self.bridge or getattr(self.router, "bridge", None)
        if target_bridge is not None:
            return target_bridge.invoke(capability_name, prompt, context=context)
        target_registry = self.registry or self.router.registry
        if target_registry is None:
            raise RoutePolicyError("No capability registry or bridge available for dispatch.")
        return target_registry.invoke(capability_name, prompt, context=context)

    def resolve_and_dispatch(
        self,
        prompt: str,
        extra_context: Optional[Dict[str, Any]] = None,
    ) -> Tuple[str, Any]:
        """Evaluate routes in priority order, dispatch winning route, or run fallback fail-closed."""
        if not isinstance(prompt, str) or not prompt.strip():
            if self.telemetry is not None:
                self.telemetry.record_dispatch(
                    route_name="",
                    capability="",
                    allowed=False,
                    reason="empty prompt rejected by policy resolver",
                )
            raise RoutePolicyError("Prompt must be a non-empty string.")

        durable_map = _read_memory_map(self.router.memory, "durable")
        session_map = _read_memory_map(self.router.memory, "session")

        for _, route in self.ordered_routes():
            scoped_ctx: Dict[str, Any] = {
                "durable": dict(durable_map),
                "session": dict(session_map) if route.include_session else {},
            }
            if extra_context:
                scoped_ctx["extra"] = dict(extra_context)

            matched = bool(route.matcher(prompt, scoped_ctx))
            if not matched:
                continue

            if self.telemetry is not None:
                self.telemetry.record(
                    kind="route_selected",
                    stage="route",
                    capability=route.capability,
                    route_name=route.name,
                    allowed=True,
                    reason=f"priority={route.priority}",
                    metadata={"priority": route.priority, "include_session": route.include_session},
                )

            ready, reason = self._is_capability_ready(route.capability)
            if not ready:
                if self.telemetry is not None:
                    self.telemetry.record_dispatch(
                        route_name=route.name,
                        capability=route.capability,
                        allowed=False,
                        reason=reason or "capability not ready",
                    )
                if self.strict_fail_closed:
                    raise RoutePolicyError(
                        f"Matched route '{route.name}' failed readiness check: {reason}"
                    )
                continue

            try:
                result = self._invoke_capability(route.capability, prompt, scoped_ctx)
            except Exception as exc:
                if self.telemetry is not None:
                    self.telemetry.record_dispatch(
                        route_name=route.name,
                        capability=route.capability,
                        allowed=False,
                        reason=str(exc),
                    )
                if self.strict_fail_closed:
                    raise RoutePolicyError(
                        f"Dispatch failed closed on route '{route.name}': {exc}"
                    ) from exc
                continue

            if self.telemetry is not None:
                self.telemetry.record_dispatch(
                    route_name=route.name,
                    capability=route.capability,
                    allowed=True,
                    reason="dispatched",
                )
            return route.name, result

        if self.fallback_capability:
            ready, reason = self._is_capability_ready(self.fallback_capability)
            if not ready:
                if self.telemetry is not None:
                    self.telemetry.record_dispatch(
                        route_name="fallback",
                        capability=self.fallback_capability,
                        allowed=False,
                        reason=reason or "fallback capability unavailable",
                    )
                raise RoutePolicyError(f"Fallback capability unavailable: {reason}")

            fallback_ctx = {
                "durable": dict(durable_map),
                "session": dict(session_map) if self.fallback_include_session else {},
            }
            if extra_context:
                fallback_ctx["extra"] = dict(extra_context)

            output = self._invoke_capability(self.fallback_capability, prompt, fallback_ctx)

            if self.telemetry is not None:
                self.telemetry.record_dispatch(
                    route_name="fallback",
                    capability=self.fallback_capability,
                    allowed=True,
                    reason="fallback dispatched",
                )
            return "fallback", output

        if self.telemetry is not None:
            self.telemetry.record_dispatch(
                route_name="",
                capability="",
                allowed=False,
                reason="no matching route and no fallback configured",
            )
        raise RoutePolicyError("No matching route found and no fallback capability configured.")