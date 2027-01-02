"""Trusted job entry point, wake-up hints and sustained arrivals."""

import json
from types import SimpleNamespace

import pytest
from test_actions_matrix import ActionsRemote
from test_downstream import BASE, HEAD, LANDED, PIN

from software_factory import actions_controller as controller
from software_factory import actions_rules, downstream, host_github
from software_factory.downstream_onboard import RECONCILE, VERIFY


@pytest.mark.parametrize(
    "state", ["success", "cancelled", "failed", "missing", "replayed"]
)
def test_recovery_requires_review_after_interruption(monkeypatch, state):
    server = ActionsRemote()
    api = SimpleNamespace(
        context=SimpleNamespace(
            sequence=2, mode="merge", ref=server.context.ref, pin=PIN
        )
    )
    prior = dict(
        id=706,
        run_number=1,
        status="completed",
        run_attempt=2 if state == "replayed" else 1,
        head_sha=BASE,
        head_branch="main",
        event="schedule",
        conclusion=state,
    )
    api.get = lambda path: {"workflow_runs": [] if state == "missing" else [prior]}
    api.pages = lambda *args: [dict(name="merge", conclusion=state)]
    monkeypatch.setattr(
        downstream, "content", lambda *args: server.protected[RECONCILE]
    )
    if state == "success":
        controller.recovery(api, "schedule")
    else:
        with pytest.raises(downstream.Hold):
            controller.recovery(api, "workflow_dispatch")
        api.context.mode = "report"
        with pytest.raises(downstream.Hold):
            controller.recovery(api, "schedule")
        controller.recovery(api, "workflow_dispatch")


def test_growth_and_peer_invalidation(monkeypatch):
    queue = [dict(number=i) for i in range(1, 10)]
    api = SimpleNamespace(context=SimpleNamespace(), pages=lambda _: queue)
    seen = []

    def waiting(api, n):
        seen.append(n)
        return dict(outcome="waiting")

    monkeypatch.setattr(controller, "reconcile", waiting)
    for sequence in range(1, 1102):
        api.context.sequence = sequence
        if len(queue) < 1099:
            queue.append(dict(number=len(queue) + 1))
        controller.sweep(api, queue[-1]["number"])
    assert seen[0] == 10 and seen[5] == 11
    assert seen[1::5].count(1) >= 2 and 1098 in seen[1::5] and 1099 in seen[::5]
    monkeypatch.setattr(controller, "reconcile", lambda api, n: dict(outcome="merged"))
    assert len(controller.sweep(api)) == 1


@pytest.mark.parametrize(
    "case",
    [
        "schedule",
        "workflow_run",
        "lost_reply",
        "interrupted",
        "workflow_dispatch",
        "other_dispatcher",
        "dispatch_quota",
        "dispatch_stale_empty",
        "dispatch_stale_open",
        "spoof",
        "replay",
        "denied",
        "quota",
        "wrong_job",
        "mixed_case",
        "missing_token",
    ],
)
def test_installed_job_boundary(tmp_path, monkeypatch, capsys, case):
    server = ActionsRemote()
    c = server.context
    event = case if case in ("schedule", "workflow_dispatch") else "workflow_run"
    if case == "other_dispatcher" or case.startswith("dispatch_"):
        event = "workflow_dispatch"
    summary = tmp_path / "summary"
    payload = tmp_path / "event"
    payload.write_text(
        json.dumps(
            {"workflow_run": {"id": 501, "run_attempt": 1 if case == "replay" else 2}}
        )
    )
    server.routes["actions/runs/900"] = dict(
        id=900,
        actor=dict(
            type="User",
            login="unrelated" if case == "other_dispatcher" else c.repo.split("/")[0],
        ),
        repository={"id": 73},
        head_sha=BASE,
        head_branch="main",
        run_attempt=1,
        run_number=1,
        workflow_id=43,
        event=event,
    )
    server.routes["actions/runs/501"].update(
        path=VERIFY,
        repository={"id": 12 if case == "spoof" else 73, "full_name": c.repo},
    )
    delivery = case in ("lost_reply", "interrupted")
    if delivery:
        # A different PR lost the response after recording its reservation.
        server.peers = {2: server, 1: server}
        old_head = "d" * 40
        server.routes[f"commits/{old_head}/statuses"] = []
        server.journal.append(
            dict(
                context="factorylight/request-898",
                creator=dict(id=41898282),
                state="success",
                description=f"reserved 2 {old_head} 77",
            )
        )
        # The interrupted poll owns no reservation. Only the original PUT does.
        runs = []
        for index, conclusion in enumerate(
            ("success", "cancelled" if case == "interrupted" else "success"), 1
        ):
            origin = 897 + index
            runs.append(
                dict(
                    id=origin,
                    run_number=index,
                    status="completed",
                    run_attempt=1,
                    head_sha=BASE,
                    head_branch="main",
                    event="schedule",
                    conclusion=conclusion,
                )
            )
            server.routes[f"actions/runs/{origin}/attempts/1/jobs"] = dict(
                total_count=1, jobs=[dict(name="merge", conclusion=conclusion)]
            )
        server.routes["actions/runs/900"]["run_number"] = 3
        server.routes["actions/workflows/factorylight-reconcile.yml/runs"] = dict(
            workflow_runs=runs
        )
    env = dict(
        GITHUB_REPOSITORY=c.repo,
        GITHUB_REF=c.ref,
        GITHUB_REPOSITORY_ID="73",
        GITHUB_API_URL="https://api.github.com",
        GITHUB_EVENT_NAME=event,
        GITHUB_WORKFLOW_REF=f"{c.repo}/{RECONCILE}@{c.ref}",
        GITHUB_JOB="merge" if case in ("wrong_job", "mixed_case") else "report",
        GITHUB_SHA=BASE,
        GITHUB_RUN_NUMBER="1",
        GITHUB_RUN_ID="900",
        GITHUB_RUN_ATTEMPT="1",
        GITHUB_EVENT_PATH=str(payload),
        GITHUB_STEP_SUMMARY=str(summary),
        FACTORYLIGHT_PIN=PIN,
        FACTORYLIGHT_MODE="MERGE" if case == "mixed_case" else "report",
        FACTORYLIGHT_ACTION_REF=PIN,
        FACTORYLIGHT_ACTION_REPOSITORY="hobrian3/factorylight",
        FACTORYLIGHT_WORKFLOW_SHA=BASE,
        FACTORYLIGHT_BUILTIN="true",
        FACTORYLIGHT_JOB_TOKEN="" if case == "missing_token" else "ghs_fixture",
        GH_TOKEN="ghs_no_fallback",
    )
    if delivery:
        env.update(GITHUB_JOB="merge", FACTORYLIGHT_MODE="merge", GITHUB_RUN_NUMBER="3")
    for k, v in env.items():
        monkeypatch.setenv(k, v)

    def send(*args, **kwargs):
        if case == "denied":
            raise host_github.AccessDenied("private diagnostic")
        if case == "quota" or (
            case == "dispatch_quota" and args[2].endswith("/actions/runs/900")
        ):
            raise host_github.Error("private diagnostic", 30)
        return server.send(*args, **kwargs)

    monkeypatch.setattr(controller.Client, "_send", staticmethod(send))
    monkeypatch.setattr(actions_rules, "protection", lambda *args: server.rule)
    if case.startswith("dispatch_stale"):
        server.routes[server.branch]["commit"]["sha"] = LANDED
        if case == "dispatch_stale_empty":
            server.peers.clear()
    code = downstream.main()
    raw = capsys.readouterr().out
    report = summary.read_text()
    if delivery:
        rows = json.loads(raw)
        assert [(r.get("pr"), r["outcome"]) for r in rows] == [
            (2, "uncertain"),
            (1, "merged"),
        ], raw
        assert code == 0 and len(server.writes) == 1
        return
    assert not server.statuses and not server.writes
    assert "ghs_" not in raw + report and "private diagnostic" not in raw + report
    row = json.loads(raw)[0]
    outcome = row["outcome"]
    if case == "dispatch_stale_empty":
        assert not server.peers and "pr" not in row
    if case in (
        "denied",
        "wrong_job",
        "mixed_case",
        "missing_token",
        "other_dispatcher",
    ):
        assert code == 1 and outcome == "blocked"
    elif case.startswith("dispatch_stale"):
        assert outcome == "stale" and code == 1
    elif case in ("spoof", "replay"):
        assert outcome == "stale"
    elif case in ("quota", "dispatch_quota"):
        assert outcome == "waiting" and code == int(case == "dispatch_quota")
    else:
        assert code == 0 and outcome == "eligible" and HEAD in report, raw
