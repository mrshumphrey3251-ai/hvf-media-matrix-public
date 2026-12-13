from dataclasses import dataclass, field
from datetime import datetime, timezone
from typing import Any, Callable, Dict, List, Optional, Tuple


@dataclass(frozen=True)
class AuditEvent:
    """Immutable structured audit/telemetry record for routing and guardrail decisions."""

    timestamp: str
    kind: str
    stage: str
    capability: str = ""
    route_name: str = ""
    allowed: Optional[bool] = None
    reason: str = ""
    metadata: Dict[str, Any] = field(default_factory=dict)


def _utc_now_iso() -> str:
    return datetime.now(timezone.utc).isoformat()


def _summarize_payload(payload: Any) -> Dict[str, Any]:
    summary: Dict[str, Any] = {"payload_type": type(payload).__name__}
    if isinstance(payload, str):
        summary["payload_length"] = len(payload)
    elif isinstance(payload, (dict, list, tuple, set)):
        summary["item_count"] = len(payload)
    return summary


class AuditTelemetryRecorder:
    """Additive structured event recorder for GuardrailBridge hooks and CapabilityRouter."""

    def __init__(self, max_events: int = 1000) -> None:
        if max_events < 1:
            raise ValueError("max_events must be at least 1.")
        self.max_events = max_events
        self._events: List[AuditEvent] = []

    def record(
        self,
        kind: str,
        stage: str,
        capability: str = "",
        route_name: str = "",
        allowed: Optional[bool] = None,
        reason: str = "",
        metadata: Optional[Dict[str, Any]] = None,
    ) -> AuditEvent:
        """Append a structured audit event, enforcing bounded buffer capacity."""
        event = AuditEvent(
            timestamp=_utc_now_iso(),
            kind=kind,
            stage=stage,
            capability=capability,
            route_name=route_name,
            allowed=allowed,
            reason=reason,
            metadata=dict(metadata) if metadata else {},
        )
        self._events.append(event)
        if len(self._events) > self.max_events:
            overflow = len(self._events) - self.max_events
            del self._events[:overflow]
        return event

    def events(self) -> List[AuditEvent]:
        """Return a snapshot list of recorded audit events in chronological order."""
        return list(self._events)

    def by_kind(self, kind: str) -> List[AuditEvent]:
        """Filter recorded events by event kind."""
        return [ev for ev in self._events if ev.kind == kind]

    def by_capability(self, capability: str) -> List[AuditEvent]:
        """Filter recorded events by target capability name."""
        return [ev for ev in self._events if ev.capability == capability]

    def clear(self) -> None:
        """Clear recorded audit events."""
        self._events.clear()

    def make_hook(
        self,
        stage: str,
        predicate: Optional[Callable[..., Any]] = None,
    ) -> Callable[..., Any]:
        """Build a GuardrailBridge-compatible hook that records allow/block telemetry."""

        def _hook(
            capability_name: str = "",
            payload: Any = None,
            args: Tuple[Any, ...] = (),
            kwargs: Optional[Dict[str, Any]] = None,
            stage: str = stage,
        ) -> Tuple[bool, str, Any]:
            meta = _summarize_payload(payload)
            meta["arg_count"] = len(args)
            meta["kwarg_keys"] = sorted((kwargs or {}).keys())

            if predicate is None:
                self.record(
                    kind="guardrail_allowed",
                    stage=stage,
                    capability=capability_name,
                    allowed=True,
                    reason="passed",
                    metadata=meta,
                )
                return (True, "passed", payload)

            try:
                raw = predicate(payload)
            except Exception as exc:
                self.record(
                    kind="guardrail_blocked",
                    stage=stage,
                    capability=capability_name,
                    allowed=False,
                    reason=str(exc),
                    metadata=meta,
                )
                raise

            if isinstance(raw, tuple) and len(raw) >= 1:
                allowed = bool(raw[0])
                reason = str(raw[1]) if len(raw) >= 2 and raw[1] is not None else ""
                next_payload = raw[2] if len(raw) >= 3 else payload
            elif isinstance(raw, dict) and "allowed" in raw:
                allowed = bool(raw["allowed"])
                reason = str(raw.get("reason", ""))
                next_payload = raw.get("value", payload)
            else:
                allowed = bool(raw)
                reason = "" if allowed else "predicate rejected payload"
                next_payload = payload

            self.record(
                kind="guardrail_allowed" if allowed else "guardrail_blocked",
                stage=stage,
                capability=capability_name,
                allowed=allowed,
                reason=reason,
                metadata=meta,
            )
            return (allowed, reason, next_payload)

        return _hook

    def as_pre_hook(self, predicate: Optional[Callable[..., Any]] = None) -> Callable[..., Any]:
        """Return a pre-invocation guardrail hook wired to this recorder."""
        return self.make_hook(stage="pre", predicate=predicate)

    def as_post_hook(self, predicate: Optional[Callable[..., Any]] = None) -> Callable[..., Any]:
        """Return a post-invocation guardrail hook wired to this recorder."""
        return self.make_hook(stage="post", predicate=predicate)

    def wrap_matcher(
        self,
        route_name: str,
        capability: str,
        matcher: Callable[[str, Dict[str, Any]], bool],
    ) -> Callable[[str, Dict[str, Any]], bool]:
        """Wrap a CapabilityRouter matcher to record route selection events."""

        def _wrapped(prompt: str, context: Dict[str, Any]) -> bool:
            matched = bool(matcher(prompt, context))
            if matched:
                self.record(
                    kind="route_selected",
                    stage="route",
                    capability=capability,
                    route_name=route_name,
                    allowed=True,
                    reason="matched",
                    metadata={
                        "prompt_length": len(prompt),
                        "has_session": bool(context.get("session")),
                        "durable_keys": sorted((context.get("durable") or {}).keys()),
                    },
                )
            return matched

        return _wrapped

    def record_dispatch(
        self,
        route_name: str,
        capability: str,
        allowed: bool = True,
        reason: str = "dispatched",
        extra_metadata: Optional[Dict[str, Any]] = None,
    ) -> AuditEvent:
        """Record a CapabilityRouter dispatch outcome event."""
        meta = {"route_name": route_name}
        if extra_metadata:
            meta.update(extra_metadata)
        return self.record(
            kind="route_dispatched" if allowed else "route_rejected",
            stage="dispatch",
            capability=capability,
            route_name=route_name,
            allowed=allowed,
            reason=reason,
            metadata=meta,
        )