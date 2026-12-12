import json
from pathlib import Path
import sys

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from src.guardrails.truth_boundary_guard import TruthBoundaryGuard, truth_boundary_hook


def test_valid_truth_boundary_payload_passes():
    guard = TruthBoundaryGuard()
    payload = {
        "required_boundaries": ["fact", "inference", "recommendation"],
        "claims": [
            {
                "boundary": "fact",
                "statement": "Pytest suite ran 9 tests in 0.04s on commit 7445b952.",
                "sources": ["local pytest run"],
            },
            {
                "boundary": "inference",
                "statement": "Adding truth boundary validation reduces silent conflation of assumptions with verified state.",
                "assumptions": ["Callers supply structured claim metadata"],
            },
            {
                "boundary": "recommendation",
                "statement": "Require explicit boundary tags on high-consequence operational outputs.",
                "rationale": "Keeps operator accountability clear before downstream action.",
            },
        ],
    }
    res = guard.evaluate_payload(payload)
    assert res.passed is True
    assert res.violations == []
    assert res.fact_count == 1
    assert res.inference_count == 1
    assert res.recommendation_count == 1


def test_fact_without_source_is_blocked():
    payload = {
        "claims": [
            {
                "boundary": "fact",
                "statement": "The control plane is isolated.",
                "sources": [],
            }
        ]
    }
    res = TruthBoundaryGuard().evaluate_payload(payload)
    assert res.passed is False
    assert any("source reference" in v for v in res.violations)


def test_missing_required_boundary_and_hook_integration():
    output = json.dumps(
        {
            "claims": [
                {
                    "boundary": "fact",
                    "statement": "Observed test pass rate is 9/9.",
                    "sources": ["pytest output"],
                }
            ]
        }
    )
    context = {
        "truth_boundary_required": True,
        "required_boundaries": ["fact", "inference"],
    }
    violation = truth_boundary_hook(output, context)
    assert violation is not None
    assert "inference" in violation
