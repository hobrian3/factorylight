"""Operator plans are issue-specific data, never execution grants."""

import json
import tomllib
from unittest.mock import Mock

import pytest
from test_issue_delivery import installed_providers as installed_providers
from test_issue_delivery import planning_policy as planning_policy

from software_factory import issue_delivery as delivery


def supplied(planning_policy, **updates):
    remote, policy = planning_policy
    revision, _ = delivery.issue_intake.approval(
        "github.com", "sample/project", remote.issue
    )
    plan = dict(
        revision=revision,
        base=remote.base,
        summary="Implement the exact contract",
        paths=["processor.py"],
    )
    plan.update(updates)
    text = policy.read_text()
    if "approvals = {}" in text:
        text = text.replace("approvals = {}", "")
    policy.write_text(
        f'approvals = {{ "81" = "{revision}" }}\n'
        + text
        + '\n[issue_plans."81"]\n'
        + "".join(f"{k}={json.dumps(v)}\n" for k, v in plan.items())
    )
    return policy


def test_operator_plan_queues_without_planner(repo, planning_policy, monkeypatch):
    policy = supplied(planning_policy)
    monkeypatch.setenv("COPILOT_GITHUB_TOKEN", "synthetic")
    monkeypatch.setattr(delivery, "plan", Mock(side_effect=AssertionError))
    monkeypatch.setattr(delivery.worker, "drain", Mock())
    preview = delivery.cycle(repo, policy, dry=True)
    assert preview["issues"][0]["agents"]["planner"]["agent"] == "operator"
    (item,) = delivery.cycle(repo, policy)
    assert item["phase"] == "queued"
    folder = delivery.observations.home() / item["run"]
    task = delivery.Task.load(folder / "task.toml")
    assert task.description == "Implement the exact contract"
    assert task.allowed_paths == ["processor.py"]
    report = json.loads((folder / "report.json").read_text())
    assert report["planner_agent"] == "operator" and report["planner_model"] is None
    assert report["agent"] == "codex" and report["review_agent"] == "copilot"
    assert report["review_mode"] == "enforced"
    delivery.plan.assert_not_called()


@pytest.mark.parametrize(
    "changes",
    [
        dict(paths=[]),
        dict(paths=["other.py"]),
        dict(paths=["processor.py"] * 2),
        dict(revision="a" * 64),
    ],
)
def test_plan_requires_explicit_exact_approval(planning_policy, changes):
    policy = supplied(planning_policy, **changes)
    with pytest.raises(ValueError):
        delivery.Grant.model_validate(tomllib.loads(policy.read_text()))


def test_no_implicit_or_ambiguous_operator_plan(planning_policy):
    policy = supplied(planning_policy)
    data = tomllib.loads(policy.read_text())
    grant = delivery.Grant.model_validate(data)
    assert delivery.resolve(grant, 82).planner.agent == "codex"
    for override in [
        dict(approvals={}),
        dict(issue_agents={"81": {"planner": {"agent": "codex"}}}),
        dict(issue_plans={}, agents={"planner": {"agent": "operator"}}),
    ]:
        with pytest.raises(ValueError):
            delivery.Grant.model_validate(data | override)


def test_mapping_cannot_expand_operator_scope(repo, planning_policy, monkeypatch):
    from types import SimpleNamespace

    from software_factory import maintenance

    policy = supplied(planning_policy)
    data = tomllib.loads(policy.read_text())
    data.update(maintenance_sha256="a" * 64, allowed_paths=["processor.py", "Guide.md"])
    grant = delivery.Grant.model_validate(data)
    proposal = delivery.Plan(
        decision="implement", summary="Fix", paths=["processor.py"]
    )
    mapping = SimpleNamespace(
        boundaries=[],
        interfaces=[
            SimpleNamespace(source="processor.py", guide="Guide.md", symbol="run")
        ],
    )
    monkeypatch.setattr(maintenance, "approved", lambda *args: mapping)
    task = SimpleNamespace(context=[], allowed_paths=grant.allowed_paths)
    with pytest.raises(delivery.Hold, match="mapped guide"):
        delivery.enqueue(
            None,
            None,
            repo,
            grant,
            dict(issue=81, base="b" * 40),
            task,
            None,
            {},
            proposal,
        )


def test_stale_plan_never_reserved(repo, planning_policy, monkeypatch):
    policy = supplied(planning_policy, base="b" * 40)
    monkeypatch.setenv("COPILOT_GITHUB_TOKEN", "synthetic")
    monkeypatch.setattr(delivery.worker, "drain", Mock())
    monkeypatch.setattr(delivery, "plan", Mock(side_effect=AssertionError))
    (item,) = delivery.cycle(repo, policy)
    assert item["phase"] is None and item["run"] is None
