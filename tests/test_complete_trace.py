import json

import pytest
from test_traceability import approved as approved
from test_traceability import cli, mapping
from test_traceability import recorded as recorded

from software_factory import replay
from software_factory.artifacts import write
from software_factory.decisions import mapping_decision
from software_factory.traceability import assess, completeness

EXPECTED = [
    dict(
        id="R1", checks=["data/golden"], boundary=["browser/test_visible"], negative=[]
    ),
    dict(id="R2", checks=["data/golden"], boundary=[], negative=[]),
]


def test_complete_trace_reports_observations_not_approval(recorded):
    raw = mapping(recorded)
    result = completeness(recorded, raw, EXPECTED)
    assert result["status"] == "passed"
    assert result["reason"] == []
    assert result["evidence"] == "executed"
    assert result["reviewer"] == "not_assessed"
    legacy = assess(recorded, raw)
    assert result["source"] == legacy["source"]
    assert result["mapping_sha256"] == legacy["mapping_sha256"]
    assert legacy["acceptance"] == "not_assessed"
    assert result["requirements"][0]["cases"][1] == dict(
        kind="boundary", **legacy["requirements"][0]["checks"][0]
    )


def test_successful_trace_is_not_mapping_eligibility(recorded, tmp_path):
    complete = mapping(recorded)
    partial = complete.rsplit(b"[[requirements]]", 1)[0]
    for raw, eligible in [(partial, False), (complete, True)]:
        report = cli(recorded, tmp_path, raw, "--json")
        assert report.exit_code == 0
        assert json.loads(report.output) == assess(recorded, raw)
        assert json.loads(report.output)["acceptance"] == "not_assessed"
        coverage = completeness(recorded, raw, EXPECTED)
        # The same two passing checks occur in both reports. Only one links R2.
        coverage.update(total_checks=2, passed_checks=2, reviewer="approved")
        decision = mapping_decision(coverage)
        assert decision["eligible"] is eligible
        assert decision["status"] == ("passed" if eligible else "failed")


@pytest.mark.parametrize(
    "cases",
    [[], [dict(status="passed")], [dict(status="unverified", evidence="lint")]],
)
def test_aggregate_or_reviewer_cannot_supply_named_proof(cases):
    result = mapping_decision(
        dict(
            status="passed",
            reviewer="approved",
            total_checks=100,
            passed_checks=100,
            requirements=[dict(id="R1", cases=cases)],
        )
    )
    assert result["eligible"] is False and result["status"] == "inconclusive"


def test_omitted_requirement_is_not_absence_of_work(recorded):
    raw = mapping(recorded).rsplit(b"[[requirements]]", 1)[0]
    assert assess(recorded, raw)["unmapped"] is None
    result = completeness(recorded, raw, EXPECTED)
    assert result["status"] == "failed"
    assert result["missing"] == ["R2"]
    assert result["requirements"][1]["cases"][0]["status"] == "unverified"
    assert completeness(recorded, mapping(recorded), EXPECTED[:1])["status"] == "failed"


@pytest.mark.parametrize("kind", ["boundary", "negative"])
def test_weakened_link_even_when_another_row_covers_case(recorded, kind):
    expected = [dict(EXPECTED[0], boundary=[]), EXPECTED[1]]
    expected[0][kind] = ["browser/test_visible"]
    raw = mapping(
        recorded,
        '[[requirements]]\nid="R1"\nchecks=["data/golden"]\n'
        '[[requirements]]\nid="R2"\nchecks=["browser/test_visible", "data/golden"]',
    )
    assert all(
        row["status"] == "supported" for row in assess(recorded, raw)["requirements"]
    )
    result = completeness(recorded, raw, expected)
    assert result["status"] == "failed"
    assert result["weakened"] == [dict(id="R1", check="browser/test_visible")]
    assert result["requirements"][0]["cases"][1]["kind"] == kind


def test_complete_with_named_negative_and_boundary(approved):
    raw = mapping(
        approved,
        '[[requirements]]\nid="R1"\nchecks=["browser/test_visible", "data/negative"]\n'
        '[[requirements]]\nid="R2"\nchecks=["browser/test_visible", "data/boundary"]',
    )
    expected = [
        dict(
            id="R1",
            checks=["browser/test_visible"],
            boundary=[],
            negative=["data/negative"],
        ),
        dict(
            id="R2",
            checks=["browser/test_visible"],
            boundary=["data/boundary"],
            negative=[],
        ),
    ]
    result = completeness(approved, raw, expected)
    assert result["status"] == "passed"
    for row in result["requirements"]:
        case = row["cases"][1]
        assert case["evidence"].endswith("/checks/cases/" + case["kind"])
        assert case["status"] == "passed"


def test_protected_run_plan_remains_mandatory(approved):
    raw = mapping(
        approved, '[[requirements]]\nid="R1"\nchecks=["browser/test_visible"]'
    )
    expected = [
        dict(id="R1", checks=["browser/test_visible"], boundary=[], negative=[])
    ]
    result = completeness(approved, raw, expected)
    assert result["status"] == "failed"
    assert result["weakened"] == assess(approved, raw)["unmapped"]


@pytest.mark.parametrize(
    "expected",
    [
        None,
        [],
        EXPECTED * 2,
        [dict(id="R1", checks=["data/golden"])],
        [dict(EXPECTED[0], negative=["data/golden"])],
        [dict(EXPECTED[0], boundary=["lint"])],
        [dict(EXPECTED[0], boundary=["data/../bad"])],
        [dict(EXPECTED[0], checks=[])],
        [dict(EXPECTED[0], reviewer="approved")],
    ],
)
def test_invalid_expectations_never_pass(recorded, expected):
    result = completeness(recorded, mapping(recorded), expected)
    assert result["status"] == "unverified"
    assert result["evidence"] == "none"


def test_absent_foreign_unknown_or_aggregate_evidence(recorded):
    raw = mapping(recorded)
    for invalid in (
        None,
        b"private diagnostics",
        raw.replace(recorded.path.name.encode(), b"0" * 32),
        raw.replace(b"data/golden", b"data/unknown"),
    ):
        result = completeness(recorded, invalid, EXPECTED)
        assert result["status"] == "unverified"
        assert result["evidence"] == "static"
        assert result["missing"] == ["R1", "R2"]
        assert "private diagnostics" not in json.dumps(result)
    extra = raw.replace(b'"data/golden"]', b'"data/golden", "lint"]')
    assert completeness(recorded, extra, EXPECTED)["status"] == "unverified"
    (recorded.path / "change.patch").write_bytes(b"changed")
    assert completeness(recorded, raw, EXPECTED)["status"] == "unverified"


@pytest.mark.parametrize("outcome", ["skipped", "TimeoutError", "AssertionError"])
def test_inconsistent_saved_pass_never_counts_as_execution(recorded, repo, outcome):
    attempt = recorded.report["attempts"][-1]
    attempt["project_checks"][0]["checks"]["test_visible"] = outcome
    write(recorded.path / "attempts/001/verification.json", attempt)
    replay.record(recorded, repo, attempt)
    raw = mapping(recorded)
    with pytest.raises(ValueError, match="invalid_check_results"):
        assess(recorded, raw)
    result = completeness(recorded, raw, EXPECTED)
    assert result["status"] == "unverified"
    assert result["evidence"] == "static"
