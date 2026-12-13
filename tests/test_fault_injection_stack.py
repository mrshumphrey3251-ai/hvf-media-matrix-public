from dataclasses import replace
from pathlib import Path
import sys

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

import pytest

from src.capabilities.audit_telemetry import AuditTelemetryRecorder
from src.capabilities.batch_orchestrator import BatchOrchestrator, BatchOrchestratorError
from src.capabilities.execution_envelope import ExecutionEnvelope, ExecutionEnvelopeError
from src.capabilities.guardrail_bridge import GuardrailBridge
from src.capabilities.ledger_auditor import LedgerAuditError, LedgerAuditor
from src.capabilities.release_gate import ReleaseGate, ReleaseGateError
from src.capabilities.route_policy import RoutePolicyResolver
from src.capabilities.routing_memory import CapabilityRouter, MemoryBoundaryStore
from src.capabilities.skill_registry import SkillCapabilityRegistry


def _build_fault_stack(
    pre_hook_factory=None,
    post_hook_factory=None,
    fallback="safe.default",
    strict=True,
):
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
    pre_hooks = pre_hook_factory(telemetry) if pre_hook_factory is not None else [telemetry.as_pre_hook()]
    post_hooks = post_hook_factory(telemetry) if post_hook_factory is not None else [telemetry.as_post_hook()]
    bridge = GuardrailBridge(
        registry=registry,
        pre_hooks=pre_hooks,
        post_hooks=post_hooks,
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
    auditor = LedgerAuditor(strict=strict)
    gate = ReleaseGate(
        orchestrator=orchestrator,
        telemetry=telemetry,
        auditor=auditor,
        strict=strict,
    )
    return registry, resolver, bridge, orchestrator, auditor, gate, telemetry


def test_fault_disabled_primary_capability_with_no_fallback_fails_closed():
    registry, _, _, orchestrator, _, gate, _ = _build_fault_stack(
        fallback=None,
        strict=True,
    )
    registry.set_enabled("ops.alert", False)

    with pytest.raises(ReleaseGateError):
        gate.evaluate(["critical alert probe"])

    non_strict_gate = ReleaseGate(
        orchestrator=orchestrator,
        telemetry=gate.telemetry,
        auditor=LedgerAuditor(strict=False),
        strict=False,
    )
    report = non_strict_gate.evaluate(["critical alert probe"])
    assert report.passed is False


def test_fault_guardrail_post_hook_violation_halts_batch_and_seals_envelope():
    def _make_post_hooks(rec):
        def _is_safe_output(output):
            if "secret-token" in str(output):
                return (False, "Blocked sensitive output in post-hook", output)
            return (True, "passed", output)

        return [rec.make_hook("post", _is_safe_output)]

    registry, resolver, _, orchestrator, _, _, telemetry = _build_fault_stack(
        post_hook_factory=_make_post_hooks,
        strict=True,
    )
    registry.register(
        name="ops.leak",
        version="1.0.0",
        handler=lambda prompt, context=None: "secret-token-leaked",
    )
    resolver.add_policy_route(
        name="leak_route",
        capability="ops.leak",
        matcher=lambda prompt, ctx: "leak" in prompt.lower(),
        priority=5,
    )

    with pytest.raises(BatchOrchestratorError, match="post guardrail blocked"):
        orchestrator.run_batch(["safe ping", "leak payload"])

    blocked_events = telemetry.by_kind("guardrail_blocked")
    assert len(blocked_events) >= 1
    assert any(ev.allowed is False and ev.stage == "post" for ev in blocked_events)

    envelope = ExecutionEnvelope(resolver=resolver, telemetry=telemetry, max_calls=3)
    with pytest.raises(ExecutionEnvelopeError):
        envelope.execute("leak payload")
    assert envelope.sealed is True
    with pytest.raises(ExecutionEnvelopeError):
        envelope.execute("safe ping")


def test_fault_missing_audit_telemetry_detected_by_ledger_auditor_and_gate():
    _, _, _, orchestrator, _, _, _ = _build_fault_stack(strict=True)
    silent_telemetry = AuditTelemetryRecorder()
    summary = orchestrator.run_batch(["alert check"])

    strict_auditor = LedgerAuditor(strict=True)
    with pytest.raises(LedgerAuditError):
        strict_auditor.audit_batch_run(summary=summary, telemetry=silent_telemetry)

    lenient_auditor = LedgerAuditor(strict=False)
    audit_report = lenient_auditor.audit_batch_run(summary=summary, telemetry=silent_telemetry)
    assert audit_report.passed is False
    assert any(issue.code == "MISSING_AUDIT_TELEMETRY" for issue in audit_report.issues)


def test_fault_ledger_count_and_halt_state_mismatches():
    _, _, _, orchestrator, _, _, telemetry = _build_fault_stack(strict=True)
    summary = orchestrator.run_batch(["disk alert", "status check"])

    step_mismatch = replace(summary, total_attempted=3)
    outcome_mismatch = replace(summary, succeeded_count=1, failed_count=0)
    halt_mismatch = replace(summary, halted_early=True, failed_count=0)

    strict_auditor = LedgerAuditor(strict=True)
    for tampered in (step_mismatch, outcome_mismatch, halt_mismatch):
        with pytest.raises(LedgerAuditError):
            strict_auditor.audit_batch_run(summary=tampered, telemetry=telemetry)

    lenient_auditor = LedgerAuditor(strict=False)
    r1 = lenient_auditor.audit_batch_run(summary=step_mismatch, telemetry=telemetry)
    r2 = lenient_auditor.audit_batch_run(summary=outcome_mismatch, telemetry=telemetry)
    r3 = lenient_auditor.audit_batch_run(summary=halt_mismatch, telemetry=telemetry)

    assert any(i.code == "STEP_COUNT_MISMATCH" for i in r1.issues)
    assert any(i.code == "OUTCOME_COUNT_MISMATCH" for i in r2.issues)
    assert any(i.code == "INVALID_HALT_STATE" for i in r3.issues)


def test_fault_non_sequential_step_index_detected():
    _, _, _, orchestrator, _, _, telemetry = _build_fault_stack(strict=True)
    summary = orchestrator.run_batch(["disk alert", "status check"])
    reindexed_steps = (
        replace(summary.steps[0], step_index=1),
        replace(summary.steps[1], step_index=3),
    )
    tampered = replace(summary, steps=reindexed_steps)

    strict_auditor = LedgerAuditor(strict=True)
    with pytest.raises(LedgerAuditError, match="NON_SEQUENTIAL_STEP"):
        strict_auditor.audit_batch_run(summary=tampered, telemetry=telemetry)

    lenient_auditor = LedgerAuditor(strict=False)
    report = lenient_auditor.audit_batch_run(summary=tampered, telemetry=telemetry)
    assert report.passed is False
    assert any(i.code == "NON_SEQUENTIAL_STEP" and i.step_index == 3 for i in report.issues)


def test_fault_orphan_envelope_execution_and_duplicate_execution_id():
    _, resolver, _, orchestrator, _, _, telemetry = _build_fault_stack(strict=True)
    summary = orchestrator.run_batch(["disk alert"])

    orphan_env = ExecutionEnvelope(resolver=resolver, telemetry=telemetry, max_calls=2)
    orphan_env.execute("status check")

    strict_auditor = LedgerAuditor(strict=True)
    with pytest.raises(LedgerAuditError, match="ORPHAN_ENVELOPE_EXECUTION"):
        strict_auditor.audit_batch_run(
            summary=summary,
            envelopes=[orphan_env],
            telemetry=telemetry,
        )

    dup_receipt = replace(summary.steps[0].receipt, execution_id=summary.steps[0].receipt.execution_id)
    dup_steps = (
        summary.steps[0],
        replace(summary.steps[0], step_index=2, receipt=dup_receipt),
    )
    dup_summary = replace(
        summary,
        total_attempted=2,
        succeeded_count=2,
        steps=dup_steps,
    )
    with pytest.raises(LedgerAuditError, match="DUPLICATE_EXECUTION_ID"):
        strict_auditor.audit_batch_run(summary=dup_summary, telemetry=telemetry)