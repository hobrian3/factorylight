import copy
import hashlib
import json
import shutil
import tomllib
from contextlib import closing
from pathlib import Path

import pytest
import typer
from typer.testing import CliRunner

from software_factory import replay
from software_factory.artifacts import Run, connect, write
from software_factory.traceability import Mapping, assess, observations, trace
from software_factory.workspace import git

PROFILE = b"""version = 1
[harness]
capabilities = ["browser", "data", "commands"]
[harness.application]
image = "python:3.12-slim"
start = ["python", "app.py"]
ready_url = "http://127.0.0.1:8080/"
[harness.browser]
scenario = "acceptance.py"
[harness.data]
image = "python:3.12-slim"
command = ["python", "app.py"]
cases = "cases.json"
[[harness.commands]]
name = "lint"
image = "python:3.12-slim"
command = ["python", "-V"]
"""


def sha(data):
    return hashlib.sha256(data).hexdigest()


@pytest.fixture
def recorded(tmp_path, repo, example):
    state = tmp_path / "state"
    state.mkdir(mode=0o700)
    db = connect(state)
    run = Run(state, db)
    run.enqueue(
        (example / "task.toml").read_bytes(),
        PROFILE,
        b"def test_visible(page):\n    assert True\n",
        extra_inputs={"cases.json": b'[{"check_id":"golden","input":1,"expected":1}]'},
        local=True,
        repo=str(repo),
        base_commit=git(repo, "rev-parse", "HEAD").decode().strip(),
        execution_type="verification",
        mode="independent",
    )
    checks = [
        dict(
            name="browser",
            status="passed",
            exit_code=0,
            checks={"test_visible": "passed"},
        ),
        dict(
            name="data",
            status="passed",
            exit_code=0,
            checks={"passed": 1, "total": 1, "cases": {"golden": "passed"}},
        ),
        dict(name="lint", status="passed", exit_code=0),
    ]
    result = dict(
        number=1,
        status="passed",
        exit_code=0,
        project_checks=checks,
        patch_sha256=sha(b""),
    )
    folder = run.path / "attempts/001"
    folder.mkdir(parents=True)
    (folder / "change.patch").write_bytes(b"")
    (run.path / "change.patch").write_bytes(b"")
    write(folder / "verification.json", dict(result, output="private diagnostics"))
    run.report.update(image_id="fixed", patch_attempt=1, patch_sha256=sha(b""))
    run.report["attempts"].append(result)
    replay.record(run, repo, result)
    run.finish("passed")
    db.close()
    return run


def mapping(run, rows=None):
    candidate = json.loads((run.path / "manifest.json").read_bytes())[
        "candidate_sha256"
    ]
    return (
        f'version = 1\nrun_id = "{run.path.name}"\ncandidate_sha256 = "{candidate}"\n'
        + (
            rows
            or """[[requirements]]
id = "R1"
checks = ["browser/test_visible", "data/golden"]
[[requirements]]
id = "R2"
checks = ["data/golden"]
"""
        )
    ).encode()


def cli(run, tmp_path, raw=None, *extra):
    path = tmp_path / "trace.toml"
    path.write_bytes(raw or mapping(run))
    app = typer.Typer()
    app.command("trace")(trace)
    # Keep group mode so the test matches factory trace registration.
    app.callback()(lambda: None)
    return CliRunner().invoke(
        app,
        [
            "trace",
            run.path.name,
            "--out",
            str(run.path.parent),
            "--requirements",
            str(path),
            *extra,
        ],
    )


def test_many_to_many_named_browser_and_data(recorded, monkeypatch):
    def forbidden(*args, **kwargs):
        pytest.fail("Trace executed verification")

    monkeypatch.setattr("software_factory.verification.verify_candidate", forbidden)
    before = {
        p.relative_to(recorded.path): p.read_bytes()
        for p in recorded.path.rglob("*")
        if p.is_file()
    }
    result = assess(recorded, mapping(recorded))
    assert result["acceptance"] == "not_assessed"
    assert result["source"]["patch_sha256"] == sha(b"")
    assert (
        result["source"]["candidate_sha256"]
        == Mapping.model_validate(
            tomllib.loads(mapping(recorded).decode())
        ).candidate_sha256
    )
    assert [r["status"] for r in result["requirements"]] == ["supported", "supported"]
    assert [c["check"] for c in result["requirements"][0]["checks"]] == [
        "browser/test_visible",
        "data/golden",
    ]
    assert (
        result["requirements"][0]["checks"][0]["evidence"]
        == "attempts/001/verification.json#/project_checks/0/checks/test_visible"
    )
    assert (
        result["requirements"][1]["checks"][0]["evidence"]
        == "attempts/001/verification.json#/project_checks/1/checks/cases/golden"
    )
    assert "private diagnostics" not in json.dumps(result)
    assert before == {
        p.relative_to(recorded.path): p.read_bytes()
        for p in recorded.path.rglob("*")
        if p.is_file()
    }


def test_cli_json_and_text(recorded, tmp_path):
    before = {
        p.relative_to(recorded.path.parent): p.read_bytes()
        for p in recorded.path.parent.rglob("*")
        if p.is_file()
    }
    result = cli(recorded, tmp_path, None, "--json")
    assert result.exit_code == 0, (result.output, result.exception)
    assert json.loads(result.output)["acceptance"] == "not_assessed"
    result = cli(recorded, tmp_path)
    assert result.exit_code == 0
    assert "Acceptance: not assessed" in result.output
    assert "R1: supported" in result.output
    assert before == {
        p.relative_to(recorded.path.parent): p.read_bytes()
        for p in recorded.path.parent.rglob("*")
        if p.is_file()
    }


def test_command_exit_never_supports_requirement(recorded):
    raw = mapping(recorded, '[[requirements]]\nid="R1"\nchecks=["lint"]\n')
    result = assess(recorded, raw)
    row = result["requirements"][0]
    assert row["status"] == "unverified"
    assert row["checks"][0]["observed"] == "passed"
    assert row["checks"][0]["reason"] == "aggregate_only"
    result = observations(
        {"project_checks": [dict(name="lint", status="failed", exit_code=1)]}, 1
    )
    assert result["lint"]["status"] == "unverified"


@pytest.mark.parametrize(
    "name,value,expected",
    [
        ("browser", "passed", "passed"),
        ("browser", "AssertionError", "failed"),
        ("browser", "TimeoutError", "unverified"),
        ("browser", "skipped", "unverified"),
        ("data", "failed", "failed"),
        ("data", "unverified", "unverified"),
    ],
)
def test_explicit_outcomes_not_exit_codes(name, value, expected):
    checks = {"sample": value} if name == "browser" else {"cases": {"sample": value}}
    result = observations(
        {
            "project_checks": [
                dict(name=name, status="passed", exit_code=0, checks=checks)
            ]
        },
        1,
    )
    assert result[f"{name}/sample"]["status"] == expected


@pytest.mark.parametrize(
    "change",
    [
        lambda m: m.update(run_id="a" * 32),
        lambda m: m.update(candidate_sha256="b" * 64),
    ],
)
def test_candidate_binding(recorded, change):
    data = tomllib.loads(mapping(recorded).decode())
    change(data)
    raw = mapping(recorded).replace(
        recorded.path.name.encode(), data["run_id"].encode()
    )
    original = tomllib.loads(mapping(recorded).decode())["candidate_sha256"]
    raw = raw.replace(original.encode(), data["candidate_sha256"].encode())
    with pytest.raises(ValueError, match="mapping_candidate_mismatch"):
        assess(recorded, raw)


@pytest.mark.parametrize(
    "rows",
    [
        '[[requirements]]\nid="R1"\nchecks=["unknown"]',
        '[[requirements]]\nid="R1"\nchecks=["data/unknown"]',
        '[[requirements]]\nid="R1"\nchecks=["data/golden", "data/golden"]',
        '[[requirements]]\nid="R1"\nchecks=[]',
        '[[requirements]]\nid="R1"\nchecks=["../escape"]',
        '[[requirements]]\nid="R1"\nchecks=["lint"]\n[[requirements]]\nid="R1"\nchecks=["lint"]',
        '[[requirements]]\nid="R1"\nchecks=["lint"]\nextra=true',
    ],
)
def test_invalid_mapping(recorded, rows):
    with pytest.raises(ValueError):
        assess(recorded, mapping(recorded, rows))


@pytest.mark.parametrize(
    "name",
    [
        "manifest.json",
        "acceptance.py",
        "verification.toml",
        "change.patch",
        "attempts/001/verification.json",
    ],
)
def test_tampered_artifacts_rejected(recorded, name):
    raw = mapping(recorded)
    path = recorded.path / name
    path.write_bytes(path.read_bytes() + b"tampered")
    with pytest.raises(ValueError, match="source_invalid_evidence"):
        assess(recorded, raw)


@pytest.mark.parametrize("status", ["failed", "queued", "verifying", "blocked"])
def test_not_final_passing_run(recorded, status):
    recorded.report["status"] = status
    with pytest.raises(ValueError, match="source_not_passed"):
        assess(recorded, mapping(recorded))


def test_report_disagreement_rejected(recorded):
    recorded.report["attempts"][0]["project_checks"][0]["checks"]["test_visible"] = (
        "AssertionError"
    )
    with pytest.raises(ValueError, match="source_invalid_evidence"):
        assess(recorded, mapping(recorded))


def test_older_attempt_rejected(recorded):
    later = copy.deepcopy(recorded.report["attempts"][0])
    later["number"] = 2
    recorded.report["attempts"].append(later)
    with pytest.raises(ValueError, match="source_invalid_evidence"):
        assess(recorded, mapping(recorded))


def test_cli_rejects_symlink_mapping(recorded, tmp_path):
    path = tmp_path / "actual.toml"
    path.write_bytes(mapping(recorded))
    link = tmp_path / "link.toml"
    link.symlink_to(path)
    app = typer.Typer()
    app.command()(trace)
    result = CliRunner().invoke(
        app,
        [
            recorded.path.name,
            "--out",
            str(recorded.path.parent),
            "--requirements",
            str(link),
        ],
    )
    assert result.exit_code == 2
    assert "Invalid trace inputs" in result.output
    assert str(path) not in result.output


def test_cli_missing_inputs_do_not_create_state(tmp_path):
    app = typer.Typer()
    app.command()(trace)
    state = tmp_path / "missing"
    result = CliRunner().invoke(
        app,
        [
            "a" * 32,
            "--out",
            str(state),
            "--requirements",
            str(tmp_path / "missing.toml"),
        ],
    )
    assert result.exit_code == 2
    assert not state.exists()


@pytest.mark.parametrize(
    "checks",
    [
        None,
        [None],
        [dict(name="browser", status="passed", checks=[])],
        [dict(name="data", status="passed", checks={"cases": []})],
        [dict(name="lint", status="passed"), dict(name="lint", status="passed")],
    ],
)
def test_malformed_results_rejected(checks):
    with pytest.raises(ValueError):
        observations({"project_checks": checks}, 1)


@pytest.mark.docker
def test_real_named_data_preserves_existing_mapping(factory, tmp_path):
    controls = shutil.copytree(
        Path(__file__).parents[1] / "examples/spans", tmp_path / "operator"
    )
    repo = (controls / "repo").rename(tmp_path / "target")
    git(repo, "init")
    git(repo, "add", ".")
    git(
        repo,
        "-c",
        "user.name=Test",
        "-c",
        "user.email=test@example.invalid",
        "commit",
        "-m",
        "baseline",
    )
    key = factory(
        "run",
        "--demo",
        "--repo",
        repo,
        "--task",
        controls / "task.toml",
        "--requirements",
        controls / "requirements.toml",
    ).split()[1]
    from software_factory.evidence import readonly

    with closing(readonly(tmp_path / "state")) as db:
        run = Run.load(tmp_path / "state", db, key)
    before = copy.deepcopy(run.report)
    raw = mapping(
        run,
        '[[requirements]]\nid="R1"\nchecks=["data/distinct-spans", "data/parent-link"]\n[[requirements]]\nid="R2"\nchecks=["data/parent-link"]',
    )
    result = cli(run, tmp_path, raw, "--json")
    assert result.exit_code == 0, (result.output, result.exception)
    assert [r["status"] for r in json.loads(result.output)["requirements"]] == [
        "supported",
        "supported",
    ]
    assert run.report == before
    assert json.loads(factory("inspect", key)) == before


@pytest.mark.docker
def test_real_browser_trace(factory, repo, tmp_path):
    (repo / "index.html").write_text("<h1>Trace evidence</h1>")
    scenario = tmp_path / "scenario.py"
    scenario.write_text(
        'def test_heading(page):\n    assert page.locator("h1").inner_text() == "Trace evidence"\n'
    )
    profile = tmp_path / "browser.toml"
    profile.write_text("""version=1
[harness]
capabilities=["browser"]
[harness.application]
image="python:3.12-slim"
start=["python", "-B", "-m", "http.server", "8000", "--bind", "127.0.0.1"]
ready_url="http://127.0.0.1:8000/"
[harness.browser]
scenario="scenario.py"
""")
    report = json.loads(
        factory("verify", "--repo", repo, "--verification", profile, "--json")
    )
    run = Run(tmp_path / "state", report=report)
    result = cli(
        run,
        tmp_path,
        mapping(run, '[[requirements]]\nid="R1"\nchecks=["browser/test_heading"]'),
        "--json",
    )
    assert result.exit_code == 0, (result.output, result.exception)
    assert json.loads(result.output)["requirements"][0]["status"] == "supported"
