"""Effective classic protection for the built-in Actions token."""

from types import SimpleNamespace
from unittest.mock import Mock

import pytest

from software_factory.actions_rules import protection
from software_factory.downstream_checks import branch_controls, digest
from software_factory.downstream_policy import ACCEPTANCE_JOB, Hold

BRANCH = "stable/1"
SHA = "a" * 40


@pytest.fixture
def case():
    def empty():
        return dict(totalCount=0, nodes=[], pageInfo=dict(hasNextPage=False))

    rule = dict(
        id="rule-1",
        pattern=BRANCH,
        isAdminEnforced=True,
        allowsForcePushes=False,
        allowsDeletions=False,
        requiresConversationResolution=True,
        requiresStatusChecks=True,
        requiresStrictStatusChecks=True,
        requiredStatusCheckContexts=[ACCEPTANCE_JOB, "CI"],
        requiredStatusChecks=[
            dict(context=ACCEPTANCE_JOB, app=dict(databaseId=15368)),
            dict(context="CI", app=dict(databaseId=17)),
        ],
        requiresApprovingReviews=True,
        requiredApprovingReviewCount=0,
        dismissesStaleReviews=False,
        requiresCodeOwnerReviews=False,
        requireLastPushApproval=False,
        bypassPullRequestAllowances=empty(),
        bypassForcePushAllowances=empty(),
    )
    ref = dict(
        name=BRANCH,
        prefix="refs/heads/",
        target=dict(oid=SHA),
        branchProtectionRule=rule,
    )
    repo = dict(databaseId=1, owner={"__typename": "User"}, ref=ref)
    response = dict(data=dict(repository=repo))
    api = Mock(context=SimpleNamespace(repo="user/repo", repository_id=1))
    api.request.return_value = response
    api.pages.return_value = []
    return SimpleNamespace(api=api, response=response, repo=repo, ref=ref, rule=rule)


@pytest.mark.parametrize("count", [0, 2])
def test_protection(case, count):
    case.rule.update(
        requiredApprovingReviewCount=count,
        dismissesStaleReviews=bool(count),
        requiresCodeOwnerReviews=bool(count),
        requireLastPushApproval=bool(count),
    )
    result = protection(case.api, BRANCH, SHA)
    case.api.pages.assert_called_once_with("rules/branches/stable%2F1")
    route, payload = case.api.request.call_args.args
    assert route == "graphql"
    assert payload["variables"] == dict(
        owner="user", name="repo", ref="refs/heads/" + BRANCH
    )
    assert all(field in payload["query"] for field in case.rule)
    assert "requiredStatusChecks{context app{databaseId}}" in payload["query"]
    policy = SimpleNamespace(
        base=BRANCH, check_name=ACCEPTANCE_JOB, actions_app_id=15368
    )
    base = dict(ref=BRANCH, sha=SHA)
    assert branch_controls(lambda path: result, case.api.pages, policy, base, None) == (
        result,
        {ACCEPTANCE_JOB: 15368, "CI": 17},
        count,
        None,
    )
    assert result["branch_rule_id"] == "rule-1"
    reviews = result["required_pull_request_reviews"]
    assert reviews["require_last_push_approval"] is bool(count)
    assert reviews["require_code_owner_reviews"] is bool(count)
    case.rule["id"] = "rule-2"
    assert digest(protection(case.api, BRANCH, SHA)) != digest(result)


def test_active_strict_checks_do_not_establish_bypass_visibility(case):
    case.api.pages.return_value = [
        dict(
            type="required_status_checks",
            ruleset_id=12,
            parameters=dict(
                strict_required_status_checks_policy=True,
                required_status_checks=[
                    dict(context=ACCEPTANCE_JOB, integration_id=15368)
                ],
            ),
        )
    ]
    with pytest.raises(Hold, match="bypass"):
        protection(case.api, BRANCH, SHA)
    case.api.request.assert_not_called()


def test_classic_graphql_denial_is_not_an_empty_rule(case):
    case.response.update(errors=[{"type": "FORBIDDEN"}])
    with pytest.raises(Hold, match="classic.*strict.*bypass"):
        protection(case.api, BRANCH, SHA)


def test_every_rule_field_required(case):
    for field in list(case.rule):
        value = case.rule.pop(field)
        with pytest.raises(Hold):
            protection(case.api, BRANCH, SHA)
        case.rule[field] = value


@pytest.mark.parametrize(
    "field", ["bypassPullRequestAllowances", "bypassForcePushAllowances"]
)
@pytest.mark.parametrize(
    "change",
    [
        dict(totalCount=1),
        dict(totalCount=False),
        dict(nodes=[None]),
        dict(pageInfo={}),
        dict(pageInfo=dict(hasNextPage=True)),
    ],
)
def test_incomplete_or_nonempty_bypass(case, field, change):
    case.rule[field].update(change)
    with pytest.raises(Hold):
        protection(case.api, BRANCH, SHA)


@pytest.mark.parametrize(
    "change",
    [
        lambda c: setattr(c.api.pages, "return_value", [{"type": "merge_queue"}]),
        lambda c: c.response.update(errors=[{}]),
        lambda c: c.repo.update(databaseId=True),
        lambda c: c.repo.update(databaseId=2),
        lambda c: c.repo.update(owner={"__typename": "Organization"}),
        lambda c: c.ref.update(prefix="refs/tags/"),
        lambda c: c.ref.update(name="other"),
        lambda c: c.ref.update(branchProtectionRule=None),
        lambda c: c.rule.update(pattern="stable/*"),
        lambda c: c.rule.update(id=""),
        lambda c: c.rule.update(isAdminEnforced=False),
        lambda c: c.rule.update(allowsForcePushes=True),
        lambda c: c.rule.update(allowsDeletions=True),
        lambda c: c.rule.update(requiresConversationResolution=1),
        lambda c: c.rule.update(requiresStatusChecks=False),
        lambda c: c.rule.update(requiresStrictStatusChecks=False),
        lambda c: c.rule.update(requiresApprovingReviews=False),
        lambda c: c.rule.update(requiredApprovingReviewCount=True),
        lambda c: c.rule.update(requiredApprovingReviewCount=1),
        lambda c: c.rule.update(requireLastPushApproval=True),
        lambda c: c.rule.update(requiredStatusCheckContexts=[ACCEPTANCE_JOB]),
        lambda c: c.rule["requiredStatusChecks"][0].update(app=None),
        lambda c: c.rule["requiredStatusChecks"][0].update(app=dict(databaseId=99)),
        lambda c: c.rule["requiredStatusChecks"][1].update(app=dict(databaseId=True)),
        lambda c: c.rule["requiredStatusChecks"][1].update(
            context=ACCEPTANCE_JOB.lower()
        ),
    ],
)
def test_untrusted_evidence(case, change):
    change(case)
    with pytest.raises(Hold) as exc:
        protection(case.api, BRANCH, SHA)
    assert exc.value.outcome == "blocked"


def test_stale_ref(case):
    with pytest.raises(Hold) as exc:
        protection(case.api, BRANCH, "b" * 40)
    assert exc.value.outcome == "stale"
