import json

import pytest

from software_factory import github
from software_factory.downstream_onboard import POLICY, RECONCILE, VERIFY, render
from software_factory.downstream_policy import parse_policy

PIN = "a1" * 20
CONFIRM = ("--factorylight-sha", PIN)
PROFILE = f"""version = 1
[harness]
capabilities = ["data"]
[harness.data]
image = "docker.io/library/python@sha256:{"b" * 64}"
command = ["python", "processor.py"]
cases = "cases.json"
"""


@pytest.fixture
def ci(repo, factory, monkeypatch):
    monkeypatch.setattr(
        github, "inspect", lambda *a, **kw: pytest.fail("GitHub access")
    )

    def invoke(*args, code=0):
        return factory("onboard", "--repo", repo, "--github-ci", *args, code=code)

    return invoke


def profile(repo):
    folder = repo / ".factory"
    folder.mkdir()
    (folder / "ci.toml").write_text(PROFILE)
    (folder / "cases.json").write_text('[{"input":1,"expected":2}]')
    return folder


def test_offline_preview_and_write(repo, ci):
    preview = json.loads(ci())
    assert preview["files"] == {VERIFY: "missing"}
    assert preview["factorylight_sha"] is None
    assert "<REVIEWED_FACTORYLIGHT_SHA>" in preview["preview"][VERIFY]
    assert set(preview["remote"].values()) == {"unknown (offline)"}
    assert not json.loads(ci("--check", code=2))["local_ok"]
    ci("--write", code=2)
    assert not (repo / ".github").exists()
    result = json.loads(ci("--write", *CONFIRM))
    assert result["files"] == {VERIFY: "created"}
    assert not (repo / ".factory").exists() and not (repo / RECONCILE).exists()
    assert "missing" in json.loads(ci("--check", *CONFIRM, code=2))["profile"]
    profile(repo)
    assert json.loads(ci("--check", *CONFIRM))["local_ok"]
    assert not json.loads(ci("--check", code=2))["local_ok"]
    assert not json.loads(ci("--check", "--factorylight-sha", "a" * 40, code=2))[
        "local_ok"
    ]


def test_controller_idempotent_and_custom_policy(repo, ci):
    profile(repo)
    args = (*CONFIRM, "--controller", "--base", "release/v1")
    expected = render(PIN, "release/v1")
    assert json.loads(ci(*args))["preview"] == {
        p: data.decode() for p, data in expected.items()
    }
    ci(*args, "--write")
    for path, data in expected.items():
        assert (repo / path).read_bytes() == data
    policy = parse_policy(expected[POLICY])
    assert policy.mode == "report" and policy.base == "release/v1"
    assert policy.auto_paths == ["docs/guides/**/*.md"]
    assert policy.manual_paths == [
        ".github/**",
        ".factory/**",
        "scripts/**",
        "tests/**",
        "auth/**",
        "security/**",
        "infra/**",
        "migrations/**",
        "docs/architecture/**",
    ]
    assert policy.hold_labels == ["hold", "factory-hold"]
    assert (policy.max_files, policy.max_changed_lines) == (4, 120)
    assert not policy.ownership_confirmed and policy.workflow_id == 0
    custom = expected[POLICY].replace(b"workflow_id = 0", b"workflow_id = 42")
    (repo / POLICY).write_bytes(custom)
    assert set(json.loads(ci(*args, "--write"))["files"].values()) == {"matches"}
    assert (repo / POLICY).read_bytes() == custom
    assert json.loads(ci(*args, "--check"))["rollout"]["workflow_id"] == 42
    ci(*CONFIRM, "--controller", "--write", code=2)
    (repo / POLICY).write_bytes(custom.replace(b'"report"', b'"merge"'))
    (repo / VERIFY).unlink()
    ci(*CONFIRM, "--write", code=2)
    assert not (repo / VERIFY).exists()
    (repo / RECONCILE).unlink()
    ci(*args, "--write", code=2)
    assert not (repo / RECONCILE).exists()


def test_trust_boundaries():
    templates = render(PIN, "main")
    pr, control = templates[VERIFY].decode(), templates[RECONCILE].decode()
    assert "pull_request:" in pr and "pull_request_target" not in pr
    assert "[opened, synchronize, reopened, ready_for_review, edited]" in pr
    assert "contents: read" in pr and "write" not in pr and "secrets" not in pr
    assert f"hobrian3/factorylight/.github/workflows/verify-downstream.yml@{PIN}" in pr
    for marker in (
        "permissions: {}",
        "workflows: [FactoryLight PR]",
        "types: [completed]",
        "17,47 * * * *",
        "workflow_dispatch:",
        "github.repository_id",
        "github.event.repository.default_branch",
        "environment: factorylight-merge",
        "timeout-minutes: 10",
        "actions/create-github-app-token@acaece7d8da19e4b5d04e168913c70a76932682e",
        "repositories: ${{ github.event.repository.name }}",
        "owner: ${{ github.repository_owner }}",
        "permission-contents: ${{ vars.FACTORYLIGHT_MODE == 'merge' && 'write' || 'read' }}",
        "vars.FACTORYLIGHT_MODE == 'report' || vars.FACTORYLIGHT_MODE == 'merge'",
        "mode: ${{ vars.FACTORYLIGHT_MODE }}",
        "jobs:\n  reconcile:",
        "id: reconcile",
        f"pin: '{PIN}'",
        f"hobrian3/factorylight/.github/actions/reconcile@{PIN}",
    ):
        assert marker in control
    for permission in (
        "actions",
        "administration",
        "checks",
        "environments",
        "metadata",
        "pull-requests",
        "statuses",
        "variables",
    ):
        assert f"permission-{permission}: read" in control
    assert "checkout" not in control and "run:" not in control.replace(
        "workflow_run:", ""
    )


@pytest.mark.parametrize(
    "args",
    [
        ("--github",),
        ("--approve-drafts", "user/repo"),
        ("--write", "--check"),
        ("--base", "../x"),
        ("--factorylight-sha", "0" * 40),
        ("--factorylight-sha", "main"),
        ("--factorylight-sha", PIN + "\n"),
    ],
)
def test_reject_mixed_actions_and_invalid_inputs(repo, ci, args):
    ci(*args, code=2)
    assert not (repo / ".github").exists()


@pytest.mark.parametrize(
    "target", [".github", ".github/workflows", ".factory", VERIFY, RECONCILE, POLICY]
)
def test_no_symlink_escape(repo, tmp_path, ci, target):
    outside = tmp_path / "outside"
    outside.mkdir()
    dest = repo / target
    dest.parent.mkdir(parents=True, exist_ok=True)
    dest.symlink_to(outside if "." not in dest.suffix else outside / "new")
    ci(*CONFIRM, "--controller", "--write", code=2)
    assert not list(outside.iterdir())
    assert not (repo / VERIFY).exists()


@pytest.mark.parametrize("target", [RECONCILE, POLICY, ".github/workflows/other.yaml"])
def test_conflicts_before_any_write(repo, ci, target):
    dest = repo / target
    dest.parent.mkdir(parents=True, exist_ok=True)
    dest.write_text("name: FactoryLight PR")
    ci(*CONFIRM, "--controller", "--write", code=2)
    assert dest.read_text() == "name: FactoryLight PR"
    assert not (repo / VERIFY).exists()


@pytest.mark.parametrize(
    "bad", ["commands", "no digest", "escape", "missing", "empty", "duplicate", "link"]
)
def test_reject_unsafe_acceptance(repo, ci, bad):
    folder = profile(repo)
    ci(*CONFIRM, "--write")
    cases = folder / "cases.json"
    if bad == "commands":
        (folder / "ci.toml").write_text(
            'version=1\n[harness]\ncapabilities=["commands"]\n[[harness.commands]]\nname="lint"\nimage="python"\ncommand=["true"]'
        )
    elif bad == "no digest":
        (folder / "ci.toml").write_text(PROFILE.replace("@sha256:", ":"))
    elif bad == "escape":
        (folder / "ci.toml").write_text(PROFILE.replace("cases.json", "../cases.json"))
    elif bad == "empty":
        cases.write_text("[]")
    elif bad == "duplicate":
        cases.write_text('[{"input":1,"input":2,"expected":3}]')
    else:
        cases.unlink()
        if bad == "link":
            cases.symlink_to(repo / "processor.py")
    ci(*CONFIRM, "--check", code=2)
