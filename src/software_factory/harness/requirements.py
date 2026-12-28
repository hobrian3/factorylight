"""Operator-approved links between committed Markdown and external golden cases."""

import json
import re
import tomllib
from typing import Annotated, Literal

from pydantic import Field, ValidationError, field_validator, model_validator

from .. import workspace
from ..models import Model
from ..test_quality import verification_findings

RequirementId = Annotated[str, Field(pattern=r"^R[1-9][0-9]{0,8}$")]
CheckId = Annotated[str, Field(pattern=r"^[a-zA-Z0-9][a-zA-Z0-9_-]{0,63}$")]
Baseline = Literal["expected_failure", "must_pass"]
CaseType = Literal[
    "positive", "negative", "boundary", "regression", "integration", "end-to-end"
]


class Requirement(Model):
    id: RequirementId
    check_id: CheckId
    baseline: Baseline


class Mapping(Model):
    version: Literal[1]
    spec: str
    requirements: list[Requirement] = Field(min_length=2, max_length=32)


class BusinessRequirement(Model):
    id: RequirementId
    criteria: str = Field(min_length=1, max_length=1024)
    checks: list[str]
    case_types: dict[str, CaseType] = Field(default_factory=dict)
    exclusions: dict[CaseType, Annotated[str, Field(max_length=512)]] = Field(
        default_factory=dict
    )

    @model_validator(mode="after")
    def case_selection(self):
        if self.case_types.keys() - set(self.checks):
            raise ValueError("Case type names an unmapped check")
        if any(
            not reason.strip() or not reason.isprintable()
            for reason in self.exclusions.values()
        ):
            raise ValueError("Every exclusion needs a printable justification")
        if self.exclusions and self.case_types.keys() != set(self.checks):
            raise ValueError("Classify all checks before excluding a case type")
        if set(self.case_types.values()) & self.exclusions.keys():
            raise ValueError("A required case cannot be excluded")
        return self

    @field_validator("criteria")
    @classmethod
    def observable(cls, value):
        if not value.strip() or not value.isprintable():
            raise ValueError("Provide a single line of acceptance criteria")
        return value


class RequirementV2(BusinessRequirement):
    stages: list[Literal["baseline", "candidate"]]
    evidence_source: Literal["verification"]
    checks: list[CheckId] = Field(min_length=1, max_length=32)
    baseline: dict[CheckId, Baseline]


class MappingV2(Model):
    version: Literal[2]
    spec: str
    requirements: list[RequirementV2] = Field(min_length=1, max_length=32)

    def links(self):
        rows = []
        controls = {}
        for row in self.requirements:
            if row.stages != ["baseline", "candidate"]:
                raise ValueError("Require baseline and candidate stages in order")
            if sorted(row.checks) != sorted(row.baseline):
                raise ValueError("Declare one baseline per distinct check")
            metadata = row.model_dump(exclude={"checks", "baseline", "case_types"})
            for check in row.checks:
                baseline = row.baseline[check]
                if controls.setdefault(check, baseline) != baseline:
                    raise ValueError("Conflicting baselines for a shared check")
                rows.append(
                    dict(
                        **metadata,
                        check_id=check,
                        baseline=baseline,
                        kind=row.case_types.get(check, "required"),
                    )
                )
        # Keep every link within the existing bounded reviewer summary.
        if len(rows) > 32:
            raise ValueError("Use at most 32 requirement-to-check links")
        return rows


def unique_object(pairs):
    obj = dict(pairs)
    if len(obj) != len(pairs):
        raise ValueError("Duplicate JSON field in data check")
    return obj


def approve(path, repo, base, task, profile, files, verification):
    if task.kind != "functional" or not getattr(profile, "data", None):
        raise ValueError(
            "Requirements need a functional task with external data checks"
        )
    path = path.resolve(strict=True)
    if path.is_relative_to(repo) or not path.is_file() or path.stat().st_size > 64000:
        raise ValueError("Supply a small requirements mapping outside the repository")
    raw = path.read_bytes()
    data = tomllib.loads(raw.decode())
    if data.get("version") == 2:
        if type(data["version"]) is not int:
            raise ValueError("Expected an integer mapping version")
        try:
            mapping = MappingV2.model_validate(data)
        except ValidationError as exc:
            if any("checks" in err["loc"] for err in exc.errors()):
                raise ValueError(
                    "Unmapped requirement or invalid named checks"
                ) from exc
            raise ValueError(
                "Invalid version 2 requirement metadata, case selection or exclusions"
            ) from exc
    else:
        mapping = Mapping.model_validate(data)
    name = mapping.spec
    if (
        not name.endswith(".md")
        or name not in task.context
        or name in task.allowed_paths
    ):
        raise ValueError(
            "Put the Markdown spec in task context only, never allowed_paths"
        )
    source = workspace.safe_file(repo, name)
    if source.stat().st_size > 64000:
        raise ValueError("Spec exceeds 64 KB")
    approved = source.read_bytes()
    if approved != workspace.git(repo, "show", f"{base}:{name}"):
        raise ValueError("Commit the approved spec before submission")
    ids = []
    for line in approved.decode().splitlines():
        if re.match(r"^\s*(?:```|~~~)", line):
            raise ValueError("Fenced blocks are unsupported in requirement specs")
        if re.match(r"^\s*##(?:\s|$)", line):
            heading = re.fullmatch(r"## (R[1-9][0-9]{0,8}) — \S.*", line)
            if not heading:
                raise ValueError("Expected requirement heading: ## R1 — Behavior")
            ids.append(heading[1])
    if isinstance(mapping, MappingV2):
        approved_ids = [row.id for row in mapping.requirements]
        if len(set(ids)) != len(ids) or len(set(approved_ids)) != len(approved_ids):
            raise ValueError("Ambiguous requirement: duplicate spec or mapping ID")
        if missing := set(ids) - set(approved_ids):
            raise ValueError(
                "Unmapped requirements: " + ", ".join(sorted(missing)[:32])
            )
        if set(approved_ids) - set(ids):
            raise ValueError("Unmapped requirement: mapping ID absent from spec")
        rows = mapping.links()
        mapped = {row["check_id"] for row in rows}
    else:
        rows = [row.model_dump() for row in mapping.requirements]
        mapped = [row.check_id for row in mapping.requirements]
    cases = json.loads(files["cases.json"], object_pairs_hook=unique_object)
    # Reuse the check ID for shared evidence. Repeating an input under
    # another name does not provide a second independent observation.
    json.dumps(cases, allow_nan=False)
    if len({json.dumps(c["input"], sort_keys=True) for c in cases}) != len(cases):
        raise ValueError("Use distinct data inputs for independent checks")
    checks = [case["check_id"] for case in cases]
    if (
        len(ids) != len(set(ids))
        or sorted(ids) != sorted(row.id for row in mapping.requirements)
        or not all(isinstance(c, str) for c in checks)
        or len(checks) != len(set(checks))
        or sorted(checks) != sorted(mapped)
        or set(checks) & set(profile.runtimes())
    ):
        if mapping.version == 2:
            if missing := mapped - {c for c in checks if isinstance(c, str)}:
                raise ValueError(
                    "Omitted required data checks: " + ", ".join(sorted(missing))
                )
            raise ValueError(
                "Ambiguous or unmapped data checks: use unique names and cover all cases"
            )
        raise ValueError("Map each unique spec ID to exactly one distinct data check")
    if len({row["baseline"] for row in rows}) != 2:
        raise ValueError("Require both expected_failure and must_pass controls")
    files.update({"requirements.toml": raw, "spec.md": approved})
    return dict(
        requirements=dict(version=mapping.version, spec=name, requirements=rows),
        approval_sources={
            "requirements.toml": str(path),
            "spec.md": str(source),
            "verification.toml": str(verification.resolve()),
            "cases.json": str((verification.parent / profile.data.cases).resolve()),
        },
    )


def outcomes(result):
    data = [c for c in result.get("project_checks", []) if c["name"] == "data"]
    if len(data) != 1:
        return {}
    return data[0].get("checks", {}).get("cases", {})


def reproduced(mapping, baseline):
    actual = outcomes(baseline)
    if any(
        actual.get(row["check_id"]) not in ("passed", "failed")
        for row in mapping["requirements"]
    ):
        raise RuntimeError("Baseline missing a behavioral data result")
    return (
        baseline["status"] == "failed"
        and all(
            actual[row["check_id"]]
            == ("failed" if row["baseline"] == "expected_failure" else "passed")
            for row in mapping["requirements"]
        )
        and all(
            c["status"] == "passed"
            for c in baseline["project_checks"]
            if c["name"] != "data" and c["required"]
        )
    )


def reference(result, path, check):
    for i, entry in enumerate(result.get("project_checks", [])):
        if entry["name"] == "data" and check in outcomes(result):
            return f"{path}/project_checks/{i}/checks/cases/{check}"


def coverage(mapping, baseline, candidate, evidence):
    before, after = outcomes(baseline), outcomes(candidate)
    rows = []
    for row in mapping["requirements"]:
        check = row["check_id"]
        rows.append(
            dict(
                id=row["id"],
                check_id=check,
                baseline=before.get(check, "unverified"),
                candidate=after.get(check, "unverified"),
                baseline_evidence=reference(baseline, "baseline.json#", check),
                candidate_evidence=reference(candidate, evidence, check),
            )
        )
        if "kind" in row:
            rows[-1].update(
                kind=row["kind"],
                expected=row["criteria"],
                observed=after.get(check)
                if after.get(check) in ("passed", "failed")
                else None,
            )
    ids = {r["id"] for r in rows}
    incomplete = {r["id"] for r in rows if r["candidate"] != "passed"}
    report = dict(
        patch_sha256=candidate.get("patch_sha256"),
        passed=len(ids - incomplete),
        total=len(ids),
        requirements=rows,
    )
    if mapping.get("version") == 2:
        if any("kind" in r for r in rows):
            report["exclusions"] = {
                r["id"]: r["exclusions"]
                for r in mapping["requirements"]
                if r["exclusions"]
            }
            report["unobserved"] = [
                dict(id=r["id"], check_id=r["check_id"])
                for r in rows
                if r["observed"] is None
            ]
            report["findings"] = verification_findings(baseline, candidate)
        checks = {r["check_id"] for r in rows}
        report["checks"] = dict(
            passed=sum(after.get(check) == "passed" for check in checks),
            total=len(checks),
        )
    return report
