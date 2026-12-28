"""Read-only, candidate-bound links to saved observations, not acceptance decisions."""

import hashlib
import json as json_module
import re
import sqlite3
import tomllib
from contextlib import closing
from pathlib import Path
from typing import Literal

import typer
from pydantic import Field, ValidationError, model_validator

from .artifacts import Run
from .evidence import readonly
from .evidence_source import read, source
from .harness.requirements import coverage, outcomes, reproduced
from .models import Model
from .observations import home


class AmbiguousRequirement(ValueError):
    pass


def ambiguous_requirement(exc):
    return isinstance(exc, ValidationError) and any(
        isinstance(err.get("ctx", {}).get("error"), AmbiguousRequirement)
        for err in exc.errors(include_input=False)
    )


class Requirement(Model):
    id: str = Field(pattern=r"^R[1-9][0-9]{0,8}$")
    checks: list[str] = Field(min_length=1, max_length=128)

    @model_validator(mode="after")
    def unique_checks(self):
        if len(set(self.checks)) != len(self.checks) or any(
            not re.fullmatch(
                r"[a-zA-Z0-9][a-zA-Z0-9_.-]{0,63}(?:/[a-zA-Z0-9_][a-zA-Z0-9_-]{0,127})?",
                check,
            )
            for check in self.checks
        ):
            raise ValueError("Invalid or duplicate check reference")
        return self


class Mapping(Model):
    version: Literal[1]
    run_id: str = Field(pattern=r"^[0-9a-f]{32}$")
    candidate_sha256: str = Field(pattern=r"^[0-9a-f]{64}$")
    requirements: list[Requirement] = Field(min_length=1, max_length=128)

    @model_validator(mode="after")
    def unique_requirements(self):
        ids = [row.id for row in self.requirements]
        if len(set(ids)) != len(ids):
            raise AmbiguousRequirement("Duplicate requirement ID")
        return self


def _pointer(value):
    return value.replace("~", "~0").replace("/", "~1")


def observations(result, attempt):
    """Index recorded names. Never convert an exit code or aggregate to evidence."""
    indexed = {}
    prefix = f"attempts/{attempt:03d}/verification.json#"
    checks = result.get("project_checks", [])
    if not isinstance(checks, list):
        raise ValueError("invalid_check_results")
    for index, check in enumerate(checks):
        if not isinstance(check, dict):
            raise ValueError("invalid_check_results")
        name = check.get("name")
        if not isinstance(name, str) or not re.fullmatch(
            r"[a-zA-Z0-9][a-zA-Z0-9_.-]{0,63}", name
        ):
            raise ValueError("invalid_check_results")
        if name in indexed:
            raise ValueError("duplicate_check_result")
        if check.get("status") not in ("passed", "failed", "unverified"):
            raise ValueError("invalid_check_results")
        path = f"{prefix}/project_checks/{index}"
        indexed[name] = dict(
            status="unverified",
            observed=check.get("status"),
            evidence=path,
            reason="aggregate_only",
        )
        if name not in ("browser", "data"):
            continue
        if result.get("status") == "passed" and (
            check["status"] != "passed"
            or type(check.get("exit_code")) is not int
            or check["exit_code"] != 0
        ):
            raise ValueError("invalid_check_results")
        outcomes = check.get("checks", {})
        if not isinstance(outcomes, dict):
            raise ValueError("invalid_check_results")
        if name == "data":
            outcomes = outcomes.get("cases", {})
            path += "/checks/cases"
        else:
            path += "/checks"
        if not isinstance(outcomes, dict):
            raise ValueError("invalid_check_results")
        if result.get("status") == "passed" and (
            name == "browser" or "cases" in check.get("checks", {})
        ):
            if not outcomes or any(value != "passed" for value in outcomes.values()):
                raise ValueError("invalid_check_results")
            if name == "data" and any(
                type(check["checks"].get(key)) is not int
                or check["checks"][key] != len(outcomes)
                for key in ("passed", "total")
            ):
                raise ValueError("invalid_check_results")
        for case, value in outcomes.items():
            if (
                not isinstance(case, str)
                or not re.fullmatch(r"[a-zA-Z0-9_][a-zA-Z0-9_-]{0,127}", case)
                or not isinstance(value, str)
                or not re.fullmatch(r"\w{1,80}", value)
            ):
                raise ValueError("invalid_check_results")
            # Browser exception names do not distinguish assertion failures from
            # infrastructure failures. Only AssertionError supports a failure.
            status = (
                value
                if value in ("passed", "failed") and name == "data"
                else "passed"
                if value == "passed"
                else "failed"
                if name == "browser" and value == "AssertionError"
                else "unverified"
            )
            indexed[f"{name}/{case}"] = dict(
                status=status,
                observed=value,
                evidence=f"{path}/{_pointer(case)}",
                reason=None if status != "unverified" else "incomplete_observation",
            )
    return indexed


def assess(run, raw):
    """Validate provenance first, then describe only explicitly mapped results."""
    mapping = Mapping.model_validate(tomllib.loads(raw.decode("utf-8")))
    provenance = source(run)
    if (
        mapping.run_id != provenance["run_id"]
        or mapping.candidate_sha256 != provenance["candidate_sha256"]
    ):
        raise ValueError("mapping_candidate_mismatch")
    attempt = run.report["attempts"][-1]
    checks = observations(attempt, provenance["attempt"])
    unmapped = None
    if "requirements" in run.report or "coverage" in attempt:
        plan = run.report.get("requirements")
        baseline = run.report.get("baseline")
        path = f"attempts/{provenance['attempt']:03d}/verification.json#"
        if not plan or not baseline:
            raise ValueError("invalid_check_results")
        expected = {item["check_id"] for item in plan["requirements"]}
        try:
            reproduced_baseline = reproduced(plan, baseline)
        except RuntimeError as exc:
            raise ValueError("invalid_check_results") from exc
        if (
            not reproduced_baseline
            or set(outcomes(baseline)) != expected
            or set(outcomes(attempt)) != expected
            or attempt.get("coverage") != coverage(plan, baseline, attempt, path)
            or run.report.get("coverage") != attempt["coverage"]
            or attempt["coverage"]["passed"] != attempt["coverage"]["total"]
        ):
            raise ValueError("invalid_check_results")
        links = {row.id: row.checks for row in mapping.requirements}
        unmapped = [
            dict(id=item["id"], check=f"data/{item['check_id']}")
            for item in plan["requirements"]
            if f"data/{item['check_id']}" not in links.get(item["id"], ())
        ]
    rows = []
    for row in mapping.requirements:
        if any(name not in checks for name in row.checks):
            raise ValueError("unknown_check_reference")
        linked = [dict(check=name, **checks[name]) for name in row.checks]
        statuses = {item["status"] for item in linked}
        rows.append(
            dict(
                id=row.id,
                status=(
                    "failed"
                    if "failed" in statuses
                    else "unverified"
                    if "unverified" in statuses
                    else "supported"
                ),
                checks=linked,
            )
        )
    return dict(
        version=1,
        acceptance="not_assessed",
        unmapped=unmapped,
        source=provenance,
        mapping_sha256=hashlib.sha256(raw).hexdigest(),
        requirements=rows,
    )


class ExpectedRequirement(Requirement):
    boundary: list[str] = Field(max_length=128)
    negative: list[str] = Field(max_length=128)

    @model_validator(mode="after")
    def named_cases(self):
        names = self.checks + self.boundary + self.negative
        Requirement(id=self.id, checks=names)
        if not all(name.startswith(("data/", "browser/")) for name in names):
            raise ValueError("Expected a named data or browser case")
        return self


class ExpectedPlan(Model):
    requirements: list[ExpectedRequirement] = Field(min_length=1, max_length=128)

    @model_validator(mode="after")
    def unique_requirements(self):
        if len({row.id for row in self.requirements}) != len(self.requirements):
            raise AmbiguousRequirement("Duplicate expected requirement ID")
        return self


def completeness(
    run: Run,
    raw: bytes | None,
    expected: list[dict] | None,
    *,
    other_ids: frozenset[str] = frozenset(),
) -> dict:
    """Compare independently protected expectations with saved candidate evidence.

    The caller authenticates both inputs. A pass describes observed cases only,
    never reviewer approval or business acceptance.
    """
    report = dict(
        status="unverified",
        reason=[],
        requirements=[],
        missing=[],
        weakened=[],
        evidence="none",
        reviewer="not_assessed",
    )
    try:
        plan = ExpectedPlan(requirements=expected)
    except ValueError:
        report["reason"].append("missing_or_invalid_expectations")
        return report
    report["evidence"] = "static"
    try:
        result = (
            assess(run, raw)
            if isinstance(raw, bytes) and 0 < len(raw) <= 64000
            else None
        )
        if result is None:
            report["reason"].append("missing_or_invalid_mapping")
    except (
        OSError,
        ValueError,
        TypeError,
        KeyError,
        IndexError,
        AttributeError,
        RecursionError,
        sqlite3.Error,
    ) as exc:
        if ambiguous_requirement(exc):
            report["reason"].append("ambiguous_requirement")
        elif str(exc) == "duplicate_check_result":
            report["reason"].append("ambiguous_check_result")
        elif str(exc) == "unknown_check_reference":
            report["reason"].append("unmapped_check")
        report["reason"].append("invalid_trace_or_missing_observation")
        result = None
    if result is None:
        # Invalid evidence cannot narrow the set of outstanding obligations.
        report["missing"] = [row.id for row in plan.requirements]
        return report

    report.update(source=result["source"], mapping_sha256=result["mapping_sha256"])
    mapped = {row["id"]: row for row in result["requirements"]}
    selected_ids = {row.id for row in plan.requirements}
    if mapped.keys() - selected_ids - other_ids:
        report["reason"].append("unexpected_requirement")
    for row in plan.requirements:
        actual = mapped.get(row.id)
        linked = {item["check"]: item for item in actual["checks"]} if actual else {}
        if not actual:
            report["missing"].append(row.id)
        cases = []
        for kind in ("checks", "boundary", "negative"):
            for name in getattr(row, kind):
                if name not in linked:
                    if actual:
                        report["weakened"].append(dict(id=row.id, check=name))
                    cases.append(dict(kind=kind, check=name, status="unverified"))
                else:
                    cases.append(dict(kind=kind, **linked[name]))
                    report["evidence"] = "executed"
        report["requirements"].append(dict(id=row.id, cases=cases))
    for link in result["unmapped"] or []:
        if link not in report["weakened"]:
            report["weakened"].append(link)
    if report["missing"]:
        report["reason"].append("missing_requirement")
    if report["weakened"]:
        report["reason"].append("weakened_link")
    # A single trace can retain the full run plan across action stages. Only
    # selected rows contribute outcomes. Missing approved links still fail above.
    statuses = {mapped[key]["status"] for key in mapped.keys() & selected_ids}
    if "failed" in statuses:
        report["reason"].append("failed_check")
    if report["reason"]:
        report["status"] = "failed"
    elif statuses != {"supported"}:
        report["reason"].append("unverified_check")
    else:
        report["status"] = "passed"
    return report


def trace(
    run_id: str,
    requirements: Path = typer.Option(..., help="Candidate-bound trace mapping TOML."),
    out: Path | None = typer.Option(
        None, help="Saved state directory. Defaults to FACTORY_HOME."
    ),
    json: bool = typer.Option(False, help="Emit a JSON report."),
):
    """Trace requirements to verified saved named checks without running checks.

    Supported observations do not establish acceptance. No saved state is changed.
    """
    try:
        if not re.fullmatch(r"[0-9a-f]{32}", run_id):
            raise ValueError("invalid_run_id")
        state = out or home()
        if not state.is_absolute():
            raise ValueError("absolute_state_required")
        with closing(readonly(state)) as db:
            run = Run.load(state, db, run_id)
        if run.report.get("run_id") != run_id:
            raise ValueError("run_id_mismatch")
        result = assess(run, read(requirements, limit=64000))
    except (
        OSError,
        ValueError,
        TypeError,
        KeyError,
        IndexError,
        AttributeError,
        RecursionError,
        sqlite3.Error,
    ):
        # Do not expose paths, private diagnostics or raw validation inputs.
        typer.echo("Invalid trace inputs or saved verification evidence.", err=True)
        raise typer.Exit(2) from None
    if json:
        typer.echo(json_module.dumps(result))
    else:
        typer.echo(f"Candidate {result['source']['candidate_sha256']}")
        typer.echo("Saved observations only. Acceptance: not assessed.")
        if result["unmapped"] is None:
            typer.echo("No approved requirement mapping to compare.")
        else:
            for link in result["unmapped"]:
                typer.echo(f"{link['id']}: unmapped approved check {link['check']}")
        for row in result["requirements"]:
            typer.echo(f"{row['id']}: {row['status']}")
            for check in row["checks"]:
                typer.echo(
                    f"  {check['check']}: {check['status']} ({check['evidence']})"
                )
