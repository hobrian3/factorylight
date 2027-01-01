import hashlib
import json
import subprocess
import tomllib

import pytest

from software_factory import downstream_onboard, github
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

    original = subprocess.run

    def local_only(args, **kwargs):
        assert args[:2] == ["git", "--literal-pathspecs"]
        assert args[2] in ("rev-parse", "for-each-ref")
        assert kwargs["stdin"] == subprocess.DEVNULL
        assert kwargs["env"]["GIT_TERMINAL_PROMPT"] == "0"
        assert kwargs["env"]["GIT_ALLOW_PROTOCOL"] == ""
        assert kwargs["env"]["GIT_NO_LAZY_FETCH"] == "1"
        assert kwargs["env"]["GIT_NO_REPLACE_OBJECTS"] == "1"
        return original(args, **kwargs)

    monkeypatch.setattr(subprocess, "run", local_only)

    def invoke(*args, code=0):
        return factory("onboard", "--repo", repo, *args, code=code)

    return invoke


def test_actions_templates():
    templates = render_actions(PIN, "release/v1")
    legacy = render(PIN, "release/v1")
    assert templates[VERIFY] == legacy[VERIFY]
    assert tomllib.loads(templates[POLICY].decode()) == {
        "version": 3,
        "mode": "report",
        "base": "release/v1",
        "factorylight_sha": PIN,
        "hold_labels": ["hold", "factory-hold"],
        "max_files": 4,
        "max_changed_lines": 120,
        "auto_paths": [],
        "trusted_authors": [],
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
        (merge, "${{ vars.FACTORYLIGHT_MODE }}", "==", "write"),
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
        ]


@pytest.mark.parametrize(
    "args",
    [
        ("--automerge", "--factorylight-sha", PIN),
        (*ARGS, "--github-remote", "origin"),
        ("--github-ci", "--automerge", "--factorylight-sha", "latest"),
        (*ARGS, "--controller", "--write"),
        (*ARGS, "--github"),
        (*ARGS, "--check", "--write"),
    ],
)
def test_actions_options(repo, onboard, args):
    onboard(*args, code=2)
    assert not (repo / ".github").exists() and not (repo / ".factory").exists()


def test_release_pin_only_for_automerge(repo, onboard, monkeypatch):
    args = ("--github-ci", "--automerge")
    monkeypatch.setattr(downstream_onboard, "default_pin", lambda: PIN)
    assert json.loads(onboard("--github-ci"))["factorylight_sha"] is None
    onboard("--github-ci", "--controller", "--write", code=2)
    assert json.loads(onboard(*args))["factorylight_sha"] == PIN
    onboard(*args, "--write")
    assert (repo / POLICY).read_bytes() == render_actions(PIN, "main")[POLICY]
    assert json.loads(onboard(*args, "--check", code=2))["factorylight_sha"] == PIN


def test_development_requires_override(repo, onboard, monkeypatch):
    def missing():
        raise ValueError("Supply a reviewed --factorylight-sha")

    monkeypatch.setattr(downstream_onboard, "default_pin", missing)
    for options in ((), ("--write",), ("--check",)):
        onboard("--github-ci", "--automerge", *options, code=2)
    assert not (repo / POLICY).exists()
    onboard(*ARGS, "--write")


@pytest.mark.parametrize("path", [VERIFY, RECONCILE])
def test_actions_preserves_custom_caller(repo, onboard, path):
    caller = repo / path
    caller.parent.mkdir(parents=True)
    caller.write_text("name: custom\n")
    assert json.loads(onboard(*ARGS, "--check", code=2))["files"][path] == "conflict"
    onboard(*ARGS, "--write", code=2)
    assert caller.read_text() == "name: custom\n"
    assert not (repo / POLICY).exists()


@pytest.mark.parametrize(
    "path", [VERIFY, RECONCILE, POLICY, ".github/workflows/ci.yml"]
)
def test_actions_rejects_executable_controls(repo, onboard, path):
    native = repo / ".github/workflows/ci.yml"
    native.parent.mkdir(parents=True)
    native.write_text("name: CI\npermissions: read-all\n")
    onboard(*ARGS, "--write")
    (repo / path).chmod(0o755)
    for option in ("--check", "--write"):
        assert "non-executable" in onboard(*ARGS, option, code=2)


def test_actions_native_size_matches_controller(repo, onboard):
    native = repo / ".github/workflows/ci.yml"
    native.parent.mkdir(parents=True)
    native.write_bytes(b"name: CI\n".ljust(65_537))
    assert "65536" in onboard(*ARGS, "--write", code=2)
    assert not (repo / POLICY).exists()
    assert json.loads(onboard("--github-ci"))["other_workflows"] == [
        ".github/workflows/ci.yml"
    ]
    native.write_bytes(native.read_bytes()[:-1])
    onboard(*ARGS, "--write")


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
    cases.write_bytes(b'[{"input": 1, "expected": 2}]'.ljust(65_537))
    assert "65536" in onboard(*ARGS, "--check", code=2)
    cases.write_bytes(cases.read_bytes()[:-1])
    policy = repo / POLICY
    policy.write_text(
        policy.read_text()
        .replace("trusted_authors = []", 'trusted_authors = ["@owner", 42]')
        .replace("auto_paths = []", 'auto_paths = ["docs/guide.md"]')
    )
    files = [profile, cases, policy, repo / VERIFY, repo / RECONCILE]
    original = [path.read_bytes() for path in files]
    assert json.loads(onboard(*ARGS))["diff"] == ""
    assert set(json.loads(onboard(*ARGS, "--write"))["files"].values()) == {"matches"}
    assert json.loads(onboard(*ARGS, "--check"))["rollout"] == {"mode": "report"}
    onboard(*ARGS, "--base", "other", "--write", code=2)
    onboard("--github-ci", "--controller", "--factorylight-sha", PIN, "--write", code=2)
    assert [path.read_bytes() for path in files] == original


@pytest.mark.parametrize(
    "body",
    [
        "permissions: {contents: write}",
        "permissions: {statuses: write}",
        "gh pr merge 1",
        "permissions: {checks: write}",
    ],
)
def test_actions_requires_reviewed_native_workflow(repo, onboard, body):
    other = repo / ".github/workflows/native.yaml"
    other.parent.mkdir(parents=True)
    other.write_text(body)
    onboard(*ARGS, "--write", code=2)
    assert not (repo / VERIFY).exists()
    assert json.loads(onboard(*ARGS, "--check", code=2))[
        "possible_ambiguous_workflows"
    ] == [".github/workflows/native.yaml"]


def test_actions_rejects_uninventoried_check_path(repo, onboard):
    native = repo / ".github/workflows/ci.yml"
    native.parent.mkdir(parents=True)
    native.write_text("name: CI\npermissions: read-all\n")
    onboard(*ARGS, "--write")
    policy = repo / POLICY
    policy.write_text(
        policy.read_text().replace(
            "native_checks = {}",
            'native_checks = { unit = ".github/workflows/ci.yaml" }',
        )
    )
    result = json.loads(onboard(*ARGS, "--check", code=2))
    assert result["files"][POLICY] == "conflict"
    onboard(*ARGS, "--write", code=2)


@pytest.mark.parametrize("change", ["edit", "remove", "add"])
def test_local_inventory_is_not_check_approval(repo, onboard, change):
    path = ".github/workflows/native.yaml"
    other = repo / path
    other.parent.mkdir(parents=True)
    other.write_bytes(b"name: CI\r\npermissions: read-all\r\n")
    digest = hashlib.sha256(other.read_bytes()).hexdigest()
    preview = json.loads(onboard(*ARGS))
    assert preview["native_workflows"] == {path: digest}
    onboard(*ARGS, "--write")
    policy = repo / POLICY
    original = policy.read_text()
    assert original == preview["preview"][POLICY]
    data = tomllib.loads(original)
    assert data["native_workflows"] == {path: digest}
    assert data["native_checks"] == {}
    assert data["auto_paths"] == data["trusted_authors"] == []
    if change == "edit":
        other.write_text("name: changed\n")
    elif change == "remove":
        other.unlink()
    else:
        path = ".github/workflows/extra.yml"
        (repo / path).write_text("name: additional\n")
    result = json.loads(onboard(*ARGS, "--check", code=2))
    assert result["possible_ambiguous_workflows"] == [path]
    onboard(*ARGS, "--write", code=2)
    assert policy.read_text() == original
