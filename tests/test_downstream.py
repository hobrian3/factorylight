"""Simulate GitHub, not the decision, transport contract, or final conditional write."""

import base64
import hashlib
import json
import time
from copy import deepcopy
from dataclasses import replace

import pytest
from test_downstream_checks import checks_fixture
from test_downstream_policy import BASE, HEAD, B, api, file

from software_factory import downstream as controller
from software_factory.downstream import Context, GitHub, Hold, reconcile, sweep
from software_factory.downstream_onboard import POLICY, RECONCILE, VERIFY, render
from software_factory.downstream_policy import parse_policy

PIN = "7" * 40
MERGE = "8" * 40
LANDED = "9" * 40
VARIABLE = "actions/variables/FACTORYLIGHT_MODE"
PATH = "docs/guides/double.md"


def content(path, data):
    return dict(
        type="file",
        path=path,
        size=len(data),
        encoding="base64",
        content=base64.b64encode(data).decode(),
    )


class Remote:
    def __init__(
        self,
        branch="main",
        repo_id=73,
        mode="merge",
        policy_mode="merge",
        n=1,
        path=PATH,
    ):
        repo = f"example/repo{repo_id}"
        self.context = Context(
            repo, repo_id, PIN, mode, "refs/heads/" + branch, BASE, 1, "pilot-bot"
        )
        self.repo = {"id": repo_id, "full_name": repo}
        self.branch = "branches/" + branch
        self.prefix = "repos/" + repo
        self.protected = render(PIN, branch)
        raw = (
            self.protected[POLICY]
            .replace(b"workflow_id = 0", b"workflow_id = 42")
            .replace(b"ownership_confirmed = false", b"ownership_confirmed = true")
            .replace(b'mode = "report"', f'mode = "{policy_mode}"'.encode())
        )
        self.protected[POLICY] = raw
        self.policy = parse_policy(raw)
        self.pr = dict(
            number=n,
            state="open",
            merged=False,
            draft=False,
            auto_merge=None,
            mergeable=True,
            mergeable_state="clean",
            user={"id": 13},
            base=dict(sha=BASE, ref=branch, repo=self.repo.copy()),
            head=dict(sha=HEAD, ref="developer", repo=self.repo.copy()),
            labels=[],
            merge_commit_sha=MERGE,
            changed_files=1,
            title="Only docs",
        )
        self.ref = f"pulls/{n}"
        self.files = [file(path)]
        checks, self.review = checks_fixture(self.policy, self.pr)
        self.routes = {
            **api(self.files),
            **checks,
            "": dict(
                self.repo,
                default_branch=branch,
                allow_merge_commit=True,
                archived=False,
            ),
            self.branch: dict(name=branch, protected=True, commit=dict(sha=BASE)),
            self.ref: self.pr,
            self.ref + "/files": self.files,
            VARIABLE: dict(name="FACTORYLIGHT_MODE", value=mode),
            "environments/factorylight-merge": dict(
                deployment_branch_policy=dict(
                    protected_branches=False, custom_branch_policies=True
                )
            ),
            "environments/factorylight-merge/deployment-branch-policies": dict(
                total_count=1, branch_policies=[dict(type="branch", name=branch)]
            ),
            "git/commits/" + MERGE: dict(
                sha=MERGE, tree=dict(sha=B), parents=[dict(sha=BASE), dict(sha=HEAD)]
            ),
        }
        for path in (VERIFY, RECONCILE):
            self.routes["actions/workflows/" + path.split("/")[-1]] = dict(
                path=path, state="active", id=42 if path == VERIFY else 43
            )
        for path, data in self.protected.items():
            oid = hashlib.sha1(
                b"blob %d\0" % len(data) + data, usedforsecurity=False
            ).hexdigest()
            for endpoint, value in self.routes.items():
                if endpoint.startswith("git/trees/"):
                    value["tree"].append(
                        dict(path=path, type="blob", mode="100644", sha=oid)
                    )
        self.bind(BASE)
        self.writes = []
        self.merges = []
        self.merger = dict(type="Bot", login="pilot-bot[bot]", id=77)
        self.loss = None
        self.before = lambda: None
        self.reads = 0
        self.scope = dict(total_count=1, repositories=[self.repo])
        self.peers = {n: self}
        self.active = self

    def bind(self, revision):
        for path, data in self.protected.items():
            self.routes[f"contents/{path}?ref={revision}"] = content(path, data)

    def __call__(self, endpoint, payload=None, *, method="POST"):
        if endpoint == "installation/repositories?per_page=2":
            self.reads += 1
            if self.reads == 2:
                self.before()
            return deepcopy(self.scope)
        if endpoint == "graphql":
            assert payload["variables"]["n"] == self.active.pr["number"]
            return dict(
                data=dict(
                    repository=dict(
                        databaseId=self.repo["id"],
                        pullRequest=deepcopy(self.active.review),
                    )
                )
            )
        assert endpoint == self.prefix or endpoint.startswith(self.prefix + "/")
        path = endpoint[len(self.prefix) :].lstrip("/")
        if payload is not None:
            assert method == "PUT" and path == self.active.ref + "/merge"
            self.writes.append(deepcopy(payload))
            assert payload == dict(
                sha=self.active.pr["head"]["sha"], merge_method="merge"
            )
            if self.loss == "before":
                raise ValueError("lost response")
            assert not self.active.pr["merged"]
            self.merges.append(self.active.pr["number"])
            self.active.pr.update(
                state="closed",
                merged=True,
                merge_commit_sha=LANDED,
                merged_by=self.merger,
            )
            self.active.routes["git/commits/" + LANDED] = dict(
                self.active.routes["git/commits/" + MERGE], sha=LANDED
            )
            self.routes[self.branch]["commit"]["sha"] = LANDED
            self.bind(LANDED)
            if self.loss == "after":
                raise ValueError("timeout")
            if self.loss == "cancel":
                raise KeyboardInterrupt
            return dict(merged=True, sha=LANDED)
        if "per_page=" in path:
            assert path.endswith("per_page=100&page=1")
            path = path[: -len("?per_page=100&page=1")]
        if path == "pulls?state=open&sort=created&direction=asc":
            return [dict(number=n) for n, p in self.peers.items() if not p.pr["merged"]]
        if path.startswith("pulls/"):
            self.active = self.peers[int(path.split("/")[1])]
        source = (
            self
            if path.startswith(("contents/", "actions/variables/", "environments/"))
            or path == self.branch
            else self.active
        )
        return deepcopy(source.routes[path])

    def runner(self):
        return GitHub(self.context)


@pytest.fixture
def remote(monkeypatch):
    server = Remote()
    monkeypatch.setattr(controller.github, "api", server)
    return server


@pytest.fixture
def personal(remote, monkeypatch):
    settings = remote.routes[remote.branch + "/protection"][
        "required_pull_request_reviews"
    ]
    del settings["bypass_pull_request_allowances"]
    empty = dict(totalCount=0, nodes=[], pageInfo=dict(hasNextPage=False))
    rule = dict(
        id="rule-1",
        pattern="main",
        isAdminEnforced=True,
        requiresApprovingReviews=True,
        requiredApprovingReviewCount=0,
        dismissesStaleReviews=True,
        requiresCodeOwnerReviews=False,
        requireLastPushApproval=False,
        allowsDeletions=False,
        allowsForcePushes=False,
        bypassPullRequestAllowances=empty,
        bypassForcePushAllowances=deepcopy(empty),
    )
    repo = dict(
        databaseId=remote.repo["id"],
        owner={"__typename": "User"},
        ref=dict(
            name="main",
            prefix="refs/heads/",
            target=dict(oid=BASE),
            branchProtectionRule=rule,
        ),
    )
    response = dict(data=dict(repository=repo))
    calls = []

    def request(endpoint, payload=None, **kwargs):
        if endpoint == "graphql" and "branchProtectionRule" in payload["query"]:
            assert payload["variables"] == dict(
                owner="example", name="repo73", ref="refs/heads/main"
            )
            calls.append(remote.reads)
            return deepcopy(response)
        return remote(endpoint, payload, **kwargs)

    monkeypatch.setattr(controller.github, "api", request)
    return settings, response, repo, rule, calls


@pytest.mark.parametrize("mode", ["report", "merge"])
def test_personal_rule_proof(remote, personal, mode):
    settings, _, _, rule, calls = personal
    settings["dismiss_stale_reviews"] = rule["dismissesStaleReviews"] = False
    remote.context = replace(remote.context, mode=mode)
    remote.routes[VARIABLE]["value"] = mode
    row = reconcile(remote.runner(), 1)
    assert row["outcome"] == ("merged" if mode == "merge" else "eligible")
    assert row["branch_rule_id"] == rule["id"]
    assert calls == ([1, 2] if mode == "merge" else [1])
    assert len(remote.writes) == int(mode == "merge")


@pytest.mark.parametrize("value", [None, {}, {"apps": [1], "teams": [], "users": []}])
def test_personal_rule_never_overrides_rest(remote, personal, value):
    settings, _, _, _, calls = personal
    settings["bypass_pull_request_allowances"] = value
    assert reconcile(remote.runner(), 1)["outcome"] == "blocked"
    assert not remote.writes and not calls


@pytest.mark.parametrize(
    "field,value",
    [
        ("errors", [{"message": "permission denied"}]),
        ("databaseId", 74),
        ("owner", {"__typename": "Organization"}),
        ("ref", None),
        ("ref.name", "other"),
        ("ref.prefix", "refs/tags/"),
        ("ref.target.oid", HEAD),
        ("ref.branchProtectionRule", None),
        ("rule.id", ""),
        ("rule.pattern", "*"),
        ("rule.isAdminEnforced", False),
        ("rule.requiresApprovingReviews", False),
        ("rule.requiredApprovingReviewCount", False),
        ("rule.requiredApprovingReviewCount", 1),
        ("rule.dismissesStaleReviews", False),
        ("rule.requiresCodeOwnerReviews", True),
        ("rule.requireLastPushApproval", True),
        ("rule.allowsForcePushes", True),
        ("rule.allowsDeletions", True),
        ("rule.bypassPullRequestAllowances", None),
        ("rule.bypassPullRequestAllowances.totalCount", False),
        ("rule.bypassPullRequestAllowances.totalCount", 1),
        ("rule.bypassPullRequestAllowances.nodes", [{"id": "bypass"}]),
        ("rule.bypassForcePushAllowances.pageInfo.hasNextPage", True),
        ("rule.bypassForcePushAllowances", {}),
    ],
)
def test_personal_proof_fails_closed_on_final_read(remote, personal, field, value):
    _, response, repo, rule, calls = personal

    def change():
        obj = response if field == "errors" else {**repo, "rule": rule}
        if field in repo:
            obj = repo
        *parents, key = field.split(".")
        for parent in parents:
            obj = obj[parent]
        obj[key] = value

    remote.before = change
    assert reconcile(remote.runner(), 1)["outcome"] in {"blocked", "stale"}
    assert calls == [1, 2] and not remote.writes


def test_personal_same_rule_lower_approval_count(remote, personal):
    settings, _, _, rule, calls = personal
    settings["required_approving_review_count"] = rule[
        "requiredApprovingReviewCount"
    ] = 1
    remote.review["reviewDecision"] = "APPROVED"
    user = dict(id=14, login="alice", type="User")
    remote.routes["pulls/1/reviews"] = [
        dict(state="APPROVED", commit_id=HEAD, user=user, author_association="MEMBER")
    ]
    remote.routes["collaborators/alice/permission"] = dict(
        user=user, permission="write"
    )

    def lower():
        settings["required_approving_review_count"] = rule[
            "requiredApprovingReviewCount"
        ] = 0

    remote.before = lower
    assert reconcile(remote.runner(), 1)["outcome"] == "stale"
    assert calls == [1, 2] and not remote.writes


def test_personal_same_rule_dropped_required_check(remote, personal):
    required = remote.routes[remote.branch + "/protection"]["required_status_checks"]

    def remove_application_ci():
        required["contexts"].pop()
        required["checks"].pop()

    remote.before = remove_application_ci
    assert reconcile(remote.runner(), 1)["outcome"] == "stale"
    assert not remote.writes


def test_personal_rule_replacement(remote, personal):
    _, _, _, rule, _ = personal
    remote.before = lambda: rule.update(id="rule-2")
    assert reconcile(remote.runner(), 1)["outcome"] == "stale"
    assert not remote.writes


@pytest.mark.parametrize(
    "variable,protected,expected",
    [
        ("report", "report", "eligible"),
        ("merge", "report", "eligible"),
        ("report", "merge", "eligible"),
        ("merge", "merge", "merged"),
    ],
)
@pytest.mark.parametrize("branch", ["main", "trunk"])
def test_both_grants_and_idempotent_restart(
    monkeypatch, branch, variable, protected, expected
):
    s = Remote(branch, mode=variable, policy_mode=protected)
    monkeypatch.setattr(controller.github, "api", s)
    [row] = sweep(s.runner())
    assert row["outcome"] == expected and row["attempt"] == 2 and row["head"] == HEAD
    assert row["base"] == BASE and row["test_merge"] == MERGE and row["job_id"] == 802
    if expected == "merged":
        assert row["landed"] == LANDED and sweep(s.runner()) == []
        assert s.merges == [1]
    assert len(s.writes) == int(expected == "merged")


@pytest.mark.parametrize(
    "mutation,expected",
    [
        (lambda s: s.pr.update(draft=True), "human_review"),
        (lambda s: s.pr.update(labels=[dict(name="HOLD")]), "human_review"),
        (lambda s: s.pr.update(mergeable=False), "human_review"),
        (lambda s: s.pr.update(mergeable_state="behind"), "stale"),
        (lambda s: s.pr["head"].update(ref="factory/paused"), "human_review"),
        (lambda s: s.pr["head"]["repo"].update(id=99), "human_review"),
        (lambda s: s.pr.update(auto_merge={"method": "merge"}), "human_review"),
        (lambda s: s.pr.update(changed_files=2), "blocked"),
        (lambda s: s.pr.update(mergeable=None), "waiting"),
        (lambda s: s.scope.update(total_count=2), "blocked"),
        (lambda s: s.routes[VARIABLE].update(value="report"), "blocked"),
        (
            lambda s: s.routes[
                "environments/factorylight-merge/deployment-branch-policies"
            ]["branch_policies"][0].update(type="tag"),
            "blocked",
        ),
        (
            lambda s: s.routes["actions/workflows/factorylight-pr.yml"].update(
                state="disabled_manually"
            ),
            "blocked",
        ),
        (
            lambda s: s.routes[f"contents/{VERIFY}?ref={BASE}"].update(content=""),
            "blocked",
        ),
        (lambda s: s.routes["git/commits/" + MERGE]["parents"].reverse(), "stale"),
        (
            lambda s: s.routes[f"commits/{HEAD}/check-runs?filter=all"]["check_runs"][
                0
            ].update(conclusion="failure"),
            "failed",
        ),
        (
            lambda s: s.routes[f"commits/{HEAD}/check-runs?filter=all"]["check_runs"][
                1
            ].update(conclusion="cancelled"),
            "failed",
        ),
        (lambda s: s.routes["actions/runs/501"].update(run_attempt=3), "stale"),
        (lambda s: s.routes["actions/runs/501"]["repository"].update(id=74), "blocked"),
        (
            lambda s: s.routes["branches/main/protection"].update(
                enforce_admins=dict(enabled=False)
            ),
            "blocked",
        ),
        (
            lambda s: s.routes.update(
                {"rules/branches/main": [dict(type="merge_queue")]}
            ),
            "blocked",
        ),
        (lambda s: s.review.update(reviewDecision="CHANGES_REQUESTED"), "human_review"),
    ],
)
def test_final_reread_catches_changes(remote, mutation, expected):
    remote.before = lambda: mutation(remote)
    row = reconcile(remote.runner(), 1)
    assert (
        row["outcome"] == expected
        and row["reason"]
        and row["owner"]
        and row["next_step"]
    )
    assert remote.reads == 2 and not remote.writes


@pytest.mark.parametrize("change", ["hold", "retarget", "swap", "foreign"])
def test_last_pr_read(remote, monkeypatch, change):
    def mutate(endpoint, *args, **kwargs):
        response = remote(endpoint, *args, **kwargs)
        if remote.reads == 2 and endpoint.endswith("/actions/runs/501"):
            if change == "hold":
                remote.pr["labels"] = [{"name": "hold"}]
            elif change == "retarget":
                remote.pr["base"]["ref"] = "other"
            elif change == "foreign":
                remote.pr["head"]["ref"] = "factory/another"
            else:
                remote.pr["merge_commit_sha"] = "f" * 40
        return response

    monkeypatch.setattr(controller.github, "api", mutate)
    assert reconcile(remote.runner(), 1)["outcome"] in ("human_review", "stale")
    assert not remote.writes


@pytest.mark.parametrize("field,value", [("mode", "120000"), ("sha", "a" * 40)])
def test_protected_tree_identity(remote, field, value):
    for endpoint, data in remote.routes.items():
        if endpoint.startswith("git/trees/"):
            for entry in data["tree"]:
                if entry["path"] == POLICY:
                    entry[field] = value
    assert reconcile(remote.runner(), 1)["outcome"] == "blocked"
    assert not remote.writes


def test_changed_policy_or_reservation(remote):
    def reserve():
        remote.protected[POLICY] = remote.protected[POLICY].replace(
            b"reserved_prs = []", b"reserved_prs = [1]"
        )
        remote.bind(BASE)

    remote.before = reserve
    assert reconcile(remote.runner(), 1)["outcome"] == "human_review"
    assert not remote.writes


@pytest.mark.parametrize(
    "loss,expected", [("before", "uncertain"), ("after", "merged")]
)
def test_lost_reply(remote, loss, expected):
    remote.loss = loss
    assert reconcile(remote.runner(), 1)["outcome"] == expected
    assert len(remote.writes) == 1
    if loss == "after":
        assert not sweep(remote.runner()) and len(remote.writes) == 1


@pytest.mark.parametrize("budget", ["calls", "time"])
def test_reserve_confirmation_before_submission(remote, budget, monkeypatch):
    runner = remote.runner()
    runner.calls = 397 if budget == "calls" else 0
    if budget == "time":
        runner.deadline = time.monotonic() + 60
    with pytest.raises(Hold, match="confirmation"):
        runner.merge(1, HEAD)
    assert not remote.writes


@pytest.mark.parametrize(
    "actor", [None, {"type": "Bot", "login": "other[bot]", "id": 77}]
)
def test_lost_response_needs_expected_merger(remote, actor):
    remote.merger = actor
    remote.loss = "after"
    assert reconcile(remote.runner(), 1)["outcome"] == "uncertain"
    assert len(remote.writes) == 1


def test_cancel_then_fresh_runner(remote):
    remote.loss = "cancel"
    with pytest.raises(KeyboardInterrupt):
        sweep(remote.runner())
    assert sweep(remote.runner()) == [] and remote.merges == [1]


def test_sweep_continues_and_invalidates_other_pr(remote):
    remote.pr["draft"] = True
    remote.peers.update(
        {2: Remote(n=2, path="auth/login.py"), 3: Remote(n=3), 4: Remote(n=4)}
    )
    rows = sweep(remote.runner())
    assert [r["outcome"] for r in rows] == [
        "human_review",
        "human_review",
        "merged",
        "stale",
    ]
    assert "auth/login.py" in rows[1]["reason"] and remote.merges == [3]


def test_bounded_fair_pages(remote, monkeypatch):
    ids = list(range(1, 104))

    def get(path):
        page = int(path.split("page=")[-1])
        return [dict(number=n) for n in ids[(page - 1) * 100 : page * 100]]

    runner = remote.runner()
    runner.context = replace(remote.context, sequence=102)
    monkeypatch.setattr(runner, "get", get)
    monkeypatch.setattr(
        controller, "reconcile", lambda api, n: dict(pr=n, outcome="waiting")
    )
    assert [r["pr"] for r in sweep(runner)] == [102, 103, 1, 2, 3]
    with pytest.raises(Hold, match="Incomplete"):
        monkeypatch.setattr(runner, "get", lambda path: dict(total_count=2, jobs=[{}]))
        runner.pages("test", "jobs")


def test_rate_limit_and_budget(remote, monkeypatch):
    def throttle(endpoint, *args, **kwargs):
        raise ValueError("sensitive error")

    runner = remote.runner()
    monkeypatch.setattr(controller.github, "api", throttle)
    row = reconcile(runner, 1)
    assert row["outcome"] == "blocked" and "sensitive" not in json.dumps(row)
    runner.deadline = time.monotonic() - 1
    assert reconcile(runner, 1)["outcome"] == "blocked" and not remote.writes


def prior(remote, conclusion="success"):
    remote.context = replace(remote.context, sequence=2)
    remote.routes["actions/workflows/factorylight-reconcile.yml/runs"] = dict(
        workflow_runs=[
            dict(
                id=91,
                run_number=1,
                run_attempt=1,
                head_branch="main",
                head_sha=BASE,
                event="schedule",
                status="completed",
                conclusion=conclusion,
            )
        ]
    )
    remote.routes["actions/runs/91/attempts/1/jobs"] = dict(
        total_count=1, jobs=[dict(name="reconcile", conclusion=conclusion)]
    )


@pytest.mark.parametrize("conclusion", ["failure", "cancelled", "timed_out", None])
def test_restart_unconfirmed_put(remote, conclusion):
    remote.loss = "before"
    assert reconcile(remote.runner(), 1)["outcome"] == "uncertain"
    prior(remote, conclusion)
    remote.loss = None
    with pytest.raises(Hold):
        controller.hosted_sweep(remote.runner(), "schedule")
    assert len(remote.writes) == 1
    remote.context = replace(remote.context, mode="report")
    remote.routes[VARIABLE]["value"] = "report"
    assert (
        controller.hosted_sweep(remote.runner(), "workflow_dispatch")[0]["outcome"]
        == "eligible"
    )
    assert len(remote.writes) == 1


def test_coalesced_run_without_jobs(remote):
    prior(remote)
    remote.context = replace(remote.context, sequence=3)
    runs = remote.routes["actions/workflows/factorylight-reconcile.yml/runs"][
        "workflow_runs"
    ]
    runs.append(
        dict(
            id=92,
            run_number=2,
            run_attempt=1,
            status="completed",
            conclusion="cancelled",
        )
    )
    remote.routes["actions/runs/92/attempts/1/jobs"] = dict(total_count=0, jobs=[])
    assert (
        controller.hosted_sweep(remote.runner(), "schedule")[0]["outcome"] == "merged"
    )
    assert len(remote.writes) == 1


@pytest.mark.parametrize(
    "change",
    [
        dict(run_attempt=2),
        dict(run_number=0),
        dict(head_branch="other"),
        dict(status="in_progress"),
        dict(event="pull_request"),
    ],
)
def test_untrusted_controller_predecessor(remote, change):
    prior(remote)
    remote.routes["actions/workflows/factorylight-reconcile.yml/runs"]["workflow_runs"][
        0
    ].update(change)
    with pytest.raises(Hold):
        controller.hosted_sweep(remote.runner(), "workflow_dispatch")
    assert not remote.writes


def test_action_environment_and_summary(remote, tmp_path, monkeypatch, capsys):
    prior(remote)
    c = remote.context
    env = dict(
        GITHUB_REPOSITORY=c.repo,
        GITHUB_REPOSITORY_ID=str(c.repository_id),
        GITHUB_REF=c.ref,
        GITHUB_API_URL="https://api.github.com",
        GITHUB_EVENT_NAME="workflow_run",
        GITHUB_WORKFLOW_REF=f"{c.repo}/{RECONCILE}@{c.ref}",
        GITHUB_JOB="reconcile",
        GITHUB_WORKFLOW_SHA=BASE,
        GITHUB_RUN_NUMBER="2",
        GITHUB_RUN_ATTEMPT="1",
        FACTORYLIGHT_APP_SLUG="pilot-bot",
        FACTORYLIGHT_ACTION_REF=PIN,
        FACTORYLIGHT_ACTION_REPOSITORY="hobrian3/factorylight",
        FACTORYLIGHT_PIN=PIN,
        FACTORYLIGHT_MODE="merge",
        GH_TOKEN="ghs_simulation",
        GITHUB_STEP_SUMMARY=str(tmp_path / "summary"),
    )
    for key, value in env.items():
        monkeypatch.setenv(key, value)
    for key, value in [
        ("GITHUB_RUN_ATTEMPT", "2"),
        ("GITHUB_REF", "refs/heads/topic"),
        ("FACTORYLIGHT_MODE", "MERGE"),
        ("FACTORYLIGHT_APP_SLUG", ""),
        ("GITHUB_WORKFLOW_REF", "other"),
        ("GITHUB_EVENT_NAME", "pull_request_target"),
        ("FACTORYLIGHT_ACTION_REF", "main"),
        ("GH_TOKEN", "ghp_simulation"),
    ]:
        with pytest.raises(Hold):
            Context.runner(dict(env, **{key: value}))
    assert controller.main() == 0
    summary = (tmp_path / "summary").read_text()
    stdout = capsys.readouterr().out
    assert "ghs_simulation" not in stdout + summary and HEAD in summary
    assert json.loads(stdout)["decisions"][0]["outcome"] == "merged"
