"""Synthetic managed host. No Git writes, credentials or candidate execution."""

import hashlib
import json
from contextlib import contextmanager
from types import SimpleNamespace

import pytest
import test_manager_delivery
from test_manager_delivery import delivery_case as delivery_case

import software_factory
from software_factory import host_github
from software_factory import issue_delivery as delivery
from software_factory import manager_delivery as gate
from software_factory.issue_delivery import validate


@pytest.fixture(autouse=True)
def no_checkout(monkeypatch):
    monkeypatch.setattr(test_manager_delivery, "git", lambda *a, **kw: None)
    monkeypatch.setattr(delivery, "external", lambda *a: None)


@pytest.fixture
def linked(delivery_case, monkeypatch):
    c = delivery_case
    monkeypatch.setenv("FACTORY_MANAGER_ID", "github.com:9")
    c.p.approvals = {"8": "revision"}
    c.p.scope = lambda issue: (["src/view.py"], [], [])
    c.policy["low_risk_paths"] = ["src/view.py"]
    c.path.write_text(json.dumps(c.policy))
    c.changes[0]["path"] = "src/view.py"
    patch = c.patch.replace(b"guide.md", b"src/view.py")
    (c.run_dir / "change.patch").write_bytes(patch)
    c.report["patch_sha256"] = hashlib.sha256(patch).hexdigest()
    c.permitted = set()
    c.calls = []
    c.landings = []

    from contextlib import nullcontext

    def permit(target, action, paths, lines, *, base, binding, issue_guard):
        assert issue_guard is None
        assert bool(binding) == (action in ("update", "merge"))
        assert base
        assert (target, paths, lines) == (c.p.target, ["src/view.py"], 2)
        if action not in c.permitted:
            raise ValueError("Expired or revoked")
        return "grant-" + action

    @contextmanager
    def operation(action):
        assert action in c.permitted
        c.calls.append(action)
        yield

    def merge(*args):
        c.landings.append(args)
        return "f" * 40

    c.host = SimpleNamespace(
        enrolled=lambda target: target == c.p.target,
        permit=permit,
        delivery=lambda target: nullcontext(True),
        managed_ready=lambda *args: True,
        update_allowed=lambda *args: True,
        check_push=lambda target: True,
        operation=operation,
        managed_merge=merge,
    )
    monkeypatch.setattr(software_factory, "host_pr", c.host, raising=False)
    return c


@pytest.mark.parametrize("mint", [True, False])
def test_app_push_proof_for_validation_and_publication(linked, monkeypatch, mint):
    c = linked
    c.p.execute = True
    c.p.issue_plans = {}
    c.permitted = {"prepare"}
    c.host.check_push = lambda target: mint
    monkeypatch.setattr(delivery.updates, "offline", lambda: False)
    monkeypatch.setattr(delivery.issue_intake, "metadata", lambda *args: (9, "main"))
    monkeypatch.setattr(
        delivery.issue_intake, "approval", lambda *args: ("revision", None)
    )

    def api(endpoint, *args, **kwargs):
        if endpoint.endswith("/issues/2"):
            return dict(
                id=8,
                number=2,
                title="sample",
                labels=[dict(name="factory")],
                state="open",
            )
        result = c.api(endpoint, *args, **kwargs)
        if endpoint == "repos/owner/repo":
            result["permissions"]["push"] = not mint
        return result

    monkeypatch.setattr(delivery.github, "api", api)
    args = (c.repo, c.path, c.tmp_path, c.p, delivery.status(c.db, c.key))
    if mint:
        assert validate(*args, writing=True)["title"] == "sample"
    else:
        with pytest.raises(delivery.Hold, match="write permission"):
            validate(*args, writing=True)
    c.cycle()
    assert c.writes == (["git/trees", "git/commits"] if mint else [])


def test_unlinked_single_use_still_requires_each_approval(delivery_case, monkeypatch):
    c = delivery_case
    from software_factory import host_pr

    monkeypatch.setattr(host_pr, "enrolled", lambda target: False)
    for action in ("prepare", "push", "create", "merge"):
        assert c.cycle()["phase"] == "pending"
        c.approve(action)
    assert c.cycle()["phase"] == "merged"
    assert c.writes == [
        "git/trees",
        "git/commits",
        "git/refs",
        "pulls",
        "pulls/3/merge",
    ]


def test_enrolled_git_fetch_never_uses_gh(linked, monkeypatch):
    c = linked
    monkeypatch.setattr(
        delivery.subprocess, "run", lambda *a, **kw: pytest.fail("gh fallback")
    )
    args = (c.repo, c.p, "fetch", "--no-tags", "refs/heads/main")
    c.host.remote_git = lambda *actual: actual
    assert delivery.remote_git(*args) == args
    with pytest.raises(delivery.Hold):
        delivery.remote_git(c.repo, c.p, "push", "unused", "unused")
    monkeypatch.delenv("FACTORY_MANAGER_ID")
    with pytest.raises(delivery.Hold):
        delivery.remote_git(*args)


def test_refresh_fetch_binds_only_the_published_branch(linked, monkeypatch):
    from software_factory import issue_refresh

    c = linked
    c.p.maintenance_sha256 = None
    c.p.allowed_paths = ["src/view.py"]
    monkeypatch.setattr(issue_refresh, "portable", lambda *a, **kw: ({}, {}))
    monkeypatch.setattr(delivery.Task, "load", lambda path: c.p)
    monkeypatch.setattr(
        issue_refresh, "reconstruct", lambda *a: ({}, c.repo, {}, b"patch")
    )
    monkeypatch.setattr(issue_refresh.workspace, "git", lambda *a: b"patch")

    def fetch(root, p, action, option, ref):
        assert host_github._REFRESH.get() == (
            p.target,
            "refs/heads/" + c.plan["branch"],
        )
        assert (
            action == "fetch"
            and option == "--no-tags"
            and ref == host_github._REFRESH.get()[1]
        )
        raise delivery.Hold("Stop after validated fetch")

    c.host.remote_git = fetch
    with pytest.raises(delivery.Hold, match="Stop after validated fetch"):
        with issue_refresh.evaluate(c.repo, c.p, {}, c.run, c.old, c.plan, None):
            pytest.fail("Unexpected refresh")
    assert host_github._REFRESH.get() is None


def test_each_write_is_independent(linked):
    c = linked
    for action, writes in (
        ("prepare", []),
        ("push", ["git/trees", "git/commits"]),
        ("create", ["git/trees", "git/commits", "git/refs"]),
        ("merge", ["git/trees", "git/commits", "git/refs", "pulls"]),
    ):
        status = c.cycle()
        assert status["phase"] == "pending" and action in status["reason"]
        assert c.writes == writes and not c.landings
        c.permitted = {action}
    assert c.cycle()["merged"] == "f" * 40
    assert c.calls == ["prepare", "prepare", "push", "create"]
    assert c.landings == [(c.p.target, 3, c.head, c.old, c.plan["branch"], c.tree)]
    assert "pulls/3/merge" not in c.writes
    for action in ("prepare", "push", "create", "merge"):
        receipt = json.loads((c.run_dir / f"manager-{action}.json").read_text())
        assert receipt["grant_id"] == "grant-" + action
        assert receipt["request"]["issue_id"] == 8


@pytest.mark.parametrize("failure", ["pin", "new", "scope", "revoke", "single-use"])
def test_no_authority_fallback(linked, failure):
    c = linked
    c.permitted = {"prepare", "push", "create", "merge"}
    if failure == "pin":
        c.p.approvals.clear()
    elif failure == "scope":
        c.p.scope = lambda issue: (["src/other.py"], [], [])
    elif failure == "new":
        file = c.run_dir / "change.patch"
        file.write_bytes(b"new file mode 100644\n" + file.read_bytes())
        c.report["patch_sha256"] = hashlib.sha256(file.read_bytes()).hexdigest()
    elif failure == "revoke":

        def revoke(endpoint, *args, **kwargs):
            if endpoint.endswith("/git/trees"):
                c.permitted.clear()
            return c.api(endpoint, *args, **kwargs)

        c.monkeypatch.setattr(delivery.github, "api", revoke)
    else:
        c.permitted.clear()
        c.cycle()
        c.approve("prepare")
    c.cycle()
    assert c.writes == (["git/trees"] if failure == "revoke" else [])
    assert not c.landings


@pytest.mark.parametrize("error", [ValueError, host_github.Error])
def test_failed_merge_never_uses_second_writer(linked, error):
    c = linked
    c.permitted = {"prepare", "push", "create", "merge"}

    def uncertain(*args):
        c.landings.append(args)
        raise error("unknown")

    c.host.managed_merge = uncertain
    assert c.cycle()["phase"] == "merge_uncertain"
    c.cycle()
    assert len(c.landings) == 1 and "pulls/3/merge" not in c.writes


@pytest.mark.parametrize("option", ["refresh_stale", "revalidate_stale"])
def test_linked_base_read_outage(linked, monkeypatch, option):
    c = linked
    c.permitted = {"prepare", "push", "create"}
    assert c.cycle()["phase"] == "pending"
    c.permitted.add("merge")
    setattr(c.p, option, True)

    def outage(*args):
        raise host_github.Error("GitHub request failed")

    monkeypatch.setattr(delivery, "head", outage)
    assert c.cycle()["phase"] == "pending"
    assert not c.landings
    monkeypatch.setattr(delivery, "head", lambda p: c.old)
    assert c.cycle()["phase"] == "merged"
    assert len(c.landings) == 1


@pytest.mark.parametrize("read", ["commit", "pr", "latest"])
def test_linked_read_outage_after_publication(linked, monkeypatch, read):
    c = linked
    c.permitted = {"prepare", "push", "create", "merge"}
    route = f"git/commits/{c.head}" if read == "commit" else "pulls/3"
    remaining = 2 if read == "latest" else 1

    def unavailable(endpoint, *args, **kwargs):
        nonlocal remaining
        if "pulls" in c.writes and endpoint.endswith("/" + route):
            remaining -= 1
            if not remaining:
                raise host_github.Error("GitHub request failed")
        return c.api(endpoint, *args, **kwargs)

    monkeypatch.setattr(delivery.github, "api", unavailable)
    state = c.cycle()
    assert state["phase"] == "pending" and state["pr"] == 3
    assert not c.landings
    assert c.cycle()["phase"] == "merged"
    assert c.writes == ["git/trees", "git/commits", "git/refs", "pulls"]
    assert len(c.landings) == 1


@pytest.mark.parametrize(
    "phase", ["held", "merge_uncertain", "merged", "refresh_uncertain"]
)
def test_read_outage_does_not_reopen_concurrent_decision(linked, monkeypatch, phase):
    c = linked
    c.permitted = {"prepare", "push", "create", "merge"}

    def unavailable(endpoint, *args, **kwargs):
        if endpoint.endswith("/pulls/3"):
            delivery.save(c.db, c.key, phase, "Concurrent decision")
            raise host_github.Error("GitHub request failed")
        return c.api(endpoint, *args, **kwargs)

    monkeypatch.setattr(delivery.github, "api", unavailable)
    state = c.cycle()
    assert state["phase"] == phase and state["reason"] == "Concurrent decision"
    assert not c.landings


def test_linked_access_denied_requires_attention(linked, monkeypatch):
    c = linked
    c.permitted = {"prepare", "push", "create", "merge"}

    def denied(endpoint, *args, **kwargs):
        if endpoint.endswith("/pulls/3"):
            raise host_github.AccessDenied("GitHub access denied")
        return c.api(endpoint, *args, **kwargs)

    monkeypatch.setattr(delivery.github, "api", denied)
    assert c.cycle()["phase"] == "held"
    assert not c.landings


def test_invalid_linked_identity_still_holds(linked, monkeypatch):
    c = linked
    c.permitted = {"prepare", "push", "create", "merge"}

    def invalid(endpoint, *args, **kwargs):
        if endpoint.endswith("/pulls/3"):
            raise host_github.InvalidIdentity("Invalid scope")
        return c.api(endpoint, *args, **kwargs)

    monkeypatch.setattr(delivery.github, "api", invalid)
    assert c.cycle()["phase"] == "held"
    assert not c.landings


def test_second_merge_check_can_wait_without_consuming_receipt(linked):
    c = linked
    c.permitted = {"prepare", "push", "create", "merge"}
    permit = c.host.permit
    checks = 0

    def unavailable(target, action, *args, **kwargs):
        nonlocal checks
        if action == "merge":
            checks += 1
            if checks == 2:
                raise ValueError("Permission unavailable")
        return permit(target, action, *args, **kwargs)

    c.host.permit = unavailable
    assert c.cycle()["phase"] == "pending"
    assert not c.landings
    assert not (c.run_dir / "manager-merge.json").exists()
    assert c.cycle()["phase"] == "merged"
    assert checks == 4 and len(c.landings) == 1


def test_second_merge_check_cannot_release_concurrent_receipt(linked):
    c = linked
    c.permitted = {"prepare", "push", "create", "merge"}
    permit = c.host.permit
    receipt = c.run_dir / "manager-merge.json"
    checks = 0

    def concurrent(target, action, *args, **kwargs):
        nonlocal checks
        if action == "merge":
            checks += 1
            if checks == 2:
                with receipt.open("x") as stream:
                    stream.write("concurrent reservation")
                delivery.save(c.db, c.key, "merge_uncertain")
                raise ValueError("Permission unavailable")
        return permit(target, action, *args, **kwargs)

    c.host.permit = concurrent
    assert c.cycle()["phase"] == "merge_uncertain"
    assert c.cycle()["phase"] == "merge_uncertain"
    assert receipt.read_text() == "concurrent reservation"
    assert not c.landings


def test_existing_merge_reservation_is_never_reused(linked):
    c = linked
    c.permitted = {"prepare", "push", "create"}
    assert c.cycle()["phase"] == "pending"
    receipt = c.run_dir / "manager-merge.json"
    receipt.write_text("reserved before restart")
    c.permitted.add("merge")
    assert c.cycle()["phase"] == "held"
    assert receipt.read_text() == "reserved before restart"
    assert not c.landings


def test_creation_evidence_required(linked):
    c = linked
    c.permitted = {"prepare", "push", "create"}
    assert c.cycle()["phase"] == "pending"
    c.pr["body"] += "\nChanged"
    c.permitted.add("merge")
    assert c.cycle()["phase"] == "held"
    assert not c.landings


def test_separate_update_grant_and_transport(linked):
    c = linked
    c.permitted = {"prepare", "push", "create"}
    claim = c.cycle()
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
        return gate.authorize(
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
            body=c.pr["body"],
        )

    with pytest.raises(delivery.Pending):
        update()
    c.permitted = {"update"}
    standing = update()
    pushes = []
    c.host.remote_git = lambda *args: pushes.append(args)
    ref = "refs/heads/" + c.plan["branch"]
    args = (
        c.repo,
        c.p,
        "push",
        f"--force-with-lease={ref}:{c.head}",
        f"{evidence['expected']}:{ref}",
    )
    delivery.remote_git(*args, standing=standing)
    assert c.calls[-1] == "update" and pushes == [args]
    with pytest.raises(FileExistsError):
        update()
