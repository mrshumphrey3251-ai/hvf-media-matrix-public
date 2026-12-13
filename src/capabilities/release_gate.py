from dataclasses import dataclass, field
from typing import List, Optional, Sequence, Tuple
from uuid import uuid4

from src.capabilities.audit_telemetry import AuditTelemetryRecorder
from src.capabilities.batch_orchestrator import BatchOrchestrator, BatchOrchestratorError
from src.capabilities.ledger_auditor import LedgerAuditError, LedgerAuditor


class ReleaseGateError(RuntimeError):
    """Raised when strict v1.0 release gate checks fail."""


@dataclass(frozen=True)
class ReleaseGateCheck:
    """Single named v1.0 release gate check outcome."""

    name: str
    passed: bool
    detail: str


@dataclass(frozen=True)
class ReleaseGateReport:
    """Immutable report summarizing v1.0 release readiness across the capability stack."""

    gate_id: str
    version: str
    passed: bool
    checks: Tuple[ReleaseGateCheck, ...]
    audited_batches: int
    total_telemetry_events: int


@dataclass
class ReleaseGate:
    """Additive v1.0 verification gate over BatchOrchestrator, LedgerAuditor, and telemetry."""

    orchestrator: BatchOrchestrator
    telemetry: AuditTelemetryRecorder
    auditor: Optional[LedgerAuditor] = None
    version: str = "1.0.0"
    strict: bool = True
    reports: List[ReleaseGateReport] = field(default_factory=list)

    def _effective_auditor(self) -> LedgerAuditor:
        return self.auditor if self.auditor is not None else LedgerAuditor(strict=True)

    def evaluate(self, probe_prompts: Optional[Sequence[str]] = None) -> ReleaseGateReport:
        """Execute a deterministic verification pass across routing, batching, audit, and telemetry."""
        checks: List[ReleaseGateCheck] = []
        prompts = list(probe_prompts) if probe_prompts is not None else ["v1.0 alert probe", "v1.0 status probe"]
        auditor = self._effective_auditor()

        # Check 1: Non-empty probe set
        if not prompts:
            checks.append(
                ReleaseGateCheck(
                    name="probe_prompts_present",
                    passed=False,
                    detail="No probe prompts supplied for v1.0 release gate evaluation.",
                )
            )
        else:
            checks.append(
                ReleaseGateCheck(
                    name="probe_prompts_present",
                    passed=True,
                    detail=f"Verified {len(prompts)} release probe prompt(s).",
                )
            )

        # Check 2: Batch execution and ledger audit
        batch_ok = False
        audit_ok = False
        audited_batches = 0
        if prompts:
            try:
                summary = self.orchestrator.run_batch(prompts)
                batch_ok = summary.failed_count == 0 and summary.succeeded_count == len(prompts)
                checks.append(
                    ReleaseGateCheck(
                        name="batch_execution_clean",
                        passed=batch_ok,
                        detail=(
                            f"Batch '{summary.batch_id}' succeeded={summary.succeeded_count}/{len(prompts)}, "
                            f"failed={summary.failed_count}."
                        ),
                    )
                )
                try:
                    audit_report = auditor.audit_batch_run(summary=summary, telemetry=self.telemetry)
                    audit_ok = audit_report.passed
                    audited_batches = 1
                    checks.append(
                        ReleaseGateCheck(
                            name="ledger_audit_passed",
                            passed=audit_ok,
                            detail=(
                                f"Audit '{audit_report.audit_id}' verified {audit_report.verified_steps} step(s) "
                                f"and {audit_report.verified_receipts} receipt(s)."
                            ),
                        )
                    )
                except LedgerAuditError as exc:
                    checks.append(
                        ReleaseGateCheck(
                            name="ledger_audit_passed",
                            passed=False,
                            detail=str(exc),
                        )
                    )
            except BatchOrchestratorError as exc:
                checks.append(
                    ReleaseGateCheck(
                        name="batch_execution_clean",
                        passed=False,
                        detail=str(exc),
                    )
                )
                checks.append(
                    ReleaseGateCheck(
                        name="ledger_audit_passed",
                        passed=False,
                        detail="Skipped ledger audit because probe batch halted fail-closed.",
                    )
                )

        # Check 3: Telemetry event capture
        event_count = len(self.telemetry.events())
        telemetry_ok = event_count > 0
        checks.append(
            ReleaseGateCheck(
                name="telemetry_events_recorded",
                passed=telemetry_ok,
                detail=f"Recorded {event_count} audit telemetry event(s).",
            )
        )

        overall_passed = all(item.passed for item in checks)
        report = ReleaseGateReport(
            gate_id=f"gate-{uuid4().hex[:12]}",
            version=self.version,
            passed=overall_passed,
            checks=tuple(checks),
            audited_batches=audited_batches,
            total_telemetry_events=event_count,
        )
        self.reports.append(report)

        if self.strict and not report.passed:
            failed_names = ", ".join(c.name for c in report.checks if not c.passed)
            raise ReleaseGateError(
                f"Release gate '{report.gate_id}' failed for v{self.version}: {failed_names}"
            )

        return report