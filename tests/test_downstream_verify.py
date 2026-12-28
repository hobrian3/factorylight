import hashlib
import json
import os
import subprocess
import textwrap
import tomllib
from pathlib import Path

import pytest

from software_factory.workspace import git

ROOT = Path(__file__).resolve().parents[1]
WORKFLOW = (ROOT / ".github/workflows/verify-downstream.yml").read_text()
SCRIPT = textwrap.dedent(WORKFLOW.split("<<'PY'\n")[1].split("\n          PY\n")[0])
APPROVED = ROOT / "examples/downstream/.factory"
PROFILE = (APPROVED / "ci.toml").read_bytes()
CASES = (APPROVED / "cases.json").read_bytes()
IMAGE = tomllib.loads(PROFILE.decode())["harness"]["data"]["image"]
IDENTITY = "sha256:" + "a" * 64


def test_read_only_reusable_job():
    assert "workflow_call:\npermissions:\n  contents: read\n\njobs:" in WORKFLOW
    assert "name: FactoryLight acceptance\n    runs-on: ubuntu-24.04" in WORKFLOW
    assert "actions/checkout@11d5960a326750d5838078e36cf38b85af677262" in WORKFLOW
    assert "ref: ${{ github.sha }}" in WORKFLOW
    assert "persist-credentials: false" in WORKFLOW
    assert (
        "c3567ef05984dde56589efa7ce75ed3ce039923aa02026d7a4fcaa82c64d4c7b" in WORKFLOW
    )
    assert WORKFLOW.index("sha256sum -c -") < WORKFLOW.index("tar -xzf")
    assert (
        "FactoryLight verified ${{ github.event.pull_request.base.sha }} ${{ github.event.pull_request.head.sha }} ${{ github.sha }}"
        in WORKFLOW.split("\n          PY\n")[1]
    )
    for forbidden in ("secrets", "continue-on-error", "paths:", "if:", "docker.sock"):
        assert forbidden not in WORKFLOW


@pytest.mark.parametrize(
    "event,ref,ok",
    [
        ("pull_request", "refs/pull/2/merge", True),
        ("push", "refs/pull/2/merge", False),
        ("pull_request", "refs/pull/2/head", False),
    ],
)
def test_event(event, ref, ok):
    guard = WORKFLOW.split("run: |\n")[1].split("      - uses:")[0]
    result = subprocess.run(
        ["bash", "-ec", guard],
        env={"NUMBER": "2", "GITHUB_EVENT_NAME": event, "GITHUB_REF": ref},
    )
    assert (result.returncode == 0) is ok


def sha(data):
    return hashlib.sha256(data).hexdigest()


@pytest.fixture
def exercise(tmp_path, monkeypatch):
    monkeypatch.chdir(tmp_path)
    target = tmp_path / "target"
    target.mkdir()
    git(target, "init")
    git(target, "config", "user.name", "Example")
    git(target, "config", "user.email", "test@example.invalid")
    control = target / ".factory"
    control.mkdir()
    summary = tmp_path / "summary"
    monkeypatch.setenv("GITHUB_STEP_SUMMARY", str(summary))
    monkeypatch.setenv("GITHUB_WORKSPACE", str(tmp_path))
    original = subprocess.run

    def invoke(
        problem="", profile=PROFILE, cases=CASES, edit=None, change_controls=False
    ):
        (control / "ci.toml").write_bytes(profile)
        (control / "cases.json").write_bytes(cases)
        if problem == "symlink":
            (control / "cases.json").rename(control / "real.json")
            (control / "cases.json").symlink_to("real.json")
        git(target, "add", ".factory")
        git(target, "commit", "-m", "approved")
        base = git(target, "rev-parse", "HEAD").decode().strip()
        (target / "processor.py").write_text("raise RuntimeError('not for host')")
        if change_controls:
            (control / "cases.json").write_bytes(b"[]")
            (control / "ci.toml").write_bytes(b"untrusted")
        git(target, "add", ".")
        git(target, "commit", "-m", "change")
        head = git(target, "rev-parse", "HEAD").decode().strip()
        merge = (
            git(
                target,
                "commit-tree",
                "HEAD^{tree}",
                "-p",
                base,
                "-p",
                head,
                "-m",
                "merge",
            )
            .decode()
            .strip()
        )
        git(target, "checkout", "--detach", merge)
        if problem == "dirty":
            (target / "processor.py").write_text("changed")
        if problem == "untracked":
            (target / "extra").touch()
        if problem == "parents":
            base, head = head, base
        monkeypatch.setenv("BASE_SHA", base)
        monkeypatch.setenv("HEAD_SHA", head)
        event_sha = head if problem == "stale" else merge
        monkeypatch.setenv("GITHUB_SHA", event_sha)
        passed = {"status": "passed", "exit_code": 0}
        n = len(json.loads(CASES))
        check = dict(
            passed, name="data", required=True, checks={"passed": n, "total": n}
        )
        attempt = dict(passed, number=1, project_checks=[check], patch_sha256=sha(b""))
        result = dict(
            schema_version=3,
            patch_attempt=1,
            status="passed",
            harness_version="0.20.0",
            agent="none",
            mode="independent",
            execution_type="verification",
            repo=str(target),
            base_commit=merge,
            verification_sha256=sha(PROFILE),
            tests_sha256=sha(b""),
            task_sha256=sha(b""),
            patch_sha256=sha(b""),
            extra_inputs={"cases.json": sha(CASES)},
            runtime_images={"data": IDENTITY},
            image_id=IDENTITY,
            attempts=[attempt],
        )
        if edit:
            edit(result, attempt, check)
        calls = []

        def simulate(args, **kwargs):
            if args[0] == "git":
                return original(args, **kwargs)
            calls.append(args)
            if args[0] == "docker":
                return subprocess.CompletedProcess(args, 0, IDENTITY.encode())
            raw = json.dumps(result).encode()
            if problem == "nonzero":
                raise subprocess.CalledProcessError(1, args, output=raw)
            if problem == "duplicate":
                raw = b'{"status":"failed",' + raw[1:]
            if problem == "multiple":
                raw += b"\n{}"
            return subprocess.CompletedProcess(args, 0, raw)

        monkeypatch.setattr(subprocess, "run", simulate)
        if problem or edit:
            with pytest.raises(SystemExit) as exc:
                exec(SCRIPT, {})
            assert exc.value.code == 1
            assert summary.read_text() == (
                "FactoryLight could not confirm independent acceptance.\n"
                f"\nBASE_SHA: `{base}`\n\nHEAD_SHA: `{head}`\n\nGITHUB_SHA: `{event_sha}`\n"
                "\nCheck the merge parents and reproduce the approved data cases in isolation.\n"
            )
        else:
            exec(SCRIPT, {})
            assert all(
                s in summary.read_text()
                for s in (
                    base,
                    head,
                    merge,
                    sha(PROFILE),
                    sha(CASES),
                    "does not authorize merging",
                )
            )
        if problem in ("nonzero", "duplicate", "multiple", ""):
            pull, inspect, factory = calls
            assert pull == ("docker", "pull", IMAGE)
            assert inspect == (
                "docker",
                "image",
                "inspect",
                "--format",
                "{{.Id}}",
                IMAGE,
            )
            path = factory[5]
            assert factory == (
                "verifier/bin/factory",
                "verify",
                "--repo",
                target,
                "--verification",
                path,
                "--json",
            )
            assert not path.is_relative_to(target) and not Path(
                os.environ["FACTORY_HOME"]
            ).is_relative_to(target)
            assert path.read_bytes() == PROFILE
            assert path.with_name("cases.json").read_bytes() == CASES
        else:
            assert not calls

    return invoke


@pytest.mark.parametrize("change_controls", [False, True])
def test_accept_exact_merge_with_base_inputs(exercise, change_controls):
    exercise(change_controls=change_controls)


@pytest.mark.parametrize(
    "problem",
    [
        "parents",
        "stale",
        "dirty",
        "untracked",
        "symlink",
        "nonzero",
        "duplicate",
        "multiple",
    ],
)
def test_fail_closed(exercise, problem):
    exercise(problem)


@pytest.mark.parametrize(
    "profile,cases",
    [
        (PROFILE.replace(b'"data"', b'"commands"'), CASES),
        (PROFILE.replace(IMAGE.encode(), b"python:latest"), CASES),
        (PROFILE.replace(b"cases.json", b"../cases.json"), CASES),
        (PROFILE, b"[]"),
        (PROFILE, b'[{"input":1,"expected":2,"expected":3}]'),
    ],
)
def test_reject_unsafe_base(exercise, profile, cases):
    exercise("unsafe", profile, cases)


@pytest.mark.parametrize(
    "edit",
    [
        lambda r, a, c: r.update(schema_version=4),
        lambda r, a, c: r.update(harness_version="0.21.0"),
        lambda r, a, c: r.update(base_commit="0" * 40),
        lambda r, a, c: r.update(verification_sha256="wrong"),
        lambda r, a, c: r.update(extra_inputs={}),
        lambda r, a, c: r.update(runtime_images={}),
        lambda r, a, c: r.update(patch_sha256="changed"),
        lambda r, a, c: r.update(agent="scripted"),
        lambda r, a, c: r.update(agent_calls=[{"implementation": 1}]),
        lambda r, a, c: r.update(mode="development"),
        lambda r, a, c: r.update(status="failed"),
        lambda r, a, c: r.update(attempts=[a, a]),
        lambda r, a, c: a.update(status="failed"),
        lambda r, a, c: a.update(project_checks=[]),
        lambda r, a, c: c.update(name="lint\n::warning::untrusted"),
        lambda r, a, c: c.update(required=False),
        lambda r, a, c: c.update(exit_code=False),
        lambda r, a, c: c.update(checks={"passed": 0, "total": 0}),
        lambda r, a, c: c["checks"].update(passed=True),
        lambda r, a, c: c["checks"].update(passed=0),
    ],
)
def test_reject_inconsistent_result(exercise, edit):
    exercise(edit=edit)
