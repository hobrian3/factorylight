"""Managed stale PRs with a synthetic Git remote and a stub verifier."""

import json
from contextlib import closing

import pytest
from test_issue_revalidation import case as case
from test_manager_delivery import delivery_case as delivery_case
from test_manager_delivery import monitored

from software_factory import artifacts, replay
from software_factory import issue_delivery as delivery
from software_factory.manager_status import snapshot


def test_stale_manual_pr_requires_revalidation(delivery_case, monkeypatch):
    c = delivery_case
    c.p.merge = False
    delivery.save(c.db, c.key, "published", pr=3, head=c.head)
    c.pr["base"]["sha"] = "f" * 40

    def advanced(*args, **kwargs):
        raise delivery.Hold("Base advanced. Human revalidation required")

    # The PR and branch reads can disagree. Never recommend a stale manual merge.
    assert c.cycle()["phase"] == "pending"
    assert monitored(c)["next_action"] == "manual_revalidation"
    monkeypatch.setattr(delivery, "validate", advanced)
    assert c.cycle()["phase"] == "held"
    status = monitored(c)
    assert status["ci"] == status["review"] == "stale"
    assert status["next_action"] == "manual_revalidation"
    assert "revalidation" not in status
    assert not c.writes


@pytest.mark.parametrize("outcome", ["passed", "failed", "blocked"])
def test_managed_recheck_stays_held_after_poll(case, monkeypatch, outcome):
    c = case
    monkeypatch.setenv("FACTORY_MANAGER_ID", "sample")
    monkeypatch.setattr(delivery, "check_roles", lambda *_: delivery.Roles())
    c.policy.publish = True
    run_id = "a" * 32
    c.run.path = c.out / run_id
    c.run.path.mkdir(mode=0o700)
    for path in c.saved.iterdir():
        (c.run.path / path.name).write_bytes(path.read_bytes())
    c.report["run_id"] = run_id
    monkeypatch.setattr(delivery, "publication_plan", lambda *_: (c.plan, []))

    def verify(*args, **kwargs):
        result = c.verify(*args, **kwargs)
        if outcome == "blocked":
            raise ValueError("private failure details")
        if outcome == "failed":
            result.update(
                status="failed", exit_code=1, output="private failure details"
            )
        return result

    monkeypatch.setattr(replay.harness, "verify_candidate", verify)
    with closing(artifacts.connect(c.out)) as db:
        delivery.schema(db)
        with db:
            db.execute(
                "INSERT INTO issue_deliveries(host,repository,issue,number,revision,"
                "grant_hash,base,phase,run,pr,head) VALUES(:host,:repository,:issue,"
                ":number,:revision,:grant_hash,:base,:phase,:run,:pr,:head)",
                {**c.claim, "run": run_id},
            )
        for _ in range(2):
            delivery.integrate(
                db, c.out, c.root, c.tmp_path / "policy", c.policy, c.key
            )
            result = snapshot(c.out)
            assert "private failure details" not in json.dumps(result)
            assert result["issues"] == [
                dict(
                    number=1,
                    phase="held",
                    pr=101,
                    run_id=run_id,
                    next_action="inspect_revalidation",
                    revalidation=outcome,
                )
            ]
            claim = delivery.status(db, c.key)
            assert claim["head"] == c.claim["head"] and claim["base"] == c.old
            assert len(c.checks) == 1
    receipt = c.run.path / "issue-revalidation.json"
    evidence = json.loads(receipt.read_text())
    assert evidence["status"] == outcome
    assert evidence["publication_authorized"] is evidence["review_inherited"] is False
    receipt.write_text(json.dumps({**evidence, "grant_hash": "other"}))
    assert "revalidation" not in snapshot(c.out)["issues"][0]
    receipt.write_text(json.dumps(evidence))
    other = receipt.rename(c.run.path / "other.json")
    receipt.symlink_to(other)
    issue = snapshot(c.out)["issues"][0]
    assert issue["next_action"] == "inspect_revalidation"
    assert "revalidation" not in issue
