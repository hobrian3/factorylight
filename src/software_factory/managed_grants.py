"""Bind standing host permissions to the manager's exact issue request."""

import os

from .issue_delivery import Pending, require
from .manager_control import managed
from .models import Model, Text


class Reservation(Model):
    request: dict
    grant_id: Text


def enrolled(target):
    from . import host_pr

    linked = host_pr.enrolled(target)
    require(not linked or managed(), "Use the registered manager for this repository")
    return linked


def publication_access(target, metadata):
    """A read-scoped App response cannot attest to a separate write mint."""
    from . import host_github, host_pr
    from .issue_delivery import Hold

    if not enrolled(target):
        return metadata
    try:
        permitted = host_pr.check_push(target)
    except (host_github.AccessDenied, host_github.InvalidIdentity) as exc:
        raise Hold("GitHub access denied") from exc
    if permitted is not True:
        raise Pending("Missing repository write permission for the registered App")
    return dict(metadata, permissions={"push": True})


def reserve(p, request):
    from . import host_pr, issue_delivery

    issue = str(request["issue_id"])
    autonomous = getattr(p, "autonomous", False)

    def current_issue():
        return issue_delivery.autonomous_issue(p, request)

    require(
        p.host == "github.com"
        and os.environ["FACTORY_MANAGER_ID"] == f"{p.host}:{p.repository_id}"
        and (
            current_issue()
            if autonomous
            else p.approvals.get(issue) == request["revision"]
        )
        and set(request["paths"]) <= set(p.scope(issue)[0]),
        "Standing delivery requires a registered, explicitly pinned issue and scope",
    )
    action = request["action"]
    try:
        if action == "update" and not host_pr.update_allowed(
            p.target, request["pr"], request["previous"], request["branch"]
        ):
            raise Pending("Check current PR and update ownership")
        grant_id = host_pr.permit(
            p.target,
            action,
            request["paths"],
            request["lines"],
            base=request["base"],
            issue_guard=current_issue if autonomous else None,
            binding=(
                request["pr"],
                request["previous"] if action == "update" else request["head"],
                request["branch"],
                request["body_sha256"],
            )
            if action in ("merge", "update")
            else None,
        )
    except ValueError as exc:
        raise Pending(f"Standing {action} permission unavailable") from exc
    return Reservation(request=request, grant_id=grant_id)
