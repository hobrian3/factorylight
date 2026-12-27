"""Interleavings between the last GitHub reads and delivery dispatch."""

from contextlib import closing

import pytest
from test_issue_refresh import MERGE, UPDATE
from test_issue_refresh import remote as remote
from test_issue_revalidation import case as case
from test_issue_revalidation import real_policy as real_policy

from software_factory import issue_delivery as delivery


def test_optional_approval_still_needs_exact_human_evidence(case, remote):
    remote.remote_base = case.pr["base"]["sha"] = case.old
    remote.policy["required_pull_request_reviews"] = None
    remote.checks.append({**remote.success, "head_sha": remote.previous})
    remote.reviews.append({**remote.approval, "commit_id": case.old})
    assert remote.tick()["reason"] == "Waiting for fresh human approval on current head"
    remote.reviews = {}
    assert remote.tick()["reason"] == "Incomplete refresh reviews"
    assert not remote.writes


def test_merge_gate_after_final_pr_read(case, remote, monkeypatch):
    assert remote.tick()["phase"] == "pending"
    remote.checks.append(remote.success)
    remote.reviews.append(remote.approval)
    api = delivery.github.api
    reads = 0

    def observe(endpoint, *args, **kwargs):
        nonlocal reads
        if endpoint.endswith("/pulls/101"):
            reads += 1
        return api(endpoint, *args, **kwargs)

    def gate(db, out, repo, p, claim, action, **kwargs):
        if action == "merge" and reads == 2:
            raise delivery.Pending("Expired merge decision")

    monkeypatch.setattr(delivery.github, "api", observe)
    monkeypatch.setattr(delivery, "prerequisite", gate)
    assert remote.tick()["reason"] == "Expired merge decision"
    assert remote.writes == [UPDATE]
    assert remote.tick()["phase"] == "merged"
    assert remote.writes == [UPDATE, MERGE]


def test_create_gate_after_issue_validation(case, remote, monkeypatch):
    remote.remote_base = case.old
    delivery.save(case.db, case.key, "queued", pr=None, head=None)
    case.publication.unlink()
    validations = 0

    def approval(*args):
        nonlocal validations
        validations += 1
        return "revision", "maintainer"

    def gate(db, out, repo, p, claim, action, **kwargs):
        if action == "create" and validations == 2:
            raise delivery.Pending("Withdrawn create decision")

    def submit(*args, authorize, **kwargs):
        authorize()
        pytest.fail("Dispatch with a withdrawn decision")

    monkeypatch.setattr(delivery.issue_intake, "approval", approval)
    monkeypatch.setattr(delivery, "prerequisite", gate)
    monkeypatch.setattr(delivery.drafts, "submit", submit)
    monkeypatch.setattr(
        delivery.drafts.pr_description, "describe", lambda *a, **kw: ("Closes #1", None)
    )
    assert remote.tick()["reason"] == "Withdrawn create decision"
    assert not case.publication.exists()


def test_execute_wait_preserves_queued_run(case, remote, monkeypatch):
    remote.remote_base = case.old
    case.report["status"] = "queued"
    delivery.save(case.db, case.key, "queued", pr=None, head=None)
    with closing(delivery.connect(case.out)) as db:
        case.db.backup(db)
    eligible = []

    def drain(out, db, *, intake, **kwargs):
        eligible.append(intake(case.run))

    def gate(db, out, repo, p, claim, action, **kwargs):
        if action == "execute" and not eligible:
            raise delivery.Pending("Expired execute decision")

    monkeypatch.setattr(delivery.observations, "home", lambda: case.out)
    monkeypatch.setattr(delivery.issue_intake, "sync_inbox", lambda *a: None)
    monkeypatch.setattr(delivery.issue_intake, "read", lambda *a: [])
    monkeypatch.setattr(delivery, "fetch", lambda *a: None)
    monkeypatch.setattr(delivery, "prerequisites", lambda *a: None)
    monkeypatch.setattr(delivery, "prerequisite", gate)
    monkeypatch.setattr(delivery.worker, "drain", drain)
    delivery.cycle(case.root, remote.path)
    with closing(delivery.connect(case.out)) as db:
        saved = delivery.status(db, case.key)
        assert saved["phase"] == "queued" and saved["run"] == case.run.path.name
        assert saved["reason"] == "Expired execute decision"
    delivery.cycle(case.root, remote.path)
    assert eligible == [False, True]
