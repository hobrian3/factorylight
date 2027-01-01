"""Run the managed worker in process. Only the provider and GitHub are synthetic."""

import json
import shutil
import subprocess
import time
from pathlib import Path
from types import SimpleNamespace

import pytest
from test_issue_delivery import Remote
from test_issue_delivery import installed_providers as installed_providers
from test_issue_delivery import planning_policy as planning_policy

from software_factory import issue_delivery as delivery
from software_factory import manager, manager_control, manager_service
from software_factory.agents import Codex, codex
from software_factory.workspace import git


class ProtectedRemote(Remote):
    ref = None
    approved = False

    def api(self, endpoint, payload=None, **kwargs):
        route = endpoint.removeprefix("repos/sample/project/")
        if payload is not None and endpoint != "graphql":
            self.writes.append(route)
        if route.startswith("git/matching-refs/"):
            return [self.ref] if self.ref else []
        if route == "git/refs":
            assert payload["sha"] == self.commit and self.ref is None
            self.ref = dict(ref=payload["ref"], object=dict(sha=self.commit))
            return self.ref
        if route.startswith("git/commits/") and route.endswith(
            getattr(self, "commit", "-")
        ):
            return dict(
                sha=self.commit, tree=dict(sha=self.tree), parents=[dict(sha=self.base)]
            )
        if route == f"pulls/{100 + self.number}/reviews?per_page=100":
            return [
                dict(
                    user=dict(id=21, type="User"),
                    commit_id=self.commit,
                    state="APPROVED",
                    author_association="MEMBER",
                )
            ]
        result = super().api(endpoint, payload, **kwargs)
        if route == "pulls":
            result.update(auto_merge=None, user=dict(id=22))
        if route == "branches/trunk/protection":
            result.update(
                allow_force_pushes=dict(enabled=False),
                required_conversation_resolution=dict(enabled=True),
                required_pull_request_reviews=dict(
                    dismiss_stale_reviews=True,
                    require_last_push_approval=True,
                    required_approving_review_count=1,
                    bypass_pull_request_allowances={},
                ),
            )
        if endpoint == "graphql" and "reviewDecision" in payload["query"]:
            result["data"]["repository"]["pullRequest"]["reviewDecision"] = (
                "APPROVED" if self.approved else "REVIEW_REQUIRED"
            )
        return result


@pytest.mark.docker
@pytest.mark.parametrize(
    "issue_id, request_title, addition",
    [
        pytest.param(81, None, "Output is JSON.", id="exact-issue"),
        pytest.param(
            82,
            "Document the output format",
            "Output is a JSON array.",
            id="default-format",
        ),
        pytest.param(
            83,
            "Document where the result goes",
            "JSON goes to standard output.",
            id="default-destination",
        ),
    ],
)
def test_managed_protected_merge(
    factory,
    repo,
    tmp_path,
    monkeypatch,
    planning_policy,
    issue_id,
    request_title,
    addition,
):
    # Keep the four-session assertion on one UTC day, even across midnight.
    monkeypatch.setattr(manager_control, "_today", lambda: "2026-01-01")
    _, policy = planning_policy
    remote = ProtectedRemote(shutil.copytree(repo, tmp_path / "remote"))
    remote.writes = []
    original = (repo / "README.md").read_text()
    updated = original + addition + "\n"
    settings = (
        policy.read_text().split("[agents]")[0].replace("processor.py", "README.md")
    )
    if request_title:
        remote.number = issue_id - 80
        remote.issue.update(
            id=issue_id,
            node_id=f"I_{issue_id}",
            number=remote.number,
            title=request_title,
        )
        settings = 'default_template = "guide"\n' + "".join(
            line
            for line in settings.splitlines(True)
            if not line.startswith("verification =")
        )
    monkeypatch.setattr(delivery.github, "api", remote.api)

    def fetch(root, p, sha):
        root.mkdir(parents=True, exist_ok=True)
        git(root, "init", "-q")
        git(root, "fetch", str(remote.repo), sha)
        git(root, "update-ref", "refs/heads/bases/" + sha, sha)

    monkeypatch.setattr(delivery, "fetch", fetch)
    policy.write_text(
        'publish=true\nmerge=true\nchecks=["verify"]\n'
        + settings
        + f'''[templates.guide]
verification = "{tmp_path / "guide.toml"}"
allowed_paths = ["README.md"]
acceptance_criteria = ["Describe the JSON output"]
'''
        + ("" if request_title else '[issue_templates]\n81 = "guide"\n')
    )
    command = [
        "python",
        "-c",
        "import json; print(json.dumps(open('README.md').read()))",
    ]
    (tmp_path / "guide.toml").write_text(
        f'image="python:3.12-slim"\ncommand={json.dumps(command)}\ntests="guide.py"\n'
    )
    (tmp_path / "guide.toml").chmod(0o600)
    (tmp_path / "guide.py").touch(mode=0o600)
    (tmp_path / "guide.py").write_text(
        f"""def test_readme(execute):
    text = execute(None)
    baseline = {original!r}
    assert text.startswith(baseline)
    words = text[len(baseline):].lower().strip().rstrip(".").split()
    assert {{"json", "output"}} <= set(words)
"""
        if request_title
        else f"def test_readme(execute):\n    assert execute(None) == {updated!r}\n"
    )
    grants = tmp_path / "actions.json"
    grants.touch(mode=0o600)
    scope = dict(
        documentation_only=True,
        low_risk_paths=["README.md"],
        max_files=1,
        max_lines=1,
        trusted_checks={"verify": 44},
    )
    grants.write_text(json.dumps(scope))
    calls = []

    def invoke(cmd, **kwargs):
        assert cmd[:2] == ["codex", "exec"]
        schema = Path(cmd[cmd.index("--output-schema") + 1])
        contract = json.loads(schema.read_text())["title"]
        calls.append(contract)
        answer = {
            "Plan": dict(
                decision="implement", summary="Explain output", paths=["README.md"]
            ),
            "Proposal": dict(
                summary="Explain output",
                files=[
                    dict(
                        path="README.md",
                        content=original + "Wrong.\n"
                        if calls.count("Proposal") == 1
                        else updated,
                    )
                ],
            ),
            "ReviewResult": dict(
                schema_version=1, verdict="passed", summary="Checked", findings=[]
            ),
        }[contract]
        Path(cmd[cmd.index("-o") + 1]).write_text(json.dumps(answer))

    monkeypatch.setattr(
        codex, "subprocess", SimpleNamespace(run=invoke, DEVNULL=subprocess.DEVNULL)
    )
    monkeypatch.setattr(Codex, "version", property(lambda self: "fixture"))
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
    run = state / first["run"]
    report = json.loads(factory("inspect", first["run"]))
    assert report["status"] == "passed"
    assert [a["status"] for a in report["attempts"]] == ["failed", "passed"]
    assert report["attempts"][-1]["checks"] == {"passed": 1}
    assert report["reviews"][-1]["verdict"] == "passed"

    def approve(action, **changes):
        request = json.loads((run / "manager-request.json").read_text())
        assert request["action"] == action
        assert request["candidate"] == report["candidate_sha256"]
        assert request["paths"] == ["README.md"]
        issued = int(time.time())
        approval = dict(
            request=request | changes, issued_at=issued, expires_at=issued + 60
        )
        grants.write_text(json.dumps(dict(scope, approval=approval)))

    approve("prepare", base="0" * 40)
    assert poll() == first
    approve("prepare")
    assert poll("git/trees", "git/commits")["phase"] == "pending"
    assert poll()["reason"].startswith("Operator approval required for push")
    approve("push")
    assert poll("git/refs")["phase"] == "pending"
    assert poll()["reason"].startswith("Operator approval required for create")
    approve("create")
    assert poll("pulls")["reason"] == "CI pending"
    remote.green = True
    assert poll()["reason"] == "Waiting for required review"
    remote.approved = True
    assert poll()["reason"].startswith("Operator approval required for merge")
    approve("merge")
    merged = poll(f"pulls/{100 + remote.number}/merge")
    assert merged["phase"] == "merged"
    assert poll() == merged
    assert remote.merges == [remote.commit]
    assert calls == ["Plan", "Proposal", "Proposal", "ReviewResult"]
    with manager.registry() as db:
        assert manager_control.usage(db)["total"] == 4
    assert (remote.repo / "README.md").read_text() == updated
    assert (repo / "README.md").read_text() == original
    assert not git(repo, "status", "--porcelain")


def managed_worker(factory, repo, remote, monkeypatch):
    factory("manager", "configure", "--jobs", 1, "--daily-calls", 4, "--interval", 1)
    factory("manager", "resume", "--target", "sample/project")
    factory("manager", "resume")
    now = int(time.time())

    def poll(*writes):
        nonlocal now
        now += 1
        start = len(remote.writes)
        with manager.registry() as db:
            row = manager_service.reserve(db, now)
            assert row and row["slots"] == 1
            with (
                manager_service.lock(manager_service.location(row["key"])) as lease,
                monkeypatch.context() as env,
            ):
                env.setenv("FACTORY_MANAGER_DB", str(manager.database()))
                env.setenv("FACTORY_MANAGER_ID", row["key"])
                env.setenv("FACTORY_MANAGER_TOKEN", row["token"])
                env.setenv("FACTORY_MANAGER_LEASE", str(lease))
                env.setenv("FACTORY_MANAGER_POLICY", row["grants"])
                manager_service.child()
            manager_service.finish(db, row, "complete", now)
        (item,) = json.loads(factory("issues", "list", "--repo", repo))
        assert remote.writes[start:] == list(writes), item
        return item

    return poll
