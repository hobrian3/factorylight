"""Render only operator-approved public facts. Never read candidate prose."""

import hashlib
import re
from pathlib import Path
from subprocess import CalledProcessError
from typing import Annotated, Literal

from pydantic import AfterValidator, BaseModel, ConfigDict, Field, model_validator

from . import github, workspace
from .models import Task

HEADINGS = ("What changes for users", "How to verify", "Risks and review")
TABLE = "| Expected behavior | Check or test case | Result and evidence |"
MISSING = "No approved pr-description.json for this run. Using the minimal description."


def plain(value):
    # Single-line prose, not Markdown, terminal output or identifiers from logs.
    if (
        not re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9 ,.'():+?!%–—-]{0,299}", value)
        or re.search(
            r"^(?:info|error|warning|warn|fatal|trace)[: ]|^\d{4}-\d\d-\d\d[ T]|"
            r"\.\.|\.[a-z]|:\S|[a-z0-9-]{32}|\b(?:close[ds]?|fix(?:es|ed)?|resolve[ds]?|"
            r"password|secret|token|authorization|bearer|credentials?|api[ -]?key|private key|"
            r"traceback|stdout|stderr|debug|tbd|todo|placeholder)\b|(?:AKIA|ASIA)[A-Z0-9]{16}",
            value,
            re.I,
        )
        or value != value.strip()
    ):
        raise ValueError("Unsafe public text")
    return value


Text = Annotated[str, AfterValidator(plain)]


class Public(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True)


class Change(Public):
    audience: Text
    before: Text
    after: Text
    why: Text


class Check(Public):
    expected: Text
    check: Text
    source: Literal["local", "simulated", "hosted", "human"]
    result: Literal["passed", "failed", "pending", "untested"]
    observation: Text | None = None
    evidence: Text | None = None
    head: Annotated[str, Field(pattern=r"^[a-f0-9]{40}$")] | None = None

    @model_validator(mode="after")
    def supported(self):
        executed = self.result in ("passed", "failed")
        if executed != bool(self.observation) or executed != bool(self.evidence):
            raise ValueError(
                "Report the observation and evidence only for executed checks"
            )
        if self.source == "hosted" and executed and not self.head:
            raise ValueError("Identify the tested head")
        return self

    def row(self):
        label = f"{self.source} {self.result}"
        if self.head:
            label += f" on earlier head {self.head} only"
        if self.observation:
            label += f": {self.observation} Evidence: {self.evidence}"
        return f"| {self.expected} | {self.check} | {label} |"


class Approval(Public):
    approved: bool
    candidate: Annotated[str, Field(pattern=r"^[a-f0-9]{64}$")]
    parent: str
    host: str
    target: str
    base: str
    issue: Annotated[int, Field(gt=0)] | None = None
    template_sha256: Annotated[str, Field(pattern=r"^[a-f0-9]{64}$")] | None = None
    change: Change | None = None
    internal: Text | None = None
    action: Text | None = None
    implementation: Text | None = None
    migration: Text | None = None
    rollback: Text | None = None
    checks: list[Check] = Field(min_length=1, max_length=20)
    risks: Text | None = None
    review: Text | None = None
    links: dict[Literal["Diagram", "Visual", "Benchmark"], str] = Field(
        default_factory=dict
    )


def layout(repo, parent, digest):
    if not digest:
        return HEADINGS, TABLE
    blob = workspace.base_blob(repo, parent, ".github/pull_request_template.md", 8192)
    if hashlib.sha256(blob).hexdigest() != digest:
        raise ValueError("Base template changed")
    lines = re.sub(r"<!--.*?-->", "", blob.decode(), flags=re.S).splitlines()
    titles = [plain(s[3:]) for s in lines if s.startswith("## ")]
    if len(titles) != 3:
        raise ValueError(
            "Expected three approved headings in change, check, risk order"
        )
    header = next((s for s in lines if s.startswith("|")), TABLE)
    cells = header.strip("|").split("|")
    if len(cells) != 3:
        raise ValueError("Expected three verification columns")
    return titles, "| " + " | ".join(plain(s.strip()) for s in cells) + " |"


def render(facts, titles, table):
    change, verify, risk = titles
    lines = [f"## {change}"]
    if bool(facts.change) == bool(facts.internal):
        raise ValueError("Choose a user change or internal benefit")
    if c := facts.change:
        lines.extend([f"For {c.audience}: {c.before} {c.after}", c.why])
    else:
        lines.append(facts.internal)
    for label, text in (
        ("Action required", facts.action),
        ("Implementation", facts.implementation),
        ("Migration", facts.migration),
    ):
        if text:
            lines.append(f"{label} — {text}")
    for kind, url in facts.links.items():
        # Public, revision-pinned artifacts in the approved destination only.
        prefix = f"https://{facts.host}/{facts.target}/blob/"
        if not url.startswith(prefix) or not re.fullmatch(
            r"[0-9a-f]{40}/docs/[a-zA-Z0-9-]{1,30}\.(?:png|jpg|md|csv)",
            url[len(prefix) :],
        ):
            raise ValueError("Unapproved artifact link")
        lines.append(f"[{kind}]({url})")
    rows = "\n".join(item.row() for item in facts.checks)
    lines.extend(
        [
            f"## {verify}",
            f"Creation snapshot for candidate `{facts.candidate}`. See GitHub checks for the current head.",
            f"{table}\n| --- | --- | --- |\n{rows}",
        ]
    )
    if facts.risks or facts.review or facts.rollback:
        lines.append(f"## {risk}")
        if facts.risks:
            lines.append(facts.risks)
        if facts.review:
            lines.append(facts.review)
        if facts.rollback:
            lines.append(f"Rollback — {facts.rollback}")
    return "\n\n".join(lines)


def minimal(plan):
    body = plan.get("cleanup_summary") or (
        "Deterministic verification and enforced review passed. Human review required."
    )
    if "improvement" in plan:
        body += " Factory improvement " + plan["improvement"]
    return body


class ApprovedBody(str):
    """Keep the approval fingerprint local while previews serialize as plain text."""

    def __new__(cls, body, raw):
        value = super().__new__(cls, body)
        value.digest = hashlib.sha256(raw.encode()).digest()
        return value

    def recheck(self, directory):
        raw = github.read_private(directory / "pr-description.json")
        if raw is None or hashlib.sha256(raw.encode()).digest() != self.digest:
            raise ValueError("Private pr-description.json changed before publication")


def describe(run, plan, changes, *, issue=None):
    """Return the exact proposed body and a local-only explanation, if needed."""
    if issue is not None and (type(issue) is not int or issue < 1):
        raise ValueError("Invalid issue number")
    path = run.path / "pr-description.json"
    try:
        raw = github.read_private(path)
        if raw is not None:
            facts = Approval.model_validate_json(raw)
            if (
                not facts.approved
                or facts.issue != issue
                or any(
                    getattr(facts, k) != plan[k]
                    for k in ("candidate", "parent", "host", "target", "base")
                )
            ):
                raise ValueError("Approval mismatch")
            titles, table = layout(
                Path(run.report["repo"]), plan["parent"], facts.template_sha256
            )
            body = render(facts, titles, table)
            if issue:
                body = f"Closes #{issue}\n\n" + body
            return ApprovedBody(body, raw), None
    except (ValueError, OSError, CalledProcessError):
        raise ValueError(
            "Check private pr-description.json permissions, candidate, destination, "
            "base template and public facts"
        ) from None
    if issue is None:
        return minimal(plan), MISSING
    task = Task.load(run.path / "task.toml")
    r = run.report
    return (
        f"Closes #{issue}\n\nApproved scope: {len(changes)} files. "
        f"{len(task.acceptance_criteria)} requirements. "
        f"Independent verification and enforced review passed. Repairs: {len(r['attempts']) - 1}.\n\n"
        f"Run {r['run_id']} · Candidate {plan['candidate']}",
        MISSING,
    )
