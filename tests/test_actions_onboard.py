import hashlib
import json
import tomllib

import pytest

from software_factory import github
from software_factory.downstream_onboard import (
    POLICY,
    RECONCILE,
    VERIFY,
    render,
    render_actions,
)

PIN = "ab" * 20
ARGS = ("--github-ci", "--automerge", "--factorylight-sha", PIN)


@pytest.fixture
def onboard(factory, repo, monkeypatch):
    monkeypatch.setattr(
        github, "inspect", lambda *a, **kw: pytest.fail("GitHub access")
    )

    def invoke(*args, code=0):
        return factory("onboard", "--repo", repo, *args, code=code)

    return invoke


def test_actions_templates():
    templates = render_actions(PIN, "release/v1")
    legacy = render(PIN, "release/v1")
    assert templates[VERIFY] == legacy[VERIFY]
    assert tomllib.loads(templates[POLICY].decode()) == {
        **tomllib.loads(legacy[POLICY].decode()),
        "version": 3,
        "repository_id": 0,
        "controller": "actions",
        "sources": ["ordinary"],
        "auto_paths": ["docs/guide.md"],
        "trusted_authors": [],
        "followup_confirmed": False,
        "native_workflows": {},
        "native_checks": {},
    }
    workflow = templates[RECONCILE].decode()
    header, jobs = workflow.split("jobs:\n")
    assert header == legacy[RECONCILE].decode().split("jobs:\n")[0]
    assert "cancel-in-progress: false" in header
    assert "workflow_sha" not in workflow
    assert not any(
        s in workflow for s in ("env:", "secrets", "checkout", " run:", "environment:")
    )
    report, merge = jobs.split("  merge:\n")
    assert report.startswith("  report:\n") and "write" not in report
    for job, mode, operator, access in (
        (report, "report", "!=", "read"),
        (merge, "merge", "==", "write"),
    ):
        assert "github.event.repository.default_branch" in job
        assert f"vars.FACTORYLIGHT_MODE {operator} 'merge'" in job
        assert f"hobrian3/factorylight/.github/actions/reconcile@{PIN}" in job
        assert f"pin: '{PIN}'" in job and f"mode: {mode}" in job
        assert "builtin: 'true'" in job and "token: ${{ github.token }}" in job
        assert job.split("permissions:\n")[1].split("    runs-on:")[0].splitlines() == [
            "      actions: read",
            "      checks: read",
            f"      contents: {access}",
            "      pull-requests: read",
            f"      statuses: {access}",
            "      issues: read",
        ]


@pytest.mark.parametrize(
    "args",
    [
        ("--automerge", "--factorylight-sha", PIN),
        ("--github-ci", "--automerge"),
        ("--github-ci", "--automerge", "--check"),
        ("--github-ci", "--automerge", "--write"),
        ("--github-ci", "--automerge", "--factorylight-sha", "latest"),
        (*ARGS, "--controller", "--write"),
        (*ARGS, "--github"),
        (*ARGS, "--check", "--write"),
    ],
)
def test_actions_options(repo, onboard, args):
    onboard(*args, code=2)
    assert not (repo / ".github").exists() and not (repo / ".factory").exists()


@pytest.mark.parametrize("path", [VERIFY, RECONCILE])
def test_actions_preserves_custom_caller(repo, onboard, path):
    caller = repo / path
    caller.parent.mkdir(parents=True)
    caller.write_text("name: custom\n")
    assert json.loads(onboard(*ARGS, "--check", code=2))["files"][path] == "conflict"
    onboard(*ARGS, "--write", code=2)
    assert caller.read_text() == "name: custom\n"
    assert not (repo / POLICY).exists()


def test_actions_preview_and_install(repo, onboard):
    preview = json.loads(onboard(*ARGS))
    assert set(preview["remote"].values()) == {"unknown (offline)"}
    assert ".factory/ci.toml" in preview["next_step"]
    for path in (VERIFY, RECONCILE, POLICY):
        assert f"--- /dev/null\n+++ b/{path}\n" in preview["diff"]
        assert not (repo / path).exists()
    created = json.loads(onboard(*ARGS, "--write"))
    assert set(created["files"].values()) == {"created"}
    assert not created["local_ok"] and created["rollout"]["mode"] == "report"
    assert not (repo / ".factory/ci.toml").exists()
    assert not json.loads(onboard(*ARGS, "--check", code=2))["local_ok"]
    profile = repo / ".factory/ci.toml"
    profile.write_text(f"""version = 1
[harness]
capabilities = ["data"]
[harness.data]
image = "docker.io/library/python@sha256:{"b" * 64}"
command = ["python", "processor.py"]
cases = "custom.json"
""")
    cases = repo / ".factory/custom.json"
    cases.write_text('[{"input": 1, "expected": 2}]')
    policy = repo / POLICY
    policy.write_text(policy.read_text().replace("workflow_id = 0", "workflow_id = 42"))
    files = [profile, cases, policy, repo / VERIFY, repo / RECONCILE]
    original = [path.read_bytes() for path in files]
    assert json.loads(onboard(*ARGS))["diff"] == ""
    assert set(json.loads(onboard(*ARGS, "--write"))["files"].values()) == {"matches"}
    assert json.loads(onboard(*ARGS, "--check"))["rollout"]["workflow_id"] == 42
    onboard(*ARGS, "--base", "other", "--write", code=2)
    onboard("--github-ci", "--controller", "--factorylight-sha", PIN, "--write", code=2)
    assert [path.read_bytes() for path in files] == original


@pytest.mark.parametrize(
    "body",
    [
        "permissions: {contents: write}",
        "permissions: {statuses: write}",
        "gh pr merge 1",
        "permissions: read-all",
    ],
)
def test_actions_requires_reviewed_native_workflow(repo, onboard, body):
    other = repo / ".github/workflows/native.yaml"
    other.parent.mkdir(parents=True)
    other.write_text(body)
    onboard(*ARGS, "--write", code=2)
    assert not (repo / VERIFY).exists()
    policy = repo / POLICY
    policy.parent.mkdir()
    digest = hashlib.sha256(other.read_bytes()).hexdigest()
    policy.write_text(
        render_actions(PIN, "main")[POLICY]
        .decode()
        .replace(
            "native_workflows = {}",
            f'native_workflows = {{ ".github/workflows/native.yaml" = "{digest}" }}',
        )
    )
    if body == "permissions: read-all":
        onboard(*ARGS, "--write")
        other.write_text(body + "\n")
    onboard(*ARGS, "--write", code=2)
    assert json.loads(onboard(*ARGS, "--check", code=2))[
        "possible_ambiguous_workflows"
    ] == [".github/workflows/native.yaml"]
