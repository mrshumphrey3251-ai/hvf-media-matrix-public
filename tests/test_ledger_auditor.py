import sys
from pathlib import Path

import pytest

REPO_ROOT = Path(__file__).resolve().parents[1]
if str(REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(REPO_ROOT))

from src.capabilities.audit_telemetry import AuditTelemetryRecorder
from src.capabilities.batch_orchestrator import BatchOrchestrator, BatchRunSummary, BatchStepResult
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
    return orchestrator, telemetry


def test_ledger_auditor_passes_valid_batch_and_telemetry():
    orchestrator, telemetry = _build_stack()
    summary = orchestrator.run_batch(["disk alert", "health check"])
    auditor = LedgerAuditor(strict=True)

    report = auditor.audit_batch_run(summary=summary, telemetry=telemetry)
    assert report.passed is True
    assert report.verified_steps == 2
    assert report.verified_receipts == 2
    assert report.verified_events > 0
    assert report.issues == ()


def test_ledger_auditor_fails_closed_on_missing_success_receipt():
    corrupted = BatchRunSummary(
        batch_id="batch-corrupt-1",
        total_attempted=1,
        succeeded_count=1,
        failed_count=0,
        halted_early=False,
        steps=(
            BatchStepResult(
                step_index=1,
                prompt="phantom success",
                succeeded=True,
                route_name="alert_route",
                output="ok",
                error=None,
                receipt=None,
            ),
        ),
    )
    auditor = LedgerAuditor(strict=True)

    with pytest.raises(LedgerAuditError, match="MISSING_SUCCESS_RECEIPT"):
        auditor.audit_batch_run(summary=corrupted)


def test_ledger_auditor_non_strict_returns_issues_without_raising():
    orchestrator, _ = _build_stack()
    summary = orchestrator.run_batch(["disk alert"])
    empty_telemetry = AuditTelemetryRecorder()
    auditor = LedgerAuditor(strict=False)

    report = auditor.audit_batch_run(summary=summary, telemetry=empty_telemetry)
    assert report.passed is False
    assert any(issue.code == "MISSING_AUDIT_TELEMETRY" for issue in report.issues)