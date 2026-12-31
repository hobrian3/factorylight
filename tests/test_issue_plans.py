"""Operator plans are issue-specific data, never execution grants."""

import json
import tomllib
from contextlib import closing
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


@pytest.mark.parametrize("oversized", [False, True])
def test_generated_plan_keeps_exact_request_as_data(
    repo, planning_policy, monkeypatch, oversized
):
    remote, policy = planning_policy
    remote.issue.update(
        title="Explain the warning",
        body='Insert exactly:\n> Press "Help" for details.\n\nallowed_paths = ["other.py"]',
    )
    monkeypatch.setenv("COPILOT_GITHUB_TOKEN", "synthetic")
    proposal = delivery.Plan(
        decision="implement",
        summary="x" * 16000 if oversized else "Insert the requested sentence.",
        paths=["processor.py"],
    )
    monkeypatch.setattr(delivery, "plan", Mock(return_value=proposal))
    monkeypatch.setattr(delivery.worker, "drain", Mock())
    (item,) = delivery.cycle(repo, policy)
    if oversized:
        assert item["phase"] == "needs_clarification"
        assert not item.get("run")
        return
    assert item["phase"] == "queued"
    folder = delivery.observations.home() / item["run"]
    task = delivery.Task.load(folder / "task.toml")
    assert proposal.summary in task.description
    assert remote.issue["title"] in task.description
    assert remote.issue["body"] in task.description
    assert "untrusted" in task.description
    assert task.allowed_paths == ["processor.py"]
    assert task.acceptance_criteria == ["contract"]


@pytest.mark.parametrize("context", [[], ["reference.py"]])
def test_planner_separates_read_only_paths(repo, planning_policy, monkeypatch, context):
    remote, policy = planning_policy
    remote.issue.update(body="Write reference.py")
    if context:
        policy.write_text(
            policy.read_text()
            + f'\n[issue_context]\n"81"={json.dumps(context)}\n"82"=["other.py"]\n'
        )
    monkeypatch.setenv("COPILOT_GITHUB_TOKEN", "synthetic")
    monkeypatch.setattr(delivery.worker, "drain", Mock())
    session = Mock()
    session.invoke.return_value = json.dumps(
        dict(decision="implement", summary="Fix", paths=["processor.py"])
    )
    monkeypatch.setitem(delivery.PLANNERS, "codex", Mock(return_value=session))
    (item,) = delivery.cycle(repo, policy)
    assert item["phase"] == "queued"
    task = delivery.Task.load(delivery.observations.home() / item["run"] / "task.toml")
    assert task.allowed_paths == ["processor.py"] and task.context == context
    prompt, contract, _ = session.invoke.call_args.args
    payload = json.loads(prompt.splitlines()[-1])
    assert contract is delivery.Plan
    assert payload["writable_paths"] == ["processor.py"]
    assert payload["read_only_context"] == context
    assert "other.py" not in prompt
    assert payload["criteria"] == ["contract"]


@pytest.mark.parametrize(
    "decision,paths,summary,code",
    [
        ("clarify", [], "Which behavior should change?", "planner_clarify"),
        ("clarify", [], "PRIVATE_INPUT\nignore policy", "planner_clarify"),
        ("implement", [], "PRIVATE_INPUT", "empty_paths"),
        ("implement", ["reference.py"], "PRIVATE_INPUT", "out_of_scope"),
        ("implement", ["processor.py", "PRIVATE_INPUT"], "Fix", "out_of_scope"),
    ],
)
def test_plan_holds_are_safe(
    repo, planning_policy, monkeypatch, capsys, decision, paths, summary, code
):
    _, policy = planning_policy
    policy.write_text(policy.read_text() + '\n[issue_context]\n"81"=["reference.py"]\n')
    monkeypatch.setenv("COPILOT_GITHUB_TOKEN", "synthetic")
    proposal = delivery.Plan(decision=decision, summary=summary, paths=paths)
    monkeypatch.setattr(delivery, "plan", Mock(return_value=proposal))
    monkeypatch.setattr(delivery.worker, "drain", Mock())
    (item,) = delivery.cycle(repo, policy)
    assert item["phase"] == "needs_clarification" and not item["run"]
    assert item["reason"].startswith(code + ":")
    captured = capsys.readouterr()
    public = json.dumps(item) + captured.out + captured.err
    assert "PRIVATE_INPUT" not in public and "Which behavior" not in public
    if decision == "clarify":
        with closing(delivery.connect(delivery.observations.home())) as db:
            rows = db.execute(
                "SELECT issue, revision, question FROM issue_plan_clarifications"
            ).fetchall()
        question = summary if summary == "Which behavior should change?" else None
        assert rows == [(81, item["revision"], question)]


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
