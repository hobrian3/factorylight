"""Exercise the installed controller down to its HTTP boundary."""

import json

import pytest
from test_downstream import BASE, HEAD, LANDED, PIN
from test_gh_reports import remote
from test_host_manager import cli, poll

from software_factory import host_github, manager
from software_factory import host_registry as store


@pytest.mark.parametrize(
    "case",
    [
        "merge",
        "lost",
        "advance",
        "diverge",
        "other_actor",
        "external_advance",
        "revoke",
        "pause",
        "wrong_head",
        "wrong_pr",
        "expire",
        "report",
        "default",
        "pending",
    ],
)
def test_one_approval(tmp_path, monkeypatch, case):
    monkeypatch.setenv("XDG_STATE_HOME", str(tmp_path / "state"))
    r = remote(73, mode="report" if case == "report" else "merge")
    r.merger = dict(login="reader", id=18 if case == "other_actor" else 17, type="User")
    if case == "lost":
        r.loss = "after"

    def send(self, token, method, path, payload=None, **kw):
        assert token == "synthetic"
        if path == "user":
            return dict(login="reader", id=17), None
        if "/pulls?state=open" in path:
            return [{"number": 1}], None
        return r(path, payload, method=method), None

    monkeypatch.setattr(host_github, "_gh_token", lambda: "synthetic")
    monkeypatch.setattr(host_github.Client, "_send", send)
    cli(
        "register-pr",
        r.target,
        "--repository-id",
        "73",
        "--base",
        "main",
        "--controller",
        "pilot",
        "--pin",
        PIN,
        "--gh-login",
        "reader",
        "--gh-user-id",
        "17",
        *(["--gh-merge"] if case != "default" else []),
    )
    if case == "default":
        cli("report-pr", r.target, ok=False)
        assert not r.writes
        return
    report = json.loads(cli("report-pr", r.target))["commissioning"]
    assert not r.writes
    cmd = (
        "approve-pr",
        r.target,
        "--controls",
        report["controls"],
        "--base",
        BASE,
        "--head",
        "e" * 40 if case == "wrong_head" else HEAD,
        "--pr",
        "2" if case == "wrong_pr" else "1",
    )
    cli(*cmd, ok=case not in ("report", "wrong_head", "wrong_pr"))
    cli(*cmd, ok=False)
    cli("resume")
    if case != "pause":
        cli("resume", "--target", r.target)
    if case == "revoke":
        cli("revoke", r.target)
    if case == "expire":
        now = store.time.time()
        monkeypatch.setattr(store.time, "time", lambda: now + 901)
    if case == "pending":
        r.pr["mergeable_state"] = "unstable"
        poll(r)
        assert not r.writes
        r.pr["mergeable_state"] = "clean"
    if case == "external_advance":
        r.merger = dict(login="other", id=18, type="User")
    if case in ("advance", "diverge", "external_advance"):
        r.loss = "cancel"
        with pytest.raises(KeyboardInterrupt):
            poll(r)
        tip = "f" * 40
        r.routes[r.branch]["commit"]["sha"] = tip
        r.routes[f"compare/{LANDED}...{tip}"] = dict(
            status="ahead",
            base_commit=dict(sha=LANDED),
            merge_base_commit=dict(sha=BASE if case == "diverge" else LANDED),
            commits=[dict(sha=tip)],
        )
    poll(r)
    success = case in ("merge", "lost", "pending", "advance")
    expected = int(success or case in ("other_actor", "diverge", "external_advance"))
    assert len(r.writes) == expected
    with manager.registry() as db:
        row = store.get(db, r.target)
        if case == "expire":
            assert not row["authorized"] and row["commissioned"]
        if r.writes:
            assert not row["authorized"]
            attempt = db.execute("select * from pr_attempts").fetchone()
            if success:
                assert attempt["outcome"] == "merged"
                assert json.loads(attempt["receipt"])["landed"] == LANDED
            elif case == "external_advance":
                assert attempt["outcome"] == "external_merge"
                assert json.loads(attempt["receipt"])["landed"] == LANDED
            else:
                assert attempt["outcome"] == "pending"
    poll(r)
    assert len(r.writes) == expected
