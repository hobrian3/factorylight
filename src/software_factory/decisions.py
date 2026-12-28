"""Local prerequisite reports. Protected snapshots are operator records, not grants."""

import json
import re
import sqlite3
import subprocess
import tomllib
from contextlib import closing
from pathlib import Path

import typer

from . import evidence, observations, traceability, workspace
from .artifacts import connect, now
from .decision_rules import (
    ApprovedPlan,
    IssueOverride,
    Policy,
    Snapshot,
    instant,
    order,
    step,
    verdict,
)
from .evidence import Blocked, digest, require
from .evidence_rules import strict_json
from .evidence_source import private, read
from .test_quality import verification_findings

app = typer.Typer(
    help="Check protected prerequisites without granting delivery authority."
)
ERRORS = (
    OSError,
    ValueError,
    TypeError,
    KeyError,
    IndexError,
    AttributeError,
    sqlite3.Error,
    subprocess.SubprocessError,
    RuntimeError,
)


def protected(path, expected):
    raw = read(path, protected=True)
    require(digest(raw) == expected, "protected_input_changed")
    return raw


def stages(out, db, policy, gate, snapshot, local):
    folder = out / "evidence"
    path = folder / "policy.toml"
    raw = protected(path, policy.evidence_sha256)
    rules = evidence.Policy.model_validate(tomllib.loads(raw.decode()))
    selected = {
        stage.id: stage.scope for stage in rules.stages if stage.id in gate.stages
    }
    require(set(selected) == set(gate.stages), "unknown_stage")
    scopes = set(selected.values())
    if gate.action == "deployment":
        require("deployment" in scopes, "missing_deployment_stage")
    else:
        require("deployment" not in scopes, "premature_deployment_stage")
    if gate.action == "release":
        require("artifact" in scopes, "missing_artifact_stage")
    b = snapshot.binding
    if scopes == {"candidate"}:
        require(not b.artifact_sha256 and not b.build_ref, "unexpected_build")
    # Complete the potentially slow signature checks before reading current
    # pointers and sampling the clock for every selected stage.
    receipts = {
        name: evidence.current_receipt(
            folder,
            db,
            snapshot.decisions[name],
            b.run_id,
            local,
            policy.evidence_sha256,
        )
        for name in selected
        if name in snapshot.decisions
    }
    clock = now()
    rows = []
    for name, scope in selected.items():
        key = snapshot.decisions.get(name)
        if not key:
            rows.append(
                step(
                    name,
                    "inconclusive",
                    "missing_stage",
                    "producer",
                    "Submit the selected stage for this candidate",
                )
            )
            continue
        record, receipt = receipts[name]
        require(receipt.stage == name, "stage_mismatch")
        if scope != "candidate":
            require(
                receipt.artifact_sha256 == b.artifact_sha256
                and receipt.build_ref == b.build_ref,
                "build_mismatch",
            )
        if scope == "deployment":
            require(
                receipt.environment == b.environment
                and receipt.deployment_id == b.deployment_id,
                "deployment_mismatch",
            )
        result = evidence.current_result(folder, rules, record, receipt, instant(clock))
        status = {"PASS": "passed", "FAIL": "failed", "INCONCLUSIVE": "inconclusive"}[
            result["decision"]
        ]
        rows.append(
            step(
                name,
                status,
                "current_observations",
                receipt.producer,
                "Inspect the stage and supply fresh evidence",
                decision_id=key,
                checks=result["checks"],
            )
        )
    protected(path, policy.evidence_sha256)
    return rows, clock


def local_requirements(run, mapping, plan, snapshot):
    if not isinstance(plan, ApprovedPlan):
        return [], traceability.completeness(
            run, mapping, plan.model_dump()["requirements"]
        )
    selected = plan.select(snapshot.action, snapshot.binding)
    expected = [r.links() for r in selected if r.evidence_source == "verification"]
    if not expected:
        return selected, None
    return selected, traceability.completeness(
        run, mapping, expected, other_ids=frozenset(r.id for r in plan.requirements)
    )


def requirement_coverage(selected, local, external):
    """Keep all required links, but count each source/check observation once."""
    by_id = {r["id"]: r["cases"] for r in local["requirements"]} if local else {}
    stages_by_name = {"stage/" + s["step"]: s for s in external}
    observed = {}
    reasons = set(local["reason"]) if local else set()
    states = {local["status"]} if local else set()
    rows = []
    for row in selected:
        source = row.evidence_source
        stage = stages_by_name.get(source, {})
        stage_checks = {c["id"]: c for c in stage.get("checks", [])}
        links = {c["check"]: c for c in by_id.get(row.id, [])}
        cases = []
        for kind in ("checks", "boundary", "negative"):
            for name in getattr(row, kind):
                case = dict(links.get(name, dict(check=name, status="unverified")))
                case["kind"] = (
                    row.case_types.get(name, "required") if kind == "checks" else kind
                )
                case.setdefault("observed", None)
                if source == "verification":
                    if not case.get("evidence"):
                        case["reason"] = (
                            "omitted_required_case"
                            if name in links
                            else "unavailable_evidence"
                        )
                else:
                    check = stage_checks.get(name, {})
                    decision = check.get("decision")
                    case["observed"] = check.get("observed")
                    case["expected"] = check.get("expected")
                    case["reasons"] = check.get(
                        "reasons",
                        [
                            "omitted_required_case"
                            if "decision_id" in stage
                            else "missing_stage"
                        ],
                    )
                    case["status"] = {"PASS": "passed", "FAIL": "failed"}.get(
                        decision, "unverified"
                    )
                    case["evidence"] = stage.get("decision_id")
                    if not decision and "decision_id" in stage:
                        reasons.add("unknown_stage_check")
                        states.add("failed")
                    elif case["status"] != "passed":
                        reasons.add(
                            "failed_check" if decision == "FAIL" else "unverified_check"
                        )
                cases.append(case)
                states.add(case["status"])
                observed.setdefault((source, name), set()).add(case["status"])
        rows.append(
            dict(
                id=row.id,
                criteria=row.criteria,
                stages=row.stages,
                evidence_source=source,
                overridden=isinstance(row, IssueOverride),
                exclusions=row.exclusions,
                cases=cases,
            )
        )
    status = (
        "failed"
        if "failed" in states
        else "passed"
        if states == {"passed"}
        else "unverified"
    )
    return dict(
        local or {},
        status=status,
        reason=sorted(reasons),
        requirements=rows,
        total_checks=len(observed),
        passed_checks=sum(s == {"passed"} for s in observed.values()),
    )


def mapping_decision(coverage):
    """Decide only the approved links, never overall business acceptance."""
    status = coverage["status"]
    rows = coverage["requirements"]
    # Completeness checks the protected plan. Never promote a summary without
    # the individual named observations, even if every reported total agrees.
    if status == "passed" and not (
        rows
        and all(
            row["cases"]
            and all(
                case.get("check")
                and case.get("evidence")
                and case["status"] == "passed"
                for case in row["cases"]
            )
            for row in rows
        )
    ):
        status = "unverified"
    return step(
        "requirements",
        "inconclusive" if status == "unverified" else status,
        "named_cases",
        "maintainer",
        "Resolve missing or failed mandatory cases",
        eligible=status == "passed",
        coverage=coverage,
    )


def recorded_refresh(db, b, action):
    row = db.execute(
        "SELECT evidence FROM issue_refreshes WHERE run=?", (b.run_id,)
    ).fetchone()
    if not row:
        require(action != "refresh", "missing_refresh")
        return None
    record = json.loads(row[0])
    require(
        record["grant_hash"] == b.grant_sha256
        and (
            record.get("head") == record["expected"] == b.head
            if action == "merge"
            else not record.get("head") and record["previous"] == b.head
        ),
        "refresh_changed",
    )
    return record


def candidate(out, db, folder, policy, gate, snapshot, refresh=None):
    b = snapshot.binding
    run, local = evidence.verified_source(out / "evidence", db, b.run_id)
    require(local["attempt"] == b.attempt, "attempt_changed")
    if b.issue:
        from .issue_delivery import status

        require(
            run.report["issue_grant"].get("checkout") == b.repository_id
            and observations.repository_id(run.report["issue_grant"]["repo"])
            == b.repository_id,
            "repository_changed",
        )
        key = tuple(run.report["intake"])
        claim = status(db, key)
        require(
            claim
            and key[2] == b.issue
            and claim["run"] == b.run_id
            and claim["revision"] == b.revision
            and claim["grant_hash"]
            == run.report["issue_grant"]["digest"]
            == b.grant_sha256,
            "grant_changed",
        )
        if gate.action in ("refresh", "merge"):
            require(claim["pr"] == b.pr and claim["head"] == b.head, "pr_changed")
            # The existing branch still contains the original candidate until dispatch.
            expected = (
                b.candidate_sha256
                if gate.action == "merge"
                else local["candidate_sha256"]
            )
            require(claim["candidate"] == expected, "candidate_changed")
            if refresh is None:
                refresh = recorded_refresh(db, b, gate.action)
            # Empty base commits can move the PR head without changing tree bytes.
            publication = strict_json(
                (run.path / "issue-publication.json").read_bytes()
            )
            require(
                publication["status"] == "submitted"
                and publication["number"] == b.pr
                and publication["commit"]
                == (refresh["previous"] if refresh else b.head)
                and publication["plan"]["host"] == key[0]
                and publication["plan"]["repository_id"] == key[1]
                and publication["plan"]["parent"] == local["base_commit"]
                and publication["plan"]["candidate"] == local["candidate_sha256"],
                "publication_changed",
            )
    else:
        require(b.repository_id == local["repository_id"], "repository_changed")
    if refresh:
        require(
            refresh["base"] == b.base
            and refresh["original_base"] == local["base_commit"]
            and refresh["patch_sha256"] == local["patch_sha256"]
            and refresh["candidate"] == b.candidate_sha256
            and refresh["manifest_sha256"] == local["manifest_sha256"]
            and refresh["verification"]["status"] == "passed"
            and refresh["review"]["verdict"] == "passed",
            "refresh_changed",
        )
        require(not gate.coverage and not gate.stages, "new_evidence_required")
    else:
        require(
            local["candidate_sha256"] == b.candidate_sha256
            and local["base_commit"] == b.base,
            "candidate_changed",
        )
    require(local["execution_type"] != "scripted", "scripted_run")
    require(
        local.get("local_check_classification") != "development",
        "independent_acceptance_required",
    )
    rows = [
        step(
            "verification",
            "passed",
            "refreshed_verification" if refresh else "verified_manifest",
            source=dict(
                base_commit=b.base,
                candidate_sha256=b.candidate_sha256,
                tree=refresh["tree"],
                original_manifest_sha256=local["manifest_sha256"],
                verification_sha256=digest(
                    json.dumps(refresh["verification"], sort_keys=True).encode()
                ),
            )
            if refresh
            else local,
        )
    ]
    if gate.action in ("create", "refresh", "merge"):
        from .execution import drafts

        _, review = drafts.verified(run)
        require(
            review.get("execution_type") == "live"
            and review["provider"] in drafts.LIVE_REVIEWERS,
            "live_review_required",
        )
        if refresh:
            rows.append(
                step(
                    "review",
                    "passed",
                    "fresh_review",
                    review_sha256=digest(
                        json.dumps(refresh["review"], sort_keys=True).encode()
                    ),
                )
            )
        else:
            rows.append(
                step(
                    "review",
                    "passed",
                    "independent_review",
                    review_id=review["review_id"],
                )
            )
    if gate.coverage:
        mapping = (
            protected(folder / "mapping.toml", snapshot.mapping_sha256)
            if snapshot.mapping_sha256
            else None
        )
        selected, local_coverage = local_requirements(
            run, mapping, policy.expected, snapshot
        )
        coverage_index = len(rows)
    if gate.maintenance:
        from .maintenance import assessment

        attempt = refresh["verification"] if refresh else run.report["attempts"][-1]
        report = assessment(
            attempt.get("maintenance"), design_proposal=attempt.get("design_proposal")
        )
        status = (
            "failed"
            if report["status"] == "failed"
            or report["documentation"] == "update_required"
            else "human_required"
            if report["human_required"]
            else "passed"
        )
        rows.append(
            step(
                "maintenance",
                status,
                "recorded_assessment",
                "maintainer",
                "Resolve guide and architecture findings",
                assessment=report,
            )
        )
    observations_rows = []
    if gate.stages:
        observations_rows, clock = stages(out, db, policy, gate, snapshot, local)
    else:
        clock = now()
    if gate.coverage:
        result = (
            requirement_coverage(selected, local_coverage, observations_rows)
            if selected
            else local_coverage
        )
        if selected and local_coverage:
            result["findings"] = verification_findings(
                run.report.get("baseline"), run.report["attempts"][-1]
            )
        rows.insert(coverage_index, mapping_decision(result))
    # Keep measurements only for explicitly mapped cases, not unrelated stage checks.
    for stage in observations_rows:
        if "checks" in stage:
            stage["checks"] = [
                {k: c[k] for k in ("id", "decision", "reasons")}
                for c in stage["checks"]
            ]
        rows.append(stage)
    require(
        db.execute(
            "SELECT status, report FROM tasks WHERE id=?", (b.run_id,)
        ).fetchone()
        == ("passed", run._saved),
        "source_changed",
    )
    return rows, clock


def conclude(record):
    gate = next(
        g
        for g in Policy.model_validate(record["policy"]).gates
        if g.action == record["snapshot"]["action"]
    )
    snapshot = Snapshot.model_validate(record["snapshot"])
    rows = (
        order(gate, snapshot, instant(record["evaluated_at"])) + record["observations"]
    )
    return dict(
        action=gate.action,
        binding=snapshot.binding.model_dump(exclude_none=True),
        status=verdict(rows),
        steps=rows,
        authorized=False,
        evaluated_at=record["evaluated_at"],
    )


def store(db, record):
    result = conclude(record)
    payload = json.dumps(dict(record, result=result), sort_keys=True, allow_nan=False)
    require(len(payload.encode()) <= 2**20, "oversized_record")
    key = digest(payload.encode())
    require(not db.in_transaction, "pending_transaction")
    with db:
        db.execute(
            "CREATE TABLE IF NOT EXISTS action_decisions_v1 (id TEXT PRIMARY KEY, payload TEXT NOT NULL)"
        )
        db.execute(
            "INSERT OR IGNORE INTO action_decisions_v1 VALUES (?,?)", (key, payload)
        )
    return dict(result, decision_id=key, historical=False)


def historical(db, key):
    require(re.fullmatch("[0-9a-f]{64}", key), "invalid_id")
    row = db.execute(
        "SELECT payload FROM action_decisions_v1 WHERE id=?", (key,)
    ).fetchone()
    require(row and digest(row[0].encode()) == key, "missing_or_changed_decision")
    record = strict_json(row[0].encode())
    result = conclude(record)
    require(result == record["result"], "replay_mismatch")
    return dict(result, decision_id=key, historical=True, matches=True)


def check(
    repo,
    out,
    db,
    action,
    issue,
    base,
    *,
    expected=None,
    root=None,
    refresh=None,
    require_mappings=False,
):
    require(
        action in ("execute", "create", "refresh", "merge", "release", "deployment")
        and issue >= 0,
        "unknown_action",
    )
    checkout = observations.repository_id(repo)
    require(
        checkout and not out.resolve().is_relative_to(repo.resolve()), "unsafe_state"
    )
    private(out.stat())
    folder = out / "decisions" / checkout
    path = folder / f"{issue}-{action}.json"
    raw = read(path, protected=True)
    snapshot = Snapshot.model_validate(strict_json(raw))
    b = snapshot.binding
    require(
        snapshot.action == action
        and b.issue == issue
        and b.repository_id == checkout
        and b.base == base,
        "binding_changed",
    )
    require(bool(issue) == bool(b.revision), "missing_issue_revision")
    if action != "deployment":
        require(not b.environment and not b.deployment_id, "unexpected_deployment")
    if action not in ("refresh", "merge"):
        require(not b.head and not b.pr, "unexpected_pr")
    if action in ("create", "refresh", "merge"):
        require(issue and b.revision, "missing_issue")
    if action in ("refresh", "merge"):
        require(b.head and b.pr, "missing_pr_identity")
    for field, value in (expected or {}).items():
        require(getattr(b, field) == value, "changed_" + field)
    config = workspace.base_blob(
        root or repo, b.base, ".factory/decisions.toml", 262144
    )
    require(digest(config) == b.policy_sha256, "unapproved_policy")
    policy = Policy.model_validate(tomllib.loads(config.decode()))
    gate = next((g for g in policy.gates if g.action == action), None)
    require(gate, "action_not_configured")
    require(not require_mappings or gate.coverage, "mandatory_mappings_not_configured")
    if not gate.stages:
        require(not b.artifact_sha256 and not b.build_ref, "unexpected_build")
    if action == "execute":
        require(
            issue and "issue" in gate.events and "scope" in gate.events,
            "issue_and_scope_required",
        )
        require(
            not b.run_id and not b.attempt and not b.candidate_sha256,
            "unexpected_candidate",
        )
        rows, clock = [], now()
    else:
        require(b.run_id and b.attempt and b.candidate_sha256, "missing_candidate")
        rows, clock = candidate(out, db, folder, policy, gate, snapshot, refresh)
    protected(path, digest(raw))
    return store(
        db,
        dict(
            policy=policy.model_dump(),
            snapshot=snapshot.model_dump(),
            evaluated_at=clock,
            observations=rows,
        ),
    )


def guidance(result):
    """Project the existing verdict, outside the stored and replayed payload."""
    if result["status"] == "passed":
        selected = dict(
            step_index=None,
            step="authority",
            reason="prerequisites_passed",
            owner="operator",
            next_action=f"Check separate authorization and protections for {result['action']}",
        )
    else:
        index, row = next(
            (i, row)
            for i, row in enumerate(result["steps"])
            if row["status"] == result["status"]
        )
        selected = {k: row[k] for k in ("step", "owner", "reason", "next_action")}
        selected["step_index"] = index
        if row["reason"] == "recorded_outcome":
            selected["next_action"] = {
                "pending": "Wait for the current result",
                "human_required": "Request a human decision for this revision",
                "failed": "Investigate the failure before requesting a new check",
                "blocked": "Resolve the reported blocker with the source",
                "inconclusive": "Obtain a conclusive result for this revision",
                "advisory": "Request a definitive result from the approved source",
            }[row["status"]]
        elif row["reason"] in ("wrong_or_expired_source", "future_record"):
            selected["next_action"] = "Obtain a current record from the approved source"
    return dict(result, next_step=selected)


def blocked(name, reason, action):
    return dict(
        status="blocked",
        authorized=False,
        historical=False,
        steps=[step(name, "blocked", reason, next_action=action)],
    )


def evaluate(*args, **kwargs):
    try:
        result = check(*args, **kwargs)
    except ERRORS as exc:
        reason = "invalid_or_missing_protected_input"
        if isinstance(exc, Blocked):
            reason = str(exc)
        elif traceability.ambiguous_requirement(exc):
            reason = "ambiguous_requirement"
        result = blocked(
            "integrity",
            reason,
            "Check the protected inputs and exact binding before retrying",
        )
    return guidance(result)


def next_message(result):
    row = result["next_step"]
    return f"{row['step']} ({row['reason']}) · {row['owner']}: {row['next_action']}"


def output(result, as_json, brief=False):
    if as_json:
        typer.echo(json.dumps(result, allow_nan=False))
    else:
        if result["historical"]:
            typer.echo(
                f"Historical result at {result['evaluated_at']} · not a current check"
            )
        typer.echo(f"{result['status']} · prerequisites only · no write authority")
        if not result["historical"]:
            typer.echo(f"Next: {next_message(result)}")
        for row in [] if brief else result["steps"]:
            if "eligible" in row:
                typer.echo(
                    f"Mandatory mappings eligible: {'yes' if row['eligible'] else 'no'}"
                )
            typer.echo(
                f"{row['step']}: {row['status']} ({row['reason']}) {row['owner']}: {row['next_action'] or '-'}"
            )
        if "decision_id" in result:
            typer.echo(result["decision_id"])
    if not result["historical"]:
        raise typer.Exit(
            {"passed": 0, "failed": 1, "blocked": 2}.get(result["status"], 3)
        )


@app.command("check")
def preview(
    action: str,
    repo: Path = typer.Option(...),
    issue: int = 0,
    base: str = "HEAD",
    head: str | None = None,
    run_id: str | None = None,
    candidate_sha256: str | None = None,
    brief: bool = typer.Option(
        False,
        "--brief",
        help="Show only the verdict, next step and decision ID in text output.",
    ),
    require_mappings: bool = typer.Option(
        False,
        "--require-mappings",
        help="Block if this action lacks mandatory requirement mappings.",
    ),
    out: Path | None = None,
    as_json: bool = typer.Option(False, "--json"),
):
    """Record a local snapshot assessment. No remote lookup or write."""
    state = out or observations.home()
    try:
        from .issue_delivery import external

        root = repo.resolve()
        external(root, state)
        evidence.checked_database(state)
        with closing(connect(state)) as db:
            expected = dict(head=head, run_id=run_id, candidate_sha256=candidate_sha256)
            result = evaluate(
                root,
                state,
                db,
                action,
                issue,
                workspace.revision(root, base, offline=True),
                expected={k: v for k, v in expected.items() if v is not None},
                require_mappings=require_mappings,
            )
    except ERRORS:
        result = guidance(
            blocked(
                "state",
                "invalid_state_or_revision",
                "Check the private state location and base revision",
            )
        )
    output(result, as_json, brief)


@app.command("replay")
def replay(
    decision_id: str,
    out: Path | None = None,
    as_json: bool = typer.Option(False, "--json"),
):
    """Recompute the historical conclusion only. No current authorization."""
    try:
        with closing(evidence.readonly(out or observations.home())) as db:
            result = historical(db, decision_id)
    except ERRORS:
        result = blocked(
            "history",
            "invalid_history",
            "Check the decision ID and original private state",
        )
    output(guidance(result), as_json)
