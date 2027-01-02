"""Read effective classic protection without the REST administration permission."""

from types import SimpleNamespace
from urllib.parse import quote

from .downstream import number, require, sha
from .downstream_checks import _bindings, _review_count, exact_rule
from .downstream_policy import ACCEPTANCE_JOB, Hold, Policy

_QUERY = """query($owner:String!,$name:String!,$ref:String!){
  repository(owner:$owner,name:$name){databaseId owner{__typename}
    ref(qualifiedName:$ref){name prefix target{oid} branchProtectionRule{
      id pattern isAdminEnforced allowsForcePushes allowsDeletions
      requiresConversationResolution requiresStatusChecks requiresStrictStatusChecks
      requiredStatusCheckContexts requiredStatusChecks{context app{databaseId}}
      requiresApprovingReviews requiredApprovingReviewCount dismissesStaleReviews
      requiresCodeOwnerReviews requireLastPushApproval
      bypassPullRequestAllowances(first:1){totalCount nodes{id} pageInfo{hasNextPage}}
      bypassForcePushAllowances(first:1){totalCount nodes{id} pageInfo{hasNextPage}}
    }}}}"""


def protection(api, branch: str, base_sha: str) -> dict:
    """Bind the effective rule to the personal repository, exact branch and tip."""
    try:
        Policy.branch(branch)
        base = dict(ref=branch, sha=sha(base_sha))
        owner, name = api.context.repo.split("/")
        variables = dict(owner=owner, name=name, ref="refs/heads/" + branch)
        require(
            api.pages(f"rules/branches/{quote(branch, safe='')}") == [],
            "Active branch rules do not prove absence of bypass actors. Keep writes off",
            code="queue",
        )
        response = api.request("graphql", dict(query=_QUERY, variables=variables))
        require(
            "errors" not in response,
            "Cannot verify classic protection: strict checks, reviews and bypass allowances",
        )
        repo = response["data"]["repository"]
        require(
            number(repo["databaseId"]) == number(api.context.repository_id)
            and repo["owner"]["__typename"] == "User",
            "Require the same personal repository for branch rule evidence",
        )
        ref = repo["ref"]
        rule = ref["branchProtectionRule"]
        reviews = dict(
            required_approving_review_count=rule["requiredApprovingReviewCount"],
            dismiss_stale_reviews=rule["dismissesStaleReviews"],
            require_code_owner_reviews=rule["requiresCodeOwnerReviews"],
            require_last_push_approval=rule["requireLastPushApproval"],
        )
        rule_id = exact_rule(ref, base, reviews)
        _review_count(reviews)
        # exact_rule proved both bypass connections complete and empty.
        reviews["bypass_pull_request_allowances"] = dict(users=[], teams=[], apps=[])
        checks = rule["requiredStatusChecks"]
        require(
            rule["requiresStatusChecks"] is True and isinstance(checks, list),
            "Require explicit status checks",
        )
        result = dict(
            branch_rule_id=rule_id,
            enforce_admins=dict(enabled=rule["isAdminEnforced"]),
            allow_force_pushes=dict(enabled=rule["allowsForcePushes"]),
            allow_deletions=dict(enabled=rule["allowsDeletions"]),
            required_conversation_resolution=dict(
                enabled=rule["requiresConversationResolution"]
            ),
            required_pull_request_reviews=reviews,
            required_status_checks=dict(
                strict=rule["requiresStrictStatusChecks"],
                contexts=rule["requiredStatusCheckContexts"],
                checks=[
                    dict(context=item["context"], app_id=item["app"]["databaseId"])
                    for item in checks
                ],
            ),
        )
        _bindings(
            result, SimpleNamespace(check_name=ACCEPTANCE_JOB, actions_app_id=15368)
        )
        return result
    except (AttributeError, KeyError, TypeError, ValueError) as exc:
        raise Hold("blocked", "Incomplete branch protection evidence") from exc
