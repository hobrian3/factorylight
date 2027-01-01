"""Pinned CLI identity is not a substitute for a delivery installation."""

import hashlib
import json

import pytest
from test_downstream import BASE, PIN, VARIABLE
from test_host_manager import cli, poll, review
from test_host_policy import HostRemote

from software_factory import host_github, host_policy, manager
from software_factory import host_registry as store
from software_factory.downstream_onboard import POLICY
from software_factory.downstream_policy import Hold


def remote(rid, path="docs/shipping.md", mode="report"):
    r = HostRemote(repo_id=rid, path=path, mode=mode, policy_mode=mode)
    r.target = r.context.repo
    r.context.gh_login = "reader"
    r.context.gh_user_id = 17
    r.context.app_slug = ""
    raw = (
        r.protected[POLICY]
        .replace(
            b"app_id = 102\ninstallation_id = 101",
            b'gh_login = "reader"\ngh_user_id = 17',
        )
        .replace(b'["ordinary", "managed"]', b'["ordinary"]')
    )
    r.protected[POLICY] = raw
    r.bind(BASE)
    for endpoint, value in r.routes.items():
        if endpoint.startswith("git/trees/"):
            for item in value["tree"]:
                if item["path"] == POLICY:
                    item["sha"] = hashlib.sha1(
                        b"blob %d\0" % len(raw) + raw, usedforsecurity=False
                    ).hexdigest()
    return r


def test_gh_documentation_pilots(tmp_path, monkeypatch):
    monkeypatch.setenv("XDG_STATE_HOME", str(tmp_path / "state"))
    a, b = remote(73), remote(74)
    b.review.update(reviewDecision="REVIEW_REQUIRED")
    b.routes["branches/main/protection"]["required_pull_request_reviews"][
        "required_approving_review_count"
    ] = 1

    def connect(c):
        assert c.gh_login == "reader" and c.gh_user_id == 17 and not c.key
        api = {73: a, 74: b}[c.repository_id].runner()
        api.context = c
        api.list_page = lambda *args: ([{"number": 1}], None)
        return api

    monkeypatch.setattr(host_github, "Client", connect)
    for r in (a, b):
        args = (
            "register-pr",
            r.target,
            "--repository-id",
            str(r.context.repository_id),
            "--base",
            "main",
            "--controller",
            "pilot",
            "--pin",
            PIN,
            "--gh-login",
            "reader",
        )
        cli(*args, ok=False)
        args += ("--gh-user-id", "17")
        for extra in ("--managed", "--app-id 88"):
            cli(*args, *extra.split(), ok=False)
        cli(*args)
        cli("report-pr", r.target)
        with manager.registry() as db:
            row = store.get(db, r.target)
            assert row["paused"] and not row["authorized"]
            controls = json.loads(row["commissioned"])["controls"]
        cli(
            "authorize",
            r.target,
            "--controls",
            controls,
            "--source",
            "ordinary",
            "--action",
            "merge",
            "--path",
            "docs/shipping.md",
            "--files",
            "1",
            "--lines",
            "1",
            "--hours",
            "1",
            ok=False,
        )
        cli("resume", "--target", r.target)
        poll(r)
        assert not r.writes
    assert {i["target"]: i["code"] for i in review()} == {
        a.target: "would_merge",
        b.target: "reviewer",
    }


@pytest.mark.parametrize(
    "case", ["account", "id", "mode", "managed", "source", "outside", "app"]
)
def test_gh_fails_closed(case):
    r = remote(
        73,
        {"source": "src/shipping.py", "outside": "other/doc.md"}.get(
            case, "docs/shipping.md"
        ),
    )
    if case == "account":
        r.context.gh_login = "another"
    if case == "id":
        r.context.gh_user_id = 18
    if case == "mode":
        r.routes[VARIABLE]["value"] = "merge"
    if case == "app":
        r.context.gh_login = ""
    with pytest.raises(Hold):
        host_policy.assess(r.runner(), 1, {}, managed=case == "managed")
    assert not r.writes
