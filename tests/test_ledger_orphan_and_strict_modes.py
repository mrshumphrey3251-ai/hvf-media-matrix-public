from pathlib import Path
import sys

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

import pytest

from src.capabilities.audit_telemetry import AuditTelemetryRecorder
from src.capabilities.batch_orchestrator import BatchOrchestrator, BatchRunSummary, BatchStepResult
from src.capabilities.execution_envelope import ExecutionEnvelope, ExecutionReceipt
from src.capabilities.guardrail_bridge import GuardrailBridge
from src.capabilities.ledger_auditor import LedgerAuditError, LedgerAuditor
from src.capabilities.route_policy import RoutePolicyResolver
from src.capabilities.routing_memory import CapabilityRouter, MemoryBoundaryStore
from src.capabilities.skill_registry import SkillCapabilityRegistry


def _build_stack(fallback="safe.default"):
    telemetry = AuditTelemetryRecorder()
    registry = SkillCapabilityRegistry()
    registry.register(
        name="ops.alert",
        version="1.0.0",
        handler=lambda prompt, context=None: f"ops:{prompt}",
    )
    registry.register(
        name="safe.default",
        version="1.0.0",
        handler=lambda prompt, context=None: f"safe:{prompt}",
    )
    memory = MemoryBoundaryStore()
    memory.set_durable("env", "ebony-prod")
    bridge = GuardrailBridge(
        registry=registry,
        pre_hooks=[telemetry.as_pre_hook()],
        post_hooks=[telemetry.as_post_hook()],
    )
    router = CapabilityRouter(registry=registry, memory=memory, bridge=bridge)
    resolver = RoutePolicyResolver(
        router=router,
        registry=registry,
        bridge=bridge,
        telemetry=telemetry,
        fallback_capability=fallback,
    )
    resolver.add_policy_route(
        name="alert_route",
        capability="ops.alert",
        matcher=lambda prompt, ctx: "alert" in prompt.lower(),
        priority=10,
    )
    orchestrator = BatchOrchestrator(resolver=resolver, telemetry=telemetry)
    return orchestrator, resolver, telemetry


def test_empty_batch_passes_strict_audit():
    orchestrator, _, telemetry = _build_stack()
    summary = orchestrator.run_batch([])
    auditor = LedgerAuditor(strict=True)

    report = auditor.audit_batch_run(summary=summary, telemetry=telemetry)
    assert report.passed is True
    assert report.verified_steps == 0
    assert report.verified_receipts == 0
    assert report.issues == ()


def test_orphan_receipt_fails_strict_and_reports_issue_in_non_strict():
    orchestrator, resolver, telemetry = _build_stack()
    summary = orchestrator.run_batch(["cpu alert"])

    orphan_env = ExecutionEnvelope(resolver=resolver, telemetry=telemetry)
    orphan_env.execute("memory alert")

    strict_auditor = LedgerAuditor(strict=True)
    with pytest.raises(LedgerAuditError):
        strict_auditor.audit_batch_run(
            summary=summary,
            envelopes=[orphan_env],
            telemetry=telemetry,
        )

    lenient_auditor = LedgerAuditor(strict=False)
    report = lenient_auditor.audit_batch_run(
        summary=summary,
        envelopes=[orphan_env],
        telemetry=telemetry,
    )
    assert report.passed is False
    assert any(issue.code == "ORPHAN_ENVELOPE_EXECUTION" for issue in report.issues)


def test_duplicate_execution_id_detected_across_steps():
    orchestrator, _, telemetry = _build_stack()
    summary = orchestrator.run_batch(["alert one", "alert two"])
    step_one = summary.steps[0]
    step_two = summary.steps[1]
    assert step_one.receipt is not None
    assert step_two.receipt is not None

    cloned_receipt = ExecutionReceipt(
        execution_id=step_one.receipt.execution_id,
        call_index=step_two.receipt.call_index,
        prompt=step_two.prompt,
        route_name=step_two.route_name,
        capability=step_two.receipt.capability,
        allowed=True,
        status="succeeded",
        output=step_two.output,
        error=None,
        telemetry_events_after=step_two.receipt.telemetry_events_after,
    )
    dup_summary = BatchRunSummary(
        batch_id=summary.batch_id,
        total_attempted=2,
        succeeded_count=2,
        failed_count=0,
        halted_early=False,
        steps=(
            step_one,
            BatchStepResult(
                step_index=step_two.step_index,
                prompt=step_two.prompt,
                succeeded=True,
                route_name=step_two.route_name,
                output=step_two.output,
                error=None,
                receipt=cloned_receipt,
            ),
        ),
    )

    strict_auditor = LedgerAuditor(strict=True)
    with pytest.raises(LedgerAuditError):
        strict_auditor.audit_batch_run(summary=dup_summary, telemetry=telemetry)

    lenient_auditor = LedgerAuditor(strict=False)
    report = lenient_auditor.audit_batch_run(summary=dup_summary, telemetry=telemetry)
    assert report.passed is False
    assert any(issue.code == "DUPLICATE_EXECUTION_ID" for issue in report.issues)