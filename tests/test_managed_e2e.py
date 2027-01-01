"""Managed source delivery with Docker acceptance and a synthetic App transport."""

import json
import shutil
import subprocess
from pathlib import Path
from types import SimpleNamespace

import pytest
from test_issue_delivery import installed_providers as installed_providers
from test_issue_delivery import planning_policy as planning_policy
from test_manager_e2e import ProtectedRemote, managed_worker

from software_factory import (
    host_github,
    host_policy,
    manager,
)
from software_factory import issue_delivery as delivery
from software_factory.agents import Codex, codex
from software_factory.workspace import git

# The setup fixture substitutes both functions before registration. Restore the
# production dispatchers for the managed worker, not the fixture's shortcuts.
_api, _fetch = delivery.github.api, delivery.fetch
TARGET = "sample/project"
FILE = "processor.py"
CONTROLS = "c" * 64


def app_transport(monkeypatch, remote):
    original = remote.base
    landed = None
    policy = host_policy.HostPolicy(
        version=2,
        mode="merge",
        base="trunk",
        factorylight_sha="a" * 40,
        auto_paths=[FILE],
        manual_paths=[],
        hold_labels=[],
        max_files=1,
        max_changed_lines=2,
        controller="local",
        installation_id=12,
        app_id=11,
        sources=["managed"],
        ownership_confirmed=True,
        workflow_id=100,
    )

    def authority(api, proof):
        proof.update(
            base=original,
            controls=CONTROLS,
            policy_mode="merge",
            repository_mode="merge",
        )
        return original, policy, "merge"

    def assess(api, n, proof, *, managed):
        assert managed and n == 101 and remote.green
        assert remote.approved or getattr(remote, "zero_reviews", False)
        authority(api, proof)
        branch = remote.pr["head"]["ref"]
        proof.update(
            branch=branch,
            source="managed",
            head=remote.commit,
            base=original,
            tree=remote.tree,
            test_merge=remote.pr["merge_commit_sha"],
            paths=[FILE],
            lines=2,
        )
        return policy, None, branch

    def send(client, token, method, path, payload=None, etag=None):
        nonlocal landed
        route = path.removeprefix(f"repos/{TARGET}/")
        if route.startswith("pulls?state=open&sort="):
            return [], None
        if route == "branches/trunk":
            return dict(
                name="trunk", protected=True, commit=dict(sha=remote.base)
            ), None
        if route == "actions/variables/FACTORYLIGHT_MODE":
            return dict(name="FACTORYLIGHT_MODE", value="merge"), None
        if landed and route == "git/commits/" + landed:
            return dict(
                sha=landed,
                tree=dict(sha=remote.tree),
                parents=[dict(sha=original), dict(sha=remote.commit)],
            ), None
        result = remote.api(path, payload, method=method, host="github.com")
        if path == f"repos/{TARGET}":
            result["permissions"]["push"] = False
        if route == "pulls":
            result.update(merge_commit_sha="d" * 40)
            result["user"].update(type="Bot", login="fixture[bot]")
        if method == "PUT":
            assert client._merge and route == "pulls/101/merge"
            remote.base = landed = (
                git(
                    remote.repo,
                    "-c",
                    "user.name=fixture",
                    "-c",
                    "user.email=fixture@example.invalid",
                    "commit-tree",
                    remote.tree,
                    "-p",
                    original,
                    "-p",
                    remote.commit,
                    "-m",
                    "Merged",
                )
                .decode()
                .strip()
            )
            remote.pr.update(
                state="closed",
                merge_commit_sha=landed,
                merged_by=dict(type="Bot", login="fixture[bot]", id=42),
            )
            result["sha"] = landed
        return result, None

    def fetch(context, root, p, action, option, refspec):
        assert (context.repo, action, option, refspec) == (
            TARGET,
            "fetch",
            "--no-tags",
            "refs/heads/trunk",
        )
        git(root, "fetch", str(remote.repo), remote.base)

    monkeypatch.setattr(host_policy, "authority", authority)
    monkeypatch.setattr(host_policy, "assess", assess)
    monkeypatch.setattr(
        host_github.Client, "_authenticate", lambda self, permissions: "fixture"
    )
    monkeypatch.setattr(host_github.Client, "_send", send)
    monkeypatch.setattr(host_github, "remote_git", fetch)
    monkeypatch.setattr(delivery.github, "api", _api)
    monkeypatch.setattr(delivery, "fetch", _fetch)


@pytest.mark.docker
@pytest.mark.parametrize(
    "upfront",
    [
        True,
        False,
        "autonomous",
        "edited",
        "late_edit",
        "body_drift",
        "pending_ci",
        "blocked",
        "last_read",
        "writer_sha",
        "final_sha",
        "no_budget",
        "preflight",
        "uncertain",
        "throttled",
    ],
)
def test_managed_source_standing(
    factory, repo, tmp_path, monkeypatch, planning_policy, upfront
):
    _, policy = planning_policy
    remote = ProtectedRemote(shutil.copytree(repo, tmp_path / "remote"))
    remote.writes = []
    autonomous = upfront in ("autonomous", "edited", "late_edit")
    if autonomous:
        api = remote.api

        def no_reviews(endpoint, payload=None, **kwargs):
            result = api(endpoint, payload, **kwargs)
            if endpoint.endswith("/protection"):
                result["required_pull_request_reviews"].update(
                    required_approving_review_count=0,
                    require_code_owner_reviews=False,
                    require_last_push_approval=False,
                )
            if endpoint == "graphql" and "reviewDecision" in payload["query"]:
                result["data"]["repository"]["pullRequest"]["reviewDecision"] = None
            if "/reviews?" in endpoint:
                return []
            return result

        remote.api = no_reviews
        remote.zero_reviews = True
    revision, _ = delivery.issue_intake.approval("github.com", TARGET, remote.issue)
    policy.write_text(
        'publish=true\nmerge=true\nchecks=["verify"]\n'
        + ("autonomous=true\n" if autonomous else f'approvals={{"81"="{revision}"}}\n')
        + policy.read_text().split("[agents]")[0]
    )
    (tmp_path / "test.py").write_text(
        "def test_order(execute):\n    assert execute([2, 1]) == [1, 2]\n"
    )
    original = (repo / FILE).read_text()
    updated = original.replace("return events", "return sorted(events)")
    grants = tmp_path / "actions.json"
    grants.touch(mode=0o600)
    grants.write_text(
        json.dumps(
            dict(
                low_risk_paths=[FILE],
                max_files=1,
                max_lines=2,
                trusted_checks={"verify": 44},
            )
        )
    )
    calls = []

    def invoke(cmd, **kwargs):
        assert cmd[:2] == ["codex", "exec"]
        schema = Path(cmd[cmd.index("--output-schema") + 1])
        contract = json.loads(schema.read_text())["title"]
        calls.append(contract)
        answer = {
            "Plan": dict(decision="implement", summary="Sort", paths=[FILE]),
            "Proposal": dict(summary="Sort", files=[dict(path=FILE, content=updated)]),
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
    key = tmp_path / "fixture"
    key.touch(mode=0o600)
    key.write_text("Not a key")
    factory(
        "manager",
        "register-pr",
        TARGET,
        "--repository-id",
        99,
        "--base",
        "trunk",
        "--app-id",
        11,
        "--installation-id",
        12,
        "--app-slug",
        "fixture",
        "--controller",
        "local",
        "--pin",
        "a" * 40,
        "--key",
        key,
        "--managed",
    )
    app_transport(monkeypatch, remote)

    def authorize(*actions):
        factory("manager", "report-pr", TARGET)
        return factory(
            "manager",
            "authorize",
            TARGET,
            "--controls",
            CONTROLS,
            "--source",
            "managed",
            *(arg for action in actions for arg in ("--action", action)),
            "--path",
            FILE,
            "--files",
            1,
            "--lines",
            2,
            "--hours",
            1,
        ).strip()

    publish = authorize("prepare", "push", "create", *(["merge"] if upfront else []))
    poll = managed_worker(factory, repo, remote, monkeypatch)
    item = poll("git/trees", "git/commits", "git/refs", "pulls")
    assert item["reason"] == "CI pending", item
    remote.green = True
    if upfront == "edited":
        remote.issue["title"] += " changed"
        assert poll()["phase"] == "held"
        assert not remote.merges
        return
    if not autonomous:
        assert poll()["reason"] == "Waiting for required review"
        remote.approved = True
    from software_factory import host_pr, host_registry

    with manager.registry() as db, host_pr._lease(host_registry.get(db, TARGET)):
        assert poll()["phase"] == "pending"
        assert not (state / item["run"] / "manager-merge.json").exists()
    merge = publish
    if not upfront:
        assert "Standing merge" in poll()["reason"]
        factory("manager", "revoke", TARGET)
        assert poll()["phase"] == "pending"
        merge = authorize("merge")
    if upfront == "preflight":
        with monkeypatch.context() as patch:
            check = delivery.merge_checks

            def recalculate(*args, **kwargs):
                result = check(*args, **kwargs)
                remote.pr = dict(remote.pr, mergeable=None, mergeable_state="unknown")
                return result

            patch.setattr(delivery, "merge_checks", recalculate)
            assert poll()["phase"] == "pending"
        remote.pr.update(mergeable=True, mergeable_state="clean")
    if upfront == "blocked":
        remote.pr["mergeable_state"] = "blocked"
        assert poll()["phase"] == "pending"
        remote.pr["mergeable_state"] = "clean"
    if upfront in ("pending_ci", "last_read", "writer_sha", "final_sha"):
        with monkeypatch.context() as patch:
            if upfront in ("pending_ci", "writer_sha"):
                assess = host_policy.assess
                reads = 0

                def pending(api, n, proof, *, managed):
                    nonlocal reads
                    result = assess(api, n, proof, managed=managed)
                    reads += 1
                    if upfront == "writer_sha" and reads % 3 == 0:
                        proof["test_merge"] = "9" * 40
                    if upfront == "pending_ci" and reads % 2 == 0:
                        raise host_pr.Hold("waiting", "Wait for CI")
                    return result

                patch.setattr(host_policy, "assess", pending)
            else:
                original_read = host_pr.downstream.open_pr

                def blocked(*args, **kwargs):
                    pr = original_read(*args, **kwargs)
                    if upfront == "final_sha":
                        return dict(pr, merge_commit_sha="9" * 40)
                    return dict(pr, mergeable_state="blocked")

                patch.setattr(host_pr.downstream, "open_pr", blocked)
            for _ in range(2):
                waiting = poll()
                assert waiting["phase"] == "pending", waiting
            with manager.registry() as db:
                assert not db.execute("SELECT 1 FROM pr_attempts").fetchall()
        unused = list((state / item["run"]).glob("manager-merge-unused-*.json"))
        assert len(unused) == 2
        assert all(json.loads(path.read_text())["grant_id"] == merge for path in unused)
    if upfront in ("no_budget", "uncertain", "throttled"):
        attempts = []

        def interrupted(client, n, head):
            attempts.append((n, head))
            if upfront == "no_budget":
                raise host_pr.Hold("blocked", "No budget")
            if upfront == "throttled":
                raise host_github.Error("rate limit", 900)
            raise OSError("Lost response")

        monkeypatch.setattr(host_github.Client, "merge", interrupted)
        phase = "held" if upfront == "no_budget" else "merge_uncertain"
        assert poll()["phase"] == phase
        if upfront != "throttled":
            assert poll()["phase"] == phase
        assert attempts == [(101, remote.commit)]
        with manager.registry() as db:
            if upfront == "throttled":
                import time

                from software_factory import manager_service

                assert manager_service.reserve(db, time.time() + 60) is None
                row = host_registry.get(db, TARGET)
                assert row["due"] > time.time() + 800
                monkeypatch.setattr(
                    host_github,
                    "Client",
                    lambda *a, **kw: pytest.fail("early recovery"),
                )
                assert host_pr.recover(db, row) == "uncertain"
            (attempt,) = db.execute("SELECT * FROM pr_attempts").fetchall()
            assert attempt["outcome"] == (
                "not_submitted" if upfront == "no_budget" else "pending"
            )
        return
    if upfront in ("body_drift", "late_edit"):
        original_read = host_pr.downstream.open_pr

        def drift(*args, **kwargs):
            result = original_read(*args, **kwargs)
            if upfront == "late_edit":
                remote.issue["title"] += " changed during writer preflight"
                return result
            return dict(result, body="Closes #999")

        monkeypatch.setattr(host_pr.downstream, "open_pr", drift)
        held = poll()
        assert held["phase"] == "held" and "not submitted" in held["reason"]
        assert not remote.merges
        with manager.registry() as db:
            assert not db.execute("SELECT 1 FROM pr_attempts").fetchall()
        return
    result = poll("pulls/101/merge")
    landed = remote.base
    assert landed != remote.commit and result["merged"] == landed
    assert poll() == result
    assert remote.merges == [remote.commit]
    assert calls == ["Plan", "Proposal", "ReviewResult"]
    assert (repo / FILE).read_text() == original and (
        remote.repo / FILE
    ).read_text() == updated
    report = json.loads(factory("inspect", item["run"]))
    assert report["attempts"][-1]["checks"] == {"passed": 1}
    for action in ("prepare", "push", "create", "merge"):
        receipt = json.loads(
            (state / item["run"] / f"manager-{action}.json").read_text()
        )
        assert receipt["grant_id"] == (merge if action == "merge" else publish)
    with manager.registry() as db:
        (attempt,) = db.execute("SELECT * FROM pr_attempts").fetchall()
        assert attempt["outcome"] == "merged"
        assert json.loads(attempt["receipt"])["landed"] == landed
