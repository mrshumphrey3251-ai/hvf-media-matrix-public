from dataclasses import dataclass, field
from typing import List, Optional, Sequence, Tuple
from uuid import uuid4

from src.capabilities.audit_telemetry import AuditEvent, AuditTelemetryRecorder
from src.capabilities.batch_orchestrator import BatchRunSummary
from src.capabilities.execution_envelope import ExecutionEnvelope


class LedgerAuditError(RuntimeError):
    """Raised when strict ledger or telemetry audit finds integrity violations."""


@dataclass(frozen=True)
class LedgerAuditIssue:
    """Single fail-closed verification finding from a ledger audit pass."""

    code: str
    message: str
    step_index: Optional[int] = None
    envelope_id: Optional[str] = None


@dataclass(frozen=True)
class LedgerAuditReport:
    """Immutable audit report summarizing verified counts and any detected issues."""

    audit_id: str
    batch_id: Optional[str]
    verified_steps: int
    verified_receipts: int
    verified_events: int
    passed: bool
    issues: Tuple[LedgerAuditIssue, ...]


@dataclass
class LedgerAuditor:
    """Additive audit verifier over BatchRunSummary, ExecutionEnvelope, and AuditTelemetryRecorder."""

    strict: bool = True
    reports: List[LedgerAuditReport] = field(default_factory=list)

    def audit_batch_run(
        self,
        summary: BatchRunSummary,
        envelopes: Optional[Sequence[ExecutionEnvelope]] = None,
        telemetry: Optional[AuditTelemetryRecorder] = None,
    ) -> LedgerAuditReport:
        """Verify step counts, receipt alignment, halt consistency, and optional telemetry events."""
        issues: List[LedgerAuditIssue] = []

        if summary.total_attempted != len(summary.steps):
            issues.append(
                LedgerAuditIssue(
                    code="STEP_COUNT_MISMATCH",
                    message=(
                        f"total_attempted={summary.total_attempted} does not match "
                        f"len(steps)={len(summary.steps)} for batch '{summary.batch_id}'."
                    ),
                )
            )

        if summary.succeeded_count + summary.failed_count != summary.total_attempted:
            issues.append(
                LedgerAuditIssue(
                    code="OUTCOME_COUNT_MISMATCH",
                    message=(
                        f"succeeded_count ({summary.succeeded_count}) + failed_count ({summary.failed_count}) "
                        f"!= total_attempted ({summary.total_attempted}) for batch '{summary.batch_id}'."
                    ),
                )
            )

        if summary.halted_early and summary.failed_count == 0:
            issues.append(
                LedgerAuditIssue(
                    code="INVALID_HALT_STATE",
                    message=f"Batch '{summary.batch_id}' marked halted_early=True with failed_count=0.",
                )
            )

        verified_receipts = 0
        seen_execution_ids = set()

        for expected_idx, step in enumerate(summary.steps, start=1):
            if step.step_index != expected_idx:
                issues.append(
                    LedgerAuditIssue(
                        code="NON_SEQUENTIAL_STEP",
                        message=(
                            f"Expected step_index={expected_idx}, found step_index={step.step_index} "
                            f"in batch '{summary.batch_id}'."
                        ),
                        step_index=step.step_index,
                    )
                )

            if step.succeeded and step.receipt is None:
                issues.append(
                    LedgerAuditIssue(
                        code="MISSING_SUCCESS_RECEIPT",
                        message=(
                            f"Step {step.step_index} succeeded without an ExecutionReceipt "
                            f"in batch '{summary.batch_id}'."
                        ),
                        step_index=step.step_index,
                    )
                )

            if step.receipt is not None:
                verified_receipts += 1
                if step.receipt.execution_id in seen_execution_ids:
                    issues.append(
                        LedgerAuditIssue(
                            code="DUPLICATE_EXECUTION_ID",
                            message=f"Duplicate execution_id '{step.receipt.execution_id}' detected.",
                            step_index=step.step_index,
                            envelope_id=step.receipt.execution_id,
                        )
                    )
                seen_execution_ids.add(step.receipt.execution_id)

        if envelopes is not None:
            for env in envelopes:
                for receipt in env.receipts:
                    if receipt.execution_id not in seen_execution_ids:
                        issues.append(
                            LedgerAuditIssue(
                                code="ORPHAN_ENVELOPE_EXECUTION",
                                message=(
                                    f"Envelope '{env.envelope_id}' receipt '{receipt.execution_id}' "
                                    f"was not accounted for in batch '{summary.batch_id}'."
                                ),
                                envelope_id=env.envelope_id,
                            )
                        )

        events: Sequence[AuditEvent] = telemetry.events() if telemetry is not None else ()
        verified_events = len(events)
        if telemetry is not None and summary.total_attempted > 0 and verified_events == 0:
            issues.append(
                LedgerAuditIssue(
                    code="MISSING_AUDIT_TELEMETRY",
                    message=(
                        f"Batch '{summary.batch_id}' executed {summary.total_attempted} step(s) "
                        f"but AuditTelemetryRecorder recorded 0 events."
                    ),
                )
            )

        report = LedgerAuditReport(
            audit_id=f"audit-{uuid4().hex[:12]}",
            batch_id=summary.batch_id,
            verified_steps=len(summary.steps),
            verified_receipts=verified_receipts,
            verified_events=verified_events,
            passed=(len(issues) == 0),
            issues=tuple(issues),
        )
        self.reports.append(report)

        if self.strict and not report.passed:
            codes = ", ".join(issue.code for issue in report.issues)
            raise LedgerAuditError(
                f"Ledger audit '{report.audit_id}' failed for batch '{summary.batch_id}': {codes}"
            )

        return report