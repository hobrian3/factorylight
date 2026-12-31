"""Exercise the issue worker with an operator-owned offline JSON adapter."""

import hashlib
import json
from pathlib import Path

import pytest
from test_issue_delivery import installed_providers as installed_providers
from test_issue_delivery import planning_policy as planning_policy
from test_issue_plans import supplied

from software_factory import issue_delivery as delivery
from software_factory.workspace import git


@pytest.fixture
def external_policy(planning_policy, tmp_path, monkeypatch):
    remote, policy = planning_policy
    config = tmp_path / "config"
    monkeypatch.setenv("XDG_CONFIG_HOME", str(config))
    directory = config / "software-factory" / "adapters"
    for folder in (config, directory.parent, directory):
        folder.mkdir(mode=0o700)
    executable = directory / "fixture"
    calls = tmp_path / "sessions"
    executable.write_text(f"""#!/usr/bin/python3 -I
import json, sys
request = json.load(sys.stdin)
role = request["role"]
with open({str(calls)!r}, "a") as out:
    print(role, file=out)
answers = dict(
    planner=dict(decision="implement", summary="Fix processor", paths=["processor.py"]),
    implementer=dict(summary="Fix",files=[dict(path="processor.py", content="print(1)\\n")]),
    reviewer=dict(schema_version=1, verdict="passed", summary="Checked", findings=[]),
)
print(json.dumps(answers[role]))
""")
    executable.chmod(0o700)
    manifest = directory / "fixture.json"
    roles = ["planner", "implementer", "reviewer"]
    manifest.write_text(
        json.dumps(
            dict(
                executable=str(executable),
                sha256=hashlib.sha256(executable.read_bytes()).hexdigest(),
                roles=roles,
            )
        )
    )
    manifest.chmod(0o600)
    model = "fixture@" + hashlib.sha256(manifest.read_bytes()).hexdigest()
    text = policy.read_text().split("[agents]")[0]
    policy.write_text(
        text
        + "[agents]\n"
        + "".join(f'{role}={{agent="external", model="{model}"}}\n' for role in roles)
    )
    (tmp_path / "test.py").write_text(
        "def test_value(execute):\n    assert execute(None) == 1\n"
    )

    def fetch(root, p, sha):
        root.mkdir(parents=True, exist_ok=True)
        git(root, "init", "-q")
        git(root, "fetch", str(remote.repo), sha)
        git(root, "update-ref", "refs/heads/bases/" + sha, sha)

    monkeypatch.setattr(delivery, "fetch", fetch)
    return policy, calls, manifest


@pytest.mark.docker
@pytest.mark.parametrize("operator", [True, False])
def test_external_issue(repo, planning_policy, external_policy, operator):
    policy, calls, _ = external_policy
    if operator:
        supplied(planning_policy)
    policy.write_text("publish=true\nmerge=true\n" + policy.read_text())
    preview = delivery.cycle(repo, policy, dry=True)
    assert preview["issues"][0]["publication"] == {"publish": False, "merge": False}
    assert not calls.exists()
    (row,) = delivery.cycle(repo, policy)
    assert row["phase"] == "verified", row
    assert "Publication prohibited" in row["reason"]
    assert calls.read_text().splitlines() == ([] if operator else ["planner"]) + [
        "implementer",
        "reviewer",
    ]
    report = json.loads(
        (delivery.observations.home() / row["run"] / "report.json").read_text()
    )
    assert report["status"] == "passed" and report["review_mode"] == "enforced"
    assert report["planner_agent"] == ("operator" if operator else "external")
    assert report["agent"] == report["review_agent"] == "external"


def test_reject_adapter_in_linked_checkout(repo, external_policy, tmp_path):
    policy, calls, manifest = external_policy
    linked = tmp_path / "linked"
    git(repo, "worktree", "add", "--detach", str(linked), "HEAD")
    linked.chmod(0o700)
    config = json.loads(manifest.read_text())
    path = linked / "adapter"
    path.write_bytes(Path(config["executable"]).read_bytes())
    path.chmod(0o700)
    before = hashlib.sha256(manifest.read_bytes()).hexdigest()
    manifest.write_text(json.dumps(config | {"executable": str(path)}))
    after = hashlib.sha256(manifest.read_bytes()).hexdigest()
    policy.write_text(policy.read_text().replace(before, after))
    with pytest.raises(delivery.Hold, match="external adapter"):
        delivery.cycle(repo, policy)
    assert not calls.exists()


@pytest.mark.parametrize("tamper", ["manifest", "executable"])
def test_no_dispatch_on_drift(repo, external_policy, tamper):
    policy, calls, manifest = external_policy
    path = (
        manifest
        if tamper == "manifest"
        else Path(json.loads(manifest.read_text())["executable"])
    )
    path.write_text(path.read_text() + "\n")
    with pytest.raises(delivery.Hold, match="external adapter"):
        delivery.cycle(repo, policy)
    assert not calls.exists()
    (row,) = delivery.issue_intake.read(repo)
    assert row["phase"] is None
