from dataclasses import dataclass, field
from typing import Any, Callable, Dict, Iterable, List, Optional, Tuple


class CapabilityRegistryError(Exception):
    """Base exception for skill/capability registry errors."""


class DuplicateCapabilityError(CapabilityRegistryError):
    """Raised when registering a capability key that already exists."""


class UnknownCapabilityError(CapabilityRegistryError):
    """Raised when invoking or querying an unregistered capability."""


class IncompatibleCapabilityError(CapabilityRegistryError):
    """Raised when a capability does not satisfy compatibility constraints."""


@dataclass(frozen=True)
class CapabilitySpec:
    """Declarative specification for an additive Ebony capability."""

    name: str
    version: str
    handler: Callable[..., Any]
    description: str = ""
    min_platform_version: str = "1.0.0"
    tags: Tuple[str, ...] = field(default_factory=tuple)
    enabled: bool = True


def _parse_version(version_str: str) -> Tuple[int, ...]:
    parts: List[int] = []
    for raw_part in version_str.strip().split("."):
        digits = "".join(ch for ch in raw_part if ch.isdigit())
        parts.append(int(digits) if digits else 0)
    return tuple(parts) if parts else (0,)


class SkillCapabilityRegistry:
    """Additive registry that preserves backward compatibility across capability versions."""

    def __init__(self, platform_version: str = "1.0.0") -> None:
        self.platform_version = platform_version
        self._capabilities: Dict[str, CapabilitySpec] = {}
        self._aliases: Dict[str, str] = {}

    def register(
        self,
        spec: Optional[CapabilitySpec] = None,
        *,
        name: Optional[str] = None,
        version: str = "1.0.0",
        handler: Optional[Callable[..., Any]] = None,
        description: str = "",
        min_platform_version: str = "1.0.0",
        tags: Iterable[str] = (),
        enabled: bool = True,
        aliases: Iterable[str] = (),
    ) -> CapabilitySpec:
        """Register a new capability additively without overwriting existing entries."""
        resolved = spec or CapabilitySpec(
            name=(name or "").strip(),
            version=version,
            handler=handler,  # type: ignore[arg-type]
            description=description,
            min_platform_version=min_platform_version,
            tags=tuple(tags),
            enabled=enabled,
        )

        if not resolved.name:
            raise CapabilityRegistryError("Capability name must be non-empty.")
        if not callable(resolved.handler):
            raise CapabilityRegistryError(f"Capability '{resolved.name}' handler must be callable.")
        if resolved.name in self._capabilities:
            raise DuplicateCapabilityError(f"Capability '{resolved.name}' is already registered.")

        if _parse_version(resolved.min_platform_version) > _parse_version(self.platform_version):
            raise IncompatibleCapabilityError(
                f"Capability '{resolved.name}' requires platform >= {resolved.min_platform_version}, "
                f"current platform is {self.platform_version}."
            )

        self._capabilities[resolved.name] = resolved
        for alias in aliases:
            clean_alias = alias.strip()
            if clean_alias and clean_alias not in self._capabilities and clean_alias not in self._aliases:
                self._aliases[clean_alias] = resolved.name

        return resolved

    def resolve_name(self, name_or_alias: str) -> str:
        """Resolve an alias or canonical capability name."""
        if name_or_alias in self._capabilities:
            return name_or_alias
        if name_or_alias in self._aliases:
            return self._aliases[name_or_alias]
        raise UnknownCapabilityError(f"Capability '{name_or_alias}' is not registered.")

    def get(self, name_or_alias: str) -> CapabilitySpec:
        """Return a registered CapabilitySpec by name or alias."""
        canonical = self.resolve_name(name_or_alias)
        return self._capabilities[canonical]

    def has(self, name_or_alias: str) -> bool:
        """Return True if a capability name or alias is registered."""
        return name_or_alias in self._capabilities or name_or_alias in self._aliases

    def list_capabilities(self, tag: Optional[str] = None, include_disabled: bool = False) -> List[CapabilitySpec]:
        """List registered capabilities in registration order."""
        results: List[CapabilitySpec] = []
        for spec in self._capabilities.values():
            if not include_disabled and not spec.enabled:
                continue
            if tag is not None and tag not in spec.tags:
                continue
            results.append(spec)
        return results

    def set_enabled(self, name_or_alias: str, enabled: bool) -> CapabilitySpec:
        """Toggle an existing capability's enabled flag additively while preserving its handler."""
        canonical = self.resolve_name(name_or_alias)
        current = self._capabilities[canonical]
        updated = CapabilitySpec(
            name=current.name,
            version=current.version,
            handler=current.handler,
            description=current.description,
            min_platform_version=current.min_platform_version,
            tags=current.tags,
            enabled=enabled,
        )
        self._capabilities[canonical] = updated
        return updated

    def invoke(self, name_or_alias: str, *args: Any, **kwargs: Any) -> Any:
        """Invoke a registered capability, passing extra arguments safely for backward compatibility."""
        spec = self.get(name_or_alias)
        if not spec.enabled:
            raise CapabilityRegistryError(f"Capability '{spec.name}' is currently disabled.")
        try:
            return spec.handler(*args, **kwargs)
        except TypeError as exc:
            if kwargs and not args:
                try:
                    return spec.handler(kwargs)
                except TypeError:
                    pass
            if args and not kwargs:
                try:
                    return spec.handler()
                except TypeError:
                    pass
            raise CapabilityRegistryError(f"Invocation failed for capability '{spec.name}': {exc}") from exc