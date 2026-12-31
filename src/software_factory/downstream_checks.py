"""Read-only branch protection, required CI and human review gates."""

import re
from urllib.parse import quote

from .downstream_policy import Hold, Policy
from .downstream_proof import verify_proof
from .issue_refresh import approved_users


def _positive(value):
    return type(value) is int and value > 0


def _bindings(protection, policy):
    required = protection["required_status_checks"]
    contexts = required["contexts"]
    checks = required["checks"]
    if (
        protection["enforce_admins"]["enabled"] is not True
        or protection["allow_force_pushes"]["enabled"] is not False
        or protection["allow_deletions"]["enabled"] is not False
        or protection["required_conversation_resolution"]["enabled"] is not True
        or required["strict"] is not True
        or not isinstance(contexts, list)
        or not isinstance(checks, list)
    ):
        raise Hold(
            "blocked",
            "Require strict checks, enforced admins, resolved conversations and no force pushes or deletion",
        )
    bindings = {}
    for check in checks:
        name, app = check["context"], check["app_id"]
        if not isinstance(name, str) or not name.strip() or not _positive(app):
            raise Hold("blocked", "Bind every required check to a specific GitHub App")
        bindings[name] = app
    if (
        len({name.casefold() for name in bindings}) != len(checks)
        or len(contexts) != len(checks)
        or set(contexts) != set(bindings)
        or bindings.get(policy.check_name) != policy.actions_app_id
    ):
        raise Hold(
            "blocked",
            "Require unique app-bound checks including FactoryLight acceptance",
        )
    return bindings


def branch_rule_request(target, branch):
    owner, name = target.split("/")
    return dict(
        query="""query($owner:String!,$name:String!,$ref:String!){
                  repository(owner:$owner,name:$name){databaseId owner{__typename}
                    ref(qualifiedName:$ref){name prefix target{oid} branchProtectionRule{
                      id pattern isAdminEnforced requiresApprovingReviews
                      requiredApprovingReviewCount dismissesStaleReviews requiresCodeOwnerReviews
                      requireLastPushApproval allowsForcePushes allowsDeletions
                      bypassPullRequestAllowances(first:1){totalCount nodes{id} pageInfo{hasNextPage}}
                      bypassForcePushAllowances(first:1){totalCount nodes{id} pageInfo{hasNextPage}}
                    }}}}""",
        variables=dict(owner=owner, name=name, ref="refs/heads/" + branch),
    )


def exact_rule(ref, base, settings):
    """Only a missing REST bypass field can use the effective rule on this exact ref."""
    if ref["prefix"] != "refs/heads/" or ref["name"] != base["ref"]:
        raise Hold("blocked", "Expected the protected branch ref")
    if ref["target"]["oid"] != base["sha"]:
        raise Hold("stale", "Refresh protection evidence for the current base")
    rule = ref["branchProtectionRule"]
    if (
        not isinstance(rule["id"], str)
        or not rule["id"].strip()
        or rule["pattern"] != base["ref"]
        or rule["isAdminEnforced"] is not True
        or rule["requiresApprovingReviews"] is not True
        or rule["allowsForcePushes"] is not False
        or rule["allowsDeletions"] is not False
        or type(rule["requiredApprovingReviewCount"]) is not int
        or rule["requiredApprovingReviewCount"]
        != settings["required_approving_review_count"]
        or type(rule["dismissesStaleReviews"]) is not bool
        or rule["dismissesStaleReviews"] is not settings["dismiss_stale_reviews"]
        or type(rule["requiresCodeOwnerReviews"]) is not bool
        or rule["requiresCodeOwnerReviews"]
        is not settings["require_code_owner_reviews"]
        or type(rule["requireLastPushApproval"]) is not bool
        or rule["requireLastPushApproval"] is not settings["require_last_push_approval"]
    ):
        raise Hold("blocked", "Require a matching exact branch protection rule")
    for key in ("bypassPullRequestAllowances", "bypassForcePushAllowances"):
        entries = rule[key]
        if (
            type(entries["totalCount"]) is not int
            or entries["totalCount"] != 0
            or entries["nodes"] != []
            or entries["pageInfo"]["hasNextPage"] is not False
        ):
            raise Hold("blocked", "Require complete empty branch bypass lists")
    return rule["id"]


def _review_count(settings):
    count = settings["required_approving_review_count"]
    if (
        type(count) is not int
        or not 0 <= count <= 6
        or (count and settings["dismiss_stale_reviews"] is not True)
        or (
            not count
            and (
                settings["require_code_owner_reviews"] is not False
                or settings["require_last_push_approval"] is not False
            )
        )
    ):
        raise Hold(
            "blocked",
            "Require explicit compatible review rules without bypass and dismiss stale approvals",
        )
    return count


def _reviews(pr, result, rows, count, get):
    head = pr["head"]["sha"]
    if result["headRefOid"] != head or result["baseRefOid"] != pr["base"]["sha"]:
        raise Hold("stale", "Refresh review evidence for the current base and head")
    threads = result["reviewThreads"]
    if threads["pageInfo"]["hasNextPage"] is not False or not isinstance(
        threads["nodes"], list
    ):
        raise Hold("blocked", "Review thread evidence is incomplete")
    if any(thread["isResolved"] is not True for thread in threads["nodes"]):
        raise Hold("human_review", "Resolve outstanding review conversations")
    if not isinstance(rows, list) or not _positive(pr["user"]["id"]):
        raise Hold("blocked", "Missing review history or pull request author")
    requested = set()
    for row in rows:
        user = row["user"]["id"]
        if not _positive(user):
            raise Hold("blocked", "Missing reviewer identity")
        state = row["state"]
        if state == "CHANGES_REQUESTED":
            requested.add(user)
        elif state == "APPROVED":
            requested.discard(user)
        elif state not in ("COMMENTED", "DISMISSED", "PENDING"):
            raise Hold("blocked", "Unknown pull request review state")
    decision = result["reviewDecision"]
    if requested or decision == "CHANGES_REQUESTED":
        raise Hold("human_review", "Resolve requested changes before merge")
    if decision is None and count == 0:
        return
    users = approved_users(rows, {"head": head}, pr)
    if decision != "APPROVED" or len(users) < max(1, count):
        raise Hold("waiting", "Wait for fresh human approvals on the current head")
    # GitHub's aggregate decision may include bots. Association is not permission.
    for row in reversed(rows):
        user = row["user"]
        if user["id"] not in users:
            continue
        login = user["login"]
        if not re.fullmatch("[A-Za-z0-9_-]{1,100}", login):
            raise Hold("blocked", "Unknown human reviewer")
        access = get(f"collaborators/{login}/permission")
        person = access["user"]
        if (
            person["id"] != user["id"]
            or person["login"] != login
            or person["type"] != "User"
            or access["permission"] not in ("admin", "write")
        ):
            raise Hold(
                "blocked", "Confirm human reviewer identity and write permission"
            )
        users.remove(user["id"])
        count -= 1
        if count <= 0:
            return
    raise Hold("blocked", "Missing human review permission evidence")


def _required_checks(pages, head, merge, bindings):
    names = {name.casefold() for name in bindings}
    # This proof format binds check runs to H and the final marker to B/H/M.
    # A same-name result on M can change what GitHub enforces.
    for revision in (head, merge):
        for status in pages(f"commits/{revision}/statuses"):
            if status["context"].casefold() in names:
                raise Hold(
                    "blocked", "A commit status conflicts with a required check name"
                )
    for check in pages(f"commits/{merge}/check-runs?filter=all", "check_runs"):
        if check["name"].casefold() in names:
            raise Hold("blocked", "Resolve competing required checks on the test merge")
    selected = {}
    for check in pages(f"commits/{head}/check-runs?filter=all", "check_runs"):
        name = check["name"]
        if name.casefold() not in names:
            continue
        if name not in bindings or name in selected:
            raise Hold("blocked", "Resolve duplicate or ambiguous required checks")
        if check["head_sha"] != head:
            raise Hold("stale", "Refresh required checks for the current head")
        app = check["app"]["id"]
        if not _positive(app) or app != bindings[name]:
            raise Hold("blocked", "Unexpected GitHub App for a required check")
        selected[name] = check
    for check in selected.values():
        if check["status"] not in {
            "queued",
            "in_progress",
            "waiting",
            "requested",
            "pending",
            "completed",
        }:
            raise Hold("blocked", "Inspect unrecognized required check state")
        if check["status"] == "completed" and check["conclusion"] != "success":
            raise Hold("failed", "Inspect failed or inconclusive required checks")
    if len(selected) != len(bindings) or any(
        check["status"] != "completed" for check in selected.values()
    ):
        raise Hold("waiting", "Wait for all required checks on the current head")
    return selected


def protected_checks(
    get, pages, review, policy: Policy, pr: dict, *, branch_rule=None
) -> dict[str, int | str | dict[str, int]]:
    """Require protected CI and fresh review evidence before accepting the job proof."""
    try:
        head, number = pr["head"]["sha"], pr["number"]
        if not _positive(number) or not re.fullmatch("[0-9a-f]{40}", head):
            raise Hold("blocked", "Invalid pull request identity")
        if pr["base"]["ref"] != policy.base:
            raise Hold("stale", "Refresh the pull request against the protected branch")
        branch = quote(policy.base, safe="")
        protection = get(f"branches/{branch}/protection")
        if pages(f"rules/branches/{branch}") != []:
            raise Hold("blocked", "Rulesets and merge queues require manual review")
        bindings = _bindings(protection, policy)
        settings = protection["required_pull_request_reviews"]
        count = _review_count(settings)
        rule_id = None
        if "bypass_pull_request_allowances" not in settings:
            if branch_rule is None:
                raise Hold("blocked", "Missing branch bypass evidence")
            rule_id = exact_rule(branch_rule(policy.base), pr["base"], settings)
        elif settings["bypass_pull_request_allowances"] != {
            "users": [],
            "teams": [],
            "apps": [],
        }:
            raise Hold("blocked", "Require explicit empty PR bypass lists")
        _reviews(pr, review(number), pages(f"pulls/{number}/reviews"), count, get)
        checks = _required_checks(pages, head, pr["merge_commit_sha"], bindings)
        proof = verify_proof(
            get, pages, policy, pr, checks[policy.check_name], pr["merge_commit_sha"]
        )
        if rule_id is not None:
            # GitHub can change the effective settings without replacing the rule.
            return {
                **proof,
                "branch_rule_id": rule_id,
                "required_checks": bindings,
                "required_approving_review_count": count,
                "dismiss_stale_reviews": settings["dismiss_stale_reviews"],
                "require_code_owner_reviews": settings["require_code_owner_reviews"],
                "require_last_push_approval": settings["require_last_push_approval"],
            }
        return proof
    except (KeyError, TypeError, AttributeError) as error:
        raise Hold(
            "blocked", "Missing or malformed branch protection, review or CI evidence"
        ) from error
