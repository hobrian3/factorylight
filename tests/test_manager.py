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


def template_policy(repo, root):
    policy = setup(repo, root)[-1]
    profile = root / "shared.toml"
    profile.write_text(
        (root / "verify.toml").read_text().replace("test.py", "shared.py")
    )
    (root / "shared.py").write_text("def test_shared(): pass\n")
    for path in (profile, root / "shared.py"):
        path.chmod(0o600)
    policy.write_text(
        policy.read_text().replace('["processor.py"]', '["processor.py", "other.py"]')
        + f'''[templates.processor]
verification = "{profile}"
allowed_paths = ["processor.py"]
context = ["README.md"]
acceptance_criteria = ["Keep the interface"]
[issue_templates]
"81" = "processor"
"82" = "processor"
'''
    )
    return policy


def test_shared_template_pins_and_planning(tmp_path, repo, monkeypatch):
    from software_factory import issue_delivery as delivery
    from software_factory import manager_control

    root = tmp_path / "first"
    policy = template_policy(repo, root)
    p, paths, _, pins = manager.inspect_inputs(repo, policy)
    assert root / "shared.py" in paths
    assert not p.approvals and not p.maintainers and not p.execute
    pins = json.loads(pins)
    assert pins["81"] == pins["82"] != pins["default"]
    claims = []
    monkeypatch.setattr(
        manager_control, "check_claim", lambda *args: claims.append(args)
    )
    for issue in (81, 82):
        _, _, task, _, files = delivery.load_inputs(
            repo, policy, root / "state", issue, check_claim=True
        )
        assert task.allowed_paths == ["processor.py"]
        assert task.context == ["README.md"]
        assert task.acceptance_criteria == ["Contract", "Keep the interface"]
        assert b"test_shared" in files["acceptance.py"]
    assert claims == [(k, pins[k]) for k in ("81", "82")]
    assert p.scope(83) == (["processor.py", "other.py"], [], ["Contract"])

    def invoke(self, prompt, schema, timeout):
        data = json.loads(prompt.splitlines()[-1])
        assert data["writable_paths"] == task.allowed_paths
        assert data["read_only_context"] == task.context
        assert data["criteria"] == task.acceptance_criteria
        return '{"decision":"implement","summary":"Update","paths":["processor.py"]}'

    monkeypatch.setattr(delivery.CodexSession, "invoke", invoke)
    delivery.plan(p, {"id": 81, "body": "use other.py"}, p.agents.planner)
    (root / "shared.py").write_text("def test_changed(): pass\n")
    updated = json.loads(manager.inspect_inputs(repo, policy)[3])
    assert updated["default"] == pins["default"]
    assert updated["81"] == updated["82"] != pins["81"]


@pytest.mark.parametrize(
    "change", ["unknown", "scope", "context", "profile", "override", "plan"]
)
def test_invalid_template(tmp_path, repo, change):
    from software_factory import issue_delivery as delivery

    root = tmp_path / "first"
    policy = template_policy(repo, root)
    text = policy.read_text()
    if change == "unknown":
        text = text.replace('"81" = "processor"', '"81" = "missing"')
    if change == "scope":
        text = text.replace(
            'allowed_paths = ["processor.py"]', 'allowed_paths = ["outside.py"]'
        )
    if change == "context":
        text = text.replace("README.md", "other.py")
    if change == "profile":
        text += '[profiles]\n"81" = "/private/alternate.toml"\n'
    if change == "override":
        text += '[issue_context]\n"81" = ["example.py"]\n'
    if change == "plan":
        text += f'''[approvals]
"81" = "{"a" * 64}"
[issue_plans."81"]
revision = "{"a" * 64}"
base = "{"b" * 40}"
summary = "Change"
paths = ["other.py"]
'''
    policy.write_text(text)
    with pytest.raises(delivery.Hold, match="Invalid issue policy"):
        manager.inspect_inputs(repo, policy)


@pytest.mark.parametrize(
    "case", ["missing", "both", "unknown", "profile", "context", "override"]
)
def test_repository_template_selection(tmp_path, repo, case):
    from software_factory import issue_delivery as delivery

    root = tmp_path / "first"
    policy = template_policy(repo, root)
    raw = policy.read_text()
    if case != "both":
        raw = raw.replace(f'verification="{root / "verify.toml"}"\n', "")
    if case != "missing":
        name = "missing" if case == "unknown" else "general"
        raw = f'default_template="{name}"\n' + raw
    raw += f'''[templates.general]
verification = "{root / "verify.toml"}"
allowed_paths = ["other.py"]
'''
    if case == "profile":
        raw += '[profiles]\n83 = "/private/alternate.toml"\n'
    if case == "context":
        raw += '[issue_context]\n83 = ["README.md"]\n'
    policy.write_text(raw)
    if case != "override":
        with pytest.raises(delivery.Hold, match="Invalid issue policy"):
            manager.inspect_inputs(repo, policy)
        return
    p, paths, _, pins = manager.inspect_inputs(repo, policy)
    assert p.scope(83) == (["other.py"], [], ["Contract"])
    assert p.scope(81)[0] == ["processor.py"]
    assert root / "test.py" in paths and root / "shared.py" in paths
    assert json.loads(pins)["default"] != json.loads(pins)["81"]


def test_template_cannot_hide_non_documentation_scope(tmp_path, repo, monkeypatch):
    from software_factory import issue_delivery as delivery

    root = tmp_path / "first"
    policy = template_policy(repo, root)
    policy.write_text(policy.read_text().replace("processor.py", "docs/guide.md"))
    grants = root / "grants.json"
    grants.touch(mode=0o600)
    grants.write_text(
        json.dumps(
            dict(
                documentation_only=True,
                low_risk_paths=["docs/guide.md", "docs/other.md"],
                max_files=1,
                max_lines=30,
                trusted_checks={"verify": 7},
            )
        )
    )
    monkeypatch.setenv("FACTORY_MANAGER_ID", "github.com:1")
    monkeypatch.setenv("FACTORY_MANAGER_POLICY", str(grants))
    with pytest.raises(delivery.Hold, match="Markdown"):
        delivery.load(repo, policy, root / "state", 81)
    policy.write_text(policy.read_text().replace("other.py", "docs/other.md"))
    task = delivery.load(repo, policy, root / "state", 81)[2]
    assert task.kind == "documentation" and task.allowed_paths == ["docs/guide.md"]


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


def test_requested_issue_cycle_uses_existing_capacity(factory, tmp_path, repo):
    from software_factory.manager_service import finish, reserve

    factory(*setup(repo, tmp_path / "first"))
    factory("manager", "resume", "--target", "sample/one")
    factory("manager", "resume")
    with manager.registry() as db:
        first = reserve(db, 10)
        finish(db, first, "complete", 12)
        assert not reserve(db, 13)
        for _ in range(2):
            factory("manager", "poll-now", "sample/one", "--issues")
        row = reserve(db, 14)
        assert row["slots"] == 1 and not reserve(db, 15)
        factory("manager", "poll-now", "sample/one", "--issues", code=2)
        finish(db, row, "complete", 16)
        assert not reserve(db, 17)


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
