import json
import sqlite3
from contextlib import closing

import pytest

from software_factory import issue_delivery, manager
from software_factory import manager_service as service


@pytest.fixture
def ledger(tmp_path):
    state = tmp_path / "private"
    state.mkdir(mode=0o700)
    with manager.registry() as db, db:
        db.execute("UPDATE settings SET paused=0")
        db.execute(
            """INSERT INTO repos(key,target,state,jobs,paused)
            VALUES('example.org:17','owner/private',?,1,0)""",
            (str(state),),
        )
    with closing(sqlite3.connect(state / "tasks.sqlite3")) as db:
        issue_delivery.schema(db)
        yield db


def cycle(capsys, result):
    # Reopen the registry each time, as after a service restart.
    with manager.registry() as db:
        now = manager.lookup(db, "owner/private")["due"]
        row = service.reserve(db, now)
        service.finish(db, row, result, now)
        service.finish(db, row, "failed", now)  # stale token
    captured = capsys.readouterr()
    assert json.loads(captured.out) == {
        "time": now,
        "repository": "example.org:17",
        "result": result,
        "slots": 1,
    }
    events = [json.loads(line) for line in captured.err.splitlines()]
    for event in events:
        assert event.pop("time") == now
        assert event.pop("repository") == "example.org:17"
    return events


@pytest.mark.parametrize("result", ["failed", "launch_failed", "busy", "interrupted"])
def test_cycle_change_recovery_and_repeat(ledger, capsys, result):
    failure = [{"event": "cycle_failure", "result": result}]
    assert cycle(capsys, result) == failure
    assert cycle(capsys, result) == []
    assert cycle(capsys, "timeout") == [{"event": "cycle_failure", "result": "timeout"}]
    assert cycle(capsys, "polled") == []
    assert cycle(capsys, result) == failure


def test_alerts_are_scoped_allowlisted_and_not_truncated(ledger, capsys):
    with ledger:
        ledger.executemany(
            """INSERT INTO issue_deliveries(host,repository,issue,number,phase,reason,run)
            VALUES(?,?,?,?,?,'private reason','secret run')""",
            [
                ("example.org", 17, 1, 1, "failed"),
                ("example.org", 17, 2, 2, "held"),
                ("example.org", 17, 3, 3, "needs_clarification"),
                ("example.org", 17, 4, -1, "failed"),
                ("example.org", 17, 5, 5, "secret\nfailed"),
                ("example.org", 18, 6, 6, "held"),
                ("other.org", 17, 7, 7, "failed"),
                *(("example.org", 17, n, n, "queued") for n in range(8, 20)),
            ],
        )
    assert cycle(capsys, "complete") == [
        {"event": "issue_attention", "issue": 1, "phase": "failed"},
        {"event": "issue_attention", "issue": 2, "phase": "held"},
        {"event": "issue_attention", "issue": 3, "phase": "needs_clarification"},
    ]
    with ledger:
        ledger.execute("UPDATE issue_deliveries SET reason='new secret'")
    assert cycle(capsys, "polled") == []
    with ledger:
        ledger.execute("UPDATE issue_deliveries SET phase='held' WHERE issue=1")
    held = {"event": "issue_attention", "issue": 1, "phase": "held"}
    assert cycle(capsys, "failed") == [
        {"event": "cycle_failure", "result": "failed"},
        held,
    ]
    with ledger:
        ledger.execute("UPDATE issue_deliveries SET phase='queued' WHERE issue=1")
    assert cycle(capsys, "complete") == []
    with ledger:
        ledger.execute("UPDATE issue_deliveries SET phase='held' WHERE issue=1")
    assert cycle(capsys, "complete") == [held]


def test_unavailable_ledger_preserves_deduplication(ledger, capsys, tmp_path):
    with ledger:
        ledger.execute("""INSERT INTO issue_deliveries(host,repository,issue,number,phase)
            VALUES('example.org',17,1,1,'failed')""")
    assert len(cycle(capsys, "complete")) == 1
    path = tmp_path / "private/tasks.sqlite3"
    saved = path.rename(tmp_path / "saved")
    assert cycle(capsys, "failed") == [{"event": "cycle_failure", "result": "failed"}]
    assert not path.exists()
    path.symlink_to(saved)
    assert cycle(capsys, "complete") == []
    path.unlink()
    saved.rename(path)
    with ledger:
        ledger.execute("ALTER TABLE issue_deliveries RENAME TO saved")
        ledger.execute("CREATE VIEW issue_deliveries AS SELECT * FROM saved WHERE 0")
    assert cycle(capsys, "complete") == []
    with ledger:
        ledger.execute("DROP VIEW issue_deliveries")
        ledger.execute("ALTER TABLE saved RENAME TO issue_deliveries")
    assert cycle(capsys, "complete") == []


def test_remove_clears_alerts_for_new_registration(ledger, capsys):
    assert len(cycle(capsys, "failed")) == 1
    manager.switch("owner/private", True)
    manager.remove("owner/private")
    with manager.registry() as db:
        assert not db.execute("SELECT 1 FROM manager_alerts").fetchone()
