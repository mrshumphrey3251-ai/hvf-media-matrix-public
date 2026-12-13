from dataclasses import dataclass, field
from typing import Any, Callable, Dict, List, Optional, Sequence, Tuple
from uuid import uuid4

from src.capabilities.audit_telemetry import AuditTelemetryRecorder
from src.capabilities.execution_envelope import (
    ExecutionEnvelope,
    ExecutionEnvelopeError,
    ExecutionReceipt,
)
from src.capabilities.route_policy import RoutePolicyResolver


class BatchOrchestratorError(RuntimeError):
    """Raised when batch orchestration violates step budgets or fail-closed policy."""


@dataclass(frozen=True)
class BatchStepResult:
    """Outcome record for a single prompt executed inside a batch run."""

    step_index: int
    prompt: str
    succeeded: bool
    route_name: str = ""
    output: Any = None
    error: Optional[str] = None
    receipt: Optional[ExecutionReceipt] = None


@dataclass(frozen=True)
class BatchRunSummary:
    """Immutable report summarizing a completed or halted batch run."""

    batch_id: str
    total_attempted: int
    succeeded_count: int
    failed_count: int
    halted_early: bool
    steps: Tuple[BatchStepResult, ...]


@dataclass
class BatchOrchestrator:
    """Additive sequential batch runner over RoutePolicyResolver and ExecutionEnvelope."""

    resolver: RoutePolicyResolver
    telemetry: Optional[AuditTelemetryRecorder] = None
    max_steps: Optional[int] = None
    stop_on_error: bool = True
    per_envelope_max_calls: int = 1
    allow_replay_after_block: bool = False
    envelope_factory: Optional[Callable[[str, int], ExecutionEnvelope]] = None
    runs: List[BatchRunSummary] = field(default_factory=list)

    def _effective_telemetry(self) -> Optional[AuditTelemetryRecorder]:
        return self.telemetry or self.resolver.telemetry

    def _build_envelope(self, batch_id: str, step_index: int) -> ExecutionEnvelope:
        if self.envelope_factory is not None:
            return self.envelope_factory(batch_id, step_index)
        return ExecutionEnvelope(
            resolver=self.resolver,
            telemetry=self.telemetry,
            envelope_id=f"{batch_id}-step-{step_index}",
            max_calls=self.per_envelope_max_calls,
            allow_replay_after_block=self.allow_replay_after_block,
        )

    def run_batch(
        self,
        prompts: Sequence[str],
        extra_context: Optional[Dict[str, Any]] = None,
    ) -> BatchRunSummary:
        """Execute prompts sequentially in isolated per-step ExecutionEnvelopes."""
        prompt_list = list(prompts)
        if self.max_steps is not None and len(prompt_list) > self.max_steps:
            rec = self._effective_telemetry()
            if rec is not None:
                rec.record_dispatch(
                    route_name="",
                    capability="",
                    allowed=False,
                    reason=f"batch size {len(prompt_list)} exceeds max_steps={self.max_steps}",
                )
            raise BatchOrchestratorError(
                f"Batch has {len(prompt_list)} prompts, exceeding max_steps={self.max_steps}."
            )

        batch_id = f"batch-{uuid4().hex[:12]}"
        step_results: List[BatchStepResult] = []
        succeeded_count = 0
        failed_count = 0
        halted_early = False

        for idx, prompt in enumerate(prompt_list, start=1):
            envelope = self._build_envelope(batch_id=batch_id, step_index=idx)
            try:
                route_name, output, receipt = envelope.execute(
                    prompt=prompt,
                    extra_context=extra_context,
                )
            except ExecutionEnvelopeError as exc:
                failed_count += 1
                last_receipt = envelope.receipts[-1] if envelope.receipts else None
                step_results.append(
                    BatchStepResult(
                        step_index=idx,
                        prompt=prompt,
                        succeeded=False,
                        route_name=last_receipt.route_name if last_receipt else "",
                        output=None,
                        error=str(exc),
                        receipt=last_receipt,
                    )
                )
                if self.stop_on_error:
                    halted_early = True
                    summary = BatchRunSummary(
                        batch_id=batch_id,
                        total_attempted=len(step_results),
                        succeeded_count=succeeded_count,
                        failed_count=failed_count,
                        halted_early=halted_early,
                        steps=tuple(step_results),
                    )
                    self.runs.append(summary)
                    raise BatchOrchestratorError(
                        f"Batch '{batch_id}' halted at step {idx}: {exc}"
                    ) from exc
                continue

            succeeded_count += 1
            step_results.append(
                BatchStepResult(
                    step_index=idx,
                    prompt=prompt,
                    succeeded=True,
                    route_name=route_name,
                    output=output,
                    error=None,
                    receipt=receipt,
                )
            )

        summary = BatchRunSummary(
            batch_id=batch_id,
            total_attempted=len(step_results),
            succeeded_count=succeeded_count,
            failed_count=failed_count,
            halted_early=halted_early,
            steps=tuple(step_results),
        )
        self.runs.append(summary)
        return summary