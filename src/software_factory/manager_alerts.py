"""Local manager notifications. Never forward worker output or issue text."""

import json
import sqlite3
import sys
from contextlib import closing
from pathlib import Path

from . import manager

_PHASES = ("failed", "held", "needs_clarification", "pending", "merge_uncertain")
_FAILURES = ("failed", "timeout", "busy", "launch_failed", "interrupted")


def intervention(phase, reason, pr):
    """Map private ledger text to fixed public identifiers only."""
    if phase == "merge_uncertain":
        return "operator", phase, "reconcile_merge"
    if (
        phase == "pending"
        and type(pr) is int
        and pr > 0
        and reason == "Waiting for required review"
    ):
        return "reviewer", "review_required", "review_current_head"
    if phase == "failed":
        return "operator", phase, "inspect_run"
    if phase == "needs_clarification":
        code = reason.partition(":")[0] if isinstance(reason, str) else None
        if code == "out_of_scope":
            return "operator", "out_of_scope", "review_write_scope"
        if code == "empty_paths":
            return "author", "empty_paths", "clarify_write_scope"
        return "author", phase, "clarify_issue"
    if phase != "held" or reason in (
        "CI pending",
        "Waiting for required check",
        "Waiting for GitHub mergeability",
        "Wait for matching host merge evidence",
    ):
        return None
    if reason == "PR merge conflict":
        return "author", "conflict", "resolve_conflict"
    if reason == "GitHub access denied":
        return "operator", "access_denied", "inspect_app_permissions"
    if reason == "CI failed or inconclusive":
        return "author", "required_check", "inspect_failed_checks"
    if reason == "Unresolved review threads":
        return "reviewer", "unresolved_threads", "resolve_threads"
    if reason in ("Human approval required", "Ready for human review"):
        return "reviewer", "review_required", "review_current_head"
    if reason in ("Issue on hold", "PR on hold"):
        return "operator", "maintainer_hold", "respect_hold"
    return "operator", phase, "inspect_delivery"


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
                number: phase if details[1] == phase else f"{phase}:{details[1]}"
                for number, phase, reason, pr in db.execute(
                    """SELECT number,phase,reason,pr FROM issue_deliveries
                    WHERE host=? AND repository=? AND phase IN (?,?,?,?,?)""",
                    (host, repository, *_PHASES),
                )
                if type(number) is int
                and number > 0
                and (details := intervention(phase, reason, pr))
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
            event.update(
                event="issue_attention", issue=number, phase=condition.partition(":")[0]
            )
        else:
            event.update(event="cycle_failure", result=condition)
        try:
            print(json.dumps(event), file=sys.stderr, flush=True)
        except (OSError, ValueError):
            # A closed journal stream must not interrupt other repositories.
            return
