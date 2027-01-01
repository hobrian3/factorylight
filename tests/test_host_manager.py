"""Installed CLI and SQLite boundaries. Fake only the GitHub transport."""

import json
import multiprocessing
import time

import pytest
from test_downstream import HEAD, PIN, VARIABLE
from test_host_policy import HostRemote
from typer.testing import CliRunner

from software_factory import (
    host_github,
    host_pr,
    manager,
    manager_control,
    manager_service,
)
from software_factory import host_registry as store

PATH = "src/shipping.py"


def cli(*args, ok=True):
    result = CliRunner().invoke(manager.app, list(args))
    assert (result.exit_code == 0) == ok, (result.output, result.exception)
    return result.stdout


@pytest.fixture
def fleet(tmp_path, monkeypatch):
    monkeypatch.setenv("XDG_STATE_HOME", str(tmp_path / "state"))
    servers = {}

    def connect(c, *, write=False):
        server = servers[c.repository_id]
        assert c.repo == server.context.repo
        if write:
            server.on_write()
        api = server.runner()

        def request(endpoint, payload=None, *, method="POST"):
            assert write or method != "PUT"
            api.calls += 1
            return server(endpoint, payload, method=method)

        api.request = request
        api.list_page = server.listing
        return api

    monkeypatch.setattr(host_github, "Client", connect)

    def register(rid=73):
        remote = HostRemote(path=PATH, repo_id=rid)
        remote.pr["user"]["login"] = "developer"
        remote.on_write = lambda: None
        remote.listing = lambda page, etag: ([{"number": 1}], '"one"')
        servers[rid] = remote
        key = tmp_path / f"{rid}.pem"
        key.write_text("synthetic" + str(rid))
        key.chmod(0o600)
        remote.target = remote.context.repo
        cli(
            "register-pr",
            remote.target,
            "--repository-id",
            str(rid),
            "--base",
            "main",
            "--app-id",
            str(102 + rid - 73),
            "--installation-id",
            "101",
            "--app-slug",
            "pilot-bot",
            "--controller",
            "pilot",
            "--pin",
            PIN,
            "--key",
            str(key),
        )
        if rid != 73:
            # Each synthetic caller uses a separate pinned App and installation.
            import hashlib

            from test_downstream import BASE

            from software_factory.downstream_onboard import POLICY

            remote.context.app_id = 102 + rid - 73
            raw = remote.protected[POLICY].replace(
                b"app_id = 102", f"app_id = {remote.context.app_id}".encode()
            )
            remote.protected[POLICY] = raw
            remote.bind(BASE)
            for path, data in remote.routes.items():
                if path.startswith("git/trees/"):
                    for entry in data["tree"]:
                        if entry["path"] == POLICY:
                            entry["sha"] = hashlib.sha1(
                                b"blob %d\0" % len(raw) + raw, usedforsecurity=False
                            ).hexdigest()
        return remote

    return register


def poll(remote):
    with manager.registry() as db:
        host_pr.cycle(db, store.get(db, remote.target))


def arm(remote):
    report = json.loads(cli("report-pr", remote.target))
    grant = report["commissioning"]
    assert report["paused"] and grant["write_permission"] == "unverified"
    cli(
        "authorize",
        remote.target,
        "--controls",
        grant["controls"],
        "--source",
        "ordinary",
        "--action",
        "merge",
        "--path",
        PATH,
        "--files",
        "1",
        "--lines",
        "2",
        "--hours",
        "1",
    )
    cli("resume", "--target", remote.target)
    cli("resume")


def review(owner="all"):
    return json.loads(cli("review", "--owner", owner, "--json"))


def test_two_targets_same_number_and_restart(fleet, capsys):
    a, b = fleet(), fleet(74)
    b.review.update(reviewDecision="REVIEW_REQUIRED")
    b.routes["branches/main/protection"]["required_pull_request_reviews"][
        "required_approving_review_count"
    ] = 1
    arm(a)
    cli("report-pr", b.target)
    assert not a.writes and not b.writes
    assert {i["target"]: i["code"] for i in review()} == {
        a.target: "would_merge",
        b.target: "reviewer",
    }
    cli("resume", "--target", b.target)
    poll(b)
    poll(a)
    poll(b)
    poll(a)
    assert not capsys.readouterr().err
    assert len(review("reviewer")) == 1
    assert a.merges == [1] and len(a.writes) == 1 and not b.writes
    with manager.registry() as db:
        receipt = json.loads(
            db.execute("SELECT receipt FROM pr_attempts").fetchone()[0]
        )
        assert receipt["head"] == HEAD and receipt["attempt"] == 2 and receipt["grant"]
        assert manager_control.usage(db)["total"] == 0
    b.pr.update(state="closed")
    poll(b)
    assert not review("reviewer")


@pytest.mark.parametrize(
    "change",
    [
        "pause",
        "revoke",
        "mode",
        "head",
        "review",
        "hold",
        "base",
        "grant",
        "expired",
        "pause_resume",
    ],
)
def test_final_drift(fleet, change):
    remote = fleet()
    arm(remote)

    def drift():
        if change.startswith("pause"):
            cli("pause", "--target", remote.target)
            if change == "pause_resume":
                cli("resume", "--target", remote.target)
        elif change == "revoke":
            cli("revoke", remote.target)
        elif change == "mode":
            remote.routes[VARIABLE]["value"] = "report"
        elif change == "head":
            remote.pr["head"]["sha"] = "a" * 40
        elif change == "base":
            remote.routes[remote.branch]["commit"]["sha"] = "c" * 40
        elif change == "review":
            remote.review.update(reviewDecision="CHANGES_REQUESTED")
        elif change == "hold":
            remote.pr["labels"] = [dict(name="hold")]
        else:
            with manager.registry() as db, db:
                if change == "expired":
                    db.execute(
                        "UPDATE pr_targets SET authorized=json_set(authorized,'$.expires',1)"
                    )
                else:
                    db.execute("UPDATE pr_targets SET generation=generation+1")

    remote.on_write = drift
    poll(remote)
    assert not remote.writes


def test_pending_fence_and_recovery_throttle(fleet, monkeypatch):
    remote = fleet()
    arm(remote)
    remote.loss = "before"
    poll(remote)
    cli("poll-now", remote.target, ok=False)
    original = host_pr._client

    def throttled(*args, **kwargs):
        client = original(*args, **kwargs)

        def limited(*args, **kwargs):
            raise host_github.Error("throttled", 600)

        client.get = limited
        return client

    monkeypatch.setattr(host_pr, "_client", throttled)
    poll(remote)
    with manager.registry() as db:
        row = store.get(db, remote.target)
        assert row["due"] >= row["finished"] + 600 and store.pending(db, row)
    assert len(remote.writes) == 1


def test_busy_recovery_never_authenticates(fleet, monkeypatch):
    remote = fleet()
    arm(remote)
    remote.loss = "before"
    poll(remote)
    with manager.registry() as db:
        row = store.get(db, remote.target)
        with host_pr._lease(row):
            monkeypatch.setattr(
                host_github,
                "Client",
                lambda *a, **kw: pytest.fail("credential used before lease"),
            )
            poll(remote)
        assert store.pending(db, row) and store.get(db, remote.target)["requests"] == 0
    assert len(remote.writes) == 1


def test_recovery_cycle_accounts_for_read_requests(fleet):
    remote = fleet()
    arm(remote)
    remote.loss = "before"
    poll(remote)
    remote.pr.update(state="closed", merged_at=None)
    poll(remote)
    with manager.registry() as db:
        row = store.get(db, remote.target)
        assert row["result"] == "reconciled" and row["requests"] > 0
    assert len(remote.writes) == 1


@pytest.mark.parametrize("loss", ["before", "after", "cancel"])
def test_restart_pending_never_retries(fleet, loss):
    remote = fleet()
    arm(remote)
    remote.loss = loss
    if loss == "cancel":
        with pytest.raises(KeyboardInterrupt):
            poll(remote)
    else:
        poll(remote)
    cli("pause")
    cli("revoke", remote.target)
    cli("reconcile", remote.target, ok=loss != "before")
    with manager.registry() as db:
        row = store.get(db, remote.target)
        assert bool(store.pending(db, row)) == (loss == "before")
        assert db.execute("SELECT count(*) FROM pr_attempts").fetchone()[0] == 1
    if loss == "before":
        cli("pause", "--target", remote.target)
        cli("remove", remote.target, ok=False)
        remote.pr.update(state="closed", merged_at=None)
        assert "closed_unmerged" in cli("reconcile", remote.target)
    assert len(remote.writes) == 1


@pytest.mark.parametrize("stage", ["commission", "assessment", "writer"])
def test_trust_changes_during_assessment(fleet, monkeypatch, stage):
    remote = fleet()
    if stage != "commission":
        arm(remote)
    real = host_pr.host_policy.authority
    calls = 0

    def drift(api, proof):
        nonlocal calls
        calls += 1
        result = real(api, proof)
        if calls == (3 if stage == "writer" else 2):
            proof["controls"] = "f" * 64
        return result

    monkeypatch.setattr(host_pr.host_policy, "authority", drift)
    if stage == "commission":
        cli("report-pr", remote.target, ok=False)
    else:
        poll(remote)
        poll(remote)
    with manager.registry() as db:
        row = store.get(db, remote.target)
        assert not row["commissioned"] and not row["authorized"]
    assert not remote.writes


@pytest.mark.parametrize("stage", ["installation", "secondary", "missing"])
def test_restored_scope_still_requires_commissioning(fleet, monkeypatch, stage):
    remote = fleet()
    arm(remote)
    with monkeypatch.context() as patch:
        if stage == "installation":

            def reject(*args, **kwargs):
                raise host_github.InvalidIdentity("installation expanded")

            patch.setattr(host_github, "Client", reject)
        else:
            from software_factory import downstream_checks

            real = downstream_checks.branch_controls

            def change(*args, **kwargs):
                if stage == "missing":
                    raise KeyError("required_status_checks")
                protection, bindings, count, rule = real(*args, **kwargs)
                return dict(protection, changed=True), bindings, count, rule

            patch.setattr(downstream_checks, "branch_controls", change)
        poll(remote)
    poll(remote)
    with manager.registry() as db:
        assert not store.get(db, remote.target)["authorized"]
    assert not remote.writes


def test_identity_drift_requires_new_commissioning(fleet):
    remote = fleet()
    arm(remote)
    repo = remote.routes[""]
    repo["archived"] = True
    poll(remote)
    repo["archived"] = False
    poll(remote)
    with manager.registry() as db:
        assert store.get(db, remote.target)["authorized"] is None
        assert (
            db.execute(
                "SELECT count(*) FROM pr_history WHERE event='recommission'"
            ).fetchone()[0]
            == 1
        )
    assert not remote.writes


def test_peer_invalidated_and_no_old_proof(fleet):
    a = fleet()
    other = HostRemote(n=2, path=PATH)
    other.pr["user"]["login"] = "developer"
    a.peers[2] = other
    a.listing = lambda page, etag: ([{"number": 1}, {"number": 2}], None)
    arm(a)
    poll(a)
    assert a.merges == [2]
    assert next(i for i in review() if i["pr"] == 1)["stale"]
    poll(a)
    assert len(a.writes) == 1


def test_failed_and_pending_checks_change_owner(fleet):
    a = fleet()
    arm(a)
    runs = a.routes[f"commits/{HEAD}/check-runs?filter=all"]["check_runs"]
    runs[0].update(status="queued", conclusion=None)
    poll(a)
    assert not review("reviewer") and not review("author") and not review("operator")
    runs[0].update(status="completed", conclusion="failure")
    poll(a)
    assert review("author")[0]["pr"] == 1 and not a.writes
    assert runs[0]["name"] in review("author")[0]["next"]
    runs[0]["conclusion"] = "success"
    poll(a)
    assert a.merges == [1] and not review("author")


def test_activity_schedule_and_coalesced_request(fleet):
    a = fleet()
    cli(
        "schedule",
        "--issues",
        "600",
        "--open-pr",
        "300",
        "--pending-ci",
        "90",
        "--idle",
        "1800",
    )
    cli("poll-now", a.target, ok=False)
    cli("resume", "--target", a.target)
    cli("poll-now", a.target, ok=False)
    cli("resume")

    def delay():
        poll(a)
        with manager.registry() as db:
            r = store.get(db, a.target)
            assert not r["failures"]
            return r["due"] - r["finished"]

    assert 300 <= delay() <= 330
    runs = a.routes[f"commits/{HEAD}/check-runs?filter=all"]["check_runs"]
    runs[0].update(status="queued", conclusion=None)
    assert 90 <= delay() <= 99 and not review("reviewer")
    for _ in range(2):
        cli("poll-now", a.target)
    with manager.registry() as db:
        row = store.get(db, a.target)
        assert row["due"] == 0 and row["scans"] == 2 and not row["authorized"]
        with manager_service.lock(
            manager_service.location("poll:" + row["registration"]).with_suffix(".lock")
        ):
            cli("poll-now", a.target, ok=False)
    a.pr["state"] = "closed"
    assert 1800 <= delay() <= 1980
    cli("configure", "--jobs", "1", "--daily-calls", "0", "--interval", "50")
    assert 50 <= delay() <= 55 and not a.writes


def test_throttle_isolated_and_prior_review_survives(fleet):
    a, b = fleet(), fleet(74)
    arm(a)
    b.review.update(reviewDecision="REVIEW_REQUIRED")
    cli("resume", "--target", b.target)
    poll(b)

    def throttle(*args):
        raise host_github.Error("synthetic", 120)

    b.listing = throttle
    poll(b)
    cli("poll-now", b.target, ok=False)
    poll(a)
    assert review("reviewer")[0]["stale"] and not review("operator")
    assert a.merges == [1] and not b.writes
    with manager.registry() as db:
        assert store.get(db, b.target)["due"] > time.time() + 110


def test_full_pages_rotate_without_inferred_closures(fleet):
    a = fleet()
    pages = []

    def listing(page, etag):
        pages.append(page)
        return (
            [{"number": n} for n in range(1, 101)] if page == 1 else [{"number": 101}]
        ), None

    a.listing = listing
    with manager.registry() as db:
        selected = [
            host_pr._discover(
                db,
                store.get(db, a.target),
                type("API", (), {"list_page": staticmethod(listing)})(),
            )
            for _ in range(102)
        ]
        assert selected == [*range(1, 102), 1] and pages == [1, 2] * 51
        assert db.execute("SELECT count(*) FROM pr_queue").fetchone()[0] == 101


def test_process_lease_and_unregistered_target(fleet):
    a = fleet()
    arm(a)
    ctx = multiprocessing.get_context("fork")
    ready, release = ctx.Event(), ctx.Event()

    def competitor():
        with manager.registry() as db, host_pr._lease(store.get(db, a.target)):
            ready.set()
            assert release.wait(15)

    proc = ctx.Process(target=competitor)
    proc.start()
    try:
        assert ready.wait(10)
        poll(a)
        assert not a.writes
        cli("report-pr", a.target, ok=False)
        for unknown in ("unregistered/project", a.target.swapcase()):
            for args in [
                ("report-pr", unknown),
                ("reconcile", unknown),
                ("review", "--target", unknown),
            ]:
                result = CliRunner().invoke(manager.app, args)
                assert result.exit_code == 2 and "registration" in result.output
    finally:
        release.set()
        proc.join(10)
    assert proc.exitcode == 0
    poll(a)
    assert a.merges == [1]


def test_report_serialized_with_scheduler(fleet):
    remote = fleet()
    with manager.registry() as db:
        registration = store.get(db, remote.target)["registration"]
        with manager_service.lock(
            manager_service.location("poll:" + registration).with_suffix(".lock")
        ):
            cli("report-pr", remote.target, ok=False)
            assert not store.get(db, remote.target)["commissioned"]
    cli("report-pr", remote.target)
    assert not remote.writes


def test_schedule_is_separate_from_issue_slots(fleet, monkeypatch):
    a, b = fleet(), fleet(74)
    for remote in (a, b):
        cli("resume", "--target", remote.target)
    cli("resume")
    children = {}
    monkeypatch.setattr(
        manager_service.subprocess, "Popen", lambda *args, **kwargs: object()
    )
    with manager.registry() as db:
        manager_service.pr_tick(db, children)
        assert len(children) == 2
        assert not manager_service.reserve(db, time.time())
        assert not manager_control.usage(db)["total"]
