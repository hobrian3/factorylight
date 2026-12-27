import runpy
from pathlib import Path

import pytest

ci = runpy.run_path(str(Path(__file__).parents[1] / "scripts/ci_reuse.py"))
REPO = "owner/project"
MAIN = "refs/heads/main"
TAG = "refs/tags/v1.0.0"
SHA, HEAD, BASE, TESTED = (c * 40 for c in "abcd")
DIGEST = "1" * 64
SUCCESS = dict(status="completed", conclusion="success")


def fixture(ref):
    main = ref == MAIN
    tested = TESTED if main else SHA
    proof = dict(
        path=f"{REPO}/.github/workflows/receipt.yml@{tested}",
        ref="refs/pull/27/merge" if main else MAIN,
        sha=tested,
    )
    run = dict(
        **SUCCESS,
        id=12,
        run_attempt=1,
        workflow_id=42,
        path=".github/workflows/ci.yml",
        event="pull_request" if main else "push",
        head_sha=HEAD if main else SHA,
        head_branch="topic" if main else "main",
        repository=dict(full_name=REPO),
        head_repository=dict(full_name=REPO),
        referenced_workflows=[proof],
    )
    step = dict(name="Docker integration, replay", **SUCCESS)
    if not main:
        step["conclusion"] = "skipped"  # main reused the PR
    jobs = [
        dict(name="verify", steps=[step], **SUCCESS),
        dict(name=f"receipt / docker-{DIGEST}", **SUCCESS),
    ]
    query = (
        f"pull_request&head_sha={HEAD}" if main else f"push&branch=main&head_sha={SHA}"
    )
    return (
        {
            f"git/commits/{SHA}": dict(
                tree=dict(sha="tree"), parents=[dict(sha=BASE), dict(sha=HEAD)]
            ),
            f"git/commits/{TESTED}": dict(
                tree=dict(sha="tree"), parents=[dict(sha=BASE), dict(sha=HEAD)]
            ),
            "actions/workflows/ci.yml": dict(id=42),
            f"actions/workflows/ci.yml/runs?event={query}&per_page=2": dict(
                total_count=1, workflow_runs=[run]
            ),
            "pulls/27": dict(
                merged=True,
                merge_commit_sha=SHA,
                base=dict(ref="main", sha=BASE),
                head=dict(sha=HEAD),
            ),
            "actions/runs/12/attempts/1/jobs": dict(total_count=2, jobs=jobs),
            "actions/runs/12": dict(run),
        },
        run,
        jobs,
    )


@pytest.mark.parametrize("ref", [MAIN, TAG])
def test_only_matching_completed_evidence(ref):
    data, run, jobs = fixture(ref)
    check = ci["evidence"]
    assert check(data.__getitem__, REPO, SHA, ref, DIGEST) == 12
    assert not check(data.__getitem__, REPO, SHA, ref, "0" * 64)
    for obj, key, value in [
        (run, "event", "workflow_dispatch"),
        (run, "workflow_id", 41),
        (run, "conclusion", "failure"),
        (run, "head_sha", BASE),
        (run["head_repository"], "full_name", "fork/project"),
        (run["referenced_workflows"][0], "ref", "refs/heads/other"),
        (jobs[0], "conclusion", "skipped"),
        (jobs[1], "conclusion", "failure"),
        (data["actions/runs/12"], "run_attempt", 2),
    ]:
        old, obj[key] = obj[key], value
        assert not check(data.__getitem__, REPO, SHA, ref, DIGEST), key
        obj[key] = old


def test_merge_must_match_trial_and_actual_docker_execution():
    data, _, jobs = fixture(MAIN)
    trial = data[f"git/commits/{TESTED}"]
    for obj, key, value in [
        (trial["tree"], "sha", "different"),
        (trial, "parents", trial["parents"][::-1]),
        (data["pulls/27"], "merged", False),
        (data["pulls/27"], "merge_commit_sha", BASE),
        (jobs[0]["steps"][0], "conclusion", "skipped"),
    ]:
        old, obj[key] = obj[key], value
        assert not ci["evidence"](data.__getitem__, REPO, SHA, MAIN, DIGEST), key
        obj[key] = old


@pytest.mark.parametrize("case", ["outage", "squash", "missing", "ambiguous", "valid"])
def test_no_skip_output_on_incomplete_evidence(case, tmp_path, monkeypatch):
    data, run, _ = fixture(MAIN)
    output = tmp_path / "outputs"
    for key, value in dict(
        GITHUB_REPOSITORY=REPO,
        GITHUB_SHA=SHA,
        GITHUB_REF=MAIN,
        FINGERPRINT=DIGEST,
        GITHUB_OUTPUT=str(output),
    ).items():
        monkeypatch.setenv(key, value)
    if case == "outage":
        data.clear()
    if case == "squash":
        data[f"git/commits/{SHA}"]["parents"].pop()
    if case == "missing":
        run["referenced_workflows"] = None
    if case == "ambiguous":
        next(v for k, v in data.items() if "runs?" in k)["total_count"] = 2
    monkeypatch.setitem(ci["main"].__globals__, "get", data.__getitem__)
    ci["main"]()
    if case == "valid":
        assert output.read_text() == "reuse=true\n"
    else:
        assert not output.exists()
