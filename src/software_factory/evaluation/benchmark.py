"""Matched delivery modes. The hidden oracle runs only after delivery stops."""

import shutil
from contextlib import closing

from ..agents import LIVE_AGENTS
from ..agents.base import missing_credential
from ..agents.reviewer import DEFAULT_REVIEWER, LIVE_REVIEWERS
from ..artifacts import connect, write
from ..metrics import measurements
from . import delivery, holdout, ratio, select, setup
from .corpus import BASE

CONFIGS = ("one-shot", "repair", "review")


def plan(configs, count, retries, demo, agent, agent_model, review_agent, review_model):
    keys = configs.split(",")
    if len(set(keys)) != len(keys) or not set(keys).issubset(CONFIGS):
        raise ValueError("Select distinct configurations from " + ",".join(CONFIGS))
    if "review" not in keys and (review_agent is not None or review_model is not None):
        raise ValueError("Reviewer options require the review configuration")
    if not retries and {"one-shot", "repair"}.issubset(keys):
        raise ValueError(
            "With zero retries, select one-shot instead of both one-shot and repair"
        )
    if demo:
        agent = review_agent = "scripted"
    rows = []
    for key in keys:
        reviewer = (review_agent or DEFAULT_REVIEWER) if key == "review" else None
        standalone = key == "one-shot"
        limit = 0 if standalone else retries
        calls = count * (1 + limit)
        rows.append(
            dict(
                config=key,
                mode="standalone" if standalone else "factory",
                agent=agent,
                agent_model=agent_model,
                review_agent=reviewer,
                review_model=review_model if reviewer else None,
                review_mode="enforced" if reviewer else "off",
                max_retries=limit,
                implementation_calls_max=calls,
                review_calls_max=calls if reviewer else 0,
            )
        )
    return rows


def metrics(rows):
    count = len(rows)
    repaired = [r for r in rows if r["attempts"] > 1]
    return dict(
        tasks=count,
        task_completion_rate=ratio(sum(r["status"] == "passed" for r in rows), count),
        acceptance_success_rate=ratio(
            sum(r["acceptance"] == "passed" for r in rows), count
        ),
        hidden_success_rate=ratio(sum(r["hidden"] == "passed" for r in rows), count),
        hidden_evaluated=sum(r["hidden"] is not None for r in rows),
        repair_attempts=sum(max(0, r["attempts"] - 1) for r in rows),
        repair_effectiveness=ratio(
            sum(r["status"] == "passed" and r["hidden"] == "passed" for r in repaired),
            len(repaired),
        ),
        intervention_required_rate=ratio(
            sum(r["status"] == "blocked" for r in rows), count
        ),
        human_intervention_rate=ratio(sum(r["resumes"] > 0 for r in rows), count),
        execution_seconds=round(sum(r["execution_seconds"] for r in rows), 3),
        review_seconds=round(sum(r["review_seconds"] for r in rows), 3),
        implementation_calls=sum(r["implementation_calls"] for r in rows),
        review_calls=sum(r["review_calls"] for r in rows),
        **measurements(rows),
    )


def trial(directory, db, repo, case, config, demo):
    settings = {
        k: config[k]
        for k in ("agent", "agent_model", "review_agent", "review_model", "review_mode")
    }
    if demo:
        settings["proposals"] = [
            BASE.replace("return None", "return False"),
            case.render(False),
        ]
    run = delivery(directory, db, repo, case, retries=config["max_retries"], **settings)
    r = run.report
    attempts = r["attempts"]
    reviews = r.get("reviews", [])
    calls = r.get("agent_calls", [])
    last = attempts[-1] if attempts else {}
    acceptance = last.get("status") if "exit_code" in last else None
    hidden = holdout(run, case) if r["status"] == "passed" else None
    return dict(
        config=config["config"],
        scenario=case.name,
        run_id=r["run_id"],
        execution_type=r["execution_type"],
        agent=r["agent"],
        agent_model=r["agent_model"],
        review_agent=r["review_agent"],
        review_model=r["review_model"],
        review_mode=r["review_mode"],
        base_commit=r["base_commit"],
        image_id=r.get("image_id"),
        patch_sha256=r.get("patch_sha256"),
        status=r["status"],
        acceptance=acceptance,
        hidden=hidden,
        attempts=len(attempts),
        resumes=r.get("resumes", 0),
        implementation_calls=len(calls),
        review_calls=len(reviews),
        execution_seconds=r["execution_seconds"],
        review_seconds=sum(v["duration_seconds"] for v in reviews),
        **measurements(calls + reviews),
    )


def preflight(matrix, budget, max_calls):
    if not max_calls or budget > max_calls:
        raise ValueError(f"Live benchmark requires --max-calls of at least {budget}")
    providers = sorted(
        {c[k] for c in matrix for k in ("agent", "review_agent") if c[k]}
    )
    for provider in providers:
        if not shutil.which(provider):
            raise ValueError(f"{provider} is unavailable on PATH")
    for provider in providers:
        if variable := missing_credential(provider):
            raise ValueError(f"Missing {variable}")


def compare(
    out,
    suite,
    configs,
    retries,
    live,
    demo,
    max_calls,
    *,
    agent=None,
    agent_model=None,
    review_agent=None,
    review_model=None,
):
    cases = select(suite)
    options = (agent, agent_model, review_agent, review_model)
    if (demo and (live or any(v is not None for v in options))) or (
        not live and max_calls
    ):
        raise ValueError("Live and scripted settings cannot be combined")
    if (
        live or agent is not None or agent_model is not None
    ) and agent not in LIVE_AGENTS:
        raise ValueError("Choose --agent from " + ", ".join(LIVE_AGENTS))
    if review_agent is not None and review_agent not in LIVE_REVIEWERS:
        raise ValueError("Choose --review-agent from " + ", ".join(LIVE_REVIEWERS))
    matrix = plan(configs, len(cases), retries, demo, *options)
    budget = sum(c["implementation_calls_max"] + c["review_calls_max"] for c in matrix)
    report = dict(
        version=2,
        execution_type="live" if live else "scripted" if demo else "plan",
        suite=suite,
        configurations=matrix,
        max_calls=budget,
        estimated_cost_usd=None,
    )
    if not live and not demo:
        return report
    if live:
        preflight(matrix, budget, max_calls)
    directory, repo = setup(out)
    report.update(directory=str(directory), rows=[], metrics={})
    with closing(connect(directory)) as db:
        for config in matrix:
            group = []
            for case in cases:
                row = trial(directory, db, repo, case, config, demo)
                group.append(row)
                report["rows"].append(row)
                report["metrics"][config["config"]] = metrics(group)
                write(directory / "comparison.json", report)
    return report
