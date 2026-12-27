"""Read existing assessments. Never execute source from the sample repository."""

import json
import sqlite3
from contextlib import closing

import pytest
from test_maintenance import commit, configure, grant
from test_relationships import IMPORT, USES, WHY, diagram, record
from test_relationships import project as project

from software_factory.maintenance import assessment, inspect_revision, rules, schedule
from software_factory.workspace import git, revision


def test_reference_change_needs_evidence_not_just_a_guide_edit(repo, factory):
    configure(repo)
    base = revision(repo)
    (repo / "processor.py").write_text("def run(limit=2): pass\n")
    guide = repo / "Guide.md"
    guide.write_text(guide.read_text() + "Cosmetic edit\n")
    report = inspect_revision(repo, commit(repo), base)
    saved = json.dumps(report)
    view = assessment(report)
    assert json.dumps(report) == saved
    assert view["status"] == "failed"
    assert view["documentation"] == "update_required"
    assert view["guides"] == ["Guide.md"]
    assert view["unresolved"][0]["reason"] == "documentation_drift"
    guide.write_text(guide.read_text().replace("`1`", "`2`"))
    output = factory(
        "maintenance",
        "check",
        "--base",
        base,
        "--head",
        commit(repo),
        "--repo",
        repo,
        "--json",
    )
    view = json.loads(output)["assessment"]
    assert view["documentation"] == "updated"
    assert view["interfaces"][0]["evidence"]
    assert view["evidence"]["executed"] == []
    assert view["evidence"]["reviewer"]["status"] == "unverified"


def test_review_unmapped_and_runtime_links(project):
    base = record(project, "pass\n", diagram())
    source = IMPORT + "import external.client\n@app.command()\ndef sync(): pass\n"
    head = record(project, source, diagram(USES, WHY))
    view = assessment(
        inspect_revision(project, head, base), design_proposal="Use Store"
    )
    assert view["decisions"] == ["decision.md"]
    assert view["diagrams"] == ["architecture.md"]
    assert view["rationale"]["design_proposal"] == "Use Store"
    assert view["relationships"][0]["rationale_status"] == "consistent"
    assert {row["reason"] for row in view["unresolved"]} == {
        "unmapped_command",
        "unmapped_dependency",
        "dynamic_and_cross_service_links_not_verified",
    }
    assert view["human_required"]
    drift = record(project, source, diagram(USES, "Runner -> Store: TODO"))
    view = assessment(inspect_revision(project, drift, base))
    assert view["status"] == "failed"
    assert view["relationships"][0]["rationale_status"] == "update_required"


def test_static_mismatch_and_high_risk_are_not_execution_or_approval():
    mismatch = dict(status="failed", reason="snippet_mismatch")
    executed = dict(status="passed", reason="matched", image_id="pinned")
    report = dict(
        status="failed",
        documentation="update_required",
        examples=[mismatch, executed],
        review=dict(verdict="passed"),
        semantic=dict(human_required=True, status="unverified"),
    )
    view = assessment(report)
    assert view["evidence"]["executed"] == [executed]
    assert view["evidence"]["reviewer"]["status"] == "unverified"
    assert view["status"] == "failed" and view["human_required"]
    assert assessment(dict(report, status="reported", examples=[]))["human_required"]
    assert assessment(None)["status"] == "unverified"
    legacy = dict(version=2, status="reported", documentation="unaffected")
    assert assessment(legacy)["documentation"] == "unverified"


@pytest.fixture
def observation(repo, factory):
    configure(repo)
    (repo / "Guide.md").write_text("`demo run`\n| `demo run --limit` | `9` |\n")
    head = commit(repo)
    factory("maintenance", "assess", "--revision", head, "--repo", repo, code=1)

    def call(*args, code=0):
        text = factory("maintenance", "cleanup", *args, "--repo", repo, code=code)
        return text if code else json.loads(text)

    key = next(
        row["id"]
        for row in call("list")["observations"]
        if row["rule"] == "DOC_DEFAULT"
    )
    return call, key


def test_confirmed_proposal_is_local_and_resolves_only_on_rescan(observation, repo):
    call, key = observation
    head = revision(repo)
    assert "Confirm this finding first" in call("rescan", key, code=2)
    proposal = call("confirm", key)
    assert proposal["proposal"]["scope"] == ["Guide.md"]
    assert call("confirm", key) == proposal
    rows = call("list")
    assert len(rows["improvements"]) == 1 and not rows["proposals"]
    for action in ("approve", "queue", "draft", "resolve"):
        assert "Unknown proposal" in call(action, key, code=2)
    assert "Finding still present" in call("rescan", key, code=2)
    assert revision(repo) == head and not git(repo, "status", "--porcelain")
    (repo / "Guide.md").write_text("`demo run`\n| `demo run --limit` | `1` |\n")
    fixed = commit(repo)
    assert call("list")["improvements"][0]["resolved"] is None
    assert call("rescan", key)["resolved"] == fixed
    assert call("list")["improvements"][0]["observation"] == "resolved"


@pytest.mark.parametrize("change", ["policy", "remove", "dismiss", "not_reproduced"])
def test_no_implicit_resolution_or_authority(observation, repo, change):
    call, key = observation
    if change == "not_reproduced":
        (repo / "Guide.md").write_text("`demo run`\n| `demo run --limit` | `1` |\n")
        commit(repo)
        assert "not reproduced" in call("confirm", key, code=2)
        assert not call("list")["improvements"]
        return
    call("confirm", key)
    if change == "policy":
        (repo / rules.CONFIG).write_text("version=1\n")
        commit(repo)
    elif change == "remove":
        (repo / "Guide.md").unlink()
        commit(repo)
    else:
        call("dismiss", key)
    call("rescan", key, code=2)
    assert call("list")["improvements"][0]["resolved"] is None


def test_disappearing_test_copy_is_not_replacement_coverage(repo, factory):
    configure(repo)
    (repo / rules.CONFIG).write_text("version=1\nsuggestions=true\n")
    path = repo / "test_sample.py"
    path.write_text("def test_a(): assert 1\ndef test_b(): assert 1\n")
    factory("maintenance", "assess", "--revision", commit(repo), "--repo", repo)
    args = ("maintenance", "cleanup")
    rows = json.loads(factory(*args, "list", "--repo", repo))["observations"]
    key = next(row["id"] for row in rows if row["rule"] == "TEST_COPY")
    factory(*args, "confirm", key, "--repo", repo)
    path.write_text("def test_a(): assert 2\n")
    commit(repo)
    error = factory(*args, "rescan", key, "--repo", repo, code=2)
    assert "retirement review" in error


def test_distinct_merges_and_cooldown_survive_restarts(tmp_path):
    policy = grant()
    ids = {"existing"}
    scans = []

    def run(now):
        def scan(head):
            scans.append(head)
            return dict(
                repository=policy.checkout,
                policy=policy.maintenance_sha256,
                head=head,
                status="reported",
                findings=[],
            )

        with closing(sqlite3.connect(tmp_path / "schedule.db")) as db:
            return schedule.tick(
                db, policy, lambda _: (str(now), ids), scan, lambda: now
            )

    assert run(0) == "below_threshold"
    ids.update(map(str, range(19)))
    assert run(1) == run(2) == "below_threshold"
    ids.add("19")
    assert run(3) == "completed"
    ids.update(map(str, range(20, 40)))
    assert run(3 + 604799) == "cooldown"
    assert run(3 + 604800) == "completed"
    assert scans == ["3", "604803"]
