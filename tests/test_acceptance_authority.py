from types import SimpleNamespace

import pytest
from test_issue_delivery import Remote

from software_factory import issue_delivery


@pytest.mark.parametrize(
    ("fault", "reason"),
    [
        ("more_threads", "Unresolved review threads"),
        ("duplicate_ci", "Ambiguous required check"),
    ],
)
def test_approval_cannot_clear_incomplete_merge_evidence(
    repo, monkeypatch, fault, reason
):
    remote = Remote(repo)
    remote.commit = "a" * 40
    remote.green = True
    grant = SimpleNamespace(
        repository_id=99,
        host="github.com",
        target="sample/project",
        base="trunk",
        checks=["verify"],
        merge=True,
    )
    claim = dict(head=remote.commit, base=remote.base, pr=23)
    pr = dict(
        number=23,
        head=dict(sha=remote.commit, repo=dict(id=99)),
        base=dict(sha=remote.base, ref="trunk", repo=dict(id=99)),
        state="open",
        draft=False,
        labels=[],
        mergeable=True,
        mergeable_state="clean",
    )
    incomplete = False

    def api(endpoint, payload=None, **kwargs):
        result = remote.api(endpoint, payload, **kwargs)
        if endpoint == "graphql":
            review = result["data"]["repository"]["pullRequest"]
            review["reviewDecision"] = "APPROVED"
            threads = review["reviewThreads"]
            threads["nodes"] = [dict(isResolved=True)]
            threads["pageInfo"]["hasNextPage"] = incomplete and fault == "more_threads"
        if incomplete and fault == "duplicate_ci" and "check-runs?" in endpoint:
            result["check_runs"].append(
                dict(result["check_runs"][0], conclusion="failure")
            )
            result["total_count"] = 2
        return result

    monkeypatch.setattr(issue_delivery.github, "api", api)
    issue_delivery.checks(grant, claim, pr)
    incomplete = True
    with pytest.raises(issue_delivery.Hold, match=reason):
        issue_delivery.checks(grant, claim, pr)
