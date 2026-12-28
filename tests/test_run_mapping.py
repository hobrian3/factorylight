import hashlib
import json
import tomllib
from pathlib import Path
from types import SimpleNamespace

import pytest
from test_requirements import delivery as delivery
from test_requirements import report

from software_factory.cli import outcome
from software_factory.harness.requirements import MappingV2, coverage, reproduced

PLAN = """\
version = 2
spec = "specs/span-export/spec.md"

[[requirements]]
id = "R1"
criteria = "Keep distinct spans"
stages = ["baseline", "candidate"]
evidence_source = "verification"
checks = ["distinct-spans"]
baseline = { distinct-spans = "expected_failure" }

[[requirements]]
id = "R2"
criteria = "Preserve parent links across distinct spans"
stages = ["baseline", "candidate"]
evidence_source = "verification"
checks = ["distinct-spans", "parent-link"]
baseline = { distinct-spans = "expected_failure", parent-link = "must_pass" }
"""


def result(**checks):
    return dict(
        status="failed" if "failed" in checks.values() else "passed",
        project_checks=[dict(name="data", checks=dict(cases=checks))],
    )


def test_shared_check(factory, delivery, capsys):
    delivery[-1].write_text(PLAN)
    factory(*delivery, "--queue-only")
    run = report(factory)
    assert (
        run["extra_inputs"]["requirements.toml"]
        == hashlib.sha256(PLAN.encode()).hexdigest()
    )
    mapping = run["requirements"]
    rows = mapping["requirements"]
    assert [(r["id"], r["check_id"], r["baseline"]) for r in rows] == [
        ("R1", "distinct-spans", "expected_failure"),
        ("R2", "distinct-spans", "expected_failure"),
        ("R2", "parent-link", "must_pass"),
    ]
    for row in rows:
        assert row["criteria"] == (
            "Keep distinct spans"
            if row["id"] == "R1"
            else "Preserve parent links across distinct spans"
        )
        assert row["stages"] == ["baseline", "candidate"]
        assert row["evidence_source"] == "verification"
    baseline = result(**{"distinct-spans": "failed", "parent-link": "passed"})
    assert reproduced(mapping, baseline)
    assert not reproduced(
        mapping, result(**{"distinct-spans": "failed", "parent-link": "failed"})
    )
    with pytest.raises(RuntimeError, match="missing a behavioral data result"):
        reproduced(mapping, result(**{"parent-link": "passed"}))
    for candidate, passed, checks in [
        ({"distinct-spans": "passed", "parent-link": "passed"}, 2, 2),
        ({"distinct-spans": "passed"}, 1, 1),
        ({"distinct-spans": "failed", "parent-link": "passed"}, 0, 1),
    ]:
        trace = coverage(mapping, baseline, result(**candidate), "#/replayed")
        assert (trace["passed"], trace["total"]) == (passed, 2)
        assert trace["checks"] == dict(passed=checks, total=2)
        assert len(trace["requirements"]) == 3
        run["coverage"] = trace
        outcome(SimpleNamespace(report=run, path="state"))
        output = capsys.readouterr().out
        assert f"Requirements {passed}/2 passed" in output
        assert f"Checks {checks}/2 passed" in output


@pytest.mark.docker
def test_documented_shared_delivery_and_replay(factory, delivery, tmp_path):
    guide = (Path(__file__).parents[1] / "docs/reference.md").read_text()
    plan = (
        guide.split("### Share named checks in an approved run")[1]
        .split("```toml\n")[1]
        .split("```")[0]
    )
    delivery[-1].write_text(plan)
    factory(*delivery, "--max-retries", "1")
    run = report(factory)
    first, final = run["attempts"]
    assert first["coverage"]["passed"] == 1
    first_link = first["coverage"]["requirements"][0]
    assert first_link["kind"] == "regression"
    assert (
        first_link["expected"] == "Keep distinct spans in input order within a trace."
    )
    assert first_link["observed"] == "passed"
    assert first["coverage"]["requirements"][-1]["observed"] == "failed"
    assert "end-to-end" in first["coverage"]["exclusions"]["R1"]
    assert first["coverage"]["checks"] == dict(passed=1, total=2)
    assert final["coverage"]["passed"] == final["coverage"]["total"] == 2
    assert final["coverage"]["checks"] == dict(passed=2, total=2)
    delivery[-1].unlink()
    replay = json.loads(factory("replay", run["run_id"]))
    assert (
        replay["matches"]
        and replay["coverage"]["checks"] == final["coverage"]["checks"]
    )
    assert len(replay["coverage"]["requirements"]) == 3
    assert replay["coverage"]["exclusions"] == final["coverage"]["exclusions"]
    assert replay["coverage"]["unobserved"] == []
    assert replay["coverage"]["findings"] == []
    links = tmp_path / "links.toml"
    links.write_text(f'''version = 1
run_id = "{run["run_id"]}"
candidate_sha256 = "{run["candidate_sha256"]}"
[[requirements]]
id = "R1"
checks = ["data/distinct-spans"]
[[requirements]]
id = "R2"
checks = ["data/parent-link"]
''')
    trace = json.loads(
        factory("trace", run["run_id"], "--requirements", links, "--json")
    )
    assert trace["unmapped"] == [dict(id="R2", check="data/distinct-spans")]
    (tmp_path / "state" / run["run_id"] / "requirements.toml").write_text("changed")
    assert "integrity mismatch" in factory("replay", run["run_id"], code=2)


@pytest.mark.parametrize(
    "kind",
    ["positive", "negative", "boundary", "regression", "integration", "end-to-end"],
)
def test_selected_case_missing_is_not_an_exclusion(kind):
    data = tomllib.loads(PLAN)
    excluded = "positive" if kind == "negative" else "negative"
    data["requirements"][1].update(
        case_types={"distinct-spans": "regression", "parent-link": kind},
        exclusions={excluded: "Not applicable to this fixture"},
    )
    rows = MappingV2.model_validate(data).links()
    candidate = result(**{"distinct-spans": "passed"})
    candidate["test_quality_flags"] = {
        "test_private.py": ["no_meaningful_assertion", "removed_tests"]
    }
    trace = coverage(dict(version=2, requirements=rows), {}, candidate, "#")
    assert trace["passed"] == 1
    assert trace["requirements"][0]["kind"] == "required"
    missing = trace["requirements"][-1]
    assert missing["kind"] == kind and missing["observed"] is None
    assert missing["expected"] == data["requirements"][1]["criteria"]
    assert trace["unobserved"] == [dict(id="R2", check_id="parent-link")]
    assert trace["exclusions"] == {"R2": {excluded: "Not applicable to this fixture"}}
    assert trace["findings"] == ["removed_tests", "weak_assertion"]
    assert "test_private.py" not in json.dumps(trace)


@pytest.mark.parametrize(
    ("before", "after", "reason"),
    [
        ("R2", "R1", "Ambiguous requirement"),
        ("R2", "R3", "Unmapped requirements: R2"),
        ("parent-link", "missing", "Omitted required data checks: missing"),
    ],
)
def test_mapping_diagnostics(factory, delivery, before, after, reason):
    delivery[-1].write_text(PLAN.replace(before, after))
    assert reason in factory(*delivery, "--queue-only", code=2)


def test_unverified_data_placeholder_is_not_an_observation():
    rows = MappingV2.model_validate(tomllib.loads(PLAN)).links()
    candidate = result(**{"distinct-spans": "passed", "parent-link": "unverified"})
    candidate.update(status="failed", exit_code=124)
    candidate["project_checks"][0].update(status="timeout", exit_code=124)
    trace = coverage(dict(version=2, requirements=rows), {}, candidate, "#")
    assert trace["unobserved"] == [dict(id="R2", check_id="parent-link")]
    missing = trace["requirements"][-1]
    assert missing["observed"] is None and missing["candidate"] == "unverified"
    assert trace["checks"] == dict(passed=1, total=2)


def test_keep_every_link_in_review_summary():
    def links(n):
        checks = [f"case{i}" for i in range(n)]
        row = dict(
            criteria="Return the approved value.",
            stages=["baseline", "candidate"],
            evidence_source="verification",
            checks=checks,
            baseline={name: "must_pass" for name in checks},
        )
        row["baseline"][checks[0]] = "expected_failure"
        return MappingV2(
            version=2,
            spec="spec.md",
            requirements=[dict(row, id="R1"), dict(row, id="R2")],
        ).links()

    assert len(links(16)) == 32
    with pytest.raises(ValueError, match="at most 32"):
        links(17)


def test_distinct_totals(factory, delivery):
    path = delivery[-1].with_name("cases.json")
    cases = json.loads(path.read_text())
    cases.append(dict(check_id="empty", input=[], expected=[]))
    path.write_text(json.dumps(cases))
    delivery[-1].write_text(
        PLAN.replace('"parent-link"]', '"parent-link", "empty"]').replace(
            'parent-link = "must_pass"',
            'parent-link = "must_pass", empty = "must_pass"',
        )
    )
    factory(*delivery, "--queue-only")
    trace = report(factory)["coverage"]
    assert len(trace["requirements"]) == 4
    assert trace["total"] == 2
    assert trace["checks"] == dict(passed=0, total=3)


@pytest.mark.parametrize(
    ("old", "new"),
    [
        ("version = 2", "version = 2.0"),
        ("R1", "R2"),
        ("R1", "R0"),
        ("Keep distinct spans", "  "),
        ("Keep distinct spans", "x" * 1025),
        ('"baseline", "candidate"', '"candidate"'),
        ('"baseline", "candidate"', '"baseline"'),
        ('"verification"', '"agent"'),
        (
            'checks = ["distinct-spans"]',
            'checks = ["distinct-spans", "distinct-spans"]',
        ),
        (', parent-link = "must_pass"', ""),
        ('"expected_failure" }', '"must_pass" }'),
        ("must_pass", "expected_failure"),
        ("parent-link", "unknown"),
        (', "parent-link"]', "]"),
    ],
)
def test_invalid_plan(factory, delivery, old, new):
    delivery[-1].write_text(PLAN.replace(old, new))
    factory(*delivery, "--queue-only", code=2)
    assert not json.loads(factory("status", "--json"))
