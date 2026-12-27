"""One explicitly budgeted assessment per snapshot. Never called by PR checks."""

import json
import tomllib
from pathlib import Path

from .. import updates
from ..agents.reviewer import LIVE_REVIEWERS
from ..review_result import ReviewResult
from . import rubric, rules
from .cleanup import digest, private, require


def _validate_snapshot(verdict, findings):
    require(
        verdict != "passed" or not findings, "A snapshot pass must have no findings"
    )


def review(db, repo, root, path, result, trigger, valid):
    path = Path(path).absolute()
    raw = private(repo, path)
    grant = rubric.Permission.model_validate(tomllib.loads(raw))
    owner = result["repository"]
    head = result["head"]
    require(
        grant.repository == owner
        and trigger in grant.triggers
        and grant.agent in LIVE_REVIEWERS,
        "Review not approved for this repository, trigger or reviewer",
    )
    config, policy = rules.policy(root, head)
    require(policy == result["policy"], "Maintenance policy changed")
    binding = None
    if config.rubric:
        result["semantic"]["reason"] = "calibration_required"
        binding = rubric.calibrated(repo, config, policy, grant)
        result["semantic"].update(identity=binding, reason="review_incomplete")
    elif grant.policy_sha256 is not None:
        require(grant.policy_sha256 == policy, "Review policy changed")
    files, gaps, _ = rules.snapshot(root, head, config)
    context = {name: files.get(name) for name in grant.paths}
    require(
        not gaps and all(context.values()) and len(json.dumps(context)) <= 48000,
        "Check approved review paths and 48k context limit",
    )
    key = digest(
        [
            owner,
            head,
            policy,
            trigger,
            digest(raw),
            rules.VERSION,
            *([binding] if binding else []),
        ]
    )
    db.execute(
        "CREATE TABLE IF NOT EXISTS maintenance_reviews(owner TEXT,id TEXT PRIMARY KEY,grant_id TEXT,body TEXT)"
    )
    with db:
        db.execute("BEGIN IMMEDIATE")
        row = db.execute(
            "SELECT body FROM maintenance_reviews WHERE id=?", (key,)
        ).fetchone()
        if row:
            require(
                row[0],
                "Previous review uncertain. Inspect before renewing authorization",
            )
            receipt = json.loads(row[0])
            _validate_snapshot(receipt["verdict"], receipt["findings"])
            return receipt
        require(not updates.offline(), "Offline. Use saved reviews only")
        if trigger == "scheduled":
            require(valid and valid(), "Watcher grant changed")
        require(
            db.execute(
                "SELECT count(*) FROM maintenance_reviews WHERE owner=? AND grant_id=?",
                (owner, digest(raw)),
            ).fetchone()[0]
            < grant.budget,
            "Review budget exhausted",
        )
        db.execute(
            "INSERT INTO maintenance_reviews VALUES(?,?,?,NULL)",
            (owner, key, digest(raw)),
        )
    request = rubric.request(context, head, config.rubric, trigger)
    if binding:
        require(
            binding == rubric.calibrated(repo, config, policy, grant),
            "Calibration changed",
        )
    require(not updates.offline(), "Offline. Use saved reviews only")
    if trigger == "scheduled":
        require(valid and valid(), "Watcher grant changed")
    require(raw == private(repo, path), "Review grant changed")
    response = LIVE_REVIEWERS[grant.agent](grant.model).review(request, grant.timeout)
    require(
        len(response) <= 128000
        and raw == private(repo, path)
        and (trigger != "scheduled" or valid()),
        "Invalid review or changed permission",
    )
    if binding:
        require(
            binding == rubric.calibrated(repo, config, policy, grant),
            "Calibration changed",
        )
        result["semantic"]["reason"] = "unsupported_assessment"
        assessment = rubric.parse(response, context, config.rubric)
    else:
        assessment = ReviewResult.model_validate_json(response)
    _validate_snapshot(assessment.verdict, assessment.findings)
    findings = []
    for item in assessment.findings:
        require(
            item.file in context
            and item.line <= len(context[item.file].splitlines())
            and item.impact,
            "Missing review location or impact",
        )
        findings.append(
            dict(
                rule="REVIEW",
                path=item.file,
                line=item.line,
                symbol=f"{item.rule if binding else item.category}-{item.line}",
                severity="advisory",
                reviewer_severity=item.severity,
                confidence=item.confidence,
                source="reviewer",
                change="present",
                action=item.recommendation,
                after=digest(
                    [context[item.file].splitlines()[item.line - 1], item.evidence]
                ),
                evidence=item.evidence,
                reason=item.description,
                impact=item.impact,
                example=item.suggested_test,
            )
        )
        if binding:
            findings[-1].update(
                criterion=item.rule,
                requirement=config.rubric[item.rule].requirement,
                expected=item.expected,
                observed=item.observed,
                reference="line_matched",
            )
    receipt = dict(
        id=key,
        agent=grant.agent,
        model=grant.model,
        verdict=assessment.verdict,
        summary=assessment.summary,
        findings=findings,
    )
    with db:
        db.execute(
            "UPDATE maintenance_reviews SET body=? WHERE id=?",
            (json.dumps(receipt), key),
        )
    return receipt
