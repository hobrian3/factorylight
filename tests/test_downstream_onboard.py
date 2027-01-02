import json
import os
from pathlib import Path

import pytest

from software_factory import github
from software_factory.downstream_onboard import POLICY, RECONCILE, VERIFY, render
from software_factory.downstream_policy import parse_policy

PROVIDER = Path(__file__).parents[1] / ".github/workflows/verify-downstream.yml"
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
    report = json.loads(ci(*args))
    assert report["remote"]["environment_protection"] == "unknown (offline)"
    assert report["preview"] == {p: data.decode() for p, data in expected.items()}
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


@pytest.mark.parametrize("name", [PROVIDER.name, "renamed.yaml"])
def test_reusable_provider_is_listed_but_not_a_caller(repo, ci, name):
    profile(repo)
    path = Path(VERIFY).parent / name
    (repo / path).parent.mkdir(parents=True)
    data = PROVIDER.read_bytes()
    (repo / path).write_bytes(data)
    args = (*CONFIRM, "--controller")
    preview = json.loads(ci(*args))
    assert preview["other_workflows"] == [str(path)]
    assert preview["possible_ambiguous_workflows"] == []
    assert set(json.loads(ci(*args, "--write"))["files"].values()) == {"created"}
    assert set(json.loads(ci(*args, "--write"))["files"].values()) == {"matches"}
    assert json.loads(ci(*args, "--check"))["local_ok"]
    assert (repo / path).read_bytes() == data


@pytest.mark.parametrize(
    "variant", ["edited", "mixed", "caller", "controller", "large"]
)
def test_provider_name_never_exempts_unknown_workflows(repo, ci, variant):
    path = repo / ".github/workflows" / PROVIDER.name
    path.parent.mkdir(parents=True)
    provider = PROVIDER.read_bytes()
    (path.parent / "known.yml").write_bytes(provider)
    templates = render(PIN, "main")
    data = {
        "edited": provider + b"\n",
        "mixed": provider.replace(
            b"  workflow_call:", b"  workflow_call:\n  pull_request:"
        ),
        "caller": templates[VERIFY],
        "controller": templates[RECONCILE],
        "large": b" " * 1_048_577,
    }[variant]
    path.write_bytes(data)
    assert json.loads(ci())["possible_ambiguous_workflows"] == [
        str(path.relative_to(repo))
    ]
    ci(*CONFIRM, "--controller", "--write", code=2)
    assert not any((repo / name).exists() for name in templates)
    assert path.read_bytes() == data


@pytest.mark.parametrize(
    "race",
    ["existing", "replacement", "in_place", "truncated", "directory", "collision"],
)
def test_late_failure_only_removes_own_files(repo, ci, monkeypatch, race):
    verify = repo / VERIFY
    policy = repo / POLICY
    if race == "existing":
        ci(*CONFIRM, "--write")
    original_link = os.link
    moved = repo / "moved"

    def fail_policy(source, name, **kwargs):
        assert source.startswith(".") and not source.endswith((".yml", ".yaml"))
        assert kwargs["src_dir_fd"] == kwargs["dst_dir_fd"]
        assert not kwargs["follow_symlinks"]
        if name == policy.name:
            assert (repo / RECONCILE).exists()
            if race == "replacement":
                verify.unlink()
                verify.write_text("replacement")
            elif race in ("in_place", "truncated"):
                inode = verify.stat().st_ino
                data = verify.read_bytes()
                verify.write_bytes(b"#" + data[1:] if race == "in_place" else b"")
                assert verify.stat().st_ino == inode
            elif race == "directory":
                verify.parent.rename(moved)
                verify.parent.symlink_to(repo)
                (repo / verify.name).write_text("unrelated")
            elif race == "collision":
                policy.write_text("custom")
                return original_link(source, name, **kwargs)
            raise OSError("late failure")
        return original_link(source, name, **kwargs)

    monkeypatch.setattr(os, "link", fail_policy)
    ci(*CONFIRM, "--controller", "--write", code=2)
    assert not (repo / RECONCILE).exists()
    assert not list(repo.rglob(".factorylight-*.tmp"))
    if race == "existing":
        assert verify.read_bytes() == render(PIN, "main")[VERIFY]
    elif race == "replacement":
        assert verify.read_text() == "replacement"
    elif race == "in_place":
        assert verify.read_bytes() == b"#" + render(PIN, "main")[VERIFY][1:]
    elif race == "truncated":
        assert verify.read_bytes() == b""
    elif race == "directory":
        assert not list(moved.iterdir())
        assert (repo / verify.name).read_text() == "unrelated"
    else:
        assert policy.read_text() == "custom"
        assert not verify.exists()


@pytest.mark.parametrize("failure", ["open", "partial", "short", "misreported"])
@pytest.mark.parametrize("target", [VERIFY, POLICY])
def test_failed_staging_leaves_no_files(repo, ci, monkeypatch, failure, target):
    original_fdopen = os.fdopen
    templates = render(PIN, "main")
    writes = iter(templates)

    def fail_stream(fd, mode, *args, **kwargs):
        if mode != "wb" or next(writes) != target:
            return original_fdopen(fd, mode, *args, **kwargs)
        assert not any((repo / name).exists() for name in templates)
        if failure == "open":
            raise OSError("cannot open stream")
        stream = original_fdopen(fd, mode, *args, **kwargs)

        def partial(data):
            assert data == templates[target]
            count = os.write(fd, data[:10])
            assert not (repo / target).exists()
            if failure == "partial":
                raise OSError("partial write")
            return count if failure == "short" else len(data)

        stream.write = partial
        return stream

    monkeypatch.setattr(os, "fdopen", fail_stream)
    ci(*CONFIRM, "--controller", "--write", code=2)
    for directory in {Path(name).parent for name in templates}:
        assert not list((repo / directory).glob("*"))


@pytest.mark.parametrize(
    "body",
    [
        "gh pr merge 4",
        "github.rest.pulls.merge({})",
        "permissions: {contents: write}",
        "uses: owner/auto-merge@main",
    ],
)
def test_competing_authority_without_product_name(repo, ci, body):
    path = repo / ".github/workflows/custom.yml"
    path.parent.mkdir(parents=True)
    path.write_text(body)
    ci(*CONFIRM, "--controller", "--write", code=2)
    assert path.read_text() == body and not (repo / VERIFY).exists()


def test_reviewed_advisory_uses_no_merge_authority(repo, ci):
    path = repo / ".github/workflows/custom.yml"
    path.parent.mkdir(parents=True)
    path.write_bytes(PROVIDER.with_name("self-verify.yml").read_bytes())
    assert json.loads(ci(*CONFIRM))["possible_ambiguous_workflows"] == []
    path.write_bytes(path.read_bytes() + b"\n")
    ci(*CONFIRM, "--write", code=2)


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
        "metadata",
        "pull-requests",
        "statuses",
        "actions-variables",
    ):
        assert f"permission-{permission}: read" in control
    assert "permission-variables:" not in control
    assert "permission-environments:" not in control
    assert "FACTORYLIGHT_APP_SLUG: ${{ steps.app.outputs.app-slug }}" in control
    assert "checkout" not in control and control.count("run: |") == 1
    preflight, token = control.split("- id: app")
    assert "secrets." not in preflight and "run:" not in token
    assert 'case "$MODE" in report|merge)' in preflight
    assert 'test "$GITHUB_RUN_ATTEMPT" = 1' in preflight
    assert 'test "$GITHUB_REF" = "refs/heads/$BASE"' in preflight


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
