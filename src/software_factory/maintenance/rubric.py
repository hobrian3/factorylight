"""Pinned, advisory semantic assessment. Neither scores nor citations prove truth."""

import json
import math
import tomllib
from pathlib import Path
from typing import Annotated

from pydantic import Field

from .. import observations, workspace
from ..agents import reviewer
from ..harness.requirements import unique_object
from ..models import Model, Task, Text
from ..review_result import PRIORITY, SemanticReview
from . import rules
from .cleanup import digest, private, require, sha

Rate = Annotated[float, Field(ge=0, le=1, allow_inf_nan=False)]
Hash = Annotated[str, Field(pattern=r"^[a-f0-9]{64}$")]


class Thresholds(Model):
    precision: Rate = 0.9
    recall: Rate = 0.9
    false_positive_rate: Rate = 0.05
    severity_accuracy: Rate = 0.9
    consistency: Rate = 0.9


class Permission(Model):
    repository: Text
    triggers: list[Text]
    paths: list[Text] = Field(min_length=1, max_length=10)
    budget: int = Field(ge=1, le=10)
    timeout: int = Field(ge=10, le=120)
    agent: Text
    model: Text | None = None
    policy_sha256: Hash | None = None
    corpus: Text | None = None
    corpus_sha256: Hash | None = None
    thresholds: Thresholds = Field(default_factory=Thresholds)
    calibration: Text | None = None
    calibration_sha256: Hash | None = None
    adjudicated_sha256: Hash | None = None


def pinned(repo, name, expected):
    require(name and Path(name).is_absolute(), "Use an absolute private file")
    path = Path(name)
    raw = private(repo, path).encode()
    require(
        sha(raw) == expected and path.read_bytes() == raw, "Check pinned UTF-8 input"
    )
    return raw


def load(repo, permission):
    grant = Permission.model_validate(tomllib.loads(permission))
    policy, fingerprint = rules.policy(repo, workspace.revision(repo))
    require(
        policy.rubric
        and grant.policy_sha256 == fingerprint
        and grant.repository == observations.repository_id(repo)
        and grant.model
        and grant.agent in reviewer.LIVE_REVIEWERS
        and grant.corpus
        and grant.corpus_sha256
        and "evaluation" in grant.triggers,
        "Use a pinned maintenance evaluation grant for this repository",
    )
    return policy, grant


def identity(policy, grant):
    from ..evaluation import semantic

    prompts = {}
    for trigger in ("evaluation", "release", "scheduled"):
        template = request({"sample.py": "pass"}, "snapshot", policy.rubric, trigger)
        prompts[trigger] = reviewer.guidance(template) + template.model_dump_json()
    adapter = "copilot.py" if grant.agent == "copilot" else "codex.py"
    return digest(
        dict(
            version=4,
            scorer=sha(Path(semantic.__file__).read_bytes()),
            summary=sha(Path(semantic.__file__).with_name("__init__.py").read_bytes()),
            repository=grant.repository,
            agent=grant.agent,
            model=grant.model,
            policy=grant.policy_sha256,
            corpus=grant.corpus_sha256,
            thresholds=grant.thresholds.model_dump(),
            timeout=grant.timeout,
            rubric=policy.model_dump()["rubric"],
            prompts=prompts,
            rubric_source=sha(Path(__file__).read_bytes()),
            adapter=sha(Path(reviewer.__file__).with_name(adapter).read_bytes()),
            reviewer=sha(Path(reviewer.__file__).read_bytes()),
            schema=SemanticReview.model_json_schema(),
        )
    )


def request(context, head, criteria, trigger):
    verification = dict(maintenance_snapshot=True, status="unverified", trigger=trigger)
    if criteria:
        verification["rubric"] = {k: v.model_dump() for k, v in criteria.items()}
    return reviewer.ReviewInput(
        task=None,
        base_commit=head,
        patch_sha256=digest(context),
        diff="",
        original={},
        candidate=context,
        verification=verification,
    )


def parse(raw, context, criteria):
    require(len(raw) <= 128000, "Oversized assessment")
    result = SemanticReview.model_validate(
        json.loads(raw, object_pairs_hook=unique_object)
    )
    require(result.verdict != "passed" or not result.findings, "Contradictory verdict")
    validate_findings(result.findings, context, criteria)
    return result


def validate_findings(findings, context, criteria):
    for f in findings:
        rule = criteria.get(f.rule)
        lines = context.get(f.file, "").split("\n")
        require(
            rule
            and f.category
            == ("architecture" if rule.domain == "architecture" else "requirements")
            and f.line <= len(lines)
            and lines[f.line - 1].strip() == f.evidence,
            "Unsupported rule, category or source citation",
        )


def quality(metrics, policy, grant):
    # An absent denominator, abstention or partial repeat is not a zero error rate.
    c, f = metrics["candidate"], metrics["finding"]
    rates = dict(
        precision=f["precision"],
        recall=c["recall"],
        false_positive_rate=c["false_positive_rate"],
        severity_accuracy=f["severity_accuracy"],
        consistency=metrics["consistency"],
    )
    if (
        metrics["execution_failures"]
        or metrics["abstentions"]
        or not metrics["repeated_candidates"]
        or any(
            type(x) not in (float, int) or not 0 <= x <= 1 or not math.isfinite(x)
            for x in rates.values()
        )
    ):
        return "unverified"
    for key, target in grant.thresholds.model_dump().items():
        if rates[key] > target if key == "false_positive_rate" else rates[key] < target:
            return "below_threshold"
    if any(c.risk == "high" for c in policy.rubric.values()) and rates["recall"] != 1:
        return "below_threshold"
    return "met"


class Label(Model):
    file: str
    line: int = Field(ge=1)
    rule: str
    severity: str
    mechanism: str = Field(max_length=160)
    consequence: str = Field(max_length=160)


class Case(Model):
    files: dict[str, str] = Field(min_length=1)
    expected: Label | None


def corpus(repo, grant, criteria):
    raw = pinned(repo, grant.corpus, grant.corpus_sha256)
    try:
        data = json.loads(raw, object_pairs_hook=unique_object)
        require(isinstance(data, list) and 4 <= len(data) <= 20, "Invalid case count")
        cases = [Case.model_validate(item) for item in data]
        for case in cases:
            Task.relative(list(case.files))
            for name, text in case.files.items():
                require(
                    name.strip() and text.strip() and "\0" not in text, "Invalid file"
                )
            if label := case.expected:
                lines = case.files.get(label.file, "").split("\n")
                require(
                    label.line <= len(lines)
                    and lines[label.line - 1].strip()
                    and label.severity in PRIORITY
                    and label.mechanism.strip()
                    and label.consequence.strip(),
                    "Invalid label",
                )
    except (ValueError, RecursionError):
        raise ValueError("Invalid maintenance corpus or label") from None
    require(len({digest(c.files) for c in cases}) == len(cases), "Duplicate context")
    require(
        criteria
        and {c.expected.rule if c.expected else None for c in cases}
        == {*criteria, None},
        "Require controls and defects for all configured rules",
    )
    return cases


def _complete_metrics(metrics, cases):
    # Only complete, repeated evaluations can qualify. Rebuild every rate for
    # which the receipt includes counts. Other rates must be possible fractions.
    if not isinstance(metrics, dict):
        return False
    c, f = metrics.get("candidate"), metrics.get("finding")
    for source, keys in (
        (
            metrics,
            ("reviews", "repeated_candidates", "execution_failures", "abstentions"),
        ),
        (c, ("tp", "fp", "tn", "fn")),
        (f, ("tp", "fp", "fn")),
    ):
        if not isinstance(source, dict) or any(
            type(source.get(k)) is not int or source[k] < 0 for k in keys
        ):
            return False
    reviews = metrics["reviews"]
    repeat, remainder = divmod(reviews, len(cases))
    controls = sum(case.expected is None for case in cases) * repeat
    tp, fp, fn = c["tp"], c["fp"], c["fn"]
    if (
        remainder
        or not 2 <= repeat <= 10
        or reviews > 40
        or metrics["repeated_candidates"] != len(cases)
        or metrics["execution_failures"]
        or metrics["abstentions"]
        or not tp
        or tp + fn != reviews - controls
        or fp + c["tn"] != controls
        or f["tp"] != tp
        or f["fn"] != fn
        or not fp <= f["fp"] <= 16 * (tp + fp + fn) - tp
    ):
        return False
    for actual, expected in (
        (c.get("precision"), tp / (tp + fp)),
        (c.get("recall"), tp / (tp + fn)),
        (c.get("false_positive_rate"), fp / controls),
        (f.get("precision"), tp / (tp + f["fp"])),
        (f.get("recall"), tp / (tp + fn)),
    ):
        if type(actual) not in (int, float) or actual != expected:
            return False
    for rate, count in (
        (metrics.get("consistency"), len(cases)),
        (f.get("severity_accuracy"), tp),
    ):
        if type(rate) not in (int, float) or rate not in {
            i / count for i in range(count + 1)
        }:
            return False
    # Each consistent case consumes a full group of identical outcomes.
    # Sorting can hide a different first matching severity only if every
    # repeat in that group contains an extra finding.
    correct = round(f["severity_accuracy"] * tp)
    detections = (correct, tp - correct) if f["fp"] - fp < repeat else (tp,)
    consistent = round(metrics["consistency"] * len(cases))
    if consistent > sum(n // repeat for n in (*detections, fn, fp, c["tn"])):
        return False
    inconsistent = len(cases) - consistent
    if not inconsistent and f["fp"] % repeat:
        return False
    # Without an FP, FN or wrong severity, each review has the same signature
    # as every other correct review of that case.
    return inconsistent <= f["fp"] + fn + (tp - correct)


def calibrated(repo, policy, fingerprint, grant):
    from ..evaluation.semantic import rescore

    require(
        grant.policy_sha256 == fingerprint and grant.model,
        "Pin the model and rubric policy",
    )
    cases = corpus(repo, grant, policy.rubric)
    receipt = json.loads(
        pinned(repo, grant.calibration, grant.calibration_sha256),
        object_pairs_hook=unique_object,
    )
    key = identity(policy, grant)
    require(
        isinstance(receipt, dict)
        and receipt.get("identity") == key
        and receipt.get("execution_type") == "live"
        and receipt.get("qualification") == receipt.get("quality") == "met"
        and _complete_metrics(receipt.get("metrics"), cases)
        and grant.adjudicated_sha256
        and grant.adjudicated_sha256 == receipt["metrics"].get("claims_sha256"),
        "Require operator-approved live calibration for the current review",
    )
    actual = rescore(repo, grant, policy, cases, key, receipt["metrics"])
    require(
        quality(actual, policy, grant) == "met", "Recomputed scores below threshold"
    )
    return key
