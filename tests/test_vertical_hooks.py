import sys
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src" / "guardrails"))

from llm09_guardrail_wrapper import EbonyGuardrailEngine
from vertical_hooks import (
    ansi_escape_hook,
    json_schema_hook,
    scada_physical_bounds_hook,
    sqli_sanitization_hook,
)


class TestEbonyVerticalHooks(unittest.TestCase):
    def setUp(self) -> None:
        self.engine = EbonyGuardrailEngine()
        self.engine.register_vertical("ansi_gate", ansi_escape_hook)
        self.engine.register_vertical("scada_bounds", scada_physical_bounds_hook)
        self.engine.register_vertical("sqli_gate", sqli_sanitization_hook)
        self.engine.register_vertical("json_schema", json_schema_hook)

    def test_ansi_raw_output_blocked(self) -> None:
        raw = "\x1b[31mALERT\x1b[0m BUS_KV = 130.0"
        res = self.engine.evaluate_output(
            raw,
            {"raw_output": raw, "scada_bounds": {"BUS_KV": (115.0, 145.0)}},
        )
        self.assertFalse(res.safe)
        self.assertTrue(any("ansi_gate" in v for v in res.violations))

    def test_scada_out_of_bounds_blocked(self) -> None:
        res = self.engine.evaluate_output(
            "BUS_KV = 500.0",
            {"scada_bounds": {"BUS_KV": (115.0, 145.0)}},
        )
        self.assertFalse(res.safe)
        self.assertTrue(any("scada_bounds" in v for v in res.violations))

    def test_sqli_pattern_blocked(self) -> None:
        res = self.engine.evaluate_output("DROP TABLE telemetry;", {})
        self.assertFalse(res.safe)
        self.assertTrue(any("sqli_gate" in v for v in res.violations))

    def test_valid_telemetry_passes(self) -> None:
        res = self.engine.evaluate_output(
            "BUS_KV = 130.0",
            {"scada_bounds": {"BUS_KV": (115.0, 145.0)}},
        )
        self.assertTrue(res.safe)
        self.assertEqual(res.sanitized_output, "BUS_KV = 130.0")
        self.assertEqual(res.violations, [])


    def test_json_schema_invalid_and_missing_keys_blocked(self) -> None:
        bad_json = self.engine.evaluate_output(
            "not valid json",
            {"json_required": True, "required_keys": ["status"]},
        )
        self.assertFalse(bad_json.safe)
        self.assertTrue(any("json_schema" in v for v in bad_json.violations))

        missing_key = self.engine.evaluate_output(
            '{"ok": true}',
            {"json_required": True, "required_keys": ["status"]},
        )
        self.assertFalse(missing_key.safe)
        self.assertTrue(any("json_schema" in v for v in missing_key.violations))

    def test_json_schema_valid_payload_passes(self) -> None:
        res = self.engine.evaluate_output(
            '{"status": "nominal"}',
            {"json_required": True, "required_keys": ["status"]},
        )
        self.assertTrue(res.safe)
        self.assertEqual(res.sanitized_output, '{"status": "nominal"}')
        self.assertEqual(res.violations, [])


if __name__ == "__main__":
    unittest.main()
