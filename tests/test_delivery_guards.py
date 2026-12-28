"""Interleavings between the last GitHub reads and delivery dispatch."""

import json
from contextlib import closing

import pytest
from test_decisions import CLOCK, HASH, POLICY, example
from test_issue_refresh import MERGE, UPDATE
from test_issue_refresh import remote as remote
from test_issue_revalidation import case as case
from test_issue_revalidation import commit
from test_issue_revalidation import real_policy as real_policy

from software_factory import decisions
from software_factory import issue_delivery as delivery
from software_factory.workspace import git


def test_withdrawal_during_approval_stops_planning(case, real_policy, monkeypatch):
    path, _, _ = real_policy
    rules = case.root / ".factory/decisions.toml"
    rules.parent.mkdir()
    rules.write_bytes(POLICY)
    case.new = commit(case.root, "execution policy")
    path.write_text(
        f'decision_sha256 = "{decisions.digest(POLICY)}"\n'
        'decision_actions = ["execute"]\nenforce_decisions = true\n'
        + path.read_text().replace('"revision"', f'"{HASH}"')
    )
    p, signature, *_ = delivery.load(case.root, path, case.out, 81)
    mirror = case.out / "issue-bases" / delivery.observations.digest(case.key[:2])
    git(case.root, "clone", "--bare", str(case.root), str(mirror))
    snapshot = example()
    snapshot["binding"].update(
        repository_id=p.checkout, issue=81, base=case.new, grant_sha256=signature
    )
    decision = case.out / "decisions" / p.checkout / "81-execute.json"
    decision.parent.mkdir(mode=0o700, parents=True)
    decision.write_text(json.dumps(snapshot))
    decision.chmod(0o600)
    monkeypatch.setattr(decisions, "now", lambda: CLOCK)
    claim = dict(issue=81, revision=HASH, base=case.new, grant_hash=signature)
    result = delivery.prerequisite(
        case.db, case.out, case.root, p, claim, "execute", path=path
    )
    assert result["status"] == "passed"

    def withdraw(*args):
        decision.unlink()
        return HASH, "maintainer"

    item = dict(issue_id=81, number=1, eligible=True, revision=HASH)
    monkeypatch.setattr(delivery.observations, "home", lambda: case.out)
    monkeypatch.setattr(delivery.issue_intake, "sync_inbox", lambda *a: None)
    monkeypatch.setattr(delivery.issue_intake, "read", lambda *a: [item])
    monkeypatch.setattr(delivery.issue_intake, "approval", withdraw)
    monkeypatch.setattr(delivery, "fetch", lambda *a: None)
    monkeypatch.setattr(delivery, "prerequisites", lambda *a: None)
    monkeypatch.setattr(delivery, "plan", lambda *a: pytest.fail("Planner called"))
    monkeypatch.setattr(delivery.worker, "drain", lambda *a, **kw: None)
    preview = delivery.cycle(case.root, path, dry=True)
    assert preview["issues"][0]["execution_decision"] == result
    assert result["next_step"]["step"] == "authority" and not result["authorized"]
    delivery.cycle(case.root, path)
    assert not decision.exists()
    with closing(delivery.connect(case.out)) as db:
        saved = delivery.status(db, case.key)
        assert saved["phase"] == "held" and saved["reason"].startswith("execute:")
        assert "integrity" in saved["reason"] and "operator:" in saved["reason"]
        assert saved["run"] is None


@pytest.mark.parametrize("link", ["symlink", "hardlink", "dangling"])
def test_preview_rejects_linked_database(case, real_policy, monkeypatch, link):
    path, _, _ = real_policy
    monkeypatch.setattr(delivery.observations, "home", lambda: case.out)
    monkeypatch.setattr(delivery.issue_intake, "sync_inbox", lambda *a: None)
    monkeypatch.setattr(delivery.issue_intake, "read", lambda *a: [])
    target = case.root / "target"
    if link != "dangling":
        target.touch()
    database = case.out / "tasks.sqlite3"
    if link == "hardlink":
        database.hardlink_to(target)
    else:
        database.symlink_to(target)
    with pytest.raises(ValueError, match="unsafe_database"):
        delivery.cycle(case.root, path, dry=True)
    if link == "dangling":
        assert not target.exists()
    else:
        assert target.read_bytes() == b""
    database.unlink()
    assert delivery.cycle(case.root, path, dry=True)["mode"] == "preview"
    assert database.is_file()


def test_optional_approval_still_needs_exact_human_evidence(case, remote):
    remote.remote_base = case.pr["base"]["sha"] = case.old
    remote.policy["required_pull_request_reviews"] = None
    remote.checks.append({**remote.success, "head_sha": remote.previous})
    remote.reviews.append({**remote.approval, "commit_id": case.old})
    assert remote.tick()["reason"] == "Waiting for fresh human approval on current head"
    remote.reviews = {}
    assert remote.tick()["reason"] == "Incomplete refresh reviews"
    assert not remote.writes


@pytest.mark.parametrize("action", ["execute", "create", "refresh", "merge"])
@pytest.mark.parametrize("enforce", [False, True])
def test_pause_during_decision_blocks_dispatch(
    case, remote, monkeypatch, action, enforce
):
    path = remote.path
    path.write_text(
        f'decision_sha256 = "{HASH}"\ndecision_actions = ["{action}"]\n'
        f"enforce_decisions = {str(enforce).lower()}\n" + path.read_text()
    )
    policy, digest, *_ = delivery.load(case.root, path, case.out, 81)
    delivery.save(case.db, case.key, "published", grant_hash=digest)

    def tick():
        delivery.integrate(case.db, case.out, case.root, path, policy, case.key)
        return delivery.status(case.db, case.key)

    if action == "merge":
        assert tick()["phase"] == "pending"
        remote.checks.append(remote.success)
        remote.reviews.append(remote.approval)

    def pause(*args, **kwargs):
        path.write_text("paused = true\n" + path.read_text())
        return {"status": "passed"}

    monkeypatch.setattr(decisions, "evaluate", pause)
    if action == "execute":
        with pytest.raises(delivery.Hold, match="paused"):
            delivery.prerequisite(
                case.db,
                case.out,
                case.root,
                policy,
                delivery.status(case.db, case.key),
                action,
                path=path,
            )
        return
    if action == "create":
        remote.remote_base = case.old
        delivery.save(case.db, case.key, "queued", pr=None, head=None)
        case.publication.unlink()
        monkeypatch.setattr(
            delivery.drafts,
            "submit",
            lambda *a, **kw: pytest.fail("Unexpected publication"),
        )
        monkeypatch.setattr(
            delivery.drafts.pr_description,
            "describe",
            lambda *a, **kw: ("Closes #1", None),
        )
    state = tick()
    assert path.read_text().startswith("paused = true")
    assert remote.writes == ([UPDATE] if action == "merge" else [])
    assert "paused" in state["reason"].lower()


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
