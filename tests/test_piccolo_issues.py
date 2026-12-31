from types import SimpleNamespace

import pytest
from test_issue_delivery import grant
from test_issue_delivery import installed_providers as installed_providers
from test_issue_delivery import planning_policy as planning_policy

from software_factory import issue_delivery as delivery
from software_factory.execution import drafts


@pytest.mark.parametrize("role", ["planner", "implementer", "reviewer"])
def test_issue_only_role(role, tmp_path):
    binding = {"agent": "piccolo", "model": "local"}
    with pytest.raises(ValueError, match="Pin the approved"):
        grant(agents={role: binding})
    with pytest.raises(ValueError, match="explicit local model"):
        grant(agents={role: {"agent": "piccolo"}}, piccolo_sha256="a" * 64)
    policy = grant(issue_agents={"81": {role: binding}}, piccolo_sha256="a" * 64)
    assert delivery.resolve(policy, 82).local_reason is None
    roles = delivery.resolve(policy, 81)
    assert "Piccolo" in roles.local_reason
    run = SimpleNamespace(report=delivery.role_fields(roles))
    with pytest.raises(delivery.Hold, match="Missing Piccolo"):
        delivery.recheck(run)
    with pytest.raises(ValueError, match="cannot authorize publication"):
        drafts.candidate(run, tmp_path)


@pytest.mark.parametrize("change", ["profile", "generation", "node"])
def test_piccolo_drift_prevents_claim(
    repo, planning_policy, monkeypatch, tmp_path, change
):
    _, policy = planning_policy
    policy.write_text(
        policy.read_text().split("[agents]")[0]
        + f'piccolo_sha256="{"a" * 64}"\n[issue_agents."81"]\n'
        + 'planner={agent="piccolo",model="local"}\n'
    )
    identity = dict(
        generation=str(tmp_path / "generation"),
        node=str(tmp_path / "node"),
        profile_sha256="a" * 64,
    )
    monkeypatch.setattr(delivery.piccolo, "runtime", lambda out: identity)
    out = delivery.observations.home()
    delivery.load(repo, policy, out, 81)
    if change == "profile":
        identity["profile_sha256"] = "b" * 64
    else:
        identity[change] = str(repo / change)
    with pytest.raises(delivery.Hold, match="runtime changed|private path"):
        delivery.load(repo, policy, out, 81)
    monkeypatch.setattr(delivery.worker, "drain", lambda *a, **kw: None)
    monkeypatch.setattr(delivery, "plan", lambda *a: pytest.fail("unexpected call"))
    (item,) = delivery.cycle(repo, policy, watch=True, slots=1)
    assert item["phase"] is None
