import json
import sqlite3
import time
from contextlib import closing

from test_host_manager import fleet as fleet
from test_host_manager import poll, review

from software_factory import (
    host_github,
    host_pr,
    host_registry,
    issue_delivery,
    manager,
    manager_alerts,
    manager_service,
    manager_status,
)
from software_factory.downstream_proof import Hold


def test_transient_poll_and_repeated_throttle_wait(fleet, capsys):
    remote = fleet()
    delay = None

    def unavailable(*args):
        raise host_github.Error("private transport details", delay)

    remote.listing = unavailable
    poll(remote)
    assert not review("operator")
    poll(remote)
    assert not review("operator")
    delay = 120
    for _ in range(4):
        poll(remote)
    assert not review("operator") and not capsys.readouterr().err
    with manager.registry() as db:
        assert host_registry.get(db, remote.target)["due"] > time.time() + 110
    assert not remote.writes


def test_persistent_failure_and_recovery(fleet, capsys):
    remote = fleet()
    listing = remote.listing

    def unavailable(*args):
        raise host_github.Error("private transport details")

    remote.listing = unavailable
    for _ in range(4):
        poll(remote)
    (item,) = review("operator")
    assert item["reason"] == "repeated_poll_failure" and item["next"]
    assert "private" not in json.dumps(item)
    assert json.loads(capsys.readouterr().err)["code"] == "unavailable"
    remote.listing = listing
    poll(remote)
    assert not review("operator") and not remote.writes


def test_safe_decision_and_duplicate_evidence(fleet, capsys):
    remote = fleet()
    with manager.registry() as db:
        row = host_registry.get(db, remote.target)
        proof = {"head": "a" * 40, "base": "b" * 40}
        error = Hold("human_review", "private response", "reviewer")
        for attempt in (1, 2):
            host_pr._hold(db, row, 1, dict(proof, attempt=attempt), error)
            capsys.readouterr()
            manager_service._pr_alerts(db)
            alert = capsys.readouterr().err
            if attempt == 1:
                assert json.loads(alert)["owner"] == "reviewer"
            else:
                assert not alert
        (item,) = review("reviewer")
        assert item["reason"] and item["head"] == proof["head"] and item["next"]
        assert "private" not in json.dumps(item)
        for name in ("lint", "unit"):
            host_pr._hold(
                db, row, 1, dict(proof, failed_check=name), Hold("failed", "private")
            )
            assert json.loads(capsys.readouterr().err)["owner"] == "author"
            assert name in review("author")[0]["next"]


def test_proof_refresh_before_supervisor_read(fleet, capsys):
    remote = fleet()
    with manager.registry() as db:
        row = host_registry.get(db, remote.target)
        for attempt in (1, 2):
            host_pr._hold(
                db,
                row,
                1,
                dict(attempt=attempt),
                Hold("human_review", "private", "reviewer"),
            )
        capsys.readouterr()
        manager_service._pr_alerts(db)
        manager_service._pr_alerts(db)
        assert json.loads(capsys.readouterr().err)["owner"] == "reviewer"


def test_issue_alerts_and_status_use_only_known_reasons(tmp_path):
    state = tmp_path / "private"
    state.mkdir(mode=0o700)
    row = dict(state=str(state), key="example.org:17")
    with closing(sqlite3.connect(state / "tasks.sqlite3")) as db:
        issue_delivery.schema(db)
        with db:
            db.executemany(
                """INSERT INTO issue_deliveries(host,repository,issue,number,phase,reason,pr)
                VALUES('example.org',17,?,?,'held',?,7)""",
                [
                    (1, 1, "CI pending"),
                    (2, 2, "CI failed or inconclusive"),
                    (3, 3, "Unresolved review threads"),
                    (4, 4, "private issue text"),
                ],
            )
            db.executemany(
                """INSERT INTO issue_deliveries(host,repository,issue,number,phase,reason)
                VALUES('example.org',17,?,?,?,?)""",
                [
                    (5, 5, "needs_clarification", "out_of_scope: private issue"),
                    (6, 6, "pending", "Waiting for required review"),
                    (7, 7, "pending", "CI pending"),
                ],
            )
            db.execute("""INSERT INTO issue_deliveries(host,repository,issue,number,phase,reason,pr)
                VALUES('example.org',17,8,8,'pending','Waiting for required review',12)""")
        assert set(manager_alerts.issues(row)) == {2, 3, 4, 5, 8}
        result = manager_status._issues(db, {"issue_deliveries"})
        assert "private" not in json.dumps(result)
        items = {item["number"]: item for item in result["issues"]}
        assert "owner" not in items[1] and "owner" not in items[7]
        assert items[5]["next_action"] == "review_write_scope"
        assert "next_action" not in items[6]
        assert items[8]["owner"] == "reviewer"
        assert items[8]["reviewer_action"] == "review_current_head"
        assert "next_action" not in items[8]
        for number, owner in ((2, "author"), (3, "reviewer"), (4, "operator")):
            item = items[number]
            assert item["owner"] == owner and item["reason"] and item["next_action"]
            assert item["pr"] == 7
