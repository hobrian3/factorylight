"""Local manager notifications. Never forward worker output or issue text."""

import json
import sqlite3
import sys
from contextlib import closing
from pathlib import Path

from . import manager

_PHASES = ("failed", "held", "needs_clarification")
_FAILURES = ("failed", "timeout", "busy", "launch_failed", "interrupted")


def issues(row):
    """Read only alert fields, including issues beyond the status display limit."""
    if not row["state"]:
        return None
    try:
        state = Path(row["state"])
        manager.private(state)
        path = state / "tasks.sqlite3"
        # As in manager_status, avoid creating sidecars on WAL databases.
        if path.is_symlink() or not path.is_file():
            return None
        with path.open("rb") as stream:
            if stream.read(20)[18:20] != b"\x01\x01":
                return None
        host, repository = row["key"].rsplit(":", 1)
        uri = path.as_uri() + "?mode=ro"
        with closing(sqlite3.connect(uri, uri=True, timeout=0.25)) as db:
            db.execute("PRAGMA trusted_schema=OFF")
            db.execute("BEGIN")
            if not db.execute(
                "SELECT 1 FROM sqlite_schema WHERE type='table' AND name='issue_deliveries'"
            ).fetchone():
                return None
            return {
                number: phase
                for number, phase in db.execute(
                    """SELECT number,phase FROM issue_deliveries
                    WHERE host=? AND repository=? AND phase IN (?,?,?)""",
                    (host, repository, *_PHASES),
                )
                if type(number) is int and number > 0 and phase in _PHASES
            }
    except (OSError, sqlite3.Error, ValueError):
        # Keep the previous observations if the ledger is not readable.
        return None


def transitions(db, key, result, observed):
    """Record changes in the same transaction as the fenced cycle finish."""
    # Number zero represents the cycle, never a GitHub issue.
    db.execute("""CREATE TABLE IF NOT EXISTS manager_alerts(
        repository TEXT, number INTEGER, condition TEXT,
        PRIMARY KEY(repository,number))""")
    db.execute("""CREATE TRIGGER IF NOT EXISTS remove_manager_alerts AFTER DELETE ON repos
        BEGIN DELETE FROM manager_alerts WHERE repository=OLD.key; END""")
    previous = dict(
        db.execute(
            "SELECT number,condition FROM manager_alerts WHERE repository=?", (key,)
        )
    )
    current = previous.copy() if observed is None else observed.copy()
    if result in _FAILURES:
        current[0] = result
    else:
        current.pop(0, None)
    changed = current.items() - previous.items()
    db.executemany(
        "DELETE FROM manager_alerts WHERE repository=? AND number=?",
        [(key, number) for number in previous.keys() - current.keys()],
    )
    db.executemany(
        "INSERT OR REPLACE INTO manager_alerts VALUES(?,?,?)",
        [(key, number, condition) for number, condition in changed],
    )
    return sorted(changed)


def emit(key, now, changes):
    for number, condition in changes:
        event = dict(time=now, repository=key)
        if number:
            event.update(event="issue_attention", issue=number, phase=condition)
        else:
            event.update(event="cycle_failure", result=condition)
        try:
            print(json.dumps(event), file=sys.stderr, flush=True)
        except (OSError, ValueError):
            # A closed journal stream must not interrupt other repositories.
            return
