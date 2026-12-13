from dataclasses import dataclass, field
from typing import Any, Callable, Dict, Iterable, List, Optional, Tuple

from src.capabilities.guardrail_bridge import GuardrailBridge
from src.capabilities.skill_registry import (
    CapabilityRegistryError,
    SkillCapabilityRegistry,
    UnknownCapabilityError,
)


class RoutingMemoryError(CapabilityRegistryError):
    """Raised when memory scope boundaries or capability routing rules fail."""


@dataclass
class MemoryBoundaryStore:
    """Separates transient session working state from durable rules and preferences."""

    session_state: Dict[str, Any] = field(default_factory=dict)
    durable_rules: Dict[str, Any] = field(default_factory=dict)

    def set_session(self, key: str, value: Any) -> None:
        """Store ephemeral session/working state."""
        clean_key = key.strip()
        if not clean_key:
            raise RoutingMemoryError("Session memory key must be non-empty.")
        self.session_state[clean_key] = value

    def get_session(self, key: str, default: Any = None) -> Any:
        """Read ephemeral session/working state."""
        return self.session_state.get(key.strip(), default)

    def clear_session(self) -> None:
        """Clear working session state while preserving durable rules."""
        self.session_state.clear()

    def set_durable(self, key: str, value: Any) -> None:
        """Store durable rules or long-term preferences."""
        clean_key = key.strip()
        if not clean_key:
            raise RoutingMemoryError("Durable memory key must be non-empty.")
        self.durable_rules[clean_key] = value

    def get_durable(self, key: str, default: Any = None) -> Any:
        """Read durable rules or long-term preferences."""
        return self.durable_rules.get(key.strip(), default)

    def snapshot_context(self, include_session: bool = True) -> Dict[str, Any]:
        """Return a scoped context copy with explicit separation between durable and session layers."""
        context: Dict[str, Any] = {
            "durable": dict(self.durable_rules),
            "session": dict(self.session_state) if include_session else {},
        }
        return context


RouteMatcher = Callable[[str, Dict[str, Any]], bool]


@dataclass(frozen=True)
class RouteRule:
    """Declarative intent route targeting a capability in SkillCapabilityRegistry."""

    name: str
    capability: str
    matcher: RouteMatcher
    priority: int = 100
    include_session: bool = True


class CapabilityRouter:
    """Routes requests using scoped memory and executes via GuardrailBridge or SkillCapabilityRegistry."""

    def __init__(
        self,
        registry: SkillCapabilityRegistry,
        memory: Optional[MemoryBoundaryStore] = None,
        bridge: Optional[GuardrailBridge] = None,
    ) -> None:
        self.registry = registry
        self.memory = memory or MemoryBoundaryStore()
        self.bridge = bridge
        self._routes: List[RouteRule] = []

    def add_route(
        self,
        name: str,
        capability: str,
        matcher: RouteMatcher,
        priority: int = 100,
        include_session: bool = True,
    ) -> RouteRule:
        """Register a route rule additively, ordered by priority (lower number runs first)."""
        clean_name = name.strip()
        clean_cap = capability.strip()
        if not clean_name or not clean_cap:
            raise RoutingMemoryError("Route name and target capability must be non-empty.")
        if not callable(matcher):
            raise RoutingMemoryError(f"Route '{clean_name}' matcher must be callable.")
        if not self.registry.has(clean_cap):
            raise UnknownCapabilityError(f"Route '{clean_name}' targets unregistered capability '{clean_cap}'.")

        rule = RouteRule(
            name=clean_name,
            capability=clean_cap,
            matcher=matcher,
            priority=priority,
            include_session=include_session,
        )
        self._routes.append(rule)
        self._routes.sort(key=lambda r: r.priority)
        return rule

    def list_routes(self) -> List[RouteRule]:
        """Return configured routes in priority order."""
        return list(self._routes)

    def select_route(self, prompt: str, extra_context: Optional[Dict[str, Any]] = None) -> RouteRule:
        """Select the highest-priority matching route for the incoming prompt."""
        base_ctx = self.memory.snapshot_context(include_session=True)
        if extra_context:
            base_ctx["extra"] = dict(extra_context)

        for rule in self._routes:
            scoped_ctx = self.memory.snapshot_context(include_session=rule.include_session)
            if extra_context:
                scoped_ctx["extra"] = dict(extra_context)
            if rule.matcher(prompt, scoped_ctx):
                return rule

        raise RoutingMemoryError(f"No matching route found for prompt: {prompt!r}")

    def dispatch(
        self,
        prompt: str,
        *args: Any,
        extra_context: Optional[Dict[str, Any]] = None,
        **kwargs: Any,
    ) -> Tuple[str, Any]:
        """Select a route and execute its capability through GuardrailBridge when available."""
        rule = self.select_route(prompt, extra_context=extra_context)
        context = self.memory.snapshot_context(include_session=rule.include_session)
        if extra_context:
            context["extra"] = dict(extra_context)

        if self.bridge is not None:
            result = self.bridge.invoke(rule.capability, prompt, *args, context=context, **kwargs)
        else:
            result = self.registry.invoke(rule.capability, prompt, *args, context=context, **kwargs)
        return rule.name, result