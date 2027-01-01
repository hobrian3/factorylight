"""Publish through the manager and verify the real signed receipt with the job client."""

import json
import shutil
import subprocess
import time
from pathlib import Path
from types import SimpleNamespace

import pytest
from test_actions_handoff import signing_key as signing_key
from test_issue_delivery import installed_providers as installed_providers
from test_issue_delivery import planning_policy as planning_policy
from test_manager_e2e import ProtectedRemote, managed_worker

from software_factory import actions_controller, actions_handoff, downstream
from software_factory import issue_delivery as delivery
from software_factory.agents import Codex, codex
from software_factory.workspace import git


@pytest.mark.docker
def test_managed_actions_handoff(
    factory, repo, tmp_path, monkeypatch, planning_policy, signing_key
):
    _, policy = planning_policy
    policy.write_text(
        "publish=true\nactions=true\n" + policy.read_text().split("[agents]")[0]
    )
    remote = ProtectedRemote(shutil.copytree(repo, tmp_path / "remote"))
    remote.writes = []
    monkeypatch.setattr(delivery.github, "api", remote.api)

    def fetch(root, p, sha):
        root.mkdir(parents=True, exist_ok=True)
        git(root, "init", "-q")
        git(root, "fetch", str(remote.repo), sha)
        git(root, "update-ref", "refs/heads/bases/" + sha, sha)

    monkeypatch.setattr(delivery, "fetch", fetch)
    (tmp_path / "test.py").write_text(
        "def test_order(execute):\n    assert execute([2, 1]) == [1, 2]\n"
    )
    path = "processor.py"
    original = (repo / path).read_text()
    updated = original.replace("return events", "return sorted(events)")

    def invoke(cmd, **kwargs):
        assert cmd[:2] == ["codex", "exec"]
        schema = Path(cmd[cmd.index("--output-schema") + 1])
        answer = {
            "Plan": dict(decision="implement", summary="Sort", paths=[path]),
            "Proposal": dict(summary="Sort", files=[dict(path=path, content=updated)]),
            "ReviewResult": dict(
                schema_version=1, verdict="passed", summary="Checked", findings=[]
            ),
        }[json.loads(schema.read_text())["title"]]
        Path(cmd[cmd.index("-o") + 1]).write_text(json.dumps(answer))

    monkeypatch.setattr(
        codex, "subprocess", SimpleNamespace(run=invoke, DEVNULL=subprocess.DEVNULL)
    )
    monkeypatch.setattr(Codex, "version", property(lambda self: "fixture"))
    grants = tmp_path / "actions.json"
    grants.touch(mode=0o600)
    scope = dict(
        low_risk_paths=[path], max_files=1, max_lines=2, trusted_checks={"verify": 44}
    )
    grants.write_text(json.dumps(scope))
    state = delivery.observations.home()
    state.mkdir(mode=0o700, exist_ok=True)
    factory(
        "manager",
        "onboard",
        "--repo",
        repo,
        "--policy",
        policy,
        "--grants",
        grants,
        "--daily-calls",
        4,
    )
    poll = managed_worker(factory, repo, remote, monkeypatch)
    first = poll()
    assert first["phase"] == "pending", first
    run = first["run"]
    report = json.loads(factory("inspect", run))
    assert report["attempts"][-1]["checks"] == {"passed": 1}
    assert report["reviews"][-1]["verdict"] == "passed"

    def approve(action):
        request = json.loads((state / run / "manager-request.json").read_text())
        assert request["action"] == action
        assert request["candidate"] == report["candidate_sha256"]
        now = int(time.time())
        approval = dict(request=request, issued_at=now, expires_at=now + 60)
        grants.write_text(json.dumps(dict(scope, approval=approval)))

    approve("prepare")
    assert poll("git/trees", "git/commits")["phase"] == "pending"
    assert poll()["reason"].startswith("Operator approval required for push")
    approve("push")
    assert poll("git/refs")["phase"] == "pending"
    assert poll()["reason"].startswith("Operator approval required for create")
    approve("create")
    published = poll("pulls")
    assert published["phase"] == "published", published
    assert "signed Actions handoff" in published["reason"]
    assert poll() == published and not remote.merges
    assert (repo / path).read_text() == original
    assert (remote.repo / path).read_text() == updated

    key, public = signing_key
    monkeypatch.setattr(
        delivery.github, "api", lambda *a, **kw: pytest.fail("Online export")
    )
    comment = actions_handoff.export(state, run, key)
    context = downstream.Context(
        "sample/project",
        99,
        "a" * 40,
        "report",
        "refs/heads/trunk",
        remote.base,
        1,
        "github-actions",
    )
    api = actions_controller.Client(context, "ghs_fixture", 900)

    def send(token, method, endpoint, payload=None):
        assert token == "ghs_fixture"
        assert method == ("POST" if endpoint == "graphql" else "GET")
        if endpoint == f"{api.prefix}/issues/101/comments?per_page=100&page=1":
            return [dict(body=comment)], None
        return remote.api(endpoint, payload, host="github.com", method=method), None

    monkeypatch.setattr(api, "_send", send)
    rules = SimpleNamespace(
        base="trunk",
        worker_public_key=public,
        worker_maintainers=["maintainer"],
        worker_label="factory",
        hold_labels=[],
    )
    proof = dict(pr=101, base=remote.base, head=remote.commit)
    actions_handoff.verify(api, remote.pr, rules, proof)
    worker = proof["worker"]
    assert worker["run"] == run and worker["tree"] == remote.tree
    assert worker["candidate"] == report["candidate_sha256"]
    assert worker["revision"] == report["issue_grant"]["revision"]
    assert worker["issue"] == 81 and worker["actor"] == "maintainer"

    remote.issue["title"] = "Changed after publication"
    with pytest.raises(downstream.Hold):
        actions_handoff.verify(api, remote.pr, rules, {})
    (state / run / "change.patch").write_bytes(b"altered")
    with pytest.raises(ValueError, match="integrity mismatch: change.patch"):
        actions_handoff.export(state, run, key)
