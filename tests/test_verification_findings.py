from copy import deepcopy

import pytest
from test_integrity import events, observation

from software_factory.test_quality import flags, verification_findings


def test_static_findings_compare_definitions_not_assertions():
    base = "def test_a(): assert a\ndef test_b(): check()"
    assert flags("def test_a(): assert a", baseline=base) == ["removed_tests"]
    changed = flags("def test_a(): assert b\ndef test_b(): assert b", baseline=base)
    assert verification_findings({}, {"test_quality_flags": {"x": changed}}) == [
        "assertion_removed_or_changed"
    ]
    candidate = {
        "test_quality_flags": {
            "private.py": flags("def test_a(): assert True", baseline=base),
            "other.py": flags("def test_b(): pytest.skip()"),
            "unknown.py": ["private diagnostic", "no_tests_found"],
        },
        "output": "private diagnostic",
    }
    original = deepcopy(candidate)
    assert verification_findings(None, candidate) == [
        "assertion_removed_or_changed",
        "removed_tests",
        "skipped_verification",
        "weak_assertion",
    ]
    assert candidate == original


@pytest.mark.parametrize(
    "result",
    [
        {"status": "failed", "checks": {"passed": 0, "failed": 0}},
        {"pytest": {"status": "unverified", "exit_code": 5}},
        {"project_checks": [{"name": "data", "checks": {"total": 0, "passed": 0}}]},
        {"project_checks": [{"name": "browser", "status": "passed", "checks": {}}]},
    ],
)
def test_explicit_empty_run(result):
    assert verification_findings({}, result) == ["empty_test_run"]


@pytest.mark.parametrize("rows", [events(call="failed"), events()[:-1]])
def test_rejected_pytest_report_keeps_inconsistency_signal(rows):
    report = observation(rows)
    assert report["status"] == "unverified"
    assert verification_findings({}, {"pytest": report}) == [
        "inconsistent_pytest_report"
    ]


def test_missing_requires_comparable_complete_runs_and_is_not_deletion():
    before = dict(status="complete", runtime_sha256="same", cases={"a": "passed"})
    after = dict(before, cases={"b": "skipped"})
    assert verification_findings({"pytest": before}, {"pytest": after}) == [
        "previously_passing_test_missing",
        "skipped_checks",
    ]
    after["runtime_sha256"] = "different"
    assert verification_findings({"pytest": before}, {"pytest": after}) == [
        "skipped_checks"
    ]
    assert verification_findings({"pytest": before}, {}) == []


@pytest.mark.parametrize(
    "result",
    [
        {"status": "passed", "checks": {"failed": 1}},
        {"status": "passed", "project_checks": [{"status": "failed"}]},
        {"project_checks": [{"status": "passed", "exit_code": 1}]},
        {"status": "passed", "acceptance": {"status": "failed"}},
        {"pytest": dict(status="complete", cases={"x": "failed"}, exit_code=0)},
        {
            "pytest": dict(
                status="complete", cases={"a": "passed"}, counts={"failed": 1}
            )
        },
        {
            "project_checks": [
                dict(
                    name="browser", status="passed", checks={"test_x": "AssertionError"}
                ),
                dict(name="data", status="passed", checks={"passed": 0, "total": 1}),
            ]
        },
    ],
)
def test_conflicting_observations(result):
    assert verification_findings({}, result) == ["contradictory_evidence"]


def test_skips_from_multiple_observations_are_unique():
    result = {
        "checks": {"skipped": 1},
        "test_integrity": {"affected": {"skipped": 1}},
        "project_checks": [{"name": "optional", "status": "skipped"}],
    }
    assert verification_findings({}, result) == ["skipped_checks"]


@pytest.mark.parametrize(
    "result",
    [
        {"status": "timeout", "checks": {}},
        {
            "status": "passed",
            "project_checks": [{"required": False, "status": "failed"}],
        },
        {"pytest": dict(status="complete", cases={"x": "deselected", "y": "xfail"})},
        {"test_quality_flags": {"tests.py": ["no_tests_found"]}},
        {"test_integrity": {"decision": "unverified", "reason": "incomplete_report"}},
        {
            "status": "failed",
            "acceptance": {"status": "passed", "checks": {"passed": 1}},
            "project_checks": [
                dict(
                    name="data",
                    status="failed",
                    exit_code=0,
                    checks=dict(total=1, passed=0, cases={"case": "failed"}),
                )
            ],
        },
    ],
)
def test_no_inference_from_missing_or_compatible_observations(result):
    assert verification_findings({}, result) == []
