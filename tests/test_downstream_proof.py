"""Synthetic GitHub REST responses for the downstream acceptance boundary."""

from copy import deepcopy
from types import SimpleNamespace

import pytest

from software_factory.downstream_policy import Hold
from software_factory.downstream_proof import verify_proof

_RUN = "actions/runs/501"
_JOBS = f"{_RUN}/attempts/2/jobs"
_LIST = "actions/runs?check_suite_id=310"
_SUCCESS = {"status": "completed", "conclusion": "success"}


def proof_fixture(policy, pr, check, merge):
    base, head = pr["base"], pr["head"]
    suite = check["check_suite"]["id"]
    pin = policy.factorylight_sha
    run = {
        **_SUCCESS,
        "id": 501,
        "run_attempt": 2,
        "check_suite_id": suite,
        "workflow_id": policy.workflow_id,
        "event": "pull_request",
        "path": ".github/workflows/factorylight-pr.yml",
        "repository": deepcopy(base["repo"]),
        "head_repository": deepcopy(head["repo"]),
        "head_sha": head["sha"],
        "pull_requests": [
            {"number": pr["number"], "head": deepcopy(head), "base": deepcopy(base)}
        ],
        "referenced_workflows": [
            {
                "path": f"hobrian3/factorylight/.github/workflows/verify-downstream.yml@{pin}",
                "sha": pin,
            }
        ],
    }
    repo = base["repo"]["full_name"]
    job = {
        **_SUCCESS,
        "id": 802,
        "run_id": run["id"],
        "run_attempt": 2,
        "head_sha": head["sha"],
        "check_run_url": f"https://api.github.com/repos/{repo}/check-runs/{check['id']}",
        "name": "verify / FactoryLight acceptance",
        "steps": [
            {**_SUCCESS, "number": 1, "name": "Set up job"},
            {
                **_SUCCESS,
                "number": 2,
                "name": f"FactoryLight verified {base['sha']} {head['sha']} {merge}",
            },
            {**_SUCCESS, "number": 4, "name": "Post Checkout"},
            {**_SUCCESS, "number": 5, "name": "Complete job"},
        ],
    }
    return {
        f"actions/runs?check_suite_id={suite}": {
            "total_count": 1,
            "workflow_runs": [deepcopy(run)],
        },
        _RUN: run,
        _JOBS: {"total_count": 1, "jobs": [job]},
    }


@pytest.fixture
def evidence():
    policy = SimpleNamespace(workflow_id=43, factorylight_sha="a" * 40)
    repo = {"id": 712, "full_name": "example/project"}
    merge = "d" * 40
    pr = {
        "number": 42,
        "base": {"ref": "main", "sha": "b" * 40, "repo": repo},
        "head": {"ref": "topic", "sha": "c" * 40, "repo": repo},
        "merge_commit_sha": merge,
    }
    check = {
        **_SUCCESS,
        "id": 662,
        "check_suite": {"id": 310},
        "name": "verify / FactoryLight acceptance",
        "head_sha": pr["head"]["sha"],
        "app": {"id": 15368},
    }
    api = proof_fixture(policy, pr, check, merge)

    def pages(path, key=None):
        return api[path][key]

    def verify():
        return verify_proof(api.__getitem__, pages, policy, pr, check, merge)

    return api, verify


@pytest.mark.parametrize("include_ref", [False, True])
def test_current_successful_rerun(evidence, include_ref):
    api, verify = evidence
    if include_ref:
        api[_RUN]["referenced_workflows"][0]["ref"] = "a" * 40
    assert verify() == {"run_id": 501, "attempt": 2, "job_id": 802}


@pytest.mark.parametrize(
    ("path", "value", "outcome"),
    [
        ("check_suite_id", 311, "blocked"),
        ("id", 502, "blocked"),
        ("workflow_id", 44, "blocked"),
        ("path", ".github/workflows/untrusted.yml", "blocked"),
        ("event", "pull_request_target", "blocked"),
        ("repository.full_name", "other/project", "blocked"),
        ("head_repository.id", 713, "blocked"),
        ("pull_requests", [], "blocked"),
        ("pull_requests.0.number", 41, "blocked"),
        ("pull_requests.0.base.sha", "e" * 40, "stale"),
        ("pull_requests.0.head.ref", "other", "stale"),
        ("head_sha", "e" * 40, "stale"),
        ("referenced_workflows", None, "blocked"),
        ("referenced_workflows.0.sha", "f" * 40, "blocked"),
        ("referenced_workflows.0.ref", "refs/heads/main", "blocked"),
        (
            "referenced_workflows.0.path",
            "hobrian3/factorylight/.github/workflows/verify-downstream.yml@main",
            "blocked",
        ),
        ("run_attempt", 3, "stale"),
        ("status", "in_progress", "waiting"),
        ("conclusion", "failure", "failed"),
        ("job.id", True, "blocked"),
        ("job.name", "FactoryLight acceptance", "blocked"),
        (
            "job.check_run_url",
            "https://api.github.com/repos/other/project/check-runs/662",
            "blocked",
        ),
        (
            "job.check_run_url",
            "https://api.github.com/repos/example/project/check-runs/1662",
            "blocked",
        ),
        ("job.run_attempt", 1, "stale"),
        ("job.run_id", 502, "blocked"),
        ("job.head_sha", "e" * 40, "stale"),
        ("job.conclusion", "skipped", "failed"),
        ("job.steps", None, "blocked"),
        ("job.steps.1.conclusion", "skipped", "failed"),
        ("job.steps.2.name", "Another command", "blocked"),
        ("job.steps.2.number", 1, "blocked"),
    ],
)
def test_reject_inconsistent_metadata(evidence, path, value, outcome):
    api, verify = evidence
    record = api[_JOBS]["jobs"][0] if path.startswith("job.") else api[_RUN]
    *parents, key = path.removeprefix("job.").split(".")
    for parent in parents:
        record = record[int(parent) if parent.isdigit() else parent]
    record[key] = value
    with pytest.raises(Hold) as error:
        verify()
    assert error.value.outcome == outcome
    assert error.value.reason


@pytest.mark.parametrize("sha", ["b", "c", "d"])
def test_reject_old_verification(evidence, sha):
    api, verify = evidence
    step = api[_JOBS]["jobs"][0]["steps"][1]
    step["name"] = step["name"].replace(sha * 40, "e" * 40)
    with pytest.raises(Hold) as error:
        verify()
    assert error.value.outcome == "stale"


@pytest.mark.parametrize("duplicate", ["run", "job", "marker"])
def test_reject_ambiguous_evidence(evidence, duplicate):
    api, verify = evidence
    jobs = api[_JOBS]["jobs"]
    if duplicate == "run":
        api[_LIST]["workflow_runs"].append(api[_RUN])
    elif duplicate == "job":
        jobs.append(deepcopy(jobs[0]))
    else:
        steps = jobs[0]["steps"]
        steps.insert(2, {**steps[1], "number": 3})
    with pytest.raises(Hold) as error:
        verify()
    assert error.value.outcome == "blocked"
