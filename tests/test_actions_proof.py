"""Ordinary Actions author and current-attempt evidence, without a live repository."""

from copy import deepcopy
from types import SimpleNamespace

import pytest
from test_actions_matrix import ActionsRemote
from test_downstream import BASE

from software_factory.actions_policy import parse_policy
from software_factory.downstream import Hold, open_pr
from software_factory.downstream_checks import digest, protected_checks
from software_factory.downstream_onboard import POLICY


@pytest.fixture
def ordinary():
    remote = ActionsRemote()
    remote.routes[""]["owner"] = dict(type="User", id=13, login="developer")
    raw = remote.protected[POLICY].replace(b"[13]", b'["@owner"]')
    remote.policy = parse_policy(raw).model_copy(update={"workflow_id": 42})
    api = SimpleNamespace(get=remote.routes.__getitem__, context=remote.context)
    remote.open = lambda: open_pr(api, 1, remote.policy, BASE, {})
    return remote


def test_owner_and_explicit_ids_never_trust_logins(ordinary):
    ordinary.pr["user"]["login"] = "renamed"
    assert ordinary.open() == ordinary.pr
    ordinary.pr["user"].update(login="developer", id=14)
    with pytest.raises(Hold):
        ordinary.open()
    ordinary.policy = ordinary.policy.model_copy(update={"trusted_authors": [14]})
    assert ordinary.open() == ordinary.pr
    ordinary.pr["user"]["type"] = "Bot"
    with pytest.raises(Hold):
        ordinary.open()


@pytest.mark.parametrize(
    "change", [{"type": "Organization"}, {"id": True}, {"id": "13"}]
)
def test_owner_must_be_a_numeric_personal_identity(ordinary, change):
    ordinary.routes[""]["owner"].update(change)
    with pytest.raises(Hold):
        ordinary.open()


@pytest.mark.parametrize("marker", ["branch", "title", "label", "body"])
def test_reserved_delivery(ordinary, marker):
    pr = ordinary.pr
    if marker == "branch":
        pr["head"]["ref"] = "Factory/work"
    elif marker == "title":
        pr["title"] = "Verified factory change: docs"
    elif marker == "label":
        pr["labels"] = [dict(name="FactoryLight-delivery")]
    else:
        pr["body"] = "<!-- factory:delivery -->"
    with pytest.raises(Hold, match="Reserved"):
        ordinary.open()


@pytest.fixture
def native(ordinary):
    routes = ordinary.routes
    checks = ordinary.checks["check_runs"]
    previous = dict(checks[1], id=660, conclusion="failure")
    checks.append(previous)
    jobs = deepcopy(routes["actions/runs/502/attempts/2/jobs"]["jobs"])
    old = dict(
        jobs[0],
        id=800,
        run_attempt=1,
        check_run_url=f"https://api.github.com/repos/{ordinary.context.repo}/check-runs/660",
        conclusion="failure",
    )
    jobs.insert(0, old)
    routes["actions/runs/502/jobs?filter=all"] = dict(jobs=jobs)

    def verify():
        evidence = dict(
            protection=digest([ordinary.rule, None]),
            native_workflow_ids={".github/workflows/ci.yml": 44},
        )
        proof = protected_checks(
            routes.__getitem__,
            lambda path, key=None: routes[path][key] if key else routes[path],
            lambda n: ordinary.review,
            ordinary.policy,
            ordinary.pr,
            evidence=evidence,
        )
        return {**evidence, **proof}

    return SimpleNamespace(verify=verify, previous=previous, jobs=jobs, checks=checks)


def test_current_native_attempt_and_acceptance(native):
    proof = native.verify()
    assert proof["check_ids"]["Application CI"] == 663
    assert proof["native_runs"]["Application CI"] == dict(
        workflow_id=44, suite_id=311, run_id=502, attempt=2, job_id=803
    )
    assert proof["run_id"] == 501 and proof["job_id"] == 802


@pytest.mark.parametrize(
    "change",
    [
        {"app": {"id": 8}},
        {"check_suite": {"id": 312}},
        {"id": 663},
        {"name": "application ci"},
        {"status": "in_progress"},
    ],
)
def test_conflicting_check_cannot_be_ignored(native, change):
    native.previous.update(change)
    with pytest.raises(Hold):
        native.verify()


def test_missing_current_check_cannot_reuse_previous_success(native):
    native.previous["conclusion"] = "success"
    native.checks.pop(1)
    with pytest.raises(Hold):
        native.verify()


def test_missing_attempt_history(native):
    native.jobs.pop(0)
    with pytest.raises(Hold):
        native.verify()
