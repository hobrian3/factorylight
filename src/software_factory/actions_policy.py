"""Repository job tokens have a separate grant, never an App or CLI fallback."""

from typing import Literal

from pydantic import Field, PositiveInt

from . import actions_rules, downstream_policy, host_policy
from . import downstream as d
from .downstream_checks import branch_controls, digest
from .downstream_onboard import POLICY, RECONCILE, VERIFY, render_actions


class ActionsPolicy(host_policy._HostRules):
    version: int = Field(ge=3, le=3)
    controller: Literal["actions"]
    repository_id: int = Field(ge=0)
    followup_confirmed: bool
    trusted_authors: list[PositiveInt] = Field(max_length=128)
    worker_author_id: PositiveInt | None = None
    worker_public_key: str | None = None
    worker_maintainers: list[str] = Field(default_factory=list, max_length=128)
    worker_label: str = "factory"


def parse_policy(raw):
    return downstream_policy._parse(raw, ActionsPolicy)


def active(api):
    item = api.get("actions/workflows/factorylight-reconcile.yml")
    d.require(
        item["state"] == "active" and item["path"] == RECONCILE,
        "Reconciliation is disabled or replaced",
    )
    return d.number(item["id"])


def authority(api, record):
    c = api.context
    branch, base = d.repository_identity(api)
    record.update(base=base, repository_id=c.repository_id)
    d.require(
        base == c.workflow_sha, "Dispatch from the current default branch", "stale"
    )
    raw = d.content(api, POLICY, base)
    policy = parse_policy(raw)
    template = render_actions(c.pin, branch)[RECONCILE]
    d.require(
        policy.base == branch
        and policy.factorylight_sha == c.pin
        and d.content(api, RECONCILE, base) == template,
        "Restore reviewed Actions policy, pin and caller",
    )
    record["controller_id"] = active(api)
    workflow = api.get("actions/workflows/factorylight-pr.yml")
    d.require(
        workflow["state"] == "active" and workflow["path"] == VERIFY,
        "Enable the reviewed acceptance caller",
    )
    record["workflow_id"] = d.number(workflow["id"])
    writing = policy.mode == c.mode == "merge"
    d.require(
        policy.repository_id in (0, c.repository_id)
        and policy.workflow_id in (0, workflow["id"]),
        "Check repository and verification workflow IDs",
    )
    if writing:
        d.require(
            policy.repository_id
            and policy.workflow_id
            and policy.ownership_confirmed
            and policy.followup_confirmed,
            "Pin both IDs, exclusive ownership and post-merge compatibility",
        )
    policy = policy.model_copy(update={"workflow_id": workflow["id"]})
    record["controls"] = digest(
        host_policy._controls(api, base, policy, raw, reconcile=template)
    )
    api.rule = actions_rules.protection(api, branch, base)
    protection, bindings, _, rule = branch_controls(
        api.get, api.pages, policy, dict(ref=branch, sha=base), None
    )
    d.require(
        all(app == policy.actions_app_id for app in bindings.values()),
        "Only reviewed Actions checks are supported",
    )
    record.update(
        protection=digest([protection, rule]),
        native_workflow_ids=host_policy._native_ids(api, policy, bindings),
    )
    return base, policy
