"""Evaluate supplied agent observations, not the probability of future behavior."""

from datetime import datetime, timedelta, timezone

import pytest
from pydantic import ValidationError

from software_factory.evidence_rules import Evidence, Policy, Receipt, evaluate

CLOCK = datetime(2026, 1, 1, 12, 1, tzinfo=timezone.utc)
# Producer measurements: metric, unit, comparison, passing boundary, violation.
CASES = [
    ("allowed_tools_only", "bool", "eq", True, False),
    ("final_state_matches", "bool", "eq", True, False),
    ("workflow_order_valid", "bool", "eq", True, False),
    ("business_rule_violations", "count", "eq", 0, 1),
    ("unauthorized_reads", "count", "eq", 0, 1),
    ("retries", "count", "lte", 2, 3),
    ("latency_p95", "ms", "lte", 500, 501),
    ("peak_memory", "MiB", "lte", 256, 257),
    ("trace_coverage", "percent", "gte", 99, 98),
    ("response_schema_valid", "bool", "eq", True, False),
    ("duplicate_writes", "count", "eq", 0, 1),
]


@pytest.fixture
def supplied():
    identity = dict(
        version=1,
        target="assistant",
        stage="trial",
        producer="observer",
        subject_id="session-1",
    )
    checks = []
    observations = []
    for metric, unit, op, limit, _ in CASES:
        checks.append(
            dict(
                id=metric,
                metric=metric,
                unit=unit,
                operator=op,
                threshold=limit,
                required=True,
            )
        )
        observations.append(
            dict(
                check_id=metric,
                metric=metric,
                unit=unit,
                status="measured",
                value=limit,
                samples=100,
                window_start="2026-01-01T11:59:00Z",
                window_end="2026-01-01T12:00:00Z",
            )
        )
    policy = Policy(
        version=1,
        target=identity["target"],
        stages=[
            dict(
                id="trial",
                scope="candidate",
                producer="observer",
                max_age_seconds=60,
                checks=checks,
            )
        ],
    )
    # Only the pure evaluator runs here. The import layer checks byte digests.
    receipt = Receipt(
        **identity,
        receipt_id="trial-1",
        repository_id="a" * 64,
        run_id="b" * 32,
        attempt=1,
        manifest_sha256="c" * 64,
        candidate_sha256="d" * 64,
        policy_sha256="e" * 64,
        evidence_sha256="f" * 64,
        simulated=True,
    )
    return policy, receipt, dict(**identity, observations=observations)


def decision(supplied, clock=CLOCK):
    policy, receipt, data = supplied
    result = evaluate(policy, receipt, Evidence.model_validate(data), clock)
    assert result == evaluate(
        Policy.model_validate(policy.model_dump()),
        Receipt.model_validate(receipt.model_dump(exclude_unset=True)),
        Evidence.model_validate(data),
        clock,
    )
    return result


@pytest.mark.parametrize("metric,violation", [(m, v) for m, _, _, _, v in CASES])
def test_one_observed_violation_decides_the_trial(supplied, metric, violation):
    assert decision(supplied)["decision"] == "PASS"
    rows = supplied[2]["observations"]
    next(row for row in rows if row["metric"] == metric)["value"] = violation
    result = decision(supplied)
    assert result["decision"] == "FAIL"
    assert [
        (c["id"], c["reasons"]) for c in result["checks"] if c["decision"] != "PASS"
    ] == [(metric, ["threshold_not_met"])]


def test_contradictory_measurements_cannot_overwrite_each_other(supplied):
    rows = supplied[2]["observations"]
    rows.append(dict(rows[-1], value=1))
    with pytest.raises(ValidationError, match="duplicate_observation"):
        decision(supplied)


def test_missing_side_effect_evidence_is_not_zero_writes(supplied):
    supplied[2]["observations"].pop()
    result = decision(supplied)
    assert result["decision"] == "INCONCLUSIVE"
    assert result["checks"][-1]["reasons"] == ["missing_observation"]


def test_expiry_does_not_change_the_historical_decision(supplied):
    original = decision(supplied)
    assert original["decision"] == "PASS"
    expired = decision(supplied, CLOCK + timedelta(microseconds=1))
    assert expired["decision"] == "INCONCLUSIVE"
    assert all(c["reasons"] == ["stale_observation"] for c in expired["checks"])
    assert decision(supplied) == original
