import json
import shutil
from pathlib import Path

import pytest

from software_factory import manager, observations
from software_factory.workspace import git


def setup(repo, root, name="one", identity=1, state=None):
    root.mkdir()
    target = "sample/" + name
    git(repo, "remote", "add", "origin", "https://github.com/" + target)
    state = state or root / "state"
    state.mkdir(mode=0o700, exist_ok=True)
    profile = root / "verify.toml"
    profile.write_text(
        'image="python:3.12-slim"\ncommand=["python","processor.py"]\ntests="test.py"\n'
    )
    (root / "test.py").write_text("def test_contract(): pass\n")
    profile.chmod(0o600)
    (root / "test.py").chmod(0o600)
    data = dict(
        host="github.com",
        target=target,
        repository_id=identity,
        checkout=observations.repository_id(repo),
        base="main",
        state=str(state),
        verification=str(profile),
        allowed_paths=["processor.py"],
        acceptance_criteria=["Contract"],
    )
    policy = root / "private.toml"
    policy.write_text("".join(f"{k}={json.dumps(v)}\n" for k, v in data.items()))
    policy.chmod(0o600)
    return ("manager", "onboard", "--repo", repo, "--policy", policy)


def test_managed_documentation_grant(tmp_path, repo, monkeypatch):
    from software_factory import issue_delivery as delivery

    root = tmp_path / "first"
    policy = setup(repo, root)[-1]
    state = root / "state"
    policy.write_text(policy.read_text().replace("processor.py", "docs/guide.md"))
    grants = root / "grants.json"
    grants.touch(mode=0o600)
    data = dict(
        documentation_only=True,
        low_risk_paths=["docs/guide.md"],
        max_files=1,
        max_lines=30,
        trusted_checks={"verify": 7},
    )
    monkeypatch.setenv("FACTORY_MANAGER_POLICY", str(grants))

    def load():
        grants.write_text(json.dumps(data))
        _, signature, task, *_ = delivery.load(repo, policy, state, 17)
        return signature, task.kind

    original = load()
    assert original[1] == "functional"
    monkeypatch.setenv("FACTORY_MANAGER_ID", "github.com:1")
    signature, kind = load()
    assert kind == "documentation" and signature != original[0]
    data["approval"] = dict(request={}, issued_at=1, expires_at=2)
    assert load() == (signature, kind)
    data["max_lines"] = 31
    assert load()[0] != signature
    data["documentation_only"] = False
    assert load() == original
    data.update(documentation_only=True, low_risk_paths=["README.md", "processor.py"])
    with pytest.raises(delivery.Hold, match="allowlist"):
        load()
    policy.write_text(policy.read_text().replace("docs/guide.md", "processor.py"))
    with pytest.raises(delivery.Hold, match="Markdown"):
        load()


def test_registry(factory, tmp_path, repo):
    second = shutil.copytree(repo, tmp_path / "other")
    args = setup(repo, tmp_path / "first")
    factory(*args)
    factory(*args, code=2)
    factory(*setup(second, tmp_path / "second", "two", 2), "--daily-calls", "2")

    def status():
        return json.loads(factory("manager", "status", "--json"))

    result = status()
    assert result["settings"]["paused"] and result["settings"]["jobs"] == 1
    assert result["settings"]["interval"] == 60 and not result["settings"]["running"]
    a, b = result["repositories"]
    assert a["paused"] and b["paused"] and b["daily_calls"] == 2
    assert a["worker"]["status"] == "missing"
    assert a["policy"] == dict(
        status="pinned", execute=False, publish=False, merge=False, action_file=False
    )
    assert "private.toml" not in json.dumps(result)
    factory("manager", "configure", "--jobs", "2", "--daily-calls", "5")
    factory("manager", "resume", "--target", "sample/one")
    factory("manager", "resume")
    factory("manager", "remove", "sample/one", code=2)
    factory("manager", "pause")
    factory("manager", "resume", "--target", "", code=2)
    result = status()
    assert result["settings"]["paused"] and result["settings"]["jobs"] == 2
    a, b = result["repositories"]
    assert not a["paused"] and b["paused"]
    factory("manager", "pause", "--target", "sample/one")
    factory("manager", "remove", "sample/one")
    assert repo.exists() and args[-1].exists() and (tmp_path / "first/state").exists()
    assert len(json.loads(factory("manager", "list", "--json"))["repositories"]) == 1
    assert "sample/two" in factory("manager", "inspect", "sample/two")
    factory("manager", "inspect", "sample/one", code=2)
    assert manager.database().stat().st_mode & 0o077 == 0


@pytest.mark.parametrize("conflict", ["id", "state", "checkout", "permissions", "link"])
def test_reject_conflicts(factory, tmp_path, repo, conflict):
    other = shutil.copytree(repo, tmp_path / "other")
    factory(*setup(repo, tmp_path / "first"))
    args = setup(
        other,
        tmp_path / "second",
        "two",
        1 if conflict == "id" else 2,
        tmp_path / "first/state" if conflict == "state" else None,
    )
    if conflict == "permissions":
        args[-1].chmod(0o644)
    if conflict == "link":
        alias = tmp_path / "alias"
        alias.symlink_to(args[-1])
        args = (*args[:-1], alias)
    if conflict == "checkout":
        args[-1].write_text(
            args[-1].read_text().replace(observations.repository_id(other), "invalid")
        )
    factory(*args, code=2)
    assert len(json.loads(factory("manager", "list", "--json"))["repositories"]) == 1


@pytest.mark.parametrize("reverse", [False, True])
def test_attachment_inside_other_state(factory, tmp_path, repo, reverse):
    other = shutil.copytree(repo, tmp_path / "other")
    first = setup(repo, tmp_path / "first")
    second = setup(other, tmp_path / "second", "two", 2)
    target = tmp_path / "first/state/check.py"
    target.write_text("def test_private(): pass\n")
    target.chmod(0o600)
    profile = tmp_path / "second/verify.toml"
    profile.write_text(profile.read_text().replace("test.py", str(target)))
    if reverse:
        first, second = second, first
    factory(*first)
    factory(*second, code=2)


def test_private_maintenance_review(factory, tmp_path, repo):
    args = setup(repo, tmp_path / "first")
    review = tmp_path / "review.toml"
    review.write_text('triggers=["scheduled"]\n')
    args[-1].write_text(args[-1].read_text() + f'maintenance_review="{review}"\n')
    review.chmod(0o644)
    factory(*args, code=2)
    review.chmod(0o600)
    factory(*args)
    with manager.registry() as db:
        row = manager.lookup(db, "sample/one")
        assert str(review) in json.loads(row["paths"])
        assert "maintenance_review" in json.loads(row["verification"])


def test_pinned_registration(factory, tmp_path, repo, monkeypatch):
    from software_factory import manager_control, manager_service

    args = setup(repo, tmp_path / "first")
    factory(*args)
    factory("manager", "resume", "--target", "sample/one")
    factory("manager", "resume")
    with manager.registry() as db:
        row = manager_service.reserve(db, 100)
    for name, value in dict(
        DB=str(manager.database()), ID=row["key"], TOKEN=row["token"], LEASE="0"
    ).items():
        monkeypatch.setenv("FACTORY_MANAGER_" + name, value)
    observed = []
    monkeypatch.setattr(
        manager_service.issue_delivery,
        "cycle",
        lambda repo, policy, **kwargs: observed.append((repo, policy, kwargs)),
    )
    manager_service.child()
    assert observed == [
        (repo, args[-1], dict(slots=1, watch=True, installation_lock=0))
    ]
    (tmp_path / "first/test.py").write_text("def test_changed(): pass\n")
    with pytest.raises(ValueError, match="Registration changed"):
        manager_service.child()
    Path(args[-1]).write_text("execute=true\n" + args[-1].read_text())
    with pytest.raises(ValueError):
        manager_control.check_active()
    with pytest.raises(ValueError):
        manager_service.child()
    assert len(observed) == 1
