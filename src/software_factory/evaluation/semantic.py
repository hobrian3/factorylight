"""Evaluate blinded maintenance judgments. Keep live adjudication evidence private."""

import json
from pathlib import Path
from time import monotonic
from typing import Literal
from uuid import uuid4

from pydantic import Field

from .. import artifacts, evidence_source, updates
from ..agents.reviewer import LIVE_REVIEWERS
from ..harness.requirements import unique_object
from ..maintenance import rubric
from ..maintenance.cleanup import digest, private, require
from ..models import Model
from ..review_result import Detail
from . import summarize


class ClaimFinding(Model):
    # Only adjudication fields, never the provider summary, usage or suggestions.
    file: Detail
    line: int = Field(ge=1)
    rule: Detail
    category: Literal["architecture", "requirements"]
    severity: Literal["critical", "high", "medium", "low"]
    evidence: Detail
    expected: Detail
    observed: Detail
    impact: Detail


class Claim(Model):
    identity: rubric.Hash
    iteration: int
    case: int
    verdict: Literal["passed", "changes_requested"]
    findings: list[ClaimFinding] = Field(max_length=16)


def _score(label, result):
    if result is None:
        return dict(outcome="error")
    if result.verdict == "insufficient_evidence":
        return dict(outcome="fn" if label else "abstained")
    if not label:
        return dict(outcome="fp" if result.findings else "tn")
    for finding in result.findings:
        if (
            result.verdict == "changes_requested"
            and (finding.file, finding.line, finding.rule)
            == (label.file, label.line, label.rule)
            and label.mechanism.casefold() in finding.observed.casefold()
            and label.consequence.casefold() in finding.impact.casefold()
        ):
            return dict(
                outcome="tp", severity_correct=finding.severity == label.severity
            )
    return dict(outcome="fn")


def _row(iteration, case, result, duration=0, usage=None):
    # Include the rule in summarize's consistency signature.
    review = dict(
        patch_sha256=digest(case.files),
        verdict=result.verdict if result else None,
        duration_seconds=duration,
        usage=usage if isinstance(usage, dict) else None,
        findings=[
            dict(
                file=f.file,
                line=f.line,
                category=(f.category, f.rule),
                severity=f.severity,
            )
            for f in (result.findings if result else [])
        ],
    )
    return dict(iteration=iteration, review=review, **_score(case.expected, result))


def _metrics(rows):
    metrics = summarize(rows)
    metrics["abstentions"] = sum(
        row["review"]["verdict"] == "insufficient_evidence" for row in rows
    )
    return metrics


def rescore(repo, grant, policy, cases, identity, metrics):
    """Reproduce every qualification input from the approved private evidence."""
    from ..issue_delivery import external

    path = Path(grant.calibration).with_name("claims.json")
    external(repo, path)
    raw = evidence_source.read(path, protected=True, limit=8 * 1024 * 1024)
    require(rubric.sha(raw) == grant.adjudicated_sha256, "Claims changed")
    claims = json.loads(raw.decode("utf-8"), object_pairs_hook=unique_object)
    require(
        isinstance(claims, list) and len(claims) == metrics["reviews"],
        "Incomplete claims",
    )
    rows = []
    for position, data in enumerate(claims):
        iteration, index = divmod(position, len(cases))
        claim = Claim.model_validate(data)
        require(
            claim.identity == identity
            and claim.iteration == iteration + 1
            and claim.case == index + 1
            and (claim.verdict == "changes_requested") == bool(claim.findings),
            "Invalid claim binding or verdict",
        )
        case = cases[index]
        rubric.validate_findings(claim.findings, case.files, policy.rubric)
        rows.append(_row(claim.iteration, case, claim))
    actual = _metrics(rows)
    # Time and usage are observations, not qualification inputs.
    for key in (
        "reviews",
        "execution_failures",
        "abstentions",
        "candidate",
        "finding",
        "repeated_candidates",
        "consistency",
    ):
        require(metrics[key] == actual[key], "Claims do not reproduce calibration")
    return actual


def _script(repo, responses, count):
    if responses is None:
        control = dict(
            schema_version=1, verdict="passed", summary="Scripted control", findings=[]
        )
        return [json.dumps(control).encode()] * count
    raw = private(repo, Path(responses).absolute())
    try:
        values = json.loads(raw, object_pairs_hook=unique_object)
    except (ValueError, RecursionError):
        raise ValueError("Invalid scripted reviews") from None
    require(
        isinstance(values, list)
        and len(values) == count
        and all(isinstance(item, dict) for item in values),
        "Supply one scripted review per maintenance case",
    )
    return [json.dumps(item).encode() for item in values]


def _check_destination(repo, directory):
    from ..issue_delivery import external

    external(repo, directory)
    require(directory.resolve() == directory, "Use an unlinked private state path")


def experiment(out, repeat, live, model, max_calls, agent, approval, responses=None):
    """Return the evaluation report. Its directory is an absolute path string."""
    require(type(live) is bool and approval, "Specify maintenance evaluation approval")
    repo = Path.cwd()
    directory = Path(out).absolute() / "evaluations" / uuid4().hex
    approval = Path(approval).absolute()
    permission = private(repo, approval)
    policy, grant = rubric.load(repo, permission)
    cases = rubric.corpus(repo, grant, policy.rubric)
    require(
        type(repeat) is int and 1 <= repeat * len(cases) <= 40,
        "Require 1 to 40 reviews",
    )
    if live:
        _check_destination(repo, directory)
        require(responses is None, "--responses conflicts with --live")
        require(
            agent == grant.agent
            and agent in LIVE_REVIEWERS
            and model == grant.model
            and "evaluation" in grant.triggers,
            "Evaluation not approved for this reviewer and model",
        )
        require(
            type(max_calls) is int and repeat * len(cases) <= max_calls <= 40,
            "Check --max-calls",
        )
    else:
        require(
            model is None and max_calls is None, "Model and call budget require --live"
        )

        script = _script(repo, responses, len(cases))

    identity = rubric.identity(policy, grant)
    rows = []
    claims = []
    for iteration in range(1, repeat + 1):
        for index, case in enumerate(cases):
            head = digest(case.files)
            reviewer = None
            start = monotonic()
            if live:
                request = rubric.request(case.files, head, policy.rubric, "evaluation")
                require(not updates.offline(), "Live evaluation prohibited offline")
                require(
                    private(repo, approval) == permission, "Evaluation approval changed"
                )
                try:
                    reviewer = LIVE_REVIEWERS[agent](model)
                    response = reviewer.review(request, grant.timeout)
                except Exception:
                    # Provider errors can contain private inputs. Never retry or log them.
                    response = None
                require(
                    private(repo, approval) == permission, "Evaluation approval changed"
                )
            else:
                response = script[index]
            duration = monotonic() - start
            result = None
            if isinstance(response, bytes):
                try:
                    result = rubric.parse(response, case.files, policy.rubric)
                except (ValueError, RecursionError):
                    pass
            if live:
                # Literal overlap cannot establish meaning. Preserve the claims for
                # independent adjudication, never in the CLI output or receipt.
                claims.append(
                    dict(
                        identity=identity,
                        iteration=iteration,
                        case=index + 1,
                        verdict=result.verdict if result else None,
                        findings=[
                            f.model_dump(include=set(ClaimFinding.model_fields))
                            for f in (result.findings if result else [])
                        ],
                    )
                )
            rows.append(
                _row(
                    iteration, case, result, duration, getattr(reviewer, "usage", None)
                )
            )

    metrics = _metrics(rows)
    for row in rows:
        row["review"].pop("usage")
        row["review"].pop("findings")
    quality = rubric.quality(metrics, policy, grant)
    calibration = dict(
        identity=identity,
        execution_type="live" if live else "scripted",
        quality=quality,
        qualification=quality if live else "unverified",
        metrics=metrics,
    )
    if live:
        _check_destination(repo, directory)
    directory.mkdir(mode=0o700, parents=True)
    if live:
        path = directory / "claims.json"
        artifacts.write(path, claims)
        path.chmod(0o600)
        metrics["claims_sha256"] = rubric.sha(path.read_bytes())
    report = dict(directory=str(directory), rows=rows, **calibration)
    artifacts.write(directory / "report.json", report)
    pin = directory / "calibration.json"
    artifacts.write(pin, calibration)
    pin.chmod(0o600)
    return report
