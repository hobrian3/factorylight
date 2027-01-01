"""Exercise Actions reconciliation with real policy, tree, check and landing proof."""

import hashlib
from copy import deepcopy
from dataclasses import replace

import pytest
from test_downstream import BASE, HEAD, LANDED, PATH, PIN, Remote
from test_downstream_onboard import PROFILE

from software_factory import actions_controller, actions_rules, downstream
from software_factory.downstream_onboard import POLICY, RECONCILE, render_actions

ATTEMPT = "factorylight/attempt-1"


class ActionsRemote(Remote):
    def __init__(self, policy_mode="merge"):
        super().__init__()
        self.context = downstream.Context(
            self.context.repo,
            self.context.repository_id,
            PIN,
            "merge",
            "refs/heads/main",
            BASE,
            1,
            "github-actions",
        )
        self.merger = dict(type="Bot", login="github-actions[bot]", id=41898282)
        self.routes["actions/workflows/factorylight-reconcile.yml"] = dict(
            path=RECONCILE, state="active", id=43
        )
        native_path = ".github/workflows/ci.yml"
        native = b"name: test\n"
        templates = render_actions(PIN, "main")
        templates[POLICY] = (
            templates[POLICY]
            .replace(b'mode = "report"', f'mode = "{policy_mode}"'.encode())
            .replace(b"trusted_authors = []", b"trusted_authors = [13]")
            .replace(b"auto_paths = []", f'auto_paths = ["{PATH}"]'.encode())
            .replace(
                b"native_workflows = {}",
                f'native_workflows = {{ "{native_path}" = "{hashlib.sha256(native).hexdigest()}" }}'.encode(),
            )
            .replace(
                b"native_checks = {}",
                f'native_checks = {{ "Application CI" = "{native_path}" }}'.encode(),
            )
        )
        templates[native_path] = native
        templates[".factory/ci.toml"] = PROFILE.encode()
        templates[".factory/cases.json"] = b'[{"input":49.99,"expected":5}]'
        self.pr["user"].update(login="developer", type="User")
        self.protected.update(templates)
        self.bind(BASE)
        for endpoint, value in self.routes.items():
            if endpoint.startswith("git/trees/"):
                entries = value["tree"]
                entries[:] = [row for row in entries if row["path"] not in templates]
                for path, data in templates.items():
                    oid = hashlib.sha1(
                        b"blob %d\0" % len(data) + data, usedforsecurity=False
                    ).hexdigest()
                    entries.append(dict(path=path, type="blob", mode="100644", sha=oid))
        self.rule = self.routes["branches/main/protection"]
        self.rule["branch_rule_id"] = "rule-1"
        native_routes(self)
        self.checks = self.routes[f"commits/{HEAD}/check-runs?filter=all"]
        self.statuses = self.routes[f"commits/{HEAD}/statuses"]
        self.reply = {}
        self.competing_attempt = False

    def send(self, token, method, endpoint, payload=None, etag=None):
        assert token == "ghs_fixture"
        if endpoint == f"{self.prefix}/statuses/{HEAD}":
            assert method == "POST" and payload["context"] == ATTEMPT
            status = dict(payload, id=len(self.statuses) + 1)
            self.statuses.insert(0, status)
            if self.competing_attempt:
                self.statuses.append(dict(status, id=99))
            return deepcopy(status), None
        if endpoint == self.prefix:
            self.reads += 1
            if self.reads == 2:
                self.before()
        result = self(endpoint, payload, method=method)
        if method == "PUT":
            assert len(self.statuses) == 1
            result.update(self.reply)
        return result, None

    def run(self, run_id=900):
        api = actions_controller.Client(self.context, "ghs_fixture", run_id)
        return actions_controller.reconcile(api, 1)


@pytest.fixture
def remote(monkeypatch, request):
    server = ActionsRemote(getattr(request, "param", "merge"))
    monkeypatch.setattr(actions_controller.Client, "_send", staticmethod(server.send))
    monkeypatch.setattr(
        actions_rules, "protection", lambda api, branch, base: deepcopy(server.rule)
    )
    return server


def test_exact_landing(remote):
    result = remote.run()
    assert result["outcome"] == "merged", result
    assert result["landed"] == LANDED
    assert result["head"] == HEAD and result["base"] == BASE
    assert remote.writes == [dict(sha=HEAD, merge_method="merge")]
    assert remote.merges == [1]
    assert result["receipt"] == remote.statuses[0]["id"]
    assert remote.statuses[0]["target_url"] == (
        f"https://github.com/{remote.context.repo}/actions/runs/900"
    )


@pytest.mark.parametrize("remote", ["report"], indirect=True)
def test_report_policy_prevents_merge_job_writes(remote):
    assert remote.context.mode == "merge"
    result = remote.run()
    assert result["outcome"] == "eligible", result
    assert not remote.statuses and not remote.writes


@pytest.mark.parametrize(
    "case, outcome",
    [
        ("workflow base", "stale"),
        ("PR base", "stale"),
        ("required human", "human_review"),
        ("missing acceptance", "waiting"),
        ("failed acceptance", "failed"),
        ("outside scope", "human_review"),
        ("fork", "human_review"),
        ("untrusted author", "human_review"),
        ("disabled", "blocked"),
        ("missing proof", "blocked"),
    ],
)
def test_no_attempt_without_proof(remote, case, outcome):
    if case == "workflow base":
        remote.context = replace(remote.context, workflow_sha=HEAD)
    elif case == "PR base":
        remote.pr["base"]["sha"] = HEAD
    elif case == "required human":
        remote.rule["required_pull_request_reviews"][
            "required_approving_review_count"
        ] = 1
    elif case == "missing acceptance":
        remote.checks.update(total_count=0, check_runs=[])
    elif case == "failed acceptance":
        remote.checks["check_runs"][0]["conclusion"] = "failure"
    elif case == "outside scope":
        remote.files[0]["filename"] = "scripts/change.py"
    elif case == "fork":
        remote.pr["head"]["repo"]["id"] += 1
    elif case == "untrusted author":
        remote.pr["user"]["id"] += 1
    elif case == "disabled":
        remote.routes["actions/workflows/factorylight-reconcile.yml"]["state"] = (
            "disabled_manually"
        )
    elif case == "missing proof":
        del remote.routes["actions/runs/501"]
    result = remote.run()
    assert result["outcome"] == outcome, result
    assert not remote.statuses and not remote.writes


def test_revocation_on_refresh(remote):
    workflow = remote.routes["actions/workflows/factorylight-reconcile.yml"]
    remote.before = lambda: workflow.update(state="disabled_manually")
    result = remote.run()
    assert remote.reads >= 2 and not remote.statuses
    assert result["outcome"] == "blocked", result
    assert not remote.writes


def test_new_base_before_reservation(remote):
    remote.before = lambda: remote.routes[remote.branch]["commit"].update(sha=LANDED)
    assert remote.run()["outcome"] == "stale"
    assert not remote.statuses and not remote.writes


@pytest.mark.parametrize(
    "change", ["base", "hold", "disable", "native", "verifier", "attempt", "review"]
)
def test_final_revocation_after_reservation(remote, monkeypatch, change):
    reserve = actions_controller.Client.reserve

    def alter(api, record):
        receipt = reserve(api, record)
        if change == "base":
            remote.routes[remote.branch]["commit"].update(sha=LANDED)
        elif change == "hold":
            remote.pr["labels"].append({"name": "hold"})
        elif change in ("native", "verifier"):
            path = "ci.yml" if change == "native" else "factorylight-pr.yml"
            remote.routes["actions/workflows/" + path]["state"] = "disabled_manually"
        elif change == "attempt":
            remote.routes["actions/runs/501"]["run_attempt"] += 1
        elif change == "review":
            remote.rule["required_pull_request_reviews"][
                "required_approving_review_count"
            ] = 1
        else:
            remote.routes["actions/workflows/factorylight-reconcile.yml"]["state"] = (
                "disabled_manually"
            )
        return receipt

    monkeypatch.setattr(actions_controller.Client, "reserve", alter)
    assert remote.run()["outcome"] in ("blocked", "stale", "human_review", "waiting")
    assert len(remote.statuses) == 1 and not remote.writes


def test_competing_attempt_during_reservation(remote):
    remote.competing_attempt = True
    assert remote.run()["outcome"] == "uncertain"
    assert len(remote.statuses) == 2 and not remote.writes


@pytest.mark.parametrize(
    "case", ["id", "login", "type", "sha", "merged", "after", "before"]
)
def test_unknown_is_not_success(remote, case):
    if case in ("after", "before"):
        remote.loss = case
    elif case in ("sha", "merged"):
        remote.reply[case] = HEAD if case == "sha" else False
    else:
        remote.merger[case] = {"id": 77, "login": "other[bot]", "type": "User"}[case]
    result = remote.run()
    assert result["outcome"] == ("external" if case == "id" else "uncertain"), result
    assert len(remote.writes) == len(remote.statuses) == 1
    if case == "before":
        assert not remote.merges
        assert remote.run(run_id=901)["outcome"] == "uncertain"
        assert len(remote.writes) == len(remote.statuses) == 1


def native_routes(remote):
    routes = remote.routes
    required = routes["branches/main/protection"]["required_status_checks"]
    required["checks"][1]["app_id"] = 15368
    check = routes[f"commits/{HEAD}/check-runs?filter=all"]["check_runs"][1]
    check["app"]["id"] = 15368
    path = ".github/workflows/ci.yml"
    routes["actions/workflows/ci.yml"] = dict(path=path, state="active", id=44)
    run = dict(
        routes["actions/runs/501"],
        id=502,
        check_suite_id=311,
        workflow_id=44,
        path=path,
        referenced_workflows=[],
    )
    routes["actions/runs/502"] = run
    routes["actions/runs?check_suite_id=311"] = dict(
        total_count=1, workflow_runs=[deepcopy(run)]
    )
    job = dict(
        routes["actions/runs/501/attempts/2/jobs"]["jobs"][0],
        id=803,
        name="Application CI",
        run_id=502,
        check_run_url=f"https://api.github.com/repos/{remote.context.repo}/check-runs/663",
    )
    jobs = [job, dict(job, id=804, name="other", check_run_url="other")]
    routes["actions/runs/502/attempts/2/jobs"] = dict(total_count=2, jobs=jobs)


@pytest.mark.parametrize(
    "change",
    [
        {"workflow_id": 42},
        {"path": ".github/workflows/other.yml"},
        {"event": "push"},
        {"check_suite_id": 310},
        {"head_sha": BASE},
        {"pull_requests": []},
        {"run_attempt": 3},
        {"conclusion": "failure"},
    ],
)
def test_native_run_drift(remote, change):
    remote.routes["actions/runs/502"].update(change)
    assert remote.run()["outcome"] != "merged"
    assert not remote.writes


@pytest.mark.parametrize(
    "change",
    [
        {"name": "other"},
        {"run_id": 501},
        {"run_attempt": 1},
        {"check_run_url": "wrong"},
        {"head_sha": BASE},
        {"conclusion": "skipped"},
    ],
)
def test_native_job_drift(remote, change):
    remote.routes["actions/runs/502/attempts/2/jobs"]["jobs"][0].update(change)
    assert remote.run()["outcome"] != "merged"
    assert not remote.writes
