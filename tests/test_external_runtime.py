import subprocess
import sys
from contextlib import closing
from types import SimpleNamespace

import pytest

from software_factory import issue_delivery
from software_factory.agents import ScriptedAgent
from software_factory.agents.roles import PLANNERS
from software_factory.artifacts import Run, connect
from software_factory.execution import review, runner, worker

MODEL = "demo@" + "a" * 64


def test_external_is_issue_only(factory, repo, example):
    args = ["run", "--repo", repo, "--task", example / "task.toml", "--queue-only"]
    assert "Configure --agent" in factory(*args, "--agent", "external", code=2)
    assert "Choose --review-agent" in factory(
        *args, "--review", "enforced", "--review-agent", "external", code=2
    )
    for flag in ("--agent", "--review-agent"):
        assert f"Choose {flag}" in factory("eval", "compare", flag, "external", code=2)


@pytest.fixture
def queued(factory, repo, example, tmp_path):
    key = factory(
        "run", "--demo", "--repo", repo, "--task", example / "task.toml", "--queue-only"
    ).split()[1]
    out = tmp_path / "state"
    with closing(connect(out)) as db:
        run = Run.load(out, db, key)
        run.report.update(
            agent="external",
            agent_model=MODEL,
            execution_type="live",
            review_mode="enforced",
            review_agent="external",
            review_model=MODEL,
            intake=["github.com", 1, 2],
            issue_grant={"digest": "synthetic"},
        )
        yield run


@pytest.mark.parametrize("missing", ["intake", "issue_grant"])
def test_missing_grant(queued, missing):
    del queued.report[missing]
    worker.execute(queued)
    assert queued.report["status"] == "blocked"
    assert "issue grant" in queued.report["error"]


@pytest.mark.parametrize(
    "change,standalone",
    [
        ({"intake": None}, False),
        ({"issue_grant": None}, False),
        ({"review_model": "other@" + "a" * 64}, False),
        ({"review_agent": "codex"}, False),
        ({}, True),
    ],
)
def test_external_review_requires_matching_delivery(queued, change, standalone):
    queued.report.update(change)
    with pytest.raises(ValueError, match="issue grant"):
        review.review_once(
            queued.path,
            None,
            "",
            {},
            mode="enforced",
            provider="external",
            model=MODEL,
            fixtures=None,
            run=queued,
            standalone=standalone,
        )


def test_external_retry_and_review(queued, monkeypatch, example):
    events = []

    class Implementation:
        version = "synthetic-v1"

        def __init__(self, model):
            assert model == MODEL

        def propose(self, request, timeout):
            assert events[-1] == "grant"
            events.append(request.attempt)
            if request.attempt == 1:
                raise subprocess.TimeoutExpired(["synthetic"], timeout)
            assert request.feedback == "Agent timed out"
            return ScriptedAgent(example / "fixtures").propose(request, timeout)

    class Reviewer:
        usage = None

        def __init__(self, model):
            assert model == MODEL

        def review(self, request, timeout):
            assert events[-1] == "grant"
            events.append("review")
            return (
                b'{"schema_version":1,"verdict":"passed","summary":"ok","findings":[]}'
            )

    monkeypatch.setitem(
        sys.modules,
        "software_factory.agents.external",
        SimpleNamespace(
            ExternalAgent=Implementation, ExternalReviewer=Reviewer, ExternalSession=str
        ),
    )
    assert PLANNERS["external"](MODEL) == MODEL
    monkeypatch.setattr(issue_delivery, "recheck", lambda run: events.append("grant"))
    monkeypatch.setattr(runner, "image_id", lambda _: "local")
    outcomes = iter(["failed", "passed"])
    monkeypatch.setattr(
        runner.verification,
        "verify",
        lambda *args: dict(status=next(outcomes), output="ok", exit_code=0),
    )
    worker.execute(queued)
    report = queued.report
    assert report["status"] == "passed", report.get("error")
    assert report["agent_version"] == "synthetic-v1"
    assert [e for e in events if e != "grant"] == [1, 2, "review"]
    assert report["reviews"][0]["provider"] == "external"
    assert report["reviews"][0]["model"] == MODEL
