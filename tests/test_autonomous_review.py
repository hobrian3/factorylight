"""The managed preflight cannot replace the App's final eligibility check."""

from types import SimpleNamespace

import pytest

from software_factory import issue_delivery as delivery
from software_factory import managed_grants, manager_control, manager_delivery


@pytest.mark.parametrize(
    "case",
    ["zero", "legacy", "unlinked", "human", "last", "owner", "changes", "unresolved"],
)
def test_review_exception(monkeypatch, case):
    p = SimpleNamespace(
        target="sample/project",
        host="github.com",
        repository_id=99,
        base="main",
        merge=True,
        checks=["CI"],
        autonomous=case != "legacy",
    )
    d = dict(pr=1, base="b" * 40, head="a" * 40)
    pr = dict(
        number=1,
        head=dict(sha=d["head"], repo=dict(id=99)),
        base=dict(sha=d["base"], ref="main", repo=dict(id=99)),
        state="open",
        draft=False,
        labels=[],
        auto_merge=None,
        merged=False,
        mergeable=True,
        mergeable_state="clean",
    )
    reviews = dict(
        required_approving_review_count=int(case == "human"),
        require_last_push_approval=case == "last",
        require_code_owner_reviews=case == "owner",
        dismiss_stale_reviews=True,
        bypass_pull_request_allowances={},
    )
    protection = dict(
        required_pull_request_reviews=reviews,
        required_status_checks=dict(
            contexts=["CI"], checks=[dict(context="CI", app_id=44)], strict=True
        ),
        required_conversation_resolution=dict(enabled=True),
        allow_force_pushes=dict(enabled=False),
        enforce_admins=dict(enabled=True),
    )
    review = dict(
        reviewDecision="REVIEW_REQUIRED"
        if case == "human"
        else "CHANGES_REQUESTED"
        if case == "changes"
        else None,
        reviewThreads=dict(
            pageInfo=dict(hasNextPage=False),
            nodes=[dict(isResolved=case != "unresolved")],
        ),
    )
    monkeypatch.setattr(manager_control, "managed", lambda: True)
    monkeypatch.setattr(managed_grants, "enrolled", lambda target: case != "unlinked")
    monkeypatch.setattr(
        manager_delivery,
        "read_policy",
        lambda: (None, None, SimpleNamespace(solo_rule=None)),
    )
    monkeypatch.setattr(delivery, "protection_policy", lambda p: protection)
    monkeypatch.setattr(delivery, "review_state", lambda p, d: review)
    monkeypatch.setattr(delivery, "check_ci", lambda p, d, protection: None)
    if case == "zero":
        assert delivery.merge_checks(p, d, pr) == protection
    else:
        with pytest.raises(delivery.Pending if case == "human" else delivery.Hold):
            delivery.merge_checks(p, d, pr)


@pytest.mark.parametrize("provider", ["codex", "copilot"])
def test_issue_revoked_during_review_preparation(monkeypatch, provider, tmp_path):
    from software_factory.execution import review

    run = SimpleNamespace(
        path=tmp_path,
        report=dict(
            issue_grant={"digest": "fixture"},
            run_id="sample",
            attempts=[{}],
            base_commit="base",
            patch_sha256="patch",
        ),
        event=lambda *a, **kw: None,
    )
    active = True

    def recheck(run):
        if not active:
            raise delivery.Hold("Issue approval changed")

    def prepare(*args, **kwargs):
        nonlocal active
        active = False
        return object()

    monkeypatch.setattr(delivery, "recheck", recheck)
    monkeypatch.setattr(review, "prepare", prepare)
    reviewer = SimpleNamespace(
        review=lambda *args: pytest.fail("provider called after revocation")
    )
    monkeypatch.setitem(review.REVIEWERS, provider, lambda model: reviewer)
    recheck(run)
    with pytest.raises(delivery.Hold, match="Issue approval changed"):
        review.evaluate(
            run, mode="enforced", fixtures=None, model="fixture", provider=provider
        )
