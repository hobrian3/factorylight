from types import SimpleNamespace

import pytest
from test_traceability import approved as approved
from test_traceability import mapping
from test_traceability import recorded as recorded

from software_factory import decisions, traceability
from software_factory.decision_rules import Policy, Snapshot

REVISION = "a" * 64
R1 = dict(
    id="R1",
    criteria="Return the approved value and show it on screen.",
    stages=["create", "merge"],
    evidence_source="verification",
    checks=["data/golden"],
    boundary=["browser/test_visible"],
    negative=[],
)
R2 = dict(
    R1, id="R2", criteria="Return the approved value.", stages=["create"], boundary=[]
)
OVERRIDE = dict(
    R2,
    issue=81,
    revision=REVISION,
    criteria="Display the approved value too.",
    checks=["data/golden", "browser/test_visible"],
    case_types={"data/golden": "integration", "browser/test_visible": "end-to-end"},
    exclusions={"negative": "Invalid requests belong to the API contract."},
)


def policy(rows, overrides):
    return Policy(
        version=1,
        gates=[dict(action=a, coverage=True) for a in ("create", "merge")],
        expected=dict(version=2, requirements=rows, overrides=overrides),
    )


def test_reuse_and_override_preserve_every_required_link(recorded):
    plan = policy([R1, R2], [OVERRIDE]).expected

    def evaluate(issue, raw):
        binding = SimpleNamespace(issue=issue, revision=REVISION)
        selected, result = decisions.local_requirements(
            recorded, raw, plan, SimpleNamespace(action="create", binding=binding)
        )
        return decisions.requirement_coverage(selected, result, [])

    raw = mapping(recorded)
    original = evaluate(82, raw)
    assert original["status"] == "passed"
    assert original["total_checks"] == original["passed_checks"] == 2
    assert original["requirements"][1]["criteria"] == R2["criteria"]
    assert not original["requirements"][1]["overridden"]
    incomplete = evaluate(81, raw)
    assert incomplete["status"] == "failed"
    assert incomplete["weakened"] == [dict(id="R2", check="browser/test_visible")]
    assert incomplete["requirements"][1]["overridden"]
    assert incomplete["requirements"][1]["criteria"] == OVERRIDE["criteria"]
    updated = incomplete["requirements"][1]
    assert updated["exclusions"] == OVERRIDE["exclusions"]
    assert updated["cases"][0]["kind"] == "integration"
    assert updated["cases"][0]["observed"] == "passed"
    assert updated["cases"][1]["kind"] == "end-to-end"
    assert updated["cases"][1]["observed"] is None
    assert updated["cases"][1]["reason"] == "omitted_required_case"
    complete = evaluate(
        81,
        raw.replace(
            b'checks = ["data/golden"]',
            b'checks = ["data/golden", "browser/test_visible"]',
        ),
    )
    assert complete["status"] == "passed"
    assert complete["passed_checks"] == complete["total_checks"] == 2
    assert sum(len(row["cases"]) for row in complete["requirements"]) == 4
    assert evaluate(82, raw) == original
    binding = SimpleNamespace(issue=81, revision="f" * 64)
    with pytest.raises(ValueError, match="stale_issue_override"):
        plan.select("create", binding)
    assert [r.id for r in plan.select("merge", binding)] == ["R1"]


@pytest.mark.parametrize(
    "change",
    [
        dict(criteria=" "),
        dict(case_types={"data/golden": "manual"}),
        dict(case_types={"data/other": "integration"}),
        dict(exclusions={"integration": "No classification"}),
        dict(
            case_types={"data/golden": "positive"},
            exclusions={"boundary": "Conflicts with required boundary"},
        ),
        dict(
            case_types={"data/golden": "integration"},
            exclusions={"integration": "Conflicting"},
        ),
        dict(case_types={"data/golden": "positive"}, exclusions={"negative": " "}),
        dict(
            case_types={"data/golden": "positive"}, exclusions={"negative": "x" * 513}
        ),
        dict(criteria="\n"),
        dict(criteria="a" * 1025),
        dict(stages=[]),
        dict(stages=["create"]),
        dict(stages=["merge", "merge", "create"]),
        dict(stages=["execute", "merge", "create"]),
        dict(evidence_source="stage/unselected"),
        dict(evidence_source="issue"),
        dict(checks=["lint"]),
        dict(checks=[]),
        dict(checks=["browser/test_visible"]),
        dict(id="R2"),
    ],
)
def test_reject_invalid_requirements(change):
    with pytest.raises(ValueError):
        policy([dict(R1, **change), R2], [])


@pytest.mark.parametrize(
    "overrides",
    [
        [OVERRIDE, OVERRIDE],
        [dict(OVERRIDE, id="R3")],
        [dict(OVERRIDE, issue=0)],
        [dict(OVERRIDE, issue=True)],
        [dict(OVERRIDE, revision="")],
        [dict(OVERRIDE, stages=["merge"])],
        [dict(OVERRIDE, evidence_source="stage/unknown")],
    ],
)
def test_reject_ambiguous_or_unbound_override(overrides):
    with pytest.raises(ValueError):
        policy([R1, R2], overrides)


def test_ambiguous_trace_is_not_credited(recorded):
    plan = policy([R1, R2], []).expected
    snapshot = SimpleNamespace(action="create", binding=SimpleNamespace(issue=82))
    raw = mapping(recorded).replace(b'"R2"', b'"R1"')
    selected, result = decisions.local_requirements(recorded, raw, plan, snapshot)
    report = decisions.requirement_coverage(selected, result, [])
    assert "ambiguous_requirement" in report["reason"]
    assert report["passed_checks"] == 0
    assert report["requirements"][0]["cases"][0]["reason"] == "unavailable_evidence"


def test_action_subset_preserves_full_approved_run(approved):
    plan = policy(
        [
            dict(R1, stages=["create"], checks=["data/negative"], boundary=[]),
            dict(R2, stages=["merge"], checks=["data/boundary"]),
        ],
        [],
    ).expected
    raw = mapping(
        approved,
        '[[requirements]]\nid="R1"\nchecks=["data/negative"]\n[[requirements]]\nid="R2"\nchecks=["data/boundary"]',
    )
    for action, required in [("create", "R1"), ("merge", "R2")]:
        snapshot = SimpleNamespace(action=action, binding=SimpleNamespace(issue=81))
        selected, result = decisions.local_requirements(approved, raw, plan, snapshot)
        assert result["status"] == "passed" and [r.id for r in selected] == [required]
        omitted = raw.split(b'[[requirements]]\nid="R2"')[0]
        _, incomplete = decisions.local_requirements(approved, omitted, plan, snapshot)
        assert incomplete["status"] == "failed"
        assert dict(id="R2", check="data/boundary") in incomplete["weakened"]
        _, extra = decisions.local_requirements(
            approved,
            raw + b'\n[[requirements]]\nid="R3"\nchecks=["data/negative"]',
            plan,
            snapshot,
        )
        assert "unexpected_requirement" in extra["reason"]


def test_name_and_expanded_link_bounds():
    names = ["browser/" + str(i).zfill(128) for i in range(128)]
    row = dict(R1, checks=names, boundary=[])
    binding = SimpleNamespace(issue=81)
    rows = [row, dict(row, id="R2")]
    assert len(policy(rows, []).expected.select("create", binding)) == 2
    override = dict(
        OVERRIDE, checks=names, stages=R1["stages"], case_types={}, exclusions={}
    )
    plan = policy(
        [row, R2 | {"stages": R1["stages"]}, dict(R2, id="R3")], [override]
    ).expected
    assert len(plan.select("create", SimpleNamespace(issue=82))) == 3
    with pytest.raises(ValueError, match="too_many_requirement_links"):
        plan.select("create", SimpleNamespace(issue=81, revision=REVISION))
    with pytest.raises(ValueError):
        policy([dict(row, checks=[names[0] + "a"])], [])


def test_external_links_do_not_substitute_for_local_links(recorded):
    plan = Policy(
        version=1,
        gates=[dict(action="create", coverage=True, stages=["integration"])],
        evidence_sha256=REVISION,
        expected=dict(
            version=2,
            requirements=[
                dict(R1, stages=["create"]),
                R2,
                dict(R2, id="R3", evidence_source="stage/integration"),
                dict(R2, id="R4", evidence_source="stage/integration"),
            ],
        ),
    ).expected
    selected = plan.select("create", SimpleNamespace(issue=82))
    local = traceability.completeness(
        recorded, mapping(recorded), [r.links() for r in selected[:2]]
    )
    external = [
        dict(
            step="integration",
            decision_id=REVISION,
            checks=[dict(id="data/golden", decision="PASS")],
        )
    ]
    result = decisions.requirement_coverage(selected, local, external)
    assert result["status"] == "passed"
    assert result["total_checks"] == result["passed_checks"] == 3
    assert len(result["requirements"]) == 4
    external[0]["checks"][0]["decision"] = "FAIL"
    failed = decisions.requirement_coverage(selected, local, external)
    assert failed["status"] == "failed" and failed["passed_checks"] == 2
    external[0]["checks"] = []
    unknown = decisions.requirement_coverage(selected, local, external)
    assert unknown["status"] == "failed" and unknown["reason"] == [
        "unknown_stage_check"
    ]


def test_candidate_mapping_and_snapshot_cannot_supply_overrides(recorded):
    raw = mapping(recorded) + b"\n[[overrides]]\nissue=81\n"
    with pytest.raises(ValueError, match="overrides"):
        traceability.assess(recorded, raw)
    with pytest.raises(ValueError, match="overrides"):
        Snapshot(
            action="create",
            binding=dict(
                repository_id=REVISION,
                base="a" * 40,
                issue=81,
                revision=REVISION,
                policy_sha256=REVISION,
                grant_sha256=REVISION,
            ),
            valid_until="2026-12-24T00:00:00Z",
            overrides=[OVERRIDE],
        )
