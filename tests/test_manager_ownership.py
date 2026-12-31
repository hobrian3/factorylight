"""Synthetic issue cycles only. No provider, GitHub or candidate execution."""

import pytest
from test_issue_delivery import installed_providers as installed_providers
from test_issue_delivery import planning_policy as planning_policy

from software_factory import issue_delivery as delivery
from software_factory import manager, manager_service, observations


@pytest.fixture
def registered(repo, planning_policy, factory):
    _, policy = planning_policy
    observations.home().mkdir(mode=0o700, exist_ok=True)
    factory("manager", "onboard", "--repo", repo, "--policy", policy)
    return policy


@pytest.mark.parametrize("match", ["key", "checkout", "state"])
def test_any_registration_match_blocks_before_sync(
    repo, registered, monkeypatch, match
):
    with manager.registry() as db, db:
        for field in {"key", "checkout", "state"} - {match}:
            db.execute(f"UPDATE repos SET {field}='unrelated'")
    monkeypatch.setattr(delivery.github, "api", lambda *a, **kw: pytest.fail("remote"))
    for watch in (False, True):
        with pytest.raises(delivery.Hold, match="Manager-owned"):
            delivery.cycle(repo, registered, watch=watch)
    assert not (observations.home() / ".manager-only").exists()


def test_unreadable_registry_fails_closed(repo, registered):
    manager.database().chmod(0o644)
    with pytest.raises(ValueError, match="private"):
        delivery.cycle(repo, registered)
    assert delivery.cycle(repo, registered, dry=True)["mode"] == "preview"


def test_ownership_survives_removal(repo, registered, factory, monkeypatch):
    marker = observations.home() / ".manager-only"
    assert delivery.cycle(repo, registered, dry=True)["mode"] == "preview"
    assert not marker.exists()
    target = "sample/project"
    manager.switch(target, False)
    manager.switch(None, False)
    with manager.registry() as db:
        row = manager_service.reserve(db, 100)
    with monkeypatch.context() as env:
        env.setenv("FACTORY_MANAGER_DB", str(manager.database()))
        env.setenv("FACTORY_MANAGER_ID", row["key"])
        env.setenv("FACTORY_MANAGER_TOKEN", row["token"])
        with pytest.raises(delivery.Hold, match="registration"):
            delivery.cycle(repo, registered, slots=0)
        assert not marker.exists()
        for _ in range(2):
            delivery.cycle(repo, registered, watch=True, slots=row["slots"])
        assert marker.is_file() and marker.stat().st_mode & 0o077 == 0
    with manager.registry() as db:
        manager_service.finish(db, row, "complete", 101)
    manager.switch(target, True)
    factory("manager", "remove", target)
    monkeypatch.setenv("XDG_STATE_HOME", str(marker.parent / "other"))
    with pytest.raises(delivery.Hold, match="Manager-owned"):
        delivery.cycle(repo, registered)
    assert delivery.cycle(repo, registered, dry=True)["mode"] == "preview"


def test_unmanaged_slots_do_not_claim_state(repo, planning_policy):
    _, policy = planning_policy
    delivery.cycle(repo, policy, slots=0)
    assert not manager.database().exists()
    with manager.registry() as db, db:
        db.execute(
            "INSERT INTO repos(key,checkout,state) VALUES('other','other','/other')"
        )
    delivery.cycle(repo, policy, slots=1)
    assert not (observations.home() / ".manager-only").exists()
