"""Host controller tests with the complete downstream proof transport fixture."""

import hashlib
from copy import deepcopy
from pathlib import Path
from types import SimpleNamespace

import pytest
from test_downstream import BASE, HEAD, PATH, PIN, VARIABLE, Remote
from test_downstream_checks import checks_fixture
from test_downstream_onboard import PROFILE

from software_factory import downstream, downstream_policy
from software_factory.downstream_onboard import POLICY, RECONCILE, VERIFY, render
from software_factory.host_policy import Hold, assess, authority, parse_policy, scope


class HostRemote(Remote):
    """Call runner() to get a synthetic installation client without Actions context."""

    def __init__(self, *, managed=False, native=None, actions=False, **kwargs):
        super().__init__(**kwargs)
        c = self.context
        self.context = SimpleNamespace(
            repo=c.repo,
            repository_id=c.repository_id,
            ref=c.ref,
            pin=c.pin,
            app_slug=c.app_slug,
            installation_id=101,
            app_id=102,
            controller="pilot",
        )
        del self.protected[RECONCILE]
        del self.routes["actions/workflows/factorylight-reconcile.yml"]
        raw = (
            self.protected[POLICY]
            .replace(
                b"version = 1",
                b'version = 2\ncontroller = "pilot"\napp_id = 102\ninstallation_id = 101\nsources = ["ordinary", "managed"]',
            )
            .replace(b"docs/guides/**/*.md", self.files[0]["filename"].encode())
        )
        if native is not None:
            path = ".github/workflows/ci.yml"
            raw += f'native_workflows = {{ "{path}" = "{hashlib.sha256(native).hexdigest()}" }}\n'.encode()
            if actions:
                raw += f'native_checks = {{ "Application CI" = "{path}" }}\n'.encode()
            self.protected[path] = native
            blob = hashlib.sha1(
                b"blob %d\0" % len(native) + native, usedforsecurity=False
            ).hexdigest()
            for endpoint, value in self.routes.items():
                if endpoint.startswith("git/trees/"):
                    value["tree"].append(
                        dict(path=path, type="blob", mode="100644", sha=blob)
                    )
        for path, data in {
            ".factory/ci.toml": PROFILE.encode(),
            ".factory/cases.json": b'[{"input":49.99,"expected":5}]',
        }.items():
            self.protected[path] = data
            blob = hashlib.sha1(
                b"blob %d\0" % len(data) + data, usedforsecurity=False
            ).hexdigest()
            for endpoint, value in self.routes.items():
                if endpoint.startswith("git/trees/"):
                    value["tree"].append(
                        dict(path=path, type="blob", mode="100644", sha=blob)
                    )
        self.policy = parse_policy(raw)
        self.protected[POLICY] = raw
        self.bind(BASE)
        oid = hashlib.sha1(
            b"blob %d\0" % len(raw) + raw, usedforsecurity=False
        ).hexdigest()
        for endpoint, value in self.routes.items():
            if endpoint.startswith("git/trees/"):
                value["tree"] = [
                    row for row in value["tree"] if row["path"] != RECONCILE
                ]
                for row in value["tree"]:
                    if row["path"] == POLICY:
                        row["sha"] = oid
        self.pr["user"].update(login="developer", type="User")
        if managed:
            self.pr["user"].update(login="pilot-bot[bot]", type="Bot", id=77)
            self.pr["head"]["ref"] = "factory/pilot"
            checks, self.review = checks_fixture(self.policy, self.pr)
            self.routes.update(checks)

    def runner(self):
        api = downstream.GitHub(self.context)
        api.request = self
        api.list_page = lambda page, etag=None: (
            api.pages("pulls?state=open&sort=created&direction=asc")
            if page == 1
            else [],
            '"pilot"',
        )
        return api


@pytest.mark.parametrize("name", ["ordinary", "linked", "review"])
def test_host_examples_are_inactive(name):
    raw = (
        Path(__file__).parents[1] / "examples" / "host" / f"{name}.toml"
    ).read_bytes()
    policy = parse_policy(raw)
    assert policy.mode == "report" and not policy.ownership_confirmed
    scope(policy, policy.auto_paths, policy.max_changed_lines)
    with pytest.raises(ValueError):
        downstream_policy.parse_policy(raw)


def test_host_grant_and_exact_merge():
    remote = HostRemote()
    api = remote.runner()
    grant = {}
    assert authority(api, grant) == (BASE, remote.policy, "merge")
    assert len(grant["controls"]) == 64
    record = {}
    policy, tree, branch = assess(api, 1, record)
    assert policy == remote.policy and branch == "developer"
    assert record["controls"] == grant["controls"]
    assert record["paths"] == [PATH] and record["lines"] == 2
    assert record["check_ids"] == {policy.check_name: 662, "Application CI": 663}
    assert (record["run_id"], record["attempt"], record["job_id"]) == (501, 2, 802)
    fresh = {}
    assert assess(api, 1, fresh) == (policy, tree, branch) and record == fresh
    assert not remote.writes
    downstream.confirm(api, 1, record, tree, api.merge(1, HEAD))
    assert remote.merges == [1]


def test_live_mode_and_evidence_change():
    remote = HostRemote()
    api = remote.runner()
    previous = {}
    assess(api, 1, previous)
    remote.routes[VARIABLE]["value"] = "report"
    remote.routes[f"commits/{HEAD}/check-runs?filter=all"]["check_runs"][1]["id"] += 1
    latest = {}
    assess(api, 1, latest)
    assert latest["repository_mode"] == "report"
    assert latest["check_ids"] != previous["check_ids"]


def require_actions(remote):
    routes = remote.routes
    required = routes["branches/main/protection"]["required_status_checks"]
    required["checks"][1]["app_id"] = 15368
    check = routes[f"commits/{HEAD}/check-runs?filter=all"]["check_runs"][1]
    check["app"]["id"] = 15368


def test_actions_context_requires_protected_mapping():
    remote = HostRemote(native=b"name: test\n")
    require_actions(remote)
    with pytest.raises(Hold, match="native"):
        authority(remote.runner(), {})


@pytest.fixture
def native_ci():
    remote = HostRemote(native=b"name: test\n", actions=True)
    require_actions(remote)
    routes = remote.routes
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
    return remote


def test_native_actions_proof(native_ci):
    proof = {}
    assess(native_ci.runner(), 1, proof)
    assert proof["native_runs"]["Application CI"] == dict(
        workflow_id=44, suite_id=311, run_id=502, attempt=2, job_id=803
    )
    native_ci.routes["actions/workflows/ci.yml"]["id"] += 1
    changed = {}
    authority(native_ci.runner(), changed)
    assert changed["controls"] != proof["controls"]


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
def test_native_run_drift(native_ci, change):
    native_ci.routes["actions/runs/502"].update(change)
    with pytest.raises(Hold):
        assess(native_ci.runner(), 1, {})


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
def test_native_job_drift(native_ci, change):
    native_ci.routes["actions/runs/502/attempts/2/jobs"]["jobs"][0].update(change)
    with pytest.raises(Hold):
        assess(native_ci.runner(), 1, {})


def test_controls_bind_protection_and_native_ci():
    remote = HostRemote(native=b"name: application CI\npermissions: read-all\n")
    before, after = {}, {}
    assess(remote.runner(), 1, before)
    protection = remote.routes["branches/main/protection"]
    protection["required_pull_request_reviews"]["dismiss_stale_reviews"] = False
    authority(remote.runner(), after)
    assert before["controls"] != after["controls"]
    remote.routes[f"contents/.github/workflows/ci.yml?ref={BASE}"].update(
        content="", size=0
    )
    with pytest.raises(Hold):
        authority(remote.runner(), {})
    with pytest.raises(Hold):
        authority(HostRemote(native=b"run: gh pr merge 1").runner(), {})


@pytest.mark.parametrize("field", ["controller", "app_id", "installation_id"])
def test_host_bound_to_protected_policy(field):
    api = HostRemote().runner()
    setattr(api.context, field, 105)
    with pytest.raises(Hold):
        authority(api, {})


def test_protection_change_inside_assessment():
    remote = HostRemote()
    api = remote.runner()
    get = api.get

    def change(path):
        if path == "pulls/1":
            settings = remote.routes["branches/main/protection"]
            settings["required_pull_request_reviews"]["dismiss_stale_reviews"] = False
        return get(path)

    api.get = change
    with pytest.raises(Hold) as error:
        assess(api, 1, {})
    assert error.value.outcome == "stale"


@pytest.mark.parametrize("managed", [False, True])
def test_managed_pr_requires_the_registered_app(managed):
    remote = HostRemote(managed=managed)
    remote.pr["user"] = HostRemote(managed=not managed).pr["user"]
    with pytest.raises(Hold) as error:
        assess(remote.runner(), 1, {}, managed=managed)
    assert error.value.code == "ownership"


def test_preserve_throttling():
    class Throttled(ValueError):
        retry_after = 120

    def throttle(path):
        raise Throttled

    api = HostRemote().runner()
    api.get = throttle
    with pytest.raises(Throttled):
        assess(api, 1, {})


def test_separate_policy_versions():
    raw = HostRemote().protected[POLICY]
    with pytest.raises(ValueError):
        downstream_policy.parse_policy(raw)
    for invalid in (
        render(PIN, "main")[POLICY],
        raw.replace(PATH.encode(), b"docs/**"),
        raw.replace(b'"managed"', b'"ordinary"'),
        raw.replace(b'"ordinary"', b'"unknown"'),
        raw + b"actions_app_id = 1337\n",
    ):
        with pytest.raises(ValueError):
            parse_policy(invalid)


@pytest.mark.parametrize("managed", [True, False])
def test_distinct_authority(managed):
    remote = HostRemote(managed=managed)
    assess(remote.runner(), 1, {}, managed=managed)
    with pytest.raises(Hold) as error:
        assess(remote.runner(), 1, {}, managed=not managed)
    assert error.value.code == "ownership"


@pytest.mark.parametrize(
    ("mutate", "code"),
    [
        (lambda s: s.pr.update(labels=[{"name": "HOLD"}]), "hold"),
        (lambda s: s.pr.update(title="Verified Factory change a123"), "ownership"),
        (lambda s: s.pr.update(body="<!-- FactoryLight:123 -->"), "ownership"),
        (lambda s: s.pr.update(auto_merge={}), "ownership"),
        (lambda s: s.pr.update(mergeable=False), "author"),
        (lambda s: s.review.update(reviewDecision="CHANGES_REQUESTED"), "author"),
        (lambda s: s.review.update(reviewDecision="REVIEW_REQUIRED"), "reviewer"),
        (lambda s: s.pr.update(mergeable=None), "pending"),
        (
            lambda s: s.routes["rules/branches/main"].append({"type": "merge_queue"}),
            "queue",
        ),
        (
            lambda s: s.routes[f"contents/{VERIFY}?ref={BASE}"].update(
                content="", size=0
            ),
            "controls",
        ),
        (
            lambda s: s.routes["actions/runs/501"]["referenced_workflows"][0].update(
                sha=BASE
            ),
            "blocked",
        ),
    ],
)
def test_safe_reason_codes(mutate, code):
    remote = HostRemote()
    mutate(remote)
    with pytest.raises(Hold) as error:
        assess(remote.runner(), 1, {})
    assert error.value.code == code and error.value.reason and not remote.writes


def test_no_unreviewed_workflow_even_before_pr():
    remote = HostRemote()
    for endpoint, value in remote.routes.items():
        if endpoint.startswith("git/trees/"):
            value["tree"].append(
                dict(path=RECONCILE, type="blob", mode="100644", sha=HEAD)
            )
    with pytest.raises(Hold) as error:
        authority(remote.runner(), {})
    assert error.value.code == "ownership"


@pytest.mark.parametrize(
    "path",
    [
        ".github/workflows/x.yml",
        "src/auth.py",
        "src/worker.ts",
        "src/secrets.py",
        "src/test_math.py",
        "src/launch.sh",
        "src/raw.bin",
        "src/data.json",
    ],
)
def test_sensitive_even_if_explicit(path):
    remote = HostRemote(path=path)
    with pytest.raises(Hold):
        scope(remote.policy, [path], 1)


def test_scope_limits():
    policy = HostRemote(path="src/math.py").policy
    scope(policy, policy.auto_paths, policy.max_changed_lines)
    for paths, lines in (
        ([PATH], 1),
        ([], 0),
        (policy.auto_paths, True),
        (policy.auto_paths, policy.max_changed_lines + 1),
    ):
        with pytest.raises(Hold):
            scope(policy, paths, lines)
