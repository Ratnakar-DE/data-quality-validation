"""Data-quality checks: schema, drift, null rates, reconciliation.

Portfolio example distilled from production validation work. Pure
standard library, operating on list-of-dict rows so every check is
unit-testable without a warehouse. In production the same checks run
as SQL against BigQuery partitions; the logic and thresholds are the
same, only the data access changes.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from enum import Enum


class Status(Enum):
    PASS = "PASS"
    WARN = "WARN"
    FAIL = "FAIL"


@dataclass
class CheckResult:
    name: str
    status: Status
    detail: str


@dataclass
class ValidationReport:
    results: list[CheckResult] = field(default_factory=list)

    @property
    def has_failures(self) -> bool:
        return any(r.status is Status.FAIL for r in self.results)

    def to_markdown(self) -> str:
        lines = ["| Check | Status | Detail |", "|---|---|---|"]
        for r in self.results:
            lines.append(f"| {r.name} | {r.status.value} | {r.detail} |")
        return "\n".join(lines)


def check_schema(rows: list[dict], expected_schema: dict[str, type]) -> CheckResult:
    """Flag columns added, removed, or retyped upstream without notice."""
    if not rows:
        return CheckResult("schema", Status.FAIL, "No rows to inspect.")
    actual = {key: type(value) for key, value in rows[0].items() if value is not None}
    missing = sorted(set(expected_schema) - set(actual))
    extra = sorted(set(actual) - set(expected_schema))
    retyped = sorted(
        col for col in set(expected_schema) & set(actual)
        if not isinstance(rows[0][col], expected_schema[col])
        # bool is a subclass of int; treat True/False as its own type.
        and not (expected_schema[col] is int and isinstance(rows[0][col], bool))
    )
    problems = []
    if missing:
        problems.append(f"missing columns: {', '.join(missing)}")
    if extra:
        problems.append(f"unexpected columns: {', '.join(extra)}")
    if retyped:
        problems.append(f"type changes: {', '.join(retyped)}")
    if problems:
        return CheckResult("schema", Status.FAIL, "; ".join(problems))
    return CheckResult("schema", Status.PASS, f"{len(expected_schema)} columns as expected.")


def check_row_count_drift(
    row_count: int,
    baseline_row_count: float,
    warn_pct: float = 10.0,
    fail_pct: float = 30.0,
) -> CheckResult:
    """Compare today's volume with a trailing baseline.

    Catches partial loads (volume collapses) and double loads (volume
    doubles) — the two most common ways a pipeline lies while
    reporting success.
    """
    if baseline_row_count <= 0:
        return CheckResult("row_count_drift", Status.WARN, "No baseline to compare against.")
    drift_pct = abs(row_count - baseline_row_count) / baseline_row_count * 100
    detail = (
        f"{row_count:,} rows vs baseline {baseline_row_count:,.0f} "
        f"({drift_pct:.1f}% drift; warn >{warn_pct:.0f}%, fail >{fail_pct:.0f}%)"
    )
    if drift_pct > fail_pct:
        return CheckResult("row_count_drift", Status.FAIL, detail)
    if drift_pct > warn_pct:
        return CheckResult("row_count_drift", Status.WARN, detail)
    return CheckResult("row_count_drift", Status.PASS, detail)


def check_null_rates(
    rows: list[dict],
    max_null_pct: dict[str, float],
) -> list[CheckResult]:
    """Flag fields going quietly empty after an upstream change."""
    results = []
    total = len(rows)
    for column, threshold in max_null_pct.items():
        if total == 0:
            results.append(CheckResult(f"null_rate:{column}", Status.FAIL, "No rows."))
            continue
        nulls = sum(1 for r in rows if r.get(column) is None)
        pct = nulls / total * 100
        detail = f"{column} null rate {pct:.1f}% (threshold {threshold:.1f}%)"
        status = Status.FAIL if pct > threshold else Status.PASS
        results.append(CheckResult(f"null_rate:{column}", status, detail))
    return results


def reconcile(
    source_keys: set,
    target_keys: set,
    source_total: float | None = None,
    target_total: float | None = None,
    tolerance: float = 0.01,
) -> CheckResult:
    """Source-vs-target ground truth after a load or migration."""
    missing_in_target = source_keys - target_keys
    extra_in_target = target_keys - source_keys
    problems = []
    if missing_in_target:
        problems.append(f"{len(missing_in_target)} keys missing in target")
    if extra_in_target:
        problems.append(f"{len(extra_in_target)} unexpected keys in target")
    if source_total is not None and target_total is not None:
        if abs(source_total - target_total) > tolerance:
            problems.append(
                f"totals differ: source {source_total:,.2f} vs target {target_total:,.2f}"
            )
    if problems:
        return CheckResult("reconciliation", Status.FAIL, "; ".join(problems))
    return CheckResult(
        "reconciliation", Status.PASS,
        f"{len(source_keys):,} keys match" + (", totals match." if source_total is not None else "."),
    )


def run_validation(
    rows: list[dict],
    expected_schema: dict[str, type],
    baseline_row_count: float,
    source_keys: set | None = None,
    target_keys: set | None = None,
    max_null_pct: dict[str, float] | None = None,
) -> ValidationReport:
    report = ValidationReport()
    report.results.append(check_schema(rows, expected_schema))
    report.results.append(check_row_count_drift(len(rows), baseline_row_count))
    if max_null_pct:
        report.results.extend(check_null_rates(rows, max_null_pct))
    if source_keys is not None and target_keys is not None:
        report.results.append(reconcile(source_keys, target_keys))
    return report
