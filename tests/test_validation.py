import os
import sys
import unittest

sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))

from validation import (
    Status,
    check_null_rates,
    check_row_count_drift,
    check_schema,
    reconcile,
    run_validation,
)

ROWS = [
    {"order_id": 1, "customer_id": "c1", "order_total": 10.0},
    {"order_id": 2, "customer_id": "c2", "order_total": 20.0},
    {"order_id": 3, "customer_id": None, "order_total": 30.0},
]
SCHEMA = {"order_id": int, "customer_id": str, "order_total": float}


class TestSchema(unittest.TestCase):
    def test_clean_schema_passes(self):
        self.assertIs(check_schema(ROWS, SCHEMA).status, Status.PASS)

    def test_missing_column_fails(self):
        result = check_schema([{"order_id": 1}], SCHEMA)
        self.assertIs(result.status, Status.FAIL)
        self.assertIn("missing columns", result.detail)

    def test_retyped_column_fails(self):
        rows = [dict(ROWS[0], order_total="10.00")]
        result = check_schema(rows, SCHEMA)
        self.assertIs(result.status, Status.FAIL)
        self.assertIn("type changes: order_total", result.detail)


class TestDrift(unittest.TestCase):
    def test_small_drift_passes(self):
        self.assertIs(check_row_count_drift(10_500, 10_000).status, Status.PASS)

    def test_moderate_drift_warns(self):
        self.assertIs(check_row_count_drift(8_500, 10_000).status, Status.WARN)

    def test_collapsed_volume_fails(self):
        self.assertIs(check_row_count_drift(4_000, 10_000).status, Status.FAIL)


class TestNullRates(unittest.TestCase):
    def test_null_spike_fails(self):
        (result,) = check_null_rates(ROWS, {"customer_id": 1.0})
        self.assertIs(result.status, Status.FAIL)  # 33% null vs 1% threshold


class TestReconcile(unittest.TestCase):
    def test_matching_keys_and_totals_pass(self):
        result = reconcile({1, 2, 3}, {1, 2, 3}, 60.0, 60.0)
        self.assertIs(result.status, Status.PASS)

    def test_missing_key_fails(self):
        result = reconcile({1, 2, 3}, {1, 2})
        self.assertIs(result.status, Status.FAIL)
        self.assertIn("1 keys missing in target", result.detail)


class TestRunValidation(unittest.TestCase):
    def test_report_aggregates(self):
        report = run_validation(
            ROWS, SCHEMA, baseline_row_count=3,
            source_keys={1, 2, 3}, target_keys={1, 2, 3},
            max_null_pct={"order_id": 0.0},
        )
        self.assertFalse(report.has_failures)
        self.assertIn("| schema | PASS |", report.to_markdown())


if __name__ == "__main__":
    unittest.main()
