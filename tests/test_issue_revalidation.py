"""Offline stale-base checks use synthetic repositories, never candidate execution."""

import hashlib
import json
import sqlite3
import subprocess
from types import SimpleNamespace

import pytest

from software_factory import issue_delivery as delivery
from software_factory import issue_revalidation as revalidation
from software_factory import replay
from software_factory.workspace import git, prepare_source


def commit(root, title):
    git(root, "add", ".")
    git(
        root,
        "-c",
        "user.name=test",
        "-c",
        "user.email=test@example.invalid",
        "commit",
        "-qm",
        title,
    )
    return git(root, "rev-parse", "HEAD").decode().strip()


@pytest.fixture
def case(tmp_path, monkeypatch):
    root = tmp_path / "upstream"
    root.mkdir()
    git(root, "init", "-q")
    (root / "service.py").write_text("print(0)\n")
    (root / "other.txt").write_text("before\n")
    old = commit(root, "base")
    (root / "service.py").write_text("print(1)\n")
    git(root, "add", ".")
    patch = git(root, "diff", "--cached", "--binary", "HEAD")
    tree = git(root, "write-tree").decode().strip()
    prepare_source(root)
    candidate = replay.tree_hash(root)
    git(root, "reset", "--hard", old)
    (root / "other.txt").write_text("after\n")
    new = commit(root, "peer")
    out = tmp_path / "state"
    out.mkdir(mode=0o700)
    saved = out / "run"
    saved.mkdir()
    artifacts = {
        "change.patch": patch,
        "acceptance.py": b"def test_value(execute):\n    assert execute(None) == 1\n",
        "verification.toml": b'image = "fixture:image"\ncommand = ["python", "service.py"]\ntests = "acceptance.py"\n',
    }
    for name, data in artifacts.items():
        (saved / name).write_bytes(data)
    report = dict(
        status="passed",
        base_commit=old,
        intake=["github.com", 99, 81],
        patch_sha256=hashlib.sha256(patch).hexdigest(),
        manifest_sha256="a" * 64,
        candidate_sha256=candidate,
        run_id="run",
        agent="codex",
        execution_type="live",
    )
    run = SimpleNamespace(path=saved, report=report)
    manifest = dict(
        repo=str(root),
        base_commit=old,
        candidate_sha256=candidate,
        file_mode=0o644,
        image_id="fixture:image",
        original={},
        artifacts={k: hashlib.sha256(v).hexdigest() for k, v in artifacts.items()},
    )
    db = sqlite3.connect(":memory:")
    delivery.schema(db)
    db.execute(
        "INSERT INTO issue_deliveries(host,repository,issue,number,revision,grant_hash,base,phase,run,pr,head) VALUES(?,?,?,?,?,?,?,?,?,?,?)",
        (
            "github.com",
            99,
            81,
            1,
            "revision",
            "grant",
            old,
            "published",
            "run",
            101,
            "c" * 40,
        ),
    )
    db.commit()
    key = ("github.com", 99, 81)
    claim = delivery.status(db, key)
    policy = SimpleNamespace(
        revalidate_stale=True,
        host="github.com",
        target="sample/project",
        repository_id=99,
        base="trunk",
    )
    plan = dict(
        branch=f"factory/run-{tree[:12]}",
        tree=tree,
        parent=old,
        candidate=candidate,
        live=True,
        host=policy.host,
        target=policy.target,
        base=policy.base,
        repository_id=policy.repository_id,
        approved_at=True,
    )
    publication = saved / "issue-publication.json"
    submitted = dict(status="submitted", number=101, commit="c" * 40, plan=plan)
    publication.write_text(json.dumps(submitted))
    pr = dict(
        number=101,
        body="Closes #1\n\nSynthetic PR",
        head=dict(sha="c" * 40, ref=plan["branch"], repo=dict(id=99)),
        base=dict(ref="trunk", repo=dict(id=99)),
        state="open",
        draft=False,
        labels=[],
    )
    checks = []
    validations = []

    def verified(_):
        for name, digest in manifest["artifacts"].items():
            replay.read_checked(saved / name, digest)
        return manifest, dict(execution_type="live", provider="codex")

    original_head = delivery.head
    monkeypatch.setattr(
        delivery.Task, "load", lambda _: SimpleNamespace(allowed_paths=["service.py"])
    )
    monkeypatch.setattr(delivery.drafts, "verified", verified)
    monkeypatch.setattr(delivery.Run, "load", lambda *a: run)
    monkeypatch.setattr(delivery, "head", lambda _: new)

    def validate(repo, path, out, p, d):
        assert d["base"] == new
        validations.append(d.copy())

    def fetch(destination, policy, base):
        assert base == new
        destination.mkdir(parents=True, exist_ok=True)
        git(destination, "init", "-q")
        git(destination, "fetch", "--no-tags", str(root), "HEAD")
        assert git(destination, "rev-parse", "FETCH_HEAD").decode().strip() == base
        git(destination, "update-ref", "refs/heads/bases/" + base, base)

    def verify(source, spec, tests, folder, image, **kwargs):
        assert (source / "service.py").read_text() == "print(1)\n"
        assert (source / "other.txt").read_text() == "after\n"
        assert git(source, "rev-parse", "HEAD").decode().strip() == new
        checks.append(source)
        return dict(status="passed", exit_code=0)

    original_validate = delivery.validate
    original_environment = replay.check_environment
    original_verifier = replay.harness.verify_candidate
    monkeypatch.setattr(delivery, "validate", validate)
    monkeypatch.setattr(delivery, "fetch", fetch)
    monkeypatch.setattr(replay, "check_environment", lambda m: None)
    monkeypatch.setattr(replay.harness, "verify_candidate", verify)

    # Any provider/publication path is a test failure.
    def forbidden(*args, **kwargs):
        pytest.fail("Unexpected provider or GitHub write")

    monkeypatch.setattr(delivery, "plan", forbidden)
    monkeypatch.setattr(delivery.drafts, "submit", forbidden)

    def api(endpoint, payload=None, *, host, **kwargs):
        assert endpoint == "repos/sample/project/pulls/101"
        assert payload is None and not kwargs
        assert host == "github.com"
        return pr

    monkeypatch.setattr(delivery.github, "api", api)
    return SimpleNamespace(**locals())


def invoke(c):
    revalidation.revalidate(
        c.db, c.out, c.root, c.tmp_path / "policy", c.policy, c.claim, c.run
    )


def receipt(c):
    return json.loads((c.saved / "issue-revalidation.json").read_text())


def test_recheck_exact_patch_on_new_base_without_authority(case):
    before = dict(case.report)
    invoke(case)
    evidence = receipt(case)
    assert evidence["status"] == "passed"
    assert evidence["original_base"] == case.old
    assert evidence["refreshed_base"] == case.new
    assert evidence["patch_sha256"] == before["patch_sha256"]
    assert evidence["review_inherited"] is False
    assert evidence["publication_authorized"] is False
    assert len(case.checks) == 1
    assert len(case.validations) >= 3
    assert case.report == before
    current = delivery.status(case.db, case.key)
    assert current["phase"] == "held"
    assert (current["base"], current["head"], current["pr"], current["run"]) == (
        case.old,
        "c" * 40,
        101,
        "run",
    )
    with pytest.raises(delivery.Hold, match="already reserved"):
        invoke(case)
    assert len(case.checks) == 1


def test_default_and_disabled_recheck(case):
    assert delivery.Grant.model_fields["revalidate_stale"].default is False
    case.policy.revalidate_stale = False
    with pytest.raises(delivery.Hold, match="disabled"):
        invoke(case)
    assert not (case.saved / "issue-revalidation.json").exists()
    assert not case.checks


@pytest.mark.parametrize(
    "failure",
    ["conflict", "rewrite", "patch", "authorization", "report", "engine", "checks"],
)
def test_fail_closed(case, monkeypatch, failure):
    if failure in {"conflict", "rewrite"}:
        if failure == "rewrite":
            git(case.root, "checkout", "--orphan", "rewritten")
        else:
            (case.root / "service.py").write_text("peer conflict\n")
        case.new = commit(case.root, failure)
        monkeypatch.setattr(delivery, "head", lambda _: case.new)

        # Clone the advanced fixture without touching the caller checkout.
        def fetch(destination, p, base):
            destination.parent.mkdir(parents=True, exist_ok=True)
            git(
                destination.parent,
                "clone",
                "--no-local",
                str(case.root),
                destination.name,
            )

        monkeypatch.setattr(delivery, "fetch", fetch)
        monkeypatch.setattr(delivery, "validate", lambda *a: None)
    if failure == "patch":
        (case.saved / "change.patch").write_bytes(b"tampered")
    if failure == "authorization":

        def revoked(*args):
            if (case.saved / "issue-revalidation.json").exists():
                raise delivery.Hold("Policy or verification changed")

        monkeypatch.setattr(delivery, "validate", revoked)
    if failure == "report":
        monkeypatch.setattr(delivery.Run, "load", lambda *a: SimpleNamespace(report={}))
    if failure == "engine":

        def unavailable(*args):
            raise ValueError("Required Docker image unavailable")

        monkeypatch.setattr(replay, "check_environment", unavailable)
    if failure == "checks":
        monkeypatch.setattr(
            replay.harness,
            "verify_candidate",
            lambda *a, **kw: dict(status="failed", exit_code=1),
        )
    if failure == "checks":
        invoke(case)
        assert receipt(case)["status"] == "failed"
    else:
        with pytest.raises((delivery.Hold, ValueError, subprocess.CalledProcessError)):
            invoke(case)
        assert not case.checks
        if (case.saved / "issue-revalidation.json").exists():
            assert receipt(case)["status"] == "blocked"
    assert delivery.status(case.db, case.key)["pr"] == 101


@pytest.mark.parametrize(
    "bound", ["requirements", "maintenance", "test_integrity", "review_probes"]
)
def test_baseline_bound_evidence_requires_human(case, bound):
    if bound == "requirements":
        case.manifest[bound] = {"version": 1}
    elif bound == "review_probes":
        case.report[bound] = [{"attempt": 1, "run_id": "retained-review-probe"}]
    else:
        case.manifest["original"][bound] = {"status": "passed"}
    with pytest.raises(delivery.Hold, match="Baseline-bound"):
        invoke(case)
    assert not case.checks
    assert not (case.saved / "issue-revalidation.json").exists()


@pytest.mark.parametrize(
    "change", ["inputs", "authorization", "report", "issue_link", "branch", "plan"]
)
def test_change_during_verification_discards_pass(case, monkeypatch, change):
    def verify(*args, **kwargs):
        if change == "inputs":
            (case.saved / "acceptance.py").write_text("changed")
        elif change == "report":
            case.report["candidate_sha256"] = "changed"
        elif change == "issue_link":
            case.pr["body"] = "Closes #999"
        elif change == "branch":
            case.pr["head"]["ref"] = "other"
        elif change == "plan":
            case.plan["branch"] = "other"
            case.publication.write_text(json.dumps(case.submitted))
        else:

            def revoked(*args):
                raise delivery.Hold("Issue approval changed")

            monkeypatch.setattr(delivery, "validate", revoked)
        return dict(status="passed", exit_code=0)

    monkeypatch.setattr(replay.harness, "verify_candidate", verify)
    with pytest.raises((delivery.Hold, ValueError)):
        invoke(case)
    assert receipt(case)["status"] == "blocked"
    assert "verification" not in receipt(case)
    assert delivery.status(case.db, case.key)["phase"] == "held"


@pytest.mark.parametrize("phase", ["held", "merge_uncertain", "publication_uncertain"])
def test_held_and_uncertain_deliveries_are_not_rechecked(case, phase):
    case.claim["phase"] = phase
    with pytest.raises(delivery.Hold, match="Held or uncertain"):
        invoke(case)
    assert not (case.saved / "issue-revalidation.json").exists()
    assert not case.checks


@pytest.mark.parametrize("enabled", [False, True])
def test_coordinator_dispatch_preserves_default(case, monkeypatch, enabled):
    case.policy.revalidate_stale = enabled
    case.policy.publish = False
    case.policy.target = "sample/project"
    monkeypatch.setattr(
        delivery,
        "check_roles",
        lambda *a: delivery.Roles(),
    )
    calls = []
    monkeypatch.setattr(revalidation, "revalidate", lambda *a: calls.append(a))
    delivery.integrate(
        case.db, case.out, case.root, case.tmp_path / "policy", case.policy, case.key
    )
    assert len(calls) == int(enabled)
    assert delivery.status(case.db, case.key)["phase"] == (
        "published" if enabled else "verified"
    )


@pytest.mark.parametrize(
    "change", ["hold", "draft", "closed", "head", "repository", "issue_link", "branch"]
)
def test_pr_authorization_changes_block_checks(case, change):
    if change == "hold":
        case.pr["labels"] = [dict(name="factory-hold")]
    elif change == "draft":
        case.pr["draft"] = True
    elif change == "closed":
        case.pr["state"] = "closed"
    elif change == "head":
        case.pr["head"]["sha"] = "d" * 40
    elif change == "issue_link":
        case.pr["body"] = "Closes #10"
    elif change == "branch":
        case.pr["head"]["ref"] = "other"
    else:
        case.pr["head"]["repo"]["id"] = 100
    with pytest.raises(delivery.Hold, match="PR identity|authorization"):
        invoke(case)
    assert not case.checks


def test_substituted_branch_and_receipt_cannot_replace_original_plan(case):
    case.plan["branch"] = case.pr["head"]["ref"] = "other"
    case.publication.write_text(json.dumps(case.submitted))
    with pytest.raises(delivery.Hold, match="Publication receipt identity"):
        invoke(case)
    assert not case.checks


def test_unpublished_delivery_needs_no_publication_plan(case, monkeypatch):
    delivery.save(case.db, case.key, "verified", pr=None, head=None)
    case.claim = delivery.status(case.db, case.key)
    case.publication.unlink()
    monkeypatch.setattr(delivery.drafts, "candidate", case.forbidden)
    invoke(case)
    assert receipt(case)["status"] == "passed"


def test_next_coordinator_tick_cannot_publish_or_merge(case, monkeypatch):
    invoke(case)
    case.policy.publish = True
    case.policy.merge = True

    def forbidden(*args, **kwargs):
        pytest.fail("Revalidated delivery attempted another external action")

    monkeypatch.setattr(delivery.github, "api", forbidden)
    monkeypatch.setattr(delivery.drafts, "candidate", forbidden)
    monkeypatch.setattr(delivery.drafts, "submit", forbidden)
    delivery.integrate(
        case.db, case.out, case.root, case.tmp_path / "policy", case.policy, case.key
    )
    assert delivery.status(case.db, case.key)["phase"] == "held"
    assert receipt(case)["status"] == "passed"


@pytest.fixture
def real_policy(case, monkeypatch):
    from software_factory import observations

    git(case.root, "remote", "add", "origin", "https://github.com/sample/project.git")
    monkeypatch.setenv("XDG_CONFIG_HOME", str(case.tmp_path / "config"))
    profile = case.tmp_path / "verification.toml"
    suite = case.tmp_path / "acceptance.py"
    profile.write_bytes(
        case.artifacts["verification.toml"].replace(
            b"fixture:image", b"python:3.12-slim"
        )
    )
    suite.write_bytes(case.artifacts["acceptance.py"])
    profile.chmod(0o600)
    suite.chmod(0o600)
    (case.saved / "verification.toml").write_bytes(profile.read_bytes())
    case.manifest["artifacts"]["verification.toml"] = hashlib.sha256(
        profile.read_bytes()
    ).hexdigest()
    policy_path = case.tmp_path / "policy.toml"
    values = dict(
        host="github.com",
        target="sample/project",
        repository_id=99,
        base="trunk",
        checkout=observations.repository_id(case.root),
        state=str(case.out),
        verification=str(profile),
        allowed_paths=["service.py"],
        acceptance_criteria=["Print the independent expected JSON value"],
        execute=True,
        publish=True,
        merge=True,
        revalidate_stale=True,
    )
    policy_path.write_text(
        "\n".join(f"{key} = {json.dumps(value)}" for key, value in values.items())
        + '\n[approvals]\n81 = "revision"\n'
    )
    policy_path.chmod(0o600)
    policy, digest, *_ = delivery.load(case.root, policy_path, case.out, 81)
    delivery.save(case.db, case.key, "published", grant_hash=digest)
    case.claim = delivery.status(case.db, case.key)
    assert delivery.same_grant(case.root, policy_path, case.out, policy, case.claim)
    issue = dict(
        id=81,
        number=1,
        state="open",
        labels=[dict(name="factory")],
        title="Synthetic",
        body="Fixture",
    )

    def api(endpoint, payload=None, *, host, **kwargs):
        assert payload is None and not kwargs
        if endpoint == "repos/sample/project/issues/1":
            return issue
        if endpoint == "repos/sample/project/git/ref/heads/trunk":
            return dict(object=dict(sha=case.new))
        assert endpoint == "repos/sample/project/pulls/101"
        return case.pr

    monkeypatch.setattr(delivery.github, "api", api)
    monkeypatch.setattr(delivery.issue_intake, "metadata", lambda *a: (99, "trunk"))
    monkeypatch.setattr(
        delivery.issue_intake, "approval", lambda *a: ("revision", "maintainer")
    )
    monkeypatch.setattr(delivery.updates, "offline", lambda: False)
    monkeypatch.setattr(delivery, "validate", case.original_validate)
    monkeypatch.setattr(delivery, "head", case.original_head)
    return policy_path, policy, suite


def test_issue_review_context(case, real_policy, monkeypatch):
    from software_factory.agents.reviewer import guidance
    from software_factory.execution import review

    path, *_ = real_policy
    before = delivery.load(case.root, path, case.out, 81)[1]
    path.write_text(path.read_text() + '\n[issue_context]\n81 = ["other.txt"]\n')
    _, digest, task, *_ = delivery.load(case.root, path, case.out, 81)
    assert digest != before
    assert task.allowed_paths == ["service.py"]
    assert task.context == ["other.txt"]
    assert not delivery.load(case.root, path, case.out, 82)[2].context
    case.manifest.update(attempt=1, original={"status": "passed"}, harness={})
    case.report.update(attempts=[{}], issue_grant=digest)
    monkeypatch.setattr(replay, "recorded_manifest", lambda *a, **kw: case.manifest)
    monkeypatch.setattr(delivery.Task, "load", lambda _: task)
    run = SimpleNamespace(path=case.saved, report=case.report)
    request = review.prepare(run, standalone=False)
    assert request.original["other.txt"] == request.candidate["other.txt"] == "before\n"
    assert request.verification["stage"] == "pre_publication"
    assert "Do not require future PR checks" in guidance(request)
    assert "stage" not in review.prepare(run, standalone=True).verification
    del case.report["issue_grant"]
    assert "stage" not in review.prepare(run, standalone=False).verification


@pytest.mark.parametrize(
    "name", ["service.py", "../outside", "/absolute", ".git/config"]
)
def test_invalid_issue_context(case, real_policy, name):
    path, *_ = real_policy
    path.write_text(path.read_text() + f'\n[issue_context]\n81 = ["{name}"]\n')
    with pytest.raises(delivery.Hold, match="Invalid issue policy"):
        delivery.load(case.root, path, case.out, 81)


def test_second_base_advance_discards_pass(case, real_policy, monkeypatch):
    policy_path, policy, _ = real_policy

    def verify(*args, **kwargs):
        (case.root / "other.txt").write_text("another advance\n")
        case.new = commit(case.root, "second peer")
        return dict(status="passed", exit_code=0)

    monkeypatch.setattr(replay.harness, "verify_candidate", verify)
    with pytest.raises(delivery.Hold, match="Base advanced"):
        revalidation.revalidate(
            case.db, case.out, case.root, policy_path, policy, case.claim, case.run
        )
    assert receipt(case)["status"] == "blocked"
    assert "verification" not in receipt(case)
    assert delivery.status(case.db, case.key)["phase"] == "held"


@pytest.mark.docker
def test_real_docker_revalidation_with_real_policy(case, real_policy, monkeypatch):
    from software_factory.verification.engine import image_id

    policy_path, policy, suite = real_policy
    case.manifest["image_id"] = image_id("python:3.12-slim")
    case.manifest["environment"] = replay.environment()
    monkeypatch.setattr(replay, "check_environment", case.original_environment)
    monkeypatch.setattr(replay.harness, "verify_candidate", case.original_verifier)
    revalidation.revalidate(
        case.db, case.out, case.root, policy_path, policy, case.claim, case.run
    )
    assert receipt(case)["status"] == "passed"
    assert receipt(case)["verification"]["checks"]["passed"] == 1
    assert delivery.same_grant(case.root, policy_path, case.out, policy, case.claim)
    suite.write_bytes(suite.read_bytes() + b"# changed input\n")
    assert not delivery.same_grant(case.root, policy_path, case.out, policy, case.claim)
    suite.write_bytes(case.artifacts["acceptance.py"])
    assert delivery.same_grant(case.root, policy_path, case.out, policy, case.claim)
    # A policy edit invalidates the original grant, even after a passing recheck.
    policy_path.write_text(
        policy_path.read_text().replace("merge = true", "merge = false")
    )
    assert not delivery.same_grant(case.root, policy_path, case.out, policy, case.claim)

    def forbidden(*args, **kwargs):
        pytest.fail("Unexpected next-tick publication or merge")

    monkeypatch.setattr(delivery.github, "api", forbidden)
    delivery.integrate(case.db, case.out, case.root, policy_path, policy, case.key)
    assert delivery.status(case.db, case.key)["phase"] == "held"


def test_interrupted_reservation_is_not_repeated(case):
    (case.saved / "issue-revalidation.json").write_text('{"status":"reserved"}')
    with pytest.raises(delivery.Hold, match="already reserved"):
        invoke(case)
    assert not case.checks
