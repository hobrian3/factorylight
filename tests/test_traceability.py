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
from software_factory.evidence import classify_run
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
    assert result["unmapped"] is None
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


def test_classification_rejects_misfiled_report(recorded):
    from software_factory.cli import app

    state = recorded.path.parent
    foreign = "f" * 32
    with closing(connect(state)) as db, db:
        db.execute(
            "INSERT INTO tasks SELECT ?,status,report FROM tasks WHERE id=?",
            (foreign, recorded.path.name),
        )
    result = CliRunner().invoke(
        app, ["inspect", foreign, "--out", str(state), "--classify"]
    )
    assert result.exit_code == 2 and "Incomplete run evidence" in result.output


def test_classified_inspect_is_a_historical_projection(recorded):
    from software_factory.cli import app

    args = ["inspect", recorded.path.name, "--out", str(recorded.path.parent)]
    invoke = CliRunner().invoke
    assert "classification" not in json.loads(invoke(app, args).output)
    result = invoke(app, [*args, "--classify"])
    assert result.exit_code == 0, result.output
    projection = json.loads(result.output)["classification"]
    manifest = replay.recorded_manifest(recorded)
    assert projection["candidate_sha256"] == manifest["candidate_sha256"]
    assert projection["freshness"] == "historical"
    (row,) = projection["evidence"]
    assert row["properties"] == ["deterministic_execution"]
    assert row["policy"] == recorded.report["verification_sha256"]
    (recorded.path / "verification.toml").write_bytes(b"changed")
    assert invoke(app, [*args, "--classify"]).exit_code == 2
    assert "classification" not in json.loads(invoke(app, args).output)


@pytest.fixture
def delivery(recorded, repo):
    report = recorded.report
    candidate = replay.tree_hash(repo)
    report.update(
        execution_type="scripted", review_mode="advisory", candidate_sha256=candidate
    )
    attempt = report["attempts"][-1]
    attempt["candidate_sha256"] = candidate
    write(recorded.path / "attempts/001/verification.json", dict(attempt, output=""))
    replay.record(recorded, repo, attempt)
    return recorded


def save_review(run, kind, **changes):
    report = run.report
    review = dict(
        review_id="a" * 32,
        run_id=report["run_id"],
        candidate_sha256=report["candidate_sha256"],
        attempt=1,
        mode="advisory",
        execution_type=kind,
        base_commit=report["base_commit"],
        patch_sha256=report["patch_sha256"],
        status="completed",
    )
    review.update(changes)
    for key in ("candidate_sha256", "run_id"):
        if review[key] is None:
            del review[key]
    folder = run.path / "reviews"
    folder.mkdir()
    path = folder / (review["review_id"] + ".json")
    write(path, review)
    report["reviews"] = [dict(review, artifact_sha256=sha(path.read_bytes()))]
    return path, review


@pytest.mark.parametrize("kind", ["scripted", "live"])
def test_review_classification_requires_bound_artifact(delivery, kind):
    path, review = save_review(delivery, kind)
    row = classify_run(delivery)["evidence"][-1]
    assert row["properties"] == (
        ["probabilistic_ai"] if kind == "live" else ["scripted"]
    )
    write(path, dict(review, attempt=2))
    with pytest.raises(ValueError, match="integrity mismatch"):
        classify_run(delivery)


@pytest.mark.parametrize(
    "changes",
    [
        {"run_id": "b" * 32},
        {"run_id": None},
        {"candidate_sha256": None},
        {"candidate_sha256": "0" * 64},
        {"attempt": True},
    ],
)
def test_foreign_or_incomplete_review_identity(delivery, changes):
    save_review(delivery, "live", **changes)
    with pytest.raises(ValueError, match="candidate"):
        classify_run(delivery)


@pytest.mark.parametrize(
    "field,value",
    [
        ("candidate_sha256", "0" * 64),
        ("patch_attempt", 2),
        ("patch_sha256", "0" * 64),
        ("base_commit", "0" * 40),
    ],
)
def test_classification_checks_report_even_without_review(delivery, field, value):
    delivery.report[field] = value
    with pytest.raises(ValueError, match="candidate"):
        classify_run(delivery)


def test_legacy_delivery_without_attempt_digest_remains_inspectable(recorded):
    from software_factory.cli import app

    # Older deliveries recorded a tree digest on the report but not the attempt.
    recorded.report.update(
        execution_type="scripted",
        candidate_sha256=replay.recorded_manifest(recorded)["candidate_sha256"],
    )
    state = recorded.path.parent
    with closing(connect(state)) as db, db:
        db.execute(
            "UPDATE tasks SET report=? WHERE id=?",
            (json.dumps(recorded.report), recorded.path.name),
        )
    args = ["inspect", recorded.path.name, "--out", str(state)]
    invoke = CliRunner().invoke
    assert invoke(app, [*args, "--classify"]).exit_code == 2
    assert json.loads(invoke(app, args).output) == recorded.report


def test_classification_requires_final_attempt_identity(delivery):
    attempt = delivery.report["attempts"][-1]
    delivery.report["attempts"].append(dict(attempt, number=2))
    with pytest.raises(ValueError, match="candidate"):
        classify_run(delivery)
    delivery.report["attempts"].pop()
    del attempt["candidate_sha256"]
    with pytest.raises(ValueError, match="candidate"):
        classify_run(delivery)


@pytest.mark.parametrize(
    "field,value",
    [("exit_code", False), ("exit_code", 0.0), ("passed", True), ("total", 1.0)],
)
def test_passing_observations_require_integer_counts_and_exit_codes(field, value):
    check = dict(
        name="data",
        status="passed",
        exit_code=0,
        checks=dict(passed=1, total=1, cases={"a": "passed"}),
    )
    target = check if field == "exit_code" else check["checks"]
    target[field] = value
    with pytest.raises(ValueError, match="invalid_check_results"):
        observations(dict(status="passed", project_checks=[check]), 1)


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


@pytest.fixture
def approved(recorded, repo):
    from software_factory.harness.requirements import coverage

    run = recorded
    plan = dict(
        version=1,
        spec="spec.md",
        requirements=[
            dict(id="R1", check_id="negative", baseline="expected_failure"),
            dict(id="R2", check_id="boundary", baseline="must_pass"),
        ],
    )
    before = dict(
        status="failed",
        project_checks=[
            dict(
                name="data",
                status="failed",
                checks=dict(
                    passed=1, total=2, cases=dict(negative="failed", boundary="passed")
                ),
            )
        ],
    )
    write(run.path / "baseline.json", before)
    run.report.update(
        requirements=plan,
        baseline=before,
        baseline_sha256=sha((run.path / "baseline.json").read_bytes()),
    )
    cases = [
        dict(check_id=name, input=i, expected=i)
        for i, name in enumerate(("negative", "boundary"))
    ]
    write(run.path / "cases.json", cases)
    run.report["extra_inputs"]["cases.json"] = sha(
        (run.path / "cases.json").read_bytes()
    )
    attempt = run.report["attempts"][-1]
    attempt["project_checks"][1]["checks"] = dict(
        passed=2, total=2, cases=dict(negative="passed", boundary="passed")
    )
    attempt["coverage"] = coverage(
        plan, before, attempt, "attempts/001/verification.json#"
    )
    write(run.path / "attempts/001/verification.json", attempt)
    replay.record(run, repo, attempt)
    with closing(connect(run.path.parent)) as db:
        saved = Run.load(run.path.parent, db, run.path.name)
        saved.report = run.report
        saved.save()
    return run


def test_trace_exposes_omitted_approved_links(approved, tmp_path):
    raw = mapping(
        approved, '[[requirements]]\nid="R1"\nchecks=["browser/test_visible"]'
    )
    text = cli(approved, tmp_path, raw)
    assert text.exit_code == 0
    assert "R2: unmapped approved check data/boundary" in text.output
    report = assess(approved, raw)
    assert report["acceptance"] == "not_assessed"
    assert report["unmapped"] == [
        {"id": "R1", "check": "data/negative"},
        {"id": "R2", "check": "data/boundary"},
    ]
    raw = mapping(
        approved, '[[requirements]]\nid="R1"\nchecks=["data/negative", "data/boundary"]'
    )
    assert assess(approved, raw)["unmapped"] == [{"id": "R2", "check": "data/boundary"}]


@pytest.mark.parametrize(
    "defect", ["missing", "count", "coverage", "browser", "exit", "baseline"]
)
def test_trace_rejects_internally_inconsistent_pass(approved, repo, defect):
    attempt = approved.report["attempts"][-1]
    browser, data, _ = attempt["project_checks"]
    if defect == "missing":
        data["checks"] = dict(total=1, passed=1, cases={"negative": "passed"})
    elif defect == "count":
        data["checks"]["passed"] = 1
    elif defect == "coverage":
        attempt["coverage"]["patch_sha256"] = "a" * 64
    elif defect == "baseline":
        approved.report["baseline"]["project_checks"][0]["checks"]["cases"].pop(
            "negative"
        )
    elif defect == "browser":
        browser["checks"]["test_other"] = "AssertionError"
    else:
        data["exit_code"] = 1
    write(approved.path / "attempts/001/verification.json", attempt)
    replay.record(approved, repo, attempt)
    with pytest.raises(ValueError, match="invalid_check_results"):
        assess(
            approved,
            mapping(approved, '[[requirements]]\nid="R1"\nchecks=["data/negative"]'),
        )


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
