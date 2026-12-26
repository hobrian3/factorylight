"""Strict, bounded evidence records and filesystem-independent policy evaluation."""

import json
import math
import operator
import re
from datetime import datetime, timedelta, timezone
from typing import Annotated, Literal

from pydantic import Field, StringConstraints, field_validator, model_validator

from .models import Model

Identifier = Annotated[
    str,
    StringConstraints(
        min_length=1, max_length=128, pattern=r"^[A-Za-z0-9][A-Za-z0-9_.:/@+-]*$"
    ),
]
FileIdentifier = Annotated[
    str, StringConstraints(pattern=r"^[A-Za-z0-9][A-Za-z0-9_.-]{0,95}$")
]
Sha256 = Annotated[str, StringConstraints(pattern=r"^[0-9a-f]{64}$")]
RunId = Annotated[str, StringConstraints(pattern=r"^[0-9a-f]{32}$")]
Version = Annotated[int, Field(strict=True, ge=1, le=1)]
Number = int | float
Timestamp = Annotated[str, StringConstraints(max_length=27)]


def _time(value: str) -> datetime:
    if not re.fullmatch(r"\d{4}-\d{2}-\d{2}T\d{2}:\d{2}:\d{2}(?:\.\d{1,6})?Z", value):
        raise ValueError("invalid_timestamp")
    try:
        return datetime.fromisoformat(value[:-1] + "+00:00")
    except ValueError:
        raise ValueError("invalid_timestamp") from None


def _finite(value):
    if type(value) not in (bool, int, float):
        raise ValueError("invalid_value")
    if type(value) is float and not math.isfinite(value):
        raise ValueError("invalid_value")
    return value


class _Check(Model):
    id: Identifier
    metric: Identifier
    operator: Literal["eq", "lte", "gte"]
    threshold: bool | Number
    unit: Identifier
    required: bool
    min_samples: int = Field(default=1, ge=1)
    min_window_seconds: int = Field(default=0, ge=0)

    _threshold = field_validator("threshold", mode="before")(_finite)

    @model_validator(mode="after")
    def boolean_equality(self):
        if type(self.threshold) is bool and self.operator != "eq":
            raise ValueError("invalid_operator")
        return self


class _Stage(Model):
    id: FileIdentifier
    scope: Literal["candidate", "artifact", "deployment"]
    producer: Identifier
    max_age_seconds: int = Field(ge=0)
    checks: list[_Check] = Field(min_length=1, max_length=256)

    @model_validator(mode="after")
    def unique_checks(self):
        if len({check.id for check in self.checks}) != len(self.checks):
            raise ValueError("duplicate_check")
        if not any(check.required for check in self.checks):
            raise ValueError("required_check_missing")
        return self


class Policy(Model):
    version: Version
    target: FileIdentifier
    stages: list[_Stage] = Field(min_length=1, max_length=64)

    @model_validator(mode="after")
    def unique_stages(self):
        if len({stage.id for stage in self.stages}) != len(self.stages):
            raise ValueError("duplicate_stage")
        return self


class Receipt(Model):
    version: Version
    receipt_id: FileIdentifier
    repository_id: Sha256
    target: FileIdentifier
    stage: FileIdentifier
    producer: Identifier
    subject_id: Identifier
    run_id: RunId
    attempt: int = Field(ge=1)
    manifest_sha256: Sha256
    candidate_sha256: Sha256
    policy_sha256: Sha256
    evidence_sha256: Sha256
    simulated: bool
    artifact_sha256: Sha256 | None = None
    build_ref: Identifier | None = None
    environment: Identifier | None = None
    deployment_id: Identifier | None = None
    running_sha256: Sha256 | None = None
    deployment_start: Timestamp | None = None

    @field_validator("deployment_start")
    @classmethod
    def valid_start(cls, value):
        if value is not None:
            _time(value)
        return value


class _Measured(Model):
    check_id: Identifier
    metric: Identifier
    status: Literal["measured"]
    value: bool | Number
    unit: Identifier
    samples: int = Field(ge=0)
    window_start: Timestamp
    window_end: Timestamp

    _value = field_validator("value", mode="before")(_finite)

    @model_validator(mode="after")
    def valid_window(self):
        if _time(self.window_start) > _time(self.window_end):
            raise ValueError("invalid_window")
        return self


class _Unavailable(Model):
    check_id: Identifier
    metric: Identifier
    status: Literal["skipped", "errored", "unavailable"]


class Evidence(Model):
    version: Version
    target: FileIdentifier
    stage: FileIdentifier
    producer: Identifier
    subject_id: Identifier
    observations: list[
        Annotated[_Measured | _Unavailable, Field(discriminator="status")]
    ] = Field(max_length=256)

    @model_validator(mode="after")
    def unique_observations(self):
        ids = [observation.check_id for observation in self.observations]
        if len(set(ids)) != len(ids):
            raise ValueError("duplicate_observation")
        return self


def strict_json(data: bytes) -> dict:
    """Decode one UTF-8 JSON object, rejecting duplicates at every depth."""

    def pairs(items):
        result = {}
        for key, value in items:
            if key in result:
                raise ValueError("duplicate_field")
            result[key] = value
        return result

    def constant(_):
        raise ValueError("invalid_json")

    if type(data) is not bytes:
        raise ValueError("invalid_json")
    try:
        value = json.loads(
            data.decode("utf-8"),
            object_pairs_hook=pairs,
            parse_constant=constant,
            parse_float=lambda value: _finite(float(value)),
        )
    except (ValueError, UnicodeError, RecursionError):
        raise ValueError("invalid_json") from None
    if type(value) is not dict:
        raise ValueError("invalid_json")
    return value


def evaluate(
    policy: Policy, receipt: Receipt, evidence: Evidence, clock: datetime
) -> dict:
    """Evaluate a single receipt stage. Structural failures always block evaluation."""
    if (
        not isinstance(clock, datetime)
        or clock.tzinfo is None
        or clock.utcoffset() != timedelta(0)
    ):
        raise ValueError("invalid_clock")
    clock = clock.astimezone(timezone.utc)
    if policy.target != receipt.target or receipt.target != evidence.target:
        raise ValueError("target_mismatch")
    stages = {stage.id: stage for stage in policy.stages}
    if receipt.stage != evidence.stage or receipt.stage not in stages:
        raise ValueError("stage_mismatch")
    stage = stages[receipt.stage]
    if stage.producer != receipt.producer or receipt.producer != evidence.producer:
        raise ValueError("producer_mismatch")
    if receipt.subject_id != evidence.subject_id:
        raise ValueError("subject_mismatch")
    artifact_fields = {"artifact_sha256", "build_ref"}
    deployment_fields = {
        "environment",
        "deployment_id",
        "running_sha256",
        "deployment_start",
    }
    needed = artifact_fields if stage.scope == "artifact" else set()
    if stage.scope == "deployment":
        needed = artifact_fields | deployment_fields
    for field in sorted(artifact_fields | deployment_fields):
        if field in needed:
            if getattr(receipt, field) is None:
                raise ValueError("missing_scope_field")
        elif field in receipt.model_fields_set:
            raise ValueError("forbidden_scope_field")
    deployment_start = None
    if stage.scope == "deployment":
        if receipt.running_sha256 != receipt.artifact_sha256:
            raise ValueError("artifact_mismatch")
        deployment_start = _time(receipt.deployment_start)
        if deployment_start > clock:
            raise ValueError("future_deployment")
    checks = {check.id: check for check in stage.checks}
    observations = {
        observation.check_id: observation for observation in evidence.observations
    }
    # Validate all observations before calculating any decision, including optional checks.
    for observation in evidence.observations:
        if observation.check_id not in checks:
            raise ValueError("unknown_check")
        check = checks[observation.check_id]
        if observation.metric != check.metric:
            raise ValueError("metric_mismatch")
        if isinstance(observation, _Measured):
            if observation.unit != check.unit:
                raise ValueError("unit_mismatch")
            if (type(observation.value) is bool) != (type(check.threshold) is bool):
                raise ValueError("value_type_mismatch")
            if _time(observation.window_end) > clock:
                raise ValueError("future_observation")
            if deployment_start and _time(observation.window_start) < deployment_start:
                raise ValueError("predeployment_observation")
    results = []
    required_decisions = []
    for check in stage.checks:
        observation = observations.get(check.id)
        reasons = []
        observed = None
        decision = "INCONCLUSIVE"
        if observation is None:
            reasons.append("missing_observation")
        elif not isinstance(observation, _Measured):
            reasons.append(observation.status)
            observed = {"status": observation.status}
        else:
            start, end = _time(observation.window_start), _time(observation.window_end)
            observed = observation.model_dump(exclude={"check_id", "metric"})
            if (clock - end).total_seconds() > stage.max_age_seconds:
                reasons.append("stale_observation")
            if observation.samples < check.min_samples:
                reasons.append("insufficient_samples")
            if (end - start).total_seconds() < check.min_window_seconds:
                reasons.append("short_window")
            compare = {"eq": operator.eq, "lte": operator.le, "gte": operator.ge}
            passed = compare[check.operator](observation.value, check.threshold)
            if not passed:
                reasons.append("threshold_not_met")
            if not any(reason != "threshold_not_met" for reason in reasons):
                decision = "PASS" if passed else "FAIL"
        results.append(
            {
                "id": check.id,
                "decision": decision,
                "reasons": reasons,
                "expected": check.model_dump(exclude={"id"}),
                "observed": observed,
            }
        )
        if check.required:
            required_decisions.append(decision)
    overall = "PASS"
    if "FAIL" in required_decisions:
        overall = "FAIL"
    elif "INCONCLUSIVE" in required_decisions:
        overall = "INCONCLUSIVE"
    return {"decision": overall, "checks": results}
