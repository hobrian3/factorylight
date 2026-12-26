"""Synthetic evidence checks. No candidate execution, files, or live calls."""

from copy import deepcopy
from datetime import datetime, timezone

import pytest

from software_factory.evidence_rules import (
    Evidence,
    Policy,
    Receipt,
    evaluate,
    strict_json,
)
from software_factory.models import Model

CLOCK = datetime(2030, 1, 1, 12, 6, tzinfo=timezone.utc)
SHA = "a" * 64


@pytest.fixture
def inputs():
    policy = {
        "version": 1,
        "target": "service",
        "stages": [
            {
                "id": "latency",
                "scope": "candidate",
                "producer": "probe",
                "max_age_seconds": 60,
                "checks": [
                    {
                        "id": "p95",
                        "metric": "latency",
                        "operator": "lte",
                        "threshold": 250,
                        "unit": "ms",
                        "required": True,
                        "min_samples": 100,
                        "min_window_seconds": 300,
                    }
                ],
            }
        ],
    }
    receipt = {
        "version": 1,
        "receipt_id": "receipt-1",
        "repository_id": SHA,
        "target": "service",
        "stage": "latency",
        "producer": "probe",
        "subject_id": "candidate-1",
        "run_id": "b" * 32,
        "attempt": 1,
        "manifest_sha256": SHA,
        "candidate_sha256": SHA,
        "policy_sha256": SHA,
        "evidence_sha256": SHA,
        "simulated": False,
    }
    evidence = {
        "version": 1,
        "target": "service",
        "stage": "latency",
        "producer": "probe",
        "subject_id": "candidate-1",
        "observations": [
            {
                "check_id": "p95",
                "metric": "latency",
                "status": "measured",
                "value": 250,
                "unit": "ms",
                "samples": 100,
                "window_start": "2030-01-01T12:00:00Z",
                "window_end": "2030-01-01T12:05:00Z",
            }
        ],
    }
    return policy, receipt, evidence


def run(inputs, clock=CLOCK):
    policy, receipt, evidence = inputs
    return evaluate(Policy(**policy), Receipt(**receipt), Evidence(**evidence), clock)


@pytest.mark.parametrize(
    ("value", "decision"), [(249, "PASS"), (250, "PASS"), (251, "FAIL")]
)
def test_inclusive_latency_boundary(inputs, value, decision):
    inputs[2]["observations"][0]["value"] = value
    before = deepcopy(inputs)
    result = run(inputs)
    assert result["decision"] == decision
    assert result["checks"][0]["decision"] == decision
    assert result["checks"][0]["expected"]["threshold"] == 250
    assert result["checks"][0]["observed"]["value"] == value
    assert inputs == before
    assert issubclass(Policy, Model)


@pytest.mark.parametrize(
    ("field", "value", "reason"),
    [
        ("samples", 99, "insufficient_samples"),
        ("samples", 0, "insufficient_samples"),
        ("window_start", "2030-01-01T12:00:00.000001Z", "short_window"),
        ("window_end", "2030-01-01T12:04:59.999999Z", "stale_observation"),
    ],
)
def test_incomplete_boundaries(inputs, field, value, reason):
    inputs[2]["observations"][0][field] = value
    result = run(inputs)
    assert result["decision"] == "INCONCLUSIVE"
    assert reason in result["checks"][0]["reasons"]


def test_all_reasons_survive(inputs):
    observation = inputs[2]["observations"][0]
    observation.update(samples=1, value=251, window_end="2030-01-01T12:04:00Z")
    assert run(inputs)["checks"][0]["reasons"] == [
        "stale_observation",
        "insufficient_samples",
        "short_window",
        "threshold_not_met",
    ]


@pytest.mark.parametrize("status", ["skipped", "errored", "unavailable", None])
def test_missing_or_unmeasured(inputs, status):
    inputs[2]["observations"] = (
        []
        if status is None
        else [
            {
                "check_id": "p95",
                "metric": "latency",
                "status": status,
            }
        ]
    )
    result = run(inputs)
    assert result["decision"] == "INCONCLUSIVE"
    assert result["checks"][0]["reasons"] == [status or "missing_observation"]


def add_check(inputs, *, required, measured=True, value=251):
    check = deepcopy(inputs[0]["stages"][0]["checks"][0])
    check.update(id="second", required=required)
    inputs[0]["stages"][0]["checks"].append(check)
    if measured:
        observation = deepcopy(inputs[2]["observations"][0])
        observation.update(check_id="second", value=value)
        inputs[2]["observations"].append(observation)


@pytest.mark.parametrize("measured", [True, False])
def test_optional_cannot_decide(inputs, measured):
    add_check(inputs, required=False, measured=measured)
    result = run(inputs)
    assert result["decision"] == "PASS"
    assert result["checks"][1]["decision"] == ("FAIL" if measured else "INCONCLUSIVE")


def test_required_fail_beats_incomplete(inputs):
    add_check(inputs, required=True, measured=False)
    inputs[2]["observations"][0]["value"] = 251
    assert run(inputs)["decision"] == "FAIL"
    inputs[2]["observations"][0]["value"] = 250
    assert run(inputs)["decision"] == "INCONCLUSIVE"


@pytest.mark.parametrize(
    ("operator", "threshold", "value", "decision"),
    [
        ("eq", True, True, "PASS"),
        ("eq", False, True, "FAIL"),
        ("eq", 250.0, 250, "PASS"),
        ("gte", 250, 250, "PASS"),
        ("gte", 250, 249.0, "FAIL"),
    ],
)
def test_operators_and_types(inputs, operator, threshold, value, decision):
    inputs[0]["stages"][0]["checks"][0].update(operator=operator, threshold=threshold)
    inputs[2]["observations"][0]["value"] = value
    assert run(inputs)["decision"] == decision


def test_defaults_and_instant_window(inputs):
    check = inputs[0]["stages"][0]["checks"][0]
    del check["min_samples"], check["min_window_seconds"]
    observation = inputs[2]["observations"][0]
    observation.update(
        samples=1,
        window_start="2030-01-01T12:06:00Z",
        window_end="2030-01-01T12:06:00Z",
    )
    assert run(inputs)["decision"] == "PASS"


@pytest.mark.parametrize(
    "index,field,value,code",
    [
        (1, "target", "other", "target_mismatch"),
        (2, "target", "other", "target_mismatch"),
        (1, "stage", "other", "stage_mismatch"),
        (2, "stage", "other", "stage_mismatch"),
        (1, "producer", "other", "producer_mismatch"),
        (2, "producer", "other", "producer_mismatch"),
        (2, "subject_id", "other", "subject_mismatch"),
    ],
)
def test_cross_input_binding(inputs, index, field, value, code):
    inputs[index][field] = value
    with pytest.raises(ValueError, match=f"^{code}$"):
        run(inputs)


@pytest.mark.parametrize(
    "field,value,code",
    [
        ("check_id", "extra", "unknown_check"),
        ("metric", "other", "metric_mismatch"),
        ("unit", "seconds", "unit_mismatch"),
        ("value", True, "value_type_mismatch"),
        ("window_end", "2030-01-01T12:06:00.000001Z", "future_observation"),
        ("window_start", "2030-01-01T12:05:00.000001Z", "invalid_structure"),
    ],
)
def test_malformed_optional_blocks(inputs, field, value, code):
    add_check(inputs, required=False)
    inputs[2]["observations"][1][field] = value
    with pytest.raises(
        ValueError, match=None if code == "invalid_structure" else f"^{code}$"
    ):
        run(inputs)


def test_invalid_numbers(inputs):
    for value in ["250", None, float("inf"), float("nan"), [], {}]:
        for record, field in [
            (inputs[2]["observations"][0], "value"),
            (inputs[0]["stages"][0]["checks"][0], "threshold"),
        ]:
            original = record[field]
            record[field] = value
            with pytest.raises(ValueError):
                run(inputs)
            record[field] = original


def test_invalid_record_fields(inputs):
    for index, field, value in [
        (0, "version", True),
        (1, "version", 1.0),
        (2, "version", "1"),
        (0, "version", 2),
        (1, "simulated", 1),
        (1, "attempt", True),
        (1, "attempt", 1.0),
        (1, "attempt", 0),
        (1, "run_id", "B" * 32),
        (1, "candidate_sha256", "A" * 64),
        (2, "target", "bad\n"),
        (2, "subject_id", "é"),
        (1, "receipt_id", "x" * 129),
        (0, "extra", "secret"),
        (1, "extra", "secret"),
        (2, "extra", "secret"),
    ]:
        case = deepcopy(inputs)
        case[index][field] = value
        with pytest.raises(ValueError):
            run(case)


@pytest.mark.parametrize(
    "mutation",
    [
        "duplicate_stage",
        "duplicate_check",
        "duplicate_observation",
        "empty_stages",
        "empty_checks",
        "no_required",
        "boolean_order",
        "string_required",
        "extra_check_field",
        "negative_samples",
        "bool_samples",
        "offset_time",
        "invalid_date",
        "skipped_extra",
    ],
)
def test_invalid_structures(inputs, mutation):
    policy, _, evidence = inputs
    stage = policy["stages"][0]
    check = stage["checks"][0]
    observation = evidence["observations"][0]
    if mutation == "duplicate_stage":
        policy["stages"].append(deepcopy(stage))
    elif mutation == "duplicate_check":
        stage["checks"].append(deepcopy(check))
    elif mutation == "duplicate_observation":
        evidence["observations"].append(deepcopy(observation))
    elif mutation == "empty_stages":
        policy["stages"] = []
    elif mutation == "empty_checks":
        stage["checks"] = []
    elif mutation == "no_required":
        check["required"] = False
    elif mutation == "boolean_order":
        check["threshold"] = True
    elif mutation == "string_required":
        check["required"] = "true"
    elif mutation == "extra_check_field":
        check["extra"] = "secret"
    elif mutation == "negative_samples":
        observation["samples"] = -1
    elif mutation == "bool_samples":
        observation["samples"] = True
    elif mutation == "offset_time":
        observation["window_start"] = "2030-01-01T12:00:00+00:00"
    elif mutation == "invalid_date":
        observation["window_start"] = "2030-02-30T12:00:00Z"
    else:
        observation["status"] = "skipped"
    with pytest.raises(ValueError):
        run(inputs)


def scope(inputs, name):
    inputs[0]["stages"][0]["scope"] = name
    if name in ("artifact", "deployment"):
        inputs[1].update(artifact_sha256=SHA, build_ref="build-1")
    if name == "deployment":
        inputs[1].update(
            environment="staging",
            deployment_id="deploy-1",
            running_sha256=SHA,
            deployment_start="2030-01-01T12:00:00Z",
        )


def test_scopes(inputs):
    for name in ["candidate", "artifact", "deployment"]:
        case = deepcopy(inputs)
        scope(case, name)
        assert run(case)["decision"] == "PASS"


def test_scope_fields_required(inputs):
    for name, field in [
        ("artifact", "artifact_sha256"),
        ("artifact", "build_ref"),
        ("deployment", "artifact_sha256"),
        ("deployment", "build_ref"),
        ("deployment", "environment"),
        ("deployment", "deployment_id"),
        ("deployment", "running_sha256"),
        ("deployment", "deployment_start"),
    ]:
        case = deepcopy(inputs)
        scope(case, name)
        del case[1][field]
        with pytest.raises(ValueError, match="^missing_scope_field$"):
            run(case)


def test_scope_fields_forbidden_even_null(inputs):
    for name, field, value in [
        ("candidate", "artifact_sha256", SHA),
        ("candidate", "build_ref", None),
        ("candidate", "deployment_start", None),
        ("artifact", "environment", "staging"),
        ("artifact", "running_sha256", None),
    ]:
        case = deepcopy(inputs)
        scope(case, name)
        case[1][field] = value
        with pytest.raises(ValueError, match="^forbidden_scope_field$"):
            run(case)


@pytest.mark.parametrize(
    "field,value,code",
    [
        ("running_sha256", "b" * 64, "artifact_mismatch"),
        ("deployment_start", "2030-01-01T12:06:00.000001Z", "future_deployment"),
        (
            "deployment_start",
            "2030-01-01T12:00:00.000001Z",
            "predeployment_observation",
        ),
    ],
)
def test_deployment_trust(inputs, field, value, code):
    scope(inputs, "deployment")
    inputs[1][field] = value
    with pytest.raises(ValueError, match=f"^{code}$"):
        run(inputs)


def test_strict_json_rejects():
    for data in [
        b'{"x":1,"x":2}',
        b'{"outer":{"x":1,"x":2}}',
        b'{"a":[{"x":1,"x":2}]}',
        b'{"x":NaN}',
        b'{"x":Infinity}',
        b'{"x":1e999}',
        b"[]",
        b"null",
        b"{} {}",
        b"\xff",
        b'{"x":1,}',
        b'{"x":1,"\\u0078":2}',
    ]:
        with pytest.raises(ValueError, match="^invalid_json$"):
            strict_json(data)


def test_strict_json_valid():
    assert strict_json(b'{"outer":[{"x":1},{"x":2}],"ok":true}') == {
        "outer": [{"x": 1}, {"x": 2}],
        "ok": True,
    }


def test_invalid_clock(inputs):
    with pytest.raises(ValueError, match="^invalid_clock$"):
        run(inputs, datetime(2030, 1, 1))


def test_model_validate_rejects_unknown_fields():
    with pytest.raises(ValueError):
        Policy.model_validate({"unexpected": "value"})


def test_filename_fields(inputs):
    for field in ["target", "stage", "receipt_id"]:
        for value in ["nested/name", "x" * 97, "../escape", " space"]:
            case = dict(inputs[1], **{field: value})
            with pytest.raises(ValueError):
                Receipt(**case)


def test_filename_limit_accepted(inputs):
    name = "x" * 96
    inputs[0]["target"] = inputs[1]["target"] = inputs[2]["target"] = name
    inputs[0]["stages"][0]["id"] = inputs[1]["stage"] = inputs[2]["stage"] = name
    inputs[1]["receipt_id"] = name
    assert run(inputs)["decision"] == "PASS"


def test_large_age_does_not_overflow(inputs):
    inputs[0]["stages"][0]["max_age_seconds"] = 10**100
    inputs[2]["observations"][0].update(
        window_start="0001-01-01T00:00:00Z", window_end="0001-01-01T00:05:00Z"
    )
    assert run(inputs)["decision"] == "PASS"


def test_boolean_threshold_rejects_numeric_observation(inputs):
    inputs[0]["stages"][0]["checks"][0].update(operator="eq", threshold=True)
    inputs[2]["observations"][0]["value"] = 1
    with pytest.raises(ValueError, match="^value_type_mismatch$"):
        run(inputs)
