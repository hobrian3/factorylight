"""A08–10: real Git trees, private grants, scripted acceptance, review and GitHub."""

import hashlib
import json
import os
import subprocess
from copy import deepcopy
from types import SimpleNamespace

import pytest
from test_issue_revalidation import case as case
from test_issue_revalidation import commit as peer_commit
from test_issue_revalidation import real_policy as real_policy

from software_factory import issue_delivery as delivery
from software_factory import issue_refresh as refresh
from software_factory import maintenance, replay
from software_factory.workspace import git, prepare_source


def mapped_change(c, path, owner, mode, monkeypatch):
    git(c.root, "reset", "--hard", c.old)
    mapping = c.root / maintenance.rules.CONFIG
    mapping.parent.mkdir()
    mapping.write_text('version=1\nenforce=["DOC_LINK"]\n')
    digest = hashlib.sha256(mapping.read_bytes()).hexdigest()
    path.write_text(
        f'maintenance_sha256 = "{digest}"\n'
        + path.read_text().replace('["service.py"]', '["service.py", "Guide.md"]')
    )
    (c.root / "Details.md").write_text("# Details\n")
    c.old = peer_commit(c.root, "approved mapping")
    (c.root / "service.py").write_text("print(1)\n")
    (c.root / "Guide.md").write_text("[Details](Details.md)\n")
    git(c.root, "add", ".")
    c.patch = git(c.root, "diff", "--cached", "--binary", "HEAD")
    (c.saved / "change.patch").write_bytes(c.patch)
    c.tree = git(c.root, "write-tree").decode().strip()
    prepare_source(c.root)
    c.candidate = replay.tree_hash(c.root)
    selection = [owner, digest]
    original = maintenance.candidate(c.root, c.old, selection, dict(status="passed"))
    assert original["status"] == "reported"
    c.manifest["original"]["maintenance"] = original
    c.manifest.update(base_commit=c.old, candidate_sha256=c.candidate)
    c.manifest["artifacts"]["change.patch"] = hashlib.sha256(c.patch).hexdigest()
    c.report.update(
        maintenance_selection=selection,
        base_commit=c.old,
        candidate_sha256=c.candidate,
        patch_sha256=c.manifest["artifacts"]["change.patch"],
    )
    c.plan.update(
        tree=c.tree,
        branch=f"factory/run-{c.tree[:12]}",
        candidate=c.candidate,
        parent=c.old,
    )
    c.pr["head"]["ref"] = c.plan["branch"]
    git(c.root, "reset", "--hard", c.old)
    (c.root / "other.txt").write_text("after\n")
    if mode == "broken_link":
        (c.root / "Details.md").unlink()
    if mode == "mapping":
        mapping.write_text("version=1\n")
    if mode == "unavailable":

        def unavailable(*args):
            raise ValueError("incomplete analysis")

        monkeypatch.setattr(maintenance.rules, "compare", unavailable)
    c.new = peer_commit(c.root, "peer")
    delivery.save(c.db, c.key, "published", base=c.old)

    def fetch(destination, policy, base):
        destination.parent.mkdir(parents=True, exist_ok=True)
        git(destination.parent, "clone", "--no-local", str(c.root), destination.name)

    def verify(source, *args, **kwargs):
        assert git(source, "rev-parse", "HEAD").decode().strip() == c.new
        assert (source / "service.py").read_text() == "print(1)\n"
        c.checks.append(source)
        return dict(status="passed", exit_code=0)

    monkeypatch.setattr(delivery, "fetch", fetch)
    monkeypatch.setattr(replay.harness, "verify_candidate", verify)


@pytest.fixture
def remote(case, real_policy, monkeypatch, request):
    c = case
    path, initial, suite = real_policy
    if hasattr(request, "param"):
        mapped_change(c, path, initial.checkout, request.param, monkeypatch)
    path.write_text('refresh_stale = true\nchecks = ["verify"]\n' + path.read_text())
    p, digest, *_ = delivery.load(c.root, path, c.out, 81)
    task = delivery.Task(
        id="issue",
        title="Example",
        description="Example",
        allowed_paths=p.allowed_paths,
        acceptance_criteria=p.acceptance_criteria,
    )
    monkeypatch.setattr(delivery.Task, "load", lambda _: task)
    roles = delivery.resolve(p, 81)
    c.report.update(
        delivery.role_fields(roles),
        review_mode="enforced",
        review_fixtures=None,
        attempts=[{}],
    )

    def commit(tree, *parents):
        args = [arg for parent in parents for arg in ("-p", parent)]
        return (
            git(
                c.root,
                "-c",
                "user.name=test",
                "-c",
                "user.email=test@example.invalid",
                "commit-tree",
                tree,
                *args,
                "-m",
                "synthetic",
            )
            .decode()
            .strip()
        )

    previous = commit(c.tree, c.old)
    tree = git(c.root, "merge-tree", "--write-tree", previous, c.new).decode().strip()
    ref = "refs/heads/" + c.plan["branch"]
    git(c.root, "update-ref", ref, previous)
    current = None
    c.submitted.update(commit=previous)
    c.publication.write_text(json.dumps(c.submitted))
    c.pr["head"].update(sha=previous)
    c.pr["base"].update(sha=c.new)
    c.pr.update(
        merged=False,
        auto_merge=None,
        user=dict(id=23),
        mergeable=True,
        mergeable_state="clean",
    )
    delivery.save(
        c.db,
        c.key,
        "published",
        roles=roles.model_dump_json(),
        grant_hash=digest,
        head=previous,
        candidate=c.candidate,
    )
    policy = dict(
        enforce_admins=dict(enabled=True),
        required_status_checks=dict(
            strict=True,
            contexts=["verify"],
            checks=[dict(context="verify", app_id=123)],
        ),
        required_pull_request_reviews=dict(
            dismiss_stale_reviews=True, required_approving_review_count=1
        ),
        required_conversation_resolution=dict(enabled=True),
        allow_force_pushes=dict(enabled=False),
    )
    state = SimpleNamespace(
        policy=policy,
        remote_base=c.new,
        rules=[],
        writes=[],
        reviews=[],
        requests=[],
        checks=[],
        mode="ok",
        after_review=lambda: None,
        verdict="passed",
        current=current,
        previous=previous,
        tree=tree,
        path=path,
        suite=suite,
        p=p,
        task=task,
        decision="APPROVED",
    )
    original_api = delivery.github.api

    class Reviewer:
        def __init__(self, model):
            assert model == roles.reviewer.model

        def review(self, request, timeout):
            assert request.base_commit == c.new and timeout <= 300
            assert request.original["service.py"] == "print(0)\n"
            assert request.candidate["service.py"] == "print(1)\n"
            assert request.diff.encode() == c.patch
            assert len(c.checks) == 1
            state.requests.append(request)
            state.after_review()
            return json.dumps(
                dict(
                    schema_version=1,
                    verdict=state.verdict,
                    summary="fixture",
                    findings=[],
                )
            ).encode()

    monkeypatch.setitem(refresh.REVIEWERS, "codex", Reviewer)

    run = subprocess.run

    def local_git(args, **kwargs):
        nonlocal current
        url = "https://github.com/sample/project.git"
        if url not in args:
            return run(args, **kwargs)
        command = list(args)
        command[command.index(url)] = str(c.root)
        if "fetch" in args:
            assert args[-1] == ref
            return run(command, **kwargs)
        assert "push" in args and f"--force-with-lease={ref}:{previous}" in args
        assert len(state.requests) == 1
        current, dest = args[-1].split(":")
        assert dest == ref
        state.current = state.approval["commit_id"] = state.success["head_sha"] = (
            current
        )
        state.writes.append(UPDATE)
        if state.mode == "concurrent":
            git(c.root, "update-ref", ref, c.old)
            c.pr["head"]["sha"] = c.old
        result = run(command, **kwargs)
        assert git(c.root, "rev-parse", ref).decode().strip() == current
        assert git(
            c.root, "show", "-s", "--format=%T %P", current
        ).decode().split() == [tree, previous, c.new]
        if state.mode == "interrupted":
            raise KeyboardInterrupt
        if state.mode != "delayed":
            c.pr["head"]["sha"] = current
        if state.mode == "lost":
            raise subprocess.TimeoutExpired("git", 120)
        return result

    monkeypatch.setattr(subprocess, "run", local_git)

    def api(endpoint, payload=None, *, host, method="POST"):
        assert host == p.host
        if endpoint == "graphql":
            assert payload["variables"]["n"] == 101
            return dict(
                data=dict(
                    repository=dict(
                        pullRequest=dict(
                            headRefOid=c.pr["head"]["sha"],
                            baseRefOid=c.pr["base"]["sha"],
                            reviewDecision=state.decision,
                            reviewThreads=dict(
                                pageInfo=dict(hasNextPage=False), nodes=[]
                            ),
                        )
                    )
                )
            )
        name = endpoint.removeprefix("repos/sample/project")
        if payload is not None:
            assert method == "PUT"
            state.writes.append(name)
            assert name == "/pulls/101/merge"
            assert payload == dict(sha=current, merge_method="merge")
            return dict(merged=True, sha="a" * 40)
        if not name:
            return dict(
                permissions=dict(push=True),
                id=99,
                full_name=p.target,
                default_branch=p.base,
            )
        if name == "/git/ref/heads/trunk":
            return dict(object=dict(sha=state.remote_base))
        if name == "/git/ref/heads/" + c.plan["branch"]:
            return dict(object=dict(sha=c.pr["head"]["sha"]))
        if name == "/branches/trunk/protection":
            return deepcopy(policy)
        if name == "/rules/branches/trunk":
            return state.rules
        if name == "/git/commits/" + previous:
            return dict(sha=previous, tree=dict(sha=c.tree), parents=[dict(sha=c.old)])
        if current and name == "/git/commits/" + current:
            return dict(
                sha=current,
                tree=dict(sha=state.tree),
                parents=[dict(sha=previous), dict(sha=c.new)],
            )
        if name == "/pulls/101/reviews?per_page=100":
            return state.reviews
        if name == "/commits/" + c.pr["head"]["sha"] + "/check-runs?per_page=100":
            return dict(total_count=len(state.checks), check_runs=state.checks)
        return deepcopy(original_api(endpoint, host=host))

    monkeypatch.setattr(delivery.github, "api", api)

    def tick():
        delivery.integrate(c.db, c.out, c.root, path, p, c.key)
        return delivery.status(c.db, c.key)

    state.tick = tick
    state.approval = dict(
        user=dict(id=42, type="User"),
        state="APPROVED",
        commit_id=current,
        author_association="MEMBER",
    )
    state.success = dict(
        name="verify",
        head_sha=current,
        app=dict(id=123),
        status="completed",
        conclusion="success",
    )
    return state


UPDATE = "leased fast-forward"
MERGE = "/pulls/101/merge"


@pytest.mark.parametrize("mode", ["ok", "lost", "delayed"])
def test_a08_refresh_then_new_ci_and_human_approval(case, remote, mode):
    s = remote
    s.mode = mode
    before = deepcopy(case.report)
    assert s.tick()["phase"] == "pending"
    if mode == "delayed":
        assert s.tick()["head"] == s.previous
        case.pr["head"]["sha"] = s.current
    s.reviews.append({**s.approval, "commit_id": s.previous})
    assert s.tick()["head"] == s.current
    s.reviews.append(s.approval)
    s.checks.append({**s.success, "head_sha": s.previous})
    assert s.tick()["phase"] == "pending"
    s.checks[:] = [s.success]
    assert s.tick()["phase"] == "merged"
    assert s.tick()["merged"] == "a" * 40
    assert s.writes == [UPDATE, MERGE]
    assert len(case.checks) == len(s.requests) == 1
    assert case.report == before
    assert json.loads(case.publication.read_text()) == case.submitted
    assert not (case.saved / "issue-revalidation.json").exists()


@pytest.mark.parametrize(
    "change",
    [
        "protection",
        "rules",
        "app",
        "receipt",
        "head",
        "draft",
        "hold",
        "closed",
        "foreign",
        "sensitive",
        "issue",
        "patch",
        "verification",
        "review",
        "policy",
        "head_race",
        "base_race",
        "hold_race",
        "scope",
    ],
)
def test_a09_no_update_when_uncertain(case, remote, monkeypatch, change):
    s = remote
    if change == "protection":
        s.policy["required_status_checks"]["strict"] = False
    elif change == "rules":
        s.rules.append({"type": "merge_queue"})
    elif change == "app":
        s.policy["required_status_checks"]["checks"][0]["app_id"] = None
    elif change == "receipt":
        case.publication.unlink()
    elif change == "head":
        case.pr["head"]["sha"] = "e" * 40
    elif change == "draft":
        case.pr["draft"] = True
    elif change == "hold":
        case.pr["labels"] = [dict(name="hold")]
    elif change == "closed":
        case.pr["state"] = "closed"
    elif change == "foreign":
        case.pr["head"]["repo"]["id"] = 98
    elif change == "sensitive":
        s.p.sensitive_paths.append("service.py")
    elif change == "issue":
        monkeypatch.setattr(
            delivery.issue_intake, "approval", lambda *a: ("changed", "maintainer")
        )
    elif change == "patch":
        (case.saved / "change.patch").write_bytes(b"bad")
    elif change == "verification":
        monkeypatch.setattr(
            replay.harness,
            "verify_candidate",
            lambda *a, **k: dict(status="failed", exit_code=1),
        )
    elif change == "review":
        s.verdict = "insufficient_evidence"
    elif change == "policy":
        s.after_review = lambda: s.suite.write_text("changed")
    elif change == "head_race":
        s.after_review = lambda: case.pr["head"].update(sha="b" * 40)
    elif change == "base_race":
        s.after_review = lambda: setattr(s, "remote_base", "d" * 40)
    elif change == "hold_race":
        s.after_review = lambda: case.pr.update(labels=[dict(name="factory-hold")])
    else:
        s.task.allowed_paths.append("outside.py")
    assert s.tick()["phase"] == "held"
    assert s.tick()["phase"] == "held"
    assert not s.writes
    assert len(s.requests) <= 1


@pytest.mark.parametrize(
    "change", ["tree", "approval", "ci", "decision", "base", "policy", "head", "auto"]
)
def test_a10_never_repeat_or_merge_changed_state(case, remote, change):
    s = remote
    if change == "tree":
        s.tree = case.tree
    s.tick()
    s.reviews.append(s.approval)
    s.checks.append(s.success)
    if change == "auto":
        case.pr["auto_merge"] = {"merge_method": "merge"}
    if change == "approval":
        s.approval["user"]["type"] = "Bot"
    if change == "ci":
        s.success["conclusion"] = "failure"
    if change == "decision":
        s.decision = "CHANGES_REQUESTED"
    if change == "base":
        s.remote_base = "d" * 40
    if change == "policy":
        s.policy["enforce_admins"]["enabled"] = False
    if change == "head":
        case.pr["head"]["sha"] = "f" * 40
    assert s.tick()["phase"] in ("held", "pending")
    assert s.tick()["phase"] in ("held", "pending")
    assert s.writes == [UPDATE]
    assert len(s.requests) == len(case.checks) == 1


def test_pending_refresh_resumes_exact_review(case, remote, monkeypatch):
    available = True
    reviewed = False
    api = delivery.github.api

    def withdraw(endpoint, *args, **kwargs):
        nonlocal available
        if reviewed and endpoint.endswith("/protection"):
            available = False
        return api(endpoint, *args, **kwargs)

    def complete():
        nonlocal reviewed
        reviewed = True

    def prerequisite(db, out, repo, policy, claim, action, **kwargs):
        if action == "refresh" and not available:
            raise delivery.Pending("Missing refresh snapshot")

    remote.after_review = complete
    monkeypatch.setattr(delivery.github, "api", withdraw)
    monkeypatch.setattr(delivery, "prerequisite", prerequisite)
    assert remote.tick()["reason"] == "Missing refresh snapshot"
    assert remote.tick()["reason"] == "Missing refresh snapshot"
    assert not remote.writes
    saved = json.loads(
        case.db.execute("SELECT evidence FROM issue_refreshes").fetchone()[0]
    )
    assert saved["review"]["verdict"] == saved["verification"]["status"] == "passed"
    monkeypatch.setattr(delivery.github, "api", api)
    available = True
    remote.mode = "delayed"
    assert remote.tick()["head"] == remote.previous
    assert remote.tick()["head"] == remote.previous
    assert remote.current == saved["expected"]
    assert remote.writes == [UPDATE]
    assert len(remote.requests) == len(case.checks) == 1


def test_a10_interrupted_reservation(case, remote, monkeypatch):
    def stop(*args, **kwargs):
        raise KeyboardInterrupt

    monkeypatch.setattr(refresh, "evaluate", stop)
    with pytest.raises(KeyboardInterrupt):
        remote.tick()
    assert remote.tick()["phase"] == "held"
    assert remote.tick()["phase"] == "held"
    assert not remote.writes and not case.checks


def test_a10_lease_refuses_even_a_rewind(case, remote):
    remote.mode = "concurrent"
    assert remote.tick()["phase"] == "held"
    assert git(case.root, "rev-parse", case.plan["branch"]).decode().strip() == case.old
    assert remote.tick()["phase"] == "held"
    assert remote.writes == [UPDATE]


def test_a10_restart_recovers_exact_push(case, remote):
    remote.mode = "interrupted"
    with pytest.raises(KeyboardInterrupt):
        remote.tick()
    case.pr["head"]["sha"] = remote.current
    assert remote.tick()["head"] == remote.current
    assert remote.writes == [UPDATE]
    assert len(remote.requests) == len(case.checks) == 1


def test_ordinary_approval_must_match_successful_check_revision(case, remote):
    remote.checks.append({**remote.success, "head_sha": remote.previous})
    remote.reviews.append({**remote.approval, "commit_id": case.old})
    p = remote.p.model_copy(update={"refresh_stale": False})
    claim = delivery.status(case.db, case.key)
    case.pr["base"]["sha"] = claim["base"]
    with pytest.raises(delivery.Pending, match="fresh human approval"):
        delivery.merge_checks(p, claim, case.pr)
    remote.reviews[0]["commit_id"] = remote.previous
    delivery.merge_checks(p, claim, case.pr)
    assert not remote.writes


def test_refresh_needs_no_merge_grant(case, remote):
    s = remote
    s.path.write_text(s.path.read_text().replace("merge = true", "merge = false"))
    p, digest, *_ = delivery.load(case.root, s.path, case.out, 81)
    delivery.save(case.db, case.key, "published", grant_hash=digest)
    s.remote_base = case.pr["base"]["sha"] = case.old
    delivery.integrate(case.db, case.out, case.root, s.path, p, case.key)
    assert delivery.status(case.db, case.key)["phase"] == "pending"
    s.remote_base = case.pr["base"]["sha"] = case.new
    delivery.integrate(case.db, case.out, case.root, s.path, p, case.key)
    assert delivery.status(case.db, case.key)["head"] == s.current
    assert s.writes == [UPDATE]


def test_a09_real_git_conflict_consumes_only_refresh(case, remote, monkeypatch):
    (case.root / "service.py").write_text("peer changed this line\\n")
    remote.remote_base = case.pr["base"]["sha"] = peer_commit(case.root, "peer")

    def fetch(destination, policy, base):
        destination.parent.mkdir(parents=True, exist_ok=True)
        git(destination.parent, "clone", "--no-local", str(case.root), destination.name)

    monkeypatch.setattr(delivery, "fetch", fetch)
    assert remote.tick()["phase"] == "held"
    assert remote.tick()["phase"] == "held"
    assert not remote.writes and not case.checks and not remote.requests
    assert case.db.execute("SELECT count(*) FROM issue_refreshes").fetchone() == (1,)
    assert not (case.saved / "issue-revalidation.json").exists()


def test_mapped_change_normalizes_permissive_umask(case, real_policy, monkeypatch):
    path, initial, _ = real_policy
    previous_umask = os.umask(0o002)
    try:
        mapped_change(case, path, initial.checkout, "pass", monkeypatch)
        source = replay.reconstruct(case.saved, case.manifest)
    finally:
        os.umask(previous_umask)

    assert replay.tree_hash(source) == case.candidate
    assert git(source, "write-tree").decode().strip() == case.tree
    assert (source / "Guide.md").read_text() == "[Details](Details.md)\n"
    assert case.manifest["file_mode"] == 0o644
    for name in (
        "service.py",
        "other.txt",
        "Details.md",
        "Guide.md",
        maintenance.rules.CONFIG,
    ):
        assert (source / name).stat().st_mode & 0o777 == 0o644


@pytest.mark.parametrize("remote", ["pass"], indirect=True)
def test_refresh_recalculates_maintenance(case, remote):
    original = deepcopy(case.manifest)
    assert remote.tick()["head"] == remote.current
    assert remote.writes == [UPDATE]
    assert (
        remote.requests[0].verification["maintenance"]["documentation"] == "unaffected"
    )
    saved = json.loads(
        case.db.execute("SELECT evidence FROM issue_refreshes").fetchone()[0]
    )
    fresh = saved["verification"]["maintenance"]
    assert (fresh["base"], fresh["head"]) == (case.new, remote.tree)
    assert fresh["required"] == ["DOC_LINK"] and fresh["status"] == "reported"
    assert case.manifest == original


@pytest.mark.parametrize(
    ("remote", "reason"),
    [
        ("broken_link", "Refresh maintenance failed or incomplete"),
        ("mapping", "Renew refresh maintenance mapping approval"),
        ("unavailable", "Refresh maintenance unavailable"),
    ],
    indirect=["remote"],
)
def test_refresh_blocks_missing_maintenance_evidence(case, remote, reason):
    claim = remote.tick()
    assert claim["phase"] == "held" and claim["reason"] == reason
    assert not remote.requests and not remote.writes
    assert case.manifest["original"]["maintenance"]["status"] == "reported"


def test_a08_default_off():
    assert delivery.Grant.model_fields["refresh_stale"].default is False
