from dataclasses import dataclass, field
from typing import Any, Dict, List, Optional, Tuple
from uuid import uuid4

from src.capabilities.audit_telemetry import AuditTelemetryRecorder
from src.capabilities.route_policy import RoutePolicyError, RoutePolicyResolver


class ExecutionEnvelopeError(RuntimeError):
    """Raised when an execution envelope rejects replay, budget overrun, or invalid state."""


@dataclass(frozen=True)
class ExecutionReceipt:
    """Immutable audit receipt recorded for a single envelope dispatch attempt."""

    execution_id: str
    call_index: int
    prompt: str
    route_name: str
    capability: str
    allowed: bool
    status: str
    output: Any = None
    error: Optional[str] = None
    telemetry_events_after: int = 0


@dataclass
class ExecutionEnvelope:
    """Additive fail-closed execution wrapper over RoutePolicyResolver."""

    resolver: RoutePolicyResolver
    telemetry: Optional[AuditTelemetryRecorder] = None
    envelope_id: str = field(default_factory=lambda: f"env-{uuid4().hex[:12]}")
    max_calls: Optional[int] = None
    allow_replay_after_block: bool = False
    sealed: bool = False
    receipts: List[ExecutionReceipt] = field(default_factory=list)

    def _effective_telemetry(self) -> Optional[AuditTelemetryRecorder]:
        return self.telemetry or self.resolver.telemetry

    def _telemetry_len(self) -> int:
        rec = self._effective_telemetry()
        if rec is None:
            return 0
        for attr_name in ("events", "_events", "records"):
            if hasattr(rec, attr_name):
                val = getattr(rec, attr_name)
                if isinstance(val, list):
                    return len(val)
        return 0

    def _record_envelope_event(
        self,
        route_name: str,
        capability: str,
        allowed: bool,
        reason: str,
    ) -> None:
        rec = self._effective_telemetry()
        if rec is not None:
            rec.record_dispatch(
                route_name=route_name,
                capability=capability,
                allowed=allowed,
                reason=reason,
            )

    def execute(
        self,
        prompt: str,
        extra_context: Optional[Dict[str, Any]] = None,
    ) -> Tuple[str, Any, ExecutionReceipt]:
        """Execute once through RoutePolicyResolver with budget and fail-closed checks."""
        if self.sealed and not self.allow_replay_after_block:
            self._record_envelope_event(
                route_name="",
                capability="",
                allowed=False,
                reason=f"envelope '{self.envelope_id}' sealed after prior block",
            )
            raise ExecutionEnvelopeError(
                f"ExecutionEnvelope '{self.envelope_id}' is sealed and cannot replay."
            )

        if self.max_calls is not None and len(self.receipts) >= self.max_calls:
            self._record_envelope_event(
                route_name="",
                capability="",
                allowed=False,
                reason=f"max_calls={self.max_calls} exceeded",
            )
            raise ExecutionEnvelopeError(
                f"ExecutionEnvelope '{self.envelope_id}' exceeded max_calls={self.max_calls}."
            )

        call_idx = len(self.receipts) + 1
        exec_id = f"{self.envelope_id}-call-{call_idx}"

        try:
            route_name, output = self.resolver.resolve_and_dispatch(
                prompt=prompt,
                extra_context=extra_context,
            )
        except RoutePolicyError as exc:
            if not self.allow_replay_after_block:
                self.sealed = True
            receipt = ExecutionReceipt(
                execution_id=exec_id,
                call_index=call_idx,
                prompt=prompt,
                route_name="",
                capability="",
                allowed=False,
                status="blocked",
                output=None,
                error=str(exc),
                telemetry_events_after=self._telemetry_len(),
            )
            self.receipts.append(receipt)
            raise ExecutionEnvelopeError(str(exc)) from exc

        matched_cap = ""
        for _, route in self.resolver.ordered_routes():
            if route.name == route_name:
                matched_cap = route.capability
                break
        if route_name == "fallback" and self.resolver.fallback_capability:
            matched_cap = self.resolver.fallback_capability

        receipt = ExecutionReceipt(
            execution_id=exec_id,
            call_index=call_idx,
            prompt=prompt,
            route_name=route_name,
            capability=matched_cap,
            allowed=True,
            status="succeeded",
            output=output,
            error=None,
            telemetry_events_after=self._telemetry_len(),
        )
        self.receipts.append(receipt)
        return route_name, output, receipt