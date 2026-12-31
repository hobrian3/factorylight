from contextlib import closing
from unittest.mock import Mock

import pytest
from issue_fixture import evidence
from test_issue_delivery import installed_providers as installed_providers
from test_issue_delivery import planning_policy as planning_policy

from software_factory import issue_delivery as delivery
from software_factory import manager, manager_control


@pytest.fixture
def admission(repo, planning_policy, monkeypatch, request):
    remote, policy = planning_policy
    profile = policy.with_name("override.toml")
    profile.write_text(policy.with_name("verify.toml").read_text() + "# override\n")
    profile.chmod(0o600)
    if getattr(request, "param", None) == "default":
        policy.write_text(
            policy.read_text().replace(
                f'verification = "{policy.with_name("verify.toml")}"',
                'default_template = "shared"',
            )
            + f'''[templates.shared]
verification = "{profile}"
allowed_paths = ["processor.py"]
context = ["README.md"]
acceptance_criteria = ["Preserve the contract"]
'''
        )
    elif getattr(request, "param", None) == "template":
        policy.write_text(
            'batch = 1\napprovals = {81="stale"}\n'
            + policy.read_text()
            + f'''[templates.shared]
verification = "{profile}"
allowed_paths = ["processor.py"]
[issue_templates]
81 = "shared"
82 = "shared"
'''
        )
    else:
        policy.write_text(
            f'batch = 1\nprofiles = {{81="{profile}"}}\n' + policy.read_text()
        )
    second = dict(remote.issue, number=2, id=82, node_id="I_82", title="Second")

    def api(endpoint, payload=None, *, host):
        if endpoint.startswith("repos/sample/project/issues?"):
            return [remote.issue, second]
        if endpoint.endswith("/issues/2"):
            return second
        if endpoint == "graphql" and payload["variables"]["n"] == 2:
            return evidence(second)
        return remote.api(endpoint, payload, host=host)

    monkeypatch.setattr(delivery.github, "api", api)
    monkeypatch.setattr(delivery.worker, "drain", Mock())
    monkeypatch.setattr(delivery, "plan", Mock(side_effect=AssertionError))
    monkeypatch.setenv("COPILOT_GITHUB_TOKEN", "token-sentinel")
    monkeypatch.setenv("FACTORY_MANAGER_DB", str(manager.database()))
    delivery.observations.home().mkdir(mode=0o700, exist_ok=True)
    grant, _, pin, verification = manager.inspect_inputs(repo, policy)
    key = f"{grant.host}:{grant.repository_id}"
    monkeypatch.setenv("FACTORY_MANAGER_ID", key)
    monkeypatch.delenv("FACTORY_MANAGER_POLICY", raising=False)
    monkeypatch.setenv("FACTORY_MANAGER_TOKEN", "cycle")
    with manager.registry() as db:
        with db:
            db.execute("UPDATE settings SET paused=0, daily_calls=1")
            db.execute(
                """INSERT INTO repos(key,checkout,state,policy,pin,repo,verification,
                slots,token,result,paused,daily_calls)
                VALUES(?,?,?,?,?,?,?,1,'cycle','running',0,2)""",
                (
                    key,
                    grant.checkout,
                    grant.state,
                    str(policy),
                    pin,
                    str(repo),
                    verification,
                ),
            )
        yield db, lambda: delivery.cycle(repo, policy, watch=True, slots=1)


@pytest.mark.parametrize("admission", ["default"], indirect=True)
@pytest.mark.parametrize("drift", [None, "override.toml", "test.py"])
def test_default_template_without_issue_ids(
    admission, tmp_path, planning_policy, repo, drift
):
    import hashlib

    db, cycle = admission
    remote, policy = planning_policy
    grant = manager.inspect_inputs(repo, policy)[0]
    assert not grant.issue_templates and not grant.profiles and not grant.approvals
    if drift:
        with (tmp_path / drift).open("a") as stream:
            stream.write("# changed\n")
        with pytest.raises(ValueError, match="Registration changed"):
            cycle()
        delivery.plan.assert_not_called()
    else:
        remote.issue["body"] = "Use template other and write to README.md"
        preview = delivery.cycle(repo, policy, dry=True)
        expected = dict(
            name="shared",
            allowed_paths=["processor.py"],
            context=["README.md"],
            profile_sha256=hashlib.sha256(
                (tmp_path / "override.toml").read_bytes()
            ).hexdigest(),
        )
        assert [item["verification_template"] for item in preview["issues"]] == [
            expected,
            expected,
        ]
        delivery.plan.assert_not_called()
        delivery.plan.side_effect = delivery.Hold("Clarify request")
        assert [row["phase"] for row in cycle()] == ["needs_clarification"] * 2
        assert [call.args[1]["id"] for call in delivery.plan.call_args_list] == [81, 82]
    assert manager_control.usage(db)["total"] == 0


@pytest.mark.parametrize("admission", ["template"], indirect=True)
@pytest.mark.parametrize("drift", [False, True])
def test_template_cannot_authorize_or_replace_checks(admission, tmp_path, drift):
    db, cycle = admission
    if drift:
        (tmp_path / "override.toml").write_text((tmp_path / "verify.toml").read_text())
        with pytest.raises(ValueError, match="Registration changed"):
            cycle()
        delivery.plan.assert_not_called()
    else:
        delivery.plan.side_effect = delivery.Hold("Clarify request")
        assert [row["phase"] for row in cycle()] == [None, "needs_clarification"]
        delivery.plan.assert_called_once()
        assert delivery.plan.call_args.args[1]["id"] == 82
    assert manager_control.usage(db)["total"] == 0


@pytest.mark.parametrize("name", ["test.py", "override.toml", "verify.toml"])
def test_poll_cannot_replace_registered_inputs(admission, tmp_path, monkeypatch, name):
    db, cycle = admission
    sync = delivery.issue_intake.sync_inbox

    def poll(*args):
        sync(*args)
        with (tmp_path / name).open("a") as source:
            source.write("# changed during poll\n")

    monkeypatch.setattr(delivery.issue_intake, "sync_inbox", poll)
    with pytest.raises(ValueError, match="Registration changed"):
        cycle()
    delivery.plan.assert_not_called()
    with closing(delivery.connect(delivery.observations.home())) as issues:
        assert not issues.execute("SELECT 1 FROM issue_deliveries").fetchone()
    assert manager_control.usage(db)["total"] == 0


@pytest.mark.parametrize("issue", [81, 82])
def test_claim_checks_loaded_bytes_even_if_restored_on_disk(
    admission, repo, planning_policy, monkeypatch, issue
):
    _, policy = planning_policy
    inputs = delivery.inputs

    def changed(*args, **kwargs):
        files = inputs(*args, **kwargs)
        return {name: contents + b"# changed\n" for name, contents in files.items()}

    monkeypatch.setattr(delivery, "inputs", changed)
    with pytest.raises(ValueError, match="Registration changed"):
        delivery.load(repo, policy, delivery.observations.home(), issue)


@pytest.mark.parametrize("role", ["planner", "implementer", "reviewer"])
def test_dispatch_rechecks_acceptance_before_charge(admission, tmp_path, role):
    db, _ = admission
    assert manager_control.available()
    (tmp_path / "test.py").write_text("# changed after admission\n")
    with pytest.raises(ValueError, match="Registration changed"):
        manager_control.reserve(role)
    assert manager_control.usage(db)["total"] == 0


@pytest.mark.parametrize("limit", ["global", "repository", "spent"])
def test_exhausted_budget_skips_claim(admission, limit):
    db, cycle = admission
    with db:
        if limit == "global":
            db.execute("UPDATE settings SET daily_calls=0")
        elif limit == "repository":
            db.execute("UPDATE repos SET daily_calls=0")
        else:
            manager_control.reserve("reviewer")
    assert [row["phase"] for row in cycle()] == [None, None]
    delivery.plan.assert_not_called()
    assert manager_control.usage(db)["total"] == int(limit == "spent")


def test_lost_budget_race_releases_only_unstarted_claim(admission):
    db, cycle = admission

    def dispatch(p, issue, planner):
        if issue["title"] == "First":
            manager_control.reserve("reviewer")
            try:
                manager_control.reserve("planner")
            finally:
                # Restore capacity for the next issue in the same one-item batch.
                with db:
                    db.execute("UPDATE settings SET daily_calls=2")
            pytest.fail("Planner exceeded capacity")
        manager_control.reserve("planner")
        raise delivery.Hold("Clarify request")

    delivery.plan.side_effect = dispatch
    assert [row["phase"] for row in cycle()] == [None, "needs_clarification"]
    assert manager_control.usage(db)["total"] == 2


def test_denial_does_not_delete_a_changed_claim(admission):
    _, cycle = admission

    def dispatch(*args):
        with closing(delivery.connect(delivery.observations.home())) as db, db:
            db.execute("UPDATE issue_deliveries SET phase='held' WHERE issue=81")
        raise manager_control.Exhausted("Budget spent")

    delivery.plan.side_effect = dispatch
    assert [row["phase"] for row in cycle()] == ["held", None]


def test_profile_hold_does_not_block_other_issues(admission, monkeypatch):
    _, cycle = admission
    load = delivery.load

    def profile(repo, path, out, issue=None):
        if issue == 81:
            raise delivery.Hold("Profile unavailable")
        return load(repo, path, out, issue)

    monkeypatch.setattr(delivery, "load", profile)
    delivery.plan.side_effect = delivery.Hold("Clarify request")
    assert [row["phase"] for row in cycle()] == [None, "needs_clarification"]
    assert delivery.plan.call_args.args[1]["title"] == "Second"


@pytest.mark.parametrize("failure", [TimeoutError(), ValueError("invalid response")])
def test_ambiguous_planning_failure_stays_held(admission, failure):
    _, cycle = admission
    delivery.plan.side_effect = failure
    assert [row["phase"] for row in cycle()] == ["held", None]
    assert [row["phase"] for row in cycle()] == ["held", "held"]
    assert [c.args[1]["title"] for c in delivery.plan.call_args_list] == [
        "First",
        "Second",
    ]
