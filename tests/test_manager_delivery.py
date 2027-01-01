"""Managed delivery with a synthetic remote. No remote writes or candidate execution."""

import hashlib
import json
import sqlite3
import time
from types import SimpleNamespace

import pytest

from software_factory import issue_delivery as delivery
from software_factory import manager_delivery as gate
from software_factory.manager_status import _issues
from software_factory.workspace import git


@pytest.fixture
def delivery_case(tmp_path, monkeypatch):
    repo = tmp_path / "target"
    repo.mkdir()
    git(repo, "init", offline=True)
    path = tmp_path / "grants.json"
    path.touch(mode=0o600)
    monkeypatch.setenv("FACTORY_MANAGER_ID", "sample")
    monkeypatch.setenv("FACTORY_MANAGER_POLICY", str(path))
    monkeypatch.setattr(gate, "check_active", lambda: None)
    policy = dict(
        low_risk_paths=["guide.md"],
        max_files=1,
        max_lines=2,
        trusted_checks={"verify": 7},
    )
    path.write_text(json.dumps(policy))
    run_dir = tmp_path / "run"
    run_dir.mkdir()
    patch = b"diff --git a/guide.md b/guide.md\n--- a/guide.md\n+++ b/guide.md\n@@ -1 +1 @@\n-old\n+new\n"
    (run_dir / "change.patch").write_bytes(patch)
    old, tree, head = (s * 40 for s in "abc")
    key = ("github.com", 9, 8)
    p = SimpleNamespace(
        host=key[0],
        repository_id=9,
        base="main",
        target="owner/repo",
        publish=True,
        merge=True,
        sensitive_paths=[],
        checks=["verify"],
        revalidate_stale=False,
    )
    report = dict(
        run_id="run",
        status="passed",
        intake=list(key),
        attempts=[{}],
        patch_sha256=hashlib.sha256(patch).hexdigest(),
        base_commit=old,
        candidate_sha256="d" * 64,
        manifest_sha256="e" * 64,
    )
    run = SimpleNamespace(path=run_dir, report=report)
    db = sqlite3.connect(":memory:")
    delivery.schema(db)
    db.execute(
        "INSERT INTO issue_deliveries(host,repository,issue,number,revision,grant_hash,base,phase,run) VALUES(?,?,?,?,?,?,?,?,?)",
        (*key, 2, "revision", "grant", old, "queued", "run"),
    )
    plan = dict(
        host=p.host,
        target=p.target,
        repository_id=9,
        base="main",
        parent=old,
        branch="factory/run",
        tree=tree,
        candidate=report["candidate_sha256"],
        live=True,
        approved_at=True,
    )
    changes = [dict(path="guide.md", mode="100644", type="blob", content="new\n")]
    monkeypatch.setattr(delivery.Run, "load", lambda *_: run)
    monkeypatch.setattr(delivery, "check_roles", lambda *_: delivery.Roles())
    monkeypatch.setattr(delivery, "validate", lambda *a, **kw: None)
    monkeypatch.setattr(delivery, "same_grant", lambda *_: True)
    monkeypatch.setattr(delivery, "publication_plan", lambda *_: (plan, changes))
    monkeypatch.setattr(gate.drafts, "verified", lambda _: None)
    monkeypatch.setattr(
        gate.drafts.pr_description, "describe", lambda *a, **kw: ("Closes #2", None)
    )
    protection = dict(
        enforce_admins=dict(enabled=True),
        allow_force_pushes=dict(enabled=False),
        required_conversation_resolution=dict(enabled=True),
        required_status_checks=dict(
            strict=True, contexts=["verify"], checks=[dict(context="verify", app_id=7)]
        ),
        required_pull_request_reviews=dict(
            dismiss_stale_reviews=True,
            require_last_push_approval=True,
            required_approving_review_count=1,
            bypass_pull_request_allowances={},
        ),
    )
    pr = dict(
        number=3,
        state="open",
        merged=False,
        mergeable=True,
        mergeable_state="clean",
        labels=[],
        auto_merge=None,
        draft=False,
        body="Closes #2",
        user=dict(id=22),
        head=dict(sha=head, ref=plan["branch"], repo=dict(id=9, full_name=p.target)),
        base=dict(sha=old, ref="main", repo=dict(id=9)),
    )
    approval = dict(
        user=dict(id=21, type="User"),
        commit_id=head,
        state="APPROVED",
        author_association="MEMBER",
    )
    review = dict(
        reviewDecision="APPROVED",
        headRefOid=head,
        baseRefOid=old,
        reviewThreads=dict(pageInfo=dict(hasNextPage=False), nodes=[]),
    )
    check = dict(
        name="verify",
        head_sha=head,
        app=dict(id=7),
        status="completed",
        conclusion="success",
    )
    writes = []
    commit = dict(sha=head, tree=dict(sha=tree), parents=[dict(sha=old)])
    ref = dict(ref="refs/heads/" + plan["branch"], object=dict(sha=head))

    def api(endpoint, payload=None, **kwargs):
        if endpoint == "graphql":
            return dict(data=dict(repository=dict(pullRequest=review)))
        route = endpoint.removeprefix("repos/owner/repo").lstrip("/")
        if payload is not None:
            writes.append(route)
            if route == "pulls/3/merge":
                assert (
                    payload == dict(sha=head, merge_method="merge")
                    and kwargs["method"] == "PUT"
                )
                return dict(merged=True, sha="f" * 40)
            return {
                "git/trees": dict(sha=tree),
                "git/commits": commit,
                "git/refs": ref,
                "pulls": pr,
            }[route]
        if route.startswith("pulls?"):
            return []
        return {
            "": dict(
                id=9,
                default_branch="main",
                full_name=p.target,
                permissions=dict(push=True),
            ),
            "git/ref/heads/main": dict(object=dict(sha=old)),
            "git/ref/heads/factory/run": ref,
            "git/matching-refs/heads/factory/run": [ref]
            if "git/refs" in writes
            else [],
            "git/commits/" + head: commit,
            "git/commits/" + old: dict(tree=dict(sha=old)),
            "pulls/3": pr,
            "pulls/3/reviews?per_page=100": [approval],
            "branches/main/protection": protection,
            "rules/branches/main": [],
            f"commits/{head}/check-runs?per_page=100&filter=all": dict(
                total_count=1, check_runs=[check]
            ),
        }[route]

    monkeypatch.setattr(delivery.github, "api", api)

    def cycle():
        delivery.integrate(db, tmp_path, repo, path, p, key)
        return delivery.status(db, key)

    def approve(action):
        request = json.loads((run_dir / "manager-request.json").read_text())
        assert request["action"] == action
        now = int(time.time())
        policy["approval"] = dict(request=request, issued_at=now, expires_at=now + 60)
        path.write_text(json.dumps(policy))

    yield SimpleNamespace(**locals())
    db.close()


@pytest.mark.parametrize(
    "path",
    [
        "src/requirements-dev.txt",
        "extensions/piccolo-actions/README.md",
        "mobile/pubspec.yaml",
        "mix.exs",
        "ios/Podfile",
        "vcpkg.json",
        "client/pnpm-lock.yaml",
        "deps.go",
        "lib/uv.lock",
        "src/SecurityPolicy.ts",
        "configs/credentials.json",
        "src/getSecret.js",
        "src/worker.py",
        "ServiceWorker.js",
        "workers/run.py",
        "tests/example.py",
        "src/example.test.ts",
        "src/conftest.py",
        ".github/workflows/ci.yaml",
    ],
)
def test_permanent_exclusions_override_allowlist(delivery_case, path):
    c = delivery_case
    c.policy["low_risk_paths"] = [path]
    c.changes[0]["path"] = path
    with pytest.raises(delivery.Hold, match="Protected path"):
        gate.scope(gate.Policy.model_validate(c.policy), c.run, c.changes)


def test_unmanaged_publication_needs_no_manager_grant(delivery_case, monkeypatch):
    c = delivery_case
    monkeypatch.delenv("FACTORY_MANAGER_ID")
    monkeypatch.delenv("FACTORY_MANAGER_POLICY")
    c.p.merge = False
    c.cycle()
    assert c.writes == ["git/trees", "git/commits", "git/refs", "pulls"]
    assert not (c.run_dir / "manager-request.json").exists()


@pytest.fixture
def documentation(delivery_case):
    c = delivery_case
    path = "docs/guides/web-questions.md"
    c.policy.update(documentation_only=True, low_risk_paths=[path])
    c.path.write_text(json.dumps(c.policy))
    c.changes[0]["path"] = path
    patch = c.patch.replace(b"guide.md", path.encode())
    (c.run_dir / "change.patch").write_bytes(patch)
    c.report["patch_sha256"] = hashlib.sha256(patch).hexdigest()
    return c


@pytest.fixture
def exact_documentation(documentation, monkeypatch):
    c = documentation
    c.protection["allow_deletions"] = dict(enabled=False)
    c.settings = c.protection["required_pull_request_reviews"]
    del c.settings["bypass_pull_request_allowances"]
    c.settings["require_code_owner_reviews"] = False
    empty = dict(totalCount=0, nodes=[], pageInfo=dict(hasNextPage=False))
    c.rule = dict(
        id="exact-rule",
        pattern="main",
        isAdminEnforced=True,
        requiresApprovingReviews=True,
        requiredApprovingReviewCount=1,
        dismissesStaleReviews=True,
        requiresCodeOwnerReviews=False,
        requireLastPushApproval=True,
        allowsForcePushes=False,
        allowsDeletions=False,
        bypassPullRequestAllowances=empty,
        bypassForcePushAllowances=empty.copy(),
    )
    c.graph = dict(
        databaseId=9,
        owner=dict(__typename="User"),
        ref=dict(
            prefix="refs/heads/",
            name="main",
            target=dict(oid=c.old),
            branchProtectionRule=c.rule,
        ),
    )
    c.rows = [c.approval]

    def response(endpoint, payload=None, **kwargs):
        if endpoint == "graphql" and "branchProtectionRule" in payload["query"]:
            assert payload["variables"] == dict(
                owner="owner", name="repo", ref="refs/heads/main"
            )
            return dict(data=dict(repository=c.graph))
        if endpoint.endswith("/reviews?per_page=100"):
            return c.rows
        return c.api(endpoint, payload, **kwargs)

    monkeypatch.setattr(delivery.github, "api", response)
    return c


@pytest.fixture
def solo(exact_documentation):
    c = exact_documentation
    c.policy["solo_rule"] = dict(repository_id=9, base="main", rule_id="exact-rule")
    c.path.write_text(json.dumps(c.policy))
    c.settings.update(
        required_approving_review_count=0, require_last_push_approval=False
    )
    c.review["reviewDecision"] = None
    c.rule.update(requiredApprovingReviewCount=0, requireLastPushApproval=False)
    c.graph["owner"]["__typename"] = "Organization"
    c.rows = []
    return approve_documentation(c)


def approve_documentation(c):
    c.cycle()
    for action in ("prepare", "push", "create"):
        c.approve(action)
        assert c.cycle()["phase"] == "pending"
    assert not any(w.endswith("/merge") for w in c.writes)
    c.approve("merge")
    return c


@pytest.mark.parametrize(
    "change",
    [
        None,
        "owner",
        "repo",
        "base",
        "rule",
        "reviews",
        "last",
        "bypass",
        "force",
        "rest",
        "self",
    ],
)
def test_personal_documentation_requires_exact_review_rule(exact_documentation, change):
    c = approve_documentation(exact_documentation)
    if change == "owner":
        c.graph["owner"]["__typename"] = "Organization"
    if change == "repo":
        c.graph["databaseId"] += 1
    if change == "base":
        c.graph["ref"]["target"]["oid"] = c.head
    if change == "rule":
        c.rule["id"] = "replacement"
    if change == "reviews":
        c.rows.clear()
    if change == "last":
        c.rule["requireLastPushApproval"] = False
    if change == "bypass":
        c.rule["bypassPullRequestAllowances"]["totalCount"] = 1
    if change == "force":
        del c.rule["bypassForcePushAllowances"]
    if change == "rest":
        c.settings["bypass_pull_request_allowances"] = {"users": [1]}
    if change == "self":
        c.approval["user"]["id"] = c.pr["user"]["id"]
    result = c.cycle()
    assert (result["phase"] == "merged") == (change is None)
    assert c.writes.count("pulls/3/merge") == int(change is None)


def test_solo_documentation_one_exact_merge(solo):
    assert solo.cycle()["phase"] == "merged"
    solo.cycle()
    assert solo.writes.count("pulls/3/merge") == 1


@pytest.mark.parametrize(
    "change",
    [
        "approval",
        "rule",
        "pattern",
        "owner",
        "stale",
        "bypass",
        "rest",
        "force",
        "page",
        "count",
        "last_push",
        "review",
        "self",
        "thread",
        "live_body",
        "checks",
        "app",
        "off",
        "mixed",
    ],
)
def test_solo_documentation_fails_closed(solo, change):
    c = solo
    if change == "approval":
        c.policy["approval"] = None
    if change == "rule":
        c.rule["id"] = "changed"
    if change == "pattern":
        c.rule["pattern"] = "*"
    if change == "owner":
        c.graph["databaseId"] = 8
    if change == "stale":
        c.graph["ref"]["target"]["oid"] = c.head
    if change == "bypass":
        c.rule["bypassPullRequestAllowances"]["totalCount"] = 1
    if change == "rest":
        c.settings["bypass_pull_request_allowances"] = {"users": [1]}
    if change == "force":
        c.rule["bypassForcePushAllowances"]["nodes"] = [{"id": "1"}]
    if change == "page":
        c.rule["bypassPullRequestAllowances"]["pageInfo"]["hasNextPage"] = True
    if change == "count":
        c.settings["required_approving_review_count"] = 1
    if change == "last_push":
        c.settings["require_last_push_approval"] = True
    if change == "review":
        c.rows.append(dict(state="CHANGES_REQUESTED"))
    if change == "self":
        c.rows.append(dict(state="APPROVED", user=c.pr["user"]))
    if change == "live_body":
        c.pr["body"] += "\nCloses #99"
    if change == "thread":
        c.review["reviewThreads"]["nodes"] = [dict(isResolved=False)]
    if change == "checks":
        c.check["conclusion"] = "failure"
    if change == "app":
        c.check["app"]["id"] = 8
    if change == "off":
        del c.policy["solo_rule"]
    if change == "mixed":
        c.policy["documentation_only"] = False
    c.path.write_text(json.dumps(c.policy))
    c.cycle()
    assert "pulls/3/merge" not in c.writes
    assert not (c.run_dir / "manager-merge.json").exists()


@pytest.mark.parametrize("managed", [True, False])
def test_lost_creation_response_with_matching_pr(documentation, monkeypatch, managed):
    c = documentation
    c.p.merge = False
    if managed:
        c.cycle()
        for action in ("prepare", "push"):
            c.approve(action)
            c.cycle()
        c.approve("create")
    else:
        monkeypatch.delenv("FACTORY_MANAGER_ID")
        monkeypatch.delenv("FACTORY_MANAGER_POLICY")

    def uncertain(endpoint, payload=None, **kwargs):
        if "pulls?" in endpoint and "pulls" in c.writes:
            return [c.pr]  # Another actor could have opened this matching PR.
        result = c.api(endpoint, payload, **kwargs)
        if endpoint.endswith("/pulls") and payload is not None:
            raise TimeoutError
        return result

    monkeypatch.setattr(delivery.github, "api", uncertain)
    receipt = c.run_dir / "issue-publication.json"
    assert c.cycle()["phase"] == "publication_uncertain"
    assert json.loads(receipt.read_text())["status"] == "pr_uncertain"
    state = c.cycle()
    saved = json.loads(receipt.read_text())
    assert c.writes.count("pulls") == 1
    assert "creation_confirmed" not in saved
    if managed:
        assert state["pr"] is None and state["phase"] == "publication_uncertain"
        assert saved["status"] == "pr_uncertain"
    else:
        assert state["pr"] == 3 and saved["status"] == "submitted"


@pytest.mark.parametrize("tamper", [None, "number", "receipt", "body", "legacy"])
def test_only_factory_created_documentation_prs(documentation, tamper):
    c = documentation
    c.cycle()
    for action in ("prepare", "push", "create"):
        c.approve(action)
        assert c.cycle()["phase"] == "pending"
    c.approve("merge")
    if tamper in ("number", "legacy"):
        file = c.run_dir / "issue-publication.json"
        receipt = json.loads(file.read_text())
        if tamper == "legacy":
            del receipt["creation_confirmed"]
        else:
            receipt["number"] = 12
        file.write_text(json.dumps(receipt))
    if tamper == "receipt":
        (c.run_dir / "manager-create.json").unlink()
    if tamper == "body":
        (c.run_dir / "manager-pr-body.json").write_text(
            json.dumps(dict(body="Different"))
        )
    c.cycle()
    assert c.writes.count("pulls/3/merge") == int(not tamper)


@pytest.mark.parametrize("change", ["new", "code", "mixed"])
def test_documentation_scope(documentation, change):
    c = documentation
    if change == "new":
        file = c.run_dir / "change.patch"
        file.write_bytes(b"new file mode 100644\n" + file.read_bytes())
        c.report["patch_sha256"] = hashlib.sha256(file.read_bytes()).hexdigest()
    else:
        c.policy.update(max_files=2)
        c.policy["low_risk_paths"].append("src/main.js")
        c.changes.append(dict(c.changes[0], path="src/main.js"))
        if change == "code":
            del c.changes[0]
    with pytest.raises(delivery.Hold, match="Documentation policy"):
        gate.scope(gate.Policy.model_validate(c.policy), c.run, c.changes)


def test_unknown_manifest_format_cannot_qualify_for_merge(delivery_case):
    c = delivery_case
    path = "guide.manifest"
    c.policy["low_risk_paths"] = [path]
    c.path.write_text(json.dumps(c.policy))
    c.changes[0]["path"] = path
    patch = c.patch.replace(b"guide.md", path.encode())
    (c.run_dir / "change.patch").write_bytes(patch)
    c.report["patch_sha256"] = hashlib.sha256(patch).hexdigest()
    assert gate.scope(gate.Policy.model_validate(c.policy), c.run, c.changes)[
        "paths"
    ] == [path]
    delivery.save(
        c.db, c.key, "published", candidate=c.plan["candidate"], head=c.head, pr=3
    )
    assert "Markdown" in c.cycle()["reason"]
    assert not c.writes


def monitored(c):
    return _issues(c.db, {"issue_deliveries", "issue_monitor"})["issues"][0]


@pytest.mark.parametrize("merge", [True, False])
def test_managed_manual_monitor(delivery_case, monkeypatch, merge):
    c = delivery_case
    c.p.merge = merge
    if merge:
        monkeypatch.setattr(
            delivery,
            "validate",
            lambda *a, **kw: dict(
                title="Documentation",
                body="This pilot requires human review and manual merging.",
            ),
        )
    c.check["status"] = "in_progress"
    c.review["reviewDecision"] = "REVIEW_REQUIRED"
    c.cycle()
    for action in ("prepare", "push", "create"):
        c.approve(action)
        c.cycle()
    assert monitored(c) == dict(
        number=2,
        pr=3,
        phase="pending",
        ci="pending",
        review="required",
        next_action="manual_merge",
        observed=monitored(c)["observed"],
    )
    writes = list(c.writes)
    c.check.update(status="completed", conclusion="failure")
    c.review["reviewThreads"]["nodes"] = [{"isResolved": False}]
    c.cycle()
    assert monitored(c)["ci"] == "blocked"
    assert monitored(c)["review"] == "unresolved"
    c.check["conclusion"] = "success"
    c.review["reviewThreads"]["nodes"] = []
    c.review["reviewDecision"] = "APPROVED"
    c.cycle()
    assert monitored(c)["ci"] == "passed"
    assert monitored(c)["review"] == "approved"
    assert monitored(c)["next_action"] == "manual_merge"
    assert c.writes == writes
    assert (
        json.loads((c.run_dir / "manager-request.json").read_text())["action"]
        == "create"
    )
    c.db.execute("UPDATE issue_monitor SET ci='secret', review='secret'")
    assert "secret" not in str(monitored(c))
    c.db.execute("UPDATE issue_monitor SET head='other', ci='passed'")
    assert "ci" not in monitored(c)


def test_dirty_delivery_requires_author_attention(delivery_case):
    c = delivery_case
    c.pr.update(mergeable=False, mergeable_state="dirty")
    c.cycle()
    for action in ("prepare", "push", "create"):
        c.approve(action)
        c.cycle()
    assert c.cycle()["phase"] == "held"
    assert monitored(c)["next_action"] == "resolve_conflict"
    assert "pulls/3/merge" not in c.writes


def test_review_pending_can_resume_without_refresh(delivery_case):
    c = delivery_case
    c.review["reviewDecision"] = "REVIEW_REQUIRED"
    c.pr["mergeable_state"] = "blocked"
    c.cycle()
    for action in ("prepare", "push", "create"):
        c.approve(action)
        assert c.cycle()["phase"] == "pending"
    assert c.cycle()["phase"] == "pending"
    assert "pulls/3/merge" not in c.writes
    c.review["reviewDecision"] = "APPROVED"
    assert "next_action" not in monitored(c)
    c.pr["mergeable_state"] = "clean"
    assert c.cycle()["phase"] == "pending"
    assert monitored(c)["next_action"] == "inspect_merge_request"
    c.approve("merge")
    assert c.cycle()["phase"] == "merged"


def test_exact_operator_steps(delivery_case):
    c = delivery_case
    assert c.cycle()["phase"] == "pending" and not c.writes
    for action, expected in [
        ("prepare", ["git/trees", "git/commits"]),
        ("push", ["git/refs"]),
        ("create", ["pulls"]),
        ("merge", ["pulls/3/merge"]),
    ]:
        start = len(c.writes)
        c.approve(action)
        state = c.cycle()
        assert c.writes[start:] == expected
        if action != "merge":
            assert state["phase"] == "pending"
            receipt = json.loads((c.run_dir / "issue-publication.json").read_text())
            assert (
                receipt["status"]
                == {
                    "prepare": "commit_created",
                    "push": "branch_created",
                    "create": "submitted",
                }[action]
            )
        assert c.cycle() == state and c.writes[start:] == expected
    assert state["phase"] == "merged"


@pytest.mark.parametrize(
    "change",
    [
        "missing",
        "scope",
        "lines",
        "identity",
        "expired",
        "too_long",
        "permissions",
        "pause",
        "unverified",
        "duplicate",
    ],
)
def test_no_object_upload(delivery_case, monkeypatch, change):
    c = delivery_case
    c.cycle()
    c.approve("prepare")

    def unavailable(*_):
        raise ValueError("unavailable")

    if change == "missing":
        monkeypatch.delenv("FACTORY_MANAGER_POLICY")
    if change == "scope":
        c.policy["low_risk_paths"] = ["*"]
    if change == "lines":
        c.policy["max_lines"] = 1
    if change == "identity":
        c.policy["approval"]["request"]["issue_id"] += 1
    if change == "expired":
        c.policy["approval"]["expires_at"] = 1
    if change == "too_long":
        c.policy["approval"]["expires_at"] += 901
    if change == "permissions":
        c.path.chmod(0o644)
    if change == "pause":
        monkeypatch.setattr(gate, "check_active", unavailable)
    if change == "unverified":
        monkeypatch.setattr(gate.drafts, "verified", unavailable)
    if change == "duplicate":
        (c.run_dir / "manager-prepare.json").touch()
    c.path.write_text(json.dumps(c.policy))
    c.cycle()
    assert not c.writes


@pytest.mark.parametrize(
    "change",
    [
        "author",
        "stale",
        "unresolved",
        "bypass",
        "app",
        "auto",
        "missing",
        "base",
        "revision",
    ],
)
def test_merge_rechecks_evidence(delivery_case, change):
    c = delivery_case
    delivery.save(
        c.db, c.key, "published", candidate=c.plan["candidate"], head=c.head, pr=3
    )
    c.cycle()
    c.approve("merge")
    if change == "author":
        c.approval["user"]["id"] = c.pr["user"]["id"]
    if change == "stale":
        c.approval["commit_id"] = c.old
    if change == "unresolved":
        c.review["reviewThreads"]["nodes"] = [dict(isResolved=False)]
    if change == "bypass":
        c.protection["required_pull_request_reviews"][
            "bypass_pull_request_allowances"
        ] = {"users": [1]}
    if change == "app":
        c.check["app"]["id"] = c.protection["required_status_checks"]["checks"][0][
            "app_id"
        ] = 8
    if change == "auto":
        c.pr["auto_merge"] = {}
    if change == "missing":
        del c.protection["required_pull_request_reviews"]
    if change == "base":
        c.pr["base"]["sha"] = c.head
    if change == "revision":
        c.policy["approval"]["request"]["head"] = c.old
        c.path.write_text(json.dumps(c.policy))
    c.cycle()
    assert not c.writes


def test_update_pins_both_heads_and_consumes_once(delivery_case):
    c = delivery_case
    claim = dict(c.cycle(), head=c.head, pr=3)
    evidence = dict(
        expected="f" * 40,
        previous=c.head,
        base="1" * 40,
        tree="2" * 40,
        candidate="3" * 64,
        verification=dict(status="passed", exit_code=0),
        review=dict(verdict="passed", findings=[]),
        manifest_sha256=c.report["manifest_sha256"],
        patch_sha256=c.report["patch_sha256"],
    )

    def update():
        gate.authorize(
            c.repo,
            c.p,
            claim,
            c.run,
            c.plan,
            c.changes,
            "update",
            refresh=evidence,
            protection=c.protection,
            head=evidence["expected"],
        )

    with pytest.raises(delivery.Pending):
        update()
    c.approve("update")
    evidence["expected"] = c.old
    with pytest.raises(delivery.Pending):
        update()
    evidence["expected"] = "f" * 40
    update()
    with pytest.raises(FileExistsError):
        update()
    assert not c.writes
