"""Find matching hosted Docker checks. Never read PR artifacts or execute PR output."""

import json
import os
import re
import subprocess


def get(path):
    return json.loads(
        subprocess.check_output(
            ["gh", "api", f"repos/{os.environ['GITHUB_REPOSITORY']}/{path}"],
            timeout=10,
        )
    )


def successful(job):
    return job["status"] == "completed" and job["conclusion"] == "success"


def evidence(api, repo, sha, ref, fingerprint):
    """Return a run ID only for a verified merge or its exact release tag."""
    if not re.fullmatch(r"[a-f0-9]{64}", fingerprint):
        return None
    main = ref == "refs/heads/main"
    if main:
        merged = api(f"git/commits/{sha}")
        base, head = [p["sha"] for p in merged["parents"]]
        query = f"event=pull_request&head_sha={head}"
    elif ref.startswith("refs/tags/v"):
        head = sha
        query = f"event=push&branch=main&head_sha={sha}"
    else:
        return None

    # Do not search past a failure, a pending run or an ambiguous result.
    runs = api(f"actions/workflows/ci.yml/runs?{query}&per_page=2")
    if runs["total_count"] != 1:
        return None
    (run,) = runs["workflow_runs"]
    if not (
        successful(run)
        and run["event"] == ("pull_request" if main else "push")
        and run["repository"]["full_name"]
        == run["head_repository"]["full_name"]
        == repo
        and run["head_sha"] == head
        and run["path"] == ".github/workflows/ci.yml"
        and run["workflow_id"] == api("actions/workflows/ci.yml")["id"]
    ):
        return None

    # The run's head_sha is the topic tip, NOT the tested merge. GitHub
    # resolves a local reusable workflow at the caller's actual commit.
    (proof,) = run["referenced_workflows"]
    tested = proof["sha"]
    if proof["path"] != f"{repo}/.github/workflows/receipt.yml@{tested}":
        return None
    if main:
        match = re.fullmatch(r"refs/pull/([0-9]+)/merge", proof["ref"])
        if not match or not re.fullmatch(r"[a-f0-9]{40}|[a-f0-9]{64}", tested):
            return None
        pr = api(f"pulls/{match[1]}")
        trial = api(f"git/commits/{tested}")
        if not (
            pr["merged"] is True
            and pr["merge_commit_sha"] == sha
            and pr["base"]["ref"] == "main"
            and pr["base"]["sha"] == base
            and pr["head"]["sha"] == head
            and trial["tree"]["sha"] == merged["tree"]["sha"]
            and [p["sha"] for p in trial["parents"]] == [base, head]
        ):
            return None
    elif (
        tested != sha
        or proof["ref"] != "refs/heads/main"
        or run["head_branch"] != "main"
    ):
        return None

    path = f"actions/runs/{run['id']}"
    result = api(f"{path}/attempts/{run['run_attempt']}/jobs")
    jobs = {j["name"]: j for j in result["jobs"]}
    if not (
        result["total_count"] == len(result["jobs"]) == 2
        and set(jobs) == {"verify", f"receipt / docker-{fingerprint}"}
        and all(successful(j) for j in jobs.values())
    ):
        return None
    if main and not any(
        s["name"].startswith("Docker integration,") and successful(s)
        for s in jobs["verify"]["steps"]
    ):
        return None
    latest = api(path)
    if latest["run_attempt"] == run["run_attempt"] and successful(latest):
        return run["id"]
    return None


def main():
    env = os.environ
    try:
        run = evidence(
            get,
            env["GITHUB_REPOSITORY"],
            env["GITHUB_SHA"],
            env["GITHUB_REF"],
            env["FINGERPRINT"],
        )
    except (
        KeyError,
        TypeError,
        ValueError,
        AttributeError,
        OSError,
        subprocess.SubprocessError,
    ):
        run = None
    if type(run) is not int:
        print("No matching evidence. Run Docker integration.")
        return
    print(f"Reuse Docker integration from Factory CI run {run}")
    with open(env["GITHUB_OUTPUT"], "a") as output:
        print("reuse=true", file=output)


if __name__ == "__main__":
    main()
