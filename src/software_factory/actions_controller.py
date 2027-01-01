"""Built-in job adapter. Decisions and independent proof use downstream.assess_pr."""

import hashlib
import json
import os
import re
from pathlib import Path
from urllib.parse import quote

from . import actions_policy, host_github, host_policy
from . import downstream as d
from .downstream import Hold, require, result
from .downstream_checks import digest
from .downstream_onboard import RECONCILE, VERIFY, render_actions


class Client(host_github.Client):
    def __init__(self, context, token, run_id):
        d.GitHub.__init__(self, context)
        require(re.fullmatch(r"ghs_[A-Za-z0-9_.-]+", token), "Require the job token")
        self._token = token
        self.run_id = d.number(run_id)
        self._gh = False
        self.rule = None
        self.write = None

    def get(self, path):
        branch = quote(self.context.ref.removeprefix("refs/heads/"), safe="")
        if path == f"branches/{branch}/protection":
            require(self.rule is not None, "Missing effective rule")
            return self.rule
        return super().get(path)

    def _authorize(self, method, route, payload):
        require(
            self.context.mode == "merge" and self.write == (method, route, payload),
            "No authority for this operation",
        )
        self.write = None

    def reserve(self, record):
        head, n = record["head"], record["pr"]
        name = f"factorylight/attempt-{n}"

        def reservations():
            return [
                row
                for row in self.pages(f"commits/{head}/statuses")
                if row["context"].casefold() == name
            ]

        require(
            not reservations(),
            "Prior attempt on this head. Reconcile manually before a new revision",
            "uncertain",
        )
        route = f"statuses/{head}"
        # Success refers only to recording the attempt. This is never a required check.
        data = dict(
            context=name,
            state="success",
            description=f"Attempt recorded, not acceptance: {digest(record)}",
            target_url=f"https://github.com/{self.context.repo}/actions/runs/{self.run_id}",
        )
        self.write = ("POST", route, data)
        saved = self.request(f"{self.prefix}/{route}", data)
        rows = reservations()
        require(
            len(rows) == 1
            and d.number(saved["id"]) == rows[0]["id"]
            and all(rows[0][key] == value for key, value in data.items()),
            "Could not confirm the unique attempt receipt",
            "uncertain",
        )
        return saved["id"]


def assess(api, n, record):
    base, policy = actions_policy.authority(api, record)
    pr = api.get(f"pulls/{n}")
    managed = pr["head"]["ref"].startswith("factory/")
    decision = d.assess_pr(
        api,
        n,
        record,
        base,
        policy,
        api.context.mode,
        {},
        managed=managed,
        scope=host_policy.scope,
    )
    if managed:
        from .actions_handoff import verify

        verify(api, api.get(f"pulls/{n}"), policy, record)
    return decision


_INVALID = (ValueError, TypeError, KeyError, AttributeError, IndexError, OverflowError)


def reconcile(api, n):
    record = dict(pr=d.number(n), controller_run=api.run_id)
    phase = "read"
    try:
        decision = assess(api, n, record)
        policy, tree, branch = decision
        if policy.mode != "merge" or api.context.mode != "merge":
            return result(record, "eligible", "Report only. No write")
        fresh = dict(pr=n, controller_run=api.run_id)
        require(
            assess(api, n, fresh) == decision and fresh == record,
            "Decision changed during reassessment",
            "stale",
        )
        phase = "reserve"
        receipt = api.reserve(record)
        record["receipt"] = receipt
        phase = "read"
        latest = d.open_pr(
            api, n, policy, record["base"], {}, managed=branch.startswith("factory/")
        )
        if "worker" in record:
            from .actions_handoff import verify

            final = {}
            verify(api, latest, policy, final)
            require(
                final["worker"] == record["worker"],
                "Worker authorization changed",
                "stale",
            )
            latest = d.open_pr(api, n, policy, record["base"], {}, managed=True)
            require(
                hashlib.sha256(latest["body"].encode()).hexdigest()
                == record["worker"]["body_sha256"],
                "Worker PR body changed",
                "stale",
            )
        require(
            latest["head"]["sha"] == record["head"]
            and latest["head"]["ref"] == branch
            and latest["user"]["id"] == record["author_id"]
            and latest["merge_commit_sha"] == record["test_merge"]
            and latest["mergeable_state"] == "clean"
            and actions_policy.active(api) == record["controller_id"]
            and d.tip(api, policy.base) == record["base"],
            "PR, authorization or base changed",
            "stale",
        )
        phase = "merge"
        api.write = (
            "PUT",
            f"pulls/{n}/merge",
            {"sha": record["head"], "merge_method": "merge"},
        )
        reply = api.merge(n, record["head"])
        require(reply["merged"] is True, "Missing merge acknowledgement", "uncertain")
        d.confirm(api, n, record, tree, reply, actor_id=41898282)
        return result(record, "merged", "Acknowledged and confirmed the exact merge")
    except Hold as exc:
        if phase != "merge":
            if exc.code == "reviewer":
                return dict(
                    result(record, "human_review", exc.reason), owner="reviewer"
                )
            return result(record, exc.outcome, exc.reason)
    except host_github.AccessDenied:
        if phase == "read":
            return result(
                record, "blocked", "Job token cannot read required GitHub evidence"
            )
    except host_github.Error:
        if phase == "read":
            return result(
                dict(record, transient=True),
                "waiting",
                "Temporary GitHub read failure or quota",
            )
    except _INVALID:
        if phase == "read":
            return result(
                record,
                "blocked",
                "Invalid protected policy or incomplete GitHub evidence",
            )
    # A shared bot and a landed tree cannot attribute a lost response to this run.
    try:
        pr = api.get(f"pulls/{n}")
        if pr["merged"] is True:
            record["observed_landed"] = d.sha(pr["merge_commit_sha"])
            if pr["merged_by"]["id"] != 41898282:
                return dict(
                    result(record, "uncertain", "Another actor merged this PR"),
                    outcome="external",
                )
    except (Hold, *_INVALID):
        pass
    return result(
        record, "uncertain", "Unknown write outcome. Do not resubmit this head"
    )


def sweep(api, priority=None):
    pulls = api.pages("pulls?state=open&sort=created&direction=asc")
    ids = [d.number(pr["number"]) for pr in pulls]
    require(len(ids) == len(set(ids)), "Unstable PR list")
    if not ids:
        record = {}
        actions_policy.authority(api, record)
        return [result(record, "waiting", "No open PRs")]
    # Fixed-size rounds, independent of the growing queue length. Reserve the
    # first slot for recovery even under a continuous stream of completions.
    start = ((api.context.sequence - 1) % 1100) % len(ids)
    order = ids[start:] + ids[:start]
    if priority in order[1:]:
        order.remove(priority)
        order.insert(1, priority)
    rows = []
    for n in order[:5]:
        row = reconcile(api, n)
        rows.append(row)
        if row["outcome"] in ("merged", "external", "uncertain"):
            break
    return rows


def recovery(api, event):
    """Only a fresh manual report may reset an interrupted controller chain."""
    c = api.context
    if c.mode == "report" and (event == "workflow_dispatch" or c.sequence == 1):
        return
    reason = "Inspect interrupted writes, then dispatch a new manual report"
    runs = api.get(
        "actions/workflows/factorylight-reconcile.yml/runs?per_page=100&page=1"
    )["workflow_runs"]
    for sequence in range(c.sequence - 1, max(0, c.sequence - 11), -1):
        previous = [run for run in runs if run["run_number"] == sequence]
        require(len(previous) == 1, reason)
        run = previous[0]
        require(run["status"] == "completed" and run["run_attempt"] == 1, reason)
        jobs = api.pages(f"actions/runs/{d.number(run['id'])}/attempts/1/jobs", "jobs")
        if not jobs and run["conclusion"] == "cancelled":
            continue
        branch = c.ref.removeprefix("refs/heads/")
        require(
            run["conclusion"] == "success"
            and run["head_branch"] == branch
            and run["event"] in ("workflow_run", "workflow_dispatch", "schedule")
            and [j["name"] for j in jobs if j["conclusion"] == "success"]
            in (["merge"], ["report"])
            and d.content(api, RECONCILE, d.sha(run["head_sha"]))
            == render_actions(c.pin, branch)[RECONCILE],
            reason,
        )
        return
    raise Hold("blocked", reason)


def trigger(api, event, payload):
    c = api.context
    run = api.get(f"actions/runs/{api.run_id}")
    require(
        run["id"] == api.run_id
        and run["event"] == event
        and run["run_attempt"] == 1
        and run["repository"]["id"] == c.repository_id
        and run["run_number"] == c.sequence
        and run["workflow_id"] == actions_policy.active(api)
        and run["head_sha"] == c.workflow_sha
        and "refs/heads/" + run["head_branch"] == c.ref,
        "Controller run identity changed",
    )
    if event == "workflow_dispatch" and c.mode == "report":
        actor = run["actor"]
        require(
            actor["type"] == "User"
            and actor["login"].casefold() == c.repo.split("/")[0].casefold(),
            "Only the personal repository owner can dispatch a recovery report",
        )
    if event != "workflow_run":
        return None
    # The event supplies a lookup key, not authority or a check result.
    source_id = d.number(payload["workflow_run"]["id"])
    source = api.get(f"actions/runs/{source_id}")
    caller = api.get("actions/workflows/factorylight-pr.yml")
    require(
        source["id"] == source_id
        and source["repository"]["id"] == c.repository_id
        and source["event"] == "pull_request"
        and source["status"] == "completed"
        and source["workflow_id"] == d.number(caller["id"])
        and caller["path"] == VERIFY
        and caller["state"] == "active"
        and source["path"] == VERIFY
        and source["run_attempt"] == payload["workflow_run"]["run_attempt"],
        "Discard stale or unrelated workflow completion",
        "stale",
    )
    prs = source["pull_requests"]
    if (
        len(prs) == 1
        and prs[0]["head"]["sha"] == source["head_sha"]
        and prs[0]["base"]["repo"]["id"] == c.repository_id
    ):
        return d.number(prs[0]["number"])
    return None


def main():
    env = os.environ
    recovered = False
    try:
        context = d.Context.runner(env, builtin=True)
        token = env.pop("FACTORYLIGHT_JOB_TOKEN")
        require(
            env["GITHUB_JOB"] == env["FACTORYLIGHT_MODE"]
            and env["GITHUB_SHA"] == env["FACTORYLIGHT_WORKFLOW_SHA"],
            "Require the protected job and current caller",
        )
        api = Client(context, token, int(env["GITHUB_RUN_ID"]))
        event = env["GITHUB_EVENT_NAME"]
        recovery(api, event)
        resetting = context.mode == "report" and event == "workflow_dispatch"
        recovered = not resetting
        priority = trigger(
            api, event, json.loads(Path(env["GITHUB_EVENT_PATH"]).read_bytes())
        )
        rows = sweep(api, priority)
        if resetting:
            # PR-level stale decisions can precede any protected control reads.
            # Require independent current authority even for an empty sweep.
            actions_policy.authority(api, {})
            recovered = all(
                row["outcome"] not in ("blocked", "uncertain")
                and not row.get("transient")
                for row in rows
            )
    except Hold as exc:
        rows = [result({}, exc.outcome, exc.reason)]
    except host_github.AccessDenied:
        rows = [result({}, "blocked", "Missing job token read permission")]
    except host_github.Error:
        rows = [result({}, "waiting", "Retry GitHub reads on the next sweep")]
    except (OSError, *_INVALID):
        rows = [result({}, "blocked", "Check protected workflow and job identity")]
    print(json.dumps(rows, sort_keys=True))
    with Path(env["GITHUB_STEP_SUMMARY"]).open("a") as out:
        print("### FactoryLight decisions", file=out)
        for row in rows:
            print(
                f"- #{row.get('pr', '—')} **{row['outcome']}**: {row['reason']}. {row['owner']}: {row['next_step']}",
                file=out,
            )
            for key in (
                "repository_id",
                "workflow_id",
                "base",
                "head",
                "test_merge",
                "run_id",
                "attempt",
                "receipt",
                "landed",
            ):
                if key in row:
                    print(f"  {key}: `{row[key]}`", file=out)
    return int(
        not recovered
        or any(
            row["outcome"] == "uncertain"
            or ("pr" not in row and row["outcome"] == "blocked")
            for row in rows
        )
    )
