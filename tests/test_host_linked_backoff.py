"""Linked operations and PR polls share one persistent installation deadline."""

from types import SimpleNamespace

import pytest
from test_host_manager import HEAD, cli, poll, review
from test_host_manager import fleet as fleet

from software_factory import host_github, host_pr, manager, manager_control
from software_factory import host_registry as store


@pytest.mark.parametrize("stage", ["authentication", "rest", "graphql", "fetch"])
def test_linked_deadline_survives_new_connections(fleet, monkeypatch, stage):
    remote = fleet()
    with manager.registry() as db, db:
        db.execute("UPDATE pr_targets SET managed=1")
    monkeypatch.setenv("FACTORY_MANAGER_ID", "github.com:73")
    monkeypatch.setenv("FACTORY_MANAGER_DB", str(manager.database()))
    monkeypatch.setattr(manager_control, "check_active", lambda: None)
    clock = SimpleNamespace(time=lambda: now)
    now = 1000
    monkeypatch.setattr(host_pr, "time", clock)
    calls = []

    def request(*args, **kwargs):
        calls.append("request")
        raise host_github.Error("quota", 600)

    def connect(*args, **kwargs):
        calls.append("authentication")
        if stage == "authentication" and now == 1000:
            raise host_github.Error("quota", 600)
        return SimpleNamespace(request=request)

    monkeypatch.setattr(host_github, "Client", connect)
    monkeypatch.setattr(host_github, "remote_git", request)
    target = SimpleNamespace(target=remote.target)
    with pytest.raises(host_github.Error, match="quota"):
        if stage == "fetch":
            host_pr.remote_git(None, target, "fetch", "--no-tags", "refs/heads/main")
        elif stage == "graphql":
            host_pr.linked_api("graphql", {}, "github.com", "POST")
        else:
            host_pr.linked_api(f"repos/{remote.target}", None, "github.com", "GET")
    sent = calls.copy()
    now = 1599
    with manager.registry() as db:
        row = store.get(db, remote.target)
        assert row["due"] == 1600
        with pytest.raises(host_github.Error, match="installation quota"):
            host_pr._client(db, row)
    with pytest.raises(host_github.Error, match="installation quota"):
        host_pr.remote_git(None, target, "fetch", "--no-tags", "refs/heads/main")
    assert calls == sent
    now = 1600
    with manager.registry() as db:
        host_pr._client(db, store.get(db, remote.target))
    assert calls == [*sent, "authentication"]


@pytest.mark.parametrize("quota", [False, True])
def test_publication_probe_distinguishes_denial_from_quota(fleet, monkeypatch, quota):
    from software_factory import issue_delivery, managed_grants

    remote = fleet()
    with manager.registry() as db, db:
        db.execute("UPDATE pr_targets SET managed=1, authorized='{}'")
    monkeypatch.setenv("FACTORY_MANAGER_ID", "github.com:73")
    monkeypatch.setenv("FACTORY_MANAGER_DB", str(manager.database()))
    monkeypatch.setattr(manager_control, "check_active", lambda: None)
    monkeypatch.setattr(managed_grants, "managed", lambda: True)

    def mint(context, *, operation):
        assert operation == "push"
        if quota:
            raise host_github.Error("quota", 600)
        raise host_github.AccessDenied("GitHub access denied")

    monkeypatch.setattr(host_github, "Client", mint)
    with pytest.raises(issue_delivery.Hold) as exc:
        managed_grants.publication_access(remote.target, {})
    assert isinstance(exc.value, issue_delivery.Pending) is quota
    if not quota:
        assert str(exc.value) == "GitHub access denied"


def test_failed_check_advises_new_reviewed_head(fleet):
    remote = fleet()
    cli("resume", "--target", remote.target)
    cli("resume")
    check = remote.routes[f"commits/{HEAD}/check-runs?filter=all"]["check_runs"][0]
    check.update(status="completed", conclusion="failure")
    poll(remote)
    (item,) = review("author")
    assert item["failed_check"] == check["name"]
    assert "new reviewed head" in item["next"] and "rerun" not in item["next"]
