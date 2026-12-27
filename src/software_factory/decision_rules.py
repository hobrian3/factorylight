"""A prerequisite result never constitutes a grant. No I/O or inferred event order."""

from datetime import datetime, timedelta
from graphlib import TopologicalSorter
from typing import Annotated, Literal

from pydantic import Field, model_validator

from .evidence_rules import FileIdentifier as Name
from .evidence_rules import Identifier
from .evidence_rules import Sha256 as Digest
from .models import Model
from .traceability import ExpectedPlan

Action = Literal["execute", "create", "refresh", "merge", "release", "deployment"]
Commit = Annotated[str, Field(pattern=r"^[a-f0-9]{40}([a-f0-9]{24})?$")]
Event = Literal["issue", "scope", "authorization", "ci", "approval", "operation"]


class Gate(Model):
    action: Action
    events: dict[Event, Name] = {}
    before: list[list[Event]] = []
    stages: list[Name] = []
    maintenance: bool = False
    coverage: bool = False

    @model_validator(mode="after")
    def possible(self):
        if len(set(self.stages)) != len(self.stages):
            raise ValueError("duplicate_stage")
        if self.action != "merge" and {"ci", "approval"} & self.events.keys():
            raise ValueError("head_not_available")
        if self.action == "execute" and (
            self.stages or self.maintenance or self.coverage
        ):
            raise ValueError("candidate_not_available")
        if self.action in ("release", "deployment") and not self.stages:
            raise ValueError("signed_stage_required")
        graph = TopologicalSorter()
        for earlier, later in self.before:
            if earlier not in self.events or later not in self.events:
                raise ValueError("unknown_prerequisite")
            graph.add(later, earlier)
        graph.prepare()
        return self


class Policy(Model):
    version: Literal[1]
    gates: list[Gate] = Field(min_length=1, max_length=6)
    expected: ExpectedPlan | None = None
    evidence_sha256: Digest | None = None

    @model_validator(mode="after")
    def consistent(self):
        if len({g.action for g in self.gates}) != len(self.gates):
            raise ValueError("duplicate_action")
        if any(g.coverage for g in self.gates) and not self.expected:
            raise ValueError("expected_selection_required")
        if any(g.stages for g in self.gates) and not self.evidence_sha256:
            raise ValueError("evidence_policy_required")
        return self


class Observation(Model):
    source: Name
    reference: Digest
    status: Literal[
        "passed",
        "failed",
        "blocked",
        "pending",
        "human_required",
        "inconclusive",
        "advisory",
    ]
    occurred_at: str | None = None
    valid_until: str
    head: Commit | None = None


class Binding(Model):
    repository_id: Digest
    base: Commit
    policy_sha256: Digest
    grant_sha256: Digest
    issue: int = Field(ge=0)
    revision: Digest | None = None
    run_id: Annotated[str, Field(pattern=r"^[a-f0-9]{32}$")] | None = None
    attempt: int | None = Field(None, gt=0)
    candidate_sha256: Digest | None = None
    head: Commit | None = None
    pr: int | None = Field(None, gt=0)
    artifact_sha256: Digest | None = None
    build_ref: Identifier | None = None
    environment: Identifier | None = None
    deployment_id: Identifier | None = None


class Snapshot(Model):
    action: Action
    binding: Binding
    valid_until: str
    events: dict[Event, Observation] = {}
    decisions: dict[Name, Digest] = {}
    mapping_sha256: Digest | None = None


def instant(value):
    stamp = datetime.fromisoformat(value)
    if stamp.utcoffset() != timedelta(0):
        raise ValueError("utc_required")
    return stamp


def step(
    name,
    status,
    reason,
    owner="operator",
    next_action="Renew the protected record for this revision",
    **facts,
):
    return dict(
        step=name,
        status=status,
        reason=reason,
        owner=owner,
        next_action=next_action if status != "passed" else None,
        **facts,
    )


def order(gate, snapshot, clock):
    rows = []
    times = {}
    if instant(snapshot.valid_until) <= clock:
        rows.append(step("binding", "blocked", "expired_snapshot"))
    for name, source in sorted(gate.events.items()):
        event = snapshot.events.get(name)
        if not event:
            rows.append(
                step(
                    name,
                    "inconclusive",
                    "missing_record",
                    source,
                    "Supply an authenticated result",
                )
            )
            continue
        facts = event.model_dump(exclude_none=True)
        status = event.status
        reason = "recorded_outcome"
        action = "Resolve the recorded outcome"
        if event.source != source or instant(event.valid_until) <= clock:
            status, reason = "blocked", "wrong_or_expired_source"
        elif name in ("ci", "approval") and event.head != snapshot.binding.head:
            status = "human_required" if name == "approval" else "blocked"
            reason = "wrong_head"
            facts["expected_head"] = snapshot.binding.head
            action = (
                "Review " if name == "approval" else "Run CI on "
            ) + snapshot.binding.head
        elif event.occurred_at is not None:
            at = instant(event.occurred_at)
            if at > clock:
                status, reason = "blocked", "future_record"
            elif status == "passed":
                times[name] = at
        rows.append(step(name, status, reason, source, action, record=facts))
    for earlier, later in gate.before:
        name = f"{earlier} before {later}"
        if earlier not in times or later not in times or times[earlier] == times[later]:
            rows.append(
                step(
                    name,
                    "inconclusive",
                    "unknown_order",
                    next_action="Obtain trusted distinct event times",
                )
            )
        elif times[earlier] > times[later]:
            rows.append(
                step(
                    name,
                    "failed",
                    "forbidden_order",
                    next_action="Investigate the violation. Later approval cannot cure it",
                )
            )
        else:
            rows.append(step(name, "passed", "ordered"))
    return rows


def verdict(rows):
    states = {r["status"] for r in rows}
    for state in (
        "blocked",
        "failed",
        "human_required",
        "pending",
        "inconclusive",
        "advisory",
        "passed",
    ):
        if state in states:
            return state
    return "inconclusive"
